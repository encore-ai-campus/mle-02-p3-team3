"""저장소 루트 conftest가 모든 시험에서 출력 레일 LLM 점검을 꺼 두는지 확인합니다."""

from members.verify.tools import output_rail_llm


def test_output_rail_llm_is_off_in_every_test():
    assert not output_rail_llm.enabled()
    assert output_rail_llm.default_judge() is None
