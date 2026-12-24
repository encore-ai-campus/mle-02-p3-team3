from eval.compare_retrieval import (
    IDS,
    METHODS,
    gold_items,
    gold_units,
    recall,
    rule_hit,
    score,
    summarize,
    unit_of,
)
from members.search.tools.chunk_law import LawChunk


def _chunk(doc_id: str, version_id: str, paragraph: int | None = None, item: str | None = None) -> LawChunk:
    return LawChunk(
        doc_id=doc_id, version_id=version_id, law_name="법", article="제1조",
        paragraph=paragraph, item=item, text="본문", url="", observed_at="",
    )  # fmt: skip


RULE = "LAW-IMPORT_RULE-제44조의3-ALL-20260930"
CHUNKS = {
    c.doc_id: c
    for c in (
        _chunk("r1", RULE, 1, "1"),
        _chunk("r2", RULE, 1, "2"),
        _chunk("release", RULE, 2, "2"),
        _chunk("pharm", "LAW-PHARM-제2조-ALL-20261112"),
    )
}


def test_gold_comes_from_rule_ids_only():
    path = ["ING-1", "44조의3①-2", "LAW-PHARM-제2조-ALL-20261112", "ING-2", "44조의3①-2"]
    assert gold_items(path) == ["2"]
    assert gold_units(["2"]) == {"호:2", "LAW-PHARM-제2조-ALL"}


def test_release_paragraph_item_is_not_a_blocking_rule():
    assert unit_of(CHUNKS["release"]) is None
    assert recall(["release", "pharm"], gold_units(["2"]), CHUNKS, 5) == 0.5


def test_rule_hit_looks_at_highest_ranked_rule_chunks():
    assert rule_hit(["pharm", "r2", "r1"], ["2"], CHUNKS)
    assert not rule_hit(["r1", "r2"], ["2"], CHUNKS)
    assert rule_hit(["r2", "r1"], ["1", "2"], CHUNKS)
    assert not rule_hit([], ["2"], CHUNKS)


def test_recall_counts_only_top_k():
    assert recall(["pharm", "r2"], gold_units(["2"]), CHUNKS, 1) == 0.5
    assert recall(["pharm", "r2"], gold_units(["2"]), CHUNKS, 0) == 0.0


def test_no_holdout_ids_in_the_list():
    assert not {"v03", "v07", "v09", "v12", "v15", "v18", "v20"} & set(IDS)
    assert len(IDS) == len(set(IDS)) == 15


def test_recall_at_n_skips_items_without_graph_chunks():
    found, empty = score(["r2", "pharm"], ["2"], CHUNKS, 2), score(["r2", "pharm"], ["2"], CHUNKS, 0)
    assert empty["recall_at_n"] is None
    summary = summarize([{"scores": dict.fromkeys(METHODS, s)} for s in (found, empty)])
    assert summary["vector"]["recall_at_n"] == 1.0
    assert summary["vector"]["n_at_n"] == 1
    assert summary["vector"]["n"] == 2
