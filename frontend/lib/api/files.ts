/**
 * Files API — typed wrappers over the /api/v1/files and /api/v1/tags endpoints.
 *
 * Uses cursor-based pagination (cursor + limit) matching the backend contract.
 * All methods delegate to the shared apiClient (JWT auth + auto-refresh).
 *
 * Extended in M17 to support:
 *   - Google Drive folder tree (FolderNode, getSourceTree)
 *   - File stats with embedding mode indicator (FileStatsDto, getFileStats)
 *   - Folder-aware bulk re-embed (folderExternalId param on bulkReEmbed)
 */

import { apiClient } from './client';

// ===========================================================================
// Shared types
// ===========================================================================

/**
 * File processing status — mirrors the backend FileStatus enum.
 */
export type FileStatus = 'PENDING' | 'PROCESSING' | 'INDEXED' | 'ERROR' | 'UNSUPPORTED' | 'DELETED';

/**
 * Derived embedding status returned by the API alongside the raw status.
 * Computed server-side from the FileStatus column — no extra DB query needed.
 *
 * Mapping:
 *   PENDING       → "pending"
 *   PROCESSING    → "processing"
 *   INDEXED       → "embedded"
 *   ERROR         → "failed"
 *   UNSUPPORTED   → "unsupported"
 *   DELETED       → "deleted"
 */
export type EmbeddingStatus = 'pending' | 'processing' | 'embedded' | 'failed' | 'unsupported' | 'deleted';

/**
 * MIME group categories for filtering.
 */
export type MimeGroup = 'document' | 'image' | 'audio' | 'video' | 'spreadsheet' | 'other';

/**
 * Tag reference as embedded in a KmsFile response.
 */
export interface KmsFileTag {
  id: string;
  name: string;
  color: string;
}

/**
 * A file in the knowledge base as returned by the API.
 *
 * New fields added for Google Drive support (M17):
 *   - parentFolderId: the Drive folder that contains this file (null for root)
 *   - isFolder: true when this entry is a Drive folder node (not a scannable file)
 *   - isGAppsFile: true for Google Workspace native formats (Docs, Sheets, Slides, Forms)
 *     whose binary export is not yet supported; content will not be embedded
 *   - webViewLink: direct URL to open the file in the Google Drive web UI
 */
export interface KmsFile {
  id: string;
  name: string;
  path: string;
  mimeType: string;
  sizeBytes: number;
  status: FileStatus;
  /** Derived embedding status — computed server-side from status column (FR-01). */
  embeddingStatus?: EmbeddingStatus;
  sourceId: string;
  collectionId: string | null;
  tags: KmsFileTag[];
  indexedAt: string | null;
  createdAt: string;
  updatedAt: string;
  /** The externalId of the Drive folder this file lives in, or null for root items. */
  parentFolderId?: string | null;
  /** True when this entry represents a Google Drive folder rather than a file. */
  isFolder?: boolean;
  /**
   * True for Google Workspace native files (application/vnd.google-apps.*) that
   * cannot be downloaded directly (Docs, Sheets, Slides, etc.).
   * These files are listed in the tree but cannot be embedded until export is implemented.
   */
  isGAppsFile?: boolean;
  /** Direct URL to open this file in the Google Drive web interface. */
  webViewLink?: string | null;
}

// ===========================================================================
// Drive folder tree types (M17)
// ===========================================================================

/**
 * A node in the Google Drive folder tree returned by GET /sources/:id/tree.
 *
 * The tree is recursive — each FolderNode may contain child FolderNodes in its
 * `children` array.  Leaf nodes (non-folder files) have `children: []`.
 */
export interface FolderNode {
  /** Database ID of the kms_file row (null for nodes not yet persisted). */
  id: string;
  /** The Google Drive file/folder ID (stable across renames). */
  externalId: string;
  /** Display name from Google Drive. */
  name: string;
  /** True when this node represents a folder. */
  isFolder: boolean;
  /**
   * True for Google Workspace native files (Docs, Sheets, Slides, Forms).
   * These cannot be downloaded/embedded until export support is added.
   */
  isGAppsFile: boolean;
  /** Raw MIME type from Google Drive. */
  mimeType: string;
  /** URL to open the file in Google Drive web UI. */
  webViewLink?: string;
  /** externalId of the parent folder, or undefined for root items. */
  parentFolderId?: string;
  /** Direct children of this node (recursive). Empty array for leaf files. */
  children: FolderNode[];
  /**
   * Total number of scannable (non-folder) files within this subtree.
   * Used to display file counts on folder rows.
   */
  fileCount: number;
  /** Embedding status of this file node (absent for folders). */
  embeddingStatus?: EmbeddingStatus;
}

// ===========================================================================
// File stats types (M17)
// ===========================================================================

/**
 * Embedding mode configured in .kms/config.json.
 *
 * "auto"   — files are embedded immediately after scanning
 * "manual" — files are listed as PENDING; the user must trigger embedding
 */
export type EmbeddingMode = 'auto' | 'manual';

/**
 * Aggregate file statistics returned by GET /files/stats.
 *
 * Used by EmbedModeIndicator and FileStats summary panel.
 */
export interface FileStatsDto {
  /** Total count of non-deleted files. */
  total: number;
  /** Breakdown by FileStatus. */
  byStatus: Partial<Record<FileStatus, number>>;
  /** Count of entries where isFolder = true. */
  totalFolders: number;
  /** Count of Google Workspace native files that cannot be embedded. */
  totalGAppsFiles: number;
  /**
   * Current embedding mode from the KMS feature-flag config.
   * "auto" — embed immediately on scan; "manual" — user-triggered.
   */
  embeddingMode: EmbeddingMode;
}

// ===========================================================================
// Transcription types
// ===========================================================================

/**
 * Transcription job status for an audio or video file.
 * Mirrors the backend VoiceJob schema returned by GET /files/:id/transcription.
 */
export interface TranscriptionStatus {
  id: string;
  status: 'PENDING' | 'PROCESSING' | 'COMPLETED' | 'FAILED' | 'SKIPPED';
  language: string | null;
  durationSeconds: number | null;
  completedAt: string | null;
  errorMsg: string | null;
  modelUsed: string | null;
  createdAt: string;
}

// ===========================================================================
// Files API
// ===========================================================================

/**
 * Parameters for listing files with cursor pagination and optional filters.
 */
export interface ListFilesParams {
  /** Opaque cursor from the previous page's nextCursor field */
  cursor?: string;
  /** Number of items to return (default 20) */
  limit?: number;
  /** Filter by source ID */
  sourceId?: string;
  /** Filter by MIME group (document, image, audio, etc.) */
  mimeGroup?: MimeGroup;
  /** Filter by processing status */
  status?: FileStatus;
  /**
   * Filter by derived embedding status (FR-13).
   * Maps to the underlying FileStatus on the backend.
   */
  embeddingStatus?: EmbeddingStatus;
  /** Filter by collection ID */
  collectionId?: string;
  /** Filter by tag names (AND semantics) */
  tags?: string[];
  /** Search within filename (case-insensitive substring) */
  search?: string;
  /** Sort field */
  sortBy?: 'name' | 'createdAt' | 'sizeBytes' | 'mimeType';
  /** Sort direction */
  sortDir?: 'asc' | 'desc';
}

/**
 * Paginated list response using cursor pagination.
 */
export interface ListFilesResponse {
  items: KmsFile[];
  /** Opaque cursor for the next page; absent when no more pages exist */
  nextCursor?: string;
  /** Total count of matching files (for display purposes) */
  total: number;
}

/**
 * Typed API methods for the /files resource.
 */
const _realFilesApi = {
  /**
   * GET /files — returns a cursor-paginated list of files with optional filters.
   */
  list: (params: ListFilesParams = {}): Promise<ListFilesResponse> => {
    const qs = new URLSearchParams();
    if (params.cursor) qs.set('cursor', params.cursor);
    if (params.limit !== undefined) qs.set('limit', String(params.limit));
    if (params.sourceId) qs.set('sourceId', params.sourceId);
    if (params.mimeGroup) qs.set('mimeGroup', params.mimeGroup);
    if (params.embeddingStatus) qs.set('embeddingStatus', params.embeddingStatus);
    else if (params.status) qs.set('status', params.status);
    if (params.collectionId) qs.set('collectionId', params.collectionId);
    if (params.tags?.length) qs.set('tags', params.tags.join(','));
    if (params.search) qs.set('search', params.search);
    if (params.sortBy) qs.set('sortBy', params.sortBy);
    if (params.sortDir) qs.set('sortDir', params.sortDir);
    return apiClient.get<ListFilesResponse>(`/files?${qs.toString()}`);
  },

  /**
   * GET /files/:id — returns a single file by ID.
   */
  get: (id: string): Promise<KmsFile> =>
    apiClient.get<KmsFile>(`/files/${id}`),

  /**
   * DELETE /files/:id — permanently deletes a file.
   */
  delete: (id: string): Promise<void> =>
    apiClient.delete<void>(`/files/${id}`),

  /**
   * POST /files/bulk-delete — deletes multiple files at once.
   */
  bulkDelete: (ids: string[]): Promise<{ deleted: number }> =>
    apiClient.post<{ deleted: number }>('/files/bulk-delete', { ids }),

  /**
   * POST /files/bulk-re-embed — resets file status to PENDING and re-queues
   * up to 100 files for embedding. Files not owned by the user are ignored.
   *
   * @param ids - Array of kms_file UUIDs to re-embed individually.
   * @param folderExternalId - Optional Google Drive externalId of a folder;
   *   when provided the backend resolves all files under that folder and
   *   re-queues them, in addition to any explicit `ids`.
   * @returns `{ queued: N }` where N is the count of files actually queued.
   */
  bulkReEmbed: (ids: string[], folderExternalId?: string): Promise<{ queued: number }> =>
    apiClient.post<{ queued: number }>('/files/bulk-re-embed', {
      ids,
      // Only include folderExternalId when it has a value — keeps the request
      // body clean for the common case of individual-file re-embed.
      ...(folderExternalId ? { folderExternalId } : {}),
    }),

  /**
   * POST /files/:id/retry — re-queues a failed file for processing.
   * Resets the file status to PENDING and triggers a new scan/embed pipeline run.
   */
  retry: (id: string): Promise<void> =>
    apiClient.post<void>(`/files/${id}/retry`),

  /**
   * POST /files/:id/reindex — deletes existing chunks and re-queues the file
   * for the full embed pipeline. Returns `{ fileId, status: 'queued' }`.
   */
  reindexFile: (id: string): Promise<{ fileId: string; status: string }> =>
    apiClient.post<{ fileId: string; status: string }>(`/files/${id}/reindex`),

  /**
   * GET /files/:id/transcription — returns transcription job status for audio/video files.
   * Returns null when no transcription job exists for the file.
   */
  getTranscription: (fileId: string): Promise<TranscriptionStatus | null> =>
    apiClient.get<TranscriptionStatus | null>(`/files/${fileId}/transcription`),

  /**
   * GET /sources/:sourceId/tree — returns the full Google Drive folder tree
   * for the given source.
   *
   * The tree is pre-fetched by the backend after each scan run and cached in
   * the kms_files table.  The root-level items are returned directly; each node
   * has a `children` array for recursive rendering.
   *
   * @param sourceId - The kms_source UUID to fetch the tree for.
   * @returns Array of root-level FolderNode objects (recursive).
   */
  getSourceTree: (sourceId: string): Promise<FolderNode[]> =>
    apiClient.get<FolderNode[]>(`/sources/${sourceId}/tree`),

  /**
   * GET /files/stats — returns aggregate file statistics plus the current
   * embedding mode from the KMS feature-flag config.
   *
   * Used by EmbedModeIndicator and the Files page summary header.
   *
   * @returns FileStatsDto with total counts and embeddingMode.
   */
  getFileStats: (): Promise<FileStatsDto> =>
    apiClient.get<FileStatsDto>('/files/stats'),
};

// ===========================================================================
// Tags API
// ===========================================================================

/**
 * A user-defined tag that can be applied to files.
 */
export interface KmsTag {
  id: string;
  name: string;
  /** Hex color string (e.g. "#6366f1") */
  color: string;
  /** Number of files carrying this tag */
  fileCount: number;
  createdAt: string;
}

/**
 * Typed API methods for the /tags resource.
 */
const _realTagsApi = {
  list: (): Promise<KmsTag[]> => apiClient.get<KmsTag[]>('/tags'),
  create: (name: string, color: string): Promise<KmsTag> => apiClient.post<KmsTag>('/tags', { name, color }),
  update: (id: string, payload: Partial<{ name: string; color: string }>): Promise<KmsTag> => apiClient.patch<KmsTag>(`/tags/${id}`, payload),
  delete: (id: string): Promise<void> => apiClient.delete<void>(`/tags/${id}`),
  addToFile: (fileId: string, tagId: string): Promise<void> => apiClient.post<void>(`/files/${fileId}/tags/${tagId}`),
  removeFromFile: (fileId: string, tagId: string): Promise<void> => apiClient.delete<void>(`/files/${fileId}/tags/${tagId}`),
  bulkTag: (fileIds: string[], tagId: string): Promise<void> => apiClient.post<void>('/files/bulk-tag', { fileIds, tagId }),
};

// ── Mock swap ───────────────────────────────────────────────────────────────
// To use real API: remove NEXT_PUBLIC_USE_MOCK from .env.local (or set to false).

import { mockFilesApi, mockTagsApi } from '@/lib/mock/handlers/files.mock';
const USE_MOCK = process.env.NEXT_PUBLIC_USE_MOCK === 'true';

export const filesApi = USE_MOCK ? mockFilesApi : _realFilesApi;
export const tagsApi = USE_MOCK ? mockTagsApi : _realTagsApi;
