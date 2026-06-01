"""Google Drive file uploader for the embed-worker.

Creates new text/markdown files in Google Drive using the same OAuth2 token
decryption pattern as the scan-worker ``GoogleDriveConnector``.

Wire format for ``encrypted_tokens``:
    ``base64(IV[12] || TAG[16] || CIPHERTEXT)``

Key derivation:
    AES-256-GCM key derived from ``API_KEY_ENCRYPTION_SECRET`` via scrypt
    with the fixed salt ``b"kms-salt"`` (must match NestJS ``TokenEncryptionService``).
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os

import structlog
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from app.utils.errors import GoogleDriveUploadError

logger = structlog.get_logger(__name__)


class GoogleDriveUploader:
    """Uploads or creates files in Google Drive using stored OAuth2 credentials.

    Uses the same AES-256-GCM + scrypt token decryption pattern as the
    scan-worker ``GoogleDriveConnector``.  Credentials are decrypted on each
    call so the uploader instance remains stateless and safe for concurrent use.

    Example usage::

        uploader = GoogleDriveUploader()
        drive_id = await uploader.upload_text_file(
            filename="interview-2024-transcript.md",
            content="# Transcript...",
            parent_folder_id="1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms",
            encrypted_tokens=row["encrypted_tokens"],
            api_key_encryption_secret=settings.api_key_encryption_secret,
        )
    """

    async def upload_text_file(
        self,
        filename: str,
        content: str,
        parent_folder_id: str,
        encrypted_tokens: str,
        api_key_encryption_secret: str,
    ) -> str:
        """Create a new text/markdown file in Google Drive.

        Decrypts the stored OAuth2 tokens, builds the Drive API client, and
        performs a multipart media upload.  The upload is offloaded to a thread
        pool so the asyncio event loop is not blocked by the synchronous
        ``googleapiclient`` HTTP call.

        Args:
            filename: Name of the new Drive file (e.g. ``"video-transcript.md"``).
            content: Text content to upload (UTF-8 encoded).
            parent_folder_id: Drive folder ID where the file will be created.
                Pass an empty string to upload to the user's root "My Drive".
            encrypted_tokens: Base64-encoded AES-GCM ciphertext from the DB
                ``kms_sources.encrypted_tokens`` column.
            api_key_encryption_secret: Secret used to derive the decryption key.
                Must match the NestJS ``TokenEncryptionService`` secret.

        Returns:
            The Drive file ID (string) of the newly created file.

        Raises:
            GoogleDriveUploadError: If decryption fails, credentials are invalid,
                or the Drive API returns an error.
        """
        log = logger.bind(filename=filename, parent_folder_id=parent_folder_id)
        log.info("google_drive_upload_start")

        try:
            tokens = await asyncio.to_thread(
                self._decrypt_tokens, encrypted_tokens, api_key_encryption_secret
            )
        except Exception as exc:
            log.error("google_drive_token_decrypt_failed", error=str(exc))
            raise GoogleDriveUploadError(
                f"Token decryption failed: {exc}", retryable=False
            ) from exc

        try:
            file_id = await asyncio.to_thread(
                self._do_upload,
                filename=filename,
                content=content,
                parent_folder_id=parent_folder_id,
                tokens=tokens,
            )
        except GoogleDriveUploadError:
            raise  # already typed; propagate as-is
        except Exception as exc:
            log.error("google_drive_upload_failed", error=str(exc))
            raise GoogleDriveUploadError(str(exc)) from exc

        log.info("google_drive_upload_complete", drive_file_id=file_id)
        return file_id

    # ------------------------------------------------------------------
    # Internal helpers (synchronous — run via asyncio.to_thread)
    # ------------------------------------------------------------------

    def _do_upload(
        self,
        filename: str,
        content: str,
        parent_folder_id: str,
        tokens: dict,
    ) -> str:
        """Perform the synchronous Google Drive multipart upload.

        Builds a ``Credentials`` object from the decrypted token dict, refreshes
        if expired, then calls the Drive v3 ``files.create`` API with a
        ``MediaIoBaseUpload`` body.

        Args:
            filename: Target filename in Drive.
            content: UTF-8 text content to upload.
            parent_folder_id: Drive folder ID for parent (empty string → root).
            tokens: Decrypted token dict with ``access_token``, ``refresh_token``,
                ``client_id``, ``client_secret``.

        Returns:
            The Drive file ID of the newly created file.

        Raises:
            GoogleDriveUploadError: On Drive API HTTP errors or auth failures.
        """
        # Import here so the uploader module can be imported without these libs
        # installed in test environments that don't need Drive functionality.
        from google.auth.transport.requests import Request as GoogleRequest  # type: ignore
        from google.oauth2.credentials import Credentials  # type: ignore
        from googleapiclient.discovery import build  # type: ignore
        from googleapiclient.errors import HttpError  # type: ignore
        from googleapiclient.http import MediaIoBaseUpload  # type: ignore

        # Build Credentials from the decrypted token dict.
        # Falls back to env vars for client_id/client_secret when not in token.
        creds = Credentials(
            token=tokens.get("access_token"),
            refresh_token=tokens.get("refresh_token"),
            token_uri="https://oauth2.googleapis.com/token",
            client_id=(
                tokens.get("client_id")
                or os.getenv("GOOGLE_CLIENT_ID", "")
                or None
            ),
            client_secret=(
                tokens.get("client_secret")
                or os.getenv("GOOGLE_CLIENT_SECRET", "")
                or None
            ),
        )

        # Refresh the access token if it is expired or missing.
        if not creds.valid and creds.refresh_token:
            try:
                creds.refresh(GoogleRequest())
            except Exception as exc:
                raise GoogleDriveUploadError(
                    f"Token refresh failed before upload: {exc}", retryable=False
                ) from exc

        try:
            service = build("drive", "v3", credentials=creds, cache_discovery=False)
        except Exception as exc:
            raise GoogleDriveUploadError(
                f"Failed to build Drive service: {exc}", retryable=True
            ) from exc

        # Construct the file metadata dict.
        # ``parents`` is required for the file to land in a specific folder.
        file_metadata: dict = {"name": filename, "mimeType": "text/markdown"}
        if parent_folder_id:
            file_metadata["parents"] = [parent_folder_id]

        # Encode content as bytes for MediaIoBaseUpload.
        content_bytes = content.encode("utf-8")
        media = MediaIoBaseUpload(
            io.BytesIO(content_bytes),
            mimetype="text/markdown",
            resumable=False,
        )

        try:
            result = (
                service.files()
                .create(body=file_metadata, media_body=media, fields="id")
                .execute()
            )
        except HttpError as exc:
            status = exc.resp.status
            # 401/403 are auth failures — non-retryable (user must reconnect)
            retryable = status not in (401, 403)
            raise GoogleDriveUploadError(
                f"Drive API error {status}: {exc}", retryable=retryable
            ) from exc

        drive_id: str = result.get("id", "")
        if not drive_id:
            raise GoogleDriveUploadError(
                "Drive API returned no file ID after upload", retryable=True
            )

        return drive_id

    @staticmethod
    def _decrypt_tokens(encrypted: str, api_key_encryption_secret: str) -> dict:
        """Decrypt AES-256-GCM token blob produced by NestJS ``TokenEncryptionService``.

        Wire format: ``base64(IV[12] || TAG[16] || CIPHERTEXT)``.
        Key is derived via scrypt from the provided secret.

        This method is intentionally stateless and mirrors the exact algorithm
        used in ``scan-worker/app/connectors/google_drive.py`` so both workers
        can share the same encrypted token column without an intermediate
        decryption service.

        Args:
            encrypted: Base64-encoded ciphertext string from the DB column.
            api_key_encryption_secret: The raw secret string used to derive the key.

        Returns:
            Parsed JSON dict of OAuth2 token fields (``access_token``,
            ``refresh_token``, ``client_id``, ``client_secret``).

        Raises:
            Exception: On any decryption or JSON parsing failure.
        """
        secret = api_key_encryption_secret.encode()

        # Derive a 256-bit AES key from the secret using scrypt.
        # Parameters must match the NestJS TokenEncryptionService exactly.
        kdf = Scrypt(
            salt=b"kms-salt",
            length=32,
            n=2**14,
            r=8,
            p=1,
            backend=default_backend(),
        )
        key = kdf.derive(secret)

        # Unpack the wire format: IV[12] || TAG[16] || CIPHERTEXT[...]
        buf = base64.b64decode(encrypted)
        iv = buf[:12]
        tag = buf[12:28]
        ciphertext = buf[28:]

        aesgcm = AESGCM(key)
        # The GCM tag is appended to the ciphertext for the decrypt call
        plaintext = aesgcm.decrypt(iv, ciphertext + tag, None)
        return json.loads(plaintext.decode())
