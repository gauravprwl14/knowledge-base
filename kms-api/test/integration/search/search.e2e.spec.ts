/**
 * Phase 0 — Search endpoint integration tests.
 *
 * Tests the search API endpoints via kms-api (which proxies to search-api).
 * Verifies that endpoints exist, accept valid params, and return proper shapes.
 *
 * Note: Result quality tests (finding specific content) require the full pipeline
 * (scan-worker + embed-worker + Qdrant running). Those are marked with `@requires-stack`.
 *
 * Run: cd kms-api && npm run test:integration -- --testPathPattern=search
 */

import { Test, TestingModule } from "@nestjs/testing";
import { INestApplication, ValidationPipe } from "@nestjs/common";
import request from "supertest";
import { AppModule } from "../../../src/app.module";
import { TestDatabaseHelper } from "../../helpers/test-database.helper";
import { ScanJobPublisher } from "../../../src/queue/publishers/scan-job.publisher";
import { EmbedJobPublisher } from "../../../src/queue/publishers/embed-job.publisher";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

async function createAndLoginUser(
  app: INestApplication,
  email: string,
  dbHelper: TestDatabaseHelper,
): Promise<string> {
  await request(app.getHttpServer())
    .post("/api/v1/auth/register")
    .send({
      email,
      password: "Password123!",
      confirmPassword: "Password123!",
    });

  await dbHelper.getClient().user.update({
    where: { email },
    data: { status: "ACTIVE" },
  });

  const loginRes = await request(app.getHttpServer())
    .post("/api/v1/auth/login")
    .send({ email, password: "Password123!" });

  return loginRes.body.data?.tokens?.accessToken;
}

// ---------------------------------------------------------------------------
// Test suite
// ---------------------------------------------------------------------------

describe("SearchController (e2e)", () => {
  let app: INestApplication;
  let dbHelper: TestDatabaseHelper;
  let token: string;

  beforeAll(async () => {
    const moduleFixture: TestingModule = await Test.createTestingModule({
      imports: [AppModule],
    })
      .overrideProvider(ScanJobPublisher)
      .useValue({ publish: jest.fn().mockResolvedValue(undefined) })
      .overrideProvider(EmbedJobPublisher)
      .useValue({ publish: jest.fn().mockResolvedValue(undefined) })
      .compile();

    app = moduleFixture.createNestApplication();
    app.useGlobalPipes(new ValidationPipe({ whitelist: true, transform: true }));
    app.setGlobalPrefix("api/v1");
    await app.init();

    dbHelper = new TestDatabaseHelper();
    await dbHelper.connect();
    await dbHelper.cleanDatabase();
    token = await createAndLoginUser(app, "search-test@example.com", dbHelper);
  });

  afterAll(async () => {
    await dbHelper.disconnect();
    await app.close();
  });

  // -------------------------------------------------------------------------
  // Endpoint availability and auth
  // -------------------------------------------------------------------------

  describe("GET /api/v1/search — endpoint availability", () => {
    it("returns 401 without auth token", async () => {
      await request(app.getHttpServer())
        .get("/api/v1/search?q=test")
        .expect(401);
    });

    it("returns 400 when query param is missing", async () => {
      await request(app.getHttpServer())
        .get("/api/v1/search")
        .set("Authorization", `Bearer ${token}`)
        .expect(400);
    });

    it("returns 400 when query is empty string", async () => {
      await request(app.getHttpServer())
        .get("/api/v1/search?q=")
        .set("Authorization", `Bearer ${token}`)
        .expect(400);
    });

    it("returns 200 with valid query (may have zero results)", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/search?q=test+content")
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      // Shape validation
      expect(res.body).toHaveProperty("data");
      expect(res.body.data).toHaveProperty("results");
      expect(Array.isArray(res.body.data.results)).toBe(true);
    });
  });

  // -------------------------------------------------------------------------
  // Search mode parameter
  // -------------------------------------------------------------------------

  describe("GET /api/v1/search — mode parameter", () => {
    const VALID_MODES = ["keyword", "semantic", "hybrid"];

    for (const mode of VALID_MODES) {
      it(`accepts mode=${mode}`, async () => {
        const res = await request(app.getHttpServer())
          .get(`/api/v1/search?q=test&mode=${mode}`)
          .set("Authorization", `Bearer ${token}`)
          .expect(200);

        expect(res.body.data).toHaveProperty("results");
      });
    }

    it("returns 400 for invalid mode value", async () => {
      await request(app.getHttpServer())
        .get("/api/v1/search?q=test&mode=invalid_mode")
        .set("Authorization", `Bearer ${token}`)
        .expect(400);
    });
  });

  // -------------------------------------------------------------------------
  // Response shape validation — P0-3 type mismatch check
  // -------------------------------------------------------------------------

  describe("GET /api/v1/search — response shape", () => {
    it("results array items have required fields matching SearchResult type", async () => {
      // Upload a file so there's something to search
      await request(app.getHttpServer())
        .post("/api/v1/files/upload")
        .set("Authorization", `Bearer ${token}`)
        .attach("file", Buffer.from("The knowledge base system is a second brain platform."), {
          filename: "test-search-doc.txt",
          contentType: "text/plain",
        });

      // Allow brief processing time (in real tests, wait for status=indexed)
      // For now we test shape even with empty results
      const res = await request(app.getHttpServer())
        .get("/api/v1/search?q=knowledge+base")
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      const body = res.body.data;
      expect(body).toHaveProperty("results");
      expect(body).toHaveProperty("total");
      expect(typeof body.total).toBe("number");

      // If results exist, validate their shape
      if (body.results.length > 0) {
        const result = body.results[0];

        // P0-3: These are the fields the frontend SearchResult type expects.
        // If any are missing or wrong type, the test documents the mismatch.
        expect(result).toHaveProperty("id");
        expect(typeof result.id).toBe("string");

        expect(result).toHaveProperty("fileId");
        expect(typeof result.fileId).toBe("string");

        expect(result).toHaveProperty("score");
        expect(typeof result.score).toBe("number"); // NOT string

        expect(result).toHaveProperty("content");
        expect(typeof result.content).toBe("string");

        // chunkIndex should be a number
        if ("chunkIndex" in result) {
          expect(typeof result.chunkIndex).toBe("number");
        }
      }
    });

    it("response includes searchType and took fields", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/search?q=test")
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      const body = res.body.data;
      // The search-api should return metadata about the search
      expect(body).toHaveProperty("searchType");
      expect(body).toHaveProperty("took");
      expect(typeof body.took).toBe("number");
    });
  });

  // -------------------------------------------------------------------------
  // Pagination
  // -------------------------------------------------------------------------

  describe("GET /api/v1/search — pagination", () => {
    it("accepts limit parameter (max 50)", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/search?q=test&limit=5")
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      expect(res.body.data.results.length).toBeLessThanOrEqual(5);
    });

    it("returns 400 for limit > 50", async () => {
      await request(app.getHttpServer())
        .get("/api/v1/search?q=test&limit=100")
        .set("Authorization", `Bearer ${token}`)
        .expect(400);
    });
  });
});
