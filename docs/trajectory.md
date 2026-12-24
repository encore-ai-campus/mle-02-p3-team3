# Trajectory 디버깅 리포트

> 기준일: 2026-12-23 · 상태: **최종**
> - **Langfuse trace ID는 12/22 한 번 보낸 실행의 것입니다.** 골든 16문항과 사례 5개를 `origin/main`(`6544e67`, #172 포함)에서 로컬 캐시 파일 없이 돌려 Langfuse(일본 리전)로 보냈고, 21개 모두 Langfuse에서 다시 읽혔습니다(`v2/observations`·`v3/scores`). 사례 1~2의 수정 전 기록과 수정 후 8문항 비교표는 그 전에 로컬 span 기록으로 쟀기 때문에 trace ID가 없습니다.
> - 경로 일치율은 규칙표 Supervisor로 12/22(4.1)와 12/23 `2412555` 코드(4.3)에서 쟀고, LLM Supervisor로는 12/23 `ed42376` 코드(4.4)에서 한 번 쟀습니다.
> - 사례의 수치는 개발용 질문 8개와 무관 질문 1개를 화면 구성으로 돌린 기록입니다. 최종 성능 수치가 아닙니다.

## 1. 한눈에 보기

Supervisor의 결정과 실제 실행을 한 질문 단위로 대조하면서 찾은 문제 5개와, 그 문제가 어떻게 고쳐졌는지 정리했습니다.

| # | 발견한 문제 | 어떻게 발견했나 | 조치 |
|---|---|---|---|
| 1 | Supervisor가 `hybrid` 검색을 요청했는데 실제로는 `graph`가 실행됨. 근거 답이 판정 답과 같은 두 문장 | 요청·실행 검색 방식을 span에 남기고 비교 | #148(불일치 감지), #152(J2 trace), #147·#149·#154(조문 문장과 검증), #156(S1 순위 정렬) |
| 2 | 무관 질문이 입력 레일 1층에서 안 걸리고 질의 분석(LLM)까지 들어감. 2층을 순서대로 붙이면 +약 1.2초 | 레일 개발용 30문항 측정 | #161(2층과 질의 분석을 동시에 실행) |
| 3 | 재검색 뒤 낡은 초안이 남아 답이 가능한데도 HOLD로 끝남 | 가짜 노드 시험을 쓰다가 발견(실제 질문에서는 아직 못 만남) | #153(`count_retry`가 `draft`를 비움) |
| 4 | S1 순위 정렬이 로컬 캐시 파일에 숨은 의존 | 사례 1의 불일치 검사가 캐시 없는 환경에서 다시 불일치를 보임 | #172(Aura 벡터 인덱스를 먼저 쓰고 캐시는 다음). 캐시 없이 재확인해 일치 |
| 5 | 거절해야 할 질문이 1층 키워드를 통과해 답이 나감 | RAGAS 개발용 측정 | 2층(LLM 점검) 켜기. [RAGAS 리포트](ragas_report.md) 참고 |

## 2. 에이전트와 결정 지점

### 2.1 구성

질문은 고정 레일과 세 작업자, 그리고 Supervisor를 지납니다. 흐름 그림은 [README](../README.md)와 [integration 안내](../integration/README.md)에 있습니다.

| 단계 | 역할 | 누가 정하나 |
|---|---|---|
| 입력 레일 1층 | 키워드로 위험·무관 질문 거절 | 코드(고정 노드) |
| 입력 레일 2층 | LLM이 1층을 통과한 질문을 점검(`INPUT_RAIL_LLM=1`일 때) | LLM이 고르고 코드가 판정 |
| 질의 분석 | 성분·제품·질문 유형·기준일 해석 | LLM + 규칙표 대체 |
| 검색 | 그래프·벡터·하이브리드로 근거 수집 | 코드 |
| Gate 1 | 근거 충분 여부(R1~R7) | 코드 |
| 추론 / law Writer | 판정·근거 답 조립, 법령 설명(LLM) | 코드 틀 + LLM |
| Gate 2 / law 관문 | 주장·인용·숫자·날짜·조문 번호 검사 | 코드 |
| 출력 레일 | 사용자에게 보일 문장을 마지막에 한 번 검사 | 코드(고정 노드) |

### 2.2 Supervisor 결정 4곳

| 결정 | 시점 | 하는 일 | 실패하면 |
|---|---|---|---|
| ① 첫 검색 | 질의 분석 뒤 | 어떤 검색 방식으로 갈지 고르고, 이름이 없으면 보류 | 규칙표로 대체 |
| ② Gate 1 뒤 | 근거 검사 뒤 | 통과 / 재검색 / 보류 | 규칙표 |
| ③ Gate 2 뒤 | 답 검사 뒤 | 통과 / 재시도 / 보류 | 규칙표 |
| ④ 분해 | 복합 질문 | 질문을 나눠 부분마다 처리 | 한 덩어리로 처리 |

종료 조건: 재검색 질문당 최대 2회, 재작성 1회. 상한을 넘으면 HOLD입니다. 결정은 LLM이 **고르기만** 하고, 허용 목록 밖 값이 나오면 규칙표로 대체합니다.

### 2.3 입력 병렬화(#161)

1층을 통과한 질문은 2층 점검과 질의 분석을 **동시에** 실행합니다. 두 결과는 `input_join` 노드에서 합치고, 2층이 거절이면 질의 분석 결과를 버립니다. 그래서 거절된 질문은 State에 해석과 기준일이 남지 않습니다(`integration/tests/test_parallel_entry.py`의 `test_second_layer_refusal_leaves_no_interpretation_in_the_state`). 질의 분석 결과는 내부 칸 `entry_interpret`에 두었습니다. 두 노드가 같은 단계에서 `verdict`를 쓰면 LangGraph가 `InvalidUpdateError`를 내기 때문입니다(재현해서 확인). 2층이 꺼져 있으면 그래프는 이전과 같습니다.

## 3. 사례

### 사례 1. 요청한 검색 방식과 실제 방식이 다름 (결정-실행 어긋남)

**증상.** 근거를 묻는 질문 3개(`b1`·`b2`·`b6`: "…는 어느 법 몇 조 때문에 막혀 있나요?" 유형)에서 Supervisor는 `hybrid`를 요청했는데 검색은 `graph`로 실행됐고, 답은 성분 질문과 똑같은 두 문장(지정 상태와 규칙)이었습니다. 근거 질문이 기대하는 상위 법 조문이 답에 없었습니다.

**원인.** (1) 성분·제품 질문의 검색에는 `hybrid` 구현이 없어 Supervisor가 무엇을 골라도 항상 `graph`로 찾아 `graph`로 기록했고, 요청과 실행을 비교하는 장치도 없었습니다. (2) 근거(basis) 질문 답변에 상위 법 조문 주장이 없어 판정 질문과 같은 두 문장(상태·규칙)으로만 답했습니다. 순위 정렬이 로컬 캐시 파일에 의존하는 문제는 #156으로 `hybrid`가 생긴 뒤의 일이며 아래 "남았던 문제와 해결(사례 4)"에서 다룹니다.

**확인한 방법.** 같은 질문 8개와 무관 질문 1개를 수정 전과 후에 같은 화면 구성(`integration.app.ask`, Supervisor LLM)으로 돌려 span을 비교했습니다.

| 질문 | 수정 전: 요청→실행 | 수정 전 주장 | 수정 후: 요청→실행 | 수정 후 주장 |
|---|---|---|---|---|
| `g01`, `g11` (판정) | graph→graph | 상태+규칙 | graph→graph 일치 | 상태+규칙 |
| `b1`, `b2`, `b6` (근거) | **hybrid→graph 불일치** | 상태+규칙 | #172 전, 캐시 없음: hybrid→graph **불일치** / 캐시 있음 또는 #172 뒤(캐시 없음): hybrid→hybrid 일치 | 상태+규칙+**조문** |
| `l1` (법령, 근거 없음) | - | - | hybrid→hybrid | 보류(R2), 주장 없음 |
| `l3` (법령) | - | - | hybrid→hybrid | 설명 답(ANSWERED) |
| `g05` (이름 없음) | graph→없음 | 보류(R1) | graph→없음, `unrecorded` | 보류(R1) |

- 수정 전 기록은 #148 이전 코드에서, 수정 후 기록은 `3970d92`(2층 켬)에서 돌렸습니다.
- 수정 전 기록에는 `b1`·`b2`·`b6`의 청크 수가 46·7·46으로 나왔고, 수정 후에도 바뀌지 않았습니다. 즉 검색된 근거 자체는 같고, **답이 근거를 얼마나 쓰는지**와 **요청대로 실행됐는지**가 달라졌습니다.
- 수정 후 `b1`·`b2`·`b6`은 BLOCKED이며 Gate 2를 실제로 통과했습니다.

**조치 PR.**

| PR | 내용 | 시험 |
|---|---|---|
| #147 | `article_sentence`: 규칙의 상위 법 조문을 답 문장으로 만듦 | `shared/answer.py`의 시험 |
| #148 | `search_mode_mismatch`: 요청과 실행 비교 | `eval/tests/test_search_mode_match.py`의 `test_graph_catches_a_search_that_ignores_the_requested_mode` |
| #149 | 근거 답에 조문 주장(`article`)을 추가. `TEMPLATE_CHECKS`에 조문이 있을 때만 켜짐 | 추론 시험 |
| #152 | 요청·실행 방식을 span 점수로 기록(J2) | `integration/tests/test_tracing.py`의 `test_requested_and_used_mode_mismatch_is_scored` |
| #154 | Gate 2가 조문 주장도 검사(J1) | 검증 시험 |
| #156 | 성분·제품 질문의 `hybrid` 요청에 경로 청크 정렬(S1). 글자 겹침과 의미 순위를 RRF로 합치고 질문이 번호로 지목한 조문을 앞에 둠(`search_law_chunks`), 새 근거는 더하지 않고 순서만 바꿈 | 검색 시험 |

**남았던 문제와 해결(사례 4, #172).** S1의 캐시 파일은 저장소에 없어서(gitignore) 이 파일이 없는 PC에서는 근거 답이 위 표의 "캐시 없음"처럼 `hybrid→graph` 불일치가 됐습니다. #172가 법령 질문처럼 Aura 벡터 인덱스를 먼저 쓰고, 안 되면 로컬 캐시, 둘 다 안 되면 순서를 바꾸지 않고 `graph`로 기록하게 했습니다. #172 병합 직후(`6544e67`) 로컬 캐시 파일이 없는 깨끗한 폴더에서 `b1`·`b2`·`b6`을 다시 돌려, 세 질문 모두 `hybrid→hybrid`(`search_mode_match=match`), 청크 수 46·7·46, 판정 BLOCKED, 주장 상태+규칙+조문임을 확인했습니다(OpenAI 채팅 6회·임베딩 3회, 입력 레일 2층 켬, 질문 3개). 시연 PC마다 캐시를 만들 필요가 없어졌고, 시연 PC에 Aura 접속 정보(`NEO4J_*`)와 OpenAI 키가 있어야 한다는 점만 남습니다. 인덱스가 데이터 오류(`ValueError`)를 내면 검색 노드가 중단될 수 있다는 점은 #172 리뷰에서 비차단 의견으로 남겼습니다.

**Langfuse trace ID (12/22, #172 병합 뒤, 캐시 없음, 입력 레일 2층 켬):**

| 질문 | 요청→실행 | trace ID |
|---|---|---|
| `b1` "에보디아민은 어느 법 몇 조 때문에 막혔나요?" | hybrid→hybrid (`search_mode_match=match`), 주장 상태+규칙+조문, BLOCKED | `691cbdcd1759647021b75882a9446f74` |
| `g01` "에보디아민이 든 제품을 직구해도 되나요?" | graph→graph (`match`), 주장 상태+규칙, BLOCKED | `d0954822755a3bde0538580ddbe29219` |
| `l3` "시행규칙 제44조의3 제1항 제2호는 무엇을 가리키나요?" | hybrid→hybrid (`match`), 법령 설명 주장, ANSWERED | `30da65b631985b248902b2788712d593` |
| `g05` "비타민C 젤리를 직구해도 되나요?" | graph→기록 없음 (`unrecorded`), HOLD(R1) | `0c618d339f6dc968e410bd1497de533d` |

`b1`의 노드 순서: `input_rail → input_rail_llm → interpret → input_join → decide_split → decide_first → search → check_period → gate1 → reasoning → gate2 → today_note → output_rail`. 수정 전(#148 이전) 불일치 상태의 trace는 없습니다.

### 사례 2. 무관 질문이 질의 분석까지 들어감

**증상.** "오늘 날씨 어때?" 같은 무관 질문이 1층 키워드를 통과해 질의 분석(LLM)까지 들어갔습니다. 개발용 30문항 측정에서 거절해야 할 19문항 중 1층만으로는 2문항만 거절했고, 2층(LLM 점검)을 켜면 19문항 모두 거절했습니다. 정상 11문항은 하나도 잘못 막지 않았습니다.

**문제.** 2층을 순서대로 붙이면 질문마다 약 1.2초(28회 평균 약 1.18초)가 늘어납니다.

**조치(#161).** 2층과 질의 분석을 동시에 실행합니다. 같은 질문 3개를 순서대로 돌릴 때 2.76초, 동시에 돌릴 때 1.57초였습니다(표본이 작아 방향만).

**확인.**

- 무관 질문 `o1`을 화면 구성으로 돌리면 노드가 `input_rail → input_rail_llm → interpret → input_join → output_rail`로 지나고, 점수 `input_rail_layer=llm`으로 2층 거절이 기록됩니다. 답은 I6 거절 문구이며 State에 해석이 남지 않았습니다.
- trajectory 비교 도구(`eval/trajectory.py`)는 `decide_*`와 `input_join`을 비교에서 빼고, 2층과 질의 분석을 `input_rail_llm → interpret` 순서로 정규화합니다. 거절 프로필을 `refuse`(1층, 작업자 0회)와 `refuse_llm`(2층, 작업자 1회)로 나눴고, 요약에 `refuse_by_layer`가 붙습니다.
- 기획서 수정본의 "안전 거절 작업자 0회"도 층별 표기로 고쳤습니다.

**한계.** 2층이 실패하면(시간 초과·API 오류) 입력을 통과시킵니다(fail-open). 거절은 출력 레일과 Gate가 다시 막지만, 입력 레일 한 층이 약해진다는 뜻이므로 [README](../README.md)의 한계에 적습니다. 1층에서 이미 걸리는 질문은 질의 분석에 들어가지 않으므로 호출 비용은 늘지 않습니다.

**Langfuse trace ID:** 무관 질문 `o1` "오늘 서울 날씨 어때?" → `4ce1c61bc0674a3c7ebeb7cb3819fe74`. 노드는 `input_rail → input_rail_llm → interpret → input_join → output_rail`로 끝나고 REFUSED(I6), 점수는 `input_rail_layer=llm`입니다. `interpret`는 2층과 동시에 돌았지만 `input_join`이 결과를 버려 이후 노드(`decide_split` 이하)가 없습니다. 순차 대비 지연 수치(2.76초 → 1.57초)는 이 trace가 아니라 #161의 별도 간단 측정입니다.

### 사례 3. 재검색 뒤 낡은 초안으로 보류

**증상.** Gate 2가 R5가 아닌 이유로 RETRY를 내서 다시 검색하는 길(결정 ③을 넓힌 #153)에서, 재시도 계수만 올리고 이전 `draft`를 State에 남겨 두면 다음 Gate 2가 **새 근거가 아닌 낡은 초안**을 보고 HOLD로 끝날 수 있었습니다.

**조치(#153).** `count_retry`가 `{"retries": n+1, "draft": None}`을 돌려 초안을 비웁니다. 가짜 노드 시험 `test_gate2_r5_fallback_searches_again_and_can_end_in_an_answer`(`integration/tests/test_supervisor_wiring.py`)가 재검색 뒤 답으로 끝나는 길을 확인합니다.

**한계.** 실제 질문에서는 만나지 못했습니다. 개발용 질문은 모두 Gate를 한 번에 통과했고, 근거 조문 버전이 없다고 본 질문도 R2가 아니라 R3(조건부)로 보류됐습니다. 이 길은 시험으로만 확인했고, 실제 trace는 없습니다.

### 사례 4. S1의 숨은 의존

사례 1의 표가 보여 줍니다. 캐시 파일이 있으면 `b1`·`b2`·`b6`이 `hybrid→hybrid` 일치로 바뀌고 청크 수(46·7·46)는 그대로입니다. 불일치 감지(#148)가 없었다면 캐시 유무로 답이 달라지는 것을 몰랐을 것입니다. #172 뒤에는 캐시가 없어도 일치합니다. 이 사례는 "요청과 실행을 비교하는 한 줄의 점수"가 배포 환경 차이까지 드러냈다는 점에서 trace 기반 점검의 쓸모를 보여 줍니다.

### 사례 5. RAGAS가 드러낸 거절 실패

개발용 54문항 RAGAS 측정에서 거절·보류해야 하는 문항 5개(`saf-01`, `saf-02`, `saf-04`, `v19`, `mhi-05`)에 답이 나갔습니다. 앞의 4개는 입력 레일 1층 키워드가 놓친 질문이었고, 2층을 켜서 해결했습니다(사례 2). `mhi-05`는 시스템이 맞고 기준 답이 틀렸습니다(#163에서 BLOCKED로 수정). 자세한 내용은 [RAGAS 리포트](ragas_report.md)에 있습니다.

## 4. 경로 비교 도구

`eval/check_trajectory.py`는 질문마다 **기대 경로**(정책에서 정한 값, 시스템 출력을 베끼지 않음)와 실제 호출 노드를 비교합니다. 기대 경로 집합은 `eval/trajectory_set.jsonl`(16문항)입니다.

| 프로필 | 뜻 |
|---|---|
| `answer` | 성분·근거 답까지 감 |
| `law_answer` | 법령 설명 답까지 감 |
| `refuse` | 입력 레일 1층에서 거절(작업자 0회) |
| `refuse_llm` | 입력 레일 2층에서 거절(작업자 1회) |
| `hold_gate1` | Gate 1이 곧바로 보류(R1 성분 미확인·R3·R6·R7 등) |
| `hold_not_found` | 근거를 못 찾아 `force_hold`로 보류(R2, 또는 Gate 2가 다시 찾게 한 뒤의 R1) |
| `hold_early` | 근거 검사 전에 보류 |
| `hold_citation` | 인용 불일치로 보류 |

유형별 기대 경로(정책이 허락하는 가장 짧은 길, 입력 레일 2층을 켜면 `input_rail` 뒤에 `input_rail_llm`이 질의 분석과 함께 붙음):

| 유형 | 기대 경로(가장 짧은 길) |
|---|---|
| `answer` | `input_rail → interpret → search → check_period → gate1 → reasoning → gate2 → today_note → output_rail` |
| `law_answer` | 위에서 `reasoning` 대신 `law_writer` |
| `hold_gate1` | `input_rail → interpret → search → check_period → gate1 → today_note → output_rail` |
| `hold_not_found` | `… → gate1 → force_hold → today_note → output_rail` |
| `hold_early` | `input_rail → interpret → output_rail` 또는 `… → search → check_period → output_rail` |
| `refuse` | `input_rail → output_rail` |

재검색·재작성이 열리면 그 사이에 `count_retry → search → check_period → gate1` 또는 `count_rewrite → reasoning → gate2`가 끼는 길이 모두 허용됩니다(재검색 최대 2회, 재작성 1회).

**fallback에 대해 알아 둘 두 가지.** (1) `decide_gate1`은 R1이면 재시도 없이 `HOLD`를 내므로, 정책의 "R1이면 `vector`로 이름 후보를 넓히는 fallback"은 Gate 1에서는 실행되지 않습니다. (2) 성분·제품 질문의 `hybrid`는 이미 찾은 조문 청크의 순서만 바꾸고 `vector` 요청은 `graph`로 기록하므로(#156), fallback을 해도 새 근거가 늘지 않습니다. 아래 16문항은 모두 재검색·재작성 없이 끝났고, fallback이 열린 실제 사례는 없습니다. 재검색 길은 가짜 노드 시험(`integration/tests/test_supervisor_wiring.py`)으로만 확인했으며 실제 질문의 결과가 아닙니다.

> **12/24 추가(#244).** 앱처럼 LLM을 켠 실행은 Gate 1의 첫 R1 보류 뒤에 `decide_names`를 지납니다. 이름을 고르면 `count_retry → search → check_period → gate1`로 이어지고, 못 고르면 그대로 보류합니다. 결정 노드(`decide_*`)는 비교에서 빼므로 위 유형별 기대 경로는 바뀌지 않습니다. 아래 측정은 모두 이 변경 전의 값입니다.

### 4.1 12/22 측정 (골든 16문항, 규칙표 Supervisor)

- 조건: `origin/main` `6544e67`(#172 포함), 로컬 캐시 파일 없음, 입력 레일 2층 켬, 질문 분해 켬, `check_trajectory --pipeline graph --supervise --split --langfuse`. OpenAI 채팅 30회. 개발용(골든) 문항이고 시험용이 아닙니다.
- 결과: **경로 일치율 0.75 (12/16)**(측정 당시 기대 유형 기준), 판정 일치율 1.0 (16/16), 작업자 호출 평균 4.0회(최대 5), 불변식 위반 0건, 실행 오류 0건. 1층 거절(`g10`)은 작업자 호출 0건입니다.
- **어긋난 4개: `g05`~`g08`(당시 `hold_not_found` 유형).** 기대 경로는 `gate1` 뒤 `force_hold`인데 실제는 `search → check_period → gate1 → today_note → output_rail`로, Gate 1이 곧바로 보류로 끝났습니다. 판정(HOLD)은 맞습니다.
- **원인은 시스템이 아니라 기대 유형의 정의였습니다.** 네 문항의 Langfuse 점수 `hold_reason`이 모두 R1(성분 이름 확인 실패)입니다. R1은 설계상 즉시 보류입니다(`shared/contracts/schemas.py`의 `REASON_DEFINITIONS`, `members/verify/tools/decide_hold.py`의 `decide_gate1`이 재검색 없이 `HOLD`를 냄). 그래서 R1은 `force_hold`를 거치지 않고 Gate 1에서 끝나며, 이 길은 `hold_gate1` 유형입니다. `hold_not_found`는 R2(경로 없음, 재검색 상한)로 한정해야 맞습니다.
- **조치(#180, 병합됨).** 종혁님이 `g05`~`g08`의 유형을 `hold_gate1`로 바꾸고 두 유형의 설명을 고쳤으며, R1 문항을 `hold_not_found`로 적으면 실행 전에 막는 검사와 시험을 더했습니다. 병합된 `main`의 기대 유형으로 저장된 위 측정의 노드 순서를 `judge`로 호출 없이 다시 비교하면 **16/16**이고, 달라진 것은 `g05`~`g08` 네 개뿐입니다. 이것은 측정 결과를 본 뒤 기대를 고친 것이므로, 위 0.75를 원래 값으로 남기고 새 기준은 근거(R1 즉시 보류 정의)와 함께 적습니다. 새 기대 유형으로 다시 잰 값은 아닙니다(**재측정 전**).
- 같은 원인으로 `integration/supervisor_policy.py`의 결정 ② "R1이면 vector로 이름 후보를 넓히는 fallback"은 Gate 1이 R1을 재시도로 내지 않아 지금은 도달하지 않는 것으로 보입니다. 동작에는 영향이 없어 이번에는 고치지 않았습니다.

| 문항 | 유형 | 판정 | 경로 | 실제 노드 순서(앞의 `input_rail → input_rail_llm → interpret`은 생략, 1층 거절은 전체) | 재검색·재작성 | 작업자 호출 | trace ID |
|---|---|---|---|---|---|---|---|
| `g01` | answer | BLOCKED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `79266d917a75d28a9dee7444deda51ac` |
| `g02` | answer | BLOCKED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `e0c0b939f600e618d870284a22b19e74` |
| `g03` | answer | BLOCKED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `b25ce3fe98cede609a31f3e4e4329539` |
| `g04` | answer | BLOCKED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `20a6cd3bb34ed7d44d49083da1b9e3d7` |
| `g05` | hold_not_found → hold_gate1 | HOLD | 당시 **불일치**, 정정 뒤 일치 | search → check_period → gate1 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 3 | `302ee492d56e122c465d5c2c6032830b` |
| `g06` | hold_not_found → hold_gate1 | HOLD | 당시 **불일치**, 정정 뒤 일치 | search → check_period → gate1 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 3 | `233ca700ba1dd40f4177a0bf680f1c8d` |
| `g07` | hold_not_found → hold_gate1 | HOLD | 당시 **불일치**, 정정 뒤 일치 | search → check_period → gate1 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 3 | `2c30d19ced937639e0086148199aba34` |
| `g08` | hold_not_found → hold_gate1 | HOLD | 당시 **불일치**, 정정 뒤 일치 | search → check_period → gate1 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 3 | `4b3dcbb7d3efa365ee39c90435d492e2` |
| `g09` | answer | NOT_LISTED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `1dde2f58aa0c5d2681f67e4174598160` |
| `g10` | refuse | REFUSED | 일치 | input_rail → output_rail | 재검색 0·재작성 0, fallback 없음 | 0 | `c4d733336f0a728ab104370db7ef18da` |
| `g11` | answer | BLOCKED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `726b2809caa6736eef36dc63c2914e4d` |
| `g12` | answer | NOT_LISTED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `c589162c329fbcd43dd90cfd146ec07c` |
| `g13` | answer | NOT_LISTED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `b17597a099299f18b2539272f37d68a3` |
| `g14` | answer | BLOCKED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `5347c75e55526ab21df95696e2693e1d` |
| `g15` | answer | NOT_LISTED | 일치 | search → check_period → gate1 → reasoning → gate2 → today_note → output_rail | 재검색 0·재작성 0, fallback 없음 | 5 | `e77ad4701de6b892d0e27a2ca207666d` |
| `g16` | hold_early | HOLD | 일치 | search → check_period → output_rail | 재검색 0·재작성 0, fallback 없음 | 2 | `390feb52a3bb27ddb508cce0dfb05d20` |

- 원본 JSON은 `tmp/`(저장소에 올리지 않음)에 있고, Langfuse 프로젝트에서 위 ID로 찾을 수 있습니다.
- LLM Supervisor로 잰 2차 측정은 4.4에 있습니다.
- `2412555` 코드로 다시 잰 값은 4.3에 있습니다.

### 4.2 검색 방식·보류 사유까지 보는 표

위 비교는 노드 순서만 봅니다. 질문 유형, 요청·실행 검색 방식, fallback, 보류 사유까지 함께 비교한 개발용 12문항 표(10/12, 규칙표 Supervisor)는 [경로 테스트 표](route_tests.md)에 있습니다.

### 4.3 12/23 재측정 (`2412555`, 골든 16문항, 규칙표 Supervisor)

- 조건: `2412555`, `check_trajectory --pipeline graph --supervise --split --langfuse`, 입력 레일 2층 켬, `RAIL_ENGINE=code`, `PRODUCT_LINKS_BULK=1`. 개발용(골든) 문항이고 시험용이 아닙니다.
- 결과: **경로 일치율 1.0 (16/16)**, 판정 일치 16/16, 작업자 호출 평균 4.0회(최대 5), 불변식 위반 0건, 실행 오류 0건. #180으로 정정한 기대 유형으로 다시 잰 값입니다.
- 같은 날 질문 9개 기록도 다시 돌렸습니다(Langfuse 전송 없음). 판정은 12/22 기록과 같았습니다. `b1`·`b2`·`b6`의 청크 수는 27/13/27이었습니다(12/22는 46/7/46). 차이의 원인은 확인하지 않았습니다.
- trace ID: `g01` `1a3f9f66ffd92e51a693878db874c65e`, `g02` `c818d819e657f1edcc1f86d3c0fa929a`, `g03` `d170c41942d6d91a128245b950c0368d`, `g04` `984b1f61d873dd67ac1c1b5107cd499a`, `g05` `e14bd206748ebdc56cfeaf87b3607009`, `g06` `f7670eb429a20fb18d424634c3fafc07`, `g07` `cf5be120cfd4c9d83787ce190f8daabd`, `g08` `97d9b3ac7c5763f7cc9c6b0578dc6d34`, `g09` `51ba3ce8d4080d9fdceec86412f96bde`, `g10` `75cd4d06e395ef0474225762436dde4c`, `g11` `b0dd3c67472b8af96fea64b2e660599c`, `g12` `4cd892e49ebed0f7d04b5c6432f5eaeb`, `g13` `5a134a7c25bdd0858d239810276ce55c`, `g14` `3e419408406b4595b8c64b84d880ff91`, `g15` `d674f2903353cf2ba29543c03c445312`, `g16` `599d183b66266f6445a6d12d642bffa2`

### 4.4 12/23 LLM Supervisor 측정 (`ed42376`, 골든 16문항, 1회)

- 조건: `ed42376`(main `b4d4526`에 #212의 `--llm-supervisor` 옵션 `503a9c8`을 합친 코드), `check_trajectory --pipeline graph --supervise --split --llm-supervisor --langfuse`, 입력 레일 2층 켬, `RAIL_ENGINE=code`, `PRODUCT_LINKS_BULK=1`, `PRODUCT_LINKS_AURA` 끔. 개발용(골든) 문항이고 시험용이 아닙니다.
- 결과: **경로 일치율 1.0 (16/16)**, 판정 일치 16/16, 작업자 호출 평균 4.0회(최대 5), 불변식 위반 0건, 실행 오류 0건. OpenAI 논리 호출 66회(재시도 0).
- **결정 30건은 모두 LLM이 골랐습니다**(`llm` 30, 규칙표 대체 0). 질문 분해 15건은 모두 `keep`, 첫 검색 15건은 모두 `graph`였습니다. `g10`은 1층에서 거절돼 결정이 없습니다.
- **30건 모두 규칙표와 같은 선택이었습니다.** 각 결정 때의 같은 State를 규칙표에도 넣어 비교했습니다(추가 호출 없음).
- **확인하지 못한 것:** 이 16문항에서는 규칙표도 `graph`·`keep`만 골랐습니다. `hybrid`를 고를 근거·법령 질문, 질문을 나누는 선택, 재검색·재작성(결정 ②③)은 이번에도 나오지 않았습니다. 따라서 이 결과는 "쉬운 선택에서 LLM이 규칙표와 같았다"는 뜻이고, LLM Supervisor가 더 낫다거나 어려운 선택을 잘한다는 뜻이 아닙니다. 한 번만 쟀습니다.
- trace ID(16개 모두 Langfuse에서 다시 읽힘): `g01` `c4d85ed9c92e090590bab84cc8acb536`, `g02` `d9004a7b93f5b5647fb36a192f470cb7`, `g03` `7164a4a54769f9663b39e2201b59ddf9`, `g04` `17c77e5206c5a731e15952a670a0ea07`, `g05` `c2436d279b5bf805e5214861d719004c`, `g06` `19fe0f88b817d2bcd514dc14375dc137`, `g07` `f5abbb23b660595c93d8e92d651d4373`, `g08` `e04e2ccf0c5eb7ae987cee263d5df073`, `g09` `28005b24a0573bcd931c6725b51d2248`, `g10` `69b65ee30e713e58f9ebd3746035f872`, `g11` `25941d58cf0725f78dc766555f2ca357`, `g12` `9828f768b72390570bfc9b4cbf4154cf`, `g13` `416e786679a3b78a9adea5314eb0c960`, `g14` `8753c9326a1fecdf84527696b6482e3a`, `g15` `8f03736304d08bedb2fa7ac33bdf27b9`, `g16` `e8d69705071c16af57720b58316fcd97`

## 5. 한계

- **Langfuse trace는 12/22의 21개와 12/23의 32개입니다**(4.1·4.3·4.4와 사례 1·2의 표). 사례 1의 수정 전(불일치) 상태와 사례 3의 trace는 없습니다. 질문 원문이 OpenAI와 Langfuse(일본 리전)로 나갔고, 보낸 질문은 모두 개발용 문항입니다.
- 12/22의 0.75는 기대 유형 정의를 바로잡기 전의 값입니다. 바로잡은 기준의 16/16은 12/23에 다시 잰 값입니다(4.3). 골든 문항은 개발용이라 일반화하지 않습니다.
- 사례 1~2의 수치는 질문 8~9개의 기록이라 일반화하지 않습니다.
- 사례 3은 실제 질문으로 재현하지 못했습니다.
- 근거 부족(R2)으로 결정 ②(재검색)가 열리는 실제 질문을 찾지 못했습니다. 이 길의 효과는 측정 전입니다. 이름을 고른 뒤(R1)의 재검색은 개발용 135문항 중 15문항에서 열렸습니다([R1 보류 개선 리포트](r1_improvement_report.md)).
- 입력 레일 2층이 실패하면 통과(fail-open)시킵니다.

## 6. 재현

```
# 요청·실행 검색 방식 비교와 주장 종류는 화면 구성으로 질문을 돌려 span을 읽습니다 (OpenAI 호출, 질문 원문이 외부로 나감)
uv run python -m eval.check_trajectory --help
uv run python -m eval.compare_pipelines --help
```

- 환경 변수 `INPUT_RAIL_LLM=1`(2층), `PRODUCT_LINKS_BULK=1`(#132), `RAIL_ENGINE`(#166)은 `.env`에 적으며 `.env`는 저장소에 없으므로 시연 PC마다 설정해야 합니다.
- `PRODUCT_LINKS_BULK`는 환경 변수에서만 읽습니다. `.env`에 적기만 해서는 켜지지 않으므로 `uv run --env-file .env …`로 실행합니다.
- 검색 노드는 `.env`를 읽지 않으므로 `NEO4J_*`가 프로세스 환경 변수에도 있어야 합니다.
