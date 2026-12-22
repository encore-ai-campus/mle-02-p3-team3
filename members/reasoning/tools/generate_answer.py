"""검증할 주장으로 답변 초안을 만듭니다."""

from datetime import date

from members.reasoning.tools.assemble_path import AssembledPath
from members.verify.tools.check_claims import approved_ingredients
from members.verify.tools.timeline import ingredient_statuses, is_active
from shared.answer import (
    article_sentence,
    compose_answer,
    is_basis_article,
    period_label,
    product_link_sentence,
)
from shared.contracts.schemas import Claim, Draft, Evidence, RetrievalResult


def generate_answer(
    retrieval: RetrievalResult,
    paths: list[AssembledPath],
    as_of: date,
    since: date | None = None,
    *,
    include_article: bool = False,
) -> Draft:
    """완전한 검색 경로에서 정형화된 사실 주장과 인용을 만듭니다.

    경로가 없거나 하나라도 미완성이면 빈 초안을 반환해 검증이 보류하도록 합니다.

    include_article이면 규칙(호)마다 그 호가 가리키는 상위 법 조문(조문 버전)을 말하는 `article` 주장을 규칙 주장 뒤에 더합니다.
    근거(basis) 질문의 답변용이며, 검증(Gate 2)이 article 문장 틀을 대조할 수 있을 때만 켭니다(reasoning_node가 정합니다).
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
        for ingredient_id in approved_ingredients(node):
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

    # 조문 버전은 검색 결과의 nodes에 있고, 같은 경로에 들어 있는 조문 청크(chunks)와 규칙 자신은 상위 법 조문이 아닙니다.
    versions = {e.evidence_id for e in retrieval.nodes if e.source == "law_article"}
    seen_rules: set[tuple[str, str]] = set()
    seen_articles: set[tuple[str, str]] = set()
    for path in paths:
        edge = path.path.edge
        if edge is None or edge.relation != "BLOCKED_BY" or not is_active(edge, as_of):
            continue
        key = (edge.ingredient_id, edge.rule_id)
        if key not in seen_rules:
            seen_rules.add(key)
            claims.append(Claim(
                claim_id=f"c{len(claims) + 1}",
                text=f"성분 {edge.ingredient_id}의 지정 근거 규칙은 {edge.rule_id}입니다.",
                kind="rule",
                evidence_ids=[edge.ingredient_id, edge.rule_id],
            ))
        if not include_article:
            continue
        for version_id in dict.fromkeys(path.path.node_ids):
            if version_id == edge.rule_id or version_id not in versions or (edge.rule_id, version_id) in seen_articles:
                continue
            if not is_basis_article(edge.rule_id, version_id):
                continue  # 규칙이 제외·면제로만 인용한 조문은 근거로 말하지 않습니다(#147)
            seen_articles.add((edge.rule_id, version_id))
            claims.append(Claim(
                claim_id=f"c{len(claims) + 1}",
                text=article_sentence(edge.rule_id, version_id),
                kind="article",
                evidence_ids=[edge.rule_id, version_id],
            ))

    answer = compose_answer(claims)
    return Draft(answer=answer, claims=claims, evidence_path=list(evidence.values()), as_of_used=as_of)
