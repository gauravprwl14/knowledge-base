"""
Tests for WikiHealthChecker async methods (_check_stale, _check_gaps, run_health_check).

Coverage areas:
  - _check_stale: stale article flagged when source file updated after generation
  - _check_stale: non-stale article not flagged
  - _check_stale: article with no generated_at or source_files skipped
  - _check_gaps: topic with file_count >= threshold and no wiki article flagged
  - _check_gaps: topic with article not flagged
  - _check_gaps: DB error raises WikiHealthCheckError(retryable=True)
  - run_health_check: aggregates issues from multiple checks
  - run_health_check: writes report file
"""
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import WikiCompilerConfig
from app.errors import WikiHealthCheckError
from app.services.wiki_health_checker import HealthIssue, WikiHealthChecker


def make_config(wiki_dir: str) -> WikiCompilerConfig:
    cfg = MagicMock(spec=WikiCompilerConfig)
    cfg.wiki_output_path = wiki_dir
    cfg.wiki_auto_trigger_threshold = 3
    return cfg


def make_db_conn(rows=None, stale_count=0) -> MagicMock:
    """Create a mock asyncpg Connection."""
    conn = AsyncMock()
    # fetchrow used by _check_stale
    stale_row = MagicMock()
    stale_row.__getitem__ = lambda self, key: stale_count if key == "stale_count" else None
    conn.fetchrow = AsyncMock(return_value=stale_row)
    # fetch used by _check_gaps
    conn.fetch = AsyncMock(return_value=rows or [])
    return conn


def write_article(wiki_dir: Path, topic: str, slug: str, frontmatter: str = "", body: str = "") -> None:
    d = wiki_dir / topic
    d.mkdir(parents=True, exist_ok=True)
    fm_block = f"---\n{frontmatter}\n---\n" if frontmatter else ""
    (d / f"{slug}.md").write_text(f"{fm_block}{body}", encoding="utf-8")


@pytest.fixture
def wiki_dir(tmp_path: Path) -> Path:
    return tmp_path / "wiki"


@pytest.fixture
def checker(wiki_dir: Path) -> WikiHealthChecker:
    return WikiHealthChecker(make_config(str(wiki_dir)))


# ────────────────────────────────────────────────────────────────
# _check_stale
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_check_stale_flags_stale_article(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Article is flagged as stale when DB reports stale_count > 0."""
    write_article(
        wiki_dir,
        "rag",
        "rag-pipeline",
        frontmatter="generated_at: '2026-01-01T00:00:00Z'\nsource_files:\n  - file-1",
        body="body",
    )

    conn = make_db_conn(stale_count=1)
    issues = await checker._check_stale({"rag-pipeline"}, conn)

    assert len(issues) == 1
    assert issues[0].slug == "rag-pipeline"
    assert issues[0].check_type == "stale"
    assert issues[0].severity == "warning"


@pytest.mark.asyncio
async def test_check_stale_no_flag_fresh_article(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Article is not flagged when DB reports stale_count == 0."""
    write_article(
        wiki_dir,
        "rag",
        "fresh-article",
        frontmatter="generated_at: '2026-04-04T10:00:00Z'\nsource_files:\n  - file-2",
        body="body",
    )

    conn = make_db_conn(stale_count=0)
    issues = await checker._check_stale({"fresh-article"}, conn)

    assert issues == []


@pytest.mark.asyncio
async def test_check_stale_skips_article_without_frontmatter(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Article with no frontmatter is skipped without error."""
    write_article(wiki_dir, "rag", "no-fm", body="# No frontmatter article")

    conn = make_db_conn(stale_count=0)
    issues = await checker._check_stale({"no-fm"}, conn)

    assert issues == []
    conn.fetchrow.assert_not_called()


@pytest.mark.asyncio
async def test_check_stale_skips_no_source_files(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Article with generated_at but no source_files is skipped."""
    write_article(
        wiki_dir,
        "rag",
        "no-sources",
        frontmatter="generated_at: '2026-04-04T00:00:00Z'",
        body="body",
    )

    conn = make_db_conn(stale_count=0)
    issues = await checker._check_stale({"no-sources"}, conn)

    assert issues == []
    conn.fetchrow.assert_not_called()


# ────────────────────────────────────────────────────────────────
# _check_gaps
# ────────────────────────────────────────────────────────────────


def make_topic_row(topic: str, file_count: int) -> MagicMock:
    row = MagicMock()
    row.__getitem__ = lambda self, key: {"topic": topic, "file_count": file_count}[key]
    return row


@pytest.mark.asyncio
async def test_check_gaps_flags_topic_with_no_article(
    checker: WikiHealthChecker,
) -> None:
    """Topic with enough files and no wiki article is flagged as a gap error."""
    rows = [make_topic_row("rag", 5)]
    conn = make_db_conn(rows=rows)

    # all_slugs has no 'rag' article.
    issues = await checker._check_gaps("user-1", set(), conn)

    assert len(issues) == 1
    assert issues[0].slug == "rag"
    assert issues[0].check_type == "gaps"
    assert issues[0].severity == "error"


@pytest.mark.asyncio
async def test_check_gaps_no_flag_when_article_exists(
    checker: WikiHealthChecker,
) -> None:
    """Topic with a matching wiki article is not flagged."""
    rows = [make_topic_row("rag", 5)]
    conn = make_db_conn(rows=rows)

    # all_slugs contains a slug with 'rag' in it.
    issues = await checker._check_gaps("user-1", {"rag-pipeline"}, conn)

    assert issues == []


@pytest.mark.asyncio
async def test_check_gaps_raises_on_db_error(
    checker: WikiHealthChecker,
) -> None:
    """WikiHealthCheckError(retryable=True) raised when DB query fails."""
    conn = AsyncMock()
    conn.fetch.side_effect = RuntimeError("DB down")

    with pytest.raises(WikiHealthCheckError) as exc_info:
        await checker._check_gaps("user-1", set(), conn)

    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_check_gaps_empty_result(
    checker: WikiHealthChecker,
) -> None:
    """No gaps when DB returns no topics above threshold."""
    conn = make_db_conn(rows=[])
    issues = await checker._check_gaps("user-1", set(), conn)
    assert issues == []


# ────────────────────────────────────────────────────────────────
# run_health_check (integration of all checks)
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_health_check_writes_report(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """run_health_check writes a health report file."""
    conn = make_db_conn(rows=[], stale_count=0)

    with patch.object(checker, "_check_stale", AsyncMock(return_value=[])), \
         patch.object(checker, "_check_gaps", AsyncMock(return_value=[])):
        report = await checker.run_health_check(
            user_id="user-1",
            job_id="job-1",
            check_types=["orphans", "consistency"],
            db_conn=conn,
        )

    assert report.report_path
    assert Path(report.report_path).exists()


@pytest.mark.asyncio
async def test_run_health_check_aggregates_issues(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """run_health_check aggregates issues from all requested checks."""
    # Create two articles: one orphan, one consistency conflict
    write_article(wiki_dir, "rag", "rag-pipeline", body="body")
    write_article(wiki_dir, "rag", "rag-architecture", body="body")

    conn = make_db_conn(rows=[], stale_count=0)

    with patch.object(checker, "_check_stale", AsyncMock(return_value=[])), \
         patch.object(checker, "_check_gaps", AsyncMock(return_value=[])):
        report = await checker.run_health_check(
            user_id="user-1",
            job_id="job-1",
            check_types=["orphans", "consistency"],
            db_conn=conn,
        )

    # Both rag-pipeline and rag-architecture are orphans (no incoming links).
    orphan_issues = [i for i in report.issues if i.check_type == "orphans"]
    consistency_issues = [i for i in report.issues if i.check_type == "consistency"]

    assert len(orphan_issues) >= 2  # Both articles are orphans.
    assert len(consistency_issues) >= 1  # 'rag' root shared by both.


@pytest.mark.asyncio
async def test_run_health_check_checks_run_recorded(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """checks_run in the report lists the check types that were executed."""
    conn = make_db_conn(rows=[], stale_count=0)

    with patch.object(checker, "_check_stale", AsyncMock(return_value=[])), \
         patch.object(checker, "_check_gaps", AsyncMock(return_value=[])):
        report = await checker.run_health_check(
            user_id="user-1",
            job_id="job-1",
            check_types=["orphans"],
            db_conn=conn,
        )

    assert "orphans" in report.checks_run


@pytest.mark.asyncio
async def test_run_health_check_unknown_check_type_ignored(
    checker: WikiHealthChecker,
    wiki_dir: Path,
) -> None:
    """Unknown check types are logged and skipped without raising."""
    conn = make_db_conn(rows=[], stale_count=0)

    # Should not raise even with an unknown check type.
    report = await checker.run_health_check(
        user_id="user-1",
        job_id="job-1",
        check_types=["unknown-check-type"],
        db_conn=conn,
    )

    assert "unknown-check-type" not in report.checks_run
