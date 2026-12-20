"""청크 적재의 안전 확인을 가짜 드라이버로 시험합니다(Neo4j 접속 없음)."""

import io
import json

import pytest

from members.search.tools import load_chunks
from shared.graph.law import CITES


class FakeDB:
    """청크·관계가 MERGE처럼 한 번만 생기는 가짜 DB입니다."""

    def __init__(self, constraint=1, versions=None, stale=0):
        self.constraint, self.versions, self.stale = constraint, versions, stale
        self.chunks: dict[str, str] = {}
        self.writes: list[int] = []
        self.databases: list[str] = []

    def session(self, database):
        self.databases.append(database)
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
        if "SHOW CONSTRAINTS" in query:
            value = self.constraint
        elif "count(v)" in query:
            value = len(parameters["ids"]) if self.versions is None else self.versions
        elif "c.text <>" in query:
            value = self.stale
        elif "count(c)" in query:
            value = len(self.chunks.keys() & set(parameters["ids"]))
        elif "count(e)" in query:
            value = sum(row["doc_id"] in self.chunks for row in parameters["rows"])
        else:
            for row in parameters["rows"]:
                self.chunks.setdefault(row["doc_id"], parameters["run_id"])
            self.writes.append(len(parameters["rows"]))
            value = len(parameters["rows"])
        self.value = value
        return self

    def single(self):
        return {"n": self.value, "processed": self.value}


@pytest.fixture
def articles(tmp_path):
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
    path = tmp_path / "articles.json"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return path


def _main(articles, db, monkeypatch, *extra):
    monkeypatch.setenv("NEO4J_URI", "bolt://localhost:7687")
    out = io.StringIO()
    code = load_chunks.main(
        ["--articles", str(articles), *extra], driver_factory=lambda uri: db, out=out
    )
    return code, out.getvalue()


def _approved(articles, **change):
    plan = load_chunks.build_plan(articles)
    values = {
        "hash": plan.input_hash,
        "chunks": len(plan.rows),
        "links": len(plan.rows),
    } | change
    return ["--write", "--confirm-host", "localhost", "--run-id", "run-1", "--expect-database", "neo4j", "--expect-hash", values["hash"],
            "--expect-chunks", str(values["chunks"]), "--expect-links", str(values["links"])]  # fmt: skip


def test_dry_run_and_check_never_write(articles, monkeypatch):
    def no_driver(uri):
        raise AssertionError("드라이런은 연결하지 않습니다")

    assert (
        load_chunks.main(
            ["--articles", str(articles)], driver_factory=no_driver, out=io.StringIO()
        )
        == 0
    )
    db = FakeDB()

    code, output = _main(articles, db, monkeypatch, "--check")

    assert code == 0 and "새 청크" in output
    assert db.writes == []


@pytest.mark.parametrize("change", [{"hash": "other"}, {"chunks": 1}, {"links": 1}])
def test_write_stops_when_it_differs_from_what_was_approved(
    articles, monkeypatch, change
):
    db = FakeDB()

    assert _main(articles, db, monkeypatch, *_approved(articles, **change))[0] == 2
    assert db.writes == []


@pytest.mark.parametrize(
    "db",
    [FakeDB(constraint=0), FakeDB(versions=1)],
    ids=["no-constraint", "no-version"],
)
def test_write_stops_when_the_target_is_not_ready(articles, monkeypatch, db):
    assert _main(articles, db, monkeypatch, *_approved(articles))[0] == 2
    assert db.writes == []


def test_write_batches_once_and_rerun_adds_nothing(articles, monkeypatch):
    db = FakeDB()
    total = len(load_chunks.build_plan(articles).rows)

    assert (
        _main(articles, db, monkeypatch, *_approved(articles), "--batch-size", "7")[0]
        == 0
    )
    assert sum(db.writes) == total and max(db.writes) == 7
    assert set(db.chunks.values()) == {"run-1"}
    assert db.databases[-1] == "neo4j"

    assert (
        _main(
            articles,
            db,
            monkeypatch,
            *_approved(
                articles
            ),  # 같은 회차 재실행은 이미 커밋한 건수까지 승인 건수에 포함한다
            "--batch-size",
            "7",
        )[0]
        == 0
    )
    assert len(db.chunks) == total
    assert sum(db.writes) == total  # 두 번째 실행은 새로 쓰지 않는다


def test_query_never_overwrites_or_deletes():
    assert "DELETE" not in load_chunks._MERGE and "ON MATCH" not in load_chunks._MERGE
    assert load_chunks._MERGE.count("SET") == load_chunks._MERGE.count("ON CREATE SET")


def test_rows_carry_paragraph_and_item_and_the_query_stores_them_once(articles):
    rows = load_chunks.build_plan(articles).rows

    assert {(row["paragraph"], row["item"]) for row in rows} == {(1, None), (2, None)}
    assert (
        "c.paragraph = row.paragraph, c.item = row.item"
        in load_chunks._MERGE.split("ON CREATE SET", 1)[1]
    )


@pytest.mark.parametrize(
    "database", [["--database", "other"], ["--expect-database", "other"]]
)
def test_write_stops_when_the_database_differs_from_the_approved_one(
    articles, monkeypatch, database
):
    db = FakeDB()

    code, _ = _main(articles, db, monkeypatch, *_approved(articles), *database)

    assert code == 2
    assert db.writes == []


def test_write_requires_the_approved_database(articles, monkeypatch):
    db = FakeDB()
    args = _approved(articles)
    args.remove("--expect-database")
    args.remove("neo4j")

    assert _main(articles, db, monkeypatch, *args)[0] == 2
    assert db.writes == []


def test_check_reports_counts_and_problems_even_when_the_target_is_not_ready(
    articles, monkeypatch
):
    db = FakeDB(constraint=0, versions=1)

    code, output = _main(articles, db, monkeypatch, "--check")

    assert code == 0
    assert "새 청크" in output and "Chunk.doc_id 유일 제약이 없습니다" in output
    assert db.writes == []


def test_existing_chunk_with_a_different_text_stops_the_write_and_is_reported_by_check(
    articles, monkeypatch
):
    db = FakeDB(stale=2)

    code, output = _main(articles, db, monkeypatch, "--check")
    assert code == 0 and "본문·URL·항·호가 다른 청크 2개" in output

    assert _main(articles, db, monkeypatch, *_approved(articles))[0] == 2
    assert db.writes == []


class _GoesStaleAfterWrite(FakeDB):
    """쓴 직후 사후 확인에서 문제가 보이는 가짜 DB입니다."""

    def run(self, query, **parameters):
        result = super().run(query, **parameters)
        if "MERGE" in query:
            self.stale = 1
        return result


def test_failed_check_after_the_write_is_reported_as_such_with_its_own_exit_code(
    articles, monkeypatch, capsys
):
    db = _GoesStaleAfterWrite()

    code, _ = _main(articles, db, monkeypatch, *_approved(articles))

    assert code == 3
    message = capsys.readouterr().err
    assert "쓰기 후 확인 실패" in message and "run-1" in message
    assert "중단:" not in message
    assert db.chunks  # 이미 커밋된 배치가 있다


class _Refusing(FakeDB):
    """읽기 때 지정한 예외를 내는 가짜 DB입니다."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def execute_read(self, work, *args):
        raise self.error


def test_neo4j_refusal_is_reported_by_its_code_without_the_message(
    articles, monkeypatch, capsys
):
    from neo4j.exceptions import Neo4jError

    error = Neo4jError._hydrate_neo4j(
        code="Neo.ClientError.Security.Forbidden", message="host-name.example 접근 거부"
    )

    code, _ = _main(articles, _Refusing(error), monkeypatch, "--check")

    assert code == 2
    message = capsys.readouterr().err
    assert "Neo.ClientError.Security.Forbidden" in message
    assert "host-name.example" not in message


def test_connection_failure_is_reported_by_its_class_without_the_message(
    articles, monkeypatch, capsys
):
    from neo4j.exceptions import ServiceUnavailable

    code, _ = _main(
        articles,
        _Refusing(ServiceUnavailable("neo4j+s://host-name.example 연결 불가")),
        monkeypatch,
        "--check",
    )

    assert code == 2
    message = capsys.readouterr().err
    assert "ServiceUnavailable" in message
    assert "host-name.example" not in message


@pytest.fixture(autouse=True)
def ledger(tmp_path, monkeypatch):
    """시험이 저장소 안에 기록 파일을 만들지 않도록 임시 경로를 씁니다."""
    path = tmp_path / "ledger.jsonl"
    monkeypatch.setenv("CHUNK_LOAD_LEDGER", str(path))
    return path


def _entries(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_each_committed_batch_is_recorded_with_run_id_and_input_hash(
    articles, monkeypatch, ledger
):
    db = FakeDB()
    plan = load_chunks.build_plan(articles)

    code, _ = _main(
        articles, db, monkeypatch, *_approved(articles), "--batch-size", "5"
    )

    assert code == 0
    entries = _entries(ledger)
    assert [e["batch"] for e in entries] == list(range((len(plan.rows) + 4) // 5))
    assert {e["run_id"] for e in entries} == {"run-1"}
    assert {e["input_hash"] for e in entries} == {plan.input_hash}
    assert sum(e["rows"] for e in entries) == len(plan.rows)


class _FailsOnSecondWrite(FakeDB):
    """두 번째 배치를 쓰다 실패하는 가짜 DB입니다."""

    def execute_write(self, work, *args):
        if len(self.writes) >= 1:
            raise RuntimeError("두 번째 배치 실패")
        return work(self, *args)


def test_a_batch_is_recorded_only_after_it_commits(articles, monkeypatch, ledger):
    db = _FailsOnSecondWrite()

    with pytest.raises(RuntimeError):
        _main(articles, db, monkeypatch, *_approved(articles), "--batch-size", "5")

    assert [e["batch"] for e in _entries(ledger)] == [0]


def test_resume_skips_recorded_batches_and_accepts_the_remaining_counts(
    articles, monkeypatch, ledger
):
    plan = load_chunks.build_plan(articles)
    first = plan.rows[:5]
    ledger.write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "input_hash": plan.input_hash,
                "batch_size": 5,
                "batch": 0,
                "rows": 5,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    db = FakeDB()
    db.chunks = {row["doc_id"]: "run-1" for row in first}  # 첫 배치는 이미 DB에 있다

    code, _ = _main(
        articles, db, monkeypatch, *_approved(articles), "--batch-size", "5"
    )

    assert code == 0
    assert sum(db.writes) == len(plan.rows) - 5  # 완료된 배치는 다시 쓰지 않는다
    assert [e["batch"] for e in _entries(ledger)] == [0, 1, 2, 3]


@pytest.mark.parametrize(
    "stale",
    [{"input_hash": "0" * 16}, {"batch_size": 7}],
    ids=["other-input", "other-batch-size"],
)
def test_resume_stops_when_the_record_belongs_to_a_different_input_or_batch_size(
    articles, monkeypatch, ledger, stale
):
    plan = load_chunks.build_plan(articles)
    record = {
        "run_id": "run-1",
        "input_hash": plan.input_hash,
        "batch_size": 5,
        "batch": 0,
        "rows": 5,
    } | stale
    ledger.write_text(json.dumps(record) + "\n", encoding="utf-8")
    db = FakeDB()

    code, _ = _main(
        articles, db, monkeypatch, *_approved(articles), "--batch-size", "5"
    )

    assert code == 2
    assert db.writes == []


def test_check_and_dry_run_never_touch_the_ledger(articles, monkeypatch, ledger):
    _main(articles, FakeDB(), monkeypatch, "--check")
    _main(articles, FakeDB(), monkeypatch)

    assert not ledger.exists()
