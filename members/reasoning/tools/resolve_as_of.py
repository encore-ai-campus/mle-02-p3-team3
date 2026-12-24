"""기준일·신구법 판단

기준일은 직접 입력한 날짜 → 질문에 적힌 날짜 → 오늘 순서로 정합니다.
질문이 시점을 말했는데 날짜로 확정할 수 없으면 오늘로 채우지 않고 None을 돌려줍니다.
그 기준일에 어느 지정 이력·조문 버전이 유효한지는 assemble_path와 검증이 판단합니다.
"""

import re
from datetime import date, timedelta
from itertools import pairwise

from members.verify.tools.timeline import ingredient_statuses
from shared.answer import STATUS_PHRASES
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
# 날짜가 산 날일 수 있는 말
_PURCHASE = re.compile(r"샀|(?<![가-힣])산(?=\s)|(?:구매|구입|주문|결제)(?:했|한(?!다))|받았|받은|들여(?:왔|온)")
# 지금 해도 되는지를 묻는 말. "지금 확인해 줘, ...차단이었어?"처럼 "지금"만 있는 문장은 해당하지 않습니다.
_ASKS_NOW = re.compile(
    # "다시 사실 확인", "또 사용"은 사겠다는 말이 아니라서 "사" 뒤에 오는 글자를 봅니다.
    r"(?:지금|이제|앞으로|또(?!는)|다시)\s*(?:또\s*|다시\s*)?"
    r"(?:사(?=도|면|려|고|야|는|서|요|게|러|\s|[?.!]|$)|먹|구매|주문|들여|반입)"
    r"|(?:지금|현재|오늘|이제|요즘)(?:은|도|는)?\s*(?:되|돼|될|괜찮|가능)"
    r"|(?:지금|현재|오늘)\s*기준"
)
# "되는 거였나요", "괜찮았나요"처럼 과거를 묻는 말은 뺍니다.
_PERMISSION = re.compile(
    r"(?:사도|먹어도|구매해도|주문해도|들여와도|들어와도|반입해도)\s*(?:되|돼|될|괜찮)"
    r"(?!었|았|던|(?:는)?\s*(?:거|것|건)\s*(?:였|이었))"
)
_BASIS = re.compile(r"(?:[일월년]|\d\.?)\s*기준")
# "2023년 5월 10일 당시"는 그 날을 묻는 말입니다. 뒤에 "해도 되나요"가 와도 오늘로 바꾸지 않습니다.
# "당시 차단됐던 ○○", "당시 차단된 ○○"처럼 뒤의 말이 대상을 꾸미면 그 날을 묻는 말로 보지 않습니다.
# "당시에는 막혔는데 ○○ 사도 되나요"처럼 허용을 묻기 전에 지난 일을 말해도 배경 설명입니다. "…는데 맞나요"는 그 날을 묻습니다.
_ASKS_IF_OK = r"도\s*(?:되|돼|될|괜찮)"
_BACKGROUND = (
    r"(?!\s*기준)(?:(?!" + _ASKS_IF_OK + r").)*?(?:라던데|[었았였했됐혔렸왔]"
    r"(?:는데|지만|고\s|대요|어요|습니다|다(?:고|는|던데|며|면서)|다\.|.*" + _ASKS_IF_OK + r"))"
    r"(?!.*(?:맞(?:나|죠|아)|사실))"
)
_THAT_TIME = re.compile(
    _DATE_PATTERN + r"\s*당시(?![^,.?!]*(?:던|(?:차단|금지|지정|해제)된|대상인)\s)(?!" + _BACKGROUND + r")"
)
# 과거를 묻는 끝말: "됐나요", "차단이었습니까". 앞 문장의 "들었어요"는 배경 설명이라 마지막 문장 끝에서만 봅니다.
_PAST_QUESTION = re.compile(
    r"(?:였|었|았|됐|했|혔)(?:나요|나|어요|어|는지|던가요|죠|습니까|을까요|는데\s*맞(?:나요|죠))[\s?.!]*$"
)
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


def asks_about_today(question: str) -> bool:
    """질문에 지난 날짜가 있어도 지금을 묻는지 봅니다. 날짜에 "기준"이 붙으면 그 날짜를 묻는 것입니다."""
    text = _PRODUCT_DATE.sub(" ", question)
    if _BASIS.search(text):
        return False
    if _ASKS_NOW.search(text):
        return True
    if _THAT_TIME.search(text) and not _PURCHASE.search(text):
        return False
    return bool(_PERMISSION.search(text))


def asks_about_past(question: str) -> bool:
    """지난 일을 묻는 말이 있는지 봅니다. 날짜가 적혀 있다는 것만으로는 과거를 묻는다고 보지 않습니다."""
    if asks_about_today(question):
        return False
    return bool(_PAST_QUESTION.search(question) or _THAT_TIME.search(question))


def _date_may_not_be_basis(text: str) -> bool:
    """날짜가 산 날인지 묻는 시점인지 알 수 없는 문장입니다."""
    return bool(_PURCHASE.search(text)) and not _BASIS.search(text)


def date_in_question(question: str) -> date | None:
    """질문에 적힌 기준일을 돌려줍니다. 없거나 하나로 정할 수 없으면 None입니다.

    날짜가 여러 개면 뒤에 "기준"이 붙은 날짜를 씁니다. 유통기한·제조일자는 읽지 않습니다.
    지금을 묻거나 날짜가 산 날일 수 있으면 "기준"이 붙은 날짜만 씁니다.
    """
    text = _PRODUCT_DATE.sub(" ", question)
    if asks_about_today(question) or _date_may_not_be_basis(text):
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


def days_mentioned(question: str, today: date | None = None) -> list[date]:
    """질문에 적힌 날짜를 역할과 상관없이 모두 돌려줍니다(연·월·일, 그리고 월·연도 기간의 첫날과 마지막 날).

    산 날처럼 묻는 시점이 아닌 날짜도 포함합니다. LLM이 시점을 잘못 읽었을 때 오늘 결과와 비교하는 데 씁니다.
    """
    today = today or date.today()
    text = _PRODUCT_DATE.sub(" ", question)
    days: set[date] = set()
    for match in _DATE.finditer(text):
        try:
            days.add(date(int(match["ky"] or match["ny"]), int(match["km"] or match["nm"]), int(match["kd"] or match["nd"])))
        except ValueError:
            continue
    covered = [m.span() for m in _DATE.finditer(text)]
    for match in _PERIOD.finditer(text):
        if any(start <= match.start() < end for start, end in covered):
            continue  # 연·월·일 안의 연도는 기간이 아닙니다
        try:
            first = date(int(match["year"]), int(match["month"] or 1), 1)
        except ValueError:
            continue
        if match["month"] is None:
            last = date(first.year, 12, 31)
        else:
            last = date(first.year + (first.month == 12), first.month % 12 + 1, 1) - timedelta(days=1)
        days.update({first, min(last, today)} if first <= today else {first, last})
    return sorted(days)


def has_unresolved_date(question: str) -> bool:
    """시점을 말했지만 날짜 하나로 확정할 수 없는 질문인지 봅니다."""
    if asks_about_today(question):
        return False
    return date_in_question(question) is None and bool(_TIME_CUE.search(_PRODUCT_DATE.sub(" ", question)))


def period_in_question(question: str, today: date | None = None) -> tuple[date, date] | None:
    """질문이 말한 기간(한 달 또는 한 해)의 첫날과 마지막 날입니다. 기간 하나로 정할 수 없으면 None입니다.

    아직 지나지 않은 날은 빼서, 진행 중인 달·해는 오늘까지로 봅니다.
    """
    text = _PRODUCT_DATE.sub(" ", question)
    matches = list(_PERIOD.finditer(text))
    if asks_about_today(question) or _date_may_not_be_basis(text) or date_in_question(question) or len(matches) != 1:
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


def describe_changes(retrieval: RetrievalResult, start: date, end: date) -> list[str]:
    """기간 안에서 판정 기준(성분 상태, 시행 중인 조문)이 달라진 날을 문장으로 돌려줍니다. 비어 있으면 내내 같습니다."""

    # 경로가 있으면 경로의 조문 버전에 이어진 청크만 셉니다. 규칙 원문·위임 조문처럼 문맥으로만 더한 청크는 판정 근거가 아니므로,
    # 시행일이 달라도 "적용되는 조문이 다릅니다"를 만들지 않습니다. 경로가 없는 질문(law)은 청크 전체를 그대로 봅니다.
    on_path = {node_id for path in retrieval.paths for node_id in path.node_ids}
    evidence = [
        *retrieval.nodes,
        *(chunk for chunk in retrieval.chunks if not on_path or chunk.node_id in on_path),
    ]

    def basis(day: date):
        laws = frozenset(
            item.evidence_id
            for item in evidence
            if item.source == "law_article"
            and (item.effective_date is None or item.effective_date <= day)
            and (item.effective_to is None or day < item.effective_to)
        )
        return ingredient_statuses(retrieval, day), laws

    sentences: list[str] = []
    days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    for previous, day in pairwise(days):
        (old, old_laws), (new, new_laws) = basis(previous), basis(day)
        sentences += [
            f"{day.isoformat()}부터 성분 {ingredient}은 {STATUS_PHRASES[status]}."
            for ingredient, status in sorted(new.items())
            if old.get(ingredient) != status
        ]
        if old_laws != new_laws:
            sentences.append(f"{day.isoformat()}부터 적용되는 조문이 다릅니다.")
    return sentences


def resolve_as_of(question: str, as_of: date | None = None, today: date | None = None) -> date | None:
    """판단에 쓸 기준일을 정합니다. 확정할 수 없으면 None입니다. today는 테스트에서만 넘깁니다."""
    if as_of:
        return as_of
    if asks_about_today(question):
        return today or date.today()
    found = date_in_question(question)
    if found:
        return found
    return None if has_unresolved_date(question) else today or date.today()
