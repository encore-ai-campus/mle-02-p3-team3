# integration — 통합 (Supervisor·추적·앱)

세 에이전트(검색·추론·검증)와 입출력 레일을 **하나의 LangGraph로 이어 붙이는 곳**입니다.
각 에이전트의 로직은 `members/`에 있고, 여기에는 연결과 흐름 제어만 둡니다. 통합일에 함께 수정합니다.

## 파일

| 파일 | 오너 | 역할 |
|---|---|---|
| `supervisor.py` | 2 (추론) | 그래프 조립(`build_graph`), 시작 State(`initial_state`), 재검색·재작성·보류 분기 |
| `confirm_names.py` | 2 (추론) | 이름을 확정하지 못한 보류(R1)에서 후보를 고르는 Supervisor 결정과 코드 검사 |
| `tracing.py` | 3 (검증) | Langfuse 추적. `graph.invoke(state)` 대신 `run_traced(graph, state)`를 부르면 질문 한 번이 트레이스 하나로 남습니다 |
| `trace_reader.py` | 3 (검증) | 남은 기록을 터미널에서 읽는 도구(읽기 전용) |
| `app.py` | 1 (검색) | Streamlit 앱. 화면에 넣은 질문은 Langfuse 키가 있으면(환경 변수, 없으면 `.env`) `run_traced`로 돌립니다 |
| `tests/` | | Supervisor·추적·읽기 도구 시험 |

## 그래프 흐름

    input_rail ─┬ 거절 → output_rail
                └ 통과 → interpret ─┬ 해석 실패(R1)·날짜 불명(R4) → output_rail
                                    └ 통과 → search → check_period ─┬ 기간 중 기준 변경(R4) → output_rail
                                                                    └ 통과 → gate1

    gate1 ─┬ 통과 → reasoning → gate2 ─┬ 확정·보류 → today_note → output_rail
           ├ RETRY → count_retry → search      ├ RETRY(R5) → count_rewrite → reasoning
           └ HOLD  → today_note → output_rail  └ RETRY(그 외) → count_retry → search

- **LLM을 켠 실행은 처음 나온 HOLD(R1)를 `decide_names`로 보냅니다**(`build_graph(ask_names=...)`, 질문당 1회). Supervisor(LLM)가 코드가 만든 후보 중 사용자가 물은 이름을 고르면 그 후보로 한 번 다시 찾고, Gate 1·2를 처음처럼 지납니다. 못 고르면 R1 보류 그대로입니다. 고른 ID는 검색만 읽는 내부 칸(`confirmed`)으로 넘깁니다. 코드가 막는 것은 `confirm_names.py`와 `members/search/confirm.py`에 있습니다.

        gate1 ─ HOLD(R1) → decide_names ─┬ 이름 확정 → count_retry → search(확정한 후보로)
                                         └ 보류 → today_note → output_rail

- **입력 레일 2층(LLM 점검)이 켜져 있고**(`INPUT_RAIL_LLM=1` 또는 `build_graph(input_judge=...)`) 질문 해석 노드가 있으면 진입이 바뀝니다. 1층(키워드)을 먼저 돌리고, 통과한 질문만 `input_rail_llm`(2층)과 `interpret`를 **동시에** 돌린 뒤 `input_join`에서 합칩니다. 레일 결과가 먼저 적용되어, 2층이 거절하면 분석 결과(해석·기준일·보류 판단)는 State에 남기지 않고 출력 레일로 갑니다. 통과하면 분석 결과를 그대로 적용하고 위 흐름(해석 실패·날짜 불명 보류, 검색)으로 이어집니다. 두 노드가 같은 단계에 `verdict`를 함께 쓰면 LangGraph가 멈추므로, 분석 결과는 합류만 읽는 내부 칸(`entry_interpret`)에 담았다가 옮깁니다. 2층이 꺼져 있으면 위 그림 그대로입니다.

        input_rail(1층) ─┬ 거절 → output_rail                         (작업자 0회)
                         └ 통과 → input_rail_llm(2층) ┐
                                  interpret           ┘ 동시에 → input_join ─┬ 2층 거절 → output_rail  (분석 결과는 버림)
                                                                            └ 통과 → (해석 보류 또는 검색으로)

- **재검색은 질문당 최대 2회, 재작성은 1회**입니다. 상한을 넘으면 보류(`force_hold`)로 닫습니다.
- `input_rail`과 `output_rail`은 **고정 노드**입니다. `nodes`로 바꿔 끼우지 않고, 어느 길로 끝나든 사용자에게 보이는 문장은 마지막에 한 번 검사받습니다.
- **질문 분해는 Supervisor의 결정 ④입니다**(`build_graph(split=True)`, 화면은 LLM을 켠 실행). 질문 해석 뒤 `decide_split`이 나눌지 정합니다(`split`·`keep`, 허용 목록은 코드가 계산, 서로 다른 날짜가 둘 이상이면 `keep`). 나누면 `run_parts`가 분해기(LLM)로 하위 질문을 만들고, 코드 검사를 통과하면 하위 질문마다 분해를 끈 같은 그래프를 돌려 `parts`에 담습니다. 최상위 `verdict`는 비고 판정을 합치지 않으며, 하위 질문은 각자 입력·출력 레일과 Gate를 지납니다. 검사를 통과하지 못하면 `keep`을 기록하고 원문 그대로 진행합니다.
- 질문 해석(`interpret`)은 기본 그래프에서만 LLM을 씁니다. `nodes`를 직접 넘길 때는 `"interpret"`를 넣어야 하고, 넣지 않으면 단어 규칙(`check_as_of`)을 씁니다(시험이 LLM을 부르지 않도록).

## 규칙

- **State는 각자 자기 칸만 씁니다.** 이 폴더의 Supervisor가 쓰는 칸은 `retries`, `rewrites`(카운터 노드)와 `decisions`(결정 노드)입니다. 재검색 카운터는 이전 검색 결과로 쓴 `draft`도 비웁니다(남기면 재검색 뒤 Gate 1 통과가 비정상으로 읽혀 보류됩니다). 예외는 `force_hold`로, 상한을 넘은 RETRY가 새어 나왔을 때만 `verdict`를 HOLD로 바꾸는 안전망입니다.
- **`route`는 부작용 없는 순수 함수**입니다. 조건부 엣지는 State를 바꿀 수 없어서 횟수 증가는 카운터 노드가 맡습니다.
- **시작 State는 `initial_state(question, as_of, read_question=...)`로 만듭니다.** 질문 해석 노드를 쓰는 그래프는 `read_question=False`로 시작합니다. 그러면 `as_of`에는 화면에서 입력한 날짜만 담기고(없으면 `None`), 질문 속 날짜는 해석 노드가 읽습니다. 입력하지 않았는데 오늘 날짜를 넣으면 질문 속 날짜가 무시됩니다.

## 실행과 시험

    uv run pytest integration
    uv run ruff check integration

    # 추적 기록 읽기 (Langfuse 키 필요, 읽기 전용)
    uv run python -m integration.trace_reader                  # 최근 1시간 질문 10개
    uv run python -m integration.trace_reader --status HOLD    # 보류로 끝난 질문만
    uv run python -m integration.trace_reader <ID 앞 8자리>    # 한 질문의 노드별 기록

- 키(`LANGFUSE_*`)는 환경 변수 또는 저장소 루트 `.env`에서 읽습니다. 키가 없으면 추적 없이 그대로 실행됩니다.
- 키가 있으면 질문 원문과 답변이 Langfuse에 저장되니, 실제 사용자 입력을 받기 전에 접근 권한과 보존 기간을 확인하세요.
- 키가 있으면(환경 변수, 없으면 저장소 루트 `.env`) 앱 화면과 평가 실행이 기본으로 `run_traced`를 거쳐 기록을 남깁니다. 경로 평가만 `--no-langfuse`로 끌 수 있습니다.

## 더 읽을 것

- 에이전트별 설명: [`members/reasoning/`](../members/reasoning/README.md) · `members/search/` · `members/verify/`
- State·그래프 계약: [`shared/contracts/`](../shared/contracts/)
- 골든셋 평가: [`eval/`](../eval/README.md)
