# Neo4j Aura 안내사항

> 대상: 이 레포를 clone하는 팀원 3명 (Aura를 처음 쓰는 사람도 따라 할 수 있게 작성)
> 목적: 팀이 **공유 Aura 인스턴스 하나**에 그래프와 벡터 인덱스를 두고, 모두 같은 데이터를 보며 개발한다.
> 표시: ✅ 확인된 사실 / ⚠️ 변동될 수 있으니 공식 사이트(https://neo4j.com/cloud/platform/aura-graph-database/)에서 직접 확인할 것
>
> 이전 버전(로컬 Docker 방식)에서 바뀐 점은 맨 아래 9절에 적었다.

---

## 0. 한눈에 보기

1. 담당자 1명이 Aura 인스턴스를 만든다. 만들 때 한 번만 보이는 **접속 정보 파일**을 저장한다.
2. 접속 정보는 **채팅에 올리지 않고** 드라이브 등 안전한 곳으로 팀에 전달한다.
3. 각자 `.env.example`을 `.env`로 복사하고 접속 정보를 채운다.
4. 파이썬으로 연결을 확인한다.
5. 적재와 스키마 변경은 정해진 담당만 한다 (6절).

Docker, WSL 설치는 필요 없다.

---

## 1. 왜 Aura를 쓰는가

- 업무분장 PDF의 리스크 1순위가 "12/15 저녁까지 성분 318건 적재 안 됨"이다. 공유 DB 하나면 **한 사람이 한 번 적재**하고 세 명이 같은 그래프를 쓴다.
- Windows에서 Docker Desktop, WSL2, 가상화 설정으로 막히는 시간이 사라진다.
- 12/18·12/21 통합일에 모두 같은 데이터로 E2E를 돌릴 수 있어 "내 PC에서는 되는데" 문제가 줄어든다.
- 벡터 인덱스(Neo4j 5 내장)도 Aura에서 같은 방식으로 쓴다.

대가는 아래 5절(제한)과 6절(공유 DB 규칙)이다.

---

## 2. Aura 인스턴스 만들기 (담당자 1명, 한 번만)

> 담당자는 킥오프에서 정한다. 인스턴스를 만든 계정이 그 인스턴스의 소유자가 된다.

1. https://console.neo4j.io 에 로그인한다 (처음이면 가입).
2. **Create instance** → **AuraDB Free**를 선택한다. ⚠️ 메뉴 이름과 화면 구성은 바뀔 수 있다.
3. 인스턴스 이름은 `mle-02-p3-team3` 정도로 정한다.
4. 생성 직후 **접속 정보(URI, Username, Password)가 한 번만 표시된다.** 반드시 **"Download and continue"로 파일을 저장**한다. 닫으면 비밀번호를 다시 볼 수 없다 (잃어버리면 콘솔에서 비밀번호를 재설정한다).
5. 인스턴스가 **Running** 상태가 될 때까지 1~2분 기다린다.
6. 콘솔의 **Query**(또는 Explore) 탭에서 아래를 실행해 응답이 오면 성공이다.

```cypher
RETURN 1;
```

접속 정보는 이런 모양이다 (값은 예시):

```
NEO4J_URI=neo4j+s://xxxxxxxx.databases.neo4j.io
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=<다운로드한 파일에 적힌 값>
```

⚠️ 다운로드 파일에 적힌 키 이름과 값을 **그대로** 따른다. 사용자 이름이 `neo4j`가 아닌 인스턴스도 있을 수 있다.

---

## 3. 팀원 설정 (각자, 5분)

### 3-1. 접속 정보 받기
담당자에게 접속 정보를 안전한 방법(드라이브, 비밀번호 관리 도구)으로 받는다.
❌ 카카오톡, 슬랙, 이슈, PR, 코드에 붙여 넣지 않는다.

### 3-2. `.env` 만들기

레포 루트에서 (PowerShell):

```powershell
Copy-Item .env.example .env
```

Git Bash:

```bash
cp .env.example .env
```

`.env`에서 아래 세 줄을 채운다.

```
NEO4J_URI=neo4j+s://xxxxxxxx.databases.neo4j.io
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=받은_비밀번호
```

- `.env`는 `.gitignore`에 들어 있다. `git status`에 `.env`가 보이면 **커밋하지 말고** 멈춘다.
- 값은 다운로드한 txt에 적힌 것을 **그대로** 복사한다 (사용자 이름을 `neo4j`로 짐작하지 않는다). 키 이름이 txt와 같아서 해당 줄을 통째로 붙여 넣어도 된다.
- 키 이름은 `.env.example`과 같게 쓴다. 코드는 `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`를 읽는다.

### 3-3. 파이썬으로 연결 확인

`neo4j` 드라이버 패키지를 설치한다 (`requirements.txt`에 팀 규칙대로 추가: 한 줄에 패키지 하나, 알파벳순). 아래 코드를 임시 파일로 실행한다.

```python
import os
from neo4j import GraphDatabase

driver = GraphDatabase.driver(
    os.environ["NEO4J_URI"],
    auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
)
driver.verify_connectivity()
print("연결 성공")
driver.close()
```

`.env`를 파이썬이 읽는 방식(`python-dotenv` 또는 `shared/config.py`)은 킥오프에서 정한다.

### 3-4. 확인 쿼리

```cypher
// 현재 데이터 규모
MATCH (n) RETURN labels(n) AS label, count(*) AS cnt ORDER BY cnt DESC;
MATCH ()-[r]->() RETURN type(r) AS rel, count(*) AS cnt ORDER BY cnt DESC;
SHOW INDEXES;
SHOW CONSTRAINTS;
```

---

## 4. 이 프로젝트에서의 사용 방식

1. **공유 인스턴스 하나**가 팀 DB다. 적재 결과와 스키마가 모두에게 같다.
2. **적재 스크립트는 `shared/graph/`에 둔다.**
   - 여러 번 실행해도 같은 결과가 나오게 `MERGE`로 작성한다.
   - 순서: 제약·인덱스 생성 → 노드 적재 → 관계 적재 → 임베딩 적재.
3. **원본 데이터**는 `shared/data/raw/` (git 제외, 드라이브로 공유). **정제된 작은 파일**은 `shared/data/processed/` (커밋).
4. **임베딩은 한 번만 만들고 파일로 캐시**한다 (OpenAI 비용). 캐시가 크면 드라이브로 공유한다.
5. 스키마 기준 문서는 [shared/contracts/graph_schema.md](shared/contracts/graph_schema.md)다. 변경은 `shared/` 규칙대로 PR을 올리고 3명이 승인한다 (필드는 추가만).
6. Aura가 사라지거나 망가져도 **적재 스크립트와 `processed/` 데이터로 다시 만들 수 있어야** 한다. 이것이 유일한 안전망이다.

---

## 5. Aura Free의 제한 (킥오프 전에 확인할 것)

⚠️ 아래는 작성 시점의 기억에 기댄 내용이라 숫자는 반드시 공식 문서로 확인한다.

| 항목 | 알아 둘 점 |
|---|---|
| 용량 | 노드·관계 수와 저장 용량에 상한이 있다. 우리 데이터(제품 5,359건, 성분 318건, 조문, 청크 임베딩)가 들어가는지 계산한다. **청크 임베딩이 가장 크다.** |
| 자동 일시정지·삭제 | 무료 인스턴스는 일정 기간 사용이 없으면 일시정지되고, 정지 상태가 오래되면 삭제될 수 있다. **주말 버퍼(12/19–20)가 걸릴 수 있다.** 정지되면 콘솔에서 Resume한다. |
| 인스턴스 수 | 계정당 무료 인스턴스 수가 제한된다. |
| 백업·복구 | 무료 티어는 제한적이다. 복구는 적재 스크립트 재실행으로 한다. |
| 사용자·권한 | 무료 티어에서는 읽기 전용 계정을 나누기 어렵다. **규칙(6절)으로 막는다.** |
| 데이터베이스 | 인스턴스당 DB 1개. |

### 12/15에 할 용량 검증 (제안)
성분 318건과 제품 일부를 먼저 넣고 콘솔의 사용량을 본다. 비율로 5,359건과 청크 임베딩까지 들어갈지 추정한다. 한도를 넘을 것 같으면 7절의 대안을 쓴다.

---

## 6. 공유 DB 사용 규칙

공유 DB는 한 사람의 실수가 전원에게 영향을 준다. 아래를 지킨다.

1. **쓰기 권한은 담당자만:** 적재와 스키마(제약·인덱스) 변경은 이현근(적재)과 주승우(스키마)만 한다. 유종혁은 읽기 위주로 쓴다.
2. **파괴적 쿼리 전에 공지:** `DETACH DELETE`, `DROP`, 전체 재적재는 하기 전에 팀에 알린다.
3. **개발 중 실험 데이터는 공유 DB에 쓰지 않는다.** 테스트가 `CREATE`/`DELETE`를 하면 mock이나 개인 인스턴스를 쓴다 (7절).
4. **읽기 쿼리도 무겁게 쓰지 않는다.** 조건 없는 `MATCH (n) RETURN n` 같은 전체 조회는 피한다. `LIMIT`을 건다.
5. **스키마를 바꾸면 `graph_schema.md`도 같은 PR에서 고친다.**
6. **비밀번호가 노출됐다면** 즉시 콘솔에서 재설정하고 새 값을 팀에 전달한다.

### 전체 초기화가 필요할 때 (담당자만, 공지 후)

```cypher
MATCH (n) DETACH DELETE n;
```

데이터가 많으면 한 번에 지우다 실패할 수 있다. 그때는 `CALL { ... } IN TRANSACTIONS`로 나눠 지운다. 제약과 인덱스는 `SHOW CONSTRAINTS`, `SHOW INDEXES`로 확인해 `DROP`한다. 초기화 후에는 적재 스크립트를 처음부터 다시 돌린다.

---

## 7. 개인 실험용 인스턴스 (선택)

각자 자기 계정에서 무료 인스턴스를 하나씩 만들 수 있다면 **개인 샌드박스**로 쓸 수 있다.

- 공유 DB: 담당자 계정 인스턴스 (팀 데이터)
- 개인 인스턴스: 실험, 쿼리 연습, 쓰기 테스트용

코드는 `.env` 값만 바꿔 어느 인스턴스에도 붙는다. 개인 인스턴스에 팀 데이터를 넣고 싶으면 적재 스크립트를 그 주소로 돌리면 된다.

### 용량·정지 문제가 생겼을 때의 대안
- 로컬 Neo4j 5(Docker)로 바꿀 수 있다. 이전 방식의 `docker-compose.yml`은 커밋 `1cd853f`에 남아 있다 (`git show 1cd853f:docker-compose.yml`).
- 접속 주소만 `bolt://localhost:7687`로 바꾸면 코드는 그대로 돈다.
- 유료 플랜은 팀이 결정한다.

---

## 8. 문제 해결

| 증상 | 원인 | 해결 |
|---|---|---|
| `ServiceUnavailable` / 연결 시간 초과 | 인스턴스가 정지됨 | 콘솔에서 상태 확인 후 Resume (재개에 1~2분) |
| 같은 오류, 인스턴스는 Running | 학교·회사 네트워크가 Bolt 포트(7687) 송신을 막음 | 다른 네트워크(핫스팟)로 확인. 막혀 있으면 팀에 알리고 대안 협의 |
| `Unauthorized` / `AuthenticationRateLimit` | 비밀번호·사용자 이름 불일치 | 다운로드 파일의 값을 다시 확인. 모르면 담당자가 콘솔에서 비밀번호 재설정 |
| 인증서·TLS 오류 | `neo4j+s://` 대신 다른 스킴을 사용했거나 시스템 시간이 틀림 | URI가 `neo4j+s://...databases.neo4j.io`인지, PC 시간이 맞는지 확인 |
| 브라우저 콘솔에서는 되는데 파이썬만 실패 | `.env`가 로드되지 않음 | `.env`가 실행 위치(루트)에 있는지, 환경변수가 코드에 읽히는지 `print(os.environ.get("NEO4J_URI"))`로 확인 (비밀번호는 출력하지 않는다) |
| 적재 중 용량 초과 오류 | Free 한도 초과 | 청크 수를 줄이거나 7절의 대안 |
| 벡터 인덱스 생성/조회 오류 | 차원 불일치 | 인덱스의 차원과 임베딩 모델의 차원이 같은지 확인 |

---

## 9. 이전(로컬 Docker) 방식에서 바뀐 점

- `docker-compose.yml`을 삭제했다. Docker와 WSL 설치 안내는 더 이상 필요 없다.
- 파일 이름을 `neo4j 5 + docker 안내사항.md` → `Neo4j Aura 안내사항.md`로 바꿨다.
- `.env.example`에 `NEO4J_USERNAME`를 추가했다.
- 아래는 Aura를 쓰더라도 그대로 유효하다.
  - 제약 조건을 먼저 만들고 적재한다 ([graph_schema.md](shared/contracts/graph_schema.md) 7절).
  - 벡터 인덱스는 차원이 고정이라 임베딩 모델을 정한 뒤에 만든다.
  - 가능하면 APOC에 의존하지 않는 순수 Cypher로 쓴다.

---

## 10. 12/14 킥오프에서 정할 것

- [ ] Aura 인스턴스 **소유자**(누구 계정에 만들지)
- [ ] 접속 정보를 전달하는 **안전한 방법**
- [ ] Aura Free 한도 확인 방법과 책임자 (용량·일시정지 정책)
- [ ] 개인 샌드박스 인스턴스를 쓸지 (7절)
- [ ] 한도 초과 시 대안 (로컬 Docker 복귀 또는 유료 플랜)
- [ ] 임베딩 모델 (벡터 차원 결정)
- [ ] `.env`를 읽는 방식 (`python-dotenv` 또는 `shared/config.py`)
- [ ] Python 버전 (PDF 3.11, 현재 `.python-version` 3.12)
