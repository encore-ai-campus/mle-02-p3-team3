# 에이전트와 기여자를 위한 규칙표

이 저장소에서 같은 실수가 두 번 이상 나왔을 때, 사람이 다시 말하지 않아도 막히도록 **무엇이 막는지**를 한 줄씩 적습니다.
"집행" 칸이 없는 규칙은 아직 아무것도 막지 못하는 규칙이라 반복될 수 있습니다. 규칙을 더하거나 고칠 때는 집행 칸도 함께 채웁니다.
이 표의 파일 경로는 `tests/test_docs_paths.py`가 실제로 있는지 확인합니다.

| 규칙 | 증거(반복) | 집행 | 수준 |
|---|---|---|---|
| 계약(`shared/contracts/schemas.py`)에 칸을 열면 그 칸을 쓰는 코드도 함께 둔다 | `unconfirmed_ingredients`가 계약에만 있었음 (#69, #96) | `tests/test_contract_fields_used.py` | 시험 |
| 스택 PR에도 CI가 돈다 | `ci.yml`이 `main`만 봐서 #73 누락 (#81) | `.github/workflows/ci.yml`의 `branches: ["**"]` | 설정 |
| 검수 CSV(`docs/review/*link_review*.csv`)는 적재 목록 `LINKS`에 넣거나 `NOT_LOADED`에 이유와 함께 적는다 | `LINKS` 한 줄 추가가 #128·#141·#132에서 충돌로 오감 | `tests/shared/graph/test_links_registry.py` | 시험 |
| 문서가 가리키는 저장소 파일 경로는 실제로 있어야 한다 (`docs/sections`, `README.md`, 이 파일) | 낡은 문서 정정 반복 (#111, #119 리뷰) | `tests/test_docs_paths.py` | 시험 |
| 법령 공포일·시행일·부칙은 코드 상수로 한 곳에만 두고, 로컬 법제처 HTML과 대조한다 | 조문 시행일에 최신 개정일을 넣었던 실수 (README 이력 #32), 안내문 초안에 틀린 공포일 | `members/reasoning/tests/test_transition_note.py` | 시험 |
| `CITES`가 인용하는 조문은 과거 버전이 있거나 `KNOWN_GAPS`에 이유와 함께 적는다 | 과거 기준일 질문이 현행뿐인 조문 때문에 R4로 보류됨 (`members/verify/DEVLOG.md` 2단계, 6건) | `tests/shared/graph/test_law_coverage.py` | 시험 |
| manifest의 과거 버전은 조문별로 시작일 순으로 이어지고 현재 버전 시행일에서 끝나야 한다. 어긋나면 적재를 멈춘다 | Aura에만 있는 과거 버전이 DB를 새로 적재하면 빠짐 | `shared/graph/law.py`의 `_past_versions`, `tests/shared/graph/test_law_past_versions.py` | 코드 |
| Aura에 쓰는 스크립트는 `--write`와 접속 호스트 확인(`--confirm-host`) 없이는 쓰지 않는다 | 적재 승인과 대상 불일치 위험 (12/19, 12/20) | `shared/graph/run_load.py`, `shared/graph/load_contains.py` | 코드 |
| `main`에는 PR로만 올린다 | PR 없이 올라간 커밋 (#71, `0f8b550`) | **없음.** 저장소 규칙 세트 `protect-main`이 `disabled`이고 대상 브랜치가 비어 있음. 관리자가 켜야 함 | 미집행 |
| 지금 상태(PR 병합 여부, 코드의 현재 동작)를 말하기 전에 `git fetch` 후 `origin/main`과 PR 본문을 읽는다. 낡은 작업 폴더를 믿지 않는다 | 같은 세션에서 낡은 폴더로 4번 틀리게 말함(검색 도구 "빈 껍데기", #119 병합 여부, `search.md` 모순, R1·R2 RETRY) | **없음.** 판단 규칙이라 사람이 확인해야 함 | 문서 |

## 아직 집행하지 못하는 것
- `main` 직접 푸시: GitHub 규칙 세트를 켜야 합니다(관리자 권한). 문서만 올리는 커밋도 막히므로 팀이 먼저 정합니다.
- 문서 문장이 코드의 현재 동작과 맞는지(예: "Supervisor를 시연하지 않는다"): 경로가 있는지만 확인할 수 있고 문장의 사실은 검사하지 못합니다.
- `KNOWN_GAPS` 이유(원천 건수 등)의 사실성.
