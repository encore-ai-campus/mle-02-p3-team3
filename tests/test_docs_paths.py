"""설명 문서가 가리키는 저장소 파일이 실제로 있는지 확인합니다.

문서가 코드보다 낡아 생기는 실수(#111 낡은 문구 정정, #119 'ask() 설명' 수정)를 줄이려는 검사입니다.
`docs/sections/*.md`, `README.md`, `AGENTS.md`의 백틱 안 파일 경로만 봅니다. 아직 만들지 않은 작업 항목이 적힌 `PROGRESS.md`와
저장소에 올라가지 않는 원천 폴더(`shared/data/raw/`)는 보지 않습니다. 원천 데이터 없이 어디서나 돕니다.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = [*sorted((ROOT / "docs/sections").glob("*.md")), ROOT / "README.md", ROOT / "AGENTS.md"]
_PATH = re.compile(r"`((?:members|shared|integration|eval|docs|tests|src)/[A-Za-z0-9_./\-]+\.(?:py|md|json|csv|yml|yaml|html|ipynb|txt))`")
NOT_IN_REPO = ("shared/data/raw/",)


def missing_paths(text: str, root: Path = ROOT) -> list[str]:
    """text에서 백틱으로 적은 저장소 경로 중 root 아래에 없는 것을 돌려줍니다."""
    found = []
    for match in _PATH.finditer(text):
        path = match.group(1)
        if "*" in path or path.startswith(NOT_IN_REPO):
            continue
        if not (root / path).exists() and path not in found:
            found.append(path)
    return found


def test_every_repo_path_in_the_docs_exists():
    problems = {doc.relative_to(ROOT).as_posix(): missing for doc in DOCS if (missing := missing_paths(doc.read_text(encoding="utf-8")))}

    assert not problems, (
        f"문서가 없는 파일을 가리킵니다: {problems}. 파일이 옮겨졌으면 문서의 경로를 고치고, 아직 만들지 않은 것이면 "
        "백틱 없이 적거나 PROGRESS.md의 작업 항목으로 옮기세요."
    )


def test_the_check_finds_a_path_that_was_moved_or_misspelled(tmp_path):
    (tmp_path / "members").mkdir()
    (tmp_path / "members/a.py").write_text("")
    text = "`members/a.py`와 `members/old_name.py`, 원천 `shared/data/raw/law/articles.json`, 패턴 `members/*.py`"

    assert missing_paths(text, tmp_path) == ["members/old_name.py"]
