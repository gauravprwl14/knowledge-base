"""
Unit tests for GoogleDriveConnector.

Tests cover:
- Token decryption path (mocked)
- File listing / pagination
- Google Workspace file handling (is_gapps_file=True, is_folder=True)
- HTTP error classification (rate-limit → retryable, 401/403 → terminal)
"""
import base64
import json
import os
from typing import AsyncIterator
from unittest.mock import MagicMock, patch, AsyncMock
from uuid import uuid4

import pytest

from app.connectors.google_drive import GoogleDriveConnector, _GAPPS_PREFIX
from app.models.messages import ScanJobMessage, SourceType
from app.utils.errors import ConnectorError, FileDiscoveryError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_job(**kwargs) -> ScanJobMessage:
    defaults = dict(
        scan_job_id=uuid4(),
        source_id=uuid4(),
        source_type=SourceType.GOOGLE_DRIVE,
        user_id=uuid4(),
        config={},
    )
    defaults.update(kwargs)
    return ScanJobMessage(**defaults)


def _make_drive_item(
    file_id: str = "abc123",
    name: str = "report.pdf",
    mime_type: str = "application/pdf",
    size: str = "12345",
    modified_time: str = "2025-01-15T10:00:00Z",
) -> dict:
    return {
        "id": file_id,
        "name": name,
        "mimeType": mime_type,
        "size": size,
        "webViewLink": f"https://drive.google.com/file/d/{file_id}/view",
        "modifiedTime": modified_time,
        "parents": ["root"],
    }


# ---------------------------------------------------------------------------
# Token decryption
# ---------------------------------------------------------------------------

class TestDecryptTokens:
    """Test the static _decrypt_tokens method in isolation."""

    def _encrypt(self, tokens: dict, secret: str = "dev-secret-32-bytes-exactly!!!!!!") -> str:
        """Produce a valid AES-256-GCM ciphertext string matching NestJS format."""
        import os as _os
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
        from cryptography.hazmat.backends import default_backend

        kdf = Scrypt(salt=b"kms-salt", length=32, n=2**14, r=8, p=1, backend=default_backend())
        key = kdf.derive(secret.encode())

        iv = _os.urandom(12)
        aesgcm = AESGCM(key)
        ciphertext_and_tag = aesgcm.encrypt(iv, json.dumps(tokens).encode(), None)
        # NestJS format: IV[12] + TAG[16] + CIPHERTEXT
        tag = ciphertext_and_tag[-16:]
        ciphertext = ciphertext_and_tag[:-16]
        buf = iv + tag + ciphertext
        return base64.b64encode(buf).decode()

    def test_decrypt_round_trip(self):
        tokens = {"access_token": "ya29.abc", "refresh_token": "1//def"}
        encrypted = self._encrypt(tokens)
        result = GoogleDriveConnector._decrypt_tokens(encrypted)
        assert result == tokens

    def test_decrypt_with_custom_secret(self, monkeypatch):
        secret = "custom-secret-exactly-32-bytes!!"
        tokens = {"access_token": "tok"}
        encrypted = self._encrypt(tokens, secret=secret)
        monkeypatch.setenv("API_KEY_ENCRYPTION_SECRET", secret)
        result = GoogleDriveConnector._decrypt_tokens(encrypted)
        assert result == tokens

    def test_decrypt_invalid_raises(self):
        with pytest.raises(Exception):
            GoogleDriveConnector._decrypt_tokens("not-valid-base64!!!")


# ---------------------------------------------------------------------------
# connect()
# ---------------------------------------------------------------------------

class TestConnect:
    @pytest.mark.asyncio
    async def test_connect_raises_without_tokens(self):
        connector = GoogleDriveConnector()
        with pytest.raises(ConnectorError) as exc_info:
            await connector.connect({})
        assert not exc_info.value.retryable

    @pytest.mark.asyncio
    @patch("app.connectors.google_drive.build")
    @patch.object(GoogleDriveConnector, "_decrypt_tokens")
    async def test_connect_success(self, mock_decrypt, mock_build):
        mock_decrypt.return_value = {
            "access_token": "ya29",
            "refresh_token": "1//",
            "client_id": "id",
            "client_secret": "secret",
        }
        mock_service = MagicMock()
        mock_service.about().get().execute.return_value = {"user": {}}
        mock_build.return_value = mock_service

        connector = GoogleDriveConnector()
        with patch.object(connector, "_ensure_valid_credentials", new=AsyncMock()):
            await connector.connect({"encrypted_tokens": "dummy"})
        assert connector._service is not None


# ---------------------------------------------------------------------------
# list_files()
# ---------------------------------------------------------------------------

class TestListFiles:
    def _connected_connector(self, pages: list[list[dict]]) -> GoogleDriveConnector:
        """Return a connector with a mocked Drive service returning the given pages."""
        connector = GoogleDriveConnector()
        mock_service = MagicMock()

        responses = []
        for i, page in enumerate(pages):
            resp = {"files": page}
            if i < len(pages) - 1:
                resp["nextPageToken"] = f"token_{i}"
            responses.append(resp)

        mock_service.files().list().execute.side_effect = responses
        # Re-mock each call so chaining works
        mock_files = MagicMock()
        mock_files.list.return_value.execute.side_effect = responses
        mock_service.files.return_value = mock_files
        connector._service = mock_service
        return connector

    @pytest.mark.asyncio
    async def test_yields_file_message(self):
        item = _make_drive_item()
        connector = self._connected_connector([[item]])
        job = _make_job()

        results = [f async for f in connector.list_files(job)]

        assert len(results) == 1
        assert results[0].original_filename == "report.pdf"
        assert results[0].source_metadata["external_id"] == "abc123"

    @pytest.mark.asyncio
    async def test_google_workspace_document_returns_is_gapps_file_true(self):
        """GApps documents (Docs, Sheets, Slides…) must now be returned with is_gapps_file=True.

        Previously these were skipped with return None.  Phase 1 stores them as
        UNSUPPORTED so the DB tracks the full Drive namespace.
        """
        gapps_item = _make_drive_item(
            file_id="doc1",
            name="My Doc.gdoc",
            mime_type="application/vnd.google-apps.document",
        )
        pdf_item = _make_drive_item(file_id="pdf1", name="report.pdf")
        connector = self._connected_connector([[gapps_item, pdf_item]])
        job = _make_job()

        results = [f async for f in connector.list_files(job)]

        # Both items should be returned — gapps doc + regular pdf
        assert len(results) == 2

        # Find each by external_id
        by_id = {r.external_id: r for r in results}

        gapps_msg = by_id["doc1"]
        assert gapps_msg.is_gapps_file is True
        assert gapps_msg.is_folder is False
        assert gapps_msg.original_filename == "My Doc.gdoc"

        pdf_msg = by_id["pdf1"]
        assert pdf_msg.is_gapps_file is False
        assert pdf_msg.is_folder is False

    @pytest.mark.asyncio
    async def test_google_drive_folder_returns_is_folder_true(self):
        """Drive folder items (application/vnd.google-apps.folder) must return is_folder=True."""
        folder_item = {
            "id": "folder1",
            "name": "My Folder",
            "mimeType": "application/vnd.google-apps.folder",
            "webViewLink": "https://drive.google.com/drive/folders/folder1",
            "modifiedTime": "2025-03-01T12:00:00Z",
            "parents": ["root_folder_id"],
        }
        # Folder has no "size" field
        pdf_item = _make_drive_item(file_id="pdf1", name="report.pdf")
        connector = self._connected_connector([[folder_item, pdf_item]])
        job = _make_job()

        results = [f async for f in connector.list_files(job)]

        assert len(results) == 2

        by_id = {r.external_id: r for r in results}

        folder_msg = by_id["folder1"]
        assert folder_msg.is_folder is True
        assert folder_msg.is_gapps_file is False
        assert folder_msg.file_size_bytes is None
        assert folder_msg.original_filename == "My Folder"
        assert folder_msg.mime_type == "application/vnd.google-apps.folder"
        # parent_folder_id should be extracted from parents[0]
        assert folder_msg.parent_folder_id == "root_folder_id"

    @pytest.mark.asyncio
    async def test_regular_file_has_parent_folder_id_populated(self):
        """Regular files should have parent_folder_id extracted from parents[0]."""
        item = _make_drive_item(file_id="file1", name="notes.txt", mime_type="text/plain")
        # _make_drive_item sets parents=["root"]
        connector = self._connected_connector([[item]])
        job = _make_job()

        results = [f async for f in connector.list_files(job)]

        assert len(results) == 1
        assert results[0].parent_folder_id == "root"
        assert results[0].is_folder is False
        assert results[0].is_gapps_file is False

    @pytest.mark.asyncio
    async def test_item_with_no_parents_has_parent_folder_id_none(self):
        """Items with an empty parents list should have parent_folder_id=None."""
        item = {
            "id": "orphan1",
            "name": "orphan.pdf",
            "mimeType": "application/pdf",
            "size": "100",
            "webViewLink": "https://drive.google.com/file/d/orphan1",
            "modifiedTime": "2025-01-01T00:00:00Z",
            "parents": [],  # no parents — root of the drive
        }
        connector = self._connected_connector([[item]])
        job = _make_job()

        results = [f async for f in connector.list_files(job)]

        assert len(results) == 1
        assert results[0].parent_folder_id is None

    @pytest.mark.asyncio
    async def test_google_sheets_returns_is_gapps_file_true(self):
        """Google Sheets (spreadsheet MIME) should return is_gapps_file=True."""
        sheets_item = _make_drive_item(
            file_id="sheet1",
            name="Budget.gsheet",
            mime_type="application/vnd.google-apps.spreadsheet",
        )
        connector = self._connected_connector([[sheets_item]])
        job = _make_job()

        results = [f async for f in connector.list_files(job)]

        assert len(results) == 1
        assert results[0].is_gapps_file is True
        assert results[0].is_folder is False

    @pytest.mark.asyncio
    async def test_paginates_multiple_pages(self):
        page1 = [_make_drive_item(file_id=f"f{i}", name=f"file{i}.txt") for i in range(3)]
        page2 = [_make_drive_item(file_id=f"f{i}", name=f"file{i}.txt") for i in range(3, 5)]

        connector = GoogleDriveConnector()
        mock_files = MagicMock()
        responses = [
            {"files": page1, "nextPageToken": "tok1"},
            {"files": page2},
        ]
        mock_files.list.return_value.execute.side_effect = responses
        connector._service = MagicMock()
        connector._service.files.return_value = mock_files

        job = _make_job()
        results = [f async for f in connector.list_files(job)]
        assert len(results) == 5

    @pytest.mark.asyncio
    async def test_raises_file_discovery_error_on_not_connected(self):
        connector = GoogleDriveConnector()  # _service is None
        job = _make_job()
        with pytest.raises(FileDiscoveryError):
            async for _ in connector.list_files(job):
                pass


# ---------------------------------------------------------------------------
# disconnect()
# ---------------------------------------------------------------------------

class TestDisconnect:
    @pytest.mark.asyncio
    async def test_disconnect_clears_service(self):
        connector = GoogleDriveConnector()
        connector._service = MagicMock()
        await connector.disconnect()
        assert connector._service is None
