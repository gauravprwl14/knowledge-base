# Flow: Transcript Writeback Flow

## Overview

After the voice-app completes Whisper transcription, the existing pipeline stores the transcript text in `kms_chunks` but does not write it back to the user's Drive or local filesystem. The new `TranscriptFiler` module in `embed-worker` closes this gap: it writes `{video-name}-transcript.md` alongside the source video, registers a `kms_backlinks` row, and publishes a `FileDiscoveredMessage` so the transcript is indexed as a normal file. The transcript then appears in the user's Obsidian vault and is searchable in KMS.

## Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    participant VA as voice-app (TranscriptionHandler)
    participant MQ as RabbitMQ (kms.embed)
    participant EH as embed-worker (EmbedHandler)
    participant TF as TranscriptFiler
    participant GD as GoogleDriveUploader
    participant FS as Local File System
    participant BL as BacklinkRegistrar
    participant DB as PostgreSQL (kms_files, kms_backlinks)
    participant EQ as RabbitMQ (kms.embed)
    participant EW as embed-worker (next cycle)

    VA->>VA: WhisperService.transcribe(audio_path)
    VA->>DB: UPDATE kms_voice_jobs SET status='COMPLETED'
    VA->>MQ: publish TranscriptionResultMessage { file_id, transcript_text, source_type, source_path }

    MQ-->>EH: consume TranscriptionResultMessage
    EH->>EH: chunk + embed transcript_text into Qdrant
    EH->>DB: INSERT kms_chunks (transcript chunks)

    alt features.transcriptWriteback.enabled = true
        EH->>TF: file_transcript(msg, transcript_text)

        TF->>TF: build filename: "{stem}-transcript.md"
        TF->>TF: build YAML frontmatter (source_file_id, transcribed_at, provider, language)
        TF->>TF: format transcript as Markdown

        alt source_type == "google_drive" AND writebackToDrive = true
            TF->>GD: upload(parent_folder_id, filename, content)
            GD->>GD: decrypt OAuth tokens (AES-256-GCM)
            GD->>GD: Drive API files().create()
            GD-->>TF: { drive_file_id }
        else source_type in ("local", "obsidian") AND writebackToLocal = true
            TF->>FS: write {source_dir}/{stem}-transcript.md
            FS-->>TF: ok
        end

        TF->>DB: INSERT kms_files (path, mime_type=text/markdown, wiki_source=false)
        DB-->>TF: { transcript_file_id }

        TF->>BL: register(source_file_id=video_file_id, target_file_id=transcript_file_id, link_type='transcript')
        BL->>DB: INSERT kms_backlinks ON CONFLICT DO NOTHING
        DB-->>BL: ok

        TF->>EQ: publish FileDiscoveredMessage { file_id=transcript_file_id, path, mime_type }
        EQ-->>EW: consume FileDiscoveredMessage (next embed cycle)
        EW->>EW: extract + chunk + embed transcript file (indexes as normal kms_file)
    end

    EH->>MQ: ack()
```

## Error Flows

| Step | Failure | Handling |
|------|---------|---------|
| Drive upload fails (read-only folder) | `DriveUploadError` | `TranscriptFileError(retryable=False)` → log error + skip writeback; transcript still stored in `kms_chunks` |
| Drive upload fails (transient network) | `DriveUploadError` | `TranscriptFileError(retryable=True)` → `nack(requeue=True)` |
| Local file write fails (permissions) | `PermissionError` | `TranscriptFileError(retryable=False)` → log error + skip |
| Backlink INSERT fails | PostgreSQL unavailable | `BacklinkRegistrationError(retryable=True)` → `nack(requeue=True)` |
| `features.transcriptWriteback.enabled = false` | Feature disabled | Skip `TranscriptFiler` call entirely; ack normally |

## Dependencies

- `RabbitMQ`: `kms.embed` queue (input and output)
- `PostgreSQL`: `kms_files`, `kms_backlinks`, `kms_voice_jobs` tables
- `Google Drive API`: for Drive-backed sources — requires `GoogleDriveUploader`
- `Local File System`: for local and Obsidian-backed sources
- `embed-worker`: `TranscriptFiler` and `BacklinkRegistrar` are modules within `services/embed-worker/`
