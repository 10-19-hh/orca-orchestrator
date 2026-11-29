# G1 이후 Core 계약 제안

이 문서는 Core 변경을 승인하지 않는다. [Evidence Ledger 제안](evidence-ledger-proposal.md) · [Architecture Addendum v1](architecture-addendum-v1.md)

| 범위 | 명시적으로 필요한 것 | 현재 G1에서 가지 않는 결론 |
| --- | --- | --- |
| Immutable Evidence Ledger | append-only 증거 ID와 현재 선택 포인터, 증거별 digest·도구·정책 버전, 원자적 기록. 상세는 [Evidence Ledger 제안](evidence-ledger-proposal.md). | 현재 mutable 결과 슬롯을 과거 증거 이력으로 표시하거나 과거 버전을 복원하지 않는다(`historical_evidence: not_implemented`). |
| Verified Task–Agent Session binding | Dispatch·실행 ID와 Agent Session을 잇는 명시적 binding 레코드, 확인 시각과 유효 구간, scope와 mode. 아래 `topology@2`의 canonical identity를 전제로 한다. | binding이 없으면 `agent_task_binding`·`worktree_task_binding`을 `not_implemented`로 두고 Session 관계를 발행하지 않는다. 추정 연결을 만들지 않는다. |
| Execution / Handoff | 프로젝트·계획·attempt·check-run 범위의 안정적 ID, 명시 `retry_of`, 인계 이벤트 ID와 확인된 from/to 시도 및 시각. 중단·대기·종료 증거와 모델 전환을 별도 필드로 기록. | 같은 Task를 나중에 실행했다는 이유로 재시도, 담당자, 인계 방향을 만들지 않는다. |
| Structured Review | 독립 검수 ID와 실행자·검수자 구분, 명시적으로 검토한 불변 evidence 및 plan/code/base 근거, 판정·finding·유효 조건, 검토 요약의 공개 정책. 사용자 승인 기록이 특정 검수에 관한 경우에만 승인 대상 참조를 둔다. | 현 변경 검토와 사용자 승인 기록을 독립 리뷰 완료로 읽지 않는다. |
| `topology@2` | 공개 계약과 버전 호환 예시, canonical identity와 presentation identity의 의미 및 변경 규칙, scope/epoch/freshness, mode별 접근 규칙, Worktree·Dispatch→실행→Session을 확인할 binding 레코드. | provider·제목·시간·작업 잠금·단일 세션·Worktree 일치로 `ran_on`을 만들지 않는다. Dormant/Dismissed나 목록 누락을 종료 처리하지 않는다. |
| 교차 캡처 | 입력별 revision·관측 시각·scope·mode와 명시적으로 검증한 binding 적용 구간. 늦은 poll과 다른 epoch를 따로 판정하고 과거 실행 기록을 보존한다. | G1에는 topology 입력 자리를 미리 인증하거나 두 입력의 원자적 관측을 주장하는 API가 없다. |

향후 확장은 기존 Graph 인터페이스 뒤에서 별도의 검증된 binding 투영을 추가하고 Graph 버전 호환성을 검토한다. G1의 TaskBoard→Graph 함수에는 topology 계약을 끼워 넣지 않는다.
