# 검증 에이전트 — 설계와 작업 현황

> 담당: 오너 3 (유종혁) · 최종 갱신: 2026-12-14
> 이 문서는 **현재 상태**를 보여 줍니다. 날짜별 기록은 [DEVLOG.md](DEVLOG.md)에 씁니다.
> 노션 공유: 전체를 복사해 노션 페이지에 붙여 넣으면 표·체크박스·코드 블록이 그대로 들어갑니다. 아래 "공유와 갱신" 참고.

## 1. 한눈에 보기

| 항목 | 상태 |
|---|---|
| 판정 기준 | 기획서 **수정본** 4장 보류 규칙 (R1~R7) |
| 구현 | Gate 1(R1·R2·R3·R4·R6·R7), Gate 2(R5, 주장↔근거 대조), `verify_node` 단독 실행 |
| 테스트 | 31개 통과 (공통 계약 4 + 검증 27), Ruff 통과 |
| 다음 체크포인트 | CP1 12/15 공통 기반, CP2 12/17 에이전트 단독 실행 |
| 브랜치 | `verify/claims` (푸시함). PR은 공통 계약(`shared/state-v1`) 병합 뒤 |

## 2. 설계

검증 에이전트는 `verify_node(state) -> dict`로, State에서 **읽고** `verdict` 칸에만 **씁니다**.

| 읽는 칸 | 쓰는 칸 |
|---|---|
| question, as_of, retrieval, draft, retries, rewrites | verdict |

```mermaid
flowchart TD
    S[State: retrieval + draft] --> G1{Gate 1<br/>R1 R2 R3 R4 R6 R7}
    G1 -- 걸림 --> H[HOLD 또는 RETRY<br/>사유 코드 + 사용자 문장]
    G1 -- 통과 --> G2{Gate 2<br/>주장↔근거 대조 R5}
    G2 -- 실패 --> R[재작성 1회 RETRY<br/>다시 실패하면 HOLD]
    G2 -- 통과 --> B[BLOCKED]
```

### 판정 규칙 (수정본 4장)

| 코드 | 조건 | 행동 | 코드 위치 |
|---|---|---|---|
| R1 성분 미확인 | 대표 ID 매칭 실패(`entities` 비어 있음 또는 `unmatched_mentions`) | 즉시 보류 | `decide_gate1` |
| R2 경로 없음 | 성분은 있으나 `BLOCKED_BY` 경로 없음 | 재검색 2회 뒤 보류 | `decide_gate1` |
| R3 조건부 성분 | 지정 중인 경로에 `condition_text` 있음 | 보류, 조건 문구 그대로 제시 | `decide_gate1` |
| R4 시점 불일치 | 기준일이 지정~해제 밖, 또는 조문 시행일 이전 | 보류, 해당 시점 기준 안내 | `decide_gate1` |
| R5 인용 불일치 | 검색에 없는 ID 인용, 표시·근거 불일치 | 재작성 1회, 다시 실패하면 보류 | `check_claims` + `decide_hold` |
| R6 출처 충돌 | 법과 데이터의 호가 다름, 또는 같은 성분의 유효 규칙이 동시에 둘 이상 | 보류, 두 근거 나란히 | `decide_gate1` |
| R7 제도 이전 | 제품 등록일 < 성분 지정일 | 현재 기준만 안내(제44조의3 경로를 사유로 쓰지 않음) | `decide_gate1` |

- 기간 판정은 수정본 3장 Q2를 따릅니다: `valid_from <= 기준일 AND (valid_to IS NULL OR valid_to >= 기준일)`. **해제일 당일까지 지정 중**이고 다음 날부터 R4입니다.
- 여러 규칙이 함께 걸리면 대표 사유는 R1 → R6 → R3 → R4 → R7 → R2 순서로 정합니다(수정본에 정의 없음, v0 임시안).
- 수정본에는 추가 질문·일부 답변이 없어 규칙이 하나라도 걸리면 보류 또는 재검색입니다. `NOT_LISTED`는 내지 않습니다.

### 주장 대조 기준 (Gate 2)

| 검사 | 실패 시 |
|---|---|
| 주장이 인용한 ID가 `retrieval.evidence_ids()` 안에 있는가 | R5 |
| 답변의 `[cN]` 표시와 `claims`의 `claim_id`가 같은가 | R5 |
| 사실 주장(`kind != other`)에 근거 ID가 있는가 | R5 |
| 유형에 맞는 근거를 인용했는가 (status→제품·성분, date→성분·공고, rule→경로의 rule_id, article→상위 조문) | R5 |
| 상태·날짜가 기준일 판정과 같은가 | R5 |
| `draft.evidence_path`의 ID가 모두 검색 결과 안에 있는가 | R5 |

### 파일 구조

| 파일 | 역할 |
|---|---|
| `agent.py` | `verify_node`, 단독 실행(`python -m members.verify.agent`) |
| `tools/timeline.py` | 기준일 상태 계산 (`status_at`) |
| `tools/decide_hold.py` | Gate 1 + 최종 `Verdict` 조립, 사용자 문장 |
| `tools/check_claims.py` | Gate 2 주장 대조 |
| `tests/test_verify.py`, `tests/fixtures/state_hold_r4.json` | 테스트와 보류 샘플 |
| `notebooks/01_verify_walkthrough.ipynb` | 단계별 실행·시각 확인 노트북 |

## 3. 작업 현황

범례: ✅ 완료 · 🔄 진행 중 · ⬜ 예정

### 공통 기반 (12/14~15)

- [x] 공통 State·schemas v1 초안 (수정본 기준 보강) — 푸시함, PR 전
- [x] 단계별 fixtures (`state_after_search.json`, `state_after_reasoning.json`)
- [x] CI 워크플로(pytest, Ruff) 작성 — GitHub Actions 실행은 PR에서 처음 확인
- [x] 키 점검 — Neo4j, OpenAI, data.go.kr, 식품안전나라, 법제처 정상. Langfuse는 아래 참고
- [ ] 공통 계약 PR 생성·3명 승인 (17:00 계약 고정)
- [ ] main 보호 설정 확인 (저장소 관리자)

### 검증 에이전트

- [x] `check_claims` (12/16 예정분을 앞당겨 완료)
- [x] `decide_hold` R1~R7 v0 (12/17 예정분을 앞당겨 완료)
- [x] `verify_node` 단독 실행, 테스트 31개
- [x] 노트북·현황 문서·개발일지
- [ ] 180일 자료 기준일 경고 (`Evidence.retrieved_at`)
- [ ] NeMo Guardrails 입력·출력 레일 v0 (12/18)
- [ ] Langfuse 연결 — OpenTelemetry 방식으로 (12/18)
- [ ] faithfulness·보류·거절 정확도 측정 (12/21)
- [ ] Guardrails 공격 질문셋 차단·오탐 측정 (12/22)
- [ ] `docs/sections/verify.md` + 종합 리포트 (12/23)

## 4. 결정이 필요한 것

- [ ] 수정본을 기준 문서로 확정 (본안과 R1·R3·R4 동작이 다름)
- [ ] `Evidence.source`에 공고 원문 `notice` 추가
- [ ] R5 재작성이 되돌아갈 곳 (검색인지 추론인지). 지금은 `RETRY` + `R5`로만 표시
- [ ] `PathEdge.legal_rule_id` 추가 (법과 데이터의 호가 다른 R6 사례)
- [ ] 호 노드 ID 형식 (본안 ID 표에 없음)
- [ ] 목록 밖 물질의 ID 형식, `NOT_LISTED` 사용 여부
- [ ] 여러 규칙이 걸릴 때 대표 사유 순서
- [ ] I2715 건수: 기획서 5,359건, 2026-12-14 API는 5,395건

## 5. 알려진 한계

- 상태 주장은 문장 속 단어("해제", "차단" 등)로 읽는 규칙 기반이라 복잡한 문장은 놓칠 수 있습니다.
- 설명 문장(LLM이 쓴 풀이)은 코드로 대조하지 않습니다. RAGAS faithfulness와 표본 검수로 봅니다.
- 호 노드 ID가 정해지지 않아 근거 종류를 ID 접두어가 아니라 `Evidence.source`와 경로의 `rule_id`로 판단합니다.
- Langfuse 공개 키는 읽기 API로 검증되지 않아 트레이스 전송으로 확인했습니다.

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
