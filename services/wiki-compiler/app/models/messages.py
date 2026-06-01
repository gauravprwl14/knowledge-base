"""
Pydantic message models for wiki-compiler AMQP queues.

Two queues are consumed:
  - kms.wiki.compile → WikiCompileMessage (article synthesis)
  - kms.wiki.health  → WikiHealthMessage  (health analysis)

One message type is published:
  - kms.embed → WikiArticleEmbedMessage (after wiki file is written, so
    embed-worker indexes the new article like any other source file)

All models use Pydantic v2 with strict validation. Missing required fields
raise ValidationError at parse time — never silently produce bad state.
"""
from typing import Optional

from pydantic import BaseModel, Field


class WikiCompileMessage(BaseModel):
    """
    Message consumed from kms.wiki.compile queue.

    Published by Claude Code skill `/wiki-compile` or auto-triggered when a
    topic accumulates enough source files (WIKI_AUTO_TRIGGER_THRESHOLD).

    Attributes:
        job_id: Unique identifier for this compile run (for log correlation).
        user_id: Owner of the knowledge base being compiled.
        topic: Specific topic slug to compile. None = compile all topics.
        force_recompile: When True, overwrite existing articles even if they exist.
        source_file_ids: Restrict synthesis to chunks from these specific file UUIDs.
                         None = use all chunks relevant to the topic.
        wiki_type: Article type to generate. One of:
                   'concept' — deep-dive on a single concept
                   'summary' — condensed overview of a single source file
                   'topic_overview' — broad synthesis across all files on a topic
    """

    job_id: str
    user_id: str
    topic: Optional[str] = None
    force_recompile: bool = False
    source_file_ids: Optional[list[str]] = None
    wiki_type: str = Field(
        default="concept",
        description="Article type: 'concept' | 'summary' | 'topic_overview'",
    )


class WikiHealthMessage(BaseModel):
    """
    Message consumed from kms.wiki.health queue.

    Triggers a wiki health analysis run. The checks field controls which
    analyses are performed. All checks are independent — a failure in one
    does not abort the others.

    Attributes:
        job_id: Unique identifier for this health run.
        user_id: Owner of the wiki to audit.
        check_types: List of check names to run. Valid values:
                     'orphans'     — articles with no backlinks from other articles
                     'stale'       — articles whose source files were modified after generation
                     'gaps'        — topics with many source files but no wiki article
                     'consistency' — articles referencing the same entity with conflicting names
    """

    job_id: str
    user_id: str
    check_types: list[str] = Field(
        default=["orphans", "stale", "gaps", "consistency"],
        description="Which health checks to run",
    )


class WikiArticleEmbedMessage(BaseModel):
    """
    Message published to kms.embed after a wiki article is written to disk.

    Mirrors the EmbedJobMessage schema consumed by embed-worker so the
    newly written .md file is indexed into Qdrant/PostgreSQL like any other
    source file. Wiki articles are distinguishable by mime_type='text/markdown'
    and source_metadata['wiki_source']=True.

    Attributes:
        scan_job_id: Synthetic job ID for this embed run (wiki_compile job_id).
        source_id: UUID of the kms_sources row for this wiki output path.
        user_id: Owner of the wiki article.
        external_id: Unique path-based ID for this article file.
        file_path: Absolute path to the written .md file.
        original_filename: Filename component (e.g. 'rag-pipeline.md').
        mime_type: Always 'text/markdown' for wiki articles.
        file_size_bytes: Byte length of the written file.
        checksum_sha256: SHA-256 hex digest of the file contents.
        source_type: Always 'local' — wiki files are written to local disk.
        source_metadata: Additional metadata dict. Always includes
                         {'wiki_source': True, 'wiki_type': '<type>'}.
        is_deleted: Always False for newly written articles.
    """

    scan_job_id: str
    source_id: str
    user_id: str
    external_id: str
    file_path: str
    original_filename: str
    mime_type: str = "text/markdown"
    file_size_bytes: int
    checksum_sha256: str
    source_type: str = "local"
    source_metadata: dict = {}
    is_deleted: bool = False
