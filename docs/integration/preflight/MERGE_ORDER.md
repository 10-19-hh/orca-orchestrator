# Integration Train 통합 순서

이 순서는 각 단계의 후보 검수와 사용자 통합 승인이 있을 때만 적용한다. P는 참조 설계이며 제품 경로의 선행 merge가 아니다. 2026-12-12 사용자가 승인한 순서 변경은 0A·0B의 로컬 누적과 검증에 한정한다. [Stage A 종료 조건](../../ROADMAP.md#stage-a--first-useful-product)과 기존 Gate를 유지하며 main 병합은 별도 승인 대상이다.

| 순서 | 통합 단위 | 진입·종료 조건 |
|---|---|---|
| 0 | main의 CLI·TUI·공개 fixture 고정 | M에서 기존 출력·오류·exit code·권한을 대조 기준으로 저장. 계약 버전과 범위 담당자를 정한다. |
| 0A | PRD/Roadmap 정합화 `ba77961d` | 제품 기준선 `41a50d6b`에 권위 문서 4개만 적용. 요구사항 ID·정책·링크 보존 확인. |
| 0B | YARD-01 R2 `8489f75d` | Windows headless 독립 검수 `5513d221`의 적용 범위를 확인하고 동일 누적 후보에서 조합 회귀 후 사용자 병합 결정. |
| 1 | X1-A 안전성 인수 | 기존 R3M-01·03 처리 및 R3M-02 정책 결정 조건을 유지한다. D4에 따른 IND-01·04·05 수정, APFS 확인과 독립 재인수가 필요하다. 중복 효과 차단, release 근거, snapshot@1 오류 분류·기존 명령 보존 확인. |
| 2A | Studio R4 생산자와 TUI Preview | 독립·플랫폼 인수 후 선행 통합 여부를 별도 결정한다. topology@2와 이전 입력 replay, wheel schema, 경과 시계·cache 경계, 실제 터미널 폭 대조. README 두 언어에서 현재와 계획 기능을 구별해 정리한다. |
| 2B | Graph 실행 기록 결합 | V-1·B-1과 범위 결정을 마친 후보에서 graph@1 단독 검사. X1-A 안전성 인수와 G2-R3 독립 인수 후 1단계 board 및 snapshot@1과 의미 비교. 2A와 준비를 병렬화할 수 있다. |
| 2C | D6 통합 | X1-A 안전성 인수 후 CLI/TUI 인수와 공개 계약·Graph 정합성 확인을 분리하고 C-3 해결 및 별도 승인 후 통합. |
| 3 | 기존 TUI·CLI 조합 | 한 checkout에서 CLI, Console, Preview의 정상·실패·stale/unknown 상태를 같은 fixture로 비교한다. 문서만 합쳐진 상태나 개별 브랜치 테스트로 통과를 대신할 수 없다. |
| 4 | G3 GUI, 표시 전용 | 2A·2B에서 승인된 계약과 fixture를 소비하는 adapter가 필요하다. 현재 U의 Graph 단독 입력은 unavailable로 유지한다. platform/시각·에셋 권리 인수 뒤 G3 통합 여부 판단. |
| 5 | 미래 EX1 Shared Core | EX0 최종 SHA와 검수, EX1 구현 승인, migration 승인 별도. 기존 JSON/DB 이중 writer 금지. reader 호환성 → 비권위 staging → 단일 writer 전환 순서는 P를 따른다. |

Graph G2-R3, G3-R2a Part 1, Plan Bootstrap 독립 인수는 병렬 진행할 수 있다. 해당 후보의 통합은 별도 승인 대상이다.

향후 README 충돌 해결은 한쪽 전체 선택을 피하고 각 언어에서 snapshot·topology·graph 버전, GUI의 실제 소비 범위와 Gate 상태를 맞춘다. 단계마다 후보와 대상 main을 다시 pin하고 실패하면 다음 단계 승격을 중단한다. 코드 통합을 되돌리는 절차와 향후 Core 운영 데이터를 되돌리는 절차는 별도다.
