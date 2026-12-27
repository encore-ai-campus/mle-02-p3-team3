"""골든셋 포맷 읽기 테스트. 문항은 모두 가상 데이터입니다."""

import json
from pathlib import Path

import pytest

from eval.golden import DEFAULT_PATH, GoldenItem, GoldenSetError, load_golden

SAMPLE = Path(__file__).parent / "fixtures" / "golden_sample.jsonl"


def _write(tmp_path, *lines) -> Path:
    path = tmp_path / "golden.jsonl"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _row(**changes) -> str:
    row = {"question": "q", "ground_truth": "a", "expected_status": "BLOCKED", "expected_path": []}
    return json.dumps(row | changes, ensure_ascii=False)


def test_sample_loads_and_skips_blank_lines():
    items = load_golden(SAMPLE)

    assert [i.id for i in items] == ["t1", "t2", "t3"]
    assert items[1].expected_reasons == ["R3"]


def test_empty_file_is_an_empty_list(tmp_path):
    assert load_golden(_write(tmp_path)) == []


def test_all_bad_lines_are_reported_together_with_line_numbers(tmp_path):
    path = _write(tmp_path, _row(), "{깨진 줄", _row(expected_status="RETRY"), _row(extra_col=1))

    with pytest.raises(GoldenSetError) as error:
        load_golden(path)

    message = str(error.value)
    assert "2줄" in message and "3줄" in message and "4줄" in message
    assert "1줄" not in message


def test_reasons_are_only_for_hold_items(tmp_path):
    with pytest.raises(GoldenSetError, match="HOLD일 때만"):
        load_golden(_write(tmp_path, _row(expected_status="BLOCKED", expected_reasons=["R1"])))
    assert GoldenItem.model_validate_json(_row(expected_status="HOLD", expected_reasons=["R1"]))


def test_unknown_reason_code_and_duplicate_id_are_rejected(tmp_path):
    with pytest.raises(GoldenSetError):
        load_golden(_write(tmp_path, _row(expected_status="HOLD", expected_reasons=["R9"])))
    with pytest.raises(GoldenSetError, match="중복"):
        load_golden(_write(tmp_path, _row(id="a"), _row(id="a")))


def test_shared_golden_set_loads_and_covers_core_types():
    items = load_golden(DEFAULT_PATH)

    assert len(items) >= 10
    assert {i.expected_status for i in items} == {"BLOCKED", "NOT_LISTED", "HOLD", "REFUSED"}
    # 시점 문항은 기준일이 있어야 정답이 정해집니다
    assert all(i.as_of is not None for i in items if i.qtype == "temporal")


def test_answered_is_a_valid_expected_status(tmp_path):
    items = load_golden(_write(tmp_path, _row(expected_status="ANSWERED")))

    assert items[0].expected_status == "ANSWERED"


def test_retry_is_still_not_a_valid_expected_status(tmp_path):
    with pytest.raises(GoldenSetError):
        load_golden(_write(tmp_path, _row(expected_status="RETRY")))


def test_source_and_holdout_are_optional_columns(tmp_path):
    plain, marked = load_golden(_write(tmp_path, _row(), _row(source="ING-000246@2024-08-23", holdout=True)))

    assert plain.source is None and plain.holdout is False
    assert marked.source == "ING-000246@2024-08-23" and marked.holdout is True


NEW_SETS = Path(__file__).resolve().parents[1] / "sets"


def test_verify_new_questions_load_with_the_agreed_mix():
    items = load_golden(NEW_SETS / "verify_new20.jsonl")

    assert len(items) == 20
    kinds = {k: sum(1 for i in items if i.qtype in group) for k, group in
             {"근거": {"basis"}, "시점": {"temporal", "period"}, "안전": {"refuse"}}.items()}
    assert kinds == {"근거": 10, "시점": 6, "안전": 4}
    assert 6 <= sum(i.holdout for i in items) <= 8  # 약 20/60 = 인당 7개 안팎
    assert all(i.source for i in items)


def test_verify_new_questions_do_not_repeat_the_existing_golden_questions():
    old = {i.question for i in load_golden(DEFAULT_PATH)}
    new = [i.question for i in load_golden(NEW_SETS / "verify_new20.jsonl")]

    assert not old & set(new) and len(set(new)) == len(new)


DRAFT_100 = Path(__file__).resolve().parents[1] / "drafts" / "golden100_dev_claude_codex.jsonl"


def test_draft_100_keeps_the_answers_of_the_shared_golden_set():
    """팀 골든셋 16문항이 초안에도 들어 있어, 한쪽만 고치면 여기서 알립니다."""
    draft = {i.id: i for i in load_golden(DRAFT_100)}

    assert len(draft) == 100
    for item in load_golden(DEFAULT_PATH):
        same = draft[item.id]
        assert (same.question, same.ground_truth, same.expected_status, same.as_of, same.expected_path) == (
            item.question, item.ground_truth, item.expected_status, item.as_of, item.expected_path,
        )
        # 팀 골든셋에 보류 사유가 없는 문항은 초안에만 적혀 있을 수 있습니다.
        assert not item.expected_reasons or same.expected_reasons == item.expected_reasons
