# Orca Orchestrator — Official Decision Register

이 문서는 Orca Orchestrator의 제품 방향, UX, 실행 안전성, 검증, 저장소 및 Provider 정책에 대한 **단일 권위 의사결정 기록**이다.

- **기준 제품 `main` SHA:** `41a50d6b9145ec820e59d7bbd81f10c7b2ae8fce`
- **정합화 기준일:** 2026-12-12
- **관계 문서:** 제품 목표·요구사항은 [PRD](PRD.md), 단계별 목표·종료 기준은 [Roadmap](ROADMAP.md), 후보별 최신 SHA·검증·Blocker 현황은 [Integration Board](INTEGRATION_BOARD.md), 공개 계약은 [Snapshot v1](snapshot-v1.md) 및 [Workspace Topology v1](workspace-topology-v1.md)을 따른다.
- **원칙:** 정책 채택(`DECIDED`)은 구현 완료(`IMPLEMENTED`)나 제품 통합(`INTEGRATED`)을 의미하지 않는다. 사용자 승인이 확인되지 않은 항목은 `PROPOSED` 또는 `PENDING APPROVAL`로 기록하며, 이번 문서 정합화는 기존 Gate·승인 정책·공개 계약·제품 코드를 변경하거나 Worker 실행을 승인하지 않는다.

---

## 1. 표준 상태 정의 및 경계 규칙

문서 전반에서 상태는 아래 10단계로만 표기한다. 독립 검수 판정(`REMEDIATION REQUIRED`)이나 통합 보류(`HOLD`) 같은 세부 판정어는 해당 표준 상태(`BLOCKED` 등)와 병기하여 의미를 보존한다.

| 상태 | 의미 |
|---|---|
| `PROPOSED` | 검토·제안 단계. 제품 정책이나 구현으로 확정되지 않음 |
| `DECIDED` | 제품 방향·정책으로 채택됨 (구현·통합 승인과는 별개) |
| `APPROVED FOR IMPLEMENTATION` | 범위·계약이 확정되어 구현 착수가 승인됨 |
| `IMPLEMENTED` | 후보 브랜치에 코드가 작성됨 (검증·인수 전) |
| `AUTHOR VERIFIED` | 작성자 검증 로그가 대상 SHA에 연결됨 (독립 인수 아님) |
| `INDEPENDENTLY ACCEPTED` | 동일 SHA에 대해 독립 검수 PASS를 획득함 (명시된 플랫폼·범위 한정) |
| `INTEGRATED` | 누적 조합 회귀 및 사용자 병합 승인을 거쳐 `main`에 통합됨 |
| `BLOCKED` | 선행 조건·결함(`REMEDIATION REQUIRED` 포함)·미승인 Gate 때문에 진행 불가 |
| `NOT RUN` | 해당 플랫폼·조건·절차의 시험이 실행되지 않음 |
| `DEFERRED` | 현재 단계에서 보류하고 후속 단계·별도 승인으로 이관함 |

**혼동 금지 규칙:**
1. 정책 채택 ≠ 구현 완료
2. 작성자 시험 통과 ≠ 독립 인수
3. 단위 테스트 통과 ≠ 실제 사용 검증
4. 개별 후보 PASS ≠ 누적 통합 PASS
5. GUI Provider 표시 ≠ 실제 Runtime 지원
6. 검증 명령 승인 ≠ 제품 변경 승인
7. 실험용 승인 ≠ `main` 병합 승인

---

## 2. 제품 비전 및 4대 논리적 그래프 모델 (`DECIDED`)

Orca의 장기 제품 방향은 단순한 Multi-Agent Terminal Manager 또는 Agent Harness가 아니라, **Goal-Anchored Graph Engineering Workspace**다. 장기적으로 Goal·Requirement, Task·실행 의존성, Agent·실행 상태, Artifact·변경 영향, Verification Evidence, Human Approval, 안전한 실행 제어 및 Evidence 기반 Replanning을 하나의 검증 가능한 흐름으로 연결한다.

| 논리적 그래프 | 책임 범위 | 현재 구현·저장 관계 (과장 금지) |
|---|---|---|
| **1. Goal / Requirement Graph** | 사용자 목표, 요구사항 ID, 수락 기준 및 충족 추적 | `main`(`41a50d6b`): 수기 `task-plan@1` JSON의 요구사항–작업 매핑만 존재. 자동 Goal Decomposition은 장기 목표(`Stage C`). |
| **2. Task / Execution Graph** | Task 의존 DAG, 준비/대기/실패 상태, 실행 시도·잠금·종료 근거 | `main`: 정적 DAG 검증·순차 로컬 검증·`handoff@1` 실행 기록·`orchestrator-graph@1` 읽기 전용 투영. 병렬 Worker 실행은 `BLOCKED` (`Worker Dispatch Gate CLOSED`). |
| **3. Artifact / Lineage Graph** | 변경 파일, `base` 대비 diff, 보호 경로, 향후 Candidate/Artifact 입력·산출 계보 | `main`: Git `base` 대비 변경 파일·`Task.paths` 매핑 및 도달성(`DEPENDENCY_IMPACT`) 표시만 존재. 정밀 Artifact Lineage·Early Cutoff는 `Stage B/C`. |
| **4. Evidence / Approval Graph** | 검증 체크 결과, digest 적용성, 독립 리뷰, 사용자 `ReviewBasis` CAS 승인 | `main`: 최신 1슬롯 `verification-results@1` + `approval@1` CAS. 불변 이력 원장(`E1`) 및 독립 교차 리뷰는 `Stage B/C`. |

> **저장소 경계 명시:** 위 4가지 그래프는 **논리적 관계 및 책임 구분**이며, 4개의 독립 Graph DB나 별도 저장 시스템을 구축하라는 의미가 아니다. 현재는 로컬 JSON 파일 + 순수 읽기 Projection(`snapshot@1`, `topology@1/@2`, `orchestrator-graph@1`)으로 동작하며, 향후 `Stage B`의 `EX1` 단일 SQLite 권위 저장소와 읽기 Projection으로 통합하는 방향을 따른다(`ADR-001`, `CR-001`).

---

## 3. D1~D8 공식 의사결정 대장

### D1 — Goal-Anchored Graph-First (`DECIDED` · 일부 `IMPLEMENTED` in `G3-R2a Part 1`)
- **결정:** 제품의 기본 진입점을 `Goal-Anchored Graph-First`로 채택한다.
  - `Workflow` 기본 화면, Goal 중심 작업 구조, Task 관계 및 검증 적용성, Graph/List 전환, `Agent Status Strip`, 사용자 중심 진행 상태.
  - **완료율 표기 원칙:** 실제 검증 증거가 있는 경우에만 완료·진행 수치를 표시하며 임의 퍼센트나 ETA를 생성하지 않는다.
  - **Studio 위상:** `Studio`(Walnut Pixel Art)는 중요한 실시간 관측 경험으로 보존하되, 제품 전체 작업 구조의 중심은 `Workflow`에 둔다.
  - **Agent Status Strip 정직성:** 현재 관측 자료의 출처와 시각을 정직하게 표시하며, 합성 데이터나 오래된 관측을 Live 상태로 표현하지 않는다.

### D2 — GUI Integration Sequence (`DECIDED WITH CONDITIONS`)
GUI 통합은 아래 4단계로 엄격히 분리하며 각 단계는 별도 승인 경계를 갖는다.

| 단계 | 범위 | 선행 조건 및 승인 경계 | 현재 상태 |
|---|---|---|---|
| **G3-R2a Part 1** | Workspace IA, Contextual Inspector, Blocker Queue, Graph/List, Provider Registry (합성 fixture) | 기존 자산·경계 보존 | `IMPLEMENTED` (`25ed2833`, 공식 HANDOFF 미확보 · 독립 인수 `NOT RUN`) |
| **G3-R2a Part 2** | 정식 `orchestrator-graph@1` Graph Adapter | **`G2-R3` 독립 인수 PASS + 별도 착수 승인** | `BLOCKED` |
| **G3-R2b** | `ADR-005` 기반 Local Read Bridge (실제 로컬 저장소 읽기 전용 조회) | **승인된 Producer·계약 + `ADR-005` + 별도 구현 승인** | `BLOCKED` / `DEFERRED` |
| **Command Bridge** | GUI 내 로컬 검증 실행·승인 쓰기·실행 제어 | `Stage B` + **별도 명령·인증 채널 승인** (Read Bridge와 완전 분리) | `DEFERRED` |

- **네트워크 경계:** `G3-R2a`는 외부 네트워크 요청 **0건** 원칙을 유지한다. `G3-R2b`에서만 승인된 **Loopback Read Bridge 요청**을 명시적으로 허용한다.
- **`G3-R2b` Local Read Bridge 14개 필수 보안 수용 기준 (`DECIDED`, Final Amendment §3):**
  1. Loopback 전용 바인딩 및 외부 인터페이스 접근 거부
  2. 허용 `Origin`/`Host` 검증 및 DNS rebinding 방어
  3. 사용자 승인 저장소 allowlist 강제
  4. 경로 정규화 및 traversal/symlink 우회 거부
  5. 고정 읽기 전용 CLI argv만 허용
  6. 임의 명령 및 인자 주입 거부
  7. 허용되지 않은 HTTP 메서드 및 쓰기 요청 거부 (`GET`·`shell=False` 단독 안전 간주 금지)
  8. 읽기 전후 제품 기록·DB·JSON·lock·승인 상태 무변경
  9. Timeout, 응답 크기 상한 및 프로세스 종료 관리
  10. `R3M-04` 민감한 로컬 오류 비노출
  11. 데이터 출처·시각·계약·scope 검증
  12. `UNBOUND` / `STALE` / `UNKNOWN` / `UNAVAILABLE` 정직 표시
  13. 실제 Worker 실행 0건
  14. 승인 상태 변경 0건

### D3 — Three Workspace Views (`DECIDED` · `IMPLEMENTED` in `G3-R2a Part 1`)
- **3대 주요 뷰:** `Workflow` (기본) · `Studio` · `Review & Audit`.
- **필수 UX 계약:**
  - Context-adaptive Sidebar (`Workflow` = Goal/Attention/Requirements, `Studio` = 방/관측 에이전트)
  - Contextual Inspector 4탭 (`Overview` / `Evidence` / `Impact` / `Review`) — 노드 단위 Evidence·Review 통합
  - Blocker & Attention Queue, Agent Status Strip, Developer Mode (`?dev=1` / Dev 토글)
  - 실제 상태와 `DEMO` 합성 상태의 명확한 구분 및 출처·관측 시각·적용 범위 표시
  - 전역 승인, 보호 경로, 미연결 변경은 `Review & Audit`에서 확인
- **금지 사항:** 실제 이벤트 원장 없이 가짜 `Activity Timeline` 생성 금지; 검증된 binding 없이 `Task ↔ Session` 추정 연결 금지; 가짜 실행 상태·가짜 승인 결과 금지.
- **자산 보존:** 기존 Walnut Studio와 캐릭터 에셋의 시각적 방향 및 바이트 무결성을 보존한다.

### D4 — Execution Identity & Supported Path Boundary (`DECIDED WITH CONDITIONS` · 정제 대안 B `DECIDED`, 구현 미완료)
- **실행 식별 및 충돌 범위 정책 (`DECIDED`, Windows·Mac 공통):**
  1. 동일 checkout·plan·Task는 기본 충돌 범위다.
  2. 결과 파일 경로가 다르다는 사실만으로 독립 실행을 인정하지 않는다.
  3. Rename 및 경로 별칭을 통한 중복 실행을 허용하지 않는다.
  4. 실행 종료가 불확실하면 Fail Closed 한다.
  5. 확인된 정상 종료 후에는 기존 계약에 따른 재실행을 허용한다.
  6. 명시적 독립 실행 의도 등록은 `EX1` 이후로 이관한다.
  7. `X1-A` JSON 임시 계층의 추가 기능 확장을 중단하되, 레거시 기록 누락·중복 시작·상태 무결성 위반은 단순 Known Limitation으로 종료하지 않는다. 잔여 항목은 4범주(안전 불변식 위반 / 제품 계약 위반 / 정책 수용 제한 / EX1 이관)로 분류하고 Windows 최종 검증·양쪽 APFS·독립 인수·병합 승인 조건을 유지한다.
- **정제된 대안 B — 외부 Executor 지원 경로 정책 (`DECIDED` 2026-12-12, 구현 완료와 구분):**
  1. 외부 Executor의 신규 결과 경로는 Windows/POSIX 공통 **checkout 루트 직하**만 지원한다.
  2. 하위 디렉터리 및 checkout 외부의 신규 외부 Executor 실행은 거부한다.
  3. 기존 Legacy 기록(하위 디렉터리 포함)의 탐색 및 차단은 유지한다.
  4. 로컬 `verify`/`flow`/`review`의 기존 경로 호환성은 안전성이 입증되는 범위에서 유지한다.
  5. 일반화된 실행 식별 및 저장 위치 지원은 `EX1`으로 이관한다.
  6. 기존 하위 디렉터리 시험의 검증 목적을 보존하는 분리 갱신을 허용한다.
  7. 경로 제한만으로 경쟁 안전성이 입증됐다고 간주하지 않으며, 실행 기록 누락을 정상 종료 근거로 사용하지 않는다.
- **별도 구현·인수 유지 과제 (구현 미완료):**
  - 실제 OS 핸들/`dir_fd` 동시성 안전성 구현 및 검증
  - Windows Targeted Re-Acceptance (`128a337f`, `REMEDIATION REQUIRED`) 잔여 결함 수정 및 재인수: `IND-01`(부분 완화, 근본 핀 결함 미해소), `IND-04`(실제 디렉터리 핀 실패 및 중복 시작), `IND-05`(`MAX_ATTEMPTS`와 참조 기록 충돌에 따른 영구 차단). (`IND-02`는 Windows NTFS 독립 검수에서 해소 확인.)
  - Mac 비구분·구분 APFS 실기 검증(`NOT RUN`) 및 독립 재인수 PASS.
  - 본 정책 확정은 문서 수준 결정이며 제품 코드 수정이나 Worker 실행을 승인하지 않는다.

### D5 — EX0 / EX1 Architecture Boundary (`DECIDED` Gate 유지 / `DEFERRED` 정책 변경)
- **확정 유지:** `EX0` Gate H 및 기존 Mutation 검증 정책은 변경하지 않는다. 기존 안전 불변식, Finding, Mutation 증거를 보존하며 이전 `1,808` 실행(`1748945`)과 최신 `1,810`(+기준선 10 = `1,820`, `9b02eade`) 계획을 구분한다.
- **EX1 아키텍처 검토 방향 (`PROPOSED` 평가 대상):**
  - SQLite 제약 및 트랜잭션: 구조적 불변식과 원자성
  - 단일 Command Service: 복합 상태 전이 및 정책
  - Evidence Ledger (`E1`): 검증·승인·실행 기록의 적용성
- **금지 경계:** 기존 JSON 임시 계층에 EX1 전체 책임을 선행 구현하지 않는다. 검증 정책 변경, 임의 Mutation 수 축소, Gate 완화, EX1 구현 착수는 별도 승인 전 금지한다.

### D6 — Multi-Check & Verification Applicability (`DECIDED` 대안 B · `IMPLEMENTED` / 일부 실측 확인 in `6173b243`, 독립 검수 `NOT RUN`)
- **채택 정책 (대안 B — 사용자 승인 Allowlist + 보수적 Scoped/Global Digest):**
  - 사용자 승인 Allowlist (`check-allowlist@1` + 별도 승인 기록 `check-approval@1`), 기존 내장 `unit-tests` 100% 호환, 복수 검증 명령 지원.
  - `scope: global` 기본값, `role: local` 한정 `scope: scoped` 명시적 opt-in.
  - 검증 정의·실행파일 내용 동일성, 입력·공유 설정·의존성·환경 지문 결합, 승인된 정의 변경 시 실행 재승인 요구.
  - 입력 의존성 미입증 시 보수적 무효화(`SOURCE_UNKNOWN`), 실행 중 변경 검출 및 저장 시점(`results_lock`) 재검증, timeout·프로세스 트리 종료 확인 및 `RunEnd.UNKNOWN`(`CHECK_RUN`) 유지, 민감정보 비노출, `ReviewBasis` CAS 유지.
  - **의미 구분:** `Local PASS` ≠ `Global PASS` ≠ `최종 승인`; `Global Digest` 입력 범위 ≠ 실제 검증 명령의 테스트 커버리지.
- **공식 기록된 현재 제한사항 (8건):**
  1. `Scoped` 입력 선언의 불완전성 (선언은 사용자 주장이며 완전성을 자동 증명하지 못함)
  2. 실행 중 원복(ABA) 변경 미탐지
  3. Windows 프로세스 귀속 및 추적 안전성 집중 검증 대기 (`NOT RUN`)
  4. POSIX(macOS/Linux) 및 GUI 실측 미검증 (`NOT RUN`)
  5. Graph CLI `--checks` 미지원
  6. `orchestrator-graph@1`의 `GLOBAL_DIGEST_STALE` 의미 충돌 (per-check scoped digest와 기존 전역 stale 라벨)
  7. `verification-results@1`의 per-check `source_digest`/`check_digest` 의미 변화
  8. `approval@1.source_digest`의 기존 Python 범위 유지 (전역 비-Python 파일은 `changes_digest`·`evidence_digest`에 의존)
- **인수 분리 및 비목표:** D6 자체 CLI/TUI 인수, 기존 공개 계약 호환, Graph 통합 인수를 분리한다. 별도 계약 승인 전 공개 스키마·의미를 임의 변경하지 않는다. 범용 자동 Invalidation, Artifact Lineage 기반 부분 무효화, Early Cutoff 및 자동 Replanning은 `Stage B/C`로 유지한다.

### D7 — Subscription-First Execution (`DECIDED` NFR-01 유지 / `DEFERRED` BYOK)
- 기존 `NFR-01`과 `Worker Dispatch Gate CLOSED`를 유지한다.
- 구독 기반 실행을 기본값으로 하며, 자동 API Key fallback, 자동 종량제 과금, 자동 Credit fallback을 금지한다.
- BYOK 및 명시적 API 실행 모드는 향후 별도 opt-in 설계와 사용자 승인 대상으로만 유지한다.
- 모델·Provider 추가가 새로운 과금 방식의 자동 승인을 의미하지 않는다.

### D8 — Provider Presentation (`DECIDED` · `IMPLEMENTED` in `G3-R2a Part 1`)
- `Provider Presentation Registry`를 채택한다: `Claude`, `Codex`, `Gemini` 식별 지원 및 미지원 Provider의 중립 표시·픽셀 폴백(무음 누락 금지).
- `Provider`, `Model`, `Session`, `Execution` identity를 명확히 구분하고 원본 Provider 식별 정보를 보존한다.
- GUI 렌더링 지원은 실제 Runtime 연동이나 Worker Dispatch 지원과 별개이며 혼동 표현을 금지한다.
- 기존 Walnut 및 캐릭터 에셋 보존을 유지한다.

---

## 4. 선행 아키텍처 결정 참조 (CR-001~005 · ADR-001~006)

아래 선행 결정은 해당 설계 브랜치에 원문이 보존되어 있으며 본 Register와 정합한다.

| 참조 ID | 출처 브랜치 / SHA | 요약 | 상태 |
|---|---|---|---|
| **CR-001~005** | `design/core-reliability` (`77a5b189`) | SQLite 단일 로컬 Core authority(CR-001), 공통 Command Service(CR-002), durable intent/UNKNOWN(CR-003), Result fence·attempt Worktree(CR-004), Local/Global 2단계 검증(CR-005) | `PROPOSED` / `DECIDED` (설계 기준; 구현 미승인) |
| **ADR-001~006** | `design/cross-layer-adr` (`bd9244bb`) | 저장·트랜잭션(001), 상태 소유권·동시성(002), 실행 식별·fencing(003), 교차 평면 투영 일관성(004), GUI Read/Command Bridge 분리(005), 복구·내결함성(006) | `PROPOSED` (`ADR-005` Read Bridge는 `G3-R2b` 기준선) |
| **E0 / E1** | `design/evidence-ledger` (`b3aa7d4c`) | Append-only Evidence Ledger 스키마 제안 (EX0/EX1 통합 대상) | `PROPOSED` |
| **EX1-P0** | `design/ex1-integration-preparation` (`717306ea`) | JSON → SQLite 단일 writer 점진 전환 계획 (`T1`–`T9`) | `PROPOSED` (EX0 완료·승인 대기) |
| **Preflight** | `design/product-integration-preflight` (`c128ca6d`) | 6개 후보 충돌 조사 및 `MERGE_ORDER.md` 통합 순서 | `DECIDED` ([0A·0B 제한적 순서 변경](integration/preflight/MERGE_ORDER.md) 반영) |

---

## 5. 정합화 변경 이력

| 일자 | 변경 요약 | 근거 |
|---|---|---|
| 2026-12-12 | D1~D8, 제품 비전(4대 논리적 그래프), D6 8대 제한사항, 10단계 표준 상태 및 선행 CR/ADR 인덱스를 단일 권위 문서로 정합화 | Decision Reconciliation, Final Amendment, D6 결정안, 최신 후보 자료 |
| 2026-12-12 | D4 정제 대안 B 제품 정책 확정(`DECIDED`, 구현 완료와 구분), `X1-A` Windows 독립 재검수(`REMEDIATION REQUIRED`: `IND-01`/`02`/`04`/`05`), `YARD-01 R2`, `D6` 실측·미검증 범위 및 `G3-R2a Part 1` HANDOFF 경계 반영 | Documentation Reconciliation Finalization 지시, `5513d221`, `128a337f`, `6173b243`, `25ed2833` |
| 2026-12-12 | X1-A 이전 0A 문서 정합화 → 0B YARD-01 R2 로컬 누적·조합 검증만 승인. Graph 실행 기록 결합과 D6 통합은 X1-A 안전성 인수 이후로 유지. Studio R4는 독립·플랫폼 인수 후 선행 여부 별도 결정 | 사용자 제한적 순서 변경 승인. main 병합·Push 미승인, Stage A 종료 조건과 Gate 유지 |
