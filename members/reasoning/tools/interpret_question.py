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

from members.reasoning.tools.resolve_as_of import date_in_question, period_in_question

# 2026-12-17에 gpt-6-luna(추론 none)로 시험한 V1 지시문입니다. 문구를 바꾸면 다시 시험해야 합니다.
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

반드시 지킨다.
- 날짜가 반입 상태가 아니라 다른 일(보기, 사기, 받기, 담아 두기, 듣기, 누가 쓰기, 출시 등)을 꾸미고, 질문이 지금 해도 되는지를 물으면 type은 "now"다.
- "date"와 "period"는 그 날짜·기간에 반입이 됐는지, 차단이었는지를 물을 때만 쓴다.
- 성분 이름을 그대로 적어 물으면 use는 "포함"이다. "불분명"은 질문에 유도체·비슷한·계열처럼 적힌 경우에만 쓴다."""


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


# (지시문, 질문) → ParsedQuestion 또는 같은 모양의 dict
Parse = Callable[[str, str], ParsedQuestion | dict]


@dataclass(frozen=True)
class Interpretation:
    """해석 결과입니다. as_of가 None이면 날짜를 되물어야 합니다."""

    included: tuple[str, ...] = ()  # 확정을 시도할 성분명
    unclear: tuple[str, ...] = ()  # 확정하면 안 되는 언급(미확인 처리)
    excluded: tuple[str, ...] = ()  # 없다·뺐다고 한 성분
    products: tuple[str, ...] = ()
    as_of: date | None = None
    as_of_start: date | None = None  # 월·연도로 물었을 때의 첫날
    failed: bool = False  # LLM 호출·형식 실패. 확정 답변을 내면 안 됩니다.
    # 기준일이 오늘이 아니거나 질문에 날짜가 있으면 True. 그 날짜(기간)의 결과가 오늘과 다를 때 오늘 결과를 함께 알립니다.
    compare_today: bool = False

    @property
    def unmatched_mentions(self) -> tuple[str, ...]:
        """버리지 않고 검색에 넘길 이름입니다. 대조표에 없으면 R1로 보류합니다(제외·불분명으로 뽑힌 이름 포함)."""
        return self.unclear + self.excluded


_PARTICLES = re.compile(r"(만으로도|이란|인|은|는|이|가|을|를|만|도)$")
_GENERIC_NOUNS = re.compile(r"\s*(제품|캡슐|젤리|식품)$")


def name_candidates(name: str) -> tuple[str, ...]:
    """성분 대조표에서 차례로 찾아볼 표기입니다. 조사를 떼지 못하고 온 이름을 위한 것입니다."""
    stripped = _PARTICLES.sub("", name)
    return (name, stripped) if stripped and stripped != name else (name,)


def _norm(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _resolve_time(time: TimeMention, question: str, today: date) -> tuple[date | None, date | None]:
    """(as_of_start, as_of)를 돌려줍니다. 날짜는 질문에 실제로 있는 글자에서만 계산합니다."""
    if time.type in ("none", "now"):
        return None, today
    if time.type == "unclear" or not time.text or _norm(time.text) not in _norm(question):
        return None, None
    if exact := date_in_question(time.text):
        return None, exact
    if period := period_in_question(time.text, today):
        return period
    return None, None


def interpret_question(question: str, parse: Parse, as_of: date | None = None, today: date | None = None) -> Interpretation:
    """질문을 해석합니다. as_of는 화면에서 직접 입력한 날짜이고, 있으면 항상 우선합니다."""
    try:
        parsed = ParsedQuestion.model_validate(parse(SYSTEM_PROMPT, question))
    except Exception:  # noqa: BLE001 — 호출 실패, 키 없음, 형식 오류를 모두 같은 '실패'로 다룹니다.
        return Interpretation(as_of=as_of, failed=True, compare_today=as_of is not None and as_of != (today or date.today()))

    included, unclear, excluded = [], [], []
    for mention in parsed.ingredients:
        in_question = bool(mention.text.strip()) and _norm(mention.text) in _norm(question)
        if mention.use == "제외":
            excluded.append(mention.text)
        elif mention.use == "포함" and in_question:
            included.append(mention.text)
        else:  # 불분명이거나 질문에 없는 글자를 만들어 낸 경우
            unclear.append(mention.text)

    products = tuple(name for p in parsed.products if (name := _GENERIC_NOUNS.sub("", p.strip()).strip())
                     and name not in ("제품", "캡슐", "젤리", "식품"))
    now = today or date.today()
    since, until = (None, as_of) if as_of else _resolve_time(parsed.time, question, now)
    compare = (until is not None and until != now) or parsed.time.type in ("date", "period", "unclear")
    return Interpretation(tuple(included), tuple(unclear), tuple(excluded), products, until, since, compare_today=compare)
