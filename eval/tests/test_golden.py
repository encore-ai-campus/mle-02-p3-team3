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
