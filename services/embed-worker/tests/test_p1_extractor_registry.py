"""
Phase 0 — RED tests documenting P1-2: CodeExtractor is implemented but not
registered in the extractor registry.

STATUS: ❌ EXPECTED TO FAIL until Phase 2 Task 2.2 is complete.

Root cause: `services/embed-worker/app/extractors/registry.py` `_register_all()`
lists 8 extractors but omits `CodeExtractor`. As a result, any file with a code
MIME type (text/x-python, application/typescript, text/javascript, etc.) passes
through `get_extractor(mime)` → returns None → logged as debug "No extractor
available" → file silently dropped. The code is never indexed.

Fix (Phase 2 Task 2.2):
  - Add `CodeExtractor` to `_register_all()` in registry.py
  - Regression test: this file must go GREEN after the fix

These tests serve as acceptance criteria for Phase 2 Task 2.2.
"""

import pytest

from app.extractors.registry import get_extractor, _EXTRACTORS
from app.extractors.code_extractor import CodeExtractor


# ---------------------------------------------------------------------------
# P1-2 Regression tests — FAIL until Phase 2 Task 2.2
# ---------------------------------------------------------------------------


class TestP1CodeExtractorNotRegistered:
    """Documents that code MIME types return None from get_extractor (P1-2)."""

    CODE_MIME_TYPES = [
        "text/x-python",
        "application/typescript",
        "text/javascript",
        "text/x-go",
        "text/x-java-source",
        "text/x-rust",
        "text/x-sql",
        "text/x-c",
        "text/x-c++",
        "text/x-shellscript",
        "application/x-ruby",
        "text/x-kotlin",
        "text/x-swift",
    ]

    @pytest.mark.parametrize("mime", CODE_MIME_TYPES)
    def test_code_mime_type_returns_code_extractor(self, mime: str):
        """FAIL EXPECTED: get_extractor must return CodeExtractor for code MIME types.

        Currently returns None because CodeExtractor is not in _register_all().
        After the fix, this must return a CodeExtractor instance.
        """
        extractor = get_extractor(mime)

        # ❌ FAILS — returns None until CodeExtractor is registered
        assert extractor is not None, (
            f"P1-2: get_extractor('{mime}') returned None. "
            "CodeExtractor must be added to _register_all() in registry.py."
        )
        assert isinstance(extractor, CodeExtractor), (
            f"P1-2: get_extractor('{mime}') returned {type(extractor).__name__}, "
            "expected CodeExtractor."
        )

    def test_registry_includes_code_extractor_class(self):
        """FAIL EXPECTED: registry dict must contain CodeExtractor instances."""
        registered_types = set(type(v).__name__ for v in _EXTRACTORS.values())

        # ❌ FAILS — CodeExtractor not in registry
        assert "CodeExtractor" in registered_types, (
            f"P1-2: CodeExtractor not found in extractor registry. "
            f"Registered extractor types: {sorted(registered_types)}. "
            "Add CodeExtractor to _register_all() in registry.py."
        )

    def test_at_least_one_code_mime_registered(self):
        """FAIL EXPECTED: at least text/x-python should be registered."""
        # ❌ FAILS
        extractor = get_extractor("text/x-python")
        assert extractor is not None, (
            "P1-2: text/x-python has no registered extractor. "
            "Code files are being silently dropped from the embedding pipeline."
        )


# ---------------------------------------------------------------------------
# CodeExtractor unit tests — PASS now (class works, just not registered)
# ---------------------------------------------------------------------------


class TestCodeExtractorWorks:
    """Verifies CodeExtractor itself is functional. These PASS now.

    These tests exist to confirm the extractor is ready to be registered —
    the class is correct, the gap is only in the registry.
    """

    async def test_code_extractor_extracts_python(self, tmp_path):
        """CodeExtractor produces non-empty text from a Python file."""
        py_file = tmp_path / "example.py"
        py_file.write_text(
            "def calculate_sum(a: int, b: int) -> int:\n"
            "    '''Return the sum of two integers.'''\n"
            "    return a + b\n"
        )
        extractor = CodeExtractor()
        text = await extractor.extract(py_file)

        assert len(text) > 0
        assert "calculate_sum" in text

    async def test_code_extractor_handles_empty_file(self, tmp_path):
        """CodeExtractor returns empty string for empty file without crashing."""
        empty = tmp_path / "empty.py"
        empty.write_text("")

        extractor = CodeExtractor()
        text = await extractor.extract(empty)

        # Should not crash; empty is fine
        assert isinstance(text, str)

    def test_code_extractor_mime_types_not_empty(self):
        """CodeExtractor.supported_mime_types contains at least Python and TypeScript."""
        extractor = CodeExtractor()
        mime_types = set(extractor.supported_mime_types)

        assert "text/x-python" in mime_types, "Python MIME type should be supported"
        assert "application/typescript" in mime_types, "TypeScript MIME type should be supported"
        assert len(mime_types) >= 5, (
            f"Expected at least 5 code MIME types, got {len(mime_types)}: {sorted(mime_types)}"
        )


# ---------------------------------------------------------------------------
# Current registry state — PASSES now, documents the gap
# ---------------------------------------------------------------------------


class TestRegistryCurrentState:
    """Documents which extractors ARE registered. Passes now."""

    def test_pdf_extractor_is_registered(self):
        """Baseline: PDF extractor is registered (sanity check)."""
        assert get_extractor("application/pdf") is not None

    def test_docx_extractor_is_registered(self):
        """Baseline: DOCX extractor is registered."""
        assert get_extractor(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ) is not None

    def test_python_file_returns_none_currently(self):
        """Documents current broken state: Python files have no extractor."""
        # ✅ PASSES now — documents the gap
        result = get_extractor("text/x-python")
        assert result is None, (
            "CodeExtractor was registered! Remove this test and ensure "
            "test_code_mime_type_returns_code_extractor passes instead."
        )
