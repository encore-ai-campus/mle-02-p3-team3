from datetime import date

import pytest
from neo4j import READ_ACCESS
from neo4j.time import Date

from members.search.tools.hybrid_search import vector_graph_search
from shared.llm import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL

VECTOR = [0.1] * EMBEDDING_DIMENSIONS


def _record(doc_id, score, version_id="LAW-X-제1조-ALL-20260101", effective_to=None):
    return {
        "doc_id": doc_id,
        "text": f"본문 {doc_id}",
        "url": "https://example.test/law",
        "version_id": version_id,
        "effective_from": Date(2026, 1, 1),
        "effective_to": effective_to,
        "score": score,
    }


class FakeDriver:
    """세션 설정과 쿼리 파라미터를 남기고 정해 둔 행을 돌려줍니다."""

    def __init__(self, records=(), error=None):
        self.records, self.error = list(records), error
        self.sessions, self.calls = [], []

    def session(self, **kwargs):
        self.sessions.append(kwargs)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_read(self, work, *args):
        return work(self, *args)

    def run(self, query, **parameters):
        self.calls.append((query, parameters))
        if self.error:
            raise self.error
        return self.records


def test_returns_evidence_in_score_order_with_version_dates():
    driver = FakeDriver([_record("DOC-b", 0.9, effective_to=Date(2027, 1, 1)), _record("DOC-a", 0.5)])

    first, second = vector_graph_search(driver, VECTOR, database="neo4j")

    assert (first.evidence_id, second.evidence_id) == ("DOC-b", "DOC-a")
    assert first.source == "law_article"
    assert first.node_id == "LAW-X-제1조-ALL-20260101"
    assert (first.effective_date, first.effective_to) == (date(2026, 1, 1), date(2027, 1, 1))
    assert second.effective_to is None


def test_reads_only_and_passes_values_as_parameters():
    driver = FakeDriver()

    assert vector_graph_search(driver, VECTOR, database="graph", k=3) == []

    assert driver.sessions == [{"database": "graph", "default_access_mode": READ_ACCESS}]
    [(query, parameters)] = driver.calls
    assert parameters == {"index": "chunk_embedding", "k": 3, "vector": VECTOR, "model": EMBEDDING_MODEL}
    assert not any(word in query for word in ("MERGE", "CREATE", "SET ", "DELETE"))


def test_a_chunk_linked_to_two_versions_is_reported_as_a_data_error():
    driver = FakeDriver([_record("DOC-a", 0.9, "V-1"), _record("DOC-a", 0.9, "V-2")])

    with pytest.raises(ValueError, match="DOC-a.*V-1, V-2"):
        vector_graph_search(driver, VECTOR, database="neo4j")


@pytest.mark.parametrize(("vector", "k"), [([0.1, 0.2], 5), (VECTOR, 0)])
def test_rejects_bad_arguments_without_touching_the_database(vector, k):
    driver = FakeDriver()

    with pytest.raises(ValueError):
        vector_graph_search(driver, vector, database="neo4j", k=k)

    assert driver.sessions == []


def test_query_failure_is_not_turned_into_an_empty_result():
    with pytest.raises(RuntimeError, match="no such index"):
        vector_graph_search(FakeDriver(error=RuntimeError("no such index")), VECTOR, database="neo4j")
