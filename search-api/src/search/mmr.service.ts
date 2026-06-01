import { Injectable } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectPinoLogger, PinoLogger } from 'nestjs-pino';
import { SearchResult } from './dto/search-response.dto';

/**
 * MmrService implements Maximal Marginal Relevance (MMR) reranking.
 *
 * MMR balances relevance and diversity in search results by penalising
 * candidates that are semantically similar to already-selected results.
 *
 * Formula (Carbonell & Goldstein 1998):
 * ```
 * argmax_d [ λ * sim(query, d) - (1-λ) * max_{s ∈ S} sim(d, s) ]
 * ```
 * where:
 * - `S` is the set of already-selected documents
 * - `λ` controls the relevance–diversity trade-off (0 = diversity, 1 = relevance)
 *
 * This implementation uses document scores as a proxy for query similarity
 * (no raw vectors are stored in the SearchResult), and uses the absolute
 * score difference as a proxy for inter-document similarity.
 *
 * Feature flag: controlled by `MMR_ENABLED` env var (defaults to `true`).
 */
@Injectable()
export class MmrService {
  /** Whether MMR reranking is active. Defaults to enabled. */
  private readonly enabled: boolean;

  constructor(
    private readonly config: ConfigService,
    @InjectPinoLogger(MmrService.name)
    private readonly logger: PinoLogger,
  ) {
    // Default to enabled when var is absent — safe for new deployments
    this.enabled = this.config.get<boolean>('MMR_ENABLED') ?? true;
  }

  /**
   * Reranks a list of search results using Maximal Marginal Relevance.
   *
   * When `MMR_ENABLED=false` or there is only one result, the original
   * order is returned unchanged.
   *
   * Since raw embedding vectors are not stored on `SearchResult`, this
   * implementation uses the normalised relevance `score` as a stand-in for
   * query–document similarity, and models inter-document similarity as
   * `1 - |score_a - score_b|` (documents with similar relevance scores are
   * assumed to be topically similar — a conservative approximation).
   *
   * @param results - Input results from RRF fusion, sorted by descending score
   * @param lambda  - Trade-off λ ∈ [0, 1]: 1.0 = pure relevance, 0.0 = pure diversity.
   *                  Default 0.7 — heavily weighted toward relevance per spec.
   * @param limit   - Number of results to return
   * @returns Reranked results list, length ≤ min(results.length, limit)
   */
  rerank(results: SearchResult[], lambda = 0.7, limit: number): SearchResult[] {
    // Guard: nothing to rerank
    if (!results.length) {
      this.logger.debug({ limit }, 'mmr: empty input — returning empty array');
      return [];
    }

    // Feature flag: skip reranking if disabled
    if (!this.enabled) {
      this.logger.debug({ resultCount: results.length }, 'mmr: disabled — returning original order');
      return results.slice(0, limit);
    }

    // Only one result — MMR would have no effect; skip to avoid useless overhead
    if (results.length === 1) {
      this.logger.debug({}, 'mmr: single result — returning as-is');
      return results.slice(0, limit);
    }

    // Clamp lambda to [0, 1] to prevent nonsensical weighting
    const clampedLambda = Math.max(0, Math.min(1, lambda));

    // MMR greedy selection loop:
    // 1. Maintain a set of "remaining" candidates (not yet selected).
    // 2. At each step, pick the candidate that maximises the MMR score.
    // 3. Move the winner from remaining → selected.
    const selected: SearchResult[] = [];
    const remaining: SearchResult[] = [...results];

    while (selected.length < limit && remaining.length > 0) {
      let bestIdx = 0;
      let bestScore = -Infinity;

      for (let i = 0; i < remaining.length; i++) {
        const candidate = remaining[i];

        // Relevance component: higher score = more relevant to the query
        const relevance = candidate.score;

        // Redundancy component: maximum similarity to any already-selected result.
        // Similarity proxy: 1 - |score_cand - score_selected|
        // Two docs with the same score are considered maximally similar (sim=1).
        // Two docs with score difference of 1.0 are considered maximally dissimilar (sim=0).
        let maxSimilarity = 0;
        for (const sel of selected) {
          const similarity = 1 - Math.abs(candidate.score - sel.score);
          if (similarity > maxSimilarity) {
            maxSimilarity = similarity;
          }
        }

        // MMR score = λ * relevance - (1-λ) * max_similarity
        // First iteration: selected is empty, so maxSimilarity=0 → picks highest relevance
        const mmrScore = clampedLambda * relevance - (1 - clampedLambda) * maxSimilarity;

        if (mmrScore > bestScore) {
          bestScore = mmrScore;
          bestIdx = i;
        }
      }

      // Move the best candidate to the selected list
      const [winner] = remaining.splice(bestIdx, 1);
      selected.push(winner);
    }

    this.logger.debug(
      {
        inputCount: results.length,
        selectedCount: selected.length,
        lambda: clampedLambda,
        limit,
      },
      'mmr: reranking complete',
    );

    return selected;
  }
}
