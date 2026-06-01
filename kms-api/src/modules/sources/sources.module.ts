import { Module } from '@nestjs/common';
import { ScheduleModule } from '@nestjs/schedule';
import { DatabaseModule } from '../../database/database.module';
import { SourcesController } from './sources.controller';
import { SourcesService } from './sources.service';
import { TokenEncryptionService } from './token-encryption.service';

/**
 * SourcesModule encapsulates all functionality related to managing knowledge
 * sources (local folders, Google Drive, S3, etc.).
 *
 * DatabaseModule is @Global so SourceRepository and PrismaService are
 * injected without an explicit import, but the import is kept for clarity.
 *
 * ScheduleModule.forRoot() is imported here so that the @Cron decorator on
 * SourcesService.refreshExpiringGoogleDriveTokens() is registered.
 * Note: WorkflowModule also calls ScheduleModule.forRoot() — NestJS deduplicates
 * global schedulers, so this is safe to import in multiple modules.
 *
 * Providers:
 * - SourcesService         — business logic (OAuth, CRUD, cron refresh)
 * - TokenEncryptionService  — AES-256-GCM encryption for OAuth tokens
 * SourceRepository is provided by the global DatabaseModule.
 */
@Module({
  imports: [
    DatabaseModule,
    // ScheduleModule enables the @Cron decorator for the token-refresh cron job.
    // NestJS deduplicates multiple ScheduleModule.forRoot() calls, so importing
    // here alongside WorkflowModule is safe.
    ScheduleModule.forRoot(),
  ],
  controllers: [SourcesController],
  providers: [SourcesService, TokenEncryptionService],
  exports: [SourcesService],
})
export class SourcesModule {}
