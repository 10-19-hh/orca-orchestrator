# Integration Train 통합 순서

이 순서는 각 단계의 후보 검수와 사용자 통합 승인이 있을 때만 적용한다. P는 참조 설계이며 제품 경로의 선행 merge가 아니다. 2026-12-12 사용자가 승인한 순서 변경은 0A·0B의 로컬 누적과 검증에 한정했다. 이후 `main`(현재 `450de414`)에는 0A·0B와 함께 Plan Bootstrap·D6·감독 모드 루프 MVP가 이 순서 밖에서 반영됐고, 2026-12-20 [Decision Register D10](../../DECISION_REGISTER.md#d10--post-hoc-approval-of-direct-main-merges-decided-2026-12-20)으로 묶음별 사후 승인했다. 남은 인수 조건은 각 행에 그대로 둔다. [Stage A 종료 조건](../../ROADMAP.md#stage-a--first-useful-product)과 기존 Gate를 유지하며, 남은 단계의 main 병합은 별도 승인 대상이다.

| 순서 | 통합 단위 | 진입·종료 조건 |
|---|---|---|
| 0 | main의 CLI·TUI·공개 fixture 고정 | M에서 기존 출력·오류·exit code·권한을 대조 기준으로 저장. 계약 버전과 범위 담당자를 정한다. |
| 0A | PRD/Roadmap 정합화 `ba77961d` | 제품 기준선 `41a50d6b`에 권위 문서 4개만 적용. 요구사항 ID·정책·링크 보존 확인. **`main` 반영:** `ba77961d`(fast-forward, 2026-12-12, PR 없음), 사후 승인(D10). |
| 0B | YARD-01 R2 `8489f75d` | Windows headless 독립 검수 `5513d221`의 적용 범위를 확인하고 동일 누적 후보에서 조합 회귀 후 사용자 병합 결정. **`main` 반영:** `76b4b5f6`(2026-12-12, PR 없음)과 기록 커밋 `02e8dd00`, 사후 승인(D10). 실제 터미널·macOS/Linux `NOT RUN`, Studio R4와의 조합은 2A에서 다룬다. |
| 1 | X1-A 안전성 인수 | 기존 R3M-01·03 처리 및 R3M-02 정책 결정 조건을 유지한다. D4에 따른 IND-01·04·05 수정, APFS 확인과 독립 재인수가 필요하다. 중복 효과 차단, release 근거, snapshot@1 오류 분류·기존 명령 보존 확인. |
| 2A | Studio R4 생산자와 TUI Preview | 독립·플랫폼 인수 후 선행 통합 여부를 별도 결정한다. topology@2와 이전 입력 replay, wheel schema, 경과 시계·cache 경계, 실제 터미널 폭 대조. README 두 언어에서 현재와 계획 기능을 구별해 정리한다. |
| 2B | Graph 실행 기록 결합 | V-1·B-1과 범위 결정을 마친 후보에서 graph@1 단독 검사. X1-A 안전성 인수와 G2-R3 독립 인수 후 1단계 board 및 snapshot@1과 의미 비교. 2A와 준비를 병렬화할 수 있다. |
| 2C | D6 사후 인수 | **`main` `b5a6f28c`에 반영됨** (2026-12-15, X1-A 안전성 인수 전, 사후 승인 D10). 남은 것: CLI/TUI 인수와 공개 계약·Graph 정합성 확인을 분리하고, C-3을 `main`의 현재 의미 기준으로 확인한다. `REAPPROVE`·Windows 프로세스 귀속·GUI·POSIX 실측, 공식 HANDOFF, 독립 검수. 공개 스키마·의미 변경은 별도 계약 승인. |
| 반영됨 | Plan Bootstrap (사후 인수 대상) | `main` `b6508c83`(최종 `d46479a7`, 2026-12-14, PR 없음), 사후 승인(D10). macOS 비구분·구분 APFS 인수 PASS(`a9d0484`). 남은 것: Windows W4 결과 저장소 보존, Linux 플랫폼 인수. |
| 반영됨 | 감독 모드 루프 MVP M1–M6-1 (사후 인수 대상) | `main` PR #5–#15와 직접 병합 `34024ef2`·`1951e39d`·`ec25c5c1`·`582d1edd`(사후 승인 D10). 게이트는 [D9](../../DECISION_REGISTER.md#d9--supervised-loop-gate-decided-2026-12-20--integrated-in-main), store 경계는 [D11](../../DECISION_REGISTER.md#d11--loop-sqlite-store-boundary--m4-3m5-stage-decided-2026-12-20). 남은 것: 독립 인수, M6 실제 인수, M6-2, macOS/Linux 조합 회귀. 3단계 조합 대상에 넣을지는 이번 갱신 범위 밖이다. |
| 3 | 기존 TUI·CLI 조합 | 한 checkout에서 CLI, Console, Preview의 정상·실패·stale/unknown 상태를 같은 fixture로 비교한다. 문서만 합쳐진 상태나 개별 브랜치 테스트로 통과를 대신할 수 없다. |
| 4 | G3 GUI, 표시 전용 | 2A·2B에서 승인된 계약과 fixture를 소비하는 adapter가 필요하다. 현재 U의 Graph 단독 입력은 unavailable로 유지한다. platform/시각·에셋 권리 인수 뒤 G3 통합 여부 판단. |
| 5 | 미래 EX1 Shared Core | EX0 최종 SHA와 검수, EX1 구현 승인, migration 승인 별도. 기존 JSON/DB 이중 writer 금지. reader 호환성 → 비권위 staging → 단일 writer 전환 순서는 P를 따른다. 감독 모드 루프의 SQLite store는 EX1이 아니며, EX1이 생기면 JSON과 같은 이관 원천의 하나로 다룬다([D11](../../DECISION_REGISTER.md#d11--loop-sqlite-store-boundary--m4-3m5-stage-decided-2026-12-20)). |

Graph G2-R3, G3-R2a Part 1 독립 인수와 Plan Bootstrap 사후 인수는 병렬 진행할 수 있다. 아직 통합되지 않은 후보의 통합은 별도 승인 대상이다.

향후 README 충돌 해결은 한쪽 전체 선택을 피하고 각 언어에서 snapshot·topology·graph 버전, GUI의 실제 소비 범위와 Gate 상태를 맞춘다. 단계마다 후보와 대상 main을 다시 pin하고 실패하면 다음 단계 승격을 중단한다. 코드 통합을 되돌리는 절차와 향후 Core 운영 데이터를 되돌리는 절차는 별도다.
