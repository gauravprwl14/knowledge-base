"""
Phase 0 — RED test documenting P0-1: dedup-worker does not call kms-api when a
duplicate is detected.

STATUS: ❌ EXPECTED TO FAIL until Phase 1 Task 1.1 is complete.

Root cause: `_notify_duplicate_stub()` in dedup_handler.py (line 209) only logs
the would-be payload. It never makes an HTTP request to kms-api. Duplicate files
are detected but the kms-api database is never updated.

Fix (Phase 1 Task 1.1):
  - kms-api: expose PATCH /api/v1/files/{id}/duplicate
  - dedup-worker: replace stub with real aiohttp PATCH call
  - Regression test: this file must go GREEN after the fix

These tests serve as the acceptance criteria for Phase 1 Task 1.1.
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.handlers.dedup_handler import DedupHandler
from app.models.messages import DedupCheckMessage


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_message(overrides: dict | None = None) -> DedupCheckMessage:
    """Build a minimal valid DedupCheckMessage."""
    data = {
        "file_id": "file-abc-001",
        "user_id": "user-001",
        "checksum_sha256": "a" * 64,
        "source_id": "src-001",
        "file_size_bytes": 2048,
        "file_name": "report.pdf",
    }
    if overrides:
        data.update(overrides)
    return DedupCheckMessage(**data)


def _amqp_msg(job: DedupCheckMessage) -> MagicMock:
    """Wrap a DedupCheckMessage in a mock aio_pika IncomingMessage."""
    msg = MagicMock()
    msg.body = job.model_dump_json().encode()
    msg.ack = AsyncMock()
    msg.nack = AsyncMock()
    msg.reject = AsyncMock()
    return msg


def _make_handler() -> DedupHandler:
    """Create a DedupHandler with fully mocked dependencies."""
    channel = MagicMock()

    redis_client = AsyncMock()
    # Simulate Redis returning an existing file_id → duplicate detected
    redis_client.get = AsyncMock(return_value=b"file-original-001")
    redis_client.set = AsyncMock(return_value=True)

    conn_mock = AsyncMock()
    conn_mock.execute = AsyncMock(return_value=None)
    db_pool = MagicMock()
    db_pool.acquire = MagicMock(
        return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=conn_mock),
            __aexit__=AsyncMock(return_value=False),
        )
    )

    return DedupHandler(channel, redis_client, db_pool)


# ---------------------------------------------------------------------------
# P0-1 Regression tests — these FAIL until Phase 1 Task 1.1 is done
# ---------------------------------------------------------------------------


class TestP0DedupWebhookNotCalled:
    """Documents that _notify_duplicate_stub makes NO HTTP call (P0-1 stub).

    Each test here MUST FAIL until Phase 1 Task 1.1 replaces the stub with a
    real HTTP PATCH to /api/v1/files/{id}/duplicate.
    """

    async def test_kms_api_patch_called_when_duplicate_detected(self):
        """FAIL EXPECTED: handler must call PATCH /api/v1/files/{id}/duplicate.

        When a duplicate is detected, the handler should make an HTTP PATCH
        request to kms-api so the file record is marked as a duplicate.
        Currently the stub only logs and makes no HTTP call.
        """
        handler = _make_handler()
        job = _make_message()
        amqp_msg = _amqp_msg(job)

        # Patch the HTTP client that SHOULD be called (aiohttp or httpx)
        # We use a broad catch: if any HTTP call is attempted, the mock captures it.
        http_patch_called = {"called": False, "url": None, "payload": None}

        async def capture_patch(url, **kwargs):
            http_patch_called["called"] = True
            http_patch_called["url"] = url
            http_patch_called["payload"] = kwargs.get("json")
            mock_response = AsyncMock()
            mock_response.status = 200
            mock_response.__aenter__ = AsyncMock(return_value=mock_response)
            mock_response.__aexit__ = AsyncMock(return_value=False)
            return mock_response

        # Try to intercept any HTTP library that might be used
        with (
            patch("aiohttp.ClientSession.patch", side_effect=capture_patch),
            patch("httpx.AsyncClient.patch", side_effect=capture_patch),
        ):
            await handler.handle(amqp_msg)

        # ❌ THIS ASSERTION FAILS — stub makes no HTTP call
        assert http_patch_called["called"], (
            "P0-1 STUB: DedupHandler._notify_duplicate_stub() did not call "
            "PATCH /api/v1/files/{id}/duplicate. Fix in Phase 1 Task 1.1."
        )

    async def test_kms_api_patch_url_contains_file_id(self):
        """FAIL EXPECTED: PATCH URL must include the duplicate file_id."""
        handler = _make_handler()
        job = _make_message({"file_id": "file-to-mark-duplicate"})
        amqp_msg = _amqp_msg(job)

        captured_url = {}

        async def capture_patch(url, **kwargs):
            captured_url["url"] = str(url)
            mock_response = AsyncMock()
            mock_response.status = 200
            mock_response.__aenter__ = AsyncMock(return_value=mock_response)
            mock_response.__aexit__ = AsyncMock(return_value=False)
            return mock_response

        with (
            patch("aiohttp.ClientSession.patch", side_effect=capture_patch),
            patch("httpx.AsyncClient.patch", side_effect=capture_patch),
        ):
            await handler.handle(amqp_msg)

        # ❌ FAILS — no URL was captured because no HTTP call was made
        assert "file-to-mark-duplicate" in captured_url.get("url", ""), (
            "P0-1 STUB: PATCH URL must contain the file_id of the duplicate."
        )

    async def test_kms_api_patch_payload_contains_duplicate_of(self):
        """FAIL EXPECTED: PATCH body must include duplicate_of field."""
        handler = _make_handler()
        job = _make_message()
        amqp_msg = _amqp_msg(job)

        captured_payload = {}

        async def capture_patch(url, **kwargs):
            captured_payload["json"] = kwargs.get("json", {})
            mock_response = AsyncMock()
            mock_response.status = 200
            mock_response.__aenter__ = AsyncMock(return_value=mock_response)
            mock_response.__aexit__ = AsyncMock(return_value=False)
            return mock_response

        with (
            patch("aiohttp.ClientSession.patch", side_effect=capture_patch),
            patch("httpx.AsyncClient.patch", side_effect=capture_patch),
        ):
            await handler.handle(amqp_msg)

        # ❌ FAILS — no payload was captured
        assert "duplicate_of" in captured_payload.get("json", {}), (
            "P0-1 STUB: PATCH body must contain 'duplicate_of' field with original file_id."
        )

    async def test_message_acked_after_successful_notification(self):
        """PASS NOW (stub acks regardless) — must still pass after real fix."""
        handler = _make_handler()
        job = _make_message()
        amqp_msg = _amqp_msg(job)

        with (
            patch("aiohttp.ClientSession.patch", new_callable=AsyncMock),
            patch("httpx.AsyncClient.patch", new_callable=AsyncMock),
        ):
            await handler.handle(amqp_msg)

        # ✅ This passes now and must continue to pass after fix
        amqp_msg.ack.assert_awaited_once()
        amqp_msg.nack.assert_not_awaited()


# ---------------------------------------------------------------------------
# Existing behavior tests — these PASS now and must stay green
# ---------------------------------------------------------------------------


class TestDedupWorkingBehavior:
    """Existing dedup logic that works correctly and must not regress."""

    async def test_new_file_stored_in_redis_cache(self):
        """Cache miss path: new file hash is stored in Redis."""
        handler = _make_handler()
        # Override Redis to simulate cache miss (no duplicate)
        handler._redis.get = AsyncMock(return_value=None)

        job = _make_message()
        amqp_msg = _amqp_msg(job)

        await handler.handle(amqp_msg)

        # Verify cache was written
        handler._redis.set.assert_awaited_once()
        call_args = handler._redis.set.await_args
        cache_key = call_args[0][0]
        assert job.checksum_sha256 in cache_key, "Cache key must contain the checksum"
        assert call_args[0][1] == job.file_id, "Cache value must be the file_id"

    async def test_malformed_message_is_rejected(self):
        """Invalid JSON body is dead-lettered (reject, no requeue)."""
        handler = _make_handler()

        bad_msg = MagicMock()
        bad_msg.body = b"not valid json {{"
        bad_msg.ack = AsyncMock()
        bad_msg.nack = AsyncMock()
        bad_msg.reject = AsyncMock()

        await handler.handle(bad_msg)

        bad_msg.reject.assert_awaited_once_with(requeue=False)
        bad_msg.ack.assert_not_awaited()

    async def test_redis_error_causes_nack_with_requeue(self):
        """Redis failure is retryable — message is nacked with requeue=True."""
        handler = _make_handler()
        handler._redis.get = AsyncMock(side_effect=Exception("Redis connection lost"))

        job = _make_message()
        amqp_msg = _amqp_msg(job)

        await handler.handle(amqp_msg)

        amqp_msg.nack.assert_awaited_once_with(requeue=True)
        amqp_msg.ack.assert_not_awaited()
