"""법령 조문 청크를 적재합니다. 기본은 드라이런이며 DB에 연결하지 않습니다.

    python -m members.search.tools.load_chunks            # 드라이런(연결 없음)
    python -m members.search.tools.load_chunks --check    # 대상 DB를 읽기만 해서 실제 예정 건수 확인
    python -m members.search.tools.load_chunks --write --confirm-host <호스트> [--allow-remote] \
        --run-id <회차> --expect-database <DB> --expect-hash <해시> --expect-chunks <건수> --expect-links <건수>

``--check``로 확인한 해시·대상·건수를 팀에 공유해 승인받은 뒤 ``--write``합니다. 실행 시점의 값이 다르면 멈춥니다.
제약은 만들지 않습니다. ``Chunk.doc_id`` 유일 제약(graph_schema.md 7절)이 없으면 쓰지 않습니다.
``paragraph``(항 번호)와 ``item``(호 번호)는 원문 조각에서 읽어 채우고, 없으면 null입니다.
``embedding``과 ``published_at``(원문 게시일, 원천에 없음)은 채우지 않습니다.
접속 정보는 환경변수 ``NEO4J_URI``, ``NEO4J_USERNAME``, ``NEO4J_PASSWORD``에서만 읽고 출력하지 않습니다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from neo4j.exceptions import DriverError, Neo4jError

from members.search.tools.chunk_law import LawChunk, build_chunks
from shared.graph.law import ARTICLES, build_law
from shared.graph.run_load import UsageError, check_write_target

MAX_BATCH = 500

_CONSTRAINTS = """
SHOW CONSTRAINTS YIELD type, labelsOrTypes, properties
WHERE labelsOrTypes = ['Chunk'] AND properties = ['doc_id'] AND (type CONTAINS 'UNIQUE' OR type CONTAINS 'KEY')
RETURN count(*) AS n
"""
_VERSIONS = "MATCH (v:ArticleVersion) WHERE v.version_id IN $ids RETURN count(v) AS n"
_CHUNKS = "MATCH (c:Chunk) WHERE c.doc_id IN $ids RETURN count(c) AS n"
# ID에는 본문 해시가 들어 있어 정상이면 0입니다. 다른 경로로 만든 청크가 있으면 ON CREATE라 덮어쓰지 못합니다.
_STALE = """
UNWIND $rows AS row
MATCH (c:Chunk {doc_id: row.doc_id})
WHERE c.text <> row.text OR c.text IS NULL OR c.url <> row.url OR c.url IS NULL
   OR coalesce(toString(c.paragraph), '') <> coalesce(toString(row.paragraph), '')
   OR coalesce(toString(c.item), '') <> coalesce(toString(row.item), '')
RETURN count(c) AS n
"""
_LINKS = """
UNWIND $rows AS row
MATCH (:ArticleVersion {version_id: row.version_id})-[e:EVIDENCED_BY]->(:Chunk {doc_id: row.doc_id})
RETURN count(e) AS n
"""
# 이미 있는 노드·관계는 바꾸지 않습니다. created_run은 이번 회차가 만든 것을 되돌릴 때 씁니다.
_MERGE = """
UNWIND $rows AS row
MATCH (v:ArticleVersion {version_id: row.version_id})
MERGE (c:Chunk {doc_id: row.doc_id})
ON CREATE SET c.url = row.url, c.text = row.text, c.paragraph = row.paragraph, c.item = row.item,
    c.observed_at = row.observed_at, c.created_run = $run_id
MERGE (v)-[e:EVIDENCED_BY]->(c)
ON CREATE SET e.created_run = $run_id
RETURN count(*) AS processed
"""


@dataclass(frozen=True)
class Plan:
    input_hash: str
    rows: list[dict]

    @property
    def version_ids(self) -> list[str]:
        return sorted({row["version_id"] for row in self.rows})


def _row(chunk: LawChunk) -> dict:
    row = {
        key: asdict(chunk)[key]
        for key in ("doc_id", "version_id", "paragraph", "item", "url", "text")
    }
    row["observed_at"] = date.fromisoformat(chunk.observed_at)
    return row


def build_plan(path: Path = ARTICLES) -> Plan:
    """원천에서 적재할 행을 만들고, 조문 버전 ID가 조문 적재 코드와 같은지 확인합니다."""
    rows = [_row(chunk) for chunk in build_chunks(path)]
    if len({row["doc_id"] for row in rows}) != len(rows):
        raise ValueError("청크 ID가 중복됩니다")
    unknown = {row["version_id"] for row in rows} - {
        v.version_id for v in build_law(path)[1]
    }
    if unknown:
        raise ValueError(f"조문 적재 코드에 없는 버전: {sorted(unknown)}")
    canonical = json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str)
    return Plan(hashlib.sha256(canonical.encode()).hexdigest()[:16], rows)


def _count(tx: Any, query: str, **parameters: object) -> int:
    return tx.run(query, **parameters).single()["n"]


def _read_state(tx: Any, plan: Plan) -> dict[str, int]:
    return {
        "constraint": _count(tx, _CONSTRAINTS),
        "versions": _count(tx, _VERSIONS, ids=plan.version_ids),
        "chunks": _count(tx, _CHUNKS, ids=[row["doc_id"] for row in plan.rows]),
        "stale": _count(tx, _STALE, rows=plan.rows),
        "links": _count(
            tx,
            _LINKS,
            rows=[{k: r[k] for k in ("doc_id", "version_id")} for r in plan.rows],
        ),
    }


class PostWriteCheckError(Exception):
    """쓰기를 마친 뒤 확인에서 문제가 보였습니다. 이미 커밋된 배치가 있을 수 있습니다."""


def read_target(session: Any, plan: Plan) -> tuple[int, int, list[str]]:
    """읽기만 합니다. 새로 생길 (청크, 관계) 건수와, 쓰기 전에 해결할 문제 목록을 돌려줍니다."""
    state = session.execute_read(_read_state, plan)
    problems = []
    if not state["constraint"]:
        problems.append(
            "Chunk.doc_id 유일 제약이 없습니다. 팀 승인 후 먼저 만들어야 합니다"
        )
    if state["versions"] != len(plan.version_ids):
        problems.append(
            f"ArticleVersion이 {len(plan.version_ids)}개 필요한데 {state['versions']}개만 있습니다"
        )
    if state["stale"]:
        problems.append(
            f"같은 ID인데 본문·URL·항·호가 다른 청크 {state['stale']}개가 이미 있습니다"
        )
    return len(plan.rows) - state["chunks"], len(plan.rows) - state["links"], problems


def _merge_batch(tx: Any, rows: list[dict], run_id: str) -> None:
    processed = tx.run(_MERGE, rows=rows, run_id=run_id).single()["processed"]
    if processed != len(rows):
        raise RuntimeError(f"처리 {processed}건, 입력 {len(rows)}건이 다릅니다")


def ledger_path() -> Path:
    """배치 완료 기록 파일입니다. 저장소 밖 로컬 파일이라 이 컴퓨터에서만 재개할 수 있습니다."""
    return Path(
        os.environ.get(
            "CHUNK_LOAD_LEDGER", "shared/data/processed/chunk_load_ledger.jsonl"
        )
    )


def completed_batches(
    path: Path, run_id: str, input_hash: str, batch_size: int
) -> dict[int, int]:
    """이 회차에서 커밋을 마친 배치 번호와 행 수를 돌려줍니다. 입력이나 배치 크기가 다르면 중단합니다."""
    if not path.exists():
        return {}
    done: dict[int, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry["run_id"] != run_id:
            continue
        if entry["input_hash"] != input_hash or entry["batch_size"] != batch_size:
            raise UsageError(
                f"회차 {run_id}의 완료 기록이 다른 입력이나 배치 크기로 만들어졌습니다. 새 회차 ID를 쓰세요"
            )
        done[entry["batch"]] = entry["rows"]
    return done


def _record_batch(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def write_chunks(
    session: Any,
    plan: Plan,
    run_id: str,
    batch_size: int,
    ledger: Path | None = None,
    done: dict[int, int] | None = None,
) -> int:
    """배치마다 커밋하고, 커밋이 끝난 뒤에 완료를 기록합니다. 기록된 배치는 다시 쓰지 않습니다."""
    committed = 0
    for number, start in enumerate(range(0, len(plan.rows), batch_size)):
        if number in (done or {}):
            continue
        rows = plan.rows[start : start + batch_size]
        session.execute_write(_merge_batch, rows, run_id)
        committed += 1
        if ledger is not None:
            _record_batch(
                ledger,
                {
                    "run_id": run_id,
                    "input_hash": plan.input_hash,
                    "batch_size": batch_size,
                    "batch": number,
                    "rows": len(rows),
                    "at": datetime.now(UTC).isoformat(timespec="seconds"),
                },
            )
    return committed


def _default_driver(uri: str) -> Any:
    from neo4j import GraphDatabase  # 드라이런에는 필요 없어 지연 import

    auth = (
        os.environ.get("NEO4J_USERNAME", "neo4j"),
        os.environ.get("NEO4J_PASSWORD", ""),
    )
    return GraphDatabase.driver(uri, auth=auth)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="DB를 읽기만 합니다")
    mode.add_argument("--write", action="store_true", help="DB에 씁니다")
    parser.add_argument("--confirm-host")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--run-id")
    parser.add_argument(
        "--expect-database", help="승인받은 대상 database. --database와 같아야 쓴다"
    )
    parser.add_argument("--expect-hash")
    parser.add_argument("--expect-chunks", type=int)
    parser.add_argument("--expect-links", type=int)
    parser.add_argument("--database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--articles", type=Path, default=ARTICLES)
    return parser


def main(
    argv: list[str] | None = None,
    *,
    driver_factory: Callable[[str], Any] = _default_driver,
    out=None,
) -> int:
    args = _parser().parse_args(argv)
    out = out or sys.stdout
    try:
        plan = build_plan(args.articles)
        print(
            f"입력 해시 {plan.input_hash}: 청크 {len(plan.rows)}건, EVIDENCED_BY {len(plan.rows)}건, "
            f"연결할 조문 버전 {len(plan.version_ids)}개",
            file=out,
        )
        if not (args.check or args.write):
            print(
                "드라이런(DB 연결 없음). 위 건수는 대상에 아무것도 없을 때의 최대치입니다.",
                file=out,
            )
            return 0
        if not 1 <= args.batch_size <= MAX_BATCH:
            raise UsageError(f"--batch-size는 1~{MAX_BATCH}입니다")
        uri = os.environ.get("NEO4J_URI")
        if not uri:
            raise UsageError("NEO4J_URI가 필요합니다")
        if args.write:
            check_write_target(uri, args.confirm_host, args.allow_remote)
            if not args.run_id or args.expect_hash != plan.input_hash:
                raise UsageError(
                    "--run-id가 필요하고 --expect-hash가 이번 입력 해시와 같아야 합니다"
                )
            if args.expect_database != args.database:
                raise UsageError(
                    "--expect-database가 승인받은 database이고 --database와 같아야 합니다"
                )
        driver = driver_factory(uri)
        try:
            with driver.session(database=args.database) as session:
                new_chunks, new_links, problems = read_target(session, plan)
                print(
                    f"대상 database {args.database}: 새 청크 {new_chunks}건, 새 관계 {new_links}건",
                    file=out,
                )
                if args.check:
                    for problem in problems:
                        print(f"주의: {problem}", file=out)
                    return 0
                if problems:
                    raise UsageError("; ".join(problems))
                path = ledger_path()
                done = completed_batches(
                    path, args.run_id, plan.input_hash, args.batch_size
                )
                already = sum(
                    done.values()
                )  # 이전 실행에서 이미 커밋한 행은 승인 건수에 포함된다
                if (args.expect_chunks, args.expect_links) != (
                    new_chunks + already,
                    new_links + already,
                ):
                    raise UsageError(
                        "승인받은 건수와 지금 예정 건수가 다릅니다. 다시 확인받아야 합니다"
                    )
                batches = write_chunks(
                    session, plan, args.run_id, args.batch_size, path, done
                )
                print(f"회차 {args.run_id}: 커밋한 배치 {batches}개", file=out)
                left_chunks, left_links, problems = read_target(session, plan)
                if (left_chunks, left_links) != (0, 0) or problems:
                    raise PostWriteCheckError(
                        f"쓰기 후 확인 실패(회차 {args.run_id}): 빠진 청크 {left_chunks}, "
                        f"빠진 관계 {left_links}, 주의 {problems or '없음'}. "
                        "이미 커밋된 배치가 있을 수 있으니 다시 쓰지 말고 --check로 상태를 먼저 본다"
                    )
        finally:
            driver.close()
    except Neo4jError as exc:
        # 메시지에는 접속 주소가 들어갈 수 있어 코드만 출력합니다.
        print(f"중단: Neo4j가 요청을 거부했습니다({exc.code})", file=sys.stderr)
        return 2
    except DriverError as exc:
        print(f"중단: Neo4j 연결 실패({type(exc).__name__})", file=sys.stderr)
        return 2
    except PostWriteCheckError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except (UsageError, ValueError, OSError) as exc:
        print(f"중단: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
