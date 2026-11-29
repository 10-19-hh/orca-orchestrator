# Orca Orchestrator Graph Foundation Audit

**판정: PARTIALLY FEASIBLE.** PRD v0.3의 요구사항–작업–검증 결과–사용자 승인 흐름은 기존 Core 판정을 사용해 읽기 전용으로 표시할 수 있다. 독립 리뷰의 구조화된 결과와 신뢰할 수 있는 Task–Agent Session 연결은 확인되지 않았다. 두 관계는 첫 그래프에 넣지 않는다.

G1 구현은 [공개 계약과 CLI](g1-contract.md), [구현 및 독립 재검수 인계](g1-implementation-report.md)에 기록했다. 이 아래의 조사와 candidate schema는 당시 기준을 보존한다.

[Architecture Addendum v1](architecture-addendum-v1.md)은 전역 Digest와 경로 영향, 실행 이력과 교차 연결, 비동기 캡처, React/PixiJS 상태 배분, 실제 Walnut 아트 대비와 반례를 추가한다.

조사 기준은 `phase-2.7-living-workspace`의 `0184f8c`, `origin/main`의 `a5a85cc`, 로컬 비교 ref `integration/prd-v03`의 `0f8a021`이다. 작업 브랜치, 로컬·원격 추적 refs, 등록된 worktree의 `docs/`·`src/`에서 `topology@2` 계약 또는 구현을 찾지 못했다. 진행 중인 v2를 이 환경에서 검증할 수 없다. [PRD v0.3](../PRD.md) · [기존 독립 재검수 기록](../ORCA_STUDIO_PHASE_2_7_R.md)

## 1. 실제 구현과 데이터 출처

| 범위 | 구현과 근거 | 확인된 한계 |
| --- | --- | --- |
| Requirement | `Requirement(id, title, acceptance)`를 계획 JSON에서 읽는다. `parse_plan`과 `RequirementProgress`가 연결 작업과 미완료 작업을 제공한다. [contract.py](../../src/orca_orchestrator/tasks/contract.py) · [progress.py](../../src/orca_orchestrator/tasks/progress.py) | Core는 계획에 선언된 관계를 검증한다. PRD Markdown과 계획 ID가 자동으로 일치한다는 근거는 없고 Snapshot은 수락 기준 본문을 내보내지 않는다. |
| Task와 DAG | 계획 JSON의 요구사항 ID, 선행 작업 ID, 검증 조건, 기대·보호 경로, 선택적 Git `base`. `validate`와 `find_cycles`는 중복 ID, 미정의 참조, 순환, 검증·요구사항 없는 작업, 결과 키 중복을 검증한다. [contract.py](../../src/orca_orchestrator/tasks/contract.py) | Invalid/unreadable board는 DAG 판정을 하지 않는다. `evaluate`는 계획 순서로 결과를 반환한다. Core에 레이아웃이나 공개 위상 순서가 없다. |
| Task 상태와 대기 | `evaluate`는 `failed → verified → waiting → recheck → ready` 우선순위로 판정한다. `flow.select`의 계획 순서 후보 선택, `handoff.reconcile`의 실행·정리·복구는 별도 상태다. [progress.py](../../src/orca_orchestrator/tasks/progress.py) · [flow.py](../../src/orca_orchestrator/tasks/flow.py) · [handoff.py](../../src/orca_orchestrator/tasks/handoff.py) | `waiting_on`은 `waiting`인 작업에만 노출된다. 자기 검증이 유효한 Task는 선행 작업의 증거가 바뀌어도 `verified`일 수 있다. 실행 가능성을 검증 상태 하나로 대신할 수 없다. |
| `source_digest` | `source_state`가 디스크의 정렬된 상대 경로와 파일 내용 해시를 묶는다. `src/`, `tests/`, 루트 Python 파일·정규 패키지 포함. 숨김·캐시·도구 기록 등을 제외한다. 미커밋 내용도 반영한다. [codebase.py](../../src/orca_orchestrator/tasks/codebase.py) | 검증 범위 공통 지문이다. Task별 파일 귀속이나 지문 차이를 일으킨 파일 목록은 제공하지 않는다. Git HEAD/dirty는 결과 설명용이다. |
| `check_digest` | Task ID, check ID, 설명, 명령 표기 문자열의 SHA-256 앞 16자리. 결과 저장 시 함께 기록한다. [contract.py](../../src/orca_orchestrator/tasks/contract.py) · [verification.py](../../src/orca_orchestrator/tasks/verification.py) | Task 제목, 요구사항 연결, 의존성, 경로가 이 지문에 들어가지 않는다. Snapshot에는 결과의 과거 지문과 Core 사유가 있으며 현재 check digest 원값은 없다. |
| Verification/Evidence | 결과는 Task·check 키로 연결된다. `verify`는 내장 `unit-tests` argv만 실행하고 계획의 명령 문자열을 실행하지 않는다. 시작 전후 코드 대조, 결과 병합과 잠금, 시간 초과·0개 테스트 미기록. Snapshot에 결과 outcome·종료 코드·기록된 두 지문과 현재 상태가 있다. [verification.py](../../src/orca_orchestrator/tasks/verification.py) · [snapshot_document.py](../../src/orca_orchestrator/snapshot_document.py) | 키당 현재 결과 한 건이다. 추적 가능한 결과가 반드시 입증된 실행에서 나왔다는 뜻은 아니다. 실행 기록의 동일 결과 연결을 입증하지 못하면 출처는 미귀속으로 둔다. |
| 변경·보호 경로 | `compare_changes`가 base 대비 tracked 변경과 무시되지 않은 새 파일을 모으고 `build_review`가 Task별 경로 접두어 매칭, 보호 경로 위반 및 미연결 변경을 판정한다. [codebase.py](../../src/orca_orchestrator/tasks/codebase.py) · [review.py](../../src/orca_orchestrator/tasks/review.py) | 경로 매칭은 작성자, 실제 작업 기여, 모듈 의존성 또는 변경의 인과관계가 아니다. 비교 실패는 빈 diff로 해석하지 않는다. |
| Review와 독립 리뷰 | Core Review는 검증 적용 여부, 변경 비교, 보호 경로, 무연결 변경 및 실행/복구 blocker를 읽는다. [review.py](../../src/orca_orchestrator/tasks/review.py) · [PRD FR-07/FR-10](../PRD.md) | FR-10의 실행 모델과 분리된 리뷰어, 리뷰 결과·finding, 검토 대상 지문을 추적하는 구조화된 모델/게이트는 확인되지 않았다. 기존 Phase의 문서 판정을 Task 리뷰로 연결할 수 없다. |
| 사용자 Approval | 계획 범위 approve/hold 결정 기록. 기록 시 잠금 안에서 최신 입력을 읽고 blocker, 미연결 변경 확인, 제공된 검토 기준을 대조한다. 현재 상태는 `none/approved/held/reapprove`. [review.py](../../src/orca_orchestrator/tasks/review.py) | 구조화된 독립 리뷰 통과, Worker 전송 승인, Git 병합/배포 승인과 다른 개념이다. 그래프에는 기록·판정만 표시한다. |
| Handoff/Worker | `.handoff.json`의 Task별 attempt, 작업 범위와 시도 시점 지문, 테스트 실행 참조, 종료 확인/재개 이유. 기록된 Worker는 Task·attempt·Dispatch ID로 추적한다. [handoff.py](../../src/orca_orchestrator/tasks/handoff.py) · [worker_runs.py](../../src/orca_orchestrator/tasks/worker_runs.py) | `Attempt.session`은 로컬 프로세스의 `s-…` 값이다. Worker Dispatch나 로컬 PID는 Orca Agent Session ID가 아니다. 기록된 Worker 성공으로 검증·승인을 만들지 않는다. |
| `snapshot@1` | `snapshot_document`가 task board의 요구사항·Task·checks·review·recovery·기록 Worker를 공개 투영한다. section마다 출처·가용성·판정 종류가 있다. [계약](../snapshot-v1.md) | 순수 투영이며 실행/리뷰 원문, 수락 기준 본문, 모든 시도의 증거 이력, 실제 live Worker 목록은 없다. `FileTaskSource`에 repo가 없으면 `evaluate(..., source=None)`는 check 정의만 판정한다. 이 경우 코드 일치가 확인된 증거로 표시하지 않는다. |
| `topology@1` / `topology@2` | v1은 Worktree, 탭, 패널, Session, 관측 범위·신선도를 투영한다. 확인할 수 있는 구조적 관계는 Session의 `worktree_id` 및 보고된 place다. [v1 계약](../workspace-topology-v1.md) · [공개 투영](../../src/orca_orchestrator/topology/document.py) | v1의 Worker 링크는 합성 Demo만 지원한다. v2는 확인 가능한 구현이나 계약이 없어 능력과 호환성을 판정하지 않는다. v2가 나오면 별도 버전 어댑터로 검토한다. |

### 확인 가능한 추적 범위

`Requirement ← implements — Task ← verifies — Verification — produces → Evidence`는 계획에 선언된 요구사항, Task의 check 정의, 정확한 Task·check 키의 기록을 연결한다. Requirement의 충족 표시는 연결 Task가 하나 이상이고 모두 Core에서 verified라는 뜻이다. 개별 수락 기준에 대한 테스트의 충분성, 독립 리뷰 통과, 실제 작업 에이전트의 입증은 별도다.

Task → attempt → 기록 Dispatch와 Session → Worktree는 양쪽에서 각각 확인할 수 있다. 두 체인을 잇는 공통 키가 없다. Provider, 제목, 시간 근접성, 경로·브랜치 문자열, 탭 위치, 내부 `session`, Demo 링크를 조인 키로 쓰지 않는다.

## 2. `orchestrator-graph@1` 후보 계약

[후보 JSON Schema](orchestrator-graph-v1.candidate.schema.json)는 `orca-orchestrator/orchestrator-graph@1` 형식의 설계 예시다. 공개 제품 계약으로 등록하거나 Snapshot·Topology를 변경하는 작업은 포함하지 않는다.

- `capture_ref`, `mode`, `inputs`로 그래프 캡처와 입력 계약을 식별한다. 캡처 참조는 신뢰할 수 있는 수집 계층에서 부여한다. 입력 문서 자체가 같은 시각의 원자적 캡처였다고 가정하지 않는다. `live` 그래프도 계획·결과·승인은 기록 출처일 수 있다.
- `capabilities`는 계획, 코드 적용 여부, 변경 비교, 승인, 독립 리뷰, 에이전트 연결의 가용성을 분리한다. 불가·미구현·미확인을 빈 목록 또는 성공으로 표시하지 않는다.
- 노드 ID는 종류를 포함하고 수집 범위 안에서 안정적이어야 한다. Task/Requirement는 계획 범위, Verification은 Task·check 쌍, Evidence는 기록 버전, Approval은 계획 검토 범위, File은 저장소 범위, Worktree/Session은 해당 topology 수집 범위로 한정한다. 상태·표시명·배치는 ID에 넣지 않는다. 단일 계획 후보에서만 `approval:plan` 같은 축약 ID를 쓴다.
- 노드와 edge의 `basis`는 특정 입력 캡처의 공개 필드를 가리킨다. 파일 경로나 임의 URL을 역참조하지 않는다. fixture의 입력 포인터는 가상의 공개 캡처를 설명한다. 실제 projector는 포인터의 존재·권한·행 관계를 서버에서 확인한다.
- JSON Schema 외에 ID 유일성, 끝점 존재와 타입, 의미상 동일 edge 중복, 같은 수집 범위, `depends_on` 무순환을 검증한다. 잘못된 plan은 경고와 가용성만 표시하고 일부 참조로 실행 순서를 꾸며내지 않는다.

| 노드 | 의미 |
| --- | --- |
| Requirement / Task | 선언된 목표 및 작업. coverage와 Task 상태는 Core 값을 투영한다. |
| Verification / Evidence | 예정된 검증 조건과 그 조건에 귀속된 기록을 분리한다. 과거 pass와 현재 stale을 동시에 표시할 수 있다. |
| Approval | 계획 범위의 사용자 결정과 현재 적용 상태. 독립 리뷰는 첫 계약에서 `not_implemented`다. |
| Execution | 공개 근거가 있는 시도. Core의 마지막 로컬 시도·기록 Worker 등 불완전한 이력은 [별도 정책](architecture-addendum-v1.md#b-실행인수인계과거-증거)을 적용한다. |
| File | 검토 범위에서 실제로 변경된 공개 저장소 상대 경로. 공개 제한 시 불투명 참조를 쓴다. |
| Worktree / Agent Session | 이미 공개된 topology 관측을 사용하는 선택적 Studio 컨텍스트. Lifecycle·identity·freshness를 원 계약대로 표시한다. |

| Edge 방향 | 만들 수 있는 조건 |
| --- | --- |
| `Execution → Task attempt_of` | Scope가 확인된 공개 attempt에 명시된 Task 참조. |
| `Task → Requirement implements` | 검증된 계획의 직접 요구사항 참조. |
| `Task → Task depends_on` | 검증된 계획의 직접 선행 작업. 화면에서 왼쪽→오른쪽 실행 순서로 보여도 계약의 방향은 유지한다. |
| `Verification → Task verifies` | Task가 소유한 검증 정의. pass를 의미하지 않는다. |
| `Verification → Evidence produces` | 정확한 Task·check 키의 결과 존재. 이름은 기록의 귀속을 뜻하며 실제 실행 입증 여부는 별도다. |
| `Task → File touches_path` | 변경 비교가 유효하고 `review.tasks[].changes`가 명시적으로 연결. |
| `Task → File protects_path` | 변경 비교가 유효하고 `review.tasks[].protected`가 직접 보고한 보호 경로 변경. |
| `Task → Approval requires_approval` | 해당 Task가 계획 단위의 Review/Approval 범위에 포함될 때. Task별 승인 기록을 뜻하지 않는다. |
| `Agent Session → Worktree observed_in` | 같은 topology 캡처의 공개 `worktree_id`가 존재할 때. 관계는 마지막 관측일 수 있다. |
| `Task → Agent Session assigned_to` | **예약만.** 첫 후보 schema·fixture에서 발행을 거부한다. 나중에 Core가 정확한 attempt→Dispatch→호스트 범위의 session 연결 또는 동급의 증거를 제공하고 provenance/유효기간을 정의해야 한다. |

합성 예시: [승인된 다이아몬드](examples/approved-diamond.json) · [선행 검증 조건만 변경](examples/check-digest-changed.json) · [공통 소스 지문 변경](examples/source-digest-changed.json). Studio 관측은 같은 화면에 존재하지만 Task와 연결되지 않는다.

## 3. 의존성과 Change Impact

- **위상 정렬과 탐색**은 검증된 Task 부분 그래프에서 가능하다. Kahn 정렬로 선행 작업을 먼저 두고 같은 레벨은 계획 인덱스/ID로 안정적으로 정렬한다. 양방향 인접 목록으로 선행·후행 탐색과 다이아몬드 합류를 지원한다. 이는 UI 순서이며 Core의 다음 실행 선택을 덮어쓰지 않는다.
- **실제 대기 경로**는 Core가 반환한 직접 `waiting_on`을 따라 분기를 모두 보이고, 사유가 없는 선행 노드에서 멈춘다. 실행 잠금, Worker 종료 확인, 지원하지 않는 check, 승인 blocker는 DAG 상태와 별도로 표시한다. 구조상 후행 영향은 별도 탐색 결과다. 예상 소요 시간이 없어 시간 기반 Critical Path는 계산하지 않는다.
- **Coverage·Verification·Approval**은 Snapshot의 coverage, check 상태, plan review를 표시한다. 검증 완료와 소스 적용 여부, 검증의 대기 사유와 계획 승인의 blocker를 서로 독립적으로 드러낸다.

| Explorer 층 | 지금 가능한 Core 판정 | 이후 제안 |
| --- | --- | --- |
| 직접 변경 파일 | base 대비 변경 목록과 상태, 연결 Task, 보호 경로, 미연결 변경. | 증거 기록 시점의 변경 스냅샷과 비교할 경우 별도로 버전 관리한다. |
| 현재 `source_digest` | 전달된 현재 소스와 각 결과의 지문을 비교한다. 공통 검증 범위가 바뀌면 경로 연결과 무관하게 해당 지문을 가진 결과들이 stale이 될 수 있다. | Core가 파일별 검증 범위 manifest를 보존할 때만 이전 검증 이후 실제 변경 파일을 설명한다. |
| 현재 `check_digest` | 해당 Task·check의 정의가 바뀌면 그 결과가 stale. 누락과 미확인은 별도다. Core는 check 계열 사유를 source보다 우선 반환하므로 두 변화가 동시에 있었다고 추론할 수 없다. | 복수 사유가 필요하면 Core에 구조화된 설명을 추가한다. |
| 무효화된 증거·재검증 Task | stale은 기록을 지우지 않는다. stale check를 가진 Task를 나열하되 `waiting`, `failed`와 실행 가능 여부를 함께 보여 준다. | 후보 `impact.recheck_tasks`는 stale check 기준 목록으로, 실행 가능 목록과 분리한다. |
| 후행 Task | 의존 관계로 영향을 검토할 후보를 찾을 수 있다. 후행 결과 전체를 자동 무효화하는 정책은 없다. | `impact.downstream_candidates`는 점선 강조만 하며 별도 Core 정책 없이는 상태를 바꾸지 않는다. |
| 재검토 승인 | Core는 계획·소스·base·변경 집합 지문과 blocker를 기준으로 `reapprove`를 판정한다. 예상 경로 안의 문서 변경도 소스 지문 밖에서 변경 집합을 바꿀 수 있다. | 독립 리뷰에 동일 기준 비교가 필요하면 별도 기준과 재검토 정책을 설계한다. |

합성 입력으로 현재 Core를 실행해 조건 변경 시 root `recheck`, 자기 결과가 유효한 child `verified`, 결과 없는 후행 Task `waiting`을 확인했다. 공통 소스 변경 시 root의 결과도 stale이고 child는 `waiting`이었다. 순환 입력은 `dependency_cycle`로 거부됐다. 이 검증은 실제 작업 실행이나 Live 관측이 아니다.

## 4. 화면과 렌더러

| View | 책임과 주요 전환 |
| --- | --- |
| Studio | Worktree/Session의 실제 관측과 신선도, 마지막 확인 시각. 확인된 binding이 있을 때만 Graph의 Task로 이동한다. 그전에는 Session Inspector와 별도 Graph 탭을 제공한다. |
| Graph | 요구사항·Task 의존성, 대기 경로와 분기. Task 선택으로 Evidence/Review Inspector를 연다. |
| Evidence | 검증 결과와 적용 여부, 보고된 stale 이유, 비교 기준, 직접 변경 파일·후행 후보. |
| Review | 계획 범위 사용자 결정과 blocker, 독립 리뷰 가용성. 승인·실행 동작은 제공하지 않는다. 기존 승인 UI/CLI는 별도 경계를 유지한다. |

Semantic zoom은 개요에서 요구사항·그룹 상태, 중간에서 Task와 의존성, 상세에서 검증·근거 링크를 보여 준다. 줌은 의미와 counts를 바꾸지 않는다. Inspector에는 선택 항목, 상태 출처, 현재/마지막 관측, 이유, 확인된 관련 항목을 표시한다. 선택 키는 `view + capture scope + entity kind + entity ID`로 분리한다. 새 캡처에서도 같은 범위의 ID를 유지하면서, 대상이 사라지면 이전 항목을 설명하거나 포커스를 목록으로 돌린다. 상호 이동은 확인된 공개 참조만 사용한다.

- **Studio**는 PixiJS에 방·배치·캐릭터·애니메이션을 맡기고, 같은 탐색을 제공하는 DOM 목록 및 Inspector를 함께 제공한다. 화면은 topology의 판정만 표현한다. PixiJS 접근성 오버레이는 DOM 지원을 보완할 수 있다. [PixiJS Accessibility](https://pixijs.com/8.x/guides/components/accessibility)
- **Graph**는 React Flow를 첫 검토 후보로 삼는다. 커스텀 React 노드, 선택, 키보드 포커스와 접근성 레이블을 활용할 수 있고 자동 레이아웃은 외부에서 공급한다. 단순 규모는 Dagre 또는 레이어 기반 SVG/HTML 목록을 비교하고, 엇갈리는 다중 분기·그룹·포트 라우팅은 ELK Layered가 후보다. 레이아웃은 Task DAG만 사용하며 Evidence/승인/파일 링크는 선택 시 덧그린다. 좌표와 Selection은 UI 상태로 관리한다. [React Flow 레이아웃](https://reactflow.dev/learn/layouting/layouting) · [React Flow 접근성](https://reactflow.dev/learn/advanced-use/accessibility) · [ELK Layered](https://eclipse.dev/elk/reference/algorithms/org-eclipse-elk-layered.html)
- 키보드로 선택·선행/후행 탐색·Inspector 닫기, 화면 읽기 프로그램용 상태와 관계 설명, 색 밖의 기호·텍스트, 축소 동작 설정, 동일 기능의 표/목록을 요구한다. 노드 연결·삭제·드래그 편집을 노출하지 않는다. UI에서 그래프 탐색과 표시용 레이아웃은 할 수 있지만 상태·Digest·정책은 다시 계산하지 않는다.

## 5. 연결 순서, 필요한 Core capability, 리스크

```mermaid
flowchart LR
    Core["Core 판정"] --> Snap["snapshot@1"]
    Orca["Orca 읽기 관측"] --> Topo["topology@1"]
    Snap --> Projection["Graph projection"]
    Topo --> Projection
    Topo --> Studio["Studio"]
    Projection --> Graph["Graph · Evidence · Review"]
```

1. **계약 고정** — 기존 Snapshot 샘플과 Core 평가 결과로 projector의 타입·상태·추적 규칙을 검증한다. JSON 구조 외에 edge 참조·권한·가용성을 확인한다. 수락 기준이 필요하면 읽기 전용 계획 메타데이터를 승인된 범위에서 추가한다.
2. **오프라인 Graph/Evidence** — 계획 그래프, Core 대기 사유, 변경 비교, stale 근거를 읽기 전용으로 제공한다. 상태 비교에 사용할 서버 캡처의 repository/plan/base 범위, 관측 시각, coherence, 명시적 code-applicability를 정의한다. 현재 모델은 체크와 기록을 연결하지만 실제 실행 출처를 별도 입증해야 한다.
3. **Review·Studio 통합** — 현재 승인과 Task 관련 탐색을 먼저 제공한다. 독립 리뷰에는 리뷰어와 실행 주체 구분, 검토 지문/기준 commit, 판정, finding, 만료 사유, 공개 가능한 증거 참조가 필요하다. Session 이동은 별도 권한·출처와 함께 검증된 binding 확보 뒤에 추가한다. `topology@2`는 실제 계약과 호환성 테스트가 확인된 이후에만 어댑터 대상에 포함한다.
4. **제품 UI 검증** — 범위가 승인되면 실패·stale·승인·혼합 모드 샘플로 DAG 레이아웃과 키보드/스크린리더 흐름을 비교한다. 대규모 그래프의 교차와 레이아웃 비용, projection 크기, ID 리졸버의 권한을 측정한다.

주요 리스크는 분리된 캡처 간 가짜 조인, 실행·리뷰·사용자 승인 상태의 혼동, 공통 digest 변경을 특정 파일의 인과로 과장하는 것, 자유 입력 텍스트 및 경로 노출이다. Graph 경계에서 승인된 필드만 다시 투영한다. 명령·argv, 환경 값, 원본 로그·diff·Orca 응답, 경로가 드러나는 로컬 값, 모델 입력과 출력, 승인 노트·리뷰 원문을 복사하지 않는다. 표시명·상대 경로·입력 포인터도 권한과 공개 정책을 적용한다. 스키마 검증은 이 공개 정책을 대체하지 않는다. Demo의 Task와 Session에 실제 Live 근거를 섞지 않는다.

이번 작업은 설계 문서와 합성 JSON 예시를 작성했다. 제품 코드, 테스트, 기존 Studio/아트 트랙, 독립 재검수 상태는 변경 대상에 포함되지 않았다.

## 검증 기록

- `PYTHONPATH=src:tests python3 -m unittest test_tasks test_verify test_review test_handoff test_workers test_snapshot_document test_topology_reliability` → 200개 통과, 실패·스킵 없음.
- 의존성 diamond 예시 3개를 JSON 구문, 후보 schema에서 사용한 구조 제약, edge 끝점 타입·유일성, Task/Verification/Requirement/Approval 상태의 실제 Core 결과와 대조했다. 예시에 사용한 입력 포인터는 가상 캡처를 가리킨다. 실제 provenance 해석기나 UI는 이 조사에서 구현하지 않았다.
- 반례 16개는 조인 네 분류와 불일치·이력 보존의 기대 동작을 설명한다. `future_policy`인 반례는 현재 제품 실행 테스트가 아니다.
- Walnut 대비는 [부록의 입력 파일 지문·크기와 합성 방법](architecture-addendum-v1.md#f-walnut-상태-표시-대비)을 기준으로 다시 계산할 수 있다.
