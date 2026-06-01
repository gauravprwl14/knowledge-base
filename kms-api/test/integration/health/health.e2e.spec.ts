/**
 * Phase 0 — Health endpoint integration tests.
 *
 * These tests verify the kms-api health endpoints return correct responses.
 * They require the full stack to be running (postgres + redis + rabbitmq).
 *
 * Run: cd kms-api && npm run test:integration -- --testPathPattern=health
 */

import { Test, TestingModule } from "@nestjs/testing";
import { INestApplication, ValidationPipe } from "@nestjs/common";
import request from "supertest";
import { AppModule } from "../../../src/app.module";

describe("Health Endpoints (e2e)", () => {
  let app: INestApplication;

  beforeAll(async () => {
    const moduleFixture: TestingModule = await Test.createTestingModule({
      imports: [AppModule],
    }).compile();

    app = moduleFixture.createNestApplication();
    app.useGlobalPipes(new ValidationPipe({ whitelist: true, transform: true }));
    app.setGlobalPrefix("api/v1");
    await app.init();
  });

  afterAll(async () => {
    await app.close();
  });

  describe("GET /api/v1/health/live", () => {
    it("returns 200 with status ok", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/health/live")
        .expect(200);

      expect(res.body).toMatchObject({ status: "ok" });
    });

    it("responds in under 500ms", async () => {
      const start = Date.now();
      await request(app.getHttpServer())
        .get("/api/v1/health/live")
        .expect(200);
      const elapsed = Date.now() - start;

      expect(elapsed).toBeLessThan(500);
    });
  });

  describe("GET /api/v1/health/ready", () => {
    it("returns 200 when DB + RabbitMQ are healthy", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/health/ready")
        .expect(200);

      expect(res.body).toMatchObject({ status: "ok" });
    });

    it("response includes database health check", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/health/ready")
        .expect(200);

      // NestJS Terminus returns details per indicator
      expect(res.body).toHaveProperty("info");
      const info = res.body.info as Record<string, unknown>;
      // At minimum, database indicator should be present
      const hasDbCheck = Object.keys(info).some(
        (k) => k.includes("database") || k.includes("prisma") || k.includes("postgres"),
      );
      expect(hasDbCheck).toBe(true);
    });
  });

  describe("GET /api/v1/health/startup", () => {
    it("returns 200 after startup completes", async () => {
      const res = await request(app.getHttpServer())
        .get("/api/v1/health/startup")
        .expect(200);

      expect(res.body).toMatchObject({ status: "ok" });
    });
  });
});
