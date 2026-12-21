# 🐾 해외직구 반입차단 근거 추적 GraphRAG

> 한 줄 소개: 식약처 해외직구 반입차단 성분·제품 데이터와 관련 법령 조문을 그래프로 엮어, "이 제품이 왜, 어느 법 때문에,
> 언제부터 막히는가"를 **근거 경로와 기준일을 붙여 답하고**, 근거가 부족하면 단정하지 않고 보류하는 GraphRAG 시스템입니다.

🔗 데모: 로컬 실행 (Streamlit 앱은 개발 중) · 📊 발표자료: 준비 중 · 📓 팀 노션: 준비 중

> ⚠️ **현재 개발 중인 프로젝트입니다 (2026-12-21 기준).** 완성된 서비스가 아닙니다. 성분·제품 질문과 법·제도(law) 질문이 화면까지 도는 길은 있지만, 벡터 검색과 제품-성분 연결 전체는 아직 붙지 않았습니다.
>
> | 구분 | 상태 |
> | --- | --- |
> | ✅ 구현됨 | 공통 State 계약, Neo4j 스키마와 적재 스크립트, 검증 Gate 1·2(R1~R7)와 law 관문, 입력·출력 레일(키워드 규칙 + LLM 점검 층, 점검 층은 기본 꺼짐), 질문 해석(LLM), Supervisor 정책(규칙표 모드, 기본 꺼짐), law Writer(기본 꺼짐), 성분명 후보 안내, Langfuse 추적, 골든셋 16문항과 평가 실행기, 최소 Streamlit 화면 |
> | 🔧 진행 중 | 조문 청크 임베딩·벡터 인덱스(Aura 적재는 3인 승인 필요), 제품-성분 연결을 읽는 검색, 평가셋 확장, 측정 |
> | ⏳ 예정 | 멀티홉 경로 검색 확장, RAGAS 평가 결과, 비교 실험 |
>
> 일정: 12/21 중간 점검(CP3) → 12/23 코드 프리즈 → 12/24 v1.0.
> 아래 수치와 그림은 기록된 시점 기준이며, 측정하지 않은 값은 "측정 전"으로 표시했습니다.

---

## 1. 프로젝트 소개

- **문제**: 해외 식품을 대행하는 구매대행업자는 차단 여부만으로는 부족합니다. 반입차단 성분이 든 제품을 대행하면 영업정지(1차 5일·2차 10일·3차 15일)를 받는데, 근거 법과 적용 시점, 예외 조건은 식약처 목록, 법령 원문, 제품 목록 세 곳에 흩어져 있습니다. 범용 LLM은 성분 별칭을 혼동하고, 해제된 성분을 금지라고 말하고, 없는 조문을 지어내기 쉽습니다.
- **해결**: 제품 → 성분 → 시행규칙 제44조의3의 호 → 상위 법 조문 → 원문 URL로 이어지는 **근거 경로**와 **기준일**을 함께 보여 줍니다. 조건부 성분, 목록 밖 성분, 시점 불일치, 출처 충돌처럼 확정할 수 없는 경우에는 답을 지어내지 않고 **사유 코드(R1~R7)와 함께 보류**합니다.
- **기간 / 팀**: 2026.12.14 ~ 2026.12.24 (11일, 기획은 12/10 시작) / 3명

시스템은 질문 하나에 네 가지를 답합니다.

1. 이 제품(또는 성분)은 기준일에 반입차단 대상인가?
2. 어떤 성분 때문이고, 그 성분은 시행규칙 제44조의3 제1항 몇 호에 해당하는가?
3. 그 호가 가리키는 상위 법(마약류관리법·약사법·식품위생법 등)의 어느 조문이 근거인가?
4. 확정할 수 없다면 그 이유는 무엇인가?

하지 않는 것: 차단 여부만 묻는 소비자용 판별, 사진 입력, 통관 신고 대행, 가격·배송 안내, 개인 복용 판단.

## 2. 데모

### 화면 시안 (성분명 입력)

![mockup](docs/images/mockup.png)

> **예시 데이터로 만든 목업**이며 실제 검색과 연결되어 있지 않습니다([docs/mockups](docs/mockups/README.md)). 실제 연결된 최소 시연 화면은 `integration/app.py`입니다.

### 목표 처리 흐름과 구현 현황 (2026-12-20 기준)

![architecture](docs/images/architecture.png)

> 구조는 [구조 전수 검토와 전환 제안](docs/review/2026-12-19_구조_전수검토와_전환_제안.md) 5.2의 목표 구조입니다(2026-12-19 팀 합의). 만드는 순서는 질문 한 유형이 화면까지 도는 조각 방식입니다. 보라색은 main에 반영됨, 노란색은 일부만 구현, 회색 점선은 미구현입니다. 구현 현황은 에이전트별 [검증 현황](members/verify/STATUS.md)과 [docs/sections/](docs/sections/)에 있습니다.

## 3. 주요 기능

- **근거 경로 조회** — 제품 → 성분 → 호(규칙) → 상위 법 조문 → 원문 URL을 한 경로로 보여 줍니다 *(Neo4j 스키마와 적재 스크립트는 완료, 검색에서 경로를 읽는 부분은 구현 중)*
- **기준일 판정** — 성분 지정일·해제일, 조문 시행일, 제품 등록일을 함께 비교해 "그날에는 어땠는지"를 답합니다. 시점이 맞지 않으면 R4·R7로 안내합니다
- **명시적 보류** — 근거가 없거나 충돌하면 답하지 않고 사유를 알려 줍니다. 사유는 R1 성분 미확인, R2 경로 없음, R3 조건부, R4 시점 불일치, R5 인용 불일치, R6 출처 충돌, R7 지정 전 등록입니다
- **두 번의 검증과 입출력 레일** — 주된 방어는 검증 Gate 1·2입니다. 근거와 주장을 대조하고, 답변은 정해진 문장 틀과 같아야만 통과합니다. 입력 레일(I1~I5)과 출력 레일(O1·O3·O4·O5)은 부적절한 질문과 "안전합니다" 같은 단정 표현을 잡는 마지막 안전망입니다. 1층은 적어 둔 표현 기준의 키워드 규칙이라 새로 적은 문장은 많이 놓치므로, 의미를 보는 LLM 점검 층(2층)이 있습니다. 점검 층은 더 엄격하게만 거절·수정하고 기본은 꺼져 있습니다(`INPUT_RAIL_LLM=1`, `OUTPUT_RAIL_LLM=1`)
- **추적과 평가** — Langfuse로 실행을 추적하고, 골든셋 16문항으로 상태·경로를 평가합니다

## 4. 아키텍처

```mermaid
flowchart TB
    Q([Streamlit 질문 입력]) --> IR["입력 레일<br/>키워드 규칙 → LLM 점검 (선택)"]
    IR -->|거절| OR
    IR -->|통과| INT["질의 분석 (LLM)<br/>성분 · 제품 · 시점 · 질문 유형"]
    INT --> SV{{"LLM Supervisor<br/>① 첫 검색 방식 선택"}}
    RT["규칙표<br/>LLM 실패 시 대체 · 기대 경로"] -.-> SV
    SV -->|"search_mode: graph / vector / hybrid"| S["검색 에이전트<br/>그래프 ∥ 벡터 → 융합(RRF)"]
    KG[("Neo4j<br/>그래프 + Chunk 벡터 인덱스")] -.- S
    S --> CP[기간 확인]
    CP -->|"status · basis"| G1{"Gate 1 (코드)<br/>R1~R4 · R6 · R7"}
    CP -->|"law (Gate 1 건너뜀)"| LW["law 관문 (코드, 5.4)<br/>출처 ID · 인용 구절 · 숫자 · 날짜 · 조문 번호 검사<br/>결과 ANSWERED"]
    LW -->|통과| W
    LW -->|근거 없음| TN
    G1 -->|통과| W["추론 · LLM Writer<br/>핵심 사실 = 코드 틀<br/>설명 문장 = 짧은 연결 문장 (LLM) + 인용 구절<br/>문장 수·길이 제한"]
    G1 -->|"② RETRY"| SV
    W --> G2{"Gate 2 (코드)<br/>R5 대조 + 설명 문장 quote · 숫자 · 날짜 · 조문 번호 검사"}
    G2 -->|"③ RETRY"| SV
    SV -->|"②③ fallback 검색 (벡터 · 하이브리드)"| S
    SV -->|재작성 1회| W
    SV -->|"상한 초과 · hold"| TN
    G1 -->|보류| TN
    G2 -->|통과 · 보류| TN[오늘 결과 병기]
    TN --> OR["출력 레일<br/>키워드 규칙 → LLM 점검 (선택)<br/>걸린 문장 제거·완화 · ANSWERED 법률 고지"]
    OR --> UI["Streamlit<br/>답변 · 검색 방식 · 근거 경로<br/>인용 구절 · 원문 URL"]
    LF[[Langfuse 추적]] -.- OR
```

- **세 에이전트**가 공통 State(`shared/contracts/`)의 자기 칸만 채웁니다. 서로의 코드를 몰라도 병합됩니다.
  - 검색(오너 1): 질문에서 제품·성분을 찾고 근거 후보를 모읍니다
  - 추론(오너 2): 근거 후보를 법적 경로로 엮고 기준일을 판단해 답변 초안을 만듭니다
  - 검증(오너 3): 주장마다 근거를 대조해 통과·보류·거절을 정합니다
- **Supervisor**(`integration/supervisor.py`, LangGraph)는 재검색·재작성·보류를 고르는 라우터입니다. 횟수 상한을 넘으면 보류로 끝냅니다. 위 그림의 목표 구조에서는 LLM이 결정 지점 ①②③에서 허용 목록 안의 행동을 고르고(`integration/supervisor_policy.py`, 규칙표 모드는 연결됨·기본 꺼짐), 허용 목록·상한·관문 통과는 코드가 지킵니다.
- 판정은 코드가 합니다. LLM을 쓰더라도 문장 속 이름과 날짜를 뽑는 데만 쓰고, ID 확정·날짜 계산·판정은 코드가 맡는 구조로 설계했습니다.

## 5. 기술 스택

| 구분 | 사용 기술 |
| --- | --- |
| 언어 / 환경 | Python 3.12, uv |
| 데이터 | pandas, pydantic (계약·검증), python-calamine |
| 그래프 DB | Neo4j 5.x (Aura 기본, 로컬 Docker 대안) |
| 에이전트 흐름 | LangGraph (Supervisor, 재시도·보류 라우팅) |
| LLM / 임베딩 | OpenAI GPT (질문 해석·law Writer·레일 점검, 모두 선택 사항), 임베딩 text-embedding-3-small(1536차원) |
| 가드레일 / 추적 | 키워드 규칙 + LLM 점검 입력·출력 레일, Langfuse Cloud (Hobby 플랜: 사용자 2명, 기록 조회 30일) |
| 평가 | pytest, ruff, 골든셋 실행기, RAGAS 연결(결과는 측정 후) |
| 앱 | Streamlit (최소 시연 화면) |
| 협업 | GitHub (브랜치 · PR · 리뷰), Notion |

## 6. 데이터

- **출처**
  - 해외직구 국내 반입차단 원료·성분: 식약처, 공공데이터포털 [15132686](https://www.data.go.kr/data/15132686/openapi.do) (REST)
  - 반입차단 제품(I2715)과 식품원재료(I1020): 식품안전나라 Open API
  - 법령 조문: 법제처 국가법령정보 Open API (신구법 조회 공공데이터포털 15057041)
- **수집 기간 / 건수**: 2026-12-13 기준 스냅샷 / 성분 318건 (지정 316, 해제 2), 차단 제품 5,395건
- **주요 데이터와 의미**

  | 대상 | 주요 속성 | 의미 |
  | --- | --- | --- |
  | Ingredient | `canonical_id` (`ING-000001`), `name_ko`, `in_block_list` | 반입차단 성분과 내부 ID |
  | Product | `product_id` (`MFDS-PRD-...`), `name`, `evidence_status` | 차단 제품 |
  | Rule | `rule_id` (`44조의3①-2`), `paragraph`, `item` | 시행규칙 제44조의3의 항·호 |
  | BLOCKED_BY | `designated_at`, `revoked_at` | 성분이 규칙으로 차단된 기간 (재지정 이력 보존) |
  | Article / ArticleVersion | `work_id`, `effective_from`, `text` | 상위 법 조문과 시행일별 본문 |

- **전처리 요약**
  - 이름 매칭: 성분 ID 대조표 318건. 정확 일치 86.2%, 단계별 규칙과 검수 후보까지 98.1% (2026-12-10 실측)
  - 검수: 대조표 중 승인 4건, 검수 대기 314건. 목록에 없는 이름은 확정하지 않고 R1로 보류합니다
  - 조건부 성분 4건: 파피씨드·삼씨(식품 기준·규격에 적합한 제품 제외), 곤약(미니컵젤리에 한함), 우피유래 성분(BSE 발생 36개국, 서류 제출 시 제외)
  - 해제 성분 2건(석류씨, 라즈베리 케톤)과 제도 이전 등록 제품(2023-06-12 이전 등록분은 제44조의3이 근거일 수 없음)은 시점 판정으로 따로 처리합니다
  - 데이터와 법의 호 분류가 다르면 둘 다 보존하고 출처를 남깁니다
- **상세 명세**: [원본 데이터 안내](docs/data_sources.md) · [그래프 스키마 계약](shared/contracts/graph_schema.md) · [기획서 수정본](반입차단_근거추적_GraphRAG_기획서_수정본.md)

> 원본 데이터(`shared/data/raw/`)와 비밀값은 저장소에 커밋하지 않습니다. 스냅샷은 해당 기준일의 자료이며 최신 원천 자료를 대신하지 않습니다.

## 7. 실행 방법

### 사전 준비

- Python 3.12, [uv](https://docs.astral.sh/uv/)
- OpenAI API Key ([발급](https://platform.openai.com/api-keys)) — LLM 호출 기능을 붙인 뒤에 필요합니다
- Neo4j 접속 정보 (Aura 인스턴스 또는 로컬 Docker). 팀원에게 필요한 줄만 받으세요

### 설치

    git clone https://github.com/encore-ai-campus/mle-02-p3-team3.git
    cd mle-02-p3-team3
    uv sync

### 환경 변수

`.env.example`을 복사해 `.env`를 만들고 키를 채웁니다. `.env`는 커밋하지 않으며, 각자 자기 키를 씁니다. 키를 채팅이나 PR에 붙여 넣지 마세요.

    OPENAI_API_KEY=your_key_here
    NEO4J_URI=neo4j+s://<인스턴스ID>.databases.neo4j.io
    NEO4J_USERNAME=neo4j
    NEO4J_PASSWORD=your_password_here
    # Langfuse, 공공데이터 키 등 나머지 항목은 .env.example 참고

> `OPENAI_API_KEY`가 있으면 질문 원문이 OpenAI로 전달되어 성분·제품·시점을 뽑는 데 쓰입니다. 키가 없거나 호출이 실패하면 질문에 답하지 않고 보류합니다. `OUTPUT_RAIL_LLM=1`로 출력 레일 LLM 점검을 켜면 사용자에게 보일 답변 문장도 OpenAI로 전달됩니다(기본은 꺼짐). 실제 사용자 입력을 받기 전에 OpenAI의 데이터 보존 정책과 사내 규정을 확인하세요.
>
> Langfuse 키(`LANGFUSE_*`)가 없으면 추적 없이 그대로 실행됩니다. 키가 있으면 질문 원문과 답변이 Langfuse(일본 서버)에 저장되니, 실제 사용자 입력을 받기 전에 접근 권한과 보존 기간을 확인하세요.
>
> 저장된 기록은 Langfuse 화면 대신 터미널에서도 볼 수 있습니다(읽기 전용, 위 키 필요). 화면은 Hobby 플랜 사용자 2명만 들어갈 수 있어서 만든 도구입니다.
>
>     python -m integration.trace_reader                  # 최근 1시간 질문 10개, 새것부터
>     python -m integration.trace_reader --status HOLD    # 보류로 끝난 질문만
>     python -m integration.trace_reader 8363b574         # 한 질문의 노드별 기록 (ID 앞 8자리 이상)
>
> 기록은 `run_traced`로 돌린 질문만 남습니다. 화면과 평가가 아직 이를 부르지 않아서, 연결되기 전에는 목록이 비어 있을 수 있습니다.

### 적재 → 검증 → 실행

    uv run python -m shared.graph.run_load                                  # 1) 그래프 적재 드라이런 (DB 연결 없음)
    uv run python -m shared.graph.run_load --write --confirm-host <호스트>   # 2) 실제 적재 (대상 확인 필수)
    uv run python -m pytest -q                                              # 3) 전체 테스트
    uv run ruff check .                                                     # 4) 린트
    uv run streamlit run integration/app.py                                 # 5) 앱 실행

> 적재는 먼저 드라이런으로 계획을 확인하고, 쓰기 대상은 `--confirm-host`로 다시 확인합니다. 원격 DB에 쓸 때는 3명의 쓰기 승인이 필요합니다.
> `members/search/notebooks/04.1_load_neo4j.ipynb`는 그래프 전체를 삭제하고, `04.2_load_law.ipynb`는 기존 법령 데이터를 삭제하는 레거시 실험 노트북입니다. 실행하지 마세요. 자세한 내용은 [검색 노트북 안내](members/search/notebooks/README.md)를 참고하세요.

로컬 Neo4j를 쓰려면 루트의 `docker-compose.yml`을 사용하고, 무시 처리된 `.env.neo4j`에 `NEO4J_AUTH`를 설정합니다.

## 8. 프로젝트 구조

    mle-02-p3-team3/
    ├── integration/            # 통합
    │   ├── supervisor.py       # 오너 2: LangGraph Supervisor, 재검색·재작성·보류 라우팅
    │   ├── tracing.py          # 오너 3: Langfuse 추적
    │   ├── trace_reader.py     # 오너 3: Langfuse 기록 읽기 도구 (화면 없이 터미널에서 보기)
    │   └── app.py              # 오너 1: Streamlit 앱 (최소 시연 화면)
    ├── members/
    │   ├── search/             # 오너 1: 이름 매칭 · 검색 에이전트
    │   ├── reasoning/          # 오너 2: 근거 경로 조립 · 기준일 판단 · 답변
    │   └── verify/             # 오너 3: Gate 1·2 · R1~R7 · 입출력 레일
    ├── shared/
    │   ├── contracts/          # 공통 State · 그래프 스키마 계약
    │   ├── graph/              # 그래프 변환 · 적재 (Neo4j)
    │   ├── data/               # 골든셋 · ID 대조표 · 적재 manifest (원본은 커밋 제외)
    │   ├── answer.py           # 답변 문장 틀
    │   └── llm.py              # LLM 호출 · 임베딩
    ├── eval/                   # 골든셋 실행기 · 지표 · RAGAS 연결
    ├── tests/                  # 계약 · 단계별 fixture 테스트
    ├── docs/                   # 회의록 · 검토 자료 · 화면 목업 · 이미지
    ├── notebooks/              # 데이터·적재 검토 노트북
    ├── docker-compose.yml      # 로컬 Neo4j (선택)
    ├── .env.example
    └── README.md

기준 문서는 저장소 루트의 [기획서 수정본](반입차단_근거추적_GraphRAG_기획서_수정본.md)과 [업무분장·개발일정](업무분장_레포구조_개발일정.md)이고, 문서 위치는 [docs/README.md](docs/README.md)에 정리되어 있습니다. 에이전트별 현황은 [검증 현황](members/verify/STATUS.md)을 참고하세요.

## 9. 검색 품질 평가

평가셋: 상태(BLOCKED / NOT_LISTED / ANSWERED / HOLD / REFUSED)와 근거 경로를 지정한 골든셋 16문항 (`shared/data/golden_set.jsonl`). 문항을 60개 안팎으로 늘릴 계획입니다.

| 실험 | Hit@5 | 상태 일치율 | 보류 사유 일치율 | 비고 |
| --- | --- | --- | --- | --- |
| Before (기본 설정) | 측정 전 | 측정 전 | 측정 전 | 검색이 경로를 반환하는 단계가 끝나야 측정 가능 |
| After (개선) | 측정 전 | 측정 전 | 측정 전 | 벡터 검색·질문 해석 개선 후 비교 (12/21~23 예정) |

**현재 확인된 것**: 검증·입출력 레일을 포함한 저장소 전체 테스트는 CI에서 통과합니다. 테스트 수는 에이전트별 `STATUS.md`에서 확인하세요. 전체 질문 응답 파이프라인의 종단 간 평가는 검색 경로 반환이 연결되는 대로 측정하며, 지금은 결과를 싣지 않습니다.

**개선 실험 계획**: (1) 질문 속 성분·날짜 해석을 LLM에 맡기고 판정은 코드가 하는 구조로 나눈 효과, (2) 검증 관문을 켠 경우와 끈 경우의 비교, (3) 검색 방식(그래프 단독 / 벡터 + 그래프) 비교.

재현: `uv run python -m eval.run_ragas --golden shared/data/golden_set.jsonl` (`--pipeline`으로 실제 그래프를 연결하면 측정됩니다. 옵션은 [eval/README.md](eval/README.md))

## 10. 팀 소개

| 이름 | 역할 | 담당 | GitHub |
| --- | --- | --- | --- |
| 이현근 | 검색 (오너 1) | 이름 매칭 · 하이브리드 검색 · 데이터 적재 · Streamlit 앱 | @dihusrms-max |
| 주승우 | 추론 (오너 2) | 근거 경로 조립 · 기준일 판단 · Neo4j 스키마 · Supervisor 라우팅 | @fun5307 |
| 유종혁 | 검증 (오너 3) | Gate 1·2 · 보류 R1~R7 · 입출력 레일 · Langfuse · 평가 | @a01024562678-hub |
