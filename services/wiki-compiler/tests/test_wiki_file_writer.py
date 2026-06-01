"""
Tests for WikiFileWriter — the wiki article file writer.

Coverage areas:
  - Frontmatter is present and valid YAML in every written file
  - Slug is used as the filename (slug.md)
  - Topic creates the correct subdirectory
  - File is NOT overwritten when force_recompile=False (already_existed=True)
  - File IS overwritten when force_recompile=True
  - SHA-256 checksum matches actual file content
  - file_size_bytes matches actual file size
  - WikiFileWriteError raised for unwriteable directory
"""
import hashlib
from pathlib import Path

import pytest
import yaml

from app.errors import WikiFileWriteError
from app.services.wiki_file_writer import WikiFileWriter


@pytest.fixture
def wiki_dir(tmp_path: Path) -> str:
    """Temporary wiki output directory."""
    return str(tmp_path / "wiki")


@pytest.fixture
def writer(wiki_dir: str) -> WikiFileWriter:
    """WikiFileWriter instance with force_recompile=False (default)."""
    return WikiFileWriter(wiki_dir, force_recompile=False)


@pytest.fixture
def force_writer(wiki_dir: str) -> WikiFileWriter:
    """WikiFileWriter instance with force_recompile=True."""
    return WikiFileWriter(wiki_dir, force_recompile=True)


@pytest.fixture
def article_kwargs() -> dict:
    """Default kwargs for write_article() calls."""
    return {
        "topic": "rag",
        "slug": "rag-pipeline",
        "wiki_type": "concept",
        "body": "# RAG Pipeline\n\nThis is the article body.",
        "summary": "End-to-end RAG pipeline description.",
        "backlinks": ["bge-m3", "qdrant"],
        "tags": ["rag", "search"],
        "source_file_ids": ["uuid-1", "uuid-2"],
    }


# ────────────────────────────────────────────────────────────────
# File creation and naming
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_file_created_with_slug_filename(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Written file uses slug as the filename (.md extension added)."""
    result = await writer.write_article(**article_kwargs)

    expected_path = Path(wiki_dir) / "rag" / "rag-pipeline.md"
    assert Path(result.file_path) == expected_path
    assert expected_path.exists()


@pytest.mark.asyncio
async def test_slug_is_returned_in_result(
    writer: WikiFileWriter,
    article_kwargs: dict,
) -> None:
    """WikiFileResult.slug matches the slug passed to write_article()."""
    result = await writer.write_article(**article_kwargs)
    assert result.slug == "rag-pipeline"


@pytest.mark.asyncio
async def test_topic_subdirectory_created(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Topic subdirectory is created under wiki_output_path."""
    await writer.write_article(**article_kwargs)

    topic_dir = Path(wiki_dir) / "rag"
    assert topic_dir.is_dir()


# ────────────────────────────────────────────────────────────────
# Frontmatter validation
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_frontmatter_present(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Written file starts with YAML frontmatter delimiters."""
    await writer.write_article(**article_kwargs)

    content = (Path(wiki_dir) / "rag" / "rag-pipeline.md").read_text()
    assert content.startswith("---\n"), "File does not start with YAML frontmatter"


@pytest.mark.asyncio
async def test_frontmatter_is_valid_yaml(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Frontmatter block parses as valid YAML without errors."""
    await writer.write_article(**article_kwargs)

    content = (Path(wiki_dir) / "rag" / "rag-pipeline.md").read_text()
    # Extract frontmatter between first and second '---'
    parts = content.split("---\n", 2)
    assert len(parts) >= 3, "Could not split frontmatter block"

    frontmatter_text = parts[1]
    parsed = yaml.safe_load(frontmatter_text)
    assert isinstance(parsed, dict), "Frontmatter did not parse as a dict"


@pytest.mark.asyncio
async def test_frontmatter_contains_required_fields(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Frontmatter contains all required fields."""
    await writer.write_article(**article_kwargs)

    content = (Path(wiki_dir) / "rag" / "rag-pipeline.md").read_text()
    parts = content.split("---\n", 2)
    parsed = yaml.safe_load(parts[1])

    required_fields = ["wiki_type", "topic", "slug", "source_files", "backlinks",
                       "generated_at", "summary", "tags"]
    for field in required_fields:
        assert field in parsed, f"Frontmatter missing required field: {field}"


@pytest.mark.asyncio
async def test_frontmatter_values_match_inputs(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Frontmatter field values match the inputs passed to write_article()."""
    await writer.write_article(**article_kwargs)

    content = (Path(wiki_dir) / "rag" / "rag-pipeline.md").read_text()
    parts = content.split("---\n", 2)
    parsed = yaml.safe_load(parts[1])

    assert parsed["wiki_type"] == "concept"
    assert parsed["topic"] == "rag"
    assert parsed["slug"] == "rag-pipeline"
    assert parsed["summary"] == "End-to-end RAG pipeline description."
    assert parsed["backlinks"] == ["bge-m3", "qdrant"]
    assert parsed["tags"] == ["rag", "search"]
    assert parsed["source_files"] == ["uuid-1", "uuid-2"]


# ────────────────────────────────────────────────────────────────
# Overwrite behaviour
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_no_overwrite_when_force_false(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Second write with force_recompile=False returns already_existed=True."""
    await writer.write_article(**article_kwargs)
    result2 = await writer.write_article(**article_kwargs)

    assert result2.already_existed is True


@pytest.mark.asyncio
async def test_content_unchanged_when_force_false(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """File content is not modified on second write when force_recompile=False."""
    result1 = await writer.write_article(**article_kwargs)

    # Modify body for the second write attempt.
    article_kwargs["body"] = "# Changed Body"
    result2 = await writer.write_article(**article_kwargs)

    # Checksums should be identical — first write content preserved.
    assert result1.checksum_sha256 == result2.checksum_sha256


@pytest.mark.asyncio
async def test_overwrite_when_force_true(
    force_writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Second write with force_recompile=True returns already_existed=False."""
    await force_writer.write_article(**article_kwargs)

    # Change the body for the overwrite.
    article_kwargs["body"] = "# Updated Article Body"
    result2 = await force_writer.write_article(**article_kwargs)

    assert result2.already_existed is False
    content = (Path(wiki_dir) / "rag" / "rag-pipeline.md").read_text()
    assert "# Updated Article Body" in content


# ────────────────────────────────────────────────────────────────
# Checksum and size
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_checksum_matches_file_content(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Returned checksum_sha256 matches sha256 of the actual file bytes."""
    result = await writer.write_article(**article_kwargs)

    actual_bytes = Path(result.file_path).read_bytes()
    expected_checksum = hashlib.sha256(actual_bytes).hexdigest()
    assert result.checksum_sha256 == expected_checksum


@pytest.mark.asyncio
async def test_file_size_bytes_matches_file(
    writer: WikiFileWriter,
    wiki_dir: str,
    article_kwargs: dict,
) -> None:
    """Returned file_size_bytes matches actual byte size of the file."""
    result = await writer.write_article(**article_kwargs)

    actual_size = Path(result.file_path).stat().st_size
    assert result.file_size_bytes == actual_size


# ────────────────────────────────────────────────────────────────
# Error handling
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_raises_wiki_file_write_error_on_bad_path() -> None:
    """WikiFileWriteError is raised when the output directory is not creatable."""
    # Use a path that cannot be created (root-level path without permissions).
    bad_writer = WikiFileWriter("/dev/null/cannot_create_this", force_recompile=False)

    with pytest.raises(WikiFileWriteError):
        await bad_writer.write_article(
            topic="test",
            slug="test-slug",
            wiki_type="concept",
            body="body",
            summary="summary",
            backlinks=[],
            tags=[],
            source_file_ids=[],
        )
