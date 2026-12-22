"""kind="article" 문장 틀(shared/answer.py의 article_sentence)의 시험입니다."""

import json

import pytest

from members.verify.tools.output_rail import check_output
from shared.answer import (
    LAW_NAMES,
    NOT_BASIS_ARTICLES,
    article_label,
    article_sentence,
    claim_sentence,
    is_basis_article,
    same_sentence,
)
from shared.contracts.schemas import Claim
from shared.graph.law import ARTICLES, CITES


def test_sentence_names_the_law_and_keeps_the_version_id():
    assert article_sentence("44조의3①-2", "LAW-PHARM-제2조-ALL-20261112") == (
        "규칙 44조의3①-2의 상위 법 근거 조문 중에는 다음이 있습니다: 약사법 제2조(LAW-PHARM-제2조-ALL-20261112)."
    )


def test_article_number_with_branch_is_kept():
    assert article_label("LAW-NARCOTICS-제5조의2-ALL-20261112") == "마약류 관리에 관한 법률 제5조의2"


@pytest.mark.parametrize(
    "version_id",
    [
        "LAW-UNKNOWN-제1조-ALL-20260101",  # 모르는 법령
        "LAW-PHARM-제2조-ALL",  # 버전(시행일)이 없는 조문 ID
        "LAW-PHARM-제2조-ALL-2026-11-12",  # 날짜 형식이 다름
        "RULE-3",
    ],
)
def test_unknown_format_falls_back_to_the_id_without_inventing_a_name(version_id):
    assert article_label(version_id) is None
    assert article_sentence("44조의3①-2", version_id) == f"규칙 44조의3①-2의 상위 법 근거 조문 중에는 다음이 있습니다: {version_id}."


def test_every_law_that_rules_cite_has_a_name():
    """시행규칙 제44조의3 각 호가 가리키는 법령은 모두 이름이 있어야 합니다(이름이 없으면 ID만 나와 읽기 어렵습니다)."""
    assert {key for targets in CITES.values() for key, _ in targets} <= set(LAW_NAMES)


@pytest.mark.skipif(not ARTICLES.exists(), reason="원천 articles.json이 없습니다(.gitignore)")
def test_law_names_match_the_source():
    rows = json.loads(ARTICLES.read_text(encoding="utf-8"))
    source = {row["law_key"]: row["law"] for row in rows}
    assert {key: LAW_NAMES[key] for key in source} == source


def test_answer_sentence_round_trips_through_claim_marks():
    text = article_sentence("44조의3①-3", "LAW-FOOD_SANIT-제7조-ALL-20261008")
    claim = Claim(claim_id="c3", text=text, kind="article", evidence_ids=["44조의3①-3", "LAW-FOOD_SANIT-제7조-ALL-20261008"])

    shown = claim_sentence(claim)

    assert shown.endswith("[c3].")
    assert same_sentence(shown.removesuffix(" [c3]."), text)


@pytest.mark.parametrize("version_id", ["LAW-PHARM-제2조-ALL-20261112", "LAW-UNKNOWN-제1조-ALL-20260101"])
def test_output_rail_does_not_catch_the_sentence(version_id):
    """새 문구가 출력 레일 키워드에 걸려 정상 답변이 막히면 안 됩니다."""
    assert check_output(article_sentence("44조의3①-2", version_id)) is None


def test_sentence_does_not_claim_a_single_article_when_a_rule_cites_several():
    """"44조의3①-1"은 조문 둘을 가리킵니다. 문장은 조문마다 하나씩이고, 그 조문 하나가 유일한 근거라고 읽히지 않아야 합니다."""
    sentences = [article_sentence("44조의3①-1", f"LAW-NARCOTICS-{article}-ALL-20261112") for article in ("제2조", "제5조의2")]

    assert len(set(sentences)) == 2
    assert all("중에는" in sentence for sentence in sentences)


def test_articles_cited_only_as_exclusions_are_not_basis():
    """①-2의 식품위생법 제2조·건강기능식품법 제3조와 ①-6의 제27조는 원문에서 제외·면제로 인용됩니다. 근거 문장으로 말하지 않습니다."""
    assert not is_basis_article("44조의3①-2", "LAW-FOOD_SANIT-제2조-ALL-20261008")
    assert not is_basis_article("44조의3①-2", "LAW-HEALTH_FOOD-제3조-ALL-20261008")
    assert not is_basis_article("44조의3①-6", "LAW-IMPORT_RULE-제27조-ALL-20260930")
    assert is_basis_article("44조의3①-2", "LAW-PHARM-제2조-ALL-20261112")
    assert is_basis_article("44조의3①-3", "LAW-FOOD_SANIT-제7조-ALL-20261008")  # 같은 법령이라도 ①-3의 제7조는 근거
    assert is_basis_article("44조의3①-2", "LAW-UNKNOWN-제1조-ALL-20260101")  # 모르는 형식은 막지 않습니다


def test_every_excluded_article_is_one_that_the_rules_really_cite():
    """제외 목록에 오타가 있으면 조용히 아무것도 막지 못합니다. 모두 CITES에 있는 쌍이어야 합니다."""
    cited = {(rule_id, key, article) for rule_id, targets in CITES.items() for key, article in targets}

    assert NOT_BASIS_ARTICLES <= cited
