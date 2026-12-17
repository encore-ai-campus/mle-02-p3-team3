"""기준일·신구법 판단

기준일은 직접 입력한 날짜 → 질문에 적힌 날짜 → 오늘 순서로 정합니다.
질문이 시점을 말했는데 날짜로 확정할 수 없으면 오늘로 채우지 않고 None을 돌려줍니다.
그 기준일에 어느 지정 이력·조문 버전이 유효한지는 assemble_path와 검증이 판단합니다.
"""

import re
from datetime import date, timedelta
from itertools import pairwise

from members.verify.tools.timeline import ingredient_statuses
from shared.contracts.schemas import RetrievalResult

# 읽는 형식: "2024년 4월 14일", "2024-04-14", "2024.4.14", "2024/04/14". 연·월·일이 모두 있어야 합니다.
# "2026년 1월", "2024년"처럼 기간으로 말하면 그 기간 안에 기준이 바뀌었을 때만 되묻습니다.
_DATE_PATTERN = (
    r"(?<!\d)(?:"
    r"(?P<ky>(?:19|20)\d{2})\s*년\s*(?P<km>\d{1,2})\s*월\s*(?P<kd>\d{1,2})\s*일"
    r"|(?P<ny>(?:19|20)\d{2})(?P<sep>[-./])(?P<nm>\d{1,2})(?P=sep)(?P<nd>\d{1,2})"
    r")(?!\d)"
)
_DATE = re.compile(_DATE_PATTERN)
# 연도 또는 연·월만 말한 기간. "부터·이후"처럼 범위가 열린 말과 "2024년산"은 기간 하나로 보지 않습니다.
_PERIOD = re.compile(
    r"(?<!\d)(?P<year>(?:19|20)\d{2})\s*년(?:\s*(?P<month>\d{1,2})\s*월)?"
    r"(?!\s*(?:\d|산|형|전|부터|까지|이후|이전))"
)
# 질문의 날짜가 산 날일 수 있거나 지금을 함께 묻는 말. "기준"이 붙지 않았으면 그 날짜로 판정하지 않고 되묻습니다.
_OTHER_TIME = re.compile(
    r"지금|현재|오늘|이제|요즘|앞으로|다시|또(?!는)"
    r"|샀|(?<![가-힣])산(?=\s)|(?:구매|구입|주문|결제)(?:했|한(?!다))|받았|받은|들여(?:왔|온)"
)
_BASIS = re.compile(r"(?:[일월년]|\d\.?)\s*기준")
# 제품에 적힌 날짜는 질문의 기준일이 아닙니다.
_PRODUCT_DATE = re.compile(r"(?:유통\s*기한|소비\s*기한|제조\s*일자?)\s*(?:은|는|이|가|:)?\s*" + _DATE_PATTERN)
# 시점을 말하는 표현. 위 형식으로 날짜를 확정하지 못했는데 이것이 있으면 기준일을 모르는 것입니다.
_TIME_CUE = re.compile(
    r"(?<!\d)(?:19|20)\d{2}\s*(?:년|[-./]\s*\d)"  # 2024년, 2024-04
    r"|(?<!\d)\d{1,2}\s*월"  # 연도 없는 4월
    r"|작년|지난\s*(?:해|달|주)|저번\s*(?:달|주)|어제|그저께|내년|내일|다음\s*(?:해|달|주)"
    r"|올해\s*초|연초|당시|그때|예전|과거"
    r"|\d+\s*(?:년|개월|달|주|일)\s*전"
)


def _date_may_not_be_basis(text: str) -> bool:
    return bool(_OTHER_TIME.search(text)) and not _BASIS.search(text)


def date_in_question(question: str) -> date | None:
    """질문에 적힌 기준일을 돌려줍니다. 없거나 하나로 정할 수 없으면 None입니다.

    날짜가 여러 개면 뒤에 "기준"이 붙은 날짜를 씁니다. 유통기한·제조일자는 읽지 않습니다.
    산 날일 수 있거나 "지금"을 함께 물으면 "기준"이 붙은 날짜만 씁니다.
    """
    text = _PRODUCT_DATE.sub(" ", question)
    if _date_may_not_be_basis(text):
        return None
    found: list[tuple[date, bool]] = []
    for match in _DATE.finditer(text):
        year = match["ky"] or match["ny"]
        month = match["km"] or match["nm"]
        day = match["kd"] or match["nd"]
        try:
            value = date(int(year), int(month), int(day))
        except ValueError:  # 2월 30일처럼 없는 날짜
            continue
        found.append((value, text[match.end() :].lstrip().startswith("기준")))

    marked = {value for value, is_basis in found if is_basis}
    candidates = marked or {value for value, _ in found}
    return candidates.pop() if len(candidates) == 1 else None


def has_unresolved_date(question: str) -> bool:
    """시점을 말했지만 날짜 하나로 확정할 수 없는 질문인지 봅니다."""
    return date_in_question(question) is None and bool(_TIME_CUE.search(_PRODUCT_DATE.sub(" ", question)))


def period_in_question(question: str, today: date | None = None) -> tuple[date, date] | None:
    """질문이 말한 기간(한 달 또는 한 해)의 첫날과 마지막 날입니다. 기간 하나로 정할 수 없으면 None입니다.

    아직 지나지 않은 날은 빼서, 진행 중인 달·해는 오늘까지로 봅니다.
    """
    text = _PRODUCT_DATE.sub(" ", question)
    matches = list(_PERIOD.finditer(text))
    if _date_may_not_be_basis(text) or date_in_question(question) or len(matches) != 1:
        return None
    match = matches[0]
    if _TIME_CUE.search(text[: match.start()] + " " + text[match.end() :]):
        return None
    year, month = int(match["year"]), match["month"]
    try:
        start = date(year, int(month or 1), 1)
    except ValueError:  # 13월처럼 없는 달
        return None
    if month is None:
        end = date(year, 12, 31)
    else:
        end = date(year + (start.month == 12), start.month % 12 + 1, 1) - timedelta(days=1)
    today = today or date.today()
    return start, min(end, today) if start <= today else end


def change_days(retrieval: RetrievalResult, start: date, end: date) -> list[date]:
    """기간 안에서 판정 기준(성분 상태, 시행 중인 조문)이 달라진 날을 돌려줍니다. 비어 있으면 내내 같습니다."""

    def basis(day: date):
        laws = frozenset(
            item.evidence_id
            for item in [*retrieval.nodes, *retrieval.chunks]
            if item.source == "law_article"
            and (item.effective_date is None or item.effective_date <= day)
            and (item.effective_to is None or day < item.effective_to)
        )
        return ingredient_statuses(retrieval, day), laws

    days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    return [day for previous, day in pairwise(days) if basis(day) != basis(previous)]


def resolve_as_of(question: str, as_of: date | None = None, today: date | None = None) -> date | None:
    """판단에 쓸 기준일을 정합니다. 확정할 수 없으면 None입니다. today는 테스트에서만 넘깁니다."""
    if as_of:
        return as_of
    found = date_in_question(question)
    if found:
        return found
    return None if has_unresolved_date(question) else today or date.today()
