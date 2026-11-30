# 독립 검수 자료 출처

R2는 아래 자료를 근거로 한다. 제품 Gate는 `BLOCKED`이며, 이 문서는 판정을 바꾸지 않는다.

## 복구한 자료

`evidence/independent-review/`는 2026-11-30 독립 재검수(검수 HEAD `47f2dbc`)의 자료다. 검수자 임시 디렉터리와 같은 컴퓨터의 검수 세션 기록에서 가져왔다.

| 파일 | 내용 | 변경 |
| --- | --- | --- |
| `REPORT_ORIGINAL.md` | 재검수 최종 보고 원문. 판정 `REMEDIATION REQUIRED` | 로컬 절대 경로를 `<repo>`·`<review-temp>`로 치환 |
| `review_probes.py` | 검수자의 CE-01–CE-13 반례와 보충 검사 | 없음(줄바꿈만 LF). 결함이 **있음**을 단언하므로 수정 후 실패하는 것이 정상 |
| `independent-probes.log` · `long-running.log` | 반례와 1,001회 누적 출력 | UTF-16 → UTF-8 |
| `r01-r22-map.txt` | R01–R22와 테스트 대조표 | 없음 |
| `full-textual.log` · `full-clean-venv.log` · `full-no-textual.log` · `targeted.log` | 검수자의 회귀 실행 로그 | 경로 치환, UTF-8 |

모든 값은 합성이다. 사용자명, 절대 경로, 실제 세션 ID, 터미널 원문은 포함하지 않는다.

## 확보하지 못한 자료

- **N01–N13을 처음 정의한 이전 독립 검수 원문**과 그 검수의 CE·LA 원문: 이 저장소의 모든 브랜치·dangling 객체, 이 컴퓨터의 임시 디렉터리와 작업 기록에서 찾지 못했다. N01–N13의 정의는 재검수 보고서와 [REMEDIATION_SPEC](REMEDIATION_SPEC.md)에 실린 요약을 따른다.
- **다른 컴퓨터(macOS, R1 실행자)의 작업**: 접근할 수 없다. 원격에 올라온 커밋만 확인했다.
- **이전 실행자의 R2 구현**: 원격 브랜치 4개, 로컬 브랜치 3개, stash, dangling 커밋, 다른 Worktree에 없다. dangling 커밋은 초기 릴리스의 amend 이전본 하나뿐이다.

## CE 번호

이 저장소의 `CE-01`–`CE-13`은 **2026-11-30 재검수**의 번호다. 이전 검수의 같은 번호와 같은 반례라고 가정하지 않는다.

## R2에서 새로 작성한 자료

- `evidence/bench_r2.py`: 부하 비교 스크립트. 검수자의 CE-03을 참고해 새로 작성했다.
- `tests/test_studio_r2_*.py`: N01–N13 회귀. 검수자의 반례를 참고해 새로 작성했다.
- `evidence/red-*.log`: 수정 전 코드에서 새 회귀가 실패한 기록.
- 업스트림 계약은 공개 저장소 `stablyai/orca`의 태그 `v1.4.264`·`v1.4.280`·`v1.4.283` 소스를 읽어 확인했다. 실제 실행으로 확인한 것이 아니다.
