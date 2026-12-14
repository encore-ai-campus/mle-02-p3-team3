"""출처 최종 갱신일 점검. 기준은 기획서 수정본 8쪽: 출처의 최종 갱신일이 180일을 넘으면 "자료 기준일" 경고를 붙입니다.

retrieved_at(우리가 받은 날)이 아니라 Evidence.source_updated_at(원천의 최종 갱신일)을 봅니다.
갱신일을 모르는 근거(None)는 경고하지 않습니다. 모른다고 오래된 것으로 단정하지 않습니다.
"""

from datetime import date

from shared.contracts.schemas import Draft, Evidence, RetrievalResult

STALE_DAYS = 180


def stale_warnings(
    retrieval: RetrievalResult | None, draft: Draft | None, today: date, days: int = STALE_DAYS
) -> list[str]:
    """초안이 있으면 초안이 인용한 근거만, 없으면 검색된 근거 전체를 점검합니다."""
    if retrieval is None:
        return []
    evidence = [*retrieval.chunks, *retrieval.nodes]
    if draft is not None:
        cited = {i for claim in draft.claims for i in claim.evidence_ids}
        evidence = [e for e in evidence if e.evidence_id in cited]
    return [w for e in evidence if (w := _warn(e, today, days))]


def _warn(e: Evidence, today: date, days: int) -> str | None:
    if e.source_updated_at is None:
        return None
    age = (today - e.source_updated_at).days
    if age <= days:
        return None
    return f"자료 기준일 {e.source_updated_at.isoformat()} ({age}일 경과, 근거 {e.evidence_id}): 최신 내용과 다를 수 있습니다."
