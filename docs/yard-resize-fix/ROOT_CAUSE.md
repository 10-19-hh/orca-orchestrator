# YARD-01 원인

원격 main `41a50d6b9145ec820e59d7bbd81f10c7b2ae8fce`에서 Graph G1 `d56a6a2`의 보고와 같은 순서 의존성을 확인했다. 두 커밋 사이 YardView와 해당 테스트에는 차이가 없다. [G1 원문](../graph-foundation/g1-implementation-report.md)

| 시점 | 기준선의 동작 |
|---|---|
| Screen이 먼저 Resize 처리 | YardScreen._apply_size → _paint → place_bubble에서 이전 YardView의 펫 위치와 폭으로 말풍선을 배치한다. |
| View가 Resize 처리 | 이벤트 크기로 Layout을 교체하고 펫을 새 경계 안에 배치한다. redraw(force=True)가 strip을 교체한 뒤 refresh에서 조기 반환해 말풍선 좌표는 갱신되지 않는다. |
| 다음 일반 프레임 | redraw가 마지막까지 실행되어 place_bubble을 호출한다. 타이머가 정지한 화면에서는 이 복구 시점을 기대할 수 없다. |

두 번째 경로는 캐시에서 확인했다. Textual 8.2.8의 Widget.size는 현재 content_region의 크기를 반환한다. compositor가 새 크기로 줄을 요청해도 render_line은 기존 strip 목록이 비었을 때만 프레임을 만들었다. 그리고 _rows는 현재 위젯 폭으로 strip 길이를 선언하면서 event에서 저장한 이전 geom으로 픽셀을 합성할 수 있었다. 폭 메타데이터, 실제 셀 수, 펫 위치에 서로 다른 크기가 쓰일 여지가 있었다.

기존 Pilot 시험은 실제 resize 후 pause하고, 화면 안의 타깃과 클릭 동작을 확인한다. 다음 tick이 먼저 실행되면 일시적으로 잘못된 좌표를 놓친다. 같은 앱에서 timer를 정지하고 핸들러 순서만 바꾸었을 때 즉시 측정한 말풍선 오른쪽 끝이 100과 76으로 갈렸다. 기다리는 시간을 늘릴 근거는 없다.

## 보완: 말풍선의 폭

위 수정 뒤에도 같은 순서 문제의 절반이 남아 있었다. 다른 세션이 `91034c7`을 검토하며 찾았다.

| 시점 | `91034c7`의 동작 |
|---|---|
| Screen이 먼저 Resize 처리 | `_paint`가 **이전 View 폭**으로 말풍선의 글과 `styles.width`를 만든다. |
| View가 Resize 처리 | `redraw` → `place_bubble`이 **위치만** 다시 계산한다. 폭은 이전 값이 남는다. |
| 다음 일반 프레임 | 역시 위치만 바꾼다. 다음 `_paint`(데이터 갱신)까지 남는다. |

실제 resize에서는 높이 12처럼 세로 스크롤바가 생겨 View가 Screen보다 한 번 더 좁아질 때 재현된다. 말풍선 글이 화면 폭보다 짧으면(이 fixture에서 폭 36 이상) 드러나지 않으므로 폭 76–125만 보는 기존 시험은 발견하지 못했다. 타이밍에 의존하는 시험 문제가 아니라 안정 후에도 남는 제품 결함이다.
