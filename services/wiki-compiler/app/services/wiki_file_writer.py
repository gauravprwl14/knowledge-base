"""
WikiFileWriter — writes wiki articles as Markdown files with YAML frontmatter.

Output structure:
    {wiki_output_path}/{topic}/{slug}.md

Design decisions:
  - Directories are created on first write (os.makedirs with exist_ok=True).
  - Files are never overwritten unless force_recompile=True. This prevents
    accidental destruction of manually improved articles.
  - SHA-256 checksum is computed after writing and returned in WikiFileResult.
    It is published in the WikiArticleEmbedMessage so embed-worker can do
    deduplication on re-compilation runs.
  - YAML frontmatter is built with stdlib yaml.dump — no extra dependencies.
  - All filesystem operations are CPU/IO-bound and are called via
    asyncio.to_thread() from async callers to avoid blocking the event loop.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import structlog
import yaml

from app.errors import WikiFileWriteError

logger = structlog.get_logger(__name__)


@dataclass
class WikiFileResult:
    """
    Result returned after successfully writing a wiki article file.

    Attributes:
        file_path: Absolute path of the written .md file.
        slug: Slug used as the filename (without .md extension).
        checksum_sha256: SHA-256 hex digest of the file's byte content.
        file_size_bytes: Byte size of the written file.
        already_existed: True when the file already existed and was NOT
                         overwritten (force_recompile=False).
    """

    file_path: str
    slug: str
    checksum_sha256: str
    file_size_bytes: int
    already_existed: bool


class WikiFileWriter:
    """
    Writes wiki articles as .md files with YAML frontmatter.

    All write operations are synchronous internally but exposed as async via
    asyncio.to_thread() to avoid blocking the AMQP event loop.

    Args:
        wiki_output_path: Base directory for wiki output (e.g. 'wiki/').
        force_recompile: When True, overwrite existing article files.
    """

    def __init__(self, wiki_output_path: str, force_recompile: bool = False) -> None:
        self._output_path = Path(wiki_output_path)
        self._force = force_recompile

    async def write_article(
        self,
        topic: str,
        slug: str,
        wiki_type: str,
        body: str,
        summary: str,
        backlinks: list[str],
        tags: list[str],
        source_file_ids: list[str],
    ) -> WikiFileResult:
        """
        Write a wiki article .md file to disk.

        Delegates to the synchronous _write_article_sync via asyncio.to_thread()
        so the AMQP event loop is never blocked by filesystem I/O.

        Args:
            topic: Topic name (used as the subdirectory under wiki_output_path).
            slug: URL-safe slug used as the filename (e.g. 'rag-pipeline').
            wiki_type: Article type: 'concept' | 'summary' | 'topic_overview'.
            body: Full Markdown article body (without frontmatter).
            summary: One-line summary for CONTEXT.md and frontmatter.
            backlinks: List of article slugs this article references.
            tags: List of tag strings for frontmatter.
            source_file_ids: UUIDs of kms_files rows that contributed to this article.

        Returns:
            WikiFileResult with path, checksum, and size of written file.

        Raises:
            WikiFileWriteError: If the directory cannot be created or the file
                                cannot be written (permissions, disk space, etc.).
        """
        return await asyncio.to_thread(
            self._write_article_sync,
            topic=topic,
            slug=slug,
            wiki_type=wiki_type,
            body=body,
            summary=summary,
            backlinks=backlinks,
            tags=tags,
            source_file_ids=source_file_ids,
        )

    def _write_article_sync(
        self,
        topic: str,
        slug: str,
        wiki_type: str,
        body: str,
        summary: str,
        backlinks: list[str],
        tags: list[str],
        source_file_ids: list[str],
    ) -> WikiFileResult:
        """
        Synchronous implementation of article file writing.

        Called via asyncio.to_thread() — MUST NOT be called directly from
        async context as it performs blocking filesystem I/O.

        Args:
            topic: Topic subdirectory name.
            slug: Filename slug (no extension).
            wiki_type: Article type string.
            body: Article body text.
            summary: One-line summary.
            backlinks: Referenced article slugs.
            tags: Tag list.
            source_file_ids: Source file UUID list.

        Returns:
            WikiFileResult with file details.

        Raises:
            WikiFileWriteError: On any filesystem error.
        """
        topic_dir = self._output_path / topic
        file_path = topic_dir / f"{slug}.md"

        log = logger.bind(topic=topic, slug=slug, path=str(file_path))

        # Check if article already exists and skip if force_recompile is False.
        if file_path.exists() and not self._force:
            log.info("wiki_file_writer.skipped_existing")
            existing_bytes = file_path.read_bytes()
            return WikiFileResult(
                file_path=str(file_path),
                slug=slug,
                checksum_sha256=hashlib.sha256(existing_bytes).hexdigest(),
                file_size_bytes=len(existing_bytes),
                already_existed=True,
            )

        # Ensure the topic subdirectory exists.
        try:
            os.makedirs(topic_dir, exist_ok=True)
        except OSError as exc:
            log.error("wiki_file_writer.mkdir_failed", error=str(exc))
            raise WikiFileWriteError(
                f"Cannot create wiki directory '{topic_dir}': {exc}"
            ) from exc

        # Build the full file content: YAML frontmatter + body.
        frontmatter = self._build_frontmatter(
            wiki_type=wiki_type,
            topic=topic,
            slug=slug,
            source_file_ids=source_file_ids,
            backlinks=backlinks,
            summary=summary,
            tags=tags,
        )
        content = f"{frontmatter}\n{body}\n"
        content_bytes = content.encode("utf-8")

        try:
            file_path.write_bytes(content_bytes)
        except OSError as exc:
            log.error("wiki_file_writer.write_failed", error=str(exc))
            raise WikiFileWriteError(
                f"Cannot write wiki article '{file_path}': {exc}"
            ) from exc

        checksum = hashlib.sha256(content_bytes).hexdigest()
        log.info(
            "wiki_file_writer.written",
            size_bytes=len(content_bytes),
            checksum=checksum[:8],
        )

        return WikiFileResult(
            file_path=str(file_path),
            slug=slug,
            checksum_sha256=checksum,
            file_size_bytes=len(content_bytes),
            already_existed=False,
        )

    def _build_frontmatter(
        self,
        wiki_type: str,
        topic: str,
        slug: str,
        source_file_ids: list[str],
        backlinks: list[str],
        summary: str,
        tags: list[str],
    ) -> str:
        """
        Build the YAML frontmatter block for the wiki article.

        The frontmatter is machine-written and should not be hand-edited.
        Uses yaml.dump with default_flow_style=False and allow_unicode=True
        to produce clean, readable YAML.

        Args:
            wiki_type: Article type string.
            topic: Topic name.
            slug: Article slug.
            source_file_ids: List of source file UUIDs.
            backlinks: List of referenced article slugs.
            summary: One-line summary.
            tags: Tag list.

        Returns:
            YAML frontmatter block including the --- delimiters.
        """
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        frontmatter_data = {
            "wiki_type": wiki_type,
            "topic": topic,
            "slug": slug,
            "source_files": source_file_ids,
            "backlinks": backlinks,
            "generated_at": generated_at,
            "summary": summary,
            "tags": tags,
        }

        yaml_content = yaml.dump(
            frontmatter_data,
            default_flow_style=False,
            allow_unicode=True,
            sort_keys=True,
        )

        return f"---\n{yaml_content}---"
