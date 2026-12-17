# Aura 구조 데이터 적재 입력 manifest

기록일은 2026-12-16이다. 제품 카탈로그의 기준 후보는 2026-12-13 로컬 제품 원천 5,395행 전부다. Product의 차단 목록 등록일 `listed_at`은 식약처 I2715가 등록일로 정의한 `CRET_DTM`에서 가져온다. 성분 입력은 최신 main에서 승인된 4행을 사용한다. Aura 연결 및 쓰기 상태는 미확인이다.

## 원천 파일과 키

경로는 저장소 루트 기준이다. SHA-256은 개행과 CSV BOM을 포함한 파일 원본 바이트 기준이다. `shared/data/raw/` 입력은 로컬 Git 무시 경로에 있으므로 재실행할 때 같은 파일을 확보하고 해시를 비교한다.

| 경로 또는 Git 객체 | 기준일 | 행 또는 문서 수 | 키 / 고유 수 / 빈 키 수 | SHA-256 |
| --- | --- | ---: | --- | --- |
| `shared/data/raw/block/block_product_2026-12-13.json` | 2026-12-13 (파일명) | 5,395행 | `SELF_IMPORT_SEQ` / 5,395 / 0 | `f5240db3c88e877dbcde8cdd49ab54e66167dd1a33260709f299fd465e1d7b79` |
| `shared/data/raw/block/block_ingredient_2026-12-13.json` | 2026-12-13 (파일명) | 318행 | 원천 ID 필드 없음 / 0 / 318행에 원천 ID 없음 | `86f8fcc8e3e9fdfce49961129b725e1b1683787926a137b937da3dd470b27e1e` |
| `shared/data/processed/ingredient_id_map.csv` (현재 작업 트리의 이전 사본) | `first_snapshot=2026-12-13` | 318행 | `canonical_id` / 318 / 0, `source_id` / 0 / 318 | `33afdff4f44b323fa18e133b9a9e1738fbcaa591a7ebcd6dc4418d443645c27e` |
| `5ecd887567be99f4f4210492222fdad7f6b17849:shared/data/processed/ingredient_id_map.csv` (검토 시 최신 `origin/main`) | `first_snapshot=2026-12-13`, 승인 2026-12-16 | 318행 | `canonical_id` / 318 / 0, `source_id` / 0 / 318 | `c7b05ca9c09975945d5f36b1cc235b3dd79479e321809c9c6d6d95f0598322ef` |
| `shared/data/raw/law/articles.json` | `observed_at=2026-12-13` 전 행 | 10행 | `(law_key, article, lsiSeq, effective_from)` / 10 / 0, `lsiSeq` / 6 / 0 | `9e82693625ffa694dab39741bf6e0ea940e199adc69f65c5e6cdd78506a50c0a` |
| `shared/data/raw/law/act_285337_20261008.html` | `lsiSeq=285337`, 시행 2026-10-08 | HTML 1문서 | 문서 `lsiSeq` / 1 / 0, 조문 체계도 링크 키 / 59 / 0 | `e660ed7e6e672751c215ad1c4b83321b263cb4dd3f698c15e46ffb02bf804eb0` |
| `shared/data/raw/law/rule_290799_20260930.html` | `lsiSeq=290799`, 시행 2026-09-30 | HTML 1문서 | 문서 `lsiSeq` / 1 / 0, 조문 체계도 링크 키 / 72 / 0 | `9c34fca8e839f6e6ed3528948774447fafb432fdfd09a84d1e5796e01c054d1a` |

HTML의 조문 체계도 링크는 `joStmdPop(lsiSeq, 조 번호, 가지 번호)` 호출을 집계했다. 각 HTML의 정확한 수집일은 파일 내부에서 확인되지 않았다. 위의 시행일과 링크 수는 원천 문서 식별·대조에 사용한다. 같은 디렉터리의 `act.txt`와 `rule.txt`는 해당 법령의 전체 텍스트 대조 자료다.

## 제품 수와 등록일

- **건수.** 본안 PDF 1쪽에 2026-12-10 스냅샷 5,359건으로 기재되어 있고, 일정 PDF 11쪽에도 5,359건이 작업 목표로 기재되어 있다. 2026-12-13 JSON에는 5,395행이 있으며 `MFDS-PRD-{SELF_IMPORT_SEQ}`로 만들 수 있는 키도 5,395개다. 날짜 비교로 원인을 좁혀 보았을 때 12월 10일보다 늦은 `CRET_DTM`은 26행이고, 나머지는 5,369행으로 본안보다 10행 많다. 12월 10일 원천 파일·조회 조건·집계 규칙을 확보해야 36건 차이를 ID별로 재현할 수 있다. 5,395행을 기준 후보로 유지하며 수량 조정을 위한 제외 행은 0개다. [본안 PDF](<../../해외직구 반입차단 근거 추적 GraphRAG 기획서.pdf>), [일정 PDF](<../../업무분장_레포구조_개발일정.pdf>)
- **필드 의미.** 식약처 I2715 출력 명세는 `CRET_DTM`을 등록일, `STT_YMD`를 적용시작일, `LAST_UPDT_DTM`을 최종수정일로 정의한다. I2715의 등록일인 `CRET_DTM`을 계약의 `Product.listed_at`에 매핑한다. 노트북도 같은 필드를 사용한다. 이 매핑은 공식 API의 필드 정의를 근거로 한다. 개별 제품 행의 날짜를 식품안전나라 공개 목록 표시와 직접 대조한 결과는 없다. 로컬 원천에서 `CRET_DTM`과 `LAST_UPDT_DTM`은 각각 5,395행에 있고 `STT_YMD`는 5,394행에 있다. 두 값이 모두 존재하는 행 중 `CRET_DTM`과 `STT_YMD`가 다른 행은 40개다. 변환에서 `CRET_DTM`을 날짜로 파싱하고 각 Product에 값이 있는지 검사한다. R7은 이 등록일과 성분 지정일을 비교한다. [식약처 I2715 명세](https://www.foodsafetykorea.go.kr/api/newDatasetDetail.do?p_svcTypeCd=API_TYPE06&svc_nm=%ED%95%B4%EC%99%B8%EC%A7%81%EA%B5%AC+%EC%9C%84%ED%95%B4%EC%8B%9D%ED%92%88+%EC%B0%A8%EB%8B%A8%EC%A0%95%EB%B3%B4&svc_no=I2715), [식품안전나라 차단 목록](https://www.foodsafetykorea.go.kr/portal/fooddanger/foodDirectImportBlock.do), [그래프 계약](../../shared/contracts/graph_schema.md)
- **원천 누락 1행.** 제품 JSON의 129번째 레코드(배열 인덱스 128)는 `PLUM FLOWER UppeR ChambeR Teapills` (`SELF_IMPORT_SEQ=20260140`, `MFDS-PRD-20260140`)다. `STT_YMD`와 `INGR_NM_LST`는 빈 문자열이고 `CRET_DTM` 및 `LAST_UPDT_DTM`은 `20261123`이다. 이 행은 5,395행 범위에 유지하고 `listed_at`에는 원천 등록일인 `2026-11-23`을 사용한다. 적용시작일 누락은 별도로 기록한다. 원료 표기가 없으므로 이 행에서 `CONTAINS` 후보는 0개다.

## 성분 승인 및 제외 범위

작업 트리 CSV는 318행 모두 `PENDING`인 이전 사본이다. 승인 판정은 최신 main의 CSV Git blob `a3ea6e39685bd1d17d65a0ee598df1bbbbb80a2b`을 사용한다. PR #27의 병합 커밋 `614f2597f3fe203830f557cff1379267f71d85d1`에서 검수자가 공공데이터포털 15132686 재조회 결과를 기록하고 아래 네 행을 승인했다. 성분 원천 318행은 `Y` 316행과 `N` 2행이며, 원천 ID 필드가 없어 main CSV의 `source_id_status`는 전 행 `NO_ID_FIELD`다. 내부 ID는 기존 `canonical_id`를 유지한다. [PR #27](https://github.com/encore-ai-campus/mle-02-p3-team3/pull/27), [병합된 검수 작업표](https://github.com/encore-ai-campus/mle-02-p3-team3/blob/5ecd887567be99f4f4210492222fdad7f6b17849/docs/review/2026-12-15_ingredient_id_review_worklist.csv)

| 승인 ID | 성분 | 2026-12-13 JSON 순번 (1부터) | 상태 | 지정일 | 해제일 |
| --- | --- | ---: | --- | --- | --- |
| `ING-000092` | 라즈베리 케톤 / Raspberry Ketone | 36 | N | 2023-07-03 | 2024-04-15 |
| `ING-000163` | 석류씨 / Pomegranate Seed | 37 | N | 2023-07-03 | 2024-04-15 |
| `ING-000164` | 석류피 / Pomegranate bark | 158 | Y | 2023-07-03 | 없음 |
| `ING-000200` | 에보디아민 / Evodiamine | 5 | Y | 2026-02-05 | 없음 |

**제외 목록(양 끝 포함).** `ING-000001`~`ING-000091` 91행, `ING-000093`~`ING-000162` 70행, `ING-000165`~`ING-000199` 35행, `ING-000201`~`ING-000318` 118행이다. 합계 314행은 모두 `PENDING`이며 확정 Ingredient 노드와 확정 경로에서 제외한다. 승인된 해제 성분 두 행은 과거 `BLOCKED_BY` 및 `revoked_at`을 보존한다.

## 대표 제품 연결 후보

제품 원천 JSON의 266번째 레코드(배열 인덱스 265)는 `BLACKMARKET CUTS Pre Workout` (`SELF_IMPORT_SEQ=20269931`, `MFDS-PRD-20269931`)이며 `INGR_NM_LST` 값은 `Evodiamine, Agmatine`이다. 그중 `Evodiamine`은 성분 원천의 5번째 레코드와 영문 표기가 정확히 일치하며, 해당 성분의 승인 ID는 `ING-000200`이다.

제품 연결 작업표 100행에서 판정·검토자·근거가 입력된 행은 0개이며 승인 성분 네 ID에 대한 연결도 0개다. 이 연결은 `reviewed=false` 후보로 검수 자료에 남긴다. 검수자가 제품 행·원료 표기·성분 ID를 확인하고 결정과 근거를 기록한 뒤 확정 `CONTAINS`에 포함할 수 있다. 그 전에는 확정 입력과 `RetrievalResult.entities` 및 확정 `paths`에서 제외한다. [제품 연결 작업표](2026-12-15_product_ingredient_link_review_worklist.csv), [대표 경로 초안](../meetings/2026-12-14_샘플경로_스키마적재_초안.md)

## 법령 원천 인벤토리

아래 날짜는 `articles.json`의 원문 버전 시행일이다. #32에서 확인한 `2023-06-11`은 골든셋 경로의 해당 인용 본문에 적용한다. 각 조문 전문 또는 다른 인용의 시행일은 원천 버전과 해당 범위를 대조한다. [법령 시행일 검토 기록](https://github.com/encore-ai-campus/mle-02-p3-team3/blob/5ecd887567be99f4f4210492222fdad7f6b17849/docs/review/2026-12-16_aura-load-review-request.md)

| 법령 키 | `lsiSeq` | 원문 버전 시행일 | `articles.json` 조문 | 함께 보관된 HTML |
| --- | --- | --- | --- | --- |
| `IMPORT_ACT` | 285337 | 2026-10-08 | 제25조의3 | `act_285337_20261008.html` |
| `IMPORT_RULE` | 290799 | 2026-09-30 | 제44조의3, 제27조 | `rule_290799_20260930.html` |
| `NARCOTICS` | 279691 | 2026-11-12 | 제2조, 제5조의2 | — |
| `PHARM` | 286219 | 2026-11-12 | 제2조 | — |
| `FOOD_SANIT` | 285339 | 2026-10-08 | 제2조, 제7조 | — |
| `HEALTH_FOOD` | 285331 | 2026-10-08 | 제3조, 제15조 | — |

## 예상 입력 및 출력

아래 수량은 고정한 원천과 승인 범위에서 산정했다. 준비·검수를 통과한 입력의 목표 건수이며 Aura의 총 건수나 신규 생성 건수는 미확인이다.

| 적재 범위 | 대상 입력 | 예상 노드·관계 및 진행 조건 |
| --- | --- | --- |
| 제품 카탈로그 | 고유 원천 ID 5,395개 | `Product` 5,395개 목표, 카탈로그 단독 적재의 관계 0개. `CRET_DTM` 날짜 파싱 및 필수 필드 검증 후 사용 |
| 승인 성분과 지정·해제 이력 | 4개 승인 ID와 해당 지정·해제 사유 | `Ingredient` 4개, 지정 사건 4건에 대한 `BLOCKED_BY` 4개, 해제 사건 2건에 대한 `RELEASED_BY` 2개 목표. 각 관계는 정규화한 Rule 참조와 지정 이력 검증 후 사용 |
| 제품-성분 연결 | 대표 연결 후보 1개, 검수 완료 0개 | 현재 확정 `CONTAINS` 입력 0개. 대표 연결이 승인되면 pilot의 대상은 `Product` 1개, `Ingredient` 1개, `CONTAINS` 1개이며 카탈로그와 성분 범위에 포함되는 부분집합 |
| 법령 및 근거 | 조문 발췌 10행, 전체 HTML 2문서 | `Rule`, `Article`, `ArticleVersion`, `Chunk` 및 `BASED_ON`, `HAS_VERSION`, `EVIDENCED_BY` 출력 수 미산정. 인용 범위·버전·청크의 정규화와 시행규칙에서 상위법으로 이어지는 관계 결정 필요 |
