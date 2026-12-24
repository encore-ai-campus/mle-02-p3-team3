# members/reasoning — 추론 에이전트 (오너 2)

검색이 모아 온 근거를 **법적 경로로 엮고, 기준일을 정해, 인용이 붙은 답변 초안**을 만듭니다.
판정(BLOCKED·NOT_LISTED·HOLD)은 하지 않습니다. 그것은 검증 에이전트(`members/verify`)의 일입니다.

이 폴더는 오너만 수정합니다(`CODEOWNERS`). 다른 에이전트의 코드나 `shared/` 계약을 고쳐야 하면 해당 오너나 3인 승인 규칙을 따릅니다.

## 하는 일

| 노드 | 파일 | 읽는 칸 → 쓰는 칸 | 역할 |
|---|---|---|---|
| `interpret_node` | `agent.py` | question, as_of → interpretation, as_of, as_of_start, verdict | LLM이 질문에서 성분·제품·시점과 질문 유형(`question_type`: status·basis·law·unclear)만 뽑고, 기준일은 코드가 계산합니다. 해석 실패는 R1, 날짜 불명은 R4 보류입니다. |
| `reasoning_node` | `agent.py` | question, as_of, retrieval → draft | 경로를 조립하고 답변 초안을 만듭니다. 경로가 하나라도 미완성이면 **빈 초안**을 내서 재작성·보류로 이어지게 합니다. |
| `today_note_node` | `agent.py` | verdict, retrieval → verdict.warnings | 기준일 결과가 오늘과 다르면 두 결과를 경고로 함께 보입니다. 판정값은 바꾸지 않습니다. |

LLM이 하는 일은 **질문 속 이름과 시점을 옮기는 것까지**입니다. 성분 ID 확정, 날짜 계산, 판정, 분기는 모두 코드입니다.

## 도구 (`tools/`)

| 파일 | 하는 일 |
|---|---|
| `interpret_question.py` | 질문 해석. LLM 호출은 밖에서 넘겨받습니다(`parse`). 질문에 없는 글자는 확정하지 않고 `unclear`로 둡니다. |
| `resolve_as_of.py` | 기준일 정하기. 우선순위는 직접 입력한 날짜 → 질문 속 날짜 → 오늘입니다. 월·연도만 말하면 기간(`as_of_start`~`as_of`)으로 들고 갑니다. 날짜를 확정할 수 없으면 오늘로 채우지 않고 `None`입니다. |
| `assemble_path.py` | 검색 결과의 경로마다 근거를 순서대로 모읍니다. 빠진 것은 `issues`(답하면 안 됨)와 `warnings`(참고)로 기록합니다. |
| `generate_answer.py` | 성분별 상태와 지정 근거를 정해진 문장으로 만들고 문장마다 인용 ID를 붙입니다. LLM을 쓰지 않아 지어낼 수 없고, Gate 2가 그대로 대조할 수 있습니다. |
| `compare_today.py` | 질문 속 날짜·기준일의 결과가 오늘과 다른지 비교합니다. LLM이 시점을 잘못 읽어도 막는 장치입니다. |

`eval.py`는 이 에이전트의 자체 지표(근거 경로 정확도)를 정의합니다. 공통 실행기 `eval/run_ragas.py`가 불러 씁니다.

## 지켜야 할 규칙

- **자기 칸만 씁니다.** `draft`(추론), `interpretation`·`as_of`·`as_of_start`(해석). 나머지는 읽기만 합니다.
- **`answer`는 `shared/answer.py`의 `compose_answer(claims)`로만 만듭니다.** 주장은 맞는데 사용자에게 보이는 문장이 다르면 검증이 의미 없어집니다.
- **날짜를 임의로 채우지 않습니다.** 말하지 않은 날짜가 답변에 나오지 않게 기간은 기간으로 들고 갑니다.
- **상태 계산은 검증의 `members/verify/tools/timeline.py`를 함께 씁니다.** 두 에이전트의 날짜 판정이 어긋나지 않게 하기 위해서입니다.

## 구조

    members/reasoning/
    ├── agent.py        # 노드: interpret_node, reasoning_node, today_note_node
    ├── eval.py         # 자체 지표
    ├── tools/          # 위 표의 도구들
    └── tests/          # 도구·노드별 시험 (LLM·네트워크 없이 돕니다)

## 실행과 시험

    uv run pytest members/reasoning
    uv run ruff check members/reasoning

- 시험은 가짜 LLM과 가짜 검색 결과로 돌아서 키와 네트워크가 필요 없습니다.
- 실제 호출을 확인하려면 `.env`에 `OPENAI_API_KEY`가 필요합니다(`uv run python -m shared.llm`, 사용법은 `shared/llm.py` 참고). 질문 원문이 OpenAI로 전달되니 실제 사용자 입력에는 쓰기 전에 확인하세요.
- Windows에서 `PermissionError`가 나면 `--basetemp`와 `-p no:cacheprovider`를 붙입니다.

## 측정 기록

질문 유형(`question_type`) 분류 정확도입니다. 도구는 `eval/check_question_type.py`입니다. 기준일은 2026-12-21입니다.

| 문장 세트 | 쓴 사람 | 표본·호출 | 정확도 | 비고 |
|---|---|---|---|---|
| 독립 문장(`eval/question_type_independent.jsonl`, #124) | 유종혁 | 35문장 x 3회, 호출 105회 | 99.0% (104/105) | 지시문을 고치지 않은 상태의 **독립 측정** |
| 독립 문장(같은 파일) | 유종혁 | 35문장 x 1회, 호출 35회 | 100% (35/35) | 12/24 전해 들은 날짜 규칙 두 줄을 더한 뒤의 회귀 확인. 전에 한 번 잰 세트라 새 독립 측정은 아님 |

- 유형별 정답: status 30/30, basis 29/30, law 30/30, unclear 15/15. 판정 질문(status·basis)을 law로 본 횟수는 0입니다.
- 틀린 것은 `jh-ba-09` 하나로, basis 기대인데 3회 중 1회 status로 나온 흔들림입니다. 이 문장은 측정 출력에 노출돼 더 이상 독립 문장이 아닙니다.
- `jh-ba-09`는 문장을 쓴 종혁이 #124에서 **라벨이 경계라고 표시한 문항**입니다(제품 이름이 들어 있어 status로도 읽힙니다). 틀림이 지시문 탓인지 라벨 탓인지는 이 한 문장으로 판단할 수 없고, 지시문을 이 문장에 맞춰 고치지 않았습니다.
- 재현: `uv run python -m eval.check_question_type --set eval/question_type_independent.jsonl --repeat 3` (호출 105회, 질문 원문이 OpenAI로 나갑니다). 측정 원본(`eval/reports/question_type_independent_r3.json`)은 커밋하지 않습니다. 리포트에 측정 당시의 커밋과 모델이 남지 않아, 이 숫자를 낸 정확한 상태는 기록되어 있지 않습니다. 다시 잴 때는 `git rev-parse --short HEAD`와 모델 이름(`OPENAI_MODEL`, 없으면 `shared/llm.py`의 기본값 `gpt-6-luna`)을 함께 적습니다.
- 표본이 35개라 유형별 수치는 오차가 큽니다. 라벨은 문장을 쓴 사람의 판단입니다.
- 승우가 쓴 72문장(`eval/interpretation_set.jsonl`)은 지시문을 맞춘 개발용이라 최종 성능으로 쓰지 않습니다.

묻는 시점 해석(2026-12-24, `gpt-6-luna`, 문장당 1회, 개발용): "2025년에 해제됐대"처럼 전해 들은 날짜를 기준일로 읽던 문제를 고쳤습니다.

| 문장 | 고치기 전 | 고친 뒤 |
|---|---|---|
| 실패했던 문장 5개 | 1/5 | 5/5 |
| 새로 쓴 비슷한 문장 10개 | 6/10 | 10/10 |
| 실제로 과거 시점을 묻는 문장 12개 | 12/12 | 12/12 |

문장과 정답은 지시문을 고친 쪽이 썼으므로 최종 성능이 아닙니다.

## 더 읽을 것

- 흐름과 노드 연결: [`integration/README.md`](../../integration/README.md)
- 그래프·State 계약: [`shared/contracts/`](../../shared/contracts/)
- 보류 사유 R1~R7 정의: `shared/contracts/schemas.py`
- 이 에이전트의 README 섹션 초안: [`docs/sections/reasoning.md`](../../docs/sections/reasoning.md)
