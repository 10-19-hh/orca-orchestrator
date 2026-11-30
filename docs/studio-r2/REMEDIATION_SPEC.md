> 출처: 사용자가 2026-11-30에 전달한 R2 복구·수정 요청 원문. 내용을 바꾸지 않고 보존한다.

# Orca Studio — Phase 2.7-R2 Recovery & Actual Remediation

## 0. Mission

최신 독립 재검수 결과는 REMEDIATION REQUIRED이며 제품 Gate는 BLOCKED다.

GitHub 원격 `47f2dbc`에서는 R2 구현을 확인할 수 없었다.

이번 작업은 기존 R1 코드를 다시 검수하거나 문서만 작성하는 작업이 아니다.

이미 존재하는 R2 구현이 있다면 복구하고, 없다면 N01–N13 결함을 실제 제품 코드와 회귀 테스트로 해결한다.

## 1. Recover Actual Work State

저장소:

`10-19-hh/orca-orchestrator`

확인된 원격 기준:

- main: `a5a85cc`
- phase-2.7-living-workspace: `47f2dbc`
- 기존 코드 기준점: `4990cdd`

작업 시작 전 다음을 확인한다.

- git status
- git branch -avv
- git worktree list
- git log --all
- 원격 브랜치 상태
- 로컬에만 존재하는 R2 관련 커밋
- 기존 R2 미커밋 변경
- 이전 실행자의 작업 기록 및 인계 문서

다른 컴퓨터에서 진행한 작업은 현재 접근할 수 없는 경우 그 한계를 명시한다.

R2 구현이 이미 존재하면 해당 결과를 우선 조사하고 중복 구현하지 않는다.

R2 구현이 없다면 최신 원격 기준의 별도 Worktree에서 실제 수정 작업을 시작한다.

다른 에이전트의 checkout이나 미커밋 변경을 덮어쓰지 않는다.

## 2. Persist Requirements Before Implementation

이번 작업의 모든 요구사항과 검수 근거를 저장소에 먼저 보존한다.

권장 경로:

`docs/studio-r2/`

필수 문서:

- `REMEDIATION_SPEC.md`
- `INDEPENDENT_REVIEW.md`
- `FINDING_MATRIX.md`
- `LIFECYCLE_POLICY.md`
- `PROGRESS.md`

사용자가 전달한 독립 검수 보고서를 근거로 기록한다.

기존 독립 검수 원문이 확보되면 별도 출처로 보존한다.

복구하지 못한 원문은 복구했다고 주장하지 않는다.

독립 검수자의 임시 디렉터리에 있는 다음 자료를 가능한 범위에서 확보한다.

- review_probes.py
- independent-probes.log
- long-running.log
- r01-r22-map.txt
- full-textual.log
- full-clean-venv.log
- targeted.log

임시 디렉터리에 접근할 수 없다면 첨부 보고서를 바탕으로 재현 테스트를 작성하고 새로 작성한 자료임을 명시한다.

공개 저장소에 올리기 전에 사용자명, 절대 경로, 실제 세션 ID, 원본 터미널 내용 및 개인정보를 제거한다.

최초 명세와 Finding 추적표를 먼저 별도 커밋으로 보존한다.

## 3. Fixed Product Policies

다음 정책을 R2 구현 기준으로 사용한다.

### Lifecycle

- PTY 종료는 Agent Session 종료가 아니다.
- Worktree 제거는 Agent Session 종료가 아니다.
- 목록 부재와 TTL 경과는 종료 증거가 아니다.
- 명시적 종료 증거가 없으면 실제 종료 연출을 하지 않는다.
- Upstream의 종료 관측 한계는 degraded capability로 표현한다.

### Observation

다음 상태를 독립적으로 관리한다.

- 관측 여부
- 마지막 확인 시각
- 조회 범위의 완전성
- 연결 상태
- 실제 세션 상태

ID가 불확실하다는 사실과 현재 관측되지 않았다는 사실을 혼동하지 않는다.

### Presentation

다음 표시 상태를 도입한다.

- VISIBLE
- AWAY
- DORMANT
- DISMISSED

DORMANT와 DISMISSED는 종료가 아니라 표시 정책이다.

일시적인 실패에서는 기존 자리를 유지한다.

장기간 미관측된 세션은 Room 집계와 활성 Station 계산에서 제외할 수 있다.

초기 Dormant 후보 조건:

- 성공한 해당 범위 조회에서 3회 이상 연속 미관측
- 마지막 관측 이후 60초 이상 경과

위 값은 초기 정책 후보로 설정 가능하게 관리한다.

실패 또는 불완전한 조회를 미관측 횟수로 계산하지 않는다.

장기 장애 상황의 stale presentation 정책은 별도로 정의한다.

### Public Contract

- snapshot@1 유지
- 새로운 Topology 계약은 topology@2 사용
- 기존 topology@1 문서 및 fixture 보존
- v1 소비자와 Recorded 입력에 대한 전환 또는 명시적 미지원 정책 제공

기존 v1과 호환되지 않는 의미 변경을 같은 버전으로 계속 제공하지 않는다.

## 4. Work Package A — Identity & Association

우선 N01, N02, N04, N09를 해결한다.

### N01

ID와 incarnation이 모두 없는 동일 agent 행을 반복 관측해도 자기 자신과 충돌하지 않도록 수정한다.

실제로 동일한 행이 관측되고 있다면 observed_now를 false로 강등시키지 않는다.

### N02

실제 upstream 계약에 따라 orphan PTY의 recordedPaneKey를 처리한다.

Host, Runtime 및 pane namespace가 일치하는 근거를 확인한다.

Orphan PTY와 agent의 연결이 확인되더라도 실제 agent 실행이나 세션 종료를 추정하지 않는다.

### N04

임시 identity가 확정 identity로 승격되는 과정에서 기존 Station을 보존한다.

여러 provisional record가 동일한 확정 ID로 수렴하는 경우를 검증한다.

강한 동일성 근거가 없는 레코드는 강제로 병합하지 않는다.

불확실한 이전 레코드는 별도 Presentation 및 정리 정책으로 관리한다.

### N09

Host가 확인되지 않은 세션을 Local Room에 임의 배치하지 않는다.

Unresolved placement를 제공한다.

각 Finding에 대해 수정 전 실패하는 회귀 테스트를 먼저 작성한다.

Work Package A 완료 후 테스트, Finding Matrix 및 Progress를 갱신하고 별도 커밋한다.

## 5. Work Package B — Bounded Session Store

N03과 N05를 해결한다.

현재 독립 검수의 재현 결과:

- 1,001회 조회 후 세션 1,001개
- 터미널 1,001개
- 탭 1,001개
- 좌석 1,001개
- 평균 처리 비용 약 675.7ms/회
- 같은 pane의 ID를 8회 변경하면 책상과 좌석 8개

관련 자료구조를 모두 조사한다.

- session records
- provisional records
- canonical identity indexes
- aliases
- terminal records
- tab records
- Worktree and Room indexes
- locator mappings
- Station reservations

명시적인 자원 상한과 정리 조건을 정의한다.

화면에서만 숨기고 내부 기록을 무한히 유지하지 않는다.

오래된 Dormant 기록부터 정리한다.

현재 관측 중인 세션을 자동 종료하거나 조용히 삭제하지 않는다.

현재 관측량 자체가 상한을 초과하면 capacity 또는 truncated 상태를 명시한다.

Eviction으로 identity 및 이전 좌석 복원이 불가능해질 수 있는 조건을 문서화한다.

### Conversation Generation

같은 pane에 새로운 확정 session ID가 나타나는 경우 새로운 대화로 관리한다.

기존 대화의 실제 종료 여부를 추정하지 않는다.

다른 열린 위치가 없다는 충분한 근거가 있다면 이전 대화의 Station 예약을 해제할 수 있다.

동일한 물리적 Station은 새로운 대화가 재사용할 수 있도록 설계한다.

### Performance

불필요한 전체 deepcopy 및 S×T 탐색을 조사한다.

현재 관측량과 설정된 자원 상한에 맞는 인덱스 및 갱신 구조를 구현한다.

최소 다음 부하 조건을 검증한다.

- 50회
- 100회
- 200회
- 400회
- 1,000회 이상
- 100개 Room
- 반복적인 대화 세대 변경
- 장기 관측 실패 및 복구

수정 전후를 동일 환경 및 동일 입력으로 비교한다.

세션·탭·터미널·좌석·인덱스 개수와 p50/p95 처리 시간을 기록한다.

Work Package B 완료 후 별도 커밋한다.

## 6. Work Package C — Observation Correctness

N06, N07, N08, N10을 해결한다.

### N06

실제 upstream의 Host scope 계약을 반영한다.

필수 범위 정보가 없으면 전역 complete=true로 표시하지 않는다.

특정 Host의 부재를 증명할 수 없는 경우 해당 Host의 세션을 missing으로 확정하지 않는다.

### N07

다음을 독립적으로 표현한다.

- exit-related report
- confirmed process exit
- current connection
- Agent Session lifecycle

확정된 PTY 종료와 connected=true가 동시에 표시되는 모순을 해소한다.

PTY 종료가 Agent Session 종료로 전파되지 않아야 한다.

### N08

관측 순서를 벽시계 초 단위 timestamp만으로 결정하지 않는다.

명시적인 요청 순서 또는 ingestion sequence를 사용한다.

다음을 검증한다.

- 같은 초의 연속 조회
- 시스템 시계 역행
- 늦게 도착한 응답
- 중복 응답
- Runtime 변경
- Recorded replay

### N10

연결된 열린 패널을 확인할 수 없는 done agent를 현재 활동 가능한 Ambient 캐릭터로 표현하지 않는다.

관측 불가, 열린 위치 미확인 및 실제 종료를 구분한다.

Work Package C 완료 후 별도 커밋한다.

## 7. Work Package D — Topology v2 Contract

N11을 해결한다.

공개 계약을 topology@2로 명확히 버전업한다.

필수 산출물:

- 기계 판독 가능한 JSON Schema
- 계약 문서
- Node 및 identity 의미
- Lifecycle / Observation / Presentation 구분
- Capability metadata
- Legacy Recorded migration policy
- v1 소비자 호환성 및 캐시 무효화 정책

Canonical identity, Presentation identity 및 Station identity를 구분한다.

Live와 Recorded의 ID namespace 및 교차 모드 연결 가능 범위를 명시한다.

Runtime 재시작 또는 동일 ID 재사용을 관측할 근거가 없는 경우 이를 보장하지 않는다.

원본 ID나 민감정보를 다시 노출하는 방식으로 호환성을 복원하지 않는다.

Demo, Live, Recorded 각각의 독립적인 예상 결과를 기반으로 Golden fixture를 추가한다.

기존 snapshot@1 계약을 유지한다.

Graph G1과 Art Sandbox는 수정하지 않는다.

향후 Cross-Plane Binding이 필요로 하는 안전한 identity 참조 범위만 문서화한다.

손상된 topology v1 계약 문서의 한글도 정확한 원문을 확인해 복구한다.

Work Package D 완료 후 별도 커밋한다.

## 8. Work Package E — Public Security & Test Quality

N12와 N13을 해결한다.

### Public Security

기존 읽기 전용 안전 경계를 유지한다.

공개 출력에는 필드 allowlist뿐 아니라 필드 값의 공개 정책도 적용한다.

Repository name, Worktree name, branch name에 민감한 문자열이 포함될 가능성을 고려한다.

공유 가능한 안전한 기본 출력과 사용자가 명시적으로 요청한 로컬 상세 표시를 분리하는 방안을 검토한다.

공개 출력의 기본값은 개인정보 노출을 최소화하도록 설계한다.

정규식 기반 비밀 탐지만으로 완전한 비밀 제거를 보장한다고 주장하지 않는다.

다음 합성 반례를 검증한다.

- 비공개 필드의 자격 증명 표식
- 공개 브랜치명의 자격 증명 표식
- 사용자명 및 절대 경로
- Legacy Recorded와 Live의 ID 충돌
- 알 수 없는 필드
- 원본 터미널 내용
- Raw 저장 요청
- 허용되지 않은 실행 파일
- Timeout 및 4 MiB 출력 상한

결정적인 가명 ID를 익명 ID라고 표현하지 않는다.

실행 파일 신뢰 경계 및 Git PATH 정책을 명확하게 기록한다.

### Test Quality

N01–N13 각각에 대해 다음을 기록한다.

- 최초 재현 조건
- 수정 전 RED 결과
- 수정 파일
- 수정 후 GREEN 결과
- 기존 회귀 유지 여부
- 남은 Capability 제한

이번 독립 검수의 CE-01–CE-13을 별도 출처로 보존한다.

이전 검수와 이번 검수의 CE 번호가 동일하더라도 같은 반례라고 가정하지 않는다.

기존 R01–R22 테스트를 유지한다.

자동 테스트의 Assertion을 약화하거나 임의의 Skip을 추가하지 않는다.

## 9. Preview Integration

기존 픽셀 사무실 Preview에 R2의 Presentation 정책을 연결한다.

- AWAY: 기존 좌석과 상태 미확인 표시
- DORMANT: 활성 사무실에서 제외하고 별도 목록 제공
- DISMISSED: 사용자 표시 정리
- 재발견: 확인 가능한 identity와 좌석 복원
- capacity exceeded: 표시 한도 초과 명시

Dormant 또는 Dismissed 상태를 종료 애니메이션으로 표현하지 않는다.

기존 Room의 확장 및 Station 보존 정책을 유지하되 무한 누적을 방지한다.

실제 종료 증거가 없는 환경에서 펫이 퇴장했다고 주장하지 않는다.

현재 진행 중인 PixiJS 제품 통합 및 Production Asset 제작은 범위 밖이다.

## 10. Final Validation

필수 검증:

- N01–N13 전체 추적표
- 독립 반례 재현 및 해결 여부
- 기존 R01–R22 회귀
- 1,000회 이상 누적 테스트
- topology@2 schema validation
- Legacy Recorded 처리
- snapshot@1 regression
- Textual 설치 환경 전체 테스트
- Textual 미설치 환경 전체 테스트
- Security regression
- Preview regression
- git diff --check

이전 실행자의 554개 통과 결과를 이번 작업의 검증 결과로 재사용하지 않는다.

실제 실행한 환경, 명령, 종료 코드, 테스트 수 및 실패를 기록한다.

기존 Yard 결함이 재현되면 별도 Finding으로 기록한다.

Orca 1.4.264, 1.4.280, 1.4.283의 실제 지원 여부를 구분한다.

설치 버전이 다르다는 사실만으로 PINNED_ORCA_VERSIONS를 변경하지 않는다.

실제 Worker 호출, 세션 종료, /clear, 유료 호출 및 main 병합은 금지한다.

## 11. Checkpoint and Git Policy

이번 작업은 중간에 사용량 제한이 발생하더라도 복구할 수 있어야 한다.

각 Work Package마다 다음을 수행한다.

1. 구현 범위에 해당하는 회귀 테스트 실행
2. Finding Matrix 갱신
3. PROGRESS.md 갱신
4. 논리적인 단위로 커밋
5. 정확한 HEAD와 다음 작업 기록

PROGRESS.md에는 항상 다음 내용을 포함한다.

- 현재 branch
- 마지막 완료 commit
- 완료 Finding
- 미해결 Finding
- 현재 실패하는 테스트
- 다음 실행 명령
- 다음 작업
- 알려진 Blocker

작업 중단 시 완료하지 못한 부분을 완료 처리하지 않는다.

이 프롬프트는 R2 전용 작업 브랜치에 검증된 커밋을 일반 push하는 것을 승인하는 것으로 취급한다.

기존 원격 브랜치와 충돌하지 않도록 확인한다.

권장 브랜치:

`fix/studio-r2`

기존 R2 작업 브랜치가 확인되면 재사용한다.

Force push, history rewrite 및 main 병합은 금지한다.

## 12. Exit Gate

다음 조건을 충족해야 독립 재검수를 요청한다.

- 실제 R2 코드 변경 존재
- N01–N13 추적 가능
- P0 반례 수정
- Bounded Session Store 구현
- 1,000회 누적 검증
- topology@2 계약 구현
- 공개 데이터 정책 검증
- snapshot@1 호환성 유지
- 기존 회귀 결과 기록
- 검수 자료 및 재현 절차가 저장소에 존재
- 검수 대상 원격 commit 확인

최종 판정:

- READY FOR INDEPENDENT RE-REVIEW
- REMEDIATION INCOMPLETE
- BLOCKED

이번 실행자는 독립 검수 PASS를 선언하지 않는다.

최종 보고는 실제 수정 파일, 커밋, Finding 해결 여부, 부하 테스트 전후 비교 및 남은 Blocker를 중심으로 작성한다.

문서 작성이나 기존 테스트 통과만으로 R2 구현 완료를 선언하지 않는다.
