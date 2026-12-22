"""주장↔근거 대조(Gate 2): answer와 claims의 일치, 인용 ID, claim 문장과 검색 결과의 일치를 검사합니다.

status·rule·link·article 문장은 해석하지 않습니다. 검색 결과와 기준일로 shared/answer.py의 문장 틀을 채워 정답 문장을 만들고,
claim.text가 그 문장과 같은지 봅니다. 틀이 없는 유형은 통과시키지 않습니다.
쓴 문장이 모두 맞아도 기준일에 지정 중인 성분의 status 문장이 빠지면 통과시키지 않습니다.
판정(통과·재검색·보류)은 하지 않고 주장별 결과만 돌려줍니다. 판정은 decide_hold가 맡습니다.
"""

import re
from dataclasses import dataclass, field
from datetime import date

from shared.answer import (
    STATUS_PHRASES,
    article_sentence,
    claim_sentence,
    is_allowed_other_text,
    is_basis_article,
    product_link_sentence,
    rule_sentence,
    same_sentence,
    status_sentence,
)
from shared.contracts.schemas import Claim, ClaimCheck, Draft, Evidence, RetrievalResult

from .timeline import blocking_paths, ingredient_statuses, is_active

MARK_PATTERN = re.compile(r"\[(c\d+)\]")
# 검색 노드가 승인 연결이 있는 제품 근거의 text 끝에 붙이는 표기입니다(members/search/agent.py).
APPROVED_LINKS_LABEL = "; 검수 승인 성분: "


@dataclass
class ClaimReport:
    """check_claims의 검사 결과입니다."""

    checks: list[ClaimCheck]
    outside_path_ids: list[str] = field(default_factory=list)

    @property
    def unsupported_claims(self) -> list[str]:
        return [c.claim_id for c in self.checks if not c.supported]

    @property
    def passed(self) -> bool:
        """주장이 하나도 없는 초안은 검증할 것이 없으므로 통과시키지 않습니다."""
        return bool(self.checks) and not self.unsupported_claims and not self.outside_path_ids


def _check_status(
    claim: Claim, cited_ids: set[str], retrieval: RetrievalResult, as_of: date, since: date | None
) -> list[str]:
    statuses = ingredient_statuses(retrieval, as_of)
    ingredients = sorted(cited_ids & statuses.keys())
    if not ingredients:
        return ["상태 주장에 지정 이력이 있는 성분 근거가 없음"]
    if len(ingredients) > 1:
        return ["상태 주장 하나에는 성분 하나만 인용할 수 있음"]

    ingredient, actual = ingredients[0], statuses[ingredients[0]]
    expected = status_sentence(as_of, ingredient, actual, since)
    if same_sentence(claim.text, expected):
        return []
    for claimed in STATUS_PHRASES:
        if same_sentence(claim.text, status_sentence(as_of, ingredient, claimed, since)):
            return [f"상태 불일치: 주장 {claimed}, 기준일 판정 {actual}"]
    return [f"문장이 틀과 다름: 기대 '{expected}'"]


def _check_rule(
    claim: Claim, cited_ids: set[str], retrieval: RetrievalResult, as_of: date, since: date | None
) -> list[str]:
    pairs = {(p.edge.ingredient_id, p.edge.rule_id) for p in blocking_paths(retrieval) if is_active(p.edge, as_of)}
    cited_pairs = sorted((i, r) for i, r in pairs if i in cited_ids and r in cited_ids)
    if not cited_pairs:
        return ["규칙 주장에 기준일에 유효한 지정 경로의 성분·rule_id 근거가 없음"]

    expected = [rule_sentence(i, r) for i, r in cited_pairs]
    if any(same_sentence(claim.text, sentence) for sentence in expected):
        return []
    return ["문장이 틀과 다름: 기대 " + " 또는 ".join(f"'{sentence}'" for sentence in expected)]


def approved_ingredients(product: Evidence) -> list[str]:
    """제품 근거에 검색이 적은 검수 승인 연결 성분 ID를 적힌 순서대로, 중복 없이 돌려줍니다(표기가 없으면 빈 목록).

    State 계약에 검수 칸이 없어 검색 노드가 붙인 `APPROVED_LINKS_LABEL` 표기를 읽습니다. Gate 2의 link 대조와
    추론의 link 주장 만들기가 같은 함수를 쓰도록 공개합니다(표기가 바뀌어도 한 곳만 고치면 됩니다).
    """
    if APPROVED_LINKS_LABEL not in product.text:
        return []
    _, _, listed = product.text.rpartition(APPROVED_LINKS_LABEL)
    return list(dict.fromkeys(re.findall(r"\((ING-\d{6})\)", listed)))


def _check_link(
    claim: Claim, cited_ids: set[str], retrieval: RetrievalResult, as_of: date, since: date | None
) -> list[str]:
    pairs = sorted(
        (node.evidence_id, ingredient)
        for node in retrieval.nodes
        if node.source == "block_product" and node.evidence_id in cited_ids
        for ingredient in set(approved_ingredients(node)) & cited_ids
    )
    if not pairs:
        return ["연결 주장에 검수 승인 연결의 제품·성분 근거가 함께 없음"]

    expected = [product_link_sentence(p, i) for p, i in pairs]
    if any(same_sentence(claim.text, sentence) for sentence in expected):
        return []
    return ["문장이 틀과 다름: 기대 " + " 또는 ".join(f"'{sentence}'" for sentence in expected)]


def _check_article(
    claim: Claim, cited_ids: set[str], retrieval: RetrievalResult, as_of: date, since: date | None
) -> list[str]:
    """규칙(호)이 가리키는 상위 법 조문 문장입니다(근거 질문 답변, #147·#149).

    정답 쌍은 기준일에 유효한 지정 경로 하나에 함께 있는 (rule_id, 조문 버전 ID)입니다. 조문 버전은 검색 결과 nodes의
    law_article이며, 같은 경로의 조문 청크(chunks)와 규칙 자신은 뺍니다. 규칙이 "제외·면제"로만 인용한 조문은 경로에
    있어도 근거로 말할 수 없습니다(Aura의 BASED_ON에는 남아 있습니다). 조문이 기준일에 시행 중인지는 Gate 1(R4)이 봅니다.
    """
    versions = {e.evidence_id for e in retrieval.nodes if e.source == "law_article"}
    on_path = sorted({
        (p.edge.rule_id, node_id)
        for p in blocking_paths(retrieval)
        if is_active(p.edge, as_of)
        for node_id in p.node_ids
        if node_id in versions and node_id != p.edge.rule_id
    })
    cited_pairs = [(r, v) for r, v in on_path if r in cited_ids and v in cited_ids]
    if not cited_pairs:
        return ["조문 주장에 기준일에 유효한 지정 경로 하나의 rule_id·조문 버전 근거가 함께 없음"]
    basis = [(r, v) for r, v in cited_pairs if is_basis_article(r, v)]
    if not basis:
        excluded = ", ".join(f"{r}의 {v}" for r, v in cited_pairs)
        return [f"규칙이 제외·면제로만 인용한 조문은 근거로 말할 수 없음: {excluded}"]

    expected = [article_sentence(r, v) for r, v in basis]
    if any(same_sentence(claim.text, sentence) for sentence in expected):
        return []
    return ["문장이 틀과 다름: 기대 " + " 또는 ".join(f"'{sentence}'" for sentence in expected)]


TEMPLATE_CHECKS = {"status": _check_status, "rule": _check_rule, "link": _check_link, "article": _check_article}


def _check_kind(
    claim: Claim, cited: list[Evidence], retrieval: RetrievalResult, as_of: date, since: date | None
) -> list[str]:
    """인용 근거로 정답 문장을 만들어 claim 문장과 대조하고, 어긋난 이유를 돌려줍니다."""
    check = TEMPLATE_CHECKS.get(claim.kind)
    if check is None:
        return [f"문장 틀이 없는 유형: {claim.kind}. 지금은 {', '.join(TEMPLATE_CHECKS)}만 쓸 수 있음"]

    cited_ids = {e.evidence_id for e in cited}
    problems = check(claim, cited_ids, retrieval, as_of, since)

    paths = [p for p in retrieval.paths if p.edge is not None]
    scope = [p for p in paths if p.edge.ingredient_id in cited_ids] or paths
    notice_ids = {p.edge.notice_doc_id for p in scope if p.edge.notice_doc_id}
    if notice_ids:  # 경로가 공고 ID를 알려 줄 때만 대조합니다(비어 있으면 확인하지 못함)
        problems += [
            f"공고 {e.evidence_id}는 이 성분의 지정 공고가 아님"
            for e in cited
            if e.source == "notice" and e.evidence_id not in notice_ids
        ]
    return problems


def _normalize(text: str) -> str:
    """줄바꿈과 연속 공백을 공백 하나로 봅니다."""
    return " ".join(text.split())


def _answer_mismatch(answer: str, sentences: list[str]) -> str | None:
    """claim 문장이 모두 답변에 있을 때, 답변이 그 문장들로만 순서대로 되어 있는지 봅니다."""
    if answer == " ".join(sentences):
        return None
    rest = answer
    for sentence in sentences:
        rest = rest.replace(sentence, " ", 1)
    if rest := _normalize(rest):
        return f"claims에 없는 내용이 답변에 있음: {rest}"
    return "답변 문장의 순서가 claims 순서와 다름"


def _unstated_designations(
    claims: list[Claim], retrieval: RetrievalResult, as_of: date, since: date | None
) -> str | None:
    """기준일에 지정 중인데 status 주장이 하나도 없는 성분을 찾습니다.

    문장을 썼는데 내용이 틀린 경우는 그 claim에서 이미 표시하므로 여기서는 빠진 것만 봅니다.
    """
    stated = {i for claim in claims if claim.kind == "status" for i in claim.evidence_ids}
    missing = sorted(
        ing for ing, status in ingredient_statuses(retrieval, as_of).items()
        if status == "DESIGNATED" and ing not in stated
    )
    if not missing:
        return None
    needed = ", ".join(f"'{status_sentence(as_of, ing, 'DESIGNATED', since)}'" for ing in missing)
    return f"지정 중인 성분의 상태 문장이 없음: 필요 {needed}"


def check_claims(draft: Draft, retrieval: RetrievalResult, as_of: date, since: date | None = None) -> ClaimReport:
    """초안의 주장마다 인용 ID가 검색 결과에 있는지, 유형에 맞는 근거를 인용했는지, 값이 맞는지 확인합니다."""
    evidence = {e.evidence_id: e for e in [*retrieval.chunks, *retrieval.nodes]}
    marks = set(MARK_PATTERN.findall(draft.answer))
    answer = _normalize(draft.answer)
    sentences = [_normalize(claim_sentence(claim)) for claim in draft.claims]

    checks = []
    for claim, sentence in zip(draft.claims, sentences, strict=True):
        missing = [i for i in claim.evidence_ids if i not in evidence]
        problems = []
        if missing:
            problems.append(f"검색에 없는 인용: {', '.join(missing)}")
        if claim.claim_id not in marks:
            problems.append("답변에 [claim_id] 표시가 없음")
        elif sentence not in answer:
            problems.append(f"답변 문장이 claim 문장과 다름: 기대 {sentence}")
        if claim.kind == "other":
            if not is_allowed_other_text(claim.text):
                problems.append("허용되지 않은 other 문구: shared/answer.py의 ALLOWED_OTHER_TEXTS에 있는 안내 문구만 쓸 수 있음")
        elif not claim.evidence_ids:
            problems.append("근거 ID가 없음")
        else:
            cited = [evidence[i] for i in claim.evidence_ids if i in evidence]
            problems += _check_kind(claim, cited, retrieval, as_of, since)
        checks.append(ClaimCheck(
            claim_id=claim.claim_id, supported=not problems, missing_ids=missing,
            note="; ".join(problems) or None,
        ))

    known = {c.claim_id for c in draft.claims}
    checks += [
        ClaimCheck(claim_id=mark, supported=False, note="claims에 없는 표시(근거 없는 주장)")
        for mark in sorted(marks - known)
    ]
    # 답변 전체의 문제는 "answer" 하나로 모읍니다.
    # 문장이 빠지거나 바뀐 claim은 위에서 표시했으므로, 그 밖의 차이(덧붙인 말, 순서, 중복)만 봅니다.
    answer_problems = []
    if sentences and all(s in answer for s in sentences) and (note := _answer_mismatch(answer, sentences)):
        answer_problems.append(note)
    if draft.claims and (note := _unstated_designations(draft.claims, retrieval, as_of, since)):
        answer_problems.append(note)
    if answer_problems:
        checks.append(ClaimCheck(claim_id="answer", supported=False, note="; ".join(answer_problems)))
    outside = [e.evidence_id for e in draft.evidence_path if e.evidence_id not in evidence]
    return ClaimReport(checks=checks, outside_path_ids=outside)
