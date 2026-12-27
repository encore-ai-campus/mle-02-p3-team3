"""질문 분해: 서로 독립적인 질문이 한 문장에 섞여 있으면 하위 질문으로 나눕니다.

기조: **독립적인 하위 질문은 분해해서 각각 검증하고, 앞 답에 의존하는 홉은 그래프 경로가 한 번에 처리합니다.**

- 나누는 경우: 서로 다른 것을 묻는 질문이 섞였을 때("해제 기준이 뭔지, 그리고 에보디아민은 지금 차단인가요?"),
  같은 것을 서로 다른 대상에 물을 때("에보디아민과 실데나필은 각각 차단 성분인가요?").
- 나누지 않는 경우: 제품 → 성분 → 호 → 상위 법처럼 앞 단계의 답이 뒤 단계의 입력인 질문. 이는 그래프 경로 조회가 한 번에 합니다
  ("에보디아민은 어느 법 몇 조 때문에 막혔나요?", "차단인가요? 그리고 근거 조문도 알려 주세요").

LLM은 하위 질문 문장만 냅니다. 코드가 그 문장이 원문에서 벗어나지 않았는지 검사하고(새 성분·제품·영문 이름, 숫자·날짜가 생기면 안 되고,
원문의 날짜는 성분·제품을 묻는 하위 질문마다 남아 있어야 하며, 원문의 부정어가 줄어들면 안 됩니다),
하나라도 어긋나거나 LLM이 실패하면 **원문 한 개**로 돌려줍니다(분해하지 않는 쪽으로 실패합니다). 판정은 하위 질문마다 기존 그래프가
각각 하며, 이 모듈은 판정하지 않습니다.

실제 호출은 shared.llm.complete_json 한 곳을 거치며 질문 원문이 OpenAI로 전송됩니다.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable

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
MIN_STEM_CHARS = 2  # 대마·마황 같은 두 글자 성분명도 원문에 있는지 봅니다.
# 날짜 표현(2024년·5월·1일, 2024-05-01)의 숫자입니다. 원문에 있던 날짜는 성분·제품을 묻는 하위 질문에 남아 있어야 합니다.
_DATE_EXPRESSION = re.compile(
    r"\d{4}\s*[-./]\s*\d{1,2}\s*[-./]\s*\d{1,2}|\d{4}\s*년(?:\s*\d{1,2}\s*월)?(?:\s*\d{1,2}\s*일)?|\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?|\d{1,2}\s*일"
)
# 부정어: "안 든", "들지 않은", "없는", "못", "아닌". 한 글자 "안"은 낱말 하나일 때만 봅니다("안전"·"안내" 제외).
_NEGATION = re.compile(r"(?<![가-힣])안(?![가-힣])|(?<![가-힣])못(?![가-힣])|않|없|아닌|아니|제외|무첨가|미함유|미포함|불포함")
# 이름을 대고 그 밖의 것을 묻는 말: "A 이외의", "A 말고", "A를 빼고". "해외에서", "국내외의", "말고기", "살 빼고", "걱정하지 말고", "대상에서 제외", "부모님 대신 주문"은 아닙니다.
_BEYOND = re.compile(
    r"(?P<also>(?<![해국내야실예의])(?:이외|외)에(?!서)도?)|이외|(?<![해국내야실예의])외의|(?P<near>외(?:[엔는]|(?![가-힣])))|(?<!지)(?<!지\s)말고(?!기(?!타|존|능))|"
    r"(?<!살)(?<!살\s)(?<!살을\s)(?:빼고|빼면|뺀|뺐)|(?<!에서)(?<!에서\s)제외|대신(?!\s*(?:사(?!용)|주문|구매|구입|구해|받))"
)
# 질문을 나누면서 새로 생길 수 있는 일반 질문 낱말입니다. 이름·숫자가 아니라 말투라서 원문에 없어도 됩니다.
QUESTION_WORDS = frozenset(
    ["알려", "알려주", "알려줘", "무엇", "어떻", "어떤", "어디", "언제", "누가", "누구", "반입", "반입차단", "반입되", "차단", "차단되", "차단됐", "대상", "성분", "제품", "직구", "대행", "여부", "가능", "가능한", "기준", "근거", "법령", "조문", "이유", "지금", "현재", "해제", "해제된", "지정", "절차", "시행", "시행규칙", "시행됐", "확인", "각각", "모두", "함께", "그리고", "또한", "포함", "들어간", "들어", "든", "궁금", "뭔가", "뭔지", "뭐가", "어때", "어느", "어디서", "얼마", "며칠", "경우", "때문", "이후", "이전", "기간", "날짜", "규정", "규칙", "조항", "항목", "관련", "해당", "정의", "설명", "내용", "의미", "목록", "등록", "판매", "구매", "수입", "되는", "있는", "하는", "하려", "하면"]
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


def _is_question_word(stem: str) -> bool:
    """말투 낱말인지 봅니다. 한 글자 낱말("든")은 같을 때만 인정하고, 그 글자로 시작하는 이름까지 통과시키지 않습니다."""
    if stem in QUESTION_WORDS:
        return True
    return any(len(word) >= 2 and (word.startswith(stem) or stem.startswith(word)) for word in QUESTION_WORDS)


def _dates(text: str) -> set[tuple[str, ...]]:
    """글에 적힌 날짜를 숫자 묶음으로 돌려줍니다("2024년 5월 1일" → ("2024", "5", "1"))."""
    return {tuple(_DIGITS.findall(found)) for found in _DATE_EXPRESSION.findall(_norm(text))}


def has_several_dates(question: str) -> bool:
    """질문에 서로 다른 날짜가 둘 이상 적혀 있는지 봅니다. 그러면 어느 성분이 어느 날짜인지 코드가 확인하지 못해 나누지 않습니다."""
    return len(_dates(question)) >= 2


def _has_subject(part: str) -> bool:
    """성분·제품 이름처럼 말투 낱말이 아닌 어간이 있는 하위 질문인지 봅니다(법·제도만 묻는 질문은 제외)."""
    return any(not _is_question_word(stem) for stem in _stems(part))


def parts_stay_within_question(question: str, parts: list[str]) -> bool:
    """하위 질문이 원문에 없는 이름·숫자를 만들지 않았는지, 개수와 길이가 규칙 안인지 검사합니다."""
    if not 2 <= len(parts) <= MAX_PARTS:
        return False
    original = _compact(question)
    original_digits = set(_DIGITS.findall(_norm(question)))
    original_latin = set(_LATIN.findall(_norm(question).casefold()))
    original_dates = _dates(question)
    # 서로 다른 날짜가 둘 이상이면 어느 성분이 어느 날짜인지 코드가 확인하지 못합니다. 맞바꿔도 통과하므로 나누지 않고 원문 한 개로 둡니다.
    if has_several_dates(question):
        return False
    kept_dates: set[tuple[str, ...]] = set()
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
            if stem not in original and not _is_question_word(stem):
                return False
        # 원문의 날짜는 성분·제품을 묻는 하위 질문에 남아 있어야 합니다(빠지면 화면 기준일로 판정될 수 있습니다).
        # 날짜가 하나뿐이면 모든 하위 질문이 그것을 가져야 합니다(날짜가 둘 이상인 원문은 위에서 이미 나누지 않습니다).
        part_dates = _dates(part)
        kept_dates |= part_dates
        if original_dates and _has_subject(part) and (not part_dates or part_dates != original_dates):
            return False
    if not original_dates <= kept_dates:
        return False
    # 부정어가 줄면 뜻이 반대인 질문에 답하게 됩니다("안 든 제품" → "든 제품").
    return sum(len(_NEGATION.findall(_norm(part))) for part in parts) >= len(_NEGATION.findall(_norm(question)))


def asks_beyond_names(question: str, names: Iterable[str]) -> bool:
    """이름을 대고 그 밖의 것을 묻는 질문("A랑 B 이외의 제품은")인지 봅니다. `names`는 질문 해석이 읽은 이름입니다.

    나누면 "이외"가 빠지거나 다른 이름에 붙어도 코드가 알 수 없고, 묻지 않은 A와 B에 답하게 됩니다. "A 외에 B도"처럼 바로 뒤에 다른 이름이
    오면 더해 묻는 말이라 아닙니다. 읽은 이름이 없으면 무엇을 뺀 것인지 알 수 없어 참입니다.
    """
    text = _norm(question).casefold()
    keys = tuple(key for name in names if (key := _compact(name)))
    for found in _BEYOND.finditer(text):
        before, after = _compact(text[: found.start()]), _compact(text[found.end() :])
        if keys and not any(key in before for key in keys):
            continue
        # "외 제품"·"외엔"은 "미국 외 국가"처럼 다른 말에도 흔히 붙어, 이름 바로 뒤에 올 때만 봅니다.
        if found["near"] and (after.startswith(keys) or not re.sub(r"(?:든|들어간)?(?:제품|성분)$", "", before).endswith(keys)):
            continue
        if not (found["also"] and after.startswith(keys)):
            return True
    return False


def parts_keep_names(question: str, parts: list[str], names: Iterable[str]) -> bool:
    """질문 해석이 읽은 이름이 모두 하위 질문에 남아 있는지 봅니다. 빠진 이름에는 답이 나가지 않아, 차단 성분이 조용히 사라집니다.

    긴 이름부터 지우며 찾아, "라즈베리 케톤" 안의 "라즈베리"를 남아 있는 것으로 세지 않습니다. 질문에도 긴 이름 안에만 있으면 넘어갑니다.
    한 글자 이름은 조사와 구별되지 않아("은") 확인할 수 없으므로 거짓입니다.
    """
    original = left = _compact(question)
    kept = _compact(" ".join(parts))
    for name in sorted({_compact(name) for name in names} - {""}, key=len, reverse=True):
        inside_longer = name in original and name not in left
        if len(name) < MIN_STEM_CHARS or (name not in kept and not inside_longer):
            return False
        left, kept = left.replace(name, "|"), kept.replace(name, "|")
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
