"""조문 노드·관계를 MERGE로 적재한다(재실행해도 건수 동일). Rule이 먼저 적재돼 있어야 BASED_ON이 연결된다.

관계 한글 캡션(label_ko)도 여기서 설정한다. Rule이 없어 연결하지 못한 BASED_ON은 건너뛴 건수로 반환하며,
require_all=True면 실패 처리한다."""

from __future__ import annotations

from dataclasses import asdict

from shared.graph.law import Article, ArticleVersion, BasedOn

_CONSTRAINTS = (
    "CREATE CONSTRAINT article_id IF NOT EXISTS FOR (n:Article) REQUIRE n.work_id IS UNIQUE",
    "CREATE CONSTRAINT article_version_id IF NOT EXISTS FOR (n:ArticleVersion) REQUIRE n.version_id IS UNIQUE",
)
_ARTICLE = """
UNWIND $rows AS r MERGE (a:Article {work_id: r.work_id})
SET a.law_id = r.law_id, a.article_no = r.article_no, a.item_no = r.item_no,
    a.law_name = r.law_name, a.title = r.title
RETURN count(*) AS processed
"""
_VERSION = """
UNWIND $rows AS r MERGE (v:ArticleVersion {version_id: r.version_id})
SET v.effective_from = r.effective_from, v.effective_to = r.effective_to, v.text = r.text, v.title = r.title
RETURN count(*) AS processed
"""
_HAS_VERSION = """
UNWIND $rows AS r
MATCH (a:Article {work_id: r.work_id}) MATCH (v:ArticleVersion {version_id: r.version_id})
MERGE (a)-[e:HAS_VERSION]->(v)
SET e.label_ko = '시행 버전'
RETURN count(*) AS processed
"""
_BASED_ON = """
UNWIND $rows AS r
MATCH (x:Rule {rule_id: r.rule_id}) MATCH (a:Article {work_id: r.work_id})
MERGE (x)-[e:BASED_ON]->(a)
SET e.label_ko = '근거 조문'
RETURN count(*) AS processed
"""
# Rule 한글 표시 속성. Rule 노드 자체는 loader.py가 적재하며 title은 건드리지 않는다.
# 항·호·종류가 하나라도 없으면 건너뛴다(없는 값으로 기존 title이 지워지지 않게 한다).
_RULE_TITLE = """
MATCH (r:Rule)
WHERE r.paragraph IS NOT NULL AND r.item IS NOT NULL AND r.kind IS NOT NULL
SET r.title = '시행규칙 제44조의3 제' + toString(r.paragraph) + '항 제' + toString(r.item) + '호 (' + r.kind + ')'
"""

# 관계 한글 캡션. HAS_VERSION과 BASED_ON은 위 MERGE에서 설정하고, 나머지는 여기서 설정한다.
# CONTAINS는 load_contains.py가 승인 연결만 올리며 같은 캡션을 붙인다.
REL_LABEL_KO = {"BLOCKED_BY": "차단 근거", "RELEASED_BY": "해제 근거", "CONTAINS": "포함 성분"}


def _label_query(rel: str) -> str:
    if rel not in REL_LABEL_KO:  # 관계 이름은 쿼리에 직접 들어가므로 고정 목록만 허용
        raise ValueError(f"unsupported relationship: {rel}")
    return f"MATCH ()-[e:{rel}]->() SET e.label_ko = $label"


def _merged(session, query: str, rows: list[dict], label: str) -> int:
    processed = session.run(query, rows=rows).single()["processed"]
    if label != "BASED_ON" and processed != len(rows):
        raise RuntimeError(f"{label}: 처리 {processed}건, 입력 {len(rows)}건이 다릅니다")
    return processed


def load_law(
    driver,
    arts: tuple[Article, ...],
    vers: tuple[ArticleVersion, ...],
    based: tuple[BasedOn, ...],
    *,
    require_all: bool = False,
) -> dict[str, int]:
    """조문을 적재하고 처리 건수를 돌려준다.

    BASED_ON은 Rule이 없으면 MATCH가 건너뛴다. 건너뛴 건수는 결과의 ``BASED_ON_skipped``에 담기며,
    require_all=True면 1건이라도 건너뛸 때 RuntimeError를 낸다(이미 적재된 것은 롤백되지 않는다).
    """
    result: dict[str, int] = {}
    with driver.session() as s:
        for c in _CONSTRAINTS:
            s.run(c).consume()
        result["Article"] = _merged(s, _ARTICLE, [asdict(a) for a in arts], "Article")
        result["ArticleVersion"] = _merged(s, _VERSION, [asdict(v) for v in vers], "ArticleVersion")
        result["HAS_VERSION"] = _merged(
            s, _HAS_VERSION, [{"work_id": v.work_id, "version_id": v.version_id} for v in vers], "HAS_VERSION"
        )
        based_rows = [asdict(b) for b in based]
        result["BASED_ON"] = _merged(s, _BASED_ON, based_rows, "BASED_ON")
        result["BASED_ON_skipped"] = len(based_rows) - result["BASED_ON"]
        s.run(_RULE_TITLE).consume()
        for rel, label in REL_LABEL_KO.items():
            s.run(_label_query(rel), label=label).consume()
    if require_all and result["BASED_ON_skipped"]:
        raise RuntimeError(f"Rule이 없어 BASED_ON {result['BASED_ON_skipped']}건을 연결하지 못했습니다")
    return result
