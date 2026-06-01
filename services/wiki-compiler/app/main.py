"""
wiki-compiler entry point.

Startup sequence:
  1. Load settings (fail fast if DATABASE_URL is missing).
  2. Configure OTel telemetry BEFORE any service imports (mandatory pattern).
  3. Import WikiHandler and asyncpg after telemetry to ensure all spans are captured.
  4. Expose a minimal FastAPI app with /health and /health/ready endpoints.
  5. Launch the WikiHandler as a background asyncio task via FastAPI lifespan.
  6. On shutdown (SIGTERM/SIGINT), cancel the worker task and close DB pool.

Pattern mirrors embed-worker/app/main.py exactly.
"""
import asyncio
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.telemetry import configure_telemetry

# Load settings and configure OTel BEFORE any service/handler imports.
# This is the mandatory OTel pattern from CLAUDE.md.
settings = get_settings()
configure_telemetry(settings.service_name)

# These imports MUST come after configure_telemetry() so aio-pika auto-
# instrumentation is active when the handler sets up AMQP connections.
import asyncpg  # noqa: E402 — must be after configure_telemetry

from app.wiki_handler import WikiHandler  # noqa: E402 — must be after configure_telemetry

logger = structlog.get_logger(__name__)

# Module-level references so /health/ready can inspect them.
_worker_task: asyncio.Task | None = None
_db_pool: asyncpg.Pool | None = None


def _on_worker_done(task: asyncio.Task) -> None:
    """
    Log unhandled exceptions from the worker task immediately.

    Attached as a done-callback to the worker asyncio.Task. Without this,
    a crash inside WikiHandler.start() would be silently swallowed inside
    the Task object until it was explicitly awaited.

    Args:
        task: The completed worker asyncio.Task.
    """
    if task.cancelled():
        logger.warning("wiki_compiler.worker_cancelled")
        return
    exc = task.exception()
    if exc is not None:
        logger.error(
            "wiki_compiler.worker_crashed",
            error=str(exc),
            error_type=type(exc).__name__,
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan context manager.

    Starts the WikiHandler worker task on startup and cleanly shuts it
    down when the process receives SIGTERM or the FastAPI app stops.

    Yields:
        None — control passes to FastAPI's request loop.
    """
    global _worker_task, _db_pool

    # Create asyncpg connection pool.
    _db_pool = await asyncpg.create_pool(settings.database_url, min_size=2, max_size=10)

    handler = WikiHandler(config=settings, db_pool=_db_pool)
    _worker_task = asyncio.create_task(handler.start())
    _worker_task.add_done_callback(_on_worker_done)

    # Wait up to 10 s to confirm the worker connected (task stays alive = success).
    # TimeoutError means the task is still running — that is the happy path.
    try:
        await asyncio.wait_for(asyncio.shield(_worker_task), timeout=10.0)
    except asyncio.TimeoutError:
        pass  # Normal — worker is alive and blocking on AMQP consume loop.
    except Exception as exc:
        logger.error("wiki_compiler.worker_startup_failed", error=str(exc))
        raise RuntimeError(f"WikiHandler startup failed: {exc}") from exc

    logger.info(
        "wiki_compiler.started",
        service=settings.service_name,
        compile_queue=settings.wiki_compile_queue,
        health_queue=settings.wiki_health_queue,
    )

    yield  # FastAPI handles requests here.

    # Shutdown — cancel the worker task and wait for it to finish.
    if _worker_task:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass

    if _db_pool:
        await _db_pool.close()

    logger.info("wiki_compiler.stopped")


app = FastAPI(
    title="KMS Wiki Compiler",
    version="1.0.0",
    description="AMQP consumer: synthesises wiki articles from indexed kms_chunks.",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    """Basic liveness probe. Returns 200 as long as the process is running."""
    return JSONResponse({"status": "healthy", "service": settings.service_name})


@app.get("/health/ready")
async def ready():
    """
    Readiness probe. Returns 200 only when the worker task is alive.

    Returns 503 if the worker task has crashed or not yet started.
    Used by Docker healthcheck and Kubernetes readiness probe.
    """
    alive = _worker_task is not None and not _worker_task.done()
    return JSONResponse(
        {"status": "ready" if alive else "not_ready"},
        status_code=200 if alive else 503,
    )
