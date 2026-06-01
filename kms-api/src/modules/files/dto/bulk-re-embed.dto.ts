import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import {
  IsArray,
  IsUUID,
  ArrayMaxSize,
  IsOptional,
  IsString,
  IsNotEmpty,
  ValidateIf,
} from 'class-validator';

/**
 * BulkReEmbedDto — payload for POST /files/bulk-re-embed.
 *
 * Two modes of operation:
 *
 * **Mode A — explicit IDs** (existing behaviour):
 * Provide `ids` with 1–100 file UUIDs. The service resets those files to
 * PENDING and publishes embed job messages to `kms.embed`.
 *
 * **Mode B — folder-based expansion** (Phase 1, flat only):
 * Provide `folderExternalId` (a Drive external folder ID). When present, the
 * `ids` field is ignored. The service queries all non-deleted, non-folder,
 * non-GApps files whose `parent_folder_id` matches the given external ID and
 * queues them for re-embedding.
 *
 * Phase 1 limitation: only **direct children** of the folder are expanded;
 * recursive sub-folder expansion is deferred to Phase 2.
 *
 * Files owned by other users are silently ignored in both modes.
 */
export class BulkReEmbedDto {
  /**
   * Array of file UUIDs to re-embed (Mode A). Max 100 per request.
   * Ignored when `folderExternalId` is provided.
   *
   * @example ['123e4567-e89b-12d3-a456-426614174000']
   */
  @ApiProperty({
    type: [String],
    maxItems: 100,
    required: false,
    description:
      'Array of file UUIDs to re-embed (max 100). ' +
      'Ignored when folderExternalId is provided.',
    example: ['123e4567-e89b-12d3-a456-426614174000'],
  })
  // Required only when folderExternalId is absent
  @ValidateIf(o => !o.folderExternalId)
  @IsArray()
  @ArrayMaxSize(100)
  @IsUUID('4', { each: true })
  ids: string[];

  /**
   * External Drive folder ID (Mode B, Phase 1 — flat expansion only).
   *
   * When provided, `ids` is ignored. All non-deleted, non-folder, non-GApps
   * direct children of this folder (matched by `parent_folder_id`) are queued
   * for re-embedding.
   *
   * Phase 1 limitation: only direct children are expanded. Recursive
   * sub-folder traversal is deferred to Phase 2.
   *
   * @example '0B4eBxiMVs0XRA5nFMdKvBdBZjgm'
   */
  @ApiPropertyOptional({
    type: String,
    description:
      'External Drive folder ID. When provided, ids is ignored and all ' +
      'direct non-folder, non-GApps file children of this folder are queued. ' +
      'Phase 1: flat expansion only (no recursive sub-folder traversal).',
    example: '0B4eBxiMVs0XRA5nFMdKvBdBZjgm',
  })
  @IsOptional()
  @IsString()
  @IsNotEmpty()
  folderExternalId?: string;
}

/**
 * Response for a bulk-re-embed operation.
 */
export class BulkReEmbedResponseDto {
  /**
   * Number of files actually queued for re-embedding.
   * Equals the count of owned files found; foreign IDs are excluded silently.
   */
  @ApiProperty({ example: 3 })
  queued!: number;
}
