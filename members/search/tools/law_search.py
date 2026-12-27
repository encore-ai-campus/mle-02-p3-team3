"""법·제도 질문의 조문 청크 검색: 질문이 번호로 지목한 조·항·호를 먼저 넣고, 나머지는 글자 2개 겹침으로 고릅니다.

`vector`는 임베딩 유사도 순, `hybrid`는 글자 겹침 순위와 임베딩 순위를 RRF로 합칩니다.
벡터는 부르는 쪽이 넘기며 여기서는 API와 DB를 쓰지 않습니다.

청크 ID는 Aura에 적재할 ``Chunk.doc_id``(`load_chunks`)와 같습니다.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import NamedTuple

from shared.contracts.schemas import Evidence, SearchMode
from shared.graph.law import ARTICLES

from .chunk_law import LawChunk, build_chunks

LAW_TOP_K = 5  # 순위로 고르는 청크 수
# 딸린 호와 나머지 항을 덧붙인 뒤의 상한. law Writer가 프롬프트에 싣는 청크 수(MAX_CHUNKS_IN_PROMPT)와 같게 둡니다.
LAW_MAX_CHUNKS = 20
RRF_K = 60  # RRF의 관례값입니다. 평가로 정한 값이 아닙니다.
# "제44조의3 제1항 제2호", "44조의3 1항 2호" 꼴의 지목. 항·호는 조 번호 바로 뒤에 온 것만 읽습니다.
_REFERENCE = re.compile(
    r"(\d+)\s*조(?:\s*의\s*(\d+))?"
    r"(?:\s*(?:의|에서)?\s*제?\s*(\d+)\s*항)?"
    r"(?:\s*(?:의|에서)?\s*제?\s*(\d+)\s*호(?:\s*의\s*(\d+))?)?"
)

_ITEM_NUMBER = re.compile(r"\d+\s*호")
_RULE_WORD = "시행규칙"  # 저장한 시행규칙은 하나라서 법령명 없이 "시행규칙"만 적어도 어느 것인지 알 수 있습니다.
# 호 번호 뒤가 처음부터 끝까지 "거기에 뭐라고 써 있나요?"인 질문입니다. 들여와도 되는지를 함께 묻는 말은 끝없이 많아,
# 막을 말이 아니라 허용할 꼴을 적습니다. 앞에는 "카페인이 나오던데" 같은 한마디만 올 수 있습니다.
_ASKS_TEXT = re.compile(
    r"\s*(?:에는|에|엔|은|는|의)?\s*"
    r"(?:[^.?!,]{1,20}?[이가도]\s*(?:나오|나온|(?:(?:들어|적혀|써|쓰여)\s*)?있)\S{0,5},?\s+)?"
    r"(?:(?:정확히|정확하게|도대체|대체|실제로)\s*)*"
    r"(?:(?:뭐라고|어떻게)\s*(?:정확히\s*)?(?:써|쓰여|적혀|돼|되어|나와)\s*있\S{0,5}"
    r"|무슨\s*내용\S{0,5}|내용[은이]?\s*(?:뭐|뭔|무엇)\S{0,5}|내용[을]?\s*알려\s*(?:줘|주세요)\S{0,2}"
    r"|무엇을?\s*(?:가리키|말하|뜻하|정하)\S{0,5})"
    r"[\s.?!~]*"
)


class MissingItem(NamedTuple):
    """질문이 지목했지만 그 조문에 없는 호입니다."""

    clause: str  # "수입식품안전관리 특별법 시행규칙 제44조의3 제1항"
    item: str
    last_item: str
    last_chunk: str  # 마지막 호의 청크 ID. 답변이 인용합니다.

    @property
    def sentence(self) -> str:
        """답변 문장입니다. Writer와 law 관문이 같은 문장을 씁니다."""
        particle = (
            "이" if "의" in self.item and self.item[-1] in "013678" else "가"
        )  # "제1호가", "제1호의3이"
        return f"{self.clause}에는 {_item_label(self.item)}{particle} 없고, 마지막 호는 {_item_label(self.last_item)}입니다"


def _item_label(item: str) -> str:
    number, _, branch = item.partition("의")
    return f"제{number}호의{branch}" if branch else f"제{number}호"


def _letters(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum())


def _named_laws(before: str, laws: set[str]) -> set[str]:
    """조 번호 앞에 적힌 법령입니다. 아무것도 적지 않았으면 모두, 법령명 말고 다른 말이 있으면 빈 집합입니다."""
    name = _letters(before)
    if name == _RULE_WORD:
        return {law for law in laws if law.endswith(_RULE_WORD)}
    return {law for law in laws if _letters(law) == name} if name else laws


def find_missing_item(question: str, chunks: Iterable[LawChunk]) -> MissingItem | None:
    """질문이 어느 호에 뭐라고 써 있는지 묻는데 그 호가 조문에 없으면 알려 줍니다.

    질문 전체가 그 호의 내용을 묻는 꼴이고, 어느 법령의 어느 항인지 하나로 정해질 때만 봅니다. 들여와도 되는지를 함께 물으면 None입니다.
    조나 항이 없는 경우는 보지 않습니다. 저장하지 않은 조문일 수 있습니다.
    """
    references = list(_REFERENCE.finditer(question))
    if len(references) != 1 or len(_ITEM_NUMBER.findall(question)) != 1:
        return None
    [found] = references
    article, branch, paragraph, item, item_branch = found.groups()
    if item is None or not _ASKS_TEXT.fullmatch(question, found.end()):
        return None
    label = f"제{article}조" + (f"의{branch}" if branch else "")
    wanted = item + (f"의{item_branch}" if item_branch else "")
    same_article = [c for c in chunks if c.article == label]
    before = re.sub(r"제?\s*$", "", question[: found.start()])
    laws = _named_laws(before, {c.law_name for c in same_article})
    clause = [
        c
        for c in same_article
        if c.law_name in laws and c.paragraph == (int(paragraph) if paragraph else None)
    ]
    items = [c for c in clause if c.item is not None]
    if len({c.version_id for c in clause}) != 1 or not items:
        return None
    if any(c.item == wanted for c in items):
        return None
    last = items[-1]
    name = f"{last.law_name} {label}" + (f" 제{paragraph}항" if paragraph else "")
    return MissingItem(name, wanted, last.item, last.doc_id)


def missing_item(question: str) -> MissingItem | None:
    """`find_missing_item`을 저장된 조문 원문으로 봅니다. 원문 파일이 없으면 없는 호인지 알 수 없어 None입니다."""
    if not _ITEM_NUMBER.search(question):
        return None
    try:
        return find_missing_item(question, build_chunks(ARTICLES))
    except FileNotFoundError:
        return None


def _grams(text: str) -> set[str]:
    letters = "".join(ch for ch in text if ch.isalnum())
    return {letters[i : i + 2] for i in range(len(letters) - 1)}


def _is_referenced(chunk: LawChunk, references: list[re.Match[str]]) -> bool:
    for found in references:
        article, branch, paragraph, item, item_branch = found.groups()
        if chunk.article != f"제{article}조" + (f"의{branch}" if branch else ""):
            continue
        if paragraph and chunk.paragraph != int(paragraph):
            continue
        if item and chunk.item != item + (f"의{item_branch}" if item_branch else ""):
            continue
        return True
    return False


def _with_items(picked: list[LawChunk], chunks: list[LawChunk]) -> list[LawChunk]:
    """고른 항 청크에 딸린 호 청크를 뒤에 덧붙입니다. 고른 청크의 순서는 그대로입니다.

    호 청크에는 "다음 각 호의 경우" 같은 상위 항의 말이 없어 질문과 잘 겹치지 않기 때문입니다.
    한 항의 호를 다 담을 수 없으면 그 항은 건너뜁니다. 일부만 담으면 전부인 것처럼 읽힐 수 있습니다.
    """
    selected = list(picked)
    taken = {c.doc_id for c in selected}
    for head in picked:
        if head.paragraph is None or head.item is not None:
            continue
        items = [
            c
            for c in chunks
            if c.version_id == head.version_id
            and c.paragraph == head.paragraph
            and c.item is not None
            and c.doc_id not in taken
        ]
        if len(selected) + len(items) <= LAW_MAX_CHUNKS:
            selected += items
            taken.update(c.doc_id for c in items)
    return selected


def _with_paragraphs(
    selected: list[LawChunk], picked: list[LawChunk], chunks: list[LawChunk]
) -> list[LawChunk]:
    """순위로 고른 청크(picked)가 속한 조문의 나머지 항을 selected 뒤에 덧붙입니다.

    같은 조문의 의무·취소·예외는 다른 항에 있고, 질문과 말이 다르면 순위에 들지 못하기 때문입니다.
    호와 마찬가지로 한 조문의 나머지 항을 다 담을 수 없으면 그 조문은 건너뜁니다.
    덧붙인 항에 딸린 호는 넣지 않습니다.
    """
    selected = list(selected)
    taken = {c.doc_id for c in selected}
    for version_id in dict.fromkeys(c.version_id for c in picked):
        paragraphs = [
            c
            for c in chunks
            if c.version_id == version_id
            and c.paragraph is not None
            and c.item is None
            and c.doc_id not in taken
        ]
        if len(selected) + len(paragraphs) <= LAW_MAX_CHUNKS:
            selected += paragraphs
            taken.update(c.doc_id for c in paragraphs)
    return selected


def _cosine(a: list[float], b: list[float]) -> float:
    norm = math.hypot(*a) * math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


def _rrf(*rankings: list[str]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, 1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1 / (RRF_K + rank)
    return scores


def search_law_chunks(
    question: str,
    path: Path,
    k: int = LAW_TOP_K,
    *,
    mode: SearchMode | None = None,
    query_vector: list[float] | None = None,
    vectors: dict[str, list[float]] | None = None,
    semantic: list[str] | None = None,
) -> list[Evidence]:
    """질문이 지목한 조문 청크를 앞에, 검색 순위의 청크를 그 뒤에 돌려줍니다. 둘 다 없으면 빈 목록입니다.

    앞의 k개를 고른 뒤, 그중 항 청크에 딸린 호와 고른 조문의 나머지 항을 차례로 덧붙입니다(합쳐서 LAW_MAX_CHUNKS까지).
    그래서 k개보다 많을 수 있습니다.

    mode가 없으면 글자 겹침, `vector`·`hybrid`면 query_vector와 vectors(청크 ID -> 벡터)가 필요합니다.
    semantic(가까운 순 청크 ID, 벡터 인덱스 결과)을 넘기면 query_vector·vectors 대신 그 순위를 씁니다.
    임베딩 순위에는 하한이 없어, 관련 없는 질문에도 청크가 나옵니다(답할 수 있는지는 Writer가 판단합니다).

    같은 번호가 여러 법령에 있으면 질문과 법령명이 더 겹치는 쪽이 앞입니다.
    기준일로 거르지 않습니다. 시행 여부는 law 관문이 판정합니다. 원천 파일이 없으면 FileNotFoundError입니다.
    """
    query = _grams(question)
    references = list(_REFERENCE.finditer(question))
    chunks = {chunk.doc_id: chunk for chunk in build_chunks(path)}
    overlaps = {i: len(query & _grams(c.text)) for i, c in chunks.items()}
    lexical = sorted(
        (i for i in chunks if overlaps[i]), key=lambda i: (-overlaps[i], i)
    )
    if mode in ("vector", "hybrid"):
        if semantic is None:
            if query_vector is None or vectors is None:
                raise ValueError(
                    "vector·hybrid 검색에는 질문 벡터와 청크 벡터가 필요합니다"
                )
            similarity = {i: _cosine(query_vector, vectors[i]) for i in chunks}
            semantic = sorted(chunks, key=lambda i: (-similarity[i], i))
        else:
            semantic = [i for i in semantic if i in chunks]
        scores = _rrf(semantic) if mode == "vector" else _rrf(lexical, semantic)
    else:
        scores = _rrf(lexical)
    referenced = [i for i, c in chunks.items() if _is_referenced(c, references)]
    referenced.sort(
        key=lambda i: (-len(query & _grams(chunks[i].law_name)), -scores.get(i, 0.0), i)
    )
    if missing := find_missing_item(question, chunks.values()):
        # 지목한 호가 없으면, 없다는 답이 인용할 그 항의 마지막 호를 맨 앞에 둡니다.
        referenced = [
            missing.last_chunk,
            *(i for i in referenced if i != missing.last_chunk),
        ]
    rest = sorted(set(scores) - set(referenced), key=lambda i: (-scores[i], i))
    ranked = [chunks[i] for i in [*referenced, *rest]]
    picked, every = ranked[:k], list(chunks.values())
    return [
        Evidence(
            evidence_id=chunk.doc_id,
            source="law_article",
            text=chunk.text,
            url=chunk.url,
            # 조문 버전 ID의 마지막 토막이 시행일(YYYYMMDD)입니다.
            effective_date=date.fromisoformat(chunk.version_id.rsplit("-", 1)[1]),
            node_id=chunk.version_id,
        )
        for chunk in _with_paragraphs(_with_items(picked, every), picked, every)
    ]
