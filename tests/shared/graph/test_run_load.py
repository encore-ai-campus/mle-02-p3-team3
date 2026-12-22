from pathlib import Path

import pytest

from shared.graph import run_load


class FakeDriver:
    def __init__(self):
        self.closed = False
        self.verified = False

    def verify_connectivity(self):
        self.verified = True

    def close(self):
        self.closed = True


def _fail_factory(uri):
    raise AssertionError("드라이버를 만들면 안 됩니다")


def test_target_host_parses_scheme_and_port():
    assert run_load.target_host("neo4j+s://abc.databases.neo4j.io") == "abc.databases.neo4j.io"
    assert run_load.target_host("bolt://localhost:7687") == "localhost"
    with pytest.raises(run_load.UsageError):
        run_load.target_host("not-a-uri")


@pytest.mark.parametrize(
    ("uri", "confirm", "allow_remote"),
    [
        (None, "localhost", False),
        ("bolt://localhost:7687", None, False),
        ("bolt://localhost:7687", "other", False),
        ("neo4j+s://abc.databases.neo4j.io", "abc.databases.neo4j.io", False),
    ],
)
def test_write_target_check_refuses_unsafe_combinations(uri, confirm, allow_remote):
    with pytest.raises(run_load.UsageError):
        run_load.check_write_target(uri, confirm, allow_remote)


def test_write_target_check_accepts_confirmed_local_and_remote():
    assert run_load.check_write_target("bolt://localhost:7687", "localhost", False) == "localhost"
    assert (
        run_load.check_write_target("neo4j+s://abc.databases.neo4j.io", "abc.databases.neo4j.io", True)
        == "abc.databases.neo4j.io"
    )


@pytest.fixture
def stub_bundle(monkeypatch):
    monkeypatch.setattr(run_load, "build_bundle", lambda *args, **kwargs: "bundle")


def test_default_is_dry_run_without_driver_or_env(stub_bundle, monkeypatch, capsys):
    calls = []

    def fake_load(driver, bundle, *, dry_run, batch_size):
        calls.append((driver, dry_run))
        return type("R", (), {"planned_merges": {"Product": 1}, "audit_counts": {}})()

    monkeypatch.setattr(run_load, "load_bundle", fake_load)
    monkeypatch.delenv("NEO4J_URI", raising=False)

    assert run_load.main([], driver_factory=_fail_factory) == 0
    assert calls == [(None, True)]
    assert "드라이런" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [["--write"], ["--write", "--confirm-host", "wrong"]])
def test_write_without_matching_confirmation_stops_before_driver(stub_bundle, monkeypatch, argv, capsys):
    monkeypatch.setenv("NEO4J_URI", "bolt://localhost:7687")

    assert run_load.main(argv, driver_factory=_fail_factory) == 2
    assert "중단" in capsys.readouterr().err


def test_confirmed_local_write_loads_and_closes_driver(stub_bundle, monkeypatch, capsys):
    driver = FakeDriver()
    seen = []

    def fake_load(drv, bundle, *, dry_run, batch_size):
        seen.append((drv, dry_run))
        return type("R", (), {"planned_merges": {"Product": 1}, "committed_batches": 1})()

    monkeypatch.setattr(run_load, "load_bundle", fake_load)
    monkeypatch.setattr(run_load, "_count_graph", lambda drv: {"Product": 1})
    monkeypatch.setenv("NEO4J_URI", "bolt://localhost:7687")
    monkeypatch.setenv("NEO4J_PASSWORD", "never-printed")

    code = run_load.main(["--write", "--confirm-host", "localhost"], driver_factory=lambda uri: driver)

    assert code == 0
    assert seen == [(driver, False)]
    assert driver.verified and driver.closed
    captured = capsys.readouterr()
    assert "never-printed" not in captured.out + captured.err


def test_default_input_paths_are_inside_repo():
    assert all(path.is_relative_to(Path(run_load.ROOT)) for path in (run_load.PRODUCTS, run_load.ID_MAP))


@pytest.mark.skipif(
    not (run_load.PRODUCTS.exists() and run_load.INGREDIENTS.exists() and run_load.ID_MAP.exists()),
    reason="스냅샷 원본 파일이 없습니다",
)
def test_include_pending_loads_all_ingredients_but_default_stays_reviewed_scope():
    default = run_load.build_bundle(run_load.PRODUCTS, run_load.INGREDIENTS, run_load.ID_MAP)
    assert (len(default.ingredients), len(default.blocked_by), len(default.exclusions)) == (318, 318, 0)

    full = run_load.build_bundle(
        run_load.PRODUCTS, run_load.INGREDIENTS, run_load.ID_MAP, include_pending=True
    )
    assert len(full.products) == 5395
    assert len(full.ingredients) == 318
    assert len(full.blocked_by) == 318
    assert len(full.released_by) == 2
    assert len(full.rules) == 5
    assert full.contains == ()
    assert full.exclusions == ()
    assert full.manifest.snapshot_manifest_id == run_load.ALL_MANIFEST_ID
    # 승인된 성분은 두 범위에서 같은 값이어야 한다
    assert {i.canonical_id for i in default.ingredients} <= {i.canonical_id for i in full.ingredients}


def test_include_pending_flag_is_plumbed_to_dry_run(monkeypatch, capsys):
    seen = {}

    def fake_build(products, ingredients, ingredient_map, *, include_pending=False):
        seen["include_pending"] = include_pending
        raise run_load.UsageError("stop")

    monkeypatch.setattr(run_load, "build_bundle", fake_build)
    assert run_load.main(["--include-pending"], driver_factory=_fail_factory) == 2
    assert seen["include_pending"] is True
    assert run_load.main([], driver_factory=_fail_factory) == 2
    assert seen["include_pending"] is False


# --- --with-law ---------------------------------------------------------------


class _Bundle:
    rules = (type("R", (), {"rule_id": "44조의3①-1"})(),)


def test_with_law_is_off_by_default(stub_bundle, monkeypatch, capsys):
    monkeypatch.setattr(
        run_load, "load_bundle",
        lambda *a, **k: type("R", (), {"planned_merges": {}, "audit_counts": {}})(),
    )
    monkeypatch.setattr(run_load, "load_law", lambda *a, **k: pytest.fail("조문 적재가 실행됨"))
    assert run_load.main([], driver_factory=_fail_factory) == 0
    assert "조문 드라이런" not in capsys.readouterr().out


def test_with_law_dry_run_reports_skipped_rules_without_driver(monkeypatch, capsys, law_data):
    monkeypatch.setattr(run_load, "build_law", lambda **_: law_data)
    monkeypatch.setattr(run_load, "build_bundle", lambda *a, **k: _Bundle())
    monkeypatch.setattr(
        run_load, "load_bundle",
        lambda *a, **k: type("R", (), {"planned_merges": {}, "audit_counts": {}})(),
    )
    assert run_load.main(["--with-law"], driver_factory=_fail_factory) == 0
    out = capsys.readouterr().out
    assert "조문 드라이런" in out and "건너뛸" in out
    assert run_load.main(["--with-law", "--require-all-rules"], driver_factory=_fail_factory) == 2


def test_with_law_write_runs_law_after_bundle_and_counts(stub_bundle, monkeypatch, capsys, law_data):
    built = []
    monkeypatch.setattr(run_load, "build_law", lambda **kw: built.append(kw) or law_data)
    order = []
    driver = FakeDriver()
    monkeypatch.setattr(
        run_load, "load_bundle",
        lambda drv, b, *, dry_run, batch_size: order.append("bundle")
        or type("R", (), {"planned_merges": {}, "committed_batches": 1})(),
    )
    monkeypatch.setattr(
        run_load, "load_law",
        lambda drv, a, v, b, *, require_all: order.append(("law", require_all)) or {"BASED_ON": 7, "BASED_ON_skipped": 3},
    )
    monkeypatch.setattr(run_load, "_count_graph", lambda drv: {"Product": 1})
    monkeypatch.setattr(run_load, "_count_law", lambda drv: {"Article": 10})
    monkeypatch.setenv("NEO4J_URI", "bolt://localhost:7687")

    code = run_load.main(
        ["--write", "--confirm-host", "localhost", "--with-law", "--require-all-rules"],
        driver_factory=lambda uri: driver,
    )
    assert code == 0
    assert order == ["bundle", ("law", True)]
    assert built == [{"past_versions": run_load.PAST_VERSIONS}]  # 쓰기 경로도 manifest를 넘긴다
    out = capsys.readouterr().out
    assert "'Article': 10" in out and "BASED_ON_skipped" in out
    assert driver.closed


def test_with_law_failure_returns_nonzero_and_closes_driver(stub_bundle, monkeypatch, capsys, law_data):
    monkeypatch.setattr(run_load, "build_law", lambda **_: law_data)
    driver = FakeDriver()
    monkeypatch.setattr(
        run_load, "load_bundle",
        lambda *a, **k: type("R", (), {"planned_merges": {}, "committed_batches": 1})(),
    )

    def boom(*a, **k):
        raise RuntimeError("Rule이 없어 BASED_ON 3건")

    monkeypatch.setattr(run_load, "load_law", boom)
    monkeypatch.setattr(run_load, "_count_graph", lambda drv: {})
    monkeypatch.setattr(run_load, "_count_law", lambda drv: {})
    monkeypatch.setenv("NEO4J_URI", "bolt://localhost:7687")
    code = run_load.main(
        ["--write", "--confirm-host", "localhost", "--with-law"], driver_factory=lambda uri: driver
    )
    assert code == 1 and driver.closed
    assert "되돌리지 않았습니다" in capsys.readouterr().err


@pytest.mark.skipif(
    not (run_load.PRODUCTS.exists() and run_load.INGREDIENTS.exists() and run_load.ID_MAP.exists()),
    reason="스냅샷 원본 파일이 없습니다",
)
def test_corrected_english_name_is_loaded_instead_of_source_name():
    bundle = run_load.build_bundle(run_load.PRODUCTS, run_load.INGREDIENTS, run_load.ID_MAP)
    names = {i.canonical_id: i.name_en for i in bundle.ingredients}
    assert names["ING-000198"] == "Papaver somniferum L."
