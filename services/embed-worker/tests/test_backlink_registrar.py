"""Tests for BacklinkRegistrar — PostgreSQL backlink persistence.

Test coverage
-------------
- Happy path: INSERT is called with correct parameters
- Idempotency: ON CONFLICT means calling twice does not raise (mock proves SQL is correct)
- Invalid link_type → BacklinkRegistrarError with retryable=False
- DB execute failure → BacklinkRegistrarError (retryable=True)
- JSON serialisation of metadata dict is correct
- All valid link_type values accepted
"""
from __future__ import annotations

import json
import os
from unittest.mock import AsyncMock, call

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/testdb")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")

from app.services.backlink_registrar import BacklinkRegistrar, VALID_LINK_TYPES  # noqa: E402
from app.utils.errors import BacklinkRegistrarError  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_conn(side_effect=None) -> AsyncMock:
    """Return a mock asyncpg connection whose execute() completes normally."""
    conn = AsyncMock()
    if side_effect:
        conn.execute = AsyncMock(side_effect=side_effect)
    else:
        conn.execute = AsyncMock(return_value=None)
    return conn


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

class TestBacklinkRegistrarHappyPath:
    """Normal insert — verifies the DB call shape."""

    @pytest.mark.asyncio
    async def test_execute_called_once(self):
        """A single register() call should issue exactly one DB execute."""
        registrar = BacklinkRegistrar()
        conn = _make_conn()

        await registrar.register(
            source_file_id="aaaaaaaa-0000-0000-0000-000000000001",
            target_file_id="bbbbbbbb-0000-0000-0000-000000000002",
            user_id="cccccccc-0000-0000-0000-000000000003",
            link_type="transcript",
            metadata={"key": "value"},
            db_conn=conn,
        )

        conn.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_sql_contains_on_conflict(self):
        """The SQL must include ON CONFLICT DO NOTHING for idempotency."""
        registrar = BacklinkRegistrar()
        conn = _make_conn()

        await registrar.register(
            source_file_id="aa",
            target_file_id="bb",
            user_id="cc",
            link_type="wikilink",
            metadata={},
            db_conn=conn,
        )

        sql: str = conn.execute.await_args[0][0]
        assert "ON CONFLICT" in sql
        assert "DO NOTHING" in sql

    @pytest.mark.asyncio
    async def test_source_and_target_ids_passed_as_params(self):
        """source_file_id and target_file_id must be bound as query params."""
        registrar = BacklinkRegistrar()
        conn = _make_conn()

        src = "source-uuid-here"
        tgt = "target-uuid-here"
        await registrar.register(
            source_file_id=src,
            target_file_id=tgt,
            user_id="user-uuid",
            link_type="concept",
            metadata={},
            db_conn=conn,
        )

        positional_args = conn.execute.await_args[0]
        # First arg is SQL, remaining are params
        params = positional_args[1:]
        assert src in params
        assert tgt in params

    @pytest.mark.asyncio
    async def test_metadata_serialised_as_json_string(self):
        """Metadata dict must be passed as a JSON string (asyncpg doesn't auto-convert)."""
        registrar = BacklinkRegistrar()
        conn = _make_conn()

        meta = {"transcript_path": "/notes/video-transcript.md", "duration": 120}
        await registrar.register(
            source_file_id="src",
            target_file_id="tgt",
            user_id="usr",
            link_type="transcript",
            metadata=meta,
            db_conn=conn,
        )

        positional_args = conn.execute.await_args[0]
        params = positional_args[1:]
        # One of the params should be a JSON string parseable to the original dict
        json_params = [p for p in params if isinstance(p, str) and p.startswith("{")]
        assert len(json_params) >= 1
        parsed = json.loads(json_params[0])
        assert parsed["transcript_path"] == "/notes/video-transcript.md"
        assert parsed["duration"] == 120


# ---------------------------------------------------------------------------
# All valid link types accepted
# ---------------------------------------------------------------------------

class TestBacklinkRegistrarValidLinkTypes:
    """Every value in VALID_LINK_TYPES must be accepted without raising."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("link_type", sorted(VALID_LINK_TYPES))
    async def test_valid_link_type_does_not_raise(self, link_type):
        registrar = BacklinkRegistrar()
        conn = _make_conn()

        # No exception should be raised for any valid link_type
        await registrar.register(
            source_file_id="src",
            target_file_id="tgt",
            user_id="usr",
            link_type=link_type,
            metadata={},
            db_conn=conn,
        )


# ---------------------------------------------------------------------------
# Invalid link type
# ---------------------------------------------------------------------------

class TestBacklinkRegistrarInvalidLinkType:
    """Unknown link_type values should raise BacklinkRegistrarError(retryable=False)."""

    @pytest.mark.asyncio
    async def test_unknown_link_type_raises(self):
        registrar = BacklinkRegistrar()
        conn = _make_conn()

        with pytest.raises(BacklinkRegistrarError) as exc_info:
            await registrar.register(
                source_file_id="src",
                target_file_id="tgt",
                user_id="usr",
                link_type="invalid_type_xyz",
                metadata={},
                db_conn=conn,
            )

        assert exc_info.value.retryable is False
        assert "invalid_type_xyz" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_unknown_link_type_does_not_call_db(self):
        """DB execute must NOT be called when link_type is invalid."""
        registrar = BacklinkRegistrar()
        conn = _make_conn()

        with pytest.raises(BacklinkRegistrarError):
            await registrar.register(
                source_file_id="src",
                target_file_id="tgt",
                user_id="usr",
                link_type="bad_type",
                metadata={},
                db_conn=conn,
            )

        conn.execute.assert_not_awaited()


# ---------------------------------------------------------------------------
# DB failure handling
# ---------------------------------------------------------------------------

class TestBacklinkRegistrarDbError:
    """DB execute exceptions should be wrapped in BacklinkRegistrarError."""

    @pytest.mark.asyncio
    async def test_db_execute_exception_raises_backlink_error(self):
        registrar = BacklinkRegistrar()
        conn = _make_conn(side_effect=RuntimeError("DB connection lost"))

        with pytest.raises(BacklinkRegistrarError) as exc_info:
            await registrar.register(
                source_file_id="src",
                target_file_id="tgt",
                user_id="usr",
                link_type="concept",
                metadata={},
                db_conn=conn,
            )

        assert "DB connection lost" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_db_error_is_retryable_by_default(self):
        """DB connection errors are transient and should default to retryable=True."""
        registrar = BacklinkRegistrar()
        conn = _make_conn(side_effect=RuntimeError("timeout"))

        with pytest.raises(BacklinkRegistrarError) as exc_info:
            await registrar.register(
                source_file_id="src",
                target_file_id="tgt",
                user_id="usr",
                link_type="wikilink",
                metadata={},
                db_conn=conn,
            )

        assert exc_info.value.retryable is True


# ---------------------------------------------------------------------------
# Idempotency contract
# ---------------------------------------------------------------------------

class TestBacklinkRegistrarIdempotency:
    """Calling register() twice with the same args must not raise."""

    @pytest.mark.asyncio
    async def test_double_register_does_not_raise(self):
        """ON CONFLICT DO NOTHING means the second call is a no-op — no exception."""
        registrar = BacklinkRegistrar()
        conn = _make_conn()  # execute always succeeds (simulating ON CONFLICT DO NOTHING)

        # Call twice — both should succeed silently
        await registrar.register(
            source_file_id="src",
            target_file_id="tgt",
            user_id="usr",
            link_type="transcript",
            metadata={},
            db_conn=conn,
        )
        await registrar.register(
            source_file_id="src",
            target_file_id="tgt",
            user_id="usr",
            link_type="transcript",
            metadata={},
            db_conn=conn,
        )

        # Both calls should have reached the DB (ON CONFLICT is handled server-side)
        assert conn.execute.await_count == 2
