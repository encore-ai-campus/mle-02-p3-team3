from datetime import date
from pathlib import Path

from integration.supervisor import build_graph, initial_state
from members.reasoning.agent import reasoning_node
from members.verify.agent import gate1_node, gate2_node, load_state
from shared.answer import compose_answer
from shared.contracts.schemas import Draft

FIXTURE = Path(__file__).resolve().parents[3] / "shared/data/fixtures/state_after_search.json"


def test_fixture_produces_claims_and_passes_real_gate2():
    state = load_state(FIXTURE)

    result = reasoning_node(state)
    draft = result["draft"]

    assert set(result) == {"draft"}
    assert draft.claims
    assert all(claim.kind != "other" for claim in draft.claims)
    assert draft.answer == compose_answer(draft.claims)
    assert all(set(claim.evidence_ids) <= state["retrieval"].evidence_ids() for claim in draft.claims)
    state.update(result)
    assert gate2_node(state)["verdict"].status == "BLOCKED"


def test_serialized_state_is_supported():
    state = load_state(FIXTURE)
    state["retrieval"] = state["retrieval"].model_dump(mode="json")
    state["as_of"] = "2026-12-14"

    draft = reasoning_node(state)["draft"]

    assert draft.as_of_used == date(2026, 12, 14)
    assert draft.claims


def test_incomplete_evidence_produces_empty_draft_for_verification():
    state = load_state(FIXTURE)
    retrieval = state["retrieval"]
    state["retrieval"] = retrieval.model_copy(update={"chunks": []})

    state.update(reasoning_node(state))

    assert state["draft"] == Draft(answer="", claims=[], evidence_path=[], as_of_used=state["as_of"])
    verdict = gate2_node(state)["verdict"]
    assert verdict.status == "RETRY"
    assert "R5" in verdict.hold_reasons


def test_expired_designation_produces_revoked_status():
    state = load_state(FIXTURE)
    retrieval = state["retrieval"]
    path = retrieval.paths[0]
    edge = path.edge.model_copy(update={"valid_to": date(2025, 1, 1)})
    state["retrieval"] = retrieval.model_copy(update={"paths": [path.model_copy(update={"edge": edge})]})

    state.update(reasoning_node(state))

    assert "해제되었습니다" in state["draft"].answer
    assert gate2_node(state)["verdict"].status == "NOT_LISTED"


def test_supervisor_runs_real_reasoning_and_verification_with_fixture_search():
    fixture = load_state(FIXTURE)
    graph = build_graph({
        "search": lambda state: {"retrieval": fixture["retrieval"]},
        "gate1": gate1_node,
        "reasoning": reasoning_node,
        "gate2": gate2_node,
    })

    result = graph.invoke(initial_state(fixture["question"], fixture["as_of"]))

    assert result["verdict"].status == "BLOCKED"
    assert result["draft"].claims


def test_incomplete_path_retries_once_then_holds():
    fixture = load_state(FIXTURE)
    retrieval = fixture["retrieval"].model_copy(update={"chunks": []})
    graph = build_graph({
        "search": lambda state: {"retrieval": retrieval},
        "gate1": gate1_node,
        "reasoning": reasoning_node,
        "gate2": gate2_node,
    })

    result = graph.invoke(initial_state(fixture["question"], fixture["as_of"]))

    assert result["rewrites"] == 1
    assert result["verdict"].status == "HOLD"
    assert "R5" in result["verdict"].hold_reasons
