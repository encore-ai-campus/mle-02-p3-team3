"""law Writer 틀 시험: 가짜 LLM만 씁니다(키·네트워크 없음). 인용 글자는 LLM이 아니라 코드가 원문에서 자르는지 확인합니다."""

from datetime import date

from members.reasoning.agent import law_writer_node
from members.reasoning.tools.write_law import (
    MAX_CHUNKS_IN_PROMPT,
    MAX_SEGMENTS_PER_PICK,
    LawPick,
    build_user_prompt,
    claims_from_picks,
    make_law_writer,
    split_segments,
)
from members.verify.tools.check_law import MAX_EXPLANATIONS
from shared.contracts.schemas import Evidence, RetrievalResult

CHUNK_ID = "DOC-MOLEG-aaaaaaaaaaaa-001"
SENTENCE_1 = "제44조의3(지정 해제) ① 식품의약품안전처장은 다음 각 호의 어느 하나에 해당하는 경우에는 지정을 해제할 수 있다."
SENTENCE_2 = "다만, 제1호에 해당하는 경우에는 지정을 해제해야 한다."
SENTENCE_3 = "[본조신설 2023. 6. 9.]"
TEXT = f"{SENTENCE_1} {SENTENCE_2}\n{SENTENCE_3}"
QUOTE = SENTENCE_1  # 조각 (0)
LONG_EXPLANATION = "지정 해제가 가능한 경우가 정해져 있습니다."


def chunk(evidence_id=CHUNK_ID, text=TEXT, source="law_article") -> Evidence:
    return Evidence(evidence_id=evidence_id, text=text, source=source, effective_date=date(2024, 1, 1))


def retrieval(*chunks) -> RetrievalResult:
    return RetrievalResult(entities=[], match_tier=None, chunks=list(chunks), nodes=[], paths=[])


def pick(chunk_id=CHUNK_ID, first=0, last=0, explanation=LONG_EXPLANATION) -> LawPick:
    return LawPick(chunk_id=chunk_id, from_segment=first, to_segment=last, explanation=explanation)


def answer(*picks, answerable=True) -> dict:
    return {"answerable": answerable, "picks": [p.model_dump() for p in picks]}


def test_segments_split_at_sentence_ends_not_at_numbers_or_dates():
    spans = split_segments(TEXT)
    assert [TEXT[s:e].strip() for s, e in spans] == [SENTENCE_1, SENTENCE_2, SENTENCE_3]
    item = "1. 직접구매 해외식품등"
    assert [item[s:e] for s, e in split_segments(item)] == [item]


def test_item_letters_stay_with_their_text():
    """목 번호("가.", "나.")의 마침표에서 자르지 않는다(번호가 앞 조각 끝에 붙고 본문이 다음 조각이 되는 것을 막는다)."""
    text = "2. “마약”이란 다음 각 목의 어느 하나에 해당하는 것을 말한다.\n가. 양귀비: 첫째 목이다.\n나. 둘째다."
    assert [text[s:e].strip() for s, e in split_segments(text)] == [
        "2. “마약”이란 다음 각 목의 어느 하나에 해당하는 것을 말한다.",
        "가. 양귀비: 첫째 목이다.",
        "나. 둘째다.",
    ]
    # 한 글자 낱말로 끝나는 문장은 목 번호가 아니므로 그대로 자른다
    sentence = "정한 바에 따른 것이다. 다음 문장이다."
    assert len(split_segments(sentence)) == 2


def test_quote_is_cut_from_chunk_text_by_code():
    [claim] = claims_from_picks([pick()], [chunk()])
    assert claim.quote == QUOTE  # 낱말 가운데서 잘리지 않고 문장 조각 그대로
    [joined] = claims_from_picks([pick(first=0, last=1)], [chunk()])
    assert joined.quote == f"{SENTENCE_1} {SENTENCE_2}"
    assert claim.evidence_ids == [CHUNK_ID]
    assert claim.kind == "explanation" and claim.claim_id == "c1"


def test_bad_picks_are_dropped():
    assert MAX_SEGMENTS_PER_PICK == 3
    picks = [
        pick(chunk_id="DOC-없는-청크"),
        pick(first=1, last=0),
        pick(first=0, last=9),
        pick(first=-1, last=0),
        pick(first=0, last=MAX_SEGMENTS_PER_PICK),
        pick(explanation="   "),
        pick(),
    ]
    claims = claims_from_picks(picks, [chunk()])
    assert [c.claim_id for c in claims] == ["c1"]  # 마지막 정상 pick 하나만 남고 번호는 새로 붙는다
    # 조각 4개를 잇는 pick은 너무 길어 버린다(TEXT는 조각이 3개라 범위 밖 시험과 겹치지 않게 긴 청크로 확인)
    long_chunk = chunk(text=" ".join(f"{n}번째 조각입니다." for n in range(6)))
    assert claims_from_picks([pick(first=0, last=MAX_SEGMENTS_PER_PICK)], [long_chunk]) == []
    assert len(claims_from_picks([pick(first=0, last=MAX_SEGMENTS_PER_PICK - 1)], [long_chunk])) == 1


def test_explanations_capped():
    claims = claims_from_picks([pick() for _ in range(MAX_EXPLANATIONS + 2)], [chunk()])
    assert len(claims) == MAX_EXPLANATIONS


def test_prompt_holds_only_leading_chunks():
    chunks = [chunk(f"DOC-MOLEG-aaaaaaaaaaaa-{i:03d}") for i in range(MAX_CHUNKS_IN_PROMPT + 2)]
    prompt = build_user_prompt("질문", chunks)
    assert "(0) " in prompt
    assert chunks[MAX_CHUNKS_IN_PROMPT - 1].evidence_id in prompt
    assert chunks[MAX_CHUNKS_IN_PROMPT].evidence_id not in prompt
    # 프롬프트에 없는 청크는 인용할 수도 없다
    assert claims_from_picks([pick(chunk_id=chunks[MAX_CHUNKS_IN_PROMPT].evidence_id)], chunks) == []


def test_writer_with_fake_llm():
    seen = {}

    def fake(system, user):
        seen["user"] = user
        return answer(pick())

    write = make_law_writer(fake)
    claims = write({"question": "지정 해제는 어떤 경우에 하나요?"}, retrieval(chunk()), date(2026, 12, 20))
    assert claims[0].quote == QUOTE
    assert "지정 해제는 어떤 경우에 하나요?" in seen["user"] and CHUNK_ID in seen["user"]


def test_not_answerable_gives_no_claims_even_if_picks_are_present():
    """질문과 주제만 비슷한 청크에 억지로 답하는 것을 막는 칸: answerable=false면 pick이 있어도 쓰지 않는다."""
    write = make_law_writer(lambda system, user: answer(pick(), answerable=False))
    assert write({"question": "q"}, retrieval(chunk()), date(2026, 12, 20)) == []


def test_writer_skips_llm_without_law_chunks():
    def fake(system, user):
        raise AssertionError("청크가 없으면 LLM을 부르지 않는다")

    write = make_law_writer(fake)
    assert write({"question": "q"}, retrieval(chunk(source="dur")), date(2026, 12, 20)) == []


def test_writer_failure_gives_no_claims():
    def broken(system, user):
        raise RuntimeError("호출 실패")

    def malformed(system, user):
        return {"picks": "없음"}

    def old_format(system, user):
        return {"picks": [{"chunk_id": CHUNK_ID, "start": 0, "end": 5, "explanation": "x"}]}

    for fake in (broken, malformed, old_format):
        assert make_law_writer(fake)({"question": "q"}, retrieval(chunk()), date(2026, 12, 20)) == []


def test_node_builds_cited_answer_from_fake_llm():
    def fake(system, user):
        return answer(pick())

    state = {"question": "q", "as_of": date(2026, 12, 20), "retrieval": retrieval(chunk())}
    draft = law_writer_node(state, make_law_writer(fake))["draft"]
    assert f'원문: "{QUOTE}"' in draft.answer
    assert [e.evidence_id for e in draft.evidence_path] == [CHUNK_ID]


def test_response_schema_meets_openai_strict_rules():
    """실제 호출에서 60회 모두 실패한 원인: strict 구조화 응답은 모든 객체가 additionalProperties=false이고 모든 칸이 required여야 합니다."""
    from members.reasoning.tools.write_law import LawPicks

    schema = LawPicks.model_json_schema()
    objects = [schema, *schema.get("$defs", {}).values()]
    assert objects
    for obj in objects:
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])
