# SQLite 저장소 (M3-1, M3-2, M3-3)

`src/orca_orchestrator/store/` — 표준 라이브러리 `sqlite3`만 쓰는 저장소다.
M3-1은 스키마·마이그레이션·단일 writer 규칙을 만들었고, M3-2-1은 JSON 상태 폴더를 가져오고 다시 내보내는
기능과 스키마 버전 2를 더한다([가져오기·내보내기](#가져오기와-내보내기-m3-2-1)). M3-2-2부터 상태 폴더에
`store.db`가 있으면 루프가 상태를 store에 두고, M3-3은 [run 상태 기계와 재시작 복구](#run-상태-기계-m3-3)를 더한다.

```python
from orca_orchestrator.store import open_store

with open_store("state/store.db") as store:          # writer: 잠금 + WAL + 마이그레이션
    with store.write() as tx:                        # BEGIN IMMEDIATE, 예외면 ROLLBACK
        tx.execute("INSERT INTO tasks (id, title) VALUES (?, ?)", ("T-1", "..."))
    store.record_command("loop", "dispatch:T-1:1", "sha256:...")   # 멱등 receipt

reader = open_store("state/store.db", readonly=True)  # 잠금 없음, 쓰기 불가
```

## 열기와 버전

- `PRAGMA user_version`이 스키마 버전이다. `schema.MIGRATIONS[n-1]`이 버전 n-1 → n이고,
  버전마다 문장들과 `PRAGMA user_version = n`을 한 `BEGIN IMMEDIATE` 트랜잭션으로 적용한다
  (버전이 반만 적용되는 일이 없다). 이미 최신이면 아무것도 실행하지 않는다(`store.migrations_applied == ()`).
- 현재 버전은 3 (`SCHEMA_VERSION`). 이전 버전 DB를 writer로 열면 빠진 마이그레이션만 차례로 실행된다
  (버전 1이면 `migrations_applied == (2, 3)`, 기존 행은 그대로). DB 버전이 이보다 높으면 `SchemaVersionError`로 거부한다.
  이 검사는 `journal_mode` 변경이나 마이그레이션보다 먼저 하므로 모르는 DB에는 아무것도 쓰지 않는다.
  읽기 전용 열기도 같은 경우 거부한다(이 코드가 그 스키마를 해석할 수 없으므로).
- 이미 나간 마이그레이션은 고치지 않고 다음 버전을 추가한다.

## 연결 설정 (설정 후 다시 읽어 확인)

| 설정 | 값 | 확인 |
|---|---|---|
| `foreign_keys` | `ON` | 연결마다 설정 후 1인지 읽음, 아니면 `PragmaCheckError` |
| `busy_timeout` | 기본 5000ms (`busy_timeout_ms`) | 설정 후 같은 값인지 읽음 |
| `journal_mode` | `WAL` | writer가 설정, writer·reader 모두 `wal`인지 읽음 |

결과는 `store.settings`에 남는다.

**쓰기는 `store.write()`로만** 한다. `BEGIN IMMEDIATE`로 시작해 성공하면 COMMIT, 어떤 예외든 ROLLBACK 후 다시 던진다.
중첩은 거부한다. 그 밖의 곳(`store.query`)에서 INSERT/UPDATE/DELETE/DDL/BEGIN/COMMIT/pragma 설정을 하면
SQLite authorizer가 막고 `WriteOutsideTransactionError`가 난다(authorizer가 모든 문장을 보도록 문장 캐시는 끈다).

## 단일 writer

- writer는 DB 옆 `<db>.writer.lock` 파일에 OS 잠금을 기다리지 않고 건다
  (Windows `msvcrt.locking`, 그 밖 `fcntl.flock`). 같은 프로세스의 두 번째 연결도, 다른 프로세스도
  `WriterLockedError`로 바로 거부된다. 같은 프로세스 안은 잠금 경로 집합으로도 한 번 더 막는다.
- 첫 writer가 `close()`하면(또는 프로세스가 죽으면 OS가) 잠금이 풀려 다시 열 수 있다.
  잠금 파일은 지우지 않는다(지우면 다음 writer와 경합).
- `readonly=True`는 잠금을 잡지 않고 `mode=ro`로 열어 writer와 함께 열 수 있다. 쓰기는 `ReadOnlyStoreError`.

- **파일 하나 = store 하나** (M3-3): hard link가 여럿인 DB, `.DB`처럼 다른 철자로 새로 만들기, Windows에서 대소문자만 다른
  이웃 파일은 `StoreIdentityError`로 거부한다. writer는 열 때 폴더·DB·잠금 파일의 파일 ID를 기억하고 `write()`마다 비교해,
  경로가 다른 파일을 가리키게 되면 쓰지 않는다. 손상된 DB는 `StoreError`로 거부하고 그대로 둔다.
- **잘린 DB 차단 (MMV-05)**: 일부 환경에서 SQLite는 1바이트 파일을 빈 DB로 열 수 있다. writer는 잠금을 획득한 뒤,
  reader는 읽기 전용 연결 전에 운영체제에서 파일 크기를 확인한다. 기존 파일이 [SQLite 헤더](https://www.sqlite.org/fileformat2.html#the_database_header)
  크기인 100바이트보다 작으면 0바이트라도 `StoreError`로 중단한다. 원본을 초기화하거나 Worker를 보내지 않는다.
  새 store는 파일이 없는 경로에 만든다. 이 검사는 헤더 길이만 확인하며 더 큰 파일의 무결성을 보증하지 않는다.
  손상이 의심되면 DB와 관련 파일을 보존하고 기존 실행 상태를 대조한다. 빈 파일로 교체하거나 새 세션에서 같은 작업을 다시 보내지 않는다.

### WAL 결정

design/core-reliability `STORAGE.md`는 `journal_mode=DELETE`를 권했다. MVP_PLAN M3-1이 WAL로 정했으므로 WAL을 쓴다.
writer는 하나로 고정되어 있어 WAL의 장점(쓰는 동안 reader가 막히지 않음)만 얻고, 여러 writer 경합은 잠금 파일이 먼저 막는다.
WAL은 `-wal`·`-shm` 파일을 DB 옆에 만들며, 네트워크 드라이브에서는 쓰지 않는다(같은 머신의 로컬 디스크 전제).

## 스키마 버전 1

모든 시각은 UTC ISO-8601 텍스트(`strftime('%Y-%m-%dT%H:%M:%fZ','now')` 기본값). JSON 칸은 `json_valid` CHECK.

| 테이블 | 기본키 | 외래키 | UNIQUE·기타 제약 |
|---|---|---|---|
| `requirements` | `id` | — | |
| `tasks` | `id` | — | `spec_json` (계획의 작업 명세) |
| `task_deps` | (`task_id`, `depends_on`) | 두 끝 모두 `tasks(id)` (`task_id` CASCADE, `depends_on` RESTRICT) | 자기 자신 의존 금지 CHECK |
| `runs` | `id` | `task_id` → `tasks` | (`task_id`, `attempt`); **활성 run은 task당 1개** — 부분 UNIQUE 인덱스 `runs_one_active_per_task ON runs(task_id) WHERE state IN (활성)`; `state` CHECK |
| `run_events` | `id` | `run_id` → `runs` | (`run_id`, `seq`) |
| `usage_observations` | `id` | `run_id` → `runs` (NULL 허용, SET NULL) | (`scope`, `source`, `metric`, `observed_at`) |
| `reviews` | `id` | `run_id` → `runs` | (`run_id`, `reviewer`, `round`); `verdict` ∈ pass·changes_requested·fail |
| `approvals` | `id` | `run_id` → `runs` | (`run_id`, `kind`); `decision` ∈ approved·rejected |
| `evidence` | `id` | `run_id` → `runs` | (`run_id`, `kind`, `location`); `sha256` 64자 또는 NULL |
| `command_receipts` | `id` | — | (`scope`, `command_key`); `scope`·`command_key`·`payload_digest` 변경 금지 트리거 |

- run 상태(버전 1·2): 활성 `dispatching`, `running`, `verifying`, `approval_pending`, `reconcile` /
  종료 `succeeded`, `failed`, `blocked`, `cancelled`. 지금 값은 버전 3 참조.
- `command_receipts`: `store.record_command(scope, key, digest)`는 같은 키·같은 digest면 기존 receipt를 돌려주고(`created=False`),
  다른 digest면 `ReceiptConflictError`로 거부하고 아무것도 바꾸지 않는다. DB 수준에서도 UNIQUE와 트리거가 같은 규칙을 지킨다.
- 요구사항↔작업 연결 표는 없다(작업의 `requirements`는 `spec_json` 안).

## 스키마 버전 2 (M3-2-1)

버전 1은 고치지 않고 `schema.MIGRATIONS[1]`로 더한다. `TABLES`는 12개(버전 1의 10개 + 아래 2개).

| 바뀐 것 | 내용 |
|---|---|
| `documents` (새 테이블) | 가져온 JSON 파일 하나당 한 행. `kind`(UNIQUE; `loop-state`·`config`·`confirmations`·`plan`·`results`·`handoff`·`approval`·`flow`), `path`(가져온 경로), `sha256`(파일 바이트), `raw`(원문 그대로), `body_json`(행으로 옮긴 부분을 뺀 나머지 문서 — 아래 표), `imported_at` |
| `check_results` (새 테이블) | verification-results@1의 `results` 항목을 파일 순서(`position`, UNIQUE)대로: `task_id`, `check_id`, `outcome`(passed·failed), `run_id`(그 결과를 기록한 시도, 실행 기록에 남아 있을 때만; `runs` FK, SET NULL), `entry_json`(항목 원문). `task_id`는 FK가 아니다(계획에서 빠진 작업의 결과도 남을 수 있음) |
| `requirements.position`, `tasks.position`, `runs.position` (칸 추가) | 원래 파일의 배열 순서. NULL 허용(가져오지 않은 행), NULL이 아닌 값은 부분 UNIQUE 인덱스 |

## 스키마 버전 3 (M3-3)

| 바뀐 것 | 내용 |
|---|---|
| `runs.state` | 활성 상태에 `prepared`, `timeout`, `lost`, `stop_unknown` 추가. 부분 UNIQUE 인덱스도 이 활성 목록을 쓴다 |
| `runs.dispatch_id`, `runs.orca_run` (칸 추가) | Orca의 실행 ID. 이미 가져온 Worker 시도는 `check_run` 이벤트에서 채운다 |
| `run_observations` (새 테이블) | run마다 마지막 worker-show 결과: 질문 번호(`requested_seq`)와 반영된 번호(`applied_seq`), 직전 관측, 종료 증거(`exit_json`) |

SQLite는 CHECK를 바꿀 수 없어 `runs`를 새로 만들어 옮긴다. 그동안만 외래키를 끄고, 커밋 전에 `foreign_key_check`로 확인한다
(어긋나면 롤백, 버전 2 그대로). 버전 3 DB는 M3-2 코드로 열 수 없다(`SchemaVersionError`).

## run 상태 기계 (M3-3)

`store/runs.py`의 `TRANSITIONS`가 유일한 전이 표다. 표에 없는 전이는 `TransitionRefused`이고 아무것도 기록하지 않는다.
전이마다 같은 트랜잭션에서 `run_events`에 `transition` 한 행(`from`, `to`, `reason`, 있으면 `person`·실행 ID·`head_sha`)을 남긴다.

| 상태 | 다음 상태 |
|---|---|
| `prepared` (배정, 보낸 것 없음) | `dispatching`, `verifying`, `cancelled` |
| `dispatching` (전송 의도 기록) | `running`, `failed`, `timeout`, `lost`, `stop_unknown`, `reconcile` |
| `running` | `verifying`※, `blocked`※, `cancelled`※, `timeout`, `lost`, `stop_unknown`, `reconcile` |
| `verifying` | `approval_pending`, `succeeded`(M5 구현 검증 종료), `failed`, `blocked`, `cancelled`(사람), `timeout`, `stop_unknown`, `reconcile` |
| `approval_pending` | `succeeded`, `cancelled`, `reconcile` |
| `timeout`, `lost`, `stop_unknown` | `cancelled`(사람), `failed`(사람) |
| `reconcile` | `cancelled`※, `failed`※ |
| `succeeded`, `failed`, `blocked`, `cancelled` | 없음 (종료) |

(사람) = 확인한 내용(`person`)이 있어야 한다. ※ = 그 run의 Dispatch·Orca Run에 묶인 종료 증거나 사람 확인이 있어야 한다.
구현 Worker의 종료를 이미 확인한 뒤 로컬 검증이 시간 초과되어 재개 정보가 남으면 루프는 `reconcile`에서 기다린다.
해당 run은 `verifying`으로 유지해 같은 작업의 새 배정을 막는다. `retry-checks`는 이 run의 종료 관측과
직전 로컬 검증을 대조하며 새 Worker run을 만들지 않는다. Worker의 `timeout`에서 검증으로 가는 전이는 없다.

`timeout`·`lost`·`stop_unknown`은 종료가 아니다. 사람이 확인하기 전까지 활성 run이며 같은 task에 새 run을 배정하지 않는다.

**배정과 전송** (`RunLedger.claim`, `dispatch`)

- task당 활성 run은 하나다. 코드 검사와 별개로 부분 UNIQUE 인덱스가 막는다.
- 전송 한 번 = `command_receipts` 한 행(scope `dispatch`, key = run id, digest = 명령 인자). 의도를 커밋하고 다시 읽어 확인한 뒤에만 보낸다.
  같은 명령을 다시 보내면 저장된 답을 돌려주고, 답이 저장되지 않았으면 UNKNOWN을 돌려준다(어느 쪽도 다시 보내지 않음).
  다른 명령이면 `ReceiptConflictError`.
- 의도를 커밋한 뒤 Orca를 부르기 직전에 루프가 세션 시간 상한과 사용량 관측을 그 시각으로 다시 검사한다(Review r1). 거부하면 보내지 않고
  receipt에 `not_started`, run에 `dispatching → failed`(사유 포함), JSON 실행 기록에 `not_started`를 남긴다. 세션 상한이면 `stopped`,
  관측 만료면 `RECHECK_REQUIRED`로 멈춘다.
- 배정 전에 checkout 안의 다른 `*.handoff.json`(접미사 대소문자 무관)도 읽는다(`store/legacy.py`). 같은 task ID의 끝나지 않은 기록, 읽을 수 없는
  기록, 잠긴 기록이 있으면 거부한다. 계획은 구분하지 않는다(시험 데이터의 `T-1` 기록도 실제 `T-1`을 막는다). 파일은 고치지 않는다.

**종료 증거** (`RunLedger.observe`, Review r1)

- run에 저장된 Dispatch ID와 Orca Run ID가 응답에 모두 있고 같을 때만 그 응답을 쓴다(`not_about`). 하나라도 빠지거나 다르면
  응답이 없는 것과 같다. 정상 폴링·재시작 복구·실행 기록 조회(`WorkerProbe`)의 종료 판정이 같으며, `exit_json`의 ID는 DB가 아니라 응답에서 가져온다.

**재시작 복구** (`RunLedger.recover`, `loop run`이 시작할 때)

| 활성 run | 하는 일 |
|---|---|
| `prepared` | 보낸 적이 없으므로 `cancelled` |
| `dispatching` | 전송 여부를 모르므로 `reconcile` |
| loop 상태에 없거나 단계·실행 ID가 다름 | `reconcile` |
| `running` | Orca에 한 번 물어 Dispatch ID와 Run ID가 모두 같으면 계속, 아니면(응답 없음 포함) `reconcile` |
| `timeout`, `lost`, `stop_unknown`, `reconcile` | 그대로 두고 사람에게 알림 |

### 한계

- store 두 개(상태 폴더 두 개)는 서로의 run을 모른다. 같은 worktree의 이중 배정은 store가 아니라 아래 worktree 배정 기록이 막는다(Review r1).
- `store.db`를 지우면 run 이력도 사라진다. 그때는 JSON 실행 기록의 claim만 남아 막는다.

### worktree 배정 기록 (Review r1)

끝내지 않은 작업을 가진 상태 폴더는 worktree마다 하나다(`loop/worktree.py`). 두 상태 폴더가 공유하는 곳은 그 worktree의 Git 폴더
(`git rev-parse --absolute-git-dir`)이므로 경로 철자·junction이 달라도 같은 기록을 보고, 커밋되지 않는다.

- `orca-loop/holder.json`은 마지막으로 보낸 상태 폴더를 가리킨다. 다른 상태 폴더가 보내려 하면 그 폴더의 상태를 읽어, 단계가
  `idle`·`stopped`·`done`이고 활성 run이 없을 때만 넘겨받는다. 작업 ID가 달라도 같다. 리뷰 대기처럼 활성 run이 없는 중간 단계도 막는다.
- 상태를 읽을 수 없거나 폴더가 없어졌으면 `reconcile`로 멈춘다. 사람이 Orca에서 Worker 종료를 확인한 뒤 메시지에 나온 파일을 지운다.
- 마지막 전송의 작업·시도와 결과 파일도 적는다. 실행 기록(`handoff@1`)에 그 시도가 없으면 최신 기록이 빠진 것이므로 이전 승인을 쓰지
  않는다([세션이 바뀔 때](loop-m1.md#세션이-바뀔-때)).
- `orca-loop/holder.lock`을 이 검사부터 worker-start 응답 저장까지 잡는다. JSON 백엔드와 SQLite 백엔드 모두에 적용한다.
- 이 기록이 없던 버전의 루프가 보낸 작업은 보이지 않는다. 이전 버전에서 시작한 작업은 끝낸 뒤 새 상태 폴더를 쓴다.

### 시험

`tests/test_store_runs.py`(전이 전부, 커밋 전 강제 종료, 동시 배정, 멱등 전송, 실행 ID 대조, 버전 2 → 3), `tests/test_loop_runs.py`(루프 수준
재시작), `tests/test_store_x1a.py`(X1-A 이관, `docs/m3-acceptance/x1a-tests.md`).

## 가져오기와 내보내기 (M3-2-1)

```powershell
python -m orca_orchestrator.loop --home H import-store [--store PATH]   # 기본 H\store.db
python -m orca_orchestrator.loop --home H export-store --out DIR [--store PATH]
```

### 무엇을 가져오나

| 파일 | 형식 | 행 | `documents.body_json`에 남는 것 |
|---|---|---|---|
| `H/loop-state.json` | loop-state@1 | `approvals` (아래) · 현재 시도의 `runs.state` | 문서 전체 |
| `H/config.json` | loop-config@1 | — | 문서 전체 |
| `H/confirmations.json` | loop-confirmations@1 | — | 문서 전체 |
| 세션 `plan` | task-plan@1 (필수) | `requirements`(id·title·acceptance), `tasks`(`spec_json` = 작업 객체 원문), `task_deps`(`depends_on`) | `requirements`·`tasks`를 뺀 나머지(`schema`, `base`) |
| 세션 `results` | verification-results@1 | `check_results`, `evidence` | `results`를 뺀 나머지 |
| `<results>.handoff.json` | handoff@1 | `runs`, `run_events` | `attempts`를 뺀 나머지 |
| `<results>.approval.json` | approval@1 | — | 문서 전체 |
| `<results>.flow.json` | flow-status@1 | — | 문서 전체 |

없는 파일은 없는 대로 둔다(세션이 없으면 상태 폴더의 세 파일만, 세션이 있으면 계획은 반드시 있어야 함).
`notifications.log`(JSON 아님)와 `--checks` 검증 명령 목록·승인 파일은 가져오지 않는다.

- **실행 시도**: 시도 하나 = `runs` 한 행(`id` = `attempt`, `attempt` = 그 작업의 몇 번째 시도, `worker` = `executor`,
  `base_sha`, `started_at`, `ended_at`; `head_sha`는 실행 기록에 없어 NULL; `dispatch_id`·`orca_run`은 마지막 Worker 실행의 ID). `run_events` seq 1은 `attempt`
  (시도 객체에서 `runs`를 뺀 원문), seq 2부터는 `check_run`(각 실행 원문).
  `runs.state`: 사람이 종료를 확인한(`resolved`) 시도 `cancelled`, `running` → `running`, `unknown` → `reconcile`,
  `ended` → 실패한 실행이 있으면 `failed` 아니면 `succeeded`. 단, loop-state의 `attempt`가 가리키는 시도는 루프 단계를 따른다
  (`dispatching`·`waiting_handoff`→`running`·`verifying`·`approval_pending`·`reconcile`·`blocked`).
  계획에 없는 작업의 시도는 `position`이 NULL인 자리표시 `tasks` 행에 붙인다(계획으로 내보내지 않음).
- **승인**: loop-state `approved`의 작업마다 그 작업의 마지막 시도에 `approvals` 한 행
  (`kind` = `loop-approve`, `decision` = `approved`, `decided_by` = `loop approve`, `note`·`decided_at`은 그 작업의 마지막
  `approved` 이벤트). 붙일 시도가 없으면 행은 만들지 않는다(loop-state 문서에는 그대로 남음).
  이전 세션의 승인과 승인하지 않은 작업(`approvals` 필드, [세션이 바뀔 때](loop-m1.md#세션이-바뀔-때))은 loop-state 문서 안에만 있다.
- **검사 증거**: 결과 항목의 `<results 파일 이름>#<task>/<check>`를 `result_ref`로 가진 실행이 있으면 그 시도에
  `check_results.run_id`와 `evidence` 한 행(`kind` = `check:<check>`, `location` = 항목의 `evidence` 문구 또는 그 참조).

### 한 트랜잭션, 왕복 확인

1. `loop.lock`을 잡는다(`loop.state.single_writer`). 실행 중인 루프가 있으면 `StateError`로 거부하고
   store를 만들지도 않는다(CLI 종료 코드 2).
2. 모든 파일을 읽고 형식을 확인한다(각 모듈의 `parse_*`). 손상된 JSON이나 다른 schema면 `ImportRefused`이고
   store는 열지도 않는다.
3. store를 writer로 열고(이전 버전이면 최신으로 올라감) **한 `BEGIN IMMEDIATE` 트랜잭션**에서 receipt와 모든 행을 넣는다.
   store가 없었으면 같은 폴더의 다른 이름으로 만들고, 커밋해 닫은 뒤에만 `store.db`로 이름을 바꾼다(`store.new_store`, Review r1).
   거부되거나 중단된 이관은 `store.db`를 남기지 않으므로 루프는 계속 `loop-state.json`을 쓴다. 옮긴 store의 `-wal`·`-journal`이 남아 있으면 거부한다.
4. 커밋 전에 같은 트랜잭션에서 `exporter.build_documents`로 모든 문서를 행에서 다시 만들어 원래 파일의 JSON 값과
   비교한다(`exporter.canonical`: 키 순서·공백 무관, `true`와 `1`은 다름). 하나라도 다르거나 제약 위반(예: 계획에 없는
   `depends_on`)이면 롤백한다. 이미 있던 store는 그대로이고, 새 store는 생기지 않는다.

원본 JSON 파일은 읽기만 한다(`loop.lock` 파일만 잡았다 놓는다).

### 멱등과 바뀐 원본

`command_receipts`의 한 receipt(scope `import-store`, key `loop-home`)가 가져온 파일 목록(종류·경로·sha256, 없는 파일 포함)의
digest를 가진다. 같은 상태 폴더를 다시 가져오면:

- 파일이 모두 같으면 receipt만 확인하고 아무것도 바꾸지 않는다(`ImportResult.created == False`, CLI "바꾼 것 없음").
- 하나라도 바뀌었거나(내용, 새로 생긴 파일, 없어진 파일) 다른 상태 폴더면 `ImportRefused`로 거부한다. 메시지에
  처음 가져온 곳과 바뀐 파일이 나오고, store는 그대로다(덮어쓰지 않음). 다시 가져오려면 새 store 경로를 쓴다.

store 하나는 상태 폴더 하나의 가져오기를 담는다.

### 내보내기

`export-store`는 store를 읽기 전용으로 열어 문서마다 `build_documents`로 다시 만들어 `--out` 폴더에 쓴다.
상태 폴더 파일은 `loop-state.json`·`config.json`·`confirmations.json`, 세션 파일은 원래 파일 이름으로 쓴다
(문서 안의 경로, 예: 세션의 `plan`은 원래 값 그대로). 폴더에 같은 이름의 파일이 이미 있거나 두 문서가 같은 이름이 되면
아무것도 쓰지 않고 거부한다. 왕복 규칙: 내보낸 각 파일은 가져온 원래 파일과 JSON 값으로 같다.

### 시험

`tests/test_store_import.py` — 고정 데이터 `tests/fixtures/store_import/`(공통 `plan.json`과 `approval_pending`·`blocked`·`reconcile`
상태 폴더·결과·실행 기록·승인 기록; 시나리오별 필수 파일 집합을 먼저 확인; 시험이 임시 폴더로 복사하고 `@WORK@`를 그 경로로 바꿈): 세 경우 왕복 동일과 원본 무변경,
행 내용(순서·의존·run 상태·승인·증거), 두 번 가져오기 멱등, 바뀐 원본·새 파일·다른 상태 폴더 거부, 실행 중 `loop.lock` 거부(다른 프로세스),
손상된 JSON·다른 schema·트랜잭션 안 실패의 롤백, 버전 1 DB가 버전 2로 올라간 뒤 가져오기, CLI 두 명령.

## 루프 상태 백엔드 (M3-2-2)

상태 폴더에 `store.db`가 있으면 루프는 loop-state@1을 그 store에 둔다(`loop.state.StoreStateBackend`; 없으면
`JsonStateBackend`, 지금까지와 같음). 스키마는 바꾸지 않고 버전 2의 `documents` 표를 쓴다.

- loop-state는 `documents`의 `kind = 'loop-state'` 한 행이다. 저장 한 번 = `Store.write()` 한 트랜잭션: `body_json`(문서),
  `raw`(`loop-state.json`이었다면 들어갔을 글자, `write_json`과 같은 형식), `sha256`(그 `raw`)을 바꾸고, 같은 트랜잭션에서 다시 읽어
  문서와 다르면 롤백한다. 행이 없으면(가져온 상태 폴더에 `loop-state.json`이 없었거나 빈 store) 새로 넣는다(`path` = 상태 폴더의
  `loop-state.json`). `path`·`imported_at`은 바꾸지 않는다.
- 그래서 루프가 store에서 돈 뒤에는 loop-state 행이 가져온 원본과 다르다. 가져온 원본의 경로·sha256은 import receipt
  (`command_receipts` scope `import-store`의 `result_json.files`)에 남고, 다시 가져오기 거부 메시지는 그 목록과 비교한다.
  `export-store`는 지금의 loop-state를 내보낸다(되돌리기에 씀). 다른 문서와 행(계획·결과·실행 기록·config …)은 가져올 때의 기록이다.
- 루프 명령은 `loop.lock`을 잡은 뒤 store를 writer로 연다(명령이 끝날 때까지). 다른 writer가 있으면 `StateError`로 거부한다.
  `status`는 읽기 전용으로 연다.
- 어느 백엔드인지는 `loop.lock`을 잡은 뒤에 정한다(`loop.state.locked_backend`, Review r1). store에 loop-state 행이 없는데
  `loop-state.json`이 있으면 빈 세션으로 보지 않고 거부하며 `import-store`를 안내한다.

절차와 되돌리기: `docs/loop-m3.md`.

## 사용량 관측 (M4-1)

`loop usage add --provider claude --account work --used 3 --limit 10 --unit requests --observed-at 2026-12-16T12:00:00Z --reset-at 2026-12-16T14:00:00Z --source manual`
처럼 로컬 별칭과 수치를 기록한다. 공식 CLI에서 읽은 수치를 옮길 때만 `cli-observed`를 지정한다.
측정 시각 기본값은 현재다. 조회는 `loop usage show --provider claude --account work`.
누락·만료는 UNKNOWN이다. 빈 home에서 기록하면 store가 생성된다. 기존 JSON 세션은 먼저 import-store가 필요하다.

버전 3의 usage_observations에 scope = JSON [provider, account], UTC 측정 시각별로
used·limit(동일 단위)·reset_at(Unix 초)을 함께 저장한다. 같은 시각의 중복 입력은 무시하고 충돌은 거부한다.
사용량은 loop-state 내보내기 대상에 포함되지 않는다.

## 교차 리뷰 (M5)

`start --providers claude codex`로 승인한 세션은 계획 지문을 고정한다. 구현 HANDOFF는 worker-handoff@2로
실제 모델 ID를 추가한다. 구현 run의 succeeded는 검증 통과까지만 뜻한다. 이어 같은 task에 별도 리뷰 run을
등록한다. review-handoff@1은 task·round_id·head_sha·model·verdict·findings를 포함하며 모델 ID는
두 Worker의 자기 보고다. 다른 Provider, 서로 다른 모델 ID, 정상 종료 및 현재 검증을 모두 요구한다.

모델 ID가 같으면 거부하지만, 다르다고 실제 모델이 다르다는 증거는 아니다. Orca 응답에는 모델이 없어 확인할 수 없으므로 리뷰 pass는
사람 확인 대기(`approval_pending`)일 뿐이다(Review r1). `loop approve`는 `--models-checked "확인 내용"`이 없으면 거부한다. 확인 내용은
리뷰 run의 `models_checked` 이벤트에, 식별 수준은 reviews.body의 `model_identity`(`self-reported`)에 남는다.

리뷰는 세션과 작업마다 2회다. 보낸 횟수를 loop-state의 `review_rounds`에 두며 `reset`으로 줄지 않는다. 다 쓰면 구현도 다시 보내지 않고
`blocked`로 멈춘다. 더 리뷰하려면 `loop start`로 새 세션을 승인한다. Orca에 닿지 않은 전송은 세지 않는다.

reviews.run_id는 리뷰 run을 가리키고 body의 implementation.execution은 구현 run을 가리킨다.
각 evidence 행의 kind는 requirement:요구사항ID, location은 reviews.id, sha256은 body의 해시다.
판정·지적·증거와 루프 상태는 같이 커밋한다. 승인 시에는 저장된 판정과 증거도 대조하며 approvals는 리뷰 run에 남긴다.
가장 최근 승인의 HEAD·소스·계획·해당 작업 결과가 바뀌면 status에서 STALE을 표시하고 run에서 확정한다.
이전 작업 승인은 당시 버전의 이력이다. 이후 계획된 작업으로 소스가 바뀌면 선행 시험을 다시 실행한다.
이전 세션에서 통과했지만 승인하지 않은 리뷰를 새 세션에서 승인하면 리뷰 run은 `cancelled`로 남고, 승인한 세션을 담은
`approved` 이벤트와 approvals 행이 그 run에 붙는다.

## 시험

`tests/test_review_r1.py` — 독립 리뷰 1차 지적의 재발 방지(전송 직전 재검사, 상태 폴더 두 개, 이관 전환, Run ID 누락, reset과 리뷰 상한,
모델 확인, 설정 동시 변경). 승인 기록 왕복은 `tests/test_store_import.py`.

`tests/test_store_schema.py` — 새 DB와 현재 버전, 버전 1 → 2 업그레이드, 재열기 시 마이그레이션 없음, 높은 버전 거부(파일 무변경),
FK 위반, 활성 run 중복, receipt 멱등·충돌, 같은 프로세스·다른 프로세스 두 번째 writer 거부,
close·프로세스 종료 후 재획득, 읽기 전용 동시 열기, 예외·제약 위반 시 롤백.
