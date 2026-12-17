"""기준일·신구법 판단

기준일은 직접 입력한 날짜 → 질문에 적힌 날짜 → 오늘 순서로 정합니다.
질문이 시점을 말했는데 날짜로 확정할 수 없으면 오늘로 채우지 않고 None을 돌려줍니다.
그 기준일에 어느 지정 이력·조문 버전이 유효한지는 assemble_path와 검증이 판단합니다.
"""

import re
from datetime import date

# 읽는 형식: "2024년 4월 14일", "2024-04-14", "2024.4.14", "2024/04/14", "2026년 1월"(일이 없으면 15일)
_DATE_PATTERN = (
    r"(?<!\d)(?:"
    r"(?P<ky>(?:19|20)\d{2})\s*년\s*(?P<km>\d{1,2})\s*월(?:\s*(?P<kd>\d{1,2})\s*일)?"
    r"|(?P<ny>(?:19|20)\d{2})(?P<sep>[-./])(?P<nm>\d{1,2})(?P=sep)(?P<nd>\d{1,2})"
    r")(?!\d)"
)
_DATE = re.compile(_DATE_PATTERN)
_MONTH_ONLY_DAY = 15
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


def date_in_question(question: str) -> date | None:
    """질문에 적힌 기준일을 돌려줍니다. 없거나 하나로 정할 수 없으면 None입니다.

    날짜가 여러 개면 뒤에 "기준"이 붙은 날짜를 씁니다. 유통기한·제조일자는 읽지 않습니다.
    """
    text = _PRODUCT_DATE.sub(" ", question)
    found: list[tuple[date, bool]] = []
    for match in _DATE.finditer(text):
        year = match["ky"] or match["ny"]
        month = match["km"] or match["nm"]
        day = match["kd"] or match["nd"] or _MONTH_ONLY_DAY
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


def resolve_as_of(question: str, as_of: date | None = None, today: date | None = None) -> date | None:
    """판단에 쓸 기준일을 정합니다. 확정할 수 없으면 None입니다. today는 테스트에서만 넘깁니다."""
    if as_of:
        return as_of
    found = date_in_question(question)
    if found:
        return found
    return None if has_unresolved_date(question) else today or date.today()
