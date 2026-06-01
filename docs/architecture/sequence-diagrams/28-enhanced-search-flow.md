# Flow: Enhanced Search Flow (5-Tier Multi-Approach)

## Overview

The enhanced search pipeline extends the existing BM25 + Dense ANN + RRF stack with four optional layers: sparse vectors (ADR-0039), MMR diversity reranking, cross-encoder reranking, and graph-neighbor expansion (ADR-0040). The pipeline is intent-classified to route queries to the lowest-cost tier that satisfies them. Feature-flag gates (dashed lines) show optional components.

## Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant SA as search-api (SearchService)
    participant IC as IntentClassifier
    participant RC as Redis Cache
    participant BM as Bm25Service (PostgreSQL FTS)
    participant SM as SemanticService (Qdrant dense)
    participant SP as SparseService (Qdrant sparse)
    participant RF as RrfService
    participant MM as MmrService
    participant GX as GraphExpansionService (Neo4j)
    participant RR as RerankService → rerank-sidecar
    participant RG as rag-service (LLM)

    C->>SA: POST /search { query, userId, limit, filters }

    Note over SA,RC: Tier 0 — Redis fingerprint cache
    SA->>RC: GET sha256(query+userId+filters)
    alt cache HIT
        RC-->>SA: cached SearchResponse
        SA-->>C: 200 SearchResponse (~1 ms)
    else cache MISS

        SA->>IC: classifyIntent(query)
        IC-->>SA: intent (LOOKUP | FIND | EXPLAIN | SYNTHESIZE)

        alt intent == LOOKUP
            Note over SA,BM: Tier 1 — BM25 only (exact term lookup)
            SA->>BM: search(query, userId, limit)
            BM-->>SA: BM25Results[]
            SA->>RC: SET cache (TTL 5 min)
            SA-->>C: 200 SearchResponse (~50 ms)

        else intent == FIND | EXPLAIN | SYNTHESIZE
            Note over SA,SP: Tier 2 — Parallel retrieval
            par BM25
                SA->>BM: search(query, userId, limit*5)
                BM-->>SA: BM25Results[]
            and Dense ANN
                SA->>SM: search(query, userId, limit*5)
                SM-->>SA: DenseResults[]
            and Sparse ANN (feature-flagged)
                SA-->>SP: search(query, userId, limit*5)
                Note right of SP: search.sparseVectors.enabled
                SP-->>SA: SparseResults[] (or skip)
            end

            SA->>RF: fuse([bm25, dense, sparse?], limit*5)
            RF-->>SA: FusedResults[]

            SA->>MM: rerank(FusedResults, limit, lambda=0.7)
            MM-->>SA: DiverseResults[]

            alt intent == FIND
                SA->>RC: SET cache (TTL 5 min)
                SA-->>C: 200 SearchResponse (~80 ms)

            else intent == EXPLAIN | SYNTHESIZE
                Note over SA,RR: Tier 3 — Graph expansion + cross-encoder
                opt search.graphExpansion.enabled
                    SA->>GX: expand(query, DiverseResults, userId)
                    GX->>GX: extract entities from query
                    GX->>GX: Cypher: MATCH (:Entity)<-[:MENTIONS]-(f:File)
                    GX->>SM: fetch chunks for neighbor file IDs
                    SM-->>GX: NeighborResults[]
                    GX-->>SA: AugmentedResults[]
                end

                opt search.crossEncoderRerank.enabled
                    SA->>RR: rerank(query, top-50 candidates)
                    RR->>RR: POST /rerank → rerank-sidecar (ms-marco-MiniLM-L-6-v2)
                    RR-->>SA: RerankedResults[]
                end

                alt intent == EXPLAIN
                    SA->>RC: SET cache (TTL 5 min)
                    SA-->>C: 200 SearchResponse (~200–400 ms)

                else intent == SYNTHESIZE AND llm.enabled
                    Note over SA,RG: Tier 4 — LLM generation via rag-service
                    SA->>RG: generate(query, RerankedResults)
                    RG->>RG: contextual compression per chunk
                    RG->>RG: LLM call with compressed context
                    RG-->>SA: SSE stream (generated answer)
                    SA->>RC: SET cache Tier 4 (TTL 10 min)
                    SA-->>C: SSE stream (~500 ms–2 s first token)
                end
            end
        end
    end
```

## Feature Flag Gates

| Flag | `.kms/config.json` key | Effect when disabled |
|------|----------------------|---------------------|
| Sparse vectors | `search.sparseVectors.enabled` | Skip `SparseService` call; RRF runs on BM25 + dense only |
| Graph expansion | `search.graphExpansion.enabled` AND `features.graph.enabled` | Skip `GraphExpansionService`; results from Tier 2 MMR pass directly to Tier 3 cross-encoder |
| Cross-encoder rerank | `search.crossEncoderRerank.enabled` | Skip `RerankService` HTTP call; Tier 3 returns MMR results |
| LLM generation | `llm.enabled` | SYNTHESIZE intent falls back to EXPLAIN tier response |

MMR (`MmrService`) is always active — it is pure in-process TypeScript with no external dependency and < 1 ms latency.

## Error Flows

| Step | Failure | Handling |
|------|---------|---------|
| Redis unavailable | Cache GET fails | Log warning + continue without cache; cache SET silently skipped |
| Qdrant unavailable | Dense/Sparse search fails | `SearchError(retryable=True)` → 503 to client |
| rerank-sidecar unavailable | Cross-encoder HTTP timeout | Log warning + return MMR results without reranking |
| Neo4j unavailable | Graph expansion fails | Log warning + return Tier 2 results; `graphExpansion` auto-disabled for this request |
| rag-service unavailable | LLM generation fails | 503 to client with `KBRAG0003` error code |

## Dependencies

- `search-api`: port 8001 — all Tier 0–3 logic lives here
- `Redis`: cache store (Tier 0)
- `PostgreSQL`: BM25 full-text search (Tier 1/2)
- `Qdrant`: dense + sparse ANN search (Tier 2)
- `Neo4j`: entity graph (Tier 3, optional)
- `rerank-sidecar`: Python FastAPI service — `ms-marco-MiniLM-L-6-v2` cross-encoder (Tier 3, optional)
- `rag-service`: LLM generation + contextual compression (Tier 4, optional)
