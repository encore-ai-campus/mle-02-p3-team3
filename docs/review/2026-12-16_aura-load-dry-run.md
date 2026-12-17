# Aura 구조 데이터 적재 드라이런 기록

**기록 갱신:** 2026-12-17  
**상태:** 오프라인 드라이런과 격리된 로컬 Neo4j Cypher 재실행 검증 완료. Aura 접속·쓰기 없음.

## 입력 고정

제품과 성분 원천은 [입력 manifest](2026-12-16_aura-load-manifest.md)의 2026-12-13 파일이다. 성분 승인 상태는 [PR #27](https://github.com/encore-ai-campus/mle-02-p3-team3/pull/27)이 반영된 main 커밋 `5ecd887567be99f4f4210492222fdad7f6b17849`의 `shared/data/processed/ingredient_id_map.csv`를 사용했다. 현재 작업 트리의 CSV는 이전 사본(318행 전부 PENDING)이므로 적재 입력에 사용하지 않았다.

| 입력 | SHA-256 |
|---|---|
| 제품 JSON | `f5240db3c88e877dbcde8cdd49ab54e66167dd1a33260709f299fd465e1d7b79` |
| 성분 JSON | `86f8fcc8e3e9fdfce49961129b725e1b1683787926a137b937da3dd470b27e1e` |
| 최신 main 성분 매핑 CSV | `c7b05ca9c09975945d5f36b1cc235b3dd79479e321809c9c6d6d95f0598322ef` |

드라이런은 원본 바이트 해시를 확인하는 `transform_snapshot` 결과를 `load_bundle(None, bundle)`로 넘겼다. 이어 별도 임시 Neo4j 5.26.33 컨테이너에서 같은 bundle과 loader의 Cypher를 실행했다. 공식 Python Neo4j 드라이버는 저장소 환경에 없어 임시 `cypher-shell` 어댑터를 사용했으며, 드라이버의 transaction retry 동작 자체는 이 검증 범위에 포함하지 않았다.

## 예상 MERGE 건수

| 노드·관계 | 예상 건수 | 범위 |
|---|---:|---|
| Product | 5,395 | 전 제품 스냅샷. `listed_at=CRET_DTM` |
| Ingredient | 4 | 최신 main에서 승인된 골든셋 성분 |
| Rule | 3 | 지정 2종, 해제 1종 |
| `BLOCKED_BY` | 4 | 승인 성분 지정 이력, 해제일 포함 |
| `RELEASED_BY` | 2 | 해제 이력 보조 관계 |
| `CONTAINS` | 0 | 제품-성분 연결 검수 전이므로 확정 관계 없음 |

합계는 노드 5,402개, 관계 6개다. 이 수는 DB에 이미 존재하는 행을 제외한 신규 생성 수가 아니라, 드라이런에서 계획한 MERGE 입력 건수다.

감사 전용 입력은 그래프에 쓰지 않는다.

| 감사 항목 | 건수 | 처리 |
|---|---:|---|
| PENDING 성분 제외 | 314 | 확정 Ingredient 노드/경로에서 제외 |
| 제품 원료 원문 검수 대기열 | 5,394 | 원문 보존. exact-name 후보 4건도 미검수 |
| 결측 예외 | 12 | 제조사 7, 제조국 3, 적용시작일 1, 원료명 1 |

`CRET_DTM`은 5,395행에 모두 있어 Product `listed_at`에 사용한다. 누락된 `STT_YMD`는 적용시작일이며 `listed_at` 대신 쓰지 않는다. 원료명이 비어 있는 제품은 Product로 남기되 연결을 만들지 않는다. 제조사·제조국 결측과 해제일 `null`은 원천 값 그대로 반영해 이전 적재의 오래된 원천 값을 지운다. 사용자 메모·파생 상태·이번 스냅샷에 없는 분류/공고 정보는 보존한다.

## 미포함 범위와 다음 게이트

- 이 번들은 제품–성분 확정 연결이 없으므로 제품 질문에 답할 수 있는 전체 경로가 아니다. 대표 `BLACKMARKET CUTS Pre Workout`–Evodiamine 연결도 검수 승인이 아직 없다.
- `BASED_ON`/`CITES` 및 Article/ArticleVersion/Chunk 변환은 법령 결정안 승인 전까지 빠져 있다. 골든셋 제품 경로도 법적 근거 그래프까지 검증하지 않았다.
- 로컬 Neo4j 확인은 Cypher 문법, 제약조건 생성, `MERGE` 재실행, 실제 속성 보존을 검증한다. 공식 Bolt 드라이버의 재시도·transaction wrapper, 기존 Aura 데이터, Aura 권한/동시성/네트워크 동작은 검증하지 않는다.
- 이 보고서는 실제 적재 승인이나 완료 기록이 아니다. 실제 DB 실행 전 대상 환경, 현재 데이터/백업, 검토된 드라이런을 확인하고 별도 쓰기 승인을 받아야 한다.

## 격리 로컬 Neo4j 검증 (2026-12-17)

Compose 프로젝트 `aura-smoke-20261217`와 새 `aura-smoke-20261217_neo4j_data` 볼륨만 사용했다. 입력 bundle은 위의 세 SHA-256이 일치하는 제품·성분 JSON과 main 커밋 `5ecd887567be99f4f4210492222fdad7f6b17849`의 ID 매핑 CSV로 생성했다. 동일한 입력으로 첫 번째와 두 번째 실행을 마친 뒤 모든 임시 컨테이너·볼륨·네트워크를 제거했다.

| 실행 후 | Product | Ingredient | Rule | `BLOCKED_BY` | `RELEASED_BY` | `CONTAINS` |
|---|---:|---:|---:|---:|---:|---:|
| 첫 실행 | 5,395 | 4 | 3 | 4 | 2 | 0 |
| 두 번째 실행 | 5,395 | 4 | 3 | 4 | 2 | 0 |

두 실행 사이에 원천상 제조사가 없는 제품 하나에 임시 `maker`, `category`, `evidence_status` 값을 넣었다. 두 번째 실행 뒤 원천 소유 필드 `maker`는 `null`로 정리되고 사용자 분류 `category`와 파생 상태 `evidence_status`는 보존됐다. `Product.listed_at`은 Neo4j에서 `DATE NOT NULL`로 확인했다. 두 실행 뒤 노드·관계 건수는 같았다.

실행 명령은 `docker compose -p aura-smoke-20261217 up -d neo4j`, `PYTHONPATH=. uv run --locked python /tmp/aura_smoke_20261217.py`, `docker compose -p aura-smoke-20261217 down -v --remove-orphans`였다. 임시 harness는 `/tmp`에만 두고 저장소에 추가하지 않았다. 실제 Aura 상태와 검색·법령 경로는 확인하지 않았다.

## 재현 명령

`sha256sum` 결과가 위 입력 표의 세 SHA-256과 모두 일치하는지 확인한다. 하나라도 다르면 드라이런을 실행하지 말고 입력 원천을 다시 확인한다. `transform_snapshot`도 파싱 전에 같은 고정 해시를 검사한다.

```bash
mkdir -p .superpowers/sdd/2026-12-16-aura-full-load
git show 5ecd887567be99f4f4210492222fdad7f6b17849:shared/data/processed/ingredient_id_map.csv > .superpowers/sdd/2026-12-16-aura-full-load/ingredient_id_map_origin_main.csv
sha256sum shared/data/raw/block/block_product_2026-12-13.json shared/data/raw/block/block_ingredient_2026-12-13.json .superpowers/sdd/2026-12-16-aura-full-load/ingredient_id_map_origin_main.csv

uv run --locked python - <<'PY'
from pathlib import Path
from shared.graph.transform import transform_snapshot
from shared.graph.loader import load_bundle

raw = Path("shared/data/raw/block")
mapping = Path(".superpowers/sdd/2026-12-16-aura-full-load/ingredient_id_map_origin_main.csv")
bundle = transform_snapshot(
    (raw / "block_product_2026-12-13.json").read_bytes(),
    (raw / "block_ingredient_2026-12-13.json").read_bytes(),
    mapping.read_bytes(),
)
print(load_bundle(None, bundle))
PY
```
