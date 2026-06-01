"""
Tests for ArticleSynthesizer LLM call paths.

Coverage areas:
  - _call_ollama: calls correct endpoint with correct payload
  - _call_openrouter: calls correct endpoint with auth header
  - _call_llm: routes to Ollama when provider='ollama'
  - _call_llm: routes to OpenRouter when provider='openrouter'
  - _call_llm: raises WikiSynthesisError(retryable=True) on timeout
  - _call_llm: raises WikiSynthesisError(retryable=True) on 5xx
  - _call_llm: raises WikiSynthesisError(retryable=False) on 4xx
  - _call_llm: raises WikiSynthesisError(retryable=False) on unexpected error
  - synthesize_concept_article: falls back to template on non-retryable LLM error
  - synthesize_concept_article: re-raises retryable LLM error
"""
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.config import WikiCompilerConfig
from app.errors import WikiSynthesisError
from app.services.article_synthesizer import ArticleSynthesizer
from app.services.chunk_fetcher import ChunkResult


def make_config(provider: str = "ollama") -> WikiCompilerConfig:
    cfg = MagicMock(spec=WikiCompilerConfig)
    cfg.llm_enabled = True
    cfg.llm_provider = provider
    cfg.ollama_base_url = "http://ollama:11434"
    cfg.ollama_model = "llama3.2:3b"
    cfg.openrouter_base_url = "https://openrouter.ai/api/v1"
    cfg.openrouter_api_key = "test-key"
    cfg.openrouter_model = "anthropic/claude-3-haiku"
    cfg.llm_timeout_seconds = 120
    return cfg


def make_chunks(n: int = 2) -> list[ChunkResult]:
    return [
        ChunkResult(
            chunk_id=f"c{i}",
            file_id=f"f{i}",
            content=f"Chunk {i} about RAG.",
            chunk_index=i,
        )
        for i in range(n)
    ]


def make_mock_client(response_json: dict, status_code: int = 200) -> MagicMock:
    """Build a mock httpx.AsyncClient that returns the given JSON."""
    mock_response = MagicMock()
    mock_response.json.return_value = response_json
    mock_response.status_code = status_code
    mock_response.raise_for_status = MagicMock()
    mock_response.text = "error body"

    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    return mock_client


# ────────────────────────────────────────────────────────────────
# _call_ollama
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_call_ollama_uses_correct_endpoint() -> None:
    """_call_ollama POSTs to {ollama_base_url}/api/generate."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    mock_client = make_mock_client({"response": "Generated text."})

    await synth._call_ollama(mock_client, "test prompt")

    mock_client.post.assert_called_once()
    call_url = mock_client.post.call_args[0][0]
    assert call_url == "http://ollama:11434/api/generate"


@pytest.mark.asyncio
async def test_call_ollama_sends_stream_false() -> None:
    """_call_ollama sends stream=False in the payload."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)
    mock_client = make_mock_client({"response": "text"})

    await synth._call_ollama(mock_client, "prompt")

    payload = mock_client.post.call_args[1]["json"]
    assert payload["stream"] is False


@pytest.mark.asyncio
async def test_call_ollama_sends_model() -> None:
    """_call_ollama sends the configured model name."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)
    mock_client = make_mock_client({"response": "text"})

    await synth._call_ollama(mock_client, "prompt")

    payload = mock_client.post.call_args[1]["json"]
    assert payload["model"] == "llama3.2:3b"


@pytest.mark.asyncio
async def test_call_ollama_returns_response_text() -> None:
    """_call_ollama returns the 'response' field from Ollama JSON."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)
    mock_client = make_mock_client({"response": "Hello from Ollama."})

    result = await synth._call_ollama(mock_client, "prompt")
    assert result == "Hello from Ollama."


# ────────────────────────────────────────────────────────────────
# _call_openrouter
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_call_openrouter_uses_correct_endpoint() -> None:
    """_call_openrouter POSTs to {openrouter_base_url}/chat/completions."""
    config = make_config("openrouter")
    synth = ArticleSynthesizer(config)
    mock_client = make_mock_client({
        "choices": [{"message": {"content": "OpenRouter response."}}]
    })

    await synth._call_openrouter(mock_client, "prompt")

    call_url = mock_client.post.call_args[0][0]
    assert call_url == "https://openrouter.ai/api/v1/chat/completions"


@pytest.mark.asyncio
async def test_call_openrouter_sends_auth_header() -> None:
    """_call_openrouter includes Authorization Bearer header."""
    config = make_config("openrouter")
    synth = ArticleSynthesizer(config)
    mock_client = make_mock_client({
        "choices": [{"message": {"content": "text"}}]
    })

    await synth._call_openrouter(mock_client, "prompt")

    headers = mock_client.post.call_args[1]["headers"]
    assert headers["Authorization"] == "Bearer test-key"


@pytest.mark.asyncio
async def test_call_openrouter_returns_message_content() -> None:
    """_call_openrouter returns choices[0].message.content."""
    config = make_config("openrouter")
    synth = ArticleSynthesizer(config)
    mock_client = make_mock_client({
        "choices": [{"message": {"content": "Cloud LLM reply."}}]
    })

    result = await synth._call_openrouter(mock_client, "prompt")
    assert result == "Cloud LLM reply."


# ────────────────────────────────────────────────────────────────
# _call_llm routing and error handling
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_call_llm_routes_to_ollama() -> None:
    """_call_llm calls _call_ollama when provider='ollama'."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    with patch.object(synth, "_call_ollama", new_callable=AsyncMock, return_value="ollama text") as mock_ollama:
        mock_client_instance = AsyncMock()
        mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
        mock_client_instance.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.article_synthesizer.httpx.AsyncClient", return_value=mock_client_instance):
            result = await synth._call_llm("prompt")

    mock_ollama.assert_called_once()
    assert result == "ollama text"


@pytest.mark.asyncio
async def test_call_llm_routes_to_openrouter() -> None:
    """_call_llm calls _call_openrouter when provider='openrouter'."""
    config = make_config("openrouter")
    synth = ArticleSynthesizer(config)

    with patch.object(synth, "_call_openrouter", new_callable=AsyncMock, return_value="cloud text") as mock_or:
        mock_client_instance = AsyncMock()
        mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
        mock_client_instance.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.article_synthesizer.httpx.AsyncClient", return_value=mock_client_instance):
            result = await synth._call_llm("prompt")

    mock_or.assert_called_once()
    assert result == "cloud text"


@pytest.mark.asyncio
async def test_call_llm_raises_retryable_on_timeout() -> None:
    """_call_llm raises WikiSynthesisError(retryable=True) on TimeoutException."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    mock_client_instance = AsyncMock()
    mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
    mock_client_instance.__aexit__ = AsyncMock(return_value=False)
    mock_client_instance.post = AsyncMock(side_effect=httpx.TimeoutException("timed out"))

    with patch("app.services.article_synthesizer.httpx.AsyncClient", return_value=mock_client_instance):
        with pytest.raises(WikiSynthesisError) as exc_info:
            await synth._call_llm("prompt")

    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_call_llm_raises_retryable_on_5xx() -> None:
    """_call_llm raises WikiSynthesisError(retryable=True) on 5xx HTTP error."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    mock_response = MagicMock()
    mock_response.status_code = 503
    mock_response.text = "Service unavailable"
    http_error = httpx.HTTPStatusError("503", request=MagicMock(), response=mock_response)

    mock_client_instance = AsyncMock()
    mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
    mock_client_instance.__aexit__ = AsyncMock(return_value=False)
    mock_client_instance.post = AsyncMock(side_effect=http_error)

    with patch("app.services.article_synthesizer.httpx.AsyncClient", return_value=mock_client_instance):
        with pytest.raises(WikiSynthesisError) as exc_info:
            await synth._call_llm("prompt")

    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_call_llm_raises_terminal_on_4xx() -> None:
    """_call_llm raises WikiSynthesisError(retryable=False) on 4xx HTTP error."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    mock_response = MagicMock()
    mock_response.status_code = 400
    mock_response.text = "Bad request"
    http_error = httpx.HTTPStatusError("400", request=MagicMock(), response=mock_response)

    mock_client_instance = AsyncMock()
    mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
    mock_client_instance.__aexit__ = AsyncMock(return_value=False)
    mock_client_instance.post = AsyncMock(side_effect=http_error)

    with patch("app.services.article_synthesizer.httpx.AsyncClient", return_value=mock_client_instance):
        with pytest.raises(WikiSynthesisError) as exc_info:
            await synth._call_llm("prompt")

    assert exc_info.value.retryable is False


@pytest.mark.asyncio
async def test_call_llm_raises_terminal_on_unexpected_error() -> None:
    """_call_llm raises WikiSynthesisError(retryable=False) on unexpected errors."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    mock_client_instance = AsyncMock()
    mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
    mock_client_instance.__aexit__ = AsyncMock(return_value=False)
    mock_client_instance.post = AsyncMock(side_effect=RuntimeError("unexpected"))

    with patch("app.services.article_synthesizer.httpx.AsyncClient", return_value=mock_client_instance):
        with pytest.raises(WikiSynthesisError) as exc_info:
            await synth._call_llm("prompt")

    assert exc_info.value.retryable is False


# ────────────────────────────────────────────────────────────────
# synthesize_concept_article with LLM enabled
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_synthesize_concept_falls_back_on_non_retryable_error() -> None:
    """synthesize_concept_article falls back to template on non-retryable LLM error."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    # Non-retryable error — should trigger template fallback.
    with patch.object(
        synth, "_call_llm", side_effect=WikiSynthesisError("bad prompt", retryable=False)
    ):
        result = await synth.synthesize_concept_article(
            topic="RAG", chunks=make_chunks(2), existing_article_slugs=[]
        )

    assert result.template_fallback is True


@pytest.mark.asyncio
async def test_synthesize_concept_re_raises_retryable_error() -> None:
    """synthesize_concept_article re-raises WikiSynthesisError when retryable=True."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    with patch.object(
        synth, "_call_llm", side_effect=WikiSynthesisError("timeout", retryable=True)
    ):
        with pytest.raises(WikiSynthesisError) as exc_info:
            await synth.synthesize_concept_article(
                topic="RAG", chunks=make_chunks(2), existing_article_slugs=[]
            )

    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_synthesize_concept_uses_llm_when_enabled() -> None:
    """synthesize_concept_article uses LLM result when LLM enabled and no error."""
    config = make_config("ollama")
    synth = ArticleSynthesizer(config)

    llm_body = (
        "# RAG Pipeline\n\n"
        "This is the LLM-generated body.\n\n"
        "TAGS: rag, search\n"
        "SUMMARY: LLM generated summary."
    )

    with patch.object(synth, "_call_llm", new_callable=AsyncMock, return_value=llm_body):
        result = await synth.synthesize_concept_article(
            topic="RAG Pipeline", chunks=make_chunks(2), existing_article_slugs=[]
        )

    assert result.template_fallback is False
    assert result.summary == "LLM generated summary."
    assert set(result.tags) == {"rag", "search"}
