# Orca Orchestrator — Integration & Verification Status Board

이 문서는 제품 `main` 기준선, 각 개발 후보의 최신 SHA, 검증·인수·통합 상태(10단계 표준) 및 미해결 충돌을 추적하는 **실시간 현황 문서**다. 개별 임시 SHA나 테스트 로그는 [PRD](PRD.md)가 아닌 이 문서와 각 후보의 `HANDOFF.md`에서 관리한다.

- **갱신 기준일:** 2026-12-20 (직전 2026-12-12)
- **기준 제품 `main` SHA (`origin/main`):** `d162b9f928b4f5f76613ef1d200b300bdd924e7c` (PR #15 병합, 2026-12-18). 직전 기준선은 `41a50d6b9145ec820e59d7bbd81f10c7b2ae8fce`
- **`private/main`:** `02e8dd00bc8ede585ba7befc01b19fb16ee28c8c` (`origin/main`보다 뒤처짐, 2026-12-12 기록 커밋)
- **상시 안전 경계:** `Worker Dispatch Gate: CLOSED` (`preflight`·`WorkDispatcher` 경로) · `NFR-01: 구독 전용 기본` · `EX0 Gate H: 무변경(FAIL)`. 감독 모드 루프의 실제 Worker 전송 기록은 이 경계와의 관계가 결정되지 않았다 ([C-8](#2-미해결-충돌-및-의사결정인수-대기-항목))
- **상태 표기 규약:** [Decision Register §1](DECISION_REGISTER.md#1-표준-상태-정의-및-경계-규칙)
- **이번 갱신의 범위:** 저장소와 원격 참조에서 확인한 사실만 옮겼다. Gate·승인 정책·공개 계약·제품 코드를 바꾸지 않으며, 사후 결정이 필요한 항목은 `PROPOSED`로 남긴다.

---

## 0. 직전 갱신(2026-12-12) 이후 `main` 변화

`git log --first-parent 41a50d6b..d162b9f` 기준이다. "직접"은 PR 없이 `main`에 반영된 커밋이다.

| 날짜 | `main` 커밋 | 경로 | 내용 |
|---|---|---|---|
| 2026-12-12 | `ba77961d` → `76b4b5f6` → `02e8dd00` | 직접 | 0A 문서 정합화, 0B `YARD-01 R2`(`8489f75d`) 병합, 0A·0B 순서 기록 |
| 2026-12-14 | `bc13023b` · `b604eb1e` · `bc5b8e64` · `34024ef2` | PR #5–#7 · 직접 | 감독 모드 루프 MVP M1, M1-9 첫 실사용 기록 |
| 2026-12-14 | `f0a1eb83` · `b6508c83` · `1951e39d` | PR #8 · 직접 · 직접 | M2 계획, M2-1 Plan Bootstrap 통합(`d46479a7`), M2-C-1 `loop check-plan` |
| 2026-12-14 ~ 15 | `0492f3b5` · `7a80bfdc` · `d607d92b` · `9e925c9d` | PR #9–#12 | `init_plan` 경고 수정, M2-2·M2-3·M3-1 계획, Windows 시험 보정 |
| 2026-12-15 | `b5a6f28c` · `ec25c5c1` · `582d1edd` | 직접 | M2-2-1 D6 allowlist 연결(`6173b243` 포함), M2-3-1 X1-A 수용 시험 목록, M3-1-1 SQLite store 골격 |
| 2026-12-15 | `5b6a2612` · `0161d89f` | PR #13–#14 | M3-2 계획, store 스키마 v2 시험 |
| 2026-12-18 | `d162b9f9` | PR #15 | M3-2~M6-1 (SQLite 루프, 사용량 스케줄링, 다중 Provider, 교차 리뷰, Review r1 수정, 공유용 요약 함수) |

---

## 1. 후보별 구현 · 인수 · 통합 현황

| 트랙 / 후보 | 브랜치 | 최신 확인 SHA (코드 / 검수 SHA) | 상태 | 검증 완료 범위 (출처) | 미검증 / 차단 사유 |
|---|---|---|---|---|---|
| **Product `main`** | `origin/main` | `d162b9f928b4f5f76613ef1d200b300bdd924e7c` | `INTEGRATED` | Phase 1, 1-Yard, Phase 2.7 (`topology@1`), Graph `G1`, 0A, 0B(`YARD-01 R2`), 감독 모드 루프 M1–M6-1, Plan Bootstrap, D6, SQLite store(M3). Windows 작성자 전체 회귀 917건(854 통과, 63 스킵, `d5455982`, [MVP 진행 기록](mvp-progress.md)) | ① `d162b9f`는 M6-1 `7d40a064`와 트리가 같으나 `7d40a064`의 전체 회귀 기록 없음, ② `d162b9f` macOS/Linux 조합 회귀 `NOT RUN`, ③ `private/main` 미갱신, ④ `AGENTS.md`/`CLAUDE.md` 미포함 |
| **감독 모드 루프 MVP (M1–M6-1)** | `mvp/m3-4-to-m6` 등 (PR #5–#15) | M6-1 `7d40a064bf8771861403ee1645b3328c58ffcb20` · Review r1 `d5455982c4ca9835ce171dde87ded7ead919b42e` | `INTEGRATED` · `AUTHOR VERIFIED` (Windows, 가짜 Worker) · 독립 인수 `NOT RUN` | 단계별 Windows 전체 회귀([MVP 진행 기록](mvp-progress.md)), 독립 리뷰 1차 지적 8건 수정·새 시험 23건, 강제 종료 복구 E2E(가짜 Worker). 실제 전송 기록: M1-9 Claude 1회(2026-12-14, Orca 1.4.283, `unit-tests` 625 통과, [loop-m1](loop-m1.md)), M2 1차 Codex 첫 실사용(중계 0회, Windows 656 통과, [loop-m2](loop-m2.md)) | ① M6 실제 인수(두 Provider, [인수 절차](mvp-acceptance.md)) 결과 기록 없음, ② M6-2(`loop status --json --summary`, `tests/test_loop_summary_cli.py`) 미구현, ③ [알려진 제한](mvp-progress.md#알려진-제한) 6건, ④ Roadmap Stage 매핑 미결정(C-8·C-10) |
| **공통 에이전트 지침** | `phase-2.7-living-workspace` (로컬) | `f98c9b323303b59953ddb49fe29c3468819f0cbe` | `IMPLEMENTED` (별도 통합 대상) | `AGENTS.md`(25줄)·`CLAUDE.md`(1줄) 공통 개발 지침 초안 | `main`(`d162b9f`)에 미통합; 이 커밋은 macOS 체크아웃에 없음. 별도 통합 시 권위 문서 참조 반영 |
| **YARD-01 R2** | `fix/yard-resize-r2` (`private/fix/yard-resize-r2`) · `review/yard-resize-independent` | 제품 `8489f75d86b2d9d835bcd6442ce601fd0cde0b4c` (코드 `2c2ce38f`) · 검수 `5513d221b2b8aeb3c053b91c5daf177f570d325f` | `INTEGRATED` (`main` `76b4b5f6`, 0B) · `INDEPENDENTLY ACCEPTED` (Windows headless 한정) | Windows headless 독립 PASS (`5513d221:REVIEW.md`/`VERIFICATION.md`): 전체 회귀 583(실패·오류 0, 스킵 1), 집중 186, resize 5×10회, 불변식 프로브. **이미 입증된 독립 검수 범위 반복 금지** | ① 실제 터미널(체감 성능 포함) 및 macOS/Linux `NOT RUN`, ② **Studio R4(`de16fb0f`)에 미포함** → R4 통합 시 조합 필요, ③ `main` 반영은 직접 push로 PR 기록 없음(C-9) |
| **X1-A R4 (D4 백업본)** | `private/fix/dispatch-safety-x1a-r4` · 로컬 `verify/x1a-r4-macos` (동일 SHA) | `ab78aceffefc5c97a59f0e139a9e2865b7ec4e10` (코드 `cee51757`) | `AUTHOR VERIFIED` (Windows) · `BLOCKED` | Windows NTFS Python 3.11.9 614회귀 (plain/Textual), D4 회귀 (`windows-regression.json`) | 독립 검수에서 `IND-01`·`IND-02` 반례 제기 → 표적 수정 브랜치로 이행 |
| **X1-A R4 D4 표적 수정** | `fix/x1a-r4-d4-targeted` (Windows 로컬 전용) | `128a337f733055c866f42cc139934c9b65524c09` (코드 `b6b64eb6`) | `BLOCKED` (**Windows 독립 재검수 `REMEDIATION REQUIRED`** · Train `HOLD`) | ① 작성자 검증: Windows NTFS 집중 74(73 pass, 1 symlink skip) · 전체 616(plain 559 pass / Textual 614 pass) (`targeted-remediation/HANDOFF.md`). ② **Windows 독립 재검수 수행 완료 (`REMEDIATION REQUIRED`, 단 보고서 파일은 저장소 내부 미보존):** `IND-02` Windows NTFS 해소 확인; `IND-01` 부분 완화(근본 핀 결함 미해소); `IND-04` 실제 디렉터리 핀 실패 및 중복 시작; `IND-05` `MAX_ATTEMPTS`와 참조 기록 충돌에 따른 영구 차단 | ① `IND-01` 근본 핀 결함·`IND-04`·`IND-05` 및 실제 OS 핸들/`dir_fd` 동시성 수정 구현·재검수 필요 (정제 대안 B 정책은 `DECIDED`이나 구현 미완료), ② 독립 검수 보고서 저장소 내부 보존 필요, ③ Mac APFS `NOT RUN`, ④ Integration Train `HOLD`, ⑤ `private` 미백업(macOS 체크아웃에도 없음), ⑥ 루프 M3의 SQLite 이관(아래 행) 이후 JSON 트랙 지속 여부 미결정 |
| **X1-A 시험의 SQLite 이관 (루프 M3-3)** | `main` | 목록 `1cb43260` (`ec25c5c1`로 병합) · 구현 `12197657` (PR #15) | `INTEGRATED` · `AUTHOR VERIFIED` (Windows) · 독립 인수 `NOT RUN` | `ab78acef`의 X1-A 시험 59개를 SQLite 수용 기준으로 옮긴 목록([x1a-tests](m3-acceptance/x1a-tests.md)), `tests/test_store_x1a.py` | `IND-01`/`IND-04`/`IND-05` 해소 여부와의 대응 미확인; 전원 손실·네트워크 볼륨·다른 OS 경계는 [MVP 인수 절차](mvp-acceptance.md#남은-한계와-보류-재평가)상 미해소 |
| **Graph G2-R3** | `fix/graph-contract-g2-r3` (`private/fix/graph-contract-g2-r3`) · 검수 `private/review/graph-g2-r3-independent` | `33f6e75a61fda9858a04686c586c5cefd213bba7` (코드 `de0d8e25`) · 검수 `dddef2ecbbc4dcd0134c1d6d2124d7f78285223c` | `INDEPENDENTLY ACCEPTED` (Windows, Graph 계약·참조 소비자 한정) | 표적 독립 인수 PASS (2026-12-13, `g2-r3-independent-review/INDEPENDENT_REVIEW.md` §7 "READY FOR FORMAL ADAPTER AUTHORIZATION"): 전체 639(638 pass, 1 skip)·Graph 집중 101·과잉 거부 0·E4 → UNBOUND 재현, F1~F6 6/6 거부. 새 관측 N-1(Low), N-2·N-3(Info) | ① 같은 계정·모델 계열의 검수라 완전한 제3자 검수 아님(문서 명시), ② N-1 수정 여부 사용자 결정, ③ Adapter 착수 승인 미결정, ④ `main` 미통합(제품 병합·X1-A·D6 누적 통합 PASS 아님), ⑤ macOS/Linux `NOT RUN` |
| **Studio R4 Finalization** | `private/fix/studio-r4-finalization` · Mac 증거 로컬 `verify/studio-r4-macos` | `de16fb0fbb88d5af438f3997bd1d75b85b97f67c` (코드 `0987c418`) · Mac 증거 `0e3a2f9e34b93b281e39f5cde1640d7fdb3a95ff` | `AUTHOR VERIFIED` (Windows) · macOS 플랫폼 검증 `BLOCKED` (절전·복귀 실측 대기) · 최종화 독립 인수 `NOT RUN` | Windows 781회귀(skip 1), R4 변이 11/11, 240-seed 쌍둥이 회귀 (`finalization/VERIFICATION.md`). macOS(`studio-r4/macos-verification/`): `src/`·`tests/`가 `de16fb0f`와 동일함을 이번 갱신에서 확인, 전체 회귀 PASS, 60·80열 배너 PASS(실제 pty), PTY 60/80/100/120열 4/4 | ① **직전 보드의 Mac 증거 SHA(`…39f5f5c1710f9348cbc754`)는 존재하지 않는 객체였음** → 실제 SHA로 정정, Mac 증거는 `private` 미백업, ② R4M-01(Low, 사용자 결정: macOS `time.monotonic`은 절전 시간 제외), ③ 실제 절전·복귀·터미널 육안·Linux `NOT RUN`, ④ 최종화 패치(`R4-I01`/`I02`/`I09`) 독립 검수 `NOT RUN` (기존 독립 검수 `a644bd5e`는 `de23a7bb` 대상), ⑤ `YARD-01 R2` 미포함 |
| **D6 Multi-Check** | `feature/d6-multi-check` (`private/feature/d6-multi-check`) | `6173b243b50aefc65633794101002769fb9fd7da` (`main` `b5a6f28c`로 병합) | `INTEGRATED` (루프 M2-2-1 경유) · Windows 일부 실측 확인 · 독립 검수 `NOT RUN` | `check-allowlist@1`·`check-approval@1`·보수적 Scoped/Global digest·Windows 프로세스 트리 추적 구현(`6173b243`, `a2fe4da7`, `96f0128d`); **실제 Core Scoped 30개 통과 · 실제 Core Global 552개 통과(57 스킵) · `flow`/`review` exit 0 · 실제 `STALE` 동작 확인**; 병합본 Linux 전체 단위 시험 작성자 사전 확인 686 통과·64 스킵([loop-m2](loop-m2.md)) | ① 실제 최종 승인 후 **`REAPPROVE` 미검증 (`NOT RUN`)**, ② **Windows 프로세스 귀속 집중 검증 대기 (`NOT RUN`)**, ③ **GUI 실측 및 POSIX 집중 검증 `NOT RUN`**, ④ **공개 계약 및 Graph 통합 Blocker(`C-3`)의 해소 기록 없이 `main` 반영**, ⑤ 공식 `HANDOFF.md` 미커밋·독립 검수 `NOT RUN`, ⑥ X1-A 인수 전 통합으로 Preflight 순서와 다름(C-9) |
| **G3-R1 GUI** | `private/prototype/studio-gui-ux` · 로컬 `prototype/studio-gui-ux` | `ee41aa425044706d6d04ca3d13b154e52bec3ed6` · 원본 Mac `a449dc1890e2d8906f5c4672d46116f7cf15a593` | `AUTHOR VERIFIED` (합성 fixture) | unit 107, E2E 57, UX 62, art 31, 에셋 125 해시 보존 (`studio-gui-ux/VERIFICATION.md`) | 원본 Mac SHA `a449dc18`은 macOS 체크아웃에 존재(`private` 미백업), `ee41aa42`와의 대조 `NOT RUN`; `G3-R2a Part 1`의 기준선 |
| **G3-R2a Part 1** | `windows/studio-gui-ux` (Windows 로컬 전용) | `25ed2833773ba7d88ef0242047f1a9c762a01346` (선행 구현 `c85c3595`) | `IMPLEMENTED` (합성 fixture · 독립 인수 `NOT RUN`) | 3탭 IA(`Workflow`/`Studio`/`Review & Audit`), `ProviderIcon`/`providers.ts`/`providerScene.ts`(Gemini·중립 폴백), `workspace.test.ts`, `workspace-e2e.mjs` 구현 확인(26파일 변경, 워킹 트리 clean) | **공식 Part 1 `HANDOFF.md` 및 검증 로그 미확보**(저장소 미커밋) — 공식 HANDOFF 미확보 상태에서 제품 완료 또는 독립 PASS 승격 금지; 독립 검수 `NOT RUN`; `private` 미백업 |
| **G3-R2a Part 2 (Graph Adapter)** | 미생성 | — | `BLOCKED` | 선행 조건 중 `Graph G2-R3` 독립 인수 PASS 충족(`dddef2ec`) | 사용자의 별도 착수 승인 대기, N-1 처리 결정 (현재 `src/contracts/graph.ts`는 `unavailable`) |
| **G3-R2b (Local Read Bridge)** | 미생성 | — | `BLOCKED` / `DEFERRED` | 14개 보안 수용 기준 확정 ([Decision Register D2](DECISION_REGISTER.md#d2--gui-integration-sequence-decided-with-conditions)) | 승인된 Producer 통합 + `ADR-005` Read Bridge 별도 구현 승인 대기 |
| **Plan Bootstrap** | `feature/plan-bootstrap` (`private/feature/plan-bootstrap`) · macOS 인수 `private/verify/plan-bootstrap-macos` | 최종 `d46479a730fb6d01f7184a0d53c1482ee00dfe38` (코드 `40f76927`, `main` `b6508c83`로 병합) · macOS 인수 `a9d0484704d023e81d2ea2003c2c0f26fd6f0fbb` | `INTEGRATED` (루프 M2-1 경유) · macOS 플랫폼 인수 PASS · Windows 독립 재인수 결과 미확인 | Windows PB-IND-01~04 표적 수정·작성자 검증([TARGETED](plan-bootstrap/TARGETED.md), [W4](plan-bootstrap/W4.md)); macOS 비구분·구분 APFS, Python 3.11.9·3.13.5 PASS(`plan-bootstrap/macos-verification/PLATFORM_VERIFICATION.md`, 2026-12-14); 병합본 Linux 전체 단위 시험 작성자 사전 확인 647 통과·62 스킵([loop-m2](loop-m2.md)) | ① W4 Windows 표적 재확인 결과가 저장소에 없음, ② Linux 플랫폼 인수 `NOT RUN`, ③ `main` 반영이 직접 병합으로 PR 기록 없음(C-9) |
| **EX0-R1 (Shared SQLite PoC)** | `fix/ex0-r1` (Windows 로컬 전용) | `9b02eadef0960053f19ae089135f29952b22be87` | `BLOCKED` (Gate H FAIL) | Stage 1–5 303건 생존 종결, Stage 6 R06·R18 수정 및 서비스 변이 2건 추가 (`1,810`+기준선 10 = `1,820` 계획) | ① `orca-ex0-r1`에 미커밋 부분 결과 `results_final_9b02ead.jsonl`(553/1,820행) 존재 → 소유자·중단 원인 대조 선행, ② 최종 `1,810` 실행 완료·독립 검수·Mac/Linux `NOT RUN`, ③ 루프 M3 SQLite store(`main`)와의 관계 미결정(C-10) |
| **EX1-P0 / E0 / Core ADR** | `private/design/ex1-integration-preparation` 등 | `717306ea` / `b3aa7d4c` / `bd9244bb` / `77a5b189` | `PROPOSED` | 설계 문서 완료 (`EX1-P0` 9개, `ADR` 6개, `E0` PoC) | `EX0` 독립 인수 PASS, D5 책임 분리 평가 및 사용자 구현·이관 승인 대기; 루프 M3 SQLite store와의 관계 미결정(C-10) |
| **Integration Preflight** | `design/product-integration-preflight` | `c128ca6d69fc498ee10421b2c5fdc541d28894ed` | `DECIDED` | 구 후보 6개 충돌 분석은 당시 기준. [통합 순서](integration/preflight/MERGE_ORDER.md)만 이번 후보에서 갱신 | `main`이 2026-12-14 이후 루프 경로로 Plan Bootstrap·D6를 먼저 통합해 순서 문서와 실제가 다름(C-9) |
| **0A → 0B** | `integration/stage-a-0a-0b` | 제품 누적 `76b4b5f6bee91cab55bb6c123661b54337efd569` | `INTEGRATED` (`main` `ba77961d` → `76b4b5f6` → `02e8dd00`) | 기준선에서 0A `ba77961de3b43e9ac70f410b9f30441710fdcfa0`로 fast-forward 후 0B `8489f75d86b2d9d835bcd6442ce601fd0cde0b4c` 병합. 두 SHA가 순서대로 부모이며 후속 변경은 통합 기록만 포함 | 직접 push로 PR 기록 없음. 사용자 병합 승인의 저장소 내 기록 필요(C-9) |
| **Step 0 / Worker Dispatch** | — | — | `BLOCKED` | Exp 1(`COORDINATOR` Run 생성), 4-B Claude 1회 부분 관측 ([PRD §07](PRD.md#07--step-0-기술-타당성-게이트)) | `4-A CONDITIONAL` (구독 인증·과금 배제 미확인), `4-C Codex 보류`, `Worker Dispatch Gate CLOSED`. 감독 모드 루프는 별도 게이트로 Claude·Codex 실제 전송을 기록함(C-8) |

---

## 2. 미해결 충돌 및 의사결정·인수 대기 항목

| # | 충돌 / 미해결 항목 | 관련 후보 | 성격 | 해소 조건 |
|---|---|---|---|---|
| **C-1** | **`X1-A R4 D4` 독립 재검수 `REMEDIATION REQUIRED` 및 Train `HOLD`** (`IND-01` 근본 핀 결함, `IND-04` 디렉터리 핀 실패·중복 시작, `IND-05` `MAX_ATTEMPTS`/참조 기록 영구 차단) | `fix/x1a-r4-d4-targeted` (`128a337f`) | 구현·동시성·인수 차단 (`BLOCKED`) | D4 정제 대안 B 정책과 기존 하위 디렉터리 시험 분리 갱신은 `DECIDED` 확정; 실제 OS 핸들/`dir_fd` 동시성 안전성·`IND-01`/`IND-04`/`IND-05` 수정 구현 + Mac APFS 실기 + 독립 재인수 PASS 필요. 루프 M3-3 SQLite 이관 이후 이 JSON 트랙을 계속할지 사용자 결정 필요 |
| **C-2** | **`X1-A R4 D4` Windows 독립 재검수 보고서 저장소 내부 미보존** | `fix/x1a-r4-d4-targeted` (`128a337f`) | 검수 기록 보존 누락 (실제 검수는 수행됨) | 실제 수행된 Targeted Re-Acceptance 보고서 및 재현 입력을 저장소 내부(검수 브랜치/증거 경로)에 보존 |
| **C-3** | **D6 per-check `source_digest` vs 기존 공개 계약 의미 (`GLOBAL_DIGEST_STALE`, `approval@1.source_digest`, Graph `--checks`)** | D6 (`main` `b5a6f28c`), `Graph G2-R3` (`33f6e75a`) | 공개 계약 의미 충돌 (`BLOCKED`) | D6가 `main`에 들어갔으므로 통합 전 해소가 아니라 **`main`의 현재 의미를 확인**해야 한다. D6 CLI/TUI 단독 인수와 공개 계약·Graph 통합 인수를 분리하고, 공개 스키마/의미 변경 전 **별도 계약 승인** 획득 (`REAPPROVE`·프로세스 귀속·GUI·POSIX 검증 포함) |
| **C-4** | **Studio R4 Mac 증거 대조** | `fix/studio-r4-finalization` (`de16fb0f`) | 증거 SHA 정정·플랫폼 판정 `BLOCKED` | 실제 Mac 증거는 `0e3a2f9e34b93b281e39f5cde1640d7fdb3a95ff`(로컬 `verify/studio-r4-macos`)이며 `src/`·`tests/`가 `de16fb0f`와 같다. 남은 것: `private` 백업, 실제 절전·복귀 실측, R4M-01 사용자 결정, 최종화 독립 인수, `YARD-01 R2`와의 조합 |
| **C-5** | **제한적 선행 통합** | `Integration Train` | 순서 `DECIDED` · 실제 `main`은 범위 초과 | 0A·0B만 승인됐으나 `main`에는 Plan Bootstrap·D6·루프 MVP도 들어갔다. C-1의 HOLD는 X1-A 및 후속 Graph 실행 기록 결합에 계속 유지. 범위 초과분 처리는 C-9 |
| **C-6** | **공통 에이전트 지침(`AGENTS.md`/`CLAUDE.md`) 별도 통합** | `phase-2.7-living-workspace` (`f98c9b32`) | 별도 통합 대상 | `main`(`d162b9f`)에 `AGENTS.md`가 없다. `f98c9b32`는 macOS 체크아웃에 없으므로 보유 환경에서 별도 통합하고 권위 문서 참조 문단을 함께 반영 |
| **C-7** | **README 한·영 충돌 (`M/S`, `G/U`)** | `Studio R4`, `Graph G2-R3`, `main` | 통합 시 병합 충돌 | `Integration Train` 누적 통합 단계에서 계약 버전(`snapshot@1`, `topology@2`, `orchestrator-graph@1`)과 Gate 상태를 한·영 일치시켜 수동 조정. 루프 MVP로 README가 바뀌었는지 함께 확인 |
| **C-8** | **감독 모드 루프의 실제 Worker 전송 vs 상시 안전 경계 `Worker Dispatch Gate CLOSED`** | 루프 MVP (`main`) | 안전 경계 정의 미결정 (`PROPOSED`) | 루프 문서는 "감독 모드 밖(`preflight`, `WorkDispatcher`)에서는 게이트가 계속 닫혀 있다"고 하고, [MVP 인수 절차](mvp-acceptance.md)는 Gate 판정을 바꾸지 않는다고 명시한다. 그러나 Claude(M1-9)·Codex(M2 1차) 실제 전송이 기록됐고 Step 0 `4-C Codex 보류`와도 겹친다. Decision Register에 감독 모드 게이트의 범위·승인 근거를 사용자 결정으로 기록하거나 경계 문구를 정정 |
| **C-9** | **Preflight 절차 밖 `main` 반영과 순서 변경** | 0A·0B, Plan Bootstrap, D6, X1-A 시험 목록, M3-1 | 통합 기록·승인 기록 누락 (`PROPOSED`) | 0A·0B는 직접 push, `b6508c83`·`1951e39d`·`b5a6f28c`·`ec25c5c1`·`582d1edd`는 PR 없는 직접 병합이다. D6는 X1-A 안전성 인수 전에 통합됐다. 사용자 사후 승인과 순서 변경 사유를 Decision Register에 기록하고 [MERGE_ORDER](integration/preflight/MERGE_ORDER.md)를 현재 `main` 기준으로 갱신 |
| **C-10** | **루프 SQLite store(M3)·다중 Provider(M4-3)·교차 리뷰(M5) vs Roadmap Stage B/C 선행 조건** | 루프 MVP (`main`), `EX0-R1`, `EX1-P0` | Roadmap 범위 충돌 (`PROPOSED`) | Roadmap은 `EX1` 단일 SQLite 권위 저장소를 `EX0` 독립 인수 PASS·착수 승인 뒤로, Multi-Provider 실행을 Stage C로 둔다. 루프 store가 `EX1`을 대체·선행하는지, 별도 임시 저장소인지 사용자 결정 후 Roadmap에 반영 |

---

## 3. 다음 해소 행동

[Roadmap §3](ROADMAP.md#3-integration-first-운영-원칙)에 따라 미통합 사유와 다음 행동을 적는다. 순서는 의존 관계 기준이며 각 항목은 별도 승인 대상이다.

1. **사용자 결정 기록 (C-8, C-9, C-10):** 감독 모드 게이트 범위, 직접 병합분 사후 승인, 루프 store와 Stage B의 관계. 결정 전에는 Roadmap Stage 매핑을 바꾸지 않는다.
2. **루프 MVP 마무리:** M6 실제 인수 실행 여부와 결과 기록, M6-2 구현, `d162b9f` 전체 회귀 기록.
3. **macOS 체크아웃에서 가능한 대조:** Studio R4 Mac 증거 `private` 백업과 절전·복귀 실측, G3-R1 `a449dc18`↔`ee41aa42` 대조, `d162b9f` macOS 조합 회귀.
4. **Graph G3-R2a Part 2 착수 판단:** G2-R3 독립 PASS로 선행 조건 하나가 충족됨. N-1 처리와 착수 승인은 사용자 결정.
5. **Windows 체크아웃에서만 가능한 항목:** X1-A D4 표적 수정(C-1·C-2), G3-R2a Part 1 HANDOFF 확보, EX0-R1 부분 결과 대조, `AGENTS.md` 통합(C-6), Plan Bootstrap W4 결과 보존.
6. **기준선 정합:** [Decision Register](DECISION_REGISTER.md) 머리말과 §2 표의 `main` SHA(`41a50d6b`)를 별도 정합화 때 `d162b9f` 기준으로 갱신. `private/main` 갱신은 사용자 push 대상.
