"""호가 인용하는 조문마다 과거 버전이 있는지 확인하고, 없는 것은 이유와 함께 남깁니다.

Gate 1은 경로 위 조문이 기준일에 시행 중이 아니면 R4로 보류합니다(`decide_hold._law_in_force`). 경로의 조문은
`CITES`가 정하므로, 인용 조문에 현재 버전만 있으면 그 호의 성분은 과거 기준일 질문이 모두 보류됩니다.
12/19에 과거 버전 4개를 넣어 골든 10/16이 16/16이 된 이유가 이것입니다.

새 호를 `CITES`에 더하거나 manifest에 과거 버전을 더하면 이 표와 어긋나 실패합니다. 그때 표를 고치면서
과거 버전이 필요한지 정하세요. 원천 데이터와 Aura가 필요 없어 어디서나 돕니다.
"""

import json
from pathlib import Path

from shared.graph import law

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / "docs/review/2026-12-19_aura_조문_과거버전_manifest.json"

# 인용 조문 -> 과거 버전을 넣지 않은 이유. 2026-12-13 원천 318건 기준이며 Aura는 확인하지 않았습니다.
KNOWN_GAPS: dict[str, str] = {
    "LAW-NARCOTICS-제2조-ALL": "①-1 마약류 25개 성분(최초 지정 2023-06-12)이 쓴다. 현재 버전은 2026-11-12뿐이라 그 전 기준일은 R4 보류다. "
    "eval mhi-05가 이 보류를 기대하고 v12(크라톰 2024-08-23)는 BLOCKED를 기대해 서로 어긋나므로, 적재 전에 팀이 정한다.",
    "LAW-NARCOTICS-제5조의2-ALL": "위 제2조와 같은 호(①-1)가 함께 인용한다.",
    "LAW-HEALTH_FOOD-제15조-ALL": "①-4·②-2가 인용하지만 원천 318건 중 이 호를 쓰는 성분이 없다.",
    "LAW-IMPORT_RULE-제27조-ALL": "①-6이 인용하지만 원천 318건 중 이 호를 쓰는 성분이 없다.",
}


def cited_articles() -> set[str]:
    return {f"LAW-{key}-{art}-ALL" for targets in law.CITES.values() for key, art in targets}


def with_past_version() -> set[str]:
    return {entry["work_id"] for entry in json.loads(MANIFEST.read_text(encoding="utf-8"))}


def uncovered(cited: set[str], covered: set[str]) -> set[str]:
    """인용되는데 과거 버전이 없는 조문."""
    return cited - covered


def test_cited_articles_without_a_past_version_are_exactly_the_known_gaps():
    gaps = uncovered(cited_articles(), with_past_version())

    assert gaps == set(KNOWN_GAPS), (
        f"새로 빠진 조문: {sorted(gaps - set(KNOWN_GAPS))} / 이제 채워진 조문: {sorted(set(KNOWN_GAPS) - gaps)}. "
        "빠진 조문은 과거 버전을 넣을지 정해 KNOWN_GAPS에 이유와 함께 적고, 채워진 조문은 KNOWN_GAPS에서 지우세요."
    )


def test_every_known_gap_is_still_cited_and_explained():
    assert set(KNOWN_GAPS) <= cited_articles()
    assert all(reason.strip() for reason in KNOWN_GAPS.values())


def test_the_four_articles_loaded_on_12_19_are_covered():
    loaded = {
        "LAW-PHARM-제2조-ALL",
        "LAW-FOOD_SANIT-제2조-ALL",
        "LAW-FOOD_SANIT-제7조-ALL",
        "LAW-HEALTH_FOOD-제3조-ALL",
    }

    assert loaded <= with_past_version() and loaded <= cited_articles()


def test_the_check_reports_the_gap_that_existed_before_the_past_versions_were_loaded():
    """12/19 이전에는 과거 버전이 없어 인용 조문 8개가 모두 빈틈이었습니다. 같은 상태에서 검사가 전부 잡아야 합니다."""
    assert uncovered(cited_articles(), set()) == cited_articles()
    assert len(cited_articles()) == 8
    assert uncovered(cited_articles(), with_past_version()) == set(KNOWN_GAPS)
