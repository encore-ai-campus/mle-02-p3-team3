"""`law` 질문(법·제도 일반 질문) 관문: 인용 답변이 나가기 전에 코드가 확인할 것 L1~L8 (명세 2026-12-19_law_관문_명세_초안.md).

차단 여부는 판정하지 않습니다. 설명 문장은 인용한 원문 구절을 풀어 쓴 짧은 문장만 허용하고, 구절이 원문에 있는지(L2),
설명이 구절에 없는 숫자·조문 번호를 더하지 않았는지(L3)를 코드가 봅니다. 하나라도 어긋나면 답하지 않습니다.
한계: 설명이 인용의 **뜻을 넘는지**("지정되어 있다" → "모든 식품에 적용된다")는 코드로 잡지 못합니다. 짧게 제한(L4)하고 평가로 잽니다.

이 파일의 판정 순서는 기존 Gate 1·2와 같습니다: decide_law_gate1(초안 전) → check_law → decide_law(초안 뒤).
성분·제품이 섞인 질문은 is_law_path가 거절하므로 이 관문이 아니라 기존 Gate 1·2가 맡습니다.
"""

import csv
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from shared.answer import (
    NO_BASIS_MESSAGE,
    compose_law_answer,
    is_allowed_other_text,
    normalize_space,
    same_sentence,
)
from shared.contracts.schemas import (
    ClaimCheck,
    Draft,
    Evidence,
    Interpretation,
    ReasonCode,
    RetrievalResult,
    Verdict,
)

from .check_claims import MARK_PATTERN, ClaimReport
from .decide_hold import MAX_REWRITES, MESSAGES, _law_in_force

if TYPE_CHECKING:
    from members.search.tools.law_search import MissingItem

R2, R4, R5 = ReasonCode.R2, ReasonCode.R4, ReasonCode.R5

# 명세 5·8절의 초기값입니다. 12/21 평가 문항으로 조정하고, Writer 지시문에도 같은 상한을 씁니다.
MAX_EXPLANATIONS = 3
MAX_SENTENCE_CHARS = 80
QUOTE_MIN_CHARS, QUOTE_MAX_CHARS = 8, 300
# 청크가 하나도 없을 때 hybrid로 한 번만 다시 찾아봅니다(결정 지점 ②, 명세 6절).
LAW_MAX_RETRIES = 1
# URL이 없는 청크 인용: 조각 1(URL 적재) 전에는 경고만 하고, 적재가 끝나면 True로 올려 인용 불가로 바꿉니다(팀 결정, 명세 8절 3번).
REQUIRE_URL = False

ID_MAP = Path(__file__).resolve().parents[3] / "shared" / "data" / "processed" / "ingredient_id_map.csv"
CODE_PATTERN = re.compile(r"\bL[1-8]\b")
URL_WARNING = "원문 URL이 없는 조문이 인용되었습니다. 원문을 직접 확인하기 어렵습니다."

_ALLOWED_KINDS = ("explanation", "other")
_HANGUL_NUMBERED = re.compile(r"제[일이삼사오육칠팔구십백]+(?:조|항|호)")
_CIRCLED = {c: str(i) for i, c in enumerate("①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳", 1)}
_NUMBER = re.compile(r"\d+")
_PARAGRAPH_REF = re.compile(r"제\s*(\d+)\s*항")
_ITEM_REF = re.compile(r"제\s*(\d+)\s*호")
_ITEM_MARKER = re.compile(r"(?:^|\n)\s*(\d+)\s*\.")
_TERMINATOR = re.compile(r"[.!?。]\s*\S")
_IMPORT_JUDGEMENT = re.compile(r"반입.{0,12}(가능|불가|허용|금지|안되|안돼|못|할수없|해도되|됩니다)")


def _as(model, value):
    if value is None or isinstance(value, model):
        return value
    return model.model_validate(value) if isinstance(value, dict) else None


def is_law_path(state) -> bool:
    """이 질문이 law 경로(법·제도 일반 질문)인가. 두 gate 노드와 그래프의 분기가 모두 이 함수 하나를 씁니다.

    LLM이 붙인 question_type만 믿지 않고, 성분·제품 언급이 없고 검색도 엔티티를 찾지 않았는지 코드가 한 번 더 확인합니다.
    """
    # 검색 노드가 이 함수를 쓰므로 순환을 피하려고 지연 import 합니다.
    from members.search.tools.law_search import missing_item

    interpretation = _as(Interpretation, state.get("interpretation"))
    if interpretation is None or interpretation.failed:
        return False
    names = interpretation.included or interpretation.unclear or interpretation.excluded or interpretation.products
    # "제9호에 카페인이 나오던데 뭐라고 써 있어요?"는 이름이 있어도, 그 호가 조문에 없으면 조문을 묻는 질문입니다.
    if (names or interpretation.question_type != "law") and missing_item(state.get("question") or "") is None:
        return False
    retrieval = _as(RetrievalResult, state.get("retrieval"))
    return retrieval is None or not retrieval.entities


def law_chunks(retrieval: RetrievalResult | None) -> list[Evidence]:
    """인용할 수 있는 청크: 검색 결과의 청크 중 law_article만입니다(명세 8절 2번). 그래프 노드는 청크가 아닙니다."""
    return [e for e in retrieval.chunks if e.source == "law_article"] if retrieval else []


def law_codes(note: str | None) -> list[str]:
    """claim 대조 메모에 적힌 검사 ID(L1~L8)를 순서대로 돌려줍니다."""
    return list(dict.fromkeys(CODE_PATTERN.findall(note or "")))


# --- L5: 승인된 성분명 ---------------------------------------------------------------------------------------------


def usable_names(names) -> frozenset[str]:
    """검사 목록에서 오반려가 큰 이름을 뺍니다: 한 글자 이름, 숫자만 있는 이름, 괄호가 깨진 조각."""
    kept = set()
    for name in names:
        name = name.strip()
        if len(name) < 2 or name.replace(" ", "").replace(",", "").replace("-", "").isdigit():
            continue
        if name.count("(") != name.count(")") or name.count("[") != name.count("]"):
            continue
        if name[0] in ")]" or name[-1] in "([":
            continue
        kept.add(name)
    return frozenset(kept)


@lru_cache(maxsize=1)
def approved_names() -> frozenset[str]:
    """ingredient_id_map.csv에서 APPROVED 행의 이름 표기들입니다. 검색의 이름 나누기 규칙을 그대로 씁니다."""
    # 검색과 같은 이름 나누기 규칙을 쓰려고 지연 import 합니다.
    from members.search.tools.resolve_entity import _split_names, _variants

    names: set[str] = set()
    with ID_MAP.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            if row.get("review_status") != "APPROVED":
                continue
            for column in ("name_ko_raw", "name_en_raw", "name_ko_norm", "other_names_raw"):
                for name in _split_names(row.get(column)):
                    names |= _variants(name)
    return usable_names(names)


@lru_cache(maxsize=4096)
def _name_pattern(name: str) -> re.Pattern[str]:
    # 검색의 이름 경계 규칙을 쓰려고 지연 import 합니다.
    from members.search.agent import _mention_pattern

    return re.compile(_mention_pattern(name))


def mentioned_names(text: str, names) -> list[str]:
    """설명 문장에 이름 경계 규칙으로 들어 있는 성분명입니다. 부분 문자열로는 보지 않습니다."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return sorted(name for name in names if _name_pattern(name).search(folded))


# --- 개별 검사 ----------------------------------------------------------------------------------------------------


def _numbers(text: str) -> set[int]:
    text = "".join(_CIRCLED.get(c, c) for c in text)
    return {int(n) for n in _NUMBER.findall(text)}


def _markers(texts: list[str]) -> tuple[set[int], set[int]]:
    """인용한 원문에서 항(①②…, '제N항')과 호('N.' 줄머리, '제N호') 번호를 모읍니다."""
    paragraphs: set[int] = set()
    items: set[int] = set()
    for text in texts:
        paragraphs |= {int(_CIRCLED[c]) for c in text if c in _CIRCLED}
        paragraphs |= {int(n) for n in _PARAGRAPH_REF.findall(text)}
        items |= {int(n) for n in _ITEM_MARKER.findall(text)}
        items |= {int(n) for n in _ITEM_REF.findall(text)}
    return paragraphs, items


def _check_l3(text: str, haystack: str, sources: list[str] | None = None) -> list[str]:
    """설명 속 숫자·조문 번호가 인용 구절·청크·조문 버전 ID에 있어야 합니다. 한글 수사로 쓴 번호는 허용하지 않습니다.

    '제N항'·'제N호'는 숫자가 어딘가에 있는 것만으로는 부족하고, 원문에 그 항·호 표시가 있어야 합니다
    (조 번호나 날짜에 같은 숫자가 있어서 항 번호를 바꿔 써도 통과하던 O6를 코드로 막습니다).
    """
    problems = []
    if match := _HANGUL_NUMBERED.search(text):
        problems.append(f"L3 한글 수사로 쓴 번호는 쓸 수 없음: '{match.group()}'")
    extra = sorted(_numbers(text) - _numbers(haystack))
    if extra:
        problems.append(f"L3 인용에 없는 숫자·번호: {', '.join(map(str, extra))}")
    if sources is not None:
        paragraphs, items = _markers(sources)
        wrong = [f"제{n}항" for n in map(int, _PARAGRAPH_REF.findall(text)) if n not in paragraphs]
        wrong += [f"제{n}호" for n in map(int, _ITEM_REF.findall(text)) if n not in items]
        if wrong:
            problems.append(f"L3 인용 원문에 그 항·호 표시가 없음: {', '.join(wrong)}")
    return problems


def _check_l4(text: str) -> list[str]:
    body = text.strip()
    problems = []
    if "\n" in body or _TERMINATOR.search(body):
        problems.append("L4 설명은 한 문장이어야 함")
    if len(body) > MAX_SENTENCE_CHARS:
        problems.append(f"L4 설명이 {MAX_SENTENCE_CHARS}자를 넘음({len(body)}자)")
    return problems


def _check_l5(text: str, names) -> list[str]:
    problems = []
    if found := mentioned_names(text, names):
        problems.append(f"L5 승인 성분명이 설명에 있음(판정 경로의 질문): {', '.join(found[:3])}")
    if _IMPORT_JUDGEMENT.search(re.sub(r"\s+", "", text)):
        problems.append("L5 반입 가능 여부를 판정하는 표현이 있음")
    return problems


def _check_claim(
    claim, chunks: Mapping[str, Evidence], as_of: date, names, require_url: bool, missing: "MissingItem | None" = None
) -> list[str]:
    if claim.kind == "other":
        return [] if is_allowed_other_text(claim.text) else [
            "L5 허용되지 않은 other 문구: shared/answer.py의 ALLOWED_OTHER_TEXTS에 있는 안내 문구만 쓸 수 있음"
        ]
    if claim.kind not in _ALLOWED_KINDS:
        return [f"L5 law 질문에서 쓸 수 없는 종류: {claim.kind}(판정 문장은 판정 경로의 몫)"]

    problems: list[str] = []
    cited = []
    if not claim.evidence_ids:
        problems.append("L1 근거 ID가 없음")
    for evidence_id in claim.evidence_ids:
        chunk = chunks.get(evidence_id)
        if chunk is None:
            problems.append(f"L1 인용 ID가 검색한 law_article 청크에 없음: {evidence_id}")
        elif require_url and not chunk.url:
            problems.append(f"L1 원문 URL이 없는 청크는 인용할 수 없음: {evidence_id}")
        else:
            cited.append(chunk)
    for chunk in cited:
        if not _law_in_force(chunk, as_of):
            problems.append(f"L6 기준일 {as_of.isoformat()}에 시행 중이 아닌 조문: {chunk.evidence_id}")

    quote = normalize_space(claim.quote or "")
    if not QUOTE_MIN_CHARS <= len(quote) <= QUOTE_MAX_CHARS:
        problems.append(f"L2 인용 구절은 {QUOTE_MIN_CHARS}~{QUOTE_MAX_CHARS}자여야 함({len(quote)}자)")
    elif cited and not any(quote in normalize_space(c.text) for c in cited):
        problems.append("L2 인용 구절이 인용한 청크 원문에 없음")

    # 없는 호의 번호는 원문에 있을 수 없습니다. 코드가 조문에서 다시 만든 문장과 똑같을 때만 L3를 건너뜁니다.
    if not (missing and same_sentence(claim.text, missing.sentence) and claim.evidence_ids == [missing.last_chunk]):
        haystack = " ".join([quote, *(c.text for c in cited), *(c.node_id or "" for c in cited)])
        problems += _check_l3(claim.text, haystack, [quote, *(c.text for c in cited)])
    problems += _check_l4(claim.text)
    problems += _check_l5(claim.text, names)
    return problems


# --- 보고서 -------------------------------------------------------------------------------------------------------


@dataclass
class LawReport(ClaimReport):
    """check_law의 검사 결과입니다. ClaimReport와 같은 모양에 검사를 통과한 설명 수를 더합니다."""

    explanations: int = 0
    missing_url: bool = False

    @property
    def passed(self) -> bool:
        """설명이 하나 이상 있고 모든 검사를 통과해야 합니다. 일부만 통과한 답은 내지 않습니다."""
        return super().passed and self.explanations >= 1


def check_law(
    draft: Draft,
    retrieval: RetrievalResult,
    as_of: date,
    *,
    names=None,
    require_url: bool | None = None,
    question: str = "",
) -> LawReport:
    """초안의 주장마다 L1~L6을, 답변 전체에 L4(개수)·L8을 확인합니다. question은 "없는 호" 문장을 대조할 때 씁니다."""
    from members.search.tools.law_search import missing_item

    names = approved_names() if names is None else usable_names(names)
    require_url = REQUIRE_URL if require_url is None else require_url
    chunks = {e.evidence_id: e for e in law_chunks(retrieval)}
    missing = missing_item(question)
    marks = set(MARK_PATTERN.findall(draft.answer))

    checks: list[ClaimCheck] = []
    for claim in draft.claims:
        problems = _check_claim(claim, chunks, as_of, names, require_url, missing)
        if claim.claim_id not in marks:
            problems.append("L8 답변에 [claim_id] 표시가 없음")
        checks.append(ClaimCheck(
            claim_id=claim.claim_id, supported=not problems,
            missing_ids=[i for i in claim.evidence_ids if i not in chunks], note="; ".join(problems) or None,
        ))

    known = {c.claim_id for c in draft.claims}
    checks += [
        ClaimCheck(claim_id=mark, supported=False, note="L8 claims에 없는 표시(근거 없는 주장)")
        for mark in sorted(marks - known)
    ]
    answer_problems = []
    explanations = [c for c in draft.claims if c.kind == "explanation"]
    if len(explanations) > MAX_EXPLANATIONS:
        answer_problems.append(f"L4 설명이 {MAX_EXPLANATIONS}개를 넘음({len(explanations)}개)")
    expected = compose_law_answer(draft.claims, chunks)
    if normalize_space(draft.answer) != normalize_space(expected):
        answer_problems.append("L8 답변이 claims로 만든 문장·인용·고지문과 다름")
    if answer_problems:
        checks.append(ClaimCheck(claim_id="answer", supported=False, note="; ".join(answer_problems)))

    cited_chunks = [chunks[i] for c in explanations for i in c.evidence_ids if i in chunks]
    passing = sum(1 for c, k in zip(draft.claims, checks, strict=False) if c.kind == "explanation" and k.supported)
    return LawReport(
        checks=checks, outside_path_ids=[], explanations=passing,
        missing_url=any(not chunk.url for chunk in cited_chunks),
    )


# --- 판정 ---------------------------------------------------------------------------------------------------------


def decide_law_gate1(retrieval: RetrievalResult | None, as_of: date, retries: int = 0) -> Verdict | None:
    """초안 전 판정: 통과하면 None(Writer로 진행)입니다.

    청크가 없으면 hybrid로 한 번 더 찾아본 뒤(RETRY) 보류하고(R2, 법 질문용 문구), 기준일에 시행 중인 조문이 없으면 R4로 보류합니다.
    """
    chunks = law_chunks(retrieval)
    if not chunks:
        if retries < LAW_MAX_RETRIES:
            return Verdict(status="RETRY", hold_reasons=[R2])
        return Verdict(status="HOLD", hold_reasons=[R2], message=NO_BASIS_MESSAGE)
    if not any(_law_in_force(chunk, as_of) for chunk in chunks):
        return Verdict(status="HOLD", hold_reasons=[R4], message=MESSAGES[R4])
    return None


def decide_law(
    retrieval: RetrievalResult | None, as_of: date, retries: int = 0, rewrites: int = 0,
    report: LawReport | None = None,
) -> Verdict:
    """Gate 1을 먼저 적용하고, 통과하면 검사 결과로 답변·재작성·보류를 정합니다(명세 6절). 부분 답변은 하지 않습니다."""
    if (early := decide_law_gate1(retrieval, as_of, retries)) is not None:
        return early
    checks = report.checks if report else []
    unsupported = report.unsupported_claims if report else []
    if report is not None and not report.checks:
        # Writer가 쓸 설명이 없다고 한 것입니다. 다시 써도 근거가 늘지 않으므로 바로 보류합니다.
        return Verdict(status="HOLD", hold_reasons=[R2], message=NO_BASIS_MESSAGE)
    if report is None or not report.passed:
        status = "RETRY" if rewrites < MAX_REWRITES else "HOLD"
        return Verdict(
            status=status, hold_reasons=[R5], unsupported_claims=unsupported, claim_checks=checks,
            message=MESSAGES[R5] if status == "HOLD" else None,
        )
    warnings = [URL_WARNING] if report.missing_url else []
    return Verdict(status="ANSWERED", claim_checks=checks, warnings=warnings)
