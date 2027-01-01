# Orca Orchestrator

[English](README.md) · **한국어**

**Orca Orchestrator는 테스트가 통과한 코드와 지금 승인할 코드가 같은지 확인합니다.** Git 작업 폴더에서 계획의 선행 관계를 확인하고, 로컬 검증을 실행하고, 검증 뒤 바뀐 작업을 표시합니다. Orca 데스크톱 앱과 연결하면 사람이 승인한 범위에서 Claude Code와 Codex에 작업을 맡길 수 있습니다.

[바로 실행](#설치-없이-직접-실행하기) · [아키텍처](#아키텍처) · [로컬 시작](#로컬-시작) · [예제로 따라 하기](#로컬-검증부터-승인까지) · [감독 모드](#감독-모드) · [검증 무결성 검사](#검증-무결성-검사) · [개발 현황](#개발-현황)

> [!IMPORTANT]
> 실제 Worker를 보낼 수 있는 경로는 감독 모드뿐입니다. M6-1은 Claude가 작업을 인계한 뒤 검증 시간 초과로 중단됐습니다. 구독 과금 경로도 확인되지 않았습니다. 실행 전에 [인수 현황과 재개 조건](docs/mvp-acceptance-report.md)을 확인하세요.

## 설치 없이 직접 실행하기

![임시 저장소에서 검증한 두 작업이 코드 수정 후 모두 재검증 대상으로 바뀌고, 검사를 다시 실행하면 두 결과가 다시 유효해지는 과정](docs/images/review-demo.gif)

Git과 Python 3.11 이상이 필요합니다. 이미 저장소를 받았다면 루트에서 마지막 줄만 실행하세요. 환경에 따라 `python` 대신 `python3`를 사용합니다.

```sh
git clone https://github.com/10-19-hh/orca-orchestrator.git
cd orca-orchestrator
python -B examples/try_review.py --ko
```

[예제](examples/try_review.py)는 임시 저장소에 두 작업을 복사해 실제 테스트를 실행합니다. 코드 한 줄을 바꾸면 유효한 결과가 **2/2 → 0/2**로 줄어 승인이 차단됩니다. 다시 검사하면 **2/2**로 돌아옵니다. 승인 기록을 만들지 않고 임시 폴더를 정리합니다. Orca나 API 키는 필요 없습니다.

[첫 사용 후기 남기기](https://github.com/10-19-hh/orca-orchestrator/issues/new?template=feedback.yml) · [오류 제보](https://github.com/10-19-hh/orca-orchestrator/issues/new?template=bug_report.yml) · [기여 방법](CONTRIBUTING.md)

## 한눈에 보기

| 하려는 일 | 명령 | 확인할 내용 |
| --- | --- | --- |
| 계획 작성과 점검 | `init_plan`, `loop check-plan` | 요구사항, 작업 간 의존 관계, 다음 작업 |
| [로컬 검증과 승인](#로컬-검증부터-승인까지) | `verify`, `flow`, `review` | 검증 당시 코드와 현재 변경, 보호 경로, 승인·보류 사유 |
| [중단한 작업 확인](#중단과-이어받기) | `handoff` | 마지막 시도, 중단 이유, 재개할 수 있는 작업 |
| [검증 무결성 검사](#검증-무결성-검사) | `integrity` | 테스트 삭제, 단언 약화, 수집 설정 변경 |
| [상태 조회](#상태-화면)와 [전송 전 점검](#worker-전송-전-점검) | `--once --json`, `preflight` | 상태 스냅샷 또는 예정 명령과 차단 사유. 실제 전송 없음 |
| [감독 모드](#감독-모드) | `loop` | 세션 승인, Worker 전송, 검증, 교차 리뷰와 작업별 승인 |

**실패 장면 재생하기** — Python 3.11 이상이 있는 PC에서 저장소 루트를 열고 PowerShell로 실행합니다. 저장된 예시를 재생하므로 Orca나 모델에 연결하지 않습니다.

```powershell
$env:PYTHONPATH = "src"
python -m orca_orchestrator --demo --demo-results failed --once
```

`T-1`의 `unit-tests`가 실패해서 `T-2`가 기다리고 최종 승인이 보류됩니다. 기본 장면을 열려면 `python -m orca_orchestrator --demo`를 실행하세요.

Textual을 설치하면 [대화형 TUI](#대화형-tui)가 열립니다. 아래는 기본 장면을 읽기 전용으로 한 번 출력한 예입니다(`--demo --once`). 화면의 전송 보류 문구는 상태 조회 경로에 해당합니다.

```text
Orca Orchestrator · 읽기 전용 상태 · 데모 (connected)
조회 시각 2026-11-26 23:39:55 · 실제 CLI를 호출하지 않음
────────────────────────────────────────────────────────────────────────
Runtime     연결됨 · Orca 1.4.264 (검증 버전)
바인딩      Coordinator 터미널 바인딩 있음
현재 Run    run_0123456789ab · Example objective
작업 전송   보류 · 현재 빌드는 Worker에 작업을 보내지 않음
Worker 명령 근거 문서·소스 7/7 · 실측 4/7·일부 2 · 전송 전 점검: preflight
  보류 이유
  · 실제 작업 전송이 기본값으로 꺼져 있음
  · Worker 실행에 대한 사용자 승인 없음
  · Experiment 4-A 통과 전 (현재 CONDITIONAL)
  · Worker 구독 인증 미확인
  · 구독 포함량만 쓰는 과금 경로 미확인
  · 추가 사용량·크레딧 사용 꺼짐 미확인
  · 자동 충전 꺼짐 미확인
  · Worker 실행 계약 일부 미검증 (현재 빌드는 전송하지 않음)
사용량      Claude 미확인 · Codex 미확인
작업 목록   2개 · 완료 1 · 준비 1 · 데모 계획 · 선행 작업 검증 통과
  T-1  완료       작업 계약 검증 · FR-01 · 검증 1/1 통과
  T-2  준비       요구사항 추적 표시 · FR-07 · 선행 T-1 완료
요구사항    FR-01 충족 · FR-07 미충족 (T-2 미완료)
다음 작업   없음 · T-2: 자동 실행할 수 없는 검증 조건 screen-tests
재개        진행할 수 없음 · T-2: 자동 실행할 수 없는 검증 조건 screen-tests
마지막 실행 T-1 · 종료 · 시작 11-26 20:20:00 · 세션 s-0a1b2c3d
  실행 ID pid:4242 · unit-tests 통과 (종료 코드 0) · Ran 187 tests · OK
  확인 완료 unit-tests · 남은 확인 없음
  다음 행동: T-2: 흐름이 자동 실행하는 검증 조건은 unit-tests뿐임
코드 기준   HEAD 3c1d5e7 + 커밋 전 변경 · 지문 5f0c1e2d · 현재 코드 결과 1/1
변경        main(8e0f2a4) 대비 4개 · T-1 2 · T-2 1 · 확인 필요 1
  README.md (수정) → 연결된 작업 없음 · 확인 필요
  src/orca_orchestrator/tasks/contract.py (수정) → T-1
  src/orca_orchestrator/tasks/progress.py (수정) → T-1
  src/orca_orchestrator/tui/render.py (수정) → T-2
보호 경로   변경 없음 · docs/PRD.md, src/orca_orchestrator/orca/dispatch.py
최종 승인   보류 · 사유 1건 · 해결 전에는 승인할 수 없음
  · T-2: screen-tests 결과 없음
────────────────────────────────────────────────────────────────────────
r 새로고침 · q 종료
```

데모 작업 목록은 의존 관계가 있는 두 작업을 보여줍니다. `T-2`는 `T-1`의 검증이 통과해야 `준비`가 되며, `T-2`의 `screen-tests`는 자동 실행 대상이 아니어서 다음 작업이 없고 최종 승인도 보류됩니다. 데모의 코드 기준, 변경 파일, 실행 기록은 포함된 예시 값입니다. 읽기 전용 화면에서 내용이 창보다 길면 `↑`·`↓`로 이동합니다. `r`은 다시 조회, `q`는 화면 종료입니다. 데모 장면과 실제 실행 방법은 [상태 화면](#상태-화면)과 [작업 목록](#작업-목록)에 있습니다.

## 아키텍처

Python으로 작성한 Orca Orchestrator가 작업 계획과 Git 작업 폴더를 읽습니다. 로컬 실행과 감독 모드는 같은 [검증 코드](src/orca_orchestrator/tasks/verification.py)를 사용합니다. Orca를 통해 Worker에 작업을 보낼 수 있는 경로는 감독 모드뿐입니다.

[![Orca Orchestrator 아키텍처. 로컬 명령과 감독 루프가 검증을 공유하고 감독 루프만 Worker에 연결됩니다. 작업 기록은 JSON, 루프 상태는 JSON 또는 SQLite에 저장합니다.](docs/images/architecture.svg)](docs/images/architecture.svg)

- **로컬 실행** — 명령줄이나 터미널 화면에서 `verify` 또는 `flow`로 검사합니다. [변경 검토 모듈](src/orca_orchestrator/tasks/review.py)이 검증 결과를 현재 코드와 대조합니다. 사람이 변경 내용을 보고 `review --approve`로 승인하거나 보류합니다.
- **감독 모드** — [루프](src/orca_orchestrator/loop/engine.py)가 권한을 확인하고 Provider를 선택해 Worker에 작업을 보냅니다. 유효한 인계 파일과 Worker 종료를 모두 확인한 뒤 검증합니다. 여러 Provider를 쓰는 세션은 [교차 리뷰](src/orca_orchestrator/loop/cross_review.py)까지 통과해야 합니다. 사람이 `loop approve`로 작업을 승인하고, 병합 여부는 따로 결정합니다.

[루프 상태](docs/loop-m3.md)를 SQLite에 저장해도 [작업별 실행 이력](src/orca_orchestrator/tasks/handoff.py)과 검증 결과는 JSON 파일로 남습니다. Worker 종료가 불확실하면 다시 보내기 전에 [복구 절차](docs/loop-m1.md#사람이-개입하는-지점)를 확인하세요. [검증 무결성 검사](#검증-무결성-검사)는 별도 명령으로 실행합니다.

## 지금 써볼 수 있는 범위

### 감독 모드

먼저 [세션 설정과 실행 절차](docs/loop-m1.md)를 확인하세요. 허용된 worktree, Orca 터미널 바인딩, Provider별 과금 확인 기록, 작업 수와 시간 상한, 사람의 세션 승인이 필요합니다. `preflight`와 `WorkDispatcher`는 작업을 보내지 않습니다.

- **실행 전 설정** — Orca 1.4.322에서는 **Switch accounts automatically**를 먼저 꺼야 사용 한도 초기화 후 자동 재개도 끌 수 있습니다. [설정 네 가지와 권장값](docs/orca-1.4.322-compatibility.md#사람이-확인할-orca-설정)을 순서대로 확인하세요.
- **검증과 승인** — 내장 단위 테스트에 더해 `start --checks`로 사람이 개별 승인한 검사를 실행할 수 있습니다. 여러 Provider를 쓰는 세션(`--providers`)은 교차 리뷰와 사람의 모델 확인(`--models-checked`)이 필요합니다. 작업을 승인하면 다음 작업으로 넘어갈 수 있고, 병합 여부는 사람이 따로 결정합니다.
- **세션 재시작** — `stop`, `reset`, 새 `start`를 거쳐도 미승인 작업은 그대로 남습니다. 검증 대상과 기록이 그대로면 재전송 없이 승인을 다시 요청할 수 있습니다. 이전 세션의 승인 상태는 `loop status`로 확인하세요. `loop check-plan`은 계획과 결과만 읽기 때문에 다음 작업이 다르게 보일 수 있습니다. 결과 파일이 다르면 다른 세션의 실행을 놓칠 수 있으므로 같은 결과 파일을 유지하세요. [세션 간 승인 규칙](docs/loop-m1.md#세션이-바뀔-때)
- **검증 시간 초과** — `reconcile`에서 `retry-checks`가 안내되면 검증 프로세스와 자식 프로세스의 종료부터 확인하세요. 입력이 그대로면 구현을 다시 보내지 않고 로컬 검사만 재시도할 수 있습니다. [복구 절차](docs/loop-m1.md#구현을-다시-보내지-않고-검증-재개하기)
- **상태 보관** — 세션 상태는 JSON 또는 SQLite로 관리합니다. 이전 버전은 새 승인 기록을 읽지 못할 수 있으니 업데이트 전에 상태 폴더를 백업하세요. [저장 및 가져오기·내보내기](docs/store.md)

### 검증 무결성 검사

테스트를 삭제해도 남은 테스트는 모두 통과할 수 있습니다. `integrity`는 Git 변경과 Python 구문을 분석해 단언 약화, 테스트 수집 설정 변경, 보호 경로 수정 등을 찾습니다. 검사 대상 코드를 실행하지 않습니다. 공개 `main`에서는 별도 명령으로 제공하며 루프와 승인 경로에 자동 적용되지 않습니다.

아래 명령은 신뢰하는 저장소 사본에서 현재 커밋과 스테이징된 변경 및 작업 폴더를 비교합니다. 다른 사람이 만든 후보를 검토할 때는 [검사기와 후보를 분리](docs/verification-integrity.md#바로-실행하기)하고 미리 보관한 기준 SHA를 사용하세요.

```powershell
$env:PYTHONPATH = (Resolve-Path ./src).Path
$base = git rev-parse HEAD
python -P -B -m orca_orchestrator.integrity --repo . --base $base
```

| 판정 | 종료 코드 | 다음 행동 |
| --- | ---: | --- |
| `clean` | 0 | 비교 범위에서 차단 사유를 찾지 못했습니다. 필수 검사와 변경 검토를 이어갑니다. |
| `review_required` | 1 | 발견 내용을 검토하고 필요한 변경을 고칩니다. |
| `unknown` | 2 | 판정할 수 없습니다. 입력을 복구한 뒤 다시 검사합니다. |

예를 들어 [예제 프로젝트](examples/review_project)를 복사해 전체를 커밋한 뒤 `tests/test_ops.py`를 지우면 `test_file_removed`가 표시되고 판정이 `clean`에서 `review_required`로 바뀝니다.

## 로컬 시작

Python 3.11 이상이 필요합니다. Windows PowerShell에서 저장소 루트 기준으로 소스를 불러올 수 있습니다. 이 방식은 패키지 설치나 Orca 연결 없이 실행됩니다. 핵심 기능과 텍스트 화면의 런타임 Python 의존성은 없습니다. 대화형 TUI만 선택 의존성 Textual을 씁니다([설치와 실행](#설치와-실행)).

```powershell
$env:PYTHONPATH = "src;tests"
python -m orca_orchestrator --demo --once
```

로컬 테스트도 같은 셸에서 실행합니다.

```powershell
python -m unittest discover -s tests -v
```

테스트는 가짜 Orca 명령 실행기와 응답 픽스처를 사용합니다. Worker 시작 응답의 타입·Dispatch·Run 일치, 작업 정산과 터미널 정리 및 종료의 구분, 조회 실패 후 마지막 확인 상태 보존, 미확인 실행 재전송 차단을 검증합니다. 출력의 완료 문구나 사용량 표시만으로 성공·과금을 판정하지 않습니다.

Textual 헤드리스 테스트는 Console의 검증·흐름·승인·보류, 조회 실패와 지연, 픽셀 마당의 상태 표시·입력·애니메이션을 검증합니다. Textual이 없으면 화면 테스트를 건너뜁니다. 그 밖의 테스트는 명령 구성과 전송 차단, 작업·검증 결과 판정, 코드 지문·변경 검토, 승인·복구, Snapshot v1 출력을 확인합니다. 실행기와 세션 테스트는 로컬 Python 서브프로세스와 임시 Git 저장소를 사용합니다. Orca나 모델은 호출하지 않습니다.

## 대화형 TUI

Orca 터미널 탭에서 `python -m orca_orchestrator`를 대화형 터미널로 실행하면 TUI가 **그 터미널 안에서** 열립니다. 기본 화면은 Codex 펫과 Claude 펫이 뛰어다니는 [픽셀 마당](#픽셀-마당-기본-화면)이고, 작업·변경 검토·복구·전송 전 점검은 마당에서 여는 [상세 콘솔](#화면)(패널·작업 선택·확인 대화상자)에 있습니다. `--console`로 상세 콘솔을 바로 열 수 있습니다. 브라우저, 웹 서버, 별도 앱은 없고 Orca를 수정하지 않습니다. 완료·요구사항 충족·재개·승인 가능 여부는 기존 판정 결과를 그대로 보여 주며, 동작은 `verify`·`flow`·`review`·`preflight` 명령과 같은 함수를 호출합니다. Worker를 시작하거나 모델에 작업을 보내는 동작은 없습니다.

### 설치와 실행

TUI에는 [Textual](https://textual.textualize.io/) `>=8.2.8,<9`가 필요합니다(선택 의존성 `tui`). 핵심 기능, `--once` 출력, 기존 텍스트 화면은 여전히 표준 라이브러리만 씁니다. 아래 macOS·Linux 명령은 macOS에서 Python 3.11·3.12로 확인했습니다. Windows에서는 Python 3.11 가상환경으로 헤드리스 테스트와 CLI 데모를 확인했습니다. 실제 Windows Orca 탭의 대화형 동작은 미확인입니다.

```bash
# macOS·Linux, 저장소 루트
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[tui]"
.venv/bin/python -m orca_orchestrator --demo                       # 데모 (Orca 호출 없음)
.venv/bin/python -m orca_orchestrator --tasks plan.json --results results.json --repo .
```

```powershell
# Windows PowerShell, 저장소 루트 (기존 방식처럼 소스를 직접 불러올 때)
python -m pip install "textual>=8.2.8,<9"
$env:PYTHONPATH = "src;tests"
python -m orca_orchestrator --demo
```

- 기본은 픽셀 마당입니다. `--console`은 마당 없이 기존 탭 콘솔(작업·변경 검토·복구·전송 전 점검)을 바로 엽니다. `--motion normal|reduced|off`는 마당의 움직임을 정합니다(기본 `normal`).
- 대화형 터미널이 아니거나(파이프·리디렉션) `--once`를 주면 기존 텍스트 화면을 출력합니다. `--plain`은 기존 읽기 전용 화면(`r`·`q`)을 엽니다.
- Textual이 없으면 설치 방법을 한 줄 알리고 기존 읽기 전용 화면을 엽니다. 다른 명령(`verify`, `flow`, `review`, `handoff`, `preflight`)은 Textual과 무관합니다.
- `--demo`, `--demo-results`, `--tasks`, `--results`, `--repo`는 기존과 같습니다. `--timeout`은 TUI에서 실행하는 검증 하나의 제한 시간입니다(기본 600초).
- Coordinator 바인딩은 Orca 터미널이 넘겨준 `ORCA_TERMINAL_HANDLE`을 그대로 씁니다. 핸들을 만들거나 입력받지 않습니다. 바인딩이 없으면 로컬 작업·검증·검토 정보는 그대로 보여 주고 Run 조회와 그 이유만 표시합니다.

### 픽셀 마당 (기본 화면)

어두운 방을 비스듬히 내려다보는 2.5D 화면입니다. 뒤쪽 벽에는 밤하늘 창문과 화분이 있고, 다이아몬드 타일 바닥에는 러그와 책상이 놓여 있습니다. 작은 Codex 펫(파란 구름 머리 로봇, 화면에 `>_`)과 Claude 펫(주황 크리터)은 바닥을 앞뒤·좌우로 돌아다닙니다. 발 위치 순서로 그려지므로 책상 앞에 선 펫은 책상을 가리고, 뒤에 선 펫은 가려집니다. 바닥에는 그림자가 생깁니다. 이 화면에서 **로컬 검증이 실제로 시작되면** 둘이 책상 양옆으로 달려가 켜진 모니터를 지켜봅니다. 로컬 검증은 펫이 하는 일이 아니므로 타이핑·망치질은 하지 않습니다(그 동작은 해당 에이전트의 Worker가 관측될 때를 위해 남겨 두었고, 이 빌드는 Worker를 관측하지 않습니다). 확인할 일이 생기면 Codex 펫 위에 말풍선이 뜹니다. 긴 설명·로그·정책 근거는 이 화면에 두지 않고, 펫·책상·말풍선·요청을 고르면 해당 상세 화면이 열립니다.

```bash
python -m orca_orchestrator --demo --demo-results worker   # 종료 미확인 요청이 있는 데모
python -m orca_orchestrator --demo                         # n으로 모의 장면 전환
python -m orca_orchestrator --tasks plan.json --results results.json --repo .
python -m orca_orchestrator --console                      # 마당 없이 상세 콘솔
python -m orca_orchestrator --motion reduced               # 걷기·달리기 없이 (off는 정지 화면)
```

화면 구성 (`--demo --demo-results worker`, 120×34):

```text
 Orca Orchestrator · 데모 (포함된 예시) │ 모의 상태 · 실제 CLI·실행·기록 없음 │ 연결됨 · … │ 조회 14:09:01
 ┌ 마당 (반블록 픽셀) ─────────────────────────────────────────────────────────────┐
 │ ╭───────────────────────────╮  울타리                          │ 작업실 바닥       │
 │ │ ? 종료 미확인               │                                  │                   │
 │ │ T-2 실행 종료를 확인해야 함 │                                  │     [모니터]       │
 │ │ Enter·클릭: 상세 · d: 닫기  │                                  │   ══ 작업대 ══     │
 │ ╰───────────────────────────╯                                  │                   │
 │  [Codex 펫] [Claude 펫] 타일                                     │                   │
 └────────────────────────────────────────────────────────────────────────────────┘
 ? T-2 종료 미확인 · 확인 전에는 다시 실행하지 않음      │  선택 ▶ Codex 펫 (Enter 상세)
 ─ 요청함 · 미처리 3건 (안 읽음 3) ──────────────────────────────────────────────────
  ● [종료 미확인] T-2 실행 종료를 확인해야 함
  ● [검증 결과 없음] T-2 필요한 검증 결과 없음
  ● [연결 없는 변경] 연결된 작업이 없는 변경 1개 확인
 Tab 영역 이동 · ←→ 대상 선택 · Enter·클릭 상세 · c 상세 콘솔 · 1-4 상세 탭 · d 말풍선 닫기 · m 움직임 보통 …
```

실제 마당은 위 상자 안을 `▀`·`▄`·`█` 반블록과 색으로 그린 그림입니다(위는 구조 설명용 스케치).

- **헤더:** 프로젝트(저장소), 데모 여부(`모의 상태 · 실제 CLI·실행·기록 없음`), Runtime 연결·바인딩, Worker 전송 차단, 마지막 조회 시각과 `최신 아님`.
- **펫의 동작은 기존 판정을 따릅니다.** 대기·준비(`▸ 준비 · 실행 시작 아님`)에는 돌아다니다가 멈춰서 쉬거나 눈을 깜빡이고, 빗자루질을 하거나 생각 말풍선(점 세 개)을 띄웁니다. 조회 전에는 생각 중, 한도 대기(전송 게이트가 판단한 경우만)에는 `z`를 띄우고 잡니다. 이 화면에서 로컬 검증 시작 이벤트가 오면 책상으로 급히 달려가 모니터를 지켜봅니다(타이핑·망치질 없음). 실행 기록상 다른 세션이 작업을 실행 중이면 책상으로 가지 않고 제자리에서 기다리며, 누가 실행하는지는 추정하지 않습니다(상세에서 확인). 검증 실패에는 Codex 펫 화면에 `x x`가 뜨고 Claude 펫은 쓰러집니다. 종료 미확인과 Worker 터미널 정리 중에는 `?`를 띄우고 제자리에서 기다립니다. 정리 중 상태에는 복구 탭에서 읽기 전용으로 다시 조회할 수 있다는 안내가 나옵니다. 변경 검토가 필요하면 Codex 펫이 `!`를 띄우고, 검증 통과에는 반짝이며 기뻐합니다. `준비`나 작업 발견만으로는 달려가지 않고, 달려가는 중에 실행이 끝나면 도착을 기다리지 않고 바로 새 상태를 보여 줍니다. **펫은 마스코트이지 Worker가 아닙니다.** 책상에서 지켜보는 동작은 항상 `로컬 검증 … Worker 아님`으로 표시되며, 이 화면은 Claude·Codex에 작업을 보내지 않습니다.
- **상태 줄:** 기호와 글자로 상태를 씁니다(`⚙ 로컬 검증 실행 중`, `✗ 검증 실패`, `? 종료 미확인`, `✓ 검증 통과 · 최종 승인 아님`, `✓ 사용자 최종 승인됨` 등). 검증 통과와 최종 승인은 다른 줄로 표시하고, Worker 전송 차단은 실패로 표시하지 않습니다. 사용량은 연동 전이라 대기·리셋 시각·진행률을 만들어 보여 주지 않습니다.
- **말풍선과 요청함:** 요청은 기존 판정에서 만듭니다(종료 미확인, 실행 기록 읽기 불가, 작업 정의 오류, 검증 실패, 필요한 검증 결과 없음·재확인, 보호 경로 변경, 변경 비교 불가, 연결 없는 변경, 최종 승인·재승인 필요). 같은 대상·종류는 하나로 묶여 새로고침해도 늘지 않고, 요청함에는 모두, 말풍선에는 가장 급한 안 읽은 요청 하나가 나옵니다. 말풍선을 닫거나(`d`) 열어 본 요청은 `읽음`일 뿐 해결이 아니며 요청함에 남습니다. 근거가 사라질 때(다시 조회한 결과)만 없어지고, 다시 실행하면 현재 파일에서 미해결 요청을 다시 만듭니다.
- **클릭은 상세만 엽니다.** 펫·작업대는 연결된 작업의 상세(작업 탭), 말풍선·요청은 근거가 있는 탭(종료 미확인은 복구, 승인·변경은 변경 검토, 실패는 작업)을 엽니다. 검증·흐름·승인·보류는 상세 화면의 기존 확인 대화상자로만 실행·기록됩니다. 마당에서는 `v`·`s`·`a`·`h`·`p` 같은 키가 동작하지 않습니다.
- **상세에서 돌아오기:** 마당에서 연 상세는 `Esc`로 마당에 돌아오고, 마당의 선택(펫·작업대·말풍선)과 포커스(마당·요청함)가 그대로입니다. 상세 콘솔에서는 `y`로도 마당에 돌아옵니다.
- **애니메이션은 표시만 합니다.** 최대 8fps이며 프레임 타이머는 펫 위치와 그림만 바꿉니다. 조회·Git·Orca·검증·Worker 호출은 기존 새로고침(`r`)과 실행 이벤트에서만 일어납니다. 마당이 상세 화면 뒤에 가려졌거나 앱이 비활성이면 타이머를 멈춥니다.
- **좁은 화면:** 폭 70칸 또는 높이 22줄보다 작으면 펫을 정지 그림으로 두고 요청함 아래에 작업 목록을 함께 보여 줍니다. 크기를 바꾸면 펫·작업대·말풍선을 화면 안으로 옮기고 클릭 영역도 같이 바뀝니다.
- **색상:** truecolor에서는 그대로, 256색 터미널에서는 Rich가 색을 낮춰 그립니다. 16색 이하이거나 `NO_COLOR`가 설정되면 픽셀 대신 문자 장면(`[>_ ]`, `[| |]`, `| 작업대 |`)으로 바꿉니다.

| 키 (마당) | 동작 |
| --- | --- |
| `Tab`·`Shift+Tab` | 마당 ↔ 요청함 |
| `←`·`→`·`↑`·`↓` | Codex 펫 → Claude 펫 → 책상 → 말풍선 선택 (노란 모서리와 상태 줄 `선택 ▶`로 표시) |
| `Enter`, 마우스 클릭 | 선택한 대상이나 요청의 상세 열기 |
| `Esc` (상세에서), `y` (상세 콘솔에서) | 마당으로 돌아오기 |
| `c` · `1`–`4` | 상세 콘솔 · 작업/변경 검토/복구/전송 전 점검 탭 바로 열기 |
| `d` | 말풍선 닫기 (읽음 표시, 해결 아님) |
| `m` | 움직임 보통 → 줄이기(걷기·달리기 없음) → 정지 |
| `n` | 데모에서만: 모의 장면 대기 → 시작 → 작업 → 확인 요청 → 검증 통과 → 데모 데이터 |
| `r`, `?`, `q` | 새로고침, 도움말, 종료 (상세 콘솔과 같음) |

데모의 모의 장면은 화면 표현만 바꿉니다. 헤더에 `모의 장면 n/5`가 표시되고 실제 CLI 호출, 검증 실행, 파일 기록은 없습니다. 두 펫은 사용자가 준 참고 이미지를 보고 이 프로젝트에서 작은 도트(Codex 12×12, Claude 14×7)로 다시 그린 것으로, 원본 그림을 그대로 옮긴 것은 아닙니다. 몸 프레임(대기·깜빡임·걷기 2·기쁨·오류)과 소품(화면·키보드·헬멧·망치·생각 말풍선·`?`·`!`·반짝임·빗자루·`z`)은 `console/sprites.py`의 문자열 배열과 팔레트로 바꿀 수 있습니다. 실행할 때 이미지 파일을 읽거나 내려받지 않습니다.

### 화면

상세 콘솔입니다. `--demo --demo-results failed --console`을 108×30 가상 터미널에서 연 화면입니다.

```text
 Orca Orchestrator · 데모 (connected) · 실제 CLI를 호출하지 않음 · 저장소 데모 (포함된 예시) · 코드 HEAD 3…
 Runtime 연결됨 · Orca 1.4.264 (검증 버전) · 바인딩 있음 · Run run_0123456789ab · Example objective
 조회 01:20:01 · Worker 전송 보류 · 사유 8건 (4: 상세)
 1 작업  2 변경 검토  3 복구  4 전송 전 점검
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
━작업 목록━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━─작업 상세────────────────────────────────────
 필터 전체 · 2/2개 · f 다음 필터 · F 이전 필터                 T-1 · 작업 계약 검증
    ID   상태         검증  실행  이름                         상태 ✗ 검증 실패 · 검증 0/1 통과
 >  T-1  ✗ 검증 실패  0/1         작업 계약 검증               재개 판단 검증 실패 · unit-tests 검증 실패
    T-2  - 대기       0/1         요구사항 추적 표시           다음 행동 원인을 고친 뒤 verify --task T-1
                                                               --check unit-tests로 직접 다시 실행

                                                               요구사항과 인수 조건
                                                               FR-01 미충족 (T-1 미완료) · PRD 입력 및
                                                               작업 계약
                                                                 인수 조건: 요구사항 ID·수락 기준·작업
                                                               ID·의존성이 연결되고 순환 DAG는 거절된다.
─진행·결과──────────────────────────────────────────────────────────────────────────────────────────────────
 실행 중인 작업 없음 · 포커스 작업 목록

 r 새로고침  f 필터  v 검증 실행  s 흐름 실행  ? 도움말  q 종료
```

- **상단:** 데모·실제 연결 구분, 저장소·코드 기준·작업 정의, Runtime 연결·Orca 버전·바인딩·현재 Run, 마지막 조회 시각과 조회 중·실패 상태, Worker 전송 보류와 사유 수. 터미널보다 긴 줄은 `…`로 줄이며 전체 내용은 탭 4에 있습니다.
- **작업 (1):** 왼쪽 목록에 작업 ID·상태·검증 통과 수·실행 상태·이름, 오른쪽 상세에 요구사항과 인수 조건, 선행 작업과 대기 이유, 검증 항목별 결과와 현재 작업 정의·코드에 유효한지, 검증한 코드, 연결된 변경 파일, 마지막 실행·중단 이유·남은 확인·다음 행동, 가능한 동작과 불가 이유가 나옵니다.
- **변경 검토 (2):** 코드 기준, 기준 버전 대비 변경과 연결되지 않은 변경, 보호 경로, 승인 상태와 차단 사유, 요구사항 추적.
- **복구 (3):** 재개 판단, 마지막 흐름, 작업별 실행 기록(종료 미확인 여부, 마지막 관측 시각, 지금 할 일)과 확인한 뒤 실행할 `handoff` 명령.
- **전송 전 점검 (4):** Orca 연결 전체 내용, 사용량(`미확인`), Worker 전송 판단과 보류 이유, `p`로 실행하는 읽기 전용 점검(Provider, 보낼 작업과 명령, 차단 사유). 보내는 동작은 없습니다.
- **하단:** 실행 중인 검증의 작업·검증 조건·pid·경과 시간·제한 시간, 흐름 단계와 결과 요약, 기록 저장 실패와 복구 안내, 현재 포커스. 실행기가 알려 주는 단계와 요약만 보여 주며 테스트 출력을 실시간으로 흘려보내지 않습니다(실패하면 출력 마지막 부분을 보여 줌).
- 상태는 색 외에 기호와 글자로 구분합니다: `✓ 완료`, `✗ 검증 실패`, `↻ 재확인`, `▸ 준비`, `- 대기`, `! 실행 확인 필요`. 선택한 작업은 `>`로 표시합니다.
- 폭이 100칸보다 좁으면 목록과 상세를 위아래로 놓고, 목록에서 `Enter`를 누르면 상세만 크게 보며 `Esc`로 돌아옵니다. 긴 이름·경로·오류는 목록에서 줄이고 상세에서 줄바꿈해 모두 보여 줍니다.

### 단축키

| 키 | 동작 |
| --- | --- |
| `r` | 다시 조회합니다. 조회 중에 누르면 끝난 뒤 한 번만 더 조회합니다. 자동 갱신은 없습니다. |
| `1`–`4` | 작업, 변경 검토, 복구, 전송 전 점검 탭 |
| `↑`·`↓`, PgUp·PgDn, Home·End | 목록 이동과 스크롤 |
| `Tab`·`Shift+Tab` | 포커스 이동 (현재 포커스는 하단에 표시) |
| `Enter`·`Esc` | 상세로 이동 · 목록으로 돌아가기 |
| `f`·`F` | 상태 필터 (전체, 진행 필요, 준비, 대기, 재확인, 검증 실패, 완료, 실행 확인 필요) |
| `v` | 선택한 작업의 지원되는 로컬 검증 실행 (확인 후) |
| `s` | 로컬 검증 흐름 시작·이어가기 (확인 후) |
| `x` | 실행 중지 |
| `a`·`h` | 탭 2에서 최종 승인 · 사유를 입력해 보류 |
| `p`·`o` | 탭 4에서 전송 전 점검 · Provider 전환 |
| `?` | 도움말 |
| `q`, `Ctrl+C`, `Ctrl+Q` | 종료 ([종료와 복구](#종료와-복구)) |

한글 입력 상태에서도 같은 자리의 키(`ㄱ` 새로고침, `ㅂ` 종료 등)가 동작합니다. 지금 쓸 수 없는 동작은 하단 키 안내에서 흐리게 보이고, 누르면 이유를 알려 줍니다.

### 검증·흐름·승인

- `v`와 `s`는 실행 전에 대상 저장소, 작업, 실행할 검증 조건과 명령, 제한 시간, 기록할 파일, 바꾸지 않는 것(작업 정의의 `command`, 다른 결과, 인증 환경변수)을 보여 주고 `y`로 확인해야 실행합니다. 데모, `--results` 없음, 작업 정의 오류, 다른 실행 진행 중, 마지막 조회 실패, 종료 미확인 실행이 있으면 실행하지 않고 이유를 보여 줍니다.
- 이 화면은 기록하는 동작을 한 번에 하나만 실행합니다. 다른 세션과는 기존 작업 잠금(`<결과 파일>.run-<id>.lock`)이 같은 작업의 중복 실행을 막습니다. 키를 여러 번 눌러도 실행은 한 번입니다.
- 검증 결과·흐름 상태·실행 기록·승인 기록은 기존 JSON 형식 그대로 같은 파일에 남으므로 CLI와 섞어 써도 됩니다.
- 최종 승인(`a`)은 화면에 보이는 검토 상태(작업 정의·검증 대상 코드·변경 파일·검증 결과·연결 없는 변경 목록·기존 승인 기록)를 함께 넘깁니다. 기록 직전에 결과 파일 잠금 안에서 모두 다시 읽어 대조하고, 하나라도 바뀌었으면 기록하지 않고 다시 검토하라고 안내합니다. 연결된 작업이 없는 변경은 확인란을 직접 체크해야 하고, 보류(`h`)는 사유를 입력해야 기록됩니다.
- **최종 변경 승인은 Worker 실행 승인이 아닙니다.** 승인해도 Worker 전송 차단 사유(실행 승인 없음, 4-A 미통과 등)는 그대로입니다.
- 화면 이동, 새로고침, 전송 전 점검, 종료는 검증·승인·Worker 실행을 일으키지 않습니다. 조회와 점검은 Orca의 `status`·`run-current`와 읽기 전용 Git 명령만 실행합니다.

### 종료와 복구

- 실행 중인 것이 없으면 `q`로 바로 닫히고 터미널 화면과 입력 모드가 원래대로 돌아옵니다.
- 검증이나 흐름이 실행 중이면 `계속 보기`, `끝나면 닫기`, `중지하고 닫기`를 고릅니다(대화상자에서 `Ctrl+C`를 한 번 더 누르면 `중지하고 닫기`). 중지하면 테스트 프로세스를 끝내지만 그 하위 프로세스까지 끝났는지는 확인하지 않으므로, 시간 초과와 같이 실행 기록에 `실행 상태 확인 필요`(종료 미확인)로 남고 결과는 기록하지 않습니다. 흐름이 검증 사이에 있으면 다음 검증을 시작하지 않고 멈추며, 이때는 종료 미확인이 아닙니다.
- 중지하는 동안 `Ctrl+C`를 한 번 더 누르면 기록을 기다리지 않고 닫습니다. 이 경우와 탭을 닫거나 프로세스가 강제 종료된 경우 실행 기록은 `실행 중`으로 남고 OS가 잠금을 풀어, 다음 조회에서 `실행 상태 확인 필요`로 판정됩니다. SIGTERM·SIGHUP은 `중지하고 닫기`와 같이 처리합니다(macOS·Linux).
- TUI는 종료 확인을 기록하지 않습니다. 복구 탭이 보여 주는 명령(화면을 연 인자 그대로)에 확인한 내용을 적어 직접 실행합니다.

```bash
python -m orca_orchestrator.handoff --tasks plan.json --results results.json --repo . --confirm-stopped T-2 --note '확인한 내용'
```

- 조회가 실패하거나 45초 넘게 끝나지 않으면 이전 결과를 지우지 않되 상단과 각 탭에 `최신이 아님`을 표시하고, 다시 조회할 때까지 기록하는 동작을 막습니다. 늦게 도착한 조회 결과는 버립니다.

### 확인한 범위와 제한

- Textual 헤드리스 테스트(`App.run_test`)로 장면별 표시와 조작을, 실제 가상 터미널(pty)과 VT100 에뮬레이터로 데모와 예제 저장소의 레이아웃, 키 입력, 한글 폭, 크기 변경(120×36 → 80×24), 실제 테스트 프로세스 실행·흐름·승인, 종료 후 터미널 복원(대체 화면, 커서, 마우스, 입력 모드)을 확인했습니다(macOS, Python 3.11, Textual 8.2.8).
- 픽셀 마당은 Textual 헤드리스 테스트(클릭·키·크기 변경·좁은 화면·색상 제한·`NO_COLOR`)와 가상 터미널(pty, 120×34)에서 truecolor(`COLORTERM=truecolor`)·256색(`TERM=xterm-256color`)·16색(`TERM=xterm`)·`NO_COLOR` 각각의 렌더링, `--console`, 모의 장면 전환, `q` 종료 후 대체 화면·마우스 모드 복원을 확인했습니다(macOS, Python 3.11, Textual 8.2.8). 화면 모양은 Textual 스크린샷(SVG)으로 확인했습니다. **실제 Orca 터미널 안에서 마당의 색, 반블록 정렬, 마우스 클릭은 아직 확인하지 않았습니다.** 그 환경의 truecolor 지원과 글꼴·행 간격에 따른 픽셀 비율도 미확인입니다.
- Orca 1.4.268 터미널(macOS)에서 `--once`로 읽기 전용 상태 조회와 `ORCA_CLI_BIN_DIR`로 CLI를 찾는 것을 확인했습니다. Orca 탭 안에서 사람이 TUI를 직접 조작하는 확인은 하지 않았습니다. 1.4.268은 검증 버전(1.4.264)이 아니어서 `미검증 버전`으로 표시됩니다.
- 사용량은 계속 `미확인`입니다. 테스트 출력은 실시간으로 수집하지 않습니다. 실행 기록 저장 경고는 검증 하나·흐름의 각 검증 단위로만 알립니다.

## 상태 화면

같은 셸에서 데모를 열 수 있습니다. 데모는 패키지에 포함된 응답 픽스처를 재생하며 Orca가 꺼져 있어도 동작합니다. 실제 CLI는 호출하지 않고, 화면 제목에 `데모`가 표시됩니다.

```powershell
python -m orca_orchestrator --demo
python -m orca_orchestrator --demo disconnected --once
```

`--demo` 뒤에 `connected`(기본), `disconnected`, `unbound`, `invalid` 중 하나를 붙이면 연결, 연결 끊김, 바인딩 없음, 응답 오류 장면을 볼 수 있습니다. `--once`는 화면을 한 번 출력하고 종료합니다.

`--once --json`은 같은 읽기 전용 조회 결과를 `orca-orchestrator/snapshot@1` JSON 문서 하나로 출력합니다(GUI용 읽기 전용 계약). 텍스트 `--once` 출력은 그대로이고, `--json`은 `--once` 없이 쓰거나 `--plain`·`--console`과 함께 쓰면 오류입니다. 필드·출처 규칙·고정 예시 문서는 [docs/snapshot-v1.md](docs/snapshot-v1.md)에 있습니다.

Snapshot의 `workers.recorded`는 저장된 실행 기록입니다. 실시간 Worker 관측은 미지원이며 `workers.live.availability`는 `not_implemented`입니다.

```bash
python -m orca_orchestrator --demo --demo-results worker --once --json
```

실제 상태는 Orca 터미널 탭에서 옵션 없이 실행합니다. 대화형 터미널에서는 [대화형 TUI](#대화형-tui)가 열리고, 이 절의 읽기 전용 화면은 `--plain`으로 열거나 `--once`·파이프로 출력합니다(Textual이 없을 때도 이 화면이 열립니다). CLI는 `ORCA_CLI_COMMAND`, Windows 기본 설치 경로, Orca 터미널이 넘겨주는 `ORCA_CLI_BIN_DIR`(macOS Orca 1.4.268에서 확인) 순서로 찾고 `PATH`는 찾지 않습니다.

```powershell
python -m orca_orchestrator
```

| 키 | 동작 |
| --- | --- |
| `r` | 다시 조회해 화면을 새로 그립니다. 자동 갱신은 없습니다. |
| `q` | 화면을 닫습니다. Ctrl+C도 같습니다. |
| `↑`·`↓`, PgUp·PgDn, Home·End | 내용이 창보다 길면 제목과 조작키는 고정한 채 나머지를 이동합니다. `j`·`k`, `g`·`G`도 됩니다. |

- 화면은 Orca 명령 중 `status --json`과 바인딩된 터미널의 `orchestration run-current --json`만 실행합니다. 그 밖의 Orca 명령은 실행 전에 거부합니다.
- `--tasks`를 지정하면 `--repo`(기본: 현재 폴더)의 검증 대상 파일을 읽고, 변경 확인에 읽기 전용 Git 명령(`rev-parse`, `diff`, `ls-files`)만 실행합니다. 그 밖의 Git 명령은 실행 전에 거부하며, Git에는 모델 인증 환경변수와 Orca 터미널 바인딩을 넘기지 않습니다.
- Runtime이 꺼졌거나 바인딩이 없으면 하단에 한 줄 안내가 나옵니다. 해석할 수 없는 응답은 `조회 불가`로 표시합니다.
- 이 상태 화면에서는 사용량을 `미확인`으로 표시하고 전송을 보류합니다. [감독 모드](#감독-모드)는 세션의 사용량 기록과 전송 조건을 따로 확인합니다.
- `Worker 명령`은 Worker 명령 근거 중 문서·소스로 확인한 항목과 이 호스트에서 실측한 항목의 수입니다. 자세한 내용은 [Worker 전송 전 점검](#worker-전송-전-점검)에 있습니다.
- `재개`와 `마지막 실행`은 실행 기록을 읽어 보여줍니다. 화면은 흐름을 시작하거나 재개하지 않으며, `r`은 파일과 저장소 상태를 다시 읽기만 합니다.
- 화면을 닫으면 이 터미널만 원래 화면으로 돌아갑니다. Orca Runtime, Run, 사용자 세션에는 영향이 없습니다.

## 작업 목록

### 계획 초안 만들기 (Plan Bootstrap)

`init_plan`은 입력한 목표 하나와 작업 목록을 기존 `task-plan@1` 계약으로 검증합니다. 프로젝트 루트에서 첫 명령은 초안을 화면에만 출력하고, 두 번째 명령은 새 파일을 만듭니다.

```powershell
python -m orca_orchestrator.init_plan --goal "계획 검증" --acceptance "순환 거부" --task T1 "순환 검사"
python -m orca_orchestrator.init_plan --repo . --goal "계획 검증" --acceptance "순환 거부" --task T1 "순환 검사" --task T2 "회귀 시험" --depends-on T2 T1 --base HEAD --output plan.json
```

목표는 요구사항 제목이 됩니다. 모든 작업은 같은 요구사항(기본 ID `R-1`, `--requirement-id`로 지정)에 연결됩니다. `--depends-on T2 T1`은 T1이 T2의 선행 작업이라는 뜻입니다. 각 작업의 기본 검증은 내장 `unit-tests`입니다. `--check T2 unit-tests "두 작업의 순환 거부"`로 검증 조건을 설명할 수 있습니다. 설명은 명령으로 실행되지 않습니다. 변경·보호 경로는 `--help`에서 확인하세요.

`--output`은 `--repo` 루트에 새 JSON 파일명만 받습니다. 링크가 없는 실제 폴더와 하드 링크를 지원하는 파일 시스템이 필요합니다. 셸의 `>`는 기존 파일을 지울 수 있습니다. 초안을 열어 검토·수정하고 비교 기준을 고정하려면 `HEAD`를 커밋 SHA로 바꾸세요. 새 결과 파일명을 사용해 아래처럼 확인합니다. 검증 실행과 승인 기록은 없으며 결과가 없으면 `review`는 승인 보류로 종료 코드 1을 반환합니다. 초안을 감독 모드 루프에 쓰려면 worktree 밖에 저장해 `loop start --tasks`로 넘깁니다. [docs/loop-m1.md](docs/loop-m1.md#작업-계획-파일-planjson)를 참고하세요.

```powershell
python -m orca_orchestrator.loop check-plan --tasks plan.json --results results.json --repo .
python -m orca_orchestrator.flow --dry-run --tasks plan.json --results results.json --repo .
python -m orca_orchestrator.review --tasks plan.json --results results.json --repo .
```

### 데모와 작업 상태

데모는 포함된 작업 정의와 검증 결과를 읽습니다. 선행 작업 `T-1`의 검증 결과를 바꿔 `T-2`의 상태를 볼 수 있습니다.

```powershell
python -m orca_orchestrator --demo --once
python -m orca_orchestrator --demo --demo-results failed --once
python -m orca_orchestrator --demo --demo-results approved --once
```

`--demo-results`는 `passed`(기본), `failed`, `none`, `approved`(승인됨), `changed`(승인 후 코드 변경), `protected`(보호 경로 변경), `interrupted`(실행 중 중단), `worker`(Worker 상태 조회 실패), `worker-finishing`(Worker 작업 완료·터미널 정리 중), `worker-exited`(Worker 종료 확인) 중 하나입니다. `failed`는 흐름이 `T-1` 검증 실패로 멈춘 장면이며 작업 목록은 다음과 같습니다.

```text
작업 목록   2개 · 검증 실패 1 · 대기 1 · 데모 계획 · 선행 작업 검증 실패
  T-1  검증 실패  작업 계약 검증 · FR-01 · 검증 실패: unit-tests
  T-2  대기       요구사항 추적 표시 · FR-07 · 선행 T-1
                  대기 사유: 선행 작업 T-1 검증 실패
요구사항    FR-01 미충족 (T-1 미완료) · FR-07 미충족 (T-2 미완료)
다음 작업   없음 · T-1: unit-tests 검증 실패 (외 1건)
흐름        중단 · T-1/unit-tests · 11-26 20:00:05 · 검증 실패 (종료 코드 1) · …
재개        진행할 수 없음 · T-1: unit-tests 검증 실패
코드 기준   HEAD 3c1d5e7 + 커밋 전 변경 · 지문 5f0c1e2d · 현재 코드 결과 1/1
변경        main(8e0f2a4) 대비 4개 · T-1 2 · T-2 1 · 확인 필요 1
  README.md (수정) → 연결된 작업 없음 · 확인 필요
  src/orca_orchestrator/tasks/contract.py (수정) → T-1
  src/orca_orchestrator/tasks/progress.py (수정) → T-1
  src/orca_orchestrator/tui/render.py (수정) → T-2
보호 경로   변경 없음 · docs/PRD.md, src/orca_orchestrator/orca/dispatch.py
최종 승인   보류 · 사유 2건 · 해결 전에는 승인할 수 없음
  · T-1: unit-tests 검증 실패
  · T-2: screen-tests 결과 없음
```

직접 정의한 작업은 `--tasks`로, 기록된 검증 결과는 `--results`로, 검토할 저장소는 `--repo`(기본: 현재 폴더)로 지정합니다. 화면에는 파일 이름만 표시하고, `r`을 누르면 파일과 저장소 상태를 다시 읽습니다.

```powershell
python -m orca_orchestrator --tasks plan.json --results results.json --repo .
```

파일 형식은 [`demo_task_plan.json`](src/orca_orchestrator/fixtures/demo_task_plan.json)과 [`demo_results_failed.json`](src/orca_orchestrator/fixtures/demo_results_failed.json)을 참고하세요. 작업 정의에는 요구사항(`id`, `title`, `acceptance`)과 작업(`id`, `title`, `requirements`, `depends_on`, `checks`)이 들어갑니다. 변경 검토에 쓰는 비교 기준 `base`(Git 리비전)와 작업별 `paths`(이 작업이 바꾸는 경로), `protected_paths`(바꾸면 안 되는 경로)는 선택 항목이며 경로는 저장소 루트 기준 `/` 구분 상대 경로입니다. 검증 결과는 작업·검증 조건별 `passed` 또는 `failed`입니다.

- 작업은 모든 검증 조건이 현재 계획에 맞는 `passed`일 때만 `완료`입니다. 하나라도 `failed`면 `검증 실패`이며 완료되지 않습니다.
- 결과에는 검증 당시 검증 조건의 지문(`check_digest`)과 검증한 코드의 지문(`source_digest`)이 함께 기록됩니다. 그 뒤 해당 검증 조건(ID·설명·`command` 문구)이나 검증 대상 파일이 바뀌었거나, 지문이 없는 이전 결과는 현재 상태에 맞는지 판단할 수 없으므로 `재확인`으로 표시하고 완료로 세지 않습니다.
- `다음 작업`은 흐름이 고를 작업과 이유, `흐름`은 마지막 흐름 실행이 멈춘 이유입니다. `코드 기준`, `변경`, `보호 경로`, `최종 승인`은 [로컬 검증부터 승인까지](#로컬-검증부터-승인까지)에서 설명합니다.
- 직접 선행 작업이 모두 완료되면 `준비`, 아니면 `대기`입니다. `대기`에는 실패하거나 아직 검증되지 않은 선행 작업이 사유로 표시됩니다.
- 요구사항은 연결된 작업이 모두 완료되면 `충족`입니다. 연결된 작업이 없거나 미완료 작업이 있으면 `미충족`입니다.
- 중복 ID, 정의되지 않은 요구사항·선행 작업, 순환 의존성, 검증 조건이 없는 작업, 맞지 않는 검증 결과는 오류로 표시하고 상태를 판정하지 않습니다.
- 화면은 검증 명령을 실행하거나 작업을 Worker에 보내지 않습니다. 작업 정의의 `command`는 설명용이며 어디에서도 실행되지 않습니다.

### 로컬 검증 실행

로컬 `verify`는 내장 `unit-tests` 검증 조건에 따라 저장소 루트에서 `python -m unittest discover -s tests`를 셸 없이 실행합니다. 추가 검증 명령을 쓰는 [감독 모드](#감독-모드)는 별도 허용 목록을 사용합니다. 아래는 데모 작업 정의로 확인한 예입니다.

```powershell
python -m orca_orchestrator.verify --tasks src/orca_orchestrator/fixtures/demo_task_plan.json --results "$env:TEMP\orca-demo-results.json" --task T-1 --check unit-tests
```

```text
실행: T-1/unit-tests → python -m unittest discover -s tests (한 번, 제한 600초)
검증 통과 · T-1/unit-tests · 종료 코드 0 · Ran 254 tests · OK
기록: orca-demo-results.json (다른 결과 0건 보존)
```

결과는 같은 결과 파일을 `--results`로 지정해 상태 화면에서 확인합니다. 화면을 열어 둔 채 검증을 다시 실행했다면 `r`을 눌러 파일을 다시 읽습니다.

```powershell
python -m orca_orchestrator --tasks src/orca_orchestrator/fixtures/demo_task_plan.json --results "$env:TEMP\orca-demo-results.json"
```

```text
작업 목록   2개 · 완료 1 · 준비 1 · demo_task_plan.json · orca-demo-results.json
  T-1  완료       작업 계약 검증 · FR-01 · 검증 1/1 통과
  T-2  준비       요구사항 추적 표시 · FR-07 · 선행 T-1 완료
```

- 지정한 작업과 검증 조건이 작업 정의에 있고, 작업 정의와 기존 결과 파일에 오류가 없을 때만 실행합니다. 그렇지 않으면 아무것도 실행하거나 바꾸지 않습니다.
- 종료 코드 0이면 `passed`, 그 밖이면 `failed`로 기록합니다. 같은 작업·검증 조건의 이전 결과만 바꾸고 다른 결과는 보존합니다.
- 실행 직전에 검증 대상 파일의 지문을 기록하고, 테스트가 도는 동안 그 파일이 바뀌면 어느 코드의 결과인지 알 수 없으므로 기록하지 않습니다.
- 테스트 중에는 결과 파일을 잠그지 않습니다. 저장할 때만 옆의 `<결과 파일>.lock`으로 한 번에 한 프로세스가 최신 파일을 다시 읽고 병합해 교체하므로, 여러 작업을 동시에 검증해도 결과가 모두 남습니다. 최신 파일을 해석할 수 없거나 저장에 실패하면 기존 파일을 그대로 두고 알립니다.
- 제한 시간(`--timeout`, 기본 600초)을 넘기거나, 실행 자체가 실패하거나, 실행된 테스트가 0개이면 결과를 기록하지 않고 원인을 알립니다. 자동으로 다시 실행하지 않습니다.
- 테스트 프로세스에는 Claude·Codex 인증 환경변수와 Orca 터미널 바인딩을 넘기지 않습니다.
- 다른 세션이 같은 작업을 실행 중이거나 그 작업의 이전 실행이 끝났는지 확인되지 않았으면 실행하지 않습니다(`2`). [중단과 이어받기](#중단과-이어받기)를 참고하세요.
- 종료 코드는 통과 `0`, 실패 `1`, 실행 전 거부 `2`, 시간 초과·실행 불가 `3`입니다.

## 로컬 검증부터 승인까지

[`examples/review_project`](examples/review_project)는 계산 함수를 구현하는 작업 `T-1`과 테스트를 쓰는 작업 `T-2`, 두 작업 모두 바꾸면 안 되는 명세 `docs/spec.md`가 있는 작은 저장소입니다. 아래는 이 예제를 임시 폴더에 복사해 **계획 선택 → 로컬 검증 → 변경과 증거 확인 → 사용자 승인 → 변경 후 재확인**을 저장소 루트의 같은 PowerShell에서 따라간 순서입니다. Git이 필요하며 Orca나 모델은 호출하지 않습니다. 시각, 커밋 ID, 지문, 테스트 수는 실행할 때마다 다릅니다.

준비: 기준 커밋 `base`에는 작업 정의와 명세만 넣습니다. `src/`와 `tests/`는 작업 결과로 새로 생긴 변경이 됩니다. `$a`는 이후 명령에 공통으로 넣는 인자입니다.

```powershell
$env:PYTHONPATH = "src;tests"
$demo = "$env:TEMP\orca-review-demo"
Copy-Item -Recurse examples/review_project $demo
git -C $demo init -q -b main
git -C $demo add .gitignore plan.json docs
git -C $demo -c user.name=example -c user.email=example@example.invalid commit -q -m base
git -C $demo tag base
$a = "--tasks", "$demo\plan.json", "--results", "$demo\results.json", "--repo", $demo
```

1. **계획 선택.** 흐름이 무엇을 할지 미리 봅니다. 아무것도 실행하거나 기록하지 않습니다.

```powershell
python -m orca_orchestrator.flow @a --dry-run
```

```text
다음 작업: T-1 · 선행 작업 없음 · unit-tests 결과 없음
진행할 수 없는 작업:
  T-2: 선행 작업 T-1 검증 결과 없음
```

2. **로컬 검증.** 선행 작업 순서대로 단위 테스트를 한 번씩 실행하고 결과와 검증한 코드 지문을 기록합니다.

```powershell
python -m orca_orchestrator.flow @a
```

```text
[1] 선택 T-1 · 선행 작업 없음 · unit-tests 결과 없음
    실행 T-1/unit-tests → python -m unittest discover -s tests (한 번, 제한 600초)
    통과 · 종료 코드 0 · Ran 2 tests · OK · 기록 results.json
[2] 선택 T-2 · 선행 T-1 완료 · unit-tests 결과 없음
    실행 T-2/unit-tests → python -m unittest discover -s tests (한 번, 제한 600초)
    통과 · 종료 코드 0 · Ran 2 tests · OK · 기록 results.json
흐름 끝남 · 모든 작업의 로컬 검증 통과 · 최종 사용자 승인 대기
이번 실행에서 완료한 작업: T-1, T-2
```

3. **변경과 증거 확인.** 기준 `base` 대비 바뀐 파일이 어느 작업에 속하는지, 각 결과가 어떤 코드를 검증했는지, 보호 경로가 그대로인지 봅니다. 아무것도 기록하지 않으며, 승인할 수 있으면 종료 코드 `0`, 보류 사유가 있으면 `1`입니다.

```powershell
python -m orca_orchestrator.review @a
```

```text
검토 · plan.json · results.json
코드 기준: HEAD a16e1bf + 커밋 전 변경 · 지문 abf0e938 (검증 대상 src/, tests/, 저장소 루트의 Python 모듈·패키지 파일 3개)
변경: base(a16e1bf) 대비 3개 · T-1 2 · T-2 1
  src/calc/__init__.py (추가) → T-1
  src/calc/ops.py (추가) → T-1
  tests/test_ops.py (추가) → T-2
보호 경로: 변경 없음 · docs/spec.md
추적 (요구사항 → 작업 → 검증 조건 → 결과 · 검증한 코드 · 변경 파일):
  R-1 충족 · 덧셈과 곱셈
    T-1 완료 · 계산 함수 구현
      unit-tests 통과 · 종료 코드 0 · python -m unittest discover -s tests · 2026-11-26T14:41:42Z · Ran 2 tests · OK · 검증한 코드 HEAD a16e1bf + 커밋 전 변경, 지문 abf0e938 (현재와 같음)
      변경 파일: src/calc/__init__.py (추가), src/calc/ops.py (추가)
  R-2 충족 · 회귀 테스트
    T-2 완료 · 계산 함수 테스트
      unit-tests 통과 · 종료 코드 0 · python -m unittest discover -s tests · 2026-11-26T14:41:43Z · Ran 2 tests · OK · 검증한 코드 HEAD a16e1bf + 커밋 전 변경, 지문 abf0e938 (현재와 같음)
      변경 파일: tests/test_ops.py (추가)
최종 승인: 승인 가능 · review --approve로 직접 승인 (자동 승인 없음)
```

4. **사용자 승인.** 사용자가 직접 승인을 기록합니다. 보류 사유가 하나라도 있으면 기록하지 않습니다.

```powershell
python -m orca_orchestrator.review @a --approve
```

```text
최종 승인: 승인됨 · 11-26 23:41:45 · 코드 abf0e938
승인 기록: results.approval.json · 이후 작업 정의·코드·변경 파일이 바뀌면 상태 화면에 재승인 필요로 표시됩니다.
```

상태 화면에서도 같은 상태를 봅니다. Orca 터미널이 아니면 위쪽 Orca 영역과 하단 안내가 달라지지만 작업 영역은 같습니다.

```powershell
python -m orca_orchestrator @a
```

```text
작업 목록   2개 · 완료 2 · plan.json · results.json
  T-1  완료       계산 함수 구현 · R-1 · 검증 1/1 통과
  T-2  완료       계산 함수 테스트 · R-2 · 검증 1/1 통과
요구사항    R-1 충족 · R-2 충족
다음 작업   없음 · 모든 작업 로컬 검증 완료
흐름        끝남 · 11-26 23:41:43 · 모든 작업의 로컬 검증 통과 · 최종 사용자 승…
재개        완료 · 다시 실행할 작업 없음
마지막 실행 T-2 · 종료 · 시작 11-26 23:41:42 · 세션 s-867ff732
  실행 ID pid:36960 · unit-tests 통과 (종료 코드 0) · Ran 2 tests · OK
  확인 완료 unit-tests · 남은 확인 없음
  다음 행동: review로 변경과 증거를 확인한 뒤 승인
코드 기준   HEAD a16e1bf + 커밋 전 변경 · 지문 abf0e938 · 현재 코드 결과 2/2
변경        base(a16e1bf) 대비 3개 · T-1 2 · T-2 1
  src/calc/__init__.py (추가) → T-1
  src/calc/ops.py (추가) → T-1
  tests/test_ops.py (추가) → T-2
보호 경로   변경 없음 · docs/spec.md
최종 승인   승인됨 · 11-26 23:41:45 · 코드 abf0e938
```

5. **변경 후 재확인.** 승인 뒤 코드를 고치면 예전 검증 결과는 `재확인`, 승인은 `재승인 필요`가 됩니다. 화면을 열어 두었다면 `r`을 누릅니다.

```powershell
Add-Content "$demo\src\calc\ops.py" "# changed after approval"
python -m orca_orchestrator @a
```

```text
작업 목록   2개 · 재확인 1 · 대기 1 · plan.json · results.json
  T-1  재확인     계산 함수 구현 · R-1 · 선행 작업 없음 · 재확인 필요: unit-tes…
  T-2  대기       계산 함수 테스트 · R-2 · 선행 T-1
                  대기 사유: 선행 작업 T-1 재확인 필요
요구사항    R-1 미충족 (T-1 미완료) · R-2 미충족 (T-2 미완료)
다음 작업   T-1 · 선행 작업 없음 · unit-tests 재확인 필요 (검증 후 코드 변경)
흐름        끝남 · 11-26 23:41:43 · 모든 작업의 로컬 검증 통과 · 최종 사용자 승…
재개        재확인 필요 · 다음 T-1 · flow로 직접 재개하면 다시 검증
마지막 실행 T-2 · 종료 · 시작 11-26 23:41:42 · 세션 s-867ff732
  실행 ID pid:36960 · unit-tests 통과 (종료 코드 0) · Ran 2 tests · OK
  확인 완료 unit-tests · 남은 확인 없음
  다음 행동: flow로 T-1 다시 검증
코드 기준   HEAD a16e1bf + 커밋 전 변경 · 지문 e502c7a4 · 현재 코드 결과 0/2
변경        base(a16e1bf) 대비 3개 · T-1 2 · T-2 1
  src/calc/__init__.py (추가) → T-1
  src/calc/ops.py (추가) → T-1
  tests/test_ops.py (추가) → T-2
보호 경로   변경 없음 · docs/spec.md
최종 승인   재승인 필요 · 승인 후 코드 변경 · 보류 사유 2건
  · T-1: unit-tests 재확인 필요 (검증 후 코드 변경)
  · T-2: unit-tests 재확인 필요 (검증 후 코드 변경)
```

흐름을 다시 실행하면 바뀐 코드로 다시 검증합니다.

```powershell
python -m orca_orchestrator.flow @a
```

```text
[1] 선택 T-1 · 선행 작업 없음 · unit-tests 재확인 필요 (검증 후 코드 변경)
[2] 선택 T-2 · 선행 T-1 완료 · unit-tests 재확인 필요 (검증 후 코드 변경)
흐름 끝남 · 모든 작업의 로컬 검증 통과 · 최종 사용자 승인 대기
```

검증이 모두 통과해도 상태 화면의 최종 승인은 사용자가 다시 승인할 때까지 그대로입니다.

```text
최종 승인   재승인 필요 · 승인 후 코드 변경
```

```powershell
python -m orca_orchestrator.review @a --approve
```

```text
최종 승인: 승인됨 · 11-26 23:41:56 · 코드 e502c7a4
승인 기록: results.approval.json · 이후 작업 정의·코드·변경 파일이 바뀌면 상태 화면에 재승인 필요로 표시됩니다.
```

6. **보호 경로 변경.** 보호 경로가 바뀌면 검증이 모두 통과해도 승인할 수 없습니다. 종료 코드는 `1`이며 승인 기록을 바꾸지 않습니다.

```powershell
Add-Content "$demo\docs\spec.md" "- div is out of scope"
python -m orca_orchestrator.review @a --approve
```

```text
최종 승인: 재승인 필요 · 승인 후 변경 파일 달라짐 · 보류 사유 2건
  · T-1: 보호 경로 변경 docs/spec.md (수정)
  · T-2: 보호 경로 변경 docs/spec.md (수정)
승인을 기록하지 않음 · 승인할 수 없음 · 보류 사유 2건
파일을 바꾸지 않았습니다.
```

상태 화면에는 다음처럼 나옵니다.

```text
  docs/spec.md (수정) → 연결된 작업 없음 · 확인 필요 · T-1, T-2 보호 경로
보호 경로   변경 2건 · 승인 보류
```

### 판정 규칙

- **검증한 코드:** 검증 대상은 `--repo` 아래 `src/`와 `tests/`의 파일, 그리고 저장소 루트의 Python 모듈(`*.py`)과 정규 패키지(`__init__.py`가 있는 폴더)이며, 커밋하지 않은 변경도 포함합니다. 단위 테스트는 저장소 루트에서 `python -m`으로 실행되어 루트 모듈을 import할 수 있으므로 루트 모듈도 넣었습니다. 루트 모듈이 없는 저장소의 지문은 이전과 같아 기존 결과가 그대로 유효합니다. `__init__.py`가 없는 폴더(`docs/`, 네임스페이스 패키지)와 `pyproject.toml`·`requirements.txt` 같은 설정·의존성 파일은 지문에 넣지 않습니다. 테스트는 설치된 패키지가 아니라 `src/`에서 불러오기 때문이며, 이런 파일이 바뀌면 변경 파일 지문이 바뀌어 승인은 `재승인 필요`가 됩니다. 결과마다 실행 직전 파일 내용의 지문(`source_digest`)을 기록하고, 현재 파일의 지문과 같을 때만 그 결과를 씁니다. Git `HEAD`와 커밋 전 변경 여부는 표시용이며, `HEAD`가 같아도 파일이 다르면 다른 코드로 봅니다. 캐시(`__pycache__`, `*.pyc`), 숨김 파일·폴더, 작업 정의·결과 파일과 `.lock`·`.flow.json`·`.approval.json`·`.tmp` 파일은 지문에 넣지 않으므로 테스트 실행이나 결과 저장으로 결과가 만료되지 않습니다.
- **이전 결과:** 지문이 없는 이전 결과 파일도 그대로 읽습니다. 다만 어떤 코드를 검증했는지 알 수 없으므로 `재확인`(코드 기준 없는 결과)으로 표시하고, 흐름이 통과 결과를 다시 검증합니다. 이런 결과로는 승인할 수 없습니다.
- **변경 파일:** 작업 정의의 `base` 대비 커밋된 변경, 커밋 전 변경, Git이 무시하지 않는 새 파일을 모읍니다. 각 파일은 `paths`가 덮는 작업에 연결하고, 연결할 작업이 없으면 `확인 필요`로 표시합니다. 작업 정의·결과 파일과 그 부속 파일, 캐시는 목록에서 뺍니다.
- **보호 경로:** 작업의 `protected_paths` 아래 파일이 `base`와 다르면(수정·삭제·추가) 그 작업과 파일을 보여주고 승인을 보류합니다. `base`가 없거나 찾을 수 없거나, `--repo`가 Git 저장소의 최상위 폴더가 아니면 비교 불가로 보류합니다.
- **승인 조건:** 모든 검증 조건이 현재 작업 정의와 현재 코드에 맞는 `passed`이고, 모든 요구사항에 작업이 연결되어 있고, 변경 비교가 되고, 보호 경로가 그대로일 때만 `--approve`가 기록됩니다. 연결할 작업이 없는 변경이 있으면 내용을 확인한 뒤 `--confirm-unlinked`를 함께 줍니다. 기록은 `<결과 파일 이름>.approval.json`에 남습니다.
- **재승인:** 승인 뒤 작업 정의, 검증 대상 코드, 변경 파일 목록이나 내용, `base`가 가리키는 커밋이 바뀌거나 보류 사유가 다시 생기면 `재승인 필요`로 표시합니다.
- **보류:** `python -m orca_orchestrator.review @a --hold "사유"`로 사유와 함께 보류를 기록합니다.
- **자동 승인 없음:** 흐름 완료, 상태 화면의 `r`, 테스트 통과는 승인 기록을 만들거나 바꾸지 않습니다. 승인과 보류는 `review`에 `--approve` 또는 `--hold`를 줄 때, 또는 TUI의 승인·보류 대화상자에서 사용자가 확인할 때만 기록됩니다. TUI 승인은 검토한 화면 상태와 기록 직전 상태가 같을 때만 기록됩니다.
- **종료 코드:** `review`는 승인 가능·승인 기록·보류 기록 `0`, 보류 사유가 있거나 승인을 거부하면 `1`, 작업 정의나 결과 파일을 쓸 수 없으면 `2`입니다.

### 흐름 규칙

- **선택 규칙:** 계획 순서에서 선행 작업이 모두 완료됐고, 자동 실행할 수 있는 검증 조건(`unit-tests`) 중 결과가 없거나 재확인이 필요한 통과 결과가 남은 첫 작업을 고릅니다. 같은 파일과 코드면 항상 같은 작업을 고릅니다.
- **멈추는 경우:** 검증 실패(`1`), 실행 전 거부(`2`), 시간 초과·실행 불가·실행된 테스트 0개·테스트 중 코드 변경·결과 기록 실패(`3`), 더 고를 작업 없음(`4`), `--max-tasks` 도달(`5`)에서 멈춥니다. 다른 세션이 작업을 실행 중이면(`6`), 이전 실행이 끝났는지 확인해야 하면(`7`) 아무것도 시작하지 않습니다. 모든 작업이 끝나면 `0`입니다. 멈춘 작업과 이유를 출력하고 `<결과 파일 이름>.flow.json`에도 남겨 상태 화면에 보여줍니다. 같은 명령을 다시 실행하면 저장된 결과에서 이어갑니다.
- **재실행하지 않는 것:** 흐름은 실패한 검증을 자동으로 다시 실행하지 않습니다. 원인을 고친 뒤 `python -m orca_orchestrator.verify`로 그 검증을 직접 실행하고, 흐름을 다시 실행해 이어갑니다. 작업 정의의 `command` 문자열은 실행하지 않습니다.
- **파일:** 검증 결과는 기존 `--results` 형식으로 저장하며 다른 작업의 결과를 보존합니다. 저장과 승인 기록 때만 `<결과 파일>.lock`으로 잠급니다.
- 흐름이 검증 실패로 멈춘 장면은 `python -m orca_orchestrator --demo --demo-results failed`로 볼 수 있습니다.

## 중단과 이어받기

작업을 맡은 세션은 실행 기록(`<결과 파일 이름>.handoff.json`)에 작업 ID, 요구사항, 검증 조건, 작업 범위(`paths`·`protected_paths`), 비교 기준 버전, 시작할 때의 코드 기준, 검증 프로세스의 실행 ID를 남기고, 끝나거나 멈추면 완료한 확인, 남은 확인, 중단 이유, 다음 행동을 남깁니다. 테스트 출력과 diff는 복사하지 않고 결과 파일 항목과 변경 지문을 참조합니다. 아래는 앞 절과 같은 예제로 **실행 → 중단 → 인수인계 확인 → 재개**를 따라간 순서이며, 명령마다 새 Python 프로세스가 별도 세션으로 동작합니다.

준비는 앞 절과 같고 폴더 이름만 다릅니다.

```powershell
$env:PYTHONPATH = "src;tests"
$demo = "$env:TEMP\orca-handoff-demo"
Copy-Item -Recurse examples/review_project $demo
git -C $demo init -q -b main
git -C $demo add .gitignore plan.json docs
git -C $demo -c user.name=example -c user.email=example@example.invalid commit -q -m base
git -C $demo tag base
$a = "--tasks", "$demo\plan.json", "--results", "$demo\results.json", "--repo", $demo
```

1. **실행.** 작업 하나만 검증하고 멈춥니다(종료 코드 `5`). 끝에 이 실행의 인수인계가 나옵니다.

```powershell
python -m orca_orchestrator.flow @a --max-tasks 1
```

```text
[1] 선택 T-1 · 선행 작업 없음 · unit-tests 결과 없음
    실행 T-1/unit-tests → python -m unittest discover -s tests (한 번, 제한 600초)
    통과 · 종료 코드 0 · Ran 2 tests · OK · 기록 results.json
흐름 멈춤 · T-2 · 지정한 작업 수(1)만큼 실행 · 다음 작업 T-2
이번 실행에서 완료한 작업: T-1
인수인계: 이어가기 가능 · 다음 T-2 · flow로 직접 재개
  마지막 실행 T-1 · 종료 · 시작 11-26 23:42:07 · 세션 s-7e3624f8
  실행 ID pid:31420 · unit-tests 통과 (종료 코드 0) · Ran 2 tests · OK
  확인 완료 unit-tests · 남은 확인 없음
  다음 행동: flow로 T-2 진행
```

2. **중단.** 다음 작업을 실행하다 끊긴 상황을 재현하려고 제한 시간을 아주 짧게 줍니다. 테스트 프로세스는 중지되지만 그 하위 프로세스까지 끝났는지는 확인할 수 없으므로 `실행 상태 확인 필요`로 기록합니다(종료 코드 `3`). 프로그램이 강제로 종료돼 종료 기록을 남기지 못한 경우도 같은 상태로 판정합니다.

```powershell
python -m orca_orchestrator.flow @a --timeout 0.001
```

```text
[1] 선택 T-2 · 선행 T-1 완료 · unit-tests 결과 없음
    실행 T-2/unit-tests → python -m unittest discover -s tests (한 번, 제한 0.001초)
흐름 중단 · T-2/unit-tests · 제한 시간 0.001초 초과 · 하위 프로세스 종료 미확인 · 실행 상태 확인 필요로 기록함
```

3. **인수인계 확인.** 새 세션에서 실행 기록을 현재 작업 정의·코드·결과와 대조합니다. 아무것도 실행하지 않으며, 확인이 필요하면 종료 코드 `7`입니다.

```powershell
python -m orca_orchestrator.handoff @a
```

```text
인수인계 · plan.json · results.json · 기록 results.handoff.json
현재 코드: HEAD f096b05 + 커밋 전 변경 · 지문 abf0e938
재개: 실행 상태 확인 필요 · T-2 · unit-tests 제한 시간 0.001초 초과 · 하위 프로세스 종료 미확인
다음 행동: pid:29284 종료 확인 후 handoff --confirm-stopped T-2
작업별 상태:
  T-1  완료 · 현재 작업 정의·코드에 유효한 결과
       마지막 실행 T-1 · 종료 · 시작 11-26 23:42:07 · 세션 s-7e3624f8
       실행 ID pid:31420 · unit-tests 통과 (종료 코드 0) · Ran 2 tests · OK
       확인 완료 unit-tests · 남은 확인 없음
       시작 기준: HEAD f096b05 + 커밋 전 변경 · 지문 abf0e938 (현재와 같음) · 비교 기준 base(f096b05) · 변경 3개
       결과 참조: results.json#T-1/unit-tests
       지금 할 일: 다시 실행하지 않음
  T-2  실행 상태 확인 필요 · unit-tests 제한 시간 0.001초 초과 · 하위 프로세스 종료 미확인
       마지막 실행 T-2 · 종료 미확인 · 시작 11-26 23:42:08 · 세션 s-db0dcb5f
       실행 ID pid:29284 · 종료 미확인 · unit-tests 제한 시간 0.001초 초과 · 하위 프로세스 종료 미확인
       확인 완료 없음 · 남은 확인 unit-tests
       시작 기준: HEAD f096b05 + 커밋 전 변경 · 지문 abf0e938 (현재와 같음) · 비교 기준 base(f096b05) · 변경 3개
       지금 할 일: pid:29284 종료 확인 후 handoff --confirm-stopped T-2
확인할 것: 실행 ID의 테스트 프로세스와 그 하위 프로세스가 모두 끝났는지 (작업 관리자 등)
```

이 상태에서 흐름을 실행해도 같은 작업을 다시 실행하지 않습니다(종료 코드 `7`). `verify`로 직접 실행해도 거부합니다.

```powershell
python -m orca_orchestrator.flow @a
```

```text
흐름 시작 안 함 · T-2 · unit-tests 제한 시간 0.001초 초과 · 하위 프로세스 종료 미확인 · pid:29284 종료 확인 후 handoff --confirm-stopped T-2
아무것도 실행하지 않았습니다. python -m orca_orchestrator.handoff로 실행 기록을 확인할 수 있습니다.
```

상태 화면에는 다음처럼 나옵니다.

```powershell
python -m orca_orchestrator @a
```

```text
다음 작업   보류 · T-2 실행 상태 확인 필요 (재개 참고)
흐름        시작 안 함 · T-2 · 11-26 23:42:10 · unit-tests 제한 시간 0.001초 초…
재개        실행 상태 확인 필요 · T-2 · unit-tests 제한 시간 0.001초 초과 · 하…
마지막 실행 T-2 · 종료 미확인 · 시작 11-26 23:42:08 · 세션 s-db0dcb5f
  실행 ID pid:29284 · 종료 미확인 · unit-tests 제한 시간 0.001초 초과 · 하위 프…
  확인 완료 없음 · 남은 확인 unit-tests
  다음 행동: pid:29284 종료 확인 후 handoff --confirm-stopped T-2
최종 승인   보류 · 사유 2건 · 해결 전에는 승인할 수 없음
  · T-2: 실행 상태 확인 필요 · unit-tests 제한 시간 0.001초 초과 · 하위 프로세…
  · T-2: unit-tests 결과 없음
```

4. **확인 후 재개.** 실행 ID의 프로세스가 끝났는지 확인한 뒤, 무엇을 확인했는지와 함께 기록합니다. 기록만 하고 재개는 하지 않습니다.

```powershell
python -m orca_orchestrator.handoff @a --confirm-stopped T-2 --note "작업 관리자에서 테스트 프로세스 종료 확인"
```

```text
중지 확인 기록: T-2 · a-20261126T144208Z-0de484 · 작업 관리자에서 테스트 프로세스 종료 확인
재개는 python -m orca_orchestrator.flow로 직접 실행합니다.
현재 코드: HEAD f096b05 + 커밋 전 변경 · 지문 abf0e938
재개: 이어가기 가능 · 다음 T-2 · flow로 직접 재개
다음 행동: flow로 T-2 진행
```

사용자가 흐름을 실행해야 이어갑니다. 이미 통과한 `T-1`은 다시 실행하지 않습니다.

```powershell
python -m orca_orchestrator.flow @a
```

```text
[1] 선택 T-2 · 선행 T-1 완료 · unit-tests 결과 없음
    실행 T-2/unit-tests → python -m unittest discover -s tests (한 번, 제한 600초)
    통과 · 종료 코드 0 · Ran 2 tests · OK · 기록 results.json
흐름 끝남 · 모든 작업의 로컬 검증 통과 · 최종 사용자 승인 대기
이번 실행에서 완료한 작업: T-2
인수인계: 완료 · 다시 실행할 작업 없음
  마지막 실행 T-2 · 종료 · 시작 11-26 23:42:13 · 세션 s-13a3eba2
  실행 ID pid:1940 · unit-tests 통과 (종료 코드 0) · Ran 2 tests · OK
  확인 완료 unit-tests · 남은 확인 없음
  다음 행동: review로 변경과 증거를 확인한 뒤 승인
```

```text
재개        완료 · 다시 실행할 작업 없음
마지막 실행 T-2 · 종료 · 시작 11-26 23:42:13 · 세션 s-13a3eba2
  실행 ID pid:1940 · unit-tests 통과 (종료 코드 0) · Ran 2 tests · OK
  확인 완료 unit-tests · 남은 확인 없음
  다음 행동: review로 변경과 증거를 확인한 뒤 승인
```

다시 실행하면 아무것도 실행하지 않습니다.

```text
흐름 끝남 · 모든 작업의 로컬 검증 통과 · 최종 사용자 승인 대기
인수인계: 완료 · 다시 실행할 작업 없음
```

### 재개 판단

- **작업별 상태:** `완료`(현재 작업 정의·코드에 유효한 결과, 다시 실행하지 않음), `이어가기 가능`, `재확인 필요`(기록 후 코드·검증 조건·작업 정의가 바뀜), `검증 실패`, `대기`, `진행 불가`(흐름이 자동 실행할 수 없는 검증 조건), `실행 상태 확인 필요`, `다른 세션 실행 중`, `Worker 작업 완료·터미널 정리 중`으로 나눕니다.
- **실행 상태 확인 필요:** 시간 초과로 멈춘 실행, 그리고 `실행 중`으로 기록됐지만 그 세션이 종료 기록 없이 사라진 실행입니다. 확인이 끝날 때까지 흐름과 `verify`는 그 작업을 다시 실행하거나 다른 세션에 넘기지 않고, 다른 작업도 시작하지 않습니다. `handoff --confirm-stopped <작업> --note "확인한 내용"`으로 사용자가 확인을 기록해야 이어갈 수 있습니다.
- **한 작업에 한 세션:** 작업을 실행하는 세션은 `<결과 파일>.run-<8자리>.lock`을 잡고 있습니다. 운영체제는 프로세스가 어떻게 끝나든 이 잠금을 풉니다. 그래서 잠금이 풀린 `실행 중` 기록은 끊긴 세션이고, 잠금이 잡혀 있으면 다른 세션이 실행 중입니다. 다른 세션이 같은 작업을 잡으려 하면 시작하지 않습니다(흐름 종료 코드 `6`).
- **실행 ID:** 로컬 검증은 테스트 프로세스의 `pid`를, Worker 실행은 Orca Dispatch ID를 `dispatch:<id>`로 기록합니다. 확인할 수 없는 실행 ID와 종료 상태는 `미확인`으로 표시합니다. 로컬 프로세스가 아직 도는지는 자동으로 조회하지 않습니다.
- **역할:** 완료 여부는 결과 파일, 사용자 결정은 승인 기록, 마지막 흐름이 한 일은 `.flow.json`, 작업별 시도와 다음 행동은 실행 기록이 맡습니다. 실행 중이거나 확인이 필요한 작업이 있으면 최종 승인도 보류합니다.
- **화면:** 상태 화면과 `handoff`(옵션 없이)는 읽기만 합니다. 실행과 재개는 사용자가 `flow`나 `verify`를 실행할 때만 일어납니다.

## Worker 전송 전 점검

Worker에 작업을 보내기 직전까지를 실행 없이 확인합니다. Run을 만들거나 Worker를 기동하거나 작업을 보내지 않습니다. 아래 출력 예시의 ‘이 빌드’는 비감독 경로인 `preflight`의 동작을 가리킵니다.

```powershell
python -m orca_orchestrator.preflight --demo                     # 포함된 응답 픽스처로 점검 (Orca 호출 없음)
python -m orca_orchestrator.preflight                            # Orca 터미널 탭에서: status·run-current만 읽음
python -m orca_orchestrator.preflight --provider codex --offline # Orca 명령을 하나도 실행하지 않음
python -m orca_orchestrator.preflight --tasks plan.json --results results.json --repo .
```

`--tasks`가 없으면 4-B·4-C에 쓸 최소 작업(파일 수정 없이 지정 문자열 한 줄만 반환)으로 점검하고, 있으면 흐름이 다음에 고를 작업과 그 재개 판단을 씁니다. 종료 코드는 `1`(전송 차단)입니다. 이 빌드에서 `0`(전송 조건 충족)은 나오지 않습니다. `--demo` 출력입니다.

```text
Worker 전송 전 점검 · 확인만 함 (Run 생성·Worker 기동·작업 전송 없음)
Provider    Claude (Orca agent claude) · 실행 표면은 Orca의 새 에이전트 탭 설정을 따름
Orca        Orca 1.4.264 (검증 버전) · Runtime 연결됨
바인딩      Coordinator 터미널 바인딩 있음 (핸들 값은 표시하지 않음)
Run         run_0123456789ab · 현재 터미널에 바인딩됨
작업        4-B 최소 작업 · 파일 수정 없이 지정 문자열 한 줄만 반환
보낼 명령   orca orchestration worker-start --spec "<작업 내용 128자>" --task-title "4-B minimal worker" --worktree current --agent claude --run run_0123456789ab --json
            구성만 함 · 이 빌드에는 worker-start를 보내는 경로가 없음
Worker 명령 근거 (문서·소스 / 실측)
  · Run 생성·조회와 Coordinator 바인딩: DOCUMENTED / VERIFIED
  · worker-start 인자: DOCUMENTED / VERIFIED
  · worker-start 응답: SOURCE_VERIFIED / VERIFIED
  · worker-show 조회: SOURCE_VERIFIED / PARTIAL
  · Worker 상태 값: SOURCE_VERIFIED / VERIFIED
  · 실패·미확인 후 처리: DOCUMENTED / UNVERIFIED
  · Worker 실행 표면·인증: DOCUMENTED / PARTIAL
4-A 근거 (Claude) · CONDITIONAL
  · 예정 Worker의 실제 구독 인증: UNVERIFIED
      확보: 실험 셸의 Claude CLI가 claude.ai 구독 로그인을 표시. Orca Agents 설정은 CLI·Command와 Arguments 기본값·Environment 재정의 없음·System default 프로필 (사용자 확인과 화면 관측). 4-B에서 Worker는 mode terminal로 시작·완료·종료했지만 시작 직후 실행 파일·인자·로그인 표시를 수집하지 못함
      남음: Worker 시작 직후 같은 PTY의 실행 파일·인자(-p/--print 여부)·로그인 표시와, 과금을 확인한 계정과의 일치
  · 해당 자동화의 공식 정책 근거: UNVERIFIED
      확보: 본인이 공식 비수정 Claude Code CLI에 구독으로 직접 로그인하는 경로는 공식 문서에 있음. 실험 계정으로 받은 개별 지원 답변은 그 계정의 판단 자료일 뿐 다른 사용자에게 적용되는 근거가 아님
      남음: Orca가 대화형 PTY에 작업을 자동 전달하는 방식이 해당 플랜 약관의 자동화 조건에 맞는다는 공개 근거
  · 구독 외 과금 배제: INCONCLUSIVE
      확보: 확인한 계정에서 Extra usage 꺼짐·별도 크레딧 잔액 없음·자동 충전 꺼짐 (사용자 확인). 4-B 전후 공식 사용량 표시는 변화 없음 (표시 단위 안의 차감이나 다른 과금 경로를 배제하지 못함)
      남음: Worker가 그 계정을 쓴다는 근거, 실행 전후 비교 가능한 사용량 수치, Console/API 키·클라우드 Provider·게이트웨이 경로의 배제
필요한 승인
  · 4-A 통과 (현재 CONDITIONAL): 위 '남음' 항목의 근거
  · 4-B 실행 승인 (사용자): 지난 1회 승인은 실행에 사용됨 (결과 PARTIAL) · 다시 실행하려면 새 승인
  · Claude 사용량 측정 분리: 사용자 또는 별도 수행자 (같은 사용량 풀의 다른 세션과 분리)
  · 실제 전송 경로: 이 빌드에 없음 · 별도 변경과 승인 필요
차단 사유 8건
  [승인] Worker 실행에 대한 사용자 승인 없음
  [인증] Worker 구독 인증 미확인
  [과금] 구독 포함량만 쓰는 과금 경로 미확인
  [과금] 추가 사용량·크레딧 사용 꺼짐 미확인
  [과금] 자동 충전 꺼짐 미확인
  [정책·과금 검증] Experiment 4-A 통과 전 (현재 CONDITIONAL)
  [Worker 실행 계약] 실제 작업 전송이 기본값으로 꺼져 있음
  [Worker 실행 계약] Worker 실행 계약 일부 미검증 (현재 빌드는 전송하지 않음)
판정: 전송 차단 · 아무것도 보내지 않았습니다.
```

- **Orca 명령:** `status --json`과, 바인딩이 있고 Runtime이 연결됐을 때 `orchestration run-current --json`만 읽기 전용 실행기로 실행합니다. Run이 없으면 보낼 때 `worker-start --spec`이 Run을 새로 만든다고 알려 줄 뿐 만들지 않습니다.
- **보낼 명령:** 그대로 보낼 argv를 보여 주되 작업 내용은 길이로 줄여 표시합니다. `--from`, `--retry-request`, `--retry-of`는 넣지 않습니다. 실행 표면(Chat/CLI)과 계정은 호출별로 지정할 수 없고 Orca의 새 에이전트 탭 설정을 따릅니다.
- **차단 사유:** 승인·인증·과금·정책·Worker 실행 계약·Orca 환경·사용량·작업과 복구로 나눠 모두 보여줍니다. 대체 인증 환경변수는 이름만 표시하고 값은 읽지 않으며, 터미널 핸들 값도 표시하지 않습니다.

### Worker 명령 근거

아래 표는 Orca 1.4.264를 기준으로 한 실험 기록입니다. 1.4.322의 확인 범위는 [호환성 문서](docs/orca-1.4.322-compatibility.md)를 참고하세요.

| 항목 | 문서·소스 | 실측 | 내용 |
| --- | --- | --- | --- |
| Run 생성·조회와 Coordinator 바인딩 | `DOCUMENTED` | `VERIFIED` | Experiment 1에서 Orca 터미널 안의 Python으로 확인 |
| `worker-start` 인자 | `DOCUMENTED` | `VERIFIED` | `(--task \| --spec \| --spec-file) (--agent \| --terminal) [--worktree] [--run] [--retry-of] [--timeout-ms] [--json]`. 호출별 실행 표면·계정·Provider 인자와 `--dry-run`이 없음 (설치 `1.4.264`의 `agent-context` 명령 스키마). 4-B에서 `--spec`·`--task-title`·`--worktree current`·`--agent claude`·`--run`·`--timeout-ms`·`--json` 조합을 한 번 실행 |
| `worker-start` 응답 | `SOURCE_VERIFIED` | `VERIFIED` | `--json` 간략 응답 `{ok, result: {dispatchId, taskId, runId, state, mode, failedStage, lastError, next}}`. `ready`와 턴 시작 미관측은 종료 코드 `0`, `failed`·`outcome_unknown`은 `1`. 4-B에서 종료 코드 `0`, `ready`, `mode` `terminal`과 Run·Task·Dispatch ID를 관측 (ID 형식은 기록하지 않음) |
| `worker-show` 조회 | `SOURCE_VERIFIED` | `PARTIAL` | `worker-show --dispatch <id> --json`은 `--full` 없이 간략 응답 `{dispatchId, taskId, runId, state, stage, liveness, terminalState, lastError, next}`을 냄 (설치 `1.4.264` CLI). 4-B 관측기는 같은 Dispatch의 전체 기록을 읽었고 간략 응답 원문은 남지 않음 |
| Worker 상태 값 | `SOURCE_VERIFIED` | `VERIFIED` | 정산 상태 `succeeded`·`failed`·`stopped`·`abandoned`, liveness `live`·`exited`·`unverifiable`. 4-B 관측 순서: `ready`(liveness `live`·터미널 `active`) → `succeeded`·`settled`(`live`·`reclaimable`) → `succeeded`·`settled`(`exited`·`released`) |
| 실패·미확인 후 처리 | `DOCUMENTED` | `UNVERIFIED` | 실패한 `worker-start`는 다시 실행하지 않음. 무응답·시간 초과·`unverifiable`은 종료 증거가 아님 (설치 `orchestration` 스킬 안내). 4-B에서는 실패 경로가 나오지 않음 |
| Worker 실행 표면·인증 | `DOCUMENTED` | `PARTIAL` | 새 에이전트 탭 설정을 따르고 호출 셸 환경을 넘기지 않음. 4-B에서 `mode` `terminal`은 관측했지만 실행 파일·인자·구독 인증은 확인하지 못함 |

### Worker 상태와 복구

Worker 실행도 로컬 검증과 같은 실행 기록과 재개 판단을 씁니다. 상태 판정은 Experiment 4-B에서 관측한 순서에 맞췄고, 아래 동작은 가짜 실행기와 [예시 응답 픽스처](src/orca_orchestrator/fixtures/worker_lifecycle_1.4.264.json)로 검증합니다.

- **기록:** `worker-start` 응답의 `dispatchId`를 실행 ID `dispatch:<id>`로, 보낸 Run을 `orca_run`으로, 응답과 `worker-show`에서 본 상태를 `관측`으로 남깁니다. Orca 출력 원문은 복사하지 않습니다.
- **Dispatch ID:** 형식(접두사·문자 종류)을 가정하지 않습니다. 비어 있지 않고 공백으로 둘러싸이지 않으며 `-`로 시작하지 않는 출력 가능한 문자열이면 받습니다. 대신 `worker-show` 응답이 조회한 Dispatch ID를 그대로 돌려주지 않거나, 다른 Run을 가리키거나, 문자열이어야 할 필드의 타입이 다르면 그 응답 전체를 믿지 않습니다.
- **세 가지 증거:** 작업(Dispatch 정산 상태), 프로세스(liveness), 터미널(`terminalState`)을 따로 봅니다.

  | `worker-show` | 표시 | 재개 판단 |
  | --- | --- | --- |
  | 정산 전 · `live` | 실행 중 | 다시 보내지 않고 다시 조회 |
  | 정산됨 · `live` 또는 터미널이 `released`가 아님 | 작업 완료·터미널 정리 중 | 다시 보내지 않고 정리 후 다시 조회 |
  | 정산됨 · `exited` · `released` | 종료 확인 | 결과 파일로 판단 (다음 세션이 작업을 잡을 수 있음) |
  | 그 밖 (`unverifiable`, 필드 누락, 알 수 없는 값) | 종료 미확인 | 사용자가 확인한 뒤 `--confirm-stopped` |

- **조회 실패:** 시간 초과, 오류, 해석할 수 없는 응답, 다른 Dispatch·Run의 응답이면 `종료 미확인`으로 기록하고 마지막으로 확인된 상태를 함께 남깁니다. 화면에 두 가지가 모두 보입니다. 종료가 확인된 실행은 다시 조회하지 않습니다.
- **작업 검증과 별개:** Orca의 `succeeded`는 Dispatch에 대한 Orca의 보고입니다. 작업의 검증 조건 통과나 최종 승인으로 기록하지 않습니다. 출력에 완료 문구가 있어도 증거로 쓰지 않습니다.
- **다시 보내지 않는 경우:** `worker-start`가 시간 초과·응답 누락·해석할 수 없는 응답·`failed`·`outcome_unknown`·Run 불일치로 끝났거나, 보낸 세션이 끊겼거나, Worker가 실행 중·정리 중이거나 종료가 확인되지 않으면 같은 작업을 다시 보내거나 다른 세션에 넘기지 않습니다. Dispatch가 생기기 전에 거부된 경우(`no_active_sender_terminal` 등)만 시작하지 않은 것으로 봅니다.
- **확인:** `python -m orca_orchestrator.handoff --tasks ... --results ... --observe`가 종료가 확인되지 않은 Worker 실행마다 `worker-show`(읽기 전용)를 한 번 실행해 관측을 기록합니다. 다시 보내거나 중지하지 않습니다. 조회로 종료가 확인되지 않으면 Orca에서 직접 확인한 뒤 `--confirm-stopped`로 기록합니다.

데모로 세 장면을 볼 수 있습니다(예시 값, Orca 호출 없음).

```powershell
python -m orca_orchestrator --demo --demo-results worker-finishing --once   # 작업 완료·터미널 정리 중
python -m orca_orchestrator --demo --demo-results worker-exited --once      # 종료 확인
python -m orca_orchestrator --demo --demo-results worker --once             # 조회 실패 · 마지막 확인 상태 표시
```

가짜 실행기로 `worker-start` 한 번 → `handoff --observe` 네 번(실행 중 → 정리 중 → 정리 중 → 종료 확인)을 거치는 흐름은 `$env:PYTHONPATH = "src;tests"` 뒤 `python -m unittest test_workers.LifecycleTest -v`로 재현합니다. Orca나 모델은 호출하지 않습니다.

`worker-finishing`의 재개 부분입니다. 작업은 끝났지만 터미널이 아직 정리되지 않아 다시 보내지 않습니다.

```text
다음 작업   보류 · T-2 Worker 작업 완료·터미널 정리 중 (재개 참고)
재개        Worker 작업 완료·터미널 정리 중 · T-2 · 실행 ID dispatch:example-di…
마지막 실행 T-2 · 작업 완료·터미널 정리 중 (Orca 조회) · 시작 11-26 20:31:00 · …
  실행 ID dispatch:example-dispatch-4b · 작업 완료·터미널 정리 중
  관측 11-26 20:40:00 · 작업 완료·터미널 정리 중
    작업 succeeded(settled) · 프로세스 live · 터미널 reclaimable
  확인 완료 없음 · 남은 확인 screen-tests
  다음 행동: 정리가 끝나기를 기다린 뒤 handoff --observe로 다시 조회
```

`worker-exited`에서는 종료가 확인되어 실행 기록이 더 이상 재개를 막지 않습니다. Worker의 성공과 별개로 `T-2`는 검증 조건 `screen-tests`의 결과가 없어 `준비` 상태이고(흐름이 자동 실행하지 않는 조건이라 `진행할 수 없음`), 최종 승인도 보류됩니다.

```text
다음 작업   없음 · T-2: 자동 실행할 수 없는 검증 조건 screen-tests
재개        진행할 수 없음 · T-2: 자동 실행할 수 없는 검증 조건 screen-tests
마지막 실행 T-2 · 종료 확인 (Orca 조회) · 시작 11-26 20:31:00 · 세션 s-4d5e6f70
  실행 ID dispatch:example-dispatch-4b · 종료 확인
  관측 11-26 20:44:00 · 종료 확인
    작업 succeeded(settled) · 프로세스 exited · 터미널 released
  확인 완료 없음 · 남은 확인 screen-tests
  다음 행동: T-2: 흐름이 자동 실행하는 검증 조건은 unit-tests뿐임
```

`worker`는 정리 중이던 Worker를 다시 조회하다 실패한 장면입니다. 지금 확인할 수 없는 항목과 마지막으로 확인한 상태가 함께 나옵니다.

```text
다음 작업   보류 · T-2 실행 상태 확인 필요 (재개 참고)
재개        실행 상태 확인 필요 · T-2 · worker 시작됨 (ready · terminal) · 종료…
마지막 실행 T-2 · 종료 미확인 · 시작 11-26 20:31:00 · 세션 s-4d5e6f70
  실행 ID dispatch:example-dispatch-4b · 종료 미확인
  관측 11-26 20:52:00 · 종료 미확인
    worker-show 조회 실패 (outcome_unknown) · 확인 불가: 작업·프로세스·터미널
  마지막 확인 11-26 20:40:00 · 작업 완료·터미널 정리 중
    작업 succeeded(settled) · 프로세스 live · 터미널 reclaimable
  확인 완료 없음 · 남은 확인 screen-tests
  다음 행동: handoff --observe로 상태 조회 · 종료 확인 전 다시 보내지 않음
```

### 4-B 결과와 다음 실환경 시험

Claude 4-B는 승인된 1회 실행을 마쳤고 판정은 `PARTIAL`입니다. Worker의 시작·작업 완료·종료는 확인했고, 실제 구독 인증은 확인하지 못했으며(`UNVERIFIED`), 공식 사용량 표시가 전후 같았다는 것만으로 과금 여부를 판정할 수 없습니다(`INCONCLUSIVE`). 4-B를 다시 실행하려면 새 승인이 필요합니다. 감독 모드의 실행 기록은 4-B 판정에 포함하지 않습니다. 다음 시험에서 확인할 범위는 [PRD](docs/PRD.md#claude-4-b-실측-반영-phase-1)에 있습니다.

## 구독과 과금

실제 실행을 승인하기 전, 사용자가 공식 Claude Code·Codex CLI에서 자기 구독으로 로그인하고 해당 경로의 **추가 사용과 자동 충전을 꺼 둡니다**. 기본 정책은 구독에 포함된 사용량만 쓰는 것입니다. 프로그램에 한도 도달이 기록되면 리셋을 기다립니다. 초기화 시각이 불명확하면 대기를 유지하고, 시각이 지나면 새 사용량 관측으로 여유를 확인한 후 대기를 해제합니다. API 키로 자동 전환하거나 추가 크레딧을 구매하지 않습니다.

Worker 작업 전송에는 실제 실행 경로의 구독 인증, 구독 외 과금 배제, 해당 자동화 방식에 적용되는 공식 정책 근거 및 별도 사용자 승인이 필요합니다. 현재 Step 0의 4-A는 `CONDITIONAL`입니다. Claude 4-B는 한 번 실행해 `PARTIAL`(Worker 시작·완료·종료 확인, 구독 인증 미확인, 과금 판정 불가)이고, Codex 4-C와 Feasibility Gate는 보류 상태입니다. Provider별로 확보한 근거와 남은 근거는 `preflight`의 `4-A 근거`에 나옵니다.

## 개발 현황

| 영역 | 공개 `main`에 포함된 범위 | 남은 일 |
| --- | --- | --- |
| 감독 모드 | 승인된 검증 명령, 사용량 기록, 교차 리뷰, 세션을 넘는 승인 확인 | [M6 실환경 인수](docs/mvp-acceptance-report.md)는 M6-1에서 중단됐습니다. Codex 리뷰와 이후 단계가 남았습니다. |
| 검증 무결성(FR-06) | 독립 실행하는 [Git·Python 검사기](docs/verification-integrity.md) | 루프와 승인 경로에 연결해야 합니다. |
| 요구사항 증거(FR-07) | 요구사항별 작업·검증 결과와 변경 파일 연결 | 조건별 증거와 `task-plan@2`는 공개 버전에 포함되지 않았습니다. |
| Studio | 터미널 콘솔, 실험 단계의 그래프와 작업 공간 미리보기 | Workflow 및 Review & Audit GUI는 별도 시제품으로 검토 중입니다. |

[PRD](docs/PRD.md) · [로드맵](docs/ROADMAP.md) · [통합 현황](docs/INTEGRATION_BOARD.md)

**복구 시 주의** — macOS에서 1바이트로 손상된 `store.db`를 초기화하고 가짜 Worker를 시작한 [MMV-05](docs/mvp-acceptance/macos-verification/VERIFICATION.md#6-finding)가 남아 있습니다. 손상이 의심되면 원본을 보존하고 전송을 보류하세요. [PR #20](https://github.com/10-19-hh/orca-orchestrator/pull/20)에서도 Linux에서 같은 손상 기록 시험이 실패했다고 보고했습니다.

## Orchestration Graph (G1, 실험적)

`python -m orca_orchestrator.graph`는 작업 계획과 저장된 결과에 대한 Core 판정을 `orchestrator-graph@1` 문서 하나로 보여 줍니다. `main`에 병합됐지만 **독립 검수 기록은 아직 없습니다**. 계약은 [g1-contract.md](docs/graph-foundation/g1-contract.md), 실행자 검증 기록은 [g1-implementation-report.md](docs/graph-foundation/g1-implementation-report.md)에 있습니다.

```powershell
python -m orca_orchestrator.graph --demo approved                  # 내장 합성 기록의 텍스트 요약
python -m orca_orchestrator.graph --demo failed --task T-2         # T-2가 기다리는 작업
python -m orca_orchestrator.graph --demo changed --json            # orchestrator-graph@1 JSON
python -m orca_orchestrator.graph --tasks plan.json --results results.json --repo . --json
```

- 요구사항, 작업, 검증, 현재 증거, 승인 상태, 선언·변경 경로, 실행 기록과 작업 순서, 대기 이유, 변경의 영향 후보를 보여 줍니다.
- 검증 실행, 승인 기록, Worker 실행, Orca 조회를 하지 않고 표준 출력에만 씁니다.
- 작업과 에이전트 세션의 연결, 과거 증거 이력, 독립 리뷰 관계는 제공하지 않으며 추정하지 않습니다.
- 파일 이름은 기본으로 숨깁니다. `--include-paths` 출력은 공유하기 전에 확인해 주세요.
- 읽을 수 없는 계획은 종료 코드 2를 반환합니다. 합성 입력으로만 확인했으며 실제 사용자 계획, Windows 경로, 큰 계획은 확인하지 않았습니다.

## Orca Studio 디자인 검토

[디자인 인덱스](design/orca-studio/index.html)를 브라우저에서 로컬 파일로 열면 Hero, A/B/C 콘셉트, 캐릭터·환경·상태 시안을 볼 수 있습니다. 공개 저장소에는 Snapshot 픽스처를 사용한 시안과 터미널 미리보기가 있습니다. 현재 방향과 후속 단계의 승인 기준은 [Orca Studio 인계 문서](docs/ORCA_STUDIO_HANDOFF.md)에 있습니다.

Phase 2.7은 `main`에 병합됐지만 독립 검수 Gate는 **BLOCKED**입니다. 마지막 [독립 재검수](https://github.com/10-19-hh/orca-orchestrator/blob/ebbeb6edf78c96f9b797e0a6505705e9e0174788/docs/studio-r2/evidence/independent-review/REPORT_ORIGINAL.md) 판정은 `REMEDIATION REQUIRED`입니다. 수정 후보는 [`fix/studio-r2`](https://github.com/10-19-hh/orca-orchestrator/tree/fix/studio-r2)에 있고, 병합 전이며 독립 재검수를 기다립니다. Live acceptance는 실행하지 않았습니다. 당시 체크포인트는 [Phase 2.7 인계 §9](docs/ORCA_STUDIO_PHASE_2_7_HANDOFF.md#9-end-of-day-checkpoint-2026-11-29)에 있습니다.

Phase 2.7의 새 방향은 [Living Workspace 디자인 패키지](design/orca-studio/living-workspace/README.md)에 있습니다. Cozy Isometric Developer Office 아트 디렉션, 방 배치·확장 규칙, 캐릭터·행동·에셋 규격, 코드로 그린 레이아웃 시안을 담았습니다. 시안은 최종 아트가 아닙니다.

### Workspace Topology (읽기 전용)

`python -m orca_orchestrator.topology`는 Orca가 보고하는 저장소·Worktree·탭·패널·에이전트 세션을 `orca-orchestrator/topology@1` JSON으로 내보냅니다. Studio의 방·자리·펫이 이 데이터에서 생깁니다. 계약은 [workspace-topology-v1.md](docs/workspace-topology-v1.md), 실제 Orca `1.4.264`에서 확인한 범위는 [조사 보고](docs/workspace-topology-audit.md)에 있습니다.

```powershell
python -m orca_orchestrator.topology --list                      # 합성 DEMO 장면 20개
python -m orca_orchestrator.topology --demo reconnect-unconfirmed --text
python -m orca_orchestrator.topology --demo four-sessions --step 1 # topology@1 JSON
python -m orca_orchestrator.topology --live --text                 # 실제 Orca를 한 번 읽기 전용 조회
```

- 조회 명령은 `status`, `repo list`, `worktree list`, `terminal list --include-visual-layouts`, `agent list`(모두 `--json`)와 `git worktree list --porcelain`뿐입니다. 터미널 입력, 세션·Worker 시작이나 종료, 설정 변경은 하지 않습니다.
- 경로·터미널 핸들·제목·출력 미리보기·대화 내용은 문서에 넣지 않습니다.
- 목록에서 빠지거나 연결이 끊긴 세션은 `missing`·`unknown`으로 남고 자리를 유지합니다. 종료(`ended`)는 합성 DEMO에만 있습니다. 세션 식별, 기록 상한, 호스트 범위에 알려진 결함이 있습니다([추적표](https://github.com/10-19-hh/orca-orchestrator/blob/ebbeb6edf78c96f9b797e0a6505705e9e0174788/docs/studio-r2/FINDING_MATRIX.md)).
- 상태 화면과 콘솔은 이 모듈을 쓰지 않으며 `snapshot@1`은 그대로입니다.

### Topology Preview (픽셀 사무실 미리보기)

Phase 2.7-R 변경과 실행자 검증 범위는 [재검수 기록](docs/ORCA_STUDIO_PHASE_2_7_R.md)에 있습니다. Live에서는 패널 종료나 조회 실패를 세션 종료로 처리하지 않으며, 원본 조회 응답 내보내기는 지원하지 않습니다.

기존 픽셀 마당의 그림과 움직임을 그대로 써서, Orca가 보고하는 세션을 사무실로 보여 주는 별도 화면입니다. 기존 마당(`python -m orca_orchestrator`)은 바뀌지 않습니다.

```powershell
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview                 # 실제 Orca, 5초마다 읽기 전용 조회
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview --interval 3    # 조회 간격 (최소 2초)
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview --demo          # 합성 진행 장면 11단계 (n: 다음 단계)
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview --demo --topology-scene eight-sessions
.\.venv\Scripts\python.exe -m orca_orchestrator --topology-preview --demo --once   # 대화형 화면 없이 단계별 요약 출력
```

- 확인된 에이전트 세션마다 펫 하나와 책상 하나가 생깁니다. 같은 Provider의 세션도 각각 따로입니다. 자리는 처음 관측된 순서대로 정해지고, 세션이 끝나기 전에는 바뀌지 않습니다. 일반 터미널은 펫이 되지 않습니다.
- `presentation.intent`에 따라 움직입니다.
  - `work`: 자기 책상으로 가서 앉습니다. 모니터가 켜지고 일반 작업 자세만 씁니다.
  - `attention`: 자기 책상에서 `!`를 띄웁니다.
  - `ambient`: 공용 공간에서 쉬거나 산책합니다.
  - `unobservable`: 그 자리에서 흐려지고 `?`를 띄웁니다.
  - `exit`: 출입구로 나갑니다.
  - Typing·Thinking·Building은 표현하지 않습니다.
- 조회는 화면 밖 스레드에서 한 번에 하나만 돌고, 앞 조회가 끝나지 않았으면 그 회차를 건너뜁니다. 한 tracker가 조회 사이의 상태를 기억합니다. 조회에 실패하면 마지막 관측을 그대로 두고 실패를 표시합니다. 종료하면 진행 중인 조회 결과는 버립니다.
- 키: `[` `]` 방(Worktree) 전환, ←→·클릭 펫 선택, `r` 지금 조회(DEMO에서는 `n` 다음 단계), `m` 움직임, `q` 종료

## 기여

[기여 가이드](CONTRIBUTING.md)에 개발 환경 설정과 검증 방법을 정리했습니다. [GitHub Actions](.github/workflows/preview.yml)는 오프라인 예제와 일부 시험을 실행합니다. 전체 회귀와 독립 검수는 별도로 진행합니다.

- **큰 변경**(새 기능, 아키텍처, `snapshot@1`·`orchestrator-graph@1`·`topology@1` 같은 데이터 계약): Pull Request 전에 Issue에서 먼저 논의해 주세요.
- **작은 변경**(버그 수정, 문서 수정·보완): Pull Request를 바로 보내도 됩니다.

다음 안전 경계는 유지해야 합니다.

- 기존 게이트와 승인을 거치지 않고 Worker에 작업을 보내는 경로를 추가하지 않습니다.
- 인증 정보를 커밋하지 않습니다.
- 문서와 픽스처에 특정 컴퓨터의 경로를 넣지 않습니다.

## 라이선스

[MIT License](LICENSE)로 배포합니다.
