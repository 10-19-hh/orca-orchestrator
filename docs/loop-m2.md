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

명령은 이 문서를 연결한 PR 설명에 있다.
