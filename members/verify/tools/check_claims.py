"""주장↔근거 대조: 인용 ID, 빈칸, 주장별 근거, 근거 간 충돌을 검사합니다.

판정(통과·재검색·보류)은 하지 않고 검사 결과만 돌려줍니다. 판정은 decide_hold가 맡습니다.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from shared.contracts.schemas import Draft, Evidence, RetrievalResult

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
