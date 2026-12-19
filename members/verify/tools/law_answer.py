"""`law` 질문(법·제도 일반 질문)의 답변 틀입니다. 설명 문장만 LLM이 쓰고, 나머지는 모두 코드가 만듭니다.

답변 한 덩어리의 모양(명세 5절):

    {설명 문장} [c1].
      원문: "{quote}"
      출처: {조문} ({url 또는 "원문 URL 없음"}), 시행일 {effective_date}
    (맨 끝) 이 안내는 공식 자료 기준이며 법률 자문이 아닙니다.

Writer는 이 모듈로 answer와 quote를 만들고, 검증(check_law)은 answer가 이 결과와 같은지 봅니다.
이 틀은 원래 shared/answer.py에 있어야 하지만 shared/ 변경은 3인 리뷰라서, 합의 전까지 검증 쪽에 둡니다.
"""

import re
from collections.abc import Iterable, Mapping

from shared.answer import claim_sentence
from shared.contracts.schemas import Claim, Evidence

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
