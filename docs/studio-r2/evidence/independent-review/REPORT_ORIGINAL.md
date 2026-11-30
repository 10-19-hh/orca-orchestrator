# Orca Studio Phase 2.7-R2 독립 재검수

**최종 권고: `REMEDIATION REQUIRED`. 제품 Gate는 `BLOCKED` 유지입니다.** 실행자가 보고한 전체 회귀 결과인 **555개 중 554개 통과·1개 건너뜀**은 독립적으로 재현했습니다. 최신 원격에서 R2 구현은 확인되지 않았고, 독립 반례에서 세션·좌석 누적, 식별자 조정, v1 계약 호환성 결함을 재현했습니다. Live Acceptance와 `main` 병합은 진행하지 않았습니다.

## 1. 기준점과 검수 범위

| 항목 | 확인 결과 |
|---|---|
| 코드 기준점 | `4990cdd`. 원래 로컬 `phase-2.7-living-workspace`의 HEAD |
| 최종 검수 HEAD | `47f2dbc`. 최신 원격과 일치하는 별도 detached Worktree에서 검증 |
| `4990cdd → 47f2dbc` | README 2개, 병합 체크리스트 1개, 데모 이미지 3개. `src`, `tests`, `pyproject.toml` 차이 없음 |
| 로컬과 `main` | 기존 로컬은 원격보다 3커밋 뒤. 원격 `main`은 `a5a85cc`이며 Phase 2.7 코드는 아직 들어가지 않음 |

확인한 R1 계열 변경은 `784ec0d`의 호스트별 관측·세션 조정·공개 출력·읽기 전용 실행 경계와, `3f0747e` 및 `4990cdd`의 PTY 종료·세션 종료 분리입니다. 별도 검수 Worktree에서 테스트했고, 제품 코드와 기존 테스트를 수정하지 않았습니다. 원래 checkout과 미추적 파일도 그대로입니다.

PRD v0.3, Phase 2.7 인계, 실행자 재검수 기록, topology v1 계약, `main` 병합 체크리스트를 확인했습니다. 검수 대상과 확인 가능한 Git 이력에서 **이전 독립 검수 원문, R2 구현 보고서, N01–N13 매트릭스, 기존 CE·LA 원문, 기계 판독용 topology schema, 별도 Lifecycle Capability 명세와 Bounded Session 정책**을 찾지 못했습니다. 아래 CE 번호는 이번에 만든 독립 반례의 번호입니다. 또한 `4990cdd` 병합에서 topology 계약 문서 한 줄의 한글이 `?`로 손상된 것을 확인했습니다. [PRD](<repo>/docs/PRD.md) · [재검수 기록](<repo>/docs/ORCA_STUDIO_PHASE_2_7_R.md) · [계약 문서 116행](<repo>/docs/workspace-topology-v1.md:116)

## 2. N01–N13 추적 결과

아래의 회귀 근거는 저장소에 있는 R1 계열 테스트입니다. R2 전용 테스트는 확인되지 않았으며, 반례는 제품 테스트에 손대지 않고 별도 스크립트로 실행했습니다.

| Finding | 판정 | 재현 조건, 코드 위치, 회귀 근거 및 독립 결과 |
|---|---|---|
| **N01** ID 없는 세션 반복 조회 | **UNRESOLVED** | `tracker._session_key`의 incarnation 누락 분기. 기존 부분 실패 테스트는 이전 incarnation이 있는 경우를 다룹니다. **CE-01**에서 ID와 incarnation이 계속 없는 정상 응답을 반복하자 `active → unknown`으로 바뀌고 `observed_now=false`가 됐습니다. |
| **N02** orphan PTY 연결 | **UNRESOLVED** | `parse._terminal`은 `tabId`·`leafId`로 키를 만들고 `recordedPaneKey`를 읽지 않습니다. 전용 회귀를 찾지 못했습니다. **CE-02**에서 문자열 형식의 대체 pane 키가 있는 orphan은 기존 세션에 연결되지 않았습니다. |
| **N03** 레코드·좌석·인덱스 상한 | **UNRESOLVED** | `tracker._expire`, `SeatBook.sync`. 기존 보존 테스트는 자리 유지의 근거입니다. **CE-03**에서 1,001회 후 세션·터미널·탭·좌석이 각각 1,001개였습니다. |
| **N04** 임시·확정 identity 조정 | **PARTIAL** | `tracker._session_key`, `_seen`. 기존 단일 pane 승격 테스트와 **CE-12**에서 동일 process 승격은 키를 유지했고, 다른 process는 합치지 않았습니다. **CE-04**에서 임시 2개가 같은 확정 ID로 수렴하면 확정 세션과 이전 임시 레코드가 함께 남습니다. |
| **N05** 대화 세대 교체 후 Station | **UNRESOLVED** | `tracker._sessions`, `SeatBook.sync`. 기존 pane 재사용 회귀는 서로 다른 ID 분리를 검증합니다. **CE-05**에서 한 pane의 ID를 8회 바꾸자 현재 세션 1개에 좌석과 책상 8개가 남았습니다. 실제 `/clear`는 실행하지 않았습니다. |
| **N06** Host scope 완전성 | **PARTIAL** | `parse._scope`, `SourceView.complete`·`covers`. 기존 호스트별 범위 테스트는 통과했습니다. **CE-06**에서 scope 전체가 없으면 세션은 `unknown`이지만 전역 `complete=true`였고, 필수 `omittedHostIds`만 빠진 응답은 `missing`을 허용했습니다. |
| **N07** PTY 종료와 connection | **PARTIAL** | `parse._exit_cause`, `tracker._connection`. 기존 PTY 종료·`unverifiable` 회귀는 통과했습니다. **CE-07**에서 `stop_unverified`·`operator_close`는 process proof를 구분했지만, verdict가 없을 때 `connected=true`를 유지했습니다. 확인된 PTY 종료도 같은 입력에서 `connected`로 표시됐습니다. 세션은 종료되지 않았습니다. |
| **N08** 같은 초·시계 역행 | **UNRESOLVED** | `discovery` 기본 clock과 `tracker.observe`. 기존 테스트는 초 단위 clock과 오래된 입력 거부를 확인합니다. **CE-08**에서 같은 초의 상태 변경과 시계 역행 뒤의 새 조회가 이전 시각을 넘어설 때까지 버려졌습니다. |
| **N09** Host 미확정 Local Room 배치 | **UNRESOLVED** | `tracker._host`, `_wkey`, `office.rooms`. 기존 미확정 Host 테스트는 세션 병합 여부를 다룹니다. **CE-09**에서 범위 증거 없이 `host_unknown`인 세션이 Local Room에 배치되고 방 인원에 포함됐습니다. |
| **N10** 열린 패널 없는 Ambient | **UNRESOLVED** | `tracker._seen`, `_connection`, `decide_intent`. 전용 회귀를 찾지 못했습니다. **CE-10**에서 터미널 0개, `connection=unknown`인데도 `done` 에이전트 행이 `ambient`로 표시됐습니다. |
| **N11** topology v1 호환성 | **UNRESOLVED** | `model.TOPOLOGY_SCHEMA`, `document._session`. 현재 Golden은 통과했습니다. **CE-11**에서 동일한 `topology@1`을 유지한 채 `end_evidence`가 `terminal_exit → demo_synthetic`으로 바뀌고 `process_exit`가 추가됐습니다. 기존 enum을 해석하는 v1 소비자와 의미가 충돌합니다. |
| **N12** 회귀 독립성과 반례 | **PARTIAL** | 기존 R01–R22 대응 테스트를 실행했습니다. **CE-01·04·08·09·10**은 기존 전체 회귀가 통과하는 코드에서도 재현됐습니다. 원본 CE·R2 테스트가 없어 기존 독립 검수와의 일대일 대조는 `NOT VERIFIED`입니다. |
| **N13** 공개 ID·실행 파일 경계 | **PARTIAL** | `document._opaque`·`_label`, `adapter.resolve_cli`, `TopologyReadOnlyRunner`. **CE-13**에서 원본 ID·경로·터미널 내용·자격 증명 표식은 비공개 필드에서 제거됐고, 다른 실행 파일은 하위 runner 호출 전에 거부됐습니다. Runtime ID가 없는 legacy Recorded와 Live의 공개 ID는 같았고, 공개 필드인 브랜치명에 넣은 합성 자격 증명 표식은 출력됐습니다. |

[독립 반례 스크립트](<review-temp>/review_probes.py) · [반례 실행 로그](<review-temp>/independent-probes.log) · [R01–R22 테스트 대조표](<review-temp>/r01-r22-map.txt)

## 3. Lifecycle, identity, 장기 누적

**Lifecycle 안전 규칙은 검증 범위에서 유지됐습니다.** PTY 종료, Worktree 제거, 목록 부재, TTL 경과는 세션을 `ended`로 만들지 않았습니다. Worktree 제거 시 방은 `closing`, 세션은 `missing`으로 남았습니다. `ended`는 명시적으로 선언한 합성 Demo에서만 생성됐습니다.

확정 식별의 근거는 Host·세션 종류·Orca session ID입니다. 화면의 `session_id`는 임시 레코드에서 승격될 때도 유지될 수 있고, Station은 `SeatBook`이 `(worktree_id, session_id)` 기준으로 예약합니다. 명시된 두 Host의 같은 ID는 분리됐고, 같은 Host에서 Worktree를 옮긴 세션은 ID를 유지했습니다. Runtime이 바뀐 Recorded는 분리됐지만, Live는 재시작 뒤 동일 확정 ID를 이어 사용했습니다. 관측 증거가 없는 ID 재사용과 대화 세대 연속성은 보장할 수 없습니다.

**상한 관리는 실패했습니다.** 30분씩 합성 시각을 전진시키며 매회 같은 Room에 고유 pane 하나와 세션 하나를 관측했습니다. 확정·임시 ID를 교대로 사용했습니다. 비용은 최근 최대 20회 `observe`·공개 문서 투영·좌석 동기화의 평균이며, 실제 Live 지연이 아닙니다.

| 조회 횟수 | 세션 / 터미널 / 탭 / 좌석, 각각 | 임시 세션 / 확정 키 인덱스 | 평균 ms/회 |
|---:|---:|---:|---:|
| 50 | 50 | 25 / 25 | 9.9 |
| 100 | 100 | 50 / 50 | 30.1 |
| 200 | 200 | 100 / 100 | 56.0 |
| 400 | 400 | 200 / 200 | 144.8 |
| 1,000 | 1,000 | 500 / 500 | 678.4 |
| 1,001 | 1,001 | 501 / 500 | 675.7 |

1,001회 누적 실행은 **273.8초**였습니다. 조회 실패 시 1,001개가 모두 관측 불가로 바뀌었고, 복구 시 1개가 재발견된 뒤에도 총 1,001개가 유지됐습니다. 별도 100-Room 반례에서는 locator·arrival·좌석 Room 인덱스도 각각 100개까지 늘었습니다. `DORMANT`·`DISMISSED`, 누락 횟수 정책, alias 상한, 자동 Station 해제, Room 집계 제외, capacity·eviction 표시는 확인되지 않았습니다. 기존 CE-09 원문과 수치 비교는 할 수 없었지만, 요청에 명시된 **장기 누적 현상은 재현**했습니다. [장기 측정 로그](<review-temp>/long-running.log)

## 4. 계약, 보안, 회귀 결과

- **계약.** 구현은 `topology@1`입니다. `topology@2`, v1 소비자 전환 및 캐시 무효화 정책, 별도 schema validator는 확인되지 않았습니다. 현재 Golden과 legacy Recorded 재생은 통과했습니다. `snapshot@1` 회귀 **21개**도 통과했습니다.
- **보안.** raw 저장 요청은 조회·쓰기 전에 거부됐고, 정확한 읽기 명령 allowlist 검사를 통과했습니다. 실제 테스트 프로세스로 timeout과 stdout·stderr 각각 **4 MiB** 상한을 확인했습니다. 실행 파일 경계는 설정된 경로를 신뢰하며 별도 바이너리 검증을 하지 않습니다. 공개 ID는 결정적 가명이라 재연결 가능성이 있고, 표시명과 브랜치는 공개 필드입니다. 이전 독립 Security PASS의 원문은 확인하지 못했습니다.
- **Upstream.** Orca v1.4.280 소스에는 `recordedPaneKey`, Host scope, PTY 종료 원인이 정의돼 있습니다. 리뷰 대상의 `agent list` 계약에서 세션 자체 종료나 동일 ID의 대화 세대를 증명하는 필드는 확인되지 않아, 해당 관측 경로는 `UNSUPPORTED`입니다. 설치 바이너리 메타데이터는 **1.4.283**, 제품의 버전 고정은 **1.4.264**였습니다. 1.4.280 Live 호환성은 `NOT VERIFIED`입니다. [Agent 계약](https://github.com/stablyai/orca/blob/v1.4.280/src/shared/agent-conversations/agent-conversation-contracts.ts) · [Terminal 계약](https://github.com/stablyai/orca/blob/v1.4.280/src/shared/terminal/runtime/runtime-terminal-contracts.ts) · [Host scope](https://github.com/stablyai/orca/blob/v1.4.280/src/shared/execution-host/runtime-listing-host-scope.ts)

Windows, Python 3.11.9, 고정 HEAD `47f2dbc`에서 실행했습니다.

| 실행 | 결과 | 종료 코드 |
|---|---:|---:|
| 전체 회귀, Textual 8.2.8 | 555개 중 554 통과, 1 건너뜀, 349.9초 | 0 |
| 전체 회귀, Textual 미설치 별도 venv | 555개 중 499 통과, 56 건너뜀, 118.3초 | 0 |
| Topology·Preview·Reliability·Snapshot 집중 회귀 | 151개 중 150 통과, 1 건너뜀 | 0 |
| 독립 합성 반례 13개 및 보충 검사 | 관측 결과를 검증하는 assertion 완료 | 0 |
| `git diff --check` | 검수 Worktree 및 두 커밋 범위 통과 | 0 |

Yard 테스트에서 느린 asyncio 작업 진단이 한 건 기록됐지만 해당 테스트는 통과했습니다. 이번 실행에서 YARD-01 실패는 재현되지 않았습니다. [Textual 전체 로그](<review-temp>/full-textual.log) · [미설치 전체 로그](<review-temp>/full-clean-venv.log) · [집중 회귀 로그](<review-temp>/targeted.log)

## 5. Gate 판정과 Live Acceptance

| Gate | 판정 |
|---|---|
| Code Reliability | **FAIL** — 반복 조회, Host 범위, 연결·표시 반례 재현 |
| Identity Reconciliation | **FAIL** — 다중 임시 레코드 수렴과 Host 미확정 배치 결함 |
| Bounded Session Management | **FAIL** — 세션·탭·터미널·좌석·인덱스 증가 재현 |
| Contract Compatibility | **FAIL** — topology v1 의미 변경. Snapshot v1 회귀 통과 |
| Security | **PARTIAL** — 읽기 전용 경계와 필드 제거 통과. 공개 필드 및 가명 ID 제한 확인 |
| Finding Traceability | **FAIL** — 독립 원문, R2 구현 보고서, 정식 매트릭스 부재 |
| Upstream Capability | **PARTIAL** — 소스 계약 확인. 명시적 세션 종료 증거 `UNSUPPORTED`, 대상 버전 Live `NOT VERIFIED` |
| Live Acceptance | **NOT RUN** — 코드·계약 Gate 미통과 |

코드·계약 재검수 통과 후 사용자 조작으로 확인할 항목은 다음과 같습니다. 기존 LA 원문이 없어 요청에 적힌 시나리오를 기준으로 정리했습니다.

1. 무조작 반복 조회에서 ID·좌석이 유지되는지 확인합니다.
2. Codex, Claude, 동일 Provider 추가를 각각 확인하고 작업 시작·완료 표시를 대조합니다.
3. 탭 이동, Worktree 이동, 관측 실패·복구에서 기존 세션과 관측 시각을 대조합니다.
4. 터미널 닫기, Agent 종료, 대화 세대 변경을 각각 관측합니다. Orca가 세션 수준의 증거를 제공하지 않는 항목은 `UNSUPPORTED`로 기록합니다.
5. 장시간 실행과 반복 세션 추가 후 레코드·좌석 상한 및 재발견 동작을 확인합니다.

**병합 준비 상태는 `BLOCKED`입니다.** 우선 R2 검수 대상 커밋과 추적 자료를 확보하고, 재현된 identity·상한·계약 결함을 수정한 뒤 독립 재검수를 다시 통과해야 합니다. Live Acceptance는 그 이후 별도 승인으로 진행하는 단계입니다.
