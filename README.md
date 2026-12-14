# 해외직구 반입차단 근거 추적 GraphRAG

해외직구 식품·제품이 반입차단 대상인지 기준일에 맞춰 확인하고, 성분 지정 이력과 법령 근거를 추적하는 팀 프로젝트입니다. 근거가 모호하거나 서로 충돌하면 답을 단정하지 않고 보류하는 것을 목표로 합니다.

## 처리 흐름

```mermaid
flowchart LR
    Q[질문·기준일] --> S[Search]
    S --> G1[Verifier Gate 1]
    G1 -->|근거 확인| R[Reasoning]
    G1 -->|미확인·충돌| H[보류 또는 재검색]
    R --> G2[Verifier Gate 2]
    G2 -->|주장·인용 검증 통과| A[답변]
    G2 -->|불일치| W[재작성 1회 또는 보류]
```

검색은 제품·성분·지정 규칙·법령 근거를 모으고, 검증은 기준일 상태와 인용을 확인합니다. 지정일·해제일을 포함한 시간 판정과 근거가 불충분한 경우의 보류 규칙은 `shared/contracts/`와 `members/verify/`에 정의되어 있습니다.

## 구현 현황

- 공통 State 계약, 그래프 스키마, 단계별 fixture와 평가 실행기 뼈대가 있습니다.
- 검증 에이전트의 Gate 1·2, R1~R7 판정과 단독 실행은 구현되어 있습니다. [검증 현황](members/verify/STATUS.md)에 기록된 89개 테스트 통과는 2026-12-14 당시 결과입니다.
- Search와 Reasoning 노드는 아직 구현 전이며 현재 `NotImplementedError`를 반환합니다. 따라서 전체 질문 응답 파이프라인은 아직 실행 가능한 상태가 아닙니다.
- 공통 골든셋 파일은 있으나 현재 비어 있습니다. RAGAS 연결과 종단 간 평가 결과도 아직 없습니다.

이 저장소는 구현 중인 프로젝트입니다. 발표 자료와 기능 상태를 갱신할 때는 실제 실행 결과와 기록된 계획을 구분해 주세요.

## 저장소 구성

```text
shared/       공통 데이터, 계약, 그래프 연결, 설정
members/      Search·Reasoning·Verify 에이전트별 코드와 테스트
integration/  LangGraph Supervisor, 앱, 트레이싱
eval/         공통 평가 실행기와 결과 저장 위치
docs/sections/최종 문서 섹션 초안
notebooks/    과거 데이터·적재 검토 노트북
```

기획서와 업무분장 문서는 저장소 루트의 PDF를 참고하세요. 회의록·검토 자료·운영 안내의 위치는 [docs/README.md](docs/README.md)에 정리했습니다.

## 실행·검증

Python 3.12 환경은 `uv`로 관리합니다. 전체 테스트와 린트 실행 명령은 [검증 현황](members/verify/STATUS.md)을 참고하세요. 현재 Search·Reasoning 구현과 비어 있는 골든셋 때문에 종단 간 평가 결과는 제공되지 않습니다.

로컬 Neo4j 5.x 대안 설정은 저장소 루트의 `docker-compose.yml`입니다. Aura 사용이 기본이며, 로컬 컨테이너를 선택할 때만 무시 처리된 `.env.neo4j`에 `NEO4J_AUTH`를 설정하세요. 비밀값과 원본 데이터는 저장소에 커밋하지 않습니다.

> `notebooks/project-a-review/04_load_neo4j.ipynb`는 연결된 그래프를 전체 삭제하는 명령을 포함합니다. 전용 테스트 DB와 백업을 확인하기 전에는 실행하지 마세요.
