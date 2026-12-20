# C-8 · C-9 · C-10 결정 선택지

[Integration Board §2](../INTEGRATION_BOARD.md#2-미해결-충돌-및-의사결정인수-대기-항목)의 C-8, C-9, C-10을 사용자가 결정할 수 있도록 사실과 선택지를 정리한다.

- **결정 (2026-12-20):** 사용자가 C-8 **8-A**, C-9 **9-B·M-2**, C-10 **10-A·S-1**을 골랐다. 결정 기록은 [Decision Register D9~D11](../DECISION_REGISTER.md#3-d1d11-공식-의사결정-대장)이다. 아래 본문은 결정 전 선택지 정리로 그대로 둔다.
- **상태 (결정 전 작성 당시):** 세 항목 모두 `PROPOSED`. 이 문서는 어떤 항목도 `DECIDED`로 기록하지 않는다. 추천은 작성자 의견이며 결정이 아니다.
- **기준:** `origin/main` `450de414f7061523e889f736d44ce13ccbdd974c` (PR #16, 2026-12-20). 출처 표기 `파일:행`은 별도 표시가 없으면 이 SHA 기준이다.
- **바꾸지 않는 것:** 제품 코드, Gate, Decision Register·Roadmap·PRD·MERGE_ORDER의 기존 결정 문구. Worker 실행 없음.
- **확인 방법:** 저장소 파일, `git log --first-parent 41a50d6b..450de414`, GitHub API `commits/{sha}/pulls`(연결 PR 조회). 저장소나 원격 참조에서 확인하지 못한 것은 "확인 못 함"으로 적었다.

---

## C-8 — 감독 모드 루프의 실제 전송 vs `Worker Dispatch Gate CLOSED`

**질문:** 감독 모드 루프 게이트를 Worker Dispatch Gate와 별개 경로로 공식화할까? Step 0 4-A/4-C 판정을 실제 전송 기록(Claude M1-9, Codex M2 1차)으로 갱신할까? 아니면 루프의 실제 전송을 멈출까?

### 사실

| # | 내용 | 출처 |
|---|---|---|
| F8-1 | 상시 안전 경계는 `Worker Dispatch Gate: CLOSED (preflight·WorkDispatcher 경로)`이다. Board는 감독 모드 루프의 실제 전송과 이 경계의 관계가 결정되지 않았다고 적는다 | `docs/INTEGRATION_BOARD.md:8`, `:53`, `:68` |
| F8-2 | Roadmap은 Step 0을 Stage C 선행 Gate(`BLOCKED`)로 둔다. Stage C 안전 경계 문구는 "`Worker Dispatch Gate`가 `CLOSED`인 상태에서는 실제 Worker 실행을 절대 허용하지 않는다"이다. Stage A 종료 조건 7은 "`Worker Dispatch Gate CLOSED` … 유지"다 | `docs/ROADMAP.md:14`, `:69`, `:48` |
| F8-3 | PRD §07 판정은 4-A `CONDITIONAL`(구독 인증·구독 외 과금 배제 미확인), 4-B `PARTIAL`, 4-C "보류"다. 같은 절에 "제품의 실제 Worker 호출은 승인되지 않았다 … 제품 빌드에는 여전히 전송 경로가 없다"고 적혀 있다 | `docs/PRD.md:172`–`174`, `:179` |
| F8-4 | 현재 `main` 코드에는 전송 경로가 있다. `loop/gate.py` 머리말은 이 모드가 "`worker-start`를 보낼 수 있는 유일한 경로"이고 그 밖(`WorkDispatcher`, `preflight`)에서는 게이트가 닫혀 있다고 적는다. F8-3의 "전송 경로가 없다"는 문장은 현재 코드와 맞지 않는다 | `src/orca_orchestrator/loop/gate.py:1`–`21` |
| F8-5 | 비감독 경로는 코드에서 닫혀 있다. `DispatchPolicy.real_dispatch_enabled` 기본값은 `False`이고 `WorkDispatcher.dispatch`는 `RuntimeError("real Worker dispatch is not implemented")`를 던진다 | `src/orca_orchestrator/orca/dispatch.py:115`, `:222`–`223`, `:315` |
| F8-6 | 루프는 기존 `DispatchGuard`를 다시 쓰되 자체 정책을 만든다. `real_dispatch_enabled=True`로 두고, Provider별 `confirm-billing` 기록이 완전하면 `experiment_4a_status="PASSED"`로 넘긴다. 즉 **사람의 과금 확인 기록이 Guard 안에서 4-A `PASSED` 자리를 대신한다**. Guard 사유 중 `WORKER_DISPATCH_CONTRACT_UNVERIFIED` 하나는 루프가 대체한다고 명시돼 있다 | `src/orca_orchestrator/loop/gate.py:51`, `:223`–`229`, `:236`–`238` |
| F8-7 | 루프 게이트 조건: 과금 확인 기록, 허용 목록 worktree 안 실행, 승인된 세션과 상한, 기존 `DispatchGuard` 조건(바인딩·Runtime·버전·API 키 없음·구독 인증·자동 재시도 없음·사용량 대기 없음), 깨끗한 작업 트리. 시험은 `tests/test_loop.py` GateTest. `gate.py` 머리말은 "Nothing here can observe billing"이라고 적는다 | `docs/loop-m1.md:171`–`181`, `src/orca_orchestrator/loop/gate.py:5`–`8` |
| F8-8 | 실제 전송 기록 ①: M1-9, 2026-12-14, Windows, Orca 1.4.283, Claude Worker. `unit-tests` 625 통과, `approval_pending`(HEAD `b218a1a`), 사람의 프롬프트 중계 0회 | `docs/loop-m1.md:210`–`216` |
| F8-9 | 실제 전송 기록 ②: M2 1차(M2-1-1 Claude, M2-C-1 Codex). 2026-12-14 `main` `1951e39`에 통합, Windows 656 통과, "Codex 첫 실사용 중계 0회" | `docs/loop-m2.md:5`–`8`, `:91` |
| F8-10 | M2 2차(M2-2-1 Claude, M2-3-1 Codex)는 계획과 `main` 병합(`b5a6f28c`, `ec25c5c1`)은 있다. 실제 루프 실행 기록 문서는 확인 못 함 | `docs/loop-m2.md:93`–`100` |
| F8-11 | `loop-m1.md`의 "아직 확인하지 않은 것"에는 Codex Worker가 아직 실행되지 않았다는 문장이 남아 있다. F8-9와 맞지 않는다 | `docs/loop-m1.md:218`–`221` |
| F8-12 | MVP 인수 절차는 "이 문서가 로드맵과 통합 보드의 Gate 판정을 바꾸지 않는다"고 하고, 실제 인수(M6, 두 Provider)는 이번 세션에서 실행하지 않았다고 적는다 | `docs/mvp-acceptance.md:3`, `:37` |
| F8-13 | Decision Register에는 감독 모드 루프나 그 게이트에 대한 항목이 없다("감독" 0건). D7은 `NFR-01`과 `Worker Dispatch Gate CLOSED` 유지, 자동 API/Credit fallback 금지를 정한다 | `docs/DECISION_REGISTER.md:151`–`155` |
| F8-14 | PRD §07은 다음 실제 호출의 조건으로 4-A 통과, 해당 실행의 별도 사용자 승인, 측정 격리를 든다 | `docs/PRD.md:179` |

### 선택지

#### 선택지 8-A. 별개 경로로 공식화하고, Step 0 판정은 그대로 두고 관측만 덧붙임
- **바뀌는 것:**
  - **Decision Register:** 새 D 항목 "감독 모드 루프 게이트"를 둔다.
    - 범위: 사람이 세션을 승인한 `loop start`/`run`, 허용 목록 worktree, Provider별 과금 확인 기록, 세션 상한, 기존 Guard 조건.
    - `Worker Dispatch Gate CLOSED`는 `preflight`·`WorkDispatcher`(비감독) 경로를 뜻한다고 명시한다.
    - F8-6의 `experiment_4a_status="PASSED"` 대입은 루프 범위의 자기 확인 대체이며 Step 0 4-A PASS가 아니라고 명시한다.
  - **PRD §07:** 판정 표는 그대로 둔다(4-A `CONDITIONAL`, 4-B `PARTIAL`, 4-C 보류). "감독 모드 관측" 행을 더해 M1-9와 M2 1차를 적는다. F8-3의 "전송 경로가 없다" 문장은 사실 정정한다.
  - **Roadmap:** `:69`의 Stage C 안전 경계 문구와 Stage A 종료 조건 7에 "감독 모드 게이트 밖에서는"을 덧붙인다(문구 개정).
  - **Board:** C-8을 해소로 바꾸고 `:8` 문구를 갱신한다.
  - **MERGE_ORDER:** 변경 없음.
- **안전 경계·Stage A 영향:**
  - 비감독 경로의 닫힘(F8-5)은 그대로다.
  - 루프 전송은 "사람이 세션마다 승인한 실행"으로 경계가 문서화된다.
  - 과금 배제는 여전히 사람의 진술이다(F8-7). 이 한계를 D 항목에 적어야 한다.
  - Stage A 종료 조건 7은 "Gate CLOSED"를 비감독 경로로 해석해 판정하게 된다.
- **되돌리기:** 쉽다. 문서 결정이고 코드는 이미 이 구조다. 나중에 8-C로 바꾸려면 D 항목을 개정하고 전송을 멈추면 된다.

#### 선택지 8-B. 별개 경로로 공식화하고, Step 0 판정을 실제 전송 기록으로 갱신
- **바뀌는 것:** 8-A의 D 항목에 더해 PRD §07 판정 표를 바꾼다.
  - 4-C: 보류 → `PARTIAL`(Codex 실제 전송·종료 관측, 구독 인증·과금은 사람 진술).
  - 4-B: 근거에 M1-9를 추가한다.
  - 4-A: 이 갱신만으로 PASS가 되지는 않는다. F8-3의 미확인 항목(구독 외 과금 배제)은 루프 기록으로도 관측되지 않기 때문이다(F8-7).
  - 4-A를 "감독 모드 한정 PASS"로 올리는 하위 안도 있지만, 사람의 진술을 Gate 근거로 승격하는 것이라 아래 위험이 커진다.
  - Roadmap `:14` Step 0 상태, Board Step 0 행이 같이 바뀐다.
- **안전 경계·Stage A 영향:**
  - Step 0은 Stage C 선행 Gate라서 판정 갱신이 Stage C 착수 조건을 앞당긴다.
  - M1-9와 M2 1차에는 F8-14의 "측정 격리"와 사용량 변화 측정 기록이 없다(루프 문서에서 확인 못 함). Step 0 측정 기준(`INCONCLUSIVE`/`CONTAMINATED` 구분)과 같은 근거인지 따로 확인해야 한다.
  - Stage A 종료 조건에는 직접 영향이 없다.
- **되돌리기:** 중간. 판정 표를 다시 낮추는 것은 문서 수정이다. 하지만 그 사이에 이 판정을 근거로 Stage C 작업이 승인되면 되돌릴 범위가 커진다.

#### 선택지 8-C. 루프의 실제 전송을 멈춤
- **바뀌는 것:**
  - **Decision Register:** "감독 모드 루프 실제 전송 중지(4-A PASS와 별도 결정 전까지)" 항목을 둔다.
  - **Board:** 루프 MVP 행에 "실제 전송 중지" 상태를 적는다.
  - **M6:** 실제 인수(`mvp-acceptance.md`)는 `BLOCKED`가 된다.
  - **코드:** 그대로 두면 정책상 중지(사람이 실행하지 않음)다. 코드로 막으려면(`real_dispatch_enabled=True` 제거 등) 별도 승인을 받는 제품 코드 변경이다.
  - **Roadmap·MERGE_ORDER:** 변경 없음.
- **안전 경계·Stage A 영향:**
  - 기존 문구 "`Worker Dispatch Gate CLOSED`"가 글자 그대로 다시 맞는다.
  - 이미 있었던 전송(F8-8, F8-9)은 사라지지 않는다. 그 기록을 어떻게 남길지는 따로 적어야 한다.
  - 루프의 Dogfooding 가치(중계 0회)를 Stage A 실사용 검증에 쓸 수 없게 된다.
- **되돌리기:** 정책상 중지는 쉽다(재개 결정만). 코드로 막으면 되돌리는 데 다시 제품 변경과 회귀가 필요하다.

### 추천: 8-A
- 코드는 이미 두 경로를 나눠 두었다(F8-5, F8-6). 문서가 그 사실을 정식으로 적지 않은 것이 충돌의 실체다.
- 4-A의 미확인 항목(구독 외 과금 배제)은 루프 기록으로 관측되지 않는다(F8-7). 그러니 Step 0 판정을 올리면(8-B) Gate 정의가 약해진다.
- 이미 일어난 전송은 멈춰도(8-C) 되돌릴 수 없다. 앞으로의 전송은 세션 승인·상한·Provider별 과금 확인으로 이미 사람이 매번 승인한다.
- 8-A를 고를 경우, D 항목에 "루프 안의 `PASSED` 대입은 4-A PASS가 아니다"와 "과금 배제는 사람 진술"을 함께 적는 것을 권한다.

---

## C-9 — PR 없는 `main` 반영과 통합 순서 변경

**질문:** PR 없이 `main`에 들어간 것(0A·0B 직접 push, `b6508c83`, `1951e39d`, `b5a6f28c`, `ec25c5c1`, `582d1edd`)을 어떤 방식으로 사후 승인할까? D6가 X1-A 인수보다 먼저 통합된 것을 반영해 MERGE_ORDER를 어디까지 다시 쓸까?

### 사실

`git log --first-parent 41a50d6b..450de414` 중 연결된 PR이 없는 커밋(GitHub API `commits/{sha}/pulls` 결과가 빈 목록):

| `main` 커밋 | 날짜 | 부모 (첫째 · 병합 대상) | 커미터 이름 | 내용 |
|---|---|---|---|---|
| `ba77961d` | 2026-12-12 | `41a50d6b` | edgar-1019 | 0A 문서 정합화 (fast-forward) |
| `76b4b5f6` | 2026-12-12 | `ba77961d` · `8489f75d` | edgar-1019 | 0B `YARD-01 R2` 병합 |
| `02e8dd00` | 2026-12-12 | `76b4b5f6` | edgar-1019 | 0A·0B 순서 기록 |
| `34024ef2` | 2026-12-14 | `bc5b8e64` · `b218a1a` | edgar-1019 | `loop/m1-9` 병합 (M1-9 실사용 결과) |
| `b6508c83` | 2026-12-14 | `f0a1eb83` · `f6d2d89` | edgar-1019 | `loop/m2-1` Plan Bootstrap 통합 (M2-1, `d46479a7` 포함) |
| `1951e39d` | 2026-12-14 | `b6508c83` · `4ad4f97` | edgar-1019 | `loop/m2-codex` `loop check-plan` (M2-C-1) |
| `b5a6f28c` | 2026-12-15 | `9e925c9d` · `ed49b8c` | Claude | M2-2-1 D6 allowlist 연결 (`861d3bd`에서 `6173b24` 병합 포함) |
| `ec25c5c1` | 2026-12-15 | `b5a6f28c` · `1cb4326` | Claude | M2-3-1 X1-A 수용 시험 목록 |
| `582d1edd` | 2026-12-15 | `ec25c5c1` · `6562df4` | Claude | M3-1-1 SQLite store 골격 |

| # | 내용 | 출처 |
|---|---|---|
| F9-1 | 위 9개 외의 `main` first-parent 커밋은 모두 PR #5–#16 병합이다 | `git log --first-parent`, `gh pr list` |
| F9-2 | **`34024ef2`(M1-9 병합)도 PR 없는 직접 병합이다.** Board §0에는 "직접"으로 표시돼 있지만 C-9 목록과 이번 질문의 목록에는 빠져 있다 | `docs/INTEGRATION_BOARD.md:21`, `:69` |
| F9-3 | `b5a6f28c`·`ec25c5c1`·`582d1edd`의 커미터 이름은 `Claude`다. 에이전트 세션이 `main`에 직접 병합한 것으로 보인다. 사용자가 병합을 지시했는지는 저장소에서 확인 못 함 | `git log --format=%cn` |
| F9-4 | 2026-12-12 승인된 순서 변경은 "0A·0B의 로컬 누적과 검증에 한정"하며 `main` 병합은 별도 승인 대상이다. Decision Register 변경 이력에도 "main 병합·Push 미승인"이라고 적혀 있다 | `docs/integration/preflight/MERGE_ORDER.md:3`, `docs/DECISION_REGISTER.md:185`, `docs/ROADMAP.md:81` |
| F9-5 | MERGE_ORDER 2C는 "D6 통합: X1-A 안전성 인수 후 … C-3 해결 및 별도 승인 후 통합"이다. 실제로는 `b5a6f28c`에서 X1-A(Train `HOLD`)와 C-3 해소 전에 통합됐다 | `docs/integration/preflight/MERGE_ORDER.md:13`, `docs/INTEGRATION_BOARD.md:43`, `:63` |
| F9-6 | MERGE_ORDER는 Plan Bootstrap 독립 인수를 병렬로 할 수 있다고 하고, 통합은 별도 승인 대상으로 둔다. Plan Bootstrap은 `b6508c83`으로 들어갔다. macOS 인수 PASS(`a9d0484`)는 있지만 Windows W4 결과와 Linux는 저장소에 없다 | `docs/integration/preflight/MERGE_ORDER.md:18`, `docs/INTEGRATION_BOARD.md:48` |
| F9-7 | Decision Register §1의 `INTEGRATED` 정의는 "누적 조합 회귀 및 사용자 병합 승인을 거쳐 `main`에 통합됨"이다. Board는 위 항목들을 `INTEGRATED`로 표기하지만, 사용자 병합 승인 기록은 저장소에서 확인 못 함 | `docs/DECISION_REGISTER.md:24`, `docs/INTEGRATION_BOARD.md:34`–`52` |
| F9-8 | 병합 전 회귀 기록: Plan Bootstrap 병합본 Linux 647 통과(62 스킵), D6 병합본 Linux 686 통과(64 스킵, 작성자 사전 확인), 1차 Windows 656 통과 | `docs/loop-m2.md:10`, `:91`, `:98` |
| F9-9 | 이후 기능은 D6 위에 쌓였다. M2-2-1이 루프 `start --checks`에 D6 allowlist를 연결했고, MVP 인수 FR-06이 `test_multi_check_d6`·`test_loop_checks`를 근거로 쓴다 | `docs/loop-m1.md:112`–`156`, `docs/mvp-acceptance.md:16` |
| F9-10 | MERGE_ORDER 1(X1-A), 2A(Studio R4), 2B(Graph), 3, 4는 아직 `main`에 해당 통합이 없다. 5(EX1)는 C-10에 달려 있다 | `docs/integration/preflight/MERGE_ORDER.md:10`–`16`, `docs/INTEGRATION_BOARD.md:39`–`50` |

### 사후 승인 방식

#### 선택지 9-A. 한 번에 일괄 사후 승인
- **바뀌는 것:**
  - **Decision Register:** 새 D 항목 1개에 9개 커밋(F9-2 포함)의 SHA·내용·당시 회귀 근거를 표로 적고 "사용자 사후 승인(날짜)"을 기록한다. 앞으로 `main` 반영은 PR로만 한다는 운영 규칙을 함께 둘 수 있다.
  - **Board:** `INTEGRATED` 표기를 유지하고 C-5·C-9를 해소로 바꾼다.
  - **Roadmap:** `:82`의 "현황(기록만)" 문단을 결정으로 바꾼다.
- **안전 경계·Stage A 영향:**
  - D6의 미충족 조건(C-3 공개 계약, `REAPPROVE`, POSIX, 독립 검수)은 승인 문장 하나로 덮이기 쉽다.
  - Stage A 종료 조건 2(D6 안전 입증)는 그대로 남지만, Board에서 D6가 "끝난 것"으로 읽힐 위험이 있다.
- **되돌리기:** 문서는 쉽다. 승인 범위가 넓어 나중에 일부만 철회하기는 어렵다.

#### 선택지 9-B. 묶음별 사후 승인, 남은 인수 조건은 그대로 둠
- **바뀌는 것:**
  - **Decision Register:** 묶음마다 승인 문장과 남은 조건을 적는다. 묶음은 다음과 같다.
    - 0A·0B(`ba77961d`·`76b4b5f6`·`02e8dd00`)
    - 루프 M1-9(`34024ef2`)
    - Plan Bootstrap(`b6508c83`)
    - M2-C-1(`1951e39d`)
    - D6(`b5a6f28c`)
    - X1-A 시험 목록(`ec25c5c1`)
    - M3-1-1(`582d1edd`)
  - **표준 상태 표기:** §1의 10단계를 바꾸지 않는다. 예를 들어 D6는 "`INTEGRATED`(사후 승인) · 인수 조건 미충족: C-3, `REAPPROVE`, POSIX, 독립 검수"처럼 표기한다.
  - **Board:** 각 행의 "미검증/차단 사유" 열을 이 조건으로 맞춘다. C-9를 해소하고 남은 조건은 기존 C-3 등으로 넘긴다.
- **안전 경계·Stage A 영향:**
  - 통합 사실은 인정하되 Stage A 종료 조건 2(D6)와 3(Plan Bootstrap)을 판정할 근거가 남는다.
  - F9-3(에이전트 커미터) 묶음은 "누가 병합을 승인했는가"를 사용자가 명시하게 된다.
- **되돌리기:** 쉽다. 묶음 단위로 승인을 철회하거나 조건을 바꿀 수 있다.

#### 선택지 9-C. 승인하지 않고 조건 미충족분을 되돌림
- **바뀌는 것:**
  - D6(`b5a6f28c`) 등 조건 미충족 통합을 revert PR로 뺀다.
  - D6를 빼면 그 위에 쌓인 M2-2-1 루프 연결, FR-06 근거, M3 이후 코드가 영향을 받는다(F9-9). 되돌림 범위를 따로 조사하고 회귀해야 한다.
  - MERGE_ORDER는 원래 순서를 유지한다.
- **안전 경계·Stage A 영향:**
  - MERGE_ORDER와 Stage A 종료 조건 1의 "Preflight 순서"가 글자 그대로 다시 맞는다.
  - 루프 MVP의 검증 기능이 줄어든다.
- **되돌리기:** 어렵다. 제품 코드 변경이고, 다시 넣으려면 같은 통합을 다시 해야 한다.

### MERGE_ORDER 다시 쓰는 범위

#### 범위 M-1. 최소: 현황 절만 추가
맨 위에 "현재 `main` 반영 현황" 표(0A·0B·Plan Bootstrap·D6·루프 M1–M6-1, SHA 포함)를 넣는다. 1~5단계 본문은 그대로 둔다. 2C는 이미 일어난 일과 문구가 어긋난 채 남는다.

#### 범위 M-2. 전제가 바뀐 행만 고쳐 씀
- 머리말(`:3`)을 현재 `main` 기준으로 고친다.
- 0A·0B 행에 `main` 반영 SHA와 사후 승인을 적는다.
- 2C를 "D6 통합"에서 "D6 사후 인수: C-3 공개 계약 확인, `REAPPROVE`·프로세스 귀속·POSIX·독립 검수"로 바꾼다.
- Plan Bootstrap·루프 MVP 행을 "반영됨 · 사후 인수 대상"으로 추가한다.
- 1(X1-A), 2A, 2B, 3, 4는 그대로 둔다. 5(EX1)는 C-10 결정에 맞춘다.

#### 범위 M-3. 현재 `main` 기준으로 전면 재작성
0단계를 `450de414`로 다시 고정하고 단계 전체를 다시 짠다. 예를 들어 X1-A와 루프 M3-3 SQLite 이관의 관계(C-1)와 루프 CLI를 3단계 조합 대상에 넣는다. 범위가 넓어 C-1·C-10 결정을 먼저 내려야 한다.

### 추천: 9-B와 M-2
- 통합 사실(F9-1~F9-3)은 이미 일어났다. 되돌리면(9-C) D6 위에 쌓인 기능(F9-9) 때문에 비용이 크다.
- 일괄 승인(9-A)은 D6 조건 미충족(F9-5)과 `INTEGRATED` 정의(F9-7)를 흐린다.
- 묶음별 승인은 F9-3처럼 승인 주체가 불분명한 병합을 사용자가 하나씩 확인하게 한다.
- MERGE_ORDER는 실제와 어긋난 행(0A·0B·2C)만 고치는 것이 C-1·C-10 결정 전에 할 수 있는 최대 범위다.
- **Stage A 종료 조건 1 반영:** 9-B를 고를 경우, D6가 순서를 벗어난 것은 사후 승인으로 받아들이고 조건 1을 남은 후보(X1-A·Studio R4·Graph G2-R3)의 순서로 판정한다는 문장을 D 항목에 함께 넣는 것을 권한다.

---

## C-10 — 루프 SQLite store(M3)·다중 Provider(M4-3)·교차 리뷰(M5) vs Roadmap Stage B/C

**질문:** 루프 SQLite store(M3)는 EX1을 대체하나, EX1보다 앞서는 단계인가, 아니면 별도 임시 저장소인가? M4-3 다중 Provider와 M5 교차 리뷰는 어느 Stage에 두나?

### 사실

| # | 내용 | 출처 |
|---|---|---|
| F10-1 | Roadmap Stage B 필수 범위는 `EX0` 독립 인수, `EX1` 단일 SQLite 권위 실행 저장소, `E1` Evidence Ledger 등이다. 선행 조건은 `EX0` 독립 인수 PASS, `EX1` 착수·이관 승인이며 "선행 조건 없는 구현 착수 금지"다. 루프 MVP의 Stage 매핑은 "미결정"이다 | `docs/ROADMAP.md:50`–`59`, `:22`–`23` |
| F10-2 | Roadmap Stage C 필수 범위에 "Multi-Provider Runtime 연동(Claude · Codex · Gemini+)"과 Step 0 통과 후 Multi-Agent 실행(`X1-B`)이 있다 | `docs/ROADMAP.md:64`–`66` |
| F10-3 | D5: "기존 JSON 임시 계층에 EX1 전체 책임을 선행 구현하지 않는다. … EX1 구현 착수는 별도 승인 전 금지." 이 문구는 JSON 계층을 말한다. 루프의 SQLite store가 여기에 포함되는지는 적혀 있지 않다 | `docs/DECISION_REGISTER.md:125`–`131` |
| F10-4 | Decision Register §2: 향후 `Stage B`의 `EX1` 단일 SQLite 권위 저장소와 읽기 Projection으로 통합하는 방향(`ADR-001`, `CR-001`) | `docs/DECISION_REGISTER.md:51` |
| F10-5 | MERGE_ORDER 5: 미래 EX1은 EX0 최종 SHA와 검수, EX1 구현 승인, migration 승인을 별도로 받는다. "기존 JSON/DB 이중 writer 금지", reader 호환성 → 비권위 staging → 단일 writer 전환 순서 | `docs/integration/preflight/MERGE_ORDER.md:16` |
| F10-6 | 루프 store: 표준 `sqlite3`, 스키마 버전 3, 테이블에 `runs`·`run_events`·`usage_observations`·`reviews`·`approvals`·`evidence`·`command_receipts`(멱등 receipt) 등이 있다. 단일 writer 잠금, WAL | `docs/store.md:1`–`80` |
| F10-7 | WAL은 `design/core-reliability` `STORAGE.md`의 `journal_mode=DELETE` 권고와 다르게 "MVP_PLAN M3-1"에 따라 정했다. `docs/MVP_PLAN.md`는 이 저장소의 어떤 커밋에도 없다(`git log --all -- docs/MVP_PLAN.md` 결과 없음) | `docs/store.md:59`, `docs/loop-m1.md:5` |
| F10-8 | 루프는 JSON 상태 폴더를 한 트랜잭션으로 가져온다. 이관에 성공하면 루프 상태는 `store.db`에 두고, 실패하면 `loop-state.json`을 계속 쓴다. 원본 JSON은 읽기만 한다 | `docs/store.md:5`, `:210`–`223` |
| F10-9 | 계획·결과·실행 기록은 여전히 외부 JSON 파일이다. DB 트랜잭션으로 묶이는 것은 루프 상태와 run·리뷰 갱신뿐이다 | `docs/mvp-acceptance.md:136` |
| F10-10 | `src/` 안에서 store를 import하는 모듈은 `loop/` 아래(`engine`, `usage`, `worktree`, `__main__`, `state`)뿐이다. `verify`·`flow`·`review`·TUI·Graph는 store를 읽지 않는다 | `grep` (`src/orca_orchestrator`) |
| F10-11 | EX1-P0(`717306ea`, private 설계 브랜치)는 `41a50d6b` 기준으로 작성됐다. JSON → Core 전환을 Inventory → Import(DB는 staging 전용) → 비교·격리 → Core 단독 운영으로 설계한다. "활성화 후 옛 JSON writer 즉시 재개 금지", 인수 조건 "writer 두 개 동시 활성 0" 등이 있다. 머리말은 "IMPLEMENTATION NOT AUTHORIZED"다 | `717306ea:docs/core-reliability/ex1-preparation/HANDOFF.md:3`, `…/MIGRATION_AND_CUTOVER.md:5`–`19` |
| F10-12 | EX0-R1(`9b02eade`)은 Windows 로컬 전용이다. 이 체크아웃에 객체가 없다. Board 상태는 `BLOCKED`(Gate H FAIL) | `docs/INTEGRATION_BOARD.md:49` |
| F10-13 | 루프 M3-3은 X1-A 시험 59개를 SQLite 수용 기준으로 옮겼다(`tests/test_store_x1a.py`). X1-A JSON 트랙을 계속할지는 C-1에서 사용자 결정 대상이다 | `docs/INTEGRATION_BOARD.md:39`–`40`, `:61` |
| F10-14 | M4-3: `--providers` 목록 순서로 배정, Provider별 같은 로컬 별칭, 단일 writer로 순차 배정, 병렬 실행 미지원. M5: `--providers` 세션의 교차 리뷰, 모델 ID는 Worker 자기 보고이며 사람이 `--models-checked`로 확인 | `docs/mvp-progress.md:11`–`12`, `docs/mvp-acceptance.md:20`, `:135` |
| F10-15 | Decision Register §2는 "불변 이력 원장(`E1`) 및 독립 교차 리뷰는 `Stage B/C`"라고 적는다 | `docs/DECISION_REGISTER.md:49` |

### store의 위치

#### 선택지 10-A. 루프 전용 별도 임시 저장소 (EX1과 무관, 비권위)
- **바뀌는 것:**
  - **Decision Register:** 새 D 항목을 둔다. 루프 store는 감독 모드 루프의 운영 상태 저장소이며 제품 기록(계획·결과·실행 기록·`approval@1`)의 권위가 아니다. 공개 계약도 아니고 `verify`·`flow`·`review`·TUI·Graph 소비자를 새로 두지 않는다. EX1이 생기면 JSON과 같은 이관 원천의 하나로 취급한다.
  - **Roadmap:** 루프 MVP 행 매핑을 "Stage A 보조 도구(Dogfooding)"로 정한다. Stage B는 그대로다.
  - **MERGE_ORDER:** 5 본문 유지, "루프 store는 EX1 이관 원천" 한 줄을 추가한다.
  - **Board:** C-10을 해소하고, EX0·EX1 행의 "루프 store와의 관계 미결정"을 정리한다.
- **안전 경계·Stage A 영향:**
  - EX0 Gate H와 Stage B 선행 조건이 그대로다.
  - 제품 기록의 writer가 바뀌지 않아 F10-5의 이중 writer 문제가 생기지 않는다.
  - 대신 SQLite 설계가 두 갈래(WAL vs DELETE, 스키마)가 된다. EX1에서 정리해야 할 차이로 남는다.
  - Stage A 종료 조건에는 영향이 없다.
- **되돌리기:** 쉽다. 문서 결정이며 소비자를 늘리지 않는 한 나중에 10-B로 바꿀 수 있다.

#### 선택지 10-B. EX1보다 앞서는 단계 (EX1의 첫 증분)
- **바뀌는 것:**
  - **Decision Register:** D5에 "루프 store를 EX1 첫 증분으로 인정"을 추가한다. 이는 D5가 별도 승인 대상으로 둔 EX1 구현 착수를 사후 승인하는 것이다.
  - **EX1-P0:** `717306ea`를 루프 store 기준으로 다시 맞춰야 한다.
  - **Roadmap:** Stage B 선행 조건 문구("`EX0` 독립 인수 PASS")와 실제 순서가 어긋나므로 Stage B 절을 개정한다.
  - **MERGE_ORDER:** 5를 다시 쓴다.
- **안전 경계·Stage A 영향:**
  - EX0 독립 인수 PASS 전에 EX1 구현이 시작된 것으로 기록된다. Gate H FAIL(F10-12) 상태에서 Stage B 착수를 인정하는 셈이다.
  - EX1-P0의 staging → 단일 writer 전환 절차(F10-11)를 루프 store에 적용할지 정해야 한다.
- **되돌리기:** 중간~어려움. 다른 구성 요소가 이 store를 권위로 쓰기 시작하면 되돌리기 어렵다.

#### 선택지 10-C. EX1을 대체
- **바뀌는 것:**
  - **Decision Register:** 루프 store를 단일 SQLite 권위 저장소로 지정한다. D5, §2 저장소 경계, CR-001/ADR-001 참조를 개정한다.
  - **EX0·EX1:** EX0-R1과 EX1-P0는 중단하거나 루프 store의 검증 자료로 바꾼다.
  - **Roadmap:** Stage B 범위를 다시 쓴다.
  - **MERGE_ORDER:** 5를 삭제하거나 대체한다.
  - **코드:** 이후 `verify`·`flow`·`review`를 store로 옮기는 작업이 생긴다(제품 코드 변경, 별도 승인).
- **안전 경계·Stage A 영향:**
  - Gate H와 EX0 Mutation 검증을 거치지 않은 저장소가 권위가 된다.
  - F10-9처럼 제품 기록은 아직 JSON이어서, 이관 전까지는 사실상 두 권위가 공존한다.
- **되돌리기:** 어렵다.

### M4-3 다중 Provider · M5 교차 리뷰의 Stage

#### 선택지 S-1. Stage C에 두고 "감독 모드 한정 선행 구현"으로 표기
Roadmap Stage C의 Multi-Provider Runtime과 독립 교차 리뷰(F10-2, F10-15)의 선행 구현으로 둔다. Stage C 종료 조건을 충족한 것으로 보지 않는다(Step 0 미통과, 모델 독립성은 사람 확인). C-8 결정에 따라 실제 사용 범위가 정해진다.

#### 선택지 S-2. Stage A 루프 Dogfooding 범위에 포함
Stage A 필수 범위가 아니지만 루프 MVP와 함께 "Stage A 보조 도구"로 둔다. Roadmap의 Stage C 항목(Multi-Provider)과 겹친다는 사실을 Roadmap에 함께 적어야 한다. Stage A 종료 조건 7(안전 경계 불변)을 판정할 때 C-8 결정이 필요하다.

#### 선택지 S-3. 나눠서 둠: M4-3은 Stage C, M5 리뷰 기록은 Stage B(E1) 준비
교차 리뷰의 판정·지적 기록(`reviews` 테이블)이 Evidence/Approval Graph와 E1의 대상이라는 점을 반영한다(F10-15). 기록 구조는 E1 설계 입력으로만 쓰고, 실행(다른 Provider에 리뷰 전송)은 Stage C로 둔다.

### 추천: 10-A와 S-1
- 루프 store는 루프 모듈만 쓰고(F10-10), 제품 기록은 여전히 JSON이다(F10-9). 지금 사실은 "루프 전용 저장소"에 가장 가깝다.
- 10-B·10-C는 Gate H FAIL과 Stage B 선행 조건(F10-1, F10-12)을 사후에 건너뛰게 된다.
- 10-A를 고를 경우 "store 소비자를 루프 밖으로 늘리지 않는다"는 경계를 D 항목에 넣는 것을 권한다. 그래야 나중에 10-B로 바꿀 여지가 남는다.
- M4-3·M5는 Roadmap이 Stage C에 둔 기능의 선행 구현이므로 S-1이 가장 덜 바꾼다. 실제 사용 범위는 C-8과 함께 정해진다.

---

## 항목 사이의 의존

- **C-8 → C-10 S-1·S-2:** C-8에서 8-C(전송 중지)를 고르면 M4-3·M5는 실제 사용 없이 코드로만 남는다.
- **C-10 → C-9 M-2·M-3:** C-10 결정이 MERGE_ORDER 5단계 문구를 정한다.
- **C-1 → C-9 M-3, C-10:** X1-A JSON 트랙 지속 여부(C-1)는 M-3 범위와 10-A의 "EX1 이관 원천"에 영향을 준다.

## 결정 후 후속 작업 (결정을 받은 뒤에만)

1. Decision Register 머리말(`:5`)과 §2 표(`:46`–`49`)의 기준 SHA `41a50d6b`를 그때의 `main`으로 갱신
2. 결정마다 D 항목 추가 (D9 이후)
3. Roadmap 루프 MVP 행(`:23`)의 Stage 매핑과 MERGE_ORDER를 결정에 맞춤
4. 결정에 따라 정정할 사실 불일치 (지금은 기록만 함):
   - PRD `:179` "제품 빌드에는 여전히 전송 경로가 없다" (F8-4)
   - `loop-m1.md:220`의 Codex 미실행 문장 (F8-11)
   - Board C-9 목록의 `34024ef2` 누락 (F9-2)

## 사용자 질문

- **C-8:** 감독 모드 루프 게이트를 Worker Dispatch Gate와 별개 경로로 공식화하고 Step 0 판정은 그대로 둘까요(8-A)? 아니면 Step 0 판정을 전송 기록으로 갱신할까요(8-B), 루프의 실제 전송을 멈출까요(8-C)?
- **C-9:** PR 없이 들어간 9개 커밋(`34024ef2` 포함)을 일괄(9-A), 묶음별 조건부(9-B), 되돌림(9-C) 중 어느 방식으로 처리하고, MERGE_ORDER는 어느 범위(M-1 현황만, M-2 어긋난 행만, M-3 전면)로 다시 쓸까요?
- **C-10:** 루프 SQLite store를 루프 전용 비권위 저장소(10-A), EX1의 첫 증분(10-B), EX1 대체(10-C) 중 무엇으로 두고, M4-3·M5를 어느 Stage(S-1 C, S-2 A, S-3 C와 B 분리)에 둘까요?
