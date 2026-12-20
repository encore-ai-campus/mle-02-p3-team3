"""law Writer 틀 시험: 가짜 LLM만 씁니다(키·네트워크 없음). 인용 글자는 LLM이 아니라 코드가 원문에서 자르는지 확인합니다."""

from datetime import date

from members.reasoning.agent import law_writer_node
from members.reasoning.tools.write_law import (
    MAX_CHUNKS_IN_PROMPT,
    LawPick,
    build_user_prompt,
    claims_from_picks,
    make_law_writer,
)
from members.verify.tools.check_law import MAX_EXPLANATIONS
from shared.contracts.schemas import Evidence, RetrievalResult

CHUNK_ID = "DOC-MOLEG-aaaaaaaaaaaa-001"
TEXT = "제44조의3(지정 해제) ① 식품의약품안전처장은 다음 각 호의 어느 하나에 해당하는 경우에는 지정을 해제할 수 있다."
START = TEXT.index("식품의약품안전처장은")
END = len(TEXT)
QUOTE = TEXT[START:]


def chunk(evidence_id=CHUNK_ID, text=TEXT, source="law_article") -> Evidence:
    return Evidence(evidence_id=evidence_id, text=text, source=source, effective_date=date(2024, 1, 1))


def retrieval(*chunks) -> RetrievalResult:
    return RetrievalResult(entities=[], match_tier=None, chunks=list(chunks), nodes=[], paths=[])


def pick(chunk_id=CHUNK_ID, start=START, end=END, explanation="지정 해제가 가능한 경우가 정해져 있습니다.") -> LawPick:
    return LawPick(chunk_id=chunk_id, start=start, end=end, explanation=explanation)


def test_quote_is_cut_from_chunk_text_by_code():
    [claim] = claims_from_picks([pick()], [chunk()])
    assert claim.quote == QUOTE
    assert claim.evidence_ids == [CHUNK_ID]
    assert claim.kind == "explanation" and claim.claim_id == "c1"


def test_bad_picks_are_dropped():
    picks = [
        pick(chunk_id="DOC-없는-청크"),
        pick(start=5, end=5),
        pick(end=len(TEXT) + 10),
        pick(explanation="   "),
        pick(),
    ]
    claims = claims_from_picks(picks, [chunk()])
    assert [c.claim_id for c in claims] == ["c1"]  # 마지막 정상 pick 하나만 남고 번호는 새로 붙는다


def test_explanations_capped():
    claims = claims_from_picks([pick() for _ in range(MAX_EXPLANATIONS + 2)], [chunk()])
    assert len(claims) == MAX_EXPLANATIONS


def test_prompt_holds_only_leading_chunks():
    chunks = [chunk(f"DOC-MOLEG-aaaaaaaaaaaa-{i:03d}") for i in range(MAX_CHUNKS_IN_PROMPT + 2)]
    prompt = build_user_prompt("질문", chunks)
    assert chunks[MAX_CHUNKS_IN_PROMPT - 1].evidence_id in prompt
    assert chunks[MAX_CHUNKS_IN_PROMPT].evidence_id not in prompt
    # 프롬프트에 없는 청크는 인용할 수도 없다
    assert claims_from_picks([pick(chunk_id=chunks[MAX_CHUNKS_IN_PROMPT].evidence_id)], chunks) == []


def test_writer_with_fake_llm():
    seen = {}

    def fake(system, user):
        seen["user"] = user
        return {"picks": [{"chunk_id": CHUNK_ID, "start": START, "end": len(TEXT), "explanation": "지정 해제가 가능한 경우가 정해져 있습니다."}]}

    write = make_law_writer(fake)
    claims = write({"question": "지정 해제는 어떤 경우에 하나요?"}, retrieval(chunk()), date(2026, 12, 20))
    assert claims[0].quote == QUOTE
    assert "지정 해제는 어떤 경우에 하나요?" in seen["user"] and CHUNK_ID in seen["user"]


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

    for fake in (broken, malformed):
        assert make_law_writer(fake)({"question": "q"}, retrieval(chunk()), date(2026, 12, 20)) == []


def test_node_builds_cited_answer_from_fake_llm():
    def fake(system, user):
        return {"picks": [{"chunk_id": CHUNK_ID, "start": START, "end": len(TEXT), "explanation": "지정 해제가 가능한 경우가 정해져 있습니다."}]}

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
