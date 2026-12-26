# 감독 모드 M6 인수 보고서

**2026-12-26 기준 판정은 미완주다.** [PR #15 작성자 기록](https://github.com/10-19-hh/orca-orchestrator/pull/15)에 따르면 실제 Claude Worker가 M6-1을 구현했다. HANDOFF 수신과 강제 종료 후 동일 실행 복구를 확인했으나 검증이 600초를 넘어 `reconcile`에서 멈췄다. 실제 Codex 리뷰와 사람 승인 기록은 없다.

제품 기준선은 `baf6232e`(PR #28)다. 아래 기록은 기존 증거를 정리한 것으로, 실제 인수를 새로 실행한 결과는 없다. 남은 순서는 [Roadmap §3.1](ROADMAP.md#31-현재-우선순위-2026-12-25)을 따른다. [진행 기록](mvp-progress.md)과 [인수 절차](mvp-acceptance.md)를 함께 본다.

## 재개 전 확인

| 항목 | 확보한 근거 | 남은 확인 |
|---|---|---|
| 손상된 실행 기록 | [MMV-05](mvp-acceptance/macos-verification/VERIFICATION.md#6-finding)에서 macOS 가짜 Worker 시작 1건. [PR #20](https://github.com/10-19-hh/orca-orchestrator/pull/20) 작성자는 Linux·Python 3.13에서 `33d387c7`의 926건 중 손상 기록 2건과 IND-01 1건이 실패했다고 보고했다. [PR #22](https://github.com/10-19-hh/orca-orchestrator/pull/22)가 수정했고, 이후 Linux 전체 회귀에는 IND-01 1건만 실패로 남았다([호환성 문서 5절](orca-1.4.322-compatibility.md#5-테스트-결과)) | macOS 두 APFS 유형 재실행. Windows 전체 회귀 결과를 구분해 기록 |
| 실행 환경 | Windows Orca CLI 1.4.322의 도움말과 명령 스키마에서 시작·조회 인자를 확인. 응답 해석과 인증·접속 변수 차단은 PR #24·#25로 병합 | [호스트 확인](orca-1.4.322-compatibility.md#7-windows와-macos에서-필요한-실측)과 설정 확인 기록. Runtime과 응답 계약, 실제 실행 호스트·계정, 자동 전환·하위 Worker·권한 대행 차단 |
| 검증 시간 초과 | Windows `7d40a064` 별도 회귀 926건 중 863 통과·63 건너뜀, 559.9초. [PR #20](https://github.com/10-19-hh/orca-orchestrator/pull/20)의 30분 기본값과 세션 옵션, [PR #23](https://github.com/10-19-hh/orca-orchestrator/pull/23)의 검증만 재개하는 기능을 병합 | [PR #26](https://github.com/10-19-hh/orca-orchestrator/pull/26)의 P1 두 건 수정(수정 전 병합, `main`에서 재현). Windows의 루프 내 검증 정상 완료, 강제 시간 초과 후 구현 재전송 0건 |
| 검증 무결성 | [PR #27](https://github.com/10-19-hh/orca-orchestrator/pull/27)의 읽기 전용 엔진(병합, 루프 미연결). 독립 검수에서 `clean`으로 통과하는 우회 발견 | 보완과 재검수, 루프·승인 경로 연결, 실패 시나리오 |
| 완료·승인 판정 | `main`에서 [결함 L-1~L-4](ROADMAP.md#루프-완료승인-결함) 재현 | 수정과 회귀 시험 |
| 독립 검수 | Review r1 수정 `d5455982`. PR #26은 독립 검수에서 보완 요구. PR #25의 마지막 커밋 `4bf85319`에는 다른 Provider의 재확인 기록이 없음 | Review r1 수정분 재리뷰, M6-1 독립 검수, PR #26 재검수, PR #25 재확인 |

## 요구사항별 판정

| 요구사항 | 실제 M6에서 확보할 증거 | 별도 실패 시험 | 현재 판정 |
|---|---|---|---|
| FR-06 / NFR-06 | 각 작업의 검사 결과와 선행 작업 재검증 | 필수 테스트 삭제·약화, 정책·보호 경로 변경 | 실제 검증 중단 · 실패 시험은 무결성 검사 연결 전이라 미충족 |
| FR-07 | M6-R1·R2·R3 각각의 작업, 변경, 시험, 리뷰 연결 | 누락 ID와 끊긴 연결 표시 | 미충족. 연결 없는 요구사항이나 지워진 증거가 있어도 루프가 `done`이 됨 |
| FR-08 / NFR-01 | 세션 범위, 과금 확인, 검증 대상별 사람 승인 2건 | 승인 전후 대상 변경, 위임·계정 범위 이탈 | 미확인 · 설정 미확인 시 전송을 막는 조건 없음 |
| FR-10 | 구현·리뷰 Provider와 모델 확인, 리뷰 판정 및 지적 | 동일 모델 거절, 보완 후 재리뷰, 상한 유지 | 실제 리뷰 미실행 |

## 결과를 추가할 때

- 실행별로 날짜, 대상 SHA, OS·Python·SQLite·Orca 버전, 실제 또는 모의 실행 여부, 작성자 검증 또는 독립 인수 여부를 적는다.
- [실패 시나리오](mvp-acceptance.md#실패-시나리오)마다 입력 변화, 예상 결과, 관측한 차단 사유, 전송·승인 횟수, 비식별 증거 링크와 판정을 남긴다. 계정·비밀값·로컬 경로·원본 실행 ID는 공개하지 않는다.
- M6-2의 CLI 출력, 두 작업 승인, 세 요구사항의 증거와 `done`을 확인하고 실패 시험을 별도 판정한다. 미확인 항목은 그대로 남긴다. 최종 병합과 Step 0·Stage 종료는 각각 별도 판단이다.
