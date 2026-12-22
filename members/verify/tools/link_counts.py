"""검수 CSV에서 성분 하나의 승인 연결(APPROVED·MATCH) 건수를 파일별로 셉니다. 읽기 전용이며 DB·네트워크에 접속하지 않습니다.

문서·PR·승인 댓글에 적는 건수는 이 값을 복사합니다(사람이 직접 세다 10건과 19건이 어긋난 적이 있습니다).

    python -m members.verify.tools.link_counts ING-000277
"""

import argparse
import csv
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REQUIRED_COLUMNS = ("product_id", "candidate_canonical_id", "review_status", "decision")


@dataclass(frozen=True)
class FileCount:
    """파일 하나에서 센 결과입니다."""

    name: str
    rows: int
    products: frozenset[str]


def count_ingredient(links: Sequence[Path], canonical_id: str) -> list[FileCount]:
    """파일마다 해당 성분의 APPROVED·MATCH 행 수와 제품 집합을 돌려줍니다. 0건인 파일도 포함합니다."""
    results = []
    for path in links:
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            missing = [column for column in REQUIRED_COLUMNS if column not in (reader.fieldnames or [])]
            if missing:  # 빈 파일이나 열 이름이 다른 파일을 0건으로 세지 않습니다
                raise ValueError(f"{path.name}: 필요한 열이 없습니다: {', '.join(missing)}")
            rows = [
                row
                for row in reader
                if row["candidate_canonical_id"] == canonical_id
                and (row["review_status"], row["decision"]) == ("APPROVED", "MATCH")
            ]
        results.append(FileCount(path.name, len(rows), frozenset(row["product_id"] for row in rows)))
    return results


def format_report(counts: Sequence[FileCount], canonical_id: str) -> str:
    """파일별 건수, 합계, 여러 파일에 겹친 제품 수를 한 문단으로 만듭니다."""
    lines = [f"{canonical_id} 승인 연결 (APPROVED·MATCH)"]
    lines += [f"  {count.rows:>5}건  {count.name}" for count in counts]
    seen: set[str] = set()
    repeated: set[str] = set()
    for count in counts:
        repeated |= seen & count.products
        seen |= count.products
    lines.append(f"합계 {sum(count.rows for count in counts)}건, 제품 {len(seen)}개")
    lines.append(f"여러 파일에 있는 제품 {len(repeated)}개")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """`LINKS`(적재 목록)의 검수 파일을 읽어 성분의 건수를 출력합니다."""
    parser = argparse.ArgumentParser(description="성분 하나의 승인 연결 건수를 검수 CSV에서 셉니다.")
    parser.add_argument("canonical_id", help="예: ING-000277")
    args = parser.parse_args(argv)
    # 적재기와 같은 목록을 읽습니다(DB에는 접속하지 않음)
    from shared.graph.load_contains import LINKS

    print(format_report(count_ingredient(LINKS, args.canonical_id), args.canonical_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
