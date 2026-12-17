# M6 인수 PRD · 공유용 루프 상태 요약

운영자가 작업 경로나 실행 기록을 공개하지 않고 현재 단계와 작업 수만 동료에게 전달할 수 있게 한다. 이 문서는 실제 인수에서 Worker가 구현할 범위다.

## M6-R1 공유용 상태 요약

src/orca_orchestrator/loop/summary.py의 summary_document(st)로 schema(orca-orchestrator/loop-summary@1), phase(현재 단계), started_count(시작한 작업 수), approved_count(승인한 작업 수) 네 키만 반환한다. 세션이 없으면 idle과 정수 0 두 개다. 순수 함수와 tests/test_loop_summary.py의 회귀 시험을 작성한다.

## M6-R2 필드 제한과 개인정보 보호

저장 경로·계정·모델·작업 ID·실행 ID·이벤트·메모·지적 본문을 출력하지 않는다. 비밀 표식이 든 가짜 상태를 넣고 키 집합과 직렬화 결과를 검사한다. 입력 상태를 바꾸지 않는다.

## M6-R3 읽기 전용 CLI와 호환성

loop status --json --summary에서 기존 visible_state를 summary_document에 전달해 UTF-8 JSON 한 개를 출력한다. --summary 단독은 종료 코드 2로 거부한다. 기존 status와 status --json 출력을 보존한다. JSON과 SQLite 양쪽에 같은 고정 상태를 넣고 요약 결과 일치와 쓰기·실제 Provider 호출 0건을 tests/test_loop_summary_cli.py로 검증한다.

## 실행 순서와 완료 기준

1. M6-1에서 R1과 R2의 순수 함수와 시험을 구현한다.
2. M6-2에서 R3을 연결한다. 온라인 조회나 저장소 마이그레이션은 하지 않는다.
3. 각 작업에서 전체 단위 시험과 독립 리뷰를 통과하고 사람이 승인한다. 두 작업 뒤 선행 시험도 현재 코드 기준으로 통과해야 한다.

예상 출력은 `{"schema":"orca-orchestrator/loop-summary@1","phase":"approval_pending","started_count":1,"approved_count":0}`이다.
GUI·TUI·snapshot@1, 스케줄링, 과금 확인 정책과 기존 테스트의 판정 기준은 변경하지 않는다.
