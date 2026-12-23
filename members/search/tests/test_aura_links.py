"""Aura의 CONTAINS를 CSV 승인 연결과 대조하는 경로 시험. 가짜 드라이버만 쓰고 실제 Aura는 부르지 않습니다."""

import logging
from types import SimpleNamespace

import pytest
from neo4j import READ_ACCESS
from neo4j.exceptions import ServiceUnavailable

from members.search import agent
from members.search.tools import aura_links
from members.search.tools.resolve_entity import EntityResolver

RAW = "Pomegranate bark"
CSV = {"MFDS-PRD-1": [("ING-000005", RAW)], "MFDS-PRD-2": [("ING-000005", "x")]}
SAME = [
    {"product_id": "MFDS-PRD-1", "canonical_id": "ING-000005", "source_record_id": "1"},
    {"product_id": "MFDS-PRD-2", "canonical_id": "ING-000005", "source_record_id": "2"},
]


class FakeDriver:
    def __init__(self, rows=None, error=None):
        self.rows, self.error, self.queries, self.modes, self.databases = (
            rows or [],
            error,
            [],
            [],
            [],
        )

    def session(self, database=None, default_access_mode=None):
        self.databases.append(database)
        self.modes.append(default_access_mode)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_read(self, work):
        if self.error:
            raise self.error
        return work(self)

    def run(self, query, **parameters):
        self.queries.append(query)
        return [SimpleNamespace(data=lambda row=row: row) for row in self.rows]


def test_identical_pairs_are_the_same():
    assert aura_links.compare_links(SAME, CSV).same


def test_pairs_only_in_aura_or_only_in_the_csv_are_counted_not_ignored():
    diff = aura_links.compare_links(
        SAME[:1]
        + [
            {
                "product_id": "MFDS-PRD-3",
                "canonical_id": "ING-000005",
                "source_record_id": "3",
            }
        ],
        CSV,
    )

    assert (diff.aura_only, diff.csv_only, diff.unmatched_rows) == (1, 1, 0)
    assert not diff.same


def test_a_row_whose_source_record_does_not_match_its_product_is_counted():
    diff = aura_links.compare_links(
        [{**SAME[0], "source_record_id": "9"}, SAME[1]], CSV
    )

    assert (diff.unmatched_rows, diff.csv_only) == (1, 1)


def test_an_empty_aura_is_not_the_same():
    assert not aura_links.compare_links([], CSV).same


def test_the_read_is_read_only_in_an_explicit_database():
    driver = FakeDriver(SAME)

    aura_links.fetch_link_rows(driver, "neo4j")

    assert (driver.modes, driver.databases) == ([READ_ACCESS], ["neo4j"])
    assert not {"CREATE", "MERGE", "SET", "DELETE", "REMOVE"} & set(
        driver.queries[0].upper().split()
    )
    assert "reviewed = true" in driver.queries[0]


def test_a_failed_read_returns_none_and_says_so(caplog):
    with caplog.at_level(logging.WARNING):
        assert (
            aura_links.check_links(FakeDriver(error=ServiceUnavailable("x")), CSV)
            is None
        )
    assert "읽지 못" in caplog.text


def test_a_match_is_logged_as_confirmed_and_a_difference_as_a_warning(caplog):
    with caplog.at_level(logging.INFO):
        aura_links.check_links(FakeDriver(SAME), CSV)
        aura_links.check_links(FakeDriver(SAME[:1]), CSV)
    assert "출처 확인" in caplog.text
    assert "CSV에만 1" in caplog.text


def _resolver():
    ingredients = [{"RAW_IRDNT_NM": "석류피", "RAW_IRDNT_ENG_NM": RAW}]
    id_map = {"석류피": {"canonical_id": "ING-000005", "review_status": "APPROVED"}}
    products = [
        {"SELF_IMPORT_SEQ": "1", "PRDT_NM": "Single Extract", "INGR_NM_LST": RAW}
    ]
    return EntityResolver(
        ingredients,
        products,
        id_map,
        approved_links={"MFDS-PRD-1": [("ING-000005", RAW)]},
    )


@pytest.fixture
def wired(monkeypatch):
    monkeypatch.setattr(agent, "_RESOLVER", None)
    monkeypatch.setattr(
        EntityResolver, "from_files", classmethod(lambda cls, *a, **k: _resolver())
    )
    monkeypatch.delenv(aura_links.CHECK_ENV, raising=False)
    monkeypatch.delenv(aura_links.USE_ENV, raising=False)


def test_by_default_aura_is_not_touched(wired, monkeypatch):
    monkeypatch.setattr(
        agent,
        "_graph_driver",
        lambda: pytest.fail("기본값에서 Aura에 접속하면 안 됩니다"),
    )

    agent._resolver()


def test_with_the_switch_the_resolver_is_checked_but_its_links_never_change(
    wired, monkeypatch
):
    monkeypatch.setenv(aura_links.CHECK_ENV, "1")
    monkeypatch.setattr(EntityResolver, "from_files", classmethod(lambda cls, *a, **k: _resolver_with_two_links()))
    monkeypatch.setattr(agent, "_graph_driver", lambda: FakeDriver(SAME[:1]))  # Aura에 한쪽만 있어도

    assert agent._resolver().approved_links == CSV


def test_with_the_switch_but_no_driver_it_warns_and_goes_on(wired, monkeypatch, caplog):
    monkeypatch.setenv(aura_links.CHECK_ENV, "1")
    monkeypatch.setattr(agent, "_graph_driver", lambda: None)

    with caplog.at_level(logging.WARNING):
        agent._resolver()
    assert "NEO4J_URI" in caplog.text


def test_the_check_runs_once_because_the_resolver_is_cached(wired, monkeypatch):
    calls = []
    monkeypatch.setenv(aura_links.CHECK_ENV, "1")
    monkeypatch.setattr(
        agent, "_graph_driver", lambda: calls.append(1) or FakeDriver(SAME)
    )

    agent._resolver()
    agent._resolver()

    assert calls == [1]


def test_only_csv_links_that_aura_also_has_are_kept_with_the_reviewed_text(caplog):
    extra = {"product_id": "MFDS-PRD-9", "canonical_id": "ING-000005", "source_record_id": "9"}

    with caplog.at_level(logging.WARNING):
        kept = aura_links.links_in_aura(FakeDriver([SAME[0], extra]), CSV)

    assert kept == {"MFDS-PRD-1": [("ING-000005", RAW)]}
    assert "Aura에 없는 1건" in caplog.text


@pytest.mark.parametrize("driver", [FakeDriver([]), FakeDriver(error=ServiceUnavailable("x"))])
def test_an_unreadable_or_unrelated_aura_leaves_the_csv_links(driver, caplog):
    with caplog.at_level(logging.WARNING):
        assert aura_links.links_in_aura(driver, CSV) == CSV
    assert "CSV 연결" in caplog.text


@pytest.mark.parametrize(
    ("rows", "expected"),
    [(SAME[:1], ["ING-000005"]), ([{**SAME[1]}], [])],
)
def test_with_the_use_switch_product_approval_follows_aura(wired, monkeypatch, rows, expected):
    monkeypatch.setenv(aura_links.USE_ENV, "1")
    monkeypatch.setattr(
        EntityResolver,
        "from_files",
        classmethod(lambda cls, *a, **k: _resolver_with_two_links()),
    )
    monkeypatch.setattr(agent, "_graph_driver", lambda: FakeDriver(rows))

    assert agent._resolver().approved("MFDS-PRD-1")[0] == expected


def _resolver_with_two_links():
    resolver = _resolver()
    resolver.approved_links = dict(CSV)
    return resolver


TWO = {"MFDS-PRD-1": [("ING-000005", RAW), ("ING-000006", "y")]}


@pytest.mark.parametrize(
    "rows",
    [SAME[:1], SAME[:1] + [{**SAME[0], "canonical_id": "ING-000006", "source_record_id": "9"}]],
)
def test_a_product_keeps_only_the_ingredients_aura_has_under_the_same_source_record(rows):
    assert aura_links.links_in_aura(FakeDriver(rows), TWO) == {"MFDS-PRD-1": [("ING-000005", RAW)]}


def test_the_switched_read_uses_the_configured_database(wired, monkeypatch):
    driver = FakeDriver(SAME)
    monkeypatch.setenv(aura_links.USE_ENV, "1")
    monkeypatch.setenv("NEO4J_DATABASE", "team")
    monkeypatch.setattr(agent, "_graph_driver", lambda: driver)

    agent._resolver()

    assert driver.databases == ["team"]


def test_the_use_switch_without_a_driver_keeps_the_csv_links(wired, monkeypatch):
    monkeypatch.setenv(aura_links.USE_ENV, "1")
    monkeypatch.setattr(agent, "_graph_driver", lambda: None)

    assert agent._resolver().approved_links == {"MFDS-PRD-1": [("ING-000005", RAW)]}


def test_the_resolver_is_not_published_before_its_links_are_narrowed(wired, monkeypatch):
    seen = []
    monkeypatch.setenv(aura_links.USE_ENV, "1")
    monkeypatch.setattr(agent, "_graph_driver", lambda: seen.append(agent._RESOLVER) or FakeDriver(SAME))

    agent._resolver()

    assert seen == [None]


def test_both_switches_log_the_comparison_and_narrow_the_links(wired, monkeypatch, caplog):
    monkeypatch.setenv(aura_links.CHECK_ENV, "1")
    monkeypatch.setenv(aura_links.USE_ENV, "1")
    monkeypatch.setattr(agent, "_graph_driver", lambda: FakeDriver(SAME))

    with caplog.at_level(logging.INFO):
        agent._resolver()
    assert "CSV 연결과 다릅니다" in caplog.text
    assert "확인한 연결 1건" in caplog.text
