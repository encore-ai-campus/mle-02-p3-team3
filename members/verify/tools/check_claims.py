"""주장↔근거 대조(Gate 2): answer와 claims의 일치, 인용 ID, 주장 유형별 근거와 값 일치를 검사합니다.

판정(통과·재검색·보류)은 하지 않고 주장별 결과만 돌려줍니다. 판정은 decide_hold가 맡습니다.
근거 종류는 ID 접두어가 아니라 Evidence.source와 경로의 rule_id로 판단합니다(호 노드 ID 형식이 미정이라).
"""

import re
from dataclasses import dataclass, field
from datetime import date

from shared.answer import claim_sentence, is_allowed_other_text
from shared.contracts.schemas import (
    Claim,
    ClaimCheck,
    Draft,
    Evidence,
    PathEdge,
    RetrievalResult,
)

from .timeline import ingredient_statuses

MARK_PATTERN = re.compile(r"\[(c\d+)\]")
# 2023-07-03, 2023.07.03, 2023. 7. 3., 2023/07/03, 2023년 7월 3일. "제2023-45-1호" 같은 공고 번호는 날짜로 읽지 않습니다.
DATE_PATTERN = re.compile(
    r"(?<!\d)(\d{4})\s*(?:[-./]|년)\s*(\d{1,2})\s*(?:[-./]|월)\s*(\d{1,2})(?!\d)(?!\s*호)"
)
ITEM_PATTERN = re.compile(r"제\s*(\d+)\s*호")
_PARAGRAPH = r"(?:제?\s*(\d+)\s*항|([①-⑳]))"  # "제2항" 또는 "②"
PARAGRAPH_PATTERN = re.compile(_PARAGRAPH)
PARAGRAPH_ITEM_PATTERN = re.compile(_PARAGRAPH + r"\s*(?:의\s*)?(?:제\s*(\d+)\s*호|-\s*(\d+))")
RULE_ID_PATTERN = re.compile(r"([①-⑳])-(\d+)$")  # 44조의3①-2 → (①, 2)
NEGATION_PATTERN = re.compile(r"아니|아닌|아님|아닙|않|(?:대상|이력|내역|기록|적)(?:이|은|도|에)?\s*없")
NOT_REVOKED_PATTERN = re.compile(
    r"해제(?:되지|하지)\s*(?:는|도)?\s*(?:않|아니)|해제(?:된|한)?\s*(?:적|이력|기록|내역)(?:이|은|도)?\s*없"
)

STATUS_SOURCES = {"block_product", "block_ingredient"}
DATE_SOURCES = {"block_ingredient", "notice"}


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


def _claimed_status(text: str) -> str | None:
    rest, not_revoked = NOT_REVOKED_PATTERN.subn("", text)
    if not_revoked:  # "해제되지 않았다"는 해제 주장이 아니라 지정 중 주장입니다
        return _claimed_status(rest) or "DESIGNATED"
    negated = bool(NEGATION_PATTERN.search(text))
    if "해제" in text:
        return "REVOKED"
    if "지정 전" in text or "지정되지" in text:
        return "NOT_YET_DESIGNATED"
    if "차단" in text or "지정" in text:
        return "NOT_BLOCKED" if negated else "DESIGNATED"
    return None


def _status_matches(claimed: str, actual: str) -> bool:
    if claimed == "NOT_BLOCKED":
        return actual in ("REVOKED", "NOT_YET_DESIGNATED")
    return claimed == actual


def _check_item_numbers(text: str, cited_rule_ids: set[str]) -> list[str]:
    """문장에 쓴 "제N호"가 인용한 호 노드(rule_id 끝의 -N)와 같은지 봅니다."""
    cited = {tail for i in cited_rule_ids if (tail := i.rpartition("-")[2]).isdigit()}
    written = set(ITEM_PATTERN.findall(text))
    if not cited or written <= cited:
        return []
    def show(numbers: set[str]) -> str:
        return ", ".join(f"제{n}호" for n in sorted(numbers, key=int))

    return [f"호 불일치: 주장 {show(written)}, 인용 근거 {show(cited)}"]


def _paragraph_number(arabic: str | None, circled: str | None) -> int:
    return int(arabic) if arabic else ord(circled) - ord("①") + 1


def _check_paragraphs(text: str, cited_rule_ids: set[str]) -> list[str]:
    """문장에 항이 적혀 있으면 인용한 rule_id의 항과, 항·호가 함께 적혀 있으면 그 쌍과 같은지 봅니다."""
    cited = {
        (_paragraph_number(None, m[1]), int(m[2])) for i in cited_rule_ids if (m := RULE_ID_PATTERN.search(i))
    }
    if not cited:
        return []
    written = {_paragraph_number(m[1], m[2]) for m in PARAGRAPH_PATTERN.finditer(text)}
    pairs = {(_paragraph_number(m[1], m[2]), int(m[3] or m[4])) for m in PARAGRAPH_ITEM_PATTERN.finditer(text)}
    if written <= {paragraph for paragraph, _ in cited} and pairs <= cited:
        return []
    paired = {paragraph for paragraph, _ in pairs}
    claimed = [f"제{p}항 제{i}호" for p, i in sorted(pairs)] + [f"제{p}항" for p in sorted(written - paired)]
    evidence = [f"제{p}항 제{i}호" for p, i in sorted(cited)]
    return [f"항 불일치: 주장 {', '.join(claimed)}, 인용 근거 {', '.join(evidence)}"]


def _check_dates(text: str, allowed: set[date]) -> list[str]:
    problems = []
    for found in DATE_PATTERN.finditer(text):
        try:
            written = date(*map(int, found.groups()))
        except ValueError:
            problems.append(f"없는 날짜: {found.group()}")
            continue
        if written not in allowed:
            problems.append(f"날짜 불일치: {written}")
    return problems


def _check_kind(claim: Claim, cited: list[Evidence], retrieval: RetrievalResult, as_of: date) -> list[str]:
    """주장 유형별로 인용 근거의 종류와 값을 대조해 어긋난 이유를 돌려줍니다."""
    problems: list[str] = []
    all_paths = [p for p in retrieval.paths if p.edge is not None]
    cited_ids = {e.evidence_id for e in cited}
    cited_ingredients = {p.edge.ingredient_id for p in all_paths if p.edge.ingredient_id in cited_ids}
    scope = [p for p in all_paths if not cited_ingredients or p.edge.ingredient_id in cited_ingredients]
    rule_ids = {p.edge.rule_id for p in scope}
    sources = {e.source for e in cited}

    if claim.kind == "status":
        if not sources & STATUS_SOURCES:
            problems.append("상태 주장에 제품·성분 근거가 없음")
        claimed = _claimed_status(claim.text)
        statuses = ingredient_statuses(retrieval, as_of)
        actual = {s for ing, s in statuses.items() if not cited_ingredients or ing in cited_ingredients}
        if claimed is None:
            problems.append("상태 표현을 읽지 못함")
        elif actual and not all(_status_matches(claimed, s) for s in actual):
            problems.append(f"상태 불일치: 주장 {claimed}, 기준일 판정 {', '.join(sorted(actual))}")
    elif claim.kind == "date" and not sources & DATE_SOURCES:
        problems.append("날짜 주장에 지정·해제일을 가진 성분 근거나 공고가 없음")
    elif claim.kind == "rule":
        if cited_ids & rule_ids:
            problems += _check_item_numbers(claim.text, cited_ids & rule_ids)
            problems += _check_paragraphs(claim.text, cited_ids & rule_ids)
        else:
            problems.append("호 주장에 경로의 rule_id 근거가 없음")
    elif claim.kind == "article" and not any(
        e.source == "law_article" and e.evidence_id not in rule_ids for e in cited
    ):
        problems.append("조문 주장에 상위 법 조문 근거가 없음")
    elif claim.kind == "condition":
        conditions = [p.condition_text for p in scope if p.condition_text]
        if not conditions or not any(c in claim.text for c in conditions):
            problems.append("조건 문구가 근거의 condition_text와 다름")

    notice_ids = {p.edge.notice_doc_id for p in scope if p.edge.notice_doc_id}
    if notice_ids:  # 경로가 공고 ID를 알려 줄 때만 대조합니다(비어 있으면 확인하지 못함)
        problems += [
            f"공고 {e.evidence_id}는 이 성분의 지정 공고가 아님"
            for e in cited
            if e.source == "notice" and e.evidence_id not in notice_ids
        ]

    edges: list[PathEdge] = [p.edge for p in scope]
    allowed = {as_of}
    allowed |= {d for e in edges for d in (e.valid_from, e.valid_to) if d}
    allowed |= {p.product_registered_at for p in scope if p.product_registered_at}
    allowed |= {d for e in cited for d in (e.effective_date, e.effective_to) if d}
    return problems + _check_dates(claim.text, allowed)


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


def check_claims(draft: Draft, retrieval: RetrievalResult, as_of: date) -> ClaimReport:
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
            problems += _check_kind(claim, cited, retrieval, as_of)
        checks.append(ClaimCheck(
            claim_id=claim.claim_id, supported=not problems, missing_ids=missing,
            note="; ".join(problems) or None,
        ))

    known = {c.claim_id for c in draft.claims}
    checks += [
        ClaimCheck(claim_id=mark, supported=False, note="claims에 없는 표시(근거 없는 주장)")
        for mark in sorted(marks - known)
    ]
    # 문장이 빠지거나 바뀐 claim은 위에서 표시했습니다. 여기서는 그 밖의 차이(덧붙인 말, 순서, 중복)를 봅니다.
    if sentences and all(s in answer for s in sentences) and (note := _answer_mismatch(answer, sentences)):
        checks.append(ClaimCheck(claim_id="answer", supported=False, note=note))
    outside = [e.evidence_id for e in draft.evidence_path if e.evidence_id not in evidence]
    return ClaimReport(checks=checks, outside_path_ids=outside)
