"""Source code extractor for the embed-worker.

Extracts semantically meaningful text from source code files by combining:
1. File path context (as a header line)
2. First 30 lines of the file (often contains module-level docstrings / comments)
3. For Python: class/function names and their docstrings (via the ``ast`` module)
4. For other languages: function/class signatures and comment blocks (via regex)

This strategy produces embeddings that are searchable by both symbol names
(``class AuthGuard``) and natural-language intent (docstrings and comments),
which significantly improves semantic search recall over raw code.

Supported extensions
---------------------
.py .ts .js .tsx .jsx .mjs .go .java .rs .rb .php .sh .sql
.graphql .yaml .yml .toml .dockerfile .makefile
"""
from __future__ import annotations

import ast
import re
import asyncio
from pathlib import Path
from typing import Optional

import structlog

from app.extractors.base import BaseExtractor

logger = structlog.get_logger(__name__)

# Lines to include verbatim from the top of every file.
# Set high enough to capture most module docstrings and import blocks.
_HEADER_LINES = 30

# Maximum total characters to return.  Very large files are truncated to prevent
# oversized chunks that exceed the BGE-M3 token limit or chunk_text budget.
_MAX_CHARS = 50_000

# Regex patterns for non-Python languages.
# Each pattern targets the most semantically rich parts of the source.
_FUNCTION_PATTERNS: dict[str, list[str]] = {
    # TypeScript / JavaScript
    "ts": [
        r"(?:export\s+)?(?:async\s+)?function\s+\w+\s*\(",
        r"(?:export\s+)?(?:abstract\s+)?class\s+\w+",
        r"(?:export\s+)?(?:const|let|var)\s+\w+\s*=\s*(?:async\s+)?\(",
        r"(?:export\s+)?interface\s+\w+",
        r"(?:export\s+)?type\s+\w+\s*=",
    ],
    "go": [
        r"func\s+(?:\(\w+\s+\*?\w+\)\s+)?\w+\s*\(",
        r"type\s+\w+\s+(?:struct|interface)\s*\{",
    ],
    "java": [
        r"(?:public|private|protected|static|\s)+\s+\w+\s+\w+\s*\(",
        r"(?:public|private|protected)?\s*(?:abstract\s+)?class\s+\w+",
        r"(?:public|private|protected)?\s*interface\s+\w+",
    ],
    "rs": [
        r"pub\s+(?:async\s+)?fn\s+\w+",
        r"pub\s+struct\s+\w+",
        r"pub\s+trait\s+\w+",
        r"impl\s+(?:\w+\s+for\s+)?\w+",
    ],
    "rb": [
        r"def\s+\w+",
        r"class\s+\w+",
        r"module\s+\w+",
    ],
    "php": [
        r"(?:public|private|protected|static|\s)*function\s+\w+",
        r"class\s+\w+",
        r"interface\s+\w+",
    ],
    "sh": [
        r"(?:function\s+)?\w+\s*\(\s*\)\s*\{",
    ],
    "sql": [
        r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|FUNCTION|PROCEDURE|INDEX)\s+\w+",
        r"ALTER\s+TABLE\s+\w+",
        r"INSERT\s+INTO\s+\w+",
        r"SELECT\b",
    ],
}

# Map file extensions to their pattern key (above).
# Extensions not in this map use the generic comment-only extraction.
_EXT_TO_PATTERN_KEY: dict[str, str] = {
    ".ts": "ts",
    ".tsx": "ts",
    ".js": "ts",
    ".jsx": "ts",
    ".mjs": "ts",
    ".go": "go",
    ".java": "java",
    ".rs": "rs",
    ".rb": "rb",
    ".php": "php",
    ".sh": "sh",
    ".sql": "sql",
}


class CodeExtractor(BaseExtractor):
    """Extracts meaningful text from source code files.

    Strategy (applied in order, results concatenated):
    1. **File header**: ``File: {relative path or basename}`` — gives the
       embedding model file-level context for relevance ranking.
    2. **First 30 lines verbatim**: captures module docstrings, package
       declarations, import blocks, and top-level comments.
    3. **Symbol extraction**:
       - Python: uses the ``ast`` module to extract class/function names
         and their Google-style docstrings with high accuracy.
       - Other languages: uses regex to find function/class signatures and
         single-line comment blocks (``//``, ``#``).
    4. Multi-line comment blocks (``/* ... */``) are extracted for C-family
       and SQL files.

    The total output is capped at ``_MAX_CHARS`` characters to prevent
    oversized Qdrant payloads and BGE-M3 token limit violations.
    """

    SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({
        ".py", ".ts", ".js", ".tsx", ".jsx", ".mjs",
        ".go", ".java", ".rs", ".rb", ".php", ".sh",
        ".sql", ".graphql", ".yaml", ".yml", ".toml",
        ".dockerfile", ".makefile",
    })

    @property
    def supported_mime_types(self) -> list[str]:
        """Return the list of MIME types handled by this extractor.

        Returns:
            List of MIME type strings for code file variants.
        """
        return [
            "text/x-python",
            "application/typescript",
            "text/javascript",
            "application/javascript",
            "text/x-go",
            "text/x-java-source",
            "text/x-java",
            "text/x-rust",
            "text/x-shellscript",
            "application/sql",
            "text/x-sql",
            "text/x-yaml",
            "application/x-yaml",
            "application/graphql",
            "text/x-toml",
        ]

    async def extract(self, file_path: Path) -> str:
        """Extract meaningful text from a source code file.

        Dispatches to the appropriate extraction strategy based on file
        extension and offloads CPU-bound parsing to a thread pool.

        Args:
            file_path: Path to the source code file on disk.

        Returns:
            Extracted text string combining file context, header lines,
            and symbol/comment blocks.  Truncated to ``_MAX_CHARS``.
        """
        return await asyncio.to_thread(self._extract_sync, file_path)

    def _extract_sync(self, file_path: Path) -> str:
        """Synchronous extraction logic (called via asyncio.to_thread).

        Args:
            file_path: Path to the source code file.

        Returns:
            Extracted and concatenated text sections.
        """
        ext = file_path.suffix.lower()

        # --- Read raw source ---
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            logger.warning(
                "code_extractor_read_failed",
                file_path=str(file_path),
                error=str(exc),
            )
            return ""

        if not source.strip():
            return ""

        sections: list[str] = []

        # 1. File path context — gives the model file-level semantics
        sections.append(f"File: {file_path.name}")

        # 2. First N lines verbatim
        lines = source.splitlines()
        header_lines = "\n".join(lines[:_HEADER_LINES])
        if header_lines.strip():
            sections.append(header_lines)

        # 3. Symbol extraction — strategy depends on language
        if ext == ".py":
            symbols = self._extract_python_symbols(source, file_path)
        else:
            symbols = self._extract_generic_symbols(source, ext)

        if symbols:
            sections.append(symbols)

        combined = "\n\n".join(sections)

        # 4. Hard cap to prevent oversized payloads
        if len(combined) > _MAX_CHARS:
            combined = combined[:_MAX_CHARS] + "\n\n[... truncated ...]"

        return combined

    # ------------------------------------------------------------------
    # Python extraction (AST-based)
    # ------------------------------------------------------------------

    def _extract_python_symbols(self, source: str, file_path: Path) -> str:
        """Extract class/function definitions and docstrings from Python source.

        Uses the ``ast`` module for accurate extraction that is not fooled by
        strings that look like definitions.

        Args:
            source: Raw Python source code text.
            file_path: Path used in error log messages.

        Returns:
            Newline-joined string of ``class Foo:`` / ``def bar():`` lines
            followed by their docstrings.  Empty string on parse failure.
        """
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            logger.debug(
                "code_extractor_python_ast_parse_failed",
                file_path=str(file_path),
                error=str(exc),
            )
            # Graceful fallback: return empty — header lines already captured
            return ""

        parts: list[str] = []

        for node in ast.walk(tree):
            # Extract class definitions
            if isinstance(node, ast.ClassDef):
                parts.append(f"class {node.name}:")
                docstring = ast.get_docstring(node)
                if docstring:
                    # Indent the docstring to show it belongs to the class
                    indented = "\n".join(
                        f"    {line}" for line in docstring.splitlines()
                    )
                    parts.append(f'    """{indented}"""')

            # Extract function/method definitions
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Build a simplified signature (name only — args can be very long)
                parts.append(f"def {node.name}(...):")
                docstring = ast.get_docstring(node)
                if docstring:
                    indented = "\n".join(
                        f"    {line}" for line in docstring.splitlines()
                    )
                    parts.append(f'    """{indented}"""')

        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Generic extraction (regex-based)
    # ------------------------------------------------------------------

    def _extract_generic_symbols(self, source: str, ext: str) -> str:
        """Extract function/class signatures and comments from non-Python files.

        Two strategies are applied:
        1. Language-specific regex patterns for function/class signatures.
        2. Generic single-line comment extraction (``//`` and ``#``).
        3. Multi-line block comment extraction (``/* ... */``).

        Args:
            source: Raw source code text.
            ext: File extension (e.g. ``".ts"``, ``".go"``).

        Returns:
            Concatenated matching lines/blocks as a single string.
        """
        found_parts: list[str] = []
        pattern_key = _EXT_TO_PATTERN_KEY.get(ext)

        if pattern_key:
            # Apply language-specific signature patterns
            patterns = _FUNCTION_PATTERNS.get(pattern_key, [])
            for pattern in patterns:
                for match in re.finditer(pattern, source, re.MULTILINE | re.IGNORECASE):
                    # Extract the entire line containing the match for context
                    line_start = source.rfind("\n", 0, match.start()) + 1
                    line_end = source.find("\n", match.end())
                    if line_end == -1:
                        line_end = len(source)
                    line = source[line_start:line_end].strip()
                    if line:
                        found_parts.append(line)

        # Extract single-line comments (// and #) — language agnostic
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith("//") or (
                stripped.startswith("#") and not stripped.startswith("#!")
            ):
                # Skip shebangs and very short comments (e.g. `# `)
                comment_body = stripped.lstrip("/#").strip()
                if len(comment_body) > 3:
                    found_parts.append(stripped)

        # Extract block comments /* ... */ (C-family, SQL, GraphQL)
        block_comments = re.findall(r"/\*.*?\*/", source, re.DOTALL)
        for block in block_comments:
            # Strip delimiters and excessive whitespace
            inner = re.sub(r"^\s*/\*\s*|\s*\*/\s*$", "", block).strip()
            if inner:
                found_parts.append(inner)

        # Deduplicate while preserving order
        seen: set[str] = set()
        deduped: list[str] = []
        for part in found_parts:
            if part not in seen:
                seen.add(part)
                deduped.append(part)

        return "\n".join(deduped)
