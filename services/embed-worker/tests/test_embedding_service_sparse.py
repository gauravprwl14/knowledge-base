"""Tests for EmbeddingService.embed_with_sparse — sparse vector extraction.

Test coverage
-------------
- Mock mode: returns (dense_vector, {}) tuple
- Mock mode: dense vector is 1024-dim and L2-normalised (same as embed())
- Mock mode: sparse dict is always empty {}
- Mock mode: empty input returns (mock_vector_for_empty, {})
- Mock mode: deterministic across calls (same text → same dense)
- Real mode structure: _encode returns (list, dict) — tested via mock model
- encode_batch still works after embed_with_sparse is added (no regression)
"""
from __future__ import annotations

import math
import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/testdb")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")

from app.services.embedding_service import EmbeddingService, EMBEDDING_DIMS  # noqa: E402


# ---------------------------------------------------------------------------
# Mock mode — embed_with_sparse
# ---------------------------------------------------------------------------

class TestEmbedWithSparseMockMode:
    """All tests run in mock mode (no BGE-M3 model required)."""

    def setup_method(self):
        self.svc = EmbeddingService(mock_mode=True)

    @pytest.mark.asyncio
    async def test_returns_tuple(self):
        """embed_with_sparse must return a (list, dict) tuple."""
        result = await self.svc.embed_with_sparse("hello world")
        assert isinstance(result, tuple)
        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_dense_vector_is_1024_dims(self):
        """The dense component must be a 1024-dim float list."""
        dense, _ = await self.svc.embed_with_sparse("test text")
        assert isinstance(dense, list)
        assert len(dense) == EMBEDDING_DIMS

    @pytest.mark.asyncio
    async def test_sparse_dict_is_empty_in_mock_mode(self):
        """Mock mode must return an empty sparse dict — no real lexical weights."""
        _, sparse = await self.svc.embed_with_sparse("test text")
        assert isinstance(sparse, dict)
        assert sparse == {}

    @pytest.mark.asyncio
    async def test_dense_vector_is_l2_normalised(self):
        """Mock dense vector should lie on the unit hypersphere (|v| ≈ 1.0)."""
        dense, _ = await self.svc.embed_with_sparse("normalisation test")
        magnitude = math.sqrt(sum(x * x for x in dense))
        assert abs(magnitude - 1.0) < 1e-6, f"Expected unit vector, got |v|={magnitude}"

    @pytest.mark.asyncio
    async def test_deterministic_across_calls(self):
        """Same text → same dense vector across multiple calls."""
        r1 = await self.svc.embed_with_sparse("determinism check")
        r2 = await self.svc.embed_with_sparse("determinism check")
        assert r1[0] == r2[0]

    @pytest.mark.asyncio
    async def test_different_texts_give_different_dense_vectors(self):
        """Different inputs must produce different dense vectors."""
        d1, _ = await self.svc.embed_with_sparse("text A")
        d2, _ = await self.svc.embed_with_sparse("text B")
        assert d1 != d2

    @pytest.mark.asyncio
    async def test_empty_string_handled_gracefully(self):
        """Empty string must not raise — returns the mock vector for ''."""
        dense, sparse = await self.svc.embed_with_sparse("")
        assert len(dense) == EMBEDDING_DIMS
        assert sparse == {}

    @pytest.mark.asyncio
    async def test_dense_matches_regular_embed_for_same_text(self):
        """Dense vector from embed_with_sparse must equal the one from embed()."""
        text = "consistent vector"
        dense_from_sparse, _ = await self.svc.embed_with_sparse(text)
        dense_from_embed = (await self.svc.embed([text]))[0]
        assert dense_from_sparse == dense_from_embed


# ---------------------------------------------------------------------------
# No regression on existing embed() / encode_batch()
# ---------------------------------------------------------------------------

class TestEmbedWithSparseNoRegression:
    """Adding embed_with_sparse must not break the existing embed() API."""

    def setup_method(self):
        self.svc = EmbeddingService(mock_mode=True)

    @pytest.mark.asyncio
    async def test_embed_still_returns_list_of_vectors(self):
        result = await self.svc.embed(["regression check"])
        assert len(result) == 1
        assert len(result[0]) == EMBEDDING_DIMS

    @pytest.mark.asyncio
    async def test_encode_batch_still_works(self):
        result = await self.svc.encode_batch(["chunk a", "chunk b"])
        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_embed_empty_list_still_returns_empty(self):
        result = await self.svc.embed([])
        assert result == []


# ---------------------------------------------------------------------------
# Real mode structure — verify _encode output format using a mock model
# ---------------------------------------------------------------------------

class TestEmbedWithSparseRealModeStructure:
    """Verify the _encode closure correctly parses BGE-M3 output format."""

    @pytest.mark.asyncio
    async def test_real_mode_extracts_dense_and_sparse_from_model_output(self):
        """In real mode, dense and sparse vectors must be parsed from model output.

        This test mocks the BGE-M3 model entirely — no numpy or FlagEmbedding
        required.  We verify that the _encode closure correctly unpacks the
        model output dict and converts int token indices to string keys.
        """
        svc = EmbeddingService(mock_mode=False)
        # Force real-mode code path with a fully mocked model
        svc._mock = False

        # Fake dense vector — a simple list (no numpy needed)
        fake_dense_list = [0.1] * EMBEDDING_DIMS

        # Fake sparse weights: {int_token_index: float_weight} — matches BGE-M3 format
        fake_sparse = {1234: 0.9, 5678: 0.4}

        # Build a mock model output dict that mimics BGEM3FlagModel.encode() output.
        # dense_vecs[0].tolist() should return the dense vector list.
        mock_dense_vecs = MagicMock()
        mock_dense_vecs.__getitem__ = MagicMock(
            return_value=MagicMock(tolist=MagicMock(return_value=fake_dense_list))
        )
        mock_model_output = {
            "dense_vecs": mock_dense_vecs,
            "lexical_weights": [fake_sparse],  # list of per-sample dicts
        }

        mock_model = MagicMock()
        mock_model.encode = MagicMock(return_value=mock_model_output)
        svc._model = mock_model

        dense, sparse = await svc.embed_with_sparse("test real mode")

        # Dense vector should match what the mock model returned
        assert dense == fake_dense_list
        # Sparse dict keys should be strings (JSON-serialisable)
        assert "1234" in sparse
        assert abs(sparse["1234"] - 0.9) < 1e-6
        assert "5678" in sparse
        assert abs(sparse["5678"] - 0.4) < 1e-6
