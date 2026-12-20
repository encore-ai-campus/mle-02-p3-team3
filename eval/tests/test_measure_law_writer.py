"""law Writer 실측 스크립트 시험: 가짜 LLM만 씁니다(호출 0회)."""

import json

import pytest

from eval import measure_law_writer as m
from shared.graph.law import ARTICLES

# 원천(articles.json)은 gitignore라 없는 환경(CI, 새 체크아웃)에서는 건너뜁니다. members/search/tests/test_chunk_law.py와 같은 방식입니다.
pytestmark = pytest.mark.skipif(not ARTICLES.exists(), reason="원천 데이터가 없습니다")


def test_set_is_wellformed_and_gold_chunks_exist():
    items = m.load_set()
    _, keys = m.build_evidence()
    assert len(items) == len({i["id"] for i in items})
    for item in items:
        gold = m.gold_ids(item, keys)
        if item["expect"] == "answer":
            assert gold, f"{item['id']}: 정답 청크를 찾지 못했습니다"
        else:
            assert not item["gold"]


def test_context_has_gold_and_is_deterministic():
    items = {i["id"]: i for i in m.load_set()}
    evidence, keys = m.build_evidence()
    first = m.pick_context(items["l8"], evidence, keys)
    assert [c.evidence_id for c in first] == [c.evidence_id for c in m.pick_context(items["l8"], evidence, keys)]
    assert len(first) == m.MAX_CHUNKS_IN_PROMPT
    assert m.gold_ids(items["l8"], keys) & {c.evidence_id for c in first}


def test_fake_run_writes_report(tmp_path):
    out = tmp_path / "r.json"
    assert m.main(["--fake", "--repeat", "1", "--only", "l8,l2", "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["summary"]["runs"] == 2 and report["summary"]["llm_calls"] == 2
    assert not report["stopped_by_call_limit"]


def test_call_limit_stops_the_run(tmp_path):
    out = tmp_path / "r.json"
    m.main(["--fake", "--repeat", "3", "--max-calls", "2", "--only", "l8", "--out", str(out)])
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["stopped_by_call_limit"]
    assert report["summary"]["llm_calls"] <= 2


def test_grade():
    answer, none = {"expect": "answer"}, {"expect": "none"}
    assert m.grade(none, {"status": "ANSWERED", "cited": []}, set()) == "false_answer"
    assert m.grade(none, {"status": "HOLD", "cited": []}, set()) == "correct_hold"
    assert m.grade(answer, {"status": "HOLD", "cited": []}, {"a"}) == "missed_answer"
    assert m.grade(answer, {"status": "ANSWERED", "cited": ["a"]}, {"a"}) == "answered_gold"
    assert m.grade(answer, {"status": "ANSWERED", "cited": ["b"]}, {"a"}) == "answered_off_gold"
