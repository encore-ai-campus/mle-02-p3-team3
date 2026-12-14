import json
from pathlib import Path

from shared.contracts.schemas import Draft, RetrievalResult

FIXTURES = Path(__file__).parents[1] / "shared" / "data" / "fixtures"


def test_search_fixture_matches_retrieval_contract():
    state = json.loads((FIXTURES / "state_after_search.json").read_text(encoding="utf-8"))

    retrieval = RetrievalResult.model_validate(state["retrieval"])

    assert len(retrieval.entities) == 2
    assert any(chunk.source == "notice" for chunk in retrieval.chunks)


def test_reasoning_fixture_matches_draft_contract():
    state = json.loads((FIXTURES / "state_after_reasoning.json").read_text(encoding="utf-8"))

    draft = Draft.model_validate(state["draft"])

    assert draft.evidence_path[0].source == "block_product"
    assert draft.as_of_used.isoformat() == "2026-12-14"
