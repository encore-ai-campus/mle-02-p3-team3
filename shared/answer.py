"""사용자에게 보여 줄 answer를 claims에서 만듭니다.

추론(Writer)은 이 함수로 Draft.answer를 만들고, 검증(Gate 2)은 answer가 이 결과와 같은지 검사합니다.
claim.text는 그대로 사용자에게 보이므로 완성된 문장 하나로 씁니다.
"""

from collections.abc import Iterable

from shared.contracts.schemas import Claim


def claim_sentence(claim: Claim) -> str:
    """claim 하나의 답변 문장: "{text} [{claim_id}]." (text 끝의 마침표는 표시 뒤로 옮깁니다)"""
    return f"{claim.text.strip().rstrip('.').rstrip()} [{claim.claim_id}]."


def compose_answer(claims: Iterable[Claim]) -> str:
    """claims 순서대로 문장을 공백 하나로 이어 answer를 만듭니다."""
    return " ".join(claim_sentence(claim) for claim in claims)
