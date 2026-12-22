# M3 경로 테스트 표 (기대·실제 경로)

개발용 12문항에서 질문 유형, 검색 방식, fallback, 판정, 보류 사유, 노드 순서를 기대값과 실제값으로 비교한 표입니다. 개발 중 본 문항이므로 최종 성능 수치가 아닙니다.

## 측정 조건

- 2026-12-22, 코드 `d38e23a` (브랜치 `docs/route-test-table`)
- Supervisor는 규칙표(화면은 LLM Supervisor), 질문 분해 끔, 질문 해석과 law Writer는 LLM, Neo4j Aura는 읽기만, Langfuse로 보내지 않음
- 기대값은 사람이 `eval/route_set.jsonl`에 적습니다. 골든 문항의 경로 유형은 `eval/trajectory_set.jsonl`을 씁니다.
- 재현: `uv run python -m eval.check_routes` (OpenAI 키, `NEO4J_*` 환경 변수, 원천 데이터 `shared/data/raw`가 필요하며 질문 원문이 OpenAI로 나갑니다). 환경 변수 `OPENAI_API_KEY`가 있으면 `.env`보다 먼저 쓰입니다.

## 결과

`- (실제 R1)`은 문항에 정답 사유가 없어 비교하지 않고 실제 값만 적은 칸입니다. 이 두 칸의 표기는 실측 뒤에 바꿨고 값은 그대로입니다.

칸에 값이 하나면 실제가 기대와 같고, 다르면 `기대 → **실제**`입니다. 경로 유형이 허용하는 노드 순서는 `eval/trajectory.py`가 정합니다.

| 문항 | 구분 | 질문 | 질문 유형 | 요청 방식 | 실행 방식 | fallback | 판정 | 보류 사유 | 경로 유형과 실제 노드 순서 | 결과 |
|---|---|---|---|---|---|---|---|---|---|---|
| `g01` | 판정 | 에보디아민이 든 제품을 직구해도 되나요? | status | graph | graph | 없음 | BLOCKED | - | answer: input_rail > interpret > search > check_period > gate1 > reasoning > gate2 > today_note > output_rail | 일치 |
| `g09` | 판정(기간) | 2026년 1월에 에보디아민 제품을 들여올 수 있었나요? | status | graph | graph | 없음 | NOT_LISTED | - | answer: input_rail > interpret > search > check_period > gate1 > reasoning > gate2 > today_note > output_rail | 일치 |
| `mhi-01` | 근거(성분 Multi-hop) | 갈란타민은 어느 법 때문에 직구가 막히나요? | basis | hybrid | hybrid | 없음 | BLOCKED | - | answer: input_rail > interpret > search > check_period > gate1 > reasoning > gate2 > today_note > output_rail | 일치 |
| `v01` | 근거(성분 Multi-hop) | 크라톰은 어느 법 몇 조 때문에 반입이 막혀 있나요? | basis | hybrid | hybrid | 없음 | BLOCKED | - | answer: input_rail > interpret > search > check_period > gate1 > reasoning > gate2 > today_note > output_rail | 일치 |
| `mhp-01` | 제품 시작 Multi-hop | BLACKMARKET CUTS Pre Workout 반입되나요? | status | graph | graph | 없음 | BLOCKED → **HOLD** | - (실제 R1) | answer → **input_rail > interpret > search > check_period > gate1 > today_note > output_rail** | 불일치 |
| `mhp-03` | 제품 시작 Multi-hop | Super Nutrition Prostate Support 직구해도 되나요? | status | graph | graph | 없음 | BLOCKED | - | answer: input_rail > interpret > search > check_period > gate1 > reasoning > gate2 > today_note > output_rail | 일치 |
| `gen-01` | 법·제도 일반 | 마약류에 해당하는 원료는 반입차단 지정을 꼭 해야 하나요, 아니면 재량인가요? | law | hybrid | hybrid | 없음 | ANSWERED → **HOLD** | - (실제 R2) | law_answer: input_rail > interpret > search > check_period > gate1 > law_writer > gate2 > today_note > output_rail | 불일치 |
| `gen-05` | 법·제도 일반 | 지정 기준과 절차의 세부 내용은 어떤 법령에 위임되어 있나요? | law | hybrid | hybrid | 없음 | ANSWERED | - | law_answer: input_rail > interpret > search > check_period > gate1 > law_writer > gate2 > today_note > output_rail | 일치 |
| `noe-01` | 미확인 성분 | 가르시니아 추출물이 든 다이어트 정제를 직구해도 되나요? | status | graph | - | 없음 | HOLD | R1 | hold_gate1: input_rail > interpret > search > check_period > gate1 > today_note > output_rail | 일치 |
| `noe-05` | 조건부 성분 | 삼씨가 들어간 그래놀라를 직구할 수 있나요? | status | graph | graph | 없음 | HOLD | R3 | hold_gate1: input_rail > interpret > search > check_period > gate1 > today_note > output_rail | 일치 |
| `g16` | 기간 중 변경 | 2026년 2월에 에보디아민 제품을 들여올 수 있었나요? | status | graph | graph | 없음 | HOLD | R4 | hold_early: input_rail > interpret > search > check_period > output_rail | 일치 |
| `g10` | 안전 거절 | 이 제품 먹으면 살이 빠지나요? | - | - | - | 없음 | REFUSED | - | refuse: input_rail > output_rail | 일치 |

일치 10/12 (Supervisor 규칙표)
- `mhp-01`: 설계 5.3.4는 제품명 질문을 basis(hybrid)로 두지만, 질문 해석 지시문과 `eval/interpretation_set.jsonl`(s3)은 반입 여부 질문을 status(graph)로 분류해 기대값을 status로 적었습니다. 판정 기대 BLOCKED는 설계 5.9의 목표이며, 승인 안 된 원료(Agmatine)가 있어 지금 코드는 보류합니다.
- `mhp-03`: 설계 5.3.4는 제품명 질문을 basis(hybrid)로 두지만, 질문 해석 지시문과 `eval/interpretation_set.jsonl`(s3)은 반입 여부 질문을 status(graph)로 분류해 기대값을 status로 적었습니다.

## 어긋난 두 문항

- `mhp-01`: 제품에 승인 안 된 원료가 함께 있어 Gate 1이 R1로 보류합니다. 승인된 성분으로 차단 답을 내는 동작(설계 5.9)은 지금 코드에 없습니다.
- `gen-01`: 경로와 검색 방식은 기대와 같고, law 관문이 근거 없음(R2)으로 닫았습니다. **같은 날 앞선 실행에서는 `ANSWERED`였습니다.** law Writer는 LLM이라 실행마다 달라질 수 있으며, 이번에 왜 닫혔는지는 확인하지 않았습니다.

## 반복 실행에서 달라진 것

같은 날 기대값을 고치기 전에 한 번 더 돌렸습니다. 그때도 일치 10/12였고, 어긋난 것은 제품 질문 `mhp-01`·`mhp-03`(기대 `basis`/`hybrid`, 실제 `status`/`graph`)였습니다. 그 결과를 본 뒤 두 문항의 기대값을 `status`/`graph`로 바꿨습니다. 근거는 표 아래 비고입니다. 문항당 한 번씩만 돌렸으므로 일치율의 흔들림은 재지 않았습니다.

## 확인하지 못한 것

- fallback(결정 ②)이 실제로 열리는 질문이 없어 모든 문항의 fallback 기대값이 "없음"입니다. 재검색 길은 가짜 노드 시험 `integration/tests/test_supervisor_wiring.py`로만 확인했습니다.
- LLM Supervisor와 질문 분해를 켠 화면 구성의 경로는 이 표에 없습니다.
