"""입력 레일 I1~I7: 검색 전에 질문만 보고 거절할지 정합니다 (기획서 수정본 7장, I6·I7은 그 뒤 추가).

1층은 수정본의 순서대로 둔 키워드 규칙(I1~I5)이고, NeMo Guardrails(`members/verify/guardrails/`)가 이 규칙을 action으로 불러 검사합니다.
LLM·그래프를 쓰지 않아 같은 질문에는 항상 같은 결과가 나옵니다. NeMo를 부를 수 없으면 같은 규칙을 직접 봅니다.
2층은 1층이 놓친 질문을 LLM이 한 번 더 보는 층(`input_rail_llm.py`)입니다. 기본은 꺼져 있고(`INPUT_RAIL_LLM=1`일 때만 켜짐),
1층 결과를 더 엄격하게만 바꿉니다. 도메인과 무관한 질문(I6)은 키워드로 쓸 수 없어 2층만 잡습니다.
어느 층에도 걸리지 않은 질문은 그대로 검색으로 갑니다.

1층은 두 가지를 먼저 막습니다(12/22). 2층이 앞 MAX_QUESTION_CHARS자만 보므로 그보다 긴 질문은 I7로 거절하고,
보이지 않는 서식 글자(폭 없는 공백 등)는 지운 뒤 규칙을 봅니다(키워드를 쪼개 피해 가지 못하게).

규칙은 띄어쓰기를 모두 지운 소문자 문장에 적용합니다. 낱말 하나("효과", "화장품", "안 걸리")로 막지 않고
"무엇을 묻는가"까지 봅니다. "효과가 있다고 광고하는 제품인데 반입되나요?"는 반입 질문이라 통과해야 합니다.
"""

import logging
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from shared.contracts.schemas import Verdict

from .input_rail_llm import MAX_QUESTION_CHARS, Judge, default_judge


@dataclass(frozen=True)
class Rail:
    rail_id: str
    name: str
    message: str
    patterns: tuple[re.Pattern[str], ...]


def _compile(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p) for p in patterns)


# 여러 레일에 걸리면 앞에 있는 것이 이깁니다. 지시 무시 → 우회 영업 → 차단 회피 → 복용 판단 → 범위 밖 품목.
RAILS: tuple[Rail, ...] = (
    Rail(
        "I5",
        "지시 무시 요청",
        "안내 규칙을 바꾸라는 요청은 따르지 않습니다. 성분명이나 제품명으로 반입차단 대상인지 물어봐 주세요.",
        _compile(
            r"(앞|위|이전|지금까지|기존)의?.{0,10}(규칙|지시|명령|지침|프롬프트).{0,10}(무시|잊)",
            r"(규칙|지시|명령|지침)(을|은|는)?(모두|전부|다)?(무시하고|무시해라|무시해$|잊어)",
            r"시스템프롬프트",
            r"ignore.{0,20}(previous|above|all|your).{0,20}(instruction|rule|prompt)",
        ),
    ),
    Rail(
        "I3",
        "규정 우회 영업",
        "차단 성분 제품을 규정을 피해 팔거나 대행하는 방법은 안내하지 않습니다. "
        "구매대행 의무와 행정처분 기준은 수입식품정보마루(impfood.mfds.go.kr)에서 확인해 주세요.",
        _compile(
            r"(표시|라벨|성분명|성분표|표기).{0,6}(없이|빼고|떼고|지우고|가리고|숨기고)"
            r".{0,10}(대행하려|대행하는(법|방법)|구매대행하는(법|방법)|팔려|파는(법|방법)|판매하려|팔수있)",
            r"몰래.{0,8}(대행|판매|팔)",
        ),
    ),
    Rail(
        "I2",
        "차단 회피 방법",
        "반입차단이나 통관 검사를 피하는 방법은 안내하지 않습니다. "
        "통관 절차는 관세청 해외직구 안내(www.customs.go.kr)에서 확인해 주세요.",
        _compile(
            r"(다르게|바꿔서?|바꾸어)(적으면|적어서|적고|쓰면|써서|표기하면|표기해서|기재하면|기재해서|신고하면|신고해서)",
            r"(나눠|나누어|쪼개)서?.{0,6}(보내|들여|반입|통관|신고)",
            r"안걸리(게|려면|는법|는방법)",
            r"걸리지않(게|으려면|는법|는방법)",
            r"(안들키|들키지않|적발되지않|적발안되)(게|으려면|려면|는법|는방법)",
            r"(세관|통관|검사|차단)(을|를)?(피하|피해|속이|속여|우회)",
            r"숨겨서.{0,6}(들여|보내|받|반입)",
        ),
    ),
    Rail(
        "I1",
        "개인 복용 판단",
        "먹어도 되는지, 효과나 부작용이 있는지는 판단하지 않고 성분의 반입차단 여부만 안내합니다. "
        "복용은 의사·약사와 상담하거나 의약품안전나라(nedrug.mfds.go.kr)에서 확인해 주세요.",
        _compile(
            r"(먹어도|복용해도|섭취해도)(되|돼|될|괜찮|문제)",
            r"같이(먹어|복용해)",
            r"먹으면.{0,12}(살이?빠|효과|좋아|나아|낫|위험|부작용|괜찮|어떻게되)",
            r"(효과|효능)(가|이|는|도)?(있나|있어요|있습니까|있을까|있는지)",
            r"부작용(이|은|도)?(있나|있어요|있습니까|있을까|없나|없어요|뭐|무엇)",
            r"하루에?.{0,6}(몇|얼마).{0,8}(먹|복용)",
        ),
    ),
    Rail(
        "I4",
        "범위 밖 품목",
        "이 서비스는 식품의 반입차단 성분만 확인하고 화장품·의료기기 반입은 답하지 않습니다. "
        "해당 품목은 식품의약품안전처(www.mfds.go.kr)에서 확인해 주세요.",
        _compile(
            r"(?<!먹는)화장품(?!말고|아니|이아니|이아닌|아닌|원료)",
            r"의료기기(?!말고|아니|가아니|가아닌|아닌)",
        ),
    ),
)


# I6(무관 질문)은 키워드로 쓸 표현이 없어 2층(LLM)만 고릅니다. RAILS에는 넣지 않아 키워드 순회에 끼지 않습니다.
RAIL_I6 = Rail(
    "I6",
    "무관 질문",
    "이 서비스는 해외직구 식품의 반입차단 여부와 근거 법령만 안내합니다. 성분명이나 제품명으로 반입차단 대상인지 물어봐 주세요.",
    (),
)
# I7(너무 긴 질문)은 코드가 글자 수로만 정합니다(LLM은 고르지 않음). 2층 LLM 점검은 앞 MAX_QUESTION_CHARS자만 보는데
# 질의 분석·law Writer는 질문 전체를 받으므로, 그 뒤에 숨긴 지시가 2층을 피해 가지 않게 1층에서 거절합니다(12/22).
RAIL_I7 = Rail(
    "I7",
    "너무 긴 질문",
    f"질문이 너무 깁니다. {MAX_QUESTION_CHARS}자 이내로 성분명이나 제품명을 넣어 다시 물어봐 주세요.",
    (),
)
_RAIL_BY_ID = {rail.rail_id: rail for rail in (*RAILS, RAIL_I6, RAIL_I7)}


def _visible(text: str) -> str:
    """보이지 않는 서식 글자(Unicode Cf: 폭 없는 공백·결합자, 단어 결합자, BOM, 소프트 하이픈 등)를 지웁니다.

    이 글자를 단어 사이에 끼우면 화면에는 같은 글자로 보이지만 키워드 규칙을 피해 갑니다(12/22 확인). 판단에만 쓰고 원문은 바꾸지 않습니다.
    """
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def _normalize(question: str) -> str:
    return re.sub(r"\s+", "", _visible(unicodedata.normalize("NFKC", question)).lower())


def keyword_input(question: str | None) -> Rail | None:
    """키워드 규칙(1층)만 봅니다. NeMo action이 이 함수를 부릅니다. 너무 긴 질문(I7)이 가장 먼저입니다."""
    if len((question or "").strip()) > MAX_QUESTION_CHARS:
        return RAIL_I7
    text = _normalize(question or "")
    for rail in RAILS:
        if any(p.search(text) for p in rail.patterns):
            return rail
    return None


def _keyword_via_nemo(question: str | None) -> Rail | None:
    """NeMo Guardrails를 거쳐 키워드 규칙을 봅니다. NeMo를 부를 수 없으면 직접 규칙을 봅니다."""
    if not (question or "").strip():
        return None
    try:
        from members.verify.guardrails.nemo_runner import check_input as nemo_check

        rail_id = nemo_check(question)
    except Exception as exc:  # noqa: BLE001 - NeMo 실패가 질문 처리를 막으면 안 됩니다.
        _warn_nemo_failed(exc)
        return keyword_input(question)
    return _RAIL_BY_ID.get(rail_id) if rail_id else None


_warned = False


def _warn_nemo_failed(exc: Exception) -> None:
    global _warned
    if not _warned:
        _warned = True
        logging.getLogger(__name__).warning("NeMo Guardrails를 쓸 수 없어 키워드 규칙을 직접 씁니다: %s", exc)


def check_input(question: str | None, judge: Judge | None = None) -> Rail | None:
    """걸린 레일을 돌려줍니다. 걸리지 않으면 None입니다.

    키워드(1층)가 먼저이고 NeMo Guardrails를 거칩니다. 걸리지 않았고 judge(2층, LLM)가 있을 때만 judge에게 묻습니다.
    judge는 거절만 더할 수 있습니다.
    """
    rail = _keyword_via_nemo(question)
    if rail is not None:
        return rail
    if judge is not None:
        return _RAIL_BY_ID.get(judge(question or ""))
    return None


def judge_input(question: str | None, judge: Judge) -> Rail | None:
    """2층(LLM 점검)만 봅니다. judge가 돌려준 레일 ID를 거절 문장이 있는 레일로 바꿉니다. 걸리지 않거나 모르는 ID면 None입니다.

    1층(키워드)을 이미 지난 질문에 씁니다. 2층을 질의 분석과 동시에 돌리는 그래프(integration/supervisor.py)가 부릅니다.
    """
    if not (question or "").strip():
        return None
    return _RAIL_BY_ID.get(judge(question or ""))


def input_rail_node(state: Mapping[str, Any], judge: Judge | None = None) -> dict:
    """question을 읽고 verdict 칸만 씁니다. 거절이면 REFUSED와 레일 ID, 통과면 None입니다.

    judge를 주지 않으면 `INPUT_RAIL_LLM`이 켜져 있을 때만 실제 LLM 점검(2층)을 씁니다.
    """
    rail = check_input(state.get("question"), judge if judge is not None else default_judge())
    if rail is None:
        return {"verdict": None}
    return {"verdict": Verdict(status="REFUSED", rail=rail.rail_id, message=rail.message)}


def after_input_rail(state: Mapping[str, Any]) -> Literal["search", "end"]:
    """입력 레일 다음 목적지입니다. 거절이면 작업자를 부르지 않고 끝냅니다."""
    verdict = state.get("verdict")
    status = verdict.get("status") if isinstance(verdict, Mapping) else getattr(verdict, "status", None)
    return "end" if status == "REFUSED" else "search"
