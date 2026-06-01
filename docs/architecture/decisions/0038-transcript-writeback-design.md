# 0038 — Transcript Writeback Design: Write-to-Origin + Natural Re-Discovery

- **Status**: Proposed
- **Date**: 2026-04-04
- **Deciders**: Architecture Team
- **Tags**: [voice, transcript, backlinks, pipeline]

## Context and Problem Statement

After Whisper transcribes an audio or video file, the transcript text is stored in `kms_chunks` but never surfaces as a standalone file alongside the source video in Google Drive or the local filesystem. Users cannot find the transcript in their Obsidian vault, and there is no explicit database relationship between the video file and its transcript. Two designs are possible: store the transcript only in the DB, or write it back to the origin storage as a new `.md` file.

## Decision Drivers

- Transcript should be visible in the user's Obsidian vault alongside the source video (core UX requirement)
- Transcript should be searchable as a first-class file in KMS
- Design should reuse the existing ingest pipeline (scan-worker → embed-worker) without bypassing it
- Backlink between video and transcript must be queryable for wiki synthesis and health checks
- Minimal new code surface area

## Considered Options

- **Option A**: Write-to-origin — `TranscriptFiler` writes `{video-name}-transcript.md` alongside the source video in Drive/local; transcript is then discovered and indexed by the existing pipeline as a new `kms_files` row
- **Option B**: DB-only — transcript stored only in `kms_chunks`; no file written back; backlink registered between the voice job and the video `kms_files` row using the existing `KmsTranscriptionLink` table
- **Option C**: Transcript endpoint — new `POST /transcripts/{id}/export` endpoint that writes the file on demand when the user requests it

## Decision Outcome

Chosen: **Option A — Write-to-origin**.

Writing the transcript back to the origin storage location is non-invasive (it adds a new file, never modifies the source video record), and it reuses the full existing ingest pipeline end-to-end. The transcript becomes a normal `kms_files` row indexed like any other Markdown file — no special-casing needed in search, embedding, or Qdrant. Obsidian users see the transcript appear naturally next to the video. The `BacklinkRegistrar.register()` call creates the explicit file-to-file relationship in `kms_backlinks` that wiki synthesis and health checks need.

### Consequences

**Good:**
- Transcript visible in Obsidian vault without any UI changes
- Transcript indexed by standard embedding pipeline — no special search path
- `kms_backlinks` provides queryable, typed relationship between video and transcript
- Idempotent: if transcript file already exists (re-run), `FileDiscoveredMessage` is published but embed-worker's `ON CONFLICT DO NOTHING` deduplication prevents double-indexing
- Zero changes to scan-worker or the embedding pipeline

**Bad / Trade-offs:**
- Requires write access back to Google Drive (new `GoogleDriveUploader` class — counterpart to existing `GoogleDriveDownloader`)
- If the source video is in a read-only Drive folder shared with the user, the upload will fail — handled by `TranscriptFileError` with `retryable=False`
- Transcript file counts toward the user's storage on Drive (acceptable — it is the user's content)

**Neutral:**
- `KmsTranscriptionLink` table (linking voice jobs to kms_files) is not removed — it remains for voice job lifecycle tracking. `kms_backlinks` adds the file-to-file relationship on top.

## Pros and Cons of the Options

### Option A: Write-to-Origin

- ✅ Transcript visible in Obsidian/Drive without any UI changes
- ✅ Reuses full ingest pipeline — no search special-casing
- ✅ Idempotent via embed-worker deduplication
- ❌ Requires `GoogleDriveUploader` (new class, ~100 LoC)
- ❌ Fails silently if Drive folder is read-only

### Option B: DB-Only

- ✅ No file system writes — simpler
- ❌ Transcript not visible in Obsidian or Drive
- ❌ Requires special search path to surface transcripts alongside their videos
- ❌ Does not satisfy the core UX requirement

### Option C: On-Demand Export

- ✅ User controls when file is written
- ❌ Requires new endpoint + UI trigger
- ❌ Transcript not proactively available — user must remember to export
- ❌ Increases API surface area unnecessarily
