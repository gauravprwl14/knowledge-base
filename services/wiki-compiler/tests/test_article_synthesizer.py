"""
Tests for ArticleSynthesizer — the LLM-powered article generator.

Coverage areas:
  - Template fallback when LLM disabled (no httpx call made)
  - Template fallback when chunks list is empty
  - Template fallback body structure (sections per chunk)
  - Template fallback SynthesisResult.template_fallback = True
  - Backlinks extracted from [[wikilink]] references in existing slugs
  - LLM enabled path: _parse_llm_response extracts SUMMARY and TAGS correctly
  - LLM enabled path: [[wikilink]] references parsed into backlinks
  - _build_concept_prompt contains topic and chunk content
  - synthesize_file_summary uses filename in prompt/result
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import WikiCompilerConfig
from app.services.article_synthesizer import ArticleSynthesizer, SynthesisResult
from app.services.chunk_fetcher import ChunkResult


def make_config(llm_enabled: bool = False, provider: str = "ollama") -> WikiCompilerConfig:
    """Create a WikiCompilerConfig with controlled LLM settings."""
    config = MagicMock(spec=WikiCompilerConfig)
    config.llm_enabled = llm_enabled
    config.llm_provider = provider
    config.ollama_base_url = "http://localhost:11434"
    config.ollama_model = "llama3.2:3b"
    config.openrouter_base_url = "https://openrouter.ai/api/v1"
    config.openrouter_api_key = "test-key"
    config.openrouter_model = "anthropic/claude-3-haiku"
    config.llm_timeout_seconds = 120
    return config


def make_chunks(count: int = 3) -> list[ChunkResult]:
    """Create a list of sample ChunkResult objects."""
    return [
        ChunkResult(
            chunk_id=f"chunk-{i}",
            file_id=f"file-{i}",
            content=f"This is chunk {i} about RAG pipelines and vector search.",
            chunk_index=i,
        )
        for i in range(count)
    ]


# ────────────────────────────────────────────────────────────────
# Template fallback — LLM disabled
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_template_fallback_when_llm_disabled() -> None:
    """When LLM_ENABLED=False, no HTTP call is made and template_fallback=True."""
    config = make_config(llm_enabled=False)
    synth = ArticleSynthesizer(config)

    # Patch httpx.AsyncClient to ensure it is NEVER called.
    with patch("app.services.article_synthesizer.httpx.AsyncClient") as mock_client:
        result = await synth.synthesize_concept_article(
            topic="RAG Pipeline",
            chunks=make_chunks(3),
            existing_article_slugs=["bge-m3", "qdrant"],
        )

    mock_client.assert_not_called()
    assert result.template_fallback is True


@pytest.mark.asyncio
async def test_template_fallback_returns_synthesis_result() -> None:
    """Template fallback returns a fully populated SynthesisResult."""
    config = make_config(llm_enabled=False)
    synth = ArticleSynthesizer(config)

    result = await synth.synthesize_concept_article(
        topic="Hybrid Search",
        chunks=make_chunks(2),
        existing_article_slugs=[],
    )

    assert isinstance(result, SynthesisResult)
    assert result.body  # Body must not be empty.
    assert result.summary  # Summary must not be empty.


@pytest.mark.asyncio
async def test_template_fallback_body_contains_topic_title() -> None:
    """Template article body starts with the topic as an H1 heading."""
    config = make_config(llm_enabled=False)
    synth = ArticleSynthesizer(config)

    result = await synth.synthesize_concept_article(
        topic="Embedding Models",
        chunks=make_chunks(2),
        existing_article_slugs=[],
    )

    assert "# Embedding Models" in result.body


@pytest.mark.asyncio
async def test_template_fallback_body_contains_chunk_content() -> None:
    """Template article body includes the chunk content as excerpts."""
    config = make_config(llm_enabled=False)
    synth = ArticleSynthesizer(config)
    chunks = make_chunks(2)

    result = await synth.synthesize_concept_article(
        topic="Search",
        chunks=chunks,
        existing_article_slugs=[],
    )

    # The first chunk's content should appear in the body.
    assert chunks[0].content in result.body


@pytest.mark.asyncio
async def test_template_fallback_no_backlinks() -> None:
    """Template articles do not auto-generate backlinks."""
    config = make_config(llm_enabled=False)
    synth = ArticleSynthesizer(config)

    result = await synth.synthesize_concept_article(
        topic="Deduplication",
        chunks=make_chunks(1),
        existing_article_slugs=["other-article"],
    )

    assert result.backlinks == []


@pytest.mark.asyncio
async def test_template_fallback_empty_chunks() -> None:
    """Empty chunk list produces a valid template article with a placeholder body."""
    config = make_config(llm_enabled=False)
    synth = ArticleSynthesizer(config)

    result = await synth.synthesize_concept_article(
        topic="Missing Topic",
        chunks=[],
        existing_article_slugs=[],
    )

    assert result.template_fallback is True
    assert "Missing Topic" in result.body
    assert "No source chunks found" in result.body


# ────────────────────────────────────────────────────────────────
# LLM enabled — response parsing
# ────────────────────────────────────────────────────────────────


def test_parse_llm_response_extracts_summary() -> None:
    """_parse_llm_response extracts the SUMMARY: line."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)

    raw = (
        "# RAG Pipeline\n\n"
        "This article explains the RAG pipeline.\n\n"
        "TAGS: rag, search, embeddings\n"
        "SUMMARY: End-to-end RAG pipeline combining BM25 and dense retrieval."
    )

    result = synth._parse_llm_response("RAG Pipeline", raw)
    assert result.summary == "End-to-end RAG pipeline combining BM25 and dense retrieval."


def test_parse_llm_response_extracts_tags() -> None:
    """_parse_llm_response extracts the TAGS: line as a list."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)

    raw = (
        "# Article\n\nBody text.\n\n"
        "TAGS: rag, search, vector-db\n"
        "SUMMARY: Summary here."
    )

    result = synth._parse_llm_response("Article", raw)
    assert set(result.tags) == {"rag", "search", "vector-db"}


def test_parse_llm_response_extracts_wikilinks() -> None:
    """_parse_llm_response extracts [[wikilink]] references into backlinks."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)

    raw = (
        "# Topic\n\n"
        "See [[bge-m3]] for embedding details and [[qdrant-vector-store]] for storage.\n\n"
        "TAGS: tag1\n"
        "SUMMARY: Summary."
    )

    result = synth._parse_llm_response("Topic", raw)
    assert "bge-m3" in result.backlinks
    assert "qdrant-vector-store" in result.backlinks


def test_parse_llm_response_body_excludes_summary_and_tags() -> None:
    """The body in the parsed result does not contain the SUMMARY/TAGS lines."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)

    raw = (
        "# Article\n\nBody text here.\n\n"
        "TAGS: tag1, tag2\n"
        "SUMMARY: The summary."
    )

    result = synth._parse_llm_response("Article", raw)
    assert "SUMMARY:" not in result.body
    assert "TAGS:" not in result.body
    assert "Body text here." in result.body


def test_parse_llm_response_fallback_summary_when_missing() -> None:
    """If no SUMMARY: line, summary falls back to a generic string."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)

    raw = "# Article\n\nBody with no summary or tags line."

    result = synth._parse_llm_response("My Topic", raw)
    assert "My Topic" in result.summary


def test_parse_llm_response_template_fallback_false() -> None:
    """Parsed LLM response has template_fallback=False."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)

    raw = "# Art\n\nBody.\n\nTAGS: t\nSUMMARY: S."
    result = synth._parse_llm_response("Art", raw)
    assert result.template_fallback is False


# ────────────────────────────────────────────────────────────────
# Prompt construction
# ────────────────────────────────────────────────────────────────


def test_build_concept_prompt_contains_topic() -> None:
    """Concept prompt includes the topic name."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)
    chunks = make_chunks(2)

    prompt = synth._build_concept_prompt("RAG Pipeline", chunks, ["bge-m3"])
    assert "RAG Pipeline" in prompt


def test_build_concept_prompt_contains_chunk_content() -> None:
    """Concept prompt includes chunk content as context."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)
    chunks = make_chunks(1)

    prompt = synth._build_concept_prompt("Topic", chunks, [])
    assert chunks[0].content in prompt


def test_build_concept_prompt_contains_existing_slugs() -> None:
    """Concept prompt includes existing article slugs for backlink hints."""
    config = make_config(llm_enabled=True)
    synth = ArticleSynthesizer(config)
    existing = ["bge-m3", "qdrant-store", "tiered-retrieval"]

    prompt = synth._build_concept_prompt("Topic", make_chunks(1), existing)
    for slug in existing:
        assert slug in prompt


# ────────────────────────────────────────────────────────────────
# synthesize_file_summary
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_file_summary_template_fallback() -> None:
    """synthesize_file_summary falls back to template when LLM disabled."""
    config = make_config(llm_enabled=False)
    synth = ArticleSynthesizer(config)

    result = await synth.synthesize_file_summary(
        filename="my-document.pdf",
        chunks=make_chunks(2),
    )

    assert result.template_fallback is True


@pytest.mark.asyncio
async def test_file_summary_template_contains_filename() -> None:
    """Template file summary body includes the filename."""
    config = make_config(llm_enabled=False)
    synth = ArticleSynthesizer(config)

    result = await synth.synthesize_file_summary(
        filename="architecture-overview.pdf",
        chunks=make_chunks(1),
    )

    assert "architecture-overview.pdf" in result.body


@pytest.mark.asyncio
async def test_file_summary_llm_enabled_calls_http(
) -> None:
    """When LLM enabled, synthesize_file_summary calls httpx (mock)."""
    config = make_config(llm_enabled=True, provider="ollama")
    synth = ArticleSynthesizer(config)

    mock_response = MagicMock()
    mock_response.json.return_value = {
        "response": "# Summary: test.pdf\n\nBody.\n\nTAGS: tag\nSUMMARY: Short summary."
    }
    mock_response.raise_for_status = MagicMock()

    mock_client_instance = AsyncMock()
    mock_client_instance.post = AsyncMock(return_value=mock_response)
    mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
    mock_client_instance.__aexit__ = AsyncMock(return_value=False)

    with patch("app.services.article_synthesizer.httpx.AsyncClient", return_value=mock_client_instance):
        result = await synth.synthesize_file_summary(
            filename="test.pdf",
            chunks=make_chunks(1),
        )

    assert result.template_fallback is False
    assert result.summary == "Short summary."
