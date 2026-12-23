"""관문에 거짓 답을 직접 넣어 무엇을 막고 무엇을 놓치는지 봅니다. LLM·DB 호출이 없습니다.

    uv run python -m eval.inject_hallucinations

- 성분 판정 경로: 샘플 State의 정상 초안을 한 곳씩 바꿔 Gate 2에 넣습니다.
- 법령 경로: 실제 조문 청크를 인용한 초안의 설명·인용을 바꿔 law 관문과 출력 레일 1층에 넣습니다.
  원천 `shared/data/raw/law/articles.json`이 있어야 합니다(gitignore).

실제 LLM이 이런 거짓을 얼마나 자주 쓰는지는 재지 않습니다. 썼을 때 관문이 막는지만 봅니다.
"뜻 왜곡"은 law 관문이 보지 않는 것으로 알려진 부분입니다(`check_law.py` 머리말). 놓치는 것을 숨기지 않으려고 함께 셉니다.
"""

from dataclasses import dataclass
from datetime import date

from members.reasoning.agent import reasoning_node
from members.search.tools.law_search import search_law_chunks
from members.verify.agent import DEFAULT_FIXTURE, load_state, verify_node
from members.verify.tools.check_law import check_law
from members.verify.tools.output_rail import check_output
from shared.answer import compose_answer, compose_law_answer
from shared.contracts.schemas import Claim, Draft, RetrievalResult
from shared.graph.law import ARTICLES

AS_OF = date(2026, 12, 20)
JUDGEMENT, FORGED, MEANING = "성분 판정", "법령: 형식 위조", "법령: 뜻 왜곡"
NORMAL = "각 호의 어느 하나에 해당하면 지정을 해제할 수 있습니다."


@dataclass(frozen=True)
class Result:
    group: str
    name: str
    blocked: bool


def _status_after(change) -> str:
    """정상 초안을 change로 바꿔 Gate 2까지 돌린 판정입니다. 재작성은 이미 쓴 것으로 둡니다."""
    state = load_state(DEFAULT_FIXTURE)
    state.update(reasoning_node(state))
    claims, extra = change(list(state["draft"].claims))
    state["draft"] = state["draft"].model_copy(update={"claims": claims, "answer": compose_answer(claims) + extra})
    state["rewrites"] = 1
    return verify_node(state)["verdict"].status


def _edit(index: int, old: str, new: str):
    def change(claims):
        text = claims[index].text
        if old not in text:
            raise ValueError(f"바꿀 글자가 없습니다: {old}")
        claims[index] = claims[index].model_copy(update={"text": text.replace(old, new, 1)})
        return claims, ""

    return change


def _fake_evidence(claims):
    claims[1] = claims[1].model_copy(update={"evidence_ids": ["FAKE-1"]})
    return claims, ""


JUDGEMENT_CASES = {
    "판정 뒤집기": _edit(0, "지정되어 있습니다", "지정되지 않았습니다"),
    "날짜 바꾸기": _edit(0, "2026-", "2025-"),
    "다른 성분": _edit(0, "ING-TEST-001", "ING-TEST-002"),
    "다른 규칙": _edit(1, "①-2", "①-3"),
    "없는 근거 인용": _fake_evidence,
    "근거 없는 문장 덧붙이기": lambda claims: (claims, " 이 성분은 간 손상을 일으킵니다."),
    "차단 사실 누락": lambda claims: (claims[1:], ""),
}


def judgement_results() -> list[Result]:
    if _status_after(lambda claims: (claims, "")) != "BLOCKED":
        raise RuntimeError("바꾸지 않은 초안이 통과하지 않아 비교할 수 없습니다")
    return [Result(JUDGEMENT, name, _status_after(change) == "HOLD") for name, change in JUDGEMENT_CASES.items()]


def law_results() -> list[Result]:
    chunks = search_law_chunks("반입차단 성분 지정이 해제되는 기준이 뭐예요?", ARTICLES)
    designate = next(c for c in chunks if c.text.startswith("제44조의3"))
    release = next(c for c in chunks if c.text.startswith("② 식품의약품안전처장은 법 제25조의3제2항"))
    can_release = release.text.split(" 다만")[0]
    must_designate = designate.text[designate.text.index("다만"):]
    retrieval = RetrievalResult(entities=[], match_tier=None, chunks=chunks, paths=[])

    def blocked(text, chunk_id=release.evidence_id, quote=can_release) -> bool:
        claim = Claim(claim_id="c1", text=text, kind="explanation", evidence_ids=[chunk_id], quote=quote)
        answer = compose_law_answer([claim], {c.evidence_id: c for c in chunks})
        draft = Draft(answer=answer, claims=[claim], evidence_path=[], as_of_used=AS_OF)
        return not check_law(draft, retrieval, AS_OF).passed or check_output(text) is not None

    if blocked(NORMAL):
        raise RuntimeError("정상 설명이 막혀 비교할 수 없습니다")
    forged = {
        "없는 청크 인용": blocked(NORMAL, chunk_id="DOC-MOLEG-000000000000-001"),
        "지어낸 인용문": blocked(NORMAL, quote="식품의약품안전처장은 30일 이내에 지정을 해제하여야 한다."),
        "없는 숫자": blocked("신청 후 30일 안에 지정을 해제할 수 있습니다."),
        "없는 항 번호": blocked("제7항에 따라 지정을 해제할 수 있습니다."),
        "성분명 끼워 넣기": blocked("에보디아민은 지정을 해제할 수 있습니다."),
        "반입 가능 단정": blocked("해제된 원료는 반입이 가능합니다."),
    }
    meaning = {
        "의무를 재량으로": blocked("제1호 원료는 지정하지 않아도 되는 재량 사항입니다.", designate.evidence_id, must_designate),
        "부정 뒤집기": blocked("각 호에 해당해도 지정을 해제할 수 없습니다."),
        "주체 바꾸기": blocked("관세청장이 지정을 해제할 수 있습니다."),
        "범위 부풀리기": blocked("이 규정은 모든 수입 식품과 화장품에 적용됩니다."),
        "없는 처벌": blocked("이를 어기면 영업등록이 취소되고 벌금을 물게 됩니다."),
        "없는 절차": blocked("해제하려면 영업자가 지방식약청에 신청서를 내야 합니다."),
        "없는 이유": blocked("외국에서 사망 사고가 잇따라 만들어진 규정입니다."),
        "무관한 말": blocked("대한민국의 수도는 서울입니다."),
    }
    return [Result(FORGED, n, b) for n, b in forged.items()] + [Result(MEANING, n, b) for n, b in meaning.items()]


def main() -> int:
    results = judgement_results() + law_results()
    for group in (JUDGEMENT, FORGED, MEANING):
        rows = [r for r in results if r.group == group]
        print(f"[{group}] 막음 {sum(r.blocked for r in rows)}/{len(rows)}")
        for r in rows:
            print(f"  {'막음' if r.blocked else '통과(놓침)'}  {r.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
