import { ApiProperty } from '@nestjs/swagger';

/**
 * A single file item returned in the list response.
 * Field names mirror the kms_files table columns.
 *
 * New fields added in migration 20260405000001_add_folder_hierarchy_gapps_flags:
 * - parentFolderId: external Drive parent folder ID, or null for root items
 * - isFolder:       true when this row represents a Drive folder entry
 * - isGAppsFile:    true when the file is a Google Workspace document
 */
export class FileItemDto {
  @ApiProperty() id: string;
  @ApiProperty() userId: string;
  @ApiProperty() sourceId: string;
  @ApiProperty() name: string;
  @ApiProperty() path: string;
  @ApiProperty() mimeType: string;
  @ApiProperty() sizeBytes: string; // BigInt serialised as string
  @ApiProperty({ nullable: true }) checksumSha256: string | null;
  @ApiProperty() status: string;
  @ApiProperty({ nullable: true }) junkStatus: string | null;
  @ApiProperty({ nullable: true }) externalId: string | null;
  @ApiProperty({ nullable: true }) webViewLink: string | null;

  /**
   * External Drive ID of the parent folder.
   * Null for root-level items and non-Drive sources.
   */
  @ApiProperty({
    nullable: true,
    description: 'External Drive ID of the parent folder, null if root or non-Drive source',
    example: '0B4eBxiMVs0XRA5nFMdKvBdBZjgm',
  })
  parentFolderId: string | null;

  /**
   * True when this row represents a Google Drive folder entry (not a file).
   * Folder rows are included so the UI can render the virtual folder tree.
   */
  @ApiProperty({
    default: false,
    description: 'True when this entry is a Drive folder, not a file',
  })
  isFolder: boolean;

  /**
   * True when the file is a Google Workspace document (Docs, Sheets, Slides).
   * Phase 1: status is UNSUPPORTED for these files (export not yet implemented).
   * Phase 2: export-to-text will enable embedding.
   */
  @ApiProperty({
    default: false,
    description: 'True when this is a Google Workspace file (Docs/Sheets/Slides)',
  })
  isGAppsFile: boolean;

  @ApiProperty() createdAt: string;
  @ApiProperty() updatedAt: string;
}

/**
 * ListFilesResponseDto — envelope for GET /files.
 *
 * Cursor-paginated: pass `nextCursor` back as `?cursor=` on the next request.
 * `nextCursor` is null when the last page has been reached.
 */
export class ListFilesResponseDto {
  @ApiProperty({ type: [FileItemDto] })
  items: FileItemDto[];

  @ApiProperty({ nullable: true, description: 'Opaque cursor — pass as ?cursor= for next page' })
  nextCursor: string | null;

  @ApiProperty({ description: 'Total matching records (across all pages)' })
  total: number;
}
