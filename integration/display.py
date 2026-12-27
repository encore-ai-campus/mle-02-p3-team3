"""화면에 덧붙여 보이는 정보를 State에서 읽어 만드는 순수 함수: 검색 방식, Supervisor 결정, 인용 출처.

Streamlit과 LLM을 쓰지 않습니다. 답변 문장은 다시 쓰지 않습니다. 문장은 검증과 출력 레일을 지난 `draft.answer`이고,
여기서는 State에 이미 있는 값(검색 방식, 결정 기록, 근거의 URL·시행일)만 읽어 보여 줄 모양으로 바꿉니다.
"""

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from shared.answer import article_label, source_label
from shared.contracts.schemas import Evidence

MODE_LABELS = {"graph": "그래프", "vector": "벡터", "hybrid": "결합"}
POINT_LABELS = {"first_search": "① 첫 검색", "gate1": "② Gate 1 불통과", "gate2": "③ Gate 2 불통과"}
ACTION_LABELS = {"search": "검색", "fallback": "재검색", "rewrite": "재작성", "hold": "보류"}
SOURCE_LABELS = {"llm": "LLM", "rule": "규칙표"}
EMPTY = "-"


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def search_label(retrieval: Any) -> str | None:
    """검색 방식 한 줄입니다. 검색 결과가 없으면 None입니다.

    글자 겹침(법령 조문 청크 기본 검색)은 `search_mode` 계약 값이 없어 기록되지 않으므로, 방식이 비어 있고 법령 조문 청크만
    있으면 글자 겹침으로 읽습니다.
    """
    if retrieval is None:
        return None
    mode = _get(retrieval, "search_mode")
    if mode in MODE_LABELS:
        label = MODE_LABELS[mode]
    elif any(_get(chunk, "source") == "law_article" for chunk in _get(retrieval, "chunks") or []):
        label = "글자 겹침 (법령 조문 청크)"
    else:
        label = "기록 없음"
    return f"{label} · 재검색(fallback) 사용" if _get(retrieval, "fallback_used") else label


def decision_rows(decisions: Iterable[Any] | None) -> list[dict[str, str]]:
    """Supervisor 결정 기록을 표의 행으로 바꿉니다. 기록이 없으면 빈 목록입니다."""
    rows = []
    for decision in decisions or []:
        point = _get(decision, "point")
        action = _get(decision, "action")
        mode = _get(decision, "search_mode")
        source = _get(decision, "source")
        rows.append(
            {
                "지점": POINT_LABELS.get(point, str(point)),
                "행동": ACTION_LABELS.get(action, str(action)),
                "방식": MODE_LABELS.get(mode, EMPTY),
                "이유": _get(decision, "reason") or EMPTY,
                "결정": SOURCE_LABELS.get(source, str(source)),
            }
        )
    return rows


def cited_sources(draft: Any) -> list[dict[str, str | None]]:
    """답변이 인용한 법령 조문 청크의 출처 목록입니다(조문 이름, 원문 URL, 시행일). 같은 청크는 한 번만 담습니다."""
    sources: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for evidence in _get(draft, "evidence_path") or []:
        evidence_id = _get(evidence, "evidence_id")
        if _get(evidence, "source") != "law_article" or evidence_id in seen:
            continue
        seen.add(evidence_id)
        effective = _get(evidence, "effective_date")
        source = {
            "label": source_label(Evidence.model_validate(evidence) if isinstance(evidence, dict) else evidence),
            "url": _get(evidence, "url"),
            "effective_date": effective.isoformat() if hasattr(effective, "isoformat") else effective,
        }
        # 조문 버전 ID를 알면 "식품위생법 제2조"처럼 법령 이름으로 보입니다.
        if name := article_label(_get(evidence, "node_id") or evidence_id):
            source["label"] = name
        # 규칙(호) 근거는 그래프 노드라 URL이 비어 있습니다. 법령 원천의 현행 시행규칙 주소와 시행일로 채웁니다.
        if not source["url"] and (rule := rule_text(evidence_id)):
            source = {
                "label": f"{rule_name(evidence_id)} (현행 조문)",
                "url": rule["url"],
                "effective_date": rule["effective_from"],
            }
        sources.append(source)
    return sources


ARTICLES_PATH = Path(__file__).resolve().parents[1] / "shared/data/raw/law/articles.json"
_NODE_ID = re.compile(r"(ING-\d+|MFDS-PRD-[0-9A-Za-z\-]*\d)([은이])?")
_RULE_ID = re.compile(r"(\d+조(?:의\d+)?)([①-⑳])-(\d+)")
_VERSION_ID = re.compile(r"LAW-[A-Z_]+-제\d+조(?:의\d+)?-ALL-\d{8}")
_BRACKET_ID = re.compile(r"\s?\((?:DOC-[0-9A-Za-z\-]+|LAW-[A-Z_]+-제\d+조(?:의\d+)?-ALL-\d{8})\)")
_CLAIM_MARK = re.compile(r" \[c\d+\](?=\.)")
_JOSA = {"은": ("은", "는"), "이": ("이", "가")}


def with_josa(name: str, josa: str) -> str:
    """이름 뒤에 붙일 조사("은"·"이")를 받침에 맞춰 고릅니다. 한글로 끝나지 않으면 "은(는)"처럼 둘 다 적습니다."""
    with_batchim, without = _JOSA[josa]
    last = name[-1]
    if not "가" <= last <= "힣":
        return f"{with_batchim}({without})"
    return with_batchim if (ord(last) - ord("가")) % 28 else without


def rule_name(rule_id: str) -> str:
    """"44조의3①-2"를 "시행규칙 제44조의3 제1항 제2호"로 씁니다. 형식이 다르면 그대로 둡니다."""
    match = _RULE_ID.fullmatch(rule_id)
    if match is None:
        return rule_id
    article, paragraph, item = match.groups()
    return f"시행규칙 제{article} 제{ord(paragraph) - ord('①') + 1}항 제{item}호"


def readable(text: str, names: Mapping[str, str]) -> str:
    """화면에 보이는 문장의 내부 번호를 이름으로 바꾸고 문장 끝의 "[c1]" 표시를 뺍니다. 판정과 검증이 끝난 문장에만 씁니다.

    "[c1]"은 검증이 문장과 근거를 대조할 때 쓰는 표시라 `draft.answer`에는 그대로 남습니다. 이름을 모르는 번호는 그대로 둡니다. 지어내지 않습니다.
    """

    def node(match: re.Match) -> str:
        name = names.get(match[1])
        if name is None:
            return match[0]
        return name + (with_josa(name, match[2]) if match[2] else "")

    text = _CLAIM_MARK.sub("", text)
    text = _BRACKET_ID.sub("", text)
    text = _NODE_ID.sub(node, text)
    text = _VERSION_ID.sub(lambda m: article_label(m[0]) or m[0], text)
    # "규칙 44조의3①-2의"는 "규칙 시행규칙 …"으로 겹치지 않게 앞의 "규칙"을 함께 바꿉니다.
    return re.sub(rf"(?:(?<![가-힣])규칙 )?({_RULE_ID.pattern})", lambda m: rule_name(m[1]), text)


def rule_text(rule_id: str, path: Path = ARTICLES_PATH) -> dict[str, str] | None:
    """규칙(호)의 원문을 법령 원천에서 잘라 옵니다. 원천이 없거나 그 호를 못 찾으면 None입니다(요약하거나 지어내지 않습니다)."""
    match = _RULE_ID.fullmatch(rule_id)
    if match is None:
        return None
    article, paragraph, item = match.groups()
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for row in rows:
        if row.get("law_key") != "IMPORT_RULE" or row.get("article") != f"제{article}":
            continue
        inside = False
        for line in row.get("text", "").splitlines():
            # ①항은 조 제목과 같은 줄에서 시작합니다("제44조의3(…) ① …").
            if line.startswith(paragraph) or (line.startswith("제") and f") {paragraph}" in line):
                inside = True
            elif inside and line[:1] and "①" <= line[0] <= "⑳":
                return None
            elif inside and line.startswith(f"{item}. "):
                day = row.get("effective_from", "")
                return {
                    "text": line,
                    "url": row.get("url", ""),
                    "effective_from": f"{day[:4]}-{day[4:6]}-{day[6:]}" if len(day) == 8 else "",
                }
    return None
