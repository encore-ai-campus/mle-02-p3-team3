"""manifest의 과거 버전을 build_law가 만들고, 구간이 이어지지 않으면 멈추는지 확인합니다.

12/19, 12/22에 Aura에 넣은 과거 버전은 articles.json에 없어서, DB를 새로 적재하면 빠졌습니다.
"""

import json
from datetime import date

import pytest

from shared.graph import law, run_load
from shared.graph.law import ARTICLES, PAST_VERSIONS, build_law

CURRENT = "LAW-PHARM-제2조-ALL-20261001"  # conftest의 합성 입력은 모든 조문의 시행일이 20261001이다


def _entry(**changes):
    entry = {
        "work_id": "LAW-PHARM-제2조-ALL",
        "version_id": "LAW-PHARM-제2조-ALL-20230611",
        "current_id": CURRENT,
        "effective_from": "2023-06-11",
        "effective_to": "2026-10-01",
        "text": "과거 본문",
        "title": "약사법 제2조 (인용 부분)",
    }
    return {**entry, **changes}


def _manifest(tmp_path, *entries):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(list(entries), ensure_ascii=False), encoding="utf-8")
    return path


def test_without_a_manifest_only_current_versions_are_built(articles_path):
    _, vers, _ = build_law(articles_path)

    assert len(vers) == 10 and all(v.effective_to is None for v in vers)


def test_past_versions_are_added_and_close_at_the_current_start(articles_path, tmp_path):
    _, vers, based = build_law(articles_path, _manifest(tmp_path, _entry()))

    past = [v for v in vers if v.version_id.endswith("20230611")]
    assert len(vers) == 11 and len(past) == 1
    assert (past[0].effective_from, past[0].effective_to) == (date(2023, 6, 11), date(2026, 10, 1))
    assert past[0].work_id == "LAW-PHARM-제2조-ALL" and past[0].title == "약사법 제2조 (인용 부분)"
    assert past[0].text == "과거 본문"
    assert len(based) == 10  # 근거 조문 연결은 바뀌지 않는다


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"current_id": "LAW-PHARM-제2조-ALL-20990101"}, "현재 버전"),
        ({"work_id": "LAW-FOOD_SANIT-제2조-ALL", "version_id": "LAW-FOOD_SANIT-제2조-ALL-20230611"}, "현재 버전"),
        ({"effective_to": "2026-09-30"}, "이어지지 않습니다"),
        ({"effective_to": "2026-10-02"}, "이어지지 않습니다"),
        ({"effective_from": "2026-10-01"}, "이르지 않습니다"),
        ({"version_id": "LAW-PHARM-제2조-ALL-20230612"}, "만든 값과 다릅니다"),
    ],
)
def test_a_manifest_entry_that_does_not_join_the_current_version_stops_the_build(articles_path, tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        build_law(articles_path, _manifest(tmp_path, _entry(**change)))


def _second(start="2025-01-01", **changes):
    return _entry(version_id=f"LAW-PHARM-제2조-ALL-{start.replace('-', '')}", effective_from=start, **changes)


def test_a_chain_of_past_versions_is_accepted_when_each_ends_where_the_next_starts(articles_path, tmp_path):
    first = _entry(effective_to="2025-01-01")
    _, vers, _ = build_law(articles_path, _manifest(tmp_path, first, _second()))

    spans = sorted((v.effective_from, v.effective_to) for v in vers if v.work_id == "LAW-PHARM-제2조-ALL")
    assert spans == [(date(2023, 6, 11), date(2025, 1, 1)), (date(2025, 1, 1), date(2026, 10, 1)), (date(2026, 10, 1), None)]


def test_overlapping_or_gapped_past_versions_stop_the_build(articles_path, tmp_path):
    overlap = _manifest(tmp_path, _entry(), _second())  # 2023 판이 현재 시행일까지 가는데 2025 판도 있다
    with pytest.raises(ValueError, match="겹치거나 빕니다"):
        build_law(articles_path, overlap)
    gap = _manifest(tmp_path, _entry(effective_to="2024-12-31"), _second())
    with pytest.raises(ValueError, match="겹치거나 빕니다"):
        build_law(articles_path, gap)


def test_past_versions_of_one_work_must_point_at_the_same_current_version(articles_path, tmp_path):
    other = _entry(current_id="LAW-PHARM-제2조-ALL-20261001")  # 같은 ID라 통과하는 대조군
    assert build_law(articles_path, _manifest(tmp_path, other))
    with pytest.raises(ValueError, match="현재 버전"):
        build_law(articles_path, _manifest(tmp_path, _entry(effective_to="2025-01-01"), _second(current_id="LAW-FOOD_SANIT-제2조-ALL-20261001")))


def test_a_duplicate_past_version_stops_the_build(articles_path, tmp_path):
    with pytest.raises(ValueError, match="중복"):
        build_law(articles_path, _manifest(tmp_path, _entry(), _entry()))


def test_the_loader_builds_the_law_with_the_manifest(monkeypatch):
    """적재 경로가 manifest를 넘기지 않으면 DB를 새로 적재할 때 과거 버전이 빠집니다."""
    seen = []

    def fake(**kwargs):
        seen.append(kwargs)
        return (), (), ()

    monkeypatch.setattr(run_load, "build_law", fake)
    run_load._law_plan(type("B", (), {"rules": []})())

    assert seen == [{"past_versions": PAST_VERSIONS}]


@pytest.mark.skipif(not ARTICLES.exists(), reason="원천 데이터가 없습니다")
def test_the_real_manifest_joins_the_real_current_versions():
    arts, vers, _ = build_law(ARTICLES, PAST_VERSIONS)

    manifest = json.loads(PAST_VERSIONS.read_text(encoding="utf-8"))
    assert len(vers) == len(arts) + len(manifest) == 16  # 12/22 Aura 확인값과 같다
    built = {v.version_id: v for v in vers}
    for entry in manifest:
        v = built[entry["version_id"]]
        assert (str(v.effective_from), str(v.effective_to), v.text, v.title) == (
            entry["effective_from"], entry["effective_to"], entry["text"], entry["title"])
    assert law.PAST_VERSIONS.exists()
