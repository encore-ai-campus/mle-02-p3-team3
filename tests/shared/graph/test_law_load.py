import pytest

from shared.graph import law_load
from shared.graph.law import build_law


class _Result:
    def __init__(self, processed=None):
        self._processed = processed

    def consume(self):
        return None

    def single(self):
        return {"processed": self._processed}


class FakeDriver:
    """실행한 쿼리를 기록하고, MERGE 쿼리는 입력 건수(또는 지정한 건수)를 처리했다고 답한다."""

    def __init__(self, based_on_processed=None):
        self.queries: list[tuple[str, dict]] = []
        self._based_on = based_on_processed

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **params):
        self.queries.append((query, params))
        if "rows" in params:
            if "BASED_ON" in query and self._based_on is not None:
                return _Result(self._based_on)
            return _Result(len(params["rows"]))
        return _Result()


def test_load_law_counts_and_captions():
    arts, vers, based = build_law()
    d = FakeDriver()
    result = law_load.load_law(d, arts, vers, based)
    assert result == {
        "Article": 10, "ArticleVersion": 10, "HAS_VERSION": 10, "BASED_ON": 10, "BASED_ON_skipped": 0,
    }
    labels = {p["label"] for q, p in d.queries if "label" in p}
    assert labels == set(law_load.REL_LABEL_KO.values())
    assert any("CONTAINS" in q for q, _ in d.queries)


def test_missing_rules_are_reported_not_hidden():
    arts, vers, based = build_law()
    result = law_load.load_law(FakeDriver(based_on_processed=7), arts, vers, based)
    assert result["BASED_ON"] == 7 and result["BASED_ON_skipped"] == 3


def test_require_all_fails_when_rules_are_missing():
    arts, vers, based = build_law()
    with pytest.raises(RuntimeError, match="3건"):
        law_load.load_law(FakeDriver(based_on_processed=7), arts, vers, based, require_all=True)


def test_node_count_mismatch_fails():
    arts, vers, based = build_law()

    class Short(FakeDriver):
        def run(self, query, **params):
            if "rows" in params and "MERGE (a:Article" in query:
                self.queries.append((query, params))
                return _Result(len(params["rows"]) - 1)
            return super().run(query, **params)

    with pytest.raises(RuntimeError, match="Article"):
        law_load.load_law(Short(), arts, vers, based)


def test_rule_title_skips_rules_without_fields():
    assert "r.paragraph IS NOT NULL" in law_load._RULE_TITLE


def test_label_query_rejects_unknown_relationship():
    with pytest.raises(ValueError):
        law_load._label_query("BASED_ON]->() DETACH DELETE n //")


def test_law_keys_are_unique_and_follow_contract_shape():
    arts, vers, _ = build_law()
    assert len({a.work_id for a in arts}) == len(arts)
    assert all(v.version_id.startswith(v.work_id + "-") for v in vers)
