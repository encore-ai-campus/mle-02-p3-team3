"""법령 조문(Article/ArticleVersion)과 Rule 연결을 만든다. 계약 4절의 BASED_ON, HAS_VERSION만 다룬다.

키 형식(LAW-{law_key}-{조}-ALL)은 팀 결정 대기라 로컬 적재 전용이다.
CITES는 시행규칙 제44조의3 각 호 본문의 명시 인용을 옮긴 것이며 원문 대조 전이다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ARTICLES = Path(__file__).resolve().parents[2] / "shared/data/raw/law/articles.json"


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
    effective_to: None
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


def build_law(
    path: Path = ARTICLES,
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
    have = {a.work_id for a in arts}
    based: list[BasedOn] = []
    for rule_id, targets in CITES.items():
        for key, art in targets:
            wid = f"LAW-{key}-{art}-ALL"
            if wid not in have:
                raise ValueError(f"articles.json에 없는 조문: {wid}")
            based.append(BasedOn(rule_id, wid))
    return tuple(arts), tuple(vers), tuple(based)
