# PROJECT-A 검토 노트북

작성 당시의 분석·적재 흐름을 보존한 참고 노트북입니다. 일부 원천
스냅샷은 현재 `shared/data/raw/`에 있지만, 노트북이 기대하는 과거
`data_raw/` 경로·스키마와 다를 수 있고 `.env.neo4j` 및 별도 저장소는
포함되지 않습니다. 실행 전 [`docs/data_sources.md`](../../docs/data_sources.md)와
각 노트북의 입력 경로를 확인하세요.

| 파일 | 작성 당시 역할 |
|---|---|
| `01_look_data.ipynb` | 성분·제품 데이터 확인 |
| `02_resolve_entity.ipynb` | 성분·제품명 해석 실험 |
| `03_graph_tables.ipynb` | 그래프 적재용 표 구성 |
| `04_load_neo4j.ipynb` | Neo4j 적재 실험. **전체 그래프 삭제 명령 포함** |
| `05_load_law.ipynb` | 법령 조문·청크 적재 실험 |
| `06_hybrid_search.ipynb` | 그래프·전문 검색 실험 |
| `07_raw_check.ipynb` | 성분 원본과 ID 대조표 검토 |

노트북은 현재 계약이나 데이터와 대조해야 하는 실험 자료입니다. 특히
`04_load_neo4j.ipynb`는 대상 DB와 백업을 확인하기 전 실행하지 마세요.
`02`와 `03`의 매칭 규칙은 서로 다를 수 있습니다.
