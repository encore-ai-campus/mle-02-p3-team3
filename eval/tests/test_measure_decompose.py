from eval.measure_decompose import (
    covers_parts,
    fake_complete,
    load_set,
    run,
    score,
    summarize,
)


def test_dev_set_is_balanced_and_well_formed():
    items = load_set()
    assert len({i["id"] for i in items}) == len(items) == 24
    assert sum(i["expect"] == "split" for i in items) == sum(i["expect"] == "single" for i in items) == 12
    assert all(len(i["covers"]) in (2, 3) for i in items if i["expect"] == "split")


def test_covers_need_distinct_parts_and_ignore_order():
    covers = [["에보디아민"], ["실데나필"]]
    assert covers_parts(["실데나필은 차단인가요?", "에보디아민은 차단인가요?"], covers)
    assert not covers_parts(["에보디아민과 실데나필은 차단인가요?", "해제 기준은?"], covers)
    assert covers_parts(["석류피는 5월 1일 기준 차단?", "석류씨는 5월 1일 기준 차단?"], [["석류피", "5월 1일"], ["석류씨", "5월 1일"]])


def test_score_marks_over_split_and_missed_split():
    split = {"id": "s", "expect": "split", "covers": [["가나"], ["다라"]]}
    single = {"id": "n", "expect": "single"}
    assert score(single, ["하나"], None)["ok"]
    assert not score(single, ["하나둘", "셋넷다"], None)["ok"]
    assert not score(split, ["가나다라"], None)["ok"]


def test_fake_run_and_summary_work_without_any_llm_call():
    items = load_set()
    results = run(items, fake_complete, repeat=1)
    summary = summarize(results)
    assert len(results) == 24
    assert summary["single_ok"].endswith("/12")
