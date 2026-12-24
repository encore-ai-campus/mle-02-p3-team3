# 팀 문서 안내

## 기준 문서

- [업무분장·레포 구조·개발 일정](../업무분장_레포구조_개발일정.pdf)
- [기획서 본안](../해외직구%20반입차단%20근거%20추적%20GraphRAG%20기획서.pdf)
- [기획서 수정본](../반입차단_근거추적_GraphRAG_기획서_수정본.pdf)

기준 문서와 이후 팀 합의가 다르면 최신 합의 기록을 확인합니다.

## 팀 문서

- [회의록과 결정 기록](meetings/README.md)
- [검토 중인 초안과 검수표](review/README.md)
- [화면 목업](mockups/README.md)
- [원본 데이터 안내](data_sources.md)
- [에이전트별 보고서 초안](sections/)
- [RAGAS 품질 평가 리포트](ragas_report.md)
- [Trajectory 디버깅 리포트](trajectory.md)
- [R1 보류 개선 리포트](r1_improvement_report.md)
- [키 관리 안내](키_관리_안내.md)

## 개발 참고

- [검색 노트북과 실행 주의사항](../members/search/notebooks/README.md)
- [로컬 Neo4j 선택 설정](../docker-compose.yml) — 기본 연결은 Aura이며, 로컬 실행에는 무시 처리된 `.env.neo4j`의 `NEO4J_AUTH`가 필요합니다.

원본 데이터와 비밀 설정은 저장소에 포함하지 않습니다. 레거시 `04.1_load_neo4j.ipynb`는 그래프 전체를 삭제하고, `04.2_load_law.ipynb`는 기존 법령 데이터를 삭제하므로 실행하지 마세요. 상세한 노트북 안내는 위 문서를 참고하세요.
