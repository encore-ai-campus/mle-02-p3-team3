# members/verify — 검증 에이전트

> 담당: 오너 3 (유종혁)
> 이 문서는 "이 폴더가 무엇이고 어떻게 쓰는지"만 적습니다. 구현 현황과 체크리스트는 [STATUS.md](STATUS.md), 날짜별 기록은 [DEVLOG.md](DEVLOG.md)에 있습니다.

## 역할

답변이 근거에 맞는지 지키는 에이전트입니다. 검색이 가져온 근거와 추론이 만든 초안을 보고, **답변해도 되는지, 다시 해야 하는지, 확정하지 않고 보류해야 하는지**를 코드로 정합니다. 판정에 LLM을 쓰지 않습니다.

| 하는 일 | 설명 |
|---|---|
| Gate 1 | 초안을 만들기 전에 근거가 충분한지 봅니다. 성분이 확인됐는지, 근거 경로가 있는지, 기준일에 맞는지 등을 보고 통과·재검색·보류를 정합니다. |
| Gate 2 | 초안이 만들어진 뒤, 문장이 근거와 정해진 문장 틀(`shared/answer.py`)에 같은지 대조합니다. 다르면 재작성, 그래도 다르면 보류합니다. |
| 입력 레일 | 검색 전에 부적절한 질문(개인 복용 판단, 차단 회피 등)을 거절합니다. 마지막 안전망입니다. |
| 출력 레일 | 끝나기 직전에 사용자에게 보일 문장에서 "보장합니다" 같은 단정·효능 주장을 점검합니다. 마지막 안전망입니다. 키워드 규칙 위에 LLM 점검 층을 얹을 수 있고(기본 꺼짐), 얹어도 더 엄격해지기만 합니다. |
| 추적과 읽기 | 질문 한 번이 어떤 노드를 거쳐 어떻게 끝났는지 Langfuse에 남기고, 터미널에서 읽는 도구를 둡니다. (코드는 `integration/`에 있음) |
| 평가 지표 | 보류 정확도, 사유 코드 정확도 등 검증 쪽 지표를 계산합니다. 공통 평가 실행기(`eval/`)가 불러 씁니다. |

주된 방어는 Gate 1·2입니다. 레일은 키워드 규칙이라 놓치는 문장이 많아서, 앞단에서 막지 못한 것을 한 번 더 걸러 주는 보조 장치로만 봅니다.

## 읽는 칸과 쓰는 칸

공통 State(`shared/contracts/state.py`)에서 자기 칸만 읽고 씁니다. 다른 에이전트의 칸은 쓰지 않습니다.

| 노드 | 읽는 칸 | 쓰는 칸 |
|---|---|---|
| `input_rail_node` | `question` | `verdict`(거절일 때만) |
| `gate1_node` | `as_of`, `retrieval`, `retries` (경고 계산에 `draft`도 봄) | `verdict` (통과하면 비움) |
| `gate2_node` | `as_of`, `as_of_start`, `retrieval`, `draft`, `retries`, `rewrites` | `verdict` |
| `verify_node` | 위와 같음 | `verdict` (`draft`가 없으면 Gate 1, 있으면 Gate 2) |
| `output_rail_node` | `draft`, `verdict` | `draft`, `verdict` |

판정 상태는 `BLOCKED`, `NOT_LISTED`, `HOLD`, `REFUSED`, `RETRY`이고, 보류에는 사유 코드 R1~R7이 붙습니다. 코드의 뜻과 규칙 표는 [STATUS.md](STATUS.md)의 "판정 규칙"에 있습니다.

## 처리 순서에서의 위치

```
질문 → 입력 레일 → (질문 해석) → 검색 → Gate 1 → 추론 → Gate 2 → 출력 레일 → 답변
```

- Gate 1에서 근거가 부족하면 재검색(최대 2회), Gate 2에서 문장이 다르면 재작성(1회)으로 돌아갑니다. 상한을 넘으면 보류로 끝납니다.
- 거절과 보류를 포함해 **어떤 길로 끝나든 출력 레일을 지납니다.** 흐름을 고르는 일은 `integration/supervisor.py`가 맡고, 이 폴더는 각 노드의 판정만 만듭니다.

## 폴더 구조

| 경로 | 역할 |
|---|---|
| `agent.py` | `gate1_node`, `gate2_node`, `verify_node`, 단독 실행 |
| `tools/timeline.py` | 기준일에 성분이 지정 중인지·해제인지·지정 전인지 계산 |
| `tools/decide_hold.py` | Gate 1 규칙과 최종 `Verdict` 조립, 사용자에게 보일 문장 |
| `tools/check_claims.py` | Gate 2 주장 대조 |
| `tools/input_rail.py` | 입력 레일 I1~I5와 노드 |
| `tools/output_rail.py` | 출력 레일 O1·O3·O4·O5와 노드 |
| `tools/output_rail_llm.py` | 출력 레일 LLM 점검 층 (`shared/llm.py`로 호출, `OUTPUT_RAIL_LLM=1`일 때만 켜짐) |
| `tools/freshness.py` | 출처 최종 갱신일이 180일을 넘으면 경고 |
| `eval.py` | 검증 평가 지표 |
| `guardrails/` | NeMo Guardrails 설정. `keyword/`는 1층 키워드 규칙(LLM 없음), `llm/`은 입력·출력 2층 LLM 점검(지시문은 `llm/prompts.yml` 한 곳). `actions.py`가 규칙을 action으로 감싸고 `nemo_runner.py`가 부릅니다. 2층은 `RAIL_ENGINE=nemo`일 때만 NeMo로 돌고, 기본값은 지금처럼 코드 경로입니다 |
| `tests/` | 이 폴더의 테스트와 샘플(`fixtures/`) |
| `notebooks/` | 단계별로 눈으로 확인하는 실험 노트북 (`requirements-notebook.txt`로 환경 준비) |

이 에이전트와 같이 움직이는 코드는 다른 폴더에 있습니다.

| 경로 | 내용 |
|---|---|
| `integration/tracing.py` | `run_traced`: 그래프 실행을 Langfuse에 기록 |
| `integration/trace_reader.py` | 기록을 터미널에서 읽는 도구 (GET만 보냄) |
| `shared/answer.py` | 답변 문장 틀. 추론과 Gate 2가 같은 틀을 씁니다 |

## 실행

저장소 루트에서 실행합니다.

```
uv run python -m members.verify.agent                 # 샘플 State로 검증 노드 단독 실행
uv run python -m members.verify.agent <state.json>    # 직접 만든 State로 실행
uv run python -m pytest members/verify                # 이 폴더의 테스트
uv run ruff check .                                   # 린트
uv run python -m integration.trace_reader             # 최근 질문 기록 보기 (.env에 Langfuse 키 필요)
```

- 키는 `.env`에만 두고 채팅·Git에 올리지 않습니다. 키가 없으면 추적은 꺼지고 나머지는 그대로 실행됩니다.
- 출력 레일 LLM 점검 층은 `.env`에 `OUTPUT_RAIL_LLM=1`(과 `OPENAI_API_KEY`)을 적어야 켜집니다. 켜면 답변 문장이 OpenAI로 전송되고 NOT_LISTED·R4 답변과 거절마다 호출이 한 번 늘어납니다. 호출이 실패하면 키워드 결과만 쓰이고 Langfuse 점수 `output_rail_llm`에 failed가 남습니다. 꺼져 있으면 외부 호출이 없습니다.
- 노트북은 키 없이도 볼 수 있습니다. 순서는 `notebooks/01_verify_walkthrough.ipynb`부터입니다.

## 고칠 때 지킬 것

- **판정은 코드가 합니다.** 판정이나 보류 사유에 LLM을 넣지 않습니다. LLM을 쓰는 점검(출력 레일 점검 층)은 키워드 결과보다 더 엄격하게만 만들 수 있고, 실패하면 키워드 결과를 씁니다.
- **`shared/contracts`는 필드 추가만** 허용되고 PR과 3인 승인을 거칩니다. 이 폴더의 코드는 `verdict` 칸 밖을 쓰지 않습니다.
- 답변 문장 틀(`shared/answer.py`)이나 사용자 문구를 바꾸면 Gate 2와 출력 레일 테스트가 같이 깨지는지 확인합니다. 새 문구가 레일에 걸려 정상 답변이 막히는 일을 테스트로 막고 있습니다.
- 규칙을 추가하면 걸려야 하는 문장과 **걸리면 안 되는 문장**을 함께 테스트에 넣습니다.
