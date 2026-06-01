"""
WikiHandler — AMQP consumer for kms.wiki.compile and kms.wiki.health queues.

Follows the exact same pattern as content-worker/app/content_handler.py:
  - connect_robust() for auto-reconnecting AMQP connection
  - DLX + retry queue setup on both wiki queues
  - nack(requeue=False) for terminal errors → DLX → retry queue
  - nack(requeue=False) for retryable errors → DLX → retry queue (same path,
    retry queue handles the 60s delay before re-enqueue to main queue)
  - ack() on success
  - Structured log entry/exit with structlog

Queue routing:
  kms.wiki.compile → WikiCompileMessage → article synthesis pipeline
  kms.wiki.health  → WikiHealthMessage  → wiki health check

OTel:
  Each message processing is wrapped in a named span for distributed tracing.
  The span captures job_id, user_id, and message_type as attributes.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import aio_pika
import aio_pika.abc
import asyncpg
import structlog
from opentelemetry import trace

from app.config import WikiCompilerConfig
from app.errors import (
    KMSWikiError,
    WikiChunkFetchError,
    WikiFileWriteError,
    WikiHealthCheckError,
    WikiMessageParseError,
    WikiSynthesisError,
)
from app.models.messages import WikiArticleEmbedMessage, WikiCompileMessage, WikiHealthMessage
from app.services.article_synthesizer import ArticleSynthesizer
from app.services.backlink_extractor import BacklinkExtractor
from app.services.chunk_fetcher import ChunkFetcher
from app.services.context_maintainer import ArticleMetadata, ContextMaintainer
from app.services.wiki_file_writer import WikiFileWriter
from app.services.wiki_health_checker import WikiHealthChecker

logger = structlog.get_logger(__name__)
tracer = trace.get_tracer("wiki-compiler")


class WikiHandler:
    """
    AMQP consumer that bridges RabbitMQ messages to the wiki synthesis pipeline.

    Manages two queues simultaneously. Each queue has its own DLX binding so
    that failed messages land in the shared wiki retry queue.

    Args:
        config: WikiCompilerConfig settings instance.
        db_pool: asyncpg connection pool to the KMS PostgreSQL database.
    """

    def __init__(self, config: WikiCompilerConfig, db_pool: asyncpg.Pool) -> None:
        self._config = config
        self._db_pool = db_pool

    async def start(self) -> None:
        """
        Connect to RabbitMQ, declare queues, and start consuming.

        Uses connect_robust() so the connection auto-reconnects on drop.
        Both wiki queues are set up before consumption starts.
        This method blocks until the process is stopped.

        Raises:
            aio_pika.AMQPConnectionError: If initial connection fails after retries.
        """
        # connect_robust() is the mandatory AMQP pattern (CLAUDE.md).
        connection = await aio_pika.connect_robust(
            self._config.rabbitmq_url,
            client_properties={"connection_name": "wiki-compiler"},
        )

        async with connection:
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=self._config.prefetch_count)

            # Declare the shared dead-letter exchange for both wiki queues.
            # Rejected messages from either queue land here.
            dlx = await channel.declare_exchange(
                self._config.wiki_dlx,
                aio_pika.ExchangeType.DIRECT,
                durable=True,
            )

            # Declare the shared retry queue.
            # After 60 s TTL, messages are re-published to their original queue
            # via x-dead-letter-routing-key (set per message at nack time).
            retry_queue = await channel.declare_queue(
                self._config.wiki_retry_queue,
                durable=True,
                arguments={
                    # 60 s delay before retry.
                    "x-message-ttl": 60_000,
                    # After TTL expires, messages route back to the compile queue
                    # as the default. Individual messages may override this via
                    # per-message DLX routing key if needed.
                    "x-dead-letter-exchange": "",
                    "x-dead-letter-routing-key": self._config.wiki_compile_queue,
                },
            )
            # Bind the retry queue to the DLX so both compile and health
            # rejected messages reach it.
            await retry_queue.bind(dlx, routing_key=self._config.wiki_retry_queue)

            # Declare the compile queue with DLX binding.
            compile_queue = await channel.declare_queue(
                self._config.wiki_compile_queue,
                durable=True,
                arguments={
                    "x-dead-letter-exchange": self._config.wiki_dlx,
                    "x-dead-letter-routing-key": self._config.wiki_retry_queue,
                },
            )

            # Declare the health queue with the same DLX binding.
            health_queue = await channel.declare_queue(
                self._config.wiki_health_queue,
                durable=True,
                arguments={
                    "x-dead-letter-exchange": self._config.wiki_dlx,
                    "x-dead-letter-routing-key": self._config.wiki_retry_queue,
                },
            )

            logger.info(
                "wiki_handler.ready",
                compile_queue=self._config.wiki_compile_queue,
                health_queue=self._config.wiki_health_queue,
                dlx=self._config.wiki_dlx,
            )

            # Consume from both queues concurrently using aio-pika's async iterators.
            # Each message is dispatched to the appropriate handler based on queue.
            await compile_queue.consume(self._handle_compile_message)
            await health_queue.consume(self._handle_health_message)

            # Block until the connection closes (triggered by shutdown signal).
            await connection.closing

    async def _handle_compile_message(
        self,
        message: aio_pika.abc.AbstractIncomingMessage,
    ) -> None:
        """
        Process a single kms.wiki.compile queue message.

        On success: ack the message.
        On retryable error: nack(requeue=False) → DLX → retry queue.
        On terminal error: nack(requeue=False) → DLX (exhausted — no retry).

        Args:
            message: Incoming AMQP message from kms.wiki.compile queue.
        """
        async with message.process(ignore_processed=True):
            job_id = "unknown"

            # Wrap in an OTel span for distributed tracing.
            with tracer.start_as_current_span("wiki.compile_message") as span:
                try:
                    body: dict[str, Any] = json.loads(message.body)
                    job_id = body.get("job_id", "unknown")

                    span.set_attribute("wiki.job_id", job_id)
                    span.set_attribute("wiki.user_id", body.get("user_id", ""))
                    span.set_attribute("wiki.topic", body.get("topic", "all"))

                    log = logger.bind(
                        job_id=job_id,
                        user_id=body.get("user_id"),
                        topic=body.get("topic"),
                    )
                    log.info("wiki_handler.compile_received")

                    try:
                        msg = WikiCompileMessage.model_validate(body)
                    except Exception as exc:
                        raise WikiMessageParseError(
                            f"Cannot parse WikiCompileMessage: {exc}"
                        ) from exc

                    await self._run_compile(msg)

                    log.info("wiki_handler.compile_completed")
                    await message.ack()

                except WikiMessageParseError as exc:
                    # Terminal — malformed message will never become valid.
                    logger.error(
                        "wiki_handler.compile_parse_error",
                        job_id=job_id,
                        code=exc.code,
                        error=exc.message,
                    )
                    span.record_exception(exc)
                    await message.nack(requeue=False)

                except KMSWikiError as exc:
                    if exc.retryable:
                        logger.warning(
                            "wiki_handler.compile_retryable_error",
                            job_id=job_id,
                            code=exc.code,
                            error=exc.message,
                        )
                    else:
                        logger.error(
                            "wiki_handler.compile_terminal_error",
                            job_id=job_id,
                            code=exc.code,
                            error=exc.message,
                        )
                    span.record_exception(exc)
                    # Both retryable and terminal wiki errors use nack(requeue=False)
                    # so they go to the DLX. The DLX routing key on the queue
                    # sends them to the retry queue (which applies the 60s delay).
                    # Truly exhausted messages stay in the DLX exchange indefinitely.
                    await message.nack(requeue=False)

                except Exception as exc:  # noqa: BLE001
                    # Unexpected exception — treat as terminal to avoid poison-pill loop.
                    logger.error(
                        "wiki_handler.compile_unexpected_error",
                        job_id=job_id,
                        error=str(exc),
                        exc_info=True,
                    )
                    span.record_exception(exc)
                    await message.nack(requeue=False)

    async def _handle_health_message(
        self,
        message: aio_pika.abc.AbstractIncomingMessage,
    ) -> None:
        """
        Process a single kms.wiki.health queue message.

        Args:
            message: Incoming AMQP message from kms.wiki.health queue.
        """
        async with message.process(ignore_processed=True):
            job_id = "unknown"

            with tracer.start_as_current_span("wiki.health_message") as span:
                try:
                    body: dict[str, Any] = json.loads(message.body)
                    job_id = body.get("job_id", "unknown")

                    span.set_attribute("wiki.job_id", job_id)
                    span.set_attribute("wiki.user_id", body.get("user_id", ""))

                    log = logger.bind(job_id=job_id, user_id=body.get("user_id"))
                    log.info("wiki_handler.health_received")

                    try:
                        msg = WikiHealthMessage.model_validate(body)
                    except Exception as exc:
                        raise WikiMessageParseError(
                            f"Cannot parse WikiHealthMessage: {exc}"
                        ) from exc

                    await self._run_health_check(msg)

                    log.info("wiki_handler.health_completed")
                    await message.ack()

                except WikiMessageParseError as exc:
                    logger.error(
                        "wiki_handler.health_parse_error",
                        job_id=job_id,
                        code=exc.code,
                        error=exc.message,
                    )
                    span.record_exception(exc)
                    await message.nack(requeue=False)

                except KMSWikiError as exc:
                    if exc.retryable:
                        logger.warning(
                            "wiki_handler.health_retryable_error",
                            job_id=job_id,
                            code=exc.code,
                            error=exc.message,
                        )
                    else:
                        logger.error(
                            "wiki_handler.health_terminal_error",
                            job_id=job_id,
                            code=exc.code,
                            error=exc.message,
                        )
                    span.record_exception(exc)
                    await message.nack(requeue=False)

                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "wiki_handler.health_unexpected_error",
                        job_id=job_id,
                        error=str(exc),
                        exc_info=True,
                    )
                    span.record_exception(exc)
                    await message.nack(requeue=False)

    async def _run_compile(self, msg: WikiCompileMessage) -> None:
        """
        Execute the article synthesis pipeline for a WikiCompileMessage.

        Pipeline:
          1. Determine topics to compile (specific topic or all topics).
          2. For each topic, fetch relevant kms_chunks from PostgreSQL.
          3. Get all existing wiki article slugs (for LLM backlink hints).
          4. Synthesize the wiki article via ArticleSynthesizer.
          5. Write the .md file via WikiFileWriter.
          6. Publish the new file to kms.embed so embed-worker indexes it.
          7. Rebuild CONTEXT.md hierarchy after all articles are written.

        Args:
            msg: Parsed WikiCompileMessage.

        Raises:
            WikiChunkFetchError: If DB queries fail (retryable).
            WikiSynthesisError: If LLM call fails (retryable or terminal).
            WikiFileWriteError: If file write fails (terminal).
        """
        log = logger.bind(job_id=msg.job_id, user_id=msg.user_id, topic=msg.topic)
        log.info("wiki_handler.compile_pipeline_started")

        chunk_fetcher = ChunkFetcher(self._db_pool)
        synthesizer = ArticleSynthesizer(self._config)
        writer = WikiFileWriter(
            self._config.wiki_output_path,
            force_recompile=msg.force_recompile,
        )
        extractor = BacklinkExtractor(self._config.wiki_output_path)
        maintainer = ContextMaintainer(self._config.wiki_output_path)

        # Step 1: Determine which topics to compile.
        if msg.topic:
            topics_to_compile = [msg.topic]
        else:
            # Compile all topics that have chunks above the threshold.
            topic_counts = await chunk_fetcher.get_topics_with_chunk_counts(msg.user_id)
            topics_to_compile = [
                tc.topic
                for tc in topic_counts
                if tc.file_count >= self._config.wiki_auto_trigger_threshold
            ]
            log.info(
                "wiki_handler.topics_discovered",
                topic_count=len(topics_to_compile),
            )

        # Step 2: Get all existing slugs once for backlink hints.
        existing_slugs = await extractor.get_all_slugs()

        # Step 3: Track articles written per topic for CONTEXT.md rebuild.
        articles_by_topic: dict[str, list[ArticleMetadata]] = {}

        for topic in topics_to_compile:
            with tracer.start_as_current_span("wiki.compile_topic") as span:
                span.set_attribute("wiki.topic", topic)

                try:
                    # Fetch relevant chunks for this topic.
                    if msg.source_file_ids:
                        chunks = await chunk_fetcher.fetch_chunks_for_files(
                            msg.source_file_ids, msg.user_id
                        )
                    else:
                        chunks = await chunk_fetcher.fetch_chunks_for_topic(
                            topic, msg.user_id
                        )

                    if not chunks:
                        log.warning(
                            "wiki_handler.no_chunks_for_topic",
                            topic=topic,
                        )
                        continue

                    # Synthesize the article.
                    from slugify import slugify  # python-slugify

                    slug = slugify(topic)
                    synthesis = await synthesizer.synthesize_concept_article(
                        topic=topic,
                        chunks=chunks,
                        existing_article_slugs=existing_slugs,
                    )

                    # Write the .md file.
                    file_result = await writer.write_article(
                        topic=topic,
                        slug=slug,
                        wiki_type=msg.wiki_type,
                        body=synthesis.body,
                        summary=synthesis.summary,
                        backlinks=synthesis.backlinks,
                        tags=synthesis.tags,
                        source_file_ids=list({c.file_id for c in chunks}),
                    )

                    if not file_result.already_existed:
                        # Publish the new article to kms.embed for indexing.
                        await self._publish_embed_message(
                            job_id=msg.job_id,
                            user_id=msg.user_id,
                            file_result=file_result,
                            topic=topic,
                            wiki_type=msg.wiki_type,
                        )

                    # Record article metadata for CONTEXT.md rebuild.
                    from datetime import datetime, timezone

                    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    articles_by_topic.setdefault(topic, []).append(
                        ArticleMetadata(
                            slug=slug,
                            summary=synthesis.summary,
                            generated_at=now_str,
                            backlink_count=len(synthesis.backlinks),
                        )
                    )

                    log.info(
                        "wiki_handler.topic_compiled",
                        topic=topic,
                        slug=slug,
                        already_existed=file_result.already_existed,
                        template_fallback=synthesis.template_fallback,
                    )

                except (WikiChunkFetchError, WikiSynthesisError, WikiFileWriteError) as exc:
                    # Log and re-raise to let the handler decide on nack/ack.
                    log.error(
                        "wiki_handler.topic_compile_failed",
                        topic=topic,
                        code=exc.code,
                        error=exc.message,
                    )
                    raise

        # Step 4: Rebuild CONTEXT.md hierarchy if there are enough articles.
        if articles_by_topic:
            total_articles = sum(len(v) for v in articles_by_topic.values())
            if total_articles >= self._config.wiki_3layer_threshold or msg.force_recompile:
                for topic_name, articles in articles_by_topic.items():
                    await maintainer.rebuild_topic_context(topic_name, articles)
                await maintainer.rebuild_root_context(articles_by_topic)
                log.info(
                    "wiki_handler.context_rebuilt",
                    topic_count=len(articles_by_topic),
                )

    async def _run_health_check(self, msg: WikiHealthMessage) -> None:
        """
        Execute the wiki health check pipeline for a WikiHealthMessage.

        Args:
            msg: Parsed WikiHealthMessage.

        Raises:
            WikiHealthCheckError: If a critical check fails (retryable).
        """
        log = logger.bind(job_id=msg.job_id, user_id=msg.user_id)
        log.info("wiki_handler.health_pipeline_started")

        checker = WikiHealthChecker(self._config)

        async with self._db_pool.acquire() as conn:
            report = await checker.run_health_check(
                user_id=msg.user_id,
                job_id=msg.job_id,
                check_types=msg.check_types,
                db_conn=conn,
            )

        log.info(
            "wiki_handler.health_pipeline_completed",
            issue_count=report.issue_count,
            report_path=report.report_path,
        )

    async def _publish_embed_message(
        self,
        job_id: str,
        user_id: str,
        file_result: "WikiFileResult",  # noqa: F821
        topic: str,
        wiki_type: str,
    ) -> None:
        """
        Publish a WikiArticleEmbedMessage to the kms.embed queue so that
        embed-worker indexes the newly written wiki article.

        The message schema mirrors the EmbedJobMessage that embed-worker
        consumes, allowing wiki articles to be treated as first-class
        indexed content (filterable by source_metadata.wiki_source=True).

        Args:
            job_id: AMQP job ID for correlation.
            user_id: Owner of the wiki article.
            file_result: Result from WikiFileWriter.write_article().
            topic: Topic name (used to derive source_id proxy).
            wiki_type: Article type string for metadata.
        """
        import json as _json

        embed_msg = WikiArticleEmbedMessage(
            scan_job_id=job_id,
            # Use a stable UUID derived from the file path as the source_id proxy.
            # In a full implementation this would be a real kms_sources UUID.
            source_id=str(uuid.uuid5(uuid.NAMESPACE_URL, file_result.file_path)),
            user_id=user_id,
            external_id=file_result.file_path,
            file_path=file_result.file_path,
            original_filename=f"{file_result.slug}.md",
            mime_type="text/markdown",
            file_size_bytes=file_result.file_size_bytes,
            checksum_sha256=file_result.checksum_sha256,
            source_type="local",
            source_metadata={"wiki_source": True, "wiki_type": wiki_type, "topic": topic},
            is_deleted=False,
        )

        # Establish a short-lived connection for publish — the main connection
        # is used for consuming and should not be shared for publishing to avoid
        # channel contention.
        try:
            publish_conn = await aio_pika.connect_robust(self._config.rabbitmq_url)
            async with publish_conn:
                channel = await publish_conn.channel()
                await channel.default_exchange.publish(
                    aio_pika.Message(
                        body=_json.dumps(embed_msg.model_dump()).encode("utf-8"),
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    ),
                    routing_key=self._config.embed_queue,
                )
            logger.info(
                "wiki_handler.embed_published",
                job_id=job_id,
                slug=file_result.slug,
                embed_queue=self._config.embed_queue,
            )
        except Exception as exc:
            # Publish failure is non-fatal — the wiki article is written.
            # Log the error so ops can manually trigger embed if needed.
            logger.error(
                "wiki_handler.embed_publish_failed",
                job_id=job_id,
                error=str(exc),
                exc_info=True,
            )
