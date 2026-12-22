"""사용자에게 보여 줄 answer를 claims에서 만듭니다.

추론(Writer)은 이 함수로 Draft.answer를 만들고, 검증(Gate 2)은 answer가 이 결과와 같은지 검사합니다.
claim.text는 그대로 사용자에게 보이므로 완성된 문장 하나로 씁니다.

status·rule claim의 문장 틀도 여기에 있습니다. 검증은 검색 결과와 기준일로 이 함수를 불러 정답 문장을 만들고
claim.text와 비교합니다. 문구를 바꾸려면 Writer와 함께 바꿉니다.
"""

import re
from collections.abc import Iterable, Mapping
from datetime import date

from shared.contracts.schemas import Claim, Evidence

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


# 조문 버전 ID(shared/graph/law.py: LAW-{law_key}-{조}-ALL-{시행일 YYYYMMDD})의 law_key → 법령명입니다.
# 원천 articles.json의 law 칸과 같아야 하며, 원천이 있는 환경에서는 시험이 대조합니다. 원천에 법령이 늘면 여기에도 더합니다.
LAW_NAMES: dict[str, str] = {
    "FOOD_SANIT": "식품위생법",
    "HEALTH_FOOD": "건강기능식품에 관한 법률",
    "IMPORT_ACT": "수입식품안전관리 특별법",
    "IMPORT_RULE": "수입식품안전관리 특별법 시행규칙",
    "NARCOTICS": "마약류 관리에 관한 법률",
    "PHARM": "약사법",
}

_ARTICLE_VERSION_ID = re.compile(r"^LAW-([A-Z_]+)-(제\d+조(?:의\d+)?)-ALL-\d{8}$")


def article_label(article_version_id: str) -> str | None:
    """조문 버전 ID에서 "약사법 제2조" 같은 이름을 만듭니다. 형식이 다르거나 모르는 법령이면 None입니다(지어내지 않습니다)."""
    match = _ARTICLE_VERSION_ID.match(article_version_id)
    if match is None or match.group(1) not in LAW_NAMES:
        return None
    return f"{LAW_NAMES[match.group(1)]} {match.group(2)}"


def article_sentence(rule_id: str, article_version_id: str) -> str:
    """kind="article" 문장 틀입니다. 근거(basis) 답변에서 규칙(호)이 가리키는 상위 법 조문 하나를 말합니다.

    한 규칙이 여러 조문을 가리킬 수 있어("44조의3①-1"은 마약류 관리에 관한 법률 제2조와 제5조의2), 조문 하나가 유일한 근거라고
    읽히지 않게 "~ 중에는 다음이 있습니다"로 씁니다. 조문마다 한 문장입니다.
    ID만으로 문장이 정해지므로, 검증은 검색 경로의 (rule_id, 조문 버전 ID)로 같은 문장을 다시 만들어 대조할 수 있습니다.
    이름을 만들 수 없으면 버전 ID만 씁니다.
    """
    label = article_label(article_version_id)
    target = f"{label}({article_version_id})" if label else article_version_id
    return f"규칙 {rule_id}의 상위 법 근거 조문 중에는 다음이 있습니다: {target}."


# 시행규칙 제44조의3이 인용하지만 근거가 아니라 "제외"나 "면제"의 대상으로 적은 조문입니다(규칙 ID, 법령 키, 조).
# 원문 대조(2026-09-30 시행본): ①-2는 약사법 제2조제4호·제5호를 근거로 하고 "식품위생법 제2조제1호에 따른 식품 및 건강기능식품에 관한
# 법률 제3조제1호에 따른 건강기능식품의 원료·성분은 제외한다"고 적었고, ①-6은 "제27조제1항제10호가목에 따른 서류를 제출한 경우는
# 제외한다"고 적었습니다. 이 조문들은 상위 법 근거 문장으로 말하지 않습니다(`shared/graph/law.py`의 CITES에는 그대로 있습니다).
NOT_BASIS_ARTICLES: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("44조의3①-2", "FOOD_SANIT", "제2조"),
        ("44조의3①-2", "HEALTH_FOOD", "제3조"),
        ("44조의3①-6", "IMPORT_RULE", "제27조"),
    }
)


def is_basis_article(rule_id: str, article_version_id: str) -> bool:
    """규칙이 인용한 조문이 근거 조문인지 봅니다. 제외·면제로만 인용된 조문이면 False입니다. 형식을 모르는 ID는 True로 둡니다."""
    match = _ARTICLE_VERSION_ID.match(article_version_id)
    return match is None or (rule_id, match.group(1), match.group(2)) not in NOT_BASIS_ARTICLES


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


# ---- law 질문(법·제도 일반 질문)의 답변 틀 ----
# 설명 문장만 LLM이 쓰고, 나머지는 모두 코드가 만듭니다. 답변 한 덩어리의 모양(명세 5절):
#
#     {설명 문장} [c1].
#       원문: "{quote}"
#       출처: {조문} ({url 또는 "원문 URL 없음"}), 시행일 {effective_date}
#     (맨 끝) 이 안내는 공식 자료 기준이며 법률 자문이 아닙니다.
#
# Writer는 compose_law_answer로 answer와 quote를 만들고, 검증(check_law)은 answer가 이 결과와 같은지 봅니다.

LAW_DISCLAIMER = "이 안내는 공식 자료 기준이며 법률 자문이 아닙니다."
NO_BASIS_MESSAGE = "질문과 관련된 조문 근거를 찾지 못해 답하지 않습니다. 법적 판단이 필요하면 담당 기관에 확인해 주세요."
NO_URL_TEXT = "원문 URL 없음"
NO_DATE_TEXT = "확인되지 않음"

_ARTICLE_IN_VERSION_ID = re.compile(r"-(제\d+조(?:의\d+)?)-")


def normalize_space(text: str) -> str:
    """줄바꿈과 연속 공백을 공백 하나로 봅니다."""
    return " ".join(text.split())


def cut_quote(chunk_text: str, start: int, end: int) -> str:
    """청크 원문에서 [start, end) 구간을 잘라 quote로 씁니다. 줄바꿈·연속 공백만 공백 하나로 정리합니다.

    LLM은 인용할 구간(위치)만 고르고 글자는 코드가 원문에서 가져옵니다. 그래서 따옴표·ㆍ·띄어쓰기가 바뀔 수 없습니다.
    """
    if not 0 <= start < end <= len(chunk_text):
        raise ValueError(f"인용 구간이 청크 범위({len(chunk_text)}자) 밖입니다: [{start}, {end})")
    return normalize_space(chunk_text[start:end])


def source_label(chunk: Evidence) -> str:
    """출처 줄에 쓰는 조문 이름입니다. 버전 ID(LAW-…-제44조의3-ALL-…)에서 조문 번호를 읽고, 못 읽으면 청크 ID를 씁니다.

    법령명은 Evidence에 없어 아직 보이지 못합니다(계약에 칸을 더하려면 shared/ 3인 리뷰가 필요합니다).
    """
    match = _ARTICLE_IN_VERSION_ID.search(chunk.node_id or "")
    return f"{match.group(1)} ({chunk.evidence_id})" if match else chunk.evidence_id


def source_line(chunk: Evidence | None, evidence_id: str) -> str:
    if chunk is None:  # 검색에 없는 인용입니다. L1이 반려하므로 이 줄은 답변으로 나가지 않습니다.
        return f"  출처: {evidence_id} ({NO_URL_TEXT}), 시행일 {NO_DATE_TEXT}"
    effective = chunk.effective_date.isoformat() if chunk.effective_date else NO_DATE_TEXT
    return f"  출처: {source_label(chunk)} ({chunk.url or NO_URL_TEXT}), 시행일 {effective}"


def explanation_block(claim: Claim, chunks: Mapping[str, Evidence]) -> list[str]:
    """설명 claim 하나의 줄들입니다. quote와 출처는 claim의 인용 ID에서 코드가 채웁니다."""
    lines = [claim_sentence(claim)]
    if claim.quote:
        lines.append(f'  원문: "{normalize_space(claim.quote)}"')
    lines += [source_line(chunks.get(i), i) for i in claim.evidence_ids]
    return lines


def compose_law_answer(claims: Iterable[Claim], chunks: Mapping[str, Evidence]) -> str:
    """claims 순서대로 인용 덩어리를 줄바꿈으로 잇고, 맨 끝에 법률 자문 고지문을 붙입니다."""
    lines: list[str] = []
    for claim in claims:
        if claim.kind == "explanation":
            lines += explanation_block(claim, chunks)
        else:
            lines.append(claim_sentence(claim))
    return "\n".join([*lines, LAW_DISCLAIMER])


def answer_blocks(answer: str, claims: Iterable[Claim]) -> tuple[dict[str, list[str]], list[str]]:
    """answer를 claim별 줄 묶음과 어느 claim에도 속하지 않는 줄로 나눕니다.

    묶음은 claim 문장 줄에서 시작해 들여쓴 줄(원문·출처)로 이어집니다. 고지문은 어느 쪽에도 넣지 않습니다.
    """
    first_line = {claim_sentence(c): c.claim_id for c in claims}
    blocks: dict[str, list[str]] = {}
    loose: list[str] = []
    current: str | None = None
    for line in answer.split("\n"):
        if line in first_line:
            current = first_line[line]
            blocks[current] = [line]
        elif line.startswith("  ") and current is not None:
            blocks[current].append(line)
        elif line.strip() and line != LAW_DISCLAIMER:
            current = None
            loose.append(line)
        else:
            current = None
    return blocks, loose


def rebuild_law_answer(answer: str, old_claims: Iterable[Claim], new_claims: Iterable[Claim]) -> str:
    """출력 레일이 claim을 지우거나 문장을 낮춘 뒤 answer를 다시 만듭니다. 원문·출처 줄은 원래 answer의 것을 그대로 씁니다."""
    old_claims, new_claims = list(old_claims), list(new_claims)
    blocks, _ = answer_blocks(answer, old_claims)
    lines: list[str] = []
    for claim in new_claims:
        block = blocks.get(claim.claim_id, [])
        lines += [claim_sentence(claim), *block[1:]]
    return "\n".join([*lines, LAW_DISCLAIMER])
