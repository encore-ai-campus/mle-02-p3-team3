"""법·제도 질문의 조문 청크 검색: 질문이 번호로 지목한 조·항·호를 먼저 넣고, 나머지는 글자 2개 겹침으로 고릅니다.

`vector`는 임베딩 유사도 순, `hybrid`는 글자 겹침 순위와 임베딩 순위를 RRF로 합칩니다.
벡터는 부르는 쪽이 넘기며 여기서는 API와 DB를 쓰지 않습니다.

청크 ID는 Aura에 적재할 ``Chunk.doc_id``(`load_chunks`)와 같습니다.
"""

from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path

from shared.contracts.schemas import Evidence, SearchMode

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
