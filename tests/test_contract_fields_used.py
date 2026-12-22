"""계약 필드를 만들기만 하고 쓰는 코드를 미루는 실수를 막습니다.

shared/contracts/schemas.py의 모든 필드는 시험과 schemas.py 밖의 .py 파일에서
하나 이상 참조돼야 합니다. 못 지키면 채우는 노드를 먼저 연결하거나, 아래
EXEMPT에 사유·기한·승인자를 적어 예외로 올립니다.
"""

import re
from datetime import date
from pathlib import Path

from shared.contracts import schemas

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".venv", ".git", "__pycache__", "node_modules", "PROJECT-A"}

# 필드명 -> (사유, 만료일, 승인자). 만료일이 지나면 시험이 실패합니다.
EXEMPT: dict[str, tuple[str, date, str]] = {
    "unconfirmed_ingredients": (
        "제품 시작 답변의 소비 코드가 아직 없음(#96 계약만 선반영). 채우는 노드 연결 전까지",
        date(2026, 12, 31),
        "주승우 승인 필요(작성 AI는 미승인)",
    ),
}


def _model_fields() -> set[str]:
    names: set[str] = set()
    for obj in vars(schemas).values():
        fields = getattr(obj, "model_fields", None)
        if isinstance(obj, type) and fields and obj.__module__ == schemas.__name__:
            names.update(fields)
    return names


def _source_text() -> str:
    parts: list[str] = []
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT)
        if SKIP_DIRS & set(rel.parts):
            continue
        if path.name.startswith("test_") or "tests" in rel.parts:
            continue
        if rel.as_posix() == "shared/contracts/schemas.py":
            continue
        parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def unused_fields(fields: set[str], source: str) -> set[str]:
    """source에서 한 번도 단어로 나오지 않는 필드 이름을 돌려줍니다."""
    return {f for f in fields if not re.search(rf"\b{re.escape(f)}\b", source)}


def test_every_contract_field_is_referenced_outside_schemas_and_tests():
    unused = unused_fields(_model_fields(), _source_text())
    today = date.today()
    expired = {f for f in unused if f in EXEMPT and EXEMPT[f][1] < today}
    missing = sorted(unused - set(EXEMPT) | expired)
    assert not missing, (
        f"shared/contracts/schemas.py의 필드 {missing}을(를) 쓰는 코드가 없습니다. "
        "채우거나 읽는 노드를 연결하세요. 불가피하면 이 파일 EXEMPT에 사유·기한·승인자를 적습니다."
    )


def test_detector_flags_a_field_nothing_references():
    assert unused_fields({"never_used_x"}, "def f(): return 1") == {"never_used_x"}
    assert unused_fields({"used_y"}, "x = r.used_y") == set()


def test_exempt_entries_are_still_unused():
    still_unused = unused_fields(set(EXEMPT), _source_text())
    stale = sorted(set(EXEMPT) - still_unused)
    assert not stale, f"이제 쓰이는 필드는 EXEMPT에서 지우세요: {stale}"
