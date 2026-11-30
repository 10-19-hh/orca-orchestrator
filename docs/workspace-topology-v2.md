# Workspace Topology 계약 v2 (`orca-orchestrator/topology@2`)

Orca와 Git이 보고하는 저장소, Worktree, 탭, 터미널, 에이전트 세션을 읽기 전용 JSON 문서 하나로 내보낸다. 작업·검증·검토를 다루는 [`snapshot@1`](snapshot-v1.md)은 별도 계약이며 바뀌지 않았다.

- 상태: **Phase 2.7-R2, 독립 재검수 전.** 제품 Gate는 `BLOCKED`다.
- 기계 판독용 계약: [`topology-v2.schema.json`](../src/orca_orchestrator/topology/topology-v2.schema.json) (JSON Schema 2020-12, 닫힌 스키마). `python -m orca_orchestrator.topology --schema`로도 출력한다. **필드의 타입과 허용 값은 스키마가 기준이다.**
- 표시·보존 정책: [LIFECYCLE_POLICY](studio-r2/LIFECYCLE_POLICY.md)
- 이전 계약: [topology@1](workspace-topology-v1.md). 문서와 fixture(`tests/fixtures/topology_v1`)를 보존한다.
- 고정 예시
  - `tests/fixtures/topology_v2`: 합성 장면 20개의 전체 문서 (회귀용, `ORCA_UPDATE_GOLDEN=1`로 재생성)
  - `tests/fixtures/topology_v2_modes`: Live·Recorded·Demo 이야기 하나씩. 기대값은 정책에서 직접 작성했고 코드로 생성하지 않는다.

## v1과 다른 점

| 항목 | v1 | v2 |
| --- | --- | --- |
| 관측 순서 | 초 단위 `observed_at` | 요청 순서. 같은 초와 시계 역행을 처리한다 |
| 목록 완전성 | `availability`만 | `complete`와 `scope`를 별도로 표시. scope가 없으면 완전하지 않다 |
| Host 미확정 | 같은 locator의 방에 배치 | `placement.state = unresolved`, `worktree_id = null` |
| 자리 | 세션마다 하나, 계속 유지 | `station_id`. 같은 pane의 새 대화가 이어 쓴다 |
| 표시 | 모든 기록 | `presentation.visibility`. 휴면·정리된 기록은 집계에서 빠진다 |
| 상한 | 없음 | `capacity` |
| 터미널 연결 | `connected` 원값 | 종료 보고·verdict와 함께 판정한 `connected`, `process_state` |
| 이름 | 공개 | 기본 숨김 (`disclosure`) |
| Live·Recorded ID | 같을 수 있음 | 모드별로 분리 |

v1이라는 이름으로 서로 다른 의미의 문서가 나간 적이 있다. `3d59272`의 `end_evidence`는 `terminal_exit`였고 이후는 `demo_synthetic`뿐이다. 두 문서는 이름으로 구별되지 않는다.

## 최상위 필드

| 필드 | 내용 |
| --- | --- |
| `schema` · `mode` · `demo` | 계약 이름, `live`·`recorded`·`demo`, 합성 장면 정보 |
| `identity_namespace` | 이 문서의 ID가 유효한 범위 (아래) |
| `disclosure` | `shareable`(기본, 이름 숨김) · `local_detail`(명시적 요청) · `synthetic` |
| `observed_at` · `sequence` | 벽시계 시각(표시용)과 tracker가 받아들인 순번 |
| `runtime` | 상태, 버전, `generation`(관측된 Runtime ID가 바뀐 횟수. 관측 사이의 재시작은 세지 못함) |
| `capabilities` | 기능별 근거 등급, 가용성, `degraded`(업스트림이 증거를 주지 않아 낮춰 제공) |
| `sources` | 출처별 `availability`, `complete`, `scope`(`complete`·`incomplete`·`absent`·`malformed`·`not_applicable`), 호스트별 `host_scope` |
| `summary` | `rooms`, `sessions`(`VISIBLE`+`AWAY`, 종료 제외), `working`, `attention`, `unobservable`, `ended`, `away`, `dormant`, `dismissed`, `unresolved` |
| `repositories` · `worktrees` · `tabs` · `terminals` · `agent_sessions` | 아래와 스키마 |
| `capacity` | 종류별 `limit`·`retained`·`not_admitted`(이번 관측에서 들이지 못함)·`evicted`(누적 정리). 초과하면 `state = exceeded` |
| `diagnostics` | 사용할 수 없는 출처, 알 수 없는 참조, `capacity_exceeded` |
| `provenance` · `not_included` | 출처와 일부러 내보내지 않는 정보. Recorded는 `recording`에 순서·범위 한계를 적는다 |

## `agent_sessions[]`

세 층을 섞지 않는다.

- **생애 주기**: `lifecycle`, `missing_since`, `ended_at`, `end_evidence`. `lifecycle`의 `active`·`missing`·`unknown`은 목록에서의 상태이고 실제 종료 여부가 아니다. 종료는 `ended`뿐이며 Live·Recorded에서 생기지 않는다.
- **관측**: `observation`(`status`, `observed_now`, `last_seen_at`, `scope_complete`, `consecutive_misses`), `freshness`, `open_place`, `connection`, `process_exit`.
- **표시**: `presentation`(`intent`, `new`, `visibility`, `reason`, `stale`), `station_id`, `placement`.

| 필드 | 의미 |
| --- | --- |
| `session_id` | 이 tracker의 화면 기록 ID. 임시 → 확정 승격 때 유지된다 |
| `identity` | `basis`·`confirmed`, 확정되면 `canonical_ref`, 같은 프로세스로 확인되어 합쳐진 임시 기록 `merged_from` |
| `kind` · `provider` · `provider_basis` · `agent_type` | 종류와 Provider, 근거 |
| `worktree_id` · `placement` | 방. `unresolved`면 `null`, `unlisted`면 목록에 없는 Worktree |
| `places` | 열린 패널. 이번에 보지 못한 곳은 `observed_now: false`. 휴면 기록의 패널은 `terminals`에 없을 수 있다 |
| `open_place` | `confirmed` 목록에 있는 패널 · `orphan_pty` 화면 없는 PTY만 · `not_listed` 완전한 목록에 없음(닫혔거나 잠듦) · `unverified` · `chat_listed` |
| `connection` | 열린 패널의 현재 연결. orphan PTY는 어느 쪽으로도 근거가 되지 않는다 |
| `process_exit` | 프로세스 종료 보고. 생애 주기를 바꾸지 않는다 |
| `activity` · `last_activity` · `activity_basis` · `activity_detail` | Orca가 보고한 상태 |
| `arrival` · `reappeared` · `incarnation_changed` · `possible_predecessor` | 도착 순서, 재발견, 프로세스 교체, 동일성 미확인 이전 기록 |
| `worker` | 합성 DEMO 연결만 |

`intent` 우선순위는 v1과 같고 한 가지가 바뀌었다. `done`인데 연결된 열린 패널을 확인하지 못하면 `ambient`·`work_done`이 아니라 `unobservable`이다.

`visibility`는 `VISIBLE` · `AWAY` · `DORMANT` · `DISMISSED`다. `DORMANT`와 `DISMISSED`는 종료가 아니며 퇴장 연출이 없다.

## `terminals[]`

`pane_key` · `tab_id` · `leaf_id` · `worktree_id`(Host 미확정이면 `null`) · `listed` · `orphaned` · `incarnation_id` · `incarnation_changed` · `agent_identity` · `liveness` · `role` · `session_ids` · `first_seen_at` · `last_seen_at`

- `exit_reported` · `exit_cause` · `exit_proof`: 종료 관련 보고와 그 보고가 증명하는 것
- `process_state`: `exited`(확인됨) · `live`(verdict) · `conflicting`(서로 모순) · `unknown`
- `connected`: 판정한 현재 연결. 종료가 확인되면 `false`, 증명되지 않은 보고나 `unverifiable`이면 `null`
- `association`: `session_ids`를 이은 근거. `pane`(같은 패널 키) 또는 `recorded_pane`(orphan PTY의 마지막 기록. 같은 Host·Worktree이고 그 패널에 다른 행이 없고 주장이 하나일 때만)

## 식별자와 namespace

| | Canonical (`identity.canonical_ref`) | Presentation (`session_id`) | Station (`station_id`) |
| --- | --- | --- | --- |
| 범위 | 모드 + Recorded의 Runtime + Host + 종류 + Orca 세션 ID | tracker 하나 | tracker 하나의 방 |
| 생김 | 확정된 세션만 | 모든 기록 | 방이 정해진 기록 |
| 끊김 | 업스트림이 ID를 재사용하면 구별 못 함 | 정리(evict), tracker 재시작 | 방 이동, 같은 pane의 새 대화에 인계 |

- Live와 Recorded의 세션·탭·패널·프로세스·저장소·그룹·호스트 ID는 서로 다르다. 모드 사이에서 이을 수 있는 것은 `identity_namespace.joinable_across_modes`뿐이며 현재 로컬 `worktree_id`다. 이는 Orca의 경로 없는 키를 그대로 쓴다.
- Recorded의 `scope`는 기록에 Runtime ID가 있을 때만 있다. 없으면 서로 다른 호스트의 기록을 같은 이름 공간으로 볼 수 있다(`runtime_scoped: false`).
- Runtime 재시작 전후의 연속성과 같은 세션 ID의 재사용 여부는 **보장하지 않는다**. 관측할 필드가 없다.
- 공개 ID는 결정적 해시로 만든 **가명**이며 익명 ID가 아니다. 원본 ID를 아는 사람은 같은 값을 계산해 다시 연결할 수 있다.
- 향후 Cross-Plane Binding(Graph 등)은 같은 `schema`·`mode`·`scope` 안의 `canonical_ref`와 `worktree_id`만 참조한다. `session_id`와 `station_id`는 화면용이며 다른 평면의 키로 쓰지 않는다. 원본 Orca ID는 제공하지 않는다.

## 전환과 캐시

- **v1 소비자**: 자동 변환이 없다. `topology.contract.require_v2`는 v1과 그 밖의 값을 `UnsupportedTopologyVersion`으로 거부한다. v1 fixture는 그대로 읽을 수 있다.
- **v1 또는 v2로 내보낸 문서**: 재생 입력이 아니다. `--recorded`가 명시적으로 거부한다.
- **Legacy Recorded(원본 캡처)**: 계속 읽는다. 파일 순서를 요청 순서로 본다. 출력은 v2이며 ID는 v1 재생 결과와 다르다.
- **캐시**: `topology.contract.cache_key` = `schema|mode|scope`. v1에서 저장한 자리·ID·문서는 모두 버린다.

## 공개 데이터 정책

1. 필드는 이름으로 고른다. 알 수 없는 필드, 경로, 핸들, PTY ID, 제목, 미리보기, 대화, 오류 원문은 내보내지 않는다.
2. 값에도 정책을 적용한다. 열거형·숫자·해시가 아닌 자유 문자열은 저장소·Worktree·브랜치 이름뿐이며 **기본으로 숨긴다**. 로컬 `worktree_id`는 Orca 키의 정해진 형태만 그대로 내보내고 나머지는 해시한다.
3. 이름은 `--local-details` 또는 로컬 Preview에서만 보인다. 경로·주소·대입 형태는 그때도 버리고, 알려진 자격 증명 형태는 최선의 노력으로 거른다. **정규식은 비밀 제거를 보장하지 않는다.** `local_detail` 문서는 공유하지 않는다. Preview를 파이프로 출력하면 `shareable`이다.
4. 원본 응답 저장은 조회 전에 거부한다.

## 실행 경계

- Orca는 정확한 읽기 명령 5개만, 해석된 실행 파일 하나로 실행한다. 경로는 명시 값 → `ORCA_CLI_COMMAND` → 설치 경로 → `ORCA_CLI_BIN_DIR` 순서이고 `PATH`는 찾지 않는다. 실제 실행에서는 **절대 경로만** 시작한다. 지정된 파일 자체는 신뢰하며 서명이나 해시를 검증하지 않는다.
- Git은 `PATH`의 절대 경로 항목에서만 찾는다. 현재 디렉터리와 상대 항목은 건너뛴다. 그 항목에 있는 파일은 신뢰한다.
- 셸을 쓰지 않는다. 명령마다 시간 제한이 있고 stdout·stderr는 각각 4 MiB까지다.

## 업스트림 근거

| 버전 | 확인한 것 |
| --- | --- |
| 1.4.264 | 과거 Windows 실제 읽기(조사 보고), 소스. `version_verified`의 유일한 값 |
| 1.4.280 | 소스. R1 실행자의 macOS 실제 읽기 기록이 있으나 이 작업에서 재확인하지 않음 |
| 1.4.283 | 소스. 이 작업 환경에 설치된 버전이며 실제 조회는 하지 않음 |

`agent list` 행, host scope, `recordedPaneKey`, `exitCause`, `verdict`의 계약은 세 버전에서 같다. `exitCause`의 `host_lost` 사유는 1.4.280부터 있다. 설치 버전이 다르다는 이유로 `PINNED_ORCA_VERSIONS`를 바꾸지 않는다.
