"""가짜 경로 래퍼: 진짜 검색이 확정한 성분에만 경로를 덧붙이는지 확인합니다."""

from datetime import date

from eval.fake_paths import FAKE_PATHS, LAW_ID, with_fake_paths
from shared.contracts.schemas import Evidence, RetrievalResult


def _search(entities: list[str]):
    def node(state):
        nodes = [Evidence(evidence_id=i, source="block_ingredient", text=i, node_id=i) for i in entities]
        return {"retrieval": RetrievalResult(entities=entities, match_tier=1, chunks=[], nodes=nodes, paths=[])}

    return node


def test_adds_path_rule_and_law_for_a_confirmed_ingredient():
    retrieval = with_fake_paths(_search(["ING-000200"]))({"question": "q"})["retrieval"]

    (path,) = retrieval.paths
    assert path.node_ids == ["ING-000200", "44조의3①-2", LAW_ID]
    assert path.edge.valid_from == date(2026, 2, 5)
    ids = {e.evidence_id for e in retrieval.nodes}
    assert {"ING-000200", "44조의3①-2", LAW_ID} <= ids


def test_released_ingredient_carries_its_release_date():
    retrieval = with_fake_paths(_search(["ING-000092"]))({"question": "q"})["retrieval"]

    assert retrieval.paths[0].edge.rule_id == "44조의3①-3"
    assert retrieval.paths[0].edge.valid_to == date(2024, 4, 15)


def test_leaves_unconfirmed_questions_without_paths():
    retrieval = with_fake_paths(_search([]))({"question": "q"})["retrieval"]

    assert retrieval.paths == []


def test_does_not_touch_ingredients_missing_from_the_table():
    retrieval = with_fake_paths(_search(["ING-999999"]))({"question": "q"})["retrieval"]

    assert retrieval.paths == []
    assert {e.evidence_id for e in retrieval.nodes} == {"ING-999999"}


def test_table_covers_the_four_reviewed_ingredients():
    assert set(FAKE_PATHS) == {"ING-000200", "ING-000164", "ING-000163", "ING-000092"}
