"""임베딩 적재의 안전 확인을 가짜 드라이버로 시험합니다(Neo4j 접속·API 호출 없음)."""

import io
import json

import pytest
from neo4j.exceptions import ServiceUnavailable

from members.search.tools import load_embeddings
from members.search.tools.law_embeddings import build_cache
from shared.graph.law import CITES
from shared.llm import EMBEDDING_DIMENSIONS


class FakeDB:
    """청크 본문과 임베딩, 인덱스를 흉내 냅니다."""

    def __init__(self, texts):
        self.chunks = {doc_id: {"text": text, "embedding": None} for doc_id, text in texts.items()}
        self.indexes: list[dict] = []
        self.writes: list[str] = []
        self.state_after_wait = "ONLINE"
        self.wait_error: Exception | None = None

    def session(self, database):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass

    def execute_read(self, work, *args):
        return work(self, *args)

    execute_write = execute_read

    def run(self, query, **parameters):
        if "SHOW INDEXES" in query:
            return list(self.indexes)
        if "CREATE VECTOR INDEX" in query:
            self.writes.append("index")
            self.indexes.append(_index(state="POPULATING"))
            return self
        if "db.awaitIndex" in query:
            if self.wait_error:
                raise self.wait_error
            for index in self.indexes:
                index["state"] = self.state_after_wait
            return self
        found = [(row, self.chunks[row["doc_id"]]) for row in parameters["rows"] if row["doc_id"] in self.chunks]
        if "SET c.embedding" in query:
            targets = [(r, c) for r, c in found if c["embedding"] is None and c["text"] == r["text"]]
            for row, chunk in targets:
                chunk.update(embedding=row["vector"], model=parameters["model"], run=parameters["run_id"])
            self.writes.append("embedding")
            self.result = {"processed": len(targets)}
        else:
            embedded = [c for _, c in found if c["embedding"] is not None]
            self.result = {
                "found": len(found),
                "same_text": sum(c["text"] == r["text"] for r, c in found),
                "embedded": len(embedded),
                "other_model": sum(c.get("model") != parameters["model"] for c in embedded),
            }
        return self

    def single(self):
        return self.result

    def consume(self):
        pass


def _index(dimensions=EMBEDDING_DIMENSIONS, state="ONLINE"):
    return {
        "name": "chunk_embedding",
        "type": "VECTOR",
        "labelsOrTypes": ["Chunk"],
        "properties": ["embedding"],
        "options": {"indexConfig": {"vector.dimensions": dimensions, "vector.similarity_function": "COSINE"}},
        "state": state,
    }


@pytest.fixture
def files(tmp_path):
    cited = sorted({target for targets in CITES.values() for target in targets})
    rows = [
        {
            "law_key": key,
            "law": "시험법",
            "article": article,
            "effective_from": "20261008",
            "url": "https://example.test",
            "observed_at": "2026-12-13",
            "text": f"{article}(시험) ① 첫째\n② 둘째",
        }
        for key, article in cited
    ]
    articles = tmp_path / "articles.json"
    articles.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    cache = tmp_path / "cache.json"
    build_cache(articles, cache, lambda texts: [[0.5] * EMBEDDING_DIMENSIONS for _ in texts])
    return articles, cache


@pytest.fixture
def plan(files):
    return load_embeddings.build_embedding_plan(*files)


@pytest.fixture
def db(plan):
    return FakeDB({row["doc_id"]: row["text"] for row in plan.rows})


def _main(files, db, monkeypatch, *extra):
    monkeypatch.setenv("NEO4J_URI", "bolt://localhost:7687")
    out = io.StringIO()
    code = load_embeddings.main(
        ["--articles", str(files[0]), "--cache", str(files[1]), *extra],
        driver_factory=lambda uri: db,
        out=out,
    )
    return code, out.getvalue()


def _approved(plan, **change):
    values = {"hash": plan.input_hash, "embeddings": len(plan.rows), "index": 1} | change
    return ["--write", "--confirm-host", "localhost", "--run-id", "run-1", "--expect-database", "neo4j",
            "--expect-hash", values["hash"], "--expect-embeddings", str(values["embeddings"]),
            "--expect-index", str(values["index"])]  # fmt: skip


def test_dry_run_never_connects_and_check_never_writes(files, db, monkeypatch):
    def no_driver(uri):
        raise AssertionError("드라이런은 연결하지 않습니다")

    args = ["--articles", str(files[0]), "--cache", str(files[1])]
    assert load_embeddings.main(args, driver_factory=no_driver, out=io.StringIO()) == 0

    code, output = _main(files, db, monkeypatch, "--check")

    assert code == 0 and "만들 인덱스 1개" in output
    assert db.writes == []


def test_write_fills_embeddings_then_creates_the_index_and_rerun_adds_nothing(files, plan, db, monkeypatch):
    assert _main(files, db, monkeypatch, *_approved(plan))[0] == 0
    assert db.writes == ["embedding", "index"]
    assert {c["run"] for c in db.chunks.values()} == {"run-1"}

    assert _main(files, db, monkeypatch, *_approved(plan, embeddings=0, index=0))[0] == 0
    assert db.writes == ["embedding", "index"]


@pytest.mark.parametrize("change", [{"hash": "other"}, {"embeddings": 1}, {"index": 0}])
def test_write_stops_when_it_differs_from_what_was_approved(files, plan, db, monkeypatch, change):
    assert _main(files, db, monkeypatch, *_approved(plan, **change))[0] == 2
    assert db.writes == []


def _missing_chunk(db):
    db.chunks.popitem()


def _changed_text(db):
    next(iter(db.chunks.values()))["text"] = "다른 본문"


def _other_model(db):
    next(iter(db.chunks.values())).update(embedding=[0.1], model="other")


def _other_index(db):
    db.indexes.append(_index(dimensions=768))


def _failed_index(db):
    db.indexes.append(_index(state="FAILED"))


@pytest.mark.parametrize("damage", [_missing_chunk, _changed_text, _other_model, _other_index, _failed_index])
def test_write_stops_when_the_target_is_not_ready(files, plan, db, monkeypatch, damage):
    damage(db)

    code, output = _main(files, db, monkeypatch, "--check")
    assert code == 0 and "주의:" in output

    assert _main(files, db, monkeypatch, *_approved(plan))[0] == 2
    assert db.writes == []


@pytest.mark.parametrize("state", ["POPULATING", "FAILED"])
def test_write_is_not_done_until_the_index_is_online(files, plan, db, monkeypatch, capsys, state):
    db.state_after_wait = state

    code, output = _main(files, db, monkeypatch, *_approved(plan))

    assert code == 3 and "완료" not in output
    assert state in capsys.readouterr().err


def test_failure_while_waiting_after_commit_is_not_reported_as_a_plain_stop(files, plan, db, monkeypatch, capsys):
    db.wait_error = ServiceUnavailable("neo4j+s://host-name.example 연결 불가")

    assert _main(files, db, monkeypatch, *_approved(plan))[0] == 3
    message = capsys.readouterr().err
    assert "쓰기 후 확인 실패" in message and "ServiceUnavailable" in message
    assert "host-name.example" not in message


def test_missing_cache_stops_before_connecting(files, tmp_path, capsys):
    args = ["--articles", str(files[0]), "--cache", str(tmp_path / "none.json"), "--check"]

    assert load_embeddings.main(args, driver_factory=None, out=io.StringIO()) == 2
    assert "law_embeddings --write" in capsys.readouterr().err


def test_query_never_overwrites_or_deletes():
    assert "DELETE" not in load_embeddings._SET
    assert "c.embedding IS NULL" in load_embeddings._SET
