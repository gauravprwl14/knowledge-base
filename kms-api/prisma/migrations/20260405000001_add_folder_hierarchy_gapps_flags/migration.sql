-- Migration: Add Folder Hierarchy and GApps flags to kms_files
-- ADR: docs/architecture/decisions/ (folder-hierarchy-manual-embed)
-- Date: 2026-04-05
-- Purpose: Enable Google Drive folder tree display and manual embedding workflow.
--
-- Three nullable/defaulted columns added to kms_files:
--   parent_folder_id  — external Drive folder ID of the parent folder
--   is_folder         — true when the row represents a Drive folder (not a file)
--   is_gapps_file     — true when the file is a Google Workspace doc (Docs/Sheets/Slides)
--
-- All three are backward-compatible: existing rows get NULL / false defaults.
-- No existing queries break.

-- parent_folder_id: stores the Drive folder ID string (not a UUID) of the
-- immediate parent folder.  Nullable — local files and root-level Drive files
-- have no parent in our model.
ALTER TABLE kms_files
  ADD COLUMN IF NOT EXISTS parent_folder_id VARCHAR(255);

-- is_folder: folder entries are synced from Google Drive so the UI can render
-- the full tree structure.  Folders are never sent to the embed queue.
ALTER TABLE kms_files
  ADD COLUMN IF NOT EXISTS is_folder BOOLEAN NOT NULL DEFAULT FALSE;

-- is_gapps_file: Google Workspace files (Docs, Sheets, Slides) cannot be
-- downloaded directly — they require a Drive export call.
-- Phase 1: synced as metadata-only (status stays PENDING / UNSUPPORTED).
-- Phase 2: export to plain text / CSV for embedding.
ALTER TABLE kms_files
  ADD COLUMN IF NOT EXISTS is_gapps_file BOOLEAN NOT NULL DEFAULT FALSE;

-- Index on parent_folder_id to make folder tree queries fast.
-- Most queries filter by source_id + parent_folder_id (folder contents).
CREATE INDEX IF NOT EXISTS kms_files_parent_folder_id_idx
  ON kms_files (source_id, parent_folder_id);

-- Index to quickly find all folder entries for a source (tree root build).
CREATE INDEX IF NOT EXISTS kms_files_is_folder_idx
  ON kms_files (source_id, is_folder)
  WHERE is_folder = TRUE;
