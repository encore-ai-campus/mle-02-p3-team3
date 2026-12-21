"""화면에 덧붙여 보이는 정보를 State에서 읽어 만드는 순수 함수: 검색 방식, Supervisor 결정, 인용 출처.

Streamlit과 LLM을 쓰지 않습니다. 답변 문장은 다시 쓰지 않습니다. 문장은 검증과 출력 레일을 지난 `draft.answer`이고,
여기서는 State에 이미 있는 값(검색 방식, 결정 기록, 근거의 URL·시행일)만 읽어 보여 줄 모양으로 바꿉니다.
"""

from collections.abc import Iterable
from typing import Any

from shared.answer import source_label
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
        sources.append(
            {
                "label": source_label(Evidence.model_validate(evidence) if isinstance(evidence, dict) else evidence),
                "url": _get(evidence, "url"),
                "effective_date": effective.isoformat() if hasattr(effective, "isoformat") else effective,
            }
        )
    return sources
