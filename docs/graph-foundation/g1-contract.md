# G1 읽기 전용 Graph 계약

G1은 기존 Core의 판정을 `orca-orchestrator/orchestrator-graph@1`로 투영한다. 이 계약은 초기 조사의 candidate 파일과 구분된다. [Draft 2020-12 JSON Schema](orchestrator-graph-v1.schema.json) · [원래 조사와 후보](README.md)

## 입력과 실행

기존 `FileTaskSource`가 작업 계획, 현재 결과 슬롯, 설정된 결과 파일의 승인·handoff·flow 사이드카, 작업 잠금 상태를 읽는다. 지정한 저장소에서 검증 범위 지문과 Core의 읽기 전용 Git 변경 비교를 수행한다. `DemoTaskSource`는 패키지에 포함된 합성 입력만 읽는다. `project_graph`는 그 결과인 `TaskBoard`만 받는 순수 함수다. `snapshot@1`의 일부 필드만으로 상태를 재구성하거나 topology/Orca API를 호출하지 않는다. 별도 모듈 진입점이므로 기존 Status/Studio 옵션에는 영향이 없다.

```bash
PYTHONPATH=src python -m orca_orchestrator.graph --demo approved --json
PYTHONPATH=src python -m orca_orchestrator.graph --demo failed --task T-2
PYTHONPATH=src python -m orca_orchestrator.graph --demo changed --include-paths
PYTHONPATH=src python -m orca_orchestrator.graph --tasks PLAN.json --results RESULTS.json --repo . --json
```

`--task`는 텍스트 모드에서 공개 Task ID 또는 그래프 노드 ID를 받는다. 결과 파일 옵션을 생략하면 기록과 사이드카를 추측하지 않는다. 잘못됐거나 읽을 수 없는 계획은 진단을 포함한 출력과 종료 코드 2를 반환한다. 정상 그래프의 개별 승인/검증 차단 상태는 명령 자체의 실패가 아니다.

| 필드 | 의미 |
| --- | --- |
| `provenance` | `recorded` 또는 `demo`, Core 보드 출처, 범위 참조, 합성 여부, `atomic: false`. 하나의 순수 투영이 여러 파일을 원자적으로 읽었다는 뜻은 아니다. |
| `source_revisions` | Core가 확인한 계획·소스·변경 집합 digest와 공개 투영 fingerprint. 미확인은 `null`. 승인에 쓰는 Core digest와 Graph fingerprint는 별개다. |
| `generated_at` | UTC 투영 생성 시각. 파일 관측 시각이나 증거가 생긴 시각을 나타내지 않는다. |
| `capabilities`, `diagnostics` | 자료 가용성과 미구현 관계, 입력 오류를 분리한다. 진단은 코드만 내보낸다. |
| `nodes`, `edges`, `dag`, `impact` | 공개 필드만 투영한 엔티티·관계, Task 위상 순서, 비교 기준과 영향 분류. |

ID는 로컬 저장소와 계획의 해시로 정한 수집 범위에서, 엔티티 종류와 내부 키에 따라 만들어진다. 작업 순서나 상태, 제목을 바꾸어도 ID가 유지된다. 별도 수집 범위나 이동한 로컬 작업 디렉터리 사이의 전역 ID가 아니다. Core의 계획 지문은 배열 순서 변경에도 바뀔 수 있다. 그래프 노드·관계·위상 순서의 의미적 안정성과 승인 기준 지문의 일치는 다른 문제다.

## 노드와 관계

| 노드 | 공개 상태 |
| --- | --- |
| Requirement | 계획에 선언된 요구사항 ID, Core 충족 여부와 미완료 Task. 충족은 개별 수락 기준이나 독립 리뷰의 입증을 뜻하지 않는다. |
| Task | 공개 가능 ID, Core 상태, 통과/총 검증 수. |
| Verification | Task의 검증 조건 ID, Core check 상태와 알려진 stale 사유. |
| Evidence | 현재 Task·check 슬롯에 읽힌 결과, outcome·종료 코드·기록된 지문·적용 여부. 현재 슬롯 ID이며 과거 결과 버전 ID가 아니다. |
| Approval | 계획 범위의 상태·결정, Core blocker 종류 및 미연결 변경 수. `core_approvable`은 Core blocker가 없다는 뜻이며 미연결 변경 확인, 사용자 승인 절차 또는 독립 검수 통과를 대신하지 않는다. |
| Declared Path / File | 선언은 기대 경로 또는 보호 경로이고, File은 Core의 base 비교에서 실제 확인된 변경 파일이다. 공개 경로 레이블이 없어도 노드와 관계는 유지된다. |
| Execution | handoff의 보존된 attempt를 읽어 로컬 검증·기록된 Worker·기타를 구분한다. 최신 시도에만 현재 회복 분류가 붙으며, 이전 시도는 기록 상태와 run 결과를 유지한다. 누락·충돌하는 ID는 구조화된 진단으로 남긴다. |

- `implements`와 `depends_on`은 계획 선언이다. 방향은 **후행 Task → 선행 Task**다. 위상 정렬은 선행 Task부터, 준비된 후보가 여러 개면 Task ID 순으로 제공한다. 전체 엔티티 그래프에는 DAG 제약을 적용하지 않는다.
- `depends_on.satisfaction`은 Core 선행 검증 상태, `waiting_reason`은 Core가 그 작업을 실제 `waiting`으로 판정하며 반환한 사유다. 위상 관계가 있더라도 기존 검증이 계속 유효한 후행 Task는 기다리지 않을 수 있다. 차단 경로는 사유 있는 관계의 도달 가능 부분 그래프로 표현한다. 실행 시간·비용이 없으므로 시간 기반 Critical Path를 제공하지 않는다.
- `verifies`는 검증 정의의 Task 귀속, `records_result`는 검증 정의의 현재 결과 슬롯이다. 둘 다 실행자나 실제 Worker 완료를 입증하지 않는다.
- `declares_path`, `declares_protected_path`는 계획 선언, `touches_path`, `protected_path_changed`는 유효한 Core 비교의 연결이다. 보호 경로 관계에는 Core blocker 여부를 별도로 표시한다.
- `requires_approval`은 Task가 계획 단위 검토에 포함된다는 뜻이다. `attempt_of`는 handoff 기록의 명시 Task 참조를 쓴다. `assigned_to`, `ran_on`, `retry_of`, 실행에서 과거 증거로의 관계, 독립 Review 관련 관계는 발행하지 않는다.

Schema는 필드 allowlist, 값과 끝점 ID 종류를 검사한다. 그래프 테스트는 참조 존재, ID 유일성 및 위상 순서도 검사한다. 다중 입력 조인이나 타임아웃을 승인 또는 Agent 종료로 재판정하는 기능이 없다.

## Digest 영향

| 영향 | 권위 있는 근거 | G1 제한 |
| --- | --- | --- |
| `DIRECT_PATH_CHANGE` | Core의 유효한 base 비교 및 Task 변경 경로 매칭 | Git base 대비 차이이며 검증 당시와 현재 사이의 diff는 아니다. |
| `GLOBAL_DIGEST_STALE` | Core `code_changed` | 공통 검증 범위 지문이 다르다는 뜻이다. 연결 파일의 존재나 변경 원인을 추론하지 않는다. |
| `CHECK_DIGEST_STALE` | Core `changed` | 이 상태가 소스 지문 변화도 함께 증명하지 않는다. Core 사유 우선순위를 그대로 둔다. |
| `DEPENDENCY_IMPACT` | 직접/보호 변경 또는 확인된 digest mismatch의 후행 도달 관계 | 영향 **후보**다. Core가 반환한 실제 대기나 증거 무효화가 아니다. |
| `PROTECTED_PATH_CHANGE` | 유효한 Core 비교에서 보호 경로에 걸린 실제 파일 | 선언과 구별한다. 비교 실패 시 파일을 추정하지 않는다. |

영향들은 겹칠 수 있다. `impact.comparison.availability=unknown`이면 직접 변경과 보호 파일 관계를 발행하지 않고, 독립적으로 증명된 stale 사유는 유지한다. `recheck_tasks`는 Core가 stale로 판단한 check가 있는 Task 목록이라도 실행 가능 목록은 아니다. Core가 저장소 소스를 비교하지 않았거나 결과에 지문이 없다면 Evidence의 적용 여부는 `unknown`이다. 이전 pass/failed outcome은 보존한다.

## 읽기 전용 보장 범위

- `project_graph`와 공개 투영 모듈은 파일을 읽거나 쓰지 않는다. 프로세스를 시작하거나 상태를 저장하지도 않는다. 입력은 이미 Core가 만든 `TaskBoard` 하나다.
- CLI의 `--tasks` 모드는 기존 `FileTaskSource`만 사용한다.
  - 읽는 것: 계획 파일, `--results`로 지정한 결과 파일과 그 승인·handoff·flow 사이드카, 작업 잠금 상태.
  - Git: Core의 기존 허용 목록 명령(`rev-parse`, `diff --name-status`, `ls-files --others`)만 `--no-optional-locks`, `GIT_OPTIONAL_LOCKS=0`으로 실행한다.
  - 검증 명령, Worker 실행, 승인 기록, Orca CLI·topology 조회는 하지 않는다.
- CLI는 표준 출력에만 쓴다. 출력 파일 옵션이 없다. Task 상태, 결과 슬롯, 승인·handoff 기록, 작업 잠금을 바꾸지 않는다.
- 근거 테스트는 `tests/test_graph.py`의 `CliTest`다.
  - `test_file_mode_does_not_run_verification_or_modify_repo`
  - `test_git_comparison_is_read_only_even_with_untracked_paths`: 임시 저장소의 실행 전후 파일 목록·내용을 비교한다.
  - `test_bad_plan_does_not_include_raw_error_or_input_path`
- **보장하지 않는 것.**
  - 실행 도중 다른 프로세스가 입력 파일을 바꾸는 경우의 일관성(`provenance.atomic: false`).
  - Git 자체가 만드는 운영체제 수준의 부수 효과(접근 시각 등).
  - `--include-paths`로 나간 상대 경로 이름의 공개 적합성.

## 공개 경계와 예시

자유 입력 제목·수락 기준·검증 설명·명령, 인증과 환경, stdout/stderr, 원본 handoff/Orca 응답, 승인 노트, 로컬 절대 경로와 PID를 복사하지 않는다. 파일명은 기본적으로 숨기고 `--include-paths`를 명시한 로컬 검토에서 보수적인 상대 경로만 허용한다. 사용자 선택 옵션은 상대 경로 이름의 의미가 공개 가능하다는 보장이 아니므로 외부 공유 전 검토한다. 공개 문서에 보이는 ID 해시는 같은 범위에서의 참조 수단이며 익명화나 권한 부여 수단이 아니다.

실행 가능한 합성 골든: [승인](../../tests/fixtures/graph_v1/approved.json) · [지문 변경](../../tests/fixtures/graph_v1/changed.json) · [Worker 기록과 상태 미확인](../../tests/fixtures/graph_v1/worker.json).
