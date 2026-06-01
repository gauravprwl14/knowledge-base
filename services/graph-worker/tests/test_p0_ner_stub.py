"""
Phase 0 — RED test documenting P0-2: graph-worker NER returns hardcoded fake
entities regardless of input text.

STATUS: ❌ EXPECTED TO FAIL until Phase 1 Task 1.2 is complete.

Root cause: `_extract_entities_stub()` in graph_handler.py (lines 89-116) always
returns [Entity("Example Corp", "ORG"), Entity("Alice Smith", "PERSON")] regardless
of the input text. This means the knowledge graph contains only fake entities and
has no real signal about document content.

Additionally, `worker.py:75` registers `GraphHandler` (which uses the stub), not
`GraphJobHandler` (which uses the real `EntityExtractor` with spaCy).

Fix (Phase 1 Task 1.2):
  - Replace `_extract_entities_stub` with a real spaCy NER call
  - OR: switch worker.py to use `GraphJobHandler` (which already uses EntityExtractor)
  - Ensure spaCy model `en_core_web_sm` is in the Dockerfile
  - Regression test: this file must go GREEN after the fix

These tests serve as the acceptance criteria for Phase 1 Task 1.2.
"""

import pytest

from app.handlers.graph_handler import _extract_entities_stub, Entity


# ---------------------------------------------------------------------------
# P0-2 Regression tests — these FAIL until Phase 1 Task 1.2 is done
# ---------------------------------------------------------------------------


class TestP0NerStubAlwaysReturnsFakeEntities:
    """Documents that _extract_entities_stub ignores input and returns fake entities."""

    def test_returns_real_person_from_input_text(self):
        """FAIL EXPECTED: NER should extract 'Barack Obama' from input text.

        The stub ignores the input and always returns 'Alice Smith'. After the fix,
        real NER should extract the actual person name from the text.
        """
        text = "Barack Obama visited Google headquarters in Mountain View."
        entities = _extract_entities_stub(text)

        entity_names = [e.name for e in entities]

        # ❌ FAILS — stub returns "Alice Smith", not "Barack Obama"
        assert "Barack Obama" in entity_names, (
            f"P0-2 STUB: expected 'Barack Obama' in entities, got {entity_names}. "
            "Fix: replace stub with real spaCy NER call in Phase 1 Task 1.2."
        )

    def test_returns_real_org_from_input_text(self):
        """FAIL EXPECTED: NER should extract 'Google' not 'Example Corp'."""
        text = "The CEO of Google announced new AI features at the annual keynote."
        entities = _extract_entities_stub(text)

        entity_names = [e.name for e in entities]

        # ❌ FAILS — stub returns "Example Corp", not "Google"
        assert "Google" in entity_names, (
            f"P0-2 STUB: expected 'Google' in entities, got {entity_names}. "
            "Fix: replace stub with real spaCy NER call."
        )

    def test_returns_empty_for_text_with_no_entities(self):
        """FAIL EXPECTED: text with no named entities should yield empty list."""
        text = "The sky is blue and the grass is green."
        entities = _extract_entities_stub(text)

        # ❌ FAILS — stub always returns 2 fake entities
        assert len(entities) == 0, (
            f"P0-2 STUB: text with no named entities returned {len(entities)} entities: "
            f"{[e.name for e in entities]}. Stub ignores input text entirely."
        )

    def test_entity_types_match_spacy_labels(self):
        """FAIL EXPECTED: entity types should come from actual NER, not hardcoded values."""
        text = "Elon Musk founded SpaceX in 2002 in Hawthorne, California."
        entities = _extract_entities_stub(text)

        entity_dict = {e.name: e.type for e in entities}
        supported_types = {"PERSON", "ORG", "GPE", "EVENT", "PRODUCT"}

        # ❌ FAILS — stub returns hardcoded names, not Elon Musk / SpaceX / Hawthorne
        assert "Elon Musk" in entity_dict, (
            f"P0-2 STUB: 'Elon Musk' (PERSON) not found in {list(entity_dict.keys())}"
        )
        assert entity_dict.get("Elon Musk") == "PERSON", (
            "P0-2 STUB: 'Elon Musk' should be type PERSON"
        )
        assert "SpaceX" in entity_dict, (
            f"P0-2 STUB: 'SpaceX' (ORG) not found in {list(entity_dict.keys())}"
        )


# ---------------------------------------------------------------------------
# Documents current stubbed behavior — PASSES now, documents the problem
# ---------------------------------------------------------------------------


class TestP0NerStubCurrentBehavior:
    """These tests PASS right now and document the broken stub behavior.

    After Phase 1 Task 1.2, the stub is replaced and these tests should be
    removed (they describe wrong behavior, not correct behavior).
    """

    def test_stub_always_returns_example_corp(self):
        """Documents: stub always returns 'Example Corp' regardless of input."""
        text = "A completely different text about astronauts on Mars."
        entities = _extract_entities_stub(text)
        entity_names = [e.name for e in entities]

        # ✅ PASSES now — documents the broken behavior
        assert "Example Corp" in entity_names, (
            "Stub behavior changed — update this test if stub was intentionally removed."
        )

    def test_stub_always_returns_alice_smith(self):
        """Documents: stub always returns 'Alice Smith' regardless of input."""
        text = "John F. Kennedy was the 35th president of the United States."
        entities = _extract_entities_stub(text)
        entity_names = [e.name for e in entities]

        # ✅ PASSES now — documents the broken behavior
        assert "Alice Smith" in entity_names, (
            "Stub behavior changed — update this test if stub was intentionally removed."
        )

    def test_stub_always_returns_exactly_two_entities(self):
        """Documents: stub always returns exactly 2 entities."""
        for text in [
            "",
            "Hello world.",
            "Apple Inc, Microsoft, Google, Amazon, Meta, Netflix are all tech companies.",
        ]:
            entities = _extract_entities_stub(text)
            # ✅ PASSES now
            assert len(entities) == 2, (
                f"Stub returned {len(entities)} entities for input: '{text[:50]}'"
            )


# ---------------------------------------------------------------------------
# Worker registration test — verifies GraphHandler (stub) is the active handler
# ---------------------------------------------------------------------------


class TestP0WorkerUsesStubHandler:
    """Documents that worker.py registers GraphHandler (stub), not GraphJobHandler."""

    def test_worker_imports_graph_handler_not_job_handler(self):
        """FAIL EXPECTED: worker should register GraphJobHandler with real NER.

        Currently worker.py:75 does:
            handler = GraphHandler(channel, db_pool, neo4j_driver)

        It should use GraphJobHandler which uses EntityExtractor (real spaCy).
        This test documents that the wrong handler is active.
        """
        from pathlib import Path

        # Read worker.py source directly to avoid import chain issues
        worker_source = (
            Path(__file__).parent.parent / "app" / "worker.py"
        ).read_text()

        # ❌ FAILS because worker.py uses GraphHandler (stub), not GraphJobHandler
        assert "GraphJobHandler" in worker_source, (
            "P0-2: worker.py uses GraphHandler (stub NER) instead of "
            "GraphJobHandler (real EntityExtractor with spaCy). "
            "Fix: update worker.py to import and use GraphJobHandler."
        )
