# M3-3 수용 시험 · X1-A 이관 목록

이 목록은 MVP_PLAN M3-3의 ‘M2-3 X1-A 시험 전부 통과’ 조건이다.

출처는 `fix/dispatch-safety-x1a-r4`의 `ab78aceffefc5c97a59f0e139a9e2865b7ec4e10`이다. 아래 59개 행은 M3 SQLite에서 검증할 기대값이다. 시작 횟수는 fake Worker 시작 호출만 센다. 상태와 이력은 SQLite에서 다시 읽고 레거시 원본은 파일 바이트로 대조한다.

D4에서 같은 checkout·plan·Task의 별개 결과 파일은 독립된 실행 권한을 주지 않는다. R3의 파일 구분과 R4의 미종료 Task 중복 차단을 모두 검증한다.

## `tests/test_dispatch_safety_x1a.py` (21개)

| 클래스·시험 | 막는 실패 | M3 SQLite 수용 기준 |
|---|---|---|
| `DispatchRecordingTest.test_claim_creation_write_error_blocks_send` | claim 생성 실패 | 생성 쓰기를 실패시키면 attempt가 남지 않고 시작은 0회다. |
| `DispatchRecordingTest.test_required_update_error_blocks_send` | 필수 갱신 실패 | 미갱신 claim에는 run이 없고 시작은 0회이며 정상 close 뒤 ENDED다. |
| `DispatchRecordingTest.test_atomic_file_replace_error_blocks_send` | 원자 치환 실패 | 원자적 반영에 실패하면 시작은 0회이고 부분 run이나 임시 산출물이 남지 않는다. |
| `DispatchRecordingTest.test_fsync_error_blocks_send` | fsync 오류 | 동기화 실패 시 run을 기록하지 않고 시작을 0회로 유지한다. |
| `DispatchRecordingTest.test_handoff_lock_contention_blocks_send` | HANDOFF 잠금 경합 | 쓰기 잠금을 얻지 못하면 run 없이 시작을 거부한다. |
| `DispatchRecordingTest.test_corrupt_record_is_not_replaced` | 손상 이력 덮어쓰기 | 손상된 JSON·UTF-8 원본을 그대로 보존하고 시작하지 않는다. |
| `DispatchRecordingTest.test_missing_attempt_is_not_recreated_by_start` | attempt 임의 복원 | 누락된 attempt를 시작 요청으로 재생성하지 않고 전송을 거부한다. |
| `DispatchRecordingTest.test_inaccessible_record_blocks_send` | 기록 접근 실패 | 기록을 열 수 없으면 시작은 0회이고 run이 생기지 않는다. |
| `DispatchRecordingTest.test_unconfirmed_write_blocks_send_even_when_file_was_replaced` | 반영 후 확인 오류 | 시작은 0회이며 ID와 종료값이 없는 표식을 UNKNOWN으로 유지하고 재claim을 거부한다. |
| `DispatchRecordingTest.test_write_that_cannot_be_read_back_blocks_send` | 재조회 불일치 | 쓰기 성공 응답 뒤 재조회에서 run이 없으면 시작을 거부한다. |
| `DispatchRecordingTest.test_released_claim_cannot_send` | 해제된 claim 재사용 | 소유권을 놓은 claim으로 시작할 수 없다. |
| `DispatchRecordingTest.test_same_task_has_one_active_sender` | 동일 Task 중복 전송 | 전송 중 RUNNING과 ID 없는 표식을 읽을 수 있고 경쟁 claim은 BUSY이며 같은 claim 재사용까지 합쳐 시작은 1회다. |
| `DispatchRecordingTest.test_post_send_write_failure_leaves_unknown_without_replay` | 응답 저장 실패 | 시작 1회 뒤 경고와 UNKNOWN을 반환하고 ID 없는 기록을 유지하며 재claim을 거부한다. |
| `DispatchRecordingTest.test_timeout_keeps_reassignment_blocked_without_a_synthetic_id` | timeout 뒤 가짜 ID | 시작 1회 뒤 ID 없이 UNKNOWN을 저장하고 조회 0회와 UNRESOLVED 차단을 유지한다. |
| `ObservationOrderingTest.test_late_running_failed_and_duplicate_exit_do_not_replace_exit` | 종료 관측 덮어쓰기 | 늦은 RUNNING·조회 실패·중복 종료를 채택하지 않고 EXITED를 유지하며 outcome을 추정하지 않는다. |
| `ObservationOrderingTest.test_same_second_newer_response_wins_without_comparing_text_or_clock` | 동일 초 응답 역전 | 같은 초에 도착한 응답은 문구와 무관하게 최신 요청의 finishing만 남긴다. |
| `ObservationOrderingTest.test_newer_request_still_wins_when_older_response_commits_first` | 먼저 커밋된 구응답 고착 | 이전 RUNNING이 먼저 반영돼도 새 요청이 완료되면 finishing이 된다. |
| `ObservationOrderingTest.test_clock_rollback_does_not_change_request_order` | 시계 역행 | 시각이 과거인 최신 요청의 finishing과 해당 관측 시각을 저장한다. |
| `ObservationOrderingTest.test_old_attempt_is_ignored_and_new_attempt_can_be_running` | 이전 세대 혼입 | Dispatch ID를 재사용해도 이전 응답을 무시하고 해결된 이전 행과 새 RUNNING을 보존한다. |
| `ObservationOrderingTest.test_claim_close_preserves_exit_that_was_observed_before_close` | claim 종료 경합 | close 전에 관측한 EXITED를 보존하고 run 종료값이나 해결 여부를 임의로 확정하지 않는다. |
| `ObservationOrderingTest.test_newer_query_failure_keeps_last_observation_and_blocks_reclaim` | 조회 실패 은폐 | 최신 조회 실패 시 UNKNOWN과 실패 표시 및 직전 running을 보존하고 재claim을 막는다. |

## `tests/test_dispatch_safety_x1a_r2.py` (13개)

| 클래스·시험 | 막는 실패 | M3 SQLite 수용 기준 |
|---|---|---|
| `StoreIdentityTest.test_relative_absolute_case_separators_and_missing_legacy_name` | 결과 경로 별칭 | 상대·절대·상위 경로·확장자 생략과 Windows 대소문자·구분자 변형으로 경합하고 재시도해도 총 1회만 시작한다. |
| `StoreIdentityTest.test_first_results_write_keeps_existing_execution_history` | 첫 결과 파일 생성 | Windows에서 기존 실행 뒤 처음 .JSON을 작성해도 미해결 이력으로 재claim을 막는다. |
| `StoreIdentityTest.test_file_symlink` | 파일 symlink | 파일 링크와 대상 경로의 경쟁 및 재시도를 합쳐 1회만 시작한다. |
| `StoreIdentityTest.test_existing_directory_symlink_without_creation_privilege` | 디렉터리 symlink | Windows 기존 디렉터리 링크와 실제 경로로 경쟁하고 재시도해도 총 1회만 시작한다. |
| `StoreIdentityTest.test_directory_junction` | junction 경계 | Windows junction과 원본을 통한 경쟁 및 재시도를 합쳐 1회만 시작한다. |
| `StoreIdentityTest.test_hardlinks_refused_before_start` | hard link 우회 | 하드 링크 양쪽 모두 시작 전에 거부하여 총 0회다. |
| `StoreIdentityTest.test_linked_git_worktrees_with_distinct_execution_stores` | worktree 과잉 차단 | 별도 실행 저장소를 둔 linked worktree마다 서로 다른 attempt로 1회씩 허용하고 각각 재claim을 막는다. |
| `LifecycleAndDisclosureTest.test_legacy_record_is_readable_and_needs_fresh_exit_evidence` | 레거시 HANDOFF 오판 | 기존 EXITED는 원문을 유지하며 UNKNOWN으로 취급하고 새 종료 증거를 얻은 뒤에만 두 번째 시작을 허용한다. |
| `LifecycleAndDisclosureTest.test_proof_is_bound_to_attempt_dispatch_and_orca_run` | 종료 증거 오연결 | attempt·Dispatch·Orca run 또는 종료 증거 필드가 어긋나면 재claim을 거부한다. |
| `LifecycleAndDisclosureTest.test_incomplete_exit_is_unknown_and_retains_claim` | 불완전한 종료 | 불완전한 종료 응답은 UNKNOWN으로 처리하고 기존 claim을 유지한다. |
| `LifecycleAndDisclosureTest.test_terminal_proof_precedes_newer_nonterminal_for_same_generation` | 종료 증거 순위 역전 | 같은 세대의 늦은 확정 종료는 최신 비종료보다 우선하며 중복 종료는 무시한다. |
| `LifecycleAndDisclosureTest.test_multitask_query_reserves_at_each_read` | 다중 Task 순번 선점 | 각 조회 직전에 순번을 예약해 중첩 조회에서도 T-2의 EXITED를 반환하고 저장한다. |
| `LifecycleAndDisclosureTest.test_worker_errors_stay_out_of_entire_public_snapshot` | Worker 오류 노출 | 시작·조회 오류 표식이 공개 snapshot@1 전체에서 검출되지 않고 recovery Task는 남는다. |

## `tests/test_dispatch_safety_x1a_r3.py` (9개)

| 클래스·시험 | 막는 실패 | M3 SQLite 수용 기준 |
|---|---|---|
| `StoredFlowMessageTest.test_flow_status_written_by_2d21f27_stays_local` | 구버전 flow 유출 | 2d21f27의 로컬 원본을 보존하고 공개 출력에는 오류 표식·호스트 없이 unresolved와 T-1의 check_run을 유지한다. |
| `StoredFlowMessageTest.test_every_record_stop_kind_is_fixed_text` | 기록 기반 중단 사유 유출 | 각 중단 종류를 유지하며 공개 문구는 고정하고 오류 표식과 저장소 경로를 숨긴다. |
| `StoredFlowMessageTest.test_local_verification_stops_keep_their_message` | 로컬 검증 문구 손실 | 로컬 검증 중단의 공개 메시지는 원래 검증 문구를 유지한다. |
| `StoredFlowMessageTest.test_stops_written_by_this_build` | 현행 flow 유출 | 현행 빌드가 쓴 중단은 공개 상태에 unresolved로 남고 오류 표식은 노출되지 않는다. |
| `ExtensionCaseSemanticsTest.test_alias_resolves_to_the_stored_spelling` | 확장자 별칭 분리 | 대소문자 비구분 환경에서 별칭은 저장된 results.json 철자와 같은 기록·잠금·HANDOFF를 사용한다. |
| `ExtensionCaseSemanticsTest.test_missing_results_file_takes_only_the_plain_spelling` | 미생성 결과 이름 혼동 | 결과 파일이 없으면 .json을 허용하고 .JSON은 거부한다. |
| `NativeIdentityTest.test_extension_case_alias` | 네이티브 대소문자 | 같은 파일이면 기록과 잠금을 공유하고 구분형 POSIX는 별개로 유지하며 구분형 Windows는 양쪽을 거부한다. |
| `NativeIdentityTest.test_unicode_normalization_alias` | Unicode 정규화 | NFC와 NFD가 같은 파일이면 기록과 잠금을 공유하고 별개 파일이면 분리한다. |
| `NativeIdentityTest.test_extension_case_race_starts_at_most_once_for_the_task` | 확장자 경쟁 | results.json과 results.JSON으로 두 프로세스가 같은 Task를 요청하면 경쟁자는 거부되고 총 1회만 시작한다. |

## `tests/test_dispatch_safety_x1a_r4.py` (16개)

| 클래스·시험 | 막는 실패 | M3 SQLite 수용 기준 |
|---|---|---|
| `RenameSafetyTest.test_distinct_sibling_unknown_preserves_unresolved_history` | 별도 결과 파일과 UNKNOWN | 같은 checkout의 다른 결과 파일로 재시도해도 시작은 총 1회이며 미해결 HANDOFF 원본 바이트를 보존한다. |
| `RenameSafetyTest.test_distinct_sibling_running_then_confirmed_exit` | 별도 결과 파일과 RUNNING | 실행 중 다른 파일로 시작을 거부하고 원래 실행의 종료를 확인한 뒤 총 2회까지 허용한다. |
| `RenameSafetyTest.test_case_alias_of_legacy_record_is_discovered` | 레거시 HANDOFF 대소문자 | 비구분 볼륨에서 철자만 바뀐 기록도 발견하여 중복 시작을 거부하고 원본 바이트를 보존한다. |
| `RenameSafetyTest.test_arbitrary_rename_unknown` | UNKNOWN 중 rename | 결과 파일을 임의 이름으로 옮겨도 미해결 Task를 다시 시작하지 않는다. |
| `RenameSafetyTest.test_case_only_rename_running` | RUNNING 중 대소문자 변경 | 결과 파일의 대소문자만 바꿔도 실행 중인 Task의 추가 시작을 거부한다. |
| `RenameSafetyTest.test_recreation_after_removal` | 삭제 후 재생성 | 원본 삭제 뒤 다른 이름으로 빈 결과를 만들어도 추가 시작을 거부한다. |
| `RenameSafetyTest.test_atomic_replacement` | 원자 교체 | 빈 파일로 원자 교체해도 기존 실행 이력이 추가 시작을 막는다. |
| `RenameSafetyTest.test_rename_into_another_directory` | 디렉터리 경계 | 결과를 tests/moved.json으로 옮겨도 같은 Task의 추가 시작을 거부한다. |
| `RenameSafetyTest.test_multiple_legacy_histories` | 복수 레거시 HANDOFF | 이름을 바꾼 이력과 빈 이력이 공존하면 빈 이력을 근거로 재시작하지 않는다. |
| `RenameSafetyTest.test_unreadable_legacy_is_preserved` | 손상된 레거시 HANDOFF | 읽을 수 없는 예전 파일을 그대로 보존하고 시작은 0회다. |
| `RenameSafetyTest.test_unreadable_foreign_name_stays_local` | 다른 HANDOFF 이름 유출 | 손상된 다른 기록의 파일명 표식은 공개하지 않고 unresolved만 표시한다. |
| `RenameSafetyTest.test_rename_cannot_hide_history_behind_invalid_git_marker` | 잘못된 Git 경계 | 결과를 tests/.git으로 옮긴 뒤 새 결과 경로를 지정해도 기존 이력을 우회할 수 없다. |
| `RenameSafetyTest.test_external_local_claim_remains_visible_to_worker` | 외부 로컬 claim 누락 | 외부 경로의 미종료 claim은 잠금 해제 뒤에도 시작을 막고 중단 확인 뒤 1회 허용한다. |
| `RenameSafetyTest.test_confirmed_exit_allows_new_name` | 종료 후 과잉 차단 | 확정 종료 뒤 새 이름으로 다시 시작할 수 있어 총 2회다. |
| `RenameSafetyTest.test_other_task_and_repository_can_start` | 실행 범위 과잉 차단 | 기존 실행과 다른 Task 및 별도 저장소의 실행을 각각 허용하여 총 3회다. |
| `RenameSafetyTest.test_rename_while_owner_sending` | 전송 중 rename 경쟁 | 소유 프로세스의 전송 중 이름을 바꿔도 경쟁자는 거부되고 두 프로세스 합계 1회만 시작한다. |

## 시험 ID → 시험 함수 (M3-3 이관)

59개를 모두 `tests/test_store_x1a.py`에 같은 클래스·시험 이름으로 옮겼다. 결과는 Windows 11, Python 3.11, NTFS(대소문자 비구분) 기준이다.
실행: `python -m unittest discover -s tests -p test_store_x1a.py`

JSON 기록의 말은 SQLite에서 이렇게 읽는다.

| 원래 기대값 | SQLite에서 확인하는 것 |
|---|---|
| 전송 전 기록된 RUNNING·ID 없는 표식 | `runs.state = dispatching`, `dispatch_id` NULL, `command_receipts`에 전송 의도 |
| UNKNOWN | 응답 없음 `timeout`, 알 수 없는 응답 `lost`, 재시작·가져오기 `reconcile` (모두 활성, 재배정 거부) |
| ENDED·해결된 행 | `cancelled` (`ended_at` 있음) |
| BUSY / UNRESOLVED | `DispatchRefused.kind`의 `busy` / `unresolved`, 다른 프로세스가 store를 열고 있으면 `WriterLockedError` |
| 결과 파일 별칭 | `store.db` 별칭. 같은 파일이면 같은 잠금, 새로 만드는 이름은 거부 |

| 시험 ID | 시험 함수 (`tests/test_store_x1a.py`) | 결과 |
|---|---|---|
| `DispatchRecordingTest.test_claim_creation_write_error_blocks_send` | `DispatchRecordingTest.test_claim_creation_write_error_blocks_send` | 통과 |
| `DispatchRecordingTest.test_required_update_error_blocks_send` | `DispatchRecordingTest.test_required_update_error_blocks_send` | 통과 |
| `DispatchRecordingTest.test_atomic_file_replace_error_blocks_send` | `DispatchRecordingTest.test_atomic_file_replace_error_blocks_send` | 통과 |
| `DispatchRecordingTest.test_fsync_error_blocks_send` | `DispatchRecordingTest.test_fsync_error_blocks_send` | 통과 |
| `DispatchRecordingTest.test_handoff_lock_contention_blocks_send` | `DispatchRecordingTest.test_handoff_lock_contention_blocks_send` | 통과 |
| `DispatchRecordingTest.test_corrupt_record_is_not_replaced` | `DispatchRecordingTest.test_corrupt_record_is_not_replaced` | 통과 |
| `DispatchRecordingTest.test_missing_attempt_is_not_recreated_by_start` | `DispatchRecordingTest.test_missing_attempt_is_not_recreated_by_start` | 통과 |
| `DispatchRecordingTest.test_inaccessible_record_blocks_send` | `DispatchRecordingTest.test_inaccessible_record_blocks_send` | 통과 |
| `DispatchRecordingTest.test_unconfirmed_write_blocks_send_even_when_file_was_replaced` | `DispatchRecordingTest.test_unconfirmed_write_blocks_send_even_when_file_was_replaced` | 통과 |
| `DispatchRecordingTest.test_write_that_cannot_be_read_back_blocks_send` | `DispatchRecordingTest.test_write_that_cannot_be_read_back_blocks_send` | 통과 |
| `DispatchRecordingTest.test_released_claim_cannot_send` | `DispatchRecordingTest.test_released_claim_cannot_send` | 통과 |
| `DispatchRecordingTest.test_same_task_has_one_active_sender` | `DispatchRecordingTest.test_same_task_has_one_active_sender` | 통과 |
| `DispatchRecordingTest.test_post_send_write_failure_leaves_unknown_without_replay` | `DispatchRecordingTest.test_post_send_write_failure_leaves_unknown_without_replay` | 통과 |
| `DispatchRecordingTest.test_timeout_keeps_reassignment_blocked_without_a_synthetic_id` | `DispatchRecordingTest.test_timeout_keeps_reassignment_blocked_without_a_synthetic_id` | 통과 |
| `ObservationOrderingTest.test_late_running_failed_and_duplicate_exit_do_not_replace_exit` | `ObservationOrderingTest.test_late_running_failed_and_duplicate_exit_do_not_replace_exit` | 통과 |
| `ObservationOrderingTest.test_same_second_newer_response_wins_without_comparing_text_or_clock` | `ObservationOrderingTest.test_same_second_newer_response_wins_without_comparing_text_or_clock` | 통과 |
| `ObservationOrderingTest.test_newer_request_still_wins_when_older_response_commits_first` | `ObservationOrderingTest.test_newer_request_still_wins_when_older_response_commits_first` | 통과 |
| `ObservationOrderingTest.test_clock_rollback_does_not_change_request_order` | `ObservationOrderingTest.test_clock_rollback_does_not_change_request_order` | 통과 |
| `ObservationOrderingTest.test_old_attempt_is_ignored_and_new_attempt_can_be_running` | `ObservationOrderingTest.test_old_attempt_is_ignored_and_new_attempt_can_be_running` | 통과 |
| `ObservationOrderingTest.test_claim_close_preserves_exit_that_was_observed_before_close` | `ObservationOrderingTest.test_claim_close_preserves_exit_that_was_observed_before_close` | 통과 |
| `ObservationOrderingTest.test_newer_query_failure_keeps_last_observation_and_blocks_reclaim` | `ObservationOrderingTest.test_newer_query_failure_keeps_last_observation_and_blocks_reclaim` | 통과 |
| `StoreIdentityTest.test_relative_absolute_case_separators_and_missing_legacy_name` | `StoreIdentityTest.test_relative_absolute_case_separators_and_missing_legacy_name` | 통과 |
| `StoreIdentityTest.test_first_results_write_keeps_existing_execution_history` | `StoreIdentityTest.test_first_results_write_keeps_existing_execution_history` | 통과 |
| `StoreIdentityTest.test_file_symlink` | `StoreIdentityTest.test_file_symlink` | SKIP (이 PC에 symlink 생성 권한 없음) |
| `StoreIdentityTest.test_existing_directory_symlink_without_creation_privilege` | `StoreIdentityTest.test_existing_directory_symlink_without_creation_privilege` | 통과 |
| `StoreIdentityTest.test_directory_junction` | `StoreIdentityTest.test_directory_junction` | 통과 |
| `StoreIdentityTest.test_hardlinks_refused_before_start` | `StoreIdentityTest.test_hardlinks_refused_before_start` | 통과 |
| `StoreIdentityTest.test_linked_git_worktrees_with_distinct_execution_stores` | `StoreIdentityTest.test_linked_git_worktrees_with_distinct_execution_stores` | 통과 |
| `LifecycleAndDisclosureTest.test_legacy_record_is_readable_and_needs_fresh_exit_evidence` | `LifecycleAndDisclosureTest.test_legacy_record_is_readable_and_needs_fresh_exit_evidence` | 통과 |
| `LifecycleAndDisclosureTest.test_proof_is_bound_to_attempt_dispatch_and_orca_run` | `LifecycleAndDisclosureTest.test_proof_is_bound_to_attempt_dispatch_and_orca_run` | 통과 |
| `LifecycleAndDisclosureTest.test_incomplete_exit_is_unknown_and_retains_claim` | `LifecycleAndDisclosureTest.test_incomplete_exit_is_unknown_and_retains_claim` | 통과 |
| `LifecycleAndDisclosureTest.test_terminal_proof_precedes_newer_nonterminal_for_same_generation` | `LifecycleAndDisclosureTest.test_terminal_proof_precedes_newer_nonterminal_for_same_generation` | 통과 |
| `LifecycleAndDisclosureTest.test_multitask_query_reserves_at_each_read` | `LifecycleAndDisclosureTest.test_multitask_query_reserves_at_each_read` | 통과 |
| `LifecycleAndDisclosureTest.test_worker_errors_stay_out_of_entire_public_snapshot` | `LifecycleAndDisclosureTest.test_worker_errors_stay_out_of_entire_public_snapshot` | 통과 |
| `StoredFlowMessageTest.test_flow_status_written_by_2d21f27_stays_local` | `StoredFlowMessageTest.test_flow_status_written_by_2d21f27_stays_local` | 통과 |
| `StoredFlowMessageTest.test_every_record_stop_kind_is_fixed_text` | `StoredFlowMessageTest.test_every_record_stop_kind_is_fixed_text` | 통과 |
| `StoredFlowMessageTest.test_local_verification_stops_keep_their_message` | `StoredFlowMessageTest.test_local_verification_stops_keep_their_message` | 통과 |
| `StoredFlowMessageTest.test_stops_written_by_this_build` | `StoredFlowMessageTest.test_stops_written_by_this_build` | 통과 |
| `ExtensionCaseSemanticsTest.test_alias_resolves_to_the_stored_spelling` | `ExtensionCaseSemanticsTest.test_alias_resolves_to_the_stored_spelling` | 통과 |
| `ExtensionCaseSemanticsTest.test_missing_results_file_takes_only_the_plain_spelling` | `ExtensionCaseSemanticsTest.test_missing_results_file_takes_only_the_plain_spelling` | 통과 |
| `NativeIdentityTest.test_extension_case_alias` | `NativeIdentityTest.test_extension_case_alias` | 통과 (대소문자 비구분 NTFS 분기) |
| `NativeIdentityTest.test_unicode_normalization_alias` | `NativeIdentityTest.test_unicode_normalization_alias` | 통과 (NFC·NFD가 다른 파일인 분기) |
| `NativeIdentityTest.test_extension_case_race_starts_at_most_once_for_the_task` | `NativeIdentityTest.test_extension_case_race_starts_at_most_once_for_the_task` | 통과 |
| `RenameSafetyTest.test_distinct_sibling_unknown_preserves_unresolved_history` | `RenameSafetyTest.test_distinct_sibling_unknown_preserves_unresolved_history` | 통과 |
| `RenameSafetyTest.test_distinct_sibling_running_then_confirmed_exit` | `RenameSafetyTest.test_distinct_sibling_running_then_confirmed_exit` | 통과 |
| `RenameSafetyTest.test_case_alias_of_legacy_record_is_discovered` | `RenameSafetyTest.test_case_alias_of_legacy_record_is_discovered` | 통과 |
| `RenameSafetyTest.test_arbitrary_rename_unknown` | `RenameSafetyTest.test_arbitrary_rename_unknown` | 통과 |
| `RenameSafetyTest.test_case_only_rename_running` | `RenameSafetyTest.test_case_only_rename_running` | 통과 |
| `RenameSafetyTest.test_recreation_after_removal` | `RenameSafetyTest.test_recreation_after_removal` | 통과 |
| `RenameSafetyTest.test_atomic_replacement` | `RenameSafetyTest.test_atomic_replacement` | 통과 |
| `RenameSafetyTest.test_rename_into_another_directory` | `RenameSafetyTest.test_rename_into_another_directory` | 통과 |
| `RenameSafetyTest.test_multiple_legacy_histories` | `RenameSafetyTest.test_multiple_legacy_histories` | 통과 |
| `RenameSafetyTest.test_unreadable_legacy_is_preserved` | `RenameSafetyTest.test_unreadable_legacy_is_preserved` | 통과 |
| `RenameSafetyTest.test_unreadable_foreign_name_stays_local` | `RenameSafetyTest.test_unreadable_foreign_name_stays_local` | 통과 |
| `RenameSafetyTest.test_rename_cannot_hide_history_behind_invalid_git_marker` | `RenameSafetyTest.test_rename_cannot_hide_history_behind_invalid_git_marker` | 통과 |
| `RenameSafetyTest.test_external_local_claim_remains_visible_to_worker` | `RenameSafetyTest.test_external_local_claim_remains_visible_to_worker` | 통과 |
| `RenameSafetyTest.test_confirmed_exit_allows_new_name` | `RenameSafetyTest.test_confirmed_exit_allows_new_name` | 통과 |
| `RenameSafetyTest.test_other_task_and_repository_can_start` | `RenameSafetyTest.test_other_task_and_repository_can_start` | 통과 |
| `RenameSafetyTest.test_rename_while_owner_sending` | `RenameSafetyTest.test_rename_while_owner_sending` | 통과 |
| IND-01 | `IndependentCounterexampleTest.test_ind_01_retargeted_junction_does_not_move_an_open_claim` | 통과 (Windows 전용) |
| IND-01 | `IndependentCounterexampleTest.test_ind_01_folder_replaced_during_a_claim_cannot_take_the_start` | 통과 (Windows 분기: 열린 store가 있는 폴더는 OS가 이름 변경을 거부) |
| IND-01 | `IndependentCounterexampleTest.test_ind_01_folder_replaced_between_check_and_lock_is_refused` | 통과 |
| IND-02 | `IndependentCounterexampleTest.test_ind_02_live_owner_is_found_through_any_spelling_of_its_record` | 통과 |
| IND-02 | `IndependentCounterexampleTest.test_ind_02_store_lock_is_shared_by_case_variants` | 통과 |

- **IND-01** (claim 도중 경로·junction이 다른 폴더로 바뀌어 2회 시작): writer는 열 때 폴더·DB·잠금 파일의 파일 ID를 기억하고 쓰기마다 비교한다.
- **IND-02** (접미사 대소문자가 다른 기록에서 소유자 잠금을 못 찾음): 접미사를 대소문자와 무관하게 떼어 같은 잠금 파일을 찾는다.
- 남은 확인: 구분형 볼륨(Linux, macOS APFS, Windows 구분형 폴더) 분기, Windows 파일 symlink, 전원 손실, 독립 검수.
  위 표의 통과는 작성자 실행 결과이며 `ab78ace` 후보의 판정을 바꾸지 않는다.

## 미해결 경계와 판정 근거

경로는 후보의 `docs/core-reliability/` 기준이다. 원판 `x1a/` 두 문서에서 NOT RUN·BLOCKED라는 명시적 판정은 확인 못 함. 후속 라운드 기록과 현재 브랜치의 독립 검수 요약을 따로 표시했다.

| 근거 | 상태 | 남은 확인 사항 |
|---|---|---|
| x1a/FINDING_MATRIX.md · X-F01~03, 02~05, 07~08 | 독립 검수 대기·후속 | 기록 실패와 관측 순서는 작성자 검증이다. ID 없는 원래 실행 복구, PREPARED/CALLING 재시작, DB intent/outbox 경합과 Ledger 결과 채택은 후속 범위다. |
| x1a/FINDING_MATRIX.md · 09~13, 15 | 미실행·후속 | Evidence metadata 중단, Artifact 실패, 승인 후 Evidence 교체, 레거시 이관 중단은 해당 제품 경로에서 실행하지 않았다. 09·12의 신규 digest 정책은 E1에서 확인한다. |
| x1a/VERIFICATION.md | 범위 제한 | 임시 JSON과 fake를 사용했다. X0 원본 프로브 4개 중 2개는 옛 결함을 전제로 오류가 났다. 수정 후 신규 21개 통과와 구분한다. |
| x1a-r2/VERIFICATION.md, x1a-r4/VERIFICATION.md | SKIP | Windows 파일 symlink 생성 권한 부족으로 전용 시험을 건너뛰었다. 디렉터리 링크와 junction 통과로 대체할 수 없다. |
| x1a-r3/FINDING_MATRIX.md 및 VERIFICATION.md | NOT RUN | 정규화 비구분 볼륨, 구분형 POSIX 별개 파일 분기, Linux, Windows 구분형 디렉터리, OS crash·전원 손실, 네트워크 파일시스템과 Live Acceptance는 R3에서 미실행이다. |
| x1a-r4/FINDING_MATRIX.md 및 VERIFICATION.md | NOT RUN | macOS APFS 구분·비구분 양쪽의 실제 R2 writer 이력과 R4 경쟁, 통합 GUI 실기, 실제 Worker 및 독립 인수가 남았다. Windows 재생은 APFS 실측에 포함하지 않는다. |
| x1a-r4/FINDING_MATRIX.md · N02·N03 | Gate CLOSED | 이전 distinct_sibling_file 프로브의 파일별 1회 기대는 합계 1회로 FAIL이다. D4는 미종료 중 합계 1회를 요구한다. 독립 실행 의도 등록은 EX1 이후이며 raw Dispatch ID 외부 공개 승인은 없다. |
| [Integration Board](../INTEGRATION_BOARD.md) · 기준 HEAD 7a80bfd의 R4 백업본 | BLOCKED | IND-01·IND-02 반례가 제기됐다. 후보 네 파일에서 두 반례의 직접 재현 메서드와 개별 대응 관계는 확인 못 함. rename·경로 경계 시험 통과만으로 해소 판정을 내리지 않는다. 후속 표적 수정본의 판정은 이 후보에 적용하지 않는다. |
