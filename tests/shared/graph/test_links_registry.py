"""검수 CSV를 새로 올렸는데 적재 대상 목록(`LINKS`)에 넣지 않는 실수를 막습니다.

`LINKS`는 Aura에 쓰는 대상의 기준(해시·건수)이라 폴더를 훑어 자동으로 모으지 않습니다.
`LINKS`에 있다는 것은 적재 승인이 아닙니다. 적재는 3인 승인 댓글 뒤에 담당자가 따로 합니다.
대신 `docs/review/`에 `*link_review*.csv`를 올리면 이 시험이 목록과 대조합니다. 적재하지 않을 파일은 `NOT_LOADED`에
이유와 함께 적습니다. 원천 데이터가 필요 없어 어디서나 돕니다.
"""

from pathlib import Path

from shared.graph import load_contains as lc

REVIEW_DIR = lc.ROOT / "docs/review"
# 파일명 -> 적재하지 않는 이유. 비어 있어야 정상이고, 늘릴 때는 이유를 적습니다.
NOT_LOADED: dict[str, str] = {}


def _review_files() -> set[str]:
    return {path.name for path in REVIEW_DIR.glob("*link_review*.csv")}


def test_every_link_review_csv_is_either_loaded_or_excluded_with_a_reason():
    listed = {Path(path).name for path in lc.LINKS}
    missing = sorted(_review_files() - listed - set(NOT_LOADED))

    assert not missing, (
        f"{missing}가 shared/graph/load_contains.py의 LINKS에 없습니다. 적재할 파일이면 LINKS에 한 줄 추가하고, "
        "적재하지 않을 파일이면 이 시험의 NOT_LOADED에 이유와 함께 적으세요."
    )


def test_every_listed_file_exists_and_is_not_also_excluded():
    listed = [Path(path) for path in lc.LINKS]

    assert [path.name for path in listed if not path.exists()] == []
    assert sorted(set(NOT_LOADED) & {path.name for path in listed}) == []
    assert len({path.name for path in listed}) == len(listed)


def test_the_check_would_have_caught_a_review_file_left_out_of_the_list(monkeypatch):
    """과거 실수: #128, #141에서 새 검수 CSV를 목록에 넣는 줄이 병합 충돌로 오갔습니다. 빠진 파일은 위 시험이 잡아야 합니다."""
    last = Path(lc.LINKS[-1])
    monkeypatch.setattr(lc, "LINKS", lc.LINKS[:-1])

    listed = {Path(path).name for path in lc.LINKS}
    assert sorted(_review_files() - listed - set(NOT_LOADED)) == [last.name]
