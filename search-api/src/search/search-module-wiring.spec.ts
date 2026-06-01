/**
 * Phase 0 — RED tests documenting P1-1: MMRService, RerankService, SparseService,
 * QueryExpansionService, and GraphExpansionService are implemented and unit-tested
 * but are NOT registered in SearchModule.providers[].
 *
 * STATUS: ❌ EXPECTED TO FAIL until Phase 2 Task 2.1 is complete.
 *
 * Root cause: search-api/src/search/search.module.ts providers array contains only:
 *   [SearchService, Bm25Service, SemanticService, RrfService]
 * The five new ranking/expansion services are missing from this array.
 * They are dead code — never injected into SearchService, never called at runtime.
 *
 * Fix (Phase 2 Task 2.1):
 *   - Add MmrService, RerankService, SparseService, QueryExpansionService,
 *     GraphExpansionService to SearchModule.providers[]
 *   - Wire them into SearchService constructor + search pipeline
 *   - Regression test: this file must go GREEN after the fix
 */

import { Test, TestingModule } from "@nestjs/testing";
import { ConfigModule, ConfigService } from "@nestjs/config";
import { SearchModule } from "./search.module";
import { MmrService } from "./mmr.service";
import { RerankService } from "./rerank.service";
import { SparseService } from "./sparse.service";
import { QueryExpansionService } from "./query-expansion.service";
import { GraphExpansionService } from "./graph-expansion.service";
import { SearchService } from "./search.service";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Creates a minimal SearchModule testing context with config mocked. */
async function buildSearchModule(): Promise<TestingModule> {
  return Test.createTestingModule({
    imports: [
      ConfigModule.forRoot({ isGlobal: true }),
      SearchModule,
    ],
  })
    .overrideProvider(ConfigService)
    .useValue({
      get: (key: string) => {
        const defaults: Record<string, unknown> = {
          MMR_ENABLED: false,
          RERANK_ENABLED: false,
          SPARSE_VECTORS_ENABLED: false,
          QUERY_EXPANSION_ENABLED: false,
          GRAPH_EXPANSION_ENABLED: false,
          RERANK_SERVICE_URL: "http://rerank:8080",
          EMBED_WORKER_URL: "http://embed-worker:8011",
          NEO4J_URI: "bolt://neo4j:7687",
          NEO4J_USER: "neo4j",
          NEO4J_PASSWORD: "password",
          DATABASE_URL: "postgresql://test:test@localhost:5432/testdb",
        };
        return defaults[key];
      },
    })
    .compile();
}

// ---------------------------------------------------------------------------
// P1-1 Regression tests — FAIL until Phase 2 Task 2.1
// ---------------------------------------------------------------------------

describe("SearchModule — P1-1: missing service providers", () => {
  let module: TestingModule;

  beforeAll(async () => {
    module = await buildSearchModule();
  });

  afterAll(async () => {
    await module.close();
  });

  /**
   * FAIL EXPECTED: MmrService must be injectable from SearchModule.
   * Currently throws because not in providers[].
   */
  it("MmrService should be injectable from SearchModule", () => {
    // ❌ FAILS — throws "Nest could not find MmrService" until registered
    expect(() => module.get(MmrService)).not.toThrow(
      // prettier-ignore
      "P1-1: MmrService is not in SearchModule.providers[]. " +
      "MMR reranking is dead code — never executed during search. " +
      "Fix: add MmrService to SearchModule.providers[].",
    );
  });

  it("RerankService should be injectable from SearchModule", () => {
    // ❌ FAILS
    expect(() => module.get(RerankService)).not.toThrow(
      "P1-1: RerankService is not in SearchModule.providers[]. " +
      "Cross-encoder reranking is dead code.",
    );
  });

  it("SparseService should be injectable from SearchModule", () => {
    // ❌ FAILS
    expect(() => module.get(SparseService)).not.toThrow(
      "P1-1: SparseService is not in SearchModule.providers[]. " +
      "BGE-M3 sparse vector search is dead code.",
    );
  });

  it("QueryExpansionService should be injectable from SearchModule", () => {
    // ❌ FAILS
    expect(() => module.get(QueryExpansionService)).not.toThrow(
      "P1-1: QueryExpansionService is not in SearchModule.providers[]. " +
      "Query vocabulary expansion is dead code.",
    );
  });

  it("GraphExpansionService should be injectable from SearchModule", () => {
    // ❌ FAILS
    expect(() => module.get(GraphExpansionService)).not.toThrow(
      "P1-1: GraphExpansionService is not in SearchModule.providers[]. " +
      "Neo4j graph result expansion is dead code.",
    );
  });

  it("SearchService should have MmrService injected into its pipeline", () => {
    // ❌ FAILS — SearchService constructor only takes bm25, semantic, rrf
    const searchService = module.get(SearchService);
    // Inspect via prototype reflection
    const privateFields = Object.keys(
      (searchService as unknown as Record<string, unknown>),
    );
    expect(privateFields.some((k) => k.toLowerCase().includes("mmr"))).toBe(
      // prettier-ignore
      true,
      // prettier-ignore
      "P1-1: SearchService has no 'mmr' dependency. " +
      "MmrService must be injected and used in the search pipeline.",
    );
  });
});

// ---------------------------------------------------------------------------
// Currently working providers — PASS now
// ---------------------------------------------------------------------------

describe("SearchModule — currently registered providers (baseline)", () => {
  let module: TestingModule;

  beforeAll(async () => {
    module = await buildSearchModule();
  });

  afterAll(async () => {
    await module.close();
  });

  it("SearchService is injectable", () => {
    // ✅ PASSES now
    expect(() => module.get(SearchService)).not.toThrow();
  });

  it("Bm25Service is injectable", async () => {
    const { Bm25Service } = await import("./bm25.service");
    // ✅ PASSES now
    expect(() => module.get(Bm25Service)).not.toThrow();
  });

  it("SemanticService is injectable", async () => {
    const { SemanticService } = await import("./semantic.service");
    // ✅ PASSES now
    expect(() => module.get(SemanticService)).not.toThrow();
  });

  it("RrfService is injectable", async () => {
    const { RrfService } = await import("./rrf.service");
    // ✅ PASSES now
    expect(() => module.get(RrfService)).not.toThrow();
  });
});
