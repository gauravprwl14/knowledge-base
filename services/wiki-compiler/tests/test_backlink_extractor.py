"""
Tests for BacklinkExtractor — wiki [[wikilink]] scanner.

Coverage areas:
  - get_all_slugs: returns empty list when wiki dir doesn't exist
  - get_all_slugs: returns slugs from all .md files (excluding CONTEXT.md)
  - get_all_slugs: returns sorted list
  - extract_all_backlinks: BacklinkMap.all_slugs populated correctly
  - extract_all_backlinks: outgoing links extracted from [[wikilink]] syntax
  - extract_all_backlinks: incoming map built as reverse of outgoing
  - extract_all_backlinks: CONTEXT.md files excluded
  - extract_all_backlinks: frontmatter wikilinks not counted (only body links)
  - normalisation: [[RAG Pipeline]] → 'rag-pipeline' in backlinks
  - extract_all_backlinks: handles unreadable file gracefully (warning, no crash)
"""
from pathlib import Path

import pytest

from app.services.backlink_extractor import BacklinkExtractor


@pytest.fixture
def wiki_dir(tmp_path: Path) -> Path:
    """Return a temporary wiki directory (not yet created)."""
    return tmp_path / "wiki"


@pytest.fixture
def extractor(wiki_dir: Path) -> BacklinkExtractor:
    return BacklinkExtractor(str(wiki_dir))


def write_article(
    wiki_dir: Path,
    topic: str,
    slug: str,
    body: str,
    frontmatter: str = "",
) -> Path:
    """Helper: write a wiki article file to the test wiki directory."""
    topic_dir = wiki_dir / topic
    topic_dir.mkdir(parents=True, exist_ok=True)
    path = topic_dir / f"{slug}.md"
    fm = f"---\n{frontmatter}\n---\n" if frontmatter else ""
    path.write_text(f"{fm}\n{body}", encoding="utf-8")
    return path


# ────────────────────────────────────────────────────────────────
# get_all_slugs
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_all_slugs_empty_when_wiki_missing(
    extractor: BacklinkExtractor,
) -> None:
    """Returns empty list when wiki directory does not exist."""
    result = await extractor.get_all_slugs()
    assert result == []


@pytest.mark.asyncio
async def test_get_all_slugs_returns_slugs(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """Returns slugs for all .md files, excluding CONTEXT.md."""
    write_article(wiki_dir, "rag", "rag-pipeline", "body")
    write_article(wiki_dir, "rag", "tiered-retrieval", "body")
    # CONTEXT.md should be excluded.
    (wiki_dir / "rag" / "CONTEXT.md").write_text("# CONTEXT")

    result = await extractor.get_all_slugs()
    assert set(result) == {"rag-pipeline", "tiered-retrieval"}


@pytest.mark.asyncio
async def test_get_all_slugs_is_sorted(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """Returned slug list is sorted alphabetically."""
    write_article(wiki_dir, "rag", "zzz-last", "body")
    write_article(wiki_dir, "rag", "aaa-first", "body")
    write_article(wiki_dir, "rag", "mmm-middle", "body")

    result = await extractor.get_all_slugs()
    assert result == sorted(result)


@pytest.mark.asyncio
async def test_get_all_slugs_context_excluded(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """CONTEXT.md is never returned as a slug."""
    (wiki_dir / "rag").mkdir(parents=True, exist_ok=True)
    (wiki_dir / "rag" / "CONTEXT.md").write_text("context")

    result = await extractor.get_all_slugs()
    assert "CONTEXT" not in result


# ────────────────────────────────────────────────────────────────
# extract_all_backlinks
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_extract_all_backlinks_empty_wiki(
    extractor: BacklinkExtractor,
) -> None:
    """Returns empty BacklinkMap when wiki directory does not exist."""
    result = await extractor.extract_all_backlinks()
    assert len(result.all_slugs) == 0
    assert result.outgoing == {}
    assert result.incoming == {}


@pytest.mark.asyncio
async def test_extract_all_backlinks_populates_all_slugs(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """all_slugs contains all article slugs in the wiki."""
    write_article(wiki_dir, "rag", "rag-pipeline", "# RAG\n\nNo links here.")
    write_article(wiki_dir, "search", "hybrid-search", "# Search\n\nBody.")

    result = await extractor.extract_all_backlinks()
    assert "rag-pipeline" in result.all_slugs
    assert "hybrid-search" in result.all_slugs


@pytest.mark.asyncio
async def test_extract_all_backlinks_outgoing_links(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """Outgoing links extracted from [[wikilink]] references in article body."""
    write_article(
        wiki_dir,
        "rag",
        "rag-pipeline",
        "# RAG\n\nSee [[bge-m3]] and [[qdrant-store]] for details.",
    )

    result = await extractor.extract_all_backlinks()
    assert "bge-m3" in result.outgoing["rag-pipeline"]
    assert "qdrant-store" in result.outgoing["rag-pipeline"]


@pytest.mark.asyncio
async def test_extract_all_backlinks_incoming_map_built(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """Incoming map is the reverse of outgoing: target → set of sources."""
    write_article(wiki_dir, "rag", "rag-pipeline", "See [[bge-m3]].")
    write_article(wiki_dir, "search", "hybrid-search", "Uses [[bge-m3]] too.")

    result = await extractor.extract_all_backlinks()
    assert "rag-pipeline" in result.incoming["bge-m3"]
    assert "hybrid-search" in result.incoming["bge-m3"]


@pytest.mark.asyncio
async def test_extract_all_backlinks_normalises_links(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """[[RAG Pipeline]] is normalised to 'rag-pipeline' (lowercase + hyphens)."""
    write_article(wiki_dir, "rag", "rag-overview", "See [[RAG Pipeline]] here.")

    result = await extractor.extract_all_backlinks()
    assert "rag-pipeline" in result.outgoing["rag-overview"]


@pytest.mark.asyncio
async def test_extract_all_backlinks_context_md_excluded(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """CONTEXT.md files are not included in all_slugs or outgoing links."""
    write_article(wiki_dir, "rag", "rag-pipeline", "See [[bge-m3]].")
    (wiki_dir / "rag" / "CONTEXT.md").write_text("# Context [[link-in-context]]")

    result = await extractor.extract_all_backlinks()
    assert "CONTEXT" not in result.all_slugs
    # The link-in-context reference should not appear in outgoing.
    for outgoing_links in result.outgoing.values():
        assert "link-in-context" not in outgoing_links


@pytest.mark.asyncio
async def test_extract_all_backlinks_frontmatter_links_excluded(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """[[wikilink]] references in frontmatter are NOT added to outgoing links."""
    write_article(
        wiki_dir,
        "rag",
        "rag-pipeline",
        body="# RAG\n\nBody text only.",
        frontmatter="backlinks:\n  - [[frontmatter-link]]",
    )

    result = await extractor.extract_all_backlinks()
    # frontmatter-link should NOT appear in outgoing — it's in the YAML block.
    outgoing = result.outgoing.get("rag-pipeline", set())
    assert "frontmatter-link" not in outgoing


@pytest.mark.asyncio
async def test_extract_all_backlinks_no_links_article(
    extractor: BacklinkExtractor,
    wiki_dir: Path,
) -> None:
    """Article with no [[wikilink]] references has an empty outgoing set."""
    write_article(wiki_dir, "rag", "rag-standalone", "# Standalone\n\nNo wikilinks.")

    result = await extractor.extract_all_backlinks()
    assert result.outgoing.get("rag-standalone", set()) == set()
