"""제품 근거의 승인 표기 문구를 한 곳에만 적게 합니다.

검색이 제품 근거 글에 붙이고 Gate 2와 화면이 읽는 표기입니다. 문구를 따로 적으면 한쪽만 바뀌어도
조용히 어긋납니다. 원천 값이 이 표기를 흉내 낸 일(#131)과 화면에서 뜻이 과장된 일(#226)이 있었습니다.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWNER = "members/verify/tools/check_claims.py"
MARK = "검수 승인 성분"


def lines_writing_the_mark(source: str, allowed: str | None = None) -> list[int]:
    """docstring을 뺀 문자열 상수 가운데 표기 문구가 든 줄 번호를 돌려줍니다.

    allowed 이름에 대입하는 상수는 세지 않습니다. 문자열을 나눠 이어 붙인 것은 찾지 못합니다.
    """
    tree = ast.parse(source)
    docstrings = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    definitions = {
        id(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and [getattr(t, "id", None) for t in node.targets] == [allowed]
    }
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and MARK in node.value
        and id(node) not in docstrings | definitions
    )


def test_only_the_owner_writes_the_approval_mark():
    found = {}
    for top in ("members", "integration", "shared", "eval"):
        for path in (ROOT / top).rglob("*.py"):
            name = path.relative_to(ROOT).as_posix()
            if "tests" in path.parts or path.name.startswith("test_"):
                continue
            allowed = "APPROVED_LINKS_LABEL" if name == OWNER else None
            if lines := lines_writing_the_mark(path.read_text(encoding="utf-8"), allowed):
                found[name] = lines

    assert not found, f"승인 표기를 직접 적었습니다: {found}. {OWNER}의 APPROVED_LINKS_LABEL을 가져다 쓰세요."


def test_the_check_sees_fstrings_and_skips_docstrings():
    source = '"""검수 승인 성분"""\nx = f"{a}; 검수 승인 성분: {b}"\n'

    assert lines_writing_the_mark(source) == [2]


def test_the_owner_may_write_the_mark_only_in_its_constant():
    source = 'APPROVED_LINKS_LABEL = "; 검수 승인 성분: "\nCOPY = "검수 승인 성분"\n'

    assert lines_writing_the_mark(source, "APPROVED_LINKS_LABEL") == [2]
