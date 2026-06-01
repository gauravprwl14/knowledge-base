"""
ChunkFetcher — reads already-indexed kms_chunks from PostgreSQL.

The wiki-compiler is a SYNTHESIS layer, not an ingest layer. It never
re-scans or re-embeds files. Instead it reads kms_chunks rows that were
written by embed-worker and uses their content as input to the LLM.

Two retrieval strategies are supported:
  1. Topic-based: full-text search on chunk content using PostgreSQL FTS
     (plainto_tsquery + ts_rank) to find the most relevant chunks for a topic.
  2. File-based: direct look-up of all chunks belonging to specific file IDs.

A third utility method returns topic counts by grouping files on their
parent directory name as a coarse topic proxy.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import asyncpg
import structlog

from app.errors import WikiChunkFetchError

logger = structlog.get_logger(__name__)


@dataclass
class ChunkResult:
    """
    A single kms_chunks row returned by a fetch query.

    Attributes:
        chunk_id: UUID primary key of the kms_chunks row.
        file_id: UUID of the parent kms_files row.
        content: Plain-text chunk content (used as LLM context).
        chunk_index: Zero-based position of this chunk within the file.
        metadata: Arbitrary JSONB metadata stored alongside the chunk.
    """

    chunk_id: str
    file_id: str
    content: str
    chunk_index: int
    metadata: dict = field(default_factory=dict)


@dataclass
class TopicCount:
    """
    Aggregated count of source files grouped by inferred topic.

    Attributes:
        topic: Inferred topic name (parent directory name of the source path).
        file_count: Number of distinct kms_files rows in this topic group.
    """

    topic: str
    file_count: int


class ChunkFetcher:
    """
    Retrieves relevant kms_chunks from PostgreSQL for wiki synthesis.

    Does NOT re-ingest files — reads what's already indexed by embed-worker.
    All queries are read-only SELECT statements against kms_chunks and kms_files.

    Args:
        db_pool: asyncpg connection pool to the KMS PostgreSQL database.
    """

    def __init__(self, db_pool: asyncpg.Pool) -> None:
        self._pool = db_pool

    async def fetch_chunks_for_topic(
        self,
        topic: str,
        user_id: str,
        limit: int = 50,
    ) -> list[ChunkResult]:
        """
        Fetch the most relevant kms_chunks for a given topic using PostgreSQL FTS.

        Uses plainto_tsquery + ts_rank on the content column to rank chunks by
        relevance to the topic string. Only returns chunks belonging to files
        owned by the requesting user.

        Strategy:
          1. Build a tsquery from the topic string (plainto_tsquery handles
             multi-word inputs and stop-words safely).
          2. Join kms_chunks → kms_files to apply user_id ownership check.
          3. Rank by ts_rank and return the top `limit` rows.

        Args:
            topic: Natural-language topic to search for (e.g. "RAG pipeline").
            user_id: UUID of the user who owns the knowledge base.
            limit: Maximum number of chunks to return. Default 50.

        Returns:
            List of ChunkResult objects ordered by descending FTS relevance.

        Raises:
            WikiChunkFetchError: If the database query fails.
        """
        log = logger.bind(topic=topic, user_id=user_id, limit=limit)
        log.info("chunk_fetcher.topic_fetch_started")

        sql = """
            SELECT
                c.id::text        AS chunk_id,
                c.file_id::text   AS file_id,
                c.content         AS content,
                c.chunk_index     AS chunk_index,
                COALESCE(c.metadata, '{}'::jsonb) AS metadata,
                ts_rank(
                    to_tsvector('english', c.content),
                    plainto_tsquery('english', $1)
                )                 AS rank
            FROM kms_chunks c
            INNER JOIN kms_files f ON f.id = c.file_id
            WHERE f.user_id = $2::uuid
              AND to_tsvector('english', c.content) @@ plainto_tsquery('english', $1)
            ORDER BY rank DESC
            LIMIT $3
        """

        try:
            # asyncio.to_thread is not used here because asyncpg is natively
            # async and non-blocking. CPU work is minimal (pure network I/O).
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(sql, topic, user_id, limit)
        except Exception as exc:
            log.error(
                "chunk_fetcher.topic_fetch_failed",
                error=str(exc),
            )
            raise WikiChunkFetchError(
                f"PostgreSQL FTS query failed for topic '{topic}': {exc}"
            ) from exc

        results = [
            ChunkResult(
                chunk_id=row["chunk_id"],
                file_id=row["file_id"],
                content=row["content"],
                chunk_index=row["chunk_index"],
                metadata=dict(row["metadata"]) if row["metadata"] else {},
            )
            for row in rows
        ]

        log.info(
            "chunk_fetcher.topic_fetch_completed",
            chunks_returned=len(results),
        )
        return results

    async def fetch_chunks_for_files(
        self,
        file_ids: list[str],
        user_id: str,
    ) -> list[ChunkResult]:
        """
        Fetch all kms_chunks belonging to the specified file UUIDs.

        Used when synthesizing a 'summary' wiki article for specific files
        (e.g. a long PDF where the user wants a dedicated wiki page).
        The ownership check ensures cross-user data is never exposed.

        Args:
            file_ids: List of kms_files UUID strings to retrieve chunks for.
            user_id: UUID of the user who owns the files.

        Returns:
            List of ChunkResult objects ordered by file_id, then chunk_index.

        Raises:
            WikiChunkFetchError: If the database query fails.
        """
        if not file_ids:
            logger.info(
                "chunk_fetcher.file_fetch_skipped",
                reason="empty file_ids list",
                user_id=user_id,
            )
            return []

        log = logger.bind(file_count=len(file_ids), user_id=user_id)
        log.info("chunk_fetcher.file_fetch_started")

        sql = """
            SELECT
                c.id::text        AS chunk_id,
                c.file_id::text   AS file_id,
                c.content         AS content,
                c.chunk_index     AS chunk_index,
                COALESCE(c.metadata, '{}'::jsonb) AS metadata
            FROM kms_chunks c
            INNER JOIN kms_files f ON f.id = c.file_id
            WHERE f.user_id = $1::uuid
              AND c.file_id = ANY($2::uuid[])
            ORDER BY c.file_id, c.chunk_index
        """

        try:
            async with self._pool.acquire() as conn:
                # asyncpg accepts Python lists for ANY($n::uuid[]) parameters.
                rows = await conn.fetch(sql, user_id, file_ids)
        except Exception as exc:
            log.error(
                "chunk_fetcher.file_fetch_failed",
                error=str(exc),
            )
            raise WikiChunkFetchError(
                f"PostgreSQL file-chunks query failed: {exc}"
            ) from exc

        results = [
            ChunkResult(
                chunk_id=row["chunk_id"],
                file_id=row["file_id"],
                content=row["content"],
                chunk_index=row["chunk_index"],
                metadata=dict(row["metadata"]) if row["metadata"] else {},
            )
            for row in rows
        ]

        log.info(
            "chunk_fetcher.file_fetch_completed",
            chunks_returned=len(results),
        )
        return results

    async def get_topics_with_chunk_counts(
        self,
        user_id: str,
    ) -> list[TopicCount]:
        """
        Return all inferred topics and their source-file counts for a user.

        Topic inference strategy: use the parent directory component of each
        kms_files.file_path as a coarse topic proxy. Files at the root level
        (no parent directory) are grouped under the synthetic topic 'general'.

        This is used by:
          - Auto-trigger logic: topics with >= WIKI_AUTO_TRIGGER_THRESHOLD files
            get automatically queued for compilation.
          - Health checker: topics with many files but no wiki article are flagged
            as 'gaps'.

        Args:
            user_id: UUID of the user whose files are being analysed.

        Returns:
            List of TopicCount objects ordered by file_count descending.

        Raises:
            WikiChunkFetchError: If the database query fails.
        """
        log = logger.bind(user_id=user_id)
        log.info("chunk_fetcher.topic_counts_started")

        # Extract the parent directory from file_path using string operations.
        # Example: '/docs/rag/overview.pdf' → 'rag'
        # Files without a parent directory component get grouped as 'general'.
        sql = """
            SELECT
                COALESCE(
                    NULLIF(
                        -- Extract the last directory component before the filename.
                        -- split_part on '/' with negative indexing isn't standard SQL;
                        -- use regexp_replace to strip the filename, then split on '/'.
                        regexp_replace(
                            file_path,
                            '/[^/]+$', ''   -- remove trailing /filename.ext
                        ),
                        ''
                    ),
                    'general'
                ) AS raw_path,
                -- Further extract just the last path component as topic name.
                COALESCE(
                    NULLIF(
                        reverse(split_part(reverse(
                            regexp_replace(file_path, '/[^/]+$', '')
                        ), '/', 1)),
                        ''
                    ),
                    'general'
                ) AS topic,
                COUNT(DISTINCT id) AS file_count
            FROM kms_files
            WHERE user_id = $1::uuid
              AND is_deleted = false
            GROUP BY raw_path, topic
            ORDER BY file_count DESC
        """

        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(sql, user_id)
        except Exception as exc:
            log.error(
                "chunk_fetcher.topic_counts_failed",
                error=str(exc),
            )
            raise WikiChunkFetchError(
                f"PostgreSQL topic-count query failed: {exc}"
            ) from exc

        results = [
            TopicCount(topic=row["topic"], file_count=row["file_count"])
            for row in rows
        ]

        log.info(
            "chunk_fetcher.topic_counts_completed",
            topic_count=len(results),
        )
        return results
