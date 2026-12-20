"""법·제도 질문의 조문 청크 검색: 질문이 번호로 지목한 조·항·호를 먼저 넣고, 나머지는 글자 2개 겹침으로 고릅니다.

임베딩·DB를 쓰지 않습니다.

청크 ID는 Aura에 적재할 ``Chunk.doc_id``(`load_chunks`)와 같습니다.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from shared.contracts.schemas import Evidence

from .chunk_law import LawChunk, build_chunks

# law Writer가 프롬프트에 싣는 청크 수(MAX_CHUNKS_IN_PROMPT)와 같게 둡니다.
LAW_TOP_K = 5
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


def search_law_chunks(question: str, path: Path, k: int = LAW_TOP_K) -> list[Evidence]:
    """질문이 지목한 조문 청크를 앞에, 글자가 겹치는 청크를 그 뒤에 돌려줍니다. 둘 다 없으면 빈 목록입니다.

    같은 번호가 여러 법령에 있으면 질문과 법령명이 더 겹치는 쪽이 앞입니다.
    기준일로 거르지 않습니다. 시행 여부는 law 관문이 판정합니다. 원천 파일이 없으면 FileNotFoundError입니다.
    """
    query = _grams(question)
    references = list(_REFERENCE.finditer(question))
    scored = []
    for chunk in build_chunks(path):
        referenced = _is_referenced(chunk, references)
        overlap = len(query & _grams(chunk.text))
        if referenced or overlap:
            law_name = len(query & _grams(chunk.law_name)) if referenced else 0
            scored.append(((not referenced, -law_name, -overlap, chunk.doc_id), chunk))
    ranked = sorted(scored, key=lambda pair: pair[0])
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
        for _, chunk in ranked[:k]
    ]
