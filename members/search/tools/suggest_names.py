"""성분명을 확인하지 못해 보류(R1)할 때 보여 줄 비슷한 이름 후보를 고릅니다.

후보는 **안내용**입니다. 판정·근거 경로를 붙이지 않고, 확정하지도 않습니다. 사용자가 이름을 고쳐 다시 질문하면
새 질문으로 처음부터 정확히 맞춥니다(``EntityResolver``). 후보는 승인(APPROVED)된 성분의 대조표 이름에서만 고르며,
대조표에 없는 이름은 만들지 않습니다.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from datetime import date
from typing import Any, NamedTuple

from members.search.tools.resolve_entity import (
    _PARTICLES,
    EntityResolver,
    normalize_name,
)
from shared.contracts.schemas import Interpretation

MAX_SUGGESTIONS = 3
CUTOFF = 0.75  # 확정에 쓰는 값(0.85)보다 낮습니다. 후보는 보여 주기만 하기 때문입니다.
SHORT_CUTOFF = 0.66  # 4글자 이하 한글 이름은 한 글자만 틀려도 점수가 낮아, 첫 글자가 같을 때만 이 값을 씁니다.
SHORT_LENGTH = 4
CLOSE_TO_BEST = 0.1  # 가장 비슷한 후보와 점수 차가 이보다 크면 보여 주지 않습니다.
MIN_TOKEN_CHARS = 3
MIN_FOLLOW_UP_RATIO = 0.5  # 적은 말이 목록 이름의 절반보다 짧으면 되묻지 않습니다(예: 구연산 → 구연산실데나필).
_TOKEN = re.compile(r"[0-9A-Za-z가-힣][0-9A-Za-z가-힣\-]*")
_HANGUL = re.compile(r"[가-힣]+")
_PAREN = re.compile(r"[(（].*$")
_WORD = re.compile(r"[가-힣]+|[^\W_가-힣]+")  # 상품명 비교 단위(악센트 문자·한자·가나 포함). "Gluconite는"은 gluconite와 는으로 나뉩니다.
MIN_PRODUCT_CHARS = 6  # 질문에서 상품명의 일부로 볼 말의 최소 글자 수(띄어쓰기 제외)
MIN_PRODUCT_HANGUL = 4  # 한 단어가 한글이면 네 글자부터 봅니다.
# 상품 종류를 말하는 흔한 단어입니다. 겹친 말이 이것뿐이면 특정 상품을 권하지 않습니다.
_GENERIC_WORDS = frozenset(
    """다이어트 제품 상품 영양제 보조제 건강 식품 건강식품 캡슐 젤리 분말 가루
    protein powder diet health support supplement supplements capsule capsules tablet tablets gummy gummies
    drop drops liquid extract complex formula vitamin plus natural organic weight loss sleep men mens women womens
    daily advanced ultra max strength mg""".split()  # noqa: SIM905
)


def display_name(name: str) -> str:
    """대조표의 긴 이름(법 조항 설명이 붙은 것)에서 사람이 읽는 앞부분만 씁니다."""
    head = _PAREN.sub("", name).strip()
    return head or name.strip()


def _keys(resolver: EntityResolver) -> dict[str, str]:
    """비교할 이름(정규화) -> 승인된 성분 ID."""
    keys: dict[str, str] = {}
    for entity_id, ingredient in resolver.ingredients.items():
        if ingredient.get("review_status") != "APPROVED":
            continue
        for raw in (display_name(ingredient["name"]), ingredient.get("name_en", "")):
            if key := normalize_name(raw):
                keys.setdefault(key, entity_id)
    for table in (resolver.ingredient_names, resolver.ingredient_aliases):
        for key, ids in table.items():
            for entity_id in sorted(ids):
                ingredient = resolver.ingredients.get(entity_id)
                if ingredient and ingredient.get("review_status") == "APPROVED":
                    keys.setdefault(key, entity_id)
    return keys


def _known_names(resolver: EntityResolver) -> set[str]:
    """대조표에 적힌 모든 이름(정규화). 검수 대기 성분의 이름도 포함합니다.

    정확히 적은 이름이 검수 대기 성분이면 오타가 아니므로, 비슷한 승인 성분을 후보로 내지 않기 위해 씁니다.
    """
    names = set(resolver.ingredient_names) | set(resolver.ingredient_aliases)
    for ingredient in resolver.ingredients.values():
        names.add(normalize_name(display_name(ingredient["name"])))
    return names


def _variants(token: str) -> list[str]:
    """조사가 붙은 말(예: 에페드란을)을 위해 끝 한두 글자를 뗀 형태도 비교합니다."""
    text = normalize_name(token)
    if not _HANGUL.fullmatch(text[-1:]):
        return [text] if len(text) >= MIN_TOKEN_CHARS else []
    return [text[: len(text) - cut] for cut in range(3) if len(text) - cut >= MIN_TOKEN_CHARS]


def suggest_ingredient_names(
    question: str, resolver: EntityResolver, limit: int = MAX_SUGGESTIONS
) -> list[str]:
    """질문의 말 중 대조표 이름과 비슷한 것을 찾아 대표 이름(성분당 하나)으로 돌려줍니다."""
    keys = _keys(resolver)
    known = _known_names(resolver)
    scored: dict[str, float] = {}
    tokens = _TOKEN.findall(question)
    # 이름 중간에 띄어 쓴 입력(예: 프로폭시페닐 치오아일데나필)을 위해 이웃한 말 2~3개를 붙인 것도 비교합니다.
    units = [(tokens[i], {i}) for i in range(len(tokens))]
    for span in (2, 3):
        units += [("".join(tokens[i : i + span]), set(range(i, i + span))) for i in range(len(tokens) - span + 1)]
    covered: set[int] = set()  # 정확히 적힌 이름(띄어쓰기 포함)에 쓰인 말
    for text, indices in units:
        if any(variant in known for variant in _variants(text)):
            covered |= indices
    for text, indices in units:
        variants = _variants(text)
        if indices & covered:
            continue  # 정확히 적힌 이름이면(검수 대기 성분 포함) 오타가 아니므로 다른 성분을 후보로 내지 않습니다.
        for variant in variants:
            short = len(variant) <= SHORT_LENGTH and _HANGUL.fullmatch(variant) is not None
            cutoff = SHORT_CUTOFF if short else CUTOFF
            for key in difflib.get_close_matches(variant, keys, n=limit, cutoff=cutoff):
                score = difflib.SequenceMatcher(None, variant, key).ratio()
                if short and key[0] != variant[0] and score < CUTOFF:
                    continue
                entity_id = keys[key]
                scored[entity_id] = max(scored.get(entity_id, 0.0), score)
    best = max(scored.values(), default=0.0)
    ranked = sorted(
        (entity_id for entity_id in scored if scored[entity_id] >= best - CLOSE_TO_BEST),
        key=lambda entity_id: (-scored[entity_id], entity_id),
    )
    names: list[str] = []
    for entity_id in ranked:
        name = display_name(resolver.ingredients[entity_id]["name"])
        if name not in names:
            names.append(name)
        if len(names) == limit:
            break
    return names


def suggest_for_question(question: str) -> list[str]:
    """저장소의 대조표로 후보를 고릅니다. 원천 파일이 없거나 읽지 못하면 후보 없이 돌려줍니다(안내만 빠집니다)."""
    from members.search import agent  # 검색 노드와 같은 대조표를 쓰려고 늦게 불러옵니다

    try:
        return suggest_ingredient_names(question, agent._resolver())
    except (OSError, ValueError):
        return []


def _registered_name(entity_id: str, resolver: EntityResolver) -> str:
    """대조표에 등록된 이름입니다. 법 조항 설명은 떼고 부위 표시는 남깁니다. 짧은 이름이 대조표에 없으면(예: 대마) 그대로 씁니다."""
    name = resolver.ingredients[entity_id]["name"].split("*")[0].strip()
    short = display_name(name)
    known = resolver.ingredient_names.keys() | resolver.ingredient_aliases.keys()
    return short if "「" in name and normalize_name(short) in known else name


def named_ingredient(question: str, resolver: EntityResolver) -> str | None:
    """질문에 정확히 적힌 승인 성분이 하나뿐이면 대조표에 등록된 이름을 돌려줍니다. 둘 이상이거나 없으면 None입니다.

    "우슬(꽃)"처럼 부위가 붙은 이름은 떼지 않습니다. "우슬"이라고 적었어도 사용자가 "우슬(꽃)"이 맞는지 보고 확인합니다.

    화면의 "이 성분을 물으신 건가요?" 확인에만 씁니다. 여기서 확정하지 않고, 사용자가 확인하면 새 질문으로 처음부터 검사합니다.
    """
    text = normalize_name(question)
    found = {
        key: entity_id
        for key, entity_id in _keys(resolver).items()
        if len(key) >= (4 if key.isascii() else 2) and key in text
    }
    # "요힘빈"처럼 더 긴 이름 안에 든 짧은 이름은 빼고 셉니다.
    ids = {entity_id for key, entity_id in found.items() if not any(key != other and key in other for other in found)}
    if len(ids) != 1:
        return None
    return _registered_name(ids.pop(), resolver)


class FollowUp(NamedTuple):
    """되물을 이름과, "예"라고 답했을 때 처음부터 다시 검사할 질문·해석입니다."""

    written: str
    name: str
    name_en: str
    question: str
    interpretation: Interpretation


def follow_up(question: str, read: Any, since: str, resolver: EntityResolver) -> FollowUp | None:
    """질문에 목록 이름의 앞부분만 적혀 있으면 되물을 성분 하나를 고릅니다. 확정하지 않습니다.

    `since`(묻는 날짜나 기간의 시작일)에 지정 중인 성분만 묻습니다. 해제 성분이나 지정 전 날짜는 "차단 대상 아님"으로 이어질 수 있습니다.
    """
    if named_ingredient(question, resolver):
        return None
    keys = _keys(resolver)
    found: dict[str, str] = {}  # 성분 ID -> 이름의 앞부분으로 적은 말
    for token in _TOKEN.findall(question):
        particle = next((item for item in _PARTICLES if token.endswith(item)), "")
        for written in {token, token.removesuffix(particle)}:
            start = normalize_name(written)
            if len(start) < (4 if start.isascii() else MIN_TOKEN_CHARS):
                continue
            for key, entity_id in keys.items():
                if key.startswith(start):
                    found[entity_id] = max(found.get(entity_id, ""), written, key=len)
    if len(found) != 1:
        return None
    entity_id, written = found.popitem()
    row = resolver.ingredients[entity_id]
    if row["source_listing_status"] != "Y" or (row.get("designated_at") or "9999") > since:
        return None
    name, name_en = _registered_name(entity_id, resolver), (row.get("name_en") or "").strip()
    # 화면에 보이는 이름으로만 묻습니다. 별칭("꼭두서니과")의 앞부분이면 다른 원료를 물은 것일 수 있습니다.
    start = normalize_name(written)
    shown = [key for text in (display_name(name), name_en) if (key := normalize_name(text)).startswith(start)]
    if not shown or len(start) < MIN_FOLLOW_UP_RATIO * min(map(len, shown)):
        return None
    before = Interpretation.model_validate(read or {})
    names = {
        field: [text.replace(written, name) for text in getattr(before, field)]
        for field in ("included", "unclear", "excluded", "products")
    }
    names["included"] = list(dict.fromkeys([name, *names["included"]]))
    # 차단 이유를 물었으면(basis) 그대로 답합니다. 성분이 확인되므로 law·unclear는 더 이상 맞지 않습니다.
    question_type = "basis" if before.question_type == "basis" else "status"
    asked = FollowUp(
        written, name, name_en, question.replace(written, name),
        before.model_copy(update={**names, "question_type": question_type}),
    )
    return asked if _settles(asked, entity_id, resolver) else None


def _settles(asked: FollowUp, entity_id: str, resolver: EntityResolver) -> bool:
    """검색이 "예" 뒤의 질문을 그 성분 하나로 확정하는지 봅니다. "말고"·"없는"이나 확인 못 한 다른 이름이 있으면 아닙니다."""
    from members.search import agent

    identified = agent._identify(asked.question, {"interpretation": asked.interpretation}, resolver)
    products, candidates = agent._split_linked(identified.candidates)
    entities, unmatched, _ = agent._confirm(asked.question, identified, candidates, products, resolver)
    return entities == [entity_id] and not unmatched


def follow_up_for_question(question: str, read: Any, since: Any) -> FollowUp | None:
    """저장소의 대조표로 되물을 성분을 고릅니다. 날짜를 정하지 못했거나 원천 파일을 읽지 못하면 묻지 않습니다."""
    from members.search import agent

    try:
        return follow_up(question, read, str(since), agent._resolver()) if since else None
    except (OSError, ValueError):
        return None


def names_listed_ingredient(question: str, resolver: EntityResolver) -> bool:
    """질문에 대조표의 이름(검수 대기 포함)이 하나라도 적혀 있는지 봅니다."""
    text = normalize_name(question)
    return any(len(key) >= (4 if key.isascii() else 2) and key in text for key in _known_names(resolver))


def writes_a_listed_name(question: str) -> bool:
    """질문에 목록의 성분 이름이 적혀 있는지 봅니다. 원천 파일을 읽지 못하면 알 수 없으므로 False입니다."""
    from members.search import agent

    try:
        return names_listed_ingredient(question, agent._resolver())
    except (OSError, ValueError):
        return False


# 성분 하나의 이름이 아니라 묶음을 가리키는 말입니다. "목록에 없다"고 하면 틀린 안내가 됩니다.
_CLASS_WORD = re.compile(r"성분|원료|첨가물|의약품|마약|제품|식품")
_READABLE = re.compile(r"[가-힣A-Za-z]")  # 초성만 적은 이름("ㅁㄹㅌㄴ")은 무엇인지 모릅니다


def unlisted_names(question: str, interpretation: Interpretation | None) -> list[str]:
    """해석이 뽑은 성분 이름 중 목록에서 찾지 못했다고 알려도 되는 이름입니다. 안내에만 쓰고 판정에는 쓰지 않습니다.

    질문에 목록의 이름이 하나라도 적혀 있거나("에보디아민산") 원천 파일을 읽지 못하면 비웁니다.
    """
    from members.search import agent

    if interpretation is None or interpretation.failed:
        return []
    try:
        resolver = agent._resolver()
    except (OSError, ValueError):
        return []
    if names_listed_ingredient(question, resolver):
        return []
    products = {normalize_name(name) for name in interpretation.products}
    return [
        name for name in dict.fromkeys(interpretation.included)
        if _READABLE.search(name) and not _CLASS_WORD.search(name)
        and (key := normalize_name(name)) not in products and key not in resolver.product_names
    ]


def list_date() -> date:
    """성분 목록 원천을 받은 날입니다."""
    from members.search import agent

    return agent._SNAPSHOT_DATE


def is_released(name: str, resolver: EntityResolver) -> bool:
    """지정이 해제된 성분의 이름인지 봅니다(원천의 목록 상태 N).

    해제 성분은 잘못 확정하면 "반입차단 목록에 해당 없음"이 나가므로, 화면이 해제 이력과 안내의 범위를 함께 적습니다.
    """
    key = normalize_name(name)
    return any(
        ingredient.get("source_listing_status") == "N"
        for entity_id, ingredient in resolver.ingredients.items()
        if _keys(resolver).get(key) == entity_id
    )


def released_dates(name: str) -> tuple[str, str] | None:
    """해제된 성분의 (지정일, 해제일)입니다. 해제 성분이 아니거나 날짜나 원천 파일이 없으면 None입니다."""
    from members.search import agent

    try:
        resolver = agent._resolver()
    except (OSError, ValueError):
        return None
    if not is_released(name, resolver):
        return None
    row = resolver.ingredients[_keys(resolver)[normalize_name(name)]]
    dates = row.get("designated_at"), row.get("released_at")
    return dates if all(dates) else None


def name_in_question(question: str) -> tuple[str | None, bool, bool]:
    """(적혀 있는 성분 이름, 목록의 이름이 적혀 있는지, 그 성분이 해제 성분인지)입니다.

    원천 파일을 읽지 못하면 안내를 빼도록 (None, True, False)입니다.
    """
    from members.search import agent

    try:
        resolver = agent._resolver()
        name = named_ingredient(question, resolver)
        released = name is not None and is_released(name, resolver)
        return name, names_listed_ingredient(question, resolver), released
    except (OSError, ValueError):
        return None, True, False


def names_beside_released(question: str) -> tuple[str | None, list[tuple[str, str]]]:
    """(물은 해제 성분, 함께 적힌 다른 목록 성분의 (보여 줄 이름, 등록 이름) 목록)입니다.

    보류할 때 "이 성분도 들어 있나요?"라고 되묻는 데만 씁니다. 검색이 보류한 이유와 어긋나지 않게 같은 함수로 찾습니다.
    해제 성분이 둘이면 어느 쪽을 물었는지 몰라 None입니다. 해제 성분이 없거나 원천 파일을 읽지 못하면 목록도 비웁니다.
    """
    from members.search import agent

    try:
        resolver = agent._resolver()
    except (OSError, ValueError):
        return None, []
    found = set().union(*agent._unconfirmed_listed_names(question, set(), resolver).values())
    released = {entity_id for entity_id in found if agent._any_released({entity_id}, resolver)}
    if not released:
        return None, []
    asked = _registered_name(min(released), resolver) if len(released) == 1 else None
    names = [
        _registered_name(entity_id, resolver)
        for entity_id in sorted(found - released)
        if resolver.ingredients[entity_id].get("review_status") == "APPROVED"
    ]
    # 법 조항이 붙은 긴 이름("대마(「마약류…」)")은 앞부분만 보여 줍니다. 부위("우슬(꽃)")는 사용자가 보고 고르도록 남깁니다.
    return asked, [(display_name(name) if "「" in name else name, name) for name in names]


def _words(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFKC", text).lower())


def suggest_product_names(question: str, resolver: EntityResolver) -> list[str]:
    """질문에 상품명의 일부(이어진 단어)가 적혀 있으면 그 말이 든 상품명을 모두 돌려줍니다. 판정에는 쓰지 않습니다.

    가장 길게 겹친 말을 기준으로 합니다. 전체 상품명이 이미 적혀 있으면 되물을 것이 없어 빈 목록입니다.
    해제 성분이 연결된 상품은 빼서, 확인 버튼이 "해당 없음"으로 이어지지 않게 합니다.
    """
    words = _words(question)
    # 세 글자 영문 성분 이름(예: DMT)은 화면의 성분 확인(4글자 이상)에 걸리지 않아 여기서 거릅니다. 성분을 물은 질문입니다.
    short = {word for word in words if len(word) == 3 and word.isascii()}
    if short & _known_names(resolver):
        return []
    spans = []
    for start in range(len(words)):
        for end in range(start + 1, len(words) + 1):
            span = words[start:end]
            if all(word in _GENERIC_WORDS or word.isdigit() for word in span):
                continue
            length = sum(map(len, span))
            hangul = len(span) == 1 and _HANGUL.fullmatch(span[0]) is not None
            if length >= (MIN_PRODUCT_HANGUL if hangul else MIN_PRODUCT_CHARS):
                spans.append((length, f" {' '.join(span)} "))
    if not spans:
        return []
    released = {
        entity_id
        for entity_id, ingredient in resolver.ingredients.items()
        if ingredient.get("source_listing_status") == "N"
    }
    asked = f" {' '.join(words)} "
    best, found = 0, {}
    for product_id, product in resolver.products.items():
        name = f" {' '.join(_words(product['name']))} "
        if name.strip() and name in asked:
            return []
        score = max((length for length, span in spans if length >= best and span in name), default=0)
        if score > best:
            best, found = score, {}
        if score:
            found.setdefault(product["name"], []).append(product_id)
    return sorted(
        name
        for name, ids in found.items()
        # 표기만 다른 상품이 여럿이면(Ginger-Co / Ginger Co) 버튼을 눌러도 확정되지 않아 뺍니다.
        if len(resolver.product_names.get(normalize_name(name), ())) == 1
        and not any(released & (set(resolver.links(i)[0]) | set(resolver.approved(i)[0])) for i in ids)
    )


def products_for_question(question: str) -> list[str]:
    """저장소의 대조표로 상품명 후보를 고릅니다. 원천 파일을 읽지 못하면 후보 없이 돌려줍니다."""
    from members.search import agent

    try:
        return suggest_product_names(question, agent._resolver())
    except (OSError, ValueError):
        return []
