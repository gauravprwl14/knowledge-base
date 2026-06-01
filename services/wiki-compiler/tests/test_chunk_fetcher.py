"""
Tests for ChunkFetcher — PostgreSQL kms_chunks retrieval.

Coverage areas:
  - fetch_chunks_for_topic: correct SQL structure (FTS query, user_id filter, LIMIT)
  - fetch_chunks_for_topic: returns ChunkResult objects with correct fields
  - fetch_chunks_for_topic: raises WikiChunkFetchError on DB failure
  - fetch_chunks_for_files: correct SQL structure (file_id filter, user_id filter)
  - fetch_chunks_for_files: returns empty list for empty file_ids (no DB call)
  - fetch_chunks_for_files: raises WikiChunkFetchError on DB failure
  - get_topics_with_chunk_counts: returns TopicCount objects
  - get_topics_with_chunk_counts: raises WikiChunkFetchError on DB failure

All database interactions are mocked via unittest.mock — no real DB required.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.errors import WikiChunkFetchError
from app.services.chunk_fetcher import ChunkFetcher, ChunkResult, TopicCount


def make_db_row(
    chunk_id: str = "c1",
    file_id: str = "f1",
    content: str = "chunk content",
    chunk_index: int = 0,
    metadata: dict | None = None,
) -> MagicMock:
    """Create a mock asyncpg Record-like object."""
    row = MagicMock()
    row.__getitem__ = lambda self, key: {
        "chunk_id": chunk_id,
        "file_id": file_id,
        "content": content,
        "chunk_index": chunk_index,
        "metadata": metadata or {},
    }[key]
    return row


def make_pool(rows: list) -> MagicMock:
    """
    Create a mock asyncpg Pool that returns the given rows on fetch().

    The mock supports the async context manager protocol used by:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(...)
    """
    mock_conn = AsyncMock()
    mock_conn.fetch = AsyncMock(return_value=rows)

    mock_pool = MagicMock()
    # Pool.acquire() is used as an async context manager.
    mock_pool.acquire = MagicMock()
    mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    return mock_pool


# ────────────────────────────────────────────────────────────────
# fetch_chunks_for_topic
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fetch_chunks_for_topic_returns_chunk_results() -> None:
    """fetch_chunks_for_topic returns a list of ChunkResult objects."""
    rows = [
        make_db_row(chunk_id="c1", file_id="f1", content="content one", chunk_index=0),
        make_db_row(chunk_id="c2", file_id="f1", content="content two", chunk_index=1),
    ]
    pool = make_pool(rows)
    fetcher = ChunkFetcher(pool)

    results = await fetcher.fetch_chunks_for_topic("RAG pipeline", "user-123")

    assert len(results) == 2
    assert all(isinstance(r, ChunkResult) for r in results)


@pytest.mark.asyncio
async def test_fetch_chunks_for_topic_maps_fields_correctly() -> None:
    """ChunkResult fields match the database row values."""
    row = make_db_row(
        chunk_id="chunk-abc",
        file_id="file-xyz",
        content="detailed content",
        chunk_index=3,
        metadata={"source": "pdf"},
    )
    pool = make_pool([row])
    fetcher = ChunkFetcher(pool)

    results = await fetcher.fetch_chunks_for_topic("search", "user-1")

    assert results[0].chunk_id == "chunk-abc"
    assert results[0].file_id == "file-xyz"
    assert results[0].content == "detailed content"
    assert results[0].chunk_index == 3
    assert results[0].metadata == {"source": "pdf"}


@pytest.mark.asyncio
async def test_fetch_chunks_for_topic_passes_limit() -> None:
    """fetch_chunks_for_topic passes the limit parameter to the DB query."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    await fetcher.fetch_chunks_for_topic("topic", "user-1", limit=25)

    # Verify the fetch was called with the correct limit argument.
    mock_conn = pool.acquire.return_value.__aenter__.return_value
    call_args = mock_conn.fetch.call_args
    # The SQL query is the first positional arg; limit is the 3rd positional arg.
    positional_args = call_args[0]
    assert 25 in positional_args, f"Limit 25 not found in call args: {positional_args}"


@pytest.mark.asyncio
async def test_fetch_chunks_for_topic_passes_user_id() -> None:
    """fetch_chunks_for_topic passes user_id to the DB query for ownership check."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    await fetcher.fetch_chunks_for_topic("topic", "user-abc-123")

    mock_conn = pool.acquire.return_value.__aenter__.return_value
    call_args = mock_conn.fetch.call_args[0]
    assert "user-abc-123" in call_args


@pytest.mark.asyncio
async def test_fetch_chunks_for_topic_passes_topic_as_tsquery() -> None:
    """fetch_chunks_for_topic passes the topic string as the first query parameter."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    await fetcher.fetch_chunks_for_topic("RAG pipeline", "user-1")

    mock_conn = pool.acquire.return_value.__aenter__.return_value
    call_args = mock_conn.fetch.call_args[0]
    assert "RAG pipeline" in call_args


@pytest.mark.asyncio
async def test_fetch_chunks_for_topic_raises_on_db_error() -> None:
    """WikiChunkFetchError is raised when the DB query fails."""
    pool = make_pool([])
    mock_conn = pool.acquire.return_value.__aenter__.return_value
    mock_conn.fetch.side_effect = RuntimeError("Connection refused")

    fetcher = ChunkFetcher(pool)

    with pytest.raises(WikiChunkFetchError) as exc_info:
        await fetcher.fetch_chunks_for_topic("topic", "user-1")

    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_fetch_chunks_for_topic_empty_result() -> None:
    """Empty DB result returns an empty list (no error)."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    results = await fetcher.fetch_chunks_for_topic("unknown topic", "user-1")
    assert results == []


# ────────────────────────────────────────────────────────────────
# fetch_chunks_for_files
# ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fetch_chunks_for_files_returns_chunk_results() -> None:
    """fetch_chunks_for_files returns ChunkResult objects."""
    rows = [make_db_row(chunk_id="c1", file_id="f1", chunk_index=0)]
    pool = make_pool(rows)
    fetcher = ChunkFetcher(pool)

    results = await fetcher.fetch_chunks_for_files(["f1"], "user-1")

    assert len(results) == 1
    assert isinstance(results[0], ChunkResult)


@pytest.mark.asyncio
async def test_fetch_chunks_for_files_empty_file_ids_no_db_call() -> None:
    """Empty file_ids list returns [] immediately without calling the DB."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    results = await fetcher.fetch_chunks_for_files([], "user-1")

    assert results == []
    # Pool.acquire() should never have been called.
    pool.acquire.assert_not_called()


@pytest.mark.asyncio
async def test_fetch_chunks_for_files_passes_user_id() -> None:
    """fetch_chunks_for_files passes user_id as the first query parameter."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    await fetcher.fetch_chunks_for_files(["f1", "f2"], "user-xyz")

    mock_conn = pool.acquire.return_value.__aenter__.return_value
    call_args = mock_conn.fetch.call_args[0]
    assert "user-xyz" in call_args


@pytest.mark.asyncio
async def test_fetch_chunks_for_files_passes_file_ids() -> None:
    """fetch_chunks_for_files passes file_ids list as a query parameter."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    file_ids = ["file-1", "file-2", "file-3"]
    await fetcher.fetch_chunks_for_files(file_ids, "user-1")

    mock_conn = pool.acquire.return_value.__aenter__.return_value
    call_args = mock_conn.fetch.call_args[0]
    assert file_ids in call_args


@pytest.mark.asyncio
async def test_fetch_chunks_for_files_raises_on_db_error() -> None:
    """WikiChunkFetchError is raised when the DB query fails."""
    pool = make_pool([])
    mock_conn = pool.acquire.return_value.__aenter__.return_value
    mock_conn.fetch.side_effect = RuntimeError("Timeout")

    fetcher = ChunkFetcher(pool)

    with pytest.raises(WikiChunkFetchError) as exc_info:
        await fetcher.fetch_chunks_for_files(["f1"], "user-1")

    assert exc_info.value.retryable is True


# ────────────────────────────────────────────────────────────────
# get_topics_with_chunk_counts
# ────────────────────────────────────────────────────────────────


def make_topic_row(topic: str, file_count: int) -> MagicMock:
    """Create a mock row for the topic-count query."""
    row = MagicMock()
    row.__getitem__ = lambda self, key: {"topic": topic, "file_count": file_count}[key]
    return row


@pytest.mark.asyncio
async def test_get_topics_returns_topic_count_objects() -> None:
    """get_topics_with_chunk_counts returns a list of TopicCount objects."""
    rows = [
        make_topic_row("rag", 10),
        make_topic_row("embeddings", 5),
    ]
    pool = make_pool(rows)
    fetcher = ChunkFetcher(pool)

    results = await fetcher.get_topics_with_chunk_counts("user-1")

    assert len(results) == 2
    assert all(isinstance(r, TopicCount) for r in results)


@pytest.mark.asyncio
async def test_get_topics_maps_fields_correctly() -> None:
    """TopicCount fields match the DB row values."""
    rows = [make_topic_row("search", 7)]
    pool = make_pool(rows)
    fetcher = ChunkFetcher(pool)

    results = await fetcher.get_topics_with_chunk_counts("user-1")

    assert results[0].topic == "search"
    assert results[0].file_count == 7


@pytest.mark.asyncio
async def test_get_topics_raises_on_db_error() -> None:
    """WikiChunkFetchError is raised when the DB query fails."""
    pool = make_pool([])
    mock_conn = pool.acquire.return_value.__aenter__.return_value
    mock_conn.fetch.side_effect = RuntimeError("DB down")

    fetcher = ChunkFetcher(pool)

    with pytest.raises(WikiChunkFetchError) as exc_info:
        await fetcher.get_topics_with_chunk_counts("user-1")

    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_get_topics_passes_user_id() -> None:
    """get_topics_with_chunk_counts passes user_id to the DB query."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    await fetcher.get_topics_with_chunk_counts("user-special")

    mock_conn = pool.acquire.return_value.__aenter__.return_value
    call_args = mock_conn.fetch.call_args[0]
    assert "user-special" in call_args


@pytest.mark.asyncio
async def test_get_topics_empty_result() -> None:
    """Empty result set returns an empty list."""
    pool = make_pool([])
    fetcher = ChunkFetcher(pool)

    results = await fetcher.get_topics_with_chunk_counts("user-1")
    assert results == []
