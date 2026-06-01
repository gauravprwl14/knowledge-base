import { Injectable } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectPinoLogger, PinoLogger } from 'nestjs-pino';
import { SearchResult } from './dto/search-response.dto';

/**
 * Shape of the sparse embedding returned by embed-worker `/embed/sparse`.
 * Follows the BGE-M3 SPLADE format: arrays of indices and values
 * whose lengths must match.
 */
interface SparseVector {
  /** Token indices with non-zero weights. */
  indices: number[];
  /** Corresponding SPLADE weights (non-negative floats). */
  values: number[];
}

/**
 * Named-vector search payload sent to Qdrant for sparse retrieval.
 * Qdrant expects the `vector` field to be an object when using named vectors.
 */
interface QdrantNamedVectorPayload {
  vector: { name: string; vector: SparseVector };
  filter: { must: Array<{ key: string; match: { value?: string; any?: string[] } }> };
  with_payload: boolean;
  limit: number;
}

/**
 * SparseService performs SPLADE-style sparse vector search in Qdrant.
 *
 * BGE-M3 supports multi-vector outputs: dense (1024-dim), sparse (SPLADE),
 * and ColBERT-style. This service uses the SPLADE sparse output stored as a
 * Qdrant named vector called `"sparse"`.
 *
 * Sparse search is a lexical matching mechanism that outperforms BM25 on
 * domain-specific vocabularies while still operating at sub-millisecond speeds.
 *
 * Feature flag: controlled by `SPARSE_VECTORS_ENABLED` env var.
 * Defaults to `false` — requires Qdrant collection to be configured with a
 * sparse named vector field before enabling.
 */
@Injectable()
export class SparseService {
  /** Whether sparse vector search is enabled. Defaults to disabled. */
  private readonly enabled: boolean;

  /** Base URL of the Qdrant HTTP API. */
  private readonly qdrantUrl: string;

  /** Qdrant collection that stores chunk vectors. */
  private readonly collection: string;

  /** Base URL of the embed-worker HTTP API (provides /embed/sparse). */
  private readonly embedWorkerUrl: string;

  constructor(
    private readonly config: ConfigService,
    @InjectPinoLogger(SparseService.name)
    private readonly logger: PinoLogger,
  ) {
    // Default to DISABLED — sparse vectors require explicit collection setup
    this.enabled = this.config.get<boolean>('SPARSE_VECTORS_ENABLED') ?? false;
    this.qdrantUrl = this.config.get<string>('QDRANT_URL') ?? 'http://localhost:6333';
    this.collection = this.config.get<string>('QDRANT_COLLECTION') ?? 'kms_chunks';
    this.embedWorkerUrl = this.config.get<string>('EMBED_WORKER_URL') ?? 'http://embed-worker:8004';
  }

  /**
   * Performs sparse vector search using BGE-M3 SPLADE outputs.
   *
   * Returns an empty array when:
   * - `SPARSE_VECTORS_ENABLED=false`
   * - The embed-worker `/embed/sparse` endpoint returns 404 (not yet supported)
   * - Any network or parsing error occurs (graceful fallback)
   *
   * @param query     - Raw search query string to embed as a sparse vector
   * @param userId    - Caller user ID for multi-tenant payload filtering in Qdrant
   * @param limit     - Maximum number of results to return from Qdrant
   * @param sourceIds - Optional list of source IDs to restrict the result set
   * @returns Ranked list of SearchResult objects, or empty array on failure
   */
  async searchSparse(
    query: string,
    userId: string,
    limit: number,
    sourceIds?: string[],
  ): Promise<SearchResult[]> {
    // Feature flag guard — return empty immediately when disabled
    if (!this.enabled) {
      this.logger.debug({}, 'sparse: disabled — skipping sparse search');
      return [];
    }

    // ── Step 1: Obtain sparse query vector from embed-worker ────────────────
    let sparseVector: SparseVector;
    try {
      sparseVector = await this.getSparseEmbedding(query);
    } catch (err) {
      // Gracefully degrade: log at warn level and return empty so BM25+dense still work
      this.logger.warn(
        { error: String(err), query },
        'sparse: could not obtain sparse embedding — returning empty',
      );
      return [];
    }

    // ── Step 2: Query Qdrant with the named "sparse" vector ────────────────
    try {
      return await this.qdrantSparseSearch(sparseVector, userId, limit, sourceIds);
    } catch (err) {
      this.logger.warn(
        { error: String(err), userId, limit },
        'sparse: Qdrant sparse search failed — returning empty',
      );
      return [];
    }
  }

  // ---------------------------------------------------------------------------
  // Private helpers
  // ---------------------------------------------------------------------------

  /**
   * Calls the embed-worker `/embed/sparse` endpoint to obtain a BGE-M3 SPLADE
   * sparse vector for the given query text.
   *
   * If the embed-worker returns HTTP 404 it means sparse vectors are not yet
   * supported in this deployment — we throw a descriptive error so the caller
   * can gracefully fall back.
   *
   * @param query - Query text to embed
   * @returns SparseVector with parallel `indices` and `values` arrays
   * @throws Error if the embed-worker is unavailable or returns a non-200 status
   */
  private async getSparseEmbedding(query: string): Promise<SparseVector> {
    const url = `${this.embedWorkerUrl}/embed/sparse`;

    this.logger.debug({ url, query }, 'sparse: requesting sparse embedding');

    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: query }),
      signal: AbortSignal.timeout(30_000),
    });

    // 404 = sparse endpoint not implemented in this embed-worker version
    if (resp.status === 404) {
      throw new Error('embed-worker /embed/sparse returned 404 — sparse vectors not enabled');
    }

    if (!resp.ok) {
      const body = await resp.text();
      throw new Error(`embed-worker /embed/sparse returned ${resp.status}: ${body}`);
    }

    const data = (await resp.json()) as { indices: number[]; values: number[] };
    return { indices: data.indices, values: data.values };
  }

  /**
   * Queries Qdrant using the `"sparse"` named vector for SPLADE-style retrieval.
   *
   * The payload filter enforces multi-tenant isolation via `user_id` and
   * optionally restricts to specific `source_id` values (same logic as dense search).
   *
   * @param sparseVector - BGE-M3 SPLADE sparse vector from embed-worker
   * @param userId       - User ID for must-filter (multi-tenant isolation)
   * @param limit        - Top-k limit
   * @param sourceIds    - Optional source_id allowlist
   * @returns Mapped SearchResult array
   */
  private async qdrantSparseSearch(
    sparseVector: SparseVector,
    userId: string,
    limit: number,
    sourceIds?: string[],
  ): Promise<SearchResult[]> {
    const url = `${this.qdrantUrl}/collections/${this.collection}/points/search`;

    this.logger.info(
      { url, userId, limit, indicesCount: sparseVector.indices.length },
      'sparse: executing Qdrant sparse search',
    );

    // Build the same must-filter structure used in SemanticService for consistency
    const mustFilters: Array<{ key: string; match: { value?: string; any?: string[] } }> = [
      { key: 'user_id', match: { value: userId } },
    ];
    if (sourceIds && sourceIds.length > 0) {
      mustFilters.push({ key: 'source_id', match: { any: sourceIds } });
    }

    const payload: QdrantNamedVectorPayload = {
      // Named vector query — Qdrant uses the `"sparse"` vector field
      vector: { name: 'sparse', vector: sparseVector },
      filter: { must: mustFilters },
      with_payload: true,
      limit,
    };

    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(30_000),
    });

    if (!resp.ok) {
      const body = await resp.text();
      throw new Error(`Qdrant sparse search returned ${resp.status}: ${body}`);
    }

    const data = (await resp.json()) as {
      result: Array<{
        id: string | number;
        score: number;
        payload?: Record<string, unknown>;
      }>;
    };

    const points = data.result ?? [];

    this.logger.info(
      { pointCount: points.length, userId },
      'sparse: Qdrant sparse search complete',
    );

    // Map Qdrant point payloads to SearchResult — mirrors SemanticService mapping
    return points.map((point) => {
      const pl = point.payload ?? {};
      return {
        id: String(point.id),
        fileId: String(pl['file_id'] ?? ''),
        filename: String(pl['filename'] ?? ''),
        content: String(pl['content'] ?? ''),
        score: Number(point.score),
        chunkIndex: Number(pl['chunk_index'] ?? 0),
        webViewLink: pl['web_view_link'] != null ? String(pl['web_view_link']) : undefined,
        startSecs: pl['start_secs'] != null ? Number(pl['start_secs']) : undefined,
        sourceType: pl['source_type'] != null ? String(pl['source_type']) : undefined,
        metadata:
          typeof pl['metadata'] === 'object' && pl['metadata'] !== null
            ? (pl['metadata'] as Record<string, unknown>)
            : undefined,
      };
    });
  }
}
