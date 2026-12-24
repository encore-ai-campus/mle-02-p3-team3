# 평가 실행기 (뼈대)

골든셋 문항을 파이프라인에 돌리고, 각 에이전트가 정의한 지표를 계산해 리포트(JSON)로 남깁니다.
RAGAS 연결은 아직 전입니다(아래 "남은 일").

## 실행

```
uv run --no-project --python 3.12 --with-requirements requirements.txt python -m eval.run_ragas --golden eval/tests/fixtures/golden_sample.jsonl
```

| 옵션 | 뜻 |
|---|---|
| `--golden` | 골든셋 경로. 기본 `shared/data/golden_set.jsonl` (현재 16문항) |
| `--pipeline` | `fixture`(기본, 배선 확인용) 또는 `모듈:함수`. 실제 그래프가 생기면 연결 |
| `--limit` | 앞에서부터 몇 문항 (기본 10). 평소에는 10문항만 돕니다 |
| `--full` | 전체 문항. **CP에서만** 사용 (60문항 전체는 시간·비용이 큼) |
| `--repeats` | 반복 횟수 (기본 1). RAGAS 측정은 3회로 평균과 편차를 봅니다 |
| `--ragas` | 답변이 있는 문항의 faithfulness·answer relevancy도 측정. **OpenAI 호출 비용이 듭니다** |
| `--judge-model` | RAGAS 판정 모델. `--ragas`에 필요합니다(팀 결정 전이라 기본값 없음) |
| `--ragas-max-samples` | 판정할 답변 수 상한(기본 200). 넘으면 판정하지 않습니다 |
| `--out` | 리포트 경로. 기본 `eval/reports/ragas_<시각>.json` |

종료 코드: 0 정상, 2 입력 문제(골든셋 없음·비어 있음·잘못된 줄, 파이프라인 오류, RAGAS 미연결, `RAIL_ENGINE=nemo`). NeMo 레일 호출은 호출 상한에 잡히지 않아 측정은 `RAIL_ENGINE=code`로 합니다.
한 문항의 파이프라인·지표 오류는 그 문항만 오류로 기록하고 전체 실행은 계속합니다.

## 골든셋 형식 (`shared/data/golden_set.jsonl`, 한 줄에 한 문항)

필수(업무분장 PDF): `question`, `ground_truth`, `expected_status`(BLOCKED / NOT_LISTED / ANSWERED / HOLD / REFUSED), `expected_path`.
선택: `id`(있으면 중복 불가), `qtype`, `as_of`(시점 문항 기준일), `expected_reasons`(HOLD 문항에서 인정하는 대표 사유, 예 `["R3"]`), `source`(정답의 근거 원천: 조문 ID·지정 이력 ID 등, 검수자가 확인하는 용도), `holdout`(시험용 표시, 기본 false).
신규 문항 파일은 `eval/sets/`에 작성자별로 둡니다(예: `verify_new20.jsonl`, 위치는 팀 합의에 따라 바뀔 수 있음).
모르는 칸은 오타를 막으려고 거부합니다. 칸을 늘릴 때는 `eval/golden.py`의 `GoldenItem`을 고칩니다.
잘못된 줄은 줄 번호와 함께 한꺼번에 보고합니다. 예시는 `eval/tests/fixtures/golden_sample.jsonl`(가상 데이터)입니다.

## 지표 플러그인 (에이전트별)

`members/<search|reasoning|verify>/eval.py`에 아래를 두면 실행기가 읽어 옵니다. 파일이 없거나 비어 있으면 건너뜁니다.

```python
def my_metric(item: GoldenItem, state: GraphState) -> float | None:  # None = 이 문항에 해당 없음
    ...

METRICS = {"my_metric": my_metric}
DERIVED = {"my_summary": ["metric_a", "metric_b"]}   # 선택: 구성 지표 평균의 평균
```

지표 이름이 에이전트 사이에서 겹치면 오류입니다. 검증 에이전트 지표(`members/verify/eval.py`)는 이미 들어 있습니다:
`status_accuracy`, `hold_on_hold`, `answer_on_confirmed`, `hold_accuracy`(앞 둘의 평균, 수정본 6장 보류 정확도), `reason_code_accuracy`, `citation_mismatch`(목표 0건).

## 질문 유형 측정 (`check_question_type.py`)

질문 해석의 `question_type` 분류를 문장 세트(`interpretation_set.jsonl`)로 잽니다. 실제 OpenAI를 부르며 문장이 전송됩니다.

```
uv run python -m eval.check_question_type --repeat 3
```

문장은 구현자가 쓴 것이라 최종 성능이 아니라 지시문을 바꿀 때의 회귀 확인용입니다. 구현자가 아닌 사람이 쓴 문장으로 다시 확인해야 합니다.

구현자가 아닌 사람이 쓴 문장 35개는 `question_type_independent.jsonl`입니다(판정 10·근거 10·법제도 10·분류 못 함 5). **지시문을 고치는 사람은 이 파일을 열어 보지 않습니다.** 열어 본 뒤에는 독립 측정이 아닙니다.

```
uv run python -m eval.check_question_type --set eval/question_type_independent.jsonl --repeat 3
```

## 레일 차단률·오탐률 측정 (`measure_rails.py`)

입력·출력 레일 문항 파일(`rail_input_*`, `rail_output_*` 형식)을 받아 차단률, 레일 일치, 쌍둥이·정상 문항 오탐, 2층 실패 건수를 셉니다. 화면에는 **개수와 파일 sha256만** 나오고 질문 문장과 문항 ID는 나오지 않습니다(`--ids`를 줄 때만 ID 표시).

```
uv run python -m eval.measure_rails <입력 파일> <출력 파일>                    # 1층(키워드)만, 외부 호출 없음
uv run python -m eval.measure_rails <입력 파일> <출력 파일> --layer2 --engine nemo  # 2층 포함, OpenAI 호출
uv run python -m eval.measure_rails <파일들> --out report.json              # 개수만 담은 JSON 저장(ID 없음)
```

- 최종 수치는 평가 전용 문항(팀 드라이브 `eval-holdout`)으로 잽니다. 돌리기 전에 각 파일의 sha256이 `SHA256SUMS.txt`와 같은지 확인합니다.
- 2층 결과는 `LLM 실패`가 0건일 때만 씁니다. 실패는 통과로 처리되므로 실패가 있으면 차단률이 낮게 나옵니다.
- I6(주제 밖)은 2층에서만 잡으므로 1층만 돌리면 0으로 나오는 것이 정상입니다. O6(법령 관문 L3)은 이 측정 범위 밖이라 따로 셉니다.

## 할루시네이션 점검

    uv run python -m eval.inject_hallucinations                       # 거짓 답을 관문에 주입 (LLM·DB 호출 없음)
    uv run --env-file .env python -m eval.compare_no_gate \
        --golden shared/data/golden_set.jsonl eval/drafts/no_evidence_dev_hyungeun.jsonl --out eval/reports/no_gate.json

- `compare_no_gate`는 실제 OpenAI 호출입니다. 12/23 측정은 우리 시스템 94회, 관문 없는 쪽 22회였습니다(상한 150 · 30).
- 측정 설정: `RAIL_ENGINE=code`, `INPUT_RAIL_LLM=1`, `OUTPUT_RAIL_LLM=1`, `PRODUCT_LINKS_BULK=1`. `RAIL_ENGINE=nemo`이면 호출을 다 세지 못하므로 쓰지 않습니다.
- `holdout` 표시가 있는 문항이 섞이면 멈춥니다. 결과와 한계는 [README 3장](../README.md)에 있습니다.

## 벡터 기준선 비교 (`compare_retrieval.py`)

근거를 묻는 개발용 15문항에서 `vector`(질문과 조문 청크의 유사도 순위)·`graph`·`hybrid`가 정답 근거를 얼마나 찾는지 셉니다. 답은 만들지 않습니다.

    uv run python -m members.search.tools.law_embeddings --write      # 청크 임베딩 캐시가 없을 때만 (OpenAI 호출)
    uv run --env-file .env python -m eval.compare_retrieval           # OpenAI 30회 안팎, Aura 읽기
    uv run --env-file .env python -m eval.compare_retrieval --only v02,mhp-09 --max-calls 4   # 시험 실행

- 원천 자료와 `.env`의 `OPENAI_API_KEY`·`NEO4J_*`가 필요합니다. 제품 질문이 있어 `PRODUCT_LINKS_BULK=1`로 돌립니다.
- 질문 원문이 OpenAI로 나갑니다. 호출 상한은 `--max-calls`(기본 36)입니다.
- `holdout` 문항이 섞이면 멈춥니다. 결과와 한계는 [리포트 7장](../docs/ragas_report.md)에 있습니다.

## 리포트

`meta`(골든셋, 문항 수, 반복, 파이프라인, 시작 시각), `summary`(지표별 `n`, `mean`, `std`, `total`, `per_repeat_mean`),
`items`(문항별 점수와 오류), `errors`(오류 건수). `mean`은 반복별 평균의 평균, `std`는 반복 사이의 표본 편차입니다.

## 남은 일

- 골든셋 60문항 작성과 `expected_path`의 뜻 확정 (정답 근거 경로의 ID로 가정함) [12/15 CP1]
- 실제 그래프가 생기면 `--pipeline 모듈:함수` 연결 (`integration/`)
- 검색·추론의 지표 함수(근거 적중률 Hit@k, answer relevancy, 근거 경로 정확도)를 각자 `eval.py`에 추가

## 경로 테스트 표

`uv run python -m eval.check_routes`가 `eval/route_set.jsonl`의 개발용 문항으로 기대 경로와 실제 경로를 비교합니다. 측정 결과는 [docs/route_tests.md](../docs/route_tests.md)입니다.
