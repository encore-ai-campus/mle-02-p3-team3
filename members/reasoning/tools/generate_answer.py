"""검증할 주장으로 답변 초안을 만듭니다."""

import re
from datetime import date

from members.reasoning.tools.assemble_path import AssembledPath
from members.verify.tools.check_claims import APPROVED_LINKS_LABEL
from members.verify.tools.timeline import ingredient_statuses, is_active
from shared.answer import compose_answer, period_label, product_link_sentence
from shared.contracts.schemas import Claim, Draft, Evidence, RetrievalResult


def _approved_ingredients(product: Evidence) -> list[str]:
    """제품 근거에 검색이 적은 검수 승인 연결 성분 ID입니다(없으면 빈 목록)."""
    if APPROVED_LINKS_LABEL not in product.text:
        return []
    _, _, listed = product.text.rpartition(APPROVED_LINKS_LABEL)
    return list(dict.fromkeys(re.findall(r"\((ING-\d{6})\)", listed)))


def generate_answer(
    retrieval: RetrievalResult, paths: list[AssembledPath], as_of: date, since: date | None = None
) -> Draft:
    """완전한 검색 경로에서 정형화된 사실 주장과 인용을 만듭니다.

    경로가 없거나 하나라도 미완성이면 빈 초안을 반환해 검증이 보류하도록 합니다.
    """
    if not paths or any(not path.complete for path in paths):
        return Draft(answer="", claims=[], evidence_path=[], as_of_used=as_of)

    evidence: dict[str, Evidence] = {}
    for path in paths:
        for item in path.evidence:
            evidence[item.evidence_id] = item

    claims: list[Claim] = []
    statuses = ingredient_statuses(retrieval, as_of)
    status_text = {
        "DESIGNATED": "반입차단 성분으로 지정되어 있습니다",
        "REVOKED": "반입차단 성분 지정이 해제되었습니다",
        "NOT_YET_DESIGNATED": "아직 반입차단 성분으로 지정되지 않았습니다",
    }
    # 제품에서 시작한 질문이면 "제품에 이 성분이 들어 있다"는 연결을 첫 문장으로 말합니다.
    # 연결 근거는 검수 승인된 제품-성분 연결이고, 지금 지정 상태를 말하는 성분에 대해서만 씁니다.
    for node in retrieval.nodes:
        if node.source != "block_product":
            continue
        for ingredient_id in _approved_ingredients(node):
            if ingredient_id not in statuses:
                continue
            evidence[node.evidence_id] = node
            claims.append(Claim(
                claim_id=f"c{len(claims) + 1}",
                text=product_link_sentence(node.evidence_id, ingredient_id),
                kind="link",
                evidence_ids=[node.evidence_id, ingredient_id],
            ))

    for ingredient_id, status in statuses.items():
        if ingredient_id not in evidence:
            return Draft(answer="", claims=[], evidence_path=[], as_of_used=as_of)
        claims.append(Claim(
            claim_id=f"c{len(claims) + 1}",
            text=f"{period_label(as_of, since)} 기준 성분 {ingredient_id}은 {status_text[status]}.",
            kind="status",
            evidence_ids=[ingredient_id],
        ))

    seen_rules: set[tuple[str, str]] = set()
    for path in paths:
        edge = path.path.edge
        if edge is None or edge.relation != "BLOCKED_BY" or not is_active(edge, as_of):
            continue
        key = (edge.ingredient_id, edge.rule_id)
        if key in seen_rules:
            continue
        seen_rules.add(key)
        claims.append(Claim(
            claim_id=f"c{len(claims) + 1}",
            text=f"성분 {edge.ingredient_id}의 지정 근거 규칙은 {edge.rule_id}입니다.",
            kind="rule",
            evidence_ids=[edge.ingredient_id, edge.rule_id],
        ))

    answer = compose_answer(claims)
    return Draft(answer=answer, claims=claims, evidence_path=list(evidence.values()), as_of_used=as_of)
