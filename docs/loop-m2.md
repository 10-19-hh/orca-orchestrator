# M2를 루프로 돌리기 (Claude + Codex 병렬)

`docs/loop-m1.md`의 루프를 worktree 두 개에서 하나씩 띄운다. 계획 파일은 둘로 나눴고 바꾸는 파일이 겹치지 않는다.

| Worker | worktree · 브랜치 | 계획 | 작업 |
|---|---|---|---|
| Claude | 루트 `C:\Users\lee\orca-orchestrator` · `loop/m2-1` (main + `feature/plan-bootstrap` `d46479a` 병합) | [`m2-claude-plan.json`](../examples/loop/m2-claude-plan.json) | M2-1-1 Plan Bootstrap 초안을 루프 입력으로 바로 쓰기 (MVP_PLAN M2-1, W4 표적 재인수) |
| Codex | `C:\Users\lee\orca-m2-codex` · `loop/m2-codex` (main) | [`m2-codex-plan.json`](../examples/loop/m2-codex-plan.json) | M2-C-1 `loop check-plan` (읽기 전용, 첫 실사용이라 작고 위험 낮은 작업) |

- Plan Bootstrap 병합본(main `34024ef` + `d46479a`)은 충돌 없이 합쳐지고, Linux에서 단위 테스트 647개 통과(62 스킵)를 미리 확인했다.
  Windows 결과는 Claude 루프의 `unit-tests`가 기록한다.
- 상태 폴더(`--home`), 계획·결과 파일은 루프마다 따로 둔다. `allow`·`confirm-billing`도 각 상태 폴더에 따로 기록한다.
- 활성 worktree는 루트 포함 3개 이하 (MVP_PLAN 운영 규칙 5). 시작 전에 `git worktree list`로 확인한다.
- M2-2(D6 Multi-Check, `6173b243` 로컬 전용)와 M2-3(X1-A 시험 목록)은 이 두 작업이 끝난 뒤 다음 계획으로 넣는다.

## 순서

1. 공통 준비 (루트 터미널): main 최신화, 계획 파일 복사, Codex worktree 만들기
2. 루트 Orca 터미널: `loop/m2-1` 브랜치 만들고 Plan Bootstrap 병합 → Claude 루프 시작
3. Codex worktree의 Orca 터미널: Codex 루프 시작
4. 각 루프가 `approval_pending`에서 멈추면 변경을 보고 `approve`

### 1. 공통 준비 (루트 터미널, 한 번)

```powershell
cd C:\Users\lee\orca-orchestrator
git switch main
git pull
git status --short          # 비어 있어야 함
git worktree list           # 루트 포함 3개 이하인지 확인 (새로 하나 추가됨)
mkdir C:\Users\lee\orca-loop\m2 -Force
copy examples\loop\m2-claude-plan.json C:\Users\lee\orca-loop\m2\claude-plan.json
copy examples\loop\m2-codex-plan.json  C:\Users\lee\orca-loop\m2\codex-plan.json
git worktree add C:\Users\lee\orca-m2-codex -b loop/m2-codex main
```

그다음 Orca에서 `C:\Users\lee\orca-m2-codex`를 worktree로 열어 둔다(3단계에서 그 터미널을 쓴다).

### 2. Claude 루프 (루트 worktree의 Orca 터미널)

```powershell
cd C:\Users\lee\orca-orchestrator
git switch -c loop/m2-1 main
git merge --no-ff d46479a7 -m "Merge feature/plan-bootstrap (d46479a) for M2-1"
# "not something we can merge"가 나오면 아래 두 줄로 대신한다
# git fetch https://github.com/10-19-hh/orca-orchestrator-dev.git feature/plan-bootstrap
# git merge --no-ff FETCH_HEAD -m "Merge feature/plan-bootstrap (d46479a) for M2-1"
git status --short          # 비어 있어야 함

$h = "C:\Users\lee\orca-loop\m2\claude-home"
python -m orca_orchestrator.loop --home $h allow . --orca-version 1.4.283
python -m orca_orchestrator.loop --home $h confirm-billing --provider claude `
    --subscription-login --extra-usage-off --auto-recharge-off --note "claude.ai 설정에서 확인"
python -m orca_orchestrator.loop --home $h start --tasks C:\Users\lee\orca-loop\m2\claude-plan.json `
    --results C:\Users\lee\orca-loop\m2\claude-results.json --max-tasks 1 --max-minutes 120
```

### 3. Codex 루프 (`orca-m2-codex` worktree의 Orca 터미널)

`confirm-billing`은 직접 확인한 뒤에만 실행한다: Codex CLI가 ChatGPT 구독 계정으로 로그인돼 있고
(`codex login status`), 추가 크레딧 사용·자동 충전이 꺼져 있을 것.

```powershell
cd C:\Users\lee\orca-m2-codex
$env:PYTHONPATH = "$PWD\src"      # 루트에 설치된 코드 대신 이 worktree 코드를 쓴다
Remove-Item Env:OPENAI_API_KEY, Env:CODEX_API_KEY -ErrorAction SilentlyContinue
git status --short                # 비어 있어야 함

$h = "C:\Users\lee\orca-loop\m2\codex-home"
python -m orca_orchestrator.loop --home $h allow . --orca-version 1.4.283
python -m orca_orchestrator.loop --home $h confirm-billing --provider codex `
    --subscription-login --extra-usage-off --auto-recharge-off --note "ChatGPT 설정에서 확인"
python -m orca_orchestrator.loop --home $h start --provider codex --tasks C:\Users\lee\orca-loop\m2\codex-plan.json `
    --results C:\Users\lee\orca-loop\m2\codex-results.json --max-tasks 1 --max-minutes 120
```

### 4. 승인

각 터미널에서 `approval_pending`이 나오면 `git log -1 --stat`으로 변경을 보고 승인한다
(`$h`는 그 터미널에서 정한 값).

```powershell
python -m orca_orchestrator.loop --home $h approve --note "확인함"
python -m orca_orchestrator.loop --home $h status
```

`blocked`·`reconcile`이면 `loop-m1.md`의 표대로 처리한다. 승인 후 `main` 통합은 따로 한다(루프는 병합·push 안 함).

## 2차: M2-2 · M2-3

1차(M2-1-1, M2-C-1)는 2026-12-14 main `1951e39`에 통합됐다(Windows 656개 통과, Codex 첫 실사용 중계 0회).

| Worker | worktree · 브랜치 | 계획 | 작업 |
|---|---|---|---|
| Claude | 루트 · `loop/m2-2` (main + `feature/d6-multi-check` `6173b24` 병합) | [`m2-2-claude-plan.json`](../examples/loop/m2-2-claude-plan.json) | M2-2-1 루프 세션에 D6 allowlist 검증 연결 (`loop start --checks`) |
| Codex | `C:\Users\lee\orca-m2-codex` · `loop/m2-3` (main) | [`m2-3-codex-plan.json`](../examples/loop/m2-3-codex-plan.json) | M2-3-1 X1-A 시험을 M3-3 수용 시험 목록으로 문서화 |

- D6 병합본(main `0492f3b` + `6173b24`)은 충돌 없이 합쳐지고 Linux에서 686개 통과(64 스킵)를 미리 확인했다.
- 1차와 같은 상태 폴더를 다시 쓰되 계획·결과 파일은 새 이름으로 둔다(`m2-2-*`, `m2-3-*`).
- 두 루프가 끝나기 전에는 main을 바꾸지 않는다. 계획의 `base`가 `main`이라 main이 먼저 바뀌면 보호 경로 검사가 달라진다.
