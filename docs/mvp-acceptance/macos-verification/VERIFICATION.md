# 제품 `main` 전체 단위 시험 (macOS)

**판정: MACOS REGRESSION FAIL.** 세 번 모두 926건을 실행했다. 실패는 SQLite store 시험 18개(대소문자 구분 APFS에서는 17개)에서만 났다. 나머지는 모두 통과했다. 원인은 다섯 가지 FINDING(MMV-01~05)으로 나눴다.
- MMV-01~03: 시스템 SQLite에 링크된 인터프리터에서만 난다(macOS 전용).
- MMV-04, MMV-05: SQLite 빌드와 상관없이 나고, POSIX 공통일 것으로 추정한다.

이번 기록은 작성자 실행이다. 독립 인수가 아니다. 제품 코드와 시험은 바꾸지 않았다. 재시도, 단언 완화, skip 추가도 하지 않았다. Worker 시작, 모델 호출, `orca` 명령, push는 하지 않았다. Gate(`Worker Dispatch Gate CLOSED`, EX0 Gate H FAIL, NFR-01)는 그대로다.

## 1. 대상

| 항목 | 값 |
| --- | --- |
| 대상 | `origin/main` `450de414f7061523e889f736d44ce13ccbdd974c` (PR #16 병합). fetch 후 `rev-parse`로 확인했다 |
| 코드 동일성 | `git diff --quiet d162b9f 450de414 -- src tests pyproject.toml` 차이 없음. PR #16은 `docs/INTEGRATION_BOARD.md`, `docs/ROADMAP.md`만 바꿨다 |
| Windows 기준 기록 | Review r1 `d5455982`: 917건, 854 통과, 63 skip ([MVP 진행 기록](../../mvp-progress.md)) |
| 그 뒤 시험 변화 | M6-1 `7d40a064`에서 `tests/test_loop_summary.py`(시험 9개)가 추가됐다. 기대 총수는 917 + 9 = 926이다 |
| 실행 사본 | 비구분 APFS: worktree `verify/main-macos-450de41`(= `450de414`). 구분 APFS: 임시 이미지에 `git archive 450de414`를 푼 깨끗한 사본(파일 363개). 각 실행에서 `orca_orchestrator.__file__`이 그 사본을 가리키는 것을 확인했다 |

## 2. 환경

| 항목 | 값 |
| --- | --- |
| OS | macOS 27.2.1 (빌드 26B131), Darwin 27.2.0, 10코어. 시작 시 load average 약 3 (다른 프로그램이 실행 중) |
| Python | 3.11.9 (pyenv, Clang 17.0.0). `_sqlite3`는 `/usr/lib/libsqlite3.dylib`에 링크되어 있다(SQLite 3.54.0, `otool -L`로 확인) |
| venv `plain` (저장소 밖) | `pip install -e .`. pip 24.0, setuptools 65.5.0. Textual, jsonschema 없음 |
| venv `tui` (저장소 밖) | `pip install -e ".[tui]" jsonschema`. Textual 8.2.8, jsonschema 4.26.0 (jsonschema-specifications 2025.9.1) |
| 원인 분리용 (보조) | Anaconda Python 3.13.5, 자체 번들 SQLite 3.45.3. 실패한 store 모듈만 다시 실행했다 |
| 환경 변수 | `env -i HOME=… PATH=/usr/bin:/bin LANG=en_US.UTF-8 TMPDIR=<실행별 빈 폴더> PYTHONPATH=src:tests`. `ORCA_*`는 0개다(실행마다 기록) |

## 3. 명령

[`run_all.sh`](run_all.sh) `WORKTREE SCRATCH`가 세 실행을 순서대로 처리한다.

```sh
env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=en_US.UTF-8 TMPDIR="$tmp" PYTHONPATH=src:tests \
  "$venv/bin/python" -m unittest discover -s tests -v
```

- skip 사유를 분류하려고 `-v`만 더했다.
- 구분 APFS 이미지는 `hdiutil create -size 2g -type SPARSE -fs "Case-sensitive APFS"`로 만들고 `hdiutil attach -nobrowse -mountpoint <scratch>/mnt-cs`로 붙였다.
- 실행이 끝난 뒤 `hdiutil detach`로 분리하고 이미지 파일을 삭제했다([cleanup](logs/cleanup.txt)). macOS 27의 `hdiutil`은 `diskutil image`로 옮기라는 경고를 내지만, 동작에는 영향이 없다.

## 4. 결과

| 실행 | 파일시스템 | venv | 전체 | 통과 | 실패 | 오류 | skip | 시간 (unittest / wall) | 로그 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ci-plain | APFS (비구분, Data 볼륨) | plain | 926 | 840 | 6 | 16 | 68 | 139.9초 / 141초 | [요약](logs/ci-plain.summary.log) |
| ci-tui | APFS (비구분, Data 볼륨) | tui | 926 | 900 | 6 | 16 | 8 | 219.2초 / 220초 | [요약](logs/ci-tui.summary.log) |
| cs-tui | Case-sensitive APFS (sparse image) | tui | 926 | 899 | 5 | 16 | 10 | 235.7초 / 236초 | [요약](logs/cs-tui.summary.log) |

- 실패·오류 수는 unittest가 센 항목 수다. subTest가 따로 세어지므로 실패한 시험 메서드는 18개, 구분 APFS에서는 17개다. 통과 = 전체 − skip − 실패한 메서드.
- 실패 목록은 ci-plain과 ci-tui에서 같다. cs-tui에서는 `test_alias_resolves_to_the_stored_spelling`이 "this volume distinguishes case"로 skip되어 하나가 빠진다.
- 세 실행 모두 끝난 뒤 임시 폴더에 남은 파일이 0개였고, worktree `git status`도 변경 0줄이었다. 느린 작업 경고(`took … seconds`)는 없었다.
- 실패는 모두 `test_loop_store`(2), `test_review_r1`(1), `test_store_import`(10), `test_store_runs`(1), `test_store_x1a`(5)에서 났다. 그 밖의 모듈은 모두 통과했다.

### skip 사유

| 사유 | ci-plain | ci-tui | cs-tui | Windows `d5455982` |
| --- | --- | --- | --- | --- |
| Textual 미설치 (`textual is not installed`) | 60 | 0 | 0 | 60 |
| jsonschema 미설치 | 1 | 0 | 0 | 1 |
| Windows 전용: junction 2, descendant tracking 2, visible junction ancestry 1, profile directory alias 1, directory sharing 1 | 7 | 7 | 7 | 0 (실행됨) |
| Windows 파일 symlink 생성 권한 부족 | 0 | 0 | 0 | 2 |
| Textual이 있으면 의미 없음 (`only meaningful without Textual`) | 0 | 1 | 1 | 0 |
| 대소문자 구분 볼륨 (`this volume distinguishes case`, `…; see NativeIdentityTest`) | 0 | 0 | 2 | 0 |
| 합계 | 68 | 8 | 10 | 63 |

### Windows 기록과의 차이

- **전체 수:** 917 + M6-1의 9 = 926이다. 세 실행 모두 맞다.
- **skip 수:** Windows 63은 Textual 없는 환경의 기록이라 plain과 비교한다.
  - 차이 +5는 Windows 전용 시험 7개가 macOS에서 skip되고, Windows에서 권한 때문에 skip됐던 symlink 시험 2개가 macOS에서는 실행된 결과다. 두 시험(`test_init_plan…test_symlink_including_dangling_destination`, `test_store_x1a…test_file_symlink`)은 세 실행 모두 통과했다.
  - 구분 APFS의 +2는 대소문자 비구분을 전제로 한 시험 2개다. 그 짝인 `NativeIdentityTest` 3개는 두 볼륨에서 모두 통과했다.
- **실패:** Windows는 0건이고 macOS는 18개다. 원인별로 보면 Windows에서 나지 않는 이유는 다음과 같다.
  - MMV-01~03: Windows Python은 자체 SQLite를 번들한다.
  - MMV-04: Windows에서는 이 분기를 실행하지 않는다.
  - MMV-05: SQLite의 unix VFS에서만 생기는 것으로 추정한다.
- **시간:** Windows 572초는 다른 프로그램이 CPU를 쓰는 상태에서 Textual 없이 잰 값이라 직접 비교하지 않는다. macOS plain은 140초, tui는 219~236초다.

## 5. 원인 분리

| 실행 | 명령 | 결과 | 로그 |
| --- | --- | --- | --- |
| store 5개 모듈, pyenv 3.11.9 (시스템 SQLite 3.54.0) | [`isolate.sh`](isolate.sh) `WORKTREE SCRATCH iso-pyenv311 <venv-plain>/bin/python` | 145건 중 실패 메서드 18개, 전체 실행과 같다 | [요약](logs/iso-pyenv311.summary.log) |
| 같은 모듈, Anaconda 3.13.5 (번들 SQLite 3.45.3) | `isolate.sh … iso-conda313 <anaconda3>/bin/python3` | 145건 중 실패 메서드 2개(MMV-04, MMV-05). 나머지 16개는 통과 | [요약](logs/iso-conda313.summary.log) |
| SQLite 단독 동작 | [`sqlite_probes.py`](sqlite_probes.py) `SCRATCH` (`-I`, 제품 미사용) | 아래 FINDING의 근거 | [pyenv](logs/sqlite-probes-pyenv311.json) · [conda](logs/sqlite-probes-conda313.json) |
| 제품 store 함수 재현 | [`store_probes.py`](store_probes.py) `SCRATCH` (`orca_orchestrator.store`만 호출) | MMV-01·04·05를 시험 밖에서 재현했다 | [pyenv](logs/store-probes-pyenv311.json) · [conda](logs/store-probes-conda313.json) |

보조 인터프리터는 Python 버전도 다르다(3.13.5). 그래서 이 대조만으로 SQLite 빌드 차이라고 단정하지 않는다. 다만 SQLite 단독 프로브에서도 같은 차이가 재현됐으므로, MMV-01~03의 원인은 SQLite 빌드라고 판단한다.

## 6. FINDING

제품 코드는 고치지 않았다. 재현 명령은 모두 worktree 루트에서 2절의 `env -i …` 환경으로 실행한다.

| ID | 등급 | macOS 전용 | 대상 시험 (메서드 수) | 내용 |
| --- | --- | --- | --- | --- |
| MMV-01 | 중간 | 예 (시스템 libsqlite3에 링크된 인터프리터) | `test_store_import` 10, `test_loop_store` 2, `test_review_r1` 1, `test_store_x1a…test_legacy_record_is_readable_and_needs_fresh_exit_evidence` 1 (14) | 아래 |
| MMV-02 | 낮음 | 예 (같은 조건) | `test_store_x1a…ExtensionCaseSemanticsTest.test_alias_resolves_to_the_stored_spelling` (1, 비구분 APFS만) | 아래 |
| MMV-03 | 낮음 (시험 전제) | 예 (같은 조건) | `test_store_runs…KilledProcessTest.test_killed_before_commit_leaves_the_previous_state` (1) | 아래 |
| MMV-04 | 낮음 (fail-closed) | 아니오 (POSIX 공통 추정, Linux `NOT RUN`) | `test_store_x1a…test_ind_01_folder_replaced_during_a_claim_cannot_take_the_start` (1) | 아래 |
| MMV-05 | 중간 (Worker 시작 안전성 시험) | 아니오 (POSIX 공통 추정, Linux `NOT RUN`) | `test_store_x1a…DispatchRecordingTest.test_corrupt_record_is_not_replaced` (1, subTest 2) | 아래 |

### MMV-01: 새로 공개한 store를 읽기 전용으로 열지 못함

- **증상:** `open_store(path, readonly=True)`가 `StoreError: … cannot be read as a store (unable to open database file)`로 실패한다. import 직후 `StoreStateBackend.read()`, `export-store` CLI(종료 2), 시험의 `snapshot()`/`query()`/`last_run()`이 모두 여기서 멈춘다.
  - `test_changed_source_is_refused_without_overwriting`의 `changed='results'` 항목은 앞 subTest가 남긴 폴더 때문에 생긴 `FileExistsError`다(후속 오류).
  - `test_both_backends_store_the_same_state_after_every_step`은 store 쪽 시나리오가 다른 단계(`reconcile`)로 갈라진다. 번들 SQLite에서는 통과하므로 같은 원인으로 추정한다.
- **원인:**
  - `new_store()`는 draft 파일 하나만 `os.replace`로 공개하고 draft의 `-wal`/`-shm`은 지운다(`src/orca_orchestrator/store/store.py:453-491`). 그래서 공개 직후에는 `store.db`만 있다.
  - 읽기 전용 연결은 `?mode=ro` URI로 연다(`store.py:210-214`). macOS 시스템 SQLite 3.54.0은 이 모드에서 `-shm`이 없는 WAL 데이터베이스를 열지 못한다.
  - 번들 SQLite 3.45.3은 같은 상황에서 `-shm`/`-wal`을 만들고 읽는다.
- **확인:** `store-probes-pyenv311.json`의 `new_store_then_readonly`는 실패다. writer로 한 번 연 뒤(`readonly_after_writer`)에는 읽힌다. conda에서는 둘 다 성공한다.
- **재현:** `$VENV/bin/python -m unittest -v test_store_import.RoundTripTest test_review_r1.ImportSwitchesTheStoreAtOnce`
- **영향:** macOS에서 시스템 SQLite에 링크된 Python을 쓰면(이 Mac의 pyenv 3.11.9와 3.12.10이 그렇다) `loop import-store` 직후 상태 읽기와 내보내기가 실패한다. 오류로 멈추므로 잘못된 상태를 읽지는 않는다(fail-closed). 다른 Python 배포판의 링크 대상은 확인하지 않았다.

### MMV-02: 닫은 뒤에도 `-wal`/`-shm`이 남음

- 시스템 SQLite는 WAL 데이터베이스의 마지막 연결을 닫은 뒤에도 `-wal`(0바이트)과 `-shm`을 남긴다(`sqlite-probes-pyenv311.json` `after_last_close`).
- 시험은 store 폴더에 `store.db`와 `store.db.writer.lock`만 있기를 기대한다.
- 제품은 닫으면 store가 파일 하나로 정리된다고 가정한다(`new_store`의 "closing moves every change into the file"). 크기 0인 `-wal`은 이 검사를 통과하므로 게시는 막히지 않는다.
- **재현:** `$VENV/bin/python -m unittest -v test_store_x1a.ExtensionCaseSemanticsTest`

### MMV-03: 강제 종료 시험의 전제(WAL 1 MB 초과)가 성립하지 않음

- 자식 프로세스는 `PRAGMA cache_size = 1`로 커밋하지 않은 변경을 WAL로 내보내려 한다. 시스템 SQLite는 `cache_spill`이 20000페이지로 고정되어 있어 내보내지 않는다. 그래서 WAL은 0바이트다. 번들 SQLite에서는 `cache_spill`이 1이고 WAL이 4,107,672바이트까지 찬다(`uncommitted_spill`).
- 시험은 전제 단언에서 멈춘다. 그래서 macOS 시스템 SQLite에서 강제 종료 뒤 이전 상태가 보존되는지와 `integrity_check`는 확인되지 않았다. 번들 SQLite에서는 이 시험이 통과한다.
- **재현:** `$VENV/bin/python -m unittest -v test_store_runs.KilledProcessTest`

### MMV-04: 폴더를 바꿔치기한 뒤 같은 경로에 두 번째 writer를 열 수 없음 (IND-01 POSIX 분기)

- 시험의 POSIX 분기 순서는 다음과 같다. 첫 claim을 연 채로 store 폴더 이름을 바꾸고, 같은 이름의 새 폴더를 만든 뒤, 같은 프로세스에서 새 store로 `send_run`을 연다.
- 프로세스 안의 writer 등록(`_held`)은 경로 문자열로 키를 만든다(`src/orca_orchestrator/store/lock.py:23, 31-32, 88-89`). 그래서 이름을 바꾼 첫 writer의 키가 새 경로를 막고 `WriterLockedError`가 난다.
- 시험은 여기서 멈춘다. 따라서 본래 확인하려던 첫 claim의 `dispatch` 거부는 POSIX에서 확인되지 않았다.
- Windows에서는 `os.name == "nt"` 분기가 먼저 돌아오므로 이 경로를 실행하지 않는다.
- 결과는 시작 거부 쪽(fail-closed)이다. 시험의 가짜 sender 기록은 첫 claim의 1건뿐이다.
- **확인:** `store-probes-*.json` `second_writer_same_path_after_rename`. 두 SQLite 빌드에서 같다. 첫 writer를 닫으면 열린다.
- **재현:** `$VENV/bin/python -m unittest -v test_store_x1a.IndependentCounterexampleTest.test_ind_01_folder_replaced_during_a_claim_cannot_take_the_start`

### MMV-05: 1바이트로 손상된 store를 writer가 새 store로 초기화하고, 시험에서 Worker 시작이 기록됨

- 시험은 `store.db`를 `b"{"`(1바이트)로 덮은 뒤 `send_run`이 `StoreError`로 거부하고 바이트를 보존하기를 기대한다.
- 두 SQLite 빌드 모두 1바이트 파일을 빈 데이터베이스로 연다. 2바이트 이상은 "file is not a database"다(`short_file`). 그래서 writer가 스키마를 새로 만들고(`user_version` 3, 4096바이트) 손상된 바이트를 덮어쓴다.
- 이어서 claim이 새로 잡히고, 시험의 가짜 sender에 `orchestration worker-start …` 1건이 기록된다. 실제 Orca 호출은 없다.
- 두 번째 subTest(`b"\xff" * 5000`)는 올바르게 거부되고 바이트도 보존된다. 그 subTest의 실패는 앞 subTest가 남긴 송신 기록 때문이다.
- **원인 추정:** SQLite unix VFS는 1바이트 파일 크기를 0으로 보고한다. Windows VFS에는 이 처리가 없어서 Windows 기록에서는 통과한 것으로 보인다. Windows에서 직접 대조하지는 않았다.
- **영향:** POSIX에서 store 파일이 1바이트로 잘리면 기존 실행 기록을 잃는다. 그 뒤 같은 작업을 다시 시작할 수 있다. 제품의 `_check_single_file()`은 크기나 헤더를 확인하지 않는다.
- **확인:** `store-probes-*.json` `one_byte_store_writer`.
- **재현:** `$VENV/bin/python -m unittest -v test_store_x1a.DispatchRecordingTest.test_corrupt_record_is_not_replaced`

## 7. 미검증 제한

- **Linux: NOT RUN.** MMV-04와 MMV-05가 POSIX 공통이라는 판단은 코드와 SQLite 동작에서 나온 추정이다.
- 실패한 시험이 앞 단언에서 멈췄기 때문에 뒤에 있는 단언은 macOS에서 확인되지 않았다(MMV-01·03·04).
- python.org 설치본과 Homebrew Python은 어떤 SQLite에 링크되는지, MMV-01~03이 재현되는지 확인하지 않았다.
- 실제 Orca, Worker, 모델 호출, M6 실제 인수(두 Provider)는 범위 밖이다.

## 8. 로그 정리

- 머신별 경로는 `<repo>`, `<scratch>`, `<home>`, `<python-3.11.9>`, `<anaconda3>`로 바꿨다.
- 전체 회귀 로그에는 실행 메타데이터, skip·실패 줄, 실패 상세, 최종 요약만 남겼다.
- 원본 전체 로그는 커밋하지 않았다.
- 구분 APFS 이미지 준비와 정리 기록: [cs-setup](logs/cs-setup.txt) · [cleanup](logs/cleanup.txt) · [run-summary](logs/run-summary.txt)
