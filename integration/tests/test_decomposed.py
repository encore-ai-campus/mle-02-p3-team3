from integration import decomposed
from integration.decomposed import run_decomposed


def test_each_part_is_run_through_the_graph_once():
    ran = []

    def run_one(part):
        ran.append(part)
        return {"question": part}

    parts = ["해제 기준이 뭔가요?", "에보디아민은 지금 차단인가요?"]
    results = run_decomposed("원문", run_one, decompose=lambda q: parts)
    assert ran == parts
    assert [part for part, _ in results] == parts and results[1][1] == {"question": parts[1]}


def test_single_part_keeps_the_original_text():
    results = run_decomposed("에보디아민 직구해도 되나요?", lambda p: {"q": p}, decompose=lambda q: [q])
    assert results == [("에보디아민 직구해도 되나요?", {"q": "에보디아민 직구해도 되나요?"})]


def test_questions_the_input_rail_blocks_are_not_split(monkeypatch):
    called = []
    monkeypatch.setattr(decomposed, "check_input", lambda q: object())
    results = run_decomposed("원문", lambda p: {"q": p}, decompose=lambda q: called.append(q) or ["가", "나"])
    assert not called
    assert [part for part, _ in results] == ["원문"]


def test_default_decomposer_is_the_module_function(monkeypatch):
    monkeypatch.setattr(decomposed, "check_input", lambda q: None)
    monkeypatch.setattr(decomposed, "decompose_question", lambda q: ["가나다라", "마바사아"])
    assert [p for p, _ in run_decomposed("원문", lambda p: {})] == ["가나다라", "마바사아"]
