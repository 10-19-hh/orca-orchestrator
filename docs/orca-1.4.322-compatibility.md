# Orca 1.4.322 호환성과 감독 모드 실행 안전성

**2026-12-25 판정: 1.4.322는 후보 버전으로 유지한다.** CLI 계약은 1.4.264와 대체로 호환되고, 파서가 새 응답을 안전하게 거절하거나 읽는다. 그러나 1.4.322 앱을 실제로 실행해 본 기록은 없다. `PINNED_ORCA_VERSIONS`는 `1.4.264` 그대로이며, 1.4.322에서는 전송이 `orca_version_unpinned`로 막힌다.

| 구분 | 상태 |
|---|---|
| 제품 구현 (이 문서의 [구현 내용](#4-구현-내용)) | 완료 |
| 작성자 검증 (Linux, 가짜 실행기) | 완료 · [결과](#5-테스트-결과) |
| 독립 인수 | 미실시 |
| 실제 실행 검증 (1.4.322 앱, 실제 Worker) | 미실시 |

이 작업은 실제 Worker와 모델을 호출하지 않았고, 계정·구독·결제 설정과 Step 0 판정, `Worker Dispatch Gate CLOSED`를 바꾸지 않았다.

## 1. 근거와 출처

| 표시 | 뜻 | 증명하지 못하는 것 |
|---|---|---|
| 문서 | 릴리스 태그에 포함된 공식 문서 (`docs/site/content/docs/`, 공개 주소 orca.dev/docs) | 실제 동작 |
| 소스 | 공식 저장소 `stablyai/orca`의 릴리스 소스 | 설치본의 동작 |
| CLI 실행 | 그 소스로 만든 CLI를 이 저장소 작업용 Linux 컨테이너에서 실행. 상대는 **대본대로 답하는 모의 Runtime**이며 앱·Worker·모델은 없음 | Runtime이 실제로 보내는 값, 설치된 배포본, Windows·macOS |
| 실측 | 사용자 호스트에서 실행 중인 Orca의 응답 | 1.4.322는 **없음** |

- 1.4.264: 태그 `v1.4.264`, 커밋 `686bbb9c28edeccc652f2f345be92bdb7dfc3976`
- 1.4.322: 태그 `v1.4.322`, 커밋 `c5ec58c36a9a914e56abd73b93273a5717efbe80`
- 읽은 공식 문서: `cli/orchestration.mdx`, `settings.mdx`, `agents/native-chat.mdx`, `agents/usage-tracking.mdx`, `agents/codex-hot-swap.mdx`
- CLI 실행 응답: [`orca_cli_1.4.322_scripted_runtime.json`](../tests/fixtures/orca_cli_1.4.322_scripted_runtime.json). 실측 기록이 아니며 파일 안에도 그렇게 적었다. ID와 상태 값은 지어낸 값이다.
- GitHub 릴리스 노트 본문은 읽지 못했다. 두 태그의 소스를 직접 비교했다.

## 2. 버전별 호환성

| 항목 | 1.4.264 | 1.4.322 | 이 저장소의 처리 | 근거 |
|---|---|---|---|---|
| `status --json` 대상 | `result.target.kind` | 같음. `app.restarting` 추가 | 두 표기를 모두 읽음. 아래 주의 참고 | CLI 실행 |
| `run-current` | `{runId, objective, …}` 또는 `runId: null` | 같음 | 변경 없음 | 소스 |
| `worker-start` 인자 | 사용 중인 인자 모두 있음 | 같음. `--item`, `--for` 추가 | 변경 없음 | CLI 실행 (`agent-context --json`) |
| 빈 선택 인자 | 일부 무시 | 빈 `--run`·`--worktree` 등은 실패 | 빈 값을 보내지 않음 | 소스 |
| `--model`, `--effort` | 있음 | 있음. 지원 에이전트 증가 | 보내지 않음 | 소스 |
| 시작 상태 `starting` | 시작 응답에 쓰지 않음 | `ok: true`, 종료 코드 0. **에이전트는 준비 전이나 Worker는 살아 있음** | 시작 확인으로 치지 않음, 재전송 금지 | CLI 실행 |
| 턴 시작 미관측 | `outcome_unknown`, 종료 코드 0 | 같음 | 재전송 금지 | CLI 실행 |
| 전송 뒤 연결 끊김 | `runtime_unavailable` + `error.data.recovery` | 같음 | **수정함**: 거절이 아니라 결과 미확인 | CLI 실행 (모의 Runtime이 요청을 받은 뒤 연결을 끊음) |
| 접수 후 시간 초과 | 요청 ID만 | `error.data.dispatchId`도 줌 | **수정함**: Dispatch ID를 보존 | CLI 실행 |
| `worker-show` 새 필드 | 없음 | `settings`, `progress*`, `handedOnTo` | 읽지 않음. 있어도 해석에 영향 없음 | CLI 실행 |
| 간략과 `--full` | 간략 응답은 최상위에 `dispatchId` | 같음 | 간략만 요청하고 전체 기록은 거절 | 소스 |
| Chat·Terminal | 사용자의 새 에이전트 탭 설정이 결정 | 같음. 터미널을 강제하는 인자 없음 | `mode`는 표시만 함 | 문서·소스 |
| ID 접두사 | `run_`, `task_`, Dispatch는 `ctx_` | 같음 | Dispatch 형식을 가정하지 않음 | 소스 |
| Dispatch 상태 | `starting` `ready` `start_unknown` `failed` `succeeded` `stopping` `stop_unknown` `stopped` `abandoned` | 같음 | 정산은 `succeeded` `failed` `stopped` `abandoned`뿐 | 소스 |
| `liveness` | `live` `exited` `unverifiable` | 같음. `unverifiable (handed_on)` 추가 | `unverifiable`은 종료가 아님 | 소스 |
| `terminalState` | `active` `reclaimable` `retained` `release_pending` `release_unknown` `released` | 같음 | `released`만 반환 완료 | 소스 |
| `stop_unknown`, `lost` | `stop_unknown`은 상태, `lost`는 메일의 중지 사유 | 같음 | 둘 다 종료 증거가 아님 | 소스 |
| `worker-stop` | 중지를 증명하지 못하면 `stop_unknown`, 종료 코드 1 | 같음. 하위 Worker도 함께 중지 | 호출하지 않음 | 소스 |
| `worker-release` | `release_unknown`은 종료 코드 1 | 같음. 완료 약 2분 뒤 자동 반환 | 호출하지 않음 | 소스 |

- **`stopped`만으로 종료를 확정하지 않는다.** 1.4.322는 종료를 증명하지 못한 중지도 정산할 수 있고 이때도 `exited`로 보일 수 있다. 그래서 정산, `exited`, `released`를 모두 요구하는 기존 조건을 유지했다.
- **기존 fixture와 다른 점:** 저장된 1.4.264 표본에는 `targetKind`가 있으나 두 버전의 소스와 CLI 실행 결과는 모두 `target.kind`다. 수정 전 코드는 `target.kind`를 읽지 않아 원격 대상을 알아차릴 수 없었다. 기존 표본은 고치지 않았고, 어느 쪽이 설치본의 응답인지는 [호스트 실측](#7-windows와-macos에서-필요한-실측)에서 확인한다.

## 3. 실행 안전성

| 기능 | 프로그램이 확인하거나 막는 것 | 사람이 확인할 것 | 공식 인터페이스로 확인할 수 없는 것 |
|---|---|---|---|
| **하위(Nested) Worker** 기본 깊이는 두 버전 모두 4 | 없음. 시작 인자로 금지할 수 없음 | [설정표](#사람이-확인할-orca-설정)의 4번. 업데이트 때 이전 값 1이 4로 한 번 바뀔 수 있어 다시 확인 | CLI로 현재 설정값을 읽을 수 없음 |
| **Coordinator의 권한 승인** 두 버전 모두 기본 꺼짐 | 이 저장소에는 `approve`를 보내는 코드가 없음 | [설정표](#사람이-확인할-orca-설정)의 3번. 에이전트별 권한 모드도 확인 | 다른 Coordinator의 승인 여부, 설정값 |
| **계정 자동 전환** 1.4.322에서 추가, 기본 꺼짐 | 없음 | [설정표](#사람이-확인할-orca-설정)의 1번. 켜져 있으면 자동 재개도 강제로 켜짐 | 실행 중 계정이 바뀌었는지 |
| **초기화 후 자동 재개** (Chat) **기본값이 꺼짐에서 켜짐으로 바뀜** | 루프는 자동 재개하지 않지만 Orca 자체의 재개는 막지 못함 | 업데이트 **후** [설정표](#사람이-확인할-orca-설정)의 2번. 이전에 꺼 둔 값도 한 번 켜짐으로 바뀜 | 설정값, 자동 재개 발생 여부 |
| **원격 Worker와 호스트** | `--on`을 보내지 않음. 대상이 `local`이 아니거나 이름이 없으면 차단. 원격 지정 환경 변수 3개가 있으면 차단. 다른 서버의 Worker 조회 결과는 거절 | Orca 창이 이 컴퓨터의 것인지 | SSH 작업 공간 등 로컬 Orca가 다른 호스트에서 실행하는 경우는 `target.kind`로 구분되지 않음 |
| **지정 모델과 실제 모델** | 응답의 `model`·`settings`를 실제 모델의 증거로 쓰지 않음 | 실행 화면에서 모델 확인 | Terminal Worker의 실제 모델. Chat의 `settings.runtime`도 Orca가 접수한 값이며 Provider의 증명이 아님 |
| **인증 변수와 API 과금** | 보낼 Provider와 관계없이 이 프로세스에 Claude나 Codex의 인증 변수가 하나라도 있으면 이름만 보고 차단. 기준은 [아래](#인증접속-변수-차단-기준) 참고 | Provider의 구독 로그인, 추가 사용량·자동 충전 꺼짐. Claude 설정의 `apiKeyHelper`와 저장된 API 키 | Worker는 Orca 앱과 로그인 셸의 환경을 씀. 이 프로세스에 변수가 없다는 사실은 Worker의 과금 경로를 증명하지 못함 |

### 사람이 확인할 Orca 설정

이름은 1.4.322 기준이며 이전 버전과 다르다. **1번부터 순서대로 확인한다.** 계정 자동 전환이 켜져 있으면 자동 재개가 켜진 채로 잠겨 끌 수 없다.

| 순서 | 위치 (Settings) | 설정 이름 | 한국어 화면 | 값 |
|---|---|---|---|---|
| 1 | AI Provider Accounts | **Switch accounts automatically** | 계정 자동 전환 | **OFF** |
| 2 | Chat & voice → Behavior | **Resume chats when usage limits reset** | 사용 한도 초기화 시 채팅 재개 | **OFF** |
| 3 | Orchestration | **Let coordinators approve worker permissions** | 코디네이터의 워커 권한 승인 허용 | **OFF** |
| 4 | Orchestration | **Worker nesting limit** | 워커 중첩 제한 | **1** (Coordinator만 Worker를 시작) |

- **근거:** 영어 이름, 권장값과 1번이 2번을 강제하는 동작은 2026-12-25 사용자가 전달한 검수에서 설치된 1.4.322로 확인했다. 위치와 한국어 이름은 `v1.4.322` 소스에서 읽었다.
- 사용자 호스트의 현재 설정값은 아직 기록되지 않았다.
- 1.4.264의 이름은 차례로 (1번 없음), Continue chats automatically when a usage limit resets, Let coordinators approve worker permission prompts, Nested worker depth다. 1.4.322에 포함된 공식 문서 일부도 옛 이름을 쓴다.

### 인증·접속 변수 차단 기준

목록은 [`AUTH_ENV_NAMES`](../src/orca_orchestrator/orca/dispatch.py) 하나로 관리한다. 그 변수만으로 구독 로그인을 대신하거나 접속 대상·청구 조직을 바꿀 수 있는 이름을 넣는다. 설정 여부만 보고 값은 출력하거나 기록하지 않는다.

- **검사 범위:** Claude와 Codex 목록 전체를 함께 검사한다. `OPENAI_BASE_URL`만 있어도 Claude로 보내지 않고, `ANTHROPIC_PROFILE`만 있어도 Codex로 보내지 않는다.
- **검사 시점:** 감독 모드에서 구현·리뷰·보완 Worker를 보내기 직전마다 검사한다. `loop start`도 지금 보낼 수 있는 Provider가 있으면 세션을 만들기 전에 같은 검사를 한다. 루프 프로세스가 물려받은 환경을 보므로, 다른 터미널에서 나중에 설정한 변수는 알 수 없다.
- **관측 API:** `observe_auth_environment(provider)`는 이전처럼 Provider별 목록만 돌려준다. 전송 전 점검은 두 Provider의 이름을 모두 표시하고, 상태 화면은 변수가 속한 Provider 아래에 표시한다.

| Provider | 추가한 이름 | 근거 |
|---|---|---|
| Claude | `ANTHROPIC_PROFILE`, `ANTHROPIC_CONFIG_DIR`, `ANTHROPIC_FEDERATION_RULE_ID` | [Claude Code 인증 문서](https://code.claude.com/docs/en/authentication): 프로필과 페더레이션 인증은 구독 로그인보다 우선할 수 있음 |
| Claude | `CLAUDE_CODE_OAUTH_REFRESH_TOKEN`, `CLAUDE_CODE_CUSTOM_OAUTH_URL`, `CLAUDE_CODE_SESSION_ACCESS_TOKEN`, `CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR`, `CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR`, `CLAUDE_CODE_WEBSOCKET_AUTH_FILE_DESCRIPTOR`, `CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST` | Orca `v1.4.322` 소스가 계정별 비공개 값으로 분류 (`claude-profile-private-settings.ts`, `CLAUDE_CODE_OAUTH_`는 접두사로 분류) |
| Codex | `OPENAI_ORGANIZATION`, `OPENAI_PROJECT` | Codex `rust-v0.180.0` 소스: 요청 헤더로 전송 |
| Codex | `OPENAI_WORKLOAD_IDENTITY_CONTEXT`, `CODEX_REFRESH_TOKEN_URL_OVERRIDE`, `CODEX_AUTHAPI_BASE_URL`, `CODEX_AGENT_IDENTITY_AUTHAPI_BASE_URL`, `CODEX_AGENT_IDENTITY_JWKS_BASE_URL`, `CODEX_APP_SERVER_LOGIN_ISSUER` | 같은 소스: 로그인 방식이나 인증 서버를 바꿈 |
| Codex | `OPENAI_BASE_URL` | 예방적 차단. `rust-v0.180.0`은 모델 접속 주소로 쓰지 않지만 다른 버전까지 확인하지 않음 |

- **넣지 않은 이름:** `CLAUDE_CONFIG_DIR`과 `CODEX_HOME`은 Orca가 계정별 터미널에 직접 넣으므로 막으면 정상 실행도 막힌다. 어느 계정인지는 사람이 확인한다. `ANTHROPIC_FOUNDRY_*`처럼 이미 막은 변수(`CLAUDE_CODE_USE_FOUNDRY`)가 있어야만 쓰이는 이름과 `AWS_*` 같은 일반 클라우드 변수도 제외했다.
- 각 변수가 실제 청구를 바꾸는지는 실행해 확인하지 않았다. 목록에 없는 새 변수, 설정 파일(`apiKeyHelper`, Codex `config.toml`)과 Orca 앱의 환경은 이 검사로 알 수 없다.
- 같은 목록의 변수는 검증 명령과 Git에도 전달하지 않는다.

확인할 수 없는 항목은 안전하다고 보지 않는다. 사람의 확인 기록이 없으면 M6를 재개하지 않는다.

## 4. 구현 내용

| 파일 | 변경 |
|---|---|
| `src/orca_orchestrator/orca/workers.py` | 전송 뒤 끊긴 `runtime_unavailable`을 결과 미확인으로 처리. 접수된 Dispatch ID 보존. `starting` 안내 문구. 다른 서버의 Worker 거절 |
| `src/orca_orchestrator/orca/adapter.py` | `target.kind`와 `targetKind`를 모두 읽고, 서로 다르거나 타입이 틀리면 거절 |
| `src/orca_orchestrator/orca/dispatch.py` | 로컬이 아니거나 이름 없는 대상, 원격 지정 변수(`ORCA_ENVIRONMENT`, `ORCA_PAIRING_CODE`, `ORCA_REMOTE_PAIRING`) 차단. 인증 변수 11개 추가. 후속 변경에서 [19개](#인증접속-변수-차단-기준)를 더 추가하고, 보낼 Provider의 목록만 보던 검사를 전체 목록으로 확대 |
| `tests/test_orca_1_4_322_compat.py`, 전용 fixture | 계약, 필드 누락, 타입 오류, ID 불일치, 재전송 금지, 1.4.264 회귀 |
| `tests/test_dispatch.py` | Codex 인증 변수의 기대 목록에 새 이름 추가. 전체 일치 비교는 그대로 유지 |

**수정한 중복 전송 위험.** 두 버전의 CLI는 요청을 보낸 뒤 연결이 끊겨도 `runtime_unavailable`을 쓴다. 이전 코드는 이를 “시작하지 않음”으로 기록해 같은 작업을 다시 보낼 수 있었다. 이제 `reconcile`에서 멈춘다. Runtime이 명확히 거절했거나 보내지 않았다고 밝힌 오류는 전처럼 `blocked`다.

이 변경은 1.4.264에도 적용된다. 대상 이름이 없는 `status` 응답과 새 인증 변수는 이제 전송을 막는다.

### 시작 응답의 추가 확인

- `ready`에는 Dispatch ID와 `run-current` 형식의 Run ID가 둘 다 필요하다. `--run`을 생략해 Orca가 Run을 만든 경우에도 적용한다.
  Run ID가 빠진 시작 응답은 Dispatch ID를 보존하고 결과 미확인으로 처리한다. 같은 Dispatch를 나중에 조회해도
  원래 Run과 대조할 수 없으므로 자동으로 종료를 인정하지 않는다.
- `runtime_unavailable` 등의 오류에서 `error.data.requestSent`와 `effectsApplied`는 응답에 있을 때 JSON 불리언이어야 한다.
  문자열, 숫자, `null` 등은 전송 거절의 근거로 쓰지 않는다. 다른 필드가 `false`여도 결과 미확인으로 멈춘다.

## 5. 테스트 결과

같은 컨테이너(Linux, Python 3.13)에서 수정 전후 전체 회귀를 같은 방식으로 실행했다.

| | 실행 | 건너뜀 | 실패 |
|---|---|---|---|
| 수정 전 `fa2db8a` | 934 | 69 | 1 |
| 수정 후 | 961 | 69 | 1 (같은 테스트) |

후속 변경(설정 이름, 인증·접속 변수)은 PR #23, #24가 병합된 `a72f818`과 비교했다. 실행 972 → 976, 건너뜀 69 → 69이며 수정 후 실패는 아래 기존 실패 1건뿐이다. `a72f818`에서는 `test_loop_store`의 `SameScenarioTest`가 가끔 함께 실패했다. 시험용 `uuid4` 대역이 실행 ID에 쓰는 앞 6자리를 항상 `000000`으로 만들어, 두 실행이 같은 1초에 시작되면 ID가 겹쳤기 때문이다. 대역만 고쳤고 제품 코드와 판정 조건은 그대로다.

이어서 검사를 두 Provider의 전체 목록으로 넓혔다(`tests/test_auth_environment_union.py`). 실행 976 → 987, 건너뜀 69 → 69, 실패는 같은 1건이다. 새 테스트 11개 중 7개는 수정 전 코드에서 실패하고, 나머지 4개(예외 변수, 관측 API, 정상 진행)는 기존 동작이 유지되는지 확인한다. 가짜 Worker만 사용했다.

- 기존 실패: `test_store_x1a.IndependentCounterexampleTest.test_ind_01_folder_replaced_during_a_claim_cannot_take_the_start`. store 영역이므로 수정하지 않았다.
- 건너뛴 테스트에는 `textual`이 없어 실행하지 못한 화면 테스트가 포함된다.
- Windows와 macOS에서는 실행하지 않았다.

## 6. 남은 안전성 문제와 후속 과제

수정 금지 범위라 구현하지 않은 항목이다.

| 과제 | 근거 | 제안 |
|---|---|---|
| 새 설정의 확인 기록 (`loop/`) | 하위 Worker 깊이, 권한 대행, 자동 전환, 자동 재개를 프로그램이 읽을 수 없음 | `confirm-billing`과 별도로 네 설정과 Orca 버전의 확인 기록을 요구하고, 버전이 바뀌면 무효로 함 |
| 하위 Worker 감지 (`loop/`) | 깊이 설정이 틀려도 루프가 알 수 없음 | 실행 중 `worker-list`로 예상하지 않은 Dispatch를 찾으면 정지 |
| `starting`과 턴 미관측 (`loop/`) | Dispatch ID가 있어도 `reconcile`로 사람을 기다림 | 재전송 없이 그 ID를 `worker-show`로 조회하며 대기 |
| 전용 차단 사유 (`preflight.py`, `tui/`) | 원격 대상이 기존 `runtime_status_invalid`로 표시됨. 루프에는 상세 이유가 보이지만 상태 화면에는 “Runtime 상태 조회 불가”로 나옴 | 전용 코드와 문구 추가 |
| `--orca-version` 승인 (`loop/`) | 사람이 후보 버전을 허용하면 버전 차단이 풀림 (D9의 기존 설계) | 실측 기록이 있는 버전만 허용하거나 경고 표시 |

## 7. Windows와 macOS에서 필요한 실측

1~5단계는 읽기 전용이며 Worker를 시작하지 않는다. 실제 계정 정보, 경로, ID는 기록에서 지운다. Windows CLI는 보통 `%LOCALAPPDATA%\Programs\orca\resources\bin\orca.exe`, macOS는 Orca 터미널의 `ORCA_CLI_BIN_DIR` 아래에 있다.

1. 앱, CLI, Runtime 버전이 모두 1.4.322인지 확인한다. 업데이트 뒤 앱을 완전히 다시 시작한다.
2. `orca status --json`을 앱이 켜진 상태와 꺼진 상태에서 실행해 `target.kind`와 종료 코드를 기록한다.
3. Orca 터미널에서 `orca orchestration run-current --json`과 `orca agent-context --json`을 실행해 [2절](#2-버전별-호환성)과 대조한다.
4. [설정표](#사람이-확인할-orca-설정)의 네 항목을 순서대로 화면에서 확인하고 날짜와 버전을 기록한다. **초기화 후 자동 재개는 업데이트 뒤에 확인한다.**
5. 전체 테스트를 실행한다. Windows에서는 PowerShell 5.1과 7, macOS에서는 기존 [macOS 검증](mvp-acceptance/macos-verification/VERIFICATION.md) 환경을 쓴다.
6. **별도 승인 후에만** 최소 Worker를 한 번 실행한다. 시작 응답, 실행 중, 완료, 터미널 반환까지의 간략 `worker-show` 응답을 비식별화해 실측 fixture로 저장한다. Provider별로 따로 한다.
7. 결과를 독립적으로 검토한 뒤 사람이 고정 버전 추가 여부를 결정한다.

실패, 시간 초과, `starting`, `stop_unknown`은 일부러 만들지 않는다. 나오면 다시 보내지 않고 기록한다.

## 8. M6 실제 인수 재개 여부

**1.4.322에서는 아직 재개할 수 없다.** 다음이 남았다.

- 7절 1~5단계의 호스트 확인이 없다.
- 하위 Worker, 권한 대행, 자동 전환, 자동 재개 설정의 사람 확인 기록이 없다. 특히 자동 재개는 업데이트로 켜질 수 있다.
- 최소 Worker의 실측 응답이 없고, 그 실행에는 새 승인이 필요하다.
- 이 변경의 독립 인수가 끝나지 않았다.

1.4.264에서는 고정 버전 조건이 이 변경으로 달라지지 않는다. 다만 설정 확인, 새 세션 승인, [인수 절차](mvp-acceptance.md)의 나머지 조건은 똑같이 필요하므로 이 문서가 재개를 승인하지는 않는다.
