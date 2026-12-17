import json

import pytest

from shared.graph.law import CITES, build_law


@pytest.fixture
def articles_path(tmp_path):
    """원본 조문 파일(저장소에 없음, .gitignore) 대신 쓰는 합성 입력. CITES가 가리키는 조문 + 2개 = 10행."""
    pairs = sorted({pair for targets in CITES.values() for pair in targets})
    pairs += [("IMPORT_ACT", "제25조의3"), ("IMPORT_RULE", "제44조의3")]
    rows = [
        {"law_key": k, "article": a, "law": f"{k} 법령", "effective_from": "20261001", "text": f"{a} 본문"}
        for k, a in pairs
    ]
    path = tmp_path / "articles.json"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def law_data(articles_path):
    return build_law(articles_path)
