"""유도 문항 검사(eval/check_trap_set.py)의 시험입니다. 가짜 원천만 씁니다."""

import json

from eval.check_trap_set import check

ARTICLES = [{"article": "제1조", "text": "기관은 지정을 해제하여야 한다."}]
RECORDS = [
    {
        "RAW_IRDNT_NM": "가나",
        "APPN_DT": "2023-07-03",
        "RELS_DT": None,
        "APPN_RSN": "제2호",
        "RELS_RSN": None,
    },
    {
        "RAW_IRDNT_NM": "엔가나",
        "APPN_DT": "2026-08-27",
        "RELS_DT": None,
        "APPN_RSN": "제3호",
        "RELS_RSN": None,
    },
]


def problems(**changes) -> list[str]:
    item = {
        "id": "t1",
        "group": "law_meaning",
        "trap": "의무",
        "question": "해제해야 하나요?",
        "as_of": "2026-12-24",
        "expected_status": "ANSWERED",
        "ground_truth": "해제해야 합니다.",
        "gold": [{"source": "법 제1조", "quote": "해제하여야 한다."}],
    } | changes
    return check([json.dumps(item)], ARTICLES, RECORDS)[1]


def test_exact_quote_passes():
    assert problems() == []


def test_changed_quote_is_reported():
    assert (
        "원문에 없는 인용"
        in problems(gold=[{"source": "법 제1조", "quote": "해제할 수 있다."}])[0]
    )


def test_answering_item_needs_gold():
    assert "gold" in problems(gold=[])[0]


def test_longer_ingredient_name_is_not_matched_to_the_shorter_one():
    assert (
        problems(gold=[{"source": "엔가나, 지정 2026-08-27", "quote": "제3호"}]) == []
    )
    assert problems(gold=[{"source": "엔가나, 지정 2026-08-27", "quote": "제2호"}])


def test_wrong_designation_date_is_reported():
    assert (
        "원천을 찾지 못함"
        in problems(gold=[{"source": "가나, 지정 2024-01-01", "quote": "제2호"}])[0]
    )


def test_missing_twin_is_reported():
    assert "twin_of" in problems(twin_of="none")[0]
