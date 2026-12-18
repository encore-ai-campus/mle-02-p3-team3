"""LLM이 시점을 잘못 읽어도 막히도록, 질문의 날짜와 기준일의 결과가 오늘 결과와 다르면 함께 알립니다."""

from datetime import date

from members.reasoning.tools.resolve_as_of import days_mentioned
from members.verify.tools.timeline import ingredient_statuses
from shared.contracts.schemas import RetrievalResult

_THEN = {"DESIGNATED": "반입차단 대상이었", "REVOKED": "지정 해제 상태였", "NOT_YET_DESIGNATED": "지정 전 상태였"}
_NOW = {"DESIGNATED": "반입차단 대상", "REVOKED": "지정 해제 상태", "NOT_YET_DESIGNATED": "지정 전 상태"}


def days_to_compare(question: str, as_of: date | None, as_of_start: date | None, today: date) -> list[date]:
    """오늘과 비교할 날: 판정에 쓴 기준일(기간이면 첫날도)과 질문에 적힌 모든 날짜. 오늘은 뺍니다."""
    days = {*days_mentioned(question, today), *(d for d in (as_of, as_of_start) if d is not None)}
    return sorted(days - {today})


def today_notes(retrieval: RetrievalResult, days: list[date], today: date) -> list[str]:
    """그 날의 성분 상태가 오늘과 다르면 문장으로 돌려줍니다. 모두 같으면 비어 있습니다.

    같은 성분이 여러 날 같은 상태였으면 날짜를 모아 한 문장으로 씁니다(기간의 첫날과 마지막 날 등).
    """
    now = ingredient_statuses(retrieval, today)
    differing: dict[tuple[str, str], list[date]] = {}
    for day in days:
        then = ingredient_statuses(retrieval, day)
        for ingredient, status in now.items():
            if then.get(ingredient) != status:
                differing.setdefault((ingredient, then.get(ingredient, "NOT_YET_DESIGNATED")), []).append(day)
    return [
        f"{'·'.join(d.isoformat() for d in sorted(group))}에는 성분 {ingredient}은 {_THEN[then]}지만, "
        f"오늘({today.isoformat()})은 {_NOW[now[ingredient]]}입니다."
        for (ingredient, then), group in sorted(differing.items())
    ]
