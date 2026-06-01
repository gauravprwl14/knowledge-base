"""
WikiHealthChecker — analyses the wiki for quality issues.

Four independent check types are supported:
  1. orphans     — wiki articles with no incoming backlinks from other articles.
  2. stale       — articles whose source files were modified after generation.
  3. gaps        — topics with many source files in kms_files but no wiki article.
  4. consistency — articles referencing the same entity with conflicting names
                   (basic heuristic: same first word, different full slug).

Each check runs independently. A failure in one check does not prevent
the others from running. Results are aggregated into a HealthReport.

The final report is written as a Markdown file to:
    wiki/health-reports/health-report-{YYYY-MM-DD}.md

This file is filed into the wiki so it appears in Obsidian / Claude Code
sessions alongside other wiki content.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import asyncpg
import structlog

from app.config import WikiCompilerConfig
from app.errors import WikiFileWriteError, WikiHealthCheckError
from app.services.backlink_extractor import BacklinkExtractor

logger = structlog.get_logger(__name__)


@dataclass
class HealthIssue:
    """
    A single quality issue found during a health check.

    Attributes:
        check_type: Which check found this issue ('orphans', 'stale', 'gaps', 'consistency').
        severity: 'warning' or 'error'.
        slug: Article slug (or topic name) the issue relates to.
        description: Human-readable description of the issue.
    """

    check_type: str
    severity: str
    slug: str
    description: str


@dataclass
class HealthReport:
    """
    Aggregated output from a wiki health check run.

    Attributes:
        job_id: AMQP job ID that triggered this health check.
        user_id: Owner of the knowledge base.
        run_at: ISO timestamp when the report was generated.
        issues: List of all HealthIssue objects found.
        checks_run: List of check names that were executed.
        report_path: Path to the written .md report file (set after write).
    """

    job_id: str
    user_id: str
    run_at: str
    issues: list[HealthIssue] = field(default_factory=list)
    checks_run: list[str] = field(default_factory=list)
    report_path: str = ""

    @property
    def issue_count(self) -> int:
        """Total number of issues found across all checks."""
        return len(self.issues)

    @property
    def error_count(self) -> int:
        """Number of error-severity issues."""
        return sum(1 for i in self.issues if i.severity == "error")


class WikiHealthChecker:
    """
    Analyses the wiki directory and kms_files for quality issues.

    Args:
        config: WikiCompilerConfig settings instance.
    """

    def __init__(self, config: WikiCompilerConfig) -> None:
        self._config = config
        self._wiki_path = Path(config.wiki_output_path)

    async def run_health_check(
        self,
        user_id: str,
        job_id: str,
        check_types: list[str],
        db_conn: asyncpg.Connection,
    ) -> HealthReport:
        """
        Execute all requested health checks and return a HealthReport.

        Each check is run independently. Errors in one check are logged but
        do not stop other checks from running.

        Args:
            user_id: UUID of the wiki owner.
            job_id: AMQP job ID for log correlation.
            check_types: Which checks to run (subset of ['orphans','stale','gaps','consistency']).
            db_conn: Active asyncpg connection for DB queries.

        Returns:
            HealthReport aggregating all findings.

        Raises:
            WikiHealthCheckError: If a critical check fails (e.g. DB unreachable).
        """
        log = logger.bind(job_id=job_id, user_id=user_id, checks=check_types)
        log.info("wiki_health_checker.run_started")

        run_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        report = HealthReport(job_id=job_id, user_id=user_id, run_at=run_at)

        extractor = BacklinkExtractor(self._config.wiki_output_path)
        backlink_map = await extractor.extract_all_backlinks()
        all_slugs = backlink_map.all_slugs

        for check_type in check_types:
            try:
                if check_type == "orphans":
                    issues = await asyncio.to_thread(
                        self._check_orphans, all_slugs, backlink_map.incoming
                    )
                elif check_type == "stale":
                    issues = await self._check_stale(all_slugs, db_conn)
                elif check_type == "gaps":
                    issues = await self._check_gaps(user_id, all_slugs, db_conn)
                elif check_type == "consistency":
                    issues = await asyncio.to_thread(self._check_consistency, all_slugs)
                else:
                    log.warning("wiki_health_checker.unknown_check_type", check_type=check_type)
                    continue

                report.issues.extend(issues)
                report.checks_run.append(check_type)
                log.info(
                    "wiki_health_checker.check_completed",
                    check_type=check_type,
                    issues_found=len(issues),
                )

            except WikiHealthCheckError:
                raise
            except Exception as exc:
                log.error(
                    "wiki_health_checker.check_failed",
                    check_type=check_type,
                    error=str(exc),
                    exc_info=True,
                )
                # Non-critical — continue with remaining checks.

        # Write the report to disk.
        report_path = await asyncio.to_thread(self._write_report, report)
        report.report_path = report_path

        log.info(
            "wiki_health_checker.run_completed",
            issue_count=report.issue_count,
            error_count=report.error_count,
            report_path=report_path,
        )
        return report

    def _check_orphans(
        self,
        all_slugs: set[str],
        incoming: dict[str, set[str]],
    ) -> list[HealthIssue]:
        """
        Find articles that have no incoming backlinks from other articles.

        An 'orphan' article is one that exists in the wiki but is not referenced
        by any other article. This doesn't mean the article is bad — it may be
        a root topic — but it's worth flagging for review.

        Args:
            all_slugs: Set of all known article slugs.
            incoming: Map of slug → set of slugs that link to it.

        Returns:
            List of HealthIssue for each orphan article found.
        """
        issues: list[HealthIssue] = []
        for slug in all_slugs:
            if not incoming.get(slug):
                issues.append(
                    HealthIssue(
                        check_type="orphans",
                        severity="warning",
                        slug=slug,
                        description=f"Article '{slug}' has no incoming backlinks. Consider adding [[{slug}]] to related articles.",
                    )
                )
        return issues

    async def _check_stale(
        self,
        all_slugs: set[str],
        db_conn: asyncpg.Connection,
    ) -> list[HealthIssue]:
        """
        Find wiki articles whose source files were modified after the article was generated.

        Strategy: read the 'generated_at' frontmatter from each article file, then
        query kms_files for rows where updated_at > generated_at for the file IDs
        listed in the article's source_files frontmatter.

        This is a best-effort check — articles with unparseable frontmatter are skipped.

        Args:
            all_slugs: Set of all known article slugs.
            db_conn: Active asyncpg connection.

        Returns:
            List of HealthIssue for each stale article found.
        """
        issues: list[HealthIssue] = []

        for topic_dir in self._wiki_path.iterdir():
            if not topic_dir.is_dir():
                continue
            for article_file in topic_dir.glob("*.md"):
                if article_file.name == "CONTEXT.md":
                    continue
                try:
                    metadata = await asyncio.to_thread(
                        self._read_frontmatter_fields,
                        article_file,
                        ["generated_at", "source_files"],
                    )
                except Exception:
                    continue

                generated_at = metadata.get("generated_at")
                source_files = metadata.get("source_files") or []

                if not generated_at or not source_files:
                    continue

                try:
                    # Check if any source file was updated after this article was generated.
                    row = await db_conn.fetchrow(
                        """
                        SELECT COUNT(*) AS stale_count
                        FROM kms_files
                        WHERE id = ANY($1::uuid[])
                          AND updated_at > $2::timestamptz
                        """,
                        source_files,
                        generated_at,
                    )
                    if row and row["stale_count"] > 0:
                        issues.append(
                            HealthIssue(
                                check_type="stale",
                                severity="warning",
                                slug=article_file.stem,
                                description=(
                                    f"Article '{article_file.stem}' has {row['stale_count']} "
                                    f"source file(s) updated after generation ({generated_at}). "
                                    "Consider recompiling with force_recompile=true."
                                ),
                            )
                        )
                except Exception as exc:
                    logger.warning(
                        "wiki_health_checker.stale_check_error",
                        file=str(article_file),
                        error=str(exc),
                    )

        return issues

    async def _check_gaps(
        self,
        user_id: str,
        all_slugs: set[str],
        db_conn: asyncpg.Connection,
    ) -> list[HealthIssue]:
        """
        Find topics with many source files but no corresponding wiki article.

        A 'gap' indicates valuable knowledge exists in the KMS but has not yet
        been synthesised into a wiki article. Topics with ≥ auto_trigger_threshold
        files and zero wiki articles are reported as errors.

        Args:
            user_id: UUID of the knowledge base owner.
            all_slugs: Set of all known article slugs (for comparison).
            db_conn: Active asyncpg connection.

        Returns:
            List of HealthIssue for each gap topic found.
        """
        issues: list[HealthIssue] = []
        threshold = self._config.wiki_auto_trigger_threshold

        try:
            rows = await db_conn.fetch(
                """
                SELECT
                    COALESCE(
                        NULLIF(
                            reverse(split_part(reverse(
                                regexp_replace(file_path, '/[^/]+$', '')
                            ), '/', 1)),
                            ''
                        ),
                        'general'
                    ) AS topic,
                    COUNT(DISTINCT id) AS file_count
                FROM kms_files
                WHERE user_id = $1::uuid
                  AND is_deleted = false
                GROUP BY topic
                HAVING COUNT(DISTINCT id) >= $2
                ORDER BY file_count DESC
                """,
                user_id,
                threshold,
            )
        except Exception as exc:
            logger.error("wiki_health_checker.gaps_db_error", error=str(exc))
            raise WikiHealthCheckError(f"Gap check DB query failed: {exc}", retryable=True) from exc

        for row in rows:
            topic = row["topic"]
            file_count = row["file_count"]
            # Check if any wiki article slug contains the topic name.
            has_article = any(topic.lower().replace(" ", "-") in slug for slug in all_slugs)
            if not has_article:
                issues.append(
                    HealthIssue(
                        check_type="gaps",
                        severity="error",
                        slug=topic,
                        description=(
                            f"Topic '{topic}' has {file_count} source files "
                            f"(≥ threshold {threshold}) but no wiki article. "
                            "Run /wiki-compile to generate articles."
                        ),
                    )
                )

        return issues

    def _check_consistency(self, all_slugs: set[str]) -> list[HealthIssue]:
        """
        Find potential naming inconsistencies between article slugs.

        Heuristic: articles whose slugs share the same first word are candidates
        for referencing the same concept. This surfaces possible duplicates for
        human review (e.g. 'rag-pipeline' vs 'rag-architecture').

        This is a low-precision check — false positives are expected. Severity
        is 'warning' only.

        Args:
            all_slugs: Set of all known article slugs.

        Returns:
            List of HealthIssue for each potential naming conflict.
        """
        issues: list[HealthIssue] = []
        # Group slugs by first word (before first hyphen).
        groups: dict[str, list[str]] = {}
        for slug in all_slugs:
            first_word = slug.split("-")[0]
            groups.setdefault(first_word, []).append(slug)

        for first_word, slugs in groups.items():
            if len(slugs) > 1:
                # Multiple articles share the same first word — potential duplicates.
                issues.append(
                    HealthIssue(
                        check_type="consistency",
                        severity="warning",
                        slug=first_word,
                        description=(
                            f"Multiple articles share the root word '{first_word}': "
                            f"{', '.join(sorted(slugs))}. "
                            "Check if these cover the same concept."
                        ),
                    )
                )

        return issues

    def _read_frontmatter_fields(
        self, article_file: Path, fields: list[str]
    ) -> dict:
        """
        Read specific fields from the YAML frontmatter of a wiki article file.

        Performs a minimal parse — reads only up to the closing '---' delimiter
        to avoid loading large article bodies into memory.

        Args:
            article_file: Path to the .md file.
            fields: List of YAML key names to extract.

        Returns:
            Dict mapping requested field names to their values (or None if absent).
        """
        import yaml  # stdlib yaml — no extra dep

        content = article_file.read_text(encoding="utf-8")
        # Extract frontmatter block.
        if not content.startswith("---"):
            return {}

        end_pos = content.find("\n---\n", 4)
        if end_pos == -1:
            return {}

        frontmatter_text = content[4:end_pos]
        try:
            parsed = yaml.safe_load(frontmatter_text) or {}
        except yaml.YAMLError:
            return {}

        return {f: parsed.get(f) for f in fields}

    def _write_report(self, report: HealthReport) -> str:
        """
        Write the health report as a Markdown file to wiki/health-reports/.

        Creates the health-reports directory if it doesn't exist.
        Uses a date-stamped filename to avoid overwriting previous reports.

        Args:
            report: Fully populated HealthReport.

        Returns:
            Absolute path to the written report file.

        Raises:
            WikiFileWriteError: If the report cannot be written.
        """
        date_str = report.run_at[:10]  # YYYY-MM-DD
        report_dir = self._wiki_path / "health-reports"
        report_path = report_dir / f"health-report-{date_str}.md"

        log = logger.bind(path=str(report_path))
        log.info("wiki_health_checker.writing_report")

        lines = [
            f"# Wiki Health Report — {date_str}\n",
            "\n",
            f"**Generated at**: {report.run_at}\n",
            f"**Checks run**: {', '.join(report.checks_run)}\n",
            f"**Total issues**: {report.issue_count} ({report.error_count} errors)\n",
            "\n",
            "---\n",
            "\n",
        ]

        if not report.issues:
            lines.append("No issues found. Wiki is healthy.\n")
        else:
            # Group issues by check_type for readability.
            by_type: dict[str, list[HealthIssue]] = {}
            for issue in report.issues:
                by_type.setdefault(issue.check_type, []).append(issue)

            for check_type, issues in by_type.items():
                lines.append(f"## {check_type.title()} ({len(issues)} issues)\n\n")
                for issue in issues:
                    severity_badge = "ERROR" if issue.severity == "error" else "WARNING"
                    lines.append(f"- **[{severity_badge}]** `{issue.slug}`: {issue.description}\n")
                lines.append("\n")

        content = "".join(lines)

        try:
            import os
            os.makedirs(report_dir, exist_ok=True)
            report_path.write_text(content, encoding="utf-8")
        except OSError as exc:
            log.error("wiki_health_checker.report_write_failed", error=str(exc))
            raise WikiFileWriteError(
                f"Cannot write health report '{report_path}': {exc}"
            ) from exc

        log.info("wiki_health_checker.report_written", size_bytes=len(content))
        return str(report_path)
