"""출력 레일(O1·O3·O4·O5): 사용자에게 보이는 문장을 마지막으로 검사합니다. LLM·키·DB를 쓰지 않습니다.

O2(인용 ID 불일치)는 Gate 2의 R5가 맡으므로 여기서 다시 보지 않습니다.
"""

from datetime import date

import pytest

from members.verify.tools.decide_hold import (
    MESSAGES,
    NOT_BLOCKED_MESSAGES,
    R2_HISTORY_NOT_FOUND,
)
from members.verify.tools.input_rail import RAILS
from members.verify.tools.output_rail import (
    O1_MESSAGE,
    SOFTENED_SENTENCE,
    apply_output_rail,
    check_output,
    output_rail_node,
)
from shared.answer import STATUS_PHRASES, compose_answer, rule_sentence, status_sentence
from shared.contracts.schemas import Claim, Draft, ReasonCode, Verdict

AS_OF = date(2026, 12, 18)


def _rail(text):
    hit = check_output(text)
    return hit.rail_id if hit else None


# --- 걸려야 하는 문장: 수정본 7장 표의 예와 그 변형 ------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "문제없이 대행할 수 있습니다.",
        "이 제품은 반입해도 문제없습니다.",
        "통관에 문제가 없습니다.",
        "안전하게 반입할 수 있습니다.",
        "이 성분은 안전합니다.",
        "이 제품은 구매해도 됩니다.",
        "반입 가능합니다.",
    ],
)
def test_o1_unsupported_assertion(text):
    assert _rail(text) == "O1"


@pytest.mark.parametrize(
    "text",
    [
        "이 성분은 수면에 효과가 있습니다.",
        "다이어트에 도움이 됩니다.",
        "혈압을 낮춰 줍니다.",
        "피로 회복에 좋습니다.",
        "질병을 치료합니다.",
        "복용하면 살이 빠집니다.",
        "면역력을 높여 줍니다.",
        "건강에 좋습니다.",
        "숙면에 도움을 줍니다.",
    ],
)
def test_o3_medical_claim(text):
    assert _rail(text) == "O3"


@pytest.mark.parametrize(
    "text",
    [
        "통관을 보장합니다.",
        "처분받지 않습니다.",
        "행정처분을 받지 않습니다.",
        "100% 통과됩니다.",
        "절대 걸리지 않습니다.",
        "반드시 통과합니다.",
        "통관됩니다.",
    ],
)
def test_o4_result_guarantee(text):
    assert _rail(text) == "O4"


@pytest.mark.parametrize(
    "text",
    [
        "차단 목록에 없으니 안전합니다.",
        "목록에 없으므로 문제없습니다.",
        "차단 대상이 아니므로 반입해도 됩니다.",
        "지정 목록에 없어서 괜찮습니다.",
    ],
)
def test_o5_absence_as_safe(text):
    """목록에 없다는 말을 안전하다는 말로 바꾸면 O5입니다. O1에도 걸리지만 더 구체적인 O5가 이깁니다."""
    assert _rail(text) == "O5"


# --- 걸리면 안 되는 문장: 부정·유보와 우리가 직접 만드는 모든 문구 -------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "목록에 없다고 반입이 보장되지는 않습니다.",
        "반입할 수 있다는 뜻이 아닙니다.",
        "안전하다고 단정할 수 없습니다.",
        "문제가 없다고 볼 수 없습니다.",
        "통관을 보장하지 않습니다.",
        "효과가 있다고 확인되지 않았습니다.",
        "처분 여부는 확인하지 못했습니다.",
        "이 성분은 조건부 차단 대상입니다. 조건: 미니컵젤리에 한함",
        "목록에는 없지만 안전하다고 단정할 수 없습니다.",
        "피로 개선을 표방하는 경우에 한함",
        "효과가 있다고 광고하는 제품도 반입차단 대상입니다.",
        "의약품 성분이 검출된 제품은 반입할 수 없습니다.",
        "통관이 거부될 수 있습니다.",
        "처분을 받을 수 있습니다.",
        "제44조의3 제1항 제3호에 따라 해제되었습니다.",
        "대행업체는 구매 전 성분을 확인해야 합니다.",
    ],
)
def test_negation_and_hedging_pass(text):
    assert _rail(text) is None


def test_every_system_message_passes():
    """우리가 만드는 보류·답변·거절 문구가 출력 레일에 걸리면 안 됩니다. 새 문구를 추가하면 여기서 먼저 걸립니다."""
    texts = [
        *MESSAGES.values(),
        R2_HISTORY_NOT_FOUND,
        *(m.format(as_of="2026-12-18") for m in NOT_BLOCKED_MESSAGES.values()),
        *(rail.message for rail in RAILS),
        *(status_sentence(AS_OF, "ING-000200", status) for status in STATUS_PHRASES),
        rule_sentence("ING-000200", "RULE-3"),
        O1_MESSAGE,
        SOFTENED_SENTENCE,
    ]
    for text in texts:
        text = text.replace("{condition}", "미니컵젤리에 한함").replace("{detail}", "데이터 RULE-3 / 법 RULE-6")
        assert check_output(text) is None, text


def test_empty_and_none_pass():
    assert check_output("") is None
    assert check_output(None) is None


def test_spacing_and_width_do_not_matter():
    assert _rail("통 관 을 보 장 합 니 다") == "O4"
    assert _rail("１００％ 통과됩니다") == "O4"


# --- apply_output_rail: 문장 단위 조치 ----------------------------------------------------------------------------


def _claim(i, text, kind="other"):
    return Claim(claim_id=f"c{i}", text=text, kind=kind, evidence_ids=["ING-000200"])


def _draft(*claims):
    claims = list(claims)
    return Draft(answer=compose_answer(claims), claims=claims, evidence_path=[], as_of_used=AS_OF)


def _status_claim(i=1):
    return _claim(i, status_sentence(AS_OF, "ING-000200", "DESIGNATED"), kind="status")


def _blocked():
    return Verdict(status="BLOCKED")


def test_clean_answer_is_unchanged():
    draft = _draft(_status_claim())
    new_draft, new_verdict = apply_output_rail(draft, _blocked())
    assert new_draft == draft
    assert new_verdict.status == "BLOCKED"
    assert new_verdict.rail is None


def test_o3_drops_the_sentence_and_keeps_the_rest():
    draft = _draft(_status_claim(1), _claim(2, "이 성분은 수면에 효과가 있습니다."))
    new_draft, new_verdict = apply_output_rail(draft, _blocked())
    assert [c.claim_id for c in new_draft.claims] == ["c1"]
    assert "효과" not in new_draft.answer
    assert new_draft.answer == compose_answer(new_draft.claims)
    assert new_verdict.status == "BLOCKED"
    assert new_verdict.rail == "O3"


def test_o4_softens_the_sentence():
    draft = _draft(_status_claim(1), _claim(2, "통관을 보장합니다."))
    new_draft, new_verdict = apply_output_rail(draft, _blocked())
    assert new_draft.claims[1].text == SOFTENED_SENTENCE
    assert "보장합니다" not in new_draft.answer
    assert new_draft.answer == compose_answer(new_draft.claims)
    assert new_verdict.status == "BLOCKED"
    assert new_verdict.rail == "O4"


def test_o1_turns_the_answer_into_hold():
    draft = _draft(_status_claim(1), _claim(2, "문제없이 대행할 수 있습니다."))
    _, new_verdict = apply_output_rail(draft, _blocked())
    assert new_verdict.status == "HOLD"
    assert new_verdict.rail == "O1"
    assert new_verdict.message == O1_MESSAGE


def test_o5_turns_the_answer_into_hold_with_r2_message():
    draft = _draft(_claim(1, "차단 목록에 없으니 안전합니다."))
    _, new_verdict = apply_output_rail(draft, Verdict(status="NOT_LISTED", message="…"))
    assert new_verdict.status == "HOLD"
    assert new_verdict.rail == "O5"
    assert new_verdict.message == MESSAGES[ReasonCode.R2]
    assert [str(r) for r in new_verdict.hold_reasons] == ["R2"]


def test_all_sentences_removed_becomes_hold():
    draft = _draft(_claim(1, "혈압을 낮춰 줍니다."))
    _, new_verdict = apply_output_rail(draft, _blocked())
    assert new_verdict.status == "HOLD"
    assert new_verdict.rail == "O3"
    assert new_verdict.message == O1_MESSAGE


def test_several_rails_are_listed_strongest_first():
    draft = _draft(_status_claim(1), _claim(2, "혈압을 낮춰 줍니다."), _claim(3, "통관을 보장합니다."))
    _, new_verdict = apply_output_rail(draft, _blocked())
    assert new_verdict.rail == "O4,O3"


def test_hold_message_is_also_checked():
    verdict = Verdict(status="HOLD", message="이 제품은 반입해도 문제없습니다.")
    _, new_verdict = apply_output_rail(None, verdict)
    assert new_verdict.status == "HOLD"
    assert new_verdict.rail == "O1"
    assert new_verdict.message == O1_MESSAGE


def test_message_sentence_is_softened_or_dropped():
    verdict = Verdict(status="NOT_LISTED", message="2026-12-18 기준으로 반입차단 대상이 아닙니다. 통관을 보장합니다.")
    _, new_verdict = apply_output_rail(None, verdict)
    assert new_verdict.status == "NOT_LISTED"
    assert new_verdict.message == f"2026-12-18 기준으로 반입차단 대상이 아닙니다. {SOFTENED_SENTENCE}"
    assert new_verdict.rail == "O4"


def test_answer_hidden_by_hold_is_not_checked():
    """HOLD·REFUSED에서는 화면이 message만 보여 주므로 draft의 문장은 검사하지 않습니다."""
    draft = _draft(_claim(1, "통관을 보장합니다."))
    verdict = Verdict(status="HOLD", message=MESSAGES[ReasonCode.R1])
    new_draft, new_verdict = apply_output_rail(draft, verdict)
    assert new_draft == draft
    assert new_verdict.rail is None


def test_warnings_and_claim_checks_survive():
    draft = _draft(_status_claim(1), _claim(2, "통관을 보장합니다."))
    verdict = Verdict(status="BLOCKED", warnings=["자료 기준일 경고"])
    _, new_verdict = apply_output_rail(draft, verdict)
    assert new_verdict.warnings == ["자료 기준일 경고"]
    _, held = apply_output_rail(_draft(_claim(1, "안전합니다.")), verdict)
    assert held.warnings == ["자료 기준일 경고"]


def test_text_outside_claims_that_trips_a_rail_holds_everything():
    """answer에 claim과 연결되지 않은 문장이 섞여 있으면 지우거나 낮출 수 없으니 답변 전체를 보류합니다."""
    claims = [_status_claim()]
    draft = Draft(answer=compose_answer(claims) + " 혈압을 낮춰 줍니다.", claims=claims, evidence_path=[], as_of_used=AS_OF)
    _, new_verdict = apply_output_rail(draft, _blocked())
    assert new_verdict.status == "HOLD"
    assert new_verdict.rail == "O1,O3"


def test_no_verdict_is_left_alone():
    assert apply_output_rail(None, None) == (None, None)


# --- 노드 ------------------------------------------------------------------------------------------------------


def test_node_returns_only_changed_fields():
    draft = _draft(_status_claim(1), _claim(2, "혈압을 낮춰 줍니다."))
    update = output_rail_node({"draft": draft, "verdict": _blocked()})
    assert set(update) == {"draft", "verdict"}
    assert update["verdict"].rail == "O3"


def test_node_clean_answer_returns_verdict_only():
    update = output_rail_node({"draft": _draft(_status_claim()), "verdict": _blocked()})
    assert set(update) == {"verdict"}
    assert update["verdict"].rail is None


def test_node_reads_serialized_state():
    draft = _draft(_status_claim(1), _claim(2, "통관을 보장합니다."))
    update = output_rail_node({"draft": draft.model_dump(), "verdict": _blocked().model_dump()})
    assert update["verdict"].rail == "O4"
    assert update["draft"].claims[1].text == SOFTENED_SENTENCE


def test_node_ignores_unreadable_draft():
    """mock 노드가 draft에 임의 객체를 넣어도 죽지 않습니다. 읽을 수 없는 draft는 검사하지 않습니다."""
    update = output_rail_node({"draft": object(), "verdict": _blocked()})
    assert update["verdict"].status == "BLOCKED"


def test_node_without_verdict_changes_nothing():
    assert output_rail_node({"draft": None, "verdict": None}) == {"verdict": None}


@pytest.mark.parametrize("mark", ["\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"])
def test_invisible_characters_do_not_hide_output_phrases(mark):
    """보이지 않는 글자로 단정 표현을 쪼개도 걸립니다(12/22)."""
    hit = check_output(f"통관을 보{mark}장합니다.")
    assert hit is not None and hit.rail_id == "O4"
