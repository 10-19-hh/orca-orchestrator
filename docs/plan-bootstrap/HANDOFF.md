# Plan Bootstrap 독립 인수 인계

**READY FOR TARGETED INDEPENDENT ACCEPTANCE** · Windows 작성자 검증 · 독립 검수 및 병합 승인 미실시

- 기준은 원격 두 곳의 `main`에서 조회한 `41a50d6b9145ec820e59d7bbd81f10c7b2ae8fce`다. `feature/plan-bootstrap`의 제품·시험·README 커밋은 `6e5e3bb4455f7b13c6be387fc44c3c9124bd3165`다. 인수 대상은 이 문서만 추가한 직후의 브랜치 HEAD다. 검수 시작 시 전체 SHA와 해당 차이를 확인한다.
- 기준선의 FR-01과 `tasks/contract.py`를 적용했다. 문서 정합화 후보 `ba77961d`의 Stage A 및 D6 결정은 참고했으며 `6173b243`의 승인·실행 기능은 미통합이다. Worker Dispatch Gate CLOSED, EX0 Gate H 및 NFR-01을 유지한다.
- `python -m orca_orchestrator.init_plan --help`와 [한글 예제](../../README.ko.md#계획-초안-만들기-plan-bootstrap)를 참고한다. 목표 하나를 기존 요구사항 제목으로 사용한다. 기본 ID는 `R-1`이고 모든 작업이 이 요구사항을 참조한다. 복수 요구사항은 출력 후 편집한다. 검증은 기존 내장 `unit-tests`만 지정할 수 있다. 계획 생성 시 Git 조회나 실행·승인이 없으며 `--base`의 존재는 `review`에서 확인한다.
- 저장은 명시한 프로젝트 루트의 새 JSON 파일명만 지원한다. 같은 폴더에서 임시 파일을 완성한 후 하드 링크로 게시한다. 하드 링크를 지원하지 않으면 stdout을 사용한다. 경로 구성 요소의 링크와 Windows reparse point를 검사한다. 저장 중 프로젝트 폴더 자체가 교체되는 적대적 환경은 검증하지 않았다. 실행 기록을 재사용하지 않도록 새 결과 파일명을 선택한다.

## 작성자 검증

Windows, CPython 3.11.9, Textual 8.2.8에서 아래 명령을 사용했다. 전체 회귀 시작 시 네 파일의 Git blob이 제품 커밋과 동일함을 대조했다.

```powershell
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONPATH = "$PWD\src;$PWD\tests"
python -m unittest test_init_plan -v
python -m unittest test_init_plan test_tasks test_flow test_review test_verify test_snapshot_document test_graph
python -m unittest discover -s tests -v
```

| 시험 | 결과 |
| --- | --- |
| PB-01~02 | 최소·복수 작업 생성 후 `parse_plan`, `validate` 통과. 작업 순서, 요구사항, 선행 관계, 검증 설명과 경로 보존 |
| PB-03~04 | 중복 ID·미정의 참조·순환·누락·잘못된 경로와 base·중복 및 미등록 검증·미지원 옵션은 종료 2, 출력 파일 없음 |
| PB-05~06 | 기존 계획·하드 링크·실행 기록 보존. fsync/link 실패 주입 후 부분 파일 없음. 실제 CLI 네 개가 한 경로에 경쟁해 1개 성공, 3개는 종료 코드 2, 승자의 유효한 파일만 남음 |
| PB-07 | Orca 저장소의 FR-01 예제에서 FileTaskSource OK, flow --dry-run 종료 0(T1 준비, T2 대기), review 종료 1(미검증으로 승인 보류). 기록 생성 없음 |
| PB-08 | 생성 시 외부 프로세스 호출 0. 편집한 JSON의 command도 dry-run에서 실행되지 않음 |
| PB-09 | 전체 회귀 592건 중 589건 통과, 실패·오류 0, 스킵 3, 종료 0. 공개 계약 및 기존 시험 파일 변경 없음 |
| PB-10 | 도움말 최소 예제와 영문·한글 README 명령을 임시 폴더에서 각각 실측. 생성 0, dry-run 0, review 1 |

- 신규 시험 13건 중 12건 통과, 1건 스킵. 제품 커밋의 깨끗한 `git archive`에서 `python -S`로도 같은 결과다. 집중 회귀 174건 중 172건 통과, 2건 스킵. 집중·전체 회귀에서 빠진 Graph 스키마 검사는 기존 로컬 jsonschema 4.26.0으로 `python -m unittest test_graph.PublicContractTest -v` 2건 통과. 전체 회귀에서 빠진 Textual 미설치 대체 화면은 `python -S -m unittest test_topology_preview.CliTest.test_without_textual_prints_the_text_summary`로 통과했다. 별도 실행 결과는 전체 수치에 합산하지 않았다.
- 수정 전 `--repo alias/child --output plan.json`에서 상위 Windows junction을 따라가 종료 0으로 파일을 생성했다. 수정 후 직접 junction과 상위 junction 모두 종료 2이며 파일이 없다. `test_linked_project_directory`가 이 동작을 고정한다.
- 파일 symlink 생성은 Windows 권한 부족(WinError 1314)으로 스킵했다. 독립 검수에서 권한이 있는 환경으로 기존 대상·끊긴 링크 거부 및 대상 보존을 확인한다. POSIX, D6 통합, 실제 계획 검증 실행, Worker, 최종 승인은 NOT RUN이다.

## 독립 검수 범위

정확한 후보 SHA에서 PB-01~10을 재현하고 오류 시 stdout·기존 파일·실행 기록 보존, 경쟁 생성, 링크 경로, 기존 CLI 소비와 공개 계약 불변을 우선 대조한다. 실행·승인 없이 읽기 전용 흐름까지만 확인한다. 실패 시 입력, 기대·실제, 종료 코드, 파일 차이를 기록한다. 독립 판정과 병합 승인은 별개다.
