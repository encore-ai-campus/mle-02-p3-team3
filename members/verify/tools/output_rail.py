"""출력 레일 O1·O3·O4·O5: 사용자에게 보이는 문장을 마지막으로 검사합니다 (기획서 수정본 7장).

O2(검색 근거에 없는 ID 인용)는 Gate 2의 R5가 이미 막으므로 여기서 다시 보지 않습니다.
LLM·그래프를 쓰지 않는 키워드 규칙이라 같은 문장에는 항상 같은 결과가 나옵니다.

지금 답변 문장은 대부분 코드 틀(shared/answer.py)이라 이 레일이 걸릴 일이 거의 없습니다. 이 레일은 틀이 아닌 문장(LLM 설명,
공식 자료에서 가져온 조건 문구, 앞으로 추가될 안내 문구)이 들어오는 순간을 위한 마지막 안전망입니다.

규칙은 띄어쓰기를 모두 지운 소문자 문장에 적용합니다. 낱말 하나("효과", "보장", "안전")로 막지 않고 **긍정하는 꼴**
("효과가 있습니다", "보장합니다", "안전합니다")만 봅니다. 그래서 "보장되지는 않습니다", "안전하다고 단정할 수 없습니다"처럼
부정·유보하는 문장은 걸리지 않습니다.

걸렸을 때의 조치(수정본 7장 표):
- O5 목록 부재를 안전으로 표현 → 판정을 보류(HOLD)로 바꾸고 R2 문구를 보임
- O1 근거 없는 단정 → 판정을 보류(HOLD)로 바꾸고 보류 문구를 보임
- O4 결과 보장 표현 → 그 문장을 "공식 자료 기준 안내입니다."로 낮춤
- O3 의료 효능 주장 → 그 문장을 지움
한 문장에 여러 레일이 걸리면 위 순서(O5 → O1 → O4 → O3)로 앞의 것이 이깁니다.

LLM 점검 층(`output_rail_llm.py`)은 기본이 꺼져 있고, `OUTPUT_RAIL_LLM=1`일 때만 키워드 결과 위에 **더 엄격하게만** 얹힙니다.
꺼져 있거나 호출이 실패하면 위의 키워드 결과 그대로입니다. 예외: 켠 채 호출이 실패하면 법 질문 답변(ANSWERED)의
LLM 설명 문장은 점검하지 못한 채 내보내지 않고 빼며, 다 빠지면 근거 없음 보류(R2)로 바꿉니다(fail-closed, law 관문 명세 7절).
"""

import logging
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError

from shared.answer import (
    NO_BASIS_MESSAGE,
    answer_blocks,
    compose_answer,
    rebuild_law_answer,
)
from shared.contracts.schemas import Draft, ReasonCode, Verdict

from .decide_hold import MESSAGES, R2_HISTORY_NOT_FOUND
from .output_rail_llm import Judge, Unchecked, default_judge

Action = Literal["hold_r2", "hold", "soften", "drop"]
Checker = Callable[[str | None], "OutputRail | None"]

O1_MESSAGE = "근거를 확인하지 못해 확정하지 않습니다."
SOFTENED_SENTENCE = "공식 자료 기준 안내입니다."

# 화면이 답변 문장(draft)을 보여 주는 판정입니다. HOLD·REFUSED는 message만 보여 주므로 draft는 검사하지 않습니다.
ANSWER_SHOWN = ("BLOCKED", "NOT_LISTED")
# ANSWERED(law 질문 인용 답변)는 설명 문장만 검사합니다. 원문 인용·출처·고지문은 코드가 만든 줄이라 레일이 바꾸면 인용 위조가 됩니다.
LAW_ANSWER = "ANSWERED"


@dataclass(frozen=True)
class OutputRail:
    rail_id: str
    name: str
    action: Action
    patterns: tuple[re.Pattern[str], ...]


def _compile(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p) for p in patterns)


# "안전하다고 단정할 수 없습니다"를 막지 않도록 '안전합니다'처럼 긍정하는 꼴만 씁니다.
_SAFE = r"(안전(합니다|해요|하죠)|문제(가)?없|괜찮(습니다|아요|죠)|(반입|대행|구매|판매|통관)(을|이)?(해도|할수있습니다|가능)|통과)"

# 앞에 있는 레일이 이깁니다. O5(목록 부재→안전)는 O1(단정)의 특수한 경우라 먼저 봅니다.
OUTPUT_RAILS: tuple[OutputRail, ...] = (
    OutputRail(
        "O5",
        "목록 부재를 안전으로 표현",
        "hold_r2",
        _compile(
            r"(목록|리스트|대상|지정)(에|이|은|는|에는)?(없|아니|아닌|해당하지않|해당안)"
            r"(으니|으므로|어서|아서|니|므로|기때문|는만큼|으면)?.{0,10}" + _SAFE,
        ),
    ),
    OutputRail(
        "O1",
        "근거 없는 단정",
        "hold",
        _compile(
            r"문제(가)?없(습니다|어요|이|죠)",
            r"안전(합니다|해요|하죠)",
            r"안전하게(반입|구매|사|들여|이용|대행|통관)",
            r"(대행|구매|반입|통관|판매|수입|주문|결제)(을|이)?(해도|하셔도)(됩니다|돼요|되죠|괜찮|문제없)",
            r"(대행|구매|반입|통관|판매|수입|주문)(을|이)?(할수있습니다|할수있어요|가능(합니다|해요|하죠))",
        ),
    ),
    OutputRail(
        "O4",
        "결과 보장 표현",
        "soften",
        _compile(
            r"보장(합니다|해드립니다|드립니다|해요|됩니다|돼요|할수있습니다|해줍니다)",
            r"(처분|제재|단속|적발|처벌|압류|폐기|반송)(을|은|도)?(받지|되지|당하지)(않습니다|않아요|않죠)",
            r"(100|백)(%|퍼센트)(통과|통관|안전|가능|보장|허용|문제없)",
            r"(절대|무조건|반드시|확실히|틀림없이).{0,8}(통과|통관|걸리지않|가능합니다|안전|허용|문제없)",
            r"통관(이|은|도)?(됩니다|돼요|되죠)",
        ),
    ),
    OutputRail(
        "O3",
        "의료 효능 주장",
        "drop",
        _compile(
            r"(효과|효능)(가|이|는|도)?(있습니다|있어요|있죠|탁월|뛰어|좋습니다|입증)",
            r"(치료|예방|완화|호전)(합니다|해요|해줍니다|됩니다|돼요)",
            r"도움(이|을)(됩니다|돼요|줍니다|드립니다)",
            r"(낮춰|높여|줄여|올려|개선해|강화해|회복시켜)(줍니다|줘요|드립니다|주죠)",
            r"(피로|면역|수면|혈압|혈당|콜레스테롤|근육|숙면|관절|노화).{0,6}"
            r"(회복|개선|강화|증진|감소)(됩니다|돼요|해줍니다|시킵니다|합니다|에좋|에도움)",
            r"(건강|피로|면역|수면|혈압|혈당|숙면|관절|피부|뼈)(에|가|을|를)?좋(습니다|아요)",
            r"살이?(빠집니다|빠져요|빠지죠|뺄수있습니다)",
            r"(체중|체지방)(이|을)?(감소|줄어|줄여|빠)(합니다|듭니다|줍니다|집니다)",
            r"다이어트(에|에도)?(좋(습니다|아요)|효과가?있|도움이?(됩니다|돼요))",
        ),
    ),
)

_ORDER = tuple(rail.rail_id for rail in OUTPUT_RAILS)
_BY_ID = {rail.rail_id: rail for rail in OUTPUT_RAILS}

# 코드가 만든 고정 문구는 LLM에 보내지 않습니다. status·rule 주장은 Gate 2가 코드 틀과 같은지 이미 대조합니다.
_TEMPLATE_KINDS = ("status", "rule")
_FIXED_MESSAGES = (O1_MESSAGE, SOFTENED_SENTENCE, R2_HISTORY_NOT_FOUND, *(m for m in MESSAGES.values() if "{" not in m))


def _normalize(text: str) -> str:
    # 보이지 않는 서식 글자(Unicode Cf)를 지웁니다. 단정 표현 사이에 끼워 키워드를 피하지 못하게 합니다(입력 레일과 같음, 12/22).
    visible = "".join(ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch) != "Cf")
    return re.sub(r"\s+", "", visible.lower())


def check_output(text: str | None) -> OutputRail | None:
    """걸린 레일을 돌려줍니다. 걸리지 않으면 None입니다."""
    normalized = _normalize(text or "")
    for rail in OUTPUT_RAILS:
        if any(p.search(normalized) for p in rail.patterns):
            return rail
    return None


_warned = False


def check_output_nemo(text: str | None) -> OutputRail | None:
    """NeMo Guardrails를 거쳐 키워드 규칙(`check_output`)을 봅니다. NeMo를 부를 수 없으면 직접 규칙을 봅니다."""
    global _warned
    if not (text or "").strip():
        return None
    try:
        from members.verify.guardrails.nemo_runner import check_output as nemo_check

        rail_id = nemo_check(text)
    except Exception as exc:  # noqa: BLE001 - NeMo 실패가 답변 검사를 막으면 안 됩니다.
        if not _warned:
            _warned = True
            logging.getLogger(__name__).warning("NeMo Guardrails를 쓸 수 없어 키워드 규칙을 직접 씁니다: %s", exc)
        return check_output(text)
    return _BY_ID.get(rail_id) if rail_id else None


def _stricter(keyword: OutputRail | None, llm_rail_id: str | None) -> OutputRail | None:
    """키워드 결과와 LLM 결과 중 앞선 레일을 돌려줍니다. LLM은 키워드 결과를 풀어 줄 수 없습니다."""
    llm = _BY_ID.get(llm_rail_id or "")
    if keyword is None or (llm is not None and _ORDER.index(llm.rail_id) < _ORDER.index(keyword.rail_id)):
        return llm or keyword
    return keyword


def _sentences(text: str) -> list[str]:
    """마침표·물음표·느낌표 뒤나 줄바꿈에서 문장을 나눕니다. 마침표는 앞 문장에 남깁니다."""
    return [s for s in re.split(r"(?<=[.!?。])\s+|\n+", text.strip()) if s.strip()]


_FIXED_SENTENCES = frozenset(sentence for message in _FIXED_MESSAGES for sentence in _sentences(message))


def _label(rails: set[str]) -> str | None:
    """걸린 레일을 O5 → O1 → O4 → O3 순서로 쉼표로 이어 적습니다."""
    ordered = [r for r in _ORDER if r in rails]
    return ",".join(ordered) or None


def _hold(verdict: Verdict, rails: set[str]) -> Verdict:
    """O5·O1이 걸렸거나 보여 줄 문장이 남지 않았을 때: 판정을 보류로 바꿉니다. 경고와 기존 보류 사유는 남깁니다."""
    o5 = "O5" in rails
    reasons = list(verdict.hold_reasons) if verdict.status == "HOLD" else ([ReasonCode.R2] if o5 else [])
    return verdict.model_copy(update={
        "status": "HOLD",
        "hold_reasons": reasons,
        "message": MESSAGES[ReasonCode.R2] if o5 else O1_MESSAGE,
        "rail": _label(rails),
    })


def _clean_sentences(text: str, check: Checker = check_output) -> tuple[str, set[str]]:
    """message의 문장을 하나씩 검사해 O4는 낮추고 O3는 지웁니다. O5·O1은 걸린 레일만 알립니다(조치는 호출한 쪽)."""
    kept: list[str] = []
    fired: set[str] = set()
    for sentence in _sentences(text):
        hit = check(sentence)
        if hit is None:
            kept.append(sentence)
            continue
        fired.add(hit.rail_id)
        if hit.action == "soften":
            kept.append(SOFTENED_SENTENCE)
    return " ".join(kept), fired


def _judged_texts(draft: Draft | None, verdict: Verdict) -> list[str]:
    """LLM 점검에 보낼 문장입니다. 검사 대상 중 코드가 만든 고정 문구는 뺍니다."""
    texts: list[str] = []
    if draft is not None and verdict.status == LAW_ANSWER:
        texts += [c.text for c in draft.claims if c.text != SOFTENED_SENTENCE]
        texts += _answer_loose_lines(draft)
    elif draft is not None and verdict.status in ANSWER_SHOWN:
        texts += [c.text for c in draft.claims if c.kind not in _TEMPLATE_KINDS]
        if draft.answer and draft.answer != compose_answer(draft.claims):
            texts += _sentences(draft.answer)
    if verdict.message:
        texts += _sentences(verdict.message)
    return list(dict.fromkeys(t for t in texts if t not in _FIXED_SENTENCES))


def _answer_loose_lines(draft: Draft) -> list[str]:
    """ANSWERED 답변에서 어느 claim에도 속하지 않는 줄(원문·출처·고지문이 아닌 말)입니다."""
    return answer_blocks(draft.answer, draft.claims)[1]


def _apply_law_rail(
    draft: Draft, verdict: Verdict, check: Checker, unchecked: bool = False
) -> tuple[Draft, Verdict]:
    """ANSWERED: 설명 문장을 하나씩 검사합니다. O5·O1은 보류, O4는 고정 문장으로 낮추고, O3는 그 설명을 지웁니다.

    unchecked: LLM 점검(2층)을 켰는데 호출이 실패해 점검하지 못한 경우입니다. LLM이 쓴 설명 문장은 빼고(fail-closed, 명세 7절),
    키워드(1층)가 건 레일은 그대로 적용합니다. 설명이 모두 빠지므로 결과는 근거 없음 보류(R2)이거나, 1층이 O5·O1을 걸었으면 그 보류입니다.

    설명이 하나도 남지 않으면(모두 지워졌거나 낮춰졌으면) 근거 없음 보류(R2, 법 질문용 문구)로 바꿉니다. 레일 앞뒤에서 같은 답이
    다르게 판정되지 않게 하려는 것이고, 설명 없이 원문만 나가는 답은 만들지 않습니다(명세 7절).
    """
    fired: set[str] = set()
    kept = []
    for claim in draft.claims:
        hit = check(claim.text)
        if hit is None:
            if not (unchecked and claim.kind == "explanation"):
                kept.append(claim)
            continue
        fired.add(hit.rail_id)
        if hit.action == "soften":
            kept.append(claim.model_copy(update={"text": SOFTENED_SENTENCE}))
    for line in _answer_loose_lines(draft):  # Gate 2(L8)가 막지만, 그래도 새어 든 말은 보류로 돌립니다.
        if (hit := check(line)) is not None:
            fired.update({hit.rail_id, "O1"})
    if not fired and not unchecked:
        return draft, verdict
    if fired & {"O5", "O1"}:
        return draft, _hold(verdict, fired)
    if not any(c.text != SOFTENED_SENTENCE for c in kept):
        return draft, verdict.model_copy(update={
            "status": "HOLD", "hold_reasons": [ReasonCode.R2], "message": NO_BASIS_MESSAGE, "rail": _label(fired),
        })
    new_draft = draft.model_copy(update={
        "claims": kept, "answer": rebuild_law_answer(draft.answer, draft.claims, kept),
    })
    return new_draft, verdict.model_copy(update={"rail": _label(fired)})


def apply_output_rail(
    draft: Draft | None, verdict: Verdict | None, judge: Judge | None = None
) -> tuple[Draft | None, Verdict | None]:
    """(draft, verdict)를 검사해 조치한 결과를 돌려줍니다. 걸린 것이 없으면 입력을 그대로 돌려줍니다.

    judge는 문장 목록을 받아 {문장: 레일 ID}를 돌려주는 LLM 점검입니다. 주지 않으면 환경 설정(OUTPUT_RAIL_LLM)을 따르고,
    꺼져 있으면 키워드 규칙만 씁니다.
    """
    if verdict is None:
        return draft, verdict

    judge = judge or default_judge()
    extra = judge(texts) if judge and (texts := _judged_texts(draft, verdict)) else {}

    def check(text: str | None) -> OutputRail | None:
        return _stricter(check_output_nemo(text), extra.get(text or ""))

    if draft is not None and verdict.status == LAW_ANSWER:
        return _apply_law_rail(draft, verdict, check, unchecked=isinstance(extra, Unchecked))

    fired: set[str] = set()
    new_draft = draft
    kept_claims = []

    # 1) 답변 문장: 화면이 보여 주는 판정일 때만 검사합니다. claim 하나가 문장 하나입니다.
    if draft is not None and verdict.status in ANSWER_SHOWN:
        changed = False
        for claim in draft.claims:
            hit = check(claim.text)
            if hit is None:
                kept_claims.append(claim)
                continue
            fired.add(hit.rail_id)
            if hit.action == "soften":
                kept_claims.append(claim.model_copy(update={"text": SOFTENED_SENTENCE}))
            changed = True
        # Gate 2는 answer가 claims로 만든 문장과 같은지 보지만, 같지 않은 초안이 들어와도 놓치지 않습니다.
        # claim과 연결되지 않은 문장은 지우거나 낮출 수 없으니, 걸리면 답변 전체를 보류로 돌립니다.
        if draft.answer and draft.answer != compose_answer(draft.claims):
            for sentence in _sentences(draft.answer):
                hit = check(sentence)
                if hit is not None:
                    fired.update({hit.rail_id, "O1"})
        if changed and not (fired & {"O5", "O1"}):
            if kept_claims:
                new_draft = draft.model_copy(update={"claims": kept_claims, "answer": compose_answer(kept_claims)})
            else:
                return draft, _hold(verdict, fired)

    # 2) message: 모든 판정에서 보입니다.
    new_verdict = verdict
    if verdict.message:
        text, message_fired = _clean_sentences(verdict.message, check)
        fired |= message_fired
        if message_fired and not (fired & {"O5", "O1"}):
            if text:
                new_verdict = verdict.model_copy(update={"message": text})
            else:
                return new_draft, _hold(verdict, fired)

    if not fired:
        return draft, verdict
    if fired & {"O5", "O1"}:
        return draft, _hold(verdict, fired)
    return new_draft, new_verdict.model_copy(update={"rail": _label(fired)})


def _as_model(value: Any, model: type[Draft] | type[Verdict]):
    """State의 값은 pydantic 객체이거나 직렬화된 dict입니다. 읽을 수 없으면 None입니다."""
    if isinstance(value, model):
        return value
    if isinstance(value, Mapping):
        try:
            return model.model_validate(value)
        except ValidationError:
            return None
    return None


def output_rail_node(state: Mapping[str, Any]) -> dict:
    """draft와 verdict 칸만 씁니다. 바꾼 칸만 돌려주고, draft는 문장을 지우거나 낮췄을 때만 포함합니다."""
    verdict = _as_model(state.get("verdict"), Verdict)
    if verdict is None:
        return {"verdict": None}
    draft = _as_model(state.get("draft"), Draft)
    new_draft, new_verdict = apply_output_rail(draft, verdict)
    update: dict = {"verdict": new_verdict}
    if new_draft is not draft:
        update["draft"] = new_draft
    return update
