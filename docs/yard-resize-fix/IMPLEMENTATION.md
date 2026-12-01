# 구현 범위

제품·회귀 커밋은 `3c762c8ee4f39b1f86c463adc6f5301556d3e342`다.

- [YardView](../../src/orca_orchestrator/console/yard_screen.py)의 on_resize는 프레임 갱신을 요청한다. _rows는 실제 콘텐츠 크기를 읽고, 이전 프레임과 크기가 다를 때만 Layout, 펫 위치, 배경 캐시를 갱신한다. 늦게 도착한 메시지의 크기가 현재 레이아웃을 되돌리지 않는다.
- 강제 전체 refresh와 부분 행 refresh가 끝난 뒤 같은 경로에서 말풍선을 배치한다. render_line이 새 크기를 먼저 보면 첫 줄을 반환하기 전에 프레임을 다시 만든다. 같은 크기의 다른 줄은 기존 strip을 재사용한다.
- [회귀 시험](../../tests/test_yard_app.py)에 메시지 순서와 첫 렌더의 실제 셀 수를 확인하는 두 사례를 추가했다. 기존 resize·클릭 시험과 assertion은 그대로 실행한다.
