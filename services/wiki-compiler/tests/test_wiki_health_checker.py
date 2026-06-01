"""
Tests for WikiHealthChecker — wiki quality analysis.

Coverage areas:
  - _check_orphans: articles with no incoming links flagged as warnings
  - _check_orphans: articles with incoming links not flagged
  - _check_consistency: articles sharing first word flagged as warnings
  - _check_consistency: unique first words not flagged
  - _format_health_report / _write_report: report file created with correct content
  - HealthReport.issue_count and error_count properties
  - _read_frontmatter_fields: correct field extraction
  - _read_frontmatter_fields: missing frontmatter returns empty dict
"""
import os
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import WikiCompilerConfig
from app.errors import WikiFileWriteError
from app.services.wiki_health_checker import HealthIssue, HealthReport, WikiHealthChecker


def make_config(wiki_dir: str) -> WikiCompilerConfig:
    """Create a config mock pointing at the test wiki directory."""
    cfg = MagicMock(spec=WikiCompilerConfig)
    cfg.wiki_output_path = wiki_dir
    cfg.wiki_auto_trigger_threshold = 3
    return cfg


@pytest.fixture
def wiki_dir(tmp_path: Path) -> Path:
    return tmp_path / "wiki"


@pytest.fixture
def checker(wiki_dir: Path) -> WikiHealthChecker:
    return WikiHealthChecker(make_config(str(wiki_dir)))


def write_article(wiki_dir: Path, topic: str, slug: str, frontmatter: str = "", body: str = "") -> None:
    """Write a minimal wiki article to disk."""
    d = wiki_dir / topic
    d.mkdir(parents=True, exist_ok=True)
    fm_block = f"---\n{frontmatter}\n---\n" if frontmatter else ""
    (d / f"{slug}.md").write_text(f"{fm_block}{body}", encoding="utf-8")


# ────────────────────────────────────────────────────────────────
# HealthReport properties
# ────────────────────────────────────────────────────────────────


def test_health_report_issue_count() -> None:
    """issue_count returns the total number of issues."""
    report = HealthReport(job_id="j", user_id="u", run_at="2026-01-01T00:00:00Z")
    report.issues = [
        HealthIssue("orphans", "warning", "a", "desc"),
        HealthIssue("gaps", "error", "b", "desc"),
    ]
    assert report.issue_count == 2


def test_health_report_error_count() -> None:
    """error_count returns only error-severity issues."""
    report = HealthReport(job_id="j", user_id="u", run_at="2026-01-01T00:00:00Z")
    report.issues = [
        HealthIssue("orphans", "warning", "a", "desc"),
        HealthIssue("gaps", "error", "b", "desc"),
        HealthIssue("gaps", "error", "c", "desc"),
    ]
    assert report.error_count == 2


def test_health_report_zero_issues() -> None:
    """issue_count and error_count are 0 for empty report."""
    report = HealthReport(job_id="j", user_id="u", run_at="2026-01-01T00:00:00Z")
    assert report.issue_count == 0
    assert report.error_count == 0


# ────────────────────────────────────────────────────────────────
# _check_orphans
# ────────────────────────────────────────────────────────────────


def test_check_orphans_flags_article_with_no_incoming(
    checker: WikiHealthChecker,
) -> None:
    """Articles with no incoming links are flagged as orphan warnings."""
    all_slugs = {"article-a", "article-b"}
    incoming: dict = {"article-a": {"article-b"}}  # article-b has no incoming

    issues = checker._check_orphans(all_slugs, incoming)

    slugs_flagged = {i.slug for i in issues}
    assert "article-b" in slugs_flagged


def test_check_orphans_does_not_flag_linked_article(
    checker: WikiHealthChecker,
) -> None:
    """Articles that have incoming links are not flagged."""
    all_slugs = {"article-a", "article-b"}
    incoming = {
        "article-a": {"article-b"},  # article-a has incoming from article-b
        "article-b": {"article-a"},  # article-b has incoming from article-a
    }

    issues = checker._check_orphans(all_slugs, incoming)
    assert issues == []


def test_check_orphans_severity_is_warning(
    checker: WikiHealthChecker,
) -> None:
    """Orphan issues have severity='warning' (not error)."""
    all_slugs = {"lonely-article"}
    incoming: dict = {}

    issues = checker._check_orphans(all_slugs, incoming)

    assert len(issues) == 1
    assert issues[0].severity == "warning"
    assert issues[0].check_type == "orphans"


def test_check_orphans_empty_wiki(
    checker: WikiHealthChecker,
) -> None:
    """No issues returned for an empty wiki."""
    issues = checker._check_orphans(set(), {})
    assert issues == []


# ────────────────────────────────────────────────────────────────
# _check_consistency
# ────────────────────────────────────────────────────────────────


def test_check_consistency_flags_shared_first_word(
    checker: WikiHealthChecker,
) -> None:
    """Articles sharing the same first word are flagged as consistency warnings."""
    all_slugs = {"rag-pipeline", "rag-architecture", "bge-m3"}

    issues = checker._check_consistency(all_slugs)

    # 'rag' group has 2 articles — should be flagged.
    flagged_roots = {i.slug for i in issues}
    assert "rag" in flagged_roots


def test_check_consistency_no_flag_unique_first_words(
    checker: WikiHealthChecker,
) -> None:
    """No issues when all articles have unique first words."""
    all_slugs = {"rag-pipeline", "bge-model", "qdrant-store"}

    issues = checker._check_consistency(all_slugs)
    assert issues == []


def test_check_consistency_severity_is_warning(
    checker: WikiHealthChecker,
) -> None:
    """Consistency issues have severity='warning'."""
    all_slugs = {"rag-a", "rag-b"}

    issues = checker._check_consistency(all_slugs)

    assert len(issues) == 1
    assert issues[0].severity == "warning"
    assert issues[0].check_type == "consistency"


def test_check_consistency_empty_wiki(
    checker: WikiHealthChecker,
) -> None:
    """No issues for an empty wiki."""
    issues = checker._check_consistency(set())
    assert issues == []


# ────────────────────────────────────────────────────────────────
# _read_frontmatter_fields
# ────────────────────────────────────────────────────────────────


def test_read_frontmatter_fields_extracts_values(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """_read_frontmatter_fields extracts requested YAML fields."""
    write_article(
        wiki_dir,
        "rag",
        "rag-pipeline",
        frontmatter="generated_at: '2026-04-04T10:00:00Z'\nsource_files:\n  - file-1\n  - file-2",
        body="# RAG",
    )

    article_file = wiki_dir / "rag" / "rag-pipeline.md"
    fields = checker._read_frontmatter_fields(
        article_file, ["generated_at", "source_files"]
    )

    assert fields["generated_at"] == "2026-04-04T10:00:00Z"
    assert fields["source_files"] == ["file-1", "file-2"]


def test_read_frontmatter_fields_returns_empty_for_no_frontmatter(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Returns empty dict for files without frontmatter delimiters."""
    (wiki_dir / "rag").mkdir(parents=True, exist_ok=True)
    article_file = wiki_dir / "rag" / "no-fm.md"
    article_file.write_text("# No frontmatter here\n\nBody.", encoding="utf-8")

    fields = checker._read_frontmatter_fields(article_file, ["generated_at"])
    assert fields == {}


def test_read_frontmatter_fields_missing_keys_return_none(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Requested fields that don't exist in frontmatter return None."""
    write_article(
        wiki_dir,
        "rag",
        "partial-fm",
        frontmatter="wiki_type: concept",
        body="body",
    )

    article_file = wiki_dir / "rag" / "partial-fm.md"
    fields = checker._read_frontmatter_fields(article_file, ["generated_at", "source_files"])

    assert fields["generated_at"] is None
    assert fields["source_files"] is None


# ────────────────────────────────────────────────────────────────
# _write_report
# ────────────────────────────────────────────────────────────────


def test_write_report_creates_file(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """_write_report creates the health-reports directory and report file."""
    report = HealthReport(
        job_id="j1",
        user_id="u1",
        run_at="2026-04-04T10:00:00Z",
        checks_run=["orphans"],
    )
    report.issues = []

    report_path = checker._write_report(report)

    assert Path(report_path).exists()
    assert "health-report-2026-04-04.md" in report_path


def test_write_report_contains_no_issues_message(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Report with no issues contains 'No issues found' message."""
    report = HealthReport(
        job_id="j2",
        user_id="u2",
        run_at="2026-04-04T10:00:00Z",
        checks_run=["orphans", "gaps"],
    )

    checker._write_report(report)
    content = (wiki_dir / "health-reports" / "health-report-2026-04-04.md").read_text()
    assert "No issues found" in content


def test_write_report_contains_issues(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Report with issues contains the issue descriptions and sections."""
    report = HealthReport(
        job_id="j3",
        user_id="u3",
        run_at="2026-04-04T10:00:00Z",
        checks_run=["orphans"],
    )
    report.issues = [
        HealthIssue("orphans", "warning", "lonely-article", "Has no incoming links."),
        HealthIssue("gaps", "error", "rag", "Topic rag has 10 files but no article."),
    ]

    checker._write_report(report)
    content = (wiki_dir / "health-reports" / "health-report-2026-04-04.md").read_text()

    assert "lonely-article" in content
    assert "Has no incoming links." in content
    assert "## Orphans" in content
    assert "## Gaps" in content
    assert "[WARNING]" in content
    assert "[ERROR]" in content


def test_write_report_raises_wiki_file_write_error_on_bad_path() -> None:
    """WikiFileWriteError raised when health-reports dir cannot be created."""
    bad_checker = WikiHealthChecker(make_config("/dev/null/cannot/write/here"))
    report = HealthReport(
        job_id="j4",
        user_id="u4",
        run_at="2026-04-04T10:00:00Z",
        checks_run=[],
    )

    with pytest.raises(WikiFileWriteError):
        bad_checker._write_report(report)
