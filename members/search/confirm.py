"""이름을 확정하지 못한 질문(R1)에서 Supervisor가 고를 후보를 만들고, 고른 후보로 다시 찾습니다.

고르는 일은 Supervisor(LLM)가, 고를 수 있는 범위와 확정 조건은 여기 코드가 정합니다. 차단 여부는 판정하지 않습니다(Gate 1·2).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, NamedTuple

from members.search import agent
from members.search.tools.resolve_entity import (
    _APPROVED_STATUSES,
    EntityResolver,
    normalize_name,
)
from members.search.tools.suggest_names import suggest_ingredient_names
from members.verify.tools.timeline import is_active
from shared.contracts.schemas import Interpretation, RetrievalResult

MAX_CANDIDATES = 10
# 이름 바로 뒤에 와도 다른 물질 이름이 아닌 말입니다. 물질 이름은 끝없이 많아 막을 말이 아니라 허용할 말을 적습니다.
_PLAIN_NEXT = re.compile(
    r"[^0-9a-z가-힣]*(?:같은|gumm(?:y|ies)|capsules?|tablets?|softgels?|pills?|supplements?|may|on|under|listed|delisted|released|restricted|prohibited|"
    r"removed\s+from\s+(?:the\s+)?(?:[a-z]+\s+)?list)(?![0-9a-z가-힣])"
)

# 해제 성분은 더 든 것을 모르거나("○○ 외에 비타민도") 다른 것을 묻기만 해도 "차단 대상 아님"이 틀릴 수 있어, agent._ASKS_OTHERS보다 넓게 봅니다.
_BESIDES = re.compile(rf"{agent._BESIDES}(?:에[는도]?|[의엔는])?")
_NAMED = "\x00"  # 목록 이름을 가린 글자
_GAP = rf"[^0-9a-z가-힣{_NAMED}]{{0,9}}"  # 쉼표가 수천 개 이어져도 느려지지 않게 길이를 막습니다
# "석류씨 외에 요힘빈도"처럼 바로 뒤에 목록 이름이 오면 더해 묻는 말입니다. 그 이름은 따로 확인합니다.
_ALSO = re.compile(rf"{_GAP}(?:(?:또|또한|추가로|혹시|그냥|같이|함께|더|이제|요즘)\s+)*{_GAP}{_NAMED}+")
# "석류씨와 다른 성분은"·"석류씨 성분이 아닌 제품은"·"석류씨만 피하면"
_NOT_IT = re.compile(
    rf"(?:{_GAP}(?:이랑|랑|하고|과|와|이나|나)?{_GAP}{_NAMED}+){{0,3}}[이가]?{_GAP}(?:(?:든|들어간|들어\s*있는)\s+)?{agent._GOODS}?"
    rf"(?:(?:이랑|랑|하고|과|와)\s*(?:다른|딴|나머지|기타)(?![가-힣])|[이만]\s*아니면|[은는을를이가만]?{_GAP}(?:밖의|피하면|아닌\s*(?:다른\s*)?(?:{agent._GOODS}|{_NAMED})))"
)
# 성분·제품이 아닌 것의 나머지입니다: "미국 이외의 나라", "온라인 외에 어디서", "직구 외에 구매대행으로". 보류할 말투는 끝없이 많아 답할 말을 적습니다.
_ELSEWHERE_NEXT = re.compile(
    rf"{agent._OTHER_NOUN}|(?:의|에)?\s*(?:(?:다른|딴)\s+)?(?:{agent._GOODS}\s*(?:매장|사이트|쇼핑몰)|어디(?:에?서|로)|판매[처점자]|형태)"
)
_OTHER_WAY = re.compile(rf"(?:{agent._OTHER_THINGS}|{agent._TRADE})\s*{agent._BESIDES}에?\s*(?:구매\s*대행|배송\s*대행|먹어도|복용해도)")
_OTHER_GOODS = re.compile(rf"(?:다른|딴|나머지)\s*(?:{agent._GOODS}|것|거|건|게)(?!\s*(?:매장|사이트|쇼핑몰))")  # "미국 외 나라에서 다른 제품은"
_POINTER_END = re.compile(rf"(?<![가-힣])(?:(?:그|이|저|요)\s*(?:거|것|건|{agent._GOODS})|이)\s*$")  # "되나요? 이거 외에"의 "이거"
_EXCEPT_BEFORE = re.compile(r"(?:\bexcept|\bapart|\baside|\bexcluding|\bother\s+than)(?:\s+(?:for|from))?\s*$")


class Candidate(NamedTuple):
    id: str
    kind: str  # "성분" | "제품"
    name: str
    name_en: str
    spellings: list[str]  # 질문에 독립된 낱말로 글자 그대로 적힌 등록 이름·별칭. 비어 있으면 확정할 수 없습니다.
    barred: bool  # 질문 해석이 "없다·뺐다"·불확실로 봤거나 이름 앞뒤에 위험 신호가 있는가. 확정할 수 없습니다.


def _keys(entity_id: str, resolver: EntityResolver) -> set[str]:
    """성분의 등록된 이름과 별칭(정규화)입니다."""
    return {
        key
        for table in (resolver.ingredient_names, resolver.ingredient_aliases)
        for key, ids in table.items()
        if entity_id in ids
    }


def _spans(key: str, query: str) -> list[tuple[int, int]]:
    """이름이 독립된 낱말로 적힌 자리입니다. "리튬배터리"의 "리튬"처럼 다른 말이 앞뒤에 붙은 것은 뺍니다(조사는 허용)."""
    found = re.finditer(agent._spelling(key), query)
    return [
        at.span() for at in found
        if not re.search(r"[0-9a-z가-힣_\-]$", query[: at.start()]) and agent._NAME_PARTICLE.match(query[at.end():])
    ]


def _named_spans(entity_id: str, question: str, resolver: EntityResolver) -> dict[str, list[tuple[int, int]]]:
    """질문에 글자 그대로 적힌 성분 이름과 그 자리입니다. 다른 성분의 더 긴 이름 안에만 있으면 적힌 것이 아닙니다."""
    text, query = normalize_name(question), unicodedata.normalize("NFKC", question).casefold()
    longer = [
        span
        for table in (resolver.ingredient_names, resolver.ingredient_aliases)
        for key, ids in table.items() if key and entity_id not in ids and key in text
        for span in _spans(key, query)
    ]
    named = {
        key: [
            (start, end) for start, end in _spans(key, query)
            if not any(left <= start and end <= right and (left, right) != (start, end) for left, right in longer)
        ]
        for key in _keys(entity_id, resolver) if key and key in text
    }
    return {key: spans for key, spans in named.items() if spans}


def _spellings(entity_id: str, question: str, resolver: EntityResolver) -> list[str]:
    return sorted(_named_spans(entity_id, question, resolver))


def _mask_listed_names(query: str, resolver: EntityResolver) -> str:
    """독립된 낱말로 적힌 목록 이름을 같은 길이의 _NAMED로 가립니다("리튬배터리"의 "리튬"은 그대로). 나머지 글자의 자리는 그대로입니다."""
    text, masked = normalize_name(query), list(query)
    keys = {key for table in (resolver.ingredient_names, resolver.ingredient_aliases) for key in table if key and key in text}
    for start, end in (span for key in keys for span in _spans(key, query)):
        masked[start:end] = _NAMED * (end - start)
    return "".join(masked)


def _leaves_rest(after: str, at: re.Match[str]) -> bool:
    """이름 뒤 어딘가의 "이외"가 그 이름의 나머지일 수 있는가. 다른 말의 나머지이거나 그 이름을 이미 물은 뒤라고 알아볼 때만 아닙니다."""
    before = _POINTER_END.sub("", after[: at.start()])
    elsewhere = _ELSEWHERE_NEXT.match(after, at.end()) or any(way.start() < at.start() < way.end() for way in _OTHER_WAY.finditer(after))
    return not (
        elsewhere and not _OTHER_GOODS.search(after, at.end())
        or agent._LISTED_THING.match(before)
        or _ALSO.match(after, _BESIDES.match(after, at.start()).end())
        or agent._already_asked(before.rstrip(" .?!"), after[at.end():])
    )


def _speaks_of_others(after: str) -> bool:
    """이름 뒤에서 그 밖의 것을 묻거나("그 외 제품은"), 목록에 없는 것을 더하는가("○○ 외에 비타민도", "○○ 외 3종"). `after`는 목록 이름을 가린 글입니다."""
    whole = after
    while found := agent._said_of_name(_BESIDES, after):
        also = _ALSO.match(after, found.end())
        if not also:
            return True
        after = after[also.end():]  # 더해 적은 이름을 다시 빼면("석류씨 외에 요힘빈 아닌 제품은") 역시 나머지를 묻는 말입니다.
    # "그 외"는 _points_back이 봅니다.
    if any(_leaves_rest(whole, at) for at in agent._BESIDES_WORD.finditer(whole) if not re.search(r"그\s*$", whole[: at.start()]) and at[0][0] != "그"):
        return True
    return bool(_NOT_IT.match(after)) or agent._points_back(after)


def _has_risk_signal(entity_id: str, question: str, resolver: EntityResolver) -> bool:
    """"○○ 제품 말고"·"염산 ○○"처럼 검색이 일부러 보류한 이름인가. LLM이 골라도 되돌리지 않도록 같은 검사를 씁니다."""
    query = unicodedata.normalize("NFKC", question).casefold()
    spans = [span for found in _named_spans(entity_id, question, resolver).values() for span in found]
    # 해제 성분은 무엇이 더 들었는지 모르면 "차단 대상 아님"이 틀릴 수 있습니다.
    if agent._any_released({entity_id}, resolver):
        masked = _mask_listed_names(query, resolver)
        if any(_EXCEPT_BEFORE.search(query[:start]) or _speaks_of_others(masked[end:]) for start, end in spans):
            return True
    return any(not agent._clearly_named(query, start, end, allowed_next=_PLAIN_NEXT) for start, end in spans)


def _interpretation(state: Any) -> Interpretation:
    raw = state.get("interpretation")
    return Interpretation.model_validate(raw) if raw is not None else Interpretation()


def _confirmed_products(state: Any, resolver: EntityResolver) -> dict[str, dict[str, Any]]:
    found = agent._identify(state["question"], state, resolver).candidates
    return {item["id"]: item for item in found if item["kind"] == "제품" and item.get("confirmed")}


def confirmation_candidates(state: Any) -> list[Candidate]:
    """고를 수 있는 후보입니다: 검색이 찾은 것, 해석한 이름과 겹치는 대조표 이름, 비슷한 이름. 승인된 성분만 담습니다."""
    question, resolver, read = state["question"], agent._resolver(), _interpretation(state)
    rank: dict[str, int] = {  # 0 이름이 걸림, 1 이름이 겹침, 2 비슷함
        item["id"]: 0 for item in agent._identify(question, state, resolver).candidates if item["kind"] == "성분"
    }
    names = [key for name in [*read.included, *read.unclear, *read.excluded] if (key := normalize_name(name))]
    for table in (resolver.ingredient_names, resolver.ingredient_aliases):
        for key, ids in table.items():
            if len(key) < 2:
                continue
            for name in names:
                if key in name or (len(name) >= 2 and key.startswith(name)):
                    for entity_id in ids:
                        rank[entity_id] = min(rank.get(entity_id, 9), 0 if key == name else 1)
    if similar := tuple(suggest_ingredient_names(question, resolver)):
        for entity_id, row in resolver.ingredients.items():
            if row["name"].startswith(similar):
                rank.setdefault(entity_id, 2)
    approved = [i for i in rank if resolver.ingredients[i]["review_status"] in _APPROVED_STATUSES]
    barred = {normalize_name(name) for name in [*read.excluded, *read.unclear]}
    candidates = [
        Candidate(
            i, "성분", resolver.ingredients[i]["name"], resolver.ingredients[i].get("name_en") or "",
            _spellings(i, question, resolver),
            bool(_keys(i, resolver) & barred) or _has_risk_signal(i, question, resolver),
        )
        for i in sorted(approved, key=lambda i: (rank[i], i))[:MAX_CANDIDATES]
    ]
    return candidates + [
        Candidate(
            i, "제품", item["name"], "",
            [key] if (key := normalize_name(item["name"])) in normalize_name(question) else [], False,
        )
        for i, item in _confirmed_products(state, resolver).items()
    ]


def _other_names(question: str, confirmed: set[str], read: Interpretation, resolver: EntityResolver) -> list[str]:
    """질문에 적혀 있는데 확정하지 않은 다른 목록 성분의 이름입니다. "없다·뺐다"고 읽은 성분은 뺍니다.

    질문 해석과 Supervisor가 함께 놓친 이름을 코드가 한 번 더 찾습니다("석류씨 말고 석류피는?"에서 석류씨만 고른 경우).
    """
    text, excluded = normalize_name(question), {normalize_name(name) for name in read.excluded}
    known = set().union(*(_keys(i, resolver) for i in confirmed))
    named = {
        entity_id
        for table in (resolver.ingredient_names, resolver.ingredient_aliases)
        for key, ids in table.items() if key and key in text
        for entity_id in ids if entity_id not in confirmed
    }
    spelled = [
        name
        for entity_id in sorted(named) if not _keys(entity_id, resolver) & excluded
        for name in _spellings(entity_id, question, resolver) if name not in known
    ]
    # 위 검사가 놓치는 이름("대마", "요힘빈·카페인")은 첫 검색과 같은 함수로 찾아 더합니다.
    missed = [
        name
        for name, ids in sorted(
            agent._unconfirmed_listed_names(question, confirmed, resolver).items()
        )
        if name not in excluded
        and not all(_keys(i, resolver) & excluded for i in ids - confirmed)
    ]
    return list(dict.fromkeys([*spelled, *missed]))


def confirmed_search(state: Any, ids: list[str], unresolved: list[str]) -> dict[str, RetrievalResult]:
    """Supervisor가 확정한 후보로 다시 찾습니다. 근거를 만드는 길은 첫 검색과 같습니다.

    확인하지 못한 이름이 남았는데 지정 중인 성분이 없으면 그 이름을 `unmatched_mentions`에 남깁니다. 그러면 Gate 1이 다시 보류하므로,
    모르는 이름을 두고 "차단 대상 아님"이라고 답하지 않습니다.
    """
    question, resolver, read = state["question"], agent._resolver(), _interpretation(state)
    products = _confirmed_products(state, resolver)
    chosen = [products.get(i) or {"kind": "성분", "id": i, "tier": 3} for i in ids]
    ingredient_ids = {i for i in ids if i not in products}
    linked, rest = agent._split_linked(chosen)
    entities, unmatched, nodes = agent._confirm(
        question, agent._Identified(chosen, ingredient_ids, [], True, [3]), rest, linked, resolver
    )
    # 제품의 승인 안 된 원료도 unmatched에 들어 있습니다.
    known = {normalize_name(products[i]["name"]) for i in ids if i in products}
    known = known.union(*(_keys(i, resolver) for i in ingredient_ids))
    left = [
        *unmatched, *unresolved,
        *(name for name in [*read.included, *read.unclear, *read.products] if normalize_name(name) not in known),
        *_other_names(question, {i for i in entities if i.startswith("ING-")}, read, resolver),
    ]
    retrieval = RetrievalResult(
        entities=list(dict.fromkeys(entities)), match_tier=3, chunks=[], nodes=list(nodes.values()), paths=[]
    )
    retrieval = agent._with_graph_paths(retrieval, state, linked, resolver, question)
    if left and not any(is_active(path.edge, agent._as_of(state)) for path in retrieval.paths):
        retrieval = retrieval.model_copy(update={"unmatched_mentions": list(dict.fromkeys(filter(None, left)))})
    return {"retrieval": retrieval}
