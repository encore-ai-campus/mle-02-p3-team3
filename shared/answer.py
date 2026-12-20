"""사용자에게 보여 줄 answer를 claims에서 만듭니다.

추론(Writer)은 이 함수로 Draft.answer를 만들고, 검증(Gate 2)은 answer가 이 결과와 같은지 검사합니다.
claim.text는 그대로 사용자에게 보이므로 완성된 문장 하나로 씁니다.

status·rule claim의 문장 틀도 여기에 있습니다. 검증은 검색 결과와 기준일로 이 함수를 불러 정답 문장을 만들고
claim.text와 비교합니다. 문구를 바꾸려면 Writer와 함께 바꿉니다.
"""

from collections.abc import Iterable
from datetime import date

from shared.contracts.schemas import Claim

# kind="other" claim으로 답변에 넣을 수 있는 안내 문구입니다. other는 근거와 대조할 수 없어서 문장 자체를 제한합니다.
# 문구는 추론·검증 담당이 함께 정해 PR로 추가합니다. 비어 있으면 other claim은 모두 반려됩니다(R5).
ALLOWED_OTHER_TEXTS: frozenset[str] = frozenset()


STATUS_PHRASES = {
    "DESIGNATED": "반입차단 성분으로 지정되어 있습니다",
    "REVOKED": "반입차단 성분 지정이 해제되었습니다",
    "NOT_YET_DESIGNATED": "아직 반입차단 성분으로 지정되지 않았습니다",
}


def period_label(as_of: date, since: date | None = None) -> str:
    """답변에 쓰는 기준 시점입니다. 기간으로 물었으면 "첫날~마지막 날"입니다."""
    return f"{since.isoformat()}~{as_of.isoformat()}" if since else as_of.isoformat()


def status_sentence(as_of: date, ingredient_id: str, status: str, since: date | None = None) -> str:
    """kind="status" 문장 틀입니다. status는 STATUS_PHRASES의 키입니다."""
    return f"{period_label(as_of, since)} 기준 성분 {ingredient_id}은 {STATUS_PHRASES[status]}."


def rule_sentence(ingredient_id: str, rule_id: str) -> str:
    """kind="rule" 문장 틀입니다."""
    return f"성분 {ingredient_id}의 지정 근거 규칙은 {rule_id}입니다."


def product_link_sentence(product_id: str, ingredient_id: str) -> str:
    """kind="link" 문장 틀입니다. 제품 시작 답변의 첫 문장으로, 검수 승인된 제품-성분 연결 하나를 말합니다."""
    return f"제품 {product_id}에는 성분 {ingredient_id}이 포함되어 있는 것으로 확인되었습니다."


def _sentence_key(text: str) -> str:
    return " ".join(text.split()).rstrip(".").rstrip()


def same_sentence(a: str, b: str) -> bool:
    """공백과 끝 마침표 차이를 무시하고 두 문장이 같은지 봅니다."""
    return _sentence_key(a) == _sentence_key(b)


def is_allowed_other_text(text: str) -> bool:
    """text 전체가 허용 문구 하나와 같은지 봅니다. 공백과 끝 마침표 차이는 무시합니다."""
    return any(same_sentence(text, allowed) for allowed in ALLOWED_OTHER_TEXTS)


def claim_sentence(claim: Claim) -> str:
    """claim 하나의 답변 문장: "{text} [{claim_id}]." (text 끝의 마침표는 표시 뒤로 옮깁니다)"""
    return f"{claim.text.strip().rstrip('.').rstrip()} [{claim.claim_id}]."


def compose_answer(claims: Iterable[Claim]) -> str:
    """claims 순서대로 문장을 공백 하나로 이어 answer를 만듭니다."""
    return " ".join(claim_sentence(claim) for claim in claims)
