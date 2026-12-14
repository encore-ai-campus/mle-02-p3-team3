# PROJECT-A 검토 노트북

`PROJECT-A/code_review/`에서 가져온 분석·적재 검토 노트북입니다. 원래 순서는 `01` 데이터 확인 → `02` 엔터티 해석 → `03` 그래프 표 → `04` Neo4j 적재 → `05` 법령 적재 → `06` 하이브리드 검색입니다.

이 노트북은 별도 `data_raw/`, `.env.neo4j`, `customs-block-graphrag/`를 참조합니다. 해당 로컬 자료와 중첩 Git 저장소는 보안·이력 보호를 위해 옮기지 않았으므로, 현 위치에서는 그대로 실행되지 않을 수 있습니다. 팀 표준 데이터 위치, `.env.example`, 현재 GraphRAG 계약을 반영한 뒤 사용하세요.

**주의:** `04_load_neo4j.ipynb`는 `MATCH (n) DETACH DELETE n`으로 대상 그래프를 모두 삭제합니다. 팀 저장소의 Docker Neo4j나 공유 DB를 대상으로 실행하지 마세요. 적재 코드를 분리·검토하고 전용 테스트 DB와 백업을 확인한 뒤 실행해야 합니다.

세부 파일 설명은 [`docs/project-a/notebook-index.md`](../../docs/project-a/notebook-index.md)를 참고하세요.
