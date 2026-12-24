# 인계: 검색 에이전트 위험 신호 보강 (2026-12-24)

## 시작
```bash
git fetch origin
git switch fix/search-risk-signals
uv sync --locked
```

## 상태
- 브랜치 `fix/search-risk-signals`, `origin/main` `b90b665` 기준. PR은 만들지 않았다.
- 코드 커밋 `c295822` (`members/search/agent.py`, `tests/test_search_node.py`).
- `.vscode/settings.json` 커밋은 원래 PC의 편집기 설정을 옮긴 것이다. 패키지 관리자를 `pip`로 지정해 `uv`와 어긋나므로 PR 전에 빼는 것을 권한다.

## 고친 것
| 질문 유형 | 이전 `main` | 지금 |
|---|---|---|
| 해제 성분 + `제품 말고`, 뒤에 덧붙은 이름(`슬림번맥스`, `시부트라민은요?`) | `NOT_LISTED` | `HOLD` |
| `제품 말고`, `제품이 아니라`, `염산 ○○` | `BLOCKED` | `HOLD` |
| 해제 성분 + 해석이 뽑은 목록에 없는 제품명 | 버려짐 | 미확인으로 넘김 |

방식은 #205를 따른다: 위험 신호가 있을 때만 보류한다. 해제 성분만 질문 말로 끝나야 확정한다.

## 검증 (원래 PC, 네트워크 차단)
- `members/search` + `integration`: 867 통과, 2 건너뜀. `ruff check` 통과.
- 저장소 전체: 2012 통과, 12 실패, 20 건너뜀. `nemoguardrails`·`ragas` 미설치 등이며 수정 전 사본에도 있던 실패다. NeMo 시험 2개 파일(`test_nemo_llm_rail.py`, `test_nemo_output_rail.py`)은 수집이 안 돼 뺐다.
- 가짜 DB로 최종 판정까지 확인한 것은 위 표의 대표 6문장이다.

## 남은 일
1. 구현에 참여하지 않은 세션(Codex)의 검토. 대상은 `git diff origin/main...HEAD -- members/search`, 볼 것은 잘못된 확정(특히 `NOT_LISTED`), 새 과보류, 테스트 누락.
2. 원천 데이터와 Neo4j가 있는 환경에서 `uv run python -m eval.sweep_ingredients`.
3. PR 생성.

## 알려진 한계
- 해제 성분의 과보류: `라즈베리 케톤 든 제품 반입되나요? 궁금해요`, `… 함유 제품 문제 없이 살 수 있나요?`, `… 들어간 제품 직구하면 압수되나요?`.
- 해제 성분이 아니면 뒤에 덧붙은 다른 이름은 여전히 검사하지 않는다(`BLOCKED` 쪽이라 이번 범위에서 뺐다).
- 실제 원천 데이터, Aura, 실제 LLM, 화면은 확인하지 않았다.
- 옛 브랜치 `fix/search-dropped-ingredient`는 옛 `main` 기준이라 병합하지 않는다. 기록용이다.

## 제약
- `.env`는 열지 않는다. `shared/llm.py`가 저장소 `.env`에서 API 키를 읽으므로 테스트는 네트워크를 차단하고 돌린다.
- `shared/contracts` 변경은 3인 협의 대상이다. 원천 데이터(`shared/data/raw/`)와 `.env`는 git에 없다.
