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
| 문서·PR·승인 댓글에 적는 연결 건수는 원천 CSV에서 센 값을 쓴다(손으로 세지 않는다) | `PEA` 10건이라 전달됐으나 #141 파일은 19건 (12/22), `-03`에도 9행이라는 #136 정정 | `members/verify/tools/link_counts.py`(`python -m members.verify.tools.link_counts ING-…`), `members/verify/tests/test_link_counts.py` | 코드 |
| 성분·제품·법령 검색의 순위는 Aura 벡터 인덱스 → 로컬 캐시 → 순서 유지(`graph` 기록) 순으로 얻고 실제로 쓴 방식을 기록한다 | 로컬 캐시(gitignore)가 없는 시연 PC에서 `hybrid` 요청이 조용히 `graph`로 기록됨 (#156, 12/22) | `members/search/tests/test_graph_query.py`, `members/search/tests/test_law_vector.py` | 시험 |
| 제품 근거의 승인 표기 문구는 `members/verify/tools/check_claims.py`의 `APPROVED_LINKS_LABEL` 한 곳에만 적는다 | 원천 값이 표기를 흉내 낼 수 있었음 (#131), 화면에서 AI 판정 연결까지 검수 승인으로 보임 (#226) | `tests/test_approval_label_owner.py` | 시험 |
| 지금 상태(PR 병합 여부, 코드의 현재 동작)를 말하기 전에 `git fetch` 후 `origin/main`과 PR 본문을 읽는다. 낡은 작업 폴더를 믿지 않는다 | 같은 세션에서 낡은 폴더로 4번 틀리게 말함(검색 도구 "빈 껍데기", #119 병합 여부, `search.md` 모순, R1·R2 RETRY); 12/22 같은 버그를 이미 #159가 고쳤는데 새로 고침 | **없음.** 판단 규칙이라 사람이 확인해야 함 | 문서 |

## 아직 집행하지 못하는 것
- 승인 연결을 글 속 표기로 주고받는 구조: 표기 문구의 주인만 하나로 묶었습니다. 없애려면 `shared/contracts/schemas.py`의 `Evidence`에 승인 연결 칸을 두어야 하고 3인 승인이 필요합니다.
- 문서 문장이 코드의 현재 동작과 맞는지(예: "Supervisor를 시연하지 않는다"): 경로가 있는지만 확인할 수 있고 문장의 사실은 검사하지 못합니다.
- `KNOWN_GAPS` 이유(원천 건수 등)의 사실성.
- 코드 모양(`ruff format --check`): CI는 `ruff check .`만 돌립니다(`.github/workflows/ci.yml`). 12/22 기준 추적 `.py` 162개 중 124개가 형식 검사를 통과하지 못하고, 줄 길이만 120으로 늘려도 104개가 남아 설정만으로는 풀리지 않습니다(`ruff format --check --no-cache $(git ls-files '*.py')`로 확인). 건드린 파일마다 전체가 다시 정리돼 PR끼리 충돌하므로 프리즈(12/23) 뒤에 한 번에 정리합니다. 그때까지는 바꾼 줄만 직접 확인합니다.
- 검토 결론을 작업 명세·원천과 대조했는지: #156의 S1 미대조, #132·#142 정정처럼 단정이 뒤늦게 고쳐진 사례가 있으나 코드로는 막지 못합니다. 리뷰 댓글에 읽은 것(`파일:줄`)과 읽지 않은 것을 나눠 적습니다.
- 시연 PC에서 실제 Aura 순위가 쓰이는지: 시험은 가짜 인덱스만 쓰므로 접속 정보가 있는 PC에서 사람이 근거 질문으로 `search_mode`가 `hybrid`로 기록되는지 확인해야 합니다(12/22에는 b1·b2·b6로 확인).
- Aura CONTAINS와 CSV 승인 연결이 실제로 같은지: 시험은 가짜 드라이버만 쓰므로 접속 정보가 있는 PC에서 `PRODUCT_LINKS_AURA_CHECK=1`로 한 번 돌려 로그의 "출처 확인"/"다릅니다"를 사람이 봐야 합니다(읽기 전용, 질문 원문 전송 없음). Aura 간선에는 검수 당시 원재료 문자열이 없어 Aura 값으로 연결을 교체하지 않습니다. `PRODUCT_LINKS_AURA=1`(기본 꺼짐)은 CSV 연결 중 Aura에도 있는 쌍만 쓰므로, 켠 PC에서는 로그의 사용 건수를 확인해야 합니다.
