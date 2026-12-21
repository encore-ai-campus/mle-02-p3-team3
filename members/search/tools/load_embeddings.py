"""적재된 법령 조문 청크에 임베딩을 채우고 벡터 인덱스를 만듭니다. 기본은 드라이런이며 DB에 연결하지 않습니다.

    python -m members.search.tools.load_embeddings            # 드라이런(연결 없음)
    python -m members.search.tools.load_embeddings --check    # 대상 DB를 읽기만 해서 실제 예정 건수 확인
    python -m members.search.tools.load_embeddings --write --confirm-host <호스트> [--allow-remote] \
        --run-id <회차> --expect-database <DB> --expect-hash <해시> --expect-embeddings <건수> --expect-index <0|1>

벡터는 ``law_embeddings``가 만든 로컬 캐시에서 읽고 여기서는 API를 부르지 않습니다.
``--check``로 확인한 해시·대상·건수를 팀에 공유해 승인받은 뒤 ``--write``합니다. 실행 시점의 값이 다르면 멈춥니다.
``embedding``이 없는 청크만 채우고 이미 있는 값은 덮어쓰지 않습니다. 채우기는 트랜잭션 하나입니다.
벡터 인덱스 ``chunk_embedding``(graph_schema.md 7절)은 없을 때만 만듭니다. 스키마 변경이라 함께 승인받아야 합니다.
``FAILED`` 인덱스가 있으면 쓰지 않고, 쓴 뒤에는 인덱스가 ``ONLINE``이 될 때까지 기다립니다. 안 되면 종료 코드 3입니다.

되돌리기(건수를 먼저 세고 승인받은 뒤 직접 실행):

    MATCH (c:Chunk {embedding_run: $run_id}) RETURN count(c);
    MATCH (c:Chunk {embedding_run: $run_id}) REMOVE c.embedding, c.embedding_model, c.embedding_run;
    DROP INDEX chunk_embedding;  // 이 회차가 만들었을 때만
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from neo4j.exceptions import DriverError, Neo4jError

from members.search.tools.law_embeddings import CACHE, StaleEmbeddings, load_vectors
from members.search.tools.load_chunks import (
    PostWriteCheckError,
    _default_driver,
    build_plan,
)
from shared.graph.law import ARTICLES
from shared.graph.run_load import UsageError, check_write_target
from shared.llm import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL

INDEX_NAME = "chunk_embedding"
INDEX_TIMEOUT_SECONDS = 300
_AWAIT_INDEX = "CALL db.awaitIndex($name, $seconds)"

_INDEX = """
SHOW INDEXES YIELD name, type, labelsOrTypes, properties, options, state
WHERE name = $name OR (type = 'VECTOR' AND labelsOrTypes = ['Chunk'] AND properties = ['embedding'])
RETURN name, type, labelsOrTypes, properties, options, state
"""
# 청크 ID가 같아도 본문이 다르면 그 벡터는 다른 글의 것입니다.
_STATE = """
UNWIND $rows AS row
MATCH (c:Chunk {doc_id: row.doc_id})
RETURN count(c) AS found,
    count(CASE WHEN c.text = row.text THEN 1 END) AS same_text,
    count(c.embedding) AS embedded,
    count(CASE WHEN c.embedding IS NOT NULL AND coalesce(c.embedding_model, '') <> $model THEN 1 END) AS other_model
"""
_SET = """
UNWIND $rows AS row
MATCH (c:Chunk {doc_id: row.doc_id})
WHERE c.embedding IS NULL AND c.text = row.text
SET c.embedding = row.vector, c.embedding_model = $model, c.embedding_run = $run_id
RETURN count(c) AS processed
"""
# DDL은 파라미터를 받지 않아, 코드의 상수만 넣어 문장을 만듭니다.
_CREATE_INDEX = f"""
CREATE VECTOR INDEX {INDEX_NAME} IF NOT EXISTS
FOR (n:Chunk) ON (n.embedding)
OPTIONS {{indexConfig: {{`vector.dimensions`: {EMBEDDING_DIMENSIONS:d}, `vector.similarity_function`: 'cosine'}}}}
"""


@dataclass(frozen=True)
class Plan:
    input_hash: str
    rows: list[dict]


@dataclass(frozen=True)
class Target:
    new_embeddings: int
    new_index: int
    index_state: str
    problems: list[str]


def build_embedding_plan(articles: Path = ARTICLES, cache: Path = CACHE) -> Plan:
    """청크와 캐시 벡터를 짝짓습니다. 캐시가 없거나 지금 청크와 다르면 예외를 냅니다."""
    vectors = load_vectors(articles, cache)
    rows = [
        {"doc_id": row["doc_id"], "text": row["text"], "vector": vectors[row["doc_id"]]}
        for row in build_plan(articles).rows
    ]
    if {len(row["vector"]) for row in rows} != {EMBEDDING_DIMENSIONS}:
        raise StaleEmbeddings("캐시 벡터의 차원이 인덱스 차원과 다릅니다")
    canonical = json.dumps([EMBEDDING_MODEL, EMBEDDING_DIMENSIONS, rows], ensure_ascii=False)
    return Plan(hashlib.sha256(canonical.encode()).hexdigest()[:16], rows)


def _read(tx: Any, plan: Plan) -> tuple[list[dict], dict]:
    indexes = [dict(record) for record in tx.run(_INDEX, name=INDEX_NAME)]
    state = tx.run(_STATE, rows=plan.rows, model=EMBEDDING_MODEL).single()
    return indexes, dict(state)


def _index_problem(index: dict) -> str | None:
    """이미 있는 인덱스가 만들려는 것과 다르면 그 이유입니다."""
    config = (index.get("options") or {}).get("indexConfig") or {}
    same = (
        index["name"] == INDEX_NAME
        and index["type"] == "VECTOR"
        and index["labelsOrTypes"] == ["Chunk"]
        and index["properties"] == ["embedding"]
        and config.get("vector.dimensions") == EMBEDDING_DIMENSIONS
        and str(config.get("vector.similarity_function", "")).lower() == "cosine"
    )
    if not same:
        return f"설정이 다른 인덱스 {index['name']}가 이미 있습니다"
    if index["state"] == "FAILED":  # POPULATING은 정상이라 쓴 뒤에 기다립니다
        return f"인덱스 {index['name']}가 FAILED 상태입니다. 원인을 확인하고 승인받아 지운 뒤 다시 만드세요"
    return None


def read_target(session: Any, plan: Plan) -> Target:
    """읽기만 합니다."""
    indexes, state = session.execute_read(_read, plan)
    total = len(plan.rows)
    problems = [problem for index in indexes if (problem := _index_problem(index))]
    if state["found"] != total:
        problems.append(f"청크가 {total}개 필요한데 {state['found']}개입니다. load_chunks를 먼저 확인하세요")
    if state["same_text"] != state["found"]:
        problems.append(f"본문이 다른 청크 {state['found'] - state['same_text']}개가 있습니다")
    if state["other_model"]:
        problems.append(f"다른 모델이거나 모델 기록이 없는 임베딩 {state['other_model']}개가 있습니다")
    return Target(
        total - state["embedded"],
        0 if indexes else 1,
        indexes[0]["state"] if indexes else "없음",
        problems,
    )


def _set_embeddings(tx: Any, rows: list[dict], run_id: str, expected: int) -> None:
    processed = tx.run(_SET, rows=rows, model=EMBEDDING_MODEL, run_id=run_id).single()["processed"]
    if processed != expected:  # 예외를 내면 트랜잭션이 되돌려집니다
        raise RuntimeError(f"채운 청크 {processed}개, 예정 {expected}개가 다릅니다")


def _create_index(tx: Any) -> None:
    tx.run(_CREATE_INDEX).consume()


def _await_index(tx: Any) -> None:
    tx.run(_AWAIT_INDEX, name=INDEX_NAME, seconds=INDEX_TIMEOUT_SECONDS).consume()


def _write(session: Any, plan: Plan, target: Target, run_id: str) -> Target:
    """채우고, 인덱스를 만들고, ONLINE까지 확인합니다. 커밋 뒤의 실패는 PostWriteCheckError로 알립니다."""
    if target.new_embeddings:
        session.execute_write(_set_embeddings, plan.rows, run_id, target.new_embeddings)
    try:
        if target.new_index:
            session.execute_write(_create_index)
        session.execute_read(_await_index)
        after = read_target(session, plan)
    except (Neo4jError, DriverError) as exc:
        reason = getattr(exc, "code", None) or type(exc).__name__
        raise PostWriteCheckError(
            f"쓰기 후 확인 실패(회차 {run_id}): {reason}. 임베딩은 이미 커밋됐을 수 있습니다. "
            "다시 쓰지 말고 --check로 상태를 먼저 본다"
        ) from exc
    if (after.new_embeddings, after.new_index) != (0, 0) or after.index_state != "ONLINE" or after.problems:
        raise PostWriteCheckError(
            f"쓰기 후 확인 실패(회차 {run_id}): 빈 임베딩 {after.new_embeddings}, "
            f"없는 인덱스 {after.new_index}, 인덱스 상태 {after.index_state}, 주의 {after.problems or '없음'}. "
            "다시 쓰지 말고 --check로 상태를 먼저 본다"
        )
    return after


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="DB를 읽기만 합니다")
    mode.add_argument("--write", action="store_true", help="DB에 씁니다")
    parser.add_argument("--confirm-host")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--run-id")
    parser.add_argument("--expect-database", help="승인받은 대상 database. --database와 같아야 쓴다")
    parser.add_argument("--expect-hash")
    parser.add_argument("--expect-embeddings", type=int)
    parser.add_argument("--expect-index", type=int, choices=(0, 1))
    parser.add_argument("--database", default=os.environ.get("NEO4J_DATABASE", "neo4j"))
    parser.add_argument("--articles", type=Path, default=ARTICLES)
    parser.add_argument("--cache", type=Path, default=CACHE)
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
        plan = build_embedding_plan(args.articles, args.cache)
        print(
            f"입력 해시 {plan.input_hash}: 청크 {len(plan.rows)}개, 모델 {EMBEDDING_MODEL}({EMBEDDING_DIMENSIONS}), "
            f"인덱스 {INDEX_NAME}(cosine)",
            file=out,
        )
        if not (args.check or args.write):
            print("드라이런(DB 연결 없음). 위 건수는 대상에 임베딩이 하나도 없을 때의 최대치입니다.", file=out)
            return 0
        uri = os.environ.get("NEO4J_URI")
        if not uri:
            raise UsageError("NEO4J_URI가 필요합니다")
        if args.write:
            check_write_target(uri, args.confirm_host, args.allow_remote)
            if not args.run_id or args.expect_hash != plan.input_hash:
                raise UsageError("--run-id가 필요하고 --expect-hash가 이번 입력 해시와 같아야 합니다")
            if args.expect_database != args.database:
                raise UsageError("--expect-database가 승인받은 database이고 --database와 같아야 합니다")
        driver = driver_factory(uri)
        try:
            with driver.session(database=args.database) as session:
                target = read_target(session, plan)
                print(
                    f"대상 database {args.database}: 채울 임베딩 {target.new_embeddings}개, "
                    f"만들 인덱스 {target.new_index}개(지금 상태 {target.index_state})",
                    file=out,
                )
                if args.check:
                    for problem in target.problems:
                        print(f"주의: {problem}", file=out)
                    return 0
                if target.problems:
                    raise UsageError("; ".join(target.problems))
                if (args.expect_embeddings, args.expect_index) != (target.new_embeddings, target.new_index):
                    raise UsageError("승인받은 건수와 지금 예정 건수가 다릅니다. 다시 확인받아야 합니다")
                after = _write(session, plan, target, args.run_id)
                print(f"회차 {args.run_id}: 완료, 인덱스 상태 {after.index_state}", file=out)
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
    except FileNotFoundError as exc:
        print(f"중단: 파일이 없습니다({exc.filename}). 캐시는 law_embeddings --write로 만듭니다", file=sys.stderr)
        return 2
    except (UsageError, StaleEmbeddings, ValueError, OSError) as exc:
        print(f"중단: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
