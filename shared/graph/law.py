"""법령 조문(Article/ArticleVersion)과 Rule 연결을 만든다. 계약 4절의 BASED_ON, HAS_VERSION만 다룬다.

키 형식(LAW-{law_key}-{조}-ALL)은 팀 결정 대기라 로컬 적재 전용이다.
CITES는 시행규칙 제44조의3 각 호 본문의 명시 인용을 옮긴 것이며 원문 대조 전이다.

과거 버전은 articles.json에 없고 `PAST_VERSIONS` manifest에만 있다(Aura에 이미 적재됨). `build_law(past_versions=...)`를
주면 manifest 항목을 ArticleVersion으로 더한다. 주지 않으면 현재 버전만 만든다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ARTICLES = Path(__file__).resolve().parents[2] / "shared/data/raw/law/articles.json"
PAST_VERSIONS = Path(__file__).resolve().parents[2] / "docs/review/2026-12-19_aura_조문_과거버전_manifest.json"


@dataclass(frozen=True)
class Article:
    work_id: str
    law_id: str
    article_no: str
    item_no: None = None
    law_name: str = ""   # 한글 법령명. Browser 표시용
    title: str = ""      # 예: 약사법 제2조. Browser 캡션용


@dataclass(frozen=True)
class ArticleVersion:
    version_id: str
    work_id: str
    effective_from: date
    effective_to: date | None
    text: str
    title: str = ""      # 예: 약사법 제2조 (2026-11-12 시행). Browser 캡션용


@dataclass(frozen=True)
class BasedOn:
    rule_id: str
    work_id: str


# 호 -> (law_key, 조). 제1항 본문의 제25조의3 인용은 Rule 노드가 없어 제외한다.
# DB에는 성분 데이터에 쓰인 호의 Rule만 있어, ①-4·①-6·②-2는 Rule이 없으면 BASED_ON이 건너뛰어진다.
CITES: dict[str, list[tuple[str, str]]] = {
    "44조의3①-1": [("NARCOTICS", "제2조"), ("NARCOTICS", "제5조의2")],
    "44조의3①-2": [("PHARM", "제2조"), ("FOOD_SANIT", "제2조"), ("HEALTH_FOOD", "제3조")],
    "44조의3①-3": [("FOOD_SANIT", "제7조")],
    "44조의3①-4": [("HEALTH_FOOD", "제15조")],
    "44조의3①-6": [("IMPORT_RULE", "제27조")],   # 제6호 본문이 제27조제1항제10호가목을 언급
    "44조의3②-1": [("FOOD_SANIT", "제7조")],
    "44조의3②-2": [("HEALTH_FOOD", "제15조")],
}


def _ymd(s: str) -> date:
    return date(int(s[:4]), int(s[4:6]), int(s[6:]))


def _past_versions(path: Path, current: list[ArticleVersion]) -> list[ArticleVersion]:
    """manifest의 과거 버전을 ArticleVersion으로 바꾼다.

    한 조문의 과거 버전은 시작일 순으로 서로 이어지고(앞의 종료일 = 다음의 시작일), 마지막은 현재 버전 시행일에서
    끝나야 한다. 겹치거나 비면 적재하지 않고 멈춘다.
    """
    by_id = {v.version_id: v for v in current}
    past: list[ArticleVersion] = []
    current_of: dict[str, ArticleVersion] = {}
    for entry in json.loads(path.read_text(encoding="utf-8")):
        vid, work_id = entry["version_id"], entry["work_id"]
        start, end = date.fromisoformat(entry["effective_from"]), date.fromisoformat(entry["effective_to"])
        now = by_id.get(entry["current_id"])
        if now is None or now.work_id != work_id:
            raise ValueError(f"과거 버전 {vid}의 현재 버전 {entry['current_id']}이 articles.json에 없습니다")
        if current_of.setdefault(work_id, now) is not now:
            raise ValueError(f"조문 {work_id}의 과거 버전이 서로 다른 현재 버전을 가리킵니다")
        if not start < end:
            raise ValueError(f"과거 버전 {vid}의 시작일 {start}이 종료일 {end}보다 이르지 않습니다")
        if vid != f"{work_id}-{start:%Y%m%d}":
            raise ValueError(f"과거 버전 ID {vid}가 조문과 시작일에서 만든 값과 다릅니다")
        if vid in by_id or any(v.version_id == vid for v in past):
            raise ValueError(f"과거 버전 ID가 중복됩니다: {vid}")
        past.append(ArticleVersion(vid, work_id, start, end, entry["text"], entry["title"]))
    for work_id, now in current_of.items():
        chain = sorted((v for v in past if v.work_id == work_id), key=lambda v: v.effective_from)
        for earlier, later in zip(chain, chain[1:] + [now], strict=True):
            if earlier.effective_to != later.effective_from:
                raise ValueError(
                    f"과거 버전 {earlier.version_id}의 종료일 {earlier.effective_to}이 "
                    f"다음 버전 {later.version_id}의 시행일 {later.effective_from}과 이어지지 않습니다(겹치거나 빕니다)"
                )
    return past


def build_law(
    path: Path = ARTICLES,
    past_versions: Path | None = None,
) -> tuple[tuple[Article, ...], tuple[ArticleVersion, ...], tuple[BasedOn, ...]]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    arts: list[Article] = []
    vers: list[ArticleVersion] = []
    for r in rows:
        wid = f"LAW-{r['law_key']}-{r['article']}-ALL"
        eff = _ymd(r["effective_from"])
        title = f"{r['law']} {r['article']}"
        arts.append(Article(wid, r["law_key"], r["article"], None, r["law"], title))
        vers.append(
            ArticleVersion(
                f"{wid}-{r['effective_from']}", wid, eff, None, r["text"], f"{title} ({eff.isoformat()} 시행)"
            )
        )
    if len({a.work_id for a in arts}) != len(arts):
        raise ValueError("조문 키가 중복됩니다")
    if past_versions is not None:
        vers += _past_versions(past_versions, vers)
    have = {a.work_id for a in arts}
    based: list[BasedOn] = []
    for rule_id, targets in CITES.items():
        for key, art in targets:
            wid = f"LAW-{key}-{art}-ALL"
            if wid not in have:
                raise ValueError(f"articles.json에 없는 조문: {wid}")
            based.append(BasedOn(rule_id, wid))
    return tuple(arts), tuple(vers), tuple(based)
