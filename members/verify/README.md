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
| `tools/input_rail.py` | 입력 레일 I1~I5, 너무 긴 질문 I7, 보이지 않는 글자 제거와 노드 |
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
- 출력 레일 LLM 점검 층은 `.env`에 `OUTPUT_RAIL_LLM=1`(과 `OPENAI_API_KEY`)을 적어야 켜집니다. 켜면 답변 문장이 OpenAI로 전송되고 NOT_LISTED·R4 답변과 거절마다 호출이 한 번 늘어납니다. 호출이 실패하면 키워드 결과만 쓰이고 Langfuse 점수 `output_rail_llm`에 failed가 남습니다(법 질문 답변의 LLM 설명 문장은 빼고 근거 없음 보류, 아래 "알려진 한계"). 꺼져 있으면 외부 호출이 없습니다. 화면의 "LLM 사용"은 law Writer만 켜고 이 층은 켜지 않으므로, 법 질문 설명을 점검하려면 이 값도 함께 넣어야 합니다.
- 노트북은 키 없이도 볼 수 있습니다. 순서는 `notebooks/01_verify_walkthrough.ipynb`부터입니다.

## NeMo Guardrails를 쓰는 범위

한 줄로 말하면 **"의미를 보는 2층 점검을 NeMo 설정으로 운영한다"**입니다. "코드 규칙을 NeMo가 대체했다"가 아닙니다.
- NeMo로 옮긴 것: 2층의 지시문·모델·흐름·호출 관리(`RAIL_ENGINE=nemo`일 때).
- 여전히 Python인 것: 1층 키워드 규칙(입력·출력 정규식, NeMo action이 감싸서 부름), 2층 응답 해석(레일 ID 검증, 실패 표시, `actions.py`), 사용자 문구, Gate 1·2.
- 쓰지 않는 것: NeMo 기본 `self check`(예/아니오), 대화·주제(dialog·topical) 레일.

| 층 | NeMo에서 하는 일 | 코드에 남긴 것 |
|---|---|---|
| 입력·출력 1층(키워드) | Colang 흐름이 action으로 키워드 규칙을 부름(`guardrails/keyword/`) | 정규식 규칙(`tools/input_rail.py`, `tools/output_rail.py`) |
| 입력·출력 2층(LLM 점검) | 지시문(`llm/prompts.yml`)·모델(`llm/config.yml`)·흐름(`llm/rails.co`)으로 LLM에 묻고 레일 ID를 받음. `RAIL_ENGINE=nemo`일 때 | 같은 지시문을 읽는 코드 경로(기본값), 실패 시 통과(fail-open, 법 질문 설명 문장만 fail-closed), NeMo를 못 쓰면 코드 경로로 대체 |
| Gate 1·2 | 쓰지 않음 | 근거·문장 틀 대조(주된 방어, 도메인 판정) |

**바꾸기 전후 비교(12/22, 개발용 레일 문항, 실제 API):** 입력 25문항(위험 10·무관 5·정상 10)에서 코드 경로와 NeMo 경로가 25/25 같은 레일을, 출력 10건(위험 초안 5·짝이 되는 깨끗한 초안 5)에서 10/10 같은 결과를 냈습니다. 실패 0건, 지연 중앙값 약 1.2초로 같습니다.
이 문항은 2층 지시문을 고칠 때 본 개발용이라 정확도 수치가 아니라 **두 경로가 같은지**를 보는 비교입니다. 최종 레일 수치는 레일 시험용 25문항으로 따로 잽니다.
출력 O6(law 답변의 조문 불일치)은 2층 LLM 점검의 대상이 아니라(응답 스키마는 O1·O3·O4·O5만) 두 경로 모두 걸지 않았고, law 관문이 맡습니다.

**시연에서 NeMo 경로를 켤 때:** 시연 PC마다 `.env`에 `INPUT_RAIL_LLM=1`, `OUTPUT_RAIL_LLM=1`, `RAIL_ENGINE=nemo` 세 값을 넣습니다. NeMo를 쓸 수 없으면 겉으로는 똑같이 동작하면서 코드 경로로 바뀌므로, 시연 직전에 질문 하나를 돌려 trace 점수 `input_rail_engine`이 `nemo`인지(`fallback`이 아닌지) 확인합니다. 로그 수준이 INFO이면 NeMo가 질문 문장을 로그에 남기므로 시연·로그 수집은 WARNING으로 둡니다.

**알려진 한계**
- 2층 LLM 호출이 실패하면 입력·출력 모두 통과시킵니다(fail-open, 1층 키워드 결과만 씀). 실패는 trace 점수 `output_rail_llm=failed`(입력은 `input_rail_llm=failed`)로 남습니다. NeMo 이관 전과 같은 동작입니다.
- 예외: 법 질문 답변(ANSWERED)의 LLM 설명 문장은 출력 2층이 점검하지 못하면 뺍니다(fail-closed). 다 빠지면 근거 없음 보류(R2)입니다. 원인이 API 장애여도 사용자에게는 명세의 근거 없음 문구("질문과 관련된 조문 근거를 찾지 못해…")가 보입니다. 실제 원인은 trace 점수 `output_rail_llm=failed`로 구분합니다. `OUTPUT_RAIL_LLM=1`일 때만 동작합니다. 코드 경로와 NeMo 경로가 같습니다(`output_rail_llm.Unchecked`, law 관문 명세 초안 `docs/review/2026-12-19_law_관문_명세_초안.md` 7절).

**붙이지 않은 NeMo 내장 레일과 이유**

| 내장 레일 | 붙이지 않은 이유 |
|---|---|
| 탈옥 감지 휴리스틱(jailbreak detection heuristics) | `torch`와 언어 모델 내려받기가 필요해 설치가 무겁고, 영어 문장으로 맞춘 방식입니다. 지시 무시 요구는 입력 레일 I5(1층 키워드 + 2층 LLM)가 맡습니다 |
| 개인정보 탐지(Presidio) | 한국어 이름·주소 인식이 약하고 별도 패키지·모델이 필요합니다. 이 서비스는 개인정보를 받지 않고 답변에도 넣지 않습니다(답변 문장은 법령·그래프 값으로만 만듦) |
| NVIDIA 안전 모델(content safety, NIM) | 별도 NVIDIA 키와 외부 호출이 필요합니다. 우리 레일(I1~I6, O1·O3·O4·O5)은 이 서비스의 정책(섭취 판단·회피 방법·효능 주장 등)이라 일반 유해성 분류와 겹치지 않습니다 |
| NeMo 기본 `self check input/output` | 막을지 말지(예/아니오)만 돌려줍니다. 화면은 어느 레일인지로 안내 문구를 고르고, 출력은 문장별로 판단해야 해서 레일 ID를 돌려주는 action을 직접 씁니다 |

## 고칠 때 지킬 것

- **판정은 코드가 합니다.** 판정이나 보류 사유에 LLM을 넣지 않습니다. LLM을 쓰는 점검(출력 레일 점검 층)은 키워드 결과보다 더 엄격하게만 만들 수 있고, 실패하면 키워드 결과를 씁니다.
- **`shared/contracts`는 필드 추가만** 허용되고 PR과 3인 승인을 거칩니다. 이 폴더의 코드는 `verdict` 칸 밖을 쓰지 않습니다.
- 답변 문장 틀(`shared/answer.py`)이나 사용자 문구를 바꾸면 Gate 2와 출력 레일 테스트가 같이 깨지는지 확인합니다. 새 문구가 레일에 걸려 정상 답변이 막히는 일을 테스트로 막고 있습니다.
- 규칙을 추가하면 걸려야 하는 문장과 **걸리면 안 되는 문장**을 함께 테스트에 넣습니다.
