# Neo4j 5 + Docker 안내사항

> 대상: 이 레포를 clone하는 팀원 3명 (Windows 사용자 기준, Aura만 써 본 사람도 따라 할 수 있게 작성)
> 목적: 각자 PC에서 로컬 Neo4j 5를 띄우고, 같은 그래프를 재현해서 개발한다.
> 표시: ✅ 확인된 사실 / ⚠️ 상황에 따라 다르니 직접 확인할 것

---

## 0. 한눈에 보기

1. Docker Desktop을 설치한다 (1회).
2. `.env.example`을 `.env`로 복사하고 `NEO4J_PASSWORD`를 채운다.
3. `docker compose up -d`로 Neo4j를 띄운다.
4. 브라우저에서 `http://localhost:7474`로 접속해 확인한다.
5. 코드에서는 `bolt://localhost:7687`로 연결한다.

이후 매일: `docker compose start` (아침) → 개발 → `docker compose stop` (퇴근).

---

## 1. 왜 로컬 Neo4j를 쓰는가

- 계획서는 벡터 저장소를 **Neo4j 5 내장 벡터 인덱스**로 정했다. DB 하나가 그래프와 벡터를 모두 맡는다.
- 각자 로컬에서 개발하면 한 사람의 적재 실수나 `DELETE`가 다른 사람의 작업을 막지 않는다.
- 적재 스크립트(`shared/graph/`)를 반복 실행 가능하게 만들면 (`MERGE` 사용), clone한 사람 누구나 같은 그래프를 다시 만들 수 있다.
- 12/24 "깨끗한 환경 설치 재현"도 이 방식으로 통과한다.

Aura는 이 프로젝트의 기본 경로가 아니다 (6절 참고).

---

## 2. 환경 설정 (처음 한 번)

### 2-1. 준비물 확인

| 항목 | 확인 방법 |
|---|---|
| Windows 10/11 64비트 | 설정 → 시스템 → 정보 |
| 가상화 켜짐 | 작업 관리자 → 성능 → CPU → "가상화: 사용" |
| 여유 디스크 | 최소 10GB 권장 (이미지와 데이터) |
| 메모리 | 8GB 이상 권장. 적으면 4절의 메모리 제한을 참고 |

가상화가 "사용 안 함"이면 PC 부팅 시 BIOS/UEFI 설정에서 가상화(Intel VT-x 또는 AMD-V, SVM)를 켜야 한다. 제조사마다 메뉴가 달라서 PC 모델명으로 검색한다.

### 2-2. WSL2 확인

Docker Desktop은 Windows에서 WSL2 위에서 돌아간다. 프로젝트 폴더는 Windows에 그대로 두면 되고, **WSL 안에서 폴더를 다시 만들 필요는 없다.**

PowerShell에서:

```powershell
wsl --status
```

- "기본 버전: 2"가 보이면 정상이다.
- 명령이 없거나 오류가 나면 관리자 PowerShell에서 `wsl --install` 실행 후 재부팅한다.
- 업데이트가 필요하면 `wsl --update`.

### 2-3. Docker Desktop 설치

1. https://www.docker.com/products/docker-desktop/ 에서 Windows용을 받아 설치한다.
2. 설치 중 **"Use WSL 2 instead of Hyper-V"** 옵션이 있으면 체크한다.
3. 설치가 끝나면 재부팅하고 Docker Desktop을 한 번 실행한다. 왼쪽 아래가 "Engine running"(초록)이 될 때까지 기다린다.
4. ⚠️ **라이선스:** 개인과 소규모 사용은 무료이지만, 기업·교육기관의 규모에 따라 유료 조건이 있다. 설치 전에 약관을 한 번 확인한다.

설치 확인 (새 PowerShell 창에서):

```powershell
docker --version
docker compose version
```

둘 다 버전이 출력되면 된다.

### 2-4. 레포 clone과 `.env` 만들기

```powershell
git clone https://github.com/encore-ai-campus/mle-02-p3-team3
cd mle-02-p3-team3
```

`.env.example`을 복사한다.

PowerShell:
```powershell
Copy-Item .env.example .env
```

Git Bash:
```bash
cp .env.example .env
```

`.env`를 열어 **최소한** 아래 값을 채운다.

```
NEO4J_PASSWORD=여기에_8자_이상_비밀번호
NEO4J_URI=bolt://localhost:7687
```

- 비밀번호는 8자 이상이어야 한다 (Neo4j 5의 최소 길이).
- 이 비밀번호는 로컬 전용이므로 각자 정해도 된다. 팀원끼리 맞출 필요가 없다.
- ❌ `.env`는 **절대 커밋하지 않는다.** `.gitignore`에 이미 들어 있지만, `git status`에 `.env`가 보이면 멈추고 확인한다.
- ❌ API 키(OpenAI, Langfuse 등)는 채팅에 올리지 않는다.

### 2-5. Neo4j 띄우기

프로젝트 루트(`docker-compose.yml`이 있는 폴더)에서:

```powershell
docker compose up -d
```

- 처음에는 이미지를 내려받느라 1~3분 걸린다.
- `-d`는 백그라운드 실행이다.
- 이 명령은 같은 폴더의 `.env`를 자동으로 읽어 `NEO4J_PASSWORD`를 채운다.
- 비밀번호를 비워 두면 `set NEO4J_PASSWORD in .env` 오류로 멈춘다. 의도한 동작이다.

상태 확인:

```powershell
docker compose ps
docker compose logs neo4j --tail 30
```

로그에 `Started.`가 보이면 준비 완료다.

### 2-6. 접속 확인

1. 브라우저에서 `http://localhost:7474`를 연다.
2. Connect URL은 `bolt://localhost:7687`, Username은 `neo4j`, Password는 `.env`에 넣은 값을 입력한다.
3. 상단 입력창에 아래를 실행해서 결과가 나오면 성공이다.

```cypher
RETURN 1;
```

버전 확인:

```cypher
CALL dbms.components() YIELD name, versions RETURN name, versions;
```

### 2-7. 파이썬에서 연결 확인

의존성은 `requirements.txt`와 `pyproject.toml`에 정리해서 쓴다 (팀 규칙: 한 줄에 패키지 하나, 알파벳순). 드라이버 패키지는 `neo4j`다.

```python
import os
from neo4j import GraphDatabase

uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
password = os.environ["NEO4J_PASSWORD"]

driver = GraphDatabase.driver(uri, auth=("neo4j", password))
driver.verify_connectivity()
print("연결 성공")
driver.close()
```

`.env`를 파이썬이 읽게 하려면 `python-dotenv`를 쓰거나, `shared/config.py`에서 한 번에 읽도록 팀이 정한다 (12/14 킥오프에서 결정).

---

## 3. 매일 쓰는 명령어

| 하고 싶은 일 | 명령어 | 데이터 |
|---|---|---|
| 켜기 (처음 포함) | `docker compose up -d` | 유지 |
| 잠깐 끄기 | `docker compose stop` | 유지 |
| 다시 켜기 | `docker compose start` | 유지 |
| 컨테이너 삭제 | `docker compose down` | **유지** (볼륨 남음) |
| 컨테이너 + 데이터 삭제 | `docker compose down -v` | **삭제됨** ⚠️ |
| 로그 보기 | `docker compose logs -f neo4j` | - |
| 컨테이너 안에서 Cypher 실행 | `docker compose exec neo4j cypher-shell -u neo4j -p <비밀번호>` | - |

`-v`가 붙으면 `neo4j_data` 볼륨(그래프 전체)이 사라진다. 이 경우 적재 스크립트를 다시 돌리면 복구된다. 그래서 적재 스크립트는 언제든 처음부터 다시 실행할 수 있어야 한다.

---

## 4. 주의사항

### 4-1. 초기 비밀번호는 "처음 한 번"만 적용된다
`NEO4J_AUTH`는 볼륨이 **처음 만들어질 때만** 쓰인다. 나중에 `.env`의 비밀번호를 바꿔도 이미 만들어진 DB에는 반영되지 않아 접속이 거부된다.
해결: 데이터를 잃어도 괜찮다면 `docker compose down -v` 후 다시 `up -d`.

### 4-2. 버전을 고정한다 (제안)
현재 [docker-compose.yml](docker-compose.yml)의 이미지는 `neo4j:5`다. 이 태그는 "최신 5.x"를 따라가므로 팀원마다 받는 시점에 따라 버전이 달라질 수 있다.
`neo4j:5.26`처럼 구체적인 버전으로 고정하는 것을 제안한다. ⚠️ 정확한 태그는 Docker Hub의 `neo4j` 이미지 페이지에서 확인하고, 12/14 킥오프에서 정해 `docker-compose.yml`에 반영한다.

### 4-3. 제약 조건을 먼저 만들고 적재한다
유니크 제약이 없으면 `MERGE`가 느리고, 재적재 시 중복 노드가 생길 수 있다. [shared/contracts/graph_schema.md](shared/contracts/graph_schema.md) 7절의 제약·인덱스 Cypher를 **적재 전에** 실행한다.

### 4-4. 벡터 인덱스는 차원이 고정이다
`Chunk.embedding` 인덱스는 만들 때 벡터 차원을 지정한다. 임베딩 모델을 바꾸면 인덱스를 새로 만들고 임베딩도 다시 넣어야 한다. 그래서 12/15(CP1) "벡터 저장소 확정" 전에 임베딩 모델을 정해야 한다.
임베딩 생성은 OpenAI 비용이 드니 **한 번 만들어 파일로 캐시**하고 팀이 공유한다.

### 4-5. 단일 DB만 쓴다
Community 에디션은 사용자 DB를 하나(`neo4j`)만 쓴다. `CREATE DATABASE`로 여러 DB를 나눌 수 없다. 테스트용 그래프가 필요하면 별도 컨테이너를 쓰거나 라벨/속성으로 구분한다.

### 4-6. APOC에 의존하지 않는다
APOC 플러그인은 기본 이미지에 포함돼 있지 않다. 쓰려면 compose에 `NEO4J_PLUGINS: '["apoc"]'`를 추가해야 한다. 가능하면 순수 Cypher로 작성해 로컬/Aura 어디서든 같은 코드가 돌게 한다.

### 4-7. 메모리
Docker Desktop(WSL2)은 기본으로 PC 메모리의 상당 부분을 가져간다. 느리거나 PC가 버벅이면 `C:\Users\<이름>\.wslconfig`에 다음처럼 제한한다 (값은 PC 사양에 맞게):

```
[wsl2]
memory=6GB
```

저장 후 PowerShell에서 `wsl --shutdown`을 실행하고 Docker Desktop을 다시 켠다.

### 4-8. 볼륨은 이름 있는 볼륨을 쓴다
현재 설정은 `neo4j_data:/data`(Docker가 관리하는 볼륨)다. Windows 폴더를 직접 마운트(`C:\...:/data`)하면 느리고 권한 문제가 생길 수 있어서 쓰지 않는다. 데이터 파일은 레포에 포함되지 않는다.

### 4-9. 보안
- 포트 7474/7687은 로컬에서만 쓴다. 공용 Wi-Fi에서 방화벽 허용 팝업이 뜨면 "개인 네트워크만" 허용한다.
- 로컬 비밀번호도 `.env`에만 두고 코드, 노트북, 슬랙에 적지 않는다.

---

## 5. 문제 해결

| 증상 | 원인 | 해결 |
|---|---|---|
| `docker: command not found` / 인식 안 됨 | Docker Desktop 미설치 또는 PATH 반영 전 | 설치 후 **새 터미널**을 연다. 그래도 안 되면 재부팅 |
| `error during connect ... pipe ... docker_engine` | Docker Desktop이 꺼져 있음 | Docker Desktop을 실행하고 Engine running을 기다린다 |
| `set NEO4J_PASSWORD in .env` | `.env`가 없거나 값이 비어 있음 | 2-4 다시 확인. `.env`는 compose 파일과 같은 폴더에 있어야 함 |
| `port is already allocated` (7474/7687) | 다른 Neo4j나 프로그램이 포트를 사용 중 | 기존 Neo4j Desktop/서비스를 끄거나 compose의 포트 앞 숫자를 바꾼다 (예: `"7475:7474"`). 바꾸면 접속 주소도 바뀐다 |
| `AuthenticationRateLimit` / `Unauthorized` | 비밀번호 불일치 | `.env` 값을 확인. 4-1에 해당하면 `down -v` 후 재생성 |
| `ServiceUnavailable` / 연결 거부 | 아직 기동 중이거나 꺼져 있음 | `docker compose ps`, 로그에서 `Started.` 확인. 기동에 10~30초 걸릴 수 있음 |
| 브라우저 접속은 되는데 파이썬만 실패 | URI 불일치 | 로컬은 `bolt://localhost:7687`. Aura 주소 형식(`neo4j+s://`)을 쓰지 않았는지 확인 |
| WSL 관련 오류로 Docker가 안 켜짐 | WSL 미설치 또는 오래됨 | `wsl --update`, 가상화 켜짐 확인 (2-1, 2-2) |

---

## 6. Aura와의 차이 (참고)

Cypher 문법, 파이썬 드라이버, 벡터 인덱스 사용법은 같다.

| | Aura | 로컬 Neo4j 5 (Community) |
|---|---|---|
| 접속 주소 | `neo4j+s://xxxx.databases.neo4j.io` | `bolt://localhost:7687` |
| 운영 | 관리형 (백업·업그레이드 자동) | 직접 관리. 컨테이너와 볼륨을 지우면 끝 |
| DB 개수 | 인스턴스당 1개 | 사용자 DB 1개 |
| 용량·인원 | Free는 용량 제한과 인스턴스 수 제한 | 내 디스크만큼 |
| 플러그인 | APOC 코어 등 기본 제공 | 별도 설정 필요 |
| 관리 도구 | 콘솔 | 브라우저(7474), cypher-shell |

⚠️ Aura Free의 현재 한도는 Neo4j 공식 사이트에서 직접 확인한다. 우리 데이터 규모(제품 5,359건, 성분 318건, 조문, 청크)가 들어가는지는 사용 직전에 계산해 본다.

**Aura 사용 방침(제안):** 개발은 전원 로컬, Aura는 최종 데모나 Streamlit 배포용 하나만 쓴다. 코드는 `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` 환경변수로만 접속하게 만들어 `.env` 값만 바꿔서 오갈 수 있게 한다.

---

## 7. 이번 협업에서의 사용 규칙

1. **각자 로컬 Neo4j**로 개발한다. 공유 DB는 없다.
2. **적재 스크립트는 `shared/graph/`에 둔다.**
   - 여러 번 실행해도 같은 결과가 나오게 `MERGE`로 작성한다.
   - 순서: 제약·인덱스 생성 → 노드 적재 → 관계 적재 → 임베딩 적재.
3. **데이터 공유 방식**
   - 원천 데이터 원본: `shared/data/raw/` (git 제외, 드라이브로 공유)
   - 정제된 작은 파일: `shared/data/processed/` (커밋)
   - 임베딩 캐시: 크기가 크면 드라이브로 공유
4. **스키마의 기준 문서**는 [shared/contracts/graph_schema.md](shared/contracts/graph_schema.md)다. 노드 라벨이나 관계를 바꾸고 싶으면 `shared/` 규칙대로 PR을 올리고 3명이 승인한다 (필드는 추가만 허용).
5. **적재가 끝났는지 확인하는 쿼리** (적재 담당이 결과 숫자를 공유한다):

```cypher
MATCH (n) RETURN labels(n) AS label, count(*) AS cnt ORDER BY cnt DESC;
MATCH ()-[r]->() RETURN type(r) AS rel, count(*) AS cnt ORDER BY cnt DESC;
SHOW INDEXES;
SHOW CONSTRAINTS;
```

6. 실수로 그래프를 망가뜨렸으면 `docker compose down -v` → `up -d` → 적재 스크립트 재실행으로 처음 상태로 돌아간다.

---

## 8. 12/14 킥오프에서 정할 것

- [ ] Neo4j 이미지 버전 고정 (4-2)
- [ ] 임베딩 모델 (벡터 차원이 여기서 결정됨, 4-4)
- [ ] `.env`를 읽는 방식 (`python-dotenv` 또는 `shared/config.py`)
- [ ] Python 버전 (계획서는 3.11, 현재 `.python-version`은 3.12)
- [ ] Aura를 최종 데모에 쓸지 여부 (6절)
- [ ] 적재 담당과 스키마 담당의 작업 경계 (스키마 확정 후 `MERGE` 부분을 누가 쓸지)
