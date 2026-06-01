"""
BacklinkExtractor — scans existing wiki articles for [[wikilink]] references.

The backlink graph is used by:
  1. WikiHealthChecker.check_orphans() — articles with no incoming backlinks.
  2. ArticleSynthesizer — provides existing_article_slugs so the LLM can
     add [[wikilink]] references to related articles.

All filesystem operations are synchronous and should be called via
asyncio.to_thread() when invoked from async context.

Wikilink format: [[slug]] or [[Topic Name]] (both are supported).
The extractor normalises all wikilink text to lowercase-slugified form
so that [[RAG Pipeline]] and [[rag-pipeline]] both resolve to the same slug.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

# Matches [[anything]] — the content between [[ and ]] is the wikilink target.
_WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")

# Matches YAML frontmatter block at the top of a markdown file.
_FRONTMATTER_RE = re.compile(r"^---\n.*?\n---\n", re.DOTALL)


@dataclass
class BacklinkMap:
    """
    Complete backlink graph for the entire wiki.

    Attributes:
        outgoing: Maps slug → set of slugs that THIS article references.
        incoming: Maps slug → set of slugs that reference THIS article.
        all_slugs: Set of all known article slugs (including those with no links).
    """

    outgoing: dict[str, set[str]] = field(default_factory=dict)
    incoming: dict[str, set[str]] = field(default_factory=dict)
    all_slugs: set[str] = field(default_factory=set)


class BacklinkExtractor:
    """
    Scans wiki article files for [[wikilink]] references and builds a graph.

    Args:
        wiki_output_path: Base directory of the wiki (e.g. 'wiki/').
    """

    def __init__(self, wiki_output_path: str) -> None:
        self._output_path = Path(wiki_output_path)

    async def extract_all_backlinks(self) -> BacklinkMap:
        """
        Scan all .md files in the wiki directory and build the full backlink graph.

        Delegates to synchronous implementation via asyncio.to_thread().

        Returns:
            BacklinkMap with outgoing, incoming, and all_slugs populated.
        """
        return await asyncio.to_thread(self._extract_all_backlinks_sync)

    async def get_all_slugs(self) -> list[str]:
        """
        Return a flat list of all article slugs (filenames without .md).

        Used by ArticleSynthesizer to provide existing_article_slugs to
        the LLM prompt so it knows which articles it can reference.

        Returns:
            Sorted list of slug strings.
        """
        return await asyncio.to_thread(self._get_all_slugs_sync)

    def _get_all_slugs_sync(self) -> list[str]:
        """
        Synchronous slug discovery — scans all .md files excluding CONTEXT.md.

        Returns:
            Sorted list of slug strings derived from filenames.
        """
        if not self._output_path.exists():
            return []

        slugs: list[str] = []
        # Walk two levels deep: wiki/{topic}/{slug}.md
        for topic_dir in self._output_path.iterdir():
            if not topic_dir.is_dir():
                continue
            for article_file in topic_dir.glob("*.md"):
                # Exclude CONTEXT.md files — they are router files, not articles.
                if article_file.name == "CONTEXT.md":
                    continue
                slugs.append(article_file.stem)

        return sorted(slugs)

    def _extract_all_backlinks_sync(self) -> BacklinkMap:
        """
        Synchronous full-wiki backlink extraction.

        For each .md article file:
          1. Read the file content.
          2. Strip frontmatter (between --- delimiters).
          3. Find all [[wikilink]] references in the body.
          4. Normalise each wikilink to a slug (lowercase, spaces → hyphens).
          5. Populate the outgoing and incoming maps.

        Returns:
            Fully populated BacklinkMap.
        """
        result = BacklinkMap()

        if not self._output_path.exists():
            logger.info("backlink_extractor.wiki_dir_not_found", path=str(self._output_path))
            return result

        logger.info("backlink_extractor.scan_started", wiki_path=str(self._output_path))

        for topic_dir in self._output_path.iterdir():
            if not topic_dir.is_dir():
                continue

            for article_file in topic_dir.glob("*.md"):
                if article_file.name == "CONTEXT.md":
                    continue

                slug = article_file.stem
                result.all_slugs.add(slug)

                try:
                    content = article_file.read_text(encoding="utf-8")
                except OSError as exc:
                    logger.warning(
                        "backlink_extractor.read_failed",
                        file=str(article_file),
                        error=str(exc),
                    )
                    continue

                # Strip frontmatter before searching for wikilinks to avoid
                # matching backlinks listed in the YAML block (not inline refs).
                body = _FRONTMATTER_RE.sub("", content, count=1)

                raw_links = _WIKILINK_RE.findall(body)
                # Normalise: lowercase and replace spaces with hyphens.
                normalised_links: set[str] = {
                    link.strip().lower().replace(" ", "-") for link in raw_links
                }

                result.outgoing[slug] = normalised_links

                # Build reverse (incoming) map.
                for target_slug in normalised_links:
                    if target_slug not in result.incoming:
                        result.incoming[target_slug] = set()
                    result.incoming[target_slug].add(slug)

        logger.info(
            "backlink_extractor.scan_completed",
            article_count=len(result.all_slugs),
            link_edges=sum(len(v) for v in result.outgoing.values()),
        )
        return result
