import json
from pathlib import Path

import pytest

from members.search.tools.multi_hop import multi_hop_paths
from shared.contracts.schemas import Evidence, RetrievalResult

FIXTURES = Path(__file__).parent / "fixtures"


def _retrieval(entities=None):
    return RetrievalResult(
        entities=entities or ["ING-000200"],
        match_tier=1,
        chunks=[],
        nodes=[],
        paths=[],
    )


def _graph_rows():
    return json.loads((FIXTURES / "multi_hop_rows.json").read_text(encoding="utf-8"))


def test_multi_hop_paths_maps_requested_ingredient_rows_into_retrieval_result():
    result = multi_hop_paths(_retrieval(), _graph_rows())

    assert result.entities == ["ING-000200"]
    assert len(result.paths) == 1
    assert result.paths[0].edge.ingredient_id == "ING-000200"
    assert result.paths[0].node_ids == [
        "ING-000200",
        "44조의3①-2",
        "LAW-IMPORT_ACT-제25조의3-ALL-20261008",
        "DOC-MOLEG-law-001",
    ]
    assert {item.evidence_id for item in result.nodes} == {
        "ING-000200",
        "44조의3①-2",
        "LAW-IMPORT_ACT-제25조의3-ALL-20261008",
    }
    assert [item.evidence_id for item in result.chunks] == ["DOC-MOLEG-law-001"]


def test_multi_hop_paths_does_not_promote_unrequested_pending_ingredient():
    result = multi_hop_paths(_retrieval(), _graph_rows())

    assert "ING-000001" not in result.entities
    assert all(path.edge.ingredient_id != "ING-000001" for path in result.paths)
    assert all(item.evidence_id != "ING-000001" for item in result.nodes)


def test_multi_hop_paths_rejects_conflicting_evidence_ids():
    rows = _graph_rows()[:1]
    rows[0]["nodes"].append(
        {
            "evidence_id": "ING-000200",
            "source": "block_ingredient",
            "text": "충돌하는 성분 근거",
            "node_id": "ING-000200",
        }
    )

    with pytest.raises(ValueError, match="서로 다른 내용"):
        multi_hop_paths(_retrieval(), rows)


def test_multi_hop_paths_rejects_path_for_different_ingredient():
    rows = _graph_rows()[:1]
    rows[0]["paths"][0]["edge"]["ingredient_id"] = "ING-000001"

    with pytest.raises(ValueError, match="row ingredient_id"):
        multi_hop_paths(_retrieval(), rows)


def test_multi_hop_paths_preserves_existing_search_evidence():
    existing = Evidence(
        evidence_id="ING-000200",
        source="block_ingredient",
        text="에보디아민; 목록 상태 Y; 지정일 2026-02-05",
        node_id="ING-000200",
    )
    retrieval = _retrieval().model_copy(update={"nodes": [existing]})

    result = multi_hop_paths(retrieval, _graph_rows()[:1])

    assert [item.evidence_id for item in result.nodes].count("ING-000200") == 1
    assert result.nodes[0] == existing


@pytest.mark.parametrize(
    "bad_id", [None, "", "ING-12", "ING-000200x", "ing-000200", 200, "ING-٠٠٠٢٠٠"]
)
def test_multi_hop_paths_rejects_malformed_ingredient_id(bad_id):
    rows = _graph_rows()[:1]
    rows[0]["ingredient_id"] = bad_id

    with pytest.raises(ValueError, match="ingredient_id"):
        multi_hop_paths(_retrieval(), rows)


@pytest.mark.parametrize("field", ["ingredient_id", "paths", "nodes", "chunks"])
def test_multi_hop_paths_rejects_row_missing_required_field(field):
    rows = _graph_rows()[:1]
    del rows[0][field]

    with pytest.raises(ValueError, match="필수 필드"):
        multi_hop_paths(_retrieval(), rows)


def test_multi_hop_paths_accepts_empty_query_result():
    result = multi_hop_paths(_retrieval(), [])

    assert result.paths == [] and result.nodes == [] and result.chunks == []


def test_multi_hop_paths_rejects_released_by_path():
    rows = _graph_rows()[:1]
    rows[0]["paths"][0]["edge"]["relation"] = "RELEASED_BY"

    with pytest.raises(ValueError, match="BLOCKED_BY"):
        multi_hop_paths(_retrieval(), rows)


@pytest.mark.parametrize("field", ["paths", "nodes", "chunks"])
@pytest.mark.parametrize("bad_value", [None, "x", {}])
def test_multi_hop_paths_rejects_non_list_field_values(field, bad_value):
    rows = _graph_rows()[:1]
    rows[0][field] = bad_value

    with pytest.raises(ValueError, match="리스트"):
        multi_hop_paths(_retrieval(), rows)


@pytest.mark.parametrize("field", ["nodes", "chunks"])
def test_multi_hop_paths_rejects_conflicting_existing_evidence(field):
    first = Evidence(evidence_id="E-1", source="law_article", text="가", node_id="E-1")
    second = Evidence(evidence_id="E-1", source="law_article", text="나", node_id="E-1")
    retrieval = _retrieval().model_copy(update={field: [first, second]})

    with pytest.raises(ValueError, match="서로 다른 내용"):
        multi_hop_paths(retrieval, _graph_rows()[:1])
