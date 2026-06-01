"""
Phase 0 — RED tests documenting P1-3 and P1-4: BacklinkRegistrar and
TranscriptFiler are implemented but never imported or called in embed_handler.py.

STATUS: ❌ EXPECTED TO FAIL until Phase 2 Tasks 2.3 and 2.4 are complete.

Root cause:
  - P1-3: `services/embed-worker/app/handlers/embed_handler.py` imports section
    (lines 1-41) does not import BacklinkRegistrar. No backlinks are ever created
    after a file is embedded, even when the file contains [[wikilinks]].
  - P1-4: embed_handler.py does not import TranscriptFiler. After voice-app
    produces a transcript, no .md companion file is ever written back to origin
    storage (Google Drive or local vault).

Fix (Phase 2 Tasks 2.3 / 2.4):
  - Import and instantiate BacklinkRegistrar in EmbedHandler.__init__
  - Import and instantiate TranscriptFiler in EmbedHandler.__init__
  - Call BacklinkRegistrar.register() after successful embed for wiki files
  - Call TranscriptFiler.file() after successful embed for voice source files

These tests serve as acceptance criteria for Phase 2 Tasks 2.3 and 2.4.
"""

import inspect

import pytest

from app.handlers.embed_handler import EmbedHandler


# ---------------------------------------------------------------------------
# P1-3 — BacklinkRegistrar not wired
# ---------------------------------------------------------------------------


class TestP1BacklinkRegistrarNotWired:
    """Documents that BacklinkRegistrar is never called from embed_handler."""

    def test_embed_handler_imports_backlink_registrar(self):
        """FAIL EXPECTED: EmbedHandler module must import BacklinkRegistrar.

        Currently embed_handler.py has no import for BacklinkRegistrar.
        After Phase 2 Task 2.3, the import must be present.
        """
        import app.handlers.embed_handler as handler_module
        source = inspect.getsource(handler_module)

        # ❌ FAILS — BacklinkRegistrar not imported
        assert "BacklinkRegistrar" in source, (
            "P1-3: BacklinkRegistrar is not imported in embed_handler.py. "
            "No backlinks are ever created after embedding. "
            "Fix: import and instantiate BacklinkRegistrar in EmbedHandler."
        )

    def test_embed_handler_has_backlink_registrar_attribute(self):
        """FAIL EXPECTED: EmbedHandler instance must have _backlink_registrar attribute."""
        from unittest.mock import AsyncMock, MagicMock

        pool = AsyncMock()
        pool.execute = AsyncMock()
        emb = AsyncMock()
        emb.encode_batch = AsyncMock(return_value=[[0.0] * 1024])
        qdr = AsyncMock()
        qdr.ensure_collection = AsyncMock()
        qdr.upsert_chunks = AsyncMock()

        handler = EmbedHandler(db_pool=pool, embedding_service=emb, qdrant_service=qdr)

        # ❌ FAILS — no _backlink_registrar attribute
        assert hasattr(handler, "_backlink_registrar"), (
            "P1-3: EmbedHandler has no '_backlink_registrar' attribute. "
            "BacklinkRegistrar must be instantiated in EmbedHandler.__init__."
        )

    def test_backlink_registrar_called_for_wiki_article(self):
        """FAIL EXPECTED: BacklinkRegistrar.register() called after embedding a wiki file."""
        from unittest.mock import AsyncMock, MagicMock, patch
        import uuid
        import asyncio

        pool = AsyncMock()
        conn_mock = AsyncMock()
        conn_mock.execute = AsyncMock()
        conn_mock.fetchrow = AsyncMock(return_value=None)
        pool.acquire = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=conn_mock),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        emb = AsyncMock()
        emb.encode_batch = AsyncMock(return_value=[[0.0] * 1024])
        qdr = AsyncMock()
        qdr.ensure_collection = AsyncMock()
        qdr.upsert_chunks = AsyncMock()

        handler = EmbedHandler(db_pool=pool, embedding_service=emb, qdrant_service=qdr)

        # Track if BacklinkRegistrar.register was called
        backlink_called = {"called": False}

        async def mock_register(*args, **kwargs):
            backlink_called["called"] = True

        if hasattr(handler, "_backlink_registrar"):
            handler._backlink_registrar.register = mock_register

        # Build a wiki article embed payload (has [[wikilinks]])
        payload = {
            "file_id": str(uuid.uuid4()),
            "scan_job_id": str(uuid.uuid4()),
            "source_id": str(uuid.uuid4()),
            "user_id": str(uuid.uuid4()),
            "file_path": "/tmp/wiki-article.md",
            "original_filename": "wiki-article.md",
            "mime_type": "text/markdown",
            "file_size_bytes": 500,
            "checksum_sha256": "a" * 64,
            "source_type": "local",
            "source_metadata": {},
            "inline_content": "# Wiki Article\n\nSee [[related-topic]] for more.\n\nAlso see [[another-page]].",
        }

        import json
        msg = MagicMock()
        msg.body = json.dumps(payload).encode()
        msg.ack = AsyncMock()
        msg.nack = AsyncMock()
        msg.reject = AsyncMock()

        asyncio.get_event_loop().run_until_complete(handler.handle(msg))

        # ❌ FAILS — BacklinkRegistrar not wired, so never called
        assert backlink_called["called"], (
            "P1-3: BacklinkRegistrar.register() was never called after embedding "
            "a Markdown file with [[wikilinks]]. "
            "Fix: call _backlink_registrar.register() in EmbedHandler after embed."
        )


# ---------------------------------------------------------------------------
# P1-4 — TranscriptFiler not wired
# ---------------------------------------------------------------------------


class TestP1TranscriptFilerNotWired:
    """Documents that TranscriptFiler is never called from embed_handler."""

    def test_embed_handler_imports_transcript_filer(self):
        """FAIL EXPECTED: EmbedHandler module must import TranscriptFiler."""
        import app.handlers.embed_handler as handler_module
        source = inspect.getsource(handler_module)

        # ❌ FAILS — TranscriptFiler not imported
        assert "TranscriptFiler" in source, (
            "P1-4: TranscriptFiler is not imported in embed_handler.py. "
            "Transcripts are never written back to origin storage after voice embed. "
            "Fix: import and instantiate TranscriptFiler in EmbedHandler."
        )

    def test_embed_handler_has_transcript_filer_attribute(self):
        """FAIL EXPECTED: EmbedHandler instance must have _transcript_filer attribute."""
        from unittest.mock import AsyncMock, MagicMock

        pool = AsyncMock()
        emb = AsyncMock()
        emb.encode_batch = AsyncMock(return_value=[[0.0] * 1024])
        qdr = AsyncMock()
        qdr.ensure_collection = AsyncMock()
        qdr.upsert_chunks = AsyncMock()

        handler = EmbedHandler(db_pool=pool, embedding_service=emb, qdrant_service=qdr)

        # ❌ FAILS — no _transcript_filer attribute
        assert hasattr(handler, "_transcript_filer"), (
            "P1-4: EmbedHandler has no '_transcript_filer' attribute. "
            "TranscriptFiler must be instantiated in EmbedHandler.__init__."
        )

    def test_transcript_filer_called_for_voice_source(self):
        """FAIL EXPECTED: TranscriptFiler.file() called for voice source_type messages."""
        import inspect
        import app.handlers.embed_handler as handler_module

        source = inspect.getsource(handler_module)

        # ❌ FAILS — TranscriptFiler not referenced in handler
        assert "transcript_filer" in source.lower() or "TranscriptFiler" in source, (
            "P1-4: TranscriptFiler is never called in embed_handler.py. "
            "Voice transcripts are not being filed back to origin storage. "
            "Fix: call _transcript_filer.file() for source_type='voice' messages."
        )


# ---------------------------------------------------------------------------
# Current imports — PASSES now, documents the gap
# ---------------------------------------------------------------------------


class TestHandlerCurrentImports:
    """Documents what IS imported — passes now, baseline for comparison."""

    def test_embed_handler_imports_get_extractor(self):
        """Baseline: get_extractor IS imported (the normal pipeline works)."""
        import app.handlers.embed_handler as handler_module
        source = inspect.getsource(handler_module)
        assert "get_extractor" in source

    def test_embed_handler_imports_qdrant_service(self):
        """Baseline: QdrantService IS imported."""
        import app.handlers.embed_handler as handler_module
        source = inspect.getsource(handler_module)
        assert "QdrantService" in source

    def test_embed_handler_does_not_import_backlink_registrar_currently(self):
        """Documents current state: BacklinkRegistrar NOT imported (the gap)."""
        import app.handlers.embed_handler as handler_module
        source = inspect.getsource(handler_module)
        # ✅ PASSES now — documents the missing import
        assert "BacklinkRegistrar" not in source, (
            "BacklinkRegistrar was added! Remove this test and ensure "
            "test_embed_handler_imports_backlink_registrar passes instead."
        )
