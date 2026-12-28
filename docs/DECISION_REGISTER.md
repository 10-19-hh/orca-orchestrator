# Orca Orchestrator — Official Decision Register

이 문서는 Orca Orchestrator의 제품 방향, UX, 실행 안전성, 검증, 저장소 및 Provider 정책에 대한 **단일 권위 의사결정 기록**이다.

- **기준 제품 `main` SHA:** `baf6232e7a02cb5088dece58e1d0406d527db0f7` (PR #28, 2026-12-26). 제품 코드는 `d162b9f9` 이후 PR #20·#22~#27로 바뀌었다. 각 결정의 당시 기준선은 유지한다.
- **정합화 기준일:** 2026-12-26 (직전 2026-12-25)
- **관계 문서:** 제품 목표·요구사항은 [PRD](PRD.md), 단계별 목표·종료 기준은 [Roadmap](ROADMAP.md), 후보별 최신 SHA·검증·Blocker 현황은 [Integration Board](INTEGRATION_BOARD.md), 공개 계약은 [Snapshot v1](snapshot-v1.md) 및 [Workspace Topology v1](workspace-topology-v1.md)을 따른다.
- **원칙:** 정책 채택(`DECIDED`)은 구현 완료(`IMPLEMENTED`)나 제품 통합(`INTEGRATED`)을 의미하지 않는다. 사용자 승인이 확인되지 않은 항목은 `PROPOSED` 또는 `PENDING APPROVAL`로 기록하며, 이번 문서 정합화는 기존 Gate·승인 정책·공개 계약·제품 코드를 변경하거나 Worker 실행을 승인하지 않는다. 2026-12-20의 D9~D11도 제품 코드와 Step 0 판정을 바꾸지 않으며, D9는 개별 Worker 실행을 승인하지 않는다(전송마다 사람의 세션 승인이 필요하다).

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
| **1. Goal / Requirement Graph** | 사용자 목표, 요구사항 ID, 수락 기준 및 충족 추적 | `main`(`baf6232e`): `task-plan@1` JSON의 요구사항–작업 매핑과 Plan Bootstrap의 `task-plan@1` 호환 초안 생성(`b6508c83`). 자동 Goal Decomposition은 장기 목표(`Stage C`). |
| **2. Task / Execution Graph** | Task 의존 DAG, 준비/대기/실패 상태, 실행 시도·잠금·종료 근거 | `main`: 정적 DAG 검증·순차 로컬 검증·`handoff@1` 실행 기록·`orchestrator-graph@1` 읽기 전용 투영, 감독 모드 루프의 사람 승인 세션 안 Worker 전송(D9). 비감독 경로(`preflight`·`WorkDispatcher`)의 Worker 실행과 Stage C Multi-Agent 실행은 `BLOCKED` (`Worker Dispatch Gate CLOSED`). |
| **3. Artifact / Lineage Graph** | 변경 파일, `base` 대비 diff, 보호 경로, 향후 Candidate/Artifact 입력·산출 계보 | `main`: Git `base` 대비 변경 파일·`Task.paths` 매핑 및 도달성(`DEPENDENCY_IMPACT`) 표시만 존재. 정밀 Artifact Lineage·Early Cutoff는 `Stage B/C`. |
| **4. Evidence / Approval Graph** | 검증 체크 결과, digest 적용성, 독립 리뷰, 사용자 `ReviewBasis` CAS 승인 | `main`: 최신 1슬롯 `verification-results@1` + `approval@1` CAS, D6 Multi-Check(`b5a6f28c`). 루프 store의 `reviews`·`approvals`·`evidence` 표는 루프 운영 기록이며 권위가 아니다(D11). 불변 이력 원장(`E1`) 및 독립 교차 리뷰는 `Stage B/C` (M5 교차 리뷰는 감독 모드 한정 선행 구현, D11). |

> **저장소 경계 명시:** 위 4가지 그래프는 **논리적 관계 및 책임 구분**이며, 4개의 독립 Graph DB나 별도 저장 시스템을 구축하라는 의미가 아니다. 현재는 로컬 JSON 파일 + 순수 읽기 Projection(`snapshot@1`, `topology@1/@2`, `orchestrator-graph@1`)으로 동작하며(감독 모드 루프의 운영 상태만 루프 전용 비권위 SQLite store에 둔다 — D11), 향후 `Stage B`의 `EX1` 단일 SQLite 권위 저장소와 읽기 Projection으로 통합하는 방향을 따른다(`ADR-001`, `CR-001`).

---

## 3. D1~D12 공식 의사결정 대장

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
- **루프 store와의 관계 (2026-12-20):** 감독 모드 루프의 SQLite store는 EX1 착수가 아니며 이 금지 경계를 바꾸지 않는다(D11).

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
- **통합 (2026-12-20 기록):** `main` `b5a6f28c`(루프 M2-2-1 경유)로 `INTEGRATED`. Preflight 순서 밖 통합은 D10으로 사후 승인했으며, 위 제한사항과 아래 인수 분리 조건, Board C-3은 그대로 남는다.
- **인수 분리 및 비목표:** D6 자체 CLI/TUI 인수, 기존 공개 계약 호환, Graph 통합 인수를 분리한다. 별도 계약 승인 전 공개 스키마·의미를 임의 변경하지 않는다. 범용 자동 Invalidation, Artifact Lineage 기반 부분 무효화, Early Cutoff 및 자동 Replanning은 `Stage B/C`로 유지한다.

### D7 — Subscription-First Execution (`DECIDED` NFR-01 유지 / `DEFERRED` BYOK)
- 기존 `NFR-01`과 `Worker Dispatch Gate CLOSED`를 유지한다. `Worker Dispatch Gate CLOSED`가 적용되는 경로와 감독 모드 루프 게이트의 범위는 D9를 따른다.
- 구독 기반 실행을 기본값으로 하며, 자동 API Key fallback, 자동 종량제 과금, 자동 Credit fallback을 금지한다.
- BYOK 및 명시적 API 실행 모드는 향후 별도 opt-in 설계와 사용자 승인 대상으로만 유지한다.
- 모델·Provider 추가가 새로운 과금 방식의 자동 승인을 의미하지 않는다.

### D8 — Provider Presentation (`DECIDED` · `IMPLEMENTED` in `G3-R2a Part 1`)
- `Provider Presentation Registry`를 채택한다: `Claude`, `Codex`, `Gemini` 식별 지원 및 미지원 Provider의 중립 표시·픽셀 폴백(무음 누락 금지).
- `Provider`, `Model`, `Session`, `Execution` identity를 명확히 구분하고 원본 Provider 식별 정보를 보존한다.
- GUI 렌더링 지원은 실제 Runtime 연동이나 Worker Dispatch 지원과 별개이며 혼동 표현을 금지한다.
- 기존 Walnut 및 캐릭터 에셋 보존을 유지한다.

### D9 — Supervised Loop Gate (`DECIDED` 2026-12-20 · `INTEGRATED` in `main`)
- **결정 (선택지 8-A):** 감독 모드 루프 게이트(`src/orca_orchestrator/loop/gate.py`)를 `Worker Dispatch Gate`와 **별개의 실행 경로**로 공식화한다. Step 0 판정은 바꾸지 않는다.
- **게이트 범위:** 아래를 모두 충족할 때만 `worker-start`를 보낸다([loop-m1 전송 조건](loop-m1.md#전송-조건-감독-모드-게이트), `tests/test_loop.py` GateTest).
  1. 사람이 승인한 루프 세션(`loop start`)과 그 상한(작업 수·시간) 이내
  2. 허용 목록(`loop allow`)의 worktree 안에서 실행
  3. Provider별 과금 확인 기록(`loop confirm-billing`)
  4. 기존 `DispatchGuard` 조건: Orca 터미널 바인딩, Runtime 연결, 확인한 Orca 버전, 이 프로세스에 API 키 변수 없음, 구독 인증만, 자동 재시도 없음, 사용량 대기 없음
  5. 첫 지시 전 작업 트리에 커밋하지 않은 변경 없음
  - 항상 금지: API 키 전환, 추가 크레딧 구매, 승인 없는 병합·push·배포, 허용 목록 밖 전송.
- **`Worker Dispatch Gate CLOSED`의 뜻:** 비감독 경로(`preflight`, `WorkDispatcher`)가 닫혀 있다는 뜻이다. 코드에서도 `DispatchPolicy.real_dispatch_enabled` 기본값은 `False`이고 `WorkDispatcher.dispatch`는 전송하지 않는다(`src/orca_orchestrator/orca/dispatch.py`).
- **Step 0 판정 불변:** [PRD §07](PRD.md#07--step-0-기술-타당성-게이트)의 4-A `CONDITIONAL`, 4-B `PARTIAL`, 4-C 보류를 그대로 둔다.
  - 루프는 과금 확인 기록이 완전하면 `DispatchGuard`에 `experiment_4a_status="PASSED"`를 넘긴다(`loop/gate.py`의 정책 구성). 이것은 루프 범위의 자기 확인 대입이며 **Step 0 4-A PASS가 아니다.**
  - 루프의 실제 전송 기록(M1-9 Claude 2026-12-14, M2 1차 Codex)은 PRD §07에 "감독 모드 관측"으로만 기록하고 Step 0 판정 근거로 쓰지 않는다. 측정 격리와 사용량 변화 측정이 없기 때문이다.
- **한계:** 구독 외 과금 배제는 루프가 관측하지 못한다. 과금 확인 기록은 사람의 진술이며 기록 시각과 함께 보인다(`loop/gate.py` 머리말 "Nothing here can observe billing").
- **Stage 관계:** Roadmap Stage A 종료 조건 7과 Stage C 안전 경계의 `Worker Dispatch Gate CLOSED`는 감독 모드 게이트 밖의 경로에 적용한다. Stage C Multi-Agent 실행(`X1-B`)의 선행 조건(Step 0 통과, 별도 사용자 실행 승인)은 바뀌지 않는다.
- **근거:** 사용자 결정 2026-12-20, [C-8 선택지](integration/C8_C10_OPTIONS.md#c-8--감독-모드-루프의-실제-전송-vs-worker-dispatch-gate-closed).

### D10 — Post-hoc Approval of Direct `main` Merges (`DECIDED` 2026-12-20)
- **결정 (선택지 9-B · 범위 M-2):** PR 없이 `main`에 반영된 first-parent 커밋 9개를 묶음별로 사후 승인한다. 각 묶음의 남은 인수 조건은 그대로 둔다. 9개는 `git log --first-parent 41a50d6b..450de414` 중 GitHub에 연결된 PR이 없는 커밋 전부다.

| 묶음 | `main` 커밋 (날짜) | 병합 주체 | 남은 조건 (그대로 유지) |
|---|---|---|---|
| 0A·0B | `ba77961d` · `76b4b5f6` · `02e8dd00` (2026-12-12) | 커미터 `edgar-1019`, 직접 push | `YARD-01 R2` 실제 터미널·macOS/Linux `NOT RUN`, Studio R4와의 조합 |
| 루프 M1-9 | `34024ef2` (2026-12-14) | 커미터 `edgar-1019` | 당시 인수 기록 미반영. [M6 진행 기록](mvp-progress.md) 기준 실제 인수 미완주·독립 인수 `NOT RUN` |
| Plan Bootstrap | `b6508c83` (2026-12-14) | 커미터 `edgar-1019` | Windows W4 결과 저장소 보존, Linux 플랫폼 인수 `NOT RUN` |
| M2-C-1 `loop check-plan` | `1951e39d` (2026-12-14) | 커미터 `edgar-1019` | 루프 MVP 독립 인수 `NOT RUN` |
| D6 | `b5a6f28c` (2026-12-15) | 커미터 `Claude` (사용자 지시, 2026-12-20 사용자 확인) | Board C-3, `REAPPROVE`, Windows 프로세스 귀속, GUI·POSIX 실측, 공식 HANDOFF, 독립 검수 |
| X1-A 시험 목록 | `ec25c5c1` (2026-12-15) | 커미터 `Claude` (사용자 지시, 2026-12-20 사용자 확인) | Board C-1 (X1-A JSON 트랙 지속 여부) |
| M3-1-1 SQLite store 골격 | `582d1edd` (2026-12-15) | 커미터 `Claude` (사용자 지시, 2026-12-20 사용자 확인) | D11 경계 |

- **상태 표기:** 위 항목의 `INTEGRATED`는 "사후 승인"을 함께 적는다(예: D6 "`INTEGRATED`(사후 승인, D10) · 인수 조건 미충족"). §1의 10단계 상태는 바꾸지 않는다. 병합 전후 회귀는 작성자 기록(Plan Bootstrap 병합본 Linux 647 통과·62 스킵, D6 병합본 Linux 686 통과·64 스킵, M2 1차 Windows 656 통과 — [loop-m2](loop-m2.md))이며 독립 조합 회귀가 아니다.
- **Stage A 종료 조건 1:** D6가 Preflight 순서(X1-A 안전성 인수 후 통합)를 벗어난 것은 이 사후 승인으로 받아들인다. 조건 1의 순서는 남은 후보(`X1-A`, `Studio R4`, `Graph G2-R3`)로 판정한다. 조건 2(D6 안전 입증)와 3(Plan Bootstrap 최소 동작)은 그대로 판정 대상이다.
- **MERGE_ORDER:** 전제가 바뀐 행(머리말, 0A·0B, 2C, Plan Bootstrap·루프 MVP 행 추가)만 고친다(범위 M-2). 1(X1-A), 2A, 2B, 3, 4는 그대로 둔다.
- **근거:** 사용자 결정 2026-12-20, [C-9 선택지](integration/C8_C10_OPTIONS.md#c-9--pr-없는-main-반영과-통합-순서-변경).

### D11 — Loop SQLite Store Boundary & M4-3/M5 Stage (`DECIDED` 2026-12-20)
- **결정 (선택지 10-A):** 감독 모드 루프의 SQLite store(`src/orca_orchestrator/store/`, `store.db`)는 **루프 전용 운영 상태 저장소이며 권위가 아니다.**
  - 제품 기록(계획 `task-plan@1`, 결과 `verification-results@1`, 실행 기록 `handoff@1`, `approval@1`)의 권위는 기존 JSON 파일에 그대로 있다.
  - store는 공개 계약이 아니다.
  - **소비자 경계:** store를 읽거나 쓰는 모듈을 `loop/` 밖(`verify`, `flow`, `review`, TUI, Graph)으로 늘리지 않는다. 늘리려면 별도 결정이 필요하다.
  - **적용 (사용자 결정 2026-12-26):** FR-07 추적 엔진은 예외로 두지 않는다. store 읽기는 `loop/`의 읽기 전용 함수로 옮기고 엔진은 넘겨받은 값만 판정한다([Roadmap](ROADMAP.md#fr-07-엔진의-store-읽기)).
  - **EX1과의 관계:** EX1을 대체하거나 앞당기지 않는다. D5의 EX1 구현 착수 금지와 Roadmap Stage B 선행 조건(`EX0` 독립 인수 PASS, `EX1` 착수·이관 승인)은 그대로다. EX1이 생기면 루프 store는 JSON과 같은 이관 원천의 하나로 취급한다.
  - **남은 설계 차이:** store는 WAL을 쓰고(`docs/store.md`), `design/core-reliability` `STORAGE.md`는 `journal_mode=DELETE`를 권했다. 이 차이와 스키마 차이는 EX1에서 정리할 과제로 남긴다. `docs/store.md`가 WAL 근거로 든 MVP_PLAN M3-1 원문은 이 저장소에 없다.
- **결정 (선택지 S-1):** M4-3 다중 Provider 배정과 M5 교차 리뷰는 Stage C(Multi-Provider Runtime 연동, 독립 교차 리뷰)의 **감독 모드 한정 선행 구현**으로 둔다.
  - Stage C 필수 범위나 종료 조건을 충족한 것으로 보지 않는다. Step 0을 통과하지 않았고, 리뷰 모델 ID는 Worker 자기 보고이며 사람이 `--models-checked`로 확인한다.
  - 실제 사용은 D9 게이트 안에서만 한다.
- **Roadmap 매핑:** 감독 모드 루프 MVP는 "Stage A 보조 도구(Dogfooding)"이며, M4-3·M5는 위의 Stage C 선행 구현이다.
- **근거:** 사용자 결정 2026-12-20, [C-10 선택지](integration/C8_C10_OPTIONS.md#c-10--루프-sqlite-storem3다중-providerm4-3교차-리뷰m5-vs-roadmap-stage-bc).

### D12 — Focus on Verification and Approval (`DECIDED` 2026-12-25)
- **결정:** 자체 개발은 Orca가 제공하지 않는 FR-06(NFR-06 포함)·FR-07·FR-08·FR-10에 집중하고, 이 네 요구사항의 실제 인수를 먼저 끝낸다. 순서는 [Roadmap §3.1](ROADMAP.md#31-현재-우선순위-2026-12-25)을 따른다.
- **추가 개발 중단 (`DEFERRED`):** 픽셀 마당(YARD), 자체 사용량 화면(FR-03), 복구 기능 확장(FR-09). 기존 기능은 지우지 않고 결함 수정은 계속한다. 인수 보고 뒤에 재개 여부를 다시 정한다.
- **바꾸지 않는 것:** 요구사항 ID와 인수 조건, D9 감독 모드 게이트, Step 0 판정, `NFR-01`, Stage A/B/C 종료 조건. GUI(D1~D3), X1-A JSON 트랙(Board C-1), `EX0`/`EX1`(D5)의 지속 여부는 이 결정에 포함되지 않는다.
- **근거의 한계:** Orca 기능은 공식 문서와 변경 내역(1.4.322까지, 개별 릴리스 노트는 일부만)으로만 확인했고 실행해 보지 않았다. 요구사항별 비교는 [PRD §04](PRD.md#orca-제공-기능과의-분담-2026-12-25)에 있다. Orca가 검증이나 교차 리뷰를 강제하는 기능을 내놓으면 이 결정을 다시 검토한다.
- **근거:** 사용자 결정 2026-12-25 (기능 비교와 수정 방향에 동의).

---

## 4. 선행 아키텍처 결정 참조 (CR-001~005 · ADR-001~006)

아래 선행 결정은 해당 설계 브랜치에 원문이 보존되어 있으며 본 Register와 정합한다.

| 참조 ID | 출처 브랜치 / SHA | 요약 | 상태 |
|---|---|---|---|
| **CR-001~005** | `design/core-reliability` (`77a5b189`) | SQLite 단일 로컬 Core authority(CR-001), 공통 Command Service(CR-002), durable intent/UNKNOWN(CR-003), Result fence·attempt Worktree(CR-004), Local/Global 2단계 검증(CR-005) | `PROPOSED` / `DECIDED` (설계 기준; 구현 미승인) |
| **ADR-001~006** | `design/cross-layer-adr` (`bd9244bb`) | 저장·트랜잭션(001), 상태 소유권·동시성(002), 실행 식별·fencing(003), 교차 평면 투영 일관성(004), GUI Read/Command Bridge 분리(005), 복구·내결함성(006) | `PROPOSED` (`ADR-005` Read Bridge는 `G3-R2b` 기준선) |
| **E0 / E1** | `design/evidence-ledger` (`b3aa7d4c`) | Append-only Evidence Ledger 스키마 제안 (EX0/EX1 통합 대상) | `PROPOSED` |
| **EX1-P0** | `design/ex1-integration-preparation` (`717306ea`) | JSON → SQLite 단일 writer 점진 전환 계획 (`T1`–`T9`) | `PROPOSED` (EX0 완료·승인 대기; 루프 store는 이관 원천의 하나 — D11) |
| **Preflight** | `design/product-integration-preflight` (`c128ca6d`) | 6개 후보 충돌 조사 및 `MERGE_ORDER.md` 통합 순서 | `DECIDED` ([0A·0B 제한적 순서 변경](integration/preflight/MERGE_ORDER.md) 반영, 2026-12-20 D10 사후 승인에 맞춰 전제가 바뀐 행 갱신) |

---

## 5. 정합화 변경 이력

| 일자 | 변경 요약 | 근거 |
|---|---|---|
| 2026-12-12 | D1~D8, 제품 비전(4대 논리적 그래프), D6 8대 제한사항, 10단계 표준 상태 및 선행 CR/ADR 인덱스를 단일 권위 문서로 정합화 | Decision Reconciliation, Final Amendment, D6 결정안, 최신 후보 자료 |
| 2026-12-12 | D4 정제 대안 B 제품 정책 확정(`DECIDED`, 구현 완료와 구분), `X1-A` Windows 독립 재검수(`REMEDIATION REQUIRED`: `IND-01`/`02`/`04`/`05`), `YARD-01 R2`, `D6` 실측·미검증 범위 및 `G3-R2a Part 1` HANDOFF 경계 반영 | Documentation Reconciliation Finalization 지시, `5513d221`, `128a337f`, `6173b243`, `25ed2833` |
| 2026-12-12 | X1-A 이전 0A 문서 정합화 → 0B YARD-01 R2 로컬 누적·조합 검증만 승인. Graph 실행 기록 결합과 D6 통합은 X1-A 안전성 인수 이후로 유지. Studio R4는 독립·플랫폼 인수 후 선행 여부 별도 결정 | 사용자 제한적 순서 변경 승인. main 병합·Push 미승인, Stage A 종료 조건과 Gate 유지 |
| 2026-12-20 | 기준 `main`을 `450de414`로 갱신하고 §2 표를 현행화. D9 감독 모드 루프 게이트(8-A), D10 PR 없는 `main` 반영 9건 묶음별 사후 승인(9-B·M-2), D11 루프 SQLite store 경계와 M4-3·M5 Stage(10-A·S-1) 기록. Gate·제품 코드·Step 0 판정 무변경 | 사용자 결정 2026-12-20, [C-8·C-9·C-10 선택지](integration/C8_C10_OPTIONS.md), Board C-8~C-10 |
| 2026-12-25 | D12 기록: Orca 제공 기능과의 분담에 따라 FR-06·07·08·10 실제 인수를 우선하고 픽셀 마당·사용량 화면·복구 기능 확장을 보류. PRD §04 분담 표와 Roadmap §3.1 추가. Gate·제품 코드·Step 0 판정 무변경 | 사용자 결정 2026-12-25, [PRD §04](PRD.md#orca-제공-기능과의-분담-2026-12-25) |
| 2026-12-25 | D12 후속 인수 기준을 구체화했다. MMV-05, 위임 범위와 검증 시간 초과를 먼저 확인하고, 정상 완료와 실패 차단을 따로 판정한다. D9·D11·Step 0 및 Stage 종료 조건은 유지한다 | [Roadmap §3.1](ROADMAP.md#31-현재-우선순위-2026-12-25), [인수 절차](mvp-acceptance.md) |
| 2026-12-26 | PRD v0.4.1과 대조해 Roadmap §3.1의 순서를 고쳤다. 무결성 검사 연결과 Orca 설정 확인을 추가하고 실패 시나리오를 실제 인수 앞으로 옮겼다. 루프 완료·승인 결함과 FR-07 엔진 병합 단계를 넣었다. PR #27 수정 방향, FR-07 엔진의 store 읽기 위치(D11), M6-1 재실행 방법은 `PROPOSED`. D1~D12, PRD 인수 조건, Gate, Step 0 및 Stage 종료 조건은 유지한다 | 사용자 요청 2026-12-26, [Roadmap §3.1](ROADMAP.md#31-현재-우선순위-2026-12-25) |
| 2026-12-26 | PR #27 우회는 확인된 안전한 변경만 `clean`으로 두는 방향으로 작성 세션이 고치고, FR-07 엔진의 store 읽기는 `loop/`로 옮기기로 결정. D11 경계는 유지. PR #26·#27이 수정 전 병합된 상태를 반영 | 사용자 결정 2026-12-26, [Roadmap §3.1](ROADMAP.md#31-현재-우선순위-2026-12-25) |
