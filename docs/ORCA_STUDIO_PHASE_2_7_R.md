# Orca Studio Phase 2.7-R 재검수 기록

**판정: BLOCKED.** 인계와 작업 명세에 적힌 결함은 아래 테스트로 확인했다. 독립 검수 원문에 접근하지 못해 원래 Finding ID·심각도·추가 BLOCKER를 대조할 수 없다. 이 문서의 ID와 심각도는 재현 범위를 추적하기 위한 것이며 독립 검수 판정을 대신하지 않는다.

## 시작 기준선

- `phase-2.7-living-workspace`의 로컬·`origin` HEAD `3d5927208a53b6befca9d414765d565423e73f99`, `origin/main` `242a7a6e0446cd367ce18ebfa6dfaabb333dec8d`. 시작 시 추적 파일 변경은 없었고 `.DS_Store`가 미추적 상태였다.
- [제품 PRD](PRD.md), [이전 인계](ORCA_STUDIO_HANDOFF.md), [Phase 2.7 인계 §9](ORCA_STUDIO_PHASE_2_7_HANDOFF.md#9-end-of-day-checkpoint-2026-11-29), [Topology 계약](workspace-topology-v1.md), [조사 보고](workspace-topology-audit.md), [행동 명세](ambient-agent-behavior.md), [Studio 명세](../design/orca-studio/living-workspace/README.md)를 기준으로 삼았다. 검수 원문은 Git 추적 파일과 브랜치 이력에서 발견되지 않았다.
- 설치 버전은 macOS Orca `1.4.280`과 Python `3.11.9`였다. 기존 인계는 Windows Orca `1.4.264`를 기록한다. macOS 조회 호환은 실제 읽기만 확인했다. 버전 고정 플래그의 근거는 기존 1.4.264 기준과 같다.

## Finding 추적표

| ID · 심각도 | 재현 조건 · 영향 · 근본 원인 | 수정 지점 · 완료 조건 | 회귀 증거 · 상태 |
| --- | --- | --- | --- |
| F01 · Blocker | 보던 pane에 `exitCause`가 나오거나 Worktree가 Orca·Git에서 사라짐. 세션이 종료되어 프리뷰에서 퇴장함. tracker가 PTY·Worktree 증거를 대화 종료 증거로 사용했다. | `tracker._sessions`, `_demo_end_evidence`, `parse._exit_cause`. Live/Recorded는 근거 없는 종료를 생성하지 않는다. 후보 상태는 자리와 함께 보존한다. 종료 애니메이션은 합성 시나리오로 검증한다. | R05–R07. 관측 기반 오판 수정. 실제 세션 종료 입력은 확인 대기. |
| F02 · Blocker | 두 호스트에서 동일한 Orca session ID, locator 또는 pane ID를 반환. 평평한 키 공간으로 상태와 펫이 하나로 합쳐짐. | `tracker._wkey`, `_terminals`, `_session_key`, `_sessions`. 확정 ID를 호스트와 종류로 한정하고 패널은 Worktree 단위로 연결한다. 이동과 이름 변경으로 확정 ID가 바뀌지 않는다. | R01, R02, R10–R12, R18–R21. 명시된 경우 회귀 통과. |
| F03 · Blocker | Terminal 조회 실패로 incarnation이 없어지거나 agent host 값이 누락된 뒤 성공. 파생 키가 바뀌어 임시 세션이 추가됨. | `tracker._session_key`, `_seen`. 근거가 줄어든 행으로 기존 레코드와 경쟁하는 임시 ID를 만들지 않는다. 같은 관측 위치·incarnation에서 확정된 단일 ID는 자리 참조를 이어받는다. | R03, R08, R09, R21. 재현 후 회귀 통과. |
| F04 · Blocker | 목록에 빠진 호스트, 늦게 도착한 poll, 연결 실패, 동일 pane 중복, 다른 Runtime의 응답. 누락을 완전 조회로 보거나 이전 상태를 현재처럼 보여 줌. | `parse._scope`, `SourceView.covers`, `tracker.observe`, `_seen`, `_connection`, `discovery.collect`, `office_screen.on_poll_done`. 호스트별 범위·현재 상태·마지막 상태를 분리하고 오래된 결과와 Runtime 불일치를 격리한다. | R03–R05, R08, R12–R14, R22. 명시된 경우 회귀 통과. |
| F05 · Blocker | raw 저장 인자, legacy recording, 비정형 오류 코드, feed 예외. 원문이나 민감 값이 파일·CLI·프리뷰로 나올 수 있었음. | `topology.__main__.live_document`, `recorded_documents`, `document.topology_document`, `snapshot_document`, `feed.poll`. Raw 쓰기 거부, 기존 입력은 공개 투영만 제공. 알려진 오류 코드와 상태만 출력한다. | R15, R17, R22. 합성 표식·기존 Snapshot 고정 예시로 검증. |
| F06 · Blocker | `OrcaCliAdapter.read`에 임의 argv 전달 또는 허용된 tail을 다른 실행 파일과 결합. 응답 과대·시간 초과·잘못된 JSON이 조회 계층 밖으로 전파됨. | `OrcaCliAdapter.read`, `TopologyReadOnlyRunner`, `GitWorktreeReader`, `BoundedCommandRunner`. 끝까지 정확한 명령만 허용하고 쉘을 쓰지 않는다. stdout·stderr 각각 4 MiB 한도, timeout 시 자식 프로세스 정리. Git은 로컬 절대 경로만 검사한다. | R16, R22. 어댑터 무호출, 한도, 타임아웃, 실제 읽기 명령으로 검증. |
| F07 · Blocker | Live/Recorded tracker에 합성 Worker 링크나 다른 모드의 피드 입력을 전달. 출처 비교 전에 상태가 사용됨. | `tracker.observe`, `feed.poll`. 합성 링크는 Demo만 받고 다른 모드의 소스를 격리한다. Recorded의 명시 Runtime 변경은 새 관측 구간이다. | R17. 회귀 통과. |
| F08 · 보조 | 관측 실패·이동으로 자리 및 펫을 잃거나 추정 상태를 표시할 가능성. | `office.rooms`, `office_screen`, `SeatBook` 기존 보존 규칙. 조회 실패는 관측 불가로 그리며 Worktree가 삭제 처리되어도 미확인 세션이 있으면 그 방의 자리를 유지한다. | R03, R04, R08, R10–R11, R18–R19. 프리뷰 TUI 회귀 확인. |
| F09 · 보조 | 설계 도구의 공용 자리 예약 개수보다 ambient 펫이 많으면 `StopIteration`. | `layout.allocate` 초과 배치를 station으로 보낸다. 이미지·가구·캐릭터 자산 수정 없음. | `test_ambient_allocator_handles_more_sessions_than_spots`. 재현 후 회귀 통과. |
| F10 · 보조 | 미상 Provider를 특정 에이전트로 오해하거나 의자가 펫을 가리지 않는 조건이 깨질 수 있음. | 기존 프리뷰의 회색 미상 Provider와 책상 앞 표시를 유지한다. `agentIdentity`와 제목은 근거 없는 새 에이전트 생성을 유발하지 않는다. 기존 시안 이미지는 디자인 트랙에서 관리한다. | R19 및 기존 `ActorTest`, `GeometryTest`, `PreviewAppTest`. |

## 관측과 표시 규칙

- 한 Live 피드의 확정 ID는 고정 조회 대상의 `hostId + kind + orcaSessionId`에 근거한다. `executionHostId` 또는 현재 조회가 명확한 Worktree가 호스트 근거를 보완한다. 재시작마다 바뀔 수 있는 Runtime ID를 Live 세션 키에 넣지 않고, 요청 중 명시된 Runtime ID 불일치를 거부하는 데 사용한다. 오래된 Legacy Recorded에서 Runtime ID가 명시되지 않으면 단일 대상의 기록이라는 전제가 남는다.
- `SourceView.covers`는 성공한 행, 목록 완전성, 호스트 생략을 구분한다. Worktree/패널 구조, 세션의 최근 상태와 연결, 마지막 확인 값은 서로 다른 근거다. 한 호스트의 실패는 다른 호스트의 이미 확인된 행을 지우지 않는다.
- 정렬된 입력과 시각을 바탕으로 중복·역순 poll을 무시한다. 부분 결과로 확인하지 못한 기존 place는 신선도 표시와 함께 보존한다. Live에서 같은 대화 ID와 호스트가 돌아오면 같은 세션을 사용한다. 서로 다른 대화 ID는 같은 pane을 재사용해도 별도다. 같은 대화 ID를 실제로 재사용했는지 판정할 대화 세대 필드는 확인하지 못했다.
- `topology@1` 최상위 키와 타입을 유지한다. 공개 Live/Recorded 세션 ID와 일부 탭·패널·호스트·저장소 ID 표현은 불투명해졌으며, `host_scope`, `places[].observed_now`, 다른 방을 가리키는 `places[].worktree_id`, `identity.basis=host_unknown`이 추가됐다. 기존 문서의 외부 소비자는 ID를 명령 인자로 쓰거나 원문과 비교하지 않는다.
- `snapshot@1`의 공개 구조와 기존 고정 예시는 유지한다. CLI에서 온 승인되지 않은 상태 문자열·오류 코드는 제거한다. 로컬 검증, Worker 기록, 합성 프리뷰는 다른 출처다.

## R01–R22 테스트 맵

`tests/test_topology_reliability.py`의 `ReliabilityTest`를 기본으로 사용한다. 기존 테스트는 해당 모듈명을 함께 표시했다.

| R | Finding | 검증 |
| --- | --- | --- |
| R01 | F02 | `test_retry_and_out_of_order_poll_do_not_replace_latest_state`, `test_topology.SceneMeaningTest.test_the_same_row_twice_is_one_place` |
| R02 | F02 | `test_same_raw_session_and_pane_on_different_hosts` |
| R03 | F03, F04, F08 | `test_partial_terminal_failure_does_not_create_second_provisional`, `test_partial_agent_listing_keeps_unobserved_place_without_connection_evidence` |
| R04 | F04, F08 | `test_status_timeout_keeps_known_session_but_clears_current_connection`, `test_topology_preview.PreviewAppTest.test_failed_poll_keeps_the_office_and_says_so` |
| R05 | F01, F04 | `test_live_pty_exit_is_not_session_end`, `test_present_but_unscoped_list_does_not_prove_absence` |
| R06 | F01, F08 | `test_terminal_and_worktree_absence_preserve_session`, `test_topology.RuleTest.test_removed_worktree_needs_git_and_does_not_end_its_sessions` |
| R07 | F01 | `test_topology.SceneMeaningTest.test_confirmed_end_needs_the_pane_exit`는 합성 종료 검증만 한다. Live 종료 근거는 미확인이다. |
| R08 | F02–F04, F08 | `test_topology.SceneMeaningTest.test_missing_row_without_exit_is_not_an_end`, `test_topology_preview.FeedTest.test_the_tracker_lasts_across_polls` |
| R09 | F03 | `test_partial_terminal_failure_does_not_create_second_provisional`, `test_same_process_provisional_becomes_confirmed_without_new_station` |
| R10 | F02, F08 | `test_same_host_session_survives_move_and_title_change` |
| R11 | F02, F08 | `test_same_host_session_survives_move_and_title_change` |
| R12 | F02, F04 | `test_same_host_rows_in_reverse_order_keep_document_order`, `test_conflicting_terminal_rows_do_not_lend_connection`, `test_topology.SceneMeaningTest.test_the_same_row_twice_is_one_place` |
| R13 | F04 | `test_retry_and_out_of_order_poll_do_not_replace_latest_state`, `test_older_agent_status_in_a_new_poll_preserves_latest_activity` |
| R14 | F04 | `test_only_explicitly_covered_hosts_can_be_missing`, `test_mixed_runtime_replies_cannot_enter_same_poll` |
| R15 | F05 | `test_recorded_errors_cannot_echo_arbitrary_codes`, `test_untrusted_success_values_are_projected_by_field`, `test_legacy_raw_export_option_never_writes_a_file`, `test_snapshot_document.MeaningTest.test_snapshot_drops_unknown_cli_error_codes_and_runtime_metadata` |
| R16 | F06 | `test_adapter_read_itself_rejects_mutations`, `test_allowlisted_tail_is_not_enough_to_use_another_executable`, `test_relative_git_paths_never_reach_the_runner`, 기존 `DiscoveryTest` |
| R17 | F05, F07 | `test_worker_links_are_refused_in_live_and_recorded`, `test_feed_cannot_accept_a_demo_source_in_live_mode`, `test_recording_with_changed_runtime_cannot_merge_local_ids` |
| R18 | F02, F08 | `test_topology.SceneMeaningTest.test_same_provider_sessions_stay_separate`, `test_topology_preview.PreviewAppTest.test_new_session_gets_a_desk_and_existing_seats_never_move` |
| R19 | F08, F10 | `test_topology.SceneMeaningTest.test_unknown_provider_is_not_guessed`, `test_topology.SceneMeaningTest.test_plain_terminals_are_devices_not_sessions` |
| R20 | F02 | `test_different_named_session_in_reused_pane_gets_new_identity`, `test_topology.SceneMeaningTest.test_reconnection_without_an_id_is_not_merged` |
| R21 | F02, F03 | `test_unknown_host_rows_do_not_merge_across_places`, `test_lost_host_metadata_on_known_pane_does_not_duplicate_session`, `test_conflicting_named_rows_do_not_share_provisional_identity` |
| R22 | F04–F06 | `test_oversized_command_reply_is_unavailable_without_parsing`, `test_status_timeout_keeps_known_session_but_clears_current_connection`, `test_feed_failure_does_not_expose_exception_contents`, `test_deep_malformed_layout_does_not_discard_agent_observation`, `test_topology.RuleTest.test_unreadable_reply_and_bad_rows` |

## 검증과 재현

- 기준선 명령은 `PYTHONPATH=src python3 -m unittest discover -s tests -v`, Textual 환경은 `PYTHONPATH=src /tmp/orca-27r-venv/bin/python -m unittest discover -s tests -v`다. 임시 venv에 `textual>=8.2.8,<9`만 설치했다. 504개 중 Textual 환경 503개 통과·1개 스킵(미설치 전용), 시스템 환경 448개 통과·56개 스킵(Textual 필요), 실패 0.
- 첫 회귀 묶음은 `PYTHONPATH=src:tests python3 -m unittest test_topology_reliability`로 실행해 15개 중 11개 실패, 2개 오류를 재현했다. 이후 부가 묶음에서도 과대 응답, 예외 후 프리뷰 상태, Runtime 교차 입력, 공용 지점 소진, Snapshot 비정형 오류 코드, 깊은 레이아웃 문제를 수정 전 재현했다. 기존 두 테스트는 잘못된 Worktree 종료 기대와 동일 시각을 다른 poll로 사용하던 픽스처를 정정했다.
- 위와 같은 명령으로 최종 538개를 실행했다. Textual 환경은 **537개 통과·0 실패·1 스킵**(Textual 미설치 전용), 시스템 환경은 **482개 통과·0 실패·56 스킵**(Textual 필요)이다. 새 테스트는 34개다. 최종 회귀에서 간헐 실패는 관측되지 않았다.
- 실제 Orca 1.4.280에서는 `TopologyDiscovery().collect()`를 같은 tracker에서 두 번 호출했다. 두 번 모두 저장소·Worktree·패널·탭·에이전트·Git 목록이 가용했고 확정 세션 8개의 ID 집합이 같았다. 추가·종료·재시작 이벤트를 일으키지 않았다. 원본 응답·경로·ID 값은 저장하지 않았다. 일반 로컬 Python 자식 프로세스로 bounded reader의 정상 출력·초과·시간 초과를 점검했다.
- `git diff --check`와 변경 범위를 검토했다. 핵심 경로는 `src/orca_orchestrator/topology/`, Orca 어댑터·실행 경계, Snapshot 공개 투영, 기존 프리뷰의 실패 표시, 레이아웃 연구 도구의 할당 실패 처리, 그리고 테스트·계약 문서다.

## 독립 재검수 체크리스트

1. 원문에서 Finding ID·심각도를 위 로컬 ID에 매핑하고 목록 밖 BLOCKER를 추가한다.
2. 실제 버전에서 각 allowlist 명령과 `hostId`·`executionHostId`·`hostScope`·Runtime 메타데이터의 의미를 대조한다. 합성 재현의 RED/GREEN 및 Snapshot/Topology 계약 검사와 전체 TUI 회귀를 확인한다.
3. 같은 Live 피드를 유지한 채 사용자가 직접 만드는 세션 추가, 작업 상태 변화, 탭/Worktree 이동, 연결 끊김·복구를 읽기 전용으로 따라간다. 다른 호스트에서 같은 ID를 읽을 수 있다면 범위 분리를 확인한다.
4. 명시적 대화 종료와 PTY 종료를 분리해 확인한다. 종료·재시작·대화 ID 재사용을 확인할 증거가 없다면 `unknown` 또는 `missing`의 처리를 평가하고 별도 근거 확보 전에는 실제 종료를 승인하지 않는다.
5. 오래된 legacy 캡처의 누락 메타데이터 범위, 공개 이름·브랜치의 공유 정책, 모드 분리를 검수한다. 제품 코드 커밋은 이 문서의 최종 Git 기록을 기준으로 검수한다.

근거 소스는 Orca v1.4.264의 [Agent 행](https://github.com/stablyai/orca/blob/v1.4.264/src/shared/agent-conversations/agent-conversation-contracts.ts), [호스트 범위](https://github.com/stablyai/orca/blob/v1.4.264/src/shared/execution-host/runtime-listing-host-scope.ts), [PTY 종료 원인](https://github.com/stablyai/orca/blob/v1.4.264/src/shared/terminal/pty/lifecycle/terminal-exit-cause.ts)과, 실제 설치된 v1.4.280의 읽기 명령 도움말이다.


## Git 기록

- 검수 대상 코드 및 테스트 커밋: `784ec0dc6b4103c90ccc5a95770d40ae0163ff41`.
- 브랜치는 `phase-2.7-living-workspace`다. 기준선은 `3d59272`이고 `origin/main`은 `242a7a6`이다.
- 기존 [PRD의 GitHub 업로드 승인 정책](PRD.md#실제-worker-연동-뒤-확인할-범위-fr-05fr-09)에 따라 로컬 커밋으로 검수 대상을 고정했다. 원격에는 올리지 않았다.
