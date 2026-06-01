"""Backlink registrar — persists file-to-file relationships in PostgreSQL.

Backlinks connect a source file to a derived or referenced target file.
They are used for:
- Transcript ↔ video links (created by ``TranscriptFiler``)
- Wiki synthesis links (created by the wiki-compiler)
- Wikilink links (``[[page]]`` style references between Obsidian notes)
- Concept links (semantic relationships surfaced by the graph-worker)

All inserts are idempotent via ``ON CONFLICT DO NOTHING`` on the
``(source_file_id, target_file_id, link_type)`` unique constraint.
"""
from __future__ import annotations

import structlog
import asyncpg

from app.utils.errors import BacklinkRegistrarError

logger = structlog.get_logger(__name__)

# Valid link_type values — extend this set as new relationship types are introduced.
VALID_LINK_TYPES: frozenset[str] = frozenset({
    "transcript",
    "wiki_synthesis",
    "wikilink",
    "concept",
})


class BacklinkRegistrar:
    """Registers backlinks between files in the ``kms_backlinks`` table.

    Each backlink is a directed edge from ``source_file_id`` to
    ``target_file_id`` labelled with a ``link_type``.  The insert is
    idempotent: re-processing the same pair produces no duplicate rows.

    The registrar accepts a ``db_conn`` on each call (rather than holding
    its own connection) so it can participate in the caller's transaction
    context or use a pooled connection.

    Example::

        registrar = BacklinkRegistrar()
        await registrar.register(
            source_file_id="uuid-of-video-file",
            target_file_id="uuid-of-transcript-md-file",
            user_id="uuid-of-user",
            link_type="transcript",
            metadata={"transcript_path": "/notes/video-transcript.md"},
            db_conn=conn,
        )
    """

    async def register(
        self,
        source_file_id: str,
        target_file_id: str,
        user_id: str,
        link_type: str,
        metadata: dict,
        db_conn: asyncpg.Connection,
    ) -> None:
        """Insert a ``kms_backlinks`` row linking two files.

        Uses ``ON CONFLICT DO NOTHING`` so calling this method multiple times
        with the same ``(source_file_id, target_file_id, link_type)`` triple
        is safe and produces exactly one row.

        Args:
            source_file_id: UUID string of the originating file (e.g. the video).
            target_file_id: UUID string of the derived/linked file (e.g. the transcript).
            user_id: UUID string of the owning user (for access-control filtering).
            link_type: Relationship label.  Must be one of ``VALID_LINK_TYPES``:
                ``"transcript"``, ``"wiki_synthesis"``, ``"wikilink"``, ``"concept"``.
            metadata: Arbitrary JSON-serialisable dict stored alongside the link
                (e.g. ``{"transcript_path": "/notes/..."}``).
            db_conn: Live ``asyncpg.Connection`` or pool-acquired connection.

        Raises:
            BacklinkRegistrarError: If ``link_type`` is unrecognised, or if the
                database INSERT fails for a reason other than a conflict.
        """
        if link_type not in VALID_LINK_TYPES:
            raise BacklinkRegistrarError(
                f"Unknown link_type '{link_type}'. Valid types: {sorted(VALID_LINK_TYPES)}",
                retryable=False,
            )

        log = logger.bind(
            source_file_id=source_file_id,
            target_file_id=target_file_id,
            link_type=link_type,
            user_id=user_id,
        )
        log.info("backlink_register_start")

        try:
            await db_conn.execute(
                """
                INSERT INTO kms_backlinks (
                    id,
                    source_file_id,
                    target_file_id,
                    user_id,
                    link_type,
                    metadata,
                    created_at
                )
                VALUES (
                    gen_random_uuid(),
                    $1::uuid,
                    $2::uuid,
                    $3::uuid,
                    $4,
                    $5::jsonb,
                    NOW()
                )
                ON CONFLICT (source_file_id, target_file_id, link_type) DO NOTHING
                """,
                source_file_id,
                target_file_id,
                user_id,
                link_type,
                # asyncpg does not auto-serialise dicts to JSONB — pass as JSON string.
                __import__("json").dumps(metadata),
            )
            log.info("backlink_register_complete")
        except Exception as exc:
            log.error("backlink_register_failed", error=str(exc))
            raise BacklinkRegistrarError(str(exc)) from exc
