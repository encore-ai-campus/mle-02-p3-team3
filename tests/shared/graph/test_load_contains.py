import csv
import io
import shutil
from types import SimpleNamespace

import pytest

from shared.graph import load_contains as lc

pytestmark = pytest.mark.skipif(
    not lc.PRODUCTS.exists(), reason="원천 데이터가 없습니다"
)

EXPECTED = lc.build_plan() if lc.PRODUCTS.exists() else None


class _Result:
    def __init__(self, row, created=0):
        self.row = row
        self.created = created

    def single(self):
        return self.row

    def consume(self):
        return SimpleNamespace(
            counters=SimpleNamespace(relationships_created=self.created)
        )


class _Graph:
    """세션·트랜잭션·드라이버 역할을 함께 하는 가짜 그래프."""

    def __init__(self, missing_products=0):
        self.edges = {}
        self.missing_products = missing_products
        self.writes = 0

    def run(self, query, **p):
        if query == lc._PRODUCTS:
            return _Result({"n": len(p["ids"]) - self.missing_products})
        if query == lc._INGREDIENTS:
            return _Result({"n": len(p["ids"])})
        if query == lc._STALE:
            return _Result({"n": 0})
        keys = [(r["product_id"], r["canonical_id"]) for r in p["rows"]]
        if query == lc._EXISTING:
            return _Result({"n": sum(k in self.edges for k in keys)})
        assert query == lc._MERGE
        self.writes += 1
        created = [k for k in keys if k not in self.edges]
        for key in created:
            self.edges[key] = p["run_id"]
        return _Result({"processed": len(keys)}, len(created))

    def session(self, **_):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute_read(self, fn, *args):
        return fn(self, *args)

    execute_write = execute_read

    def close(self):
        pass


def _write_args(plan, links):
    return [
        "--write",
        "--confirm-host",
        "localhost",
        "--run-id",
        "t1",
        "--database",
        "neo4j",
        "--expect-database",
        "neo4j",
        "--expect-hash",
        plan.input_hash,
        "--expect-links",
        str(links),
    ]


def test_plan_takes_only_approved_matches_from_both_review_files():
    rows = lc.build_plan().rows
    assert len(rows) == len(EXPECTED.rows) > 72
    assert "ING-000163" not in {r["canonical_id"] for r in rows}
    assert all(r["product_id"] == f"MFDS-PRD-{r['source_record_id']}" for r in rows)


def test_plan_rejects_approval_whose_source_text_changed(tmp_path):
    path = tmp_path / "links.csv"
    shutil.copy(lc.LINKS[0], path)
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    rows[0]["product_source_ingredients"] = "changed"
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="검수 당시"):
        lc.build_plan((path,))


def test_write_is_idempotent(monkeypatch):
    monkeypatch.setenv("NEO4J_URI", "neo4j://localhost")
    graph, plan = _Graph(), lc.build_plan()
    assert (
        lc.main(
            _write_args(plan, len(plan.rows)),
            driver_factory=lambda _: graph,
            out=io.StringIO(),
        )
        == 0
    )
    assert (
        lc.main(_write_args(plan, 0), driver_factory=lambda _: graph, out=io.StringIO())
        == 0
    )
    assert len(graph.edges) == len(plan.rows)


@pytest.mark.parametrize("missing, expected_links", [(1, 0), (0, 1)])
def test_no_write_when_node_missing_or_count_differs(
    monkeypatch, missing, expected_links
):
    monkeypatch.setenv("NEO4J_URI", "neo4j://localhost")
    graph = _Graph(missing_products=missing)
    args = _write_args(EXPECTED, len(EXPECTED.rows) - expected_links)
    assert lc.main(args, driver_factory=lambda _: graph, out=io.StringIO()) == 2
    assert graph.writes == 0


def test_write_fails_when_created_count_differs_from_approval():
    class Raced(_Graph):
        def run(self, query, **p):
            result = super().run(query, **p)
            if query == lc._MERGE:
                result.created -= 1
            return result

    with pytest.raises(lc.UsageError, match="롤백"):
        lc._write(Raced(), EXPECTED, "t1", len(EXPECTED.rows))


def test_dry_run_does_not_open_driver():
    def forbidden(_):
        raise AssertionError("no connection in dry run")

    assert lc.main([], driver_factory=forbidden, out=io.StringIO()) == 0
