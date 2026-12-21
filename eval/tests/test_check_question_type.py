"""질문 유형 측정 도구를 가짜 LLM으로 확인합니다(키·네트워크 없음)."""

import json

import pytest

from eval.check_question_type import (
    DEFAULT_SET,
    INDEPENDENT_SET,
    TYPES,
    evaluate,
    format_report,
    load_set,
    main,
)


def parse_as(question_type_by_question, default="status"):
    def parse(system, question):
        return {
            "ingredients": [], "products": [], "time": {"type": "none", "text": ""},
            "question_type": question_type_by_question.get(question, default),
        }

    return parse


def test_the_shipped_sentence_set_is_valid_and_covers_every_type():
    rows = load_set()

    assert {r["question_type"] for r in rows} == set(TYPES)
    assert len({r["question"] for r in rows}) == len(rows)
    assert DEFAULT_SET.exists()


def test_independent_set_is_valid_and_distinct_from_the_implementer_set():
    """구현자가 아닌 사람이 쓴 문장 파일의 형식만 봅니다(문장 내용은 시험에서 열어 보지 않습니다)."""
    independent = load_set(INDEPENDENT_SET)
    implementer = {r["question"] for r in load_set()}

    assert {r["question_type"] for r in independent} == set(TYPES)
    assert len(independent) >= 30
    assert not {r["question"] for r in independent} & implementer


def test_set_rejects_unknown_types_and_duplicate_ids(tmp_path):
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({"id": "a", "question": "q", "question_type": "chat"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="알 수 없는"):
        load_set(bad)

    dup = tmp_path / "dup.jsonl"
    line = json.dumps({"id": "a", "question": "q", "question_type": "law"}) + "\n"
    dup.write_text(line + line, encoding="utf-8")
    with pytest.raises(ValueError, match="겹칩니다"):
        load_set(dup)


def test_evaluate_counts_accuracy_confusions_and_decisions_read_as_law():
    rows = [
        {"id": "a", "question": "A", "question_type": "status"},
        {"id": "b", "question": "B", "question_type": "basis"},
        {"id": "c", "question": "C", "question_type": "law"},
    ]

    report = evaluate(rows, parse_as({"B": "law", "C": "law"}), repeat=2)

    assert report["accuracy"] == pytest.approx(4 / 6)
    assert report["all_repeats_correct"] == 2
    assert report["decision_as_law"] == 2  # basis 문장을 law로 본 2회
    assert report["confusion"] == {"basis->law": 2}
    assert report["by_type"]["law"] == {"n": 2, "correct": 2}
    assert [m["id"] for m in report["misses"]] == ["b"]
    assert "정확도 66.7%" in format_report(report)


def test_a_failing_model_is_counted_as_failed_not_as_a_type():
    def broken(system, question):
        raise RuntimeError("no key")

    report = evaluate([{"id": "a", "question": "A", "question_type": "status"}], broken)

    assert report["failed"] == 1
    assert report["accuracy"] == 0.0
    assert report["confusion"] == {"status->failed": 1}


def test_main_writes_the_report(tmp_path, capsys):
    out = tmp_path / "r.json"

    assert main(["--repeat", "1", "--out", str(out)], parse=parse_as({})) == 0

    assert json.loads(out.read_text(encoding="utf-8"))["sentences"] == len(load_set())
    assert "리포트:" in capsys.readouterr().out
