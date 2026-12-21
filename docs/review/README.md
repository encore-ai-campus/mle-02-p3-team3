# 검토 자료

- [`golden_draft.md`](golden_draft.md): 팀 확인 전 골든셋 10문항 초안
- [`link_sample_100.csv`](link_sample_100.csv): 제품·성분 연결 검수표

두 파일은 확정 기준 자료가 아닙니다. 검토 의견을 반영해 팀이 승인한 골든셋은 [`shared/data/golden_set.jsonl`](../../shared/data/golden_set.jsonl)에 반영합니다. 검수표는 담당자를 정해 판정을 기록하고, 완료 여부를 이 문서에 갱신하세요.

## 진행 현황
- 2026-12-18: [`2026-12-15_product_ingredient_link_review_worklist.csv`](2026-12-15_product_ingredient_link_review_worklist.csv) 100행 검수 완료(주승우, MATCH 75 / HOLD 25). `review_status`는 팀 확정 전이라 PENDING으로 둡니다.
- 우피유래 등 조건부 성분 처리: [`2026-12-18_BSE_36개국_조건.md`](2026-12-18_BSE_36개국_조건.md)
- 2026-12-18: 골든 4성분 제품 연결 21행 검수 완료(MATCH 12 / NO_MATCH 9). 13~21행은 대조용 행이니 [읽는 법](2026-12-18_golden4_제품연결_검수_읽는법.md)을 먼저 읽으세요.
- 2026-12-19: 성분 ID 매핑 318행 검수 완료(주승우, APPROVE 317 / CORRECT 1). 기존 승인 4건(#27)은 그대로입니다. `ingredient_id_map.csv`는 APPROVE한 317행만 APPROVED로 바꿨고, ING-000198(양귀비)은 영문명 정정이 필요해 PENDING으로 둡니다. 적재 매니페스트의 대조표 해시와 승인 목록을 함께 갱신했습니다.
- 2026-12-20: ING-000198(양귀비) 영문명을 `Papaver somniferum L.`로 정정하고 승인(이현근). 원천 칸 `name_en_raw`는 그대로 두고 `name_en_corrected`에 정정값을, `name_ko_short`에 검색용 짧은 이름 `양귀비`를 적습니다. 원천의 `Papaveris semen`(씨앗)은 이 성분의 검색 이름에서 뺍니다.
- 2026-12-20: [`2026-12-20_평가셋_종혁_20문항.md`](2026-12-20_평가셋_종혁_20문항.md) 평가셋 신규 20문항(근거 10·시점 6·안전 4) 초안과 검수 요청(종혁, 검수 전)
- 2026-12-19: [`2026-12-19_law_관문_명세_초안.md`](2026-12-19_law_관문_명세_초안.md) `law`(법·제도 일반) 질문 관문 명세 초안(종혁, 팀 리뷰 전)
