# Phase 2.7 → main 병합 체크리스트

`phase-2.7-living-workspace`를 `main`에 병합할 때 문서 쪽에서 확인할 항목이다.

- **이 문서가 하지 않는 일:** 병합 승인. 병합 시점과 Phase 2.7-R Gate 판정은 사용자와 독립 검수가 정한다.
- **작성 기준 (2026-11-29):**
  - `main` = `d03c5c3`. README 개편 커밋이며, 이 문서는 그 위의 후속 문서 커밋에서 추가했다.
  - `origin/phase-2.7-living-workspace` = `e2ba93a`
  - 두 브랜치의 merge-base = `242a7a6`

## 0. 병합 전제

- [ ] Phase 2.7-R 독립 재검수가 통과했는지 기록으로 확인했다.
  - 근거: 개발 브랜치의 `docs/ORCA_STUDIO_PHASE_2_7_R.md` 판정과 독립 검수 원문(또는 그 요약).
  - 실행자 자체 테스트 통과만으로 `BLOCKED`를 풀지 않는다.
- [ ] 사용자가 병합을 승인했다.
- [ ] 병합은 일반 merge 또는 PR로 한다.
  - Force push, history rewrite, `reset`, 다른 작업자의 미커밋 변경 stash는 하지 않는다.

## 1. README 구조

`main`의 README는 2026-11-29에 둘로 나뉘었다.

| 파일 | 역할 |
| --- | --- |
| `README.md` | 영문 제품 소개. `main`에 실제로 있는 기능만 구현됨으로 표시한다. |
| `README.ko.md` | 한국어 제품 소개와 상세 사용법. 이전 `README.md` 내용 그대로다. |

개발 브랜치는 아직 한국어 `README.md`에 절을 덧붙인 상태다. merge-base 대비 +45줄이며 덧붙인 내용은 다음과 같다.

- `## Orca Studio 디자인 검토` 아래 문단 두 개 (체크포인트, Living Workspace 방향)
- `### Workspace Topology (읽기 전용)`
- `### Topology Preview (픽셀 사무실 미리보기)`

병합할 때 `README.md`가 충돌한다. 다음 순서로 해결한다.

- [ ] `README.md`는 `main`의 영문 구조를 유지한다. 개발 브랜치 쪽 한국어 내용으로 덮어쓰지 않는다.
- [ ] 위의 한국어 절을 `README.ko.md`의 `## Orca Studio 디자인 검토` 아래로 옮긴다. 문장과 명령은 병합 시점의 구현에 맞춰 다시 확인한다.
- [ ] 영문 `README.md`를 병합 결과에 맞게 고친다.
  - `### On the development branch`와 `### Development branch preview`(`git switch` 명령 포함)를 `main` 기능 설명으로 옮기거나 지운다.
  - `https://github.com/.../blob/phase-2.7-living-workspace/...` 절대 링크를 저장소 기준 상대 경로로 바꾼다. 대상은 Orca Studio 절, Development branch preview, Documentation 표다.
  - Development status 표의 `Branch` 열과 상태 값을 다시 판정한다.
    - Workspace topology, Living Workspace preview, Session lifecycle reliability 행이 대상이다.
    - 독립 검수 결과가 없으면 `Blocked`나 `Experimental`을 유지한다.
  - Roadmap의 Phase 2.7-R과 재검수 항목을 실제 진행 상태로 갱신한다.

## 2. 한국어 제목을 가리키는 링크

병합 후 `README.md`는 영문이므로 한국어 제목 앵커가 없다. 아래 링크를 `README.ko.md`로 바꾼다.

| 파일 (개발 브랜치) | 현재 링크 | 바꿀 링크 |
| --- | --- | --- |
| `docs/ORCA_STUDIO_PHASE_2_7_HANDOFF.md` §1 (Integration Recovery 목록) | `../README.md#worker-상태와-복구` | `../README.ko.md#worker-상태와-복구` |
| `docs/ORCA_STUDIO_PHASE_2_7_HANDOFF.md` §8 3번 | `[README](../README.md)` (실행·과금·승인 경계 대조용) | `[README.ko.md](../README.ko.md)` |

- [ ] 병합 직전에 아래 명령으로 새 링크가 생겼는지 다시 찾는다.

  ```bash
  git grep -n -E 'README\.md#' -- docs design src
  git grep -n -E '\(\.\./README\.md\)|\(README\.md\)' -- docs design
  ```

- [ ] `README.ko.md` 안의 `#...` 앵커가 옮긴 절의 제목과 맞는지 확인한다.

## 3. README와 구현 상태 재대조

- [ ] 영문·한국어 README의 명령을 병합 결과에서 직접 실행해 본다.
  - `--help` 출력과 실제 옵션을 대조한다.
  - 개발 브랜치에서 바뀐 옵션도 반영한다. 예: raw 응답 저장(`--save-raw`) 동작.
- [ ] DEMO 명령은 실행해서 확인한다. Live 명령은 사용자가 승인한 읽기 전용 조회일 때만 실행한다.
  - 실행하지 않았으면 "확인하지 않음"으로 적는다.
- [ ] 전체 테스트를 실행한다: `PYTHONPATH=src:tests python -m unittest discover -s tests`
  - 결과 수치는 실행 환경과 날짜를 같이 적는다.
  - 인계 문서의 수치를 현재 결과처럼 옮기지 않는다.
- [ ] 문서 검사를 실행한다.
  - 상대 링크·앵커·이미지 경로 확인
  - Mermaid 다이어그램 파싱
  - `git diff --check`

## 4. 독립 검수 결과 반영

- [ ] README의 Phase 2.7-R 표기를 독립 검수 기록과 같게 맞춘다.
  - `BLOCKED`, 조건부 통과, 통과 중 하나로 적는다.
  - 근거 문서를 링크한다.
- [ ] 미해결 Finding이 남으면 Limitations에 사용자 영향 기준으로 짧게 적는다.
- [ ] 검수 원문에 민감 정보가 있으면 README에서 링크하지 않는다.

## 5. 스크린샷: Demo와 Live 구분

현재 README 이미지는 모두 데모 모드에서 캡처했다.

| 파일 | 출처 |
| --- | --- |
| `docs/images/pixel-yard-demo.png` | `main`, `--demo --demo-results worker` |
| `docs/images/console-demo.png` | `main`, `--demo --demo-results failed --console` |
| `docs/images/topology-preview-demo.png` | 개발 브랜치 `3d59272`, 합성 DEMO 장면 `four-sessions` |

- [ ] 병합 후 Preview 화면이 바뀌었으면 DEMO로 다시 캡처하고 캡션의 커밋을 갱신한다.
- [ ] Live 스크린샷은 사용자 승인 뒤에만 넣는다. 다음 내용이 보이지 않아야 한다.
  - 로컬 경로, 터미널 제목·출력, 세션·패널 ID, 계정 정보
- [ ] 캡션에는 `Live`, `Recorded`, `Demo` 중 하나를 명시한다. Demo·Recorded 화면을 Live 증거처럼 설명하지 않는다.

## 6. 콘셉트 아트

- [ ] 제품 소개(README)에는 사용자가 승인한 Concept Art만 넣는다.
  - 2026-11-29 기준 승인된 후보는 없다. Concept C v3를 제작하고 승인받는 것이 다음 단계다.
- [ ] 승인 전 후보는 링크만 걸고 "candidate, not approved"로 표시한다.
- [ ] 넣을 때 출처를 함께 적는다.
  - 생성 도구, 날짜, 프롬프트 보존 여부
  - AI 생성 표시(C2PA 등) 유지 여부
  - 제3자 참고 이미지 포함 여부

## 7. 개인정보 점검

- [ ] 병합 결과에서 특정 컴퓨터 경로와 개인 식별자를 다시 찾는다.

  ```bash
  git grep -n -I -E '[A-Za-z]:[\\/]+Users[\\/]|/Users/[A-Za-z]|/home/[a-z]|/private/(tmp|var)|@gmail' -- .
  ```

  - 기존 픽스처와 테스트의 `C:\Users\example`, `/Users/someone`, `sk-ant-secret`은 의도한 가짜 값이다.
- [ ] 개발 브랜치 `docs/ORCA_STUDIO_PHASE_2_7_HANDOFF.md` §9의 Orca 준비 worktree 경로가 일반화됐는지 확인한다.
  - 2026-11-29 기준 사용자명이 든 Windows 절대 경로였다.
  - `<ORCA_WORKSPACE_ROOT>/.orca-preparing/…` 형태로 바꾸도록 브랜치 담당 에이전트에게 전달했다.
- [ ] 같은 경로는 커밋 `3d59272`의 이력에 남아 있다. 이력 재작성과 force push는 하지 않기로 했으므로 이 사실만 기록한다.
