# 0039 — BGE-M3 Sparse Vectors: Extract and Store SPLADE-Style Lexical Vectors

- **Status**: Proposed
- **Date**: 2026-04-04
- **Deciders**: Architecture Team
- **Tags**: [search, embedding, qdrant, bge-m3, sparse]

## Context and Problem Statement

The existing `EmbeddingService` calls `BGEM3FlagModel.encode()` and stores only the dense (1024-dim) output vector in Qdrant. BGE-M3 natively produces three output types in a single forward pass: dense vectors, sparse (SPLADE-style lexical) vectors, and ColBERT multi-vectors. The sparse `lexical_weights` output is currently discarded. Sparse vectors improve recall for exact-term queries (product codes, names, jargon) where dense ANN fails because term frequency matters more than semantic similarity. The question is whether to extract and store them, and if so, how.

## Decision Drivers

- Exact-term recall: dense ANN sometimes misses documents that contain the exact query term because semantically similar terms score higher
- No second model: adding a separate BM25-style sparse encoder (e.g. SPLADE-v2) would require a second model download and inference step
- BGE-M3 already computes sparse weights in the same forward pass — extracting them adds ~0 ms latency
- Qdrant named vectors: Qdrant supports multiple named vectors per point, so sparse can be added as a second named vector without modifying the dense vector schema

## Considered Options

- **Option A**: Extract BGE-M3 `lexical_weights` and store as Qdrant named vector `"sparse"` (SPLADE-style)
- **Option B**: Add a separate SPLADE-v2 model for sparse encoding
- **Option C**: Rely on PostgreSQL BM25 (full-text search) for exact-term matching — no Qdrant sparse vectors

## Decision Outcome

Chosen: **Option A — Extract BGE-M3 `lexical_weights` into Qdrant named vector `"sparse"`**.

BGE-M3's sparse output is semantically richer than raw BM25 (it assigns weights to learned tokens, not just term frequency), it is computed in the same forward pass as dense (zero additional latency), and Qdrant's named vector architecture stores it cleanly alongside the dense vector. Option C (PostgreSQL BM25 only) already exists in the pipeline; Option A adds complementary recall without replacing it.

### Consequences

**Good:**
- No second model — zero additional memory or startup cost
- Sparse + dense + BM25 triple retrieval significantly improves recall for exact-term queries
- Qdrant named vectors are indexed independently — sparse search does not degrade dense search performance
- Feature-flag gated: `search.sparseVectors.enabled = false` by default; existing pipeline unchanged until enabled

**Bad / Trade-offs:**
- Qdrant collection must be reconfigured to add the `"sparse"` named vector on first enable — handled by a one-time migration in `QdrantService.ensure_collection()`
- Existing `kms_chunks` Qdrant points do not have sparse vectors until re-embedded — a background `kms.reembed` job is needed for existing content
- `ChunkPoint` data model changes from `vector: list[float]` to `vectors: dict` — a breaking change contained to `qdrant_service.py` and `embed_handler.py`

**Neutral:**
- ColBERT multi-vectors (third BGE-M3 output) are not extracted in this ADR — deferred as a future enhancement due to high Qdrant storage cost

## Pros and Cons of the Options

### Option A: BGE-M3 `lexical_weights` → Qdrant named sparse vector

- ✅ Zero latency overhead (same forward pass)
- ✅ Zero additional model memory
- ✅ Semantically weighted tokens (better than raw TF-IDF)
- ❌ Requires Qdrant collection migration
- ❌ Existing points lack sparse vectors until re-embedded

### Option B: Separate SPLADE-v2 model

- ✅ State-of-the-art sparse retrieval
- ❌ ~500 MB additional model memory
- ❌ Additional inference latency (~30 ms per batch)
- ❌ Additional Python dependency + model management

### Option C: PostgreSQL BM25 only

- ✅ Already implemented — no changes needed
- ❌ Pure token frequency — does not capture learned token weights
- ❌ BM25 and dense ANN already in pipeline; adding sparse ANN fills the remaining recall gap
