"""Transcript filer — writes transcription results back to the source location.

After the voice-app produces a transcript, this module creates a companion
``.md`` file at the same location as the original audio/video file.

Source routing:
- ``google_drive``: calls ``GoogleDriveUploader`` to create the file in the
  same Drive folder as the source video.
- ``local`` / ``obsidian``: writes to the filesystem in the same directory.

The generated filename is always ``{original_stem}-transcript.md``.
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import asyncpg
import structlog

from app.services.google_drive_uploader import GoogleDriveUploader
from app.utils.errors import TranscriptFilerError

logger = structlog.get_logger(__name__)

# Maximum number of Whisper segments included in the markdown table.
# Very long recordings can have thousands of segments; we cap the table to
# keep file sizes manageable.  The full text is always included above the table.
_MAX_SEGMENTS_IN_TABLE = 500


@dataclass
class TranscriptFileResult:
    """Result returned by ``TranscriptFiler.file_transcript``.

    Attributes:
        created_file_id: For Google Drive sources, the Drive file ID of the
            new transcript file.  ``None`` for local / Obsidian sources.
        path: Filesystem path (local/Obsidian) or Drive parent folder path
            (Drive) of the created file.
        filename: Basename of the created transcript file.
    """

    created_file_id: Optional[str]
    path: str
    filename: str


class TranscriptFiler:
    """Writes voice transcription results back to the source location.

    For Google Drive sources: creates a new ``.md`` file in the same folder
    as the source video using the Drive API.

    For local/Obsidian sources: creates a new ``.md`` file in the same
    directory as the source video on the local filesystem.

    The generated file uses the naming convention:
        ``{original_filename_without_ext}-transcript.md``

    Args:
        drive_uploader: Injected ``GoogleDriveUploader`` instance.
            Defaults to a new instance when ``None``.
    """

    def __init__(
        self,
        drive_uploader: Optional[GoogleDriveUploader] = None,
    ) -> None:
        # Allow injection for testing without network calls
        self._uploader = drive_uploader or GoogleDriveUploader()

    async def file_transcript(
        self,
        source_file_id: str,
        source_type: str,
        original_filename: str,
        original_path: str,
        transcript_text: str,
        segments: list[dict],
        source_config: dict,
        db_conn: asyncpg.Connection,
    ) -> TranscriptFileResult:
        """File the transcript and return the path/Drive ID of the created file.

        Determines the target location from ``source_type`` and ``original_path``,
        formats the transcript as structured Markdown, and writes it to disk or
        Google Drive.

        For Google Drive: queries the DB for the source's ``encrypted_tokens``
        and ``parent_folder_id`` if not already present in ``source_config``.

        Args:
            source_file_id: UUID string of the original audio/video ``kms_files`` row.
                Used to look up Drive credentials when ``source_config`` is incomplete.
            source_type: Source connector type: ``"google_drive"``, ``"local"``,
                or ``"obsidian"``.
            original_filename: Original basename of the audio/video file
                (e.g. ``"standup-2024-04-01.mp4"``).
            original_path: Filesystem path (local) or Drive file ID (Google Drive)
                of the source audio/video file.
            transcript_text: Full transcript text to embed in the markdown body.
            segments: List of Whisper segment dicts.  Each dict should have at
                least ``"start"`` (float, seconds) and ``"text"`` (str) keys.
            source_config: Dict of per-source configuration.  For Google Drive this
                must contain (or the DB row must supply) ``"encrypted_tokens"`` and
                optionally ``"parent_folder_id"``.
            db_conn: Live ``asyncpg.Connection`` for DB lookups.

        Returns:
            ``TranscriptFileResult`` with the path and Drive file ID of the
            created transcript file.

        Raises:
            TranscriptFilerError: On any failure to create the transcript file.
        """
        log = logger.bind(
            source_file_id=source_file_id,
            source_type=source_type,
            original_filename=original_filename,
        )
        log.info("transcript_filer_start")

        # Derive the transcript filename from the original file's stem
        stem = Path(original_filename).stem
        transcript_filename = f"{stem}-transcript.md"

        # Build the markdown content
        markdown_content = self._format_transcript_markdown(
            original_filename=original_filename,
            original_path=original_path,
            transcript_text=transcript_text,
            segments=segments,
        )

        # Route to the appropriate writer based on source type
        source_type_lower = source_type.lower()
        if source_type_lower == "google_drive":
            result = await self._file_to_drive(
                source_file_id=source_file_id,
                transcript_filename=transcript_filename,
                markdown_content=markdown_content,
                source_config=source_config,
                db_conn=db_conn,
                log=log,
            )
        elif source_type_lower in ("local", "obsidian"):
            result = await self._file_to_local(
                original_path=original_path,
                transcript_filename=transcript_filename,
                markdown_content=markdown_content,
                log=log,
            )
        else:
            # Unknown source type — log and raise so the caller can decide whether
            # to treat this as fatal.  We use retryable=False because retrying
            # will hit the same unknown-type branch.
            raise TranscriptFilerError(
                f"Unsupported source_type '{source_type}' for transcript writeback",
                retryable=False,
            )

        log.info(
            "transcript_filer_complete",
            transcript_filename=transcript_filename,
            created_file_id=result.created_file_id,
            path=result.path,
        )
        return result

    # ------------------------------------------------------------------
    # Google Drive path
    # ------------------------------------------------------------------

    async def _file_to_drive(
        self,
        source_file_id: str,
        transcript_filename: str,
        markdown_content: str,
        source_config: dict,
        db_conn: asyncpg.Connection,
        log: structlog.BoundLogger,
    ) -> TranscriptFileResult:
        """Upload transcript markdown to the same Drive folder as the source video.

        Resolves credentials and parent folder ID from ``source_config`` or,
        if missing, from the ``kms_sources`` DB row.

        Args:
            source_file_id: UUID of the original ``kms_files`` row.
            transcript_filename: Filename to use for the transcript in Drive.
            markdown_content: Full markdown text to upload.
            source_config: Per-source config dict.
            db_conn: DB connection for credential lookup.
            log: Bound structlog logger.

        Returns:
            ``TranscriptFileResult`` with the new Drive file ID.

        Raises:
            TranscriptFilerError: On missing credentials or upload failure.
        """
        encrypted_tokens: Optional[str] = source_config.get("encrypted_tokens")
        parent_folder_id: str = source_config.get("parent_folder_id", "")
        api_secret: str = source_config.get("api_key_encryption_secret", "")

        # If credentials are not in source_config, fetch from the DB.
        # The kms_sources row holds the encrypted Drive OAuth tokens.
        if not encrypted_tokens:
            row = await db_conn.fetchrow(
                """
                SELECT s.encrypted_tokens,
                       f.source_metadata
                  FROM kms_files  f
                  JOIN kms_sources s ON s.id = f.source_id
                 WHERE f.id = $1::uuid
                """,
                source_file_id,
            )
            if not row or not row["encrypted_tokens"]:
                raise TranscriptFilerError(
                    f"No encrypted_tokens found for file '{source_file_id}' — "
                    "cannot upload transcript to Drive",
                    retryable=False,
                )
            encrypted_tokens = row["encrypted_tokens"]

            # Try to extract the parent folder ID from the file's source_metadata
            if not parent_folder_id:
                file_meta: dict = row["source_metadata"] or {}
                parents = file_meta.get("parents", [])
                if parents:
                    parent_folder_id = parents[0]

        # Fall back to the default env secret if source_config didn't provide one
        if not api_secret:
            api_secret = os.getenv(
                "API_KEY_ENCRYPTION_SECRET", "dev-secret-32-bytes-exactly!!!!!!"
            )

        log.info(
            "transcript_filer_drive_upload",
            parent_folder_id=parent_folder_id or "(root)",
        )

        try:
            drive_file_id = await self._uploader.upload_text_file(
                filename=transcript_filename,
                content=markdown_content,
                parent_folder_id=parent_folder_id,
                encrypted_tokens=encrypted_tokens,
                api_key_encryption_secret=api_secret,
            )
        except Exception as exc:
            raise TranscriptFilerError(str(exc)) from exc

        return TranscriptFileResult(
            created_file_id=drive_file_id,
            path=parent_folder_id,
            filename=transcript_filename,
        )

    # ------------------------------------------------------------------
    # Local filesystem path
    # ------------------------------------------------------------------

    async def _file_to_local(
        self,
        original_path: str,
        transcript_filename: str,
        markdown_content: str,
        log: structlog.BoundLogger,
    ) -> TranscriptFileResult:
        """Write transcript markdown to the same directory as the source video.

        The write is offloaded to a thread pool so the event loop is not blocked
        by filesystem I/O.

        Args:
            original_path: Filesystem path to the original audio/video file.
            transcript_filename: Filename for the transcript ``.md`` file.
            markdown_content: Full markdown text to write.
            log: Bound structlog logger.

        Returns:
            ``TranscriptFileResult`` with the local filesystem path.

        Raises:
            TranscriptFilerError: On any filesystem error.
        """
        parent_dir = str(Path(original_path).parent)
        output_path = str(Path(parent_dir) / transcript_filename)

        log.info("transcript_filer_local_write", output_path=output_path)

        try:
            await asyncio.to_thread(self._write_file, output_path, markdown_content)
        except Exception as exc:
            raise TranscriptFilerError(
                f"Failed to write transcript to '{output_path}': {exc}"
            ) from exc

        return TranscriptFileResult(
            created_file_id=None,
            path=output_path,
            filename=transcript_filename,
        )

    @staticmethod
    def _write_file(path: str, content: str) -> None:
        """Write ``content`` to ``path`` as UTF-8 text.

        Creates parent directories if they do not exist.  This is a blocking
        call and should be invoked via ``asyncio.to_thread``.

        Args:
            path: Absolute path to the output file.
            content: Text content to write.
        """
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)

    # ------------------------------------------------------------------
    # Markdown formatting
    # ------------------------------------------------------------------

    @staticmethod
    def _format_transcript_markdown(
        original_filename: str,
        original_path: str,
        transcript_text: str,
        segments: list[dict],
    ) -> str:
        """Build the structured Markdown document for a transcript.

        Document structure::

            ---
            transcript_of: {original_filename}
            transcript_of_path: {original_path}
            generated_at: {ISO timestamp}
            duration_seconds: {total duration}
            ---

            # Transcript: {original_filename}

            {full transcript text}

            ## Segments

            | Time | Text |
            |------|------|
            | 00:00:01 | First segment... |
            ...

        The ``duration_seconds`` value is derived from the ``end`` timestamp
        of the last segment.  If no segments are provided it defaults to 0.

        Args:
            original_filename: Basename of the source audio/video file.
            original_path: Full path / Drive ID of the source file.
            transcript_text: Complete transcript text from Whisper.
            segments: List of Whisper segment dicts with at least ``"start"``
                and ``"text"`` keys; optionally ``"end"`` for duration.

        Returns:
            Complete markdown string ready for writing.
        """
        generated_at = datetime.now(timezone.utc).isoformat()

        # Compute total duration from the last segment's end time.
        # Whisper segments have "end" (float, seconds); fall back to "start" if absent.
        duration_seconds: float = 0.0
        if segments:
            last_seg = segments[-1]
            duration_seconds = float(
                last_seg.get("end", last_seg.get("start", 0.0))
            )

        # -- YAML front-matter --
        front_matter = (
            "---\n"
            f"transcript_of: {original_filename}\n"
            f"transcript_of_path: {original_path}\n"
            f"generated_at: {generated_at}\n"
            f"duration_seconds: {duration_seconds:.1f}\n"
            "---\n"
        )

        # -- Body --
        body = (
            f"\n# Transcript: {original_filename}\n\n"
            f"{transcript_text.strip()}\n"
        )

        # -- Segments table --
        segments_section = ""
        if segments:
            table_rows: list[str] = []
            # Limit table to avoid extremely large markdown files
            display_segments = segments[:_MAX_SEGMENTS_IN_TABLE]
            for seg in display_segments:
                start_secs = float(seg.get("start", 0.0))
                seg_text = str(seg.get("text", "")).strip()
                # Format timestamp as HH:MM:SS
                hours = int(start_secs // 3600)
                minutes = int((start_secs % 3600) // 60)
                seconds = int(start_secs % 60)
                time_str = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
                # Escape pipe characters in segment text to avoid breaking the table
                seg_text_escaped = seg_text.replace("|", "\\|")
                table_rows.append(f"| {time_str} | {seg_text_escaped} |")

            table_str = "\n".join(table_rows)
            segments_section = (
                "\n\n## Segments\n\n"
                "| Time | Text |\n"
                "|------|------|\n"
                f"{table_str}\n"
            )
            if len(segments) > _MAX_SEGMENTS_IN_TABLE:
                segments_section += (
                    f"\n_Table truncated to {_MAX_SEGMENTS_IN_TABLE} segments "
                    f"(total: {len(segments)})._\n"
                )

        return front_matter + body + segments_section
