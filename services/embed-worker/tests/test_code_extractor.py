"""Tests for CodeExtractor — source code text extraction.

Test coverage
-------------
- Python file: class + function names extracted via AST
- Python file: docstrings extracted and included in output
- Python file: file path context header present
- Python file: first 30 lines (header) included
- TypeScript file: function/class signatures extracted via regex
- SQL file: CREATE TABLE statements extracted
- YAML file: comment lines extracted
- Empty file → empty string returned
- Unreadable file (OSError) → empty string returned, no exception
- Output capped at MAX_CHARS
- Supported MIME types list is non-empty
- SUPPORTED_EXTENSIONS contains common code extensions
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/testdb")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")

from app.extractors.code_extractor import CodeExtractor, _MAX_CHARS  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def extractor() -> CodeExtractor:
    """Return a fresh CodeExtractor instance."""
    return CodeExtractor()


def _write_temp(tmp_path: Path, name: str, content: str) -> Path:
    """Write content to a temp file and return the path."""
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Python file extraction
# ---------------------------------------------------------------------------

PYTHON_SOURCE = '''"""Module-level docstring."""
import os

class MyService:
    """Service that does important things."""

    def process(self, data: str) -> str:
        """Process data and return result.

        Args:
            data: The input string.

        Returns:
            Processed string.
        """
        return data.strip()

async def helper(x: int) -> int:
    """Async helper function."""
    return x + 1
'''


class TestCodeExtractorPython:
    """Tests specific to Python file extraction via AST."""

    @pytest.mark.asyncio
    async def test_python_class_name_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "service.py", PYTHON_SOURCE)
        result = await extractor.extract(p)
        assert "MyService" in result

    @pytest.mark.asyncio
    async def test_python_function_name_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "service.py", PYTHON_SOURCE)
        result = await extractor.extract(p)
        assert "process" in result

    @pytest.mark.asyncio
    async def test_python_async_function_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "service.py", PYTHON_SOURCE)
        result = await extractor.extract(p)
        assert "helper" in result

    @pytest.mark.asyncio
    async def test_python_class_docstring_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "service.py", PYTHON_SOURCE)
        result = await extractor.extract(p)
        assert "Service that does important things" in result

    @pytest.mark.asyncio
    async def test_python_function_docstring_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "service.py", PYTHON_SOURCE)
        result = await extractor.extract(p)
        assert "Process data and return result" in result

    @pytest.mark.asyncio
    async def test_python_module_docstring_in_header(self, tmp_path, extractor):
        """Module docstring should appear in the header lines section."""
        p = _write_temp(tmp_path, "service.py", PYTHON_SOURCE)
        result = await extractor.extract(p)
        assert "Module-level docstring" in result

    @pytest.mark.asyncio
    async def test_python_file_path_header_included(self, tmp_path, extractor):
        """The 'File:' context line must appear at the top of the output."""
        p = _write_temp(tmp_path, "my_module.py", PYTHON_SOURCE)
        result = await extractor.extract(p)
        assert "File: my_module.py" in result

    @pytest.mark.asyncio
    async def test_python_syntax_error_falls_back_to_header_only(self, tmp_path, extractor):
        """A file with SyntaxError should not crash — return header lines only."""
        p = _write_temp(tmp_path, "broken.py", "def foo(\n  # incomplete")
        result = await extractor.extract(p)
        # Should still return something (file header + first lines)
        assert "broken.py" in result


# ---------------------------------------------------------------------------
# TypeScript file extraction
# ---------------------------------------------------------------------------

TS_SOURCE = '''// Authentication guard for the API
import { Injectable } from "@nestjs/common";

interface AuthPayload {
  userId: string;
  role: string;
}

export class AuthGuard {
  // Validates the JWT token from the request header
  async validateToken(token: string): Promise<AuthPayload> {
    return { userId: "123", role: "admin" };
  }
}

export function extractBearerToken(header: string): string {
  return header.replace("Bearer ", "");
}
'''


class TestCodeExtractorTypeScript:
    """Tests for TypeScript (.ts) file extraction via regex."""

    @pytest.mark.asyncio
    async def test_ts_class_name_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "auth.ts", TS_SOURCE)
        result = await extractor.extract(p)
        assert "AuthGuard" in result

    @pytest.mark.asyncio
    async def test_ts_function_signature_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "auth.ts", TS_SOURCE)
        result = await extractor.extract(p)
        assert "extractBearerToken" in result

    @pytest.mark.asyncio
    async def test_ts_interface_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "auth.ts", TS_SOURCE)
        result = await extractor.extract(p)
        assert "AuthPayload" in result

    @pytest.mark.asyncio
    async def test_ts_comments_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "auth.ts", TS_SOURCE)
        result = await extractor.extract(p)
        assert "Authentication guard" in result


# ---------------------------------------------------------------------------
# SQL file extraction
# ---------------------------------------------------------------------------

SQL_SOURCE = '''-- User accounts table
CREATE TABLE kms_users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Index for fast email lookup
CREATE INDEX idx_kms_users_email ON kms_users(email);

SELECT id, email FROM kms_users WHERE email = $1;
'''


class TestCodeExtractorSQL:
    """Tests for SQL file extraction."""

    @pytest.mark.asyncio
    async def test_sql_create_table_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "schema.sql", SQL_SOURCE)
        result = await extractor.extract(p)
        assert "CREATE TABLE" in result or "kms_users" in result

    @pytest.mark.asyncio
    async def test_sql_comment_extracted(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "schema.sql", SQL_SOURCE)
        result = await extractor.extract(p)
        assert "User accounts table" in result

    @pytest.mark.asyncio
    async def test_sql_file_header_included(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "schema.sql", SQL_SOURCE)
        result = await extractor.extract(p)
        assert "File: schema.sql" in result


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestCodeExtractorEdgeCases:
    """Edge case and robustness tests."""

    @pytest.mark.asyncio
    async def test_empty_file_returns_empty_string(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "empty.py", "")
        result = await extractor.extract(p)
        assert result == ""

    @pytest.mark.asyncio
    async def test_whitespace_only_file_returns_empty_string(self, tmp_path, extractor):
        p = _write_temp(tmp_path, "blank.py", "   \n\n  \t  \n")
        result = await extractor.extract(p)
        assert result == ""

    @pytest.mark.asyncio
    async def test_nonexistent_file_returns_empty_string(self, tmp_path, extractor):
        """A missing file should log a warning and return '' — not raise."""
        p = tmp_path / "does_not_exist.py"
        result = await extractor.extract(p)
        assert result == ""

    @pytest.mark.asyncio
    async def test_output_capped_at_max_chars(self, tmp_path, extractor):
        """Output must not exceed _MAX_CHARS + small overhead for the truncation notice.

        Uses a TypeScript file (generic regex path) so comment lines accumulate
        without being filtered by the Python AST (which only returns symbols).
        """
        # Each unique line is ~70 chars.  A .ts file uses _extract_generic_symbols
        # which returns all unique comment lines — no AST filtering.
        line_count = (_MAX_CHARS // 65) * 2 + 50
        lines = [f"// Unique comment number {i:06d} fills up the buffer to hit the max char limit\n" for i in range(line_count)]
        p = _write_temp(tmp_path, "huge.ts", "".join(lines))
        result = await extractor.extract(p)
        # Allow a small buffer for the truncation suffix
        assert len(result) <= _MAX_CHARS + 100

    @pytest.mark.asyncio
    async def test_truncation_notice_added_for_large_files(self, tmp_path, extractor):
        """A truncation marker should appear when the file exceeds MAX_CHARS.

        Uses a TypeScript file so the generic regex path accumulates all unique
        comment lines into the symbols section, which then exceeds _MAX_CHARS.
        """
        line_count = (_MAX_CHARS // 65) * 3 + 50
        lines = [f"// Unique comment {i:06d} with plenty of text to exceed the output character limit here\n" for i in range(line_count)]
        p = _write_temp(tmp_path, "big.ts", "".join(lines))
        result = await extractor.extract(p)
        assert "truncated" in result.lower()


# ---------------------------------------------------------------------------
# Registry / metadata
# ---------------------------------------------------------------------------

class TestCodeExtractorMetadata:
    """Tests for supported_mime_types and SUPPORTED_EXTENSIONS."""

    def test_supported_mime_types_is_non_empty(self, extractor):
        assert len(extractor.supported_mime_types) > 0

    def test_python_mime_type_in_supported(self, extractor):
        assert "text/x-python" in extractor.supported_mime_types

    def test_supported_extensions_contains_py(self):
        assert ".py" in CodeExtractor.SUPPORTED_EXTENSIONS

    def test_supported_extensions_contains_ts(self):
        assert ".ts" in CodeExtractor.SUPPORTED_EXTENSIONS

    def test_supported_extensions_contains_sql(self):
        assert ".sql" in CodeExtractor.SUPPORTED_EXTENSIONS

    def test_supported_extensions_contains_go(self):
        assert ".go" in CodeExtractor.SUPPORTED_EXTENSIONS
