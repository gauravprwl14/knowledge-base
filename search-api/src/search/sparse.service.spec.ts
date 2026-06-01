import { Test, TestingModule } from "@nestjs/testing";
import { ConfigService } from "@nestjs/config";
import { getLoggerToken } from "nestjs-pino";
import { SparseService } from "./sparse.service";

/** Build a ConfigService mock with the given overrides. */
function makeConfigMock(
  overrides: Record<string, unknown> = {},
): jest.Mocked<ConfigService> {
  return {
    get: jest.fn().mockImplementation((key: string) => {
      const defaults: Record<string, unknown> = {
        SPARSE_VECTORS_ENABLED: false,
        QDRANT_URL: "http://localhost:6333",
        QDRANT_COLLECTION: "kms_chunks",
        EMBED_WORKER_URL: "http://embed-worker:8004",
        ...overrides,
      };
      return defaults[key] ?? undefined;
    }),
  } as unknown as jest.Mocked<ConfigService>;
}

const mockLogger = {
  debug: jest.fn(),
  info: jest.fn(),
  warn: jest.fn(),
  error: jest.fn(),
  trace: jest.fn(),
};

/**
 * A valid sparse-vector response from embed-worker /embed/sparse.
 * BGE-M3 SPLADE format: parallel indices and values arrays.
 */
const MOCK_SPARSE_EMBED_RESPONSE = {
  indices: [42, 100, 200],
  values: [0.8, 0.5, 0.3],
};

/**
 * A valid Qdrant sparse search response (3 points).
 */
const MOCK_QDRANT_RESPONSE = {
  result: [
    {
      id: "chunk-001",
      score: 0.91,
      payload: {
        file_id: "file-001",
        filename: "architecture.md",
        content: "RAG pipeline architecture",
        chunk_index: 0,
      },
    },
    {
      id: "chunk-002",
      score: 0.75,
      payload: {
        file_id: "file-002",
        filename: "embedding.md",
        content: "BGE-M3 embedding model",
        chunk_index: 1,
      },
    },
  ],
};

describe("SparseService", () => {
  let service: SparseService;

  // We use jest.spyOn on global fetch to intercept HTTP calls
  let fetchSpy: jest.SpyInstance;

  async function buildModule(
    configOverrides: Record<string, unknown> = {},
  ): Promise<TestingModule> {
    return Test.createTestingModule({
      providers: [
        SparseService,
        {
          provide: ConfigService,
          useValue: makeConfigMock(configOverrides),
        },
        { provide: getLoggerToken(SparseService.name), useValue: mockLogger },
      ],
    }).compile();
  }

  beforeEach(async () => {
    const module = await buildModule();
    service = module.get<SparseService>(SparseService);
    jest.clearAllMocks();
    // Reset the fetch spy before each test
    fetchSpy = jest.spyOn(global, "fetch");
  });

  afterEach(() => {
    fetchSpy.mockRestore();
  });

  // ---------------------------------------------------------------------------
  // Feature flag: SPARSE_VECTORS_ENABLED=false (default)
  // ---------------------------------------------------------------------------

  describe("searchSparse() — disabled (default)", () => {
    it("should return an empty array when SPARSE_VECTORS_ENABLED=false", async () => {
      const result = await service.searchSparse("test query", "user-1", 10);
      expect(result).toEqual([]);
    });

    it("should NOT call fetch when disabled", async () => {
      await service.searchSparse("test query", "user-1", 10);
      expect(fetchSpy).not.toHaveBeenCalled();
    });

    it("should log a debug message when disabled", async () => {
      await service.searchSparse("test query", "user-1", 10);
      expect(mockLogger.debug).toHaveBeenCalledWith(
        {},
        expect.stringContaining("disabled"),
      );
    });
  });

  // ---------------------------------------------------------------------------
  // Enabled mode — happy path
  // ---------------------------------------------------------------------------

  describe("searchSparse() — enabled, happy path", () => {
    let enabledService: SparseService;

    beforeEach(async () => {
      const module = await buildModule({ SPARSE_VECTORS_ENABLED: true });
      enabledService = module.get<SparseService>(SparseService);
    });

    it("should call embed-worker /embed/sparse first, then Qdrant", async () => {
      fetchSpy
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          json: async () => MOCK_SPARSE_EMBED_RESPONSE,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          json: async () => MOCK_QDRANT_RESPONSE,
        } as unknown as Response);

      await enabledService.searchSparse("architecture", "user-1", 10);

      expect(fetchSpy).toHaveBeenCalledTimes(2);
      // First call should be to embed-worker
      expect(fetchSpy.mock.calls[0][0]).toContain("/embed/sparse");
      // Second call should be to Qdrant
      expect(fetchSpy.mock.calls[1][0]).toContain("/points/search");
    });

    it("should return SearchResult objects mapped from Qdrant payload", async () => {
      fetchSpy
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          json: async () => MOCK_SPARSE_EMBED_RESPONSE,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          json: async () => MOCK_QDRANT_RESPONSE,
        } as unknown as Response);

      const results = await enabledService.searchSparse("architecture", "user-1", 10);

      expect(results).toHaveLength(2);
      expect(results[0].id).toBe("chunk-001");
      expect(results[0].fileId).toBe("file-001");
      expect(results[0].score).toBeCloseTo(0.91);
      expect(results[0].content).toBe("RAG pipeline architecture");
    });

    it("should include the user_id filter in the Qdrant request body", async () => {
      fetchSpy
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_SPARSE_EMBED_RESPONSE,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_QDRANT_RESPONSE,
        } as unknown as Response);

      await enabledService.searchSparse("test", "target-user-99", 5);

      const qdrantCallBody = JSON.parse(fetchSpy.mock.calls[1][1].body as string) as {
        filter: { must: Array<{ key: string; match: { value?: string } }> };
      };
      const userFilter = qdrantCallBody.filter.must.find(
        (f) => f.key === "user_id",
      );
      expect(userFilter?.match?.value).toBe("target-user-99");
    });

    it("should include source_id filter in Qdrant request when sourceIds provided", async () => {
      fetchSpy
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_SPARSE_EMBED_RESPONSE,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_QDRANT_RESPONSE,
        } as unknown as Response);

      await enabledService.searchSparse("test", "user-1", 5, ["src-abc", "src-xyz"]);

      const qdrantCallBody = JSON.parse(fetchSpy.mock.calls[1][1].body as string) as {
        filter: { must: Array<{ key: string; match: { any?: string[] } }> };
      };
      const srcFilter = qdrantCallBody.filter.must.find(
        (f) => f.key === "source_id",
      );
      expect(srcFilter?.match?.any).toEqual(["src-abc", "src-xyz"]);
    });

    it("should use the named vector format in the Qdrant request body", async () => {
      fetchSpy
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_SPARSE_EMBED_RESPONSE,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_QDRANT_RESPONSE,
        } as unknown as Response);

      await enabledService.searchSparse("test", "user-1", 5);

      const qdrantCallBody = JSON.parse(fetchSpy.mock.calls[1][1].body as string) as {
        vector: { name: string; vector: { indices: number[]; values: number[] } };
      };
      expect(qdrantCallBody.vector.name).toBe("sparse");
      expect(Array.isArray(qdrantCallBody.vector.vector.indices)).toBe(true);
      expect(Array.isArray(qdrantCallBody.vector.vector.values)).toBe(true);
    });

    it("should return an empty array when Qdrant returns no results", async () => {
      fetchSpy
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_SPARSE_EMBED_RESPONSE,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: true,
          json: async () => ({ result: [] }),
        } as unknown as Response);

      const results = await enabledService.searchSparse("nothing", "user-1", 10);
      expect(results).toEqual([]);
    });
  });

  // ---------------------------------------------------------------------------
  // Graceful fallback: embed-worker returns 404
  // ---------------------------------------------------------------------------

  describe("searchSparse() — fallback: embed-worker 404", () => {
    let enabledService: SparseService;

    beforeEach(async () => {
      const module = await buildModule({ SPARSE_VECTORS_ENABLED: true });
      enabledService = module.get<SparseService>(SparseService);
    });

    it("should return an empty array when embed-worker /embed/sparse returns 404", async () => {
      fetchSpy.mockResolvedValueOnce({
        ok: false,
        status: 404,
        text: async () => "Not Found",
      } as unknown as Response);

      const result = await enabledService.searchSparse("test", "user-1", 10);
      expect(result).toEqual([]);
    });

    it("should NOT throw when embed-worker is unavailable (graceful fallback)", async () => {
      fetchSpy.mockRejectedValueOnce(new Error("ECONNREFUSED"));
      await expect(
        enabledService.searchSparse("test", "user-1", 10),
      ).resolves.toEqual([]);
    });

    it("should log a warning on embed-worker failure", async () => {
      fetchSpy.mockRejectedValueOnce(new Error("network failure"));

      await enabledService.searchSparse("test", "user-1", 10);

      expect(mockLogger.warn).toHaveBeenCalledWith(
        expect.objectContaining({ error: expect.stringContaining("network failure") }),
        expect.stringContaining("sparse"),
      );
    });
  });

  // ---------------------------------------------------------------------------
  // Graceful fallback: Qdrant unavailable
  // ---------------------------------------------------------------------------

  describe("searchSparse() — fallback: Qdrant failure", () => {
    let enabledService: SparseService;

    beforeEach(async () => {
      const module = await buildModule({ SPARSE_VECTORS_ENABLED: true });
      enabledService = module.get<SparseService>(SparseService);
    });

    it("should return an empty array when Qdrant returns a 5xx error", async () => {
      fetchSpy
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_SPARSE_EMBED_RESPONSE,
        } as unknown as Response)
        .mockResolvedValueOnce({
          ok: false,
          status: 503,
          text: async () => "Service Unavailable",
        } as unknown as Response);

      const result = await enabledService.searchSparse("test", "user-1", 10);
      expect(result).toEqual([]);
    });

    it("should NOT throw when Qdrant connection is refused", async () => {
      fetchSpy
        .mockResolvedValueOnce({
          ok: true,
          json: async () => MOCK_SPARSE_EMBED_RESPONSE,
        } as unknown as Response)
        .mockRejectedValueOnce(new Error("ECONNREFUSED"));

      await expect(
        enabledService.searchSparse("test", "user-1", 10),
      ).resolves.toEqual([]);
    });
  });
});
