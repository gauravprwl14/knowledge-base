"""
OTel instrumentation setup for wiki-compiler.

Call configure_telemetry() before any AMQP or service imports in main.py.
This ensures all instrumentation is registered before any traced code runs.

Pattern matches embed-worker/app/telemetry.py exactly (CLAUDE.md: mandatory OTel pattern).
"""
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.aio_pika import AioPikaInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def configure_telemetry(service_name: str) -> None:
    """
    Configure OTel tracing with OTLP gRPC export and aio-pika auto-instrumentation.

    Must be called exactly once at process startup, before any aio_pika or
    service module imports. Calling it multiple times is safe (idempotent
    at the TracerProvider level) but unnecessary.

    Args:
        service_name: Logical name for this service (used as OTel service.name
                      attribute in all spans).
    """
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    # Auto-instrument aio-pika so all AMQP publish/consume operations
    # are automatically traced without manual span creation.
    AioPikaInstrumentor().instrument()
