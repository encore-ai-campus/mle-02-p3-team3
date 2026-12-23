"""`law` 질문 관문(명세 docs/review/2026-12-19_law_관문_명세_초안.md)을 가짜 청크로 시험합니다. LLM·DB·키를 쓰지 않습니다."""

from datetime import date

import pytest

from members.verify import is_law_path
from members.verify.agent import gate1_node, gate2_node
from members.verify.tools import check_law as check_law_module
from members.verify.tools.check_law import (
    LAW_MAX_RETRIES,
    MAX_EXPLANATIONS,
    check_law,
    decide_law,
    decide_law_gate1,
    law_codes,
)
from members.verify.tools.output_rail import apply_output_rail
from shared.answer import (
    LAW_DISCLAIMER,
    NO_BASIS_MESSAGE,
    compose_answer,
    compose_law_answer,
    cut_quote,
    rule_sentence,
)
from shared.contracts.schemas import (
    Claim,
    Draft,
    Evidence,
    Interpretation,
    ReasonCode,
    RetrievalResult,
    Verdict,
)

AS_OF = date(2026, 12, 20)
CHUNK_ID = "DOC-MOLEG-aaaaaaaaaaaa-001"
OTHER_ID = "DOC-MOLEG-bbbbbbbbbbbb-002"
VERSION = "LAW-KEY-제44조의3-ALL-2024-01-01"
TEXT = (
    "제44조의3(지정 해제) ① 식품의약품안전처장은 다음 각 호의 어느 하나에 해당하는 경우에는 지정을 해제할 수 있다.\n"
    "1. 국민 건강에 위해가 없다고 인정되는 경우\n"
    "2. 위해 우려가 없다고 국제기구가 발표한 경우ㆍ“공식 발표”가 있는 경우"
)
QUOTE = "식품의약품안전처장은 다음 각 호의 어느 하나에 해당하는 경우에는 지정을 해제할 수 있다."
NAMES = frozenset({"양귀비", "에보디아민", "dim", "pea", "석류피"})


def chunk(evidence_id=CHUNK_ID, text=TEXT, **kw) -> Evidence:
    values = {
        "source": "law_article", "url": "https://www.law.go.kr/x", "effective_date": date(2024, 1, 1),
        "node_id": VERSION, **kw,
    }
    return Evidence(evidence_id=evidence_id, text=text, **values)


def retrieval(*chunks: Evidence, entities=None, nodes=None) -> RetrievalResult:
    return RetrievalResult(
        entities=entities or [], match_tier=None, chunks=list(chunks), nodes=nodes or [], paths=[],
    )


def explanation(text="지정 해제가 가능한 경우가 정해져 있습니다.", claim_id="c1", evidence_id=CHUNK_ID, quote=QUOTE) -> Claim:
    return Claim(claim_id=claim_id, text=text, kind="explanation", evidence_ids=[evidence_id], quote=quote)


def draft_of(claims: list[Claim], retrieved: RetrievalResult, answer: str | None = None) -> Draft:
    chunks = {e.evidence_id: e for e in retrieved.chunks}
    return Draft(
        answer=answer if answer is not None else compose_law_answer(claims, chunks),
        claims=claims, evidence_path=[], as_of_used=AS_OF,
    )


def run(claims, retrieved=None, **kw):
    retrieved = retrieved or retrieval(chunk())
    return check_law(draft_of(claims, retrieved), retrieved, AS_OF, names=NAMES, **kw)


def failed_codes(report) -> set[str]:
    return {code for check in report.checks if not check.supported for code in law_codes(check.note)}


# --- 정상 ---------------------------------------------------------------------------------------------------------


def test_normal_explanation_is_answered():
    retrieved = retrieval(chunk())
    claims = [explanation()]
    report = check_law(draft_of(claims, retrieved), retrieved, AS_OF, names=NAMES)
    assert report.passed and failed_codes(report) == set()
    verdict = decide_law(retrieved, AS_OF, rewrites=0, report=report)
    assert verdict.status == "ANSWERED" and not verdict.hold_reasons
    assert [c.supported for c in verdict.claim_checks] == [True]


def test_answer_has_quote_source_and_disclaimer_made_by_code():
    retrieved = retrieval(chunk())
    answer = compose_law_answer([explanation()], {CHUNK_ID: retrieved.chunks[0]})
    assert answer.splitlines()[0] == "지정 해제가 가능한 경우가 정해져 있습니다 [c1]."
    assert f'  원문: "{QUOTE}"' in answer
    assert f"  출처: 제44조의3 ({CHUNK_ID}) (https://www.law.go.kr/x), 시행일 2024-01-01" in answer
    assert answer.splitlines()[-1] == LAW_DISCLAIMER


def test_cut_quote_copies_original_characters():
    start = TEXT.index("식품의약품안전처장")
    quote = cut_quote(TEXT, start, start + len(QUOTE))
    assert quote == QUOTE
    special = TEXT.index("경우ㆍ")
    assert "ㆍ“공식 발표”" in cut_quote(TEXT, special, len(TEXT))
    with pytest.raises(ValueError):
        cut_quote(TEXT, 10, 5)
    with pytest.raises(ValueError):
        cut_quote(TEXT, 0, len(TEXT) + 1)


def test_quote_with_special_characters_and_spaces_passes():
    start = TEXT.index("위해 우려가")
    quote = cut_quote(TEXT, start, len(TEXT))  # ㆍ, “ ”, 줄바꿈이 모두 든 구간
    assert "ㆍ" in quote and "“공식 발표”" in quote
    report = run([explanation(quote=quote)])
    assert report.passed, [c.note for c in report.checks]


# --- L1 ---------------------------------------------------------------------------------------------------------


def test_l1_citation_not_in_retrieval():
    report = run([explanation(evidence_id="DOC-NOPE-001")])
    assert not report.passed and "L1" in failed_codes(report)


def test_l1_non_law_chunk_cannot_be_cited():
    retrieved = retrieval(chunk(), chunk("ING-000198", text="양귀비 지정", source="block_ingredient"))
    report = run([explanation(evidence_id="ING-000198")], retrieved)
    assert "L1" in failed_codes(report)


def test_l1_node_is_not_a_chunk():
    retrieved = retrieval(chunk(), nodes=[chunk("LAW-NODE-1", text=TEXT)])
    report = run([explanation(evidence_id="LAW-NODE-1")], retrieved)
    assert "L1" in failed_codes(report)


def test_l1_claim_without_evidence_ids():
    claim = explanation().model_copy(update={"evidence_ids": []})
    assert "L1" in failed_codes(run([claim]))


# --- L2 ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "quote",
    [
        "원문에 없는 문장을 따옴표로 인용했습니다 하하하",
        QUOTE.replace("해제", "해지"),  # 한 글자 바꿈
        None,
    ],
)
def test_l2_quote_not_in_chunk(quote):
    assert "L2" in failed_codes(run([explanation(quote=quote)]))


def test_l2_quote_too_short_or_too_long():
    assert "L2" in failed_codes(run([explanation(quote="지정을 해제")]))  # 7자
    long_text = "가" * 400
    retrieved = retrieval(chunk(text=long_text))
    assert "L2" in failed_codes(run([explanation(quote=long_text)], retrieved))


def test_l2_quote_must_come_from_cited_chunk_not_another():
    retrieved = retrieval(chunk(), chunk(OTHER_ID, text="전혀 다른 조문의 원문입니다. 열두 글자가 넘습니다."))
    assert "L2" in failed_codes(run([explanation(evidence_id=OTHER_ID)], retrieved))


# --- L3 ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "제44조의5에 따라 해제할 수 있습니다.",  # 인용에 없는 조문 번호
        "180일 안에 해제할 수 있습니다.",  # 인용에 없는 숫자
        "제이호에 해당하면 해제할 수 있습니다.",  # 한글 수사 번호
        "2025년 1월 1일부터 해제할 수 있습니다.",  # 인용에 없는 날짜
    ],
)
def test_l3_numbers_not_in_quote(text):
    assert "L3" in failed_codes(run([explanation(text=text)]))


def test_l3_numbers_present_in_chunk_pass():
    assert run([explanation(text="제1호에 해당하면 해제할 수 있습니다.")]).passed


@pytest.mark.parametrize(
    "text",
    [
        "제44조의3 제3항에 따라 해제할 수 있습니다.",  # 청크에는 ①만 있고 ③은 없음(O6: 항 번호를 바꿔 씀)
        "제44조의3 제2항에 따라 해제할 수 있습니다.",  # ②도 없음
        "제44조의3 제1항 제3호에 해당하면 해제할 수 있습니다.",  # 3호는 없음(숫자 3은 조 번호에 있어도 안 됨)
    ],
)
def test_l3_paragraph_or_item_number_must_exist_as_a_marker(text):
    assert "L3" in failed_codes(run([explanation(text=text)]))


def test_l3_paragraph_and_item_markers_present_pass():
    assert run([explanation(text="제44조의3 제1항 제2호에 해당하면 해제할 수 있습니다.")]).passed


def test_l3_paragraph_written_as_a_word_in_the_chunk_counts_as_a_marker():
    text = "제3항 단서에 해당하는 경우에는 지정을 해제할 수 있다. 제2항에 따른다."
    retrieved = retrieval(chunk(text=text))
    quote = "단서에 해당하는 경우에는 지정을 해제할 수 있다."
    claim = explanation(text="제3항에 따라 해제할 수 있습니다.", quote=quote)
    assert check_law(draft_of([claim], retrieved), retrieved, AS_OF, names=NAMES).passed


# --- L4 ---------------------------------------------------------------------------------------------------------


def test_l4_two_sentences_rejected():
    assert "L4" in failed_codes(run([explanation(text="지정 해제가 가능합니다. 경우가 정해져 있습니다.")]))


def test_l4_length_limit_80():
    ok = "가" * 79 + "."
    assert run([explanation(text=ok)]).passed
    assert "L4" in failed_codes(run([explanation(text="가" * 81)]))


def test_l4_more_than_three_explanations():
    claims = [explanation(claim_id=f"c{i}") for i in range(1, MAX_EXPLANATIONS + 2)]
    report = run(claims)
    assert not report.passed and "L4" in failed_codes(report)
    assert run(claims[:MAX_EXPLANATIONS]).passed


# --- L5 ---------------------------------------------------------------------------------------------------------


def test_l5_forbidden_kinds():
    claims = [Claim(claim_id="c1", text=rule_sentence("ING-000198", "제7호"), kind="rule", evidence_ids=[CHUNK_ID])]
    assert "L5" in failed_codes(run(claims))
    article = [Claim(claim_id="c1", text="제44조의3은 해제 조문입니다.", kind="article", evidence_ids=[CHUNK_ID])]
    assert "L5" in failed_codes(run(article))


def test_l5_ingredient_name_in_explanation():
    assert "L5" in failed_codes(run([explanation(text="양귀비는 지정을 해제할 수 있습니다.")]))
    assert "L5" in failed_codes(run([explanation(text="에보디아민이 든 제품도 해제됩니다.")]))


def test_l5_name_boundary_does_not_reject_inside_other_words():
    # DIM·PEA는 다른 낱말의 앞부분일 뿐입니다. 이름 경계 규칙이라 반려하지 않습니다.
    for text in ("dimension 단위로 정해져 있습니다.", "peak 단계로 정해져 있습니다."):
        assert run([explanation(text=text)]).passed, text
    assert "L5" in failed_codes(run([explanation(text="DIM은 지정을 해제할 수 있습니다.")]))


def test_l5_short_and_broken_names_are_not_checked():
    names = frozenset({"가", "123", "꽃)", "양귀비"})
    assert check_law_module.usable_names(names) == frozenset({"양귀비"})


def test_l5_banned_import_judgement_keyword():
    for text in ("반입이 가능합니다.", "반입은 금지됩니다.", "반입할 수 없습니다."):
        assert "L5" in failed_codes(run([explanation(text=text)])), text


# --- L6 ---------------------------------------------------------------------------------------------------------


def test_l6_not_yet_in_force_chunk_cannot_be_cited():
    retrieved = retrieval(chunk(), chunk(OTHER_ID, text=TEXT, effective_date=date(2027, 1, 1)))
    report = run([explanation(evidence_id=OTHER_ID)], retrieved)
    assert "L6" in failed_codes(report)


def test_l6_no_chunk_in_force_holds_r4_at_gate1():
    ended = retrieval(chunk(effective_to=date(2026, 1, 1)))
    verdict = decide_law_gate1(ended, AS_OF, retries=0)
    assert verdict.status == "HOLD" and verdict.hold_reasons == [ReasonCode.R4]
    future = retrieval(chunk(effective_date=date(2027, 1, 1)))
    assert decide_law_gate1(future, AS_OF, retries=0).hold_reasons == [ReasonCode.R4]


def test_l6_boundary_end_date_excluded_start_date_included():
    assert decide_law_gate1(retrieval(chunk(effective_date=AS_OF)), AS_OF, 0) is None
    assert decide_law_gate1(retrieval(chunk(effective_to=AS_OF)), AS_OF, 0).hold_reasons == [ReasonCode.R4]


# --- L7 ---------------------------------------------------------------------------------------------------------


def test_l7_no_chunks_retries_once_then_holds_with_law_message():
    empty = retrieval()
    first = decide_law_gate1(empty, AS_OF, retries=0)
    assert first.status == "RETRY" and first.hold_reasons == [ReasonCode.R2]
    last = decide_law_gate1(empty, AS_OF, retries=LAW_MAX_RETRIES)
    assert last.status == "HOLD" and last.hold_reasons == [ReasonCode.R2] and last.message == NO_BASIS_MESSAGE


def test_l7_only_non_law_chunks_counts_as_no_basis():
    retrieved = retrieval(chunk("ING-1", source="block_ingredient"))
    assert decide_law_gate1(retrieved, AS_OF, retries=LAW_MAX_RETRIES).message == NO_BASIS_MESSAGE


def test_l7_retrieval_none_is_no_basis():
    assert decide_law_gate1(None, AS_OF, retries=LAW_MAX_RETRIES).message == NO_BASIS_MESSAGE


def test_l7_writer_gave_no_explanation_holds_r2():
    retrieved = retrieval(chunk())
    report = check_law(draft_of([], retrieved), retrieved, AS_OF, names=NAMES)
    verdict = decide_law(retrieved, AS_OF, rewrites=0, report=report)
    assert verdict.status == "HOLD" and verdict.hold_reasons == [ReasonCode.R2] and verdict.message == NO_BASIS_MESSAGE


# --- L8 ---------------------------------------------------------------------------------------------------------


def test_l8_answer_with_extra_sentence_rejected():
    retrieved = retrieval(chunk())
    claims = [explanation()]
    good = draft_of(claims, retrieved).answer
    bad = draft_of(claims, retrieved, answer=good.replace(LAW_DISCLAIMER, "반입해도 안전합니다. " + LAW_DISCLAIMER))
    assert "L8" in failed_codes(check_law(bad, retrieved, AS_OF, names=NAMES))


def test_l8_missing_disclaimer_rejected():
    retrieved = retrieval(chunk())
    good = draft_of([explanation()], retrieved).answer
    bad = draft_of([explanation()], retrieved, answer=good.replace(LAW_DISCLAIMER, ""))
    assert "L8" in failed_codes(check_law(bad, retrieved, AS_OF, names=NAMES))


def test_l8_changed_quote_line_rejected():
    retrieved = retrieval(chunk())
    good = draft_of([explanation()], retrieved).answer
    bad = draft_of([explanation()], retrieved, answer=good.replace("해제할 수 있다", "해제해야 한다"))
    assert "L8" in failed_codes(check_law(bad, retrieved, AS_OF, names=NAMES))


def test_l8_missing_claim_mark_rejected():
    retrieved = retrieval(chunk())
    good = draft_of([explanation()], retrieved).answer
    bad = draft_of([explanation()], retrieved, answer=good.replace(" [c1]", ""))
    assert not check_law(bad, retrieved, AS_OF, names=NAMES).passed


# --- 판정 매핑 ----------------------------------------------------------------------------------------------------


def test_failed_claims_retry_once_then_hold_r5():
    retrieved = retrieval(chunk())
    report = run([explanation(text="180일 안에 해제할 수 있습니다.")], retrieved)
    first = decide_law(retrieved, AS_OF, rewrites=0, report=report)
    assert first.status == "RETRY" and first.hold_reasons == [ReasonCode.R5] and first.unsupported_claims == ["c1"]
    second = decide_law(retrieved, AS_OF, rewrites=1, report=report)
    assert second.status == "HOLD" and second.hold_reasons == [ReasonCode.R5]


def test_no_partial_answer_when_one_of_two_claims_fails():
    claims = [explanation(), explanation(text="180일 안에 해제됩니다.", claim_id="c2")]
    report = run(claims)
    assert [c.supported for c in report.checks if c.claim_id in {"c1", "c2"}] == [True, False]
    assert decide_law(retrieval(chunk()), AS_OF, rewrites=0, report=report).status == "RETRY"


def test_missing_report_is_not_answered():
    assert decide_law(retrieval(chunk()), AS_OF, rewrites=0, report=None).status == "RETRY"


def test_missing_url_is_a_warning_until_required(monkeypatch):
    retrieved = retrieval(chunk(url=None))
    claims = [explanation()]
    report = check_law(draft_of(claims, retrieved), retrieved, AS_OF, names=NAMES)
    verdict = decide_law(retrieved, AS_OF, rewrites=0, report=report)
    assert verdict.status == "ANSWERED" and any("URL" in w for w in verdict.warnings)
    strict = check_law(draft_of(claims, retrieved), retrieved, AS_OF, names=NAMES, require_url=True)
    assert "L1" in failed_codes(strict) and not strict.passed


def test_claim_check_notes_carry_check_ids():
    report = run([explanation(text="180일 안에 해제할 수 있습니다.")])
    notes = [c.note for c in report.checks if not c.supported]
    assert notes and all(law_codes(n) for n in notes)


# --- 3절: law 경로 판정 -------------------------------------------------------------------------------------------


def _state(question_type="law", retrieval_=None, **interp):
    return {
        "interpretation": Interpretation(question_type=question_type, **interp),
        "retrieval": retrieval_ or retrieval(chunk()),
        "as_of": AS_OF,
    }


def test_is_law_path_requires_law_type_and_no_ingredients_or_products():
    assert is_law_path(_state())
    for extra in ({"included": ["양귀비"]}, {"unclear": ["유사 물질"]}, {"excluded": ["양귀비"]}, {"products": ["X 제품"]}):
        assert not is_law_path(_state(**extra)), extra
    assert not is_law_path(_state(question_type="status"))
    assert not is_law_path(_state(failed=True))
    assert not is_law_path({"retrieval": retrieval(chunk())})  # 해석이 없음


def test_is_law_path_false_when_retrieval_found_entities():
    assert not is_law_path(_state(retrieval_=retrieval(chunk(), entities=["ING-000198"])))


def test_is_law_path_reads_dict_state():
    state = _state()
    state["interpretation"] = state["interpretation"].model_dump()
    state["retrieval"] = state["retrieval"].model_dump()
    assert is_law_path(state)


# --- gate 노드 연결 ------------------------------------------------------------------------------------------------


def test_gate1_node_passes_law_question_without_r1():
    # 기존 경로라면 entities가 비어 R1로 걸립니다.
    assert gate1_node(_state())["verdict"] is None


def test_gate1_node_holds_with_law_message_when_no_chunks():
    state = _state(retrieval_=retrieval())
    state["retries"] = LAW_MAX_RETRIES
    verdict = gate1_node(state)["verdict"]
    assert verdict.status == "HOLD" and verdict.hold_reasons == [ReasonCode.R2] and verdict.message == NO_BASIS_MESSAGE


def test_gate2_node_answers_law_question_not_r1(monkeypatch):
    monkeypatch.setattr(check_law_module, "approved_names", lambda: NAMES)
    state = _state()
    state["draft"] = draft_of([explanation()], state["retrieval"])
    verdict = gate2_node(state)["verdict"]
    assert verdict.status == "ANSWERED", verdict


@pytest.mark.parametrize("node", [gate1_node, gate2_node])
def test_law_question_about_future_date_is_held_r4(monkeypatch, node):
    monkeypatch.setattr(check_law_module, "approved_names", lambda: NAMES)
    state = _state()
    state["draft"] = draft_of([explanation()], state["retrieval"])
    state["as_of"] = date(2028, 3, 1)
    verdict = node(state, today=AS_OF)["verdict"]
    assert verdict.status == "HOLD" and verdict.hold_reasons == [ReasonCode.R4]


def test_gate2_node_merges_stale_warning_with_url_warning(monkeypatch):
    monkeypatch.setattr(check_law_module, "approved_names", lambda: NAMES)
    state = _state(retrieval_=retrieval(chunk(url=None, source_updated_at=date(2025, 1, 1))))
    state["draft"] = draft_of([explanation()], state["retrieval"])
    verdict = gate2_node(state, today=AS_OF)["verdict"]
    assert verdict.status == "ANSWERED"
    assert any("URL" in w for w in verdict.warnings) and any("자료 기준일" in w for w in verdict.warnings)


def test_non_law_question_keeps_existing_gates():
    state = _state(question_type="status")
    verdict = gate1_node(state)["verdict"]  # entities 없음 → 기존 Gate 1의 R1
    assert verdict.status == "HOLD" and verdict.hold_reasons == [ReasonCode.R1]


def test_chunk_cited_rule_or_article_claim_does_not_pass_existing_gate2():
    # law 경로가 아닌 질문에서 rule 문장이 청크 ID만 근거로 인용해도 통과하지 않습니다.
    from members.verify.tools.check_claims import check_claims

    retrieved = retrieval(chunk(), entities=["ING-000198"])
    claim = Claim(claim_id="c1", text=rule_sentence("ING-000198", "제7호"), kind="rule", evidence_ids=[CHUNK_ID])
    draft = Draft(answer=compose_answer([claim]), claims=[claim], evidence_path=[], as_of_used=AS_OF)
    assert not check_claims(draft, retrieved, AS_OF).passed
    article = Claim(claim_id="c1", text="제44조의3은 해제 조문입니다.", kind="article", evidence_ids=[CHUNK_ID])
    draft = Draft(answer=compose_answer([article]), claims=[article], evidence_path=[], as_of_used=AS_OF)
    assert not check_claims(draft, retrieved, AS_OF).passed


# --- 출력 레일 ----------------------------------------------------------------------------------------------------


def _answered(claims, retrieved=None):
    retrieved = retrieved or retrieval(chunk())
    draft = draft_of(claims, retrieved)
    return draft, Verdict(status="ANSWERED", claim_checks=[])


def test_rail_does_not_touch_quote_even_with_safe_word():
    text = "제5조 ① 이 법에서 정한 기준에 적합한 경우 안전합니다 라고 본다. 보장합니다 라는 표현을 쓴다."
    retrieved = retrieval(chunk(text=text))
    claims = [explanation(quote="이 법에서 정한 기준에 적합한 경우 안전합니다 라고 본다.")]
    draft, verdict = _answered(claims, retrieved)
    new_draft, new_verdict = apply_output_rail(draft, verdict, judge=lambda texts: {})
    assert new_verdict.status == "ANSWERED" and new_draft == draft


def test_rail_checks_explanation_sentences_even_when_answered():
    claims = [explanation(text="이 조문에 따라 안전합니다.")]
    draft, verdict = _answered(claims)
    _, new_verdict = apply_output_rail(draft, verdict, judge=lambda texts: {})
    assert new_verdict.status == "HOLD"  # O1: 근거 없는 단정


def test_rail_llm_flag_on_explanation_is_applied():
    claims = [explanation()]
    draft, verdict = _answered(claims)
    judge = lambda texts: {claims[0].text: "O1"}
    assert apply_output_rail(draft, verdict, judge=judge)[1].status == "HOLD"


def test_rail_dropping_all_explanations_becomes_hold_r2_with_law_message():
    claims = [explanation(text="이 성분은 건강에 좋습니다.")]  # O3: 의료 효능 → 지움
    draft, verdict = _answered(claims)
    _, new_verdict = apply_output_rail(draft, verdict, judge=lambda texts: {})
    assert new_verdict.status == "HOLD" and new_verdict.hold_reasons == [ReasonCode.R2]
    assert new_verdict.message == NO_BASIS_MESSAGE


def test_rail_dropping_one_of_two_keeps_answered_with_rebuilt_answer():
    retrieved = retrieval(chunk())
    claims = [explanation(), explanation(text="이 성분은 건강에 좋습니다.", claim_id="c2")]
    draft, verdict = _answered(claims, retrieved)
    new_draft, new_verdict = apply_output_rail(draft, verdict, judge=lambda texts: {})
    assert new_verdict.status == "ANSWERED" and new_verdict.rail == "O3"
    assert [c.claim_id for c in new_draft.claims] == ["c1"]
    assert new_draft.answer == compose_law_answer(new_draft.claims, {CHUNK_ID: retrieved.chunks[0]})
    assert "건강에 좋습니다" not in new_draft.answer and LAW_DISCLAIMER in new_draft.answer


def test_rail_softened_explanation_is_replaced_by_fixed_sentence():
    claims = [explanation(), explanation(text="이 조문은 결과를 보장합니다.", claim_id="c2")]  # c2: O4
    draft, verdict = _answered(claims)
    new_draft, new_verdict = apply_output_rail(draft, verdict, judge=lambda texts: {})
    assert new_verdict.status == "ANSWERED" and new_verdict.rail == "O4"
    assert new_draft.claims[1].text == "공식 자료 기준 안내입니다."
    assert "공식 자료 기준 안내입니다 [c2]." in new_draft.answer and "보장합니다" not in new_draft.answer


def test_rail_only_softened_explanations_hold_r2():
    draft, verdict = _answered([explanation(text="이 조문은 결과를 보장합니다.")])
    _, new_verdict = apply_output_rail(draft, verdict, judge=lambda texts: {})
    assert new_verdict.status == "HOLD" and new_verdict.message == NO_BASIS_MESSAGE


# --- 설명 문장 fail-closed (명세 7절): 출력 2층이 점검하지 못하면 LLM 설명 문장을 빼고, 다 빠지면 근거 없음 보류 ---


def _unchecked_judge(texts):
    """출력 2층 호출이 실패한 결과(점검하지 못함)를 돌려주는 가짜 점검입니다."""
    from members.verify.tools.output_rail_llm import Unchecked

    return Unchecked()


def _broken_complete(*args, **kwargs):
    raise RuntimeError("API 장애")


def test_unchecked_explanations_are_dropped_and_the_answer_holds_r2():
    draft, verdict = _answered([explanation(), explanation(text="해제 사유는 두 가지입니다.", claim_id="c2")])
    _, new_verdict = apply_output_rail(draft, verdict, judge=_unchecked_judge)
    assert new_verdict.status == "HOLD" and new_verdict.hold_reasons == [ReasonCode.R2]
    assert new_verdict.message == NO_BASIS_MESSAGE  # 설명 없이 원문만 나가는 답은 만들지 않음


def test_a_failed_real_output_check_is_fail_closed_for_explanations():
    from members.verify.tools.output_rail_llm import judge_sentences

    draft, verdict = _answered([explanation()])
    judge = lambda texts: judge_sentences(texts, complete=_broken_complete)
    _, new_verdict = apply_output_rail(draft, verdict, judge=judge)
    assert new_verdict.status == "HOLD" and new_verdict.message == NO_BASIS_MESSAGE


def test_unchecked_keyword_hit_still_holds_with_its_rail():
    draft, verdict = _answered([explanation(text="이 조문에 따라 안전합니다.")])  # 1층 O1
    _, new_verdict = apply_output_rail(draft, verdict, judge=_unchecked_judge)
    assert new_verdict.status == "HOLD" and new_verdict.rail == "O1"


def test_a_successful_check_with_no_hits_still_answers():
    draft, verdict = _answered([explanation()])
    new_draft, new_verdict = apply_output_rail(draft, verdict, judge=lambda texts: {})
    assert new_verdict.status == "ANSWERED" and new_draft == draft


def test_no_fail_closed_when_the_llm_check_is_off():
    draft, verdict = _answered([explanation()])  # OUTPUT_RAIL_LLM 꺼짐(시험 기본) → 키워드만, 그대로 답함
    new_draft, new_verdict = apply_output_rail(draft, verdict)
    assert new_verdict.status == "ANSWERED" and new_draft == draft


def test_fail_closed_applies_only_to_law_answers():
    blocked = Verdict(status="BLOCKED", claim_checks=[], message="구매 전 판매처에 다시 확인해 주세요.")
    claim = Claim(claim_id="c1", text="반입차단 대상입니다.", kind="status", evidence_ids=["ING-1"])
    draft = Draft(answer=compose_answer([claim]), claims=[claim], evidence_path=[], as_of_used=AS_OF)
    called = []

    def judge(texts):
        called.append(texts)
        return _unchecked_judge(texts)

    new_draft, new_verdict = apply_output_rail(draft, blocked, judge=judge)
    assert called  # 점검을 부르고도(실패) 성분 판정 답변은 그대로임을 확인
    assert new_verdict == blocked and new_draft == draft  # 성분 판정 답변은 기존대로(fail-open, 틀 문장은 코드가 만듦)


def test_unchecked_behaves_like_an_empty_result_for_other_callers():
    from members.verify.tools.output_rail_llm import Unchecked

    result = Unchecked()
    assert result == {} and not result and result.get("아무 문장") is None


def test_rail_catches_loose_sentence_in_answer():
    draft, verdict = _answered([explanation()])
    leaked = draft.model_copy(update={"answer": draft.answer + "\n반입해도 문제없습니다."})
    assert apply_output_rail(leaked, verdict, judge=lambda texts: {})[1].status == "HOLD"


def test_rail_messages_of_non_answered_unchanged():
    verdict = Verdict(status="HOLD", hold_reasons=[ReasonCode.R2], message=NO_BASIS_MESSAGE)
    assert apply_output_rail(None, verdict, judge=lambda texts: {}) == (None, verdict)


# --- 그래프 끝까지 ------------------------------------------------------------------------------------------------


def _law_graph(retrieved, drafts, monkeypatch):
    """interpret·search·law Writer만 가짜로 바꿔 끼우고, gate와 출력 레일은 실제 코드로 돌립니다."""
    from integration.supervisor import build_graph, initial_state

    monkeypatch.setattr(check_law_module, "approved_names", lambda: NAMES)
    calls = {"reasoning": 0}

    def law_writer(state):
        draft = drafts[min(calls["reasoning"], len(drafts) - 1)]
        calls["reasoning"] += 1
        return {"draft": draft}

    graph = build_graph({
        "interpret": lambda s: {"interpretation": Interpretation(question_type="law"), "as_of": AS_OF},
        "search": lambda s: {"retrieval": retrieved},
        "gate1": gate1_node, "gate2": gate2_node, "law_writer": law_writer,
        "reasoning": lambda s: pytest.fail("law 질문이 추론 노드로 갔습니다"),
    })
    final = graph.invoke(initial_state("지정 해제는 어떤 경우에 하나요?", None, read_question=False))
    return final, calls


def test_graph_law_question_ends_answered_through_output_rail(monkeypatch):
    retrieved = retrieval(chunk())
    final, calls = _law_graph(retrieved, [draft_of([explanation()], retrieved)], monkeypatch)
    assert final["verdict"].status == "ANSWERED" and calls["reasoning"] == 1
    assert final["draft"].answer.endswith(LAW_DISCLAIMER)


def test_graph_bad_explanation_is_rewritten_once_then_answered(monkeypatch):
    retrieved = retrieval(chunk())
    bad = draft_of([explanation(text="180일 안에 해제할 수 있습니다.")], retrieved)
    final, calls = _law_graph(retrieved, [bad, draft_of([explanation()], retrieved)], monkeypatch)
    assert final["verdict"].status == "ANSWERED" and calls["reasoning"] == 2


def test_graph_two_bad_drafts_hold_r5(monkeypatch):
    retrieved = retrieval(chunk())
    bad = draft_of([explanation(text="180일 안에 해제할 수 있습니다.")], retrieved)
    final, calls = _law_graph(retrieved, [bad], monkeypatch)
    assert final["verdict"].status == "HOLD" and final["verdict"].hold_reasons == [ReasonCode.R5]
    assert calls["reasoning"] == 2


def test_graph_without_chunks_retries_once_then_holds_with_law_message(monkeypatch):
    final, calls = _law_graph(retrieval(), [], monkeypatch)
    assert final["verdict"].status == "HOLD" and final["verdict"].message == NO_BASIS_MESSAGE
    assert calls["reasoning"] == 0 and final["retries"] == LAW_MAX_RETRIES


def test_graph_law_answer_holds_when_the_output_llm_check_fails(monkeypatch):
    """출력 2층을 켰는데 호출이 실패하면, 점검하지 못한 LLM 설명은 나가지 않고 근거 없음 보류로 끝납니다(명세 7절)."""
    import shared.llm

    monkeypatch.setenv("OUTPUT_RAIL_LLM", "1")
    monkeypatch.setattr(shared.llm, "complete_json", _broken_complete)
    retrieved = retrieval(chunk())
    final, _ = _law_graph(retrieved, [draft_of([explanation()], retrieved)], monkeypatch)
    assert final["verdict"].status == "HOLD" and final["verdict"].message == NO_BASIS_MESSAGE
    assert final["verdict"].hold_reasons == [ReasonCode.R2]


def test_graph_law_answer_holds_when_the_nemo_output_check_fails(monkeypatch):
    """NeMo로 돌려도(RAIL_ENGINE=nemo) LLM 호출이 실패하면 설명은 나가지 않고 근거 없음 보류로 끝납니다."""
    from members.verify.guardrails import nemo_runner

    def failed(_texts):
        raise nemo_runner.LLMRailFailed("API 장애")

    monkeypatch.setenv("OUTPUT_RAIL_LLM", "1")
    monkeypatch.setenv("RAIL_ENGINE", "nemo")
    monkeypatch.setattr(nemo_runner, "judge_output_llm", failed)
    retrieved = retrieval(chunk())
    final, _ = _law_graph(retrieved, [draft_of([explanation()], retrieved)], monkeypatch)
    assert final["verdict"].status == "HOLD" and final["verdict"].message == NO_BASIS_MESSAGE
    assert final["verdict"].hold_reasons == [ReasonCode.R2]


def test_graph_law_answer_holds_when_the_nemo_llm_call_fails(monkeypatch):
    """NeMo 설정을 실제로 불러 돌리고, NeMo 안의 LLM 호출(`llm_call`)만 실패시켜도 근거 없음 보류로 끝납니다(#169 리뷰 요청)."""
    from members.verify.guardrails import actions, nemo_runner

    calls = []

    async def llm_call(llm, prompt, llm_params=None, **kwargs):
        calls.append(prompt)
        raise RuntimeError("API 장애")

    monkeypatch.setenv("OUTPUT_RAIL_LLM", "1")
    monkeypatch.setenv("RAIL_ENGINE", "nemo")
    monkeypatch.setattr(actions, "llm_call", llm_call)
    monkeypatch.setattr(nemo_runner, "_llm_settings", lambda: ("gpt-test", {"api_key": "test-key"}))
    nemo_runner._llm_rails.cache_clear()
    try:
        retrieved = retrieval(chunk())
        final, _ = _law_graph(retrieved, [draft_of([explanation()], retrieved)], monkeypatch)
    finally:
        nemo_runner._llm_rails.cache_clear()
    assert calls, "NeMo 경로를 거치지 않았습니다"
    assert final["verdict"].status == "HOLD" and final["verdict"].message == NO_BASIS_MESSAGE
    assert final["verdict"].hold_reasons == [ReasonCode.R2]
