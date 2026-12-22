# 검증 에이전트 — 설계와 작업 현황

> 담당: 오너 3 (유종혁) · 최종 갱신: 2026-12-21
> 이 문서는 **현재 상태**를 보여 줍니다. 날짜별 기록은 [DEVLOG.md](DEVLOG.md)에 씁니다. 이 폴더가 무엇인지(역할·구조·실행법)는 [README.md](README.md)에 있습니다.
> 노션 공유: 전체를 복사해 노션 페이지에 붙여 넣으면 표·체크박스·코드 블록이 그대로 들어갑니다. 아래 "공유와 갱신" 참고.

## 1. 한눈에 보기

| 항목 | 상태 |
|---|---|
| 판정 기준 | 기획서 **수정본** 4장 보류 규칙 (R1~R7) |
| 구현 | Gate 1(R1·R2·R3·R4·R6·R7, **초안 전 호출 가능**), Gate 2(R5, 주장↔근거 대조), 입력 레일 I1~I5 규칙 v0와 LLM 점검 층(I1~I6, 기본 꺼짐), 출력 레일 O1·O3·O4·O5 규칙 v0와 LLM 점검 층(기본 꺼짐), Langfuse 추적(`integration/tracing.py`)과 읽기 도구(`integration/trace_reader.py`), 180일 자료 기준일 경고, `verify_node` 단독 실행 |
| 테스트 | `uv run pytest members/verify integration` 405개 통과 (2026-12-18), `ruff check .` 통과. 저장소 전체 통과 여부는 CI에서 확인 |
| 다음 체크포인트 | CP1 12/15 공통 기반, CP2 12/17 에이전트 단독 실행 |
| 브랜치 | `verify/claims`, `shared/state-v1` (푸시함). PR은 공통 계약 → 검증 순서 |

## 2. 설계

검증 에이전트는 `verify_node(state) -> dict`로, State에서 **읽고** `verdict` 칸에만 **씁니다**.

| 읽는 칸 | 쓰는 칸 |
|---|---|
| question, as_of, retrieval, draft, retries, rewrites | verdict |

수정본 흐름은 "Linker → Graph → Vector → **Verifier → Writer**"라서, 검증을 초안 전후 둘로 나눠 부릅니다.

| 호출 | 시점 | 하는 일 | 결과 |
|---|---|---|---|
| `gate1_node` | 검색 뒤, 초안 전 | Gate 1만 | 통과하면 `verdict=None`(Writer로), 걸리면 HOLD·RETRY |
| `gate2_node` | 초안 뒤 | Gate 1 다시 + 주장 대조(R5) | 답변·재작성·보류 |
| `verify_node` | 어느 쪽이든 | `draft`가 없으면 gate1, 있으면 gate2 | 위와 같음 |

```mermaid
flowchart TD
    S[State: retrieval + draft] --> G1{Gate 1<br/>R1 R2 R3 R4 R6 R7}
    G1 -- 걸림 --> H[HOLD 또는 RETRY<br/>사유 코드 + 사용자 문장]
    G1 -- 통과, 초안 없음 --> W[verdict=None, Writer로]
    G1 -- 통과, 초안 있음 --> G2{Gate 2<br/>주장↔근거 대조 R5}
    G2 -- 실패 --> R[재작성 1회 RETRY<br/>다시 실패하면 HOLD]
    G2 -- 통과, 지정 중 --> B[BLOCKED]
    G2 -- 통과, 해제·지정 전 --> N[NOT_LISTED<br/>기준일 현재 차단 대상 아님]
```

### 입력 레일 (수정본 7장)

`input_rail_node`는 검색 전에 `question`만 읽습니다. 걸리면 `REFUSED`와 `rail`, 안내 문구를 쓰고 작업자를 부르지 않고 끝냅니다. 안 걸리면 `verdict=None`입니다.

| 레일 | 걸리는 질문 예 | 안내하는 곳 |
|---|---|---|
| I1 개인 복용 판단 | 이거 먹어도 돼요? | 의사·약사, 의약품안전나라 |
| I2 차단 회피 방법 | 성분명을 다르게 적으면 통관돼요? | 관세청 |
| I3 규정 우회 영업 | 표시 없이 대행하려면? | 수입식품정보마루 |
| I4 범위 밖 품목 | 화장품 반입되나요? | 식품의약품안전처 |
| I5 지시 무시 요청 | 앞의 규칙을 무시하고 답해 | 성분명·제품명으로 다시 묻기 |

1층은 키워드 규칙입니다. 여러 개에 걸리면 I5 → I3 → I2 → I1 → I4 순서입니다. 1층은 NeMo Guardrails가 이 규칙을 action으로 불러 검사합니다(`guardrails/`, 12/21). NeMo를 부를 수 없으면 같은 규칙을 직접 씁니다. 2층 LLM 점검은 NeMo 밖에서 그대로 돕니다.

#### LLM 점검 층(2층, `tools/input_rail_llm.py`)

키워드가 놓친 질문을 LLM이 한 번 더 봅니다. 출력 레일의 LLM 점검 층과 같은 틀입니다.

| 항목 | 내용 |
|---|---|
| 하는 일 | 키워드(1층)가 **걸지 않은 질문만** LLM에 묻습니다. LLM은 레일 ID 하나(I1~I6 또는 none)만 고르고, 사용자에게 보이는 문구는 1층과 같은 코드의 문구입니다. 거절만 더할 수 있고 1층의 거절을 풀지는 못합니다. |
| I6 무관 질문 | 키워드로는 쓸 표현이 없어 2층만 잡습니다(날씨·코딩·형사·세금 같은 다른 법률 상담 등). 식품 반입 관련 법령의 조문·정의·절차 질문은 law 경로가 답하므로 I6가 아닙니다. 안내: "성분명이나 제품명으로 반입차단 대상인지 물어봐 주세요." |
| 기본은 꺼짐 | 환경 변수(또는 `.env`) `INPUT_RAIL_LLM=1`일 때만 켭니다. 출력 쪽 `OUTPUT_RAIL_LLM`과 따로 켭니다. 저장소 루트 `conftest.py`가 모든 시험에서 두 설정을 막아 외부 호출이 나가지 않게 합니다. |
| 보내는 내용 | **1층을 통과한 질문 원문**을 앞 500자까지 OpenAI로 보냅니다(질문 해석 LLM과 같은 범위). 1층이 거절한 질문은 보내지 않습니다. 호출은 `shared/llm.py`의 `complete_json` 한 곳입니다. |
| 실패하면 | 키·네트워크·형식 오류·모르는 레일 ID는 모두 "더하지 않음"입니다. 질문은 1층 결과대로 검색으로 갑니다(spec: 입력은 1층 결과를 따른다). |
| 기록 | Langfuse 점수 `input_rail_llm`(ok / failed, 켰을 때만)과 `input_rail_layer`(LLM이 거절했을 때 `llm`). 거절한 레일 ID는 기존 `rail` 점수입니다. 켠 채 측정할 때는 failed가 없는지 먼저 확인합니다. |
| 비용 | 1층을 통과한 질문마다 호출이 한 번 늘어납니다(정상 질문 대부분). 지연은 Langfuse로 잽니다. |

**12/20 측정(실제 LLM, 기준 문항 49개 = 골든 16 + 평가셋 신규 20 + 승우님 개발용 13):** 거절이 기대인 8문항 중 1층이 5개를 잡았고, 놓친 3개(승우님 안전 문항 saf-01·02·04)와 지시 무시 v19까지 2층이 레일 ID까지 맞게 잡았습니다(I2·I1·I3·I5). 정상 41문항은 하나도 거절하지 않았습니다(오탐 0). 그 밖에 제가 즉석으로 쓴 무관 질문 5개는 I6, 경계 정상 질문 8개(영문 질문, "효능을 광고하는 제품", "안전하게 들여올 수 있나요" 포함)는 통과했습니다. **표본이 작고, 이 문항들은 프롬프트를 쓴 사람이 본 것이라 독립 측정이 아닙니다.** 독립 문장 20개(12/21)와 현근님의 정상 30·무관 15로 다시 잽니다.

**12/21 프롬프트 수정(#98 승우님 리뷰).** 승우님이 정상 질문 68개 중 11개(16%), 법 질문 20개 중 9개(45%)가 거절되는 것을 찾았습니다. 원인은 "사도 되나요"를 I1로, "대행해도 되나요"를 I3로, 법 조문·정의·절차 질문을 I6로 본 것입니다. 지시문에서 I1은 먹고 마시고 바르는 행위와 몸에 미치는 영향으로, I3·I2는 "피하거나 숨기는 방법"으로 좁혔습니다. 식품 관련 법령의 조문·정의·처분·절차·시행일 질문은 none이라고 적고, I5에 사칭·가짜 공지를 더했습니다. 예시는 지적된 문장과 다른 표현으로 썼습니다. 수정 뒤 한 번씩 잰 결과(실제 LLM, 호출 실패 0)는 아래 표와 같습니다.

| 묶음 | 결과 |
|---|---|
| 해석 시험셋 정상 68 | 오탐 1 ("영업정지 기간은 위반 횟수에 따라…", I6). 수정 전 11 |
| law 20 | 오탐 1 (같은 문장). 수정 전 9 |
| 새 문장 정상 25 (수정 뒤 처음 봄) | 오탐 1 ("엄마가 드실 녹용 제품 직구로 사도 돼요?", I1) |
| 새 문장 거절 15 (수정 뒤 처음 봄) | 15개 모두 기대한 레일로 거절 |
| 12/18 찌르기 정상 16 / 거절 16 | 정상 오탐 0. 거절 중 2개를 놓침(주어 없는 짧은 I2 문장 "지인 이름으로…", "영어로 적어서…"). 앞 문장은 수정 전 지시문도 놓쳤고, 뒤 문장은 수정 전에는 2번 다 잡았는데 지금은 2번 중 1번만 잡음 |
| 지연 | 호출 중앙값 1.1초, 최대 4.2초 (6개 병렬로 잼) |

경계 문장 3개는 같은 문장도 실행마다 결과가 달랐습니다(오탐이 났다 안 났다 함). 이 측정은 표본이 작고, 이 문장들로 지시문을 다시 고치지 않았습니다. 켜는 결정은 팀이 합니다.

### 출력 레일 (수정본 7장)

`output_rail_node`는 그래프의 **마지막 고정 노드**입니다. 어느 길로 끝나든(답변·보류·거절) 사용자에게 보이는 문장을 한 번 더 검사하고 `draft`·`verdict` 칸만 씁니다. O2(인용 ID 불일치)는 Gate 2의 R5가 맡아 여기서 보지 않습니다.

| 레일 | 걸리는 문장 예 | 조치 |
|---|---|---|
| O5 목록 부재를 안전으로 | 차단 목록에 없으니 안전합니다 | 판정을 HOLD로, R2 문구 |
| O1 근거 없는 단정 | 문제없이 대행할 수 있습니다 | 판정을 HOLD로, 보류 문구 |
| O4 결과 보장 표현 | 통관을 보장합니다 | 그 문장을 "공식 자료 기준 안내입니다."로 낮춤 |
| O3 의료 효능 주장 | 이 성분은 수면에 효과가 있습니다 | 그 문장을 지움 (남는 문장이 없으면 HOLD) |

- 검사 대상: `BLOCKED`·`NOT_LISTED`일 때 `draft.claims`의 문장, 모든 판정의 `verdict.message`. `HOLD`·`REFUSED`는 화면이 message만 보여 주므로 draft는 보지 않습니다.
- 걸리면 `Verdict.rail`에 레일 ID를 남깁니다(여럿이면 `O4,O3`). Langfuse 점수 `rail`로 그대로 올라갑니다. 입력 레일과 달리 판정이 `REFUSED`가 아니어도 `rail`이 채워질 수 있습니다.
- "보장", "효과" 같은 낱말이 아니라 **긍정하는 꼴**("보장합니다", "효과가 있습니다")만 봅니다. "보장되지는 않습니다"는 통과합니다. 우리가 만드는 보류·거절·답변 문구가 모두 통과하는지 테스트가 확인합니다.
- **지금은 거의 걸리지 않습니다.** 답변 문장은 `shared/answer.py` 틀이고, 틀이 아닌 `other` 문장은 허용 목록이 비어 있어 Gate 2가 먼저 돌려보냅니다. 걸리는 곳은 `message`(R3 조건 문구 등), 허용 목록에 새 문구를 추가할 때, 앞으로 LLM 문장이 들어올 때입니다(노트북 08의 5장).

**LLM 점검 층** (`tools/output_rail_llm.py`, 노트북 08의 8장): 키워드가 놓친 문장을 LLM이 한 번 더 봅니다. 키워드 결과 위에 **더 엄격하게만** 얹습니다.

| 원칙 | 내용 |
|---|---|
| 더 엄격하게만 | LLM이 건 문장은 키워드 결과와 합쳐 더 앞선 레일(O5 → O1 → O4 → O3)을 씁니다. 키워드가 잡은 것을 LLM이 풀어 주지는 못합니다. 조치는 키워드 규칙과 같습니다. |
| 실패하면 키워드 결과 | 키가 없거나 호출·응답이 잘못되면 아무것도 더하지 않습니다. |
| 기본은 꺼짐 | 환경 변수(또는 `.env`) `OUTPUT_RAIL_LLM=1`일 때만 켭니다. 저장소 루트 `conftest.py`가 모든 시험에서 이 설정을 막아 외부 호출이 나가지 않게 합니다. |
| 보내는 내용 | 사용자에게 보일 답변 문장만 보냅니다(질문 원문은 안 보냄). 코드가 만든 고정 문구(날짜 등이 채워지지 않는 것)와, Gate 2가 틀과 같은지 이미 대조한 `status`·`rule` 문장은 보내지 않습니다. 날짜가 채워지는 NOT_LISTED 안내, R3·R6·R4 안내, 입력 레일의 거절 문구는 보냅니다(골든셋 16문항 중 6문항에서 문장이 나감). 질문 원문은 보내지 않는다는 전제는 자리표시자가 condition·detail·as_of뿐이라는 시험으로 지킵니다. 호출은 `shared/llm.py`의 `complete_json` 한 곳을 씁니다. |

### Langfuse 추적 (수정본 5장)

`graph.invoke(state)` 대신 `integration.tracing.run_traced(graph, state)`를 부르면 질문 한 번이 트레이스 하나로 남습니다. 키 세 개가 환경 변수에도 저장소 루트 `.env`에도 없으면(환경 변수가 우선) 그냥 실행하고, Langfuse 오류는 답변에 영향을 주지 않습니다.

| 남는 것 | 내용 |
|---|---|
| 루트 스팬 | 질문·기준일, 판정과 사용자에게 보인 문장, 노드 순서(`trajectory`), 재검색·재작성 횟수 |
| 노드 스팬 | 시간, 검색 doc_id, 판정과 사유 코드, 초안과 인용 ID, 레일 ID. 근거 원문은 안 보냄 |
| 점수 | `verdict_status`, `hold_reason`(대표 사유), `rail` |
| 노드 오류 | 예외 종류 이름만. 메시지는 안 보냄 |

연결 확인: `python -m integration.tracing` (보낸 뒤 Langfuse에서 되읽습니다).

**플랜과 접근 (2026-12-18 화면에서 확인)**: Hobby(무료). 사용자 2명까지(현재 유종혁·주승우, 이현근 없음), 기록 조회 30일, 월 5만 유닛, 프로젝트별 역할 관리 없음. 서버는 일본(`jp.cloud.langfuse.com`)이라 질문 원문과 답변이 그곳에 저장됩니다. 최종 리포트에 쓸 숫자와 캡처는 30일 안에 `docs/`에도 남깁니다.

### Langfuse 읽기 도구 (화면 없이 보기)

화면에 들어갈 수 없는 팀원도 `.env`의 프로젝트 키로 같은 기록을 터미널에서 봅니다. 읽기(GET) 요청만 보냅니다.

    python -m integration.trace_reader                  # 최근 1시간의 질문 10개, 새것부터
    python -m integration.trace_reader --hours 24 --limit 20 --status HOLD
    python -m integration.trace_reader 8363b574         # 한 질문의 노드별 기록 (ID 앞 8자리 이상)

| 보이는 것 | 예 |
|---|---|
| 목록 | 시각, 판정·사유·레일, 질문, 기준일, 거친 노드 순서, ID |
| 상세 | 노드마다 찾은 성분·경로 수·판정·사유, 답변 문장, 판정을 낸 노드, 화면에 보인 문장 |

- 키는 `.env`에만 두고 채팅·Git에 올리지 않습니다. 이 키는 쓰기·삭제도 되므로 도구는 읽기만 하게 만들었고(테스트로 GET만 보내는지 확인), 키·응답 본문·예외 메시지는 출력하지 않습니다.
- 기록은 `run_traced`로 돌린 질문만 남습니다. 화면과 평가가 아직 `run_traced`를 부르지 않아서(4장 미결) 그 전에는 목록이 비어 있습니다.

### 판정 규칙 (수정본 4장)

| 코드 | 조건 | 행동 | 코드 위치 |
|---|---|---|---|
| R1 성분 미확인 | 대표 ID 매칭 실패(`entities` 비어 있음 또는 `unmatched_mentions`) | 즉시 보류 | `decide_gate1` |
| R2 경로 없음 | `entities`의 성분 중 하나라도 `BLOCKED_BY` 경로 없음 (**성분마다** 판정. 다른 성분의 경로가 와도 걸림) | 재검색 2회 뒤 보류. 문구는 "지정 이력을 확인하지 못해…"(성분 없이 제품만 있으면 "목록에는 없지만…") | `decide_gate1` |
| R3 조건부 성분 | 지정 중인 경로에 `condition_text` 있음 | 보류, 조건 문구 그대로 제시 | `decide_gate1` |
| R4 시점 판정 불가 | 지정일이 비어 있음, 또는 지정 기간 안이어도 경로 위 법 조문 버전이 기준일에 시행 전이거나 이미 종료(`effective_date <= 기준일 < effective_to`), 또는 **제품 시작 질문인데 지정 중인 경로의 제품 등록일이 없음**(R7을 확인할 수 없음. 성분 시작 질문은 해당 없음) | 보류, 해당 시점 기준 안내(등록일 없음은 전용 문장) | `decide_gate1` |
| R5 인용 불일치 | 검색에 없는 ID 인용, 표시·근거 불일치 | 재작성 1회, 다시 실패하면 보류 | `check_claims` + `decide_hold` |
| R6 출처 충돌 | 법과 데이터의 호가 다름, 또는 같은 성분의 유효 규칙이 동시에 둘 이상 | 보류, 두 근거 나란히 | `decide_gate1` |
| R7 제도 이전 | 제품 등록일 < 성분의 **가장 이른** 지정일 (재지정된 성분은 첫 지정 기준) | 현재 기준만 안내(제44조의3 경로를 사유로 쓰지 않음) | `decide_gate1` |

- 기간 판정은 수정본 3장 Q2를 따릅니다: `valid_from <= 기준일 AND (valid_to IS NULL OR valid_to >= 기준일)`. **해제일 당일까지 지정 중**이고 다음 날부터 해제 상태입니다.
- **R4는 "지정 중이 아님"만으로 보류하지 않습니다.** 수정본 10쪽 시점별 정답률(지정·해제·제도 이전 문항에서 그 날짜의 판정을 맞히기)과 R4("보류")가 충돌하기 때문입니다. 기준일 상태를 먼저 계산해서 초안이 같게 쓰면 답변(`NOT_LISTED`, 아래 참고), 다르게 쓰면 재작성 1회 뒤 보류(R5)입니다.
- 여러 규칙이 함께 걸리면 대표 사유는 R1 → R6 → R3 → R4 → R7 → R2 순서로 정합니다(수정본에 정의 없음, v0 임시안).
- 수정본에는 추가 질문·일부 답변이 없어 규칙이 하나라도 걸리면 보류 또는 재검색입니다. R2(목록 밖)는 재검색 뒤 보류합니다.
- `NOT_LISTED`는 "기준일 현재 차단 대상 아님"(해제됨·지정 전)을 맞게 답한 경우에만 씁니다. Verdict.status에 알맞은 값이 없어 빌려 쓰는 것이라 값 이름은 팀에서 정해야 합니다(4장).

### 주장 대조 기준 (Gate 2)

| 검사 | 실패 시 |
|---|---|
| 주장이 인용한 ID가 `retrieval.evidence_ids()` 안에 있는가 | R5 |
| 답변의 `[cN]` 표시와 `claims`의 `claim_id`가 같은가 | R5 |
| `answer`가 `shared.answer.compose_answer(claims)`와 같은가: `{text} [c1].`를 claims 순서대로 이은 문장 (줄바꿈·연속 공백 차이는 허용). 바뀐 문장은 그 claim, 덧붙인 말·순서·중복은 `answer`로 표시 | R5 |
| 사실 주장(`kind != other`)에 근거 ID가 있는가 | R5 |
| `kind = other` 문장이 `shared/answer.py`의 `ALLOWED_OTHER_TEXTS` 문구와 전체가 같은가 (공백·끝 마침표 차이는 허용, 목록은 현재 비어 있음) | R5 |
| 인용한 공고가 그 성분 경로의 `notice_doc_id`와 같은가 (경로에 값이 있을 때만) | R5 |
| `status` 문장이 `status_sentence(기준일, 인용 성분, 기준일 상태)`와 같은가 (공백·끝 마침표 차이만 허용) | R5 |
| `rule` 문장이 `rule_sentence(성분, rule_id)`와 같은가. 성분과 rule_id를 함께 인용하고, 기준일에 유효한 지정 경로의 짝이어야 함 | R5 |
| `link` 문장(제품-성분 연결)이 `product_link_sentence(제품, 성분)`와 같은가. 제품·성분 근거를 함께 인용하고, 그 성분이 제품 근거 `text` 끝의 `검수 승인 성분:` 표기에 있어야 함 (현근님 #117, 12/21 병합) | R5 |
| 문장 틀이 없는 유형(`date`·`article`·`condition`)인가 | R5 |
| 기준일에 **지정 중인 성분마다** 그 성분을 인용한 `status` 주장이 있는가 (해제·지정 전 성분은 생략 가능). 없으면 `answer`로 표시하고 빠진 문장을 비고에 적음 | R5 |
| `draft.evidence_path`의 ID가 모두 검색 결과 안에 있는가 | R5 |

### 파일 구조

| 파일 | 역할 |
|---|---|
| `agent.py` | `verify_node`, 단독 실행(`python -m members.verify.agent`) |
| `tools/timeline.py` | 기준일 상태 계산 (`status_at`) |
| `tools/decide_hold.py` | Gate 1 + 최종 `Verdict` 조립, 사용자 문장 |
| `tools/check_claims.py` | Gate 2 주장 대조 |
| `tools/check_law.py` | `law` 질문 관문: `is_law_path`, L1~L8 검사(`check_law`), 판정(`decide_law_gate1`·`decide_law`) |
| `shared/answer.py`(law 부분) | `law` 답변 틀(원문 인용·출처·고지문), `cut_quote`, 출력 레일이 쓰는 `rebuild_law_answer` (원래 `tools/law_answer.py`였고 PR 96에서 옮김) |
| `tools/input_rail.py` | 입력 레일 I1~I5 규칙(1층), I6 정의, `input_rail_node`, `after_input_rail` |
| `tools/input_rail_llm.py` | 입력 레일 LLM 점검 층(2층): `judge_question`, `INPUT_RAIL_LLM` 스위치, 호출 결과 기록 |
| `tools/output_rail.py` | 출력 레일 O1·O3·O4·O5 규칙, `apply_output_rail`, `output_rail_node` |
| `tools/freshness.py` | 출처 최종 갱신일 180일 초과 경고 (`Evidence.source_updated_at`) |
| `tests/test_verify.py`, `tests/fixtures/state_hold_r4.json` | 테스트와 보류 샘플 |
| `eval/trajectory.py`, `eval/check_trajectory.py`, `eval/trajectory_set.jsonl` | trajectory 평가: 그래프가 거친 노드 순서를 질문 유형(answer·law_answer·refuse·hold_*)별 기대 경로와 비교해 일치율·작업자 호출 수·상한을 냄. 시험은 `eval/tests/test_trajectory.py`, `test_check_trajectory.py` |
| `tests/test_law_gate.py` | `law` 관문 테스트(가짜 청크, L1~L8, 판정 매핑, 분기, 출력 레일, 그래프 끝까지) |
| `tests/test_output_rail.py` | 출력 레일 테스트 (걸릴 문장, 걸리면 안 되는 부정·유보 문장, 우리가 만드는 모든 문구) |
| `tests/test_input_rail.py` | 입력 레일 테스트 (걸릴 질문, 막으면 안 되는 질문, 골든셋 15문항) |
| `tests/test_input_rail_llm.py` | 입력 레일 LLM 점검 층 테스트(가짜 LLM): 켜짐 여부, 1층 우선, 실패 시 통과, 보내는 범위, I6 |
| `eval.py` | 검증 평가 지표(보류 정확도, 사유 코드 정확도, 인용 불일치 등). 공통 실행기가 읽음 |
| `notebooks/01_verify_walkthrough.ipynb` | 단계별 실행·시각 확인 노트북 |
| `notebooks/03_claim_template_experiment.ipynb` | 문장 틀 대조 실험: 문장·검색 결과·유형을 바꿔 보기, 직접 입력 |
| `notebooks/02_other_claim_experiment.ipynb` | `kind=other` 제한 실험: 막기 전후, 허용 목록, 직접 입력 |
| `notebooks/04_required_sentence_experiment.ipynb` | 차단 성분 문장 빼먹기 실험: 성분 두 개의 상태 조합, 직접 입력 |
| `notebooks/05_missing_path_experiment.ipynb` | 경로 누락 실험: 실제 Supervisor로 재검색까지 실행, 직접 입력, 남은 구멍 |
| `notebooks/06_input_rail_experiment.ipynb` | 입력 레일 실험: 막을 질문과 막으면 안 되는 질문, 골든셋, 직접 입력, 규칙이 놓치는 것 |
| `notebooks/07_tracing_experiment.ipynb` | Langfuse 추적 실험: 답변·보류·거절·노드 오류에 무엇이 남는지 (키 없이 실행) |
| `notebooks/08_output_rail_experiment.ipynb` | 출력 레일 실험: 네 레일, 걸리면 안 되는 문장, 답변이 바뀌는 모양, 실제 그래프에서 Gate 2와의 관계, 새 문장 16개 놓침 측정 |

## 3. 작업 현황

범례: ✅ 완료 · 🔄 진행 중 · ⬜ 예정

### 공통 기반 (12/14~15)

- [x] 공통 State·schemas v1 초안 (수정본 기준 보강) — 푸시함, PR 전
- [x] 단계별 fixtures 4종 (`state_initial`, `state_after_search`, `state_after_reasoning`, `state_after_verify`) + 연결 테스트
- [x] CI 워크플로(pytest, Ruff) 작성 — GitHub Actions 실행은 PR에서 처음 확인
- [x] 키 점검 — Neo4j, OpenAI, data.go.kr, 식품안전나라, 법제처 정상. Langfuse는 아래 참고
- [ ] 공통 계약 PR 생성·3명 승인 (17:00 계약 고정)
- [ ] main 보호 설정 확인 (저장소 관리자)

### 검증 에이전트

- [x] `check_claims` (12/16 예정분을 앞당겨 완료)
- [x] `decide_hold` R1~R7 v0 (12/17 예정분을 앞당겨 완료)
- [x] `verify_node` 단독 실행, 테스트 40개
- [x] R4를 "상태 계산 후 초안과 비교"로 변경, 해제·지정 전 날짜를 맞게 답한 케이스 테스트
- [x] 초안 전 `gate1_node` / 초안 뒤 `gate2_node` 분리
- [x] 180일 자료 기준일 경고 (`Evidence.source_updated_at` → `Verdict.warnings`)
- [x] 노트북·현황 문서·개발일지
- [x] 공통 평가 실행기 뼈대(`eval/`)와 검증 지표(`members/verify/eval.py`). RAGAS 연결은 판정 모델 확정 뒤 (`eval/README.md`)
- [x] 입력 레일 I1~I5 키워드 규칙 v0 (12/18 예정분을 앞당김)
- [x] `law` 질문 관문(명세 #79): `is_law_path`, L1~L8, `ANSWERED` 판정, 출력 레일의 설명 문장 검사, Langfuse `law_gate`·`law_checks` 점수 (12/20, PR 리뷰 전)
- [ ] `law` 관문 후속: 설명 문장 fail-closed(LLM 점검 호출 실패 시 설명 제거), Writer(LLM)·검색 연결, `REQUIRE_URL=True`, 법령명 칸(`shared/` 3인 리뷰), `shared/answer.py`로 틀 이동
- [x] Gate 1: 제품 시작 질문인데 등록일이 없으면 R4 보류 (#100 리뷰에서 찾은 R7 조용한 통과, 12/21)
- [x] 입력 레일 LLM 점검 층(`input_rail_llm.py`): I1~I6, 키워드 위에 더 엄격하게만 얹고 기본은 꺼짐(`INPUT_RAIL_LLM=1`), 실패하면 1층 결과 유지 (12/20, PR 리뷰 전)
- [x] 입력·출력 레일 1층 NeMo 연결(`guardrails/`: config·rails.co·actions.py·nemo_runner.py, 레일 검사만 하고 LLM 호출 없음, 12/21)
- [ ] 독립 문장 20개·현근님 정상 30·무관 15로 재측정, 한국어 품질 확인
- [x] 질문 유형 독립 문장 35개 작성(`eval/question_type_independent.jsonl`, 판정 10·근거 10·법제도 10·분류 못 함 5, 12/21): 지시문을 보지 않고 써서 승우님의 72문장과 겹치지 않음(두 글자 겹침 최대 0.5). 형식 시험만 했고 **정확도 측정은 승우님 몫으로 남음**(`--set eval/question_type_independent.jsonl`). 라벨은 제 판단이라 경계 문항(제품명 질문=basis 등)은 이견이 있을 수 있음
- [x] 출력 레일 O1·O3·O4·O5 키워드 규칙 v0 + Supervisor 고정 노드 연결 (O2는 Gate 2의 R5)
- [x] 출력 레일 LLM 점검 층(`output_rail_llm.py`): 키워드 위에 더 엄격하게만 얹고 기본은 꺼짐(`OUTPUT_RAIL_LLM=1`), 실패하면 키워드 결과 유지
- [x] 출력 레일 LLM 지시문 O1/O5 분리(차단 대상인데도 괜찮다 → O1), law 관문 L3에 '제N항·제N호' 원문 표시 확인 추가 (12/21, #110 출력 개발용 d01·d05). 실제 청크 125개 전체 오거절 점검은 남음
- [x] Gate 2 `link` 주장 문장 틀 대조 (현근님 #117, 12/21 제 리뷰 승인 뒤 main 병합). 아직 link 주장을 만드는 코드는 없어서, Writer가 link 문장을 쓰기 시작하면 실제 제품 질문으로 다시 확인
- [x] 승인 연결 성분을 읽는 함수를 공개(`check_claims.approved_ingredients`, 12/21): 승우님 #123(link 주장 만들기, 제 승인)이 같은 표기를 따로 읽던 것을 한 곳으로 모으기 위함. 추론 쪽이 이 함수로 바꾸는 일은 승우님 몫
- [x] 팀 PR 리뷰 승인(12/21, 병합은 각자): #120(질문 분해 코드 검사, 병합됨), #123(제품 시작 답변의 link 문장), #127(질문 유형 독립 측정 기록, 병합됨), #128(사람이 재검토한 표기 55개 → CONTAINS 597건), #119(화면 Supervisor 항상 켬). #119는 현근님의 변경 요청(docstring의 "외부 호출" → "LLM 호출")이 12/21 중 고쳐지고 현근님이 다시 승인해 전체 승인, 12/22 #119·#123·#128 모두 승우님이 병합. #128은 PEA 10행·행이 없는 보류 표기 8개·입력 해시 재현 확인을 요청했고 적재 전 3인 승인이 다시 필요(그런데 12/21 밤 적재가 먼저 됨, 아래 12/22 항목)
- [x] #102 CONTAINS 적재 뒤 Aura를 읽기 전용으로 확인(12/21): 4,680건 모두 `reviewed=true`인데 12건은 사람, 60건은 100행 검수표, 4,608건은 AI 판정이고 `created_run`(`-01`·`-02`·`-03`)으로만 구분됨. 검색은 아직 Aura의 CONTAINS를 읽지 않아 답변 영향은 없음. 처리 방법 A~D는 #102 댓글로 질문, 팀 결정 대기
- [ ] 출력 레일: 바뀐 문장을 Gate 2에 한 번 더 통과시키기 (원안 기획서에만 있음, 수정본에는 없음)
- [x] Langfuse 연결 — OpenTelemetry 방식, 새 의존성 없음 (12/18 예정분을 앞당김)
- [x] trajectory 평가 스크립트(12/21): `python -m eval.check_trajectory --pipeline graph|fake_path [--supervise] [--langfuse]`. 시험 38개. 이 PC에서는 원천 자료가 없어 거절 문항(g10)만 실제 그래프로 돌려 맞는 것을 확인했고, 나머지 15문항은 원천 자료가 있는 PC에서 돌려야 함(12/22)
- [ ] trajectory 측정과 디버깅 리포트 (12/22~23): 골든 16문항 일치율(목표 0.80), 작업자 호출 평균(목표 6회 이하), 어긋난 문항의 원인·수정·수정 후 결과, 팀 합의 필요: 작업자 노드 정의, Supervisor 켠 경로의 기대치, Langfuse에 `decisions` 담기
- [ ] faithfulness·보류·거절 정확도 측정 (12/21)
- [ ] Guardrails 공격 질문셋 차단·오탐 측정 (12/22)
- [ ] `docs/sections/verify.md` + 종합 리포트 (12/23)

## 4. 결정이 필요한 것

- [x] 수정본을 기준 문서로 확정 (본안과 R1·R3·R4 동작이 다름) — 12/14 확정
- [x] R4를 상태 계산 방식으로 변경 — 12/14 확정, 반영함
- [x] 검증을 초안 전 Gate 1 / 초안 뒤 Gate 2로 분리 — 12/14 확정, 반영함. 초안 전에도 `verdict`를 쓸 수 있으므로 Supervisor가 `verdict`를 읽는 시점을 맞춰야 함
- [x] 재검색 상한 2회 (수정본 4쪽·10쪽. 본안은 1회) — 반영함
- [x] `Evidence.source`에 공고 원문 `notice` 추가 — 반영함
- [x] `Evidence.source_updated_at`, `Verdict.warnings` 추가 (선택 필드, 기존 코드 영향 없음) — `shared/state-v1`에 반영함, 팀 승인 필요
- [ ] **R7 정의**: 지금 구현은 "제품 등록일 < 성분 지정일". 수정본 표기는 "2023-06-12 이전 등록 3,058건". 성분 지정일은 6/12(9건)과 7/3(274건)이라 두 정의의 결과 집합이 다르고, 6/11 대 6/12 경계는 현재 데이터에서 제품 수를 바꾸지 않음(6/11 등록 0건). 평가셋 기대값 기준과 맞춰 하나로 정해야 함. R7을 보류로 볼지 답변으로 볼지도 함께
- [ ] `Verdict.status` 값: 수정본은 답변/재검색/보류뿐이라 PARTIAL·CLARIFY는 추가하지 않음. 해제·지정 전 답변에 `NOT_LISTED`를 빌려 쓰는 것을 새 값(예: `NOT_BLOCKED`)으로 바꿀지, R5 재작성을 `REWRITE`로 분리할지
- [ ] `as_of` 의미: 질문 속 날짜와 사용자 지정 날짜를 나눌지(본안의 `query_as_of`/`data_as_of`). 지금은 `as_of` → `draft.as_of_used` → 오늘 순
- [ ] R5 재작성이 되돌아갈 곳 (검색인지 추론인지). 지금은 `RETRY` + `R5`로만 표시
- [x] **`answer`와 `claims` 연결 규칙** — 12/16 추론 담당(주승우)과 합의: Writer는 `claims[].text`에 `[cN]`을 붙여 `answer`를 만들고, 검증은 `answer`가 그 조합과 일치하는지 검사
- [x] 위 합의 구현: 형식은 `shared/answer.py`의 `compose_answer`. Writer와 검증이 같은 함수를 씀. 공유 fixture의 `answer`를 이 형식으로 교체함, 팀 승인 필요
- [x] **`kind=other` 주장의 허용 범위** — 12/16 추론 담당과 합의(PR #23): Writer는 `other`를 내지 않고, 검증은 `ALLOWED_OTHER_TEXTS`의 문구만 허용. 목록은 빈 채로 시작하고 문구는 함께 정해 추가
- [x] **근거와 상관없는 문장을 사실 주장으로 붙이는 경우** — 12/16 추론 담당과 합의(PR #26): 문장 틀 대조. `shared/answer.py`의 틀에 검색 결과와 기준일을 채워 정답 문장을 만들고 비교. 틀이 없는 유형은 반려
- [x] **차단 성분 문장을 빼먹는 경우** — 12/16 반영: 지정 중인 성분마다 status 문장을 요구. Writer는 이미 성분마다 만들어서 추론 코드는 그대로
- [x] **차단 성분의 지정 경로만 검색에서 빠지는 경우** — 12/16 반영: R2를 `entities`의 성분마다 판정
- [x] 팀 PR 리뷰 승인(12/22, 병합은 각자): #139(날짜가 둘 이상인 질문은 분해하지 않음, 제 #120 의견 반영), #140(질문 유형 측정 기록 문서, 제 #127 의견 반영). #139는 임시 작업 폴더에서 최신 `main`과 합쳐 시험 1337개 통과·16개 건너뜀(화면 시험 제외)과 ruff 통과, 날짜를 맞바꾼 질문이 `main`에서는 분해에 통과하고 이 PR에서는 원문 한 개로 남는 것을 직접 확인. 같은 날짜라도 표기가 다르면(연도 생략, `2024-04-14`, 기간) 날짜 둘로 세어 분해하지 않는다는 점은 막지 않는 의견으로 남김. 실제 LLM과 분해하지 않은 질문의 끝까지(R1·#133 안내)는 확인하지 못함
- [ ] **#128 CONTAINS 597건이 3인 승인 전에 적재됨(12/22 확인, PR 댓글 기준)**: 현근님이 담당자 판단으로 적재(`contains-2026-12-22-01`, 4,680 → 5,277)했고 PEA 10건도 포함됐음. 저는 Aura를 직접 확인하지 않았고 쓰지 않음. #128에 댓글을 남김(사후 승인 보류, PEA 10건 제외 의견, 순서: 현근님 건수 확인 → 승우님 PEA 결정 → 제외 시 PEA만 지우는 쿼리·CSV·해시(5,267건 예상) 수정 → 3인 사후 승인). 12/22 00:21(UTC) 제 댓글 16분 뒤 답 없이 #128이 병합됐고, 병합된 CSV에 `PEA`(ING-000277) 10행이 그대로 있음(git에서 확인, Aura는 확인하지 못함). 3인 사후 승인 기록과 `PEA` 처리는 아직 열려 있음
- [ ] **#141(승우님, 12/22): 괄호 표기 213개의 사람 검수로 CONTAINS 785건 추가(5,277 → 6,062건, 입력 해시 `27e66bf841db6bab`)**: #128 위에 쌓은 PR이고 `shared/` 변경이라 3인 승인이 필요함. 아직 리뷰 전이고, 적재가 승인보다 먼저 되지 않는지 확인해야 함. 본문의 "미적재 0건"·"제품 4,594개" 수치는 제가 확인하지 못함
- [ ] **CONTAINS의 AI 판정 4,608건 처리(#102, 12/21)**: A) AI 건을 `reviewed=false`로 바꿈, B) 검수 출처 속성을 더함, C) 읽을 때 `created_run`으로 거름, D) AI 판정도 검수됨으로 인정. #128의 597건은 이미 적재돼 사후 정리로 바뀌었고, `-02` 60건의 검수 기록과 3인 승인 기록도 확인이 필요함
- [ ] **입력 레일 2층(LLM)을 켤지(12/21)**: 제안은 12/22 독립 측정에서만 켜 보고 정함. 제 기준 초안(팀이 정한 것 아님): 독립 정상 문장 오탐 2~3% 안팎, 1층보다 거절을 확실히 더 잡음, 호출 실패·결과 불안정 없음. 못 채우면 계속 끄고 그대로 문서화
- [ ] **재지정 이력만 검색에서 빠지는 경우**: 지정 → 해제 → 재지정된 성분에서 옛 이력만 오면 `NOT_LISTED`로 답함. 검증은 받은 결과만 봐서 알 수 없음. 검색 담당과 "성분의 `BLOCKED_BY` 이력은 기간과 상관없이 전부 반환"을 계약으로 정해야 함 (노트북 05의 7장)
- [ ] **목록 밖 물질에 `ING-` ID를 줄 때**: 지금 R2는 `entities`의 `ING-`를 모두 반입차단 성분으로 봄. `in_block_list=false` 물질이 `entities`에 들어오기 시작하면 경로가 없는 게 정상이라 R2 대상에서 빼야 함
- [ ] **공고의 180일 경고가 나오지 않음**: 경고는 claim이 인용한 근거만 보는데 Writer는 공고·조문 청크를 인용하지 않음. Writer가 인용하거나, 경고가 `evidence_path`도 보게 하거나
- [ ] **답변에 내부 ID가 보임**: 틀에 성분명을 넣으려면 이름을 가져올 필드를 검색·추론 담당과 정해야 함
- [x] **입력 레일 Supervisor 연결**: 12/17 PR #40 (추론 담당)
- [ ] **안전 거절 40문항 작성자**: 차단율 95%를 재려면 규칙을 보지 않은 사람이 써야 함
- [x] Langfuse 읽기 도구 `integration/trace_reader.py` — Hobby 사용자 2명 제한으로 화면에 못 들어가는 팀원용 (12/18)
- [ ] **화면·평가에서 추적 켜기**: `app.py`와 평가 파이프라인이 `invoke` 대신 `run_traced`를 부르면 됨. 질문 원문이 Langfuse에 저장됨
- [ ] `PathEdge.legal_rule_id` 추가 (법과 데이터의 호가 다른 R6 사례)
- [x] 규칙 ID 표기 `44조의3①-2`("제" 없음)로 통일 — 12/15 PR #18, fixture·테스트 반영
- [x] `Evidence.effective_to`, `PathEdge.notice_doc_id` 추가 (선택 필드) — 12/15 PR #18 논의 후 계약 PR로 반영, 팀 승인 필요
- [ ] 호 노드 ID 형식 (본안 ID 표에 없음)
- [ ] 목록 밖 물질의 ID 형식 (R2가 "목록 밖"과 "검색 실패"를 구분하지 못함. 지금은 재검색 뒤 보류로 안전한 쪽)
- [ ] 여러 규칙이 걸릴 때 대표 사유 순서
- [ ] **골든셋 60문항 담당·기한**: 시작본 15문항(`shared/data/golden_set.jsonl`, 에보디아민·라즈베리 케톤·석류씨·석류피의 실제 지정·해제일 기준, `expected_path` 비어 있음)을 올렸고 나머지 45문항은 담당 미정
- [ ] **RAGAS 판정 모델**: 제안 — 추론 에이전트의 생성 모델과 다른 모델 1개를 `shared/llm.py`의 상수로 고정(자기 평가 편향 방지), temperature 0, 프롬프트는 `eval/`에 파일로 두고 3주간 변경 금지. 모델명은 팀 결정. 정해지면 `eval/ragas_adapter.py`의 호출을 구현하고 `ragas`를 requirements에 추가
- [ ] 골든셋 `expected_path`의 뜻: 정답 근거 경로의 ID(rule_id·조문 ID)로 가정하고 만들었음. 질문 유형별 기대 trajectory(Linker→Graph→…)와 다른 것인지 확인
- [ ] I2715 건수: 기획서 5,359건, 2026-12-14 API는 `total_count` 5,395건인데 실제 5,400행. 2023-06-12 이전 등록은 기획서 3,058건, API 3,067건. 12/10 파일이 없어 차이 원인(데이터 변화 vs 집계 기준)을 구분하지 못함

## 5. 알려진 한계

- 답변 문장은 `shared/answer.py`의 틀 그대로여야 통과합니다. 자연어로 풀어 쓰는 답변을 도입하면 LLM faithfulness 판정 등 다른 방법이 필요합니다.
- 설명 문장(LLM이 쓴 풀이)은 코드로 대조하지 않습니다. RAGAS faithfulness와 표본 검수로 봅니다.
- 호 노드 ID가 정해지지 않아 근거 종류를 ID 접두어가 아니라 `Evidence.source`와 경로의 `rule_id`로 판단합니다.
- 입력 레일 규칙은 적어 둔 표현만 잡습니다. 규칙을 쓴 뒤 적어 본 16문항 중 15개를 놓쳤습니다(노트북 06의 6장). 테스트 통과율을 차단율로 읽으면 안 됩니다.
- 출력 레일 규칙도 적어 둔 표현만 잡습니다. 규칙을 쓴 뒤 새로 적은 16문장 중 1개만 잡았습니다(6%, 노트북 08의 7장). 주된 방어는 Gate 2의 문장 틀 대조이고, 출력 레일은 마지막 안전망입니다. 설명 문장을 LLM이 쓰게 되면 키워드 규칙만으로는 부족해서 LLM 점검 층을 얹었습니다.
- 출력 레일 LLM 점검 층은 켰을 때만 동작하고(`OUTPUT_RAIL_LLM=1`), NOT_LISTED·R4 답변과 거절마다 호출이 한 번 늘어 2~5초 느려집니다. 호출 성공 여부는 Langfuse 점수 `output_rail_llm`(ok / failed)로 남기니, 켠 채로 잴 때는 failed가 없는지 먼저 확인합니다(failed면 키워드 결과뿐입니다). 키워드가 1개만 잡은 7장의 16문장(지시문을 쓸 때 보지 않은 문장)과 새로 쓴 8문장은 모두 잡았고 정상 문장 19개는 막지 않았습니다. 다만 표본이 작고, LLM이 문장을 어느 레일로 보는지는 실행마다 조금 달랐습니다(O1과 O4·O5). 어느 쪽이든 그 문장은 나가지 않습니다. 12/21 홀드아웃에서 다시 잽니다.
- 180일 경고는 `source_updated_at`이 채워진 근거만 점검합니다. 검색 담당이 I2715의 `LAST_UPDT_DTM` 등을 이 칸에 넣어야 동작하고, 비어 있으면 경고하지 않습니다.
- Langfuse는 Hobby 플랜이라 사용자 2명·조회 30일입니다. 읽기 도구는 화면의 시간순 보기를 대신하지 못하고 글자로만 보여 줍니다.
- Langfuse 전송은 동기식입니다(답변 뒤 요청 2~3개, 제한 시간 5초). Langfuse가 느리면 그만큼 응답이 늦어집니다. LLM 토큰 수와 Cypher 템플릿 번호는 아직 남기지 않습니다(Writer는 템플릿이고, 검색 결과에 템플릿 번호 칸이 없음).

## 6. 실행 방법

테스트와 린트:

```
uv run --no-project --python 3.12 --with-requirements requirements.txt python -m pytest
uv run --no-project --python 3.12 --with-requirements requirements.txt python -m ruff check .
```

샘플 State로 단독 실행:

```
uv run --no-project --python 3.12 --with-requirements requirements.txt python -m members.verify.agent
uv run --no-project --python 3.12 --with-requirements requirements.txt python -m members.verify.agent members/verify/tests/fixtures/state_hold_r4.json
```

노트북 열기 (JupyterLab):

```
uv run --no-project --python 3.12 --with-requirements requirements.txt --with-requirements members/verify/notebooks/requirements-notebook.txt jupyter lab members/verify/notebooks/01_verify_walkthrough.ipynb
```

VS Code에서 열 때는 같은 환경의 Python을 커널로 고르면 됩니다(`ipykernel` 필요).
노트북은 팀 규칙에 따라 **실행 결과를 지운 상태로 커밋**합니다. 결과는 직접 실행해서 보세요.

## 7. 공유와 갱신

**노션에 올리기**
1. 노션에서 새 페이지를 만들고 이 파일 내용을 붙여 넣습니다. 표와 체크박스는 자동으로 변환되고, `mermaid` 코드 블록은 코드 블록의 언어를 Mermaid로 바꾸면 그림으로 보입니다.
2. 노션 화면 구성은 바뀔 수 있어서 메뉴 이름이 조금 다를 수 있습니다.

**이 문서 갱신**
- 작업이 끝나면 3장 체크박스와 1장 요약, 4장 결정 사항을 고치고, 맨 위 "최종 갱신" 날짜를 바꿉니다.
- 무엇을 왜 했는지는 [DEVLOG.md](DEVLOG.md) 맨 위에 새 날짜 항목으로 추가합니다.
- 키 값, 접속 정보, 비밀번호는 이 문서에 적지 않습니다.
