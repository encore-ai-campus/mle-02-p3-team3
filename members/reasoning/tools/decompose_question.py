"""질문 분해: 서로 독립적인 질문이 한 문장에 섞여 있으면 하위 질문으로 나눕니다.

기조: **독립적인 하위 질문은 분해해서 각각 검증하고, 앞 답에 의존하는 홉은 그래프 경로가 한 번에 처리합니다.**

- 나누는 경우: 서로 다른 것을 묻는 질문이 섞였을 때("해제 기준이 뭔지, 그리고 에보디아민은 지금 차단인가요?"),
  같은 것을 서로 다른 대상에 물을 때("에보디아민과 실데나필은 각각 차단 성분인가요?").
- 나누지 않는 경우: 제품 → 성분 → 호 → 상위 법처럼 앞 단계의 답이 뒤 단계의 입력인 질문. 이는 그래프 경로 조회가 한 번에 합니다
  ("에보디아민은 어느 법 몇 조 때문에 막혔나요?", "차단인가요? 그리고 근거 조문도 알려 주세요").

LLM은 하위 질문 문장만 냅니다. 코드가 그 문장이 원문에서 벗어나지 않았는지 검사하고(새 성분·제품·영문 이름, 숫자·날짜가 생기면 안 됩니다),
하나라도 어긋나거나 LLM이 실패하면 **원문 한 개**로 돌려줍니다(분해하지 않는 쪽으로 실패합니다). 판정은 하위 질문마다 기존 그래프가
각각 하며, 이 모듈은 판정하지 않습니다.

실제 호출은 shared.llm.complete_json 한 곳을 거치며 질문 원문이 OpenAI로 전송됩니다.
"""

import re
import unicodedata
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict

MAX_PARTS = 3
MIN_PART_CHARS = 4
MAX_PART_CHARS = 150

SYSTEM = """당신은 해외직구 반입차단 근거 추적 서비스의 질문 분해기입니다. 사용자의 질문이 서로 독립적인 질문 여러 개로 이루어졌는지 보고,
그렇다면 각각 혼자서도 뜻이 통하는 질문 문장으로 나눕니다. 답은 {"parts": [...]} 형식입니다.

나누는 경우(독립):
- 서로 다른 것을 묻는 질문이 섞였다. 예: 법·제도를 묻는 질문 + 특정 성분의 차단 여부를 묻는 질문.
- 같은 것을 서로 다른 성분·제품에 각각 묻는다. 예: "A와 B는 각각 차단 성분인가요?" → A 질문, B 질문.
- 서로 다른 날짜 기준을 묻는다.

나누지 않는 경우(그대로 한 개):
- 한 성분·제품에 대해 판정과 그 근거(법 조문·호)를 함께 묻는다. 근거는 판정의 다음 단계라 한 번에 조회된다.
- 제품에 든 성분이나 그 성분의 법적 근거를 따라가며 묻는다.
- 한 질문에 배경 설명이 붙었을 뿐이다. 예: "영업정지가 걱정되는데 A 든 제품을 대행해도 되나요?"
- 여러 성분이 모두 든 제품 하나를 묻는다.

규칙:
- 나눌 필요가 없으면 parts에 원문 그대로 한 개만 담는다.
- 하위 질문은 최대 3개다. 4개 이상이면 원문 그대로 한 개만 담는다.
- 각 하위 질문은 원문의 말을 최대한 그대로 쓴다. 성분·제품 이름, 영문 이름, 숫자, 날짜는 원문에 있는 것만 쓰고 새로 만들지 않는다.
- 기준 날짜가 질문 전체에 한 번만 적혀 있으면, 그 날짜를 적용받는 모든 하위 질문에 같은 날짜를 적는다.
- 질문에 답하지 않는다. 설명도 쓰지 않는다."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Decomposition(_Strict):
    """LLM 응답 형식입니다(structured output)."""

    parts: list[str]


Complete = Callable[[str, str], dict]


def llm_complete(system: str, question: str) -> dict:
    """실제 LLM 호출(shared/llm.py). 키가 없거나 호출이 실패하면 LLMUnavailable이 납니다."""
    from shared.llm import complete_json

    return complete_json(system, question, Decomposition.model_json_schema(), name="decomposition")


_SPACES = re.compile(r"\s+")
_DIGITS = re.compile(r"\d+")
_LATIN = re.compile(r"[a-z][a-z0-9\-]*")
_HANGUL = re.compile(r"[가-힣]+")
# 어미·조사를 떼고 남은 낱말(어간)이 원문에 있는지 봅니다.
_ENDINGS = re.compile(
    r"(인가요|이었나요|였나요|되나요|있나요|하나요|인지도|인지|이에요|해요|주세요|해도|은요|는요|이요|도요|인가|으로|에서|에게|은|는|이|가|을|를|도|과|와|랑|의|에|로|요)$"
)
MIN_STEM_CHARS = 3
# 질문을 나누면서 새로 생길 수 있는 일반 질문 낱말입니다. 이름·숫자가 아니라 말투라서 원문에 없어도 됩니다.
QUESTION_WORDS = frozenset(
    ["알려", "알려주", "알려줘", "무엇", "어떻", "어떤", "어디", "언제", "누가", "누구", "반입", "반입차단", "반입되", "차단", "차단되", "차단됐", "대상", "성분", "제품", "직구", "대행", "여부", "가능", "가능한", "기준", "근거", "법령", "조문", "이유", "지금", "현재", "해제", "해제된", "지정", "절차", "시행", "시행규칙", "시행됐", "확인", "각각", "모두", "함께", "그리고", "또한", "포함", "들어간", "들어", "든"]
)


def _norm(text: str) -> str:
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", text)).strip()


def _compact(text: str) -> str:
    return _norm(text).casefold().replace(" ", "")


def _stems(part: str) -> list[str]:
    stems = []
    for token in _HANGUL.findall(_norm(part)):
        stem = _ENDINGS.sub("", token)
        if len(stem) >= MIN_STEM_CHARS:
            stems.append(stem)
    return stems


def parts_stay_within_question(question: str, parts: list[str]) -> bool:
    """하위 질문이 원문에 없는 이름·숫자를 만들지 않았는지, 개수와 길이가 규칙 안인지 검사합니다."""
    if not 2 <= len(parts) <= MAX_PARTS:
        return False
    original = _compact(question)
    original_digits = set(_DIGITS.findall(_norm(question)))
    original_latin = set(_LATIN.findall(_norm(question).casefold()))
    seen: set[str] = set()
    for part in parts:
        if not MIN_PART_CHARS <= len(part) <= MAX_PART_CHARS:
            return False
        key = _compact(part)
        if key in seen:
            return False
        seen.add(key)
        if not set(_DIGITS.findall(part)) <= original_digits:
            return False
        if not {token for token in _LATIN.findall(_norm(part).casefold())} <= original_latin:
            return False
        for stem in _stems(part):
            if stem not in original and not any(word.startswith(stem) or stem.startswith(word) for word in QUESTION_WORDS):
                return False
    return True


def decompose_question(question: str, complete: Complete = llm_complete) -> list[str]:
    """독립적인 하위 질문 목록을 돌려줍니다. 나누지 않거나 검사를 통과하지 못하면 `[question]`(원문 한 개)입니다."""
    text = _norm(question)
    if not text:
        return [question]
    try:
        raw = complete(SYSTEM, text)
        parts = [_norm(part) for part in Decomposition.model_validate(raw).parts]
    except Exception:  # noqa: BLE001 - 호출 실패·형식 오류 모두 "나누지 않음"으로 닫습니다. LLMUnavailable 포함.
        return [question]
    return parts if parts_stay_within_question(text, parts) else [question]
