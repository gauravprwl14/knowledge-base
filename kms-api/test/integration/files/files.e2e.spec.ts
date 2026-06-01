/**
 * Phase 0 — Files module integration tests.
 *
 * Tests the file upload, listing, retrieval, and deletion endpoints.
 * Requires the full stack to be running (postgres + rabbitmq + minio).
 *
 * Run: cd kms-api && npm run test:integration -- --testPathPattern=files
 */

import { Test, TestingModule } from "@nestjs/testing";
import { INestApplication, ValidationPipe } from "@nestjs/common";
import request from "supertest";
import * as fs from "fs";
import * as path from "path";
import { AppModule } from "../../../src/app.module";
import { TestDatabaseHelper } from "../../helpers/test-database.helper";
import { ScanJobPublisher } from "../../../src/queue/publishers/scan-job.publisher";
import { EmbedJobPublisher } from "../../../src/queue/publishers/embed-job.publisher";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Register + activate a user and return { token, userId } */
async function createAndLoginUser(
  app: INestApplication,
  email: string,
  password = "Password123!",
): Promise<{ token: string; userId: string }> {
  await request(app.getHttpServer())
    .post("/api/v1/auth/register")
    .send({ email, password, confirmPassword: password });

  // Activate via Prisma (skip email verification in tests)
  // The dbHelper is passed externally; here we rely on test setup activating the user
  const loginRes = await request(app.getHttpServer())
    .post("/api/v1/auth/login")
    .send({ email, password });

  return {
    token: loginRes.body.data?.tokens?.accessToken,
    userId: loginRes.body.data?.user?.id,
  };
}

// ---------------------------------------------------------------------------
// Test suite
// ---------------------------------------------------------------------------

describe("FilesController (e2e)", () => {
  let app: INestApplication;
  let dbHelper: TestDatabaseHelper;
  let token: string;
  let userId: string;

  beforeAll(async () => {
    const moduleFixture: TestingModule = await Test.createTestingModule({
      imports: [AppModule],
    })
      // Mock queue publishers so tests don't need a live RabbitMQ for basic ops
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
  });

  afterAll(async () => {
    await dbHelper.disconnect();
    await app.close();
  });

  beforeEach(async () => {
    await dbHelper.cleanDatabase();

    // Create and activate test user
    const prisma = dbHelper.getClient();
    await request(app.getHttpServer())
      .post("/api/v1/auth/register")
      .send({
        email: "files-test@example.com",
        password: "Password123!",
        confirmPassword: "Password123!",
      });

    await prisma.user.update({
      where: { email: "files-test@example.com" },
      data: { status: "ACTIVE" },
    });

    const loginRes = await request(app.getHttpServer())
      .post("/api/v1/auth/login")
      .send({ email: "files-test@example.com", password: "Password123!" });

    token = loginRes.body.data?.tokens?.accessToken;
    userId = loginRes.body.data?.user?.id;
  });

  // -------------------------------------------------------------------------
  // GET /files — list files
  // -------------------------------------------------------------------------

  describe("GET /api/v1/files", () => {
    it("returns empty list when no files uploaded", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/files")
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      expect(res.body.data).toBeDefined();
      expect(Array.isArray(res.body.data.files)).toBe(true);
      expect(res.body.data.files).toHaveLength(0);
    });

    it("returns 401 without auth token", async () => {
      await request(app.getHttpServer()).get("/api/v1/files").expect(401);
    });

    it("returns pagination metadata", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/files")
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      expect(res.body.data).toHaveProperty("total");
      expect(res.body.data).toHaveProperty("page");
      expect(res.body.data).toHaveProperty("limit");
    });
  });

  // -------------------------------------------------------------------------
  // POST /files/upload — upload a file
  // -------------------------------------------------------------------------

  describe("POST /api/v1/files/upload", () => {
    it("accepts a plain text file upload", async () => {
      const res = await request(app.getHttpServer())
        .post("/api/v1/files/upload")
        .set("Authorization", `Bearer ${token}`)
        .attach("file", Buffer.from("Phase 0 test content"), {
          filename: "test-document.txt",
          contentType: "text/plain",
        })
        .expect(201);

      expect(res.body.data).toHaveProperty("id");
      expect(res.body.data).toHaveProperty("name", "test-document.txt");
      expect(res.body.data).toHaveProperty("mimeType", "text/plain");
      expect(res.body.data.status).toMatch(/^(PENDING|PROCESSING)$/);
    });

    it("returns 400 when no file attached", async () => {
      await request(app.getHttpServer())
        .post("/api/v1/files/upload")
        .set("Authorization", `Bearer ${token}`)
        .expect(400);
    });

    it("returns 401 without auth token", async () => {
      await request(app.getHttpServer())
        .post("/api/v1/files/upload")
        .attach("file", Buffer.from("content"), {
          filename: "test.txt",
          contentType: "text/plain",
        })
        .expect(401);
    });

    it("uploaded file appears in GET /files list", async () => {
      await request(app.getHttpServer())
        .post("/api/v1/files/upload")
        .set("Authorization", `Bearer ${token}`)
        .attach("file", Buffer.from("Searchable content here"), {
          filename: "my-note.txt",
          contentType: "text/plain",
        })
        .expect(201);

      const listRes = await request(app.getHttpServer())
        .get("/api/v1/files")
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      expect(listRes.body.data.files).toHaveLength(1);
      expect(listRes.body.data.files[0].name).toBe("my-note.txt");
    });
  });

  // -------------------------------------------------------------------------
  // GET /files/:id — get single file
  // -------------------------------------------------------------------------

  describe("GET /api/v1/files/:id", () => {
    it("returns file details for an existing file", async () => {
      const uploadRes = await request(app.getHttpServer())
        .post("/api/v1/files/upload")
        .set("Authorization", `Bearer ${token}`)
        .attach("file", Buffer.from("content"), {
          filename: "detail-test.txt",
          contentType: "text/plain",
        });

      const fileId = uploadRes.body.data.id;

      const res = await request(app.getHttpServer())
        .get(`/api/v1/files/${fileId}`)
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      expect(res.body.data.id).toBe(fileId);
      expect(res.body.data.name).toBe("detail-test.txt");
    });

    it("returns 404 for non-existent file", async () => {
      const fakeId = "00000000-0000-0000-0000-000000000000";
      await request(app.getHttpServer())
        .get(`/api/v1/files/${fakeId}`)
        .set("Authorization", `Bearer ${token}`)
        .expect(404);
    });

    it("returns 403 when accessing another user's file", async () => {
      // Create file as user A
      const uploadRes = await request(app.getHttpServer())
        .post("/api/v1/files/upload")
        .set("Authorization", `Bearer ${token}`)
        .attach("file", Buffer.from("private content"), {
          filename: "private.txt",
          contentType: "text/plain",
        });
      const fileId = uploadRes.body.data.id;

      // Create user B
      await request(app.getHttpServer())
        .post("/api/v1/auth/register")
        .send({
          email: "user-b@example.com",
          password: "Password123!",
          confirmPassword: "Password123!",
        });
      await dbHelper.getClient().user.update({
        where: { email: "user-b@example.com" },
        data: { status: "ACTIVE" },
      });
      const loginB = await request(app.getHttpServer())
        .post("/api/v1/auth/login")
        .send({ email: "user-b@example.com", password: "Password123!" });
      const tokenB = loginB.body.data?.tokens?.accessToken;

      // User B cannot access user A's file (IDOR check)
      await request(app.getHttpServer())
        .get(`/api/v1/files/${fileId}`)
        .set("Authorization", `Bearer ${tokenB}`)
        .expect(403);
    });
  });

  // -------------------------------------------------------------------------
  // DELETE /files/:id — soft-delete file
  // -------------------------------------------------------------------------

  describe("DELETE /api/v1/files/:id", () => {
    it("soft-deletes an existing file", async () => {
      const uploadRes = await request(app.getHttpServer())
        .post("/api/v1/files/upload")
        .set("Authorization", `Bearer ${token}`)
        .attach("file", Buffer.from("to be deleted"), {
          filename: "delete-me.txt",
          contentType: "text/plain",
        });
      const fileId = uploadRes.body.data.id;

      await request(app.getHttpServer())
        .delete(`/api/v1/files/${fileId}`)
        .set("Authorization", `Bearer ${token}`)
        .expect(200);

      // File no longer appears in list
      const listRes = await request(app.getHttpServer())
        .get("/api/v1/files")
        .set("Authorization", `Bearer ${token}`)
        .expect(200);
      const ids = listRes.body.data.files.map((f: { id: string }) => f.id);
      expect(ids).not.toContain(fileId);
    });

    it("returns 404 when deleting non-existent file", async () => {
      const fakeId = "00000000-0000-0000-0000-000000000000";
      await request(app.getHttpServer())
        .delete(`/api/v1/files/${fakeId}`)
        .set("Authorization", `Bearer ${token}`)
        .expect(404);
    });
  });
});
