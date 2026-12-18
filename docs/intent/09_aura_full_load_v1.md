# 09 Aura 전체 적재 코드 v1 — 의도 확정서

확정일: 2026-12-17. 사용자 확인 완료("어 맞아"). 구현은 새 세션에서 시작한다.

## 목표 (Why)
팀 협의용 v1으로, `notebooks/project-a-review/09_graph_load.ipynb`에 Neo4j Aura 전체 적재 코드를 작성한다.
팀은 이 노트북으로 적재 범위와 미승인 항목을 협의한다. 이번 단계에서는 Aura에 접속하거나 쓰지 않는다.

## 적재 범위
| 종류 | 건수 |
|---|---|
| Product | 5,395 |
| Ingredient (PENDING 포함) | 318 |
| Rule | 5 |
| BLOCKED_BY / RELEASED_BY / CONTAINS | 318 / 2 / 0 |
| Article / ArticleVersion / HAS_VERSION | 10 / 10 / 10 |
| BASED_ON | 7 (계획 10, Rule ①-4, ①-6, ②-2가 없어 제외) |
| 한글 속성 | Article·ArticleVersion·Rule `title`, BASED_ON·HAS_VERSION·BLOCKED_BY·RELEASED_BY `label_ko` |

## 구조
1. 읽기 전용 점검 (현재 Aura 상태, 라벨, 제약)
2. 제품·성분(318)·Rule·관계 적재 (`run_load.main --include-pending`)
3. 조문 적재 (`law.build_law`, `law_load.load_law`, Rule 적재 후에만)
4. 한글 속성 (`BLOCKED_BY`, `RELEASED_BY` `label_ko`)
5. 적재 후 건수 확인 (읽기 전용)

## 게이트 (v1 기본값은 모두 닫힘)
- `TEAM_APPROVED=False`, `LAW_APPROVED=False`, `CONFIRM_HOST=""`
- 사람이 값을 바꿔야 쓰기 셀이 실행된다. 저장 전에 기본값으로 되돌린다.
- 조문 셀은 호출 전에 `CONFIRM_HOST == HOST`를 대조한다(`law_load`에는 호스트 검사가 없다).

## 고칠 것 (조사에서 확인된 불일치)
- 셀 0 설명(318 / Rule 5)과 셀 3, 10, 12(4 / Rule 3)가 서로 다르다. 318 기준으로 맞춘다.
- 셀 6의 허용 라벨이 `Product`, `Ingredient`, `Rule`뿐이다. 조문 게이트가 켜진 경우에만 `Article`, `ArticleVersion`을 허용한다.
- `_RULE_TITLE`이 모든 Rule에 적용되므로, 사전 점검에서 Rule 개수가 5 이하임을 확인한다.
- 노트북 첫 셀에 "팀 미승인 항목" 표(PENDING 318건, `LAW-...-ALL` 키, `title`/`label_ko`)를 적는다.

## 하지 않을 것 (Out of scope)
- (정정 2026-12-17) 원래는 Aura 쓰기를 하지 않기로 했으나, 사용자가 v1 예외를 지정해 실행했다. 아래 "현재 상태" 참고.
- `DETACH DELETE`, 전체 삭제, 비멱등 `CREATE`.
- `loader.py`, `transform.py`, 로컬 `08_local_load.ipynb` 수정.
- 04, 05 노트북을 Aura에 실행.
- 인증서 검증을 끄는 것. 연결 실패 시 certifi 사용은 팀 결정으로 둔다.
- 비밀값·URI 전체 출력(호스트만 출력).
- 12/18 로컬 E2E 성공을 Aura 적재 성공으로 보고하는 것.

## 완료 기준
- 09 노트북의 모든 코드 셀이 문법 검사를 통과한다.
- 로컬 변환 건수가 기대와 일치한다: Ingredient 318, Rule 5, Article 10, ArticleVersion 10, BASED_ON 10(계획).
- Aura 실행은 완료 기준에 포함하지 않는다.

## 미확인 (구현 전에 알아 둘 것)
- 현재 Aura 인스턴스의 상태, 용량, 백업 지점.
- 팀의 `include_pending`, 조문 키, `title`/`label_ko` 승인 여부(결정란이 비어 있다고 보고됨).
- 09 노트북이 편집기에 열려 있으면 저장 시 덮어써질 수 있다. 구현 전에 닫아 둔다.

## 팀 미승인 항목 (노트북에서 이동)
| 항목 | 상태 | 근거 |
|---|---|---|
| PENDING 성분 314건 적재 (`--include-pending`, 승인 4건 포함 총 318) | 2026-12-18 작업자 권한으로 임시 승인, 팀 협의 전 | `docs/superpowers/plans/2026-12-16-aura-full-load.md`와 `shared/contracts/graph_schema.md`는 PENDING 행을 확정 노드로 만들지 않는다고 적음. 협의에서 계약 수정 여부를 정해야 함 |
| 조문 키 `LAW-{law_key}-{조}-ALL` | 팀 결정 대기 | `shared/graph/law.py`, `docs/review/2026-12-16_aura-legal-path-decision.md` |
| `title`, `label_ko` 속성 | 계약에 없음(확장) | `shared/contracts/graph_schema.md` |
| 조문 시행일 | 현행 시행일 사용, 2023-06-11 발췌 버전 없음 | R4 보류 위험 |
| `BASED_ON` 7건 | 계획 10건 중 ①-4, ①-6, ②-2는 Rule이 없어 제외 | 성분 데이터에 쓰이지 않은 호 |
| Aura 용량·백업 지점 | 확인되지 않음 | |

## 현재 상태 (2026-12-17 기록)
- 사용자가 v1 예외를 지정해 Aura(호스트는 공개 저장소라 기재하지 않음, `.env`의 `NEO4J_URI` 참고)에 적재했다. 노트북이 아니라 스크립트로 실행했다(`run_load.main(--write --include-pending ...)` 후 `load_law`, `label_ko`).
- 입력: manifest `block-2026-12-13-all`(commit `5ecd887`), 제품 5,395, 성분 318(`ingredient_id_map.csv`: APPROVED 4, PENDING 314).
- 적재 직후와 이후 읽기 전용 조회 결과(둘 다 계획과 일치): Product 5,395 / Ingredient 318 / Rule 5 / Article 10 / ArticleVersion 10 / BLOCKED_BY 318 / RELEASED_BY 2 / HAS_VERSION 10 / BASED_ON 7 / CONTAINS 0.
- 이 기록 이전 문서(`docs/review/2026-12-17_E2E_계획_종합.md`, `2026-12-16_aura-load-dry-run.md`)의 "Aura 접속·적재 없음"은 적재 이전 상태다.
- 보존되지 않은 것: 실행 로그, 적재 전 백업 지점, Aura 용량 확인.
- **알려진 문제:** `Ingredient`에 검수 상태 속성이 없어서 Aura에서 APPROVED 4건과 PENDING 314건을 구분할 수 없다(`transform.py:44-54`).
- 09 노트북은 확인 전용으로 줄였다. 이전 버전은 scratchpad에 백업했다.

## 팀에 물을 결정 (재작성)
1. 승인 4건과 PENDING 314건이 구분 없이 Aura에 들어갔다. 어떻게 처리할까? (a) 검수 상태 속성으로 구분하고 검색에서 PENDING 제외 (b) PENDING 314건만 격리 또는 되돌림 (c) 현상 유지 후 사후 승인
2. 법령 계약: `BASED_ON` 의미, 조문 키 `LAW-{law_key}-{조}-ALL`, 시행일, `title`/`label_ko`, Rule 11개 중 5개만 존재하는 상태(누락 Rule 인용 3건은 건너뜀)를 어떻게 할까? 추천: 현 정의 유지, 누락 3건은 제외하고 manifest에 기록.
3. CONTAINS: 100행 검수 전에는 작업표에만 보존하고, Aura 적재는 스키마와 검색 필터가 정해진 뒤 별도 선택으로 할까?
