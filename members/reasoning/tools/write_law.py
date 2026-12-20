"""law 질문의 LLM Writer: LLM은 "어느 청크의 어느 구간을 어떻게 풀어 쓸지"만 고르고, 인용 글자와 답변 조립은 코드가 합니다.

LLM이 내는 것(LawPick): 청크 ID, 인용 구간(start, end), 설명 한 문장.
코드가 하는 것: 구간을 청크 원문에서 잘라 quote로 쓰고(cut_quote), claim_id를 붙이고, 개수 상한을 지키고, 답변을 조립합니다.
그래서 LLM이 원문에 없는 글자를 인용으로 내놓을 수 없습니다. 설명 문장이 인용의 뜻을 넘는지는 이 모듈이 아니라 law 관문(L1~L8)과 평가가 봅니다.

실제 호출은 shared.llm.complete_json 한 곳을 거치며 질문과 청크 원문이 OpenAI로 전송됩니다. 키가 없거나 호출이 실패하면
빈 목록을 돌려주고, law_writer_node는 이를 "근거 없음" 보류(R2)로 닫습니다(근거 없는 답이 나가지 않는 쪽으로 실패합니다).
"""

from collections.abc import Callable
from datetime import date

from pydantic import BaseModel, ConfigDict

from members.verify.tools.check_law import (
    MAX_EXPLANATIONS,
    MAX_SENTENCE_CHARS,
    law_chunks,
)
from shared.answer import cut_quote
from shared.contracts.schemas import Claim, Evidence, RetrievalResult
from shared.contracts.state import GraphState

MAX_CHUNKS_IN_PROMPT = 5  # 프롬프트에 싣는 청크 수. 검색 순서 그대로 앞에서부터 자릅니다.

SYSTEM_PROMPT = f"""너는 해외직구 반입 안내 서비스의 법령 설명 작성기다. 질문에 답하는 데 필요한 조문 구간을 고르고, 그 구간을 풀어 쓴 짧은 설명을 쓴다.

입력은 질문과 조문 청크 목록이다. 각 청크는 chunk_id와 text를 가진다.
picks: 최대 {MAX_EXPLANATIONS}개. 각 pick은 다음을 가진다.
  chunk_id: 목록에 있는 chunk_id만 쓴다. 지어내지 않는다.
  start, end: 그 청크 text에서 근거가 되는 구절의 글자 위치(0부터, end는 포함하지 않음). 한 문장 안팎의 짧은 구절만 고른다.
  explanation: 그 구절을 풀어 쓴 한 문장({MAX_SENTENCE_CHARS}자 이내). 구절에 없는 숫자·조문 번호·기관·예외를 더하지 않는다. 반입 가능 여부를 판단하지 않는다.
질문과 관련된 구절이 청크에 없으면 picks를 빈 목록으로 낸다. 억지로 채우지 않는다."""


class _Strict(BaseModel):
    """OpenAI 구조화 응답(strict)은 추가 속성 금지와 모든 칸 필수를 요구합니다. 기본값을 두지 않습니다."""

    model_config = ConfigDict(extra="forbid")


class LawPick(_Strict):
    chunk_id: str
    start: int
    end: int
    explanation: str


class LawPicks(_Strict):
    picks: list[LawPick]


def build_user_prompt(question: str, chunks: list[Evidence]) -> str:
    lines = [f"질문: {question}", "", "청크:"]
    for chunk in chunks[:MAX_CHUNKS_IN_PROMPT]:
        lines += [f"[chunk_id={chunk.evidence_id}]", chunk.text, ""]
    return "\n".join(lines)


def claims_from_picks(picks: list[LawPick], chunks: list[Evidence]) -> list[Claim]:
    """LLM의 선택을 claim으로 바꿉니다. 목록에 없는 청크, 범위를 벗어난 구간, 빈 설명은 버립니다(관문이 아니라 여기서 걸러 개수를 맞춥니다)."""
    by_id = {c.evidence_id: c for c in chunks[:MAX_CHUNKS_IN_PROMPT]}
    claims: list[Claim] = []
    for pick in picks:
        chunk = by_id.get(pick.chunk_id)
        explanation = pick.explanation.strip()
        if chunk is None or not explanation:
            continue
        try:
            quote = cut_quote(chunk.text, pick.start, pick.end)
        except ValueError:
            continue
        claims.append(
            Claim(claim_id=f"c{len(claims) + 1}", text=explanation, kind="explanation", evidence_ids=[chunk.evidence_id], quote=quote)
        )
        if len(claims) == MAX_EXPLANATIONS:
            break
    return claims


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
            picks = LawPicks.model_validate(complete(SYSTEM_PROMPT, build_user_prompt(state.get("question") or "", chunks))).picks
        except Exception:  # noqa: BLE001 — 호출 실패, 키 없음, 형식 오류는 모두 "쓸 설명 없음"으로 닫습니다.
            return []
        return claims_from_picks(picks, chunks)

    return write


def llm_law_writer_node(state: GraphState) -> dict:
    """실제 LLM Writer를 붙인 law_writer 노드. 그래프에는 nodes={"law_writer": llm_law_writer_node}로 켭니다(기본은 꺼짐)."""
    from members.reasoning.agent import law_writer_node

    return law_writer_node(state, make_law_writer())
