# Lifecycle · Observation · Presentation 정책 (R2)

세 층은 서로를 대신하지 않는다. 표시가 바뀌어도 생애 주기는 바뀌지 않는다.

## 1. Lifecycle — 실제로 끝났는가

- 종료 증거로 쓰지 않는 것: PTY 종료, Worktree 제거, 목록 부재, TTL·시간 경과, 같은 pane의 다른 대화.
- 종료 증거로 인정하는 것: 합성 DEMO 단계의 명시적 선언(`demo_synthetic`)뿐이다. Live·Recorded에는 종료 전이가 없다.
- Orca `agent list`에는 세션 종료 필드가 없다(v1.4.264·1.4.280·1.4.283 소스). `capabilities.session_end`는 `degraded: true`다.
- 종료 연출(`intent = exit`)은 `lifecycle = ended`에서만 나온다.

## 2. Observation — 지금 볼 수 있는가

| 값 | 뜻 |
| --- | --- |
| `status` | `observed` 행을 관측 · `unattributed_row` 그 자리에 행이 있으나 같은 세션인지 확인 불가 · `absent` 범위가 완전한 성공 조회에 없음 · `not_covered` 범위가 그 호스트의 부재를 증명하지 못함 · `source_unavailable` 조회 실패 또는 미실행 |
| `observed_now` | 이번 수집 순번에 관측됨 |
| `last_seen_at` | 마지막으로 관측한 벽시계 시각(표시용, 순서 판단에 쓰지 않음) |
| `scope_complete` | 이번 목록이 그 호스트의 부재를 증명할 수 있는가 |
| `consecutive_misses` | 범위가 완전한 성공 조회에서 연속 미관측 횟수. 실패·불완전·`unattributed_row`는 세지 않고 초기화하지도 않는다 |

ID가 불확실한 것(`identity.basis`)과 지금 관측되지 않은 것(`observation.status`)은 별도 값이다.

## 3. Presentation — 어떻게 보일 것인가

| 값 | 조건 | 화면 |
| --- | --- | --- |
| `VISIBLE` | 이번에 관측됨 | 자리와 펫 |
| `AWAY` | 관측되지 않았고 아래 조건에 해당하지 않음 | 기존 자리 유지, 상태 미확인 |
| `DORMANT` | 아래 이유 중 하나 | 활성 사무실·방 집계·자리 계산에서 제외, 별도 목록 |
| `DISMISSED` | 사용자가 관측되지 않는 항목을 정리 | 목록에서도 숨김 |

`DORMANT` 이유:

1. `missing_in_complete_listings`: 연속 미관측 3회 이상 **그리고** 마지막 관측 후 60초 이상.
2. `superseded_at_place`: 다른 세션이 같은 자리에서 관측되었고, 이 세션이 다른 곳에 열려 있지 않음을 완전한 목록이 보여 줌. 자리 예약은 새 세션에 넘어간다.
3. `stale_unproven`: 응답은 왔지만 범위가 부재를 증명하지 못하는 조회가 10회 이상이고 30분 이상 관측되지 않음. 종료·부재의 증거가 아닌 화면 정리다.

전체 조회 장애에서는 `AWAY`를 유지하고 30분이 지나면 `stale: true`만 표시한다. 장애만으로 `DORMANT`가 되지 않는다.
다시 관측되면 어떤 상태에서든 `VISIBLE`로 돌아온다. 경과 시간은 시각 차이의 음수 부분을 버린 논리 시간으로 잰다.

`DORMANT`·`DISMISSED`에는 종료 애니메이션이 없다.

## 4. Identity · Presentation · Station

| 식별자 | 범위 | 수명 |
| --- | --- | --- |
| `identity.canonical_ref` | 모드 + (Recorded는 Runtime) + 호스트 + 종류 + Orca 세션 ID | 확정된 세션만. 같은 ID의 재사용은 구별하지 못함 |
| `session_id` | 한 tracker의 화면 기록 | 임시 → 확정 승격 때 유지. 정리(evict)되면 승격 이력은 사라짐 |
| `station_id` | 한 tracker의 방 안 물리적 자리 | 같은 pane의 새 대화가 이어 쓸 수 있음 |

## 5. 상한과 정리

값은 `topology.policy`의 `StoreLimits`·`PresentationPolicy`로 설정한다. 정리 순서: `DISMISSED` → `DORMANT`(오래된 것부터) → 보존이 끝난 합성 종료 → `AWAY`(오래된 것부터). **지금 관측 중인 기록은 지우지 않는다.** 관측량이 상한을 넘으면 초과분을 새로 들이지 않고 `capacity`에 명시한다.

정리된 세션이 다시 나타나면: 확정 ID면 `canonical_ref`는 같다. 임시에서 승격됐던 화면 ID, 도착 순서, 처음 관측 시각, 자리 예약은 복원되지 않는다.
