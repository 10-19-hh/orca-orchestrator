# 수정 전 재현과 수정 후 검증 방법

Windows, Python 3.11.9, Textual 8.2.8. 실제 Textual 앱을 run_test로 mount하고 기존 demo fixture, 고정 난수, 가짜 시계를 사용한다. 테스트 코드가 레이아웃 변화와 메시지 전달 사이의 순서를 정한다. 스케줄러 지연을 유도하지 않는다.

| 시나리오 | 기준선에서 관측한 값 | 수정 후 단언 |
|---|---|---|
| 초기 100×30 → 폭 76, Screen 먼저 | 오른쪽에 둔 펫의 말풍선 끝 100, 이후 직접 tick하면 76 | View의 강제 redraw가 끝나는 즉시 오른쪽 끝 ≤76, x는 현재 anchor와 일치 |
| 같은 조건에서 View 먼저 | 즉시 76, 직접 tick 후에도 76 | 기존 Pilot 시험이 화면 확대·축소와 실제 타깃 클릭을 계속 검사 |
| 레이아웃이 먼저 바뀌고 render_line(0) 요청 | 125가 필요한 줄에 100 반환. 76, 110에서도 이전 폭 확인 | 첫 줄의 선언 폭과 Segment 실제 셀 수가 현재 폭과 일치 |
| 연속 확대·축소와 동일 크기 재전달 | 늦은 Resize 처리 후 마지막 geom이 (110,20), 현재 크기는 (100,17) | 125×19 → 76×16 → 110×20 → 110×20 → 100×17. 각 단계에서 현재 높이와 모든 strip의 실제 폭 확인 |

별도 체크아웃을 사용하는 검수자는 기준선에 제품 변경 없이 수정 커밋의 tests/test_yard_app.py만 가져와 다음 두 시험을 실행한다. 이후 수정 커밋 그대로 같은 명령을 실행한다.

```powershell
$env:PYTHONPATH='src;tests'
python -m unittest test_yard_app.YardScreenTest.test_resize_places_bubble_in_the_forced_frame test_yard_app.YardScreenTest.test_render_uses_current_content_size_before_resize_delivery
```

기준선 결과는 2개 시험에서 실패 기록 6개(하위 사례 포함), 종료 코드 1이었다. 별도 baseline archive에서는 두 전달 순서와 후속 tick을 대조했다. 결정론적 시험은 한정된 구간에서만 YardView.size를 지정한다. 실제 terminal resize는 기존 test_resize_keeps_targets_inside_and_clickable가 맡는다.
