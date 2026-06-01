"""
Typed error hierarchy for wiki-compiler.

All errors must:
- Have a KBWKI error code (Wiki module error codes)
- Declare whether they are retryable (nack requeue=False → DLX → retry queue)
  or terminal (reject → DLX, not requeued)
- Include a human-readable message safe to surface in logs

Usage:
    raise WikiSynthesisError("LLM timed out after 120s", retryable=True)
    raise WikiFileWriteError("Output directory not writable: /wiki")
"""


class KMSWikiError(Exception):
    """
    Base class for all wiki-compiler errors.

    All typed wiki errors must subclass this. The `retryable` flag
    controls whether the AMQP handler issues nack(requeue=False)
    (which routes to DLX → retry queue) or reject() for permanent failures.

    Args:
        message: Human-readable error description (logged, not surfaced to users).
        code: KBWKI error code string (e.g. 'KBWKI0001').
        retryable: True → nack to DLX retry queue. False → reject permanently.
    """

    def __init__(self, message: str, code: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.retryable = retryable


class WikiSynthesisError(KMSWikiError):
    """
    LLM synthesis failed — either provider call error or response parse failure.

    Retryable for transient errors (timeouts, 5xx). Terminal for invalid prompts.

    Args:
        message: Description of the synthesis failure.
        retryable: True for timeouts/5xx, False for prompt/config errors.
    """

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message, code="KBWKI0001", retryable=retryable)


class WikiChunkFetchError(KMSWikiError):
    """
    PostgreSQL or Qdrant chunk retrieval failed.

    Retryable — DB/Qdrant may be temporarily unreachable.

    Args:
        message: Description of the fetch failure.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, code="KBWKI0002", retryable=True)


class WikiFileWriteError(KMSWikiError):
    """
    Writing the wiki .md file failed (permissions, disk full, etc.).

    Terminal — misconfigured output path will not fix itself on retry.

    Args:
        message: Description of the write failure.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, code="KBWKI0003", retryable=False)


class WikiHealthCheckError(KMSWikiError):
    """
    Health check analysis failed (bad wiki state or DB error).

    Retryable — transient DB errors may resolve.

    Args:
        message: Description of the health check failure.
        retryable: True for transient errors, False for config errors.
    """

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message, code="KBWKI0004", retryable=retryable)


class WikiMessageParseError(KMSWikiError):
    """
    AMQP message body could not be parsed as a valid WikiCompileMessage
    or WikiHealthMessage.

    Terminal — malformed messages should not be retried.

    Args:
        message: Description of the parse failure.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, code="KBWKI0005", retryable=False)
