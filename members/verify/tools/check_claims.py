"""주장↔근거 대조: 인용 ID, 빈칸, 주장별 근거, 근거 간 충돌을 검사합니다.

판정(통과·재검색·보류)은 하지 않고 검사 결과만 돌려줍니다. 판정은 decide_hold가 맡습니다.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from shared.contracts.schemas import Draft, Evidence, RetrievalResult

from ..schemas_v0 import Claim, Gate1Result, IngredientJudgement

# 주장 하나가 근거 하나로 뒷받침되는지 판단하는 함수입니다. LLM 판정기로 바꿔 끼울 수 있습니다.
Judge = Callable[[str, Evidence], bool]

# graph_schema.md 6절의 ID(MFDS-PRD-…, MFDS-BLK-…, LAW-…, DOC-…)처럼 대문자 접두어와 하이픈으로 된 값입니다.
CITATION_PATTERN = re.compile(r"\b[A-Z]{2,}(?:-[A-Za-z0-9_.]+)+")
# 코드가 채워야 하는 빈칸 키입니다. 템플릿 형식이 정해지면 맞춥니다: {notice_no}, {{notice_no}}
SLOT_PATTERN = re.compile(r"\{\{?\s*[A-Za-z_][A-Za-z0-9_]*\s*\}?\}")
# 제44조의3의 호 번호입니다. 같은 노드를 두고 근거끼리 호가 다르면 충돌(R6)로 봅니다.
ITEM_PATTERN = re.compile(r"제\s*(\d+)\s*호")

# 기본 판정기에서 주장의 글자 2-gram 중 근거에 들어 있어야 하는 비율입니다.
SUPPORT_THRESHOLD = 0.4


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"[\W_]+", "", text.lower())
    return {compact[i : i + 2] for i in range(len(compact) - 1)}


def lexical_judge(claim: str, evidence: Evidence) -> bool:
    """주장의 글자 2-gram이 근거 원문에 충분히 들어 있으면 뒷받침으로 봅니다.

    조사가 붙는 한국어에서 단어 단위보다 덜 흔들리지만, 뜻의 반대(지정↔해제)는 구분하지 못합니다.
    LLM 판정기가 정해지기 전까지 쓰는 오프라인 기본값입니다.
    """
    claim_grams = _bigrams(claim)
    if not claim_grams:
        return False
    covered = len(claim_grams & _bigrams(evidence.text)) / len(claim_grams)
    return covered >= SUPPORT_THRESHOLD


@dataclass
class ClaimCheck:
    """주장 하나와 그 주장을 뒷받침한 근거 ID입니다."""

    claim: str
    supporting_ids: list[str] = field(default_factory=list)

    @property
    def supported(self) -> bool:
        return bool(self.supporting_ids)


@dataclass
class ClaimReport:
    """check_claims의 검사 결과입니다."""

    claims: list[ClaimCheck]
    unknown_citations: list[str]
    unfilled_slots: list[str]
    conflicts: list[tuple[str, str]]

    @property
    def unsupported_claims(self) -> list[str]:
        return [check.claim for check in self.claims if not check.supported]


def _known_ids(retrieval: RetrievalResult) -> set[str]:
    ids = {chunk.evidence_id for chunk in retrieval.chunks}
    ids |= {chunk.node_id for chunk in retrieval.chunks if chunk.node_id}
    ids |= set(retrieval.entities)
    ids |= {node for path in retrieval.paths for node in path}
    return ids


def _find_conflicts(chunks: list[Evidence]) -> list[tuple[str, str]]:
    """같은 노드를 가리키는 근거끼리 호 번호가 다르면 짝으로 돌려줍니다."""
    items_by_node: dict[str, list[tuple[str, set[str]]]] = {}
    for chunk in chunks:
        items = set(ITEM_PATTERN.findall(chunk.text))
        if chunk.node_id and items:
            items_by_node.setdefault(chunk.node_id, []).append((chunk.evidence_id, items))

    conflicts = []
    for entries in items_by_node.values():
        for i, (left_id, left_items) in enumerate(entries):
            for right_id, right_items in entries[i + 1 :]:
                if left_items != right_items:
                    conflicts.append((left_id, right_id))
    return conflicts


def check_claims(
    draft: Draft,
    retrieval: RetrievalResult,
    judge: Judge = lexical_judge,
) -> ClaimReport:
    """초안의 주장마다 검색된 근거와 대조합니다.

    - 초안의 근거는 검색 결과에 있는 것만 인정하고, 원문은 검색 결과 쪽 텍스트로 대조합니다.
    - 답변·주장에 적힌 ID와 evidence_path의 ID가 검색 결과에 없으면 unknown_citations에 넣습니다.
    - 충돌은 초안이 인용하지 않은 근거까지 포함해 검색 결과 전체에서 찾습니다.
    """
    retrieved = {chunk.evidence_id: chunk for chunk in retrieval.chunks}
    known = _known_ids(retrieval)

    unknown = [e.evidence_id for e in draft.evidence_path if e.evidence_id not in retrieved]
    written = " ".join([draft.answer, *draft.claims])
    unknown += [cid for cid in CITATION_PATTERN.findall(written) if cid not in known]
    unknown = list(dict.fromkeys(unknown))

    cited = [retrieved[e.evidence_id] for e in draft.evidence_path if e.evidence_id in retrieved]
    checks = [
        ClaimCheck(claim, [e.evidence_id for e in cited if judge(claim, e)])
        for claim in draft.claims
    ]

    return ClaimReport(
        claims=checks,
        unknown_citations=unknown,
        unfilled_slots=SLOT_PATTERN.findall(written),
        conflicts=_find_conflicts(retrieval.chunks),
    )


# ---------------------------------------------------------------------------
# Gate 2 v0: 구조화된 주장(Claim) 대조. 판정 규칙 v0 문서 3장을 따릅니다 [v0 제안].
# ---------------------------------------------------------------------------

# 주장 유형마다 인용해야 하는 근거 종류(ID 접두어)입니다.
EVIDENCE_PREFIXES: dict[str, tuple[str, ...]] = {
    "status": ("MFDS-BLK",),
    "date": ("MFDS-BLK", "MFDS-PRD"),
    "rule": ("MFDS-BLK",),
    "notice": ("MFDS-BLK",),
    "condition": ("MFDS-BLK",),
    "article": ("LAW",),
    "disposition": ("LAW", "DOC"),
    "explanation": ("DOC", "LAW", "MFDS-BLK", "MFDS-PRD"),
}
# 상태·날짜·호·공고번호·조건은 그 성분의 Gate 1 판정과 비교합니다.
INGREDIENT_KINDS = {"status", "date", "rule", "notice", "condition"}
DATE_SLOTS = ("designated_at", "revoked_at")
DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
# 상태 빈칸 값이 없을 때 문장에서 상태를 읽는 순서입니다. 앞에 있는 표현이 먼저입니다.
STATUS_WORDS = (
    ("지정 전", "NOT_YET_DESIGNATED"),
    ("해제", "REVOKED"),
    ("지정 중", "DESIGNATED"),
    ("차단 대상", "DESIGNATED"),
    ("지정됐", "DESIGNATED"),
    ("지정되어", "DESIGNATED"),
)


@dataclass
class Gate2Report:
    """R5(재작성 대상)와 unsupported(근거와 맞지 않는 주장)를 나눠 담습니다."""

    r5: list[str] = field(default_factory=list)
    unsupported: list[tuple[str, str]] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.r5 and not self.unsupported

    @property
    def unsupported_claims(self) -> list[str]:
        return list(dict.fromkeys(claim for claim, _ in self.unsupported))


def _claimed_status(claim: Claim) -> str | None:
    if "status" in claim.slots:
        return claim.slots["status"]
    return next((status for word, status in STATUS_WORDS if word in claim.text), None)


def _check_against_ingredient(claim: Claim, j: IngredientJudgement) -> list[str]:
    """주장 하나를 그 성분의 Gate 1 판정과 비교해 어긋난 이유를 돌려줍니다."""
    problems = []
    if claim.kind == "status":
        claimed = _claimed_status(claim)
        if claimed is None or claimed != j.status:
            problems.append(f"상태 불일치: 주장 {claimed}, 판정 {j.status}")

    known_dates = {d for d in (j.designated_at, j.revoked_at) if d}
    for key in DATE_SLOTS:
        if key in claim.slots and date.fromisoformat(claim.slots[key]) != getattr(j, key):
            problems.append(f"날짜 불일치: {key}")
    for written in DATE_PATTERN.findall(claim.text):
        if date.fromisoformat(written) not in known_dates:
            problems.append(f"날짜 불일치: {written}")

    if claim.kind == "rule":
        if claim.slots.get("rule_item") != j.rule_item:
            problems.append("호 불일치")
        if "rule_version" in claim.slots and claim.slots["rule_version"] != j.rule_version:
            problems.append("호 버전 불일치")
    if claim.kind == "condition" and (not j.condition_text or j.condition_text not in claim.text):
        problems.append("조건 문구 누락")
    return problems


def check_structured_claims(
    answer: str,
    claims: list[Claim],
    gate1: Gate1Result,
    retrieved_ids: set[str],
    query_as_of: date | None = None,
    data_as_of: date | None = None,
    disposition_status: str = "UNKNOWN",
) -> Gate2Report:
    """주장마다 인용 ID·빈칸·근거 종류·Gate 1 판정 일치를 검사합니다.

    - 검색 결과에 없는 인용, 값이 없는 빈칸, 공고번호 불일치, 수집일 문구 누락은 R5(재작성)입니다.
    - 인용 없음, 근거 종류 불일치, 상태·날짜·호·조건 불일치, 미검증 처분 근거는 unsupported입니다.
    - 빈칸 키는 주장의 slots에 값이 있으면 채워진 것으로 봅니다(코드가 채움).
    """
    report = Gate2Report()
    judgements = {j.ingredient_id: j for j in gate1.ingredients if j.ingredient_id}

    filled = {key for claim in claims for key in claim.slots}
    for slot in SLOT_PATTERN.findall(" ".join([answer, *(c.text for c in claims)])):
        if slot.strip("{} ") not in filled:
            report.r5.append(f"빈칸 미채움: {slot}")

    notice = f"자료 수집일 {data_as_of.isoformat()}" if data_as_of else None
    if query_as_of and data_as_of and query_as_of > data_as_of and notice not in answer:
        report.r5.append("수집일 기준 문구 누락")

    for claim in claims:
        report.r5 += [f"검색에 없는 인용: {cid}" for cid in claim.cited_ids if cid not in retrieved_ids]

        if not claim.cited_ids:
            report.unsupported.append((claim.text, "인용 없음"))
            continue
        if not any(cid.startswith(EVIDENCE_PREFIXES[claim.kind]) for cid in claim.cited_ids):
            report.unsupported.append((claim.text, "근거 종류 불일치"))
            continue
        if claim.kind == "disposition" and disposition_status != "VERIFIED":
            report.unsupported.append((claim.text, f"개별 처분 근거 {disposition_status}"))
            continue
        if claim.kind not in INGREDIENT_KINDS:
            continue

        j = judgements.get(claim.ingredient_id)
        if j is None:
            report.unsupported.append((claim.text, "성분 판정 없음"))
            continue
        if claim.kind == "notice" and claim.slots.get("notice_no") != j.notice_no:
            report.r5.append(f"공고번호 불일치: {claim.text}")
            continue
        report.unsupported += [(claim.text, p) for p in _check_against_ingredient(claim, j)]

    report.r5 = list(dict.fromkeys(report.r5))
    return report
