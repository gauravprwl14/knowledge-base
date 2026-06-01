import { Injectable } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectPinoLogger, PinoLogger } from 'nestjs-pino';

/**
 * Minimal Neo4j driver interface used by this service.
 * We import the driver lazily to avoid a hard dependency when Neo4j is disabled.
 */
interface Neo4jSession {
  run(
    cypher: string,
    params: Record<string, unknown>,
  ): Promise<{
    records: Array<{ get(key: string): unknown }>;
  }>;
  close(): Promise<void>;
}

interface Neo4jDriver {
  session(config?: { defaultAccessMode?: string }): Neo4jSession;
  close(): Promise<void>;
  verifyConnectivity(): Promise<void>;
}

/**
 * GraphExpansionService enriches retrieval results by following relationships
 * in the Neo4j knowledge graph.
 *
 * After an initial BM25 / dense / sparse retrieval phase, this service accepts
 * the retrieved `file_id` values and finds neighbouring files connected within
 * `maxHops` graph hops. The returned additional file IDs are injected into the
 * result set as context expansion, improving answer coherence for complex
 * multi-hop queries (e.g. "how does X relate to Y").
 *
 * The Neo4j connection is established lazily on the first call and reused
 * thereafter. If Neo4j is unavailable or `GRAPH_EXPANSION_ENABLED=false`,
 * an empty array is returned — the pipeline continues without graph context.
 *
 * Feature flag: controlled by `GRAPH_EXPANSION_ENABLED` env var. Defaults to `false`.
 *
 * Required env vars (when enabled):
 * - `NEO4J_URI`      — bolt:// or neo4j:// URI
 * - `NEO4J_USER`     — database username
 * - `NEO4J_PASSWORD` — database password
 */
@Injectable()
export class GraphExpansionService {
  /** Whether graph expansion is active. Defaults to disabled. */
  private readonly enabled: boolean;

  /** Neo4j connection URI (e.g. bolt://neo4j:7687). */
  private readonly neo4jUri: string;

  /** Neo4j authentication credentials. */
  private readonly neo4jUser: string;
  private readonly neo4jPassword: string;

  /**
   * Lazily-initialised Neo4j driver instance.
   * Created on first use to avoid startup errors when Neo4j is offline.
   */
  private driver: Neo4jDriver | null = null;

  constructor(
    private readonly config: ConfigService,
    @InjectPinoLogger(GraphExpansionService.name)
    private readonly logger: PinoLogger,
  ) {
    // Default to DISABLED — Neo4j graph expansion is an optional enrichment tier
    this.enabled = this.config.get<boolean>('GRAPH_EXPANSION_ENABLED') ?? false;
    this.neo4jUri = this.config.get<string>('NEO4J_URI') ?? 'bolt://neo4j:7687';
    this.neo4jUser = this.config.get<string>('NEO4J_USER') ?? 'neo4j';
    this.neo4jPassword = this.config.get<string>('NEO4J_PASSWORD') ?? '';
  }

  /**
   * Finds neighbouring file IDs for the given `fileIds` via Neo4j graph traversal.
   *
   * Uses a variable-length Cypher path `[*1..maxHops]` to find all files
   * connected to the retrieved files through any relationship type, constrained
   * to the same `userId` for multi-tenant isolation.
   *
   * Returns an empty array when:
   * - `GRAPH_EXPANSION_ENABLED=false`
   * - `fileIds` is empty
   * - Neo4j is unreachable (caught at debug level — non-fatal)
   * - The Cypher query returns no neighbours
   *
   * @param fileIds  - File IDs from the initial retrieval phase
   * @param userId   - Caller's user ID for graph-level tenant isolation
   * @param maxHops  - Maximum relationship depth to traverse (default 2)
   * @returns Array of additional file IDs to inject into search results
   */
  async expandWithGraph(
    fileIds: string[],
    userId: string,
    maxHops = 2,
  ): Promise<string[]> {
    // Feature flag guard — return empty immediately when disabled
    if (!this.enabled) {
      this.logger.debug({}, 'graph-expansion: disabled — skipping graph expansion');
      return [];
    }

    // No seed IDs to expand from — nothing to do
    if (!fileIds.length) {
      this.logger.debug({}, 'graph-expansion: empty fileIds — returning empty');
      return [];
    }

    try {
      const driver = await this.getDriver();
      return await this.runExpansionQuery(driver, fileIds, userId, maxHops);
    } catch (err) {
      // Non-fatal: log at debug level so it doesn't pollute operational logs
      // when Neo4j is intentionally offline (e.g. development environments)
      this.logger.debug(
        { error: String(err), fileIdCount: fileIds.length },
        'graph-expansion: Neo4j unavailable — returning empty',
      );
      return [];
    }
  }

  // ---------------------------------------------------------------------------
  // Private helpers
  // ---------------------------------------------------------------------------

  /**
   * Returns the Neo4j driver, creating it lazily on the first call.
   *
   * Lazy initialisation prevents startup failures when Neo4j is not running.
   * We verify connectivity immediately after creation to fail fast if the
   * URI or credentials are wrong.
   *
   * @returns Initialised and connectivity-verified Neo4j driver
   * @throws Error if the `neo4j-driver` package is unavailable or connection fails
   */
  private async getDriver(): Promise<Neo4jDriver> {
    if (this.driver) {
      return this.driver;
    }

    // Dynamic import so we do not hard-require neo4j-driver at module load time.
    // This keeps the service testable without a Neo4j installation.
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const neo4j = require('neo4j-driver') as {
      default: {
        driver(
          uri: string,
          auth: { scheme: string; principal: string; credentials: string },
        ): Neo4jDriver;
        auth: { basic(user: string, password: string): { scheme: string; principal: string; credentials: string } };
      };
    };

    this.logger.info(
      { uri: this.neo4jUri, user: this.neo4jUser },
      'graph-expansion: creating Neo4j driver',
    );

    this.driver = neo4j.default.driver(
      this.neo4jUri,
      neo4j.default.auth.basic(this.neo4jUser, this.neo4jPassword),
    );

    // Fail fast: verify we can actually connect before caching the driver
    await this.driver.verifyConnectivity();

    this.logger.info({}, 'graph-expansion: Neo4j driver connected');
    return this.driver;
  }

  /**
   * Executes the Cypher graph expansion query and returns the neighbour file IDs.
   *
   * Cypher semantics:
   * - Start at any `File` node whose `id` is in `fileIds` and `userId` matches
   * - Follow any relationship type in either direction for 1 to `maxHops` hops
   * - Land on `File` nodes with the same `userId` (tenant isolation)
   * - DISTINCT ensures we don't return the same neighbour twice
   * - The seed file IDs are excluded from results (only *new* neighbours returned)
   *
   * @param driver   - Active Neo4j driver
   * @param fileIds  - Seed file IDs from the retrieval phase
   * @param userId   - User ID for tenant isolation
   * @param maxHops  - Variable path length upper bound
   * @returns Distinct file IDs of graph neighbours (excluding seed IDs)
   */
  private async runExpansionQuery(
    driver: Neo4jDriver,
    fileIds: string[],
    userId: string,
    maxHops: number,
  ): Promise<string[]> {
    const session = driver.session({ defaultAccessMode: 'READ' });

    try {
      // Parameterised Cypher — never interpolate user data directly into the query
      const cypher = `
        MATCH (f:File)-[*1..${maxHops}]-(n:File {userId: $userId})
        WHERE f.id IN $fileIds
          AND f.userId = $userId
          AND n.id <> f.id
        RETURN DISTINCT n.id AS neighbourId
      `;

      this.logger.debug(
        { fileIdCount: fileIds.length, userId, maxHops },
        'graph-expansion: running Cypher expansion query',
      );

      const result = await session.run(cypher, { fileIds, userId });

      // Extract the neighbour IDs from the Cypher result records
      const neighbourIds = result.records
        .map((record) => String(record.get('neighbourId')))
        .filter((id) => !fileIds.includes(id)); // belt-and-braces: exclude seeds

      this.logger.info(
        { seedCount: fileIds.length, neighbourCount: neighbourIds.length, userId },
        'graph-expansion: expansion query complete',
      );

      return neighbourIds;
    } finally {
      // Always release the session back to the driver connection pool
      await session.close();
    }
  }
}
