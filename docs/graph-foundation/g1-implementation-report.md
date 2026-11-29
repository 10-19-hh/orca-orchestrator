# G1 구현 및 독립 재검수 인계

실행자의 검증 기록이다. Phase 2.7-R의 독립 검수 판정은 기존 `BLOCKED` 상태를 따른다.

## 확인한 기준선

- 작업 시작 시 브랜치는 `phase-2.7-living-workspace`, HEAD와 upstream은 `0184f8ce2d82b541a50fc53ba6faf188c25701cf`였다. `origin/main`은 `a5a85cc`였다. 작업은 `feature/graph-g1`로 분리했다.
- [PRD v0.3](../PRD.md), [Graph Audit](README.md), [Addendum](architecture-addendum-v1.md), [후보 schema](orchestrator-graph-v1.candidate.schema.json), 기존 예시 3개와 반례 16개를 확인했다. 미커밋 상태였던 이 조사 산출물은 별도 문서 커밋 `aa1b7a4`로 보존했다. 다른 기존 미추적 파일은 보존했다.
- [Snapshot 계약](../snapshot-v1.md)과 [Topology v1](../workspace-topology-v1.md)을 확인했다. 접근 가능한 Git refs와 등록 worktree에서 별도의 R2/`topology@2` 공개 계약을 찾지 못했다. Orca 읽기 전용 worktree 목록에서도 R2/v2 이름을 찾지 못했다(11개, 잘림 없음). 별도 진행 상태는 검증할 수 없으나 G1에 필요하지 않다.
- Core의 판단 기준은 조사 때와 같다. `tasks.source`는 파일과 Core 상태/판정을 읽어 `TaskBoard`를 구성한다. `tasks.progress`의 check/Task/Requirements 결과, `tasks.review`의 승인·변경 비교, `tasks.handoff`의 유지된 시도가 직접 입력이다. Evidence 슬롯은 여전히 mutable이고 독립 Review/binding 계약은 확인되지 않았다.

## 검수 대상과 범위

- 구현 및 공개 schema `54f06235add0947e2862f7d0394afa09a80879de`
- 테스트 및 G1 골든 `55b6fddbcad23c363a287f289394370231d497de`
- 제품 코드는 [graph 모듈](../../src/orca_orchestrator/graph/)에만 추가했다. 기존 Core, Snapshot, Topology, Preview, Studio 및 아트 트랙의 추적 파일은 변경하지 않았다.
- [G1 계약·CLI·Digest 명세](g1-contract.md), [Evidence Ledger 제안](evidence-ledger-proposal.md), [Execution/Handoff·Review·topology@2 후속 제안](g1-core-followups.md)을 제공한다.

## 실행 검증

| 시점 | 명령 범위 | 실제 결과 |
| --- | --- | --- |
| 기존 Audit | Task, Verify, Review, Handoff, Worker, Snapshot, Topology 신뢰성 집중 실행 | 200 통과, 실패·스킵 0. G1 실행 수치에 합산하지 않는다. |
| G1 시작 | Textual 포함 기존 전체 회귀 | 총 538, 537 통과, 실패 0, 스킵 1 |
| G1 집중 | Graph 테스트와 Draft 2020-12 schema | 24 통과, 실패·스킵 0 |
| G1 전체 1차 | Graph 포함 전체 회귀 | 총 562, 560 통과, 기존 Yard 리사이즈 1 실패, 스킵 1 |
| G1 전체 2차·3차 | Graph 포함 전체 회귀 (일반, quiet 출력) | 두 번 모두 총 562, 같은 Yard 리사이즈 1 실패, 스킵 1 |
| 기준선 단독·Yard | `0184f8c` archive의 해당 테스트 단독, Yard 23개 | 단독 1 통과, Yard 23 통과. G1 트리의 단독 실행도 통과 |
| 기준선 전체 (verbose) | `0184f8c` archive 전체 회귀 | 총 538, **같은 Yard 리사이즈 1 실패**(`82.0 not less than or equal to 76`), 스킵 1. 처음 세션 보고서에는 결과가 기록되지 않았다 |

실행 명령의 형태 (환경 경로는 각자의 것으로 바꾼다):

```bash
PYTHONPATH=src <venv-with-textual>/bin/python -m unittest discover -s tests
PYTHONPATH=src:tests:<jsonschema-dir> <python> -m unittest test_graph
PYTHONPATH=src:<jsonschema-dir> <venv-with-textual>/bin/python -m unittest discover -s tests -v
```

`<jsonschema-dir>`는 `pip install --target`으로 `jsonschema==4.25.1`만 둔 개발 검사 전용 디렉터리다. 제품 의존성에는 추가하지 않았다. 이것이 없으면 schema 검사 테스트 1개는 스킵된다. Textual 환경 전체 테스트의 스킵 1건은 Textual 미설치 환경에서만 유의미한 기존 테스트다. 첫 실패는 변경되지 않은 `test_yard_app.YardScreenTest.test_resize_keeps_targets_inside_and_clickable`에서 발생했다. 별도 기준선 checkout 없이 Git archive로 기존 코드를 꺼내 격리 재검증했다. 비교 결과와 원인 조사는 아래 [이어받은 세션의 검증](#이어받은-세션의-검증-2026-11-29)에 있다.

기존 예시 3개는 동일한 diamond 계획의 Task, Coverage, Approval과 재확인 목록을 대조했다. 반례 16개에서는 현재 가능한 Digest/Execution 동작을 재현하고, 미래 join·replay·이력 계약은 지원하지 않는 상태와 edge 부재를 검사했다. G1 골든 3개는 결정론과 끝점 무결성을 검사한다. 실제 CLI로 출력한 내장 Demo 10개도 Draft 2020-12 schema에 맞았다. 임시 Git 저장소에서 변경 비교 CLI 실행 전후 파일 목록·내용을 비교했고, 합성 인증 패턴과 raw/free-text 입력이 출력에 누출되지 않는지 검증했다.

## 이어받은 세션의 검증 (2026-11-29)

첫 세션이 사용량 제한으로 중단된 뒤 다른 실행자가 이어받았다. 위 표는 첫 세션 기록이고 아래는 이 세션에서 직접 실행한 결과다. 두 결과를 모두 남긴다.

**기준선 확인.** `feature/graph-g1` HEAD는 `55b6fdd`였다. 인계 기록의 마지막 커밋 `54f0623` 다음에 테스트·골든 커밋 `55b6fdd`가 있었다. 미커밋 변경은 이 디렉터리의 README 두 줄, 문서 4개(이 문서 포함), 그리고 G1과 무관한 미추적 파일이었다. 이전 세션의 임시 로그와 Python 환경은 남아 있었다. 실행 중인 테스트 프로세스는 없었다. `origin/main`은 `a5a85cc`, `origin/phase-2.7-living-workspace`는 `0184f8c`로 기록과 같았다.

**환경.** Python 3.11.9 + Textual 8.2.8 venv, 개발 검사용 `jsonschema` 4.25.1. Textual 미설치 검증은 같은 Python 3.11.9의 기본 환경에서 했다. 모든 실행에서 `ORCA_*` 환경 변수를 제거했다.

| 검증 | 대상 | 결과 |
| --- | --- | --- |
| G1 집중 (`test_graph`, schema 포함) | 작업 트리 (`55b6fdd` + 문서) | 24 실행, 24 통과, 실패·스킵 0 |
| 실제 CLI, 내장 Demo 10종 × (기본, `--include-paths`) | 작업 트리 | 모두 종료 코드 0, Draft 2020-12 schema 오류 0, 중복 ID 0, 끝점 없는 edge 0, `generated_at` 외 결정론적. 홈·작업 경로, `/tmp`, stdout/stderr, 인증 단어 미검출. `ran_on`·`assigned_to`·`retry_of` 0 |
| 공개 schema 닫힘 | worker Demo 출력에 `ran_on` edge, 노드에 원본 필드를 각각 주입 | 둘 다 schema 오류로 거부 |
| Core·Snapshot 집중 | `55b6fdd` archive: flow, graph, handoff, review, snapshot_document, tasks, topology_preview, verify, workers | 251 실행, 통과, 스킵 1 |
| 전체 회귀, Textual 있음 | 아래 기준선 비교 4회 | 표 참조 |
| 전체 회귀, Textual 없음 | `55b6fdd` archive | 562 실행, 통과, 스킵 57 (Textual 56, jsonschema 선택 검사 1) |
| `git diff --check` | `0184f8c..55b6fdd` 및 작업 트리 | 문제 없음 |
| 기존 계약 파일 | `0184f8c..55b6fdd`의 Core(`tasks`), Topology, Snapshot 문서·투영, console, Snapshot/Topology fixture | 변경 없음 |

### 기준선 대 G1 전체 회귀

같은 venv와 환경 변수로 Git archive 두 개(`0184f8c`, `55b6fdd`)를 번갈아 두 번씩, 순서대로(동시 실행 없이) 실행했다. 결과가 나올 때까지 반복하지 않고 처음부터 4회로 제한했다.

| 순서 | 트리 | 결과 |
| --- | --- | --- |
| 1 | 기준선 `0184f8c` (538) | **실패 1**: Yard 리사이즈 `82.0 not less than or equal to 76`, 스킵 1 |
| 2 | G1 `55b6fdd` (562) | 통과, 스킵 1 |
| 3 | 기준선 `0184f8c` (538) | 통과, 스킵 1 |
| 4 | G1 `55b6fdd` (562) | **실패 1**: 같은 테스트·같은 단언 값, 스킵 1 |

첫 세션까지 합하면 G1 트리에서는 전체 실행 5회 중 4회, 기준선에서는 4회 중 2회 실패했다(첫 세션 기준선 첫 실행은 통과, verbose 실행은 실패). 이 표본으로 빈도 차이를 주장하지 않는다. 실패는 기준선에도 같은 값으로 재현되므로 G1 회귀가 아니다.

### Yard 리사이즈 조사 (Finding YARD-01)

- **G1 영향 범위.** `0184f8c..55b6fdd`는 `src/orca_orchestrator/console/`과 Yard 테스트를 바꾸지 않는다. `test_graph`는 환경 변수를 복사한 자식 프로세스와 임시 디렉터리만 사용한다. `chdir`, mock/patch, `sys.path`·`sys.modules` 변경, asyncio 이벤트 루프 사용이 없다. Graph 테스트가 남긴 전역 상태로 설명되는 실패가 아니다.
- **원인.** `YardView.redraw(force=True)`는 화면을 다시 그리고 바로 반환한다. 이 경로에서는 `YardScreen.place_bubble()`을 부르지 않는다. 리사이즈 때 말풍선 위치는 Screen 쪽 `_apply_size → _paint → place_bubble`과 다음 프레임 tick에만 의존한다. Screen의 리사이즈가 View의 리사이즈보다 먼저 처리되면, 말풍선은 이전 폭의 배치 기준으로 계산된 위치에 남는다. 테스트는 한 번의 `pilot.pause()` 뒤 바로 단언하므로, 다음 tick 전에 검사하면 실패한다.
- **결정론적 재현** (검수자용 임시 스크립트, 커밋하지 않음):
  - 방법: 140×36에서 100×30으로 줄이고 말풍선 대상 펫을 오른쪽 가장자리에 둔 뒤, frame timer를 멈추고 두 핸들러를 직접 호출해 76×24로 바꿨다.
  - Screen → View 순서: 말풍선 오른쪽 끝 100 (> 76).
  - View → Screen 순서: 76.
  - 두 경우 모두 `place_bubble()`을 한 번 더 호출하면 76으로 회복했다.
  - 테스트 실패 값 82는 펫이 오른쪽 가까이 있을 때 나는 같은 종류의 결과다.
- **판정.** Yard 자체의 기존 타이밍 결함이다. 다른 트랙(console/Yard) 소유라 이번 작업에서 코드와 테스트를 고치지 않았다. 고칠 때는 forced redraw 경로에서도 말풍선 위치를 갱신하는 방법을 검토한다. 해당 트랙의 검수에서 확인한다.

### 계약 항목과 테스트 대응

| 항목 | 테스트 (`tests/test_graph.py`) |
| --- | --- |
| Schema validation, 닫힌 계약 | `PublicContractTest.test_draft_2020_12_schema_validation_and_closed_contract` |
| Node/Edge 참조 무결성 | `test_goldens_and_relational_integrity`, `test_invalid_references_duplicates_and_cycle_get_diagnostics`, `InputBoundaryTest.test_inconsistent_in_memory_progress_cannot_publish_dangling_links` |
| 결정론적 순서·ID | `test_topological_order_and_identity_are_independent_of_input_order` |
| Requirement–Task | `test_diamond_has_declared_requirement_and_all_dependencies` |
| Blocking Dependency Path | `test_linear_blocking_path_follows_only_core_waits`, `test_verified_child_is_structurally_affected_without_being_blocked` |
| Global Digest stale | `test_global_expiry_does_not_attach_unrelated_path` |
| Direct path change, Dependency impact | 반례 DI-01, `test_verified_child_is_structurally_affected_without_being_blocked` |
| Check Digest stale | 반례 DI-04 |
| Protected path change | `test_protected_change_is_separate_from_verification_and_declaration`, 반례 DI-02 |
| 변경 파일 목록 미확인 | `test_unknown_comparison_does_not_fabricate_file_nodes`, 반례 DI-03 |
| Approval 일관성 | `test_approval_projects_core_state_and_has_no_independent_review_edge`, `test_three_audit_diamonds_match_real_graph_judgments` |
| 현재 Evidence 슬롯, 과거 버전 비추정 | `test_attempts_survive_as_separate_nodes_without_historical_evidence`, `test_no_evidence_node_for_missing_or_unknown_evidence`, `test_absent_source_keeps_core_state_but_evidence_applicability_unknown` |
| 실행 기록, Session 미연결 | `test_unknown_worker_end_is_preserved_and_not_an_agent_assignment`, 반례 EX-01·EX-02 |
| 보안, 읽기 전용 CLI | `test_security_excludes_free_text_invalid_identifiers_and_unapproved_paths`, `CliTest` 4개, `test_conflicting_attempt_ids_do_not_publish_an_arbitrary_record` |

- 반례 16개 중 DI-01–04, EX-01–02는 동작을 검사한다.
- EX-03, JOIN-01–07, C-01–02의 10개는 G1이 구현하지 않는 미래 정책이다. 그래서 같은 능력 경계 단언만 검사한다: 관계 edge 부재, `not_implemented`, topology 입력 없음, `atomic: false`.
- 첫 세션 작업 명세의 G01–G20 요구사항 ID는 저장소, Git 이력, 남은 로그 어디에도 없었다. 따라서 G01–G20과의 1:1 추적은 복원하지 못했다. 위 표는 그 대신 이 세션의 작업 명세 항목을 기준으로 만든 것이다.
- 추가가 꼭 필요한 회귀 테스트는 찾지 못했다. 이번 세션에서 테스트를 추가하지 않았다.

### 남은 문제

- **YARD-01** (기존, console 트랙): 리사이즈 순서에 따른 말풍선 위치 경합. 전체 회귀에서 간헐 실패한다. G1의 Gate와 별도로 관리한다.
- **G01–G20 추적 불가**: 원래 작업 명세 원문이 필요하다.
- **미검증 기능**:
  - 실제 사용자 계획 파일과 결과 파일에 대한 CLI 실행(합성 입력만 확인했다)
  - Windows 경로
  - `--include-paths` 출력의 외부 공유 적합성(사용자 검토 사항)
  - 큰 계획에서의 성능

## 독립 재검수 인계

- **검수 대상 커밋.**
  - 구현과 공개 schema: `54f06235add0947e2862f7d0394afa09a80879de`
  - 테스트와 골든: `55b6fddbcad23c363a287f289394370231d497de`
  - 이 문서를 포함한 문서 커밋: `feature/graph-g1`에서 `55b6fdd` 바로 다음 커밋
  - 모두 기준선 `0184f8ce2d82b541a50fc53ba6faf188c25701cf` 위에 있다.
- **범위.** `src/orca_orchestrator/graph/`, `docs/graph-foundation/orchestrator-graph-v1.schema.json`, `tests/test_graph.py`, `tests/fixtures/graph_v1/`, 이 디렉터리의 G1 문서. 조사 산출물(`aa1b7a4`)은 당시 기준을 보존한 것이며 구현 계약이 아니다.
- **재현.**
  - 위 명령 형태를 그대로 쓴다.
  - 기준선 비교는 `git archive 0184f8c`와 `git archive 55b6fdd`를 각각 풀어 같은 환경에서 실행한다.
  - Demo 확인: `python -m orca_orchestrator.graph --demo <variant> --json`. variant 10종은 `orca_orchestrator.tasks.source.DEMO_RESULTS`에 있다.
- **알려진 실패.** YARD-01 하나다. 기준선에서도 재현된다.
- **보안 검증 범위.**
  - 합성 인증 패턴·자유 텍스트의 비노출
  - 절대 경로의 비노출(범위 키는 해시만 내보냄)
  - 진단의 코드 전용 출력
  - 공개 schema의 닫힌 필드와 관계
  - 임시 Git 저장소에서 CLI 실행 전후 파일 목록·내용 불변
  - 아직 하지 않은 것: 실제 저장소·실제 계획 파일의 노출 검토, 외부 공유 정책 검토
- **Gate 분리.** Phase 2.7-R/R2의 Gate와 이 G1 Gate는 별개다. 이 문서는 실행자의 기록이다. 독립 검수 판정을 대신하지 않는다.

## 독립 재검수 체크리스트

1. `54f0623`의 입력 경계가 Core에서 이미 평가한 보드인지 확인한다. 사용자 승인·실행 명령·Orca 조회 경로가 모듈 CLI에서 호출되지 않는지 검토한다.
2. 유효한 Core 계획과 잘못된 참조·의존성·중복·순환을 비교한다. 특정 Task의 차단 경로는 Core `waiting_on`에만 근거하고 Task DAG만 정렬하는지 확인한다.
3. 경로와 digest를 각기 바꿔 5종 분류 및 미확인 비교를 확인한다. Git base diff를 과거 검증 시점의 원인으로 표시하지 않는지 검토한다.
4. 후행 검증 결과가 여전히 유효한 경우, 미확인 실행, 승인 재확인, 오래된 증거 미지원 및 실행 이력의 부분 가용성을 확인한다.
5. 입력 모드가 섞이거나 실행 주체와 공간의 관계가 추정되지 않는지, 공개 참조와 상대 경로 공개 옵션 및 source revision이 Core 원문을 노출하지 않는지 확인한다.
6. 전체 회귀, schema, G1 골든과 기존 Snapshot 고정 예시를 재실행한다. Yard 리사이즈의 최초 실패와 비교 결과도 검토한다.

7. YARD-01의 결정론적 재현 조건(Screen → View 리사이즈 순서)을 직접 확인하고, 기준선과 G1에서 같은 단언 값으로 실패하는지 본다.
8. 작업 명세의 G01–G20 원문이 있다면 위 계약 항목 대응표와 대조해 빠진 요구사항을 추가한다.

최종 구현자 판정: **READY FOR GRAPH MVP INDEPENDENT REVIEW.** G1 집중 검증, 계약·보안 검증, 기준선 대비 회귀 비교를 마쳤다. 남은 전체 회귀 실패는 기준선에서도 재현되는 기존 Yard 결함(YARD-01)이다. 이 판정은 제품 전체 Gate 통과나 독립 검수 결과가 아니다. G01–G20 추적이 복원되지 않았다는 한계를 함께 검토해야 한다.
