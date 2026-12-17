"""조문 노드·관계를 MERGE로 적재한다(재실행해도 건수 동일). Rule이 먼저 적재돼 있어야 BASED_ON이 연결된다."""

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
"""
_VERSION = """
UNWIND $rows AS r MERGE (v:ArticleVersion {version_id: r.version_id})
SET v.effective_from = r.effective_from, v.effective_to = r.effective_to, v.text = r.text, v.title = r.title
"""
_HAS_VERSION = """
UNWIND $rows AS r
MATCH (a:Article {work_id: r.work_id}) MATCH (v:ArticleVersion {version_id: r.version_id})
MERGE (a)-[e:HAS_VERSION]->(v)
SET e.label_ko = '시행 버전'
"""
_BASED_ON = """
UNWIND $rows AS r
MATCH (x:Rule {rule_id: r.rule_id}) MATCH (a:Article {work_id: r.work_id})
MERGE (x)-[e:BASED_ON]->(a)
SET e.label_ko = '근거 조문'
"""
# Rule 한글 표시 속성. Rule 노드 자체는 loader.py가 적재하며 title은 건드리지 않는다.
_RULE_TITLE = """
MATCH (r:Rule)
SET r.title = '시행규칙 제44조의3 제' + toString(r.paragraph) + '항 제' + toString(r.item) + '호 (' + r.kind + ')'
"""


def load_law(driver, arts: tuple[Article, ...], vers: tuple[ArticleVersion, ...], based: tuple[BasedOn, ...]) -> None:
    with driver.session() as s:
        for c in _CONSTRAINTS:
            s.run(c).consume()
        s.run(_ARTICLE, rows=[asdict(a) for a in arts]).consume()
        s.run(_VERSION, rows=[asdict(v) for v in vers]).consume()
        s.run(_HAS_VERSION, rows=[{"work_id": v.work_id, "version_id": v.version_id} for v in vers]).consume()
        s.run(_BASED_ON, rows=[asdict(b) for b in based]).consume()
        s.run(_RULE_TITLE).consume()
