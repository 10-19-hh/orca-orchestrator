# SQLite 저장소 (M3-1)

`src/orca_orchestrator/store/` — 표준 라이브러리 `sqlite3`만 쓰는 저장소 골격이다.
M3-1에서는 스키마·마이그레이션·단일 writer 규칙만 만든다. 아직 아무 모듈도 이 저장소를 쓰지 않는다
(loop 연결은 M3-2).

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
- 현재 버전은 1 (`SCHEMA_VERSION`). DB 버전이 이보다 높으면 `SchemaVersionError`로 거부한다.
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

### WAL 결정

design/core-reliability `STORAGE.md`는 `journal_mode=DELETE`를 권했다. MVP_PLAN M3-1이 WAL로 정했으므로 WAL을 쓴다.
writer는 하나로 고정되어 있어 WAL의 장점(쓰는 동안 reader가 막히지 않음)만 얻고, 여러 writer 경합은 잠금 파일이 먼저 막는다.
WAL은 `-wal`·`-shm` 파일을 DB 옆에 만들며, 네트워크 드라이브에서는 쓰지 않는다(같은 머신의 로컬 디스크 전제).

## 스키마 (버전 1)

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

- run 상태: 활성 `dispatching`, `running`, `verifying`, `approval_pending`, `reconcile` /
  종료 `succeeded`, `failed`, `blocked`, `cancelled` (`schema.ACTIVE_RUN_STATES`, `TERMINAL_RUN_STATES`).
- `command_receipts`: `store.record_command(scope, key, digest)`는 같은 키·같은 digest면 기존 receipt를 돌려주고(`created=False`),
  다른 digest면 `ReceiptConflictError`로 거부하고 아무것도 바꾸지 않는다. DB 수준에서도 UNIQUE와 트리거가 같은 규칙을 지킨다.
- 요구사항↔작업 연결 표는 아직 없다(작업의 `requirements`는 `spec_json` 안). 필요하면 M3-2에서 버전 2 마이그레이션으로 추가한다.

## 시험

`tests/test_store_schema.py` — 새 DB와 버전 1, 재열기 시 마이그레이션 없음, 높은 버전 거부(파일 무변경),
FK 위반, 활성 run 중복, receipt 멱등·충돌, 같은 프로세스·다른 프로세스 두 번째 writer 거부,
close·프로세스 종료 후 재획득, 읽기 전용 동시 열기, 예외·제약 위반 시 롤백.
