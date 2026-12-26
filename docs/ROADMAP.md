# Orca Orchestrator — Product Roadmap & Stage Mapping

이 문서는 Orca Orchestrator의 단계별 목표, 기존 Phase/Milestone과 Stage A/B/C의 매핑, 선행 조건, 종료 기준 및 Integration First 운영 원칙을 정의하는 **권위 로드맵 문서**다.

- **관계 문서:** 제품 목표·요구사항은 [PRD](PRD.md), 공식 의사결정·승인 상태는 [Decision Register](DECISION_REGISTER.md), 현재 후보 SHA·검증·Blocker 현황은 [Integration Board](INTEGRATION_BOARD.md)를 참조한다.
- **보존 원칙:** 기존 [PRD §08](PRD.md#08--구현-로드맵-및-평가)의 Phase 1 / Phase 1-Yard / Phase 2 / Phase 3 / Phase 4 및 기존 Milestone을 삭제하지 않는다. 이 문서는 기존 Phase 위에 제품 가치 중심의 Stage A/B/C를 정합화한다.

---

## 1. 기존 Phase / Milestone ↔ Stage A/B/C 매핑

| 기존 Phase / 트랙 | 기존 목표 요약 ([PRD §08](PRD.md#08--구현-로드맵-및-평가) 및 설계 트랙) | 매핑 Stage | 현재 기준 상태 |
|---|---|---|---|
| **Step 0** (`Exp 1, 2, 4-A/B/C`, Feasibility Gate) | 비과금 제어 확인, 구독 인증·과금 배제, 최소 Worker 실측 | **Stage C 선행 Gate** (상시 경계) | `BLOCKED` (`4-A CONDITIONAL`, `4-B PARTIAL`, `4-C 보류`, Gate `CLOSED`; 감독 모드 루프 게이트는 별개 경로로 공식화했고 Step 0 판정은 그대로다 — [Decision Register D9](DECISION_REGISTER.md#d9--supervised-loop-gate-decided-2026-12-20--integrated-in-main)) |
| **Phase 1 & Phase 1-Yard** | Orca 읽기 전용 어댑터, 작업 계약·로컬 검증·흐름·변경 검토·승인·인계, Textual TUI·픽셀 마당, `snapshot@1` | **Stage A 기반 (`main` `d162b9f9`)** | `INTEGRATED` (단, 실제 Orca 터미널 TUI 수동 조작은 `NOT RUN`) · 픽셀 마당 추가 개발 `DEFERRED` ([D12](DECISION_REGISTER.md#d12--focus-on-verification-and-approval-decided-2026-12-25)) |
| **YARD-01 R2 (`fix/yard-resize-r2`)** | Phase 1-Yard 말풍선 리사이즈 폭·위치 결함 수정 (`YARD-01`) | **Stage A 통합 후보** (Studio R4 미포함, 0B) | `INTEGRATED` (`main` `76b4b5f6`, 사후 승인 [D10](DECISION_REGISTER.md#d10--post-hoc-approval-of-direct-main-merges-decided-2026-12-20)) · `INDEPENDENTLY ACCEPTED` (Windows headless 한정, `8489f75d` / 검수 `5513d221`, 실제 터미널·macOS/Linux `NOT RUN`) |
| **Phase 2.7 / Studio R2–R4** | `topology@1`/`@2` 읽기 전용 관측, Studio Preview | **Stage A 통합 후보** (`YARD-01 R2` 미포함) | `AUTHOR VERIFIED` (`de16fb0f`) · macOS 플랫폼 검증 `BLOCKED` (절전·복귀 실측 대기, Mac 증거 `0e3a2f9e` SHA 정정 — [Board C-4](INTEGRATION_BOARD.md#2-미해결-충돌-및-의사결정인수-대기-항목)) · 최종화 독립 인수·Linux 대기 |
| **Graph Foundation (G1 / G2-R1~R3)** | `orchestrator-graph@1` 읽기 전용 투영 및 의미·결합 검증기 | **Stage A 통합 후보** (`G1`은 `main` 통합) | `G1 INTEGRATED` / `G2-R3 INDEPENDENTLY ACCEPTED` (`33f6e75a`, 검수 `dddef2ec`, Windows·Graph 계약 한정, `main` 미통합) |
| **X1-A (`R1`–`R4` / D4 표적 수정)** | JSON 기반 중복 실행 차단·rename/별칭·경로 경계 안전성 | **Stage A 통합 후보** | `BLOCKED` (`REMEDIATION REQUIRED` Windows 독립 재검수 `128a337f` — `IND-01`/`IND-04`/`IND-05`, Mac APFS `NOT RUN`, Train `HOLD`; 정제 대안 B 정책 `DECIDED`, 구현 미완료) |
| **D6 Multi-Check & Plan Bootstrap** | 프로젝트 allowlist 기반 복수 검증·보수적 Scoped/Global Digest, 최소 계획 초안 생성 | **Stage A 필수 범위** | D6 `INTEGRATED` (`main` `b5a6f28c`, 루프 M2-2-1 경유, 사후 승인 D10) · Windows 일부 실측 확인 (`6173b243`, `REAPPROVE`·프로세스 귀속·GUI·POSIX·독립 검수 `NOT RUN`, 계약/Graph Blocker 유지) · Plan Bootstrap `INTEGRATED` (`main` `b6508c83`, 사후 승인 D10, 최종 `d46479a7`, macOS 플랫폼 인수 PASS, Linux `NOT RUN`, Windows W4 결과 미보존) |
| **GUI Foundation / G3-R1 / G3-R2a / G3-R2b** | Walnut Pixel Studio + Goal-Anchored Graph-First 3탭 GUI + 정식 Graph Adapter + `ADR-005` Local Read Bridge | **Stage A 필수 범위** | `G3-R2a Part 1 IMPLEMENTED` (`25ed2833`, 공식 HANDOFF 미확보 · 독립 인수 `NOT RUN`) · `Part 2`/`R2b` `BLOCKED` |
| **Phase 2 (Core 저장소) / EX0 · EX1 · E1** | SQLite 권위 실행 저장소, 불변 Evidence Ledger, Artifact/Candidate identity, 멱등 command receipt | **Stage B 핵심 기반** | `EX0-R1 BLOCKED` (Gate H FAIL, `9b02eade`) · `EX1-P0`/`E0` `PROPOSED` |
| **감독 모드 루프 MVP (M1–M6-1)** | 감독 모드 루프(지시 → 구현 → HANDOFF → 검증 → 승인), SQLite store, 사용량 스케줄링, 다중 Provider 배정, 교차 리뷰 ([loop-m1](loop-m1.md), [MVP 인수 절차](mvp-acceptance.md)) | **Stage A 보조 도구 (Dogfooding)** · M4-3 다중 Provider·M5 교차 리뷰는 Stage C의 감독 모드 한정 선행 구현 · store는 루프 전용 비권위 ([D9](DECISION_REGISTER.md#d9--supervised-loop-gate-decided-2026-12-20--integrated-in-main), [D11](DECISION_REGISTER.md#d11--loop-sqlite-store-boundary--m4-3m5-stage-decided-2026-12-20)) | `INTEGRATED` (`main` `d162b9f9`, 직접 병합분은 사후 승인 D10) · `AUTHOR VERIFIED` (Windows, 가짜 Worker) · 독립 인수 `NOT RUN` · M6 실제 인수 미완주 (M6-1 구현 뒤 검증 시간 초과로 중단, PR #15) · **재개 전 §3.1의 1~9단계 필요** ([§3.1](#31-현재-우선순위-2026-12-25)) |
| **Phase 3 & Phase 4 / `X1-B` / Multi-Provider** | 실제 Worker Dispatch, Goal Decomposition, Context Routing, Verified Binding, 정밀 Change Impact, Early Cutoff, Replanning, 모델별 Routing 평가 | **Stage C 장기 목표** | `BLOCKED` / `DEFERRED` (`Worker Dispatch Gate CLOSED`; 루프 M4-3·M5는 감독 모드 한정 선행 구현으로 Stage C 충족 아님 — D11) |

---

## 2. Stage별 목표, 필수 범위 및 종료 조건

### Stage A — First Useful Product
- **목표:** 실제 Orca 저장소에서 Orca를 이용한 **검증 · 관측 · 승인** 워크플로를 완주할 수 있는 가장 작은 실사용 제품.
- **필수 범위:**
  1. 승인된 기존 제품 후보(`X1-A`, `YARD-01 R2`, `Studio R4`, `Graph G2-R3`)의 누적 통합 ([승인된 통합 순서](integration/preflight/MERGE_ORDER.md) 적용)
  2. `D6` Multi-Check 및 보수적 Scoped/Global Verification
  3. 최소 Plan Bootstrap (`task-plan@1` 호환 초안 생성, 장기 설계화 금지)
  4. `G3-R2a Part 1`: `Workflow` / `Studio` / `Review & Audit` 3탭 IA, Contextual Inspector, Blocker Queue, Provider Registry(`D8`)
  5. `G3-R2a Part 2`: 정식 `orchestrator-graph@1` Graph Adapter (`G2-R3` 독립 인수 PASS + 착수 승인 선행)
  6. `G3-R2b`: `ADR-005` 안전한 Local Read Bridge (14개 보안 수용 기준, 별도 승인 선행)
  7. 기존 CLI/TUI 승인(`ReviewBasis` CAS), 변경 후 `STALE` 및 `REAPPROVE`
  8. 실제 저장소 Dogfooding 및 공개 계약 정합성
- **최소 종료 조건 (동일 통합 SHA에서 전부 충족, Final Amendment 유지):**
  1. **누적 통합 완료:** 승인된 기존 후보(`X1-A`, `YARD-01 R2`, `Studio R4`, `Graph G2-R3`)가 Preflight 순서(및 `YARD-01 R2` 대조 순서)로 통합되고 단일 체크아웃 조합 회귀 및 README 한·영 계약 정합성이 통과(사용자 병합 승인 완료). D6가 이 순서 밖에서 먼저 통합된 것은 [D10](DECISION_REGISTER.md#d10--post-hoc-approval-of-direct-main-merges-decided-2026-12-20)으로 사후 승인했으며, 순서는 남은 후보(`X1-A`, `Studio R4`, `Graph G2-R3`)로 판정한다.
  2. **D6 안전 입증:** Allowlist Multi-Check 및 보수적 Scoped/Global digest가 동작하며, 미승인 명령 거부·정의/승인 무효화·실행 중 변경 거부·timeout 프로세스 종료·`unit-tests`/`ReviewBasis` 호환·입증 불가 시 보수적 무효화가 회귀로 입증. (D6 CLI/TUI 인수, 공개 계약 호환, Graph 통합 인수를 구분 확인.)
  3. **Plan Bootstrap 최소 동작:** 수기 JSON 전체 작성 없이 `task-plan@1` 호환 계획 초안을 생성·검증.
  4. **`G3-R2a` 인수:** 3탭 IA(D1·D3), Contextual Inspector, Blocker Queue, Graph/List 전환, 정식 `orchestrator-graph@1` Adapter(D2), Provider Registry 및 중립 픽셀 폴백(D8), Walnut 80개 PNG 해시 보존, 외부 네트워크 요청 0건·비활성 Studio 0프레임 통과.
  5. **`G3-R2b` 14개 보안 수용 통과:** [Decision Register D2](DECISION_REGISTER.md#d2--gui-integration-sequence-decided-with-conditions)의 14개 Read Bridge 보안 테스트 전 항목 PASS.
  6. **실제 저장소 Dogfooding 완주:** Orca 실제 저장소에서 `계획 초안 → Multi-Check 검증 → Read Bridge GUI 관측(Graph·Studio·Review & Audit) → CLI/TUI 승인 → 코드 수정 후 REAPPROVE` 1사이클 완주 및 증거 기록.
  7. **안전 경계 불변:** `Worker Dispatch Gate CLOSED`(감독 모드 게이트 밖의 경로, [D9](DECISION_REGISTER.md#d9--supervised-loop-gate-decided-2026-12-20--integrated-in-main)), `NFR-01` 구독 전용 기본, `EX0 Gate H` 무변경, Read/Command Bridge 분리 유지.

### Stage B — Evidence & Execution Foundation
- **목표:** 임시 JSON 한계를 해소하고 불변 증거·실행 권위 저장소·정식 Local/Global 검증 계약을 확립한다.
- **필수 범위:**
  - `EX0` 검증 완료(Gate H 통과) 및 독립 인수
  - `EX1` 단일 SQLite 권위 실행 저장소 (D5의 SQLite 제약 vs 단일 Command Service 책임 분리 평가 반영 여부는 별도 결정)
  - `E1` 불변 Evidence Ledger, Artifact 및 Candidate identity
  - Local Verification / Global Integration Verification의 정식 공개 계약 및 실제 검증·승인·실행 이력(실제 Activity Timeline의 선행 조건)
  - 정밀한 변경 영향 및 적용성 판단
  - GUI `Command Bridge`의 별도 승인된 설계 (Read Bridge와 분리)
- **선행 조건:** `EX0` 독립 인수 PASS, `EX1` 착수·이관 승인, `E1` 소유권 확정, 공개 계약 개정 승인. (Stage A와 설계·`EX0` 검증은 병렬 가능하나 선행 조건 없는 구현 착수 금지.)

### Stage C — Safe Agent Orchestration *(장기 목표)*
- **목표:** 구독 안전 경계 안에서 여러 AI 코딩 에이전트의 실행·증거·영향·재계획을 안전하게 통합한다.
- **필수 범위:**
  - Step 0 (`4-A`/`4-B`/`4-C`) 통과 및 별도 사용자 실행 승인 후 안전한 Multi-Agent 실행(`X1-B`)
  - 명시적 독립 실행 의도 등록 및 Multi-Provider Runtime 연동(Claude · Codex · Gemini+)
  - Goal Decomposition, Context Routing, Verified `Task ↔ Session / Worktree` Binding
  - Artifact 기반 변경 영향 분석, Evidence 기반 Invalidation, Early Cutoff, 선택적 Replanning
  - 모델별 비용·성능·성공률 기반 Routing 평가 (`FR-11`, Phase 4)
- **안전 경계:** 감독 모드 게이트([D9](DECISION_REGISTER.md#d9--supervised-loop-gate-decided-2026-12-20--integrated-in-main)) 밖에서는 `Worker Dispatch Gate`가 `CLOSED`인 상태에서 실제 Worker 실행을 절대 허용하지 않는다. 감독 모드 루프의 전송은 사람이 승인한 세션 안에서만 일어나며, Multi-Agent 실행(`X1-B`)의 선행 조건(Step 0 통과, 별도 사용자 실행 승인)을 대신하지 않는다.

---

## 3. Integration First 운영 원칙

개별 후보의 기능 확장보다 **승인 가능한 기존 후보의 인수 및 제품 `main` 통합**을 최우선한다.

- **Integration Train 운영:** 통합 담당이 기준선(`main`)과 후보 SHA를 고정 추적하고, 기존 `Integration Preflight`(`MERGE_ORDER.md`) 순서대로 누적 통합 후보를 관리한다.
- **검증 규율:** 작성자 검증과 독립 인수를 엄격히 구분하고, 플랫폼별 증거 적용 범위(Windows / macOS 비구분·구분 APFS / Linux)를 확인한다. 동일 코드·환경에서 이미 입증된 유효 증거(예: `YARD-01 R2` Windows headless 독립 PASS, `Studio R4` 유효 Mac 증거 대조분)는 재사용하여 불필요한 재감사·전체 회귀 반복을 피한다.
- **누적 조합 및 승인:** 개별 후보 PASS로 누적 통합 PASS를 대체하지 않으며, 동일 누적 후보의 조합 회귀와 사용자 병합 승인을 거친다. 기존 Worktree를 재사용하고 불필요한 Worktree 증식을 억제한다.
- **통합 흐름 목표:** 주 1회 이상 승인된 후보의 `main` 통합을 개발 흐름 목표로 삼는다. **이 목표는 안전성 Gate가 아니며**, 인수 실패·미승인 후보(`HOLD` 포함)를 목표 달성을 위해 병합하지 않는다. 승인 후보가 없으면 미통합 사유와 다음 해소 행동을 [Integration Board](INTEGRATION_BOARD.md)에 기록한다.
- **제한적 선행 통합 (`DECIDED`):** 문서 정합화(0A)와 YARD-01 R2(0B)의 로컬 누적·검증만 승인됐다. main 병합은 별도 승인 대상이다. X1-A 안전성 인수 후 Graph 실행 기록 결합과 D6 통합을 진행한다. Studio R4 선행 여부는 독립·플랫폼 인수 후 별도 결정한다.
  - **2026-12-20 사후 승인 (`DECIDED`, [D10](DECISION_REGISTER.md#d10--post-hoc-approval-of-direct-main-merges-decided-2026-12-20)):** `main`에는 0A·0B 외에 Plan Bootstrap(`b6508c83`)·D6(`b5a6f28c`)·감독 모드 루프 MVP가 들어 있다. PR 없이 반영된 9건을 묶음별로 사후 승인했고 남은 인수 조건은 유지한다. D6는 X1-A 안전성 인수 전에 통합됐으며, Stage A 종료 조건 1은 남은 후보의 순서로 판정한다. [MERGE_ORDER](integration/preflight/MERGE_ORDER.md)는 전제가 바뀐 행만 고쳤다.

### 3.1 현재 우선순위 (2026-12-25)

**개정 2026-12-26:** [PRD v0.4.1](PRD.md)의 인수 조건과 `main` `268046ef`, 열린 PR #26·#27, 같은 날 전달된 FR-07·PR #27·인수 하네스 보고를 대조해 순서를 고쳤다. PRD의 요구사항과 인수 조건은 그대로다.

[Decision Register D12](DECISION_REGISTER.md#d12--focus-on-verification-and-approval-decided-2026-12-25)에 따라 Orca가 제공하지 않는 핵심 요구사항 FR-06(NFR-06 포함)·FR-07·FR-08·FR-10의 인수를 우선한다. 아래 표는 감독 모드 인수 순서이며 §4는 제품 전체의 통합 의존 관계다. 두 경로의 승인과 판정은 분리한다. 기능별 분담은 [PRD §04](PRD.md#orca-제공-기능과의-분담-2026-12-25)에 있다.

**`main`에 반영된 선행 작업**

| 항목 | 반영 | 남은 확인 |
|---|---|---|
| [MMV-05](mvp-acceptance/macos-verification/VERIFICATION.md#6-finding) 잘린 `store.db` 보존 | [PR #22](https://github.com/10-19-hh/orca-orchestrator/pull/22) | macOS 두 APFS 유형 재실행 (9단계) |
| 검증 제한 30분·세션 옵션, 검증만 재개 | [PR #20](https://github.com/10-19-hh/orca-orchestrator/pull/20), [PR #23](https://github.com/10-19-hh/orca-orchestrator/pull/23) | 검증 대상 결합 결함 (1단계), Windows 실제 소요 시간 (9단계) |
| Orca 1.4.322 응답 해석, 인증·접속 변수 차단 | [PR #24](https://github.com/10-19-hh/orca-orchestrator/pull/24), [PR #25](https://github.com/10-19-hh/orca-orchestrator/pull/25) | 실제 호스트 확인 (8단계). 1.4.322는 후보 버전이다 |

**남은 순서**

PR #26(`f33aeb1f`)과 PR #27(`851561b5`)은 지적된 결함을 고치지 않은 상태로 2026-12-26 `main`에 병합됐다. `main` `baf6232e`에서 결함을 다시 재현했으므로 1·2단계는 새 PR로 진행한다. **1단계가 끝날 때까지 실제 Worker를 보내지 않는다.**

| 순서 | 할 일 | PRD | 완료 조건 |
|---|---|---|---|
| 1 | [PR #26](https://github.com/10-19-hh/orca-orchestrator/pull/26) 후속 수정 | FR-08·09 | 독립 검수(`4fef21f0`)의 P1 두 건을 고친다. ① 통과한 검증을 저장하지 못했을 때 보완 Worker를 보내지 않는다. ② 승인되지 않은 작업을 `reset`과 `run`으로 건너뛰고 다음 작업을 보내지 않는다. 같은 반례로 재검수한 뒤 병합한다 |
| 2 | [PR #27](https://github.com/10-19-hh/orca-orchestrator/pull/27) 후속 수정·재검수 | FR-06·NFR-06 | 독립 검수(`e00c86ba`)에서 테스트를 무력화해도 `clean`으로 판정하는 우회가 나왔다. 수정 방향은 [아래](#pr-27-수정-방향)에 있다. 1단계와 병행할 수 있다 |
| 3 | 루프 완료·승인 결함 수정 | FR-07·08 | [아래 결함 표](#루프-완료승인-결함)의 L-1~L-4를 고친다. `loop/engine.py`를 함께 바꾸므로 1단계 수정이 병합된 뒤에 시작한다 |
| 4 | FR-07 추적 엔진 재검수·병합 | FR-07 | 로컬 커밋 `11c12733`을 push하고 작성자와 다른 Provider가 재검수한다. 병합 전에 store 읽기를 `loop/`로 옮긴다([아래](#fr-07-엔진의-store-읽기)). 병합만으로 FR-07 인수를 충족하지 않는다 |
| 5 | 무결성·추적 판정을 루프와 승인에 연결 | FR-06·07·08·NFR-06 | [후속 통합 위치](https://github.com/10-19-hh/orca-orchestrator/blob/e00c86ba38630a15af54a0322fd8473e0a84c07a/docs/verification-integrity.md#한계와-후속-통합)를 따른다. 검증 전후, 검증 재개, 교차 리뷰, 최종 승인에서 판정한다. 위반이나 판정 불가면 별도 승인 없이 완료하지 않으며, 이를 이유로 보완 Worker를 자동으로 보내지 않는다. 예외 승인의 저장 방식은 구현 전에 정한다. PR #26 검수의 P2(승인이 검증 결과 내용에 묶이지 않음)와 P3(실행 중 계획의 검사를 빼도 승인됨)도 여기서 고친다 |
| 6 | Orca 설정 확인을 전송 조건에 추가 | FR-08·NFR-01 | [설정 4개](orca-1.4.322-compatibility.md#사람이-확인할-orca-설정)와 Orca 버전을 사람이 확인한 기록이 없으면 전송하지 않는다. 버전이 바뀌면 기록을 무효로 한다. 현재 게이트는 이 기록을 요구하지 않는다. 설정값을 자동으로 읽거나 차단 효과를 증명하는 기능은 아니다 |
| 7 | [실패 시나리오](mvp-acceptance.md#실패-시나리오) 판정 | FR-06·07·08·10 | 1~6단계가 병합된 한 커밋에서 가짜 Worker로 전부 재현한다. 정상 대조군과 차단 결과, 전송·승인 횟수를 기록한다. 독립 인수 하네스(로컬 커밋 `aa89fc9d`)를 push·검수한 뒤 실행 도구로 쓴다. 하네스에는 PRD보다 넓은 시나리오도 있으므로 전체 통과가 아니라 인수 절차의 표를 기준으로 판정한다 |
| 8 | [Orca 호스트 확인](orca-1.4.322-compatibility.md#7-windows와-macos에서-필요한-실측) | FR-02·08·NFR-05 | 1~4항(버전, `status`, 명령 스키마, 설정)은 읽기 전용이라 지금 시작할 수 있다. 최소 Worker 실행(6항)과 1.4.322 허용 여부는 각각 사람이 승인한다 |
| 9 | 플랫폼 회귀 | NFR-03 | 7단계와 같은 커밋의 전체 시험을 Windows에서 실행해 소요 시간과 제한값을 남긴다. MMV-05는 macOS 두 APFS 유형과 Linux에서 대조한다 |
| 10 | Windows에서 M6 실제 인수 | FR-06·07·08·10 | 1~9의 근거와 D9 세션 승인을 확인한다. M6-1·M6-2 각각 검증 → 실제 Codex 교차 리뷰 → 사람 승인을 거친다. 선행 작업 재검증, 세 요구사항 증거, `done`과 `loop status --json --summary` 출력, `review`의 최종 승인을 확인한다 |
| 11 | [인수 보고](mvp-acceptance-report.md) | 전체 | FR-06·07·08·10별 판정과 미확인 범위, Review r1 재리뷰 결과를 남긴다. 증거가 없는 항목은 통과로 집계하지 않는다 |

**순서를 바꾼 이유:** 이전 순서는 실제 인수 뒤에 실패 시나리오를 판정했다. 무결성 검사와 설정 확인이 루프에 없어 FR-06과 FR-08 시나리오는 지금 코드로 통과할 수 없다. 실제 인수를 먼저 하면 코드를 고친 뒤 실제 Worker를 다시 써야 한다. 그래서 고칠 것을 먼저 병합하고, 과금이 없는 시험을 앞에 둔다.

#### 루프 완료·승인 결함

독립 인수 하네스가 `main` `268046ef`에서 보고했고, 2026-12-26에 별도 스크립트로 Linux에서 가짜 Worker로 모두 재현했다. L-1~L-4는 PR #26~#28이 병합된 `baf6232e`에서도 남아 있다.

| ID | 하네스 | 재현한 동작 | 고칠 곳 |
|---|---|---|---|
| L-1 | FR07-04 | 작업과 연결되지 않은 필수 요구사항이 있어도 루프가 `done`이 된다. `review`는 승인을 막는다 | `loop/engine.py` 완료 판정 |
| L-2 | FR07-02B | M6-1 승인 뒤 store에서 M6-R2 증거를 지워도 `done`이 된다 | `loop/engine.py` 완료 판정 |
| L-3 | FR07-08 | 같은 요구사항에 내용이 다른 증거 행이 있어도 승인된다 | `loop/cross_review.py` `recorded_pass` |
| L-4 | 추가 리스크 | 정상 완주 뒤에도 `review`가 마지막 리뷰 실행을 `실행 중`으로 보고 최종 승인을 막는다. `handoff --observe`를 실행하면 풀린다 | 루프의 종료 관측을 `handoff@1`에도 기록 |
| A-1 | FR08-07B | 루프 밖 `approval@1`은 승인 뒤 결과의 `evidence`가 바뀌어도 유효하다 | `tasks/review.py`. 5단계의 P2와 함께 처리 |
| A-2 | FR08-04B | 루프 밖 `approval@1`은 승인 뒤 빈 커밋이 추가돼도 유효하다 | 결정 필요. PRD §08은 `HEAD`를 표시용으로 정했고 FR-08은 검증한 커밋이 바뀌면 재승인을 요구한다. 바꾸면 공개 계약 [C-3](INTEGRATION_BOARD.md#2-미해결-충돌-및-의사결정인수-대기-항목)에 걸린다. M6 교차 리뷰 루프는 이미 빈 커밋을 막으므로 M6를 차단하지 않는다 |

#### PR #27 수정 방향

상태는 `DECIDED`(사용자 결정 2026-12-26)이며 구현 전이다.

독립 검수가 보고한 우회 가운데 7가지를 `e00c86ba`에서 다시 재현했다. 제품 값이 틀려 실패하던 시험이 통과하거나 건너뛰어졌지만 엔진은 모두 `clean`으로 판정했다. `Required.run` 대입, 모듈 별칭을 통한 값 교체, `patch.object(...)` 별칭의 `start()`, 간접 참조 값 변경, 클래스 본문 안의 `del`, `if True:` 안의 skip 설정, `failureException` 교체다.

- **방향:** 우회 문법을 하나씩 추가하지 않는다. 기존 테스트 파일의 모듈·클래스 수준에 추가되거나 바뀐 실행문은 안전하다고 정한 형태만 `clean`으로 두고 나머지는 `review`로 보낸다. 정상 테스트 추가가 보류되는 비율도 함께 기록한다.
- **담당:** PR #27 작성 세션이 고치고, 우회를 찾은 검수 세션이 다시 검수한다. 검수자가 직접 고치면 독립 검수를 새로 구해야 한다.

#### FR-07 엔진의 store 읽기

상태는 `DECIDED`(사용자 결정 2026-12-26)이며 구현 전이다. D11은 바꾸지 않는다.

추적 엔진의 `store_reader.py`는 [D11](DECISION_REGISTER.md#d11--loop-sqlite-store-boundary--m4-3m5-stage-decided-2026-12-20)이 별도 결정 없이는 늘리지 않기로 한 `loop/` 밖의 store 소비자다.

- **결정:** 읽기를 `loop/`의 읽기 전용 함수로 옮기고, 엔진은 그 함수가 넘긴 값만 판정한다. D11 경계와 store 스키마 변경 범위가 `loop/` 안에 남는다.
- **채택하지 않은 대안:** `store_reader.py` 하나만 D11의 읽기 전용 예외로 승인한다. 수정량은 적지만 store 스키마가 바뀔 때 `loop/` 밖도 함께 고쳐야 한다.

#### M6-1 재실행 방법

상태는 `PROPOSED`이며 10단계 전에 사용자가 결정한다.

기존 세션에는 검증 재개용 지문이 없어 이어갈 수 없다. M6-1 결과물(`loop/summary.py`)은 이미 `main`에 있어 같은 계획을 새로 돌리면 구현할 내용이 없다. 전용 인수 브랜치에서만 M6-1 구현과 시험(`src/orca_orchestrator/loop/summary.py`, `tests/test_loop_summary.py`)을 제거하고, 그 커밋을 계획의 `base`로 삼아 M6-1·M6-2를 새 세션으로 완주하는 방법을 권한다. PRD와 계획을 바꾸지 않고 구현부터 리뷰까지 확인할 수 있다.

#### 유지하는 범위

**추가 개발 중단 (`DEFERRED`):** 픽셀 마당(YARD), 자체 사용량 화면(FR-03), 복구 기능 확장(FR-09). 기존 기능과 결함 수정은 유지하며, 인수 보고 뒤에 재개 여부를 다시 정한다.

**이번에 바꾸지 않은 것:** Stage A/B/C의 필수 범위와 종료 조건, 감독 모드 게이트(D9), Step 0 판정. GUI(`G3-R2a`·`G3-R2b`), X1-A JSON 트랙(Board C-1), `EX0`/`EX1`의 지속 여부는 이 결정에 포함되지 않으며 별도 사용자 결정이 필요하다. 이 항목들이 남아 있는 §4 Critical Path도 그대로 둔다.

인수 보고 후에는 Graph에서 요구사항별 증거와 승인 대기 사유를 읽는 기능을 먼저 검토하고, 다음으로 Walnut Studio의 관측 화면을 검토한다. GUI 착수와 계약 변경은 별도 결정 대상이다.

---

## 4. 수정된 Critical Path

```mermaid
flowchart LR
    IT["0. Integration Train 고정 (main d162b9f9 · 후보 SHA · Blocker 추적)"]

    subgraph G1["1. 기존 후보 인수·종결 (병렬, 유효 증거 재사용)"]
        Y1["0A 문서 → 0B YARD-01 R2 (Windows headless 독립 PASS) — main 반영 76b4b5f6, 사후 승인 D10"]
        G2["1B. Graph G2-R3 (33f6e75a) — 표적 독립 인수 PASS (dddef2ec) · 누적 통합 대기"]
        SR4["1C. Studio R4 Final (de16fb0f) — Mac 증거 대조 완료(절전·복귀 BLOCKED) + 최종화 독립 인수"]
        X1A["1D. X1-A R4 D4 (128a337f, Train HOLD) — D4 대안 B 구현 + IND-01/04/05 수정 + APFS + 독립 재인수"]
        D6R["1E. D6 Multi-Check (6173b243, main 반영·사후 승인 D10) — REAPPROVE·프로세스 귀속·POSIX·독립 검수 + 계약/Graph 정합"]
    end

    M["2. Preflight 순서 누적 통합 (조합 회귀 + 사용자 병합 승인)"]

    subgraph SA["3. Stage A 나머지 구현 (각 별도 승인 후)"]
        PB["3A. Plan Bootstrap (main 반영·사후 승인 D10) — macOS PASS · Linux·Windows W4 결과 대기"]
        R2A1["3B-1. G3-R2a Part 1 (25ed2833) — 공식 HANDOFF 확보 + 독립 인수"]
        R2A2["3B-2. G3-R2a Part 2 — 정식 Graph Adapter (G2-R3 PASS + 착수 승인 후)"]
    end

    R2B["4. G3-R2b Local Read Bridge (ADR-005 · 14개 보안 기준 · 별도 승인)"]
    FUP["5. 실제 저장소 Dogfooding → Stage A (First Useful Product) 완료"]

    subgraph SB["Stage B 병렬 트랙 (Stage A 비차단)"]
        EX0["EX0-R1 (9b02eade): 기존 553행 대조 → 1,810 완료 + 독립 인수"]
        EX1["EX1/E1: D5 책임 분리 평가 → 설계 확정 → 별도 구현 승인"]
        EX0 --> EX1
    end

    IT --> Y1 & G2 & SR4 & X1A & D6R & PB & R2A1
    Y1 & G2 & SR4 & X1A --> M
    D6R --> M
    M --> R2B
    G2 --> R2A2
    R2A1 --> R2A2 --> R2B
    PB & R2B --> FUP
```
