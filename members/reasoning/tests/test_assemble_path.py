from datetime import date
from pathlib import Path

import pytest

from members.reasoning.tools.assemble_path import assemble_path
from members.verify.agent import load_state
from shared.contracts.schemas import Evidence

FIXTURE = Path(__file__).resolve().parents[3] / "shared/data/fixtures/state_after_search.json"


@pytest.fixture
def retrieval():
    return load_state(FIXTURE)["retrieval"]


def test_assembles_fixture_in_path_order_with_associated_notice(retrieval):
    result = assemble_path(retrieval, date(2026, 12, 14))

    assert len(result) == 1
    assert result[0].complete
    assert [item.evidence_id for item in result[0].evidence] == [
        *retrieval.paths[0].node_ids,
        retrieval.paths[0].edge.notice_doc_id,
    ]


def test_missing_evidence_and_edge_are_reported(retrieval):
    path = retrieval.paths[0].model_copy(update={"node_ids": ["missing"], "edge": None})
    result = assemble_path(retrieval.model_copy(update={"paths": [path]}), date(2026, 12, 14))[0]

    assert not result.complete
    assert result.evidence == []
    assert "지정 관계가 없습니다" in result.issues
    assert "검색 결과에 근거가 없습니다: missing" in result.issues


def test_notice_is_matched_per_path(retrieval):
    path = retrieval.paths[0]
    other_notice = Evidence(evidence_id="notice-other", source="notice", text="다른 공고")
    other_edge = path.edge.model_copy(update={"notice_doc_id": other_notice.evidence_id})
    other_path = path.model_copy(update={"edge": other_edge})
    retrieval = retrieval.model_copy(update={
        "paths": [path, other_path],
        "chunks": [*retrieval.chunks, other_notice],
    })

    first, second = assemble_path(retrieval, date(2026, 12, 14))

    assert first.complete and second.complete
    assert first.evidence[-1].evidence_id == path.edge.notice_doc_id
    assert second.evidence[-1].evidence_id == "notice-other"
    assert "notice-other" not in {item.evidence_id for item in first.evidence}


def test_unrelated_notice_in_path_is_rejected(retrieval):
    path = retrieval.paths[0]
    other = Evidence(evidence_id="notice-other", source="notice", text="다른 공고")
    path = path.model_copy(update={"node_ids": [*path.node_ids, other.evidence_id]})
    retrieval = retrieval.model_copy(update={"paths": [path], "chunks": [*retrieval.chunks, other]})

    result = assemble_path(retrieval, date(2026, 12, 14))[0]

    assert not result.complete
    assert other.evidence_id not in {item.evidence_id for item in result.evidence}


def test_missing_optional_notice_id_is_reported(retrieval):
    path = retrieval.paths[0]
    edge = path.edge.model_copy(update={"notice_doc_id": None})
    retrieval = retrieval.model_copy(update={"paths": [path.model_copy(update={"edge": edge})]})

    result = assemble_path(retrieval, date(2026, 12, 14))[0]

    assert result.complete
    assert "지정 공고 ID를 확인할 수 없습니다" in result.warnings


def test_missing_law_evidence_is_incomplete(retrieval):
    path = retrieval.paths[0]
    path = path.model_copy(update={"node_ids": path.node_ids[:3]})
    result = assemble_path(retrieval.model_copy(update={"paths": [path]}), date(2026, 12, 14))[0]

    assert not result.complete
    assert "기준일에 적용되는 법령 근거가 없습니다" in result.issues


@pytest.mark.parametrize("start,end", [
    (date(2026, 12, 15), None),
    (date(2020, 1, 1), date(2026, 12, 14)),
    (None, None),
])
def test_unavailable_law_version_is_reported(retrieval, start, end):
    article_id = "LAW-S01-0002-00-20240101"
    nodes = [
        node.model_copy(update={"effective_date": start, "effective_to": end})
        if node.evidence_id == article_id else node
        for node in retrieval.nodes
    ]
    result = assemble_path(retrieval.model_copy(update={"nodes": nodes}), date(2026, 12, 14))[0]

    assert not result.complete
    assert article_id not in {item.evidence_id for item in result.evidence}


def test_conflicting_evidence_id_is_rejected(retrieval):
    duplicate = retrieval.nodes[0].model_copy(update={"text": "다른 근거"})
    retrieval = retrieval.model_copy(update={"nodes": [*retrieval.nodes, duplicate]})

    with pytest.raises(ValueError, match="서로 다른 내용"):
        assemble_path(retrieval, date(2026, 12, 14))
