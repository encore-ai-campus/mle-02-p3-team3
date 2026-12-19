# Neo4j 데이터 적재 구조 조사

> 이 문서는 아래 조사 기준 절에 기록한 과거 `origin/main` 스냅샷을 보존한 보고서이며 현재 코드 현황표가 아닙니다. 갱신된 검색 모듈 상태는 [데이터·검색 현황](../sections/search.md)에서 확인하세요.

## 1. 한 줄 결론

`origin/main`에는 승인 범위의 변환기와 적재기(머지된 PR #33)가 있지만 실행 래퍼 `shared/graph/run_load.py`는 열린 PR #36 브랜치에만 있고, 제품·성분·규칙 및 지정/해제 이력까지만 적재하며 제품-성분 연결·조문·청크·벡터는 아직 적재하지 않는다 (`shared/graph/transform.py:5-6,267-377`; `shared/graph/loader.py:43-90,258-287`; PR #36 `shared/graph/run_load.py:25-35`).

## 조사 기준과 한계

- 네트워크 금지에 따라 `git fetch`를 하지 않았다. 로컬 `origin/main`은 `77716efe4d6efe54a2005d234dbbb2ef842070e9`, 체크아웃 `HEAD`는 `5ecd887567be99f4f4210492222fdad7f6b17849`이고 main은 origin/main보다 4커밋 뒤다 (`git status --short --branch`, `git rev-parse`, 실행 결과).
- 기준 본문은 로컬 `origin/main` 트리다. 적재 래퍼는 `origin/main`에 없으며, 로컬 PR #36 원격 추적 참조 `origin/shared/graph-load-script-20261217` (`90ebd3a`)에 있다. 드라이런은 그 브랜치의 기존 작업 트리(`/tmp/mle-02-p3-team3-load-script`, HEAD `e2abdbf`, origin 참조보다 1커밋 뒤)에서 실행했다. 이 작업 트리의 tracked status는 clean이었다.
- PR #31은 사용자가 제공한 열린 PR 상태로 표시한다. 검색 브랜치 참조 `origin/feat/search-node-20261216`은 로컬에 있지만 원격 상태를 새로 조회하지 않았다. 해당 브랜치의 `members/search/agent.py`는 로컬 파일 기반 검색을 구현하고, 그래프 조회 도구 파일은 설명 문자열만 담은 stub이다 (`members/search/agent.py:132-145,208-216`; `members/search/tools/hybrid_search.py:1`; `members/search/tools/multi_hop.py:1`). PR #36도 사용자 제공 기준 열린 PR이며 해당 분기의 실행 래퍼를 아래에 별도 표기한다.
- `.env` 및 `.env.*`는 열지 않았다. 두 노트북은 JSON 소스만 읽고 실행하지 않았다. 04번은 `MATCH (n) DETACH DELETE n`으로 전체 그래프를 지우고 `CREATE`를 쓰며, 05번은 Article/ArticleVersion/Chunk를 지운 뒤 다시 생성하고 Neo4j 드라이버를 연다. 둘 다 공유 Aura 적재 경로로 사용하지 않았다 (`notebooks/project-a-review/04_load_neo4j.ipynb` cell 4; `05_load_law.ipynb` cells 3-4).

## 2. 데이터 흐름

| 단계 | 입력 | 출력 | 파일:줄 |
|---|---|---|---|
| 원천 스냅샷 | 제품 JSON `block_product_2026-12-13.json`, 성분 JSON `block_ingredient_2026-12-13.json` | 적재 입력 원본 바이트 | PR #36 `shared/graph/run_load.py:28-32`; `origin/main`의 Git 트리에는 `shared/data/raw/.gitkeep`만 있고 이 JSON은 추적되지 않음 (`git ls-tree -r origin/main -- shared/data/raw`) |
| 검수/ID 매핑 | `ingredient_id_map.csv` (318행, manifest 기준) | canonical ID 및 `APPROVED`/`PENDING` 상태 | `shared/data/processed/ingredient_id_map.csv:1-12`; `shared/graph/transform.py:165-208` |
| 가공/검증/변환 | 제품·성분 JSON과 CSV 매핑 | 메모리 `LoadBundle`: Product, 승인 Ingredient, Rule, BLOCKED_BY, RELEASED_BY, 빈 CONTAINS, 감사 큐/제외/예외/manifest | PR #36 실행 입력 경로 `shared/graph/run_load.py:28-45`; `shared/graph/transform.py:267-377` |
| 데이터 검증 | `LoadBundle` | 키·승인 ID·참조 무결성 및 manifest 검증을 통과한 graph row들 또는 예외 중단 | `shared/graph/loader.py:107-249` |
| 적재기 | 검증된 bundle 및 caller 제공 driver | dry-run `LoadReport`; 쓰기면 제약 및 MERGE 배치 | `shared/graph/loader.py:43-90,258-287`; `shared/graph/load_report.py:6-11` |
| 실행 래퍼 (PR #36) | 위 3개 파일 경로, 선택적인 CLI 플래그, 쓰기 시 환경변수 | 기본 오프라인 계획 출력 또는 명시적 쓰기 실행 | PR #36 `shared/graph/run_load.py:25-45,85-126` |
| DB | 쓰기 모드에서만 driver 연결 | Product/Ingredient/Rule 및 BLOCKED_BY/RELEASED_BY | PR #36 `shared/graph/run_load.py:110-122`; `shared/graph/loader.py:258-287` |

확인한 범위에서는 raw 원본을 생성하거나 내려받는 별도 가공 모듈이 없고, 제품·성분 중간 가공 파일도 없다. `transform_snapshot`은 파일 바이트를 검증한 뒤 바로 bundle을 만든다 (`shared/graph/transform.py:345-377`). 따라서 원천 취득/정제 단계는 실행 래퍼 앞의 별도 수동/외부 단계로 보이나, 수행 방법은 이 조사 범위에서 확인되지 않았다.

## 3. 스키마 대비 적재 현황

스키마는 노드 7종과 관계 9종을 정의한다 (`shared/contracts/graph_schema.md:45-105`). 아래 '미적재'는 지금 확인한 승인 스냅샷 적재기 범위다.

| 노드·관계 | 지금 적재됨 | 담당 코드 | 비고 |
|---|---|---|---|
| Product | 예 | `shared/graph/transform.py:234-264`; `shared/graph/loader.py:43-60` | 등록 행별 제품 노드 |
| Ingredient | 예, 승인 4개 | `shared/graph/transform.py:267-304`; `shared/graph/loader.py:61-68` | PENDING 314개는 제외 |
| Alias | 아니오 | `shared/contracts/graph_schema.md:71-72`; loader의 지원 라벨 `shared/graph/run_load.py:34-35` (PR #36) | Alias 모델/쿼리 없음 |
| Rule | 예, 3개 | `shared/graph/transform.py:149-162,267-304`; `shared/graph/loader.py:70-75` | 입력 이력에서 실제 사용된 규칙만 생성 |
| Article | 아니오 | 스키마 `shared/contracts/graph_schema.md:82-83`; loader 지원 라벨 `shared/graph/run_load.py:34-35` (PR #36) | 법령 조문 Work 노드 적재 없음 |
| ArticleVersion | 아니오 | 스키마 `shared/contracts/graph_schema.md:85-86`; loader 지원 라벨 `shared/graph/run_load.py:34-35` (PR #36) | 버전/시행일 적재 없음 |
| Chunk | 아니오 | 스키마 `shared/contracts/graph_schema.md:88-89`; loader 지원 라벨 `shared/graph/run_load.py:34-35` (PR #36) | 원문 청크·임베딩 없음 |
| CONTAINS (Product→Ingredient) | 아니오, 0개 | `shared/graph/transform.py:105-106,256-264,323-338`; `shared/graph/loader.py:196-220` | 문자열에서 후보 ID를 찾아 감사 큐에만 저장하고 edge는 생성 안 함 |
| ALIAS_OF (Alias→Ingredient) | 아니오 | 스키마 `shared/contracts/graph_schema.md:71-72,95-96`; 적재 라벨/관계 목록 `shared/graph/run_load.py:34-35` (PR #36) | Alias 노드와 함께 미구현 |
| BLOCKED_BY (Ingredient→Rule) | 예, 4개 | `shared/graph/transform.py:211-231,291-304`; `shared/graph/loader.py:76-82` | 공고/법령 보강 속성 `notice_no`, `notice_doc_id`, `legal_rule_id`는 null |
| RELEASED_BY (Ingredient→Rule) | 예, 2개 | `shared/graph/transform.py:211-231,291-304`; `shared/graph/loader.py:84-90` | 해제 사건 두 건을 BLOCKED_BY와 designation_id로 짝지음 |
| BASED_ON (Rule→Article) | 아니오 | 스키마 `shared/contracts/graph_schema.md:99`; 적재 관계 목록 PR #36 `shared/graph/run_load.py:34-35` | 상위 법 조문 링크 미구현 |
| HAS_VERSION (Article/Rule→ArticleVersion) | 아니오 | 스키마 `shared/contracts/graph_schema.md:100`; 적재 관계 목록 PR #36 `shared/graph/run_load.py:34-35` | 조문 버전 미적재 |
| RELATED_BASIS (Product→ArticleVersion) | 아니오 | 스키마 `shared/contracts/graph_schema.md:101`; 적재 관계 목록 PR #36 `shared/graph/run_load.py:34-35` | 제품 개별 처분 근거 미적재 |
| DISPOSED_UNDER (Product→ArticleVersion) | 아니오 | 스키마 `shared/contracts/graph_schema.md:102`; 적재 관계 목록 PR #36 `shared/graph/run_load.py:34-35` | 검증된 처분 근거 미적재 |
| EVIDENCED_BY (ArticleVersion→Chunk) | 아니오 | 스키마 `shared/contracts/graph_schema.md:103`; 적재 관계 목록 PR #36 `shared/graph/run_load.py:34-35` | 원문 청크 연결 미적재 |

## 4. 안전장치

- **기본 dry-run:** PR #36 CLI는 `--write` 기본값이 false다. bundle을 검증한 다음 `load_bundle(None, ..., dry_run=True)`로 계획/감사 건수만 출력하고 반환한다 (`shared/graph/run_load.py:91-108`). loader도 `dry_run=True`를 기본으로 하며 즉시 반환한다 (`shared/graph/loader.py:258-275`).
- **쓰기 명시 및 목적지 확인:** 쓰기에는 `--write`가 필요하고, `NEO4J_URI` 호스트와 정확히 같은 `--confirm-host`가 요구된다. localhost/127.0.0.1/::1 외 호스트는 추가로 `--allow-remote`가 있어야 한다 (`shared/graph/run_load.py:3-6,56-65,91-95,110-119`).
- **환경변수:** 쓰기 URI는 `NEO4J_URI`, 인증은 `NEO4J_USERNAME`(기본 `neo4j`)과 `NEO4J_PASSWORD`(기본 빈 문자열)에서 읽는다. driver import도 쓰기 경로에서 지연 수행한다. dry-run 경로는 driver를 생성하지 않는다 (`shared/graph/run_load.py:68-73,102-119`). URI/자격증명 출력 여부는 코드상 출력 문구와 오류 경로를 확인했으며, 실행 중 비밀값을 읽거나 출력하지 않았다.
- **해시/승인 게이트:** 원본 세 파일 해시, 행 수, manifest 승인 ID를 검증한다. 해시 또는 행 수 불일치, 승인 ID 불일치는 `ValueError`로 중단되어 쓰기 전 bundle 생성 단계에서 실패한다 (`shared/graph/manifest.py:26-56,81-91`; `shared/graph/transform.py:345-377`; PR #36 래퍼 `shared/graph/run_load.py:102-114`).
- **멱등성 키:** Product는 `product_id`, Ingredient는 `canonical_id`, Rule은 `rule_id`로 `MERGE`; 관계는 `designation_id`로 `MERGE`한다. 같은 키 재실행은 기존 엔티티/관계를 재사용한다 (`shared/graph/loader.py:43-90`). 세 노드 키에는 UNIQUE constraint를 만든다 (같은 파일 `:43-47`).
- **배치 및 트랜잭션:** 기본 배치 크기는 500, 허용 범위 1–1000 (`shared/graph/loader.py:258-271`; PR #36 CLI 기본값 `shared/graph/run_load.py:95`). 각 batch는 `session.execute_write` 한 번으로 각각 커밋되고, 전체 snapshot을 감싸는 단일 트랜잭션은 아니다. 제약은 데이터 배치 전에 생성된다 (`shared/graph/loader.py:277-287`). 실패 후 같은 검증 bundle로 재시도하도록 모듈 설명에 적혀 있다 (`shared/graph/loader.py:1-4`).
- **제약된 payload:** loader는 bundle 타입/행 타입/관계 참조/승인 ID를 preflight하고, CONTAINS가 비어 있지 않으면 중단한다. snapshot_bytes가 아닌 canonical_jsonl manifest는 dry-run에만 허용하고 쓰기에서는 거부한다 (`shared/graph/loader.py:107-249`).

## 5. 승인 게이트, 날짜, 비어 있는 부분

### 성분 승인과 `CONTAINS`

- 318개 매핑 중 승인 ID는 manifest의 `ING-000092`, `ING-000163`, `ING-000164`, `ING-000200` 네 개다. 나머지 314개는 제외된다 (`shared/data/processed/graph_load_manifests/block-2026-12-13-v1.json:10-20`; `shared/graph/transform.py:271-286,328-340`).
- PENDING 매핑은 ID 매핑은 확인됐지만 검수 승인을 통과하지 못한 항목이므로 production Ingredient 노드/확정 edge 입력으로 보내지 않고 `exclusions` 감사 자료로 센다 (`shared/graph/transform.py:274-277,121-124`; 스키마 설명 `shared/contracts/graph_schema.md:39-41`).
- 제품의 `INGR_NM_LST`는 쉼표로 나누어 승인 Ingredient의 한글명/영문명과 정확히 일치하는 토큰의 후보 ID를 만든다. 원문과 후보는 `ReviewItem`으로 기록하지만 `CONTAINS`는 빈 tuple로 고정되어 있다 (`shared/graph/transform.py:84-90,256-264,323-338`). 제품-성분 연결은 매핑 승인과 별도의 검수가 필요하므로 CONTAINS가 0건이다 (`shared/contracts/graph_schema.md:39-41,95`).
- 스키마의 `CONTAINS.reviewed=false`는 후보 관계를 남길 경우 **제품-성분 연결 자체가 아직 검수되지 않았다**는 뜻이다. 이런 연결은 확정 엔티티/경로에 포함하지 않고 미확인 표기로 보내야 한다 (`shared/contracts/graph_schema.md:39-41,95,149`). 현재 loader는 edge 자체를 쓰지 않으므로 DB 안에 `reviewed=false` 관계가 생성되지는 않는다. 감사 큐의 `ReviewItem.reviewed=False`도 검토 대기라는 뜻이며, DB 관계 속성은 아니다 (`shared/graph/transform.py:84-90,105-106`).

### 날짜 필드

- Product의 `listed_at`은 원본 `CRET_DTM`(YYYYMMDD)에서 채운다 (`shared/graph/transform.py:234-255`). `STT_YMD`는 결측 예외 목록에 포함되고 형식 검증은 되지만 Product의 `listed_at`에 쓰이지 않는다 (`shared/graph/transform.py:243-248`). Product에는 `listed_at`, `observed_at` 등이 저장되고 `STT_YMD`나 `LAST_UPDT_DTM` 속성은 현재 Product 모델에 없다 (`shared/graph/transform.py:32-41`; loader `shared/graph/loader.py:53-59`).
- 조문 `ArticleVersion.effective_from`은 버전 조문/호가 실제 효력을 갖기 시작한 날짜다 (`shared/contracts/graph_schema.md:85-86,107-117`). PR #32의 로컬 main 커밋 `5ecd887`은 골든셋 4개 성분 경로에서 비교한 **인용 부분**에 `2023-06-11`을 쓰기로 기록한다. 이는 조문 전체의 시행일을 뜻하지 않으며, `ArticleVersion.text`도 실제 인용 부분 범위로 기록한다. 조문 전체 텍스트에 이 날짜를 적용하지 않는다. 마약류관리법 제5조의2 제1항과 시행규칙 제27조는 해당 골든셋 경로에 없으므로 제외하며, 추가 시 과거 버전을 별도 확인한다 (`git show 5ecd887`, 변경된 `docs/review/2026-12-16_aura-load-review-request.md`). 조문 적재기는 아직 없어 이 결정은 적재 데이터에 반영되지 않았다.

### 비어 있는 부분과 의존 관계

| 부분 | 존재/상태 | 근거 및 의존 관계 |
|---|---|---|
| Article/ArticleVersion/Chunk 적재기 | 지원되는 안전한 모듈 없음 | 스키마 노드 정의 (`shared/contracts/graph_schema.md:82-89`); 05번 노트북은 법령 API 결과를 JSON 파일로 저장하고 버전/청크를 만든 뒤 Neo4j에 직접 삭제·재생성하는 레거시 코드다 (`notebooks/project-a-review/05_load_law.ipynb` cells 1-4). 공유 Aura 적재에 사용하지 않음 |
| CONTAINS 적재기 | 없음 | 후보 토큰 생성은 있으나 edge payload는 빈 tuple (`shared/graph/transform.py:256-264,323-338`) |
| 그래프 조회 도구: `members/search/tools/hybrid_search.py`, `multi_hop.py` | 두 파일 존재, 둘 다 docstring만 있는 stub | 각 파일 1행; 검색 에이전트도 그래프 path/chunk를 반환하지 않음 (`members/search/agent.py:139-145,208-216`; PR #31 브랜치 코드) |
| 임베딩 적재기/생성기 | 없음 (파일명 기준 `origin/main` 트리에 embedding/vector 모듈 없음) | Chunk 스키마에는 `embedding` 필드가 있지만 벡터 차원은 확정 전으로 문서에 남아 있음 (`shared/contracts/graph_schema.md:88-89,172-175,207`) |

의존 순서는 승인된 CONTAINS 검수와 변환/적재 → Article/ArticleVersion 및 인용 날짜·출처 확정 후 적재 → Chunk 수집/분할 및 EVIDENCED_BY 연결 → 임베딩/벡터 인덱스 구성 → hybrid/multi-hop 그래프 조회 연결이다. 이는 스키마 경로(`shared/contracts/graph_schema.md:23-32,95-105`)와 현재 비어 있는 코드 경계에 따른 조사자의 정리다.

## 6. 확인 / 추정 / 확인하지 못함

### 확인한 것

- 로컬 `origin/main`의 코드/스키마/manifest와 PR #36, PR #31 로컬 참조를 읽었다. 파일 실행은 하지 않았다.
- 허용된 dry-run만 실행했다. 결과는 다음 절과 같다.
- origin/main에는 raw block JSON이 tracked되어 있지 않다 (`git ls-tree -r origin/main -- shared/data/raw` 결과: `.gitkeep`만). 반면 PR #36 작업 트리에서는 기본 경로의 파일을 읽어 dry-run이 성공했다.
- 현재 사용자 작업 트리의 `members/search/agent.py` 수정 및 `docs/review/` 미추적 파일 2개는 보존했다. 파일을 열거나 수정하지 않았다.

### 추정

- raw JSON은 외부 원천에서 별도로 받아 보관하는 스냅샷으로 보인다. 저장소에서 취득/갱신 절차를 확인하지 못했다.
- 스키마의 빠진 노드/관계는 후속 조문 변환기, CONTAINS 검수, 문서/임베딩 파이프라인의 작업 후보로 볼 수 있다. 구현 우선순위와 승인 시점은 별도 결정 사항이다.

### 확인하지 못함

- 금지된 네트워크 호출을 하지 않아 origin/main, PR #31, PR #36의 GitHub 최신 상태를 확인하지 못했다. 특히 `origin/main`은 로컬 체크아웃과 4커밋 차이가 있고 fetch되지 않았다.
- Neo4j 연결/실제 DB 상태, 공유 Aura에 적재된 데이터, 현재 대상 DB의 기존 건수는 확인하지 않았다.
- 두 노트북은 JSON 소스만 읽고 실행하지 않았다. 04번은 전체 노드·관계를 삭제한 뒤 `CREATE`로 제품/성분/규칙/별칭/관계를 넣는 코드가 있고 (`04_load_neo4j.ipynb` cell 4), 05번은 Article/ArticleVersion/Chunk 기존 데이터를 삭제하고 다시 생성하며 driver 연결을 한다 (`05_load_law.ipynb` cells 3-4). 이 동작들은 정적 소스 확인 결과이며 실행 결과가 아니다.

## 7. 실행한 명령과 결과

- `git status --short --branch && git rev-parse HEAD && git rev-parse origin/main && git log -1 --oneline --decorate origin/main && git branch -vv` — main은 origin/main보다 4커밋 뒤; 작업 트리에 `members/search/agent.py` 수정 및 미추적 문서 2개가 있음.
- `git ls-tree -r --name-only origin/main -- shared/data/raw shared/data/processed shared/graph shared/contracts notebooks/project-a-review members/search/tools tests/shared/graph` — 요청 파일과 두 노트북의 tracked 여부 확인. `origin/main`의 raw 디렉터리는 `.gitkeep`만 포함.
- `python -m shared.graph.run_load` (cwd `/tmp/mle-02-p3-team3-load-script`, PR #36 로컬 branch 작업 트리) — exit code 0. 출력:
  - `드라이런 (DB 연결 없음): {'Product': 5395, 'Ingredient': 4, 'Rule': 3, 'BLOCKED_BY': 4, 'RELEASED_BY': 2, 'CONTAINS': 0}`
  - `감사 전용(적재 안 함): {'exclusions': 314, 'review_queue': 5394, 'exceptions': 12}`
- `git rev-parse HEAD` (조사 대상 저장소 체크아웃의 끝 기준) — `5ecd887567be99f4f4210492222fdad7f6b17849`
