"""Tests for TranscriptFiler — transcript writeback to local filesystem and Drive.

Test coverage
-------------
- Markdown formatting (front-matter, body, segments table)
- Segments table truncation at _MAX_SEGMENTS_IN_TABLE
- Local filesystem write (mock filesystem, path resolution)
- Local write creates parent directories
- Google Drive path (mock GoogleDriveUploader)
- Google Drive: resolved parent from source_config vs DB fallback
- Unsupported source_type → TranscriptFilerError (retryable=False)
- TranscriptFileResult fields populated correctly
- Non-fatal exception propagation (caller catches TranscriptFilerError)
"""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# -- environment guard (must be before any app import) --
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/testdb")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")

from app.services.transcript_filer import (  # noqa: E402
    TranscriptFiler,
    TranscriptFileResult,
    _MAX_SEGMENTS_IN_TABLE,
)
from app.utils.errors import TranscriptFilerError  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_segments(n: int) -> list[dict]:
    """Return a list of n synthetic Whisper segment dicts."""
    return [
        {"start": float(i * 5), "end": float(i * 5 + 4), "text": f"Segment {i}"}
        for i in range(n)
    ]


def _make_db_conn(encrypted_tokens: str = "tok", source_metadata: dict | None = None) -> AsyncMock:
    """Return a mock asyncpg Connection that returns a row with encrypted_tokens."""
    conn = AsyncMock()
    row = {"encrypted_tokens": encrypted_tokens, "source_metadata": source_metadata or {}}
    conn.fetchrow = AsyncMock(return_value=row)
    return conn


# ---------------------------------------------------------------------------
# Markdown formatting
# ---------------------------------------------------------------------------

class TestFormatTranscriptMarkdown:
    """Unit tests for the static _format_transcript_markdown helper."""

    def test_front_matter_contains_filename(self):
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="video.mp4",
            original_path="/data/video.mp4",
            transcript_text="Hello world",
            segments=[],
        )
        assert "transcript_of: video.mp4" in md

    def test_front_matter_contains_path(self):
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="video.mp4",
            original_path="/data/video.mp4",
            transcript_text="Hello world",
            segments=[],
        )
        assert "transcript_of_path: /data/video.mp4" in md

    def test_front_matter_duration_derived_from_last_segment(self):
        segments = [
            {"start": 0.0, "end": 10.0, "text": "A"},
            {"start": 10.0, "end": 37.5, "text": "B"},
        ]
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="v.mp4",
            original_path="/v.mp4",
            transcript_text="AB",
            segments=segments,
        )
        assert "duration_seconds: 37.5" in md

    def test_front_matter_duration_zero_when_no_segments(self):
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="v.mp4",
            original_path="/v.mp4",
            transcript_text="text",
            segments=[],
        )
        assert "duration_seconds: 0.0" in md

    def test_body_contains_transcript_text(self):
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="v.mp4",
            original_path="/v.mp4",
            transcript_text="Specific content here",
            segments=[],
        )
        assert "Specific content here" in md

    def test_h1_header_contains_filename(self):
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="meeting.mp4",
            original_path="/meeting.mp4",
            transcript_text="Notes",
            segments=[],
        )
        assert "# Transcript: meeting.mp4" in md

    def test_segments_table_included_when_segments_present(self):
        segments = _make_segments(3)
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="v.mp4",
            original_path="/v.mp4",
            transcript_text="text",
            segments=segments,
        )
        assert "## Segments" in md
        assert "| Time | Text |" in md

    def test_no_segments_table_when_empty(self):
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="v.mp4",
            original_path="/v.mp4",
            transcript_text="text",
            segments=[],
        )
        assert "## Segments" not in md

    def test_segment_timestamp_formatted_as_hhmmss(self):
        segments = [{"start": 3661.0, "end": 3662.0, "text": "Late segment"}]
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="v.mp4",
            original_path="/v.mp4",
            transcript_text="Late segment",
            segments=segments,
        )
        # 3661 seconds = 01:01:01
        assert "01:01:01" in md

    def test_segments_truncated_at_max_limit(self):
        """Segments beyond _MAX_SEGMENTS_IN_TABLE should be truncated."""
        segments = _make_segments(_MAX_SEGMENTS_IN_TABLE + 50)
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="v.mp4",
            original_path="/v.mp4",
            transcript_text="long",
            segments=segments,
        )
        # Truncation notice should appear
        assert "truncated" in md.lower()
        # Table rows: count "| 00:" occurrences as a proxy for segment count
        row_count = md.count("| 00:") + md.count("| 01:")
        assert row_count <= _MAX_SEGMENTS_IN_TABLE

    def test_pipe_characters_in_segment_text_escaped(self):
        segments = [{"start": 0.0, "end": 1.0, "text": "a | b | c"}]
        md = TranscriptFiler._format_transcript_markdown(
            original_filename="v.mp4",
            original_path="/v.mp4",
            transcript_text="a | b | c",
            segments=segments,
        )
        # Original pipes should be escaped to not break markdown table
        assert "a \\| b \\| c" in md


# ---------------------------------------------------------------------------
# Local filesystem write
# ---------------------------------------------------------------------------

class TestTranscriptFilerLocal:
    """Tests for local/obsidian source_type writeback."""

    @pytest.mark.asyncio
    async def test_local_write_creates_file_in_same_directory(self, tmp_path):
        """File should be written to the same directory as the original video."""
        filer = TranscriptFiler()
        original = tmp_path / "subdir" / "video.mp4"
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes(b"")  # dummy file

        db_conn = _make_db_conn()
        result = await filer.file_transcript(
            source_file_id="file-uuid",
            source_type="local",
            original_filename="video.mp4",
            original_path=str(original),
            transcript_text="Hello transcript",
            segments=[],
            source_config={},
            db_conn=db_conn,
        )

        expected_path = tmp_path / "subdir" / "video-transcript.md"
        assert expected_path.exists()
        assert result.created_file_id is None
        assert result.filename == "video-transcript.md"

    @pytest.mark.asyncio
    async def test_local_write_content_matches_markdown_format(self, tmp_path):
        """Written file must contain the YAML front-matter header."""
        filer = TranscriptFiler()
        original = tmp_path / "vid.mp4"
        original.write_bytes(b"")

        db_conn = _make_db_conn()
        await filer.file_transcript(
            source_file_id="file-uuid",
            source_type="local",
            original_filename="vid.mp4",
            original_path=str(original),
            transcript_text="Content here",
            segments=[],
            source_config={},
            db_conn=db_conn,
        )

        written = (tmp_path / "vid-transcript.md").read_text(encoding="utf-8")
        assert "transcript_of: vid.mp4" in written
        assert "Content here" in written

    @pytest.mark.asyncio
    async def test_obsidian_source_type_writes_locally(self, tmp_path):
        """source_type='obsidian' should use the same local write path."""
        filer = TranscriptFiler()
        original = tmp_path / "note-audio.m4a"
        original.write_bytes(b"")

        db_conn = _make_db_conn()
        result = await filer.file_transcript(
            source_file_id="file-uuid",
            source_type="obsidian",
            original_filename="note-audio.m4a",
            original_path=str(original),
            transcript_text="Obsidian transcript",
            segments=[],
            source_config={},
            db_conn=db_conn,
        )

        assert result.filename == "note-audio-transcript.md"
        assert (tmp_path / "note-audio-transcript.md").exists()

    @pytest.mark.asyncio
    async def test_local_write_raises_transcript_filer_error_on_os_error(self, tmp_path):
        """Filesystem errors should be wrapped in TranscriptFilerError."""
        filer = TranscriptFiler()

        db_conn = _make_db_conn()
        with patch(
            "app.services.transcript_filer.TranscriptFiler._write_file",
            side_effect=OSError("permission denied"),
        ):
            with pytest.raises(TranscriptFilerError):
                await filer.file_transcript(
                    source_file_id="file-uuid",
                    source_type="local",
                    original_filename="v.mp4",
                    original_path="/some/path/v.mp4",
                    transcript_text="text",
                    segments=[],
                    source_config={},
                    db_conn=db_conn,
                )


# ---------------------------------------------------------------------------
# Google Drive write
# ---------------------------------------------------------------------------

class TestTranscriptFilerDrive:
    """Tests for google_drive source_type writeback."""

    def _mock_uploader(self, return_id: str = "drive-file-id-123") -> MagicMock:
        """Return a mock GoogleDriveUploader whose upload_text_file returns drive_id."""
        uploader = MagicMock()
        uploader.upload_text_file = AsyncMock(return_value=return_id)
        return uploader

    @pytest.mark.asyncio
    async def test_drive_upload_called_with_correct_filename(self):
        """The uploader must receive the derived transcript filename."""
        uploader = self._mock_uploader()
        filer = TranscriptFiler(drive_uploader=uploader)
        db_conn = _make_db_conn()

        await filer.file_transcript(
            source_file_id="file-uuid",
            source_type="google_drive",
            original_filename="standup.mp4",
            original_path="drive-file-id-abc",
            transcript_text="transcript",
            segments=[],
            source_config={
                "encrypted_tokens": "encrypted_base64_blob",
                "parent_folder_id": "folder-123",
                "api_key_encryption_secret": "secret",
            },
            db_conn=db_conn,
        )

        uploader.upload_text_file.assert_awaited_once()
        call_kwargs = uploader.upload_text_file.await_args.kwargs
        assert call_kwargs["filename"] == "standup-transcript.md"

    @pytest.mark.asyncio
    async def test_drive_upload_returns_drive_file_id(self):
        """TranscriptFileResult.created_file_id should be the Drive ID."""
        uploader = self._mock_uploader(return_id="new-drive-id-xyz")
        filer = TranscriptFiler(drive_uploader=uploader)
        db_conn = _make_db_conn()

        result = await filer.file_transcript(
            source_file_id="file-uuid",
            source_type="google_drive",
            original_filename="demo.mp4",
            original_path="source-drive-id",
            transcript_text="demo transcript",
            segments=[],
            source_config={
                "encrypted_tokens": "blob",
                "parent_folder_id": "folder-abc",
                "api_key_encryption_secret": "sec",
            },
            db_conn=db_conn,
        )

        assert result.created_file_id == "new-drive-id-xyz"

    @pytest.mark.asyncio
    async def test_drive_fallback_to_db_for_tokens(self):
        """When encrypted_tokens missing from source_config, DB should be queried."""
        uploader = self._mock_uploader()
        filer = TranscriptFiler(drive_uploader=uploader)
        db_conn = _make_db_conn(
            encrypted_tokens="db_encrypted_tokens",
            source_metadata={"parents": ["db-folder-id"]},
        )

        await filer.file_transcript(
            source_file_id="file-uuid",
            source_type="google_drive",
            original_filename="video.mp4",
            original_path="drive-id",
            transcript_text="text",
            segments=[],
            source_config={},  # No tokens — forces DB lookup
            db_conn=db_conn,
        )

        # DB should have been queried
        db_conn.fetchrow.assert_awaited_once()
        # Uploader should have been called with the DB tokens
        call_kwargs = uploader.upload_text_file.await_args.kwargs
        assert call_kwargs["encrypted_tokens"] == "db_encrypted_tokens"

    @pytest.mark.asyncio
    async def test_drive_raises_when_no_tokens_in_db(self):
        """TranscriptFilerError (retryable=False) when DB has no tokens."""
        uploader = self._mock_uploader()
        filer = TranscriptFiler(drive_uploader=uploader)
        # DB returns row with no encrypted_tokens
        db_conn = AsyncMock()
        db_conn.fetchrow = AsyncMock(return_value=None)

        with pytest.raises(TranscriptFilerError) as exc_info:
            await filer.file_transcript(
                source_file_id="file-uuid",
                source_type="google_drive",
                original_filename="video.mp4",
                original_path="drive-id",
                transcript_text="text",
                segments=[],
                source_config={},
                db_conn=db_conn,
            )

        assert exc_info.value.retryable is False


# ---------------------------------------------------------------------------
# Unsupported source type
# ---------------------------------------------------------------------------

class TestTranscriptFilerUnsupportedType:
    """Unsupported source_type must raise TranscriptFilerError with retryable=False."""

    @pytest.mark.asyncio
    async def test_unsupported_source_type_raises_non_retryable(self):
        filer = TranscriptFiler()
        db_conn = _make_db_conn()

        with pytest.raises(TranscriptFilerError) as exc_info:
            await filer.file_transcript(
                source_file_id="file-uuid",
                source_type="s3",  # not supported
                original_filename="video.mp4",
                original_path="/path/video.mp4",
                transcript_text="text",
                segments=[],
                source_config={},
                db_conn=db_conn,
            )

        assert exc_info.value.retryable is False
        assert "s3" in str(exc_info.value)
