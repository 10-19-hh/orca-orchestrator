# 검증 결과

**READY FOR YARD-01 INDEPENDENT REVIEW.** Windows build 26200, Python 3.11.9, Textual 8.2.8, headless Pilot, 합성 demo 응답을 사용했다. Graph의 기존 schema 시험용 jsonschema 4.25.1은 별도 임시 디렉터리에 설치했다.

| 실행 | 관측 | 종료 코드 |
|---|---|---:|
| 기준선 + 새 시험 2개 | 두 시험 모두 RED. 말풍선 100 > 76, 첫 strip 100 ≠ 125 등 하위 사례 포함 실패 기록 6개 | 1 |
| 기준선 순서 대조 | Screen → View 직후 100, 수동 tick 후 76. View → Screen 직후와 tick 후 모두 76 | 0 |
| 수정 후 새 시험 2개 + 기존 Pilot resize·클릭 | 3/3 통과 | 0 |
| 같은 세 시험을 10회씩 고정 반복 | 30/30 통과, 실패·오류 0, 206.825초. 실패 시 재시도하는 로직 없음 | 0 |
| 전체 회귀, Python UTF-8 모드 | 581개 실행, 580 통과, 0 실패·오류, 1 기존 조건부 스킵. 512.112초 | 0 |
| 전체 회귀 안의 Yard / Console / TUI | test_yard 43, test_yard_app 25, test_console 44, test_console_app 21, test_tui 51. 총 184개 통과 | 0 (전체 실행) |
| git diff --check | 기준선 이후 제품·시험·문서의 공백 오류 없음 | 0 |

스킵된 항목은 Textual 미설치에서만 의미가 있는 test_topology_preview.CliTest.test_without_textual_prints_the_text_summary다.

첫 전체 실행은 자식 표준 출력을 UTF-8로 지정했으나 부모 subprocess의 text 디코더는 CP949였다. 이 실행은 581개 중 579 통과, Graph CLI 오류 1, 스킵 1, 종료 코드 1이었다. 같은 Graph 테스트를 수정 전 main archive에서 대조했다. PYTHONUTF8=0에서 같은 디코딩 오류로 종료 코드 1, PYTHONUTF8=1에서 종료 코드 0이었다. 제품·테스트 변경 없이 부모와 자식 모두 UTF-8 모드로 전체 suite를 다시 실행했다. 반복 resize 실행을 시작하기 전 PowerShell 명령 구성 오류가 한 번 있었으며 그 호출은 Python을 실행하지 않아 30회 집계에서 제외했다.

```powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src;tests'
python -m unittest discover -s tests -v
git diff --check 41a50d6..HEAD
```

실제 터미널의 체감 프레임 속도와 다른 Textual 버전은 측정하지 않았다. 이 결과는 독립 검수 전 작성자 회귀 결과다.
