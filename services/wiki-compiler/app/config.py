"""
Configuration for wiki-compiler.

All settings are loaded from environment variables via Pydantic Settings.
Required settings (database_url) raise a ValidationError at startup if absent
— fail fast, never silently.

LLM support is optional: set LLM_ENABLED=true to activate synthesis.
When disabled, the article_synthesizer falls back to a template-based
article built directly from chunk content (no HTTP call required).
"""
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WikiCompilerConfig(BaseSettings):
    """
    Runtime configuration for the wiki-compiler AMQP worker.

    All fields are read from environment variables. Pydantic-settings
    applies case-insensitive matching and respects a local .env file
    (useful in development; ignored if not present).
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # ── Service identity ──────────────────────────────────────────────────────
    service_name: str = Field(default="wiki-compiler", alias="SERVICE_NAME")

    # ── AMQP ─────────────────────────────────────────────────────────────────
    rabbitmq_url: str = Field(
        default="amqp://guest:guest@localhost:5672/",
        alias="RABBITMQ_URL",
    )
    # Queue that triggers article compilation for a topic or all topics.
    wiki_compile_queue: str = Field(default="kms.wiki.compile", alias="WIKI_COMPILE_QUEUE")
    # Queue that triggers a wiki health check run.
    wiki_health_queue: str = Field(default="kms.wiki.health", alias="WIKI_HEALTH_QUEUE")
    # DLX for both wiki queues — failed messages route here.
    wiki_dlx: str = Field(default="kms.wiki.dlx", alias="WIKI_DLX")
    # Retry queue for transient wiki failures (60 s TTL, then re-enqueue).
    wiki_retry_queue: str = Field(default="kms.wiki.retry", alias="WIKI_RETRY_QUEUE")
    # Target queue for newly written wiki articles (consumed by embed-worker).
    embed_queue: str = Field(default="kms.embed", alias="EMBED_QUEUE")

    # ── Database ──────────────────────────────────────────────────────────────
    # Required — no default; startup fails immediately if absent.
    database_url: str = Field(alias="DATABASE_URL")

    # ── Qdrant ────────────────────────────────────────────────────────────────
    qdrant_url: str = Field(default="http://localhost:6333", alias="QDRANT_URL")
    qdrant_collection: str = Field(default="kms_chunks", alias="QDRANT_COLLECTION")

    # ── LLM ──────────────────────────────────────────────────────────────────
    # Master switch — when False, synthesizer uses template-based fallback only.
    llm_enabled: bool = Field(default=False, alias="LLM_ENABLED")
    # "ollama" uses the local Ollama server; "openrouter" uses the cloud API.
    llm_provider: str = Field(default="ollama", alias="LLM_PROVIDER")

    # Ollama settings (used when llm_provider == "ollama")
    ollama_base_url: str = Field(default="http://localhost:11434", alias="OLLAMA_BASE_URL")
    ollama_model: str = Field(default="llama3.2:3b", alias="OLLAMA_MODEL")

    # OpenRouter settings (used when llm_provider == "openrouter")
    openrouter_base_url: str = Field(
        default="https://openrouter.ai/api/v1",
        alias="OPENROUTER_BASE_URL",
    )
    openrouter_api_key: str = Field(default="", alias="OPENROUTER_API_KEY")
    openrouter_model: str = Field(
        default="anthropic/claude-3-haiku",
        alias="OPENROUTER_MODEL",
    )

    # LLM call timeout in seconds. Increase for large context + slow models.
    llm_timeout_seconds: int = Field(default=120, alias="LLM_TIMEOUT_SECONDS")

    # ── Wiki output ───────────────────────────────────────────────────────────
    # Absolute or relative path where wiki .md files are written.
    wiki_output_path: str = Field(default="wiki/", alias="WIKI_OUTPUT_PATH")
    # Once total wiki articles exceed this threshold, CONTEXT.md files are
    # auto-maintained after every write.
    wiki_3layer_threshold: int = Field(default=50, alias="WIKI_3LAYER_THRESHOLD")
    # Minimum number of source files per topic before auto-compile is triggered.
    wiki_auto_trigger_threshold: int = Field(default=5, alias="WIKI_AUTO_TRIGGER_THRESHOLD")

    # ── Observability ─────────────────────────────────────────────────────────
    otel_enabled: bool = Field(default=False, alias="OTEL_ENABLED")
    otel_endpoint: str = Field(
        default="http://localhost:4317",
        alias="OTEL_EXPORTER_OTLP_ENDPOINT",
    )

    # ── Worker ────────────────────────────────────────────────────────────────
    # Keep low (1-2) unless the LLM is fast and the output path is on NVMe.
    prefetch_count: int = Field(default=1, alias="WIKI_PREFETCH_COUNT")


@lru_cache
def get_settings() -> WikiCompilerConfig:
    """
    Return the cached singleton configuration instance.

    The @lru_cache ensures environment variables are read only once at startup,
    making it safe to call get_settings() from multiple modules without
    repeating I/O or triggering extra validation.

    Returns:
        WikiCompilerConfig: Validated, immutable configuration object.
    """
    return WikiCompilerConfig()
