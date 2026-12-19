import json
from pathlib import Path

import pytest

from members.search.tools.chunk_law import build_chunks, split_article

TEXT = (
    "제1조(시험) ① 다음 각 호를 정한다.\n"
    "1. 첫째 호\n"
    "가. 첫째 목\n"
    "1의2. 끼워 넣은 호\n"
    "② 둘째 항이다.\n"
    "[본조신설 2022. 6. 10.]"
)
ARTICLES = Path(__file__).resolve().parents[3] / "shared/data/raw/law/articles.json"


def test_splits_by_paragraph_and_item_keeping_subitems():
    assert [(p, i) for p, i, _ in split_article(TEXT)] == [
        (1, None),
        (1, "1"),
        (1, "1의2"),
        (2, None),
    ]
    assert split_article(TEXT)[1][2] == "1. 첫째 호\n가. 첫째 목"


def test_pieces_are_the_original_text_without_loss():
    assert "\n".join(text for _, _, text in split_article(TEXT)) == TEXT


def test_article_without_paragraph_numbers():
    pieces = split_article(
        "제2조(정의) 뜻은 다음과 같다. <개정 2013. 3. 23.>\n1. “식품”이란 음식물을 말한다."
    )

    assert [(p, i) for p, i, _ in pieces] == [(None, None), (None, "1")]


def _write(tmp_path, text):
    row = {"law_key": "IMPORT_ACT", "law": "시험법", "article": "제1조", "effective_from": "20261008",
           "url": "https://example.test/1", "observed_at": "2026-12-13", "text": text}  # fmt: skip
    path = tmp_path / "articles.json"
    path.write_text(json.dumps([row], ensure_ascii=False), encoding="utf-8")
    return path


def test_chunk_ids_are_stable_and_change_with_the_text(tmp_path):
    first = build_chunks(_write(tmp_path, TEXT))

    assert first == build_chunks(_write(tmp_path, TEXT))
    assert first[0].version_id == "LAW-IMPORT_ACT-제1조-ALL-20261008"
    assert first[0].url == "https://example.test/1"
    assert len({chunk.doc_id for chunk in first}) == len(first)
    assert first[0].doc_id != build_chunks(_write(tmp_path, TEXT + " 개정"))[0].doc_id


@pytest.mark.skipif(not ARTICLES.exists(), reason="원천 데이터가 없습니다")
def test_real_articles_lose_no_text():
    chunks = build_chunks(ARTICLES)

    for row in json.loads(ARTICLES.read_text(encoding="utf-8")):
        version = f"LAW-{row['law_key']}-{row['article']}-ALL-{row['effective_from']}"
        joined = "\n".join(c.text for c in chunks if c.version_id == version)
        assert joined == "\n".join(
            line for line in row["text"].split("\n") if line.strip()
        )
