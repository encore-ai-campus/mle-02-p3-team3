"""법령 조문 청크 임베딩 캐시: 만들기(CLI)와 읽기.

    python -m members.search.tools.law_embeddings          # 드라이런: 호출하지 않고 청크·글자·요청 수만 출력
    python -m members.search.tools.law_embeddings --write  # OpenAI를 호출해 캐시 파일을 만듭니다

Aura에는 쓰지 않습니다. 원천, 모델, 차원, 입력 형식 중 하나가 바뀌면 캐시를 다시 만들어야 합니다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from shared.graph.law import ARTICLES
from shared.llm import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL, embed_texts

from .chunk_law import LawChunk, build_chunks

CACHE = (
    Path(__file__).resolve().parents[3]
    / "shared/data/processed/law_chunk_embeddings.json"
)
BATCH_SIZE = 100
Embed = Callable[[list[str]], list[list[float]]]


class StaleEmbeddings(RuntimeError):
    """캐시가 지금의 청크·모델과 맞지 않습니다. 다시 만들어야 합니다."""


def embedding_inputs(chunks: list[LawChunk]) -> dict[str, str]:
    """청크 ID -> 임베딩 입력. 호만으로는 뜻이 없는 조각이 있어 법령명·조와 상위 항의 첫 줄을 앞에 붙입니다."""
    parents = {
        (c.version_id, c.paragraph): c.text.split("\n")[0]
        for c in chunks
        if c.item is None
    }
    inputs = {}
    for c in chunks:
        parent = parents.get((c.version_id, c.paragraph)) if c.item else None
        inputs[c.doc_id] = "\n".join(
            filter(None, [f"{c.law_name} {c.article}", parent, c.text])
        )
    return inputs


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def build_cache(articles: Path, cache: Path, embed: Embed = embed_texts) -> int:
    """청크를 임베딩해 캐시 파일에 쓰고 청크 수를 돌려줍니다."""
    inputs = embedding_inputs(build_chunks(articles))
    ids = list(inputs)
    vectors: list[list[float]] = []
    for start in range(0, len(ids), BATCH_SIZE):
        vectors += embed([inputs[i] for i in ids[start : start + BATCH_SIZE]])
    payload = {
        "model": EMBEDDING_MODEL,
        "dimensions": EMBEDDING_DIMENSIONS,
        "source_sha256": hashlib.sha256(articles.read_bytes()).hexdigest(),
        "vectors": {
            doc_id: {"input_sha256": _digest(inputs[doc_id]), "vector": vector}
            for doc_id, vector in zip(ids, vectors, strict=True)
        },
    }
    cache.parent.mkdir(parents=True, exist_ok=True)
    partial = cache.with_suffix(".tmp")
    partial.write_text(json.dumps(payload), encoding="utf-8")
    partial.replace(cache)
    return len(ids)


def load_vectors(articles: Path, cache: Path) -> dict[str, list[float]]:
    """청크 ID -> 벡터. 캐시가 없으면 FileNotFoundError, 깨졌거나 지금 청크와 다르면 StaleEmbeddings입니다.

    벡터 길이는 모두 같아야 합니다.
    """
    inputs = embedding_inputs(build_chunks(articles))
    text = cache.read_text(encoding="utf-8")
    try:
        payload = json.loads(text)
        meta = (payload["model"], payload["dimensions"])
        stored = payload["vectors"]
        current = set(stored) == set(inputs) and all(
            stored[doc_id]["input_sha256"] == _digest(value)
            for doc_id, value in inputs.items()
        )
        vectors = (
            {doc_id: stored[doc_id]["vector"] for doc_id in inputs} if current else {}
        )
        sizes = {len(vector) for vector in vectors.values()}
    except (ValueError, KeyError, TypeError) as exc:
        raise StaleEmbeddings("임베딩 캐시 형식이 깨졌습니다") from exc
    if meta != (EMBEDDING_MODEL, EMBEDDING_DIMENSIONS):
        raise StaleEmbeddings("임베딩 모델이나 차원이 바뀌었습니다")
    if not current:
        raise StaleEmbeddings("청크나 임베딩 입력 형식이 바뀌었습니다")
    if len(sizes) != 1 or 0 in sizes:
        raise StaleEmbeddings("벡터 길이가 서로 다르거나 비어 있습니다")
    return vectors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--write", action="store_true", help="OpenAI를 호출해 캐시를 만듭니다"
    )
    args = parser.parse_args(argv)
    inputs = embedding_inputs(build_chunks(ARTICLES))
    requests = -(-len(inputs) // BATCH_SIZE)
    print(
        f"모델 {EMBEDDING_MODEL}({EMBEDDING_DIMENSIONS}), 청크 {len(inputs)}개, "
        f"입력 {sum(map(len, inputs.values()))}자, 요청 {requests}회"
    )
    if args.write:
        print(f"캐시에 {build_cache(ARTICLES, CACHE)}개를 썼습니다: {CACHE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
