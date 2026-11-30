# N01–N13 추적표

상태: `OPEN`(미수정) · `FIXED`(실행자 수정, 독립 재검수 전). 실행자는 `RESOLVED`·PASS를 선언하지 않는다.
최초 재현은 `evidence/independent-review/`의 같은 CE다. RED/GREEN·수정 파일은 Work Package 완료 때 채운다.

| ID | 최초 재현 | 상태 | 회귀 | 수정 파일 | 남은 제한 |
| --- | --- | --- | --- | --- | --- |
| N01 | CE-01 | FIXED | RED `red-a.log` → GREEN `green-a.log`, `test_studio_r2_a.N01RepeatedRowTest` | `tracker._session_key`, `_unseen` | incarnation을 잃은 행은 동일 프로세스를 증명하지 못해 `unattributed_row`로 남는다 |
| N02 | CE-02 | FIXED | `N02OrphanTest` (9) | `parse._terminal`, `tracker._recorded_panes`·`_terminal_key`·`_open_place` | 소스 계약만 확인. 실제 orphan 응답은 관측하지 못함. 연결은 실행·종료 증거가 아님 |
| N03 | CE-03, bounded-extra | FIXED | RED `red-b.log` → GREEN `green-b.log`, `test_studio_r2_b.N03GrowthTest`·`N03CapacityTest`, `bench-before.jsonl`·`bench-after.jsonl` | `topology/policy.py`, `tracker._admit`·`_room_for`·`_drop_missing`·`_expire`·`_index`, `office.SeatBook.keep`·`rooms` | 정리된 기록은 첫 관측 시각·도착 순서·승격 이력·자리를 잃는다 |
| N04 | CE-04 | FIXED | `N04PromotionTest` (5) | `tracker._promote`·`_merge`·`_supersede` | pane+incarnation+단일 이름이 근거. 그보다 약하면 합치지 않고 자리만 넘긴다 |
| N05 | CE-05 | FIXED | `test_studio_r2_b.N05GenerationTest` | `tracker._supersede`, `office.SeatBook` | 부재를 증명하지 못하는 호스트에서는 stale 정책(30분·10회)까지 이전 자리가 남는다. 실제 `/clear`는 실행하지 않음 |
| N06 | CE-06 | FIXED | RED `red-c.log` → GREEN `green-c.log`, `test_studio_r2_c.N06HostScopeTest` | `parse._scope`·`host_kind`·`_source`, `model.SourceView.scope` | `repo list`는 계약에 scope가 없어 `not_applicable`. scope의 실제 응답은 1.4.264에서만 과거에 관측됨 |
| N07 | CE-07 | FIXED | `test_studio_r2_c.N07ExitAndConnectionTest` | `model.process_evidence`, `tracker._terminals`·`_connection`·`_process_exit` | `exitCause`·`verdict`의 실제 응답은 관측하지 못함 |
| N08 | CE-08 | FIXED | `test_studio_r2_c.N08OrderTest` | `tracker._is_late`, `feed.poll`, `discovery.collect`, `__main__.recorded_documents` | 순서 번호가 없는 입력은 시계 역행과 늦은 응답을 구별할 수 없어 더 오래된 시각을 버린다 |
| N09 | CE-09 | FIXED | `N09PlacementTest` (7) | `tracker._wkey`·`_sessions`, `document._placement` | 미확정 세션은 `worktree_id: null` |
| N10 | CE-10 | FIXED | `test_studio_r2_c.N10OpenPanelTest` | `tracker.decide_intent`·`_open_place` | 세션이 잠든 pane과 닫힌 pane은 이 조회로 구별할 수 없음 |
| N11 | CE-11 | FIXED | `test_studio_r2_d.VersionTest`·`SchemaTest`·`NamespaceTest`·`ModeGoldenTest`. RED는 CE-11(같은 이름·다른 의미)과 `red-d.log`(계약 모듈 부재). 스키마는 외부 `jsonschema`로 교차 확인 | `topology-v2.schema.json`, `topology/contract.py`, `document.py`, `workspace-topology-v2.md` | v1 변환 없음. 로컬 `worktree_id`는 모드 사이에서 같다 |
| N12 | 재검수 보고 §2 | FIXED | `test_studio_r2_e.EvidenceTest`, `red-*.log`·`green-*.log`, `topology_v2_modes`(직접 작성한 기대값), `every_string_slot` 전수 주입 | `tests/test_studio_r2_*.py`, `tests/json_schema_mini.py`, `docs/studio-r2/evidence/` | RED 일부는 새 필드·모듈이 없어서 난 오류다. 결함 자체의 재현은 같은 번호의 CE가 근거다 |
| N13 | CE-13 | FIXED | RED `red-e.log` → GREEN `green-e.log`, `test_studio_r2_e.ShareableByDefaultTest`·`ValuePolicyTest`·`ExecutableBoundaryTest` | `document.py`(disclosure·`looks_secret`), `discovery.resolve_git`·`AbsoluteExecutableRunner`, `feed.py`, `__main__.py` | 공개 ID는 결정적 가명. 지정된 실행 파일은 신뢰하고 검증하지 않음. 정규식은 비밀 제거를 보장하지 않음 |
