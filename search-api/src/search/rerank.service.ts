import { Injectable } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectPinoLogger, PinoLogger } from 'nestjs-pino';
import { SearchResult } from './dto/search-response.dto';

/**
 * Request body sent to the cross-encoder rerank sidecar.
 */
interface RerankRequest {
  /** The original search query. */
  query: string;
  /** Plaintext document content for each result to rerank. */
  documents: string[];
  /** Maximum number of results to return from the sidecar. */
  top_k: number;
}

/**
 * Response body from the cross-encoder rerank sidecar.
 * The sidecar returns a sorted list of {index, score} pairs.
 */
interface RerankResponse {
  results: Array<{ index: number; score: number }>;
}

/**
 * RerankService calls a local cross-encoder sidecar to rerank search results.
 *
 * Cross-encoders (e.g., ms-marco-MiniLM-L-6-v2) model query–document relevance
 * jointly, producing more accurate relevance scores than bi-encoders at the cost
 * of higher latency. This service is only invoked for Tier 3 queries
 * (EXPLAIN / SYNTHESIZE intent) where accuracy outweighs latency.
 *
 * The sidecar is expected at `RERANK_SERVICE_URL` (default: http://rerank-sidecar:8010).
 * If the sidecar is unavailable, times out, or returns a 5xx response, the
 * original result order is returned unchanged (graceful degradation).
 *
 * Feature flag: controlled by `RERANK_ENABLED` env var. Defaults to `false`.
 */
@Injectable()
export class RerankService {
  /** Whether cross-encoder reranking is active. Defaults to disabled. */
  private readonly enabled: boolean;

  /** Base URL of the cross-encoder rerank sidecar. */
  private readonly rerankServiceUrl: string;

  constructor(
    private readonly config: ConfigService,
    @InjectPinoLogger(RerankService.name)
    private readonly logger: PinoLogger,
  ) {
    // Default to DISABLED — rerank sidecar is an optional add-on service
    this.enabled = this.config.get<boolean>('RERANK_ENABLED') ?? false;
    this.rerankServiceUrl =
      this.config.get<string>('RERANK_SERVICE_URL') ?? 'http://rerank-sidecar:8010';
  }

  /**
   * Reranks the top-K results using a cross-encoder model.
   *
   * Returns the original `results` order when:
   * - `RERANK_ENABLED=false`
   * - The rerank sidecar is unreachable (connection refused)
   * - The request times out (10 s hard limit)
   * - The sidecar returns a 5xx response
   * - `results` is empty
   *
   * @param query   - Original search query text
   * @param results - Candidate results from Tier 2 (BM25 + dense + sparse → RRF → MMR)
   * @param topK    - Maximum number of results to send to and return from the sidecar.
   *                  Default 50 — sending all results reduces the sidecar's latency advantage.
   * @returns Reranked results list (same objects, reordered by cross-encoder scores)
   */
  async rerank(query: string, results: SearchResult[], topK = 50): Promise<SearchResult[]> {
    // Guard: nothing to rerank
    if (!results.length) {
      return [];
    }

    // Feature flag guard
    if (!this.enabled) {
      this.logger.debug(
        { resultCount: results.length },
        'rerank: disabled — returning original order',
      );
      return results;
    }

    // Slice to topK before sending — sidecar latency grows with document count
    const candidates = results.slice(0, topK);

    try {
      const reranked = await this.callRerankSidecar(query, candidates);
      this.logger.info(
        { query, inputCount: candidates.length, outputCount: reranked.length },
        'rerank: cross-encoder reranking complete',
      );
      return reranked;
    } catch (err) {
      // Graceful degradation — warn but never crash the search pipeline
      this.logger.warn(
        { error: String(err), query },
        'rerank: sidecar unavailable — falling back to original order',
      );
      return results;
    }
  }

  // ---------------------------------------------------------------------------
  // Private helpers
  // ---------------------------------------------------------------------------

  /**
   * Sends a rerank request to the cross-encoder sidecar and maps the
   * scored response back to the original SearchResult objects.
   *
   * Timeout: 10 s — fast models (MiniLM) should respond well within this.
   *
   * @param query      - Search query text
   * @param candidates - Candidate results to rerank (already sliced to topK)
   * @returns Reranked SearchResult array sorted by descending cross-encoder score
   * @throws Error if the sidecar returns a non-200 response or the request times out
   */
  private async callRerankSidecar(
    query: string,
    candidates: SearchResult[],
  ): Promise<SearchResult[]> {
    const url = `${this.rerankServiceUrl}/rerank`;

    this.logger.debug(
      { url, query, documentCount: candidates.length },
      'rerank: calling cross-encoder sidecar',
    );

    const body: RerankRequest = {
      query,
      documents: candidates.map((r) => r.content),
      top_k: candidates.length,
    };

    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      // 10 s timeout — cross-encoder inference on CPU/small GPU should be <5 s
      signal: AbortSignal.timeout(10_000),
    });

    if (!resp.ok) {
      const errBody = await resp.text();
      throw new Error(`rerank sidecar returned ${resp.status}: ${errBody}`);
    }

    const data = (await resp.json()) as RerankResponse;
    const scored = data.results ?? [];

    // Map scored indices back to the original SearchResult objects and update scores
    return scored
      .sort((a, b) => b.score - a.score) // ensure descending order (sidecar may vary)
      .map(({ index, score }) => ({
        ...candidates[index],
        // Replace the RRF/MMR score with the cross-encoder's more precise relevance score
        score: Number(score),
      }));
  }
}
