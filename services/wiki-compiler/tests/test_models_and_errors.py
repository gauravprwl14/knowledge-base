"""
Tests for message models and error classes.

Coverage areas:
  - WikiCompileMessage: valid parse, defaults, optional fields
  - WikiHealthMessage: valid parse, defaults
  - WikiArticleEmbedMessage: valid parse, defaults
  - KMSWikiError subclasses: correct code, retryable flag, message
"""
import pytest
from pydantic import ValidationError

from app.errors import (
    KMSWikiError,
    WikiChunkFetchError,
    WikiFileWriteError,
    WikiHealthCheckError,
    WikiMessageParseError,
    WikiSynthesisError,
)
from app.models.messages import WikiArticleEmbedMessage, WikiCompileMessage, WikiHealthMessage


# ────────────────────────────────────────────────────────────────
# WikiCompileMessage
# ────────────────────────────────────────────────────────────────


def test_wiki_compile_message_minimal() -> None:
    """WikiCompileMessage parses with only required fields."""
    msg = WikiCompileMessage(job_id="job-1", user_id="user-1")
    assert msg.job_id == "job-1"
    assert msg.user_id == "user-1"
    assert msg.topic is None
    assert msg.force_recompile is False
    assert msg.source_file_ids is None
    assert msg.wiki_type == "concept"


def test_wiki_compile_message_with_all_fields() -> None:
    """WikiCompileMessage accepts all optional fields."""
    msg = WikiCompileMessage(
        job_id="j2",
        user_id="u2",
        topic="rag",
        force_recompile=True,
        source_file_ids=["f1", "f2"],
        wiki_type="summary",
    )
    assert msg.topic == "rag"
    assert msg.force_recompile is True
    assert msg.source_file_ids == ["f1", "f2"]
    assert msg.wiki_type == "summary"


def test_wiki_compile_message_model_validate() -> None:
    """model_validate() works on a dict (simulates JSON parse from AMQP body)."""
    data = {"job_id": "j3", "user_id": "u3", "topic": "embeddings"}
    msg = WikiCompileMessage.model_validate(data)
    assert msg.topic == "embeddings"


def test_wiki_compile_message_missing_required_fields() -> None:
    """Missing required fields raise ValidationError."""
    with pytest.raises(ValidationError):
        WikiCompileMessage.model_validate({})


# ────────────────────────────────────────────────────────────────
# WikiHealthMessage
# ────────────────────────────────────────────────────────────────


def test_wiki_health_message_defaults() -> None:
    """WikiHealthMessage check_types defaults to all four check names."""
    msg = WikiHealthMessage(job_id="j4", user_id="u4")
    assert set(msg.check_types) == {"orphans", "stale", "gaps", "consistency"}


def test_wiki_health_message_custom_checks() -> None:
    """WikiHealthMessage accepts a custom subset of check types."""
    msg = WikiHealthMessage(job_id="j5", user_id="u5", check_types=["orphans", "gaps"])
    assert msg.check_types == ["orphans", "gaps"]


def test_wiki_health_message_model_validate() -> None:
    """model_validate() works for WikiHealthMessage."""
    data = {"job_id": "j6", "user_id": "u6", "check_types": ["stale"]}
    msg = WikiHealthMessage.model_validate(data)
    assert msg.check_types == ["stale"]


# ────────────────────────────────────────────────────────────────
# WikiArticleEmbedMessage
# ────────────────────────────────────────────────────────────────


def test_wiki_article_embed_message_defaults() -> None:
    """WikiArticleEmbedMessage default fields are correct."""
    msg = WikiArticleEmbedMessage(
        scan_job_id="j7",
        source_id="s1",
        user_id="u7",
        external_id="ext-1",
        file_path="/wiki/rag/rag-pipeline.md",
        original_filename="rag-pipeline.md",
        file_size_bytes=1024,
        checksum_sha256="abc123",
    )
    assert msg.mime_type == "text/markdown"
    assert msg.source_type == "local"
    assert msg.is_deleted is False
    assert msg.source_metadata == {}


def test_wiki_article_embed_message_custom_metadata() -> None:
    """WikiArticleEmbedMessage accepts custom source_metadata."""
    msg = WikiArticleEmbedMessage(
        scan_job_id="j8",
        source_id="s2",
        user_id="u8",
        external_id="ext-2",
        file_path="/wiki/rag/article.md",
        original_filename="article.md",
        file_size_bytes=512,
        checksum_sha256="def456",
        source_metadata={"wiki_source": True, "wiki_type": "concept"},
    )
    assert msg.source_metadata["wiki_source"] is True
    assert msg.source_metadata["wiki_type"] == "concept"


# ────────────────────────────────────────────────────────────────
# Error classes
# ────────────────────────────────────────────────────────────────


def test_kms_wiki_error_base() -> None:
    """KMSWikiError stores message, code, and retryable."""
    err = KMSWikiError("base error", code="KBWKI9999", retryable=True)
    assert str(err) == "base error"
    assert err.message == "base error"
    assert err.code == "KBWKI9999"
    assert err.retryable is True


def test_wiki_synthesis_error_defaults() -> None:
    """WikiSynthesisError default retryable=False, code=KBWKI0001."""
    err = WikiSynthesisError("LLM failed")
    assert err.code == "KBWKI0001"
    assert err.retryable is False


def test_wiki_synthesis_error_retryable() -> None:
    """WikiSynthesisError can be marked retryable=True."""
    err = WikiSynthesisError("timeout", retryable=True)
    assert err.retryable is True


def test_wiki_chunk_fetch_error_is_retryable() -> None:
    """WikiChunkFetchError is always retryable=True."""
    err = WikiChunkFetchError("db error")
    assert err.code == "KBWKI0002"
    assert err.retryable is True


def test_wiki_file_write_error_is_terminal() -> None:
    """WikiFileWriteError is never retryable (terminal)."""
    err = WikiFileWriteError("disk full")
    assert err.code == "KBWKI0003"
    assert err.retryable is False


def test_wiki_health_check_error_defaults() -> None:
    """WikiHealthCheckError default retryable=False, code=KBWKI0004."""
    err = WikiHealthCheckError("health failed")
    assert err.code == "KBWKI0004"
    assert err.retryable is False


def test_wiki_health_check_error_retryable() -> None:
    """WikiHealthCheckError can be retryable=True for transient DB errors."""
    err = WikiHealthCheckError("DB timeout", retryable=True)
    assert err.retryable is True


def test_wiki_message_parse_error_is_terminal() -> None:
    """WikiMessageParseError is always terminal (retryable=False)."""
    err = WikiMessageParseError("bad json")
    assert err.code == "KBWKI0005"
    assert err.retryable is False
