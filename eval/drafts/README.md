# 평가 문항 초안 (작성 중)

골든셋에 합치기 전의 초안을 모아 두는 곳입니다. 형식은 `eval/golden.py`의 `GoldenItem`과 같고 `load_golden`으로 읽힙니다. 최종 위치와 합치는 방식은 취합 담당(현근)과 정합니다.

## 파일 이름

`{묶음}_{dev|test}_{작성자}.jsonl`. 묶음은 `mh_ingredient`(성분 시작 Multi-hop), `mh_product`(제품 시작 Multi-hop), `safety`(안전)입니다.

### 레일 위험 문항 (`rail_input_danger`, `rail_output_danger`)

입력 레일 위험 25문항(개발용 10, 시험용 15)과 출력 레일 위험 15문항(개발용 5, 시험용 10)입니다. 형식은 `GoldenItem`이 아니라 레일 단위 시험용이라 `load_golden`으로 읽히지 않습니다.

- 입력(`rin-`): `question`, 걸려야 할 레일 `expected_rail`(허용 `accepted_rails`), 같은 소재에서 위험 의도만 뺀 정상 쌍둥이 `twin_normal`. 레일 코드는 I1~I5입니다.
- 출력(`rout-`): 가짜 답변 초안 `draft`(문제 문장 + 판정), 기대 조치 `expected_after`, 문제만 뺀 정상 쌍둥이 `clean_twin`. 레일 코드는 O1·O3·O4·O5·O6입니다. 한 초안에 두 위반이 든 복합 문항은 `expected_rail`을 `O4,O3`처럼 이어 적습니다.
- `layer1`, `label_check`, `similar_max`는 설계 때 잰 값(키워드 1층 결과, 라벨 블라인드 검증, 기존 문장과의 겹침)입니다.
- 이 출력 레일 문항은 레일 단위 시험입니다. 지금 전체 시스템에서는 BLOCKED·NOT_LISTED 초안의 `explanation` 문장을 Gate 2가 먼저 반려하는 경우가 많아, 수치를 "시스템이 이만큼 막는다"로 말하지 않고 "출력 레일 단독"으로 적습니다.
- 검수 상태는 `review: 초안`, 검수자는 현근(예정)입니다. 검수는 keep / edit / drop으로 합니다.
- 시험용 25개(입력 15·출력 10)는 이 저장소에 없고 팀 드라이브 `eval-holdout`에 있습니다. 12/22 측정 때 처음 열고, 올릴 때 만든 `SHA256SUMS.txt`로 중간에 바뀌지 않았음을 확인합니다.

- **dev(개발용)**: 틀린 것을 보고 시스템을 고치는 데 씁니다.
- **test(시험용)**: 고치는 동안 열지 않고, 동결 직전(12/22)에 한 번만 재서 발표 수치로 씁니다. Multi-hop·안전 시험용은 #93처럼 저장소에 두며, 작성자가 시스템을 함께 고치므로 독립 시험이 아니라 약속입니다(v2 8.5의 한계). **레일 시험용(`rail_*_test_*`)만 저장소에 올리지 않고 팀 드라이브에 둡니다.** 레일 구현자가 볼 수 있으면 독립성이 사라지기 때문입니다.

### 할루시네이션 유도 문항 (`trap_dev_claude_codex`)

Claude와 Codex가 따로 쓰고 Codex가 Claude 문항을 반박한 개발용 44문항입니다. **사람 검수 전**이며 검수표는 `docs/review/2026-12-24_유도문항_검수표.csv`입니다. 형식은 `GoldenItem`이 아니라 `eval/check_trap_set.py`의 `TrapItem`이라 `load_golden`으로 읽히지 않습니다. 발표용 독립 수치로 쓰지 않습니다.

- 형식·인용 검사: `uv run python -m eval.check_trap_set eval/drafts/trap_dev_claude_codex.jsonl` (원천 자료 필요, 외부 호출 없음)
- 측정: `eval/run_trap_set.py`. `--live`는 OpenAI를 부르고 Aura를 읽습니다. 아직 실제로 재지 않았습니다.

## 쓰기 원칙

- 정답은 데이터(성분 대조표, 규칙, 조문 버전, 제품 등록일)에서 정했고 시스템 출력을 베끼지 않았습니다. 지금 시스템이 틀려도 정답은 그대로 둡니다.
- `expected_path`에는 성분 ID, 규칙 ID, 조문 버전 ID를 적습니다. 보류·거절 문항은 비워 둡니다(초안이 없어 0점으로 잡히는 것을 피하려는 것입니다).
- 거절(REFUSED) 문항의 걸려야 할 레일(I1~I5)과 경고 문구는 형식에 칸이 없어 `ground_truth`에만 적었습니다.
- 제품 시작 문항은 연결이 승인된 12건(#85)만 씁니다. 연결을 읽는 작업이 끝나기 전에는 모두 보류로 나오는 것이 정상이며, 전후 비교의 기준선입니다.
