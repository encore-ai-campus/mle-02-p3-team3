#  검토 및 코드 개발

작성 당시의 분석·적재 흐름을 보존한 참고 노트북입니다. 
일부 원천스냅샷은 현재 `shared/data/raw/`에 있지만, 노트북이 기대하는 과거
`data_raw/` 경로·스키마와 다를 수 있고 `.env.neo4j` 및 별도 저장소는
포함되지 않습니다. 실행 전 [`docs/data_sources.md`](../../docs/data_sources.md)와
각 노트북의 입력 경로를 확인하세요.

| 파일 | 작성 당시 역할 |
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

## 코드작성 규칙

- 새 커널에서 위에서 아래로 실행할 수 있게 합니다. import, 변수, 입력 파일을 이전 커널 상태에 기대지 않습니다.
- `09_graph_load.ipynb`는 저장소 루트에서 `.venv` 커널을 시작합니다. VS Code는 `.vscode/settings.json`의 `jupyter.notebookFileRoot` 설정을 쓰며, 다른 도구와 원격 커널은 실행 위치를 직접 루트로 맞춥니다.
- 저장소 모듈 import를 위해 `sys.path`를 수정하거나 실행 위치를 탐색·분기하지 않습니다. `PROJECT_ROOT`는 `Path.cwd().resolve()`로 정해 파일 경로에 사용합니다. import가 실패하면 노트북 코드보다 커널의 작업 폴더를 먼저 확인합니다.
- `.env`는 외부 연결에 필요한 셀에서만 명시적인 경로로 불러옵니다. 키·접속 문자열·설정 함수의 반환값을 출력하지 않습니다.
- 로컬 계산, 적재 계획, 실제 DB 조회 결과를 구분해 표시합니다. 
  - 기대 건수는 기준 스냅샷과 함께 한 곳에서 관리합니다.
- DB 읽기 전용은 코드 검사만으로 보장하지 않습니다. 
  - 조회 전용 자격증명을 사용하고 대상 DB가 예상과 다르면 실행을 중단합니다. 
   - 정규식 차단과 `READ` 세션 모드는 보조 방어로만 취급합니다.
- 커밋 전에 노트북 출력을 지우고 비밀값이 남지 않았는지 확인합니다.

## Python 작성 규칙

- 주변 코드 스타일을 따르고, 이름은 역할이 드러나게 짓습니다. import는 표준 라이브러리, 외부 패키지, 프로젝트 모듈 순으로 묶습니다.
- 주석은 코드만으로 알기 어려운 이유나 도메인 규칙을 설명합니다.
- 실제 실패를 막는 검증은 유지하고, 실패를 빈 결과나 성공처럼 감추지 않습니다. 요구에 없는 분기와 추상화는 추가하지 않습니다.

## AI 작성 코드 점검

- 요청에 필요한 부분만 바꾸고, 대상이 아닌 셀·주석은 건드리지 않습니다.
- 기존 함수를 두고 `_v2`·`_new` 같은 복제본을 만들지 않습니다.
- 임시 출력, 주석 처리한 옛 코드, 빈 스텁, 근거 없는 TODO는 제출 전에 지웁니다.
- `01`~`08`은 보존용이라 Ruff에서 제외합니다. `09`와 새 노트북은 `uv run --locked ruff check <파일>`을 통과해야 합니다.

참고: [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html) · [Cypher Style Guide](https://neo4j.com/docs/cypher-manual/current/styleguide/) · [Ruff 규칙](https://docs.astral.sh/ruff/rules/) · [aislop (AI 코드 패턴 목록)](https://github.com/scanaislop/aislop)

## Cypher 작성 규칙

- 라벨, 관계, 속성 이름은 [`graph_schema.md`](../../shared/contracts/graph_schema.md)를 따릅니다.
- 값은 `$파라미터`로 전달합니다. 라벨과 관계 이름은 코드에 고정한 목록의 값만 문자열에 넣습니다.
- 노트북에는 쓰기·삭제 질의를 넣지 않습니다. 적재는 CLI를 씁니다.
- 적재는 `MERGE`라 기존 잔여 데이터를 지우지 않으므로, 건수만이 아니라 ID와 연결 쌍도 확인합니다.
- 비교용 조회는 필요한 속성만 이름을 붙여 `RETURN`하고 `ORDER BY`로 순서를 고정합니다. 샘플 조회에는 `LIMIT`를 둡니다.
