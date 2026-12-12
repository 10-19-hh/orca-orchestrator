# Orca Orchestrator — Integration & Verification Status Board

이 문서는 제품 `main` 기준선, 각 개발 후보의 최신 SHA, 검증·인수·통합 상태(10단계 표준) 및 미해결 충돌을 추적하는 **실시간 현황 문서**다. 개별 임시 SHA나 테스트 로그는 [PRD](PRD.md)가 아닌 이 문서와 각 후보의 `HANDOFF.md`에서 관리한다.

- **갱신 기준일:** 2026-12-12
- **기준 제품 `main` SHA (`origin/main` · `private/main`):** `41a50d6b9145ec820e59d7bbd81f10c7b2ae8fce`
- **상시 안전 경계:** `Worker Dispatch Gate: CLOSED` · `NFR-01: 구독 전용 기본` · `EX0 Gate H: 무변경(FAIL)`
- **상태 표기 규약:** [Decision Register §1](DECISION_REGISTER.md#1-표준-상태-정의-및-경계-규칙)

---

## 1. 후보별 구현 · 인수 · 통합 현황

| 트랙 / 후보 | 브랜치 | 최신 확인 SHA (코드 / 검수 SHA) | 상태 | 검증 완료 범위 (출처) | 미검증 / 차단 사유 |
|---|---|---|---|---|---|
| **Product `main`** | `origin/main`, `private/main` | `41a50d6b9145ec820e59d7bbd81f10c7b2ae8fce` | `INTEGRATED` | Phase 1, 1-Yard, Phase 2.7 (`topology@1`), Graph `G1` 병합 기준선 | 2026-12-01 이후 후속 후보 미통합 (`AGENTS.md`/`CLAUDE.md` 미포함) |
| **공통 에이전트 지침** | `phase-2.7-living-workspace` (로컬) | `f98c9b323303b59953ddb49fe29c3468819f0cbe` | `IMPLEMENTED` (별도 통합 대상) | `AGENTS.md`(25줄)·`CLAUDE.md`(1줄) 공통 개발 지침 초안 | `main`(`41a50d6b`)에 미통합; 문서 정합화 브랜치에 전체 복사하지 않고 별도 통합 시 권위 문서 참조 반영 |
| **YARD-01 R2** | `fix/yard-resize-r2` (`private/fix/yard-resize-r2`) · `review/yard-resize-independent` | 제품 `8489f75d86b2d9d835bcd6442ce601fd0cde0b4c` (코드 `2c2ce38f`) · 검수 `5513d221b2b8aeb3c053b91c5daf177f570d325f` | `INDEPENDENTLY ACCEPTED` (Windows headless 한정) | Windows headless 독립 PASS (`5513d221:REVIEW.md`/`VERIFICATION.md`): 전체 회귀 583(실패·오류 0, 스킵 1), 집중 186, resize 5×10회, 불변식 프로브. **이미 입증된 독립 검수 범위 반복 금지** | ① 실제 터미널(체감 성능 포함) 및 macOS/Linux `NOT RUN`, ② **Studio R4(`de16fb0f`)에 미포함**, ③ 0B 로컬 누적, main 병합 승인 대기 |
| **X1-A R4 (D4 백업본)** | `private/fix/dispatch-safety-x1a-r4` | `ab78aceffefc5c97a59f0e139a9e2865b7ec4e10` (코드 `cee51757`) | `AUTHOR VERIFIED` (Windows) · `BLOCKED` | Windows NTFS Python 3.11.9 614회귀 (plain/Textual), D4 회귀 (`windows-regression.json`) | 독립 검수에서 `IND-01`·`IND-02` 반례 제기 → 표적 수정 브랜치로 이행 |
| **X1-A R4 D4 표적 수정** | `fix/x1a-r4-d4-targeted` (로컬 전용) | `128a337f733055c866f42cc139934c9b65524c09` (코드 `b6b64eb6`) | `BLOCKED` (**Windows 독립 재검수 `REMEDIATION REQUIRED`** · Train `HOLD`) | ① 작성자 검증: Windows NTFS 집중 74(73 pass, 1 symlink skip) · 전체 616(plain 559 pass / Textual 614 pass) (`targeted-remediation/HANDOFF.md`). ② **Windows 독립 재검수 수행 완료 (`REMEDIATION REQUIRED`, 단 보고서 파일은 저장소 내부 미보존):** `IND-02` Windows NTFS 해소 확인; `IND-01` 부분 완화(근본 핀 결함 미해소); `IND-04` 실제 디렉터리 핀 실패 및 중복 시작; `IND-05` `MAX_ATTEMPTS`와 참조 기록 충돌에 따른 영구 차단 | ① `IND-01` 근본 핀 결함·`IND-04`·`IND-05` 및 실제 OS 핸들/`dir_fd` 동시성 수정 구현·재검수 필요 (정제 대안 B 정책은 `DECIDED`이나 구현 미완료), ② 독립 검수 보고서 저장소 내부 보존 필요, ③ Mac APFS `NOT RUN`, ④ Integration Train `HOLD`, ⑤ `private` 미백업 |
| **Graph G2-R3** | `fix/graph-contract-g2-r3` (로컬 전용) | `33f6e75a61fda9858a04686c586c5cefd213bba7` (코드 `de0d8e25`) | `AUTHOR VERIFIED` (Windows) · 독립 인수 `NOT RUN` | Windows Python 3.11.9 전체 639(638 pass, 1 skip) · Graph 집중 101 · R2 독립 프로브 재실행 (`g2-r3/VERIFICATION.md`) | 표적 독립 인수 `NOT RUN` (승인 blocker 양방향 일치, E4 거부, 숨김 Task 보완 금지, recorded scope); `private` 미백업; **G3-R2a Part 2 및 통합의 선행 병목** |
| **Studio R4 Finalization** | `private/fix/studio-r4-finalization` | `de16fb0fbb88d5af438f3997bd1d75b85b97f67c` (코드 `0987c418`) | `AUTHOR VERIFIED` (Windows) · 최종화 독립 인수 `NOT RUN` | Windows 781회귀(skip 1), R4 변이 11/11, 240-seed 쌍둥이 회귀 (`finalization/VERIFICATION.md`); `de16fb0f`와 `0987c418` `src/`·`tests/` 동일 | ① 기존 보고된 Mac 증거 `0e3a2f9e34b93b281e39f5f5c1710f9348cbc754`(2환경 781회귀·집중 55·PTY 60/80/100/120열)는 로컬·`private` 미확보(미대조), ② 최종화 패치(`R4-I01`/`I02`/`I09`) 독립 검수 `NOT RUN` (기존 독립 검수 `a644bd5e`는 `de23a7bb` 대상), ③ `YARD-01 R2` 미포함, ④ 실제 `sleep/resume`·Linux `NOT RUN` |
| **D6 Multi-Check** | `feature/d6-multi-check` (로컬 전용) | `6173b243b50aefc65633794101002769fb9fd7da` | `IMPLEMENTED` · Windows 일부 실측 확인 (독립 검수 `NOT RUN`) | `check-allowlist@1`·`check-approval@1`·보수적 Scoped/Global digest·Windows 프로세스 트리 추적 구현(`6173b243`, `a2fe4da7`, `96f0128d`); **실제 Core Scoped 30개 통과 · 실제 Core Global 552개 통과(57 스킵) · `flow`/`review` exit 0 · 실제 `STALE` 동작 확인** | ① 실제 최종 승인 후 **`REAPPROVE` 미검증 (`NOT RUN`)**, ② **Windows 프로세스 귀속 집중 검증 대기 (`NOT RUN`)**, ③ **GUI 실측 및 POSIX 미검증 (`NOT RUN`)**, ④ **공개 계약 및 Graph 통합 Blocker 유지 (`C-3`)**, ⑤ 공식 `HANDOFF.md` 미커밋·독립 검수 `NOT RUN`·`private` 미백업 |
| **G3-R1 GUI** | `private/prototype/studio-gui-ux` | `ee41aa425044706d6d04ca3d13b154e52bec3ed6` | `AUTHOR VERIFIED` (합성 fixture) | unit 107, E2E 57, UX 62, art 31, 에셋 125 해시 보존 (`studio-gui-ux/VERIFICATION.md`) | 원본 Mac SHA `a449dc18` 로컬 부재(미확인); `G3-R2a Part 1`의 기준선 |
| **G3-R2a Part 1** | `windows/studio-gui-ux` (로컬 전용) | `25ed2833773ba7d88ef0242047f1a9c762a01346` (선행 구현 `c85c3595`) | `IMPLEMENTED` (합성 fixture · 독립 인수 `NOT RUN`) | 3탭 IA(`Workflow`/`Studio`/`Review & Audit`), `ProviderIcon`/`providers.ts`/`providerScene.ts`(Gemini·중립 폴백), `workspace.test.ts`, `workspace-e2e.mjs` 구현 확인(26파일 변경, 워킹 트리 clean) | **공식 Part 1 `HANDOFF.md` 및 검증 로그 미확보**(저장소 미커밋) — 공식 HANDOFF 미확보 상태에서 제품 완료 또는 독립 PASS 승격 금지; 독립 검수 `NOT RUN`; `private` 미백업 |
| **G3-R2a Part 2 (Graph Adapter)** | 미생성 | — | `BLOCKED` | 없음 | `Graph G2-R3` 독립 인수 PASS + 별도 착수 승인 대기 (현재 `src/contracts/graph.ts`는 `unavailable`) |
| **G3-R2b (Local Read Bridge)** | 미생성 | — | `BLOCKED` / `DEFERRED` | 14개 보안 수용 기준 확정 ([Decision Register D2](DECISION_REGISTER.md#d2--gui-integration-sequence-decided-with-conditions)) | 승인된 Producer 통합 + `ADR-005` Read Bridge 별도 구현 승인 대기 |
| **Plan Bootstrap** | `feature/plan-bootstrap` | 최종 `c0f36d201cdb654aa1377a9cd5a5976c178cf0be` · 제품·시험 `6e5e3bb4455f7b13c6be387fc44c3c9124bd3165` | `AUTHOR VERIFIED` (Windows) | 작성자 전체 592건 중 589 PASS, 3 SKIP. `docs/plan-bootstrap/HANDOFF.md`는 해당 후보에만 존재 | 독립 인수 대기, POSIX 미검증. 0A·0B 제외 |
| **EX0-R1 (Shared SQLite PoC)** | `fix/ex0-r1` (로컬 전용) | `9b02eadef0960053f19ae089135f29952b22be87` | `BLOCKED` (Gate H FAIL) | Stage 1–5 303건 생존 종결, Stage 6 R06·R18 수정 및 서비스 변이 2건 추가 (`1,810`+기준선 10 = `1,820` 계획) | ① `orca-ex0-r1`에 미커밋 부분 결과 `results_final_9b02ead.jsonl`(553/1,820행) 존재 → 소유자·중단 원인 대조 선행, ② 최종 `1,810` 실행 완료·독립 검수·Mac/Linux `NOT RUN` |
| **EX1-P0 / E0 / Core ADR** | `private/design/ex1-integration-preparation` 등 | `717306ea` / `b3aa7d4c` / `bd9244bb` / `77a5b189` | `PROPOSED` | 설계 문서 완료 (`EX1-P0` 9개, `ADR` 6개, `E0` PoC) | `EX0` 독립 인수 PASS, D5 책임 분리 평가 및 사용자 구현·이관 승인 대기 |
| **Integration Preflight** | `design/product-integration-preflight` | `c128ca6d69fc498ee10421b2c5fdc541d28894ed` | `DECIDED` | 구 후보 6개 충돌 분석은 당시 기준. [통합 순서](integration/preflight/MERGE_ORDER.md)만 이번 후보에서 갱신 | 0A·0B 이외 통합은 별도 승인 대상 |
| **0A → 0B** | `integration/stage-a-0a-0b` | 제품 누적 `76b4b5f6bee91cab55bb6c123661b54337efd569` | 로컬 누적, main 미병합 | 기준선에서 0A `ba77961de3b43e9ac70f410b9f30441710fdcfa0`로 fast-forward 후 0B `8489f75d86b2d9d835bcd6442ce601fd0cde0b4c` 병합. 두 SHA가 순서대로 부모이며 후속 변경은 통합 기록만 포함 | 문서 변경도 `changes_digest`에 반영. 기존 승인 자동 승계 금지, 최종 누적본 조합 확인 후 사용자 병합 결정 |
| **Step 0 / Worker Dispatch** | — | — | `BLOCKED` | Exp 1(`COORDINATOR` Run 생성), 4-B Claude 1회 부분 관측 ([PRD §07](PRD.md#07--step-0-기술-타당성-게이트)) | `4-A CONDITIONAL` (구독 인증·과금 배제 미확인), `4-C Codex 보류`, `Worker Dispatch Gate CLOSED` |

---

## 2. 미해결 충돌 및 의사결정·인수 대기 항목

| # | 충돌 / 미해결 항목 | 관련 후보 | 성격 | 해소 조건 |
|---|---|---|---|---|
| **C-1** | **`X1-A R4 D4` 독립 재검수 `REMEDIATION REQUIRED` 및 Train `HOLD`** (`IND-01` 근본 핀 결함, `IND-04` 디렉터리 핀 실패·중복 시작, `IND-05` `MAX_ATTEMPTS`/참조 기록 영구 차단) | `fix/x1a-r4-d4-targeted` (`128a337f`) | 구현·동시성·인수 차단 (`BLOCKED`) | D4 정제 대안 B 정책과 기존 하위 디렉터리 시험 분리 갱신은 `DECIDED` 확정; 실제 OS 핸들/`dir_fd` 동시성 안전성·`IND-01`/`IND-04`/`IND-05` 수정 구현 + Mac APFS 실기 + 독립 재인수 PASS 필요 |
| **C-2** | **`X1-A R4 D4` Windows 독립 재검수 보고서 저장소 내부 미보존** | `fix/x1a-r4-d4-targeted` (`128a337f`) | 검수 기록 보존 누락 (실제 검수는 수행됨) | 실제 수행된 Targeted Re-Acceptance 보고서 및 재현 입력을 저장소 내부(검수 브랜치/증거 경로)에 보존 |
| **C-3** | **D6 per-check `source_digest` vs 기존 공개 계약 의미 (`GLOBAL_DIGEST_STALE`, `approval@1.source_digest`, Graph `--checks`)** | `feature/d6-multi-check` (`6173b243`), `Graph G2-R3` (`33f6e75a`) | 공개 계약 의미 충돌 (`BLOCKED`) | D6 CLI/TUI 단독 인수와 공개 계약·Graph 통합 인수를 분리하고, 공개 스키마/의미 변경 전 **별도 계약 승인** 획득 (`REAPPROVE`·프로세스 귀속·GUI·POSIX 검증 포함) |
| **C-4** | **Studio R4 Mac 증거 미확보** | `fix/studio-r4-finalization` (`de16fb0f`) | 증거 대조·독립 인수 대기 | Mac 증거 `0e3a2f9e34b93b281e39f5f5c1710f9348cbc754`와 `0987c418`/`de16fb0f` 동일성 확인. 독립·플랫폼 인수 후 선행 통합 여부 별도 결정 |
| **C-5** | **제한적 선행 통합** | `Integration Train` | 순서 `DECIDED` · 병합 승인 대기 | 0A·0B 로컬 누적과 검증만 승인. C-1의 HOLD는 X1-A 및 후속 Graph 실행 기록 결합·D6 통합에 유지 |
| **C-6** | **공통 에이전트 지침(`AGENTS.md`/`CLAUDE.md`) 별도 통합** | `phase-2.7-living-workspace` (`f98c9b32`) | 별도 통합 대상 | `main`(`41a50d6b`)에 `AGENTS.md`가 없으므로 문서 정합화 브랜치(`docs/product-spec-reconciliation`)에 복사하지 않음; `f98c9b32` 별도 통합 시 권위 문서 참조 문단을 함께 반영 |
| **C-7** | **README 한·영 충돌 (`M/S`, `G/U`)** | `Studio R4`, `Graph G2-R3`, `main` | 통합 시 병합 충돌 | `Integration Train` 누적 통합 단계에서 계약 버전(`snapshot@1`, `topology@2`, `orchestrator-graph@1`)과 Gate 상태를 한·영 일치시켜 수동 조정 |
