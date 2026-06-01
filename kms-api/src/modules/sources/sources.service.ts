'use strict';
import { Injectable } from '@nestjs/common';
import { Cron } from '@nestjs/schedule';
import { InjectPinoLogger, PinoLogger } from 'nestjs-pino';
import { google, Auth } from 'googleapis';
import { KmsSource, KmsClearJob, SourceStatus, SourceType, ScanJobType } from '@prisma/client';
import { SourceRepository } from '../../database/repositories/source.repository';
import { ScanJobRepository } from '../../database/repositories/scan-job.repository';
import { PrismaService } from '../../database/prisma/prisma.service';
import { TokenEncryptionService } from './token-encryption.service';
import { ErrorFactory } from '../../errors/types/error-factory';
import { ERROR_CODES } from '../../errors/error-codes';
import { Trace } from '../../telemetry/decorators/trace.decorator';
import { DriveFolderDto, SourceResponseDto, UpdateSourceConfigDto } from './dto/sources.dto';

// ---------------------------------------------------------------------------
// FolderNode — in-memory tree node used by getFolderTree()
// ---------------------------------------------------------------------------

/**
 * A single node in the virtual folder tree returned by GET /sources/:id/tree.
 *
 * Folder nodes carry a `children` array for recursive nesting.
 * Non-folder file nodes appear as `fileCount` on their parent (flat expansion),
 * not as standalone tree nodes, to keep the response payload manageable.
 *
 * Phase 1 limitation: only folder-level nodes are returned in the tree.
 * Individual file nodes within a folder are not included; use the
 * GET /files?sourceId=... endpoint to list files in a specific folder.
 */
export interface FolderNode {
  /** Internal kms_files UUID */
  id: string;
  /** External Drive ID (used for parentFolderId matching) */
  externalId: string;
  /** Human-readable folder name */
  name: string;
  /** True when this row represents a folder entry */
  isFolder: boolean;
  /** True when this is a Google Workspace document (Docs, Sheets, Slides) */
  isGAppsFile: boolean;
  /** MIME type (application/vnd.google-apps.folder for folders) */
  mimeType: string;
  /** Optional link to view in Drive */
  webViewLink?: string;
  /** External Drive ID of the parent folder, or undefined if root */
  parentFolderId?: string;
  /** Direct folder sub-nodes */
  children: FolderNode[];
  /** Count of direct non-folder file children */
  fileCount: number;
}
import { ScanJobPublisher } from '../../queue/publishers/scan-job.publisher';

/**
 * SourcesService — business logic for managing knowledge source connections.
 *
 * Responsibilities:
 * - List / get sources scoped to the authenticated user
 * - Initiate Google Drive OAuth flow (returns consent URL)
 * - Handle Google OAuth callback: exchange auth code via googleapis, encrypt tokens, persist source
 * - Disconnect a source (sets status to DISCONNECTED)
 * - Refresh expired OAuth access tokens and persist updated credentials
 *
 * Token security contract:
 * - OAuth tokens are ALWAYS encrypted before persistence via TokenEncryptionService
 * - `encryptedTokens` is NEVER included in any response DTO or log statement
 */
@Injectable()
export class SourcesService {
  private readonly oauth2Client: Auth.OAuth2Client;

  constructor(
    private readonly sourceRepository: SourceRepository,
    private readonly scanJobRepository: ScanJobRepository,
    private readonly scanJobPublisher: ScanJobPublisher,
    private readonly prisma: PrismaService,
    private readonly tokenEncryptionService: TokenEncryptionService,
    @InjectPinoLogger(SourcesService.name)
    private readonly logger: PinoLogger,
  ) {
    this.oauth2Client = new google.auth.OAuth2(
      process.env.GOOGLE_CLIENT_ID,
      process.env.GOOGLE_CLIENT_SECRET,
      process.env.GOOGLE_REDIRECT_URI ??
        'http://localhost:8000/api/v1/sources/google-drive/callback',
    );
  }

  // ---------------------------------------------------------------------------
  // Private helpers
  // ---------------------------------------------------------------------------

  /**
   * Maps a Prisma KmsSource to a SourceResponseDto, excluding sensitive fields.
   * `encryptedTokens` and `configJson` are intentionally omitted.
   *
   * @param source - Raw Prisma KmsSource entity
   * @returns Safe response DTO
   */
  private toResponseDto(source: KmsSource): SourceResponseDto {
    return {
      id: source.id,
      userId: source.userId,
      type: source.type,
      status: source.status,
      displayName: source.displayName,
      externalId: source.externalId,
      lastSyncedAt: source.lastSyncedAt,
      createdAt: source.createdAt,
    };
  }

  // ---------------------------------------------------------------------------
  // Public methods
  // ---------------------------------------------------------------------------

  /**
   * Returns all sources connected by the given user.
   * Tokens are never included in the returned DTOs.
   *
   * @param userId - Authenticated user UUID
   * @returns Array of SourceResponseDto (no sensitive token data)
   */
  @Trace({ name: 'sources.listSources' })
  async listSources(userId: string): Promise<SourceResponseDto[]> {
    this.logger.info({ userId }, 'Listing sources for user');
    const sources = await this.sourceRepository.findByUserId(userId);
    return sources.map(s => this.toResponseDto(s));
  }

  /**
   * Returns a single source by ID.
   * Throws 404 if the source does not exist or belongs to a different user.
   *
   * @param id - Source UUID
   * @param userId - Authenticated user UUID (ownership check)
   * @returns SourceResponseDto
   * @throws AppError(404) if not found or wrong owner
   */
  @Trace({ name: 'sources.getSource' })
  async getSource(id: string, userId: string): Promise<SourceResponseDto> {
    this.logger.info({ sourceId: id, userId }, 'Getting source');
    const source = await this.sourceRepository.findByIdAndUserId(id, userId);

    if (!source) {
      throw ErrorFactory.notFound('Source', id);
    }

    return this.toResponseDto(source);
  }

  /**
   * Triggers a full or incremental scan of a connected source.
   *
   * Steps:
   * 1. Looks up the source by `id` and `userId` — throws 404 if not found.
   * 2. Verifies the source status is CONNECTED — throws 409 if not scannable
   *    (e.g. already SCANNING, DISCONNECTED, or in ERROR state).
   * 3. Creates a KmsScanJob record with status QUEUED.
   * 4. Updates the source status to SCANNING.
   * 5. Publishes a `ScanJobMessage` to the `kms.scan` RabbitMQ queue.
   * 6. Returns the scan job ID and status.
   *
   * @param id - Source UUID
   * @param userId - Authenticated user UUID (ownership check)
   * @param scanType - 'FULL' re-indexes everything; 'INCREMENTAL' skips unchanged files
   * @returns Object containing the jobId and status ('QUEUED')
   * @throws AppError(404) if source not found or belongs to a different user
   * @throws AppError(409) if source is not in a CONNECTED state
   */
  @Trace({ name: 'sources.triggerScan' })
  async triggerScan(
    id: string,
    userId: string,
    scanType: 'FULL' | 'INCREMENTAL' = 'FULL',
  ): Promise<{ jobId: string; status: string }> {
    this.logger.info({ sourceId: id, userId, scanType }, 'Triggering source scan');

    const source = await this.sourceRepository.findByIdAndUserId(id, userId);
    if (!source) {
      throw ErrorFactory.notFound('Source', id);
    }

    // Only CONNECTED sources may be scanned — reject SCANNING, DISCONNECTED, ERROR, etc.
    if (source.status !== SourceStatus.CONNECTED) {
      throw ErrorFactory.conflict(
        'Source',
        `Cannot trigger scan — source is in '${source.status}' state (must be CONNECTED)`,
      );
    }

    // Create the scan job record (status=QUEUED) so workers can track progress
    const jobType = scanType === 'INCREMENTAL' ? ScanJobType.INCREMENTAL : ScanJobType.FULL;
    const scanJob = await this.scanJobRepository.createJob(id, userId, jobType);

    // Transition source to SCANNING so the UI can reflect in-progress state
    await this.sourceRepository.update({ id }, { status: SourceStatus.SCANNING });

    // Publish the scan job message to the kms.scan queue for the scan-worker to consume
    try {
      await this.scanJobPublisher.publishScanJob({
        scan_job_id: scanJob.id,
        source_id: id,
        source_type: source.type.toLowerCase(),
        user_id: userId,
        scan_type: scanType,
        config: (source.configJson as Record<string, unknown>) ?? {},
      });
    } catch (err) {
      // Rollback: delete orphaned job and revert source to CONNECTED so the user can retry.
      await this.scanJobRepository.delete({ id: scanJob.id });
      await this.sourceRepository.update({ id }, { status: SourceStatus.CONNECTED });
      this.logger.error(
        { sourceId: id, userId, scanJobId: scanJob.id, error: String(err) },
        'scan_job_publish_failed — job and source status rolled back',
      );
      throw err;
    }

    this.logger.info({ sourceId: id, userId, scanJobId: scanJob.id, scanType }, 'scan_job_queued');

    return { jobId: scanJob.id, status: 'QUEUED' };
  }

  /**
   * Builds a Google Drive OAuth 2.0 consent URL and returns it.
   * The `state` parameter carries the userId so the callback can associate
   * the new source with the correct user without requiring a session.
   *
   * No database record is created at this stage.
   *
   * @param userId - Authenticated user UUID (passed as OAuth state)
   * @returns Object containing the Google consent URL
   */
  @Trace({ name: 'sources.initiateGoogleDriveOAuth' })
  async initiateGoogleDriveOAuth(userId: string): Promise<{ authUrl: string }> {
    this.logger.info({ userId }, 'Initiating Google Drive OAuth flow');

    const authUrl = this.oauth2Client.generateAuthUrl({
      access_type: 'offline',
      scope: [
        'https://www.googleapis.com/auth/drive.readonly',
        'https://www.googleapis.com/auth/drive.metadata.readonly',
      ],
      prompt: 'consent',
      state: userId,
      include_granted_scopes: true,
    });

    this.logger.info({ userId }, 'Google Drive OAuth URL generated');
    return { authUrl };
  }

  /**
   * Handles the Google OAuth callback.
   *
   * Exchanges the authorization code for real OAuth tokens via googleapis,
   * fetches the user's Google Drive email for display, encrypts and persists
   * the tokens, and returns a SourceResponseDto.
   *
   * If a source for this user+type already exists and is not DISCONNECTED,
   * the existing record is updated (reconnect flow). Otherwise a new record
   * is created.
   *
   * Tokens are encrypted before storage and are NEVER returned to the caller.
   *
   * @param code - Authorization code from Google
   * @param userId - User UUID extracted from the OAuth `state` param
   * @returns SourceResponseDto for the newly created or updated source
   */
  @Trace({ name: 'sources.handleGoogleCallback' })
  async handleGoogleCallback(code: string, userId: string): Promise<SourceResponseDto> {
    if (!code)
      throw ErrorFactory.authentication(
        ERROR_CODES.AUT.OAUTH_FAILED.code,
        'Missing authorization code',
      );
    if (!userId)
      throw ErrorFactory.authentication(
        ERROR_CODES.AUT.OAUTH_FAILED.code,
        'Missing state (userId)',
      );

    this.logger.info({ userId }, 'Handling Google Drive OAuth callback');

    // Exchange authorization code for tokens
    let tokens: Auth.Credentials;
    try {
      const { tokens: t } = await this.oauth2Client.getToken(code);
      tokens = t;
    } catch (err: unknown) {
      this.logger.error({ err, userId }, 'Google token exchange failed');
      throw ErrorFactory.authentication(
        ERROR_CODES.AUT.OAUTH_FAILED.code,
        'Failed to exchange authorization code with Google',
      );
    }

    // Get Drive "About" info to use the user's email as displayName
    this.oauth2Client.setCredentials(tokens);
    let driveEmail = 'Google Drive';
    try {
      const drive = google.drive({ version: 'v3', auth: this.oauth2Client });
      const about = await drive.about.get({ fields: 'user' });
      driveEmail = about.data.user?.emailAddress ?? 'Google Drive';
    } catch {
      // Non-fatal — displayName fallback is fine
    }

    const encryptedTokens = this.tokenEncryptionService.encrypt(JSON.stringify(tokens));

    // Check if a source already exists for this user+type (reconnect flow)
    const existing = await this.sourceRepository.findFirst({
      userId,
      type: SourceType.GOOGLE_DRIVE,
      status: { not: SourceStatus.DISCONNECTED } as never,
    });

    let source: KmsSource;
    if (existing) {
      source = await this.sourceRepository.update(
        { id: existing.id },
        { encryptedTokens, status: SourceStatus.CONNECTED, displayName: driveEmail },
      );
    } else {
      source = await this.sourceRepository.create({
        userId,
        type: SourceType.GOOGLE_DRIVE,
        name: driveEmail,
        displayName: driveEmail,
        status: SourceStatus.CONNECTED,
        encryptedTokens,
      });
    }

    this.logger.info({ userId, sourceId: source.id, driveEmail }, 'Google Drive source connected');
    return this.toResponseDto(source);
  }

  /**
   * Disconnects a source by setting its status to DISCONNECTED.
   *
   * When `clearData=false` (default): marks the source DISCONNECTED and wipes
   * OAuth tokens but leaves all indexed files, chunks, and vectors intact.
   *
   * When `clearData=true`: also launches an async background job that
   * batch-deletes all kms_files, kms_chunks, Qdrant vectors, and scan jobs
   * for the source. The job ID is returned so the client can poll for progress
   * via GET /sources/:id/clear-status.
   *
   * Throws 404 if the source does not exist or belongs to a different user.
   * Idempotent if the source is already disconnected.
   *
   * @param id - Source UUID
   * @param userId - Authenticated user UUID (ownership check)
   * @param clearData - When true, schedules async deletion of all indexed data
   * @returns Object with optional jobId when clearData=true
   */
  @Trace({ name: 'sources.disconnectSource' })
  async disconnectSource(
    id: string,
    userId: string,
    clearData = false,
  ): Promise<{ jobId?: string }> {
    this.logger.info({ sourceId: id, userId, clearData }, 'Disconnecting source');

    const source = await this.sourceRepository.findByIdAndUserId(id, userId);

    if (!source) {
      throw ErrorFactory.notFound('Source', id);
    }

    if (source.status === SourceStatus.DISCONNECTED && !clearData) {
      // Already disconnected without clear — treat as success (idempotent)
      this.logger.info({ sourceId: id }, 'Source already disconnected, no-op');
      return {};
    }

    // Always wipe OAuth tokens on disconnect for security
    await this.sourceRepository.update(
      { id },
      {
        status: SourceStatus.DISCONNECTED,
        encryptedTokens: null,
      },
    );

    this.logger.info({ sourceId: id, userId }, 'Source disconnected successfully');

    if (!clearData) {
      return {};
    }

    // Count files up-front so the job record has an accurate total
    const totalFiles = await this.prisma.kmsFile.count({ where: { sourceId: id } });

    const clearJob = await this.prisma.kmsClearJob.create({
      data: {
        sourceId: id,
        userId,
        status: 'RUNNING',
        totalFiles,
      },
    });

    this.logger.info(
      { sourceId: id, userId, clearJobId: clearJob.id, totalFiles },
      'clear_job_started',
    );

    // Fire-and-forget — do NOT await; respond immediately with jobId
    this.runClearJob(clearJob.id, id, userId).catch(err => {
      this.logger.error({ err, clearJobId: clearJob.id }, 'clear_job_failed');
    });

    return { jobId: clearJob.id };
  }

  /**
   * Returns the most recent KmsClearJob for a source owned by the given user.
   * Useful for polling clear progress after DELETE /sources/:id?clearData=true.
   *
   * @param userId - Authenticated user UUID (ownership check)
   * @param sourceId - Source UUID
   * @returns Latest KmsClearJob or null if none exists
   */
  async getLatestClearJob(userId: string, sourceId: string): Promise<KmsClearJob | null> {
    return this.prisma.kmsClearJob.findFirst({
      where: { sourceId, userId },
      orderBy: { startedAt: 'desc' },
    });
  }

  // ---------------------------------------------------------------------------
  // Private — background clear job
  // ---------------------------------------------------------------------------

  /**
   * Batch-deletes all indexed data for a source: kms_files (cascade-deletes
   * chunks, transcription links, collection memberships), Qdrant vectors,
   * and scan jobs. Updates the KmsClearJob progress record after each batch.
   *
   * @param jobId - KmsClearJob UUID to update with progress
   * @param sourceId - Source UUID whose data should be cleared
   * @param userId - Owner UUID (for logging)
   */
  private async runClearJob(jobId: string, sourceId: string, userId: string): Promise<void> {
    const BATCH_SIZE = 100;
    let filesCleared = 0;
    let chunksCleared = 0;
    let vectorsCleared = 0;

    try {
      while (true) {
        const files = await this.prisma.kmsFile.findMany({
          where: { sourceId },
          take: BATCH_SIZE,
          select: { id: true },
        });

        if (files.length === 0) break;

        const fileIds = files.map(f => f.id);

        // Count chunks before deletion so we can report accurate numbers
        const chunkCount = await this.prisma.kmsChunk.count({
          where: { fileId: { in: fileIds } },
        });

        // Delete Qdrant vectors first — prevents orphaned vectors if PG fails
        await this.deleteQdrantPoints(fileIds);

        // Delete from PostgreSQL — cascade handles chunks, transcription links,
        // collection memberships, file tags, and duplicates automatically
        await this.prisma.kmsFile.deleteMany({ where: { id: { in: fileIds } } });

        filesCleared += fileIds.length;
        chunksCleared += chunkCount;
        vectorsCleared += chunkCount; // one Qdrant point per chunk

        // Persist incremental progress for the polling endpoint
        await this.prisma.kmsClearJob.update({
          where: { id: jobId },
          data: { filesCleared, chunksCleared, vectorsCleared },
        });

        this.logger.info({ jobId, sourceId, filesCleared, chunksCleared }, 'clear_job_batch_done');
      }

      // Remove scan jobs for the source (not file-scoped, so not cascade-deleted)
      await this.prisma.kmsScanJob.deleteMany({ where: { sourceId } });

      await this.prisma.kmsClearJob.update({
        where: { id: jobId },
        data: {
          status: 'DONE',
          finishedAt: new Date(),
          filesCleared,
          chunksCleared,
          vectorsCleared,
        },
      });

      this.logger.info(
        { jobId, sourceId, userId, filesCleared, chunksCleared, vectorsCleared },
        'clear_job_completed',
      );
    } catch (err) {
      this.logger.error({ err, jobId, sourceId }, 'clear_job_error');

      await this.prisma.kmsClearJob.update({
        where: { id: jobId },
        data: {
          status: 'FAILED',
          errorMsg: (err as Error).message,
          finishedAt: new Date(),
        },
      });
    }
  }

  /**
   * Deletes Qdrant vector points whose ``file_id`` payload field matches any
   * of the given file UUIDs.
   *
   * Uses a filter-based delete so bulk deletion is performed in a single HTTP
   * request rather than one request per point.
   *
   * @param fileIds - Array of kms_file UUIDs whose vectors should be removed
   */
  private async deleteQdrantPoints(fileIds: string[]): Promise<void> {
    if (fileIds.length === 0) return;

    const qdrantUrl = process.env.QDRANT_URL ?? 'http://qdrant:6333';
    const collection = process.env.QDRANT_COLLECTION ?? 'kms_chunks';

    try {
      const response = await fetch(`${qdrantUrl}/collections/${collection}/points/delete`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          filter: {
            must: [
              {
                key: 'file_id',
                match: { any: fileIds },
              },
            ],
          },
        }),
      });

      if (!response.ok) {
        this.logger.warn(
          { status: response.status, fileIds: fileIds.length },
          'qdrant_delete_non_200',
        );
      }
    } catch (err) {
      // Log but don't rethrow — a Qdrant failure should not abort the PG cleanup
      this.logger.warn({ err, fileIds: fileIds.length }, 'qdrant_delete_failed');
    }
  }

  /**
   * Returns decrypted OAuth tokens for internal use by the scan worker.
   * Never expose this via a controller response.
   *
   * @param sourceId - Source UUID
   * @param userId - Owner user UUID (ownership check)
   * @returns Decrypted Auth.Credentials
   */
  @Trace({ name: 'sources.getDecryptedTokens' })
  async getDecryptedTokens(sourceId: string, userId: string): Promise<Auth.Credentials> {
    const source = await this.sourceRepository.findByIdAndUserId(sourceId, userId);
    if (!source) throw ErrorFactory.notFound('Source', sourceId);
    if (!source.encryptedTokens) throw ErrorFactory.notFound('Tokens', sourceId);
    return JSON.parse(
      this.tokenEncryptionService.decrypt(source.encryptedTokens),
    ) as Auth.Credentials;
  }

  /**
   * Refreshes an expired access token and persists the new credentials.
   * Called by the scan worker before making Drive API requests.
   *
   * @param sourceId - Source UUID
   * @param userId - Owner user UUID (ownership check)
   * @returns Fresh Auth.Credentials
   */
  @Trace({ name: 'sources.refreshAccessToken' })
  async refreshAccessToken(sourceId: string, userId: string): Promise<Auth.Credentials> {
    const tokens = await this.getDecryptedTokens(sourceId, userId);
    this.oauth2Client.setCredentials(tokens);
    const { credentials } = await this.oauth2Client.refreshAccessToken();
    const encryptedTokens = this.tokenEncryptionService.encrypt(JSON.stringify(credentials));
    await this.sourceRepository.update({ id: sourceId }, { encryptedTokens });
    return credentials;
  }

  /**
   * Updates the sync configuration for a source.
   *
   * Merges the provided fields into the existing `configJson` — a partial
   * update, not a replacement.  Ownership is verified before the update.
   *
   * @param userId - Authenticated user UUID (ownership check)
   * @param sourceId - Source UUID
   * @param dto - Fields to merge into `configJson`
   * @returns Updated SourceResponseDto
   * @throws AppError(404) if source not found or belongs to a different user
   */
  @Trace({ name: 'sources.updateConfig' })
  async updateConfig(
    userId: string,
    sourceId: string,
    dto: UpdateSourceConfigDto,
  ): Promise<SourceResponseDto> {
    this.logger.info({ userId, sourceId }, 'Updating source config');

    const source = await this.sourceRepository.findByIdAndUserId(sourceId, userId);
    if (!source) {
      throw ErrorFactory.notFound('Source', sourceId);
    }

    const currentConfig = (source.configJson as Record<string, unknown>) ?? {};
    const updatedConfig = { ...currentConfig, ...dto };

    const updated = await this.sourceRepository.update(
      { id: sourceId },
      { configJson: updatedConfig },
    );

    this.logger.info({ userId, sourceId }, 'Source config updated');
    return this.toResponseDto(updated);
  }

  /**
   * Lists Google Drive folders under a given parent for the connected source.
   *
   * Decrypts OAuth2 tokens, builds a Drive API client, and queries folders
   * one level deep from the specified parent.  Used by the UI folder-picker.
   *
   * @param userId - Authenticated user UUID (ownership check)
   * @param sourceId - Source UUID (must be GOOGLE_DRIVE type)
   * @param parentId - Drive folder ID to list children of (default: 'root')
   * @returns Object containing array of DriveFolderDto
   * @throws AppError(404) if source not found or not owned by user
   * @throws AppError(500) on Drive API failure
   */
  @Trace({ name: 'sources.listDriveFolders' })
  async listDriveFolders(
    userId: string,
    sourceId: string,
    parentId: string = 'root',
  ): Promise<{ folders: DriveFolderDto[] }> {
    this.logger.info({ userId, sourceId, parentId }, 'Listing Google Drive folders');

    const source = await this.sourceRepository.findByIdAndUserId(sourceId, userId);
    if (!source) {
      throw ErrorFactory.notFound('Source', sourceId);
    }
    if (!source.encryptedTokens) {
      throw ErrorFactory.notFound('Tokens', sourceId);
    }

    const decryptedTokens = this.tokenEncryptionService.decrypt(source.encryptedTokens);
    const tokens = JSON.parse(decryptedTokens) as Auth.Credentials;

    const auth = new google.auth.OAuth2(
      process.env.GOOGLE_CLIENT_ID,
      process.env.GOOGLE_CLIENT_SECRET,
      process.env.GOOGLE_REDIRECT_URI,
    );
    auth.setCredentials(tokens);
    const drive = google.drive({ version: 'v3', auth });

    let files: { id?: string | null; name?: string | null }[] = [];
    try {
      const response = await drive.files.list({
        q: `mimeType='application/vnd.google-apps.folder' and '${parentId}' in parents and trashed=false`,
        fields: 'files(id,name)',
        pageSize: 100,
        orderBy: 'name',
      });
      files = response.data.files ?? [];
    } catch (err) {
      this.logger.error({ err, userId, sourceId, parentId }, 'Drive folders API call failed');
      throw ErrorFactory.internal('Failed to retrieve Google Drive folders');
    }

    // Build a hasChildren map: for each returned folder, check whether it
    // contains at least one subfolder.  We do this with a single batch query
    // using an OR-joined `in parents` filter so we only make one extra API
    // call regardless of how many folders are returned.
    const hasChildrenMap: Record<string, boolean> = {};
    if (files.length > 0) {
      const ids = files.map(f => f.id!).filter(Boolean);
      const parentsClause = ids.map(id => `'${id}' in parents`).join(' or ');
      try {
        const childResponse = await drive.files.list({
          q: `mimeType='application/vnd.google-apps.folder' and (${parentsClause}) and trashed=false`,
          fields: 'files(id,parents)',
          pageSize: 1000,
        });
        for (const child of childResponse.data.files ?? []) {
          for (const pid of child.parents ?? []) {
            hasChildrenMap[pid] = true;
          }
        }
      } catch (err) {
        // Non-fatal: child-count fetch failed — default all to hasChildren=false.
        // The UI will still allow expanding (optimistic), it will just return 0 children.
        this.logger.warn(
          { err, parentId },
          'Child-count batch query failed — defaulting childCount to 0',
        );
      }
    }

    const folders: DriveFolderDto[] = files.map(f => ({
      id: f.id!,
      name: f.name!,
      path: parentId === 'root' ? f.name! : `${parentId}/${f.name}`,
      childCount: hasChildrenMap[f.id!] ? 1 : 0,
    }));

    this.logger.info({ userId, sourceId, parentId, count: folders.length }, 'Drive folders listed');
    return { folders };
  }

  /**
   * Registers a local filesystem folder as a knowledge source.
   *
   * If the user already has an active LOCAL source pointing to the same path,
   * the existing record is reconnected (status set to CONNECTED). Otherwise a
   * new source record is created with the path stored in `metadata.path`.
   *
   * The path must be accessible to the scan-worker container. For Docker
   * deployments use the mounted path (e.g. /data/documents).
   *
   * @param userId - Authenticated user UUID
   * @param path - Absolute filesystem path to the local folder
   * @param displayName - Optional human-readable label (defaults to folder name)
   * @returns SourceResponseDto for the newly created or reconnected source
   */
  @Trace({ name: 'sources.registerLocalSource' })
  async registerLocalSource(
    userId: string,
    path: string,
    displayName?: string,
  ): Promise<SourceResponseDto> {
    this.logger.info({ userId, path }, 'Registering local source');

    // Find any active LOCAL source for this user (not DISCONNECTED)
    const existing = await this.sourceRepository.findFirst({
      userId,
      type: SourceType.LOCAL,
      status: { not: SourceStatus.DISCONNECTED } as never,
    });

    // Only reconnect if the existing active source points to the same path
    const existingWithSamePath =
      existing && (existing.metadata as Record<string, unknown>)?.path === path ? existing : null;

    if (existingWithSamePath) {
      const updated = await this.sourceRepository.update(
        { id: existingWithSamePath.id },
        {
          status: SourceStatus.CONNECTED,
          displayName: displayName ?? existingWithSamePath.displayName,
        },
      );
      this.logger.info({ userId, path, sourceId: updated.id }, 'Local source reconnected');
      return this.toResponseDto(updated);
    }

    const resolvedName = displayName ?? path.split('/').pop() ?? 'Local Folder';

    const source = await this.sourceRepository.create({
      userId,
      type: SourceType.LOCAL,
      name: resolvedName,
      displayName: resolvedName,
      status: SourceStatus.CONNECTED,
      metadata: { path },
    });

    this.logger.info({ userId, path, sourceId: source.id }, 'Local source registered');
    return this.toResponseDto(source);
  }

  // ---------------------------------------------------------------------------
  // Folder tree
  // ---------------------------------------------------------------------------

  /**
   * Builds a nested folder tree for all files belonging to a source.
   *
   * All kms_files rows for the source (including folder entries) are loaded
   * in a single DB query and assembled into a tree in memory. This avoids
   * N+1 queries and is practical for sources with up to ~50 k files.
   *
   * Root nodes are those whose `parentFolderId` is NULL or whose parent ID
   * is not present in the result set (orphaned parents, e.g. Drive root).
   *
   * `fileCount` on each node reflects the number of **direct** non-folder
   * children so the UI can display "3 files" without traversing the subtree.
   *
   * @param sourceId - Source UUID (ownership validated against userId)
   * @param userId   - Authenticated user UUID
   * @returns Object containing the root-level nodes of the folder tree
   * @throws AppError(404) if the source is not found or belongs to another user
   */
  @Trace({ name: 'sources.getFolderTree' })
  async getFolderTree(
    sourceId: string,
    userId: string,
  ): Promise<{ tree: FolderNode[] }> {
    this.logger.info({ sourceId, userId }, 'getFolderTree — start');

    // Verify ownership before loading potentially large result sets
    const source = await this.sourceRepository.findByIdAndUserId(sourceId, userId);
    if (!source) {
      throw ErrorFactory.notFound('Source', sourceId);
    }

    // Load all non-deleted files for the source in a single query
    const rows = await this.prisma.kmsFile.findMany({
      where: { sourceId, deletedAt: null },
      orderBy: { name: 'asc' },
      select: {
        id: true,
        externalId: true,
        name: true,
        isFolder: true,
        isGAppsFile: true,
        mimeType: true,
        webViewLink: true,
        parentFolderId: true,
      },
    });

    // Build a lookup set of all external IDs present in this source, so we
    // can correctly identify root nodes (those whose parent is not in the set).
    const externalIdSet = new Set(rows.map(r => r.externalId).filter(Boolean));

    // Step 1: Create FolderNode stubs indexed by their external Drive ID.
    // We index by externalId because parentFolderId references the Drive folder
    // ID, not the internal kms_files UUID.
    const nodeByExternalId = new Map<string, FolderNode>();

    for (const row of rows) {
      const node: FolderNode = {
        id: row.id,
        externalId: row.externalId ?? '',
        name: row.name,
        isFolder: row.isFolder,
        isGAppsFile: row.isGAppsFile,
        mimeType: row.mimeType,
        webViewLink: row.webViewLink ?? undefined,
        parentFolderId: row.parentFolderId ?? undefined,
        children: [],
        fileCount: 0,
      };

      if (row.externalId) {
        nodeByExternalId.set(row.externalId, node);
      }
    }

    // Step 2: Wire up parent → child relationships.
    const roots: FolderNode[] = [];

    for (const row of rows) {
      const node = row.externalId ? nodeByExternalId.get(row.externalId) : undefined;
      if (!node) continue; // rows without an externalId are skipped from tree

      const parentExtId = row.parentFolderId;

      if (!parentExtId || !externalIdSet.has(parentExtId)) {
        // This node's parent is not in the result set — treat as root
        roots.push(node);
      } else {
        const parentNode = nodeByExternalId.get(parentExtId);
        if (parentNode) {
          if (row.isFolder) {
            // Folder children go into the children array for recursive rendering
            parentNode.children.push(node);
          } else {
            // Non-folder files increment the direct file count on the parent
            parentNode.fileCount += 1;
          }
        }
      }
    }

    this.logger.info(
      { sourceId, userId, totalRows: rows.length, rootNodes: roots.length },
      'getFolderTree — done',
    );

    return { tree: roots };
  }

  // ---------------------------------------------------------------------------
  // Scheduled: OAuth token auto-refresh
  // ---------------------------------------------------------------------------

  /**
   * Cron job that runs every 45 minutes and proactively refreshes Google Drive
   * OAuth access tokens that are within 5 minutes of expiry.
   *
   * Rationale: Drive API calls fail with 401 if the access token has expired.
   * Refreshing ahead of time (5-minute buffer) ensures the scan-worker never
   * encounters a stale token mid-run, even on slow or retried scans.
   *
   * Algorithm:
   * 1. Query all GOOGLE_DRIVE sources that are CONNECTED or IDLE and not deleted.
   * 2. Decrypt each source's tokens.
   * 3. If `expiry_date` is missing (refresh_token-only credential) or the token
   *    expires in less than 5 minutes, call the Google token refresh endpoint.
   * 4. Persist the new encrypted tokens.
   *
   * Errors for individual sources are caught and logged so one bad source
   * cannot block all others. The cron job itself never throws.
   *
   * @returns Void. Results are reported via structured log events.
   */
  @Cron('0 */45 * * * *')
  async refreshExpiringGoogleDriveTokens(): Promise<void> {
    // Constant: how many ms ahead of expiry we consider the token "about to expire"
    const REFRESH_BUFFER_MS = 5 * 60 * 1000; // 5 minutes in milliseconds

    this.logger.info({}, 'oauth_token_refresh_cron_start');

    // Step 1: Find all active Google Drive sources
    let sources: KmsSource[];
    try {
      // KmsSource does not have a deletedAt column — status=DISCONNECTED is used
      // as the soft-delete signal. Active sources are CONNECTED or IDLE.
      sources = await this.prisma.kmsSource.findMany({
        where: {
          type: SourceType.GOOGLE_DRIVE,
          status: { in: [SourceStatus.CONNECTED, SourceStatus.IDLE] },
        },
      });
    } catch (err) {
      this.logger.error(
        { error: String(err) },
        'oauth_token_refresh_cron_db_query_failed',
      );
      return;
    }

    if (sources.length === 0) {
      this.logger.info({}, 'oauth_token_refresh_cron_no_sources');
      return;
    }

    this.logger.info({ count: sources.length }, 'oauth_token_refresh_cron_checking_sources');

    let refreshed = 0;
    let skipped = 0;
    let failed = 0;

    for (const source of sources) {
      // Skip sources that have no tokens (e.g. freshly disconnected)
      if (!source.encryptedTokens) {
        skipped += 1;
        continue;
      }

      try {
        // Step 2: Decrypt the stored tokens
        const decrypted = this.tokenEncryptionService.decrypt(source.encryptedTokens);
        const tokens = JSON.parse(decrypted) as Auth.Credentials;

        // Step 3: Determine whether a refresh is needed.
        // `expiry_date` is the Unix timestamp (ms) at which the access token expires.
        // If it is absent (some refresh_token-only flows), refresh unconditionally.
        const expiryDate = tokens.expiry_date;
        const needsRefresh =
          !expiryDate || expiryDate - Date.now() < REFRESH_BUFFER_MS;

        if (!needsRefresh) {
          skipped += 1;
          continue;
        }

        // Skip if there is no refresh_token — cannot refresh without it.
        if (!tokens.refresh_token) {
          this.logger.warn(
            { sourceId: source.id, userId: source.userId },
            'oauth_token_refresh_skipped_no_refresh_token',
          );
          skipped += 1;
          continue;
        }

        // Step 4: Call the Google token endpoint to get a new access_token
        const authClient = new google.auth.OAuth2(
          process.env.GOOGLE_CLIENT_ID,
          process.env.GOOGLE_CLIENT_SECRET,
          process.env.GOOGLE_REDIRECT_URI,
        );
        authClient.setCredentials(tokens);
        const { credentials: newCredentials } = await authClient.refreshAccessToken();

        // Step 5: Encrypt and persist the refreshed credentials
        const newEncrypted = this.tokenEncryptionService.encrypt(
          JSON.stringify(newCredentials),
        );
        await this.sourceRepository.update({ id: source.id }, { encryptedTokens: newEncrypted });

        this.logger.info(
          { sourceId: source.id, userId: source.userId },
          'oauth_token_refreshed_ok',
        );
        refreshed += 1;
      } catch (err) {
        // Catch per-source errors so one bad source doesn't abort the rest
        this.logger.error(
          { sourceId: source.id, userId: source.userId, error: String(err) },
          'oauth_token_refresh_failed',
        );
        failed += 1;
      }
    }

    this.logger.info(
      { total: sources.length, refreshed, skipped, failed },
      'oauth_token_refresh_cron_done',
    );
  }

  /**
   * Registers an Obsidian vault directory as a knowledge source.
   *
   * OBSIDIAN is a specialised LOCAL source — the vault path is stored in both
   * `metadata.path` and `metadata.vaultPath` for compatibility with the
   * scan-worker Obsidian connector. If the user already has an active OBSIDIAN
   * source at the same path, the existing record is reconnected.
   *
   * In Docker: mount the vault as a volume and pass the container path.
   * In local dev: pass the absolute path on the host.
   *
   * @param userId - Authenticated user UUID
   * @param vaultPath - Absolute filesystem path to the Obsidian vault
   * @param displayName - Optional human-readable label (defaults to vault folder name)
   * @returns SourceResponseDto for the newly created or reconnected source
   */
  @Trace({ name: 'sources.registerObsidianVault' })
  async registerObsidianVault(
    userId: string,
    vaultPath: string,
    displayName?: string,
  ): Promise<SourceResponseDto> {
    this.logger.info({ userId, vaultPath }, 'Registering Obsidian vault');

    // Find any active OBSIDIAN source for this user (not DISCONNECTED)
    const existing = await this.sourceRepository.findFirst({
      userId,
      type: SourceType.OBSIDIAN,
      status: { not: SourceStatus.DISCONNECTED } as never,
    });

    // Only reconnect if the existing active source points to the same vault path
    const existingWithSamePath =
      existing && (existing.metadata as Record<string, unknown>)?.path === vaultPath
        ? existing
        : null;

    if (existingWithSamePath) {
      const updated = await this.sourceRepository.update(
        { id: existingWithSamePath.id },
        {
          status: SourceStatus.CONNECTED,
          displayName: displayName ?? existingWithSamePath.displayName,
        },
      );
      this.logger.info({ userId, vaultPath, sourceId: updated.id }, 'Obsidian vault reconnected');
      return this.toResponseDto(updated);
    }

    const vaultName = displayName ?? vaultPath.split('/').pop() ?? 'Obsidian Vault';

    const source = await this.sourceRepository.create({
      userId,
      type: SourceType.OBSIDIAN,
      name: vaultName,
      displayName: vaultName,
      status: SourceStatus.CONNECTED,
      metadata: { path: vaultPath, vaultPath },
    });

    this.logger.info({ userId, vaultPath, sourceId: source.id }, 'Obsidian vault registered');
    return this.toResponseDto(source);
  }
}
