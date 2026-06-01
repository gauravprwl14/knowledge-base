"""
Tests for telemetry setup and config module.

Coverage areas:
  - configure_telemetry: sets a TracerProvider (no crash, no I/O)
  - get_settings: returns WikiCompilerConfig (lru_cache behaviour)
  - WikiCompilerConfig defaults match expected values
  - WikiCompilerConfig env override works (via env var injection)
"""
from unittest.mock import MagicMock, patch


def test_configure_telemetry_does_not_raise() -> None:
    """configure_telemetry() completes without raising any exception."""
    # Patch out OTLPSpanExporter and AioPikaInstrumentor to avoid
    # trying to connect to a real OTel collector in the test environment.
    with (
        patch("app.telemetry.OTLPSpanExporter") as mock_exporter,
        patch("app.telemetry.AioPikaInstrumentor") as mock_instrumentor,
        patch("app.telemetry.TracerProvider") as mock_provider_cls,
        patch("app.telemetry.trace.set_tracer_provider"),
        patch("app.telemetry.BatchSpanProcessor"),
    ):
        mock_provider = MagicMock()
        mock_provider_cls.return_value = mock_provider
        mock_instrumentor.return_value = MagicMock()

        from app.telemetry import configure_telemetry

        configure_telemetry("test-service")

    # If we got here without an exception, the test passes.
    mock_provider.add_span_processor.assert_called_once()


def test_configure_telemetry_instruments_aio_pika() -> None:
    """configure_telemetry() calls AioPikaInstrumentor().instrument()."""
    with (
        patch("app.telemetry.OTLPSpanExporter"),
        patch("app.telemetry.AioPikaInstrumentor") as mock_instrumentor_cls,
        patch("app.telemetry.TracerProvider") as mock_provider_cls,
        patch("app.telemetry.trace.set_tracer_provider"),
        patch("app.telemetry.BatchSpanProcessor"),
    ):
        mock_provider_cls.return_value = MagicMock()
        mock_instance = MagicMock()
        mock_instrumentor_cls.return_value = mock_instance

        from app.telemetry import configure_telemetry

        configure_telemetry("wiki-compiler")

    mock_instance.instrument.assert_called_once()


def test_wiki_compiler_config_defaults(monkeypatch) -> None:
    """WikiCompilerConfig has correct default values."""
    # Ensure DATABASE_URL is set so the required field doesn't fail.
    monkeypatch.setenv("DATABASE_URL", "postgresql://test/db")
    # Clear LRU cache so monkeypatch takes effect.
    from app.config import get_settings
    get_settings.cache_clear()

    config = get_settings()

    assert config.service_name == "wiki-compiler"
    assert config.wiki_compile_queue == "kms.wiki.compile"
    assert config.wiki_health_queue == "kms.wiki.health"
    assert config.embed_queue == "kms.embed"
    assert config.llm_enabled is False
    assert config.llm_provider == "ollama"
    assert config.wiki_output_path == "wiki/"
    assert config.wiki_3layer_threshold == 50
    assert config.wiki_auto_trigger_threshold == 5
    assert config.prefetch_count == 1

    get_settings.cache_clear()


def test_wiki_compiler_config_env_override(monkeypatch) -> None:
    """Environment variables override WikiCompilerConfig defaults."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://prod/kms")
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("WIKI_OUTPUT_PATH", "/data/wiki/")

    from app.config import get_settings
    get_settings.cache_clear()

    config = get_settings()

    assert config.database_url == "postgresql://prod/kms"
    assert config.llm_enabled is True
    assert config.llm_provider == "openrouter"
    assert config.wiki_output_path == "/data/wiki/"

    get_settings.cache_clear()
