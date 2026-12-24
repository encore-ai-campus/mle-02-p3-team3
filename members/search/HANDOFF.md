# 인계: 검색 에이전트 오확정 수정 (2026-12-24)

## 목표
`members/search`가 확정하면 안 되는 질문을 확정해 "차단 대상 아님(`NOT_LISTED`)" 같은 잘못된 답을 내지 않게 한다. 정상 질문의 과보류는 늘리지 않는다.

## 위치
- 저장소: `mle-02-p3-team3` (다른 PC에서는 `git fetch origin && git switch fix/search-dropped-ingredient`)
- 브랜치: `fix/search-dropped-ingredient` (`origin/main` `7123bf3` 기준, PR1~PR3는 커밋 `288fe71`, push함)
- 담당 범위: `members/search/` (오너 1)
- 계획과 가설 확인 기록: `members/search/PLAN.md`

## 작업 트리
| 파일 | 상태 |
|---|---|
| `members/search/agent.py`, `members/search/tests/test_search_node.py` | 커밋됨 (`288fe71`) |
| `members/search/PLAN.md`, `members/search/HANDOFF.md` | 이번 작업 문서. 브랜치에 커밋됨(PR을 만들기 전에 뺄지 결정) |
| `.vscode/settings.json`, `integration/README.md`, `integration/app.py`, `integration/trace_reader.py` | **원래 PC에만 있는 작업 전부터의 미커밋 변경. 이 브랜치에는 없다** |

## 끝난 것
| 항목 | 내용 |
|---|---|
| PR1 | 이름 앞에는 문장 첫머리·날짜·허용한 말만 둔다 (`하고`·`이나`로 성분이 사라지던 문제) |
| PR2 | `제품` 등의 뒤에는 허용한 질문 말만 이어진다. 해석의 `excluded` 성분은 확정하지 않는다 |
| PR3 | 규칙이 확정한 이름은 해석이 다시 뽑아도 미확인에 넣지 않는다. 후보에 없는 해석 제품명은 미확인으로 넘긴다 |
| 검토 반영 | Codex가 PR1·PR2에서 지적한 과보류 1건(`반입차단 대상에 해당하나요?` 유형) 재현 후 수정 |

PR은 작업 단위 이름이며 GitHub PR은 만들지 않았다.

## 검증
```bash
PYTHONDONTWRITEBYTECODE=1 unshare -rn .venv/bin/python -m pytest -p no:cacheprovider -q   # 1220 passed, 9 skipped
.venv/bin/ruff check --no-cache --extend-select BLE members/search                          # 통과
```
- `ruff format --check`는 두 파일 모두 `origin/main`에서도 실패하므로 적용하지 않았다.
- 골든셋 16/16(규칙), 16/16(가짜 LLM). 검토용 22문장 `BLOCKED` 7/7. 원본 데이터 없이 대조표·가짜 지정일·가짜 DB로 잰 값이다.
- 재현 스크립트는 원래 PC의 임시 폴더에만 있다. 주요 재현 문장은 `PLAN.md`와 `tests/test_search_node.py`에 있다.

## 남은 것 (순서대로)
1. **PR1~PR3 전체 재검토.** PR3와 검토 반영분은 검토받지 않았다. 구현에 참여하지 않은 세션에 `git diff origin/main -- members/search '*.py'`를 읽기 전용으로 맡긴다. 볼 것: 잘못된 확정, 변경 전(`origin/main`)과 달라져 새로 보류되는 입력, 해석(`included`·`excluded`·`products`) 처리, 테스트 누락.
2. 지적은 재현으로 확인한 뒤 실패 테스트를 먼저 쓰고 고친다.
3. PR 생성 (사용자 승인 필요). 커밋은 사용자 요청으로 재검토 전에 했다.
4. PR4: 괄호 붙은 이름(`대마`, `테스토스테론` 등)과 소비자 말투. 시작 전에 삼씨·파피씨드·곤약처럼 조건이 붙은 성분을 보류할지, 찾아서 R3로 안내할지 사용자에게 확인한다.

## 알려진 한계
- 허용한 말 목록에 없는 말투는 보류된다. 목록을 계속 늘리는 방식이 맞는지 정해지지 않았다.
- `suggest_names.py`, `chunk_law.py`, `load_chunks.py`, `eval.py`는 검토하지 않았다.
- 실제 차단 데이터(`shared/data/raw/block`, 이 PC에 없음), Aura, 실제 LLM, 화면은 확인하지 않았다.

## 새 PC에서 확인할 것
- `uv sync --locked`로 환경을 만든다.
- `.env`와 `shared/data/raw/`의 원천 데이터는 git에 없다. 필요하면 따로 옮긴다.

## 제약
- 커밋·push·PR 생성은 사용자 승인 후에만 한다.
- `.env`는 열지 않는다. 테스트는 네트워크를 차단하고 돌린다(`shared/llm.py`가 저장소 `.env`에서 API 키를 읽을 수 있다).
- `shared/contracts` 변경은 3인 협의 대상이다. `rm -rf`는 거부된다.
- 구현한 세션은 같은 변경의 독립 검토자가 될 수 없다.
