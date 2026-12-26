"""law 질문의 LLM Writer: LLM은 "어느 청크의 어느 문장 조각을 어떻게 풀어 쓸지"만 고르고, 인용 글자와 답변 조립은 코드가 합니다.

코드가 청크를 문장 조각 (0), (1), ...로 나눠 보여 주고, LLM은 청크 ID, 조각 번호 범위, 설명 한 문장과 "직접 답하는 구절이 있는지(answerable)"를 냅니다.
코드는 조각의 원문 위치를 이어 quote로 쓰고(cut_quote), claim_id를 붙이고, 개수 상한을 지키고, 답변을 조립합니다.
그래서 LLM이 원문에 없는 글자를 인용으로 내놓을 수 없고, 인용이 낱말 가운데서 잘리지도 않습니다. 설명 문장이 인용의 뜻을 넘는지는
이 모듈이 아니라 law 관문(L1~L8)과 평가가 봅니다.

(2026-12-20 실측: 글자 위치를 LLM이 세게 했더니 위치 유효율 60%, 유효한 위치도 낱말 가운데서 잘려 설명을 받치지 못하는 인용이 나와 이 방식으로 바꿨습니다.)

실제 호출은 shared.llm.complete_json 한 곳을 거치며 질문과 청크 원문이 OpenAI로 전송됩니다. 키가 없거나 호출이 실패하면
빈 목록을 돌려주고, law_writer_node는 이를 "근거 없음" 보류(R2)로 닫습니다(근거 없는 답이 나가지 않는 쪽으로 실패합니다).
"""

import re
from collections.abc import Callable
from datetime import date

from pydantic import BaseModel, ConfigDict

from members.search.tools.law_search import missing_item
from members.verify.tools.check_law import (
    MAX_EXPLANATIONS,
    MAX_SENTENCE_CHARS,
    QUOTE_MAX_CHARS,
    law_chunks,
)
from shared.answer import cut_quote
from shared.contracts.schemas import Claim, Evidence, RetrievalResult
from shared.contracts.state import GraphState

MAX_CHUNKS_IN_PROMPT = 20  # 프롬프트에 싣는 청크 수. 검색 순서 그대로 앞에서부터 자릅니다. 검색의 LAW_MAX_CHUNKS와 같게 둡니다.
MAX_SEGMENTS_PER_PICK = 3  # 한 인용이 이을 수 있는 문장 조각 수. 길게 이을수록 설명이 인용의 뜻을 넘기 쉽습니다.

# 문장 끝: 한글·닫는 괄호·따옴표 뒤의 마침표. "1." 같은 번호와 "2026. 5. 26." 같은 날짜의 점은 숫자 뒤라 자르지 않고, 목 번호 "가."는 아래에서 뺍니다.
_ITEM_LETTERS = "가나다라마바사아자차카타파하"  # 목 번호("가.", "나.")는 문장 끝이 아닙니다.
_SENTENCE_END = re.compile(rf"(?<=[가-힣)\]”\"'])(?<!\s[{_ITEM_LETTERS}])(?<!^[{_ITEM_LETTERS}])[.!?](?=\s|$)")

SYSTEM_PROMPT = f"""너는 해외직구 반입 안내 서비스의 법령 설명 작성기다. 질문에 직접 답하는 조문 구절을 고르고, 그 구절을 풀어 쓴 짧은 설명을 쓴다.

입력은 질문과 조문 청크 목록이다. 각 청크는 chunk_id와 번호가 붙은 문장 조각 (0), (1), ...로 나뉘어 있다.
answerable: 청크 안에 질문에 **직접** 답하는 구절이 있으면 true. 질문과 주제만 비슷하거나, 질문이 묻는 사실(이유·절차·기간·처분 등)이 청크에 없으면 false.
picks: answerable이 true일 때만 채운다(최대 {MAX_EXPLANATIONS}개). false면 빈 목록이다. 각 pick은 다음을 가진다.
  chunk_id: 목록에 있는 chunk_id만 쓴다. 지어내지 않는다.
  from_segment, to_segment: 근거가 되는 문장 조각 번호(둘 다 포함). 한 조각이면 같은 번호. 최대 {MAX_SEGMENTS_PER_PICK}조각까지 잇는다.
  explanation: 그 구절을 풀어 쓴 한 문장({MAX_SENTENCE_CHARS}자 이내). 구절에 없는 숫자·조문 번호·기관·예외를 더하지 않는다. 반입 가능 여부를 판단하지 않는다.
    explanation에는 그 pick이 고른 구절에 있는 낱말과 내용만 쓴다. 구절이 "제1호"처럼 다른 호를 번호로만 가리키면, 설명도 번호로만 말한다.
    그 호가 무엇인지 답에 필요하면 그 호의 청크를 따로 pick으로 골라, 그 pick의 설명에서 말한다.
억지로 채우지 않는다. 확신이 없으면 answerable을 false로 한다."""


class _Strict(BaseModel):
    """OpenAI 구조화 응답(strict)은 추가 속성 금지와 모든 칸 필수를 요구합니다. 기본값을 두지 않습니다."""

    model_config = ConfigDict(extra="forbid")


class LawPick(_Strict):
    chunk_id: str
    from_segment: int
    to_segment: int
    explanation: str


class LawPicks(_Strict):
    answerable: bool
    picks: list[LawPick]


def split_segments(text: str) -> list[tuple[int, int]]:
    """청크 원문을 문장 조각으로 나눈 (start, end) 목록입니다. 글자는 원문 그대로이고 위치만 셉니다(코드가 셉니다, LLM이 아닙니다)."""
    spans, start = [], 0
    for match in _SENTENCE_END.finditer(text):
        end = match.end()
        if text[start:end].strip():
            spans.append((start, end))
        start = end
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans or [(0, len(text))]


def build_user_prompt(question: str, chunks: list[Evidence]) -> str:
    lines = [f"질문: {question}", "", "청크:"]
    for chunk in chunks[:MAX_CHUNKS_IN_PROMPT]:
        lines.append(f"[chunk_id={chunk.evidence_id}]")
        lines += [f"({n}) {' '.join(chunk.text[s:e].split())}" for n, (s, e) in enumerate(split_segments(chunk.text))]
        lines.append("")
    return "\n".join(lines)


def claims_from_picks(picks: list[LawPick], chunks: list[Evidence]) -> list[Claim]:
    """LLM의 선택을 claim으로 바꿉니다. 목록에 없는 청크, 범위를 벗어난 조각 번호, 너무 긴 연결, 빈 설명은 버립니다.

    인용 글자는 조각의 원문 위치를 코드가 이어서 자릅니다(cut_quote). 그래서 낱말 가운데서 잘리거나 원문에 없는 글자가 들어갈 수 없습니다.
    """
    by_id = {c.evidence_id: c for c in chunks[:MAX_CHUNKS_IN_PROMPT]}
    claims: list[Claim] = []
    for pick in picks:
        chunk = by_id.get(pick.chunk_id)
        explanation = pick.explanation.strip()
        if chunk is None or not explanation:
            continue
        spans = split_segments(chunk.text)
        first, last = pick.from_segment, pick.to_segment
        if not (0 <= first <= last < len(spans)) or last - first + 1 > MAX_SEGMENTS_PER_PICK:
            continue
        try:
            quote = cut_quote(chunk.text, spans[first][0], spans[last][1])
        except ValueError:
            continue
        claims.append(
            Claim(claim_id=f"c{len(claims) + 1}", text=explanation, kind="explanation", evidence_ids=[chunk.evidence_id], quote=quote)
        )
        if len(claims) == MAX_EXPLANATIONS:
            break
    return claims


def missing_item_claims(question: str, chunks: list[Evidence]) -> list[Claim]:
    """질문이 지목한 호가 조문에 없으면, 없다고 말하고 그 항의 마지막 호를 인용하는 claim입니다. LLM을 쓰지 않습니다."""
    missing = missing_item(question)
    last = next((c for c in chunks if missing and c.evidence_id == missing.last_chunk), None)
    if missing is None or last is None:
        return []
    quote = cut_quote(last.text, 0, min(len(last.text), QUOTE_MAX_CHARS))
    return [Claim(claim_id="c1", text=missing.sentence, kind="explanation", evidence_ids=[last.evidence_id], quote=quote)]


def llm_complete(system: str, user: str) -> dict:
    """실제 LLM 호출(shared/llm.py). 질문과 청크 원문이 OpenAI로 전송됩니다."""
    from shared.llm import complete_json

    return complete_json(system, user, LawPicks.model_json_schema(), name="law_picks")


def make_law_writer(complete: Callable[[str, str], dict] = llm_complete):
    """law_writer_node(write=...)에 꽂는 Writer를 만듭니다. complete는 시험에서 가짜 LLM을 넣는 자리입니다."""

    def write(state: GraphState, retrieval: RetrievalResult, as_of: date) -> list[Claim]:
        chunks = law_chunks(retrieval)
        if not chunks:
            return []
        try:
            answer = LawPicks.model_validate(complete(SYSTEM_PROMPT, build_user_prompt(state.get("question") or "", chunks)))
        except Exception:  # noqa: BLE001 — 호출 실패, 키 없음, 형식 오류는 모두 "쓸 설명 없음"으로 닫습니다.
            return []
        return claims_from_picks(answer.picks, chunks) if answer.answerable else []

    return write


def llm_law_writer_node(state: GraphState) -> dict:
    """실제 LLM Writer를 붙인 law_writer 노드. 그래프에는 nodes={"law_writer": llm_law_writer_node}로 켭니다(기본은 꺼짐)."""
    from members.reasoning.agent import law_writer_node

    return law_writer_node(state, make_law_writer())
