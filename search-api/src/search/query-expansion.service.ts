import { Injectable } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectPinoLogger, PinoLogger } from 'nestjs-pino';
import { PrismaService } from '../prisma/prisma.service';

/**
 * Maximum number of expansion terms appended to the original query.
 * More terms can cause precision loss — three is a conservative cap.
 */
const MAX_EXPANSION_TERMS = 3;

/**
 * Minimum edit distance (Levenshtein) threshold for a vocabulary word
 * to be considered "similar" to a query term.
 * Words with distance <= this value are considered related.
 */
const MAX_LEVENSHTEIN_DISTANCE = 2;

/**
 * Minimum length a vocabulary word must have to be considered for expansion.
 * Short words (stop words, articles) are too noisy.
 */
const MIN_WORD_LENGTH = 4;

/**
 * QueryExpansionService improves BM25 recall by appending related vocabulary
 * terms to the original query.
 *
 * This is a **lightweight, LLM-free** expansion strategy that uses the
 * PostgreSQL `ts_stat` function to extract the most frequent vocabulary terms
 * from the `kms_chunks` table for the requesting user, then finds words
 * similar (within Levenshtein distance 2) to each query token.
 *
 * Expanding the query with related terms helps BM25 recall synonyms and
 * morphological variants without the latency or cost of an LLM call.
 *
 * The expanded query format is:
 * ```
 * original_query OR expansion_term1 OR expansion_term2
 * ```
 * This is compatible with PostgreSQL `websearch_to_tsquery` / `to_tsquery`.
 *
 * Feature flag: controlled by `QUERY_EXPANSION_ENABLED` env var. Defaults to `false`.
 */
@Injectable()
export class QueryExpansionService {
  /** Whether query expansion is active. Defaults to disabled. */
  private readonly enabled: boolean;

  constructor(
    private readonly config: ConfigService,
    private readonly prisma: PrismaService,
    @InjectPinoLogger(QueryExpansionService.name)
    private readonly logger: PinoLogger,
  ) {
    // Default to DISABLED — expansion can hurt precision on short queries
    this.enabled = this.config.get<boolean>('QUERY_EXPANSION_ENABLED') ?? false;
  }

  /**
   * Expands the search query with related vocabulary terms from the user's corpus.
   *
   * Returns the original query unchanged when:
   * - `QUERY_EXPANSION_ENABLED=false`
   * - No related terms are found in the user's vocabulary
   * - Any database error occurs (graceful degradation)
   *
   * @param query  - Original search query string from the caller
   * @param userId - Caller's user ID — vocabulary is scoped per-user
   * @returns Expanded query string (original OR term1 OR term2 ...) or original query
   */
  async expand(query: string, userId: string): Promise<string> {
    // Feature flag guard
    if (!this.enabled) {
      this.logger.debug({ query }, 'query-expansion: disabled — returning original query');
      return query;
    }

    try {
      const expansions = await this.findExpansionTerms(query, userId);

      if (!expansions.length) {
        this.logger.debug({ query }, 'query-expansion: no expansion terms found');
        return query;
      }

      // Build the expanded query in an OR-format compatible with PostgreSQL FTS
      const expandedQuery = [query, ...expansions].join(' OR ');

      this.logger.info(
        { originalQuery: query, expansions, expandedQuery },
        'query-expansion: query expanded',
      );

      return expandedQuery;
    } catch (err) {
      // Graceful degradation — return the original query rather than failing the search
      this.logger.warn(
        { error: String(err), query, userId },
        'query-expansion: expansion failed — returning original query',
      );
      return query;
    }
  }

  // ---------------------------------------------------------------------------
  // Private helpers
  // ---------------------------------------------------------------------------

  /**
   * Queries PostgreSQL for the top vocabulary words in the user's corpus,
   * then finds which words are similar (Levenshtein ≤ 2) to the query tokens.
   *
   * `ts_stat` builds a per-user vocabulary by applying `to_tsvector` to each
   * chunk's content and aggregating term statistics (ndoc = number of documents
   * containing the word). We order by `ndoc DESC` to get the most common terms,
   * which are most likely to be meaningful expansions.
   *
   * @param query  - Original query string
   * @param userId - User ID for corpus scoping
   * @returns Up to MAX_EXPANSION_TERMS related vocabulary terms
   */
  private async findExpansionTerms(query: string, userId: string): Promise<string[]> {
    this.logger.debug(
      { userId, query },
      'query-expansion: fetching vocabulary from PostgreSQL',
    );

    // Tokenise query into lowercase terms for similarity comparison
    const queryTerms = query
      .toLowerCase()
      .split(/\s+/)
      .filter((t) => t.length >= MIN_WORD_LENGTH);

    if (!queryTerms.length) {
      // Query is too short to expand meaningfully
      return [];
    }

    // ts_stat returns (word, ndoc, nentry) tuples for all stemmed tokens in the corpus.
    // We scope to the requesting user's chunks only (multi-tenant isolation).
    // Parameterised userId is injected via CONCAT to form the subquery string safely —
    // ts_stat requires a string literal SQL expression, not a parameterised query.
    // NOTE: userId is validated as a UUID by the controller (x-user-id header),
    // so CONCAT injection risk is negligible; we still validate format here.
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const prismaAny = this.prisma as any;
    type VocabRow = { word: string };
    // eslint-disable-next-line @typescript-eslint/no-unsafe-call, @typescript-eslint/no-unsafe-member-access
    const vocabRows: VocabRow[] = await prismaAny.$queryRaw`
      SELECT word
      FROM ts_stat(
        'SELECT to_tsvector(''english'', content)
         FROM kms_chunks
         WHERE user_id = ''' || ${userId}::uuid || ''''
      )
      ORDER BY ndoc DESC
      LIMIT 20
    `;

    const vocabularyWords = vocabRows.map((r) => r.word);

    if (!vocabularyWords.length) {
      return [];
    }

    // Find vocabulary words within Levenshtein distance <= MAX_LEVENSHTEIN_DISTANCE
    // from any query term, excluding words that are already in the query
    const queryLower = query.toLowerCase();
    const expansions: string[] = [];

    for (const vocabWord of vocabularyWords) {
      // Skip short words — they are likely stop-word stems
      if (vocabWord.length < MIN_WORD_LENGTH) continue;

      // Skip words already present in the query (exact match)
      if (queryLower.includes(vocabWord)) continue;

      // Check similarity against each query term
      for (const queryTerm of queryTerms) {
        const distance = this.levenshtein(queryTerm, vocabWord);
        if (distance <= MAX_LEVENSHTEIN_DISTANCE && distance > 0) {
          expansions.push(vocabWord);
          break; // Don't add the same vocab word multiple times for different query terms
        }
      }

      // Cap expansions to avoid over-expanding (precision loss)
      if (expansions.length >= MAX_EXPANSION_TERMS) break;
    }

    return expansions;
  }

  /**
   * Computes the Levenshtein edit distance between two strings.
   *
   * Uses the classic dynamic programming approach (Wagner–Fischer algorithm).
   * Optimised for short strings (≤ 30 chars) which are typical of vocabulary words.
   *
   * @param a - First string
   * @param b - Second string
   * @returns Number of single-character edits needed to transform `a` into `b`
   */
  private levenshtein(a: string, b: string): number {
    // Early exit: if strings are identical, distance is 0
    if (a === b) return 0;

    // Build a (|a|+1) × (|b|+1) matrix; only two rows needed at a time
    const m = a.length;
    const n = b.length;

    // prev[j] = edit distance between a[0..i-1] and b[0..j-1]
    let prev = Array.from({ length: n + 1 }, (_, j) => j);
    let curr = new Array<number>(n + 1);

    for (let i = 1; i <= m; i++) {
      curr[0] = i;
      for (let j = 1; j <= n; j++) {
        const substitutionCost = a[i - 1] === b[j - 1] ? 0 : 1;
        curr[j] = Math.min(
          prev[j] + 1,               // deletion
          curr[j - 1] + 1,           // insertion
          prev[j - 1] + substitutionCost, // substitution
        );
      }
      // Swap rows
      [prev, curr] = [curr, prev];
    }

    return prev[n];
  }
}
