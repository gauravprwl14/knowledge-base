import { Test, TestingModule } from "@nestjs/testing";
import { ConfigService } from "@nestjs/config";
import { getLoggerToken } from "nestjs-pino";
import { RerankService } from "./rerank.service";
import { SearchResult } from "./dto/search-response.dto";

/** Helper to create a minimal SearchResult. */
function makeResult(id: string, score: number, content?: string): SearchResult {
  return {
    id,
    fileId: `file-${id}`,
    filename: `${id}.md`,
    content: content ?? `Content for ${id}`,
    score,
    chunkIndex: 0,
  };
}

/** Build a ConfigService mock. */
function makeConfigMock(
  overrides: Record<string, unknown> = {},
): jest.Mocked<ConfigService> {
  return {
    get: jest.fn().mockImplementation((key: string) => {
      const defaults: Record<string, unknown> = {
        RERANK_ENABLED: false,
        RERANK_SERVICE_URL: "http://rerank-sidecar:8010",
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

describe("RerankService", () => {
  let service: RerankService;
  let fetchSpy: jest.SpyInstance;

  async function buildModule(
    configOverrides: Record<string, unknown> = {},
  ): Promise<TestingModule> {
    return Test.createTestingModule({
      providers: [
        RerankService,
        {
          provide: ConfigService,
          useValue: makeConfigMock(configOverrides),
        },
        { provide: getLoggerToken(RerankService.name), useValue: mockLogger },
      ],
    }).compile();
  }

  beforeEach(async () => {
    const module = await buildModule();
    service = module.get<RerankService>(RerankService);
    jest.clearAllMocks();
    fetchSpy = jest.spyOn(global, "fetch");
  });

  afterEach(() => {
    fetchSpy.mockRestore();
  });

  // ---------------------------------------------------------------------------
  // Empty input
  // ---------------------------------------------------------------------------

  describe("rerank() — empty input", () => {
    it("should return an empty array when results is empty", async () => {
      const output = await service.rerank("query", [], 50);
      expect(output).toEqual([]);
    });

    it("should NOT call fetch when results is empty", async () => {
      await service.rerank("query", [], 50);
      expect(fetchSpy).not.toHaveBeenCalled();
    });
  });

  // ---------------------------------------------------------------------------
  // Feature flag: RERANK_ENABLED=false (default)
  // ---------------------------------------------------------------------------

  describe("rerank() — disabled (default)", () => {
    it("should return original results when RERANK_ENABLED=false", async () => {
      const results = [makeResult("a", 0.9), makeResult("b", 0.7)];
      const output = await service.rerank("query", results, 10);
      expect(output).toEqual(results);
    });

    it("should NOT call fetch when disabled", async () => {
      const results = [makeResult("a", 0.9)];
      await service.rerank("query", results, 10);
      expect(fetchSpy).not.toHaveBeenCalled();
    });

    it("should log a debug message when disabled", async () => {
      await service.rerank("query", [makeResult("a", 0.9)], 10);
      expect(mockLogger.debug).toHaveBeenCalledWith(
        expect.objectContaining({ resultCount: 1 }),
        expect.stringContaining("disabled"),
      );
    });
  });

  // ---------------------------------------------------------------------------
  // Enabled mode — happy path
  // ---------------------------------------------------------------------------

  describe("rerank() — enabled, happy path", () => {
    let enabledService: RerankService;

    beforeEach(async () => {
      const module = await buildModule({ RERANK_ENABLED: true });
      enabledService = module.get<RerankService>(RerankService);
    });

    it("should call the rerank sidecar with query and document content", async () => {
      const results = [
        makeResult("a", 0.9, "Doc A content"),
        makeResult("b", 0.7, "Doc B content"),
      ];

      fetchSpy.mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          results: [
            { index: 1, score: 0.95 }, // b gets higher cross-encoder score
            { index: 0, score: 0.80 },
          ],
        }),
      } as unknown as Response);

      const output = await enabledService.rerank("test query", results, 50);

      expect(fetchSpy).toHaveBeenCalledTimes(1);

      const callBody = JSON.parse(fetchSpy.mock.calls[0][1].body as string) as {
        query: string;
        documents: string[];
        top_k: number;
      };
      expect(callBody.query).toBe("test query");
      expect(callBody.documents).toEqual(["Doc A content", "Doc B content"]);
    });

    it("should reorder results by cross-encoder score descending", async () => {
      const results = [
        makeResult("a", 0.9),
        makeResult("b", 0.7),
        makeResult("c", 0.5),
      ];

      fetchSpy.mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          results: [
            { index: 2, score: 0.98 }, // c gets highest cross-encoder score
            { index: 0, score: 0.75 },
            { index: 1, score: 0.60 },
          ],
        }),
      } as unknown as Response);

      const output = await enabledService.rerank("query", results, 50);

      expect(output[0].id).toBe("c"); // index 2 = c
      expect(output[1].id).toBe("a"); // index 0 = a
      expect(output[2].id).toBe("b"); // index 1 = b
    });

    it("should update scores with cross-encoder values", async () => {
      const results = [makeResult("a", 0.9), makeResult("b", 0.7)];

      fetchSpy.mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          results: [
            { index: 1, score: 0.95 },
            { index: 0, score: 0.80 },
          ],
        }),
      } as unknown as Response);

      const output = await enabledService.rerank("query", results, 50);

      // Scores should be from the cross-encoder, not the original bi-encoder scores
      expect(output[0].score).toBeCloseTo(0.95);
      expect(output[1].score).toBeCloseTo(0.80);
    });

    it("should preserve all other SearchResult fields when reranking", async () => {
      const original: SearchResult = {
        id: "chunk-x",
        fileId: "file-x",
        filename: "doc.md",
        content: "Important content",
        score: 0.8,
        chunkIndex: 3,
        webViewLink: "https://example.com",
        startSecs: 10,
        sourceType: "local",
        metadata: { key: "value" },
      };

      fetchSpy.mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          results: [{ index: 0, score: 0.99 }],
        }),
      } as unknown as Response);

      const output = await enabledService.rerank("query", [original], 50);

      expect(output[0]).toMatchObject({
        id: original.id,
        fileId: original.fileId,
        filename: original.filename,
        content: original.content,
        chunkIndex: original.chunkIndex,
        webViewLink: original.webViewLink,
        startSecs: original.startSecs,
        sourceType: original.sourceType,
        metadata: original.metadata,
      });
    });

    it("should slice results to topK before sending to sidecar", async () => {
      const results = Array.from({ length: 10 }, (_, i) =>
        makeResult(`chunk-${i}`, 1 - i * 0.05),
      );

      fetchSpy.mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          results: results.slice(0, 3).map((_, i) => ({ index: i, score: 0.9 - i * 0.1 })),
        }),
      } as unknown as Response);

      await enabledService.rerank("query", results, 3);

      const callBody = JSON.parse(fetchSpy.mock.calls[0][1].body as string) as {
        documents: string[];
        top_k: number;
      };
      // topK=3 means only 3 documents should be sent
      expect(callBody.documents).toHaveLength(3);
    });
  });

  // ---------------------------------------------------------------------------
  // Graceful fallback: sidecar unavailable
  // ---------------------------------------------------------------------------

  describe("rerank() — fallback: sidecar unavailable", () => {
    let enabledService: RerankService;

    beforeEach(async () => {
      const module = await buildModule({ RERANK_ENABLED: true });
      enabledService = module.get<RerankService>(RerankService);
    });

    it("should return original results when sidecar is unreachable (ECONNREFUSED)", async () => {
      const results = [makeResult("a", 0.9), makeResult("b", 0.7)];
      fetchSpy.mockRejectedValueOnce(new Error("ECONNREFUSED"));

      const output = await enabledService.rerank("query", results, 50);

      expect(output).toEqual(results);
    });

    it("should return original results when sidecar times out", async () => {
      const results = [makeResult("a", 0.9)];
      fetchSpy.mockRejectedValueOnce(
        Object.assign(new Error("The operation was aborted"), { name: "AbortError" }),
      );

      const output = await enabledService.rerank("query", results, 50);
      expect(output).toEqual(results);
    });

    it("should return original results when sidecar returns 5xx", async () => {
      const results = [makeResult("a", 0.9), makeResult("b", 0.7)];
      fetchSpy.mockResolvedValueOnce({
        ok: false,
        status: 503,
        text: async () => "Service Unavailable",
      } as unknown as Response);

      const output = await enabledService.rerank("query", results, 50);
      expect(output).toEqual(results);
    });

    it("should NOT throw when sidecar fails", async () => {
      const results = [makeResult("a", 0.9)];
      fetchSpy.mockRejectedValueOnce(new Error("network error"));

      await expect(
        enabledService.rerank("query", results, 50),
      ).resolves.not.toThrow();
    });

    it("should log a warning when sidecar is unavailable", async () => {
      const results = [makeResult("a", 0.9)];
      fetchSpy.mockRejectedValueOnce(new Error("connection refused"));

      await enabledService.rerank("query", results, 50);

      // Verify warn was called at least once
      expect(mockLogger.warn).toHaveBeenCalled();

      // The second argument (message) must reference falling back
      const [, message] = mockLogger.warn.mock.calls[0] as [unknown, string];
      expect(message).toContain("falling back");

      // The first argument (context object) must include the error string
      const [context] = mockLogger.warn.mock.calls[0] as [
        Record<string, unknown>,
      ];
      expect(String(context["error"])).toContain("connection refused");
    });
  });
});
