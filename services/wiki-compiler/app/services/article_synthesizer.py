"""
ArticleSynthesizer — LLM-powered wiki article generation.

Supports two LLM providers:
  - Ollama (local inference): POST /api/generate — useful in development or
    air-gapped environments where no cloud API key is available.
  - OpenRouter (cloud): POST /chat/completions (OpenAI-compatible format) —
    used in production for higher quality output.

When LLM_ENABLED=False (the default), all synthesis calls fall back to
_build_template_article(), which formats chunk content into a structured
article without any HTTP call. This guarantees the service is always usable
even before an LLM is configured.

Error handling:
  - httpx.TimeoutException → falls back to template article (retryable concern
    handled at handler level via WikiSynthesisError with retryable=True).
  - httpx.HTTPStatusError (5xx) → raises WikiSynthesisError(retryable=True).
  - httpx.HTTPStatusError (4xx) → raises WikiSynthesisError(retryable=False).
  - Any other unexpected error → raises WikiSynthesisError(retryable=False).
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field

import httpx
import structlog

from app.config import WikiCompilerConfig
from app.errors import WikiSynthesisError
from app.services.chunk_fetcher import ChunkResult

logger = structlog.get_logger(__name__)


@dataclass
class SynthesisResult:
    """
    Output produced by an ArticleSynthesizer call.

    Attributes:
        body: Full Markdown article body (without frontmatter). May be
              template-generated when LLM is disabled.
        summary: One-line summary sentence (used in CONTEXT.md tables).
        backlinks: List of article slugs that this article references via
                   [[wikilink]] syntax. Used to populate frontmatter.
        tags: List of short tag strings for the article frontmatter.
        template_fallback: True when the article was built from the template
                           (LLM call was skipped or failed).
    """

    body: str
    summary: str
    backlinks: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    template_fallback: bool = False


class ArticleSynthesizer:
    """
    Uses an LLM to synthesise wiki articles from kms_chunks content.

    The synthesizer is stateless between calls — each synthesis call creates
    its own httpx.AsyncClient with a fixed timeout and no connection reuse.
    This avoids shared-state bugs in async contexts.

    Args:
        config: WikiCompilerConfig settings instance.
    """

    # Maximum number of chunks to include in a single LLM prompt.
    # Keeps prompt size manageable for small local models (llama3.2:3b).
    _MAX_CHUNKS_IN_PROMPT = 20

    # Regex to extract [[wikilink]] references from generated article body.
    _WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")

    def __init__(self, config: WikiCompilerConfig) -> None:
        self._config = config

    async def synthesize_concept_article(
        self,
        topic: str,
        chunks: list[ChunkResult],
        existing_article_slugs: list[str],
    ) -> SynthesisResult:
        """
        Generate a structured concept wiki article from chunk content.

        When LLM is disabled, falls back to _build_template_article().

        The prompt instructs the LLM to:
          1. Write a structured markdown article with ## sections and bullets.
          2. Identify 3-5 related topics from existing_article_slugs.
          3. Insert [[wikilink]] references inline for related articles.
          4. Write a one-line summary sentence on the LAST line prefixed
             with 'SUMMARY: ' (parsed out and removed from the body).
          5. List 3-5 tags on the final line prefixed with 'TAGS: '
             (comma-separated, parsed and removed from the body).

        Args:
            topic: Article topic/title (e.g. "RAG Pipeline").
            chunks: Retrieved kms_chunks to use as source context.
            existing_article_slugs: Slugs of already-written articles that the
                                    LLM may reference via [[wikilink]] syntax.

        Returns:
            SynthesisResult with body, summary, backlinks, and tags.

        Raises:
            WikiSynthesisError: If the LLM call fails with a non-retryable error.
        """
        log = logger.bind(topic=topic, chunk_count=len(chunks), llm_enabled=self._config.llm_enabled)
        log.info("article_synthesizer.concept_started")

        if not self._config.llm_enabled or not chunks:
            # LLM disabled or no chunks available — use template fallback.
            result = await asyncio.to_thread(self._build_template_article, topic, chunks)
            log.info(
                "article_synthesizer.concept_template_fallback",
                reason="llm_disabled" if not self._config.llm_enabled else "no_chunks",
            )
            return result

        # Truncate chunks to avoid prompt size explosion on large topics.
        context_chunks = chunks[: self._MAX_CHUNKS_IN_PROMPT]
        prompt = self._build_concept_prompt(topic, context_chunks, existing_article_slugs)

        try:
            raw_text = await self._call_llm(prompt)
        except WikiSynthesisError as exc:
            if exc.retryable:
                raise
            # Non-retryable LLM error → degrade gracefully to template.
            log.warning(
                "article_synthesizer.concept_llm_failed_fallback",
                code=exc.code,
                error=exc.message,
            )
            return await asyncio.to_thread(self._build_template_article, topic, chunks)

        result = await asyncio.to_thread(self._parse_llm_response, topic, raw_text)
        log.info("article_synthesizer.concept_completed", backlink_count=len(result.backlinks))
        return result

    async def synthesize_file_summary(
        self,
        filename: str,
        chunks: list[ChunkResult],
    ) -> SynthesisResult:
        """
        Generate a concise summary article for a single source file.

        Used for wiki_type='summary'. The prompt asks the LLM to produce
        a shorter article (no deep-dive sections) focused on what the file
        covers, its key points, and why it's relevant.

        Args:
            filename: Original filename (e.g. 'rag-overview.pdf').
            chunks: All kms_chunks belonging to that file.

        Returns:
            SynthesisResult with body, summary, backlinks, and tags.

        Raises:
            WikiSynthesisError: If the LLM call fails with a non-retryable error.
        """
        log = logger.bind(filename=filename, chunk_count=len(chunks))
        log.info("article_synthesizer.summary_started")

        if not self._config.llm_enabled or not chunks:
            result = await asyncio.to_thread(self._build_template_article, filename, chunks)
            log.info("article_synthesizer.summary_template_fallback")
            return result

        context_chunks = chunks[: self._MAX_CHUNKS_IN_PROMPT]
        prompt = self._build_summary_prompt(filename, context_chunks)

        try:
            raw_text = await self._call_llm(prompt)
        except WikiSynthesisError as exc:
            if exc.retryable:
                raise
            log.warning(
                "article_synthesizer.summary_llm_failed_fallback",
                error=exc.message,
            )
            return await asyncio.to_thread(self._build_template_article, filename, chunks)

        result = await asyncio.to_thread(self._parse_llm_response, filename, raw_text)
        log.info("article_synthesizer.summary_completed")
        return result

    async def _call_llm(self, prompt: str) -> str:
        """
        Dispatch the prompt to the configured LLM provider and return raw text.

        Provider routing:
          - "ollama"      → POST {ollama_base_url}/api/generate
          - "openrouter"  → POST {openrouter_base_url}/chat/completions

        Args:
            prompt: Full prompt string to send to the model.

        Returns:
            Raw text response from the model (not yet parsed).

        Raises:
            WikiSynthesisError: retryable=True for timeout/5xx,
                                retryable=False for 4xx or unexpected errors.
        """
        timeout = httpx.Timeout(self._config.llm_timeout_seconds)

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                if self._config.llm_provider == "openrouter":
                    return await self._call_openrouter(client, prompt)
                else:
                    # Default to Ollama for any unrecognised provider value.
                    return await self._call_ollama(client, prompt)

        except httpx.TimeoutException as exc:
            logger.warning(
                "article_synthesizer.llm_timeout",
                provider=self._config.llm_provider,
                timeout_seconds=self._config.llm_timeout_seconds,
            )
            # Timeout is retryable — the model may be temporarily overloaded.
            raise WikiSynthesisError(
                f"LLM call timed out after {self._config.llm_timeout_seconds}s: {exc}",
                retryable=True,
            ) from exc

        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            retryable = status >= 500
            logger.error(
                "article_synthesizer.llm_http_error",
                status_code=status,
                retryable=retryable,
            )
            raise WikiSynthesisError(
                f"LLM HTTP {status}: {exc.response.text[:200]}",
                retryable=retryable,
            ) from exc

        except Exception as exc:
            logger.error(
                "article_synthesizer.llm_unexpected_error",
                error=str(exc),
                exc_info=True,
            )
            raise WikiSynthesisError(
                f"Unexpected LLM error: {exc}",
                retryable=False,
            ) from exc

    async def _call_ollama(self, client: httpx.AsyncClient, prompt: str) -> str:
        """
        POST to the Ollama /api/generate endpoint and extract the response text.

        Args:
            client: Active httpx.AsyncClient with timeout already configured.
            prompt: Full prompt string.

        Returns:
            Model response text.

        Raises:
            httpx.HTTPStatusError: If Ollama returns a non-2xx response.
        """
        payload = {
            "model": self._config.ollama_model,
            "prompt": prompt,
            "stream": False,  # We want a single complete response, not streaming.
        }
        response = await client.post(
            f"{self._config.ollama_base_url}/api/generate",
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        return data.get("response", "")

    async def _call_openrouter(self, client: httpx.AsyncClient, prompt: str) -> str:
        """
        POST to the OpenRouter /chat/completions endpoint (OpenAI-compatible).

        Args:
            client: Active httpx.AsyncClient with timeout already configured.
            prompt: Full prompt string.

        Returns:
            Model response text from choices[0].message.content.

        Raises:
            httpx.HTTPStatusError: If OpenRouter returns a non-2xx response.
        """
        payload = {
            "model": self._config.openrouter_model,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "Authorization": f"Bearer {self._config.openrouter_api_key}",
            "Content-Type": "application/json",
        }
        response = await client.post(
            f"{self._config.openrouter_base_url}/chat/completions",
            json=payload,
            headers=headers,
        )
        response.raise_for_status()
        data = response.json()
        return data["choices"][0]["message"]["content"]

    def _build_concept_prompt(
        self,
        topic: str,
        chunks: list[ChunkResult],
        existing_slugs: list[str],
    ) -> str:
        """
        Build the concept article prompt string from chunks and existing slugs.

        Args:
            topic: Article topic (used as the article title).
            chunks: Source chunks to include as context.
            existing_slugs: Slugs of already-written articles for backlink hints.

        Returns:
            Fully formatted prompt string ready to send to the LLM.
        """
        chunk_text = "\n\n---\n\n".join(
            f"[Chunk {i + 1} from file {c.file_id}]\n{c.content}"
            for i, c in enumerate(chunks)
        )
        slugs_hint = (
            "\n".join(f"  - {s}" for s in existing_slugs[:30])
            if existing_slugs
            else "  (none yet)"
        )

        return f"""You are a technical documentation writer. Write a wiki article about "{topic}".

## Source Content (from the knowledge base):
{chunk_text}

## Existing Wiki Articles (use [[wikilink]] syntax to reference these):
{slugs_hint}

## Instructions:
1. Write a structured Markdown article with ## section headings and bullet points.
2. Identify 3-5 related topics from the existing wiki articles list and add [[wikilink]] references inline.
3. On the LAST line of your response, write: SUMMARY: <one sentence summary of the article>
4. On the SECOND-TO-LAST line, write: TAGS: <comma-separated list of 3-5 tags>

Start the article with: # {topic}

Write the article now:"""

    def _build_summary_prompt(self, filename: str, chunks: list[ChunkResult]) -> str:
        """
        Build the file summary article prompt.

        Args:
            filename: Source file name (used as context for the LLM).
            chunks: Chunks from the source file.

        Returns:
            Fully formatted prompt string.
        """
        chunk_text = "\n\n---\n\n".join(
            f"[Chunk {i + 1}]\n{c.content}" for i, c in enumerate(chunks)
        )

        return f"""You are a technical documentation writer. Write a concise summary wiki article for the file "{filename}".

## File Content:
{chunk_text}

## Instructions:
1. Write a brief Markdown summary (no deep-dive, 200-400 words).
2. Include: what the file covers, key points, and why it's relevant.
3. On the LAST line write: SUMMARY: <one sentence summary>
4. On the SECOND-TO-LAST line write: TAGS: <comma-separated 3-5 tags>

Start with: # Summary: {filename}

Write the article now:"""

    def _parse_llm_response(self, topic: str, raw_text: str) -> SynthesisResult:
        """
        Parse the raw LLM response into a SynthesisResult.

        Extracts:
          - SUMMARY: line → summary field
          - TAGS: line → tags list
          - [[wikilink]] references → backlinks list
          - Remaining text → body

        This is a CPU-bound string operation — call via asyncio.to_thread()
        when invoked from async context.

        Args:
            topic: Article topic (used as fallback summary if not found).
            raw_text: Raw text returned by the LLM.

        Returns:
            Parsed SynthesisResult.
        """
        lines = raw_text.strip().split("\n")
        summary = f"Wiki article about {topic}."
        tags: list[str] = []

        # Extract SUMMARY and TAGS from the last two lines (order may vary).
        body_lines = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("SUMMARY:"):
                summary = stripped[len("SUMMARY:"):].strip()
            elif stripped.startswith("TAGS:"):
                raw_tags = stripped[len("TAGS:"):].strip()
                tags = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
            else:
                body_lines.append(line)

        body = "\n".join(body_lines).strip()

        # Extract [[wikilink]] references from the body.
        backlinks = list(set(self._WIKILINK_RE.findall(body)))

        return SynthesisResult(
            body=body,
            summary=summary,
            backlinks=backlinks,
            tags=tags,
            template_fallback=False,
        )

    def _build_template_article(
        self,
        topic: str,
        chunks: list[ChunkResult],
    ) -> SynthesisResult:
        """
        Build a structured article from chunk content without any LLM call.

        This fallback is used when LLM_ENABLED=False or when the LLM call
        fails with a non-retryable error. The resulting article is clearly
        marked as template-generated so users can identify it for later
        regeneration.

        This method is CPU-bound (string operations) and should be called
        via asyncio.to_thread() from async context.

        Args:
            topic: Article topic used as the article title.
            chunks: Source kms_chunks to include verbatim as content.

        Returns:
            SynthesisResult with template_fallback=True.
        """
        if not chunks:
            body = f"# {topic}\n\n_No source chunks found for this topic._\n"
            return SynthesisResult(
                body=body,
                summary=f"Topic '{topic}' has no indexed content yet.",
                template_fallback=True,
            )

        # Build sections from chunk content. Group up to 5 chunks per section
        # to keep sections reasonably sized.
        sections: list[str] = [f"# {topic}\n\n> _Template-generated article (LLM synthesis disabled)._\n"]

        for i, chunk in enumerate(chunks[:30]):  # Cap at 30 chunks for readability.
            section_title = f"## Excerpt {i + 1}"
            sections.append(f"{section_title}\n\n{chunk.content.strip()}\n")

        body = "\n".join(sections)

        # Generate a basic summary from the first chunk's content.
        first_chunk_preview = chunks[0].content[:120].replace("\n", " ").strip()
        summary = f"Template-compiled overview of {topic}: {first_chunk_preview}..."

        # Derive simple tags from the topic string.
        tags = [word.lower() for word in topic.split() if len(word) > 3][:5]

        return SynthesisResult(
            body=body,
            summary=summary,
            backlinks=[],  # Template articles don't auto-generate backlinks.
            tags=tags,
            template_fallback=True,
        )
