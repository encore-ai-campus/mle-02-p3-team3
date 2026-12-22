"""반입차단 제도 시행 전 날짜를 물으면, 법이 공포만 되고 아직 시행되지 않았던 구간임을 알립니다.

근거 법률(수입식품안전관리 특별법 일부개정법률 제18965호)은 2022-06-10에 공포됐고, 부칙 제1조가
"공포 후 1년이 경과한 날부터 시행한다"고 정해 2023-06-11부터 시행됩니다. 시행규칙 제44조의3은 총리령 제1885호로
2023-06-09에 공포돼 2023-06-11에 시행됐습니다(공포일이 법률과 다릅니다).

문장은 이 모듈의 값에서만 만듭니다. LLM이 법적 사실을 쓰지 않게 하려는 것입니다. 값은 법제처 원문과 어긋나면
`members/reasoning/tests/test_transition_note.py`의 원천 대조 시험이 실패합니다.
품목별 유예를 정한 규정은 확인하지 못했으므로(법률·총리령 부칙 모두), 그런 유예가 있다고 쓰지 않습니다.
"""

from dataclasses import dataclass
from datetime import date

SOURCE_URL = "https://www.law.go.kr/lsInfoP.do?lsiSeq=243171&efYd=20230611"


@dataclass(frozen=True)
class Milestone:
    """제25조의3(반입차단 대상 원료·성분의 지정 및 해제)의 공포·시행 시점입니다."""

    act_no: str
    act_promulgated: date
    act_effective: date
    rule_no: str
    rule_promulgated: date
    rule_effective: date


MILESTONE = Milestone(
    act_no="법률 제18965호",
    act_promulgated=date(2022, 6, 10),
    act_effective=date(2023, 6, 11),
    rule_no="총리령 제1885호",
    rule_promulgated=date(2023, 6, 9),
    rule_effective=date(2023, 6, 11),
)


def _days(days: list[date]) -> str:
    return "·".join(day.isoformat() for day in sorted(days))


def transition_notes(days: list[date], milestone: Milestone = MILESTONE) -> list[str]:
    """days 중 제도 시행 전인 날이 있으면 안내 문장을 돌려줍니다. 모두 시행 후이면 비어 있습니다.

    days에는 판정에 쓴 기준일(`as_of`, 기간이면 `as_of_start`)만 넣습니다. 질문에 적힌 다른 날짜(구입일·제조일 등)는
    반입 시점이 아니므로 넣지 않습니다.

    공포 전과 공포 후·시행 전은 뜻이 달라 문장을 나눕니다. 판정(status)은 바꾸지 않습니다.
    """
    before = [d for d in days if d < milestone.act_promulgated]
    grace = [d for d in days if milestone.act_promulgated <= d < milestone.act_effective]
    notes = []
    if before:
        notes.append(
            f"{_days(before)}은 근거 법률({milestone.act_no})이 공포되기({milestone.act_promulgated.isoformat()}) 전입니다. "
            f"이 법률의 제25조의3(반입차단 대상 지정·해제)은 {milestone.act_effective.isoformat()}부터 시행됩니다."
        )
    if grace:
        notes.append(
            f"{_days(grace)}에는 반입차단 제도가 아직 시행되지 않았습니다. "
            f"근거 법률({milestone.act_no}) 중 제25조의3(반입차단 대상 지정·해제)은 {milestone.act_promulgated.isoformat()}에 공포됐고, "
            f"공포 후 1년이 지난 {milestone.act_effective.isoformat()}부터 시행됩니다. "
            "확인한 법률·시행규칙 부칙(로컬 원문 기준)에서는 품목별 유예를 정한 규정을 찾지 못했습니다. "
            "이 안내는 제도 시행 시점에 관한 것이며 개별 성분의 지정 여부와는 별개입니다."
        )
    return notes
