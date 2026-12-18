from members.search.agent import _with_law_basis


def _row(ingredient_id, *node_ids):
    return {"ingredient_id": ingredient_id, "paths": [{"node_ids": list(node_ids)}], "nodes": [], "chunks": []}


def test_designation_without_law_version_drops_every_path_of_that_ingredient():
    supported = _row("ING-000001", "ING-000001", "44조의3①-2", "LAW-A-1")
    rows = [supported, _row("ING-000200", "ING-000200", "44조의3①-2", "LAW-A-1"),
            _row("ING-000200", "ING-000200", "44조의3①-4")]

    assert _with_law_basis(rows) == [supported]
