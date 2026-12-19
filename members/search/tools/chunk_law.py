"""조문 원문을 항·호 단위 청크로 나눕니다. DB에는 쓰지 않습니다.

청크의 text는 원문을 그대로 잘라낸 것이라, 인용 구절이 원문에 있는지 대조할 수 있습니다.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

_PARAGRAPHS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
_PARAGRAPH_START = re.compile(rf"([{_PARAGRAPHS}])")
_ITEM_START = re.compile(r"(\d+(?:의\d+)?)\.\s")


@dataclass(frozen=True)
class LawChunk:
    doc_id: str
    version_id: str
    law_name: str
    article: str
    paragraph: int | None
    item: str | None
    url: str
    observed_at: str
    text: str


def split_article(text: str) -> list[tuple[int | None, str | None, str]]:
    """(항, 호, 원문 조각) 목록을 돌려줍니다. 목과 덧붙은 설명은 바로 앞 조각에 둡니다."""
    pieces: list[tuple[int | None, str | None, list[str]]] = []
    paragraph: int | None = None
    for line in text.split("\n"):
        if not line.strip():
            continue
        marker = _PARAGRAPH_START.match(line)
        # 첫 줄은 "제N조(제목) ① …"처럼 조 제목 뒤에 첫 항이 붙어 있습니다.
        if not pieces:
            marker = _PARAGRAPH_START.search(line)
        item = _ITEM_START.match(line)
        if marker:
            paragraph = _PARAGRAPHS.index(marker.group(1)) + 1
            pieces.append((paragraph, None, [line]))
        elif item:
            pieces.append((paragraph, item.group(1), [line]))
        elif pieces:
            pieces[-1][2].append(line)
        else:
            pieces.append((None, None, [line]))
    return [(p, i, "\n".join(lines)) for p, i, lines in pieces]


def build_chunks(path: Path) -> list[LawChunk]:
    """원천 조문 JSON에서 청크를 만듭니다. 같은 원문이면 항상 같은 ID가 나옵니다."""
    chunks: list[LawChunk] = []
    for row in json.loads(path.read_text(encoding="utf-8")):
        version_id = (
            f"LAW-{row['law_key']}-{row['article']}-ALL-{row['effective_from']}"
        )
        digest = hashlib.sha256(f"{version_id}\n{row['text']}".encode()).hexdigest()[
            :12
        ]
        for number, (paragraph, item, text) in enumerate(split_article(row["text"]), 1):
            chunks.append(
                LawChunk(
                    doc_id=f"DOC-MOLEG-{digest}-{number:03d}",
                    version_id=version_id,
                    law_name=row["law"],
                    article=row["article"],
                    paragraph=paragraph,
                    item=item,
                    url=row["url"],
                    observed_at=row["observed_at"],
                    text=text,
                )
            )
    return chunks
