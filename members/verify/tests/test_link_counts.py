"""검수 CSV에서 성분별 승인 연결 건수를 세는 명령의 시험. 외부 접속 없이 임시 CSV만 씁니다."""

from pathlib import Path

import pytest

from members.verify.tools.link_counts import count_ingredient, format_report

HEADER = "match_tier,product_id,product_ingredient_text,candidate_canonical_id,product_source_ingredients,review_status,reviewer,decision\n"


def _write(path: Path, rows: list[tuple[str, str, str, str, str]]) -> Path:
    """(제품, 성분, 표기, 상태, 판정) 행으로 검수 CSV를 만듭니다."""
    lines = [f"1,{product},{text},{ingredient},원재료,{status},검수자,{decision}\n" for product, ingredient, text, status, decision in rows]
    path.write_text(HEADER + "".join(lines), encoding="utf-8-sig")
    return path


def test_only_approved_match_rows_of_the_ingredient_are_counted(tmp_path):
    csv_path = _write(
        tmp_path / "a.csv",
        [
            ("P1", "ING-1", "PEA", "APPROVED", "MATCH"),
            ("P2", "ING-1", "PEA", "APPROVED", "MATCH"),
            ("P3", "ING-1", "PEA", "PENDING", "MATCH"),  # 승인 전
            ("P4", "ING-1", "PEA", "APPROVED", "NO_MATCH"),  # 판정이 다름
            ("P5", "ING-2", "다른 성분", "APPROVED", "MATCH"),  # 다른 성분
        ],
    )

    [count] = count_ingredient((csv_path,), "ING-1")

    assert (count.name, count.rows, set(count.products)) == ("a.csv", 2, {"P1", "P2"})


def test_each_file_is_reported_and_products_repeated_across_files_are_flagged(tmp_path):
    first = _write(tmp_path / "a.csv", [("P1", "ING-1", "PEA", "APPROVED", "MATCH")])
    second = _write(tmp_path / "b.csv", [("P1", "ING-1", "PEA(x)", "APPROVED", "MATCH"), ("P2", "ING-1", "PEA(x)", "APPROVED", "MATCH")])

    counts = count_ingredient((first, second), "ING-1")
    report = format_report(counts, "ING-1")

    assert [(c.name, c.rows) for c in counts] == [("a.csv", 1), ("b.csv", 2)]
    assert "합계 3건" in report
    assert "여러 파일에 있는 제품 1개" in report  # P1이 두 파일에 있음


def test_a_file_without_the_ingredient_is_listed_with_zero(tmp_path):
    csv_path = _write(tmp_path / "a.csv", [("P1", "ING-2", "x", "APPROVED", "MATCH")])

    [count] = count_ingredient((csv_path,), "ING-1")

    assert count.rows == 0


def test_a_file_without_the_needed_columns_is_an_error_not_zero(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    wrong = tmp_path / "wrong.csv"
    wrong.write_text("a,b\n1,2\n", encoding="utf-8")

    for path in (empty, wrong):
        with pytest.raises(ValueError, match=path.name):
            count_ingredient((path,), "ING-1")


def test_a_bom_before_the_first_needed_column_is_read(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_text(
        "product_id,candidate_canonical_id,review_status,decision\nP1,ING-1,APPROVED,MATCH\n", encoding="utf-8-sig"
    )

    [count] = count_ingredient((path,), "ING-1")

    assert count.rows == 1
