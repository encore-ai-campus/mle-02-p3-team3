# 그래프 스키마 v0 (초안)

> 상태: **그래프 전체는 v0 초안**. `Ingredient.canonical_id` 정책은 v1로 승인되어 별도 고정했으며, shared 계약 반영은 3인 승인 후 병합한다.
> 기준 문서: 본안 부록 B(고정 구간). 본안과 수정본이 다르면 본안을 따랐고, 차이는 맨 아래 표에 적었다.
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
| `canonical_id` | `ING-{6자리 순번}` (예: `ING-000001`), 프로젝트 내부 ID 대조표의 불변 키 | 프로젝트 내부 발급 |
| `name_ko`, `name_en` | 한글명, 영문명 | 15132686 |
| `category` | 분류코드 | 15132686 |
| `condition_text` | 조건부 성분의 예외 문구. 없으면 null (R3 판정 근거) | 15132686 |
| `in_block_list` | 반입차단 목록 성분 여부. 목록 밖으로 확인된 물질은 `false` | |
| `observed_at` | 수집일 | |

ID 발급 기준은 `shared/data/processed/ingredient_id_map.csv`다. 최초 스냅샷은 NFKC 정규화 및 공백 정리 후 한글명 오름차순으로 순번을 부여한다. 발급된 ID는 이후 스냅샷에서 재발급·재정렬하지 않고 새 ID만 추가한다. 이름 변경·중복·분할·병합 후보는 자동 연결하지 않고 검토 대기한다. 이 대조표의 행 검토와 shared 파일 3인 승인은 Aura 적재 전 완료한다.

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

### ArticleVersion (Expression: 시점별 조문·호 본문)
`version_id`(= `LAW-{법령ID}-{조문번호}-{항·호}-{시행일자}`), `effective_from`, `effective_to`(현행이면 null), `text`. Rule도 이 노드로 버전을 가진다(`HAS_VERSION`).

### Chunk (벡터 검색·인용 검증의 단위)
`doc_id`(= `DOC-{기관}-{문서 해시}-{청크 번호}`), `url`, `text`, `embedding`, `published_at`(원문 게시일), `observed_at`.

## 4. 관계 (9종)

| 관계 | 방향 | 속성 | 만드는 규칙 |
|---|---|---|---|
| `CONTAINS` | Product → Ingredient | `match_tier`(1~4), `reviewed`, `source_record_id` | 검출성분 문자열을 분해·매칭. `source_record_id`는 등록 행을 가리킴 |
| `ALIAS_OF` | Alias → Ingredient | | 정규화 표기 일치 |
| `BLOCKED_BY` | Ingredient → Rule | `designation_id`, `designated_at`, `revoked_at`, `notice_no`, `notice_doc_id` | 지정 사건 하나당 하나. `notice_doc_id`는 그 공고 원문 Chunk의 `doc_id` |
| `RELEASED_BY` | Ingredient → Rule | `designation_id` | 해제사유의 "제2항제N호". 같은 `designation_id`의 BLOCKED_BY와 짝 |
| `BASED_ON` | Rule → Article | `valid_from`, `valid_to`(선택) | 각 호 본문이 인용하는 상위 법 조문. 연혁에서 인용 조문이 바뀐 호가 확인되면 유효 기간을 채움 |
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

판정 경계(Gate 1): 지정일 **당일부터 지정**, 해제일 **당일부터 해제**. 조문·호 버전은 `effective_from <= query_as_of < effective_to`인 것을 고른다. 제도 시행일(제44조의3)은 2023-06-11이고, `shared/config.py`에 상수로 한 번만 둔다.

## 6. ID 형식과 `Evidence`(state 계약) 대응

| 대상 | ID 형식 | `Evidence.source` |
|---|---|---|
| 반입차단 성분 | `ING-{6자리 순번}` (내부 ID 대조표에서 발급) | `block_ingredient` |
| 차단 제품 | `MFDS-PRD-{SELF_IMPORT_SEQ}` | `block_product` |
| 조문 버전 | `LAW-{법령ID}-{조문번호}-{항·호}-{시행일자}` | `law_article` |
| 근거 청크 | `DOC-{기관}-{문서 해시}-{청크 번호}` | (아래 미결 4번) |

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
| 제도 이전 기준 | 2023-06-12 이전 등록 | 등록일 < 2023-06-11 |

## 9. 미결 사항 (12/14 킥오프 안건)

1. **제도 이전 경계일**: 본안은 `listed_at < 2023-06-11`, 수정본은 "2023-06-12 이전"이라 6/11 등록분 처리가 다르다. 본안 기준으로 가정했다. 골든셋 문항 작성 전에 확정 필요.
2. **BASED_ON 유효 기간**: 12/12 법제처 연혁 확인 결과에 달려 있다. 지금은 속성만 비워 두었다.
3. **우피유래 성분의 6호/7호 충돌(R6)**: 법은 제6호, 데이터는 제7호다. 제안: `BLOCKED_BY`에 법상 호를 가리키는 `legal_rule_id` 속성을 추가해 두 값을 모두 보존한다(추가만 허용 규칙에 맞음).
4. **`Evidence.source`에 공고 원문 청크 값이 없다**: 현재 계약의 Literal은 `block_ingredient / block_product / law_article / dur / raw_material`이다. 공고 Chunk는 어디에도 맞지 않고, `dur`는 이번 범위 밖이다. State v1 확정 전에 `notice`(가칭) 추가를 제안한다. (오너 3와 협의)
5. **Article(Work) 키**: Article의 안정적인 `work_id`와 `ArticleVersion.version_id` 산식, 조문/항·호 단위를 확정한 뒤 3절·6절·7절 및 적재 `MERGE`에 반영한다.
6. **목록 밖 물질의 ID와 범위**: 차단 성분 ID 정책과 원재료 레코드 ID를 혼합하지 않는다. I1020 실제 행별 코드 존재 여부와 이번 단계의 원재료 적재 필요성을 확인한다. 코드가 없으면 프로젝트 내부 ID 대조표를 검토하고, `in_block_list=false`는 완전성이 확인된 기준일 스냅샷에서 동일 물질을 대조한 경우에만 판정한다.
7. **벡터 차원**: 임베딩 모델 확정 후 7절의 `<DIM>`을 채운다.
