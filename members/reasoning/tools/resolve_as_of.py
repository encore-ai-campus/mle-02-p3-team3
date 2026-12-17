"""기준일·신구법 판단

기준일은 직접 입력한 날짜 → 질문에 적힌 날짜 → 오늘 순서로 정합니다.
그 기준일에 어느 지정 이력·조문 버전이 유효한지는 assemble_path와 검증이 판단합니다.
"""

import re
from datetime import date

# 읽는 형식: "2024년 4월 14일", "2024-04-14", "2024.4.14", "2024/04/14", "2026년 1월"(일이 없으면 15일)
_DATE = re.compile(
    r"(?<!\d)(?:"
    r"(?P<ky>(?:19|20)\d{2})\s*년\s*(?P<km>\d{1,2})\s*월(?:\s*(?P<kd>\d{1,2})\s*일)?"
    r"|(?P<ny>(?:19|20)\d{2})(?P<sep>[-./])(?P<nm>\d{1,2})(?P=sep)(?P<nd>\d{1,2})"
    r")(?!\d)"
)
_MONTH_ONLY_DAY = 15


def date_in_question(question: str) -> date | None:
    """질문에 적힌 기준일을 돌려줍니다. 없거나 하나로 정할 수 없으면 None입니다.

    날짜가 여러 개면 뒤에 "기준"이 붙은 날짜를 씁니다. 연도 없는 날짜와 "작년" 같은 상대 표현은 읽지 않습니다.
    """
    found: list[tuple[date, bool]] = []
    for match in _DATE.finditer(question):
        year = match["ky"] or match["ny"]
        month = match["km"] or match["nm"]
        day = match["kd"] or match["nd"] or _MONTH_ONLY_DAY
        try:
            value = date(int(year), int(month), int(day))
        except ValueError:  # 2월 30일처럼 없는 날짜
            continue
        found.append((value, question[match.end() :].lstrip().startswith("기준")))

    marked = {value for value, is_basis in found if is_basis}
    candidates = marked or {value for value, _ in found}
    return candidates.pop() if len(candidates) == 1 else None


def resolve_as_of(question: str, as_of: date | None = None, today: date | None = None) -> date:
    """판단에 쓸 기준일을 정합니다. today는 테스트에서 오늘 날짜를 고정할 때만 넘깁니다."""
    return as_of or date_in_question(question) or today or date.today()
