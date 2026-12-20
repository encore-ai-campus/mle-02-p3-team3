"""Search Hit@k metric.

The registered metric provisionally treats each expected_path entry as a
relevant identifier and a retrieved path's node_ids as one ranked result.
The team has not fixed expected_path semantics; callers can supply different
selectors to make_hit_at_k_metric without changing the scoring function.
"""

from collections.abc import Callable, Iterable, Sequence

from eval.golden import GoldenItem
from shared.contracts.state import GraphState

ExpectedValues = Callable[[GoldenItem], Iterable[str] | None]
RankedValues = Callable[[GraphState], Sequence[Iterable[str]] | None]


def hit_at_k(
    expected_values: Iterable[str],
    ranked_values: Sequence[Iterable[str]],
    *,
    k: int,
) -> float | None:
    """Return binary Hit@k for caller-selected expected and ranked identifier fields.

    The calculation assumes an item is a hit when any expected identifier
    occurs in any of the first k ranked results. Empty expected values are
    not applicable and return None.
    """
    if k < 1:
        raise ValueError("k must be positive")
    expected = set(expected_values)
    if not expected:
        return None
    return float(any(expected.intersection(result) for result in ranked_values[:k]))


def make_hit_at_k_metric(
    *,
    expected_values: ExpectedValues,
    ranked_values: RankedValues,
    k: int,
) -> Callable[[GoldenItem, GraphState], float | None]:
    """Build a metric by selecting expected and ranked fields explicitly.

    Selectors define the field interpretation; this factory assumes only that
    each selected ranked result is a collection of comparable string IDs.
    """
    if k < 1:
        raise ValueError("k must be positive")

    def metric(item: GoldenItem, state: GraphState) -> float | None:
        expected = expected_values(item)
        ranked = ranked_values(state)
        if expected is None or ranked is None:
            return None
        return hit_at_k(expected, ranked, k=k)

    return metric


def _expected_path_ids(item: GoldenItem) -> Iterable[str]:
    """Use expected_path as IDs provisionally; the team may replace this selector."""
    return item.expected_path


def _retrieved_path_node_ids(state: GraphState) -> Sequence[Iterable[str]] | None:
    """Rank retrieved graph paths by their existing order and expose their node IDs."""
    retrieval = state.get("retrieval")
    if retrieval is None:
        return None
    return [path.node_ids for path in retrieval.paths]


METRICS = {
    "hit_at_5_path_ids": make_hit_at_k_metric(
        expected_values=_expected_path_ids,
        ranked_values=_retrieved_path_node_ids,
        k=5,
    )
}
