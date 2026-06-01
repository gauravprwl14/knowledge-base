"""
Test configuration for graph-worker.

Sets required environment variables and mocks unavailable native dependencies
(neo4j driver) so tests run without Docker infrastructure.
"""

import os
import sys
from unittest.mock import MagicMock

# ---------------------------------------------------------------------------
# Required env vars — must be set before any app module import
# ---------------------------------------------------------------------------
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/test_kms")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
os.environ.setdefault("NEO4J_URI", "bolt://localhost:7687")
os.environ.setdefault("NEO4J_USER", "neo4j")
os.environ.setdefault("NEO4J_PASSWORD", "password")

# ---------------------------------------------------------------------------
# Mock neo4j driver if not installed
# Allows tests to run locally without the neo4j Python package.
# In Docker / CI the real package is available from requirements.txt.
# ---------------------------------------------------------------------------
if "neo4j" not in sys.modules:
    _neo4j_mock = MagicMock()
    _neo4j_mock.AsyncDriver = type("AsyncDriver", (), {})
    sys.modules["neo4j"] = _neo4j_mock
    sys.modules["neo4j.exceptions"] = MagicMock()
    sys.modules["neo4j.graph"] = MagicMock()
