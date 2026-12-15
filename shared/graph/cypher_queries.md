# 그래프 조회 Cypher 초안

Neo4j 5와 `shared/contracts/graph_schema.md`의 그래프 모델을 기준으로 한 읽기 전용 조회다. 제품과 성분 ID는 입력값 그대로 비교한다. ID 형식과 법령 인용 관계는 팀 합의 후 확정한다. 조회 결과는 검색 에이전트가 State 계약에 맞게 변환해야 한다.

`$product_id`, `$ingredient_id`는 문자열이며 `$as_of`는 `YYYY-MM-DD` 문자열 또는 Neo4j date다. 기준일은 필수다. Neo4j Browser에서 실행할 때는 예를 들어 `:param product_id => 'MFDS-PRD-20269931'`, `:param as_of => '2026-12-15'`를 먼저 설정한다.

## 1. 제품에서 근거 경로 확인

제품이 있으면 연결이 빠진 단계도 null로 반환한다. 검수되지 않은 제품-성분 연결도 점검을 위해 반환하므로 `contains.reviewed`를 확인해야 한다. `true`가 아닌 연결은 확정 엔티티나 경로로 전달하지 않는다. 미확인 원문은 검색 단계에서 `unmatched_mentions`로 전달한다.

```cypher
MATCH (product:Product {product_id: $product_id})
OPTIONAL MATCH (product)-[contains:CONTAINS]->(ingredient:Ingredient)
OPTIONAL MATCH (ingredient)-[designation:BLOCKED_BY]->(rule:Rule)
OPTIONAL MATCH (notice:Chunk {doc_id: designation.notice_doc_id})
OPTIONAL MATCH (rule)-[:HAS_VERSION]->(rule_version:ArticleVersion)
OPTIONAL MATCH (rule_version)-[:EVIDENCED_BY]->(rule_chunk:Chunk)
OPTIONAL MATCH (rule)-[:BASED_ON]->(article:Article)
OPTIONAL MATCH (article)-[:HAS_VERSION]->(article_version:ArticleVersion)
OPTIONAL MATCH (article_version)-[:EVIDENCED_BY]->(article_chunk:Chunk)
RETURN product, contains, ingredient, designation, rule, notice,
       rule_version, rule_chunk, article, article_version, article_chunk,
       CASE WHEN rule_version.effective_from IS NULL THEN null
            ELSE rule_version.effective_from <= date($as_of)
                 AND (rule_version.effective_to IS NULL OR date($as_of) < rule_version.effective_to)
       END AS rule_version_applies,
       CASE WHEN article_version.effective_from IS NULL THEN null
            ELSE article_version.effective_from <= date($as_of)
                 AND (article_version.effective_to IS NULL OR date($as_of) < article_version.effective_to)
       END AS article_version_applies
ORDER BY ingredient.canonical_id, designation.designated_at, rule.rule_id,
         rule_version.effective_from, article_version.effective_from,
         rule_chunk.doc_id, article_chunk.doc_id
```

## 2. 성분 지정 이력 확인

성분이 있으면 지정 관계가 없어도 성분 행을 반환한다. 지정일·해제일과 관계 ID, 공고 청크를 그대로 반환하며 기준일 밖의 지정 이력도 보존한다. `active_on_as_of`는 점검용이고 최종 판정은 검증 에이전트가 한다. 지정일이 없으면 null이다. 해제일 당일까지 지정 중으로 표시한다.

```cypher
MATCH (ingredient:Ingredient {canonical_id: $ingredient_id})
OPTIONAL MATCH (ingredient)-[designation:BLOCKED_BY]->(rule:Rule)
OPTIONAL MATCH (notice:Chunk {doc_id: designation.notice_doc_id})
RETURN ingredient, designation, rule, notice,
       CASE WHEN designation.designated_at IS NULL THEN null
            ELSE designation.designated_at <= date($as_of)
                 AND (designation.revoked_at IS NULL OR designation.revoked_at >= date($as_of))
       END AS active_on_as_of
ORDER BY designation.designated_at, designation.designation_id, rule.rule_id
```

## 결과를 읽을 때

- 시작 제품 또는 성분이 없으면 결과가 0행이다. 연결이 없으면 해당 열이 null이다. 0행만으로 목록 밖이라고 판정하지 않는다.
- 제품 조회는 이력과 조문 버전을 모두 반환한다. 버전의 시행일이 없으면 적용 여부는 null이다. 같은 지정 사건에 조문과 청크가 여러 개면 여러 행이 생기므로 조립 시 ID와 지정 사건을 기준으로 중복을 처리한다. 이력 자체는 합치지 않는다.
- 현재 검증은 조문 종료일을 확인하지 못한다. 검색 결과를 조립할 때 각 법령 버전과 그 청크는 해당 `rule_version_applies` 또는 `article_version_applies`가 `true`인 경우에만 경로와 근거에 포함한다. 적용 버전이 없거나 시행일이 불명확하면 근거 미확인으로 처리하고 임의의 버전을 선택하지 않는다. `BLOCKED_BY` 지정 이력은 기준일로 거르지 않는다. `Evidence.effective_to`와 검증 로직의 보완은 별도 계약 변경에서 다룬다.
- `designation.designated_at`과 `revoked_at`은 각각 `PathEdge.valid_from`과 `valid_to`, `rule.rule_id`는 `PathEdge.rule_id`, `ingredient.canonical_id`는 `PathEdge.ingredient_id`에 대응한다. `designation.notice_no`와 `legal_rule_id`, `ingredient.condition_text`, `product.listed_at`도 유지한다. 공고 청크는 `notice`, 조문 청크는 `law_article` 출처로 전달한다.
- `BASED_ON`의 의미와 `CITES` 관계는 논의 중이다. 이 조회는 현재 스키마의 `BASED_ON`을 보여 주며 별도의 인용 관계를 가정하지 않는다. 실제 적재 노트북과 스키마에는 차이가 있어 DB 적용 전 대조가 필요하다.
- 제품의 개별 처분 근거 `RELATED_BASIS`와 `DISPOSED_UNDER`는 이 경로에 포함되지 않는다. 제품-성분 경로만으로 제품의 개별 처분 근거를 확정하지 않는다.
