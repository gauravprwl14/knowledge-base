"""
Test configuration for dedup-worker.

Sets required environment variables before any module-level Settings
instantiation occurs (settings.database_url is a required Field with no default).

These are test-only values — they satisfy pydantic-settings validation but
never connect to a real service during unit tests.
"""

import os

# Must be set before any app module is imported.
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/test_kms")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("KMS_API_URL", "http://kms-api:8000")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
