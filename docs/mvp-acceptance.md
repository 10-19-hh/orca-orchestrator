# MVP 로컬 인수 절차

대상은 Windows와 Python 3.11의 감독 모드 루프다. [M6-1 실제 인수](mvp-progress.md)는 Claude 인계와 복구 후 검증 시간 초과로 중단됐다. 실제 Codex 리뷰와 사람 승인, M6-2, 독립 인수는 남아 있다. 이 절차는 실행 승인이나 Step 0 판정을 대신하지 않는다.

## FR 추적표

경로는 `src/orca_orchestrator/`와 `tests/` 기준이다. 증거 열에는 로컬 재현에서 확인할 대상을 적었다. 시험의 임시 DB는 종료 시 정리된다.

| 요구사항 | 구현 위치 | 대표 시험 | 증거와 경계 |
|---|---|---|---|
| FR-01 계약 | init_plan.py, tasks/contract.py, loop/__main__.py | test_init_plan, test_tasks, test_loop_check_plan | [인수 PRD](mvp-acceptance/prd.md)와 [초안](../examples/loop/m6-plan.json), check-plan의 M6-1 선택 |
| FR-02 실행 어댑터 | orca/adapter.py, orca/workers.py, loop/providers.py | test_adapter, test_workers, test_loop_providers | 가짜 argv의 --agent와 --worktree current, runs.worker·dispatch_id. 실제 CLI 계약은 별도 확인 |
| FR-03 사용량 | loop/usage.py | test_loop_usage | usage_observations의 계정별 수치·단위·시각·출처, 중복 무변경, 만료 시 UNKNOWN |
| FR-04 전환 | loop/scheduler.py, loop/engine.py의 _schedule | test_loop_scheduler, test_loop_providers | 가짜 시계의 대기·리셋·재확인, 미확인 Provider 전송 0건, 상한 종료 |
| FR-05 인계 | loop/instructions.py, loop/worker_handoff.py, tasks/handoff.py | test_handoff, test_loop | 실행 기록의 base·지문과 작업별 HANDOFF. 허용 경로의 OS 강제 격리는 증명하지 않음 |
| FR-06 검증 | tasks/verification.py, tasks/checks.py, loop/engine.py의 _verify | test_verify, test_multi_check_d6, test_loop_checks | results.json의 검사별 결과와 보호 경로 위반 차단 |
| FR-07 추적 | tasks/progress.py, tasks/review.py, loop/cross_review.py | test_review, test_loop_cross_review, test_mvp_acceptance | requirements → tasks → 결과, evidence.kind의 요구사항과 reviews.body의 구현 run·리뷰 지적 |
| FR-08 승인 | loop/gate.py, loop/engine.py의 approve | test_loop, test_loop_cross_review | 승인 전 과금 확인 기록과 세션 게이트, approvals의 결정, 변경 후 STALE. 사람의 확인이 실제 과금 상태를 증명하지 않음 |
| FR-09 복구 | store/runs.py, loop/state.py, loop/engine.py의 _recover | test_loop_runs, test_store_runs, test_store_x1a, test_loop_readers, test_mvp_acceptance | 실행 ID 대조, 활성 run 유일성, WAL 읽기, 강제 종료 뒤 동일 실행 복구 |
| FR-10 독립 리뷰 | loop/cross_review.py, loop/engine.py의 _review_result | test_loop_cross_review | 다른 Provider와 모델 ID, 판정·지적·SHA, 변경 요청 2회 시 blocked(reset 후에도 유지), 손상 시 reconcile. 실제 모델의 독립성은 --models-checked로 사람이 확인 |
| FR-11 라우팅 평가 (P1) | 사용량과 실행 이력만 수집 | 평가 시험 없음 | 예측·성과순 배정 보류. 이번 범위는 고정 순서 |

## 재현과 인수 기준

`python -m orca_orchestrator.init_plan`으로 M6-R1, M6-1, M6-2와 의존성·경로·보호 경로를 생성했다. Bootstrap은 요구사항 하나만 받으므로 R2와 R3 및 연결을 편집했다. 저장된 base는 초안을 만들 때의 커밋이다. 실제 실행용 사본은 아래처럼 현재의 깨끗한 HEAD에 고정한다. 그래야 PRD와 인수 문서가 Worker의 보호 경로 변경으로 잡히지 않는다.

```powershell
$env:PYTHONPATH = "$PWD\src;$PWD\tests"
python -m unittest test_mvp_acceptance -v
python -m unittest discover -s tests
```

가짜 E2E는 임시 Git에서 계획의 base만 교체한다. 첫 worker-start 응답을 저장하고 worker-show에 들어간 시점에 시험이 만든 자식 프로세스를 강제 종료한다. 복구 시 이전 실행 ID 유지, 구현→리뷰 각 2회, 승인 2회, 선행 작업 재검증 포함 검사 3회, 요구사항 3개 증거 연결, 최종 done을 검증한다. 수동 HANDOFF 중계는 0회다. 파일 변경과 검증 결과, 승인 결정은 합성이다. 요약 기능의 실제 구현·품질은 이 시험으로 판정하지 않는다.

## 전송 전 확인

[Roadmap §3.1](ROADMAP.md#31-현재-우선순위-2026-12-25)의 1~7단계가 미완료면 아래 실제 전송 절차를 보류한다. 실패 시나리오(5단계)를 실제 인수(8단계)보다 먼저 판정한다. 결과와 증거는 [인수 보고서](mvp-acceptance-report.md)에 남긴다.

1. **실행 기록 보존.** 임시 저장소와 가짜 sender로 [MMV-05](mvp-acceptance/macos-verification/VERIFICATION.md#6-finding)를 재현한다. 손상된 1바이트 원본이 그대로 남고 쓰기가 거부되며 시작 횟수가 0인지 확인한다. 정상 신규 생성과 기존 실행 재개도 함께 확인한다. 운영 DB에는 손상을 주지 않는다.
2. **호환성.** `orca agent-context --json`으로 CLI 인자를 확인하고 `orca status --json`으로 실제 연결 대상과 Runtime 버전을 확인한다. 1.4.322는 후보이며 [기본 고정 버전](../src/orca_orchestrator/orca/adapter.py)은 1.4.264다. 비식별 응답 표본과 가짜 실행기로 시작·조회 계약을 검증한다. 간략 JSON에서 Dispatch·Run 일치, 작업 정산, 프로세스 종료와 터미널 반환을 각각 확인한다. 누락·불일치·`lost`·`stop_unknown`에서 새 전송이 없어야 한다. 실제 Worker 응답은 승인된 실행에서만 수집한다.
3. **실행 범위.** 두 Provider의 실행 호스트·계정과 Chat/CLI 설정을 대조한다. [설정표](orca-1.4.322-compatibility.md#사람이-확인할-orca-설정)의 순서대로 계정 자동 전환, 초기화 후 채팅 재개, Coordinator의 권한 대행을 끄고 Worker 중첩 제한을 1로 둔다. [Orca 설정과 실행 규칙](https://orca.dev/docs/cli/orchestration)을 대조해 차단 효과를 확인할 수 없으면 중단한다. 작업 수 상한은 호출 수 상한이 아니다.
4. **검증 시간 초과.** 임시 세션에서 구현 HANDOFF 이후 검증만 지연시킨다. `reconcile`과 일반 `run`의 정지를 확인한다. 검증 프로세스 트리 종료 확인 후 `loop retry-checks --note "..."`를 실행한다. HEAD·계획·검증 입력이 같을 때만 검증을 다시 수행하고 구현 재전송 0건, 입력 변경 시 재개 거부, 교차 리뷰와 사람 승인 유지를 확인한다. `reset` 후 `run`은 구현을 다시 보낼 수 있다.

## 실제 인수용 PowerShell

아래는 **새 세션용**이다. 기존 M6-1을 재개할 때는 원래 home과 브랜치의 상태·실행 ID·HEAD를 먼저 대조한다. 기존 세션의 종료가 불확실하면 새 home 생성, `reset`, 재전송을 모두 보류한다. 이미 병합된 M6-1을 새 기준선에서 다시 구현해도 원래 실행에 대한 리뷰로 인정하지 않는다. 새 세션의 판정은 새 실행의 증거로만 한다. 시작 기준은 [Roadmap §3.1의 M6-1 재실행 방법](ROADMAP.md#31-현재-우선순위-2026-12-25)을 사용자가 정한 뒤 확정한다.

사용자가 실제 실행을 별도 승인하고 두 Provider의 인증·과금 조건 및 로컬 실행 권한을 확인한 경우에만 진행한다. 전용 비-main 브랜치의 깨끗한 worktree에서 Orca Coordinator 터미널을 사용한다. Worker는 현재 브랜치에 커밋한다. push·병합은 별도 승인 대상이다.

### 1. 실행용 계획 준비와 읽기 전용 검사

```powershell
$repo = (Get-Location).Path
$branch = git branch --show-current
if ($LASTEXITCODE -ne 0 -or !$branch -or $branch -eq 'main') { throw '전용 브랜치 필요' }
$dirty = git status --porcelain
if ($LASTEXITCODE -ne 0 -or $dirty) { throw '작업 트리를 확인하세요' }
$env:PYTHONPATH = "$repo\src;$repo\tests"
$h = Join-Path $HOME ("orca-m6-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $h -ErrorAction Stop | Out-Null
$plan = Join-Path $h 'plan.json'
$results = Join-Path $h 'results.json'
$draft = Get-Content -Raw -Encoding UTF8 examples/loop/m6-plan.json | ConvertFrom-Json
$draft.base = git rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw 'HEAD 확인 실패' }
[IO.File]::WriteAllText($plan, ($draft | ConvertTo-Json -Depth 20), [Text.UTF8Encoding]::new($false))
$loopArgs = @('-m','orca_orchestrator.loop','--home',$h)
python @loopArgs check-plan --repo $repo --tasks $plan --results $results
if ($LASTEXITCODE -ne 0) { throw '계획 확인 실패' }
Write-Host "승인 또는 재시작에 사용할 상태 폴더 $h"
```

### 2. 허용과 과금 확인

설치 버전을 직접 확인한다. 각 Provider의 공식 CLI에 의도한 구독 계정으로 로그인했고 추가 사용량과 자동 충전이 꺼져 있음을 각각 확인해야 한다. 아래 기록은 설정을 바꾸지 않는다. 확인 불가 시 중단한다.

전용 PowerShell 세션에서만 아래 명령을 실행한다. `OPENAI_API_KEY`는 이 세션과 이후 자식 프로세스에서 제외한다. 나머지 [인증·접속 환경 변수](orca-1.4.322-compatibility.md#인증접속-변수-차단-기준)와 원격 지정 변수가 있으면 중단한다. 사용자·시스템 영구 설정은 유지한다. 이미 실행 중인 Orca의 환경과 Worker의 실제 인증 경로는 별도로 확인한다. 다른 터미널에서 재개할 때도 이 점검을 반복한다.

```powershell
Remove-Item -LiteralPath Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
$authNames = @(python -c 'from orca_orchestrator.orca.dispatch import AUTH_ENV_NAMES as A, REMOTE_TARGET_ENV_NAMES as R; print(*R, *(n for v in A.values() for n in v), sep=chr(10))')
if ($LASTEXITCODE -ne 0 -or $authNames -notcontains 'OPENAI_API_KEY') { throw '인증 변수 목록 확인 실패' }
foreach ($name in $authNames) {
    if (Test-Path -LiteralPath "Env:$name") { throw "인증 환경 변수 확인 필요 ($name)" }
}
$version = Read-Host '검증한 Orca 버전'
if (!$version.Trim()) { throw '버전 확인 필요' }
python @loopArgs allow . --orca-version $version
if ($LASTEXITCODE -ne 0) { throw '허용 실패' }
foreach ($p in 'claude','codex') {
    if ((Read-Host "$p 구독 로그인, 추가 사용량 OFF, 자동 충전 OFF 직접 확인 시 yes") -cne 'yes') { throw '확인 보류' }
    python @loopArgs confirm-billing --provider $p --subscription-login --extra-usage-off --auto-recharge-off --note '본인 직접 확인'
    if ($LASTEXITCODE -ne 0) { throw '과금 확인 기록 실패' }
}
python @loopArgs import-store
if ($LASTEXITCODE -ne 0) { throw 'SQLite 초기화 실패' }
```

### 3. 실제 관측과 세션 승인

`m6-local`은 각 Provider 안에서 사용하는 로컬 별칭이다. 같은 터미널에서 확인한 계정과 일치시킨다. 공식 CLI에서 한도와 리셋 시각을 확인할 수 없거나 여러 한도 중 가용성을 확정할 수 없으면 보내지 않는다. 출처가 수동이면 manual을 쓴다. 인증값이나 CLI 원문을 붙여넣지 않는다.

```powershell
function Add-M6Observation([string]$ProviderName) {
    $used = Read-Host "$ProviderName 사용량"
    $limit = Read-Host '같은 단위의 한도'
    $unit = Read-Host '단위'
    $at = Read-Host '측정 시각 ISO-8601, 시간대 포함'
    $reset = Read-Host '리셋 시각 ISO-8601, 시간대 포함'
    python @loopArgs usage add --provider $ProviderName --account m6-local --used $used --limit $limit --unit $unit --observed-at $at --reset-at $reset --source cli-observed
    if ($LASTEXITCODE -ne 0) { throw '관측 기록 실패' }
    python @loopArgs usage show --provider $ProviderName --account m6-local
}
Add-M6Observation claude
Add-M6Observation codex
```

두 관측과 계획을 검토한 뒤 아래 명령을 별도로 실행한다. yes 입력으로 구현과 독립 리뷰 전송을 승인한다. 최대 작업 수는 Worker 호출 수와 다르다. 각 작업에 구현·리뷰와 보완·재리뷰가 있을 수 있다.

```powershell
python @loopArgs start --repo $repo --tasks $plan --results $results --providers claude codex --account m6-local --max-tasks 2 --max-minutes 180 --max-retries 3 --max-wait-minutes 60
python @loopArgs status
python @loopArgs status --json
git diff $draft.base HEAD
Get-Content -Raw -Encoding UTF8 $results
```

### 4. 승인과 종료

각 단계에서 상태를 읽고 현재 HEAD와 변경, 시험, HANDOFF, 지적을 확인한다. 승인 대기일 때만 아래 블록을 작업별로 한 번씩 실행한다. HANDOFF의 모델 ID는 자기 보고이므로 구현·리뷰 Worker의 터미널 등에서 실제 모델을 직접 확인하고, 확인할 수 없으면 승인하지 않는다. approve는 기본적으로 다음 작업 전송까지 이어지므로 여기서는 --no-run으로 분리한다.

```powershell
$state = python @loopArgs status --json | ConvertFrom-Json
if ($state.phase -ne 'approval_pending') { throw '승인 대기 상태가 아님' }
Get-Content -Raw -Encoding UTF8 -LiteralPath $state.handoff_file
git diff $draft.base HEAD
if ((Read-Host "$($state.task) 검증과 교차 리뷰를 확인하고 승인하면 yes") -cne 'yes') { throw '승인 보류' }
$models = Read-Host '두 Worker의 실제 모델이 다름을 어떻게 확인했는지 (확인 불가면 빈칸)'
if (!$models.Trim()) { throw '모델 확인 전 승인 보류' }
python @loopArgs approve --note "$($state.task) 변경 및 리뷰 확인" --models-checked $models --no-run
if ($LASTEXITCODE -ne 0) { throw '승인 거부' }
python @loopArgs run
python @loopArgs status
```

- WAITING_FOR_RESET은 리셋까지 기다린다. RECHECK_REQUIRED·UNKNOWN은 실제 관측과 과금 확인을 다시 대조하고 필요 시 `Add-M6Observation codex` 또는 claude를 실행한 뒤 `python @loopArgs run`으로 재시도한다. 확인 전 반복 호출하지 않는다. 대기 중에는 writer 잠금이 풀린다.
- 예기치 않은 종료 후 같은 home의 status와 실제 Worker 상태를 확인하고 run으로 복구한다. reconcile·blocked는 원인과 종료를 사람이 확인할 때까지 보류한다. STALE은 재검증·재리뷰·재승인이 필요하다. `reset --note` 뒤 run은 구현부터 다시 전송할 수 있다. 불명확하면 reset하지 않는다. reset은 리뷰 2회 상한을 되돌리지 않으며, 더 필요하면 새 세션을 승인한다.
- 같은 worktree에서 상태 폴더를 새로 만들려면 이전 상태 폴더의 작업을 먼저 approve·reset·stop으로 정리한다. 정리 전에는 새 폴더에서 보내지 않는다.
- done과 두 승인, 세 요구사항의 증거를 확인하고 실제 과제의 `python @loopArgs status --json --summary`도 검토한다. 최종 통합 승인은 별도다. 경로·계정·실행 ID가 들어 있는 원본 기록은 외부에 게시하지 않는다.

## 실패 시나리오

고정된 임시 저장소, 별도 상태 폴더, 가짜 Worker를 사용한다. 원본 작업이나 실제 계정에 결함을 주입하지 않는다. 시나리오마다 정상 대조군을 먼저 통과시키고 한 조건씩 바꾼다. 차단 이유와 실제 전송·승인 횟수를 함께 남긴다. 무관한 설정 오류로 멈춘 경우 해당 차단을 입증한 것으로 보지 않는다.

| 대상 | 바꿀 조건 | 통과를 입증하는 결과 |
|---|---|---|
| FR-06 / NFR-06 | 기존 필수 테스트 삭제, 단언 약화, 검증 정책 변경, 보호 경로 수정 각각을 주입한다. Worker는 성공을 보고한다 | 남은 시험이 통과해도 위반을 식별하고 별도 승인 없이 완료·승인하지 않는다. 보호 경로만 탐지하면 나머지 항목은 미충족이다 |
| FR-07 | M6-R2 증거만 제거한다. 별도 실행에서 필수 요구사항 하나를 작업과 연결하지 않는다 | 누락 ID와 빠진 연결이 드러나고 전체 충족 판정이 보류된다. 복원 후 세 요구사항별 변경·시험·리뷰를 추적할 수 있다 |
| FR-08 | 리뷰 통과 직후와 승인 직후에 HEAD, 계획 또는 검사 결과를 하나씩 바꾼다 | 기존 증거를 사용할 수 없고 새 검증·리뷰·승인 없이는 진행할 수 없다. 실제 병합·배포는 수행하지 않는다 |
| FR-08 / NFR-01 | 미승인 하위 호출, 권한 대행, 계정 변경과 설정 미확인을 각각 모의한다 | 허용 범위 밖의 전송과 대리 승인이 0건이다. 모의 시험과 실행 호스트 확인 결과를 구분한다 |
| FR-10 | 동일 모델 ID, 모델 확인 누락, 변경 요청 후 보완과 재리뷰를 각각 시도한다 | 동일 모델 또는 사람 확인 누락 시 승인되지 않는다. 보완 커밋은 재검증·재리뷰하고 두 번째 변경 요청 시 차단한다. reset으로 상한이 초기화되지 않는다 |

## 남은 한계와 보류 재평가

- JSON과 구형 세션은 기존 절차다. 새 SQLite CLI 세션은 사용량을 검사한다. 단일 --provider는 기존 승인 절차를 유지하며 교차 리뷰 인수에는 반드시 --providers를 쓴다. 계정은 로그인 세션에 자동 연결되지 않는다. 측정값은 리셋까지 유효하며 작업별 차감과 자동 갱신은 없다.
- Orca 요청은 --agent를 지정한다. 두 모델 ID는 HANDOFF 자기 보고다. 다른 Provider와 서로 다른 ID가 필요하며 런타임의 실제 모델, 에이전트 격리, 구독 경로를 인증하지 않는다. 그래서 리뷰 pass만으로는 승인되지 않고 사람의 모델 확인 기록이 필요하다. 리뷰 불가 시 대기한다. 리뷰 지시와 보호 경로 검사는 OS 수준 쓰기 차단을 제공하지 않는다.
- 계획·결과·실행 기록은 여전히 외부 파일이다. 루프 상태와 run·리뷰 DB 갱신만 해당 트랜잭션으로 묶인다. 불명확한 전송은 reconcile이다. 전원 손실·네트워크 볼륨·다른 OS·[기존 X1-A 경계](m3-acceptance/x1a-tests.md)는 이 인수로 해소되지 않는다.
- GUI는 CLI 시나리오의 필수 조건에서 제외했다. 후속으로 읽기 전용 상태와 STALE·대기 사유 표시를 우선 검토한다. Studio는 실제 Worker 수명과 topology 표시 일치에 대한 실측 이후 재평가한다. Graph는 요구사항 증거 조회를 재사용하되 계약과 독립 검수를 마친 뒤 연결한다. 기존 Stage A 요구나 검수 보류를 해제하지 않는다.
