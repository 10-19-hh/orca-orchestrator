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

## 보완 검증

Windows, Python 3.11.9, Textual 8.2.8, headless, `PYTHONUTF8=1`.

| 실행 | 결과 |
|---|---|
| 앞선 두 시험: `41a50d6` / `91034c7` | 실패 기록 6개(기록과 같음) / 2개 통과 |
| 보완 두 시험: `91034c7` / `2c2ce38` | **RED, 실패 기록 5개** / 2개 통과 |
| resize 시험 5개 반복, `2c2ce38` | 10회 × 5개, 실패 0. 재시도 없음 |
| 전체: `41a50d6` / `91034c7` / `2c2ce38` | 579 / 581 / 583개, 실패·오류 0, 스킵 각 2 |
| test_yard / test_yard_app / test_console / test_console_app / test_tui, `2c2ce38` | 43 / 27 / 44 / 21 / 51 통과 |
| test_graph, jsonschema 4.25.1을 임시 폴더에 설치, `2c2ce38` | 24 통과, 스킵 0 |
| `git diff --check 41a50d6..HEAD` | 오류 없음 |

스킵 2개는 Textual이 없을 때만 실행되는 시험과 jsonschema가 필요한 test_graph의 시험이다. 후자는 위처럼 따로 실행했다.

`probes/real_resize.py`(종류마다 6회 × 8단계, 타이머 정지). 값은 관측 횟수다.

| 종류 | 관측 | `41a50d6` | `91034c7` | `2c2ce38` |
|---|---|---:|---:|---:|
| single | 줄 폭 불일치 / 안정 후 말풍선 이탈 | 829 / 18 | 0 / 0 | 0 / 0 |
| burst | 〃 | 867 / 18 | 0 / 0 | 0 / 0 |
| same | 〃 | 829 / 2 | 0 / 0 | 0 / 0 |
| tiny (폭 20–59) | 〃 | 742 / 24 | 0 / **5** | 0 / 0 |
| text | 〃 | 826 / 0 | 0 / 0 | 0 / 0 |

`probes/stale_width.py`(48회): 폭이 낡은 말풍선은 `41a50d6` 16, `91034c7` 16, `2c2ce38` 0.

render_line 안의 redraw는 크기가 바뀐 때만 일어났다. 유휴 중 프레임 생성은 burst 외에는 0이고, burst의 6–16회는 남은 메시지를 처리한 것으로 보인다(추정). 수정으로 프레임 생성 횟수는 single 148 → 215처럼 늘었으며 체감 속도는 측정하지 않았다.

기준선에서는 타이머가 정지하면 이탈이 **계속 남았다.** 다음 프레임에서 정상화된다는 보고는 타이머가 돌 때만 맞다.

미검증: 실제 터미널, macOS·Linux, 다른 Textual 버전, 화면이 다른 화면에 가려진 동안의 resize, 독립 검수.

**READY FOR YARD-01 INDEPENDENT REVIEW.**
