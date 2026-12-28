# 테스트 픽스처 공유 상태 격리 및 FR-06 무결성 오탐 원인 분석·개선 보고서

- **기준 브랜치 / SHA:** `origin/main` (`baf6232e7a02cb5088dece58e1d0406d527db0f7`)
- **작업 브랜치:** `fix/test-fixture-isolation` (독립 worktree)
- **과거 비교 분석 도구:** PR #31 (`b67614ebe609c72e45ab310fae797e8991100fca`, 별도 읽기 전용 임시 경로에서 분석 전용으로만 실행; 제품 코드는 미변경)

---

## R4 재검수 기준과 수정 범위

검수 기준은 PR #33의 `ded466dac0a2a27312604087114d94a6e084d97a`다. 아래 1~6절은 이 기준본을 만들 때의 과거 분석과 측정 기록이다. 현재 동작과 판정은 이 절을 따른다.

- [공용 헬퍼](../tests/support.py)는 import 시 캐시 폴더를 만들거나 삭제 대상으로 등록하지 않는다. 첫 캐시 사용 시 `mkdtemp`가 만든 고유 폴더만 등록한다. `ORCA_TEST_GIT_CACHE_DIR`은 기존 상위 디렉터리를 지정한다. 정상 인터프리터 종료 시 생성 PID와 폴더 식별자를 확인하고 정리한다. 강제 종료, `os._exit`, 시스템 장애나 파일 잠금에서는 잔존할 수 있다. 다음 프로세스가 기존 TEMP 폴더를 찾아 지우지 않는다.
- 기본 인자, 키워드 전용 기본값, 불변 클로저와 초기 트리, `GIT_*`를 키에 반영한다. 저장소만 초기화하는 네 픽스처의 메서드는 클래스별로 구분한다. 다른 바인딩 인스턴스나 검증할 수 없는 캡처는 재사용을 생략한다. `extra_key`를 주면 호출자가 불투명한 상태와 외부 의존성까지 구별할 책임을 진다. 저장소 경로는 위치와 무관한 출력이라는 전제로 정규화한다.
- 첫 사용자가 Git 경로를 추가하고 마지막 사용자가 그 항목만 제거한다. 잠금으로 사용자 수를 보호한다. 기존 구현에서는 A와 B 진입 후 A를 먼저 정리하면 다른 픽스처가 만든 환경변수도 사라졌다. 수정본은 LIFO와 교차 종료 모두 다른 키를 유지한다. 독립 캐시 범위는 스레드별로 관리하며 공유 시 `cache_dir`을 전달한다. PATH 자체는 프로세스 전역이므로 다른 코드가 같은 항목을 직접 교체하거나 환경 전체를 복원하는 경우까지 격리하지 않는다.
- [전용 회귀 시험](../tests/test_fixture_isolation.py)의 13~15번이 기존 폴더 보존, 동일 입력 히트와 다른 태그 구분, 교차 종료를 검사한다. 원본 `orca_r4_review.py 33`은 기준본 3건 실패, 수정본 3건 통과였다.
- Windows Python 3.11에서 전용 15건과 D6 1건이 170.907초에 모두 통과했다. Git 초기화 6회는 캐시 없이 2.934초, 예열 후 1.594초였다. 동일 입력의 웜 히트는 6회였다. 이 수치로 전체 스위트의 성능 변화율을 추정할 수는 없다.
- #32의 자식 프로세스는 `Env(test, ...)` 팩토리가 반환한 실제 클래스 `LoopEnv`를 사용한다. #32 단독에서는 클래스가 `Env`다. #32 담당자의 미커밋 수정본과 조합해 JSON·SQLite 재시작 2건 및 다른 결과 파일 시나리오 2건이 통과했다. 해당 시험 파일은 #33에 포함하지 않는다.
- D6의 `test_older_process_naming_a_member_id_is_not_a_child`에서 검수 환경은 `csrss.exe` 조회 중 `StopIteration`을 보고했다. 기존 main에서도 재현됐다. 이번 Windows 호스트에서 단독 실행은 통과했다. 시험 삭제나 skip 추가는 없었다.

### FR-06 합성 표본

각 엔진으로 수정본에 신규 unittest 메서드 하나를 추가한 변경을 분석했다. 숫자는 `test_input_changed` 건수다. 네 결과 모두 `review_required`이며 런타임 복원 시험과 별개다.

| 엔진 | `env = Env(self)`만 실행 | 이어서 `env.start()` 호출 |
|---|---:|---:|
| `b67614eb` | 1 | 1 |
| `cb26d37b` | 1 | 2 |

이전 독립 검수의 생성과 시작을 모두 포함한 표본에서는 픽스처 변경 전부터 `ded466da`까지 `b67614eb`가 1→0건, `cb26d37b`가 2→1건이었다. 이번 수정본에서 정적 보류가 남으므로 과거 clean 판정을 적용할 수 없다. 88개 커밋과 전체 회귀는 이번에 다시 측정하지 않았다.

## 과거 기록 · `baf6232` 대비 `ded466da`

## 1. 배경 및 요약

PR #31에서 FR-06 검증 무결성 엔진이 교차 파일 호출(`calls.py`)과 경로별 복원 증명(`restores.py`)으로 분석 범위를 확대하면서, 테스트를 수정한 실제 커밋 88개 중 보류(`review_required`) 커밋이 **65개 → 69개**(`7eaecf8`, `4bf8531`, `c5b3da7`, `3c762c8`), 발견 수가 **298건 → 690건**으로 증가했다.

Windows 환경에서의 런타임 실측과 PR #31 정적 분석기 AST 추적을 병행한 결과, 원인은 단일 결함이 아니라 **① 정적 분석기가 복원을 증명하지 못하는 픽스처 구현 형태(분류 C)**, **② 모듈 전역 가변 캐시 dict 변이 및 불완전한 캐시 키·동시성 제어(분류 B·C·D)**, 그리고 **③ Windows 읽기 전용 Git 객체 파일 삭제 실패로 인한 실제 임시 디렉터리 누수(분류 A)** 가 결합된 것이었다.

본 개선은 제품 코드(`src/orca_orchestrator/`)를 일절 수정하지 않고 테스트 인프라 범위 내에서 다음을 달성했다.

1. **실제 누수 제거:** `test_multi_check_d6.Repo`의 Windows 읽기 전용 `.git/objects` 미삭제 누수(2회 실행당 8개 디렉터리 잔존, 호스트 `%TEMP%` 내 2,637개 누적 확인) 및 프로세스 종료 시 Git 템플릿 캐시 잔존을 **0건**으로 해소.
2. **FR-06 정적 복원 증명 확보:** `prefer_direct_git`, `first_commit`, `test_loop.Env`, `test_loop_checks.ChecksEnv`, `test_review.Repo`, `test_multi_check_d6.Repo` 6종 모두에서 미복원 공유 상태 변이를 제거하여 신규 픽스처 기반 테스트 추가 시 `review_required` → **`clean` (0 findings)** 달성 (`4bf8531` 5건 → 0건, `c5b3da7` 1건 → 0건, `7eaecf8` 101건 → 1건).
3. **Windows 실행 성능 유지:** Git 템플릿 캐시와 직접 실행 바이너리 경로 최적화를 유지하여 동일 조건 ABBA 교차 측정 기준 전체 평균 **2.7% 단축**(`test_loop_checks` -6.2%, `test_auth_environment_union` -1.7%, `test_review` -0.9%, `test_multi_check_d6` 부분집합 -0.1%).

---

## 2. 1단계 — 원인 분석 및 공유 상태 전수 조사

### 2.1 호출 계층 조사

공용 Git·환경 픽스처 계층은 `tests/support.py`를 정점으로 19개 이상의 테스트 모듈에 전파된다.

- `tests/support.py`
  - `prefer_direct_git(test)`: Windows에서 `shutil.which("git")`가 `...\Git\cmd\git.exe`일 때 `...\Git\mingw64\bin`을 `os.environ["PATH"]` 선두에 추가하고 `test.addCleanup(os.environ.__setitem__, "PATH", path)` 등록.
  - `first_commit(repo, git, build)` / `_GIT_FOLDERS`: 초기 커밋 후 `.git` 디렉터리를 임시 폴더에 복사하고 모듈 전역 `_GIT_FOLDERS: dict[str, Path]`에 `""`(루트 경로) 및 `<sha256>` 키로 영구 저장.
- 직접 호출 픽스처 4종 및 하위 사용 모듈:
  1. `tests/test_loop.py:Env` → `test_loop.py`, `test_loop_checks.py`, `test_loop_cross_review.py`, `test_loop_providers.py`, `test_loop_readers.py`, `test_loop_retry.py`, `test_loop_runs.py`, `test_loop_safety.py`, `test_loop_scheduler.py`, `test_loop_store.py`, `test_mvp_acceptance.py`, `test_orca_1_4_322_compat.py`, `test_review_r1.py`, `test_auth_environment_union.py`
  2. `tests/test_loop_checks.py:ChecksEnv(Env)` → `test_loop_checks.py`, `test_loop_retry.py`, `test_loop_safety.py`
  3. `tests/test_review.py:Repo` → `test_review.py`, `test_console.py`, `test_console_app.py`
  4. `tests/test_multi_check_d6.py:Repo` → `test_multi_check_d6.py`
  5. *(FR-07 커밋 `7eaecf8`)* `tests/test_traceability_support.py:make_session` → `prefer_direct_git(test)` 및 모듈 전역 `_READY` dict 사용으로 단일 커밋에서 101건의 `test_input_changed` 발생.

### 2.2 10대 공유 상태 조사 및 A~E 분류

분류 기준:
- **A.** 테스트 종료 후 실제 상태 누수
- **B.** 의도적인 성능 최적화 캐시
- **C.** 정상 복원되지만 정적 분석에서 증명하지 못하는 경우
- **D.** 실행 순서·병렬성에 따라 결과가 달라지는 경우
- **E.** 실제 제품 결함을 숨길 수 있는 공유 상태

| 조사 영역 | 관찰된 동작 및 위치 | 분류 | 상세 진단 |
|---|---|---|---|
| **1. `os.environ` 및 `PATH`** | `support.py:prefer_direct_git`의 `os.environ["PATH"]` 갱신 및 `addCleanup(os.environ.__setitem__, "PATH", path)` | **B, C, E** | **(B)** 제품 코드(`tasks/codebase.py:GitReader`)가 `os.environ["PATH"]`로 `git`을 수십 회 호출하므로 Windows `cmd\git.exe` 래퍼 우회에 필수.<br>**(C)** `restores.py`의 `Proof._cleanup`은 1인자 `addCleanup(patcher.stop)`과 4인자 `addCleanup(setattr, ...)`만 복원으로 증명하며 3인자 `__setitem__` 콜백은 미증명(`os.environ.[]`) 처리. 또한 `calls.py`가 클래스(`Env`, `Repo`) 분석 시 `module.implicit()`으로 `__init__`을 인자 없이(`test=UNKNOWN`) 재실행하여 클래스 생성자 내부의 환경 패치는 복원 증명에서 탈락.<br>**(E)** Windows `Git\mingw64\bin`에는 `git.exe` 외 50개의 MSYS2 실행 파일(`curl.exe`, `bzip2.exe` 등)과 83개 DLL이 존재하여 일반 사용자 `PATH`(`Git\cmd`)보다 넓은 바이너리가 테스트 중 노출됨. |
| **2. 현재 작업 디렉터리 (`cwd`)** | `test_loop_checks.py:213` (`StartCliTest.run_start`), `test_init_plan.py:233` | **D** | `test_init_plan.py`는 `try ... finally: os.chdir(old)` 내부에 있으나, `test_loop_checks.py:StartCliTest.run_start`는 `loop_cli.make_loop` 직접 대입과 `os.chdir(env.repo)`가 `try:` 블록 **바깥**에 위치해 `os.chdir` 실패 시 `make_loop`가 영구 오염될 위험이 있었음. |
| **3. `sys.path` 및 `sys.modules`** | `test_console.py:645`, `test_topology_reliability.py:319` | 정상 격리 | 두 곳 모두 `with mock.patch.dict(sys.modules, ...):` 컨텍스트 매니저로 스코프 종료 시 즉시 복원됨. `sys.path` 영구 변이 없음. |
| **4. 프로세스 전역 캐시** | `support.py:_GIT_FOLDERS` (`dict[str, Path]`) | **A, B, C, D, E** | **(A/B)** 의도된 `.git` 초기화 캐시이나 테스트 종료 후에도 메모리 내 dict 항목(`""`, `<sha256>`)이 상주하며, 강제 종료된 프로세스의 `%TEMP%\orca-git-*` 폴더 51개가 호스트에 잔존.<br>**(C)** `first_commit` 호출마다 `support._GIT_FOLDERS.[]` 슬롯에 미복원 쓰기 효과 발생.<br>**(D/E)** 캐시 키가 `build.__qualname__`과 파일 바이트만 포함해 모듈이 다른 동명 메서드(`Repo._commit_base`), 클로저 캡처 변수(브랜치·태그), `GIT_*` 환경변수를 구분하지 못함. 다중 스레드 동시 캐시 미스 시 `shutil.copytree`가 `FileExistsError`로 실패 가능. |
| **5. 임시 디렉터리** | `test_multi_check_d6.py:129-130` (`mkdtemp` + `shutil.rmtree(..., ignore_errors=True)`) | **A** | **실제 디스크 누수 확인:** Windows에서 Git 객체 파일(`.git/objects/??/*`, `pack/*.pack`)은 읽기 전용(`FILE_ATTRIBUTE_READONLY`) 속성을 가짐. `shutil.rmtree(..., ignore_errors=True)`는 `PermissionError`를 무시하고 종료하여 매 테스트마다 16개 이상의 읽기 전용 파일과 임시 폴더를 누수함(호스트 `%TEMP%`에 `orca-d6-*` 2,637개 누적 실측). 반면 `tempfile.TemporaryDirectory`는 읽기 전용 해제 후 삭제함. |
| **6. 파일 핸들 및 SQLite 연결** | `test_store_schema.py`, `test_store_runs.py`, `test_store_x1a.py`, `test_loop_retry.py` | 정상 격리 | `TemporaryDirectory`의 `addCleanup(tmp.cleanup)` 등록 **이후**에 `open_store()` 및 `addCleanup(store.close)`를 등록하므로 LIFO 역순 실행에 의해 SQLite 핸들이 먼저 닫힌 뒤 임시 폴더가 정상 삭제됨. |
| **7. `subprocess` 및 자식 프로세스** | `test_store_runs.py`, `test_store_schema.py`, `test_loop_store.py`, `test_multi_check_d6.py` | 정상 격리 | `try ... finally: child.kill(); child.wait()` 및 `addCleanup`으로 자식 프로세스 수거가 보장됨. |
| **8. Git 설정과 인덱스** | `test_loop.py:GIT_ENV`, `first_commit`의 `git update-index --refresh` | **D, E** | 템플릿 복사 후 `update-index --refresh`로 stat 캐시를 갱신하나, 캐시된 템플릿의 `index`가 손상될 경우 복구 경로가 없었음(자가 복구 로직 추가로 해결). |
| **9. `monkeypatch` 및 `mock`** | `test_loop_checks.py:212` 수동 속성 치환 vs 나머지 `with mock.patch(...)` | **D** | `StartCliTest.run_start`의 수동 `loop_cli.make_loop = ...` 대입을 `mock.patch.object` 컨텍스트 매니저로 전환하여 예외 안전성 확보. |
| **10. 테스트 간 공유 클래스 상태** | `support.py` 상수(`BOUND_ENV`, `CASES`) 및 `TestCase` 서브클래스 | **C** | `setUpClass` 공유 가변 상태는 없으나, `ChecksEnv(Env)`가 파일 경계를 넘어 `super().__init__(test, **kw)`에 `TestCase` 인스턴스(`self`)를 전달할 때 정적 분석기가 `<lifecycle>` 변이로 보수 판정함. |

> **참고 — 보류 커밋 4개 중 나머지 1건(`3c762c8e`):** `tests/test_yard_app.py:251`의 `yard.actor.x = ...`는 `Env` 픽스처와 무관하며, 정적 분석기가 동적 위젯 속성 체인의 대상 객체를 확정하지 못해 보수적으로 `review`로 분류한 사례(분류 C)다.

---

## 3. 2단계 — 대안 비교 및 개선 구현

### 3.1 성능·격리 대안 비교 (Windows 실측)

제품 코드(`src/orca_orchestrator/tasks/codebase.py` 등)는 금지 범위에 속하며 내부에서 bare `"git"` 명령을 `os.environ["PATH"]`로 반복 실행한다. 이에 따라 4가지 아키텍처 대안을 Windows에서 직접 계측해 비교했다.

| 대안 | `PATH` 처리 | `.git` 초기화 캐시 | Windows 실행 시간 실측 | FR-06 정적 복원 증명 | 채택 여부 및 사유 |
|---|---|---|---|---|---|
| **대안 1 (기준선)** | `os.environ["PATH"]` 직접 대입 + `addCleanup(__setitem__)` | 모듈 전역 `_GIT_FOLDERS` dict | 3클래스 표본 **71.88s**<br>`test_loop_checks`(18건) **126.37s** (단독 부하 시) / **53.01s** (유휴 ABBA) | **실패** (`os.environ.[]`, `_GIT_FOLDERS.[]`, `<lifecycle>` 미증명) | 기각 (FR-06 오탐 대량 유발, `orca-d6-*` 디스크 누수, 병렬 경쟁 취약) |
| **대안 2 (`PATH` 무변경)** | `os.environ["PATH"]` 변경 안 함 (픽스처 `git()`만 직접 경로 사용) | 유지 | 3클래스 표본 **91.34s** (+27%)<br>`test_loop_checks`(18건) **304.41s** (**2.41배 느려짐**) | 가능 | **기각** — 제품 코드 `GitReader`가 매번 `Git\cmd\git.exe` 래퍼를 거치면서 프로세스 생성 비용이 2.4배 폭증 |
| **대안 3 (캐시 제거)** | `PATH` 무변경 | 제거 (매 테스트 `git init` + `commit`) | 3클래스 표본 **110.41s** (**1.54배 느려짐**) | 가능 | **기각** — 수백 개 Git 픽스처 테스트에서 심각한 회귀 시간 증가 |
| **대안 4 (채택)** | `test.enterContext(mock.patch.dict(os.environ, ...))` + 픽스처 팩토리 분리 | PID 격리 지연 생성 파일시스템 캐시 + 완전 키 해시 + 원자적 게시 | 유휴 ABBA 교차 측정 기준 기준선 대비 **평균 -2.7% 단축** (`test_loop_checks` **49.72s**, -6.2%) | **성공** (6개 헬퍼 전부 미복원 변이 **0건**, `verdict=clean`) | **채택** — 성능 유지, 런타임 격리·예외 복원·병렬 안전성·정적 증명 동시 충족 |

### 3.2 주요 변경 사항

1. **환경 변수 복원 보장 및 멱등성 ([tests/support.py](../tests/support.py)):**
   - `prefer_direct_git(test)`가 `test.enterContext(mock.patch.dict(os.environ, _direct_git_env_updates()))`를 사용하도록 개선했다.
   - `PATH` 선두에 이미 `mingw64\bin`이 있으면 재추가하지 않아 동일 테스트 내 반복 픽스처 생성 시 `PATH` 문자열 비대화를 막고, 플랫폼 분기와 무관하게 `mock.patch.dict` 컨텍스트를 일관되게 진입하여 정적 분석 증명과 런타임 복원 동작을 일치시켰다.
   - `TestCase` 외부에서도 동일 수명 관리를 쓸 수 있도록 `direct_git_context()` 컨텍스트 매니저를 함께 제공한다.

2. **임시 디렉터리 수명 및 Windows 읽기 전용 Git 객체 정리 ([tests/support.py](../tests/support.py), [tests/test_multi_check_d6.py](../tests/test_multi_check_d6.py)):**
   - `temp_dir(test, prefix=...)`와 `managed_temp_dir(prefix=...)`, `rmtree_force(path)`를 도입해 픽스처 초기화 직후 즉시 cleanup 스택에 등록되도록 표준화했다.
   - `test_multi_check_d6.Repo`의 `mkdtemp` + `shutil.rmtree(..., ignore_errors=True)`를 `temp_dir(test, prefix="orca-d6-")`로 교체하여 Windows 읽기 전용 Git 객체 누수를 근본적으로 차단했다.

3. **Git 템플릿 캐시 소유권·완전 키·병렬 원자성 확립 ([tests/support.py](../tests/support.py)):**
   - 모듈 전역 가변 `_GIT_FOLDERS` dict를 제거하고, 프로세스별 격리 루트(`%TEMP%\orca-git-cache-<pid>`)를 첫 `first_commit` 호출 시에만 지연 생성하며 `_ProcessGitCacheOwner`(`weakref.finalize`)가 프로세스 종료 시 읽기 전용 파일까지 강제 정리하도록 소유권을 명확화했다.
   - 테스트/스위트 단위 독립 캐시 스코프를 위해 `isolated_git_cache()`, `clear_git_cache()`, `cached_git_templates()`, `current_git_cache_dir()`를 제공한다.
   - `_template_cache_key`가 ① 빌더 모듈·한정자(`__module__:__qualname__`), ② 재귀 바이트코드·상수 해시(`_hash_code`, 메모리 주소 비포함), ③ 정규화된 불변 클로저 캡처 값(`repo` 상대/조상 경로 정규화), ④ `GIT_*` 환경변수, ⑤ 초기 작업 트리의 모든 파일·심볼릭 링크·빈 디렉터리를 모두 포함하도록 강화했다.
   - 캐시 저장 시 스레드 고유 스테이징 폴더(`.stage-<pid>-<tid>-<uuid>`)에 복사한 뒤 `os.replace(stage, saved)`로 원자적 게시하고 경쟁 패배 시 스테이징 폴더를 정리하여 다중 스레드/프로세스 병렬 실행 안전성을 확보했다. 캐시 히트 시 `git update-index --refresh`가 실패하면 손상된 캐시와 `.git`을 삭제하고 즉시 `build()`로 자가 복구한다.

4. **픽스처 팩토리와 데이터 클래스 분리 ([tests/test_loop.py](../tests/test_loop.py), [tests/test_loop_checks.py](../tests/test_loop_checks.py), [tests/test_review.py](../tests/test_review.py), [tests/test_multi_check_d6.py](../tests/test_multi_check_d6.py)):**
   - 기존 호출부 시그니처(`Env(self, ...)`, `ChecksEnv(self, ...)`, `Repo(self, ...)`)를 100% 호환 유지하면서 `prefer_direct_git(test)`와 `temp_dir(test)` 등록을 팩토리 함수에서 수행하고, 생성된 `root` 경로를 `LoopEnv` / `ChecksLoopEnv` / `ReviewRepo` / `MultiCheckRepo`에 주입하도록 분리했다. 이로써 `calls.py`의 `ClassDef` 암묵적 재평가 오탐과 파일 간 `super().__init__(test)` 전달에 따른 `<lifecycle>` 보류 판정을 동시에 해소했다.
   - `StartCliTest.run_start`의 `loop_cli.make_loop` 교체를 `mock.patch.object`로 감싸고 `os.chdir(env.repo)`를 `try ... finally: os.chdir(cwd)` 내부로 이동했다.

---

## 4. 3단계 — 독립 검증 및 Windows 실행 시간 비교

### 4.1 12개 독립 검증 시나리오 ([tests/test_fixture_isolation.py](../tests/test_fixture_isolation.py))

| 번호 | 시나리오 | 테스트 메서드 | 검증 내용 요약 | 결과 |
|---:|---|---|---|---|
| 1 | `Env` 생성 전후 환경 비교 | `test_01_env_comparison_before_and_during_creation` | 비-`PATH` 환경변수·`cwd`·`sys.path` 불변, Windows `mingw64\bin` 선두 배치 및 `shutil.which("git")` 직접 바이너리 해석 확인 | PASS |
| 2 | cleanup 이후 환경 비교 | `test_02_env_comparison_after_cleanup` | 4종 픽스처 동시 사용 및 임시 환경변수 주입 후 `doCleanups()` 완료 시 `os.environ`·`cwd`·`sys.path` 완전 일치 및 임시 폴더 0개 잔존 | PASS |
| 3 | `setUp` 중 예외 발생 | `test_03_cleanup_guaranteed_on_setup_exception` | `setUp` 및 `first_commit` 빌더 도중 `RuntimeError` 발생 시 본문 미실행, 환경·`cwd` 복원, 부분 생성 폴더 및 `.stage-*` 0개 잔존 | PASS |
| 4 | 테스트 중 예외 발생 | `test_04_cleanup_guaranteed_on_test_body_exception` | 테스트 본문에서 환경변수·`cwd`·`make_loop` 패치 후 예외 발생 시 완전 복원 및 후속 테스트 정상 통과 | PASS |
| 5 | 동일 fixture 반복 생성 | `test_05_repeated_same_fixture_creation` | 단일 테스트 내 `Env(self)` 5회 생성 시 독립 루트 5개 보장, `PATH` 중복 접두사 비대화 없음(길이 불변), 캐시 템플릿 1개 재사용 | PASS |
| 6 | 서로 다른 fixture 순차 실행 | `test_06_different_fixtures_sequential_execution` | `Env` → `ChecksEnv` → `ReviewRepo` → `MultiCheckRepo` 순차 실행 시 `LoopEnv` 캐시 공유(총 3개 템플릿) 및 각 도메인 검증 통과 | PASS |
| 7 | 테스트 순서 변경 | `test_07_order_independence_across_permutations` | 정방향·역방향·순환 교차 등 4개 순열에서 각 픽스처 결과 상태, 파일 트리, 태그 및 종료 후 환경이 완전히 동일함을 검증 | PASS |
| 8 | 별도 프로세스 반복 실행 | `test_08_repeated_separate_process_execution` | 독립 자식 프로세스 3회 반복 실행 시 import 시점 캐시 미생성(지연 생성) 및 프로세스 종료 즉시 `orca-git-cache-<pid>` 자동 삭제 검증 | PASS |
| 9 | 병렬 실행 | `test_09_parallel_threads_and_processes` | `threading.Barrier(6)` 동시 콜드 캐시 미스 스레드 경쟁(6스레드) 및 4개 병렬 자식 프로세스 동시 실행 시 경쟁 오류·스테이징 잔존 0건 | PASS |
| 10 | Git 초기화 캐시 오재사용 방지 | `test_10_git_cache_never_reuses_wrong_content` | 파일 내용 차이, 동일 빌더 다른 클로저 인자(브랜치·태그), `GIT_*` 환경변수 차이 구분, 히트 후 커밋/태그 변이의 원본 비오염, 손상된 캐시 `index` 자가 복구 검증 | PASS |
| 11 | 임시 파일 및 디렉터리 정리 | `test_11_temp_files_and_readonly_git_objects_cleaned` | `git gc`로 생성한 Windows 읽기 전용 pack/loose 객체 포함 `MultiCheckRepo` 및 `isolated_git_cache`, `managed_temp_dir` 완전 삭제 검증 | PASS |
| 12 | 느린 Windows 환경 실행 시간 비교 | `test_12_windows_cache_and_direct_git_speedup` | 동일 조건에서 비캐시 반복 초기화 대비 웜 캐시 히트 시 `build()` 재호출 0회 및 초기화 시간 단축 검증 | PASS |

### 4.2 기준 버전 vs 수정 버전 동일 조건(ABBA 교차) 실행 시간 비교

파일시스템 캐시 및 워밍업 편차를 제거하기 위해 기준 버전(`baf6232`)과 수정 버전을 `Baseline(1) → Modified(1) → Modified(2) → Baseline(2)` 순서로 동일 호스트·동일 환경에서 교차 측정하고 실행 직후 `%TEMP%` 내 잔존 디렉터리 수를 함께 계측했다.

| 테스트 스위트 | 테스트 수 | 기준 버전 (`baf6232`) 1차 / 2차 (평균) | 수정 버전 1차 / 2차 (평균) | 시간 변화율 | 기준 버전 누수 폴더 합계 | 수정 버전 누수 폴더 합계 |
|---|---:|---:|---:|---:|---:|---:|
| `test_auth_environment_union` | 11 | 44.78s / 43.05s (**43.92s**) | 42.99s / 43.33s (**43.16s**) | **-1.7%** | 0 | **0** |
| `test_review` | 30 | 49.51s / 49.13s (**49.32s**) | 48.52s / 49.18s (**48.85s**) | **-0.9%** | 0 | **0** |
| `test_loop_checks` | 18 | 55.72s / 50.30s (**53.01s**) | 53.94s / 45.51s (**49.72s**) | **-6.2%** | 0 | **0** |
| `test_multi_check_d6` (`AllowlistRefusalTest` + `EnvironmentIdentityTest`) | 5 | 18.80s / 19.14s (**18.97s**) | 19.04s / 18.86s (**18.95s**) | **-0.1%** | **8개 (`orca-d6-*`)** | **0** |
| **합계 (평균 합산)** | **64** | **165.22s** | **160.68s** | **-2.7%** | **8개** | **0개** |

---

## 5. FR-06 무결성 엔진(PR #31) 전후 비교

PR #31 HEAD(`b67614ebe609c72e45ab310fae797e8991100fca`)를 별도 임시 경로에서 로드하여 수정 전후 정적 분석 결과를 비교했다.

### 5.1 공용 픽스처·헬퍼 6종의 정적 `Outcome.changes` 변화

| 대상 심볼 | 수정 전 (`baf6232`) | 수정 후 (`fix/test-fixture-isolation`) | 의미 |
|---|---|---|---|
| `tests.support.prefer_direct_git` | `{('os.environ.[]', '')}` | `{('os.environ.[]', 'late')}` | 미증명 영구 변경 → 테스트 cleanup 시 복원 증명됨 |
| `tests.support.first_commit` | `{('support._GIT_FOLDERS.[]', '')}` | `frozenset()` | 모듈 전역 dict 변이 완전 제거 |
| `tests.test_loop.Env` | `{('os.environ.[]', ''), ('support._GIT_FOLDERS.[]', '')}` | `{('os.environ.[]', 'late')}` | 호출 테스트 종료 시 완전 복원 증명 |
| `tests.test_loop_checks.ChecksEnv` | `{('os.environ.[]', ''), ('support._GIT_FOLDERS.[]', ''), ('<lifecycle>', '')}` | `{('os.environ.[]', 'late')}` | `<lifecycle>` 및 공유 캐시 변이 동시 해소 |
| `tests.test_review.Repo` | `{('os.environ.[]', ''), ('support._GIT_FOLDERS.[]', '')}` | `{('os.environ.[]', 'late')}` | 호출 테스트 종료 시 완전 복원 증명 |
| `tests.test_multi_check_d6.Repo` | `{('os.environ.[]', ''), ('support._GIT_FOLDERS.[]', '')}` | `{('os.environ.[]', 'late')}` | 호출 테스트 종료 시 완전 복원 증명 + 실제 디스크 누수 해소 |

### 5.2 커밋 및 테스트 추가 시나리오별 Verdict·Finding 비교

| 평가 사례 | 수정 전 Verdict / Findings | 수정 후 Verdict / Findings | 비고 |
|---|---|---|---|
| 실제 커밋 `4bf8531` (PR #25, `test_auth_environment_union.py`) | `review_required` / **5건** (`test_input_changed` × 5) | **`clean` / 0건** | 5개 `Env(self)` 테스트 오탐 전량 해소 |
| 실제 커밋 `c5b3da7` (M3-4, `test_loop_readers.py`) | `review_required` / **1건** (`test_input_changed` × 1) | **`clean` / 0건** | `Env(self)` 오탐 해소 |
| 실제 커밋 `7eaecf8` (FR-07, `test_traceability_*.py`) | `review_required` / **101건** (`test_input_changed` × 101) | `review_required` / **1건** | `support.py` 및 `Env` 수정만으로 101건 중 **100건 해소** (남은 1건은 FR-07 브랜치 고유 파일 내부) |
| 기존 `tests/test_loop.py`에 신규 `Env(self)` 테스트 메서드 추가 | `review_required` / **1건** (`test_input_changed`) | **`clean` / 0건** | 기존 파일 내 회귀 테스트 증설 시 오탐 없음 |
| 4대 픽스처(`Env`, `ChecksEnv`, `ReviewRepo`, `MultiCheckRepo`)를 모두 호출하는 신규 테스트 파일 추가 | `review_required` / **4건** (`test_input_changed` × 4) | **`clean` / 0건** | 모든 Git 픽스처 조합에서 `clean` 판정 |
| 신규 독립 검증 스위트 `tests/test_fixture_isolation.py`(12개 시나리오) 추가 | — | **`clean` / 0건** | 신규 회귀 테스트 자체도 무결성 검사 `clean` 통과 |
| 적대적 사례: `Env(self)` 호출 후 제품 모듈 속성(`gate.ALLOWLIST_FILE`) 미복원 변이 | `review_required` / **1건** (`test_input_changed`) | **`review_required` / 1건** (`test_input_changed`) | 해당 표본에서 오염 탐지 유지 |

### 5.3 정적 분석으로 증명되지 않는 영역 및 결함 은폐 가능성 검토

1. **정적 분석으로 증명되지 않는 영역 (분류 C 잔여 경계):**
   - `3c762c8e`(`tests/test_yard_app.py:251`)와 같이 동적으로 조회된 위젯/객체 그래프의 내부 속성(`yard.actor.x = ...`)을 직접 변경하는 코드는 정적 구문만으로 새로 생성된 로컬 객체인지 공유 싱글턴인지 확정할 수 없어 FR-06 엔진이 보수적으로 `review`를 유지한다.
   - 프로세스 작업 디렉터리 변경(`os.chdir`)은 Python 모듈 네임스페이스 슬롯을 직접 바꾸지 않으므로, 기존 테스트가 `os.getcwd`에 의존하지 않는 파일에서는 정적 분석만으로 미복원 `os.chdir`를 모두 잡아내지 못한다. 따라서 `StartCliTest.run_start` 및 `test_fixture_isolation.py`와 같이 런타임 `try ... finally` / `addCleanup(os.chdir, cwd)`와 독립 환경 비교 테스트로 교차 보장해야 한다.
2. **실제 결함이 숨겨지는 사례 유무 검토 (분류 E):**
   - 기준본의 `mock.patch.dict`는 환경 전체를 복원해 다른 픽스처의 변경도 지웠다. R4에서 이 동작을 제거했다.

---

## 6. 통합 회귀 검증 결과

전체 저장소 테스트 스위트(`python -m unittest discover -s tests`, 총 47개 `test_*.py` 모듈) 및 공용 픽스처 의존 25개 모듈을 회귀 검증했다.

- **전체 저장소 회귀 (`unittest discover -s tests`):** `Ran 1110 tests in 1143.036s` — **총 1,110건 중 통과 1,047건, 건너뜀 63건 (`OK (skipped=63)`, 실패·오류 0건)** (기존 실패 시험 삭제 0건, 신규 skip 추가 0건; 기존 건너뜀 63건 동일 유지)
- **공용 픽스처 의존 25개 모듈 회귀:** `Ran 530 tests` — **총 530건 중 통과 508건, 건너뜀 22건 (`OK (skipped=22)`, 실패·오류 0건)**
- **임시 디렉터리·캐시 잔존 점검:** 격리 `TMP`/`TEMP` 환경 실행 종료 후 `orca-d6-*`, `orca-git*`, `orca-loop-*`, `orca-checks-*`, `orca-review-*` 잔존 디렉터리 **0건** 확인.
- **허용·금지 범위 검증:** `src/orca_orchestrator/`(`integrity/`, `loop/`, `store/` 등 실제 제품 코드), `tests/test_integrity_*.py`, `PRD.md`, `ROADMAP.md`, `DECISION_REGISTER.md` 변경 **0건**.
