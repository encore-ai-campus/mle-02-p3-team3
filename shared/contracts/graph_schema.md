# 그래프 스키마 v0.1 (12/14 확정 사항 반영)

> 상태: **12/14 확정 사항 반영 (오너 2 작성)**. 남은 미결 사항(9절)은 12/15 CP1에서 닫는다.
> 기준: **그래프 구조**(Article/ArticleVersion 등)는 본안 부록 B를 따르고, **판정 규칙 R1–R7과 State 계약**은 main에 병합된 `shared/contracts/schemas.py`를 따른다. 둘의 이름 차이는 6절의 매핑표에 적었다.
> 변경 규칙: shared 파일이므로 3인 승인. 속성·라벨은 **추가만** 허용, 삭제·이름 변경은 CP 미팅에서만.

## 1. 한눈에 보기

```mermaid
flowchart LR
    AL([Alias]) -- ALIAS_OF --> IN
    P([Product]) -- CONTAINS --> IN([Ingredient])
    IN -- BLOCKED_BY --> R([Rule])
    IN -- RELEASED_BY --> R
    R -- BASED_ON --> A([Article])
    R -- HAS_VERSION --> AV([ArticleVersion])
    A -- HAS_VERSION --> AV
    AV -- EVIDENCED_BY --> C([Chunk])
    P -. RELATED_BASIS / DISPOSED_UNDER .-> AV
    IN -. "BLOCKED_BY.notice_doc_id (속성으로 참조)" .-> C
```

답변 경로 (최대 4홉):
`Product → CONTAINS → Ingredient → BLOCKED_BY → Rule → BASED_ON → Article → HAS_VERSION → ArticleVersion → EVIDENCED_BY → Chunk`

세 층으로 나눠 저장하고, **제품 질문의 확정 답변은 ①②까지만** 한다. ③은 확인된 경우에만 말한다.

| 층 | 내용 | 그래프 |
|---|---|---|
| ① 제품 목록 | 제품이 차단 목록에 올랐다 | Product, CONTAINS |
| ② 성분 지정 근거 | 성분이 어느 호·상위 법 때문에 막혔다 | Ingredient, BLOCKED_BY, Rule, BASED_ON, Article(Version), Chunk |
| ③ 개별 처분 근거 | 그 제품을 직접 다룬 공식 자료 | RELATED_BASIS, DISPOSED_UNDER |

## 2. 핵심 원칙 (모든 에이전트가 지킬 것)

1. **기준일로 거르지 않고 이력을 전부 돌려준다.** 거르면 "지정 전", "해제됨", "근거 없음"이 모두 빈 결과가 되어 Gate 1이 R2와 R4를 구분할 수 없다. 기준일 판정은 Gate 1(코드)이 한다.
2. **지정 사건 하나 = `BLOCKED_BY` 관계 하나.** 같은 성분이 지정→해제→재지정되면 관계가 여러 개다. 해제는 `designation_id`로 짝짓는다.
3. **제품은 등록 행 단위**다. 성분이 바뀌어 재등록된 제품은 행마다 따로 둔다. 서로 다른 행을 같은 제품으로 묶는 것은 제조사·제품명을 검수해 확인한 경우만.
4. **검수되지 않은 후보 연결은 확정하지 않는다.** `CONTAINS.reviewed=false`는 Gate 1에서 미확인(R1)으로 취급한다.
   - **전달 방법**: State 계약에는 `reviewed` 칸이 없다. 검색 에이전트는 `reviewed=false`인 연결의 성분을 `RetrievalResult.entities`와 `paths`에 **넣지 않고** 그 표기를 `unmatched_mentions`에 넣는다. 검증은 `entities`가 비었거나 `unmatched_mentions`가 있으면 R1로 보류하며, `entities`에 있는 성분은 확인된 연결로 보고 답변한다.
   - `ingredient_id_map.csv`에서 검수 상태가 `PENDING`인 매핑은 production Ingredient 노드와 확정 경로에 적재하지 않는다. 성분 매핑이 검수된 뒤에도 제품-성분 연결 검수가 별도로 끝나지 않았다면 해당 `CONTAINS`는 `reviewed=false`로만 보존한다.
5. 지정 상태(차단/해제)는 Ingredient에 저장하지 않는다. 이력으로 계산한다.
6. 모든 근거는 아래 ID로 인용하고, 검색되지 않은 ID는 인용할 수 없다(R5).

## 3. 노드 (7종)

날짜는 모두 Neo4j `date` 타입. 모든 원자료 노드에는 `observed_at`(우리가 수집한 날)을 둔다.

### Product
| 속성 | 뜻 | 출처 |
|---|---|---|
| `product_id` | `MFDS-PRD-{SELF_IMPORT_SEQ}` (등록 행 단위, 유일) | I2715 |
| `name`, `maker`, `country` | 제품명, 제조사, 제조국 | I2715 |
| `listed_at` | 이 등록 행의 차단 목록 등록일 | I2715 |
| `evidence_status` | `UNKNOWN`(기본) / `CANDIDATE` / `VERIFIED` / `CONFLICT`. RELATED_BASIS·DISPOSED_UNDER에서 계산 | 파생 |
| `observed_at` | 수집일 | |

### Ingredient
| 속성 | 뜻 | 출처 |
|---|---|---|
| `canonical_id` | `ING-{6자리 순번}` 형식의 내부 고정 ID (유일, 재번호화·재사용 금지) | `ingredient_id_map.csv` |
| `source_system` | ID 대조에 사용한 원천 스냅샷 | `ingredient_id_map.csv` |
| `source_id` | 원천이 발급한 ID. 확인한 원천에 ID 필드가 없으면 비움 | 원천 |
| `source_id_status` | `HAS_ID` / `NO_ID_FIELD` / `NOT_CHECKED`; 검수 상태와 별도 | 원천 스냅샷 확인 |
| `name_ko`, `name_en` | 한글명, 영문명 | 15132686 |
| `category` | 분류코드 | 15132686 |
| `condition_text` | 조건부 성분의 예외 문구. 없으면 null (R3 판정 근거) | 15132686 |
| `in_block_list` | 반입차단 목록 성분 여부. 목록 밖으로 확인된 물질은 `false` | |
| `observed_at` | 수집일 | |

### Alias
`norm_name`(NFKC·소문자·기호 제거 후 키), `raw_name`, `source`(`other_name` / `I1020` / `review_queue`), `reviewed`(bool). 불용어("껍질", "m1" 등)는 적재하지 않는다.

### Rule (시행규칙 제44조의3의 호 단위, 11개)
| 속성 | 예 |
|---|---|
| `rule_id` | `44조의3①-2` (제1항 제2호), `44조의3②-1` (제2항 제1호) |
| `paragraph` | 1 또는 2 |
| `item` | 호 번호 |
| `kind` | `지정`(제1항 1~7호) / `해제`(제2항 1~4호) |

### Article (Work: 상위 법 조문 자체)
`law_id`, `article_no`, `item_no`(항·호, 없으면 null). 대상 예: 마약류관리법 제2조, 약사법 제2조, 식품위생법 제7조, 건기식법 제15조, 관세법 제237조(안내용), 시행규칙 제49조의5. 출처: 법제처 Open API.
`work_id`(= `LAW-{법령ID}-{조문번호}-ALL`)로 식별한다. **v1의 Article은 조 전체만 가리키며** `item_no`는 null이고, `ALL`은 "항·호 없는 조 전체"를 뜻한다. 항·호 단위 노드는 아직 정의하지 않았다(9절 미결 8).

### ArticleVersion (Expression: 시점별 조문·호 본문)
`version_id`(= `{work_id}-{시행일자}`. v1은 `LAW-{법령ID}-{조문번호}-ALL-{시행일자}`), `effective_from`, `effective_to`(현행이면 null), `text`. Rule도 이 노드로 버전을 가진다(`HAS_VERSION`). 시행일은 **법적 시행일**이며, 수집일이나 "이 문구가 이때부터 같음을 확인한" 날짜가 아니다. 조회·검증 코드는 ID 문자열을 분해하지 않고 `law_id`, `article_no`, `item_no` 속성을 쓴다.

### Chunk (벡터 검색·인용 검증의 단위)
`doc_id`(= `DOC-{기관}-{문서 해시}-{청크 번호}`), `url`, `text`, `embedding`, `published_at`(원문 게시일), `observed_at`.

**청크 종류와 성분 레코드 청크 (제안, 미결 10).** 지금까지 `Chunk`는 조문·공고 원문만 가리켰다. 벡터 검색이 성분 지정 사유도 찾을 수 있도록 성분 레코드(한글명·영문명·기타명칭·지정사유·공고번호·지정일·해제일을 한 문단으로 펼친 것)를 `source="block_ingredient"` 청크로 둔다. 이 청크는 **관계를 만들지 않고** `Chunk.ingredient_id`(= `Ingredient.canonical_id`) 속성으로만 가리킨다. 속성 하나를 더하는 것이고 기존 청크에는 영향이 없다. 청크가 그래프 경로 없이 단독으로 나온 경우 차단 여부를 확정하지 않는 원칙(2절)은 그대로다.

## 4. 관계 (9종)

| 관계 | 방향 | 속성 | 만드는 규칙 |
|---|---|---|---|
| `CONTAINS` | Product → Ingredient | `match_tier`(1~4), `reviewed`, `source_record_id` | 검출성분 문자열을 분해·매칭. `source_record_id`는 등록 행을 가리킴 |
| `ALIAS_OF` | Alias → Ingredient | | 정규화 표기 일치 |
| `BLOCKED_BY` | Ingredient → Rule | `designation_id`, `designated_at`, `revoked_at`, `notice_no`, `notice_doc_id`, `legal_rule_id` | 지정 사건 하나당 하나. `notice_doc_id`는 그 공고 원문 Chunk의 `doc_id`. `legal_rule_id`는 법령상의 호가 데이터의 호와 다를 때만 채운다(없으면 null). 출처가 다르면 **두 값을 모두 보존**한다 |
| `RELEASED_BY` | Ingredient → Rule | `designation_id` | 해제사유의 "제2항제N호". 같은 `designation_id`의 BLOCKED_BY와 짝 |
| `BASED_ON` | Rule → Article | (없음) | 각 호 본문이 인용하는 상위 법 조문. 시점별 본문은 ArticleVersion이 담당하므로 유효 기간 속성은 **지금은 두지 않는다**(12/14 결정) |
| `HAS_VERSION` | Article, Rule → ArticleVersion | | 시행일별 조문·호 본문 |
| `RELATED_BASIS` | Product → ArticleVersion | `evidence_doc_id`(필수) | 개별 처분 근거 CANDIDATE |
| `DISPOSED_UNDER` | Product → ArticleVersion | `evidence_doc_id`(필수) | 개별 처분 근거 VERIFIED |
| `EVIDENCED_BY` | ArticleVersion → Chunk | | 조문 원문 청크 |

공고 원문은 `EVIDENCED_BY`가 아니라 `BLOCKED_BY.notice_doc_id`로 연결한다. 다른 성분의 공고가 섞이지 않게 하기 위해서다. Retriever는 공고 청크와 조문 청크를 모두 `evidence_ids`에 넣는다.

## 5. 시간 필드

| 필드 | 뜻 | 위치 |
|---|---|---|
| `effective_from` / `effective_to` | 조문·호 버전의 시행 기간 | ArticleVersion |
| `designated_at` | 성분 지정일 | BLOCKED_BY |
| `revoked_at` | 성분 지정해제일 (미해제면 null) | BLOCKED_BY |
| `listed_at` | 차단 제품 목록 등록일 | Product |
| `observed_at` | 수집일 (`data_as_of`의 원천) | 모든 원자료 노드 |

판정 경계(Gate 1): 머지된 검증 구현(`members/verify/tools/timeline.py`)을 따른다. 지정 중 = `designated_at <= 기준일 AND (revoked_at IS NULL OR revoked_at >= 기준일)`, 즉 지정일 **당일부터 지정**, 해제일 **당일까지 지정 중이고 다음 날부터 해제**다. Cypher 템플릿도 같은 식을 쓴다. 조문·호 버전은 `effective_from <= query_as_of < effective_to`인 것을 고른다. **R7(제도 이전)은 `Product.listed_at < BLOCKED_BY.designated_at`로 판정한다**(계약·검증 구현 기준). 경계일 상수(2023-06-11)는 판정에 쓰지 않는다.

## 6. ID 형식과 `Evidence`(state 계약) 대응

| 대상 | ID 형식 | `Evidence.source` |
|---|---|---|
| 반입차단 성분 | `ING-{6자리 순번}` | `block_ingredient` |
| 차단 제품 | `MFDS-PRD-{SELF_IMPORT_SEQ}` | `block_product` |
| 조문(Work) | `LAW-{법령ID}-{조문번호}-ALL` (v1은 조 전체만) | - |
| 조문 버전 | `LAW-{법령ID}-{조문번호}-{항·호}-{시행일자}` (v1은 `{항·호}` 자리에 `ALL`) | `law_article` |
| 근거 청크 (공고 원문, `BLOCKED_BY.notice_doc_id`가 가리킴) | `DOC-{기관}-{문서 해시}-{청크 번호}` | `notice` (12/14 병합) |
| 근거 청크 (조문 원문, `EVIDENCED_BY`가 가리킴) | `DOC-{기관}-{문서 해시}-{청크 번호}` | `law_article` |

### 그래프 속성 ↔ State 계약 매핑

State 계약(`PathEdge`, `EvidencePath`)은 수정본 용어를 쓰고, 그래프는 본안 용어를 쓴다. 이름은 달라도 같은 값이며, 검색 에이전트가 Cypher 결과를 계약 필드에 담을 때 아래대로 옮긴다.

| 계약 필드 | 그래프 속성 |
|---|---|
| `PathEdge.valid_from` | `BLOCKED_BY.designated_at` |
| `PathEdge.valid_to` | `BLOCKED_BY.revoked_at` (미해제면 null) |
| `PathEdge.relation` | 관계 유형 (`BLOCKED_BY` / `RELEASED_BY`) |
| `PathEdge.ingredient_id` | `Ingredient.canonical_id` |
| `PathEdge.rule_id` | `Rule.rule_id` |
| `PathEdge.notice_no` | `BLOCKED_BY.notice_no` |
| `PathEdge.legal_rule_id` | `BLOCKED_BY.legal_rule_id` |
| `PathEdge.notice_doc_id` | `BLOCKED_BY.notice_doc_id` (그 지정 사건의 공고 원문 `Chunk.doc_id`) |
| `EvidencePath.condition_text` | `Ingredient.condition_text` |
| `EvidencePath.product_registered_at` | `Product.listed_at` |
| `Evidence.effective_date` / `effective_to` | `ArticleVersion.effective_from` / `effective_to`. 시행 기간은 `effective_from <= 기준일 < effective_to`(종료일 미포함)이고 `effective_to`가 null이면 현행 |
| `Evidence.retrieved_at` | `observed_at` |
| `Evidence.node_id` | 노드의 ID 속성 (위 ID 형식) |
| `GraphState.as_of` | `query_as_of`(질문의 기준일). 계약에는 `data_as_of`가 없다. 180일 자료 기준일 경고는 `source_updated_at`으로 판정한다 |
| `RetrievalResult.entities` / `unmatched_mentions` | `CONTAINS.reviewed=true`인 성분 → `entities`. `reviewed=false`이거나 매칭 실패한 표기 → `unmatched_mentions` (2절 원칙 4) |
| `Evidence.source_updated_at` | 원천의 최종 갱신일. 후보: 제품은 I2715 `LAST_UPDT_DTM`, 법·공고 청크는 `Chunk.published_at`. 성분 목록(15132686)에는 갱신일 필드가 없다. 모르면 null로 두며, null이면 경고하지 않는다 (9절 미결 5) |
| `Interpretation.question_type` | 그래프에 대응 없음. 질문 해석 결과(`status`/`basis`/`law`/`unclear`)로 Supervisor가 검색 방식을 고를 때 참고 |
| `RetrievalResult.search_mode` / `fallback_used` | 그래프에 대응 없음. 이 결과를 만든 검색 방식(`graph`/`vector`/`hybrid`)과 fallback 여부 |
| `GraphState.decisions` | 그래프에 대응 없음. Supervisor가 결정 지점마다 고른 행동(`Decision`)을 쌓는 기록 |
| `Claim.quote` | `Chunk.text` 안의 구절. `kind="explanation"` 주장이 인용한 청크 원문에 실제로 있어야 한다 |

#### 검색 에이전트가 지킬 전달 규칙 (검증 구현 기준)

- **해제된 성분도 `BLOCKED_BY` 엣지로 보낸다.** `valid_to`에 `revoked_at`을 채운다. 검증은 `RELEASED_BY` 엣지를 쓰지 않고 `BLOCKED_BY`의 `valid_from`·`valid_to`로 기준일 상태를 계산한다.
- **`valid_from`(지정일)은 항상 채운다.** 비어 있으면 기준일 상태를 정할 수 없어 R4로 보류한다.
- **이력을 전부 보낸다**(2절 원칙 1). 재지정된 성분은 `BLOCKED_BY`를 여러 개 보낸다. R7은 그 성분의 **가장 이른** 지정일과 비교한다.
- **공고 원문 청크는 `chunks`에 `source="notice"`로 넣고, 엣지의 `notice_doc_id`에 그 청크 ID를 채운다.** 검증은 답변이 인용한 공고가 그 성분 경로의 `notice_doc_id`와 같은지 대조해 다른 성분의 공고를 인용하면 R5로 본다. `notice_doc_id`가 비어 있으면 대조하지 않는다.
- **기준일에 적용되는 조문 버전만 경로(`node_ids`)에 넣는다**(Cypher의 `*_version_applies = true`). 기준일 이후에 시작하는 버전이나 이미 종료된 버전이 경로에 있으면 검증이 R4로 보류한다. 버전의 `effective_to`는 `Evidence.effective_to`에 함께 담는다.
- **`rule_id`와 `legal_rule_id`는 같은 표기를 쓴다**(`44조의3①-2`, "제" 없음). 검증의 R6가 두 문자열이 다르면 출처 충돌로 보기 때문에 표기가 갈리면 같은 호가 보류된다.

## 7. 제약·인덱스 (적재 스크립트 시작 시 실행)

```cypher
CREATE CONSTRAINT product_id    IF NOT EXISTS FOR (n:Product)        REQUIRE n.product_id IS UNIQUE;
CREATE CONSTRAINT ingredient_id IF NOT EXISTS FOR (n:Ingredient)     REQUIRE n.canonical_id IS UNIQUE;
CREATE CONSTRAINT rule_id       IF NOT EXISTS FOR (n:Rule)           REQUIRE n.rule_id IS UNIQUE;
CREATE CONSTRAINT version_id    IF NOT EXISTS FOR (n:ArticleVersion) REQUIRE n.version_id IS UNIQUE;
CREATE CONSTRAINT chunk_doc_id  IF NOT EXISTS FOR (n:Chunk)          REQUIRE n.doc_id IS UNIQUE;

CREATE INDEX alias_norm_name IF NOT EXISTS FOR (n:Alias) ON (n.norm_name);

// 벡터 인덱스: 임베딩 모델 확정 후 <DIM>을 채운다 (shared/llm.py 기준)
CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS
FOR (n:Chunk) ON (n.embedding)
OPTIONS {indexConfig: {`vector.dimensions`: <DIM>, `vector.similarity_function`: 'cosine'}};
```

## 8. 본안과 수정본의 차이 (이 문서는 본안을 따름)

| 항목 | 수정본 (12/10) | 본안 (12/11, 고정) |
|---|---|---|
| 지정 기간 | `BLOCKED_BY.valid_from / valid_to` | `designated_at / revoked_at` + `designation_id` |
| 조문 버전 | Article에 `effective_date`, 시행일마다 별도 노드 | Article(Work)과 ArticleVersion(Expression) 분리 |
| 원문 연결 | `Rule -[EVIDENCED_BY]-> Chunk` | `ArticleVersion -[EVIDENCED_BY]-> Chunk` + 공고는 `notice_doc_id` |
| 개별 처분 근거 | 없음 | `RELATED_BASIS`, `DISPOSED_UNDER`, `Product.evidence_status` |
| 개정 관계 | `AMENDED_BY` | 없음 (ArticleVersion 기간으로 대체) |
| DUR | `DrugIngredient`, `SAME_AS` | 이번 범위 제외 |
| 제도 이전 기준 | 2023-06-12 이전 등록 | 등록일 < 2023-06-11 (**12/14: 판정에는 쓰지 않음, 계약의 "등록일 < 성분 지정일"을 따름**) |

## 9. 확정 사항과 미결 사항

### 확정 (12/14)

| # | 결정 | 반영 위치 |
|---|---|---|
| 1 | **R7 정의**: `Product.listed_at < BLOCKED_BY.designated_at`(머지된 계약·검증 구현 기준). 6/11 대 6/12 경계는 코드에 고정하지 않음(현재 데이터에서 6/11 등록 0건) | 5절, 8절 |
| 1-1 | **해제일 당일**: 당일까지 지정 중, 다음 날부터 해제 (`revoked_at >= 기준일`). Gate 1과 Cypher 템플릿이 같은 식을 씀 | 5절 |
| 2 | **`BASED_ON`에 유효 기간 속성을 두지 않는다** (지금은). 시점별 본문은 ArticleVersion이 담당. 연혁에서 근거 조문 변경이 확인되면 속성 추가로 대응 | 4절 |
| 3 | **출처끼리 호가 다르면 둘 다 보존**한다. `BLOCKED_BY.legal_rule_id`에 법상 호를 담고 데이터의 호는 `Rule` 연결로 유지. 계약의 `PathEdge.legal_rule_id`와 대응 | 4절, 6절 |
| 4 | **`Evidence.source`에 `notice` 추가** (공고 원문 청크). `shared/state-v1`로 이미 병합됨 | 6절 |
| 5 | **조문 구조는 Article + ArticleVersion** | 1~4절 |
| 6 | **Article(Work) 키는 `LAW-{법령ID}-{조문번호}-ALL`**(12/17, PR #43). v1은 조 전체만 다루며 `item_no`는 null. `version_id`는 `{work_id}-{시행일자}`이고 날짜는 법적 시행일. 테스트 픽스처 ID(`LAW-S01-0002-00-...`)와 12/14~15 회의 문서의 청크 ID는 이 계약의 ID가 아니다 | 4절, 6절 |

### 미결

1. ~~**Article(Work) 키**~~ → 확정 6번으로 이동(12/17). 번호는 다른 문서가 인용하므로 유지한다.
2. **목록 밖 물질의 ID**: Ingredient 내부 ID는 `ING-{6자리 순번}`을 사용한다. I1020 등 목록 밖 물질(`in_block_list=false`)을 ID 대조표에 추가할 때의 검수·출처 추적 절차를 적재 담당(오너 1)과 협의.
3. **벡터 차원**: 임베딩 모델 확정 후 7절의 `<DIM>`을 채운다. 12/15 벡터 저장소 확정 전에 결정.
4. **R7의 결과 상태**: 지금 구현은 R7이 걸리면 HOLD다. 본안은 "현재 기준만 안내하는 답변"에 가깝다. 상태를 정해야 한다(`members/verify/STATUS.md` 참고). 골든셋 기대값과 함께 확정.
5. **원천 갱신일 저장 위치**: 180일 자료 기준일 경고는 `Evidence.source_updated_at`(원천 자료의 최종 갱신일, 예: I2715의 `LAST_UPDT_DTM`)을 쓴다. 그래프에는 `observed_at`(우리가 받은 날)만 있어서 `Product`(필요하면 `Ingredient`)에 `source_updated_at` 속성을 추가할지 정해야 한다. 속성 추가라 호환된다.
6. **호(Rule) 노드의 `Evidence.source`와 ID**: 6절 ID 표에 Rule 행이 없다. 어떤 `source` 값을 쓸지 정해야 한다. 규칙 ID 표기는 `44조의3①-2`("제" 없음)로 통일했고(12/15, PR #18) 검증 쪽 fixture도 맞췄다.
7. **`match_tier` 4단계(퍼지 매칭)를 R1로 볼지**: 검증은 `match_tier` 값을 보지 않는다. 4단계 연결을 확정 근거로 쓸지 정한다.
8. **항·호 범위 속성**: Article이 항·호 단위까지 가리킬 때 `paragraph_no`와 `item_no`를 나눌지, 키의 `ALL` 자리 표기(예: `①-0`)와 속성을 어떻게 맞출지. v1은 조 전체만이라 필요해질 때 정한다.
9. **같은 본문, 다른 시행일**: 같은 키·같은 버전에 다른 본문이 오면 적재를 보류한다(12/16 결정안). 서로 다른 시행일에 같은 본문이 오는 경우를 별도 법적 버전으로 유지할지.
10. **성분 레코드 청크와 청크 종류**(12/19 제안, `docs/review/2026-12-19_구조_전수검토와_전환_제안.md` 5.5절): 성분 레코드를 `source="block_ingredient"` 청크로 두고 `Chunk.ingredient_id` 속성으로 가리키는 안. `kind`를 따로 두지 않고 `Evidence.source`를 그대로 쓴다. 임베딩 모델·차원(미결 3)과 함께 정한다.
