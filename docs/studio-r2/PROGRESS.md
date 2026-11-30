# R2 진행 기록

- 현재 branch: `fix/studio-r2` (별도 Worktree, 기준 `47f2dbc`)
- 마지막 완료 commit: `462d37c`(WP A) → 이 문서를 포함한 커밋(WP B)
- 완료 Finding(실행자 기준): N01, N02, N03, N04, N05, N09
- 미해결 Finding: N06(반쪽 scope 거부만 들어감), N07, N08, N10(규칙만 들어감), N11(스키마 이름만 `@2`), N12, N13
- 현재 실패하는 테스트: 없음 (집중 묶음 기준)
- 다음 실행 명령: `python -m unittest discover -s tests -p "test_studio_r2_c.py"`
- 다음 작업: Work Package C RED 테스트 → 관측 순서·범위·연결
- 알려진 Blocker: 이전 독립 검수 원문과 다른 컴퓨터의 작업에 접근할 수 없음

## 시작 시점 확인 (2026-11-30)

- 원격: `main a5a85cc`, `phase-2.7-living-workspace 47f2dbc`, `console-readability b6e5c53`. `fix/studio-r2`는 없었음.
- 로컬 `phase-2.7-living-workspace`는 `4990cdd`(원격보다 3커밋 뒤), 변경 없음(미추적 파일 1개). 건드리지 않음.
- Worktree: 원래 checkout, 검수자 detached Worktree `47f2dbc`. 둘 다 건드리지 않음.
- `4990cdd..47f2dbc`: README 2개, 체크리스트, 이미지 3개만 변경. `src`·`tests` 동일.
