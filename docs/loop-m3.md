# 루프 상태를 SQLite에 두기 (M3-2-2)

M3-2-1의 `import-store`로 상태 폴더를 store에 가져오면, 그다음 명령부터 루프가 상태(loop-state@1)를
`store.db`에서 읽고 쓴다. `store.db`가 없는 상태 폴더는 지금까지와 똑같이 `loop-state.json`을 쓴다.

## 무엇이 바뀌나

| | JSON 백엔드 (기본) | SQLite 백엔드 |
|---|---|---|
| 고르는 조건 | 상태 폴더에 `store.db`가 없음 | 상태 폴더에 `store.db`가 있음 (`loop-state.json`이 같이 있어도) |
| loop-state가 있는 곳 | `loop-state.json` | `store.db`의 `documents` 표, `kind = 'loop-state'` 한 행 |
| 한 번 저장 | 임시 파일 + rename (`write_json`) | 한 `BEGIN IMMEDIATE` 트랜잭션(`Store.write`): `body_json`(문서), `raw`(`loop-state.json`이었다면 들어갔을 글자 그대로), `sha256`을 바꾸고, 같은 트랜잭션에서 다시 읽어 저장한 문서와 다르면 롤백 |
| 단일 writer | `loop.lock` | `loop.lock`을 먼저 잡고, 그다음 store의 writer 잠금(`store.db.writer.lock`)을 명령이 끝날 때까지 잡음 |
| `loop status` | 지금과 글자 하나 다르지 않음 | 둘째 줄에 `상태 저장: store.db 사용 중 (경로)`. `loop-state.json`도 남아 있으면 `상태 저장: store.db 사용 중, loop-state.json은 가져오기 원본(읽지 않음) (경로)` |
| `loop status --json` | `loop-state.json` 내용 | store의 loop-state 문서 (같은 loop-state@1 형식) |

- 백엔드는 명령마다 고른다. 상태를 바꾸는 명령은 `loop.lock`을 잡은 뒤에 고른다(`loop.state.locked_backend`). 그래서 `import-store` 뒤 첫 `run`·`approve`·`reset`·`stop`·`start`부터 SQLite로 넘어간다.
- `loop.lock`은 두 백엔드가 같이 쓴다. JSON 루프가 돌고 있는 동안에는 `import-store`도, SQLite 루프도 시작되지 않는다.
- 다른 프로세스가 같은 `store.db`를 writer로 열고 있으면 상태를 바꾸는 루프 명령은 아무것도 바꾸지 않고 거부된다
  (`다른 프로세스가 store.db을(를) writer로 열고 있어 loop 명령을 실행하지 않습니다 …`, 종료 코드 2).
  `status`는 읽기 전용으로 열어 그대로 된다.
- 저장하는 도중 예외가 나면(디스크 오류, 다시 읽은 값이 다름 …) 트랜잭션이 롤백돼 상태는 이전 값으로 남는다.
- SQLite로 옮겨도 **JSON 그대로인 것**: `config.json`·`confirmations.json`(`allow`·`confirm-billing`이 쓰고 전송 조건 확인이 읽음),
  `notifications.log`, 세션의 계획·결과·실행 기록(`results.json`, `.handoff.json`, `.approval.json`, `.flow.json` — 작업 모듈이 계속
  제자리에서 갱신). store 안의 이 파일들 복사본(`documents`와 행)은 가져올 때의 기록이며 루프가 갱신하지 않는다.
- 가져온 뒤 루프가 store에서 돌면 원본(결과·실행 기록)이 바뀌므로 같은 상태 폴더를 다시 `import-store`하면 거부된다
  (덮어쓰지 않음; 메시지는 처음 가져올 때의 파일 목록과 비교). `loop-state.json` 자체는 루프가 더 이상 쓰지 않는다.
- M3-3부터 worker-start마다 store의 `runs`에도 한 행이 생기고, 단계가 바뀔 때 loop-state와 **같은 트랜잭션**에서 바뀐다
  (`docs/store.md`의 run 상태 기계). JSON 실행 기록(`.handoff.json`)도 지금처럼 같이 쓴다.
- `run`은 시작할 때 활성 run과 Orca의 실행 ID를 대조한다. 확인되지 않으면(이때 Orca가 답하지 않은 경우 포함) 다시 보내지 않고
  `reconcile`로 멈춘다. JSON 백엔드는 이 대조를 하지 않고 다음 조회를 기다린다.
- 1회차 검사 실패를 기록한 뒤 보완 지시를 보내기 전에 프로세스가 끝나면 JSON 백엔드는 검사부터 다시 하지만 SQLite 백엔드는
  `reconcile`로 멈춘다(중복 전송은 없음).
- `reconcile`에서 `reset --note`는 메시지에 나온 활성 run 전부를 사람이 확인한 것으로 기록한다.
- `import-store --store 다른경로`로 만든 store는 루프가 쓰지 않는다. 루프가 쓰는 것은 상태 폴더의 `store.db`뿐이다.

## 실제 상태 폴더를 SQLite로 옮기기 (PowerShell)

예: `$h`는 그 루프의 `--home`. 루프를 돌리던 Orca 터미널에서 한다.

```powershell
$h = "C:\Users\lee\orca-loop\m3\claude-home"

# 1. 같은 home을 쓰는 loop 명령이 끝났는지 터미널에서 확인한다.
#    status는 저장된 단계만 보여 준다. Orca에서 Worker도 종료됐는지 따로 확인한다.
#    run이 잠금을 잡고 있으면 stop도 거부된다. 이관을 위해 stop을 실행할 필요는 없다.
python -m orca_orchestrator.loop --home $h status
#    세션 자체를 끝낼 때만 아래 명령을 쓴다. Worker를 종료하지는 않는다.
# python -m orca_orchestrator.loop --home $h stop --reason "SQLite로 옮기기 전 중지"
#    stop 후에는 status를 다시 확인한다. dispatching·waiting_handoff·verifying에서
#    stop하면 reconcile이 남는다. stopped와 reconcile 모두 종료 코드 1이다.

# 2. 되돌릴 때를 위해 상태 폴더를 통째로 복사해 둔다.
if (Test-Path "$h-backup-json") { throw "새 백업 경로를 지정하세요" }
Copy-Item -LiteralPath $h -Destination "$h-backup-json" -Recurse -Force -ErrorAction Stop

# 3. 가져오기 (loop.lock을 잡으므로 루프가 돌고 있으면 거부된다; 원본 JSON은 바꾸지 않는다)
python -m orca_orchestrator.loop --home $h import-store
if ($LASTEXITCODE -ne 0) { throw "가져오기 실패" }
#    "가져옴: ...\store.db" 와 가져온 파일 목록이 나와야 한다.

# 4. loop-state.json이 있으면 둘째 줄이 "상태 저장: store.db 사용 중, loop-state.json은 가져오기 원본(읽지 않음) (...)"
#    이고 단계·작업·최근 기록이 1단계에서 본 것과 같아야 한다.
python -m orca_orchestrator.loop --home $h status
python -m orca_orchestrator.loop --home $h status --json

# 5. 승인된 세션이 idle 등에서 중단됐고 재개할 때만 실행한다. Worker가 시작될 수 있다.
# python -m orca_orchestrator.loop --home $h run
```

`run`은 사람의 조치가 필요한 단계에서는 상태를 그대로 둔다.

- `approval_pending`에서는 변경을 검토하고 승인할 때만 `approve`를 쓴다. 기본적으로 다음 작업까지 이어진다.
- `blocked`·`reconcile`에서는 원인을 해결하고 Worker 종료를 확인한 뒤 `reset --note "확인 내용"`으로 기록한다. 세션이 끝났으면 새 승인이 필요하다.
- `stopped`에서 `run`을 실행하면 종료 코드 1이고 세션은 재개되지 않는다. 새 세션을 승인하려면 `start --tasks <계획 경로> --results <결과 경로>`에 필요한 기존 옵션을 함께 지정한다. `done`이면 최종 결과를 검토한다.

옮긴 뒤 `loop-state.json`은 지우지 않아도 된다(읽지 않음). 헷갈리면 백업 폴더에만 두고 상태 폴더에서는 지워도 된다.

## 되돌리기 (SQLite → JSON)

store의 loop-state를 `loop-state.json`으로 내보내고 `store.db`를 상태 폴더 밖으로 옮긴다.

```powershell
$h = "C:\Users\lee\orca-loop\m3\claude-home"
$b = "$h-store-moved"

# 1. 위 1단계처럼 확인하고 복원이 끝날 때까지 다른 loop 명령과 store 접근을 중단한다.
python -m orca_orchestrator.loop --home $h status
if ($LASTEXITCODE -ne 0 -or !(Test-Path "$h\store.db")) { throw "SQLite 상태 확인 실패" }
if ((Test-Path "$h-export") -or (Test-Path $b)) { throw "새 내보내기 및 보관 경로를 지정하세요" }

# 2. 내보내기 (새 폴더에; 이미 있는 파일은 덮어쓰지 않으므로 없는 폴더 이름을 쓴다)
python -m orca_orchestrator.loop --home $h export-store --out "$h-export"
if ($LASTEXITCODE -ne 0 -or !(Test-Path "$h-export\loop-state.json" -PathType Leaf)) {
    throw "내보낸 loop-state.json을 확인할 수 없어 복원을 중단합니다"
}

# 3. store.db를 옮긴다 (-wal·-shm·writer.lock이 있으면 같이)
New-Item -ItemType Directory -Path $b -ErrorAction Stop | Out-Null
foreach ($name in 'store.db-wal','store.db-shm','store.db-journal','store.db.writer.lock','store.db') {
    if (Test-Path -LiteralPath "$h\$name") { Move-Item -LiteralPath "$h\$name" -Destination $b -ErrorAction Stop }
}

# 4. loop-state.json만 되돌린다. 가져오기 원본이 남아 있으면 먼저 옮겨 둔다.
if (Test-Path "$h\loop-state.json") { Move-Item "$h\loop-state.json" "$b\loop-state.import-source.json" -ErrorAction Stop }
Copy-Item "$h-export\loop-state.json" "$h\loop-state.json" -ErrorAction Stop

# 5. 확인: "상태 저장" 줄이 없고 단계·작업이 SQLite에서 마지막으로 본 것과 같아야 한다.
python -m orca_orchestrator.loop --home $h status
```

- 내보낸 폴더의 `config.json`·`confirmations.json`·계획·결과·실행 기록은 **복사하지 않는다**. 이것들은 가져올 때의 기록이고,
  진짜 파일은 SQLite로 도는 동안에도 제자리에서 갱신됐다.
- 옮겨 둔 `store.db`는 다시 상태 폴더에 넣으면 그 시점의 상태로 SQLite 백엔드가 된다. 그 사이 JSON으로 돌렸다면 넣지 않는다
  (두 상태가 갈라진다).

## 시험

M3-4부터 `python -m orca_orchestrator --home $h --once`와 같은 명령의 `--json`(snapshot@1)은
매번 세션을 다시 읽어 현재 계획·결과로 화면을 만든다. 대화형 `--home`은 읽기 전용이다.
세션은 store가 있으면 읽기 전용 연결로 읽는다. 작업 파일은 기존처럼 세션이 지정한 원본을 쓴다.
`loop status --portable`은 백엔드 안내 줄을 생략한다. 기본 출력은 유지한다.
동일 출력과 WAL 동시 읽기는 `tests/test_loop_readers.py`에서 검사한다.

`tests/test_loop_store.py` (가짜 send·verify, 실제 Git 저장소, `test_loop`의 시나리오 도구):

- 같은 시나리오를 두 백엔드로: dispatch → handoff → verify → 검사 실패 → 2회차 보완 → approval_pending → approve → 다음 작업 →
  HANDOFF 없음(reconcile) → reset → stop. 명령마다 새 `Loop`(새 프로세스와 같음)로 한 단계씩 돌리고, **저장할 때마다와 명령마다**
  `state_document()`가 두 백엔드에서 같다(임시 폴더 경로만 바꿔 비교; 커밋 시각·uuid는 고정).
- `store.db`가 있으면 SQLite, store 행이 한 문서로 일치(`raw`·`sha256`·`body_json`), `loop-state.json`을 만들지 않음.
- 중간(waiting_handoff)에 `import-store` → 다음 `run`이 store에서 이어서 approval_pending까지(다시 보내지 않음, `loop-state.json` 무변경),
  그 뒤 다시 가져오기는 거부.
- `status`: store만 있을 때와 둘 다 있을 때의 줄, `status --json`; JSON 백엔드에는 줄이 없음.
- 다른 프로세스가 store를 writer로 열고 있으면 `run`·`approve`·`reset`·`stop`·`start`와 CLI가 거부, 상태 무변경, `status`는 됨;
  그 프로세스가 끝나면 다시 됨. `loop.lock`도 그대로 거부.
- 저장 도중 예외(JSON: rename 실패, SQLite: 다시 읽기 확인 실패·값 다름) → 상태는 이전 값.
- 되돌리기: `export-store` → `loop-state.json` 복사 → `store.db` 옮김 → JSON 백엔드가 같은 상태로 이어짐.
