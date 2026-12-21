# 원본 데이터 안내

## 2026-12-13 스냅샷

원천 파일(`shared/data/raw/`)은 저장소에 올리지 않습니다. 아래 건수와 해시로 같은 파일인지 확인합니다.
수집일은 파일 이름과 조문의 `observed_at` 기준 2026-12-13입니다.

| 파일 | 건수 | SHA-256 |
| --- | --- | --- |
| `shared/data/raw/block/block_ingredient_2026-12-13.json` | 성분 318 | `86f8fcc8e3e9fdfce49961129b725e1b1683787926a137b937da3dd470b27e1e` |
| `shared/data/raw/block/block_product_2026-12-13.json` | 제품 5,395 | `f5240db3c88e877dbcde8cdd49ab54e66167dd1a33260709f299fd465e1d7b79` |
| `shared/data/raw/block/2026.08.27_해외직구+반입차단+원료+목록.xls` | - | `9e94e266cb5bd69fdf5991205a548d29d10deccd7d3a164d5bf7baa6112899ed` |
| `shared/data/raw/law/articles.json` | 조문 10 | `9e82693625ffa694dab39741bf6e0ea940e199adc69f65c5e6cdd78506a50c0a` |
| `shared/data/raw/law/act_285337_20261008.html` | 2026-10-08 시행본 | `e660ed7e6e672751c215ad1c4b83321b263cb4dd3f698c15e46ffb02bf804eb0` |
| `shared/data/raw/law/rule_290799_20260930.html` | 2026-09-30 시행본 | `9c34fca8e839f6e6ed3528948774447fafb432fdfd09a84d1e5796e01c054d1a` |
| `shared/data/processed/ingredient_id_map.csv` | 318행 | `d995423449465d295dc4005d2086a27b642422688cd9d06ff78e3648a524cd1e` |

`rule.txt`와 `act.txt`는 위 HTML의 텍스트본입니다.

## Aura 적재 상태 (2026-12-21 읽기 전용 조회)

| 항목 | 건수 |
| --- | --- |
| Product / Ingredient / Rule | 5,395 / 318 / 5 |
| Article / ArticleVersion / Chunk | 10 / 14 / 125 (청크 125개 모두 임베딩) |
| CONTAINS / BLOCKED_BY / RELEASED_BY | 4,680 / 318 / 2 |
| BASED_ON / HAS_VERSION / EVIDENCED_BY | 7 / 14 / 125 |
| 벡터 인덱스 `chunk_embedding` | ONLINE |

위 건수는 #128을 적재하기 전 상태입니다. #128의 연결을 적재하면 이 표와 한계 2번을 갱신합니다.

## 알려진 한계

1. `CONTAINS` 4,680건은 모두 `reviewed=true`로 적재돼 있지만 행마다 사람이 확인한 것은 아닙니다.
   AI 판정과 작업표의 연결은 프로젝트 담당자의 일괄 승인입니다(#132 본문). 검색은 이 속성이 아니라 검수 파일을 읽고,
   일괄 승인 연결을 읽는 스위치(#132)는 병합하지 않았습니다.
2. #128의 추가 연결(597건)은 아직 Aura에 적재하지 않았고, 별도 적재 승인이 필요합니다.
3. 보유한 법령 시행본보다 이른 기준일의 질문은 시점 사유(R4)로 보류할 수 있습니다.
4. "어류 콜라겐"처럼 출처가 다른 원료도 우피유래 성분으로 확인해 보류할 수 있습니다.

## 사용할 때

검색 매칭 코드는 위 제품·성분 원천 JSON과 대조표를 사용합니다. 이 자료는 해당 기준일의 스냅샷이며 최신 원천의
건수, 기준일, 수집일을 대신하지 않습니다. 노트북 중 일부는 과거 `data_raw/` 경로를 사용하므로 실행 전 입력 경로와
스키마를 확인하세요. DB 적재 전에는 샘플 경로와 계약을 검토하고, 대상 DB·백업을 확인해야 합니다. 원본을 추가할 때는
비밀값과 개인정보 포함 여부를 확인하고 저장소 정책을 따르세요.
