"""질문 해석: LLM은 성분명·제품명·묻는 시점만 옮기고, 날짜 계산은 코드가 합니다.

LLM 호출은 밖에서 넘겨받습니다(parse). 성분 ID 확정은 검색이, 판정은 검증이 합니다.
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from members.reasoning.tools.resolve_as_of import (
    asks_about_past,
    date_in_question,
    period_in_question,
)
from shared.contracts.schemas import QuestionType

# 2026-12-17에 gpt-6-luna(추론 none)로 시험한 V1 지시문에 question_type(12/19)과 전해 들은 날짜 규칙 두 줄(12/24)을 더한 V3입니다. 그 밖의 문구는 V1 그대로이며,
# 문구를 바꾸면 다시 시험해야 합니다(eval/check_question_type.py).
SYSTEM_PROMPT = """너는 해외직구 반입차단 조회 서비스의 질문 해석기다. 판정하지 말고 질문에서 정보만 뽑는다.

ingredients: 질문에 나온 성분 이름. 질문에 적힌 글자 그대로, 조사만 뗀다. 비슷한 다른 이름으로 바꾸지 말고, 앞뒤에 붙은 말까지 포함한 전체 이름을 적는다.
  use: "포함" = 그 성분 자체를 묻거나 제품에 들어 있다고 함. "제외" = 없다·안 들었다·뺐다고 함. "불분명" = 그 성분과 관련은 있지만 그 성분 자체인지 알 수 없음(유도체, 유사 물질 등).
products: 고유한 제품명만. "제품", "젤리", "캡슐" 같은 일반 명사는 넣지 않는다.
time: 질문이 어느 시점의 반입 가능 여부를 묻는가.
  "none" = 시점 표현이 없음.
  "now" = 지금 해도 되는지, 지금 어떤지를 묻는다. 산 날·본 날처럼 다른 일의 날짜가 있어도 묻는 것이 지금이면 now.
  "date" = 특정한 하루의 상태를 묻는다.
  "period" = 어느 달·어느 해 같은 기간의 상태를 묻는다.
  "unclear" = 날짜가 있지만 그때를 묻는지 지금을 묻는지 알 수 없다.
  text: 그 시점을 나타내는 말을 질문에 적힌 그대로. none이면 빈 문자열.
question_type: 질문이 무엇을 묻는가. 특정 성분·제품에는 "이 제품"처럼 가리키는 말도 포함한다.
  "status" = 특정 성분·제품을 들여와도 되는지, 차단 대상인지, 어느 시점에 차단이었는지를 묻는다.
  "basis" = 특정 성분·제품이 왜, 어느 법·조문·호 때문에 차단됐는지 이유와 근거를 묻는다.
  "law" = 특정 성분·제품이 아니라 법·제도·절차·기준 자체를 묻는다(해제 기준, 처분 기준, 조문이 가리키는 내용, 지정 절차 등).
  "unclear" = 위 셋에 해당하지 않거나 알 수 없다(인사, 이 서비스와 무관한 말 등).

반드시 지킨다.
- 날짜가 반입 상태가 아니라 다른 일(보기, 사기, 받기, 담아 두기, 듣기, 누가 쓰기, 출시 등)을 꾸미고, 질문이 지금 해도 되는지를 물으면 type은 "now"다.
- 어느 때에 지정됐다·막혔다·해제됐다·풀렸다·바뀌었다고 듣거나 읽었다는 말은 사용자가 꺼낸 이야기일 뿐 묻는 시점이 아니다. 그 말이 맞는지, 지금 되는지, 이유나 몇 호인지를 물으면 type은 "now"다.
- 예전에 사거나 받았던 때를 배경으로 말하면서 지금 막혔는지, 언제부터 막혔는지를 물어도 type은 "now"다.
- "date"와 "period"는 그 날짜·기간에 반입이 됐는지, 차단이었는지를 물을 때만 쓴다.
- 성분 이름을 그대로 적어 물으면 use는 "포함"이다. "불분명"은 질문에 유도체·비슷한·계열처럼 적힌 경우에만 쓴다.
- 특정 성분·제품의 반입 가능 여부나 차단 이유가 질문에 하나라도 섞여 있으면 question_type은 "law"가 아니라 "status"나 "basis"다. "law"는 법·제도만 물을 때만 쓴다."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IngredientMention(_Strict):
    text: str
    use: Literal["포함", "제외", "불분명"]


class TimeMention(_Strict):
    type: Literal["none", "now", "date", "period", "unclear"]
    text: str


class ParsedQuestion(_Strict):
    """LLM 응답 형식입니다(structured output). 설명은 지시문에 둡니다."""

    ingredients: list[IngredientMention]
    products: list[str]
    time: TimeMention
    question_type: QuestionType


# (지시문, 질문) → ParsedQuestion 또는 같은 모양의 dict
Parse = Callable[[str, str], ParsedQuestion | dict]


def llm_parse(system: str, question: str) -> dict:
    """실제 LLM 호출(shared/llm.py). 키가 없거나 호출이 실패하면 LLMUnavailable이 나며, interpret_question이 '실패'로 다룹니다."""
    from shared.llm import complete_json

    return complete_json(system, question, ParsedQuestion.model_json_schema(), name="question")


@dataclass(frozen=True)
class InterpretedQuestion:
    """질문 해석 결과입니다. as_of가 None이면 날짜를 되물어야 합니다."""

    included: tuple[str, ...] = ()  # 확정을 시도할 성분명
    unclear: tuple[str, ...] = ()  # 확정하면 안 되는 언급(미확인 처리)
    excluded: tuple[str, ...] = ()  # 없다·뺐다고 한 성분
    products: tuple[str, ...] = ()
    as_of: date | None = None
    as_of_start: date | None = None  # 월·연도로 물었을 때의 첫날
    failed: bool = False  # LLM 호출·형식 실패. 확정 답변을 내면 안 됩니다.
    question_type: QuestionType = "unclear"  # 호출이 실패했거나 분류하지 못하면 unclear

    @property
    def unmatched_mentions(self) -> tuple[str, ...]:
        """버리지 않고 검색에 넘길 이름입니다. 대조표에 없으면 R1로 보류합니다(제외·불분명으로 뽑힌 이름 포함)."""
        return self.unclear + self.excluded


_PARTICLES = re.compile(r"(만으로도|이란|인|은|는|이|가|을|를|만|도)$")
# 전해 들은 날짜는 묻는 시점이 아닙니다(지시문의 "now" 규칙과 같습니다).
_HEARSAY = re.compile(r"들었|읽었|봤")
_GENERIC_NOUNS = re.compile(r"\s*(제품|캡슐|젤리|식품)$")


def name_candidates(name: str) -> tuple[str, ...]:
    """성분 대조표에서 차례로 찾아볼 표기입니다. 조사를 떼지 못하고 온 이름을 위한 것입니다."""
    stripped = _PARTICLES.sub("", name)
    return (name, stripped) if stripped and stripped != name else (name,)


# 이름 뒤에 적힌 함량은 이름이 아닙니다. "0mg"은 들어 있지 않다는 말일 수 있어 떼지 않습니다.
_DOSE_TAIL = re.compile(
    r"\s*(?=[\d.,]*[1-9])\d[\d,]*(?:\.\d+)?\s*(?:mg|mcg|[μµu]g|㎎|㎍|g|iu|밀리그램|그램)$", re.IGNORECASE
)


def _without_dose(name: str) -> str:
    """"Evodiamine 50mg" → "Evodiamine". 함량만 적혀 있으면 그대로 둡니다."""
    return _DOSE_TAIL.sub("", name.strip()) or name


def _norm(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _resolve_time(time: TimeMention, question: str, today: date) -> tuple[date | None, date | None]:
    """(as_of_start, as_of)를 돌려줍니다. 날짜는 질문에 실제로 있는 글자에서만 계산합니다."""
    if time.type == "now":
        return None, today
    if time.type == "none":
        # 모델이 시점을 놓쳐도, 과거를 묻는 말과 지난 날짜가 함께 있으면 오늘로 판정하지 않습니다.
        asked = asks_about_past(question) and not _HEARSAY.search(question)
        written = date_in_question(question) if asked else None
        return None, written if written and written <= today else today
    if time.type == "unclear" or not time.text or _norm(time.text) not in _norm(question):
        return None, None
    if exact := date_in_question(time.text):
        return None, exact
    if period := period_in_question(time.text, today):
        return period
    return None, None


def interpret_question(question: str, parse: Parse, as_of: date | None = None, today: date | None = None) -> InterpretedQuestion:
    """질문을 해석합니다. as_of는 화면에서 직접 입력한 날짜이고, 있으면 항상 우선합니다."""
    try:
        parsed = ParsedQuestion.model_validate(parse(SYSTEM_PROMPT, question))
    except Exception:  # noqa: BLE001 — 호출 실패, 키 없음, 형식 오류를 모두 같은 '실패'로 다룹니다.
        return InterpretedQuestion(as_of=as_of, failed=True)

    included, unclear, excluded = [], [], []
    for mention in parsed.ingredients:
        in_question = bool(mention.text.strip()) and _norm(mention.text) in _norm(question)
        name = _without_dose(mention.text)
        if mention.use == "제외":
            excluded.append(name)
        elif mention.use == "포함" and in_question:
            included.append(name)
        else:  # 불분명이거나 질문에 없는 글자를 만들어 낸 경우
            unclear.append(name)

    products = tuple(name for p in parsed.products if (name := _GENERIC_NOUNS.sub("", p.strip()).strip())
                     and name not in ("제품", "캡슐", "젤리", "식품"))
    since, until = (None, as_of) if as_of else _resolve_time(parsed.time, question, today or date.today())
    return InterpretedQuestion(
        tuple(included), tuple(unclear), tuple(excluded), products, until, since, question_type=parsed.question_type
    )
