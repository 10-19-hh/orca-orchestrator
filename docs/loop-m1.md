# 감독 모드 자동 루프 (MVP M1)

`python -m orca_orchestrator.loop`은 사람이 "끝났어"를 전달하지 않아도 작업 하나가
**지시 → 구현 → HANDOFF → 검증 → 승인 대기 또는 보완 1회**를 돌게 한다.
범위와 순서는 `docs/MVP_PLAN.md` M1(개정 2)을 따른다. 상태는 JSON 파일이며 SQLite는 쓰지 않는다(M3).
Provider는 Claude Code(기본)와 Codex(`start --provider codex`)다.

## 한 번만 하는 준비

### 1. 설치

`orca_orchestrator`를 import할 수 있어야 한다. 저장소 루트에서 한 번만 실행한다.

```powershell
cd C:\Users\lee\orca-orchestrator
git switch main
git pull
python -m pip install -e .
python -m orca_orchestrator.loop --help   # 도움말이 나오면 설치 완료
```

설치하지 않으면 `ModuleNotFoundError: No module named 'orca_orchestrator'`가 난다
(코드가 `src/` 아래에 있어서). 설치 대신 `$env:PYTHONPATH = "src"`를 써도 되지만 터미널마다 다시 해야 한다.

### 2. 작업할 브랜치

Worker는 지금 체크아웃된 브랜치에 커밋한다. `main`에서 바로 돌리지 말고 루프용 브랜치를 만든다.
작업 트리에 커밋하지 않은 변경이 있으면 루프가 보내지 않는다.

```powershell
git status --short           # 비어 있어야 함
git switch -c loop/m1-9
```

### 3. 허용과 과금 확인

대상 worktree의 **Orca 터미널 안에서** 실행한다(`worker-start --worktree current`와 Coordinator 바인딩이 필요).

```powershell
cd C:\Users\lee\orca-orchestrator
python -m orca_orchestrator.loop allow . --orca-version 1.4.283   # 설치된 Orca 버전
python -m orca_orchestrator.loop confirm-billing --provider claude `
    --subscription-login --extra-usage-off --auto-recharge-off --note "claude.ai 설정에서 확인"
```

- `allow`: 이 worktree를 전송 허용 목록에 넣는다. 설치된 Orca가 1.4.264가 아니면
  직접 확인한 버전을 `--orca-version 1.4.268`처럼 함께 넣는다.
- `confirm-billing`: 사람이 직접 확인한 세 가지(구독 로그인, 추가 사용량 꺼짐, 자동 충전 꺼짐)를
  시각과 함께 기록한다. 셋 중 하나라도 빠지면 기록하지 않는다. 도구가 과금을 관측하는 것은 아니다.

설정·확인·상태 파일은 worktree 밖의 `~/.orca-orchestrator/loop/`(또는 `ORCA_LOOP_HOME`, `--home`)에 있다.
Worker가 고치는 저장소 안에 두지 않기 위해서다.

## 작업 계획 파일 (plan.json)

루프는 `orca-orchestrator/task-plan@1` JSON을 읽는다. PRD를 읽어 자동으로 만들지는 않지만, 목표와 작업을 직접 넣으면
`init_plan`(Plan Bootstrap, M2-1)이 검증된 초안을 만든다. 초안은 그대로 루프 입력으로 쓸 수 있다.

계획과 결과 파일은 worktree **밖**에 두는 것을 권한다. 결과 파일은 없으면 루프가 만든다.
`init_plan`의 `--repo`는 계획을 저장할 폴더이고, `--output`은 그 폴더의 새 파일명만 받는다(덮어쓰기 불가).

```powershell
mkdir C:\Users\lee\orca-loop
python -m orca_orchestrator.init_plan --repo C:\Users\lee\orca-loop --output plan.json --base main `
    --goal "README 사용법 보강" --acceptance "README에 계획 초안 사용법이 있다" `
    --task T1 "README에 사용법 추가" --path T1 README.md --protected-path T1 src/
python -m orca_orchestrator.loop start --tasks C:\Users\lee\orca-loop\plan.json `
    --results C:\Users\lee\orca-loop\results.json --max-tasks 1 --max-minutes 120
```

- 로컬 검증 하나의 제한 시간은 기본 30분이다. 전체 시험이 더 오래 걸리면 `--check-timeout-minutes N`(1~1440)으로
  세션마다 정한다. `--checks` 목록의 검증은 목록에 적힌 `timeout`과 비교해 짧은 쪽을 쓴다. `verify`·`flow` 명령의
  `--timeout` 기본값(600초)은 그대로다.
- 작업이 여럿이면 `--task T2 "..." --depends-on T2 T1`처럼 선행 관계를 넣는다. 루프는 계획 순서에서 선행 작업이
  검증된 첫 작업을 보내므로 T1이 끝나기 전에는 T2를 보내지 않는다.
- 검증 조건은 기본 `unit-tests`이고 `--check T1 unit-tests "설명"`으로 설명만 바꿀 수 있다. 명령은 넣을 수 없다.
- 초안을 열어 검토·수정한 뒤 시작한다. 시작 전에 `python -m orca_orchestrator.flow --dry-run --repo . --tasks
  C:\Users\lee\orca-loop\plan.json --results C:\Users\lee\orca-loop\results.json`으로 첫 작업을 확인할 수 있다(파일을 만들지 않음).
- `tests/test_init_plan.py`의 `LoopInputTest`가 이 경로를 고정한다: 실제 CLI로 worktree 밖에 만든 초안을 루프가 쓰는
  `tasks.flow.inspect`로 읽으면 첫 작업은 준비(ready), 선행 작업이 있는 두 번째 작업은 대기이고 결과 파일은 생기지 않는다.

손으로 쓴 예시도 있다. 첫 실사용(M1-9)용 [`examples/loop/m1-9-plan.json`](../examples/loop/m1-9-plan.json):
작은 작업 하나(`loop status --json` 추가), 루프·게이트·Orca 어댑터와 `docs/`는 보호 경로.

```powershell
copy examples\loop\m1-9-plan.json C:\Users\lee\orca-loop\plan.json
```

직접 쓸 때 형식: `requirements`(id·title·acceptance), `tasks`(id·title·requirements·depends_on·paths·
protected_paths·checks). 검증 조건은 내장 `unit-tests`와, `start --checks`로 넘긴 목록에서 사람이 승인한 검증만 자동 실행된다. `base`는 변경·보호 경로를 비교할 기준
(보통 `main`)이다.

## 실행

```powershell
python -m orca_orchestrator.loop start --tasks C:\Users\lee\orca-loop\plan.json `
    --results C:\Users\lee\orca-loop\results.json --max-tasks 1 --max-minutes 120
```

`start`는 전송 조건을 먼저 모두 점검하고, 하나라도 빠지면 아무것도 보내지 않고 이유를 출력한다.
조건이 맞으면 세션 상한을 보여 주고 `yes` 입력을 받아야 시작한다. 그 뒤 루프는 다음을 스스로 한다.

1. 계획 순서에서 다음 작업을 고른다(선행 완료, 검증 미통과). 이전에 통과했지만 뒤의 커밋으로
   재확인이 필요해진 작업은 Worker 없이 로컬 검증만 다시 한다.
   루프가 보냈지만 사람이 승인하지 않은 작업은 검증을 통과했어도 끝난 것으로 보지 않는다.
   이전 세션이 보낸 작업도 같다([세션이 바뀔 때](#세션이-바뀔-때)).
2. 작업 계약으로 지시문을 만들어 `worker-start`로 보낸다. 지시문에는 요구사항·수락 기준·경로·보호 경로,
   금지 사항(push·merge·브랜치 변경·과금 설정), HANDOFF 파일 경로와 형식이 들어간다.
   보내기 **전에** 전송 의도를 상태 파일에 쓰고, 응답이 없거나 불분명하면 다시 보내지 않는다.
3. 새 `worker-start`의 `ready` 응답에 유효한 Dispatch ID와 Orca Run ID가 모두 있어야 한다.
   Run ID가 없거나 잘못된 경우에는 `reconcile`에서 기다린다. 나중에 조회한 Run ID로 누락된 값을 채우지 않는다.
   `.orca-loop/handoff/<작업>-<round_id>.json`(`worker-handoff@1`)과 `worker-show`를 15초마다 확인한다.
   HANDOFF가 유효하고 Orca가 Worker 종료(정산·프로세스 종료·터미널 반환)를 보고하면 검증으로 넘어간다.
4. 현재 HEAD가 HANDOFF의 `head_sha`와 같고 커밋하지 않은 변경이 없을 때만, 그 커밋에서 작업의
   검증 조건(`unit-tests`)을 실행하고 보호 경로 변경을 확인한다. HANDOFF의 자기 보고는 근거로 쓰지 않는다.
5. 통과하면 `approval_pending`에서 멈추고 알린다. 실패하거나 Worker가 `blocked`로 멈추면 실패 요약을 붙여
   **보완 지시를 한 번** 보낸다. 두 번째 실패는 `blocked`로 멈춘다.
   검증은 끝났지만 결과 저장이 거부된 경우는 실패로 세지 않으며 보완 지시도 보내지 않는다. 통과한 결과이고 검증 대상이
   그대로면 로컬 검증만 한 번 더 실행한다. 다시 거부되거나, 대상이 바뀌었거나, 통과하지 않은 결과였으면 `blocked`에서 기다린다.

## 추가 검증 명령 쓰기 (`start --checks`, M2-2)

내장 `unit-tests` 말고 저장소의 다른 검증(다른 테스트 묶음, 빌드, lint)을 루프가 돌리게 하려면 D6 검증 명령 목록
(`orca-orchestrator/check-allowlist@1`)을 만들고, **사람이 직접 승인한 뒤** 세션에 넘긴다. 명령은 계획 파일에 넣을 수 없고
목록에만 둔다. 목록과 승인 기록도 worktree 밖에 두기를 권한다.

1. 목록 작성: 예를 들어 `C:\Users\lee\orca-loop\checks.json`

   ```json
   {
     "schema": "orca-orchestrator/check-allowlist@1",
     "checks": [
       {"id": "compile", "label": "src 컴파일", "role": "local", "kind": "build", "parser": "exit_code",
        "argv": ["{python}", "-m", "compileall", "-q", "src"]}
     ]
   }
   ```

   계획의 작업 `checks`에는 `{"id": "compile", "description": "src 컴파일 통과"}`처럼 같은 ID를 넣는다(내장 `unit-tests`와 섞어 써도 된다).
2. 승인: 대화형 터미널에서 사람이 각 항목의 명령·폴더·범위를 보고 확인 코드를 직접 입력한다.

   ```powershell
   python -m orca_orchestrator.checks --checks C:\Users\lee\orca-loop\checks.json --repo .            # 보기만
   python -m orca_orchestrator.checks --checks C:\Users\lee\orca-loop\checks.json --repo . --approve compile
   ```

   승인 기록은 목록 옆 `checks.check-approval.json`(`check-approval@1`)에 남는다. 목록의 정의나 실행 파일이 바뀌면
   다시 승인해야 한다.
3. 세션 시작:

   ```powershell
   python -m orca_orchestrator.loop start --tasks C:\Users\lee\orca-loop\plan.json `
       --results C:\Users\lee\orca-loop\results.json --checks C:\Users\lee\orca-loop\checks.json --max-tasks 1
   ```

   - `--checks` 경로는 절대 경로로 세션(`loop-state.json`의 `session.checks`)에 기록되고 `loop status`에 보인다.
     목록 파일을 읽을 수 없거나 형식이 틀리면 `start`는 아무것도 바꾸지 않고 종료 코드 2로 끝난다.
   - 작업 선택, 검증, 재확인, `loop approve`는 매번 이 목록을 다시 읽고 같은 registry로 판단·실행한다.
   - 작업의 검증 조건 중 내장도 목록도 아닌 것이 있거나, 목록의 검증에 승인 기록이 없거나 정의·실행 파일이 승인 때와
     다르면 **Worker에 보내기 전에** `blocked`로 멈추고 이유를 남긴다(전송 0건, 보완 지시 전에도 같은 확인).
     사람이 `checks --approve`로 승인한 뒤 `loop reset --note "..."` → `loop run`.
   - 루프는 승인 기록을 만들거나 바꾸지 않는다. 전송 조건(아래 게이트)도 그대로다.
   - `--checks` 없이 시작한 세션은 이전과 같다(상태 파일에 `checks` 필드도 생기지 않음). 목록에만 있는 검증을 쓰는
     작업은 "자동 실행할 수 없는 검증 조건"으로 멈춘다.
   - `tests/test_loop_checks.py`가 이 동작을 고정한다.

## 사람이 개입하는 지점

| 단계 | 뜻 | 할 일 |
|---|---|---|
| `approval_pending` | 검증 통과, 또는 이전 세션의 작업에 승인이 필요함 | 변경을 보고 `loop approve --note "..."` (승인 후 다음 작업을 이어서 실행, `--no-run`이면 기록만). `--providers` 세션은 `--models-checked "..."`도 필요 |
| `blocked` | 두 번째 실패, `need-input`, HANDOFF 없음·형식 오류, 검증 결과 저장 거부, 전송 조건 미충족 | 원인을 고친 뒤 `loop reset --note "..."` → `loop run` |
| `reconcile` | 구현 완료 후 로컬 검증 시간 초과, 메시지에 `retry-checks` 표시 | 아래 절차로 검증 프로세스 종료를 확인한 뒤 검증만 다시 실행 |
| `reconcile` | 전송 응답 누락, Worker 종료 미확인 등 | Orca에서 실행을 대조하고 종료 확인 후에만 `loop reset --note "..."` 사용. 이후 `run`은 구현을 다시 보낼 수 있다 |
| `stopped` | 세션 상한 도달 또는 `loop stop` | 새 세션은 `loop start`. 승인하지 않은 작업이 있으면 새 세션이 먼저 묻는다 |
| `done` | 계획의 모든 작업 검증됨 | 기존 `review`로 최종 확인 후 `review --approve` |

`loop status`는 현재 단계, Dispatch, 최근 기록 10개를 보여 준다. 알림은 터미널(벨 포함)과
`notifications.log`에 남는다. 데스크톱 알림은 아직 없다.

### 구현을 다시 보내지 않고 검증 재개하기

구현 Worker의 종료와 완료 HANDOFF를 확인한 뒤 로컬 검증이 시간 초과되면 `run`은 계속 멈춰 있다.
`status`에서 작업과 시간 초과된 검증을 확인한다. 원래 worktree와 상태 폴더를 사용한다.
검증 프로세스와 모든 자식 프로세스가 끝났는지 직접 확인한다. 확인할 수 없으면 그대로 둔다.

```sh
python -m orca_orchestrator.loop retry-checks --note "검증 PID와 자식 프로세스의 종료를 확인한 근거를 입력"
```

- 유효한 세션에서 같은 구현 실행 ID, HANDOFF, 깨끗한 HEAD, 계획, 소스, 검증 정의·승인·입력을 대조한다.
  직전 검증 실행이 이미 해소됐거나 기록이 맞지 않으면 새 검증을 시작하지 않는다.
  시작할 때 Orca Run ID가 기록되지 않은 실행은 조회 결과만으로 종료를 확정하거나 검증을 재개할 수 없다.
  이 기능 도입 전의 시간 초과 기록이나 Worker 자체의 시간 초과에는 사용할 수 없다.
- 종료 확인과 새 로컬 실행 기록을 같은 잠금 안에서 저장한다. 해당 작업의 **모든 검증**을 기존 제한 시간으로 다시 실행한다.
  재차 시간 초과되면 새 종료 확인을 기다린다. 검증 실패 시 `blocked`에서 멈추며 보완 지시도 자동으로 보내지 않는다.
- 통과하면 단일 Provider는 `approval_pending`에서 기다린다. 교차 리뷰는 `review_ready`에서 멈추며
  별도의 `loop run`으로 독립 리뷰를 진행한다. 리뷰 통과 후에도 사람이 모델을 확인하고 승인해야 한다.
- `reset`은 현재 작업의 재개 정보를 지운다. 이후 `run`은 구현 지시를 다시 보낼 수 있다.

### 검증 도중 저장소가 바뀐 경우

첫 검증과 `retry-checks` 모두 각 검증 실행 전, 결과 파일을 교체하기 전, 검증 종료 뒤에
구현 HANDOFF와 HEAD, 작업 트리, 계획, 검증 입력을 다시 확인한다. 결과를 저장하기 전에 차이를 발견하면
해당 결과를 쓰지 않는다. 이미 기록된 개별 결과가 있어도 검증 대상이 바뀌면 승인이나 독립 리뷰로 넘어가지 않는다.
결과 파일 잠금은 외부 Git 명령을 막지 않으므로 검증과 승인 사이에 같은 worktree에서 다른 작업을 하지 않는다.

단일 Provider의 `approve`는 검증 때 저장한 `verified_target`과 현재 대상을 다시 대조한다.
파일 내용이 같은 새 커밋도 다른 대상으로 본다. 이전 버전에서 이미 승인 대기 중이던 기록에 이 값이 없다면
승인하지 않는다. 원본 기록을 보존하고 실행 ID와 작업 상태를 확인한다.

`reset`은 승인이 아니다. 승인이 거부된 작업을 `reset`한 뒤 `run`하면 같은 작업의 구현 지시를 다시 보내고,
승인하기 전에는 그 작업에 의존하는 작업을 보내지 않는다. 승인한 작업도 Worker에 다시 보내면 새 승인이 필요하다.

### 세션이 바뀔 때

`stop`, `reset`, 새 `start`는 승인이 아니다. 새 세션은 다음 작업을 고르기 전에 이전 세션의 작업을 먼저 정리한다.
이 과정에서 Worker는 보내지 않는다.

| 이전 세션이 남긴 것 | 단일 Provider | 교차 리뷰 (`--providers`) |
|---|---|---|
| 승인하지 않음, 검증 대상이 그대로 | 같은 대상으로 `approval_pending`. 검증도 다시 하지 않음 | 같은 후보와 리뷰 기록으로 `approval_pending`. `--models-checked` 필요 |
| 승인하지 않음, 커밋·계획·HANDOFF가 바뀜 | 이전 대상은 쓰지 않음. 필요하면 로컬 검증을 다시 하고 지금 코드로 승인을 물음 | 구현과 리뷰를 다시 보냄 |
| 승인함, 커밋·계획·검증 정의가 그대로 | 그대로 인정. 묻지 않음 | 그대로 인정. 묻지 않음 |
| 승인함, 그 뒤 바뀜 | 필요하면 로컬 검증을 다시 하고 해당 작업을 모아 한 번 묻음 | 구현과 리뷰를 다시 보냄 |
| 승인이나 승인 대기 뒤에 다른 상태 폴더가 같은 작업을 다시 보냄 (새 커밋이 없어도) | 이전 승인·대상은 쓰지 않음. 지금 코드로 승인을 물음 | `blocked`. 그 리뷰가 이 폴더에 없음. `reset` 후 `run`이면 구현과 리뷰를 다시 보냄 |
| Worker를 보낸 적 없는 통과 결과(사람이 직접 `verify`) | 이전처럼 승인 없이 인정 | 이전처럼 모든 작업을 보냄 |

- 그대로인지는 HEAD, 깨끗한 작업 트리, 계획 지문, 검증 목록에서 온 정의로 판단한다. 파일 내용이 같은 새 커밋도 바뀐 것으로 본다.
  승인한 작업 위에 다음 작업 하나가 승인 대기로 남아 있으면, 그 작업의 커밋 때문에 앞의 승인을 다시 묻지는 않는다.
- 커밋하지 않은 변경이 있으면 대조할 수 없으므로 `blocked`로 멈춘다. 승인하지 않은 작업의 보호 경로가 바뀐 경우도 같다.
- 바뀐 코드에서 재확인이 실패하면 `blocked`로 멈춘다. Worker는 사람이 `reset`한 뒤 `run`해야 다시 나간다.
- 승인하지 않은 작업을 다시 시키려면 새 세션이 물었을 때 `loop reset --note "..."` 후 `loop run`을 실행한다.
- `loop status`는 멈춘 세션에서 승인하지 않은 작업과 그 작업을 보낸 세션을 보여 준다. 승인 뒤에 다른 폴더가 다시 보낸 작업도 나온다.

**승인은 Worker 실행 하나에 대한 것이다.** 상태 폴더 두 개가 저장소·계획·결과 파일을 같이 쓰면 한쪽이 승인한 작업을 다른 쪽이 다시 보낼 수
있고, 새 커밋이 없으면 HEAD·계획·검증 정의는 그대로다. 그래서 승인할 때 알고 있던 Worker 실행 ID(`handoff@1`의 `attempt`)를 승인과 함께 저장하고,
작업을 고를 때, 보내기 직전, 승인할 때, `done`인 세션을 다시 `run`할 때 공유 기록과 대조한다. 다음 중 하나면 이전 승인을 쓰지 않는다.

1. 실행 기록에 승인할 때 모르던 Worker 실행이 있다. Orca에 전달되지 않은 것이 확인된 전송(`not_started`)은 세지 않고, 응답이 없거나
   시작 기록을 남기지 못한 전송은 센다.
2. worktree의 마지막 전송(`orca-loop/holder.json`)이 이 결과 파일에 대한 것인데 실행 기록에는 없다. 최신 기록이 빠졌다는 뜻이다.
3. 승인한 실행이 실행 기록에 없다. 그 뒤에 다른 실행이 있었는지 증명할 수 없다.

- ID가 있는지만 본다. 시각이나 파일 안의 순서는 쓰지 않는다. 같은 초에 두 번 실행되거나 순서가 바뀌어도 결과가 같다.
- 실행 기록이나 `holder.json`을 읽을 수 없으면 아무것도 보내지 않고 `blocked`로 멈추며, 승인도 받지 않는다. 파일을 복구하면 이전 승인을 다시 쓴다.
- 마지막 실행이 끝났는지 확인되지 않으면 승인을 묻지 않고 `reconcile`로 멈춘다.
- 한 번 승인하면 그때까지의 실행은 모두 아는 것이 된다. 새 실행이 없으면 다시 묻지 않는다. 다른 폴더의 승인은 읽지 않으므로 폴더마다 한 번 물을 수 있다.
- 실행 기록은 200개를 넘으면 오래된 것부터 지우지만, 작업별 마지막 Worker 실행과 전체에서 마지막 Worker 시도는 남긴다. 로컬 재확인만으로도 200개를
  넘을 수 있고, 승인한 실행이 지워지면 기록이 빠진 것과 구분할 수 없기 때문이다.

**저장 형식.** 상태 문서 `loop-state@1`에 선택 필드 `approvals`를 더했다. 작업별로 결과 파일, 보낸 세션, 승인 여부, 승인한 기준
(HEAD·계획·검증 정의), 승인 대기 중이던 대상, 그때 알고 있던 Worker 실행 ID(`runs`)를 담는다. 첫 Worker를 보내기 전에는 필드가 없다.

- 결과 파일(`verification-results@1`)은 통과 여부만 담고 사람의 `verify`도 같은 모양이라 출처와 승인을 구분할 수 없다. 그 공개 형식을 바꾸는
  대신 이미 승인을 저장하던 루프 상태에 더했다. 읽고 쓰는 곳은 계속 `loop/` 안이다([D11](DECISION_REGISTER.md)).
- JSON과 SQLite가 같은 문서를 저장하므로 DB 스키마 버전은 그대로이고 `import-store`·`export-store`로 옮겨도 남는다.
- 이 필드를 모르는 이전 버전은 상태 파일을 거부한다. 모르고 읽으면 승인하지 않은 작업을 끝난 것으로 보기 때문이다.
- 이 필드가 없는 기존 기록은 마지막 세션의 상태와, 결과 파일 옆 `handoff@1`의 Worker 전송 기록으로 판단한다. 승인 기록은 있지만 무엇을
  승인했는지 남아 있지 않으면 추정하지 않고 모아서 한 번 묻는다. 다른 상태 폴더에서 보낸 작업도 `handoff@1`로 찾아 묻는다.
  `runs`가 없는 승인도 같다. 진행 중이던 세션이면 업그레이드 뒤 첫 `loop run`이 묻는다. 교차 리뷰의 승인은 store에 남은 리뷰 run으로 확인한다.
- `holder.json`에는 결과 파일 경로(`results`)가 더해졌다. Git 폴더 안의 내부 파일이고 이전 버전은 모르는 필드를 읽지 않는다. 이 필드가 없는
  이전 기록은 대조에 쓰지 않는다. `handoff@1`의 형식은 그대로이고 바뀐 것은 200개를 넘을 때 남기는 기록뿐이다.

**한계.** 결과 파일만 다른 경로로 복사하거나, `handoff@1` 파일과 `holder.json`을 함께 지우고 상태 폴더도 바꾸면 Worker가 만든 결과인지 알 수
없다. 실행 기록에서 중간의 한 건만 지워지고 그 뒤에 다른 전송이 있었으면 빠진 것을 알 수 없다. 결과 파일이 다르면 같은 worktree라도 서로의 실행을
승인과 대조하지 않는다. 이때 새 커밋이 생기면 HEAD가 달라져 다시 묻는다.
같은 세션 안에서 승인한 뒤 코드가 바뀌면 이전처럼 로컬 재확인만 한다. `check-plan`과 루프 밖의 `flow` 명령은 검증 상태만 보며
루프의 승인 여부를 알지 못한다.

`tests/test_loop_session_approval.py`가 이 동작을, `tests/test_loop_shared_runs.py`가 상태 폴더 여러 개의 경우를 JSON과 SQLite에서 고정한다.

## 전송 조건 (감독 모드 게이트)

모두 충족해야 `worker-start`를 보낸다. 하나라도 없으면 전송 0건이다(`tests/test_loop.py` GateTest).

- `confirm-billing` 기록 (Claude), 허용 목록의 worktree 안에서 실행, 승인된 세션과 상한(작업 수·시간) 이내
- 기존 `DispatchGuard` 조건: Orca 터미널 바인딩, Runtime 연결, 확인한 Orca 버전, 이 프로세스에 Claude·Codex의
  [인증·접속 변수](orca-1.4.322-compatibility.md#인증접속-변수-차단-기준) 없음(보낼 Provider와 무관), 구독 인증만, 자동 재시도 없음, 사용량 대기 없음
- 첫 지시 전 작업 트리에 커밋하지 않은 변경 없음

항상 금지: API 키 전환, 추가 크레딧 구매, 승인 없는 병합·push·배포, 허용 목록 밖 전송.
감독 모드 밖(`preflight`, `WorkDispatcher`)에서는 게이트가 계속 닫혀 있다.

## 파일

| 파일 | 위치 | 내용 |
|---|---|---|
| `loop-state.json` (`loop-state@1`) | 상태 폴더 | 세션(`--checks`를 썼으면 목록의 절대 경로 포함), 단계, 작업, 시도 차수, round_id, Dispatch, 실패 요약, 세션이 바뀌어도 남는 승인 기록(`approvals`), 최근 이벤트 200개 |
| `loop.lock` | 상태 폴더 | 단일 writer 잠금 (프로세스가 끝나면 OS가 해제) |
| `config.json`, `confirmations.json` | 상태 폴더 | 허용 worktree·Orca 버전, 과금 확인 기록 |
| `<results>.handoff.json` (`handoff@1`) | 결과 파일 옆 | 기존 실행 기록. Worker 전송은 `dispatch:<id>`로, 검증은 `pid:<n>`으로 남는다 |
| `.orca-loop/handoff/*.json` (`worker-handoff@1`) | worktree | Worker가 남기는 보고. 커밋하지 않으며 `.gitignore`에 있다 |

## 두 번째 Worker (Codex)와 병렬 실행

```powershell
python -m orca_orchestrator.loop confirm-billing --provider codex --subscription-login --extra-usage-off --auto-recharge-off
python -m orca_orchestrator.loop start --provider codex --tasks ... --results ...
```

- Codex도 Claude와 같은 게이트를 지난다. 과금 확인은 Provider마다 따로 기록하고, 이 프로세스에
  Claude나 Codex의 인증·접속 변수가 하나라도 있으면 어느 Provider로도 보내지 않는다.
- 루프는 자기가 실행되는 worktree(`--worktree current`)에만 보낸다. 병렬로 돌리려면 **worktree마다 루프를 하나씩**,
  각자 다른 상태 폴더(`--home`)와 다른 계획·결과 파일로 띄운다. 예: 루트에서 Claude, 두 번째 worktree에서 Codex.
  상태 폴더가 다르면 `allow`·`confirm-billing`도 그 폴더에 각각 기록한다.
  한 worktree에서 끝내지 않은 작업이 있는 상태 폴더는 하나뿐이다. 다른 상태 폴더는 그 작업이 정리될 때까지 보내지 않는다(`docs/store.md`).
- 같은 계획·결과 파일을 두 루프가 함께 쓰는 것은 아직 지원하지 않는다(다른 루프가 보낸 작업을 만나면 `reconcile`로 멈춘다).
  작업 배분은 M4 스케줄러에서 다룬다.
- 활성 worktree는 루트 포함 3개 이하로 유지한다 (MVP_PLAN 운영 규칙 5).

## 첫 실사용 기록 (M1-9)

- 2026-12-14, Windows, Orca 1.4.283, Claude Worker, `examples/loop/m1-9-plan.json` (작업 M1-9-1 `loop status --json`).
- 결과: `worker-start` ready(terminal) → HANDOFF done → Worker 종료 확인 → `unit-tests` 625개 통과 → `approval_pending`
  (HEAD `b218a1a`). **사람의 프롬프트 중계 0회.** 사람 개입은 세션 승인(`yes`)과 최종 승인뿐.
- 첫 시도는 계획 파일 경로 오류로 `blocked`(전송 0건), `reset` 후 재시작.
- 여러 줄 `--spec`은 Windows에서 그대로 전달됐다. Codex Worker는 아직 실제로 돌려 보지 않았다(M1-9 기록 시점. Codex는 이후 M2 1차에서 처음 실제로 돌렸다 — [loop-m2](loop-m2.md)).

## 아직 확인하지 않은 것

- Codex Worker가 지시문대로 HANDOFF 파일을 쓰고 종료·터미널 반환까지 보고되는지 (Step 0 4-C 미실행). 2026-12-20 기록: M2 1차에서 Codex를 실제로 돌렸고(사람의 중계 0회) 그 결과가 `main` `1951e39d`에 통합됐다([loop-m2](loop-m2.md)). 종료·터미널 반환의 세부 관측은 이 문서에 없고, Step 0 4-C 판정은 그대로 보류다([Decision Register D9](DECISION_REGISTER.md#d9--supervised-loop-gate-decided-2026-12-20--integrated-in-main)).
- 보완 지시(2차)와 `reconcile` 경로의 실제 동작.
