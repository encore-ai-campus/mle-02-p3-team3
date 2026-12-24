# 보류 사유 R1~R7 시험 표

검증 에이전트가 보류할 때 붙이는 사유 코드 R1~R7마다 **어떤 조건에서 걸리는지**, **어디서 판정하는지**, **어느 테스트가 지키는지**를 한 표로 모았습니다. 코드를 바꿨을 때 이 표의 테스트가 모두 통과하면 R1~R7 규칙이 그대로라는 뜻입니다.

- 정의 원문: `shared/contracts/schemas.py`의 `ReasonCode`와 `HOLD_RULES`
- 규칙의 자세한 설명: [members/verify/STATUS.md](../members/verify/STATUS.md)의 "판정 규칙"
- 기준: origin/main `ffabf44` (12/22)

## 1. 한눈에

| 코드 | 이름 | 걸리는 조건 | 행동 | 판정 위치 | 핵심 테스트 수 |
|---|---|---|---|---|---|
| R1 | 성분 미확인 | 대표 ID 매칭 실패(`entities`가 비었거나 `unmatched_mentions`가 있음) | 즉시 보류 | `decide_hold.decide_gate1` | 6 |
| R2 | 경로 없음 | 성분 중 하나라도 반입차단 규칙까지 경로가 없음(성분마다 판정) | 재검색 2회 뒤 보류 | `decide_gate1` · Supervisor | 8 |
| R3 | 조건부 성분 | 지정 중인 경로에 `condition_text`가 있음 | 조건 문구를 그대로 보여 주고 보류 | `decide_gate1` · `follow_up` | 5 |
| R4 | 시점 판정 불가 | 지정일이 없음 · 기준일에 조문이 시행 전이거나 종료됨 · 제품 질문인데 등록일이 없음 · 기준일을 못 읽음 · 기준일이 오늘보다 뒤 | 그 시점 기준을 안내하고 보류 | `decide_gate1` · law 관문 L6 · Supervisor · `gate1_node`/`gate2_node`(미래 날짜) | 15 |
| R5 | 인용 불일치 | 초안이 검색 근거에 없는 ID를 인용하거나 문장과 주장이 어긋남 | 재작성 1회, 다시 실패하면 보류 | `check_claims` · `decide_hold` · Supervisor | 10 |
| R6 | 출처 충돌 | 법과 데이터의 호가 다름 · 같은 성분의 유효 규칙이 동시에 둘 이상 | 두 근거를 나란히 보여 주고 보류 | `decide_gate1` | 2 |
| R7 | 제도 이전 | 제품 등록일이 성분의 **가장 이른** 지정일보다 이름 | 제44조의3 경로를 사유로 쓰지 않고 현재 기준만 안내 | `decide_gate1` | 4 |

LLM을 켠 실행은 첫 R1 보류 뒤 Supervisor가 이름을 한 번 고르고, 고르면 다시 찾아 Gate 1부터 다시 지납니다(12/24, #244). Gate 1의 R1 규칙은 그대로입니다. 이 길의 시험은 `integration/tests/test_confirm_names.py`와 `members/search/tests/test_confirm.py`에 있습니다.

여러 규칙이 함께 걸리면 대표 사유는 **R1 → R6 → R3 → R4 → R7 → R2** 순서로 정합니다(우선순위 테스트는 3장).

## 2. 사유별 시험 표

테스트 이름은 `파일::함수` 형식입니다. 경로 앞부분 `members/verify/tests/`는 `verify/`, `integration/tests/`는 `integration/`으로 줄여 적었습니다.

### R1 성분 미확인

| 확인하는 것 | 테스트 |
|---|---|
| 매칭 안 된 성분이 있으면 재검색 없이 바로 보류 | `verify/test_verify.py::test_unmatched_ingredient_holds_immediately_with_r1` |
| Gate 1 보류면 추론 단계로 넘어가지 않음 | `integration/test_supervisor.py::test_gate1_hold_stops_before_reasoning` |
| 사람 검수를 거치지 않은 성분 연결은 확인된 것으로 치지 않음 | `members/search/tests/test_approved_links.py::test_unapproved_source_ingredient_still_holds_r1` |
| 질문 해석이 실패하면 추측하지 않고 보류 | `members/reasoning/tests/test_interpret_node.py::test_failure_holds_instead_of_guessing` |
| 이름 없이 모호한 질문은 검색 전에 보류 | `integration/test_supervisor_wiring.py::test_unclear_without_names_holds_before_search` |
| 법령 질문은 성분이 없어도 R1으로 막지 않음(경계) | `verify/test_law_gate.py::test_gate1_node_passes_law_question_without_r1` |

### R2 경로 없음

| 확인하는 것 | 테스트 |
|---|---|
| 경로가 없으면 재검색 2회 뒤 R2로 보류 | `verify/test_verify.py::test_no_path_retries_twice_then_holds_with_r2` |
| 실제 검증 노드로 돌려도 재검색 2회 뒤 보류 | `integration/test_supervisor.py::test_real_verify_retries_search_twice_then_holds_on_r2` |
| 다른 성분에 경로가 있어도 경로 없는 성분이 있으면 R2 | `verify/test_verify.py::test_missing_path_is_r2_whatever_the_other_ingredient_says` |
| 해제 기록만 있는 경로는 차단 기록으로 치지 않음 | `verify/test_verify.py::test_released_only_path_is_not_a_block_record` |
| 차단 성분인데 경로가 없으면 "차단 아님"으로 답하지 않음 | `verify/test_verify.py::test_blocked_ingredient_without_path_is_not_answered_as_not_blocked` |
| 경로 없는 성분은 Writer 호출 전에 멈춤 | `verify/test_verify.py::test_ingredient_without_path_stops_before_the_writer` |
| 다른 보류 사유가 먼저 오고 R2는 뒤에 덧붙음 | `verify/test_verify.py::test_other_hold_reason_stays_first_and_r2_is_added` |
| 출력 레일 O5(근거 없는 단정)가 답변을 R2 보류로 바꿈 | `verify/test_output_rail.py::test_o5_turns_the_answer_into_hold_with_r2_message` |

### R3 조건부 성분

| 확인하는 것 | 테스트 |
|---|---|
| 조건부 성분은 조건 문구를 그대로 담아 보류 | `verify/test_verify.py::test_conditional_ingredient_holds_with_condition_text` |
| 보류 문구가 사용자에게 되묻는 질문으로 끝남 | `verify/test_follow_up.py::test_gate1_r3_message_ends_with_the_question` |
| 알려진 조건은 전용 질문, 모르는 조건은 일반 질문 | `verify/test_follow_up.py::test_known_conditions_get_their_own_question` · `verify/test_follow_up.py::test_unknown_condition_gets_the_generic_question` |
| 조건부 성분이 여럿이면 조건을 모두 보여 줌 | `verify/test_follow_up.py::test_gate1_shows_every_condition_when_several_ingredients_are_conditional` |

### R4 시점 판정 불가

| 확인하는 것 | 테스트 |
|---|---|
| 지정일이 비어 있으면 R4 | `verify/test_verify.py::test_designation_date_missing_is_ambiguous_r4` |
| 기준일에 조문이 아직 시행 전이면 R4 | `verify/test_verify.py::test_article_not_yet_in_force_is_r4` |
| 기준일 전에 조문 버전이 끝났으면 R4 | `verify/test_verify.py::test_article_version_ended_before_as_of_is_r4` |
| 기준일이 오늘보다 뒤면 R4(지정·해제·법령 질문, 재검색하지 않음) | `verify/test_verify.py::test_future_as_of_is_held_r4_not_answered` · `verify/test_verify.py::test_future_as_of_is_not_retried_when_no_path_was_found` · `verify/test_law_gate.py::test_law_question_about_future_date_is_held_r4` |
| 기준일이 오늘이면 R4가 아님, 다른 보류 사유가 있으면 그 사유가 남음(경계) | `verify/test_verify.py::test_as_of_today_is_not_future` · `verify/test_verify.py::test_other_hold_reason_stays_first_for_future_as_of` |
| 제품 질문인데 등록일이 없으면 R4(R7을 확인할 수 없음) | `verify/test_verify.py::test_product_question_without_registered_date_is_r4` |
| 성분 질문은 등록일이 없어도 R4가 아님(경계) | `verify/test_verify.py::test_ingredient_question_without_registered_date_still_passes` |
| 해제된 성분을 맞게 답하면 R4로 보류하지 않음(경계) | `verify/test_verify.py::test_correct_answer_for_revoked_ingredient_is_answered_not_held` |
| 법령: 기준일에 시행 중인 조문이 없으면 Gate 1에서 R4, 종료일은 빼고 시작일은 포함 | `verify/test_law_gate.py::test_l6_no_chunk_in_force_holds_r4_at_gate1` · `verify/test_law_gate.py::test_l6_boundary_end_date_excluded_start_date_included` |
| 기준일을 못 읽으면 다시 묻고, 그래프는 작업자를 부르지 않고 보류 | `members/reasoning/tests/test_interpret_node.py::test_unreadable_date_asks_again` · `members/reasoning/tests/test_resolve_as_of.py::test_graph_holds_without_calling_workers_when_date_is_unknown` |

### R5 인용 불일치

| 확인하는 것 | 테스트 |
|---|---|
| 검색에 없는 ID를 인용하면 재작성 1회 뒤 R5 보류 | `verify/test_verify.py::test_citation_outside_retrieval_retries_then_holds_with_r5` |
| 근거 경로가 검색 결과 밖이면 실패 | `verify/test_verify.py::test_evidence_path_outside_retrieval_fails` |
| 표시와 주장이 짝이 맞지 않으면 실패 | `verify/test_verify.py::test_marker_without_claim_and_claim_without_marker_fail` |
| 주장과 반대로 쓴 답변은 근거 없음 | `verify/test_verify.py::test_answer_saying_the_opposite_of_its_claim_is_unsupported` |
| 차단 성분을 빼고 해제 성분만 말하면 재작성 1회 뒤 보류 | `verify/test_verify.py::test_missing_blocked_ingredient_holds_after_one_rewrite` |
| Supervisor가 재작성 1회 상한을 지킴 | `integration/test_supervisor.py::test_rewrite_stops_at_limit_with_hold` · `integration/test_supervisor_wiring.py::test_gate2_r5_rewrites_once_then_holds` |
| LLM이 상한을 건너뛰는 선택을 해도 막힘 | `integration/test_supervisor_policy.py::test_decide_llm_cannot_skip_limits` |
| 법령 설명이 두 번 틀리면 R5 보류 | `verify/test_law_gate.py::test_failed_claims_retry_once_then_hold_r5` · `integration/test_law_wiring.py::test_bad_explanation_twice_holds_r5` |

### R6 출처 충돌

| 확인하는 것 | 테스트 |
|---|---|
| 법과 데이터의 호가 다르면 R6, R3보다 앞섬 | `verify/test_verify.py::test_legal_rule_mismatch_is_r6_and_wins_over_r3` |
| 유효 규칙이 동시에 둘이면 R6, 재지정은 R6가 아님(경계) | `verify/test_verify.py::test_two_rules_active_at_once_is_r6_but_redesignation_is_not` |

### R7 제도 이전

| 확인하는 것 | 테스트 |
|---|---|
| 제품 등록일이 지정일보다 이르면 R7 | `verify/test_verify.py::test_product_registered_before_designation_is_r7` |
| 재지정 성분은 첫 지정일과 비교 | `verify/test_verify.py::test_redesignated_ingredient_compares_with_first_designation` |
| 지정일 당일 등록은 R7이 아님(경계) | `verify/test_verify.py::test_registered_on_designation_day_is_not_r7` |
| 등록일이 있는 제품 질문은 다른 판정이 그대로 | `verify/test_verify.py::test_product_question_with_registered_date_is_unchanged` |

## 3. 여러 사유가 겹칠 때와 기록

| 확인하는 것 | 테스트 |
|---|---|
| 대표 사유는 우선순위대로 하나를 고름 | `verify/test_verify_eval.py::test_reason_code_uses_the_representative_reason` |
| 지정일 없음(R4)이 앞에 남고 R2가 덧붙음 | `verify/test_verify.py::test_unknown_designation_date_stays_r4_and_r2_is_added` |
| Gate 1 보류가 잘못된 주장보다 앞서지만 주장 문제도 기록 | `verify/test_verify.py::test_gate1_hold_wins_over_bad_claims_but_reports_them` |
| 평가 기록에서 보류 사유는 보류 문항에만 붙음 | `eval/tests/test_golden.py::test_reasons_are_only_for_hold_items` |
| trace 점수는 첫 번째 사유를 씀 | `integration/test_tracing.py::test_scores_for_a_hold_use_the_first_reason` |
| 재시도 사유별로 Supervisor 허용 목록이 다름(R1은 vector, R2는 hybrid, R5는 재작성). **정책표 단위 시험**이며, 실제 Gate 1은 R1을 재시도로 내지 않아(R1 즉시 보류) "R1은 vector" 분기는 실제 Gate 1 결과로는 도달하지 않음 | `integration/test_supervisor_policy.py::test_gate1_rule_r1_goes_vector_r2_goes_hybrid` · `integration/test_supervisor_policy.py::test_gate2_rule_rewrites_then_holds` |

## 4. 실행 방법과 결과

표에 적은 테스트가 들어 있는 파일 14개를 저장소 맨 위에서 아래 명령으로 돌립니다. 외부 호출이 없도록 키를 비워서 돌립니다.

```bash
env -u NEO4J_URI -u OPENAI_API_KEY python -m pytest -q -p no:cacheprovider \
  members/verify/tests/test_verify.py members/verify/tests/test_follow_up.py \
  members/verify/tests/test_law_gate.py members/verify/tests/test_output_rail.py \
  members/verify/tests/test_verify_eval.py integration/tests/test_supervisor.py \
  integration/tests/test_supervisor_policy.py integration/tests/test_supervisor_wiring.py \
  integration/tests/test_law_wiring.py integration/tests/test_tracing.py \
  members/search/tests/test_approved_links.py members/reasoning/tests/test_interpret_node.py \
  members/reasoning/tests/test_resolve_as_of.py eval/tests/test_golden.py
```

| 날짜 | 기준 커밋 | 결과 |
|---|---|---|
| 2026-12-22 | `ffabf44` + 이 문서 | 표에 적은 테스트 52개(매개변수 포함 60건) 모두 통과. 위 명령(파일 14개 전체)은 608건 통과 |
| 2026-12-23 | `509bcea` + 미래 날짜 보류 | 새로 더한 테스트 5개(매개변수 포함 9건)를 포함해 전체 시험 1,791건 통과·1건 건너뜀(화면 시험 제외, 키 없이) |

## 5. 빈 곳

| 사유 | 빈 곳 | 메모 |
|---|---|---|
| R2 | R2로 열리는 재검색 fallback은 실제 질문으로 재현된 적 없음 | 가짜 노드 시험으로만 확인. trajectory 리포트(#177)의 한계 "결정 ②(재검색)가 열리는 실제 질문을 찾지 못함"과 같은 내용 |
| R6 | 핵심 테스트가 2개뿐 | 실제 데이터에서 호가 다른 사례가 나오면 그 사례로 하나 더 추가 |
| R7 | 경계 날짜 데이터는 고정하지 않음 | 팀이 기준 날짜를 정하기 전까지 테스트는 합성 날짜만 씀 |
| 전체 | 이 표는 **합성 State로 규칙을 지키는지** 보는 표 | 실제 문항에서 사유가 맞는지는 골든셋 평가(`eval/`)의 사유 일치로 따로 봄 |
