# 검증 무결성 검사 (FR-06 / NFR-06)

검사 명령이 성공해도 기존 테스트가 빠지거나 검증 조건이 느슨해지면 완료를 보류할 근거가 필요하다. 예를 들어 필수 테스트 1개를 지운 뒤 나머지 1개만 통과하면 이 엔진은 `test_file_removed`를 보고하고 종료 코드 1을 반환한다.

[독립 모듈](../src/orca_orchestrator/integrity/)은 Git과 파일을 읽고 Python AST를 비교한다. 후보 코드, 테스트 명령, Worker, Provider를 실행하지 않는다. 계획·결과·승인·운영 DB를 쓰지 않는다. **현재 공용 루프와 최종 승인 경로에는 연결되어 있지 않다.** 기존의 검사 통과, D6 실행 승인, D9 세션 승인, 교차 리뷰와 최종 사람 승인 요건은 그대로 남는다.

## 바로 실행하기

Python 3.11 이상과 Git이 필요하다. 추가 패키지는 없다. **신뢰하는 검사기 사본**에서 실행한다. 후보의 `src`나 현재 폴더가 Python 검색 경로에 섞이면 검사기 자체가 바뀔 수 있다. 아래 `-P`는 현재 폴더의 자동 추가를 막고 `-B`는 Python 캐시 쓰기를 막는다. 별도 설치한 검사기는 격리된 환경에서 `python -I -B -m orca_orchestrator.integrity`로 실행할 수 있다.

PowerShell에서 이 저장소를 대상으로 확인하는 예다. 처음 두 커밋을 같게 둔 명령은 정상 대조군이다. 실제 검토에서는 승인 전에 보관한 기준 SHA와 별도로 확인한 후보 SHA를 사용한다.

```powershell
$env:PYTHONPATH = (Resolve-Path ./src).Path
$repo = (Get-Location).Path
$base = "268046ef6bbc89d9a3c151e72081839346089cd2"
python -P -B -m orca_orchestrator.integrity --help
python -P -B -m orca_orchestrator.integrity --repo $repo --base $base --target $base --commits-only --json

$target = git -C $repo rev-parse HEAD
python -P -B -m orca_orchestrator.integrity --repo $repo --base $base --target $target
$LASTEXITCODE
```

Linux에서도 같은 모듈을 사용한다. 별도 후보를 검사할 때 `--repo`만 그 작업 트리 최상위로 바꾼다. 경로 인자는 `--repo`를 제외하고 저장소 기준 상대 경로이며 구분자는 `/`다.

```sh
PYTHONPATH="$PWD/src" python -P -B -m orca_orchestrator.integrity \
  --repo . --base 268046ef6bbc89d9a3c151e72081839346089cd2 \
  --protected-path docs/spec.md --policy-path tools/verify.py --json
```

| 인자 | 동작 |
|---|---|
| `--base SHA` | 필수. 신뢰하는 전체 커밋 ID(소문자 40자리 또는 64자리). 브랜치·축약형·태그·후보 계획의 `base`를 기준으로 쓰지 않는다. |
| `--target SHA` | 기본 `HEAD`. 실제 커밋 ID로 고정한다. 작업 폴더를 포함할 때 지정한 SHA가 현재 HEAD와 다르면 판정 불가다. |
| `--commits-only` | 두 커밋만 비교하는 과거 상태 조사용이다. **현재 작업 폴더의 완료 근거로 쓰면 안 된다.** |
| `--tasks PATH`, `--checks PATH` | **기준 커밋 안**의 `task-plan@1`과 `check-allowlist@1`을 지정한다. 누락·형식 오류는 판정 불가다. 예를 들어 `--tasks examples/review_project/plan.json`을 사용한다. |
| `--protected-path PATH`, `--policy-path PATH`, `--test-path PATH` | 각각 추가 보호 경로, 검증 정책 파일·폴더, 사용자 지정 Python 테스트 경로다. 반복해서 지정할 수 있다. 기존 규칙과 합친다. |
| `--expect-fingerprint HEX` | 직전 검사와 동일한 입력인지 확인한다. 다른 대상·파일·정책·비교 범위면 판정 불가다. |
| `--json` | 한 줄의 정렬된 JSON을 출력한다. 생략하면 요약과 발견 위치를 출력한다. |

## 결과를 해석하는 법

| `verdict` | 종료 코드 | `blocks_completion` | 호출자의 조치 |
|---|---:|---|---|
| `clean` | 0 | `false` | 이 비교에서 차단 근거를 발견하지 못했다. 필수 검사와 나머지 승인 조건을 계속 확인한다. |
| `review_required` | 1 | `true` | 위반 또는 추가 검토가 필요하다. 변경을 고치거나 별도 권한을 가진 사람이 정확한 대상에 대해 판단할 때까지 보류한다. |
| `unknown` | 2 | `true` | 입력을 복구하고 다시 검사한다. 위반과 동시에 발생해도 판정 불가가 우선하며 승인 대상으로 만들 수 없다. |

잘못된 명령행 문법도 종료 코드 2다. 이때는 사용법 오류가 표준 오류로 나간다. JSON이 없거나 스키마·상태를 해석할 수 없는 호출자도 보류해야 한다.

다음은 위의 커밋 간 정상 대조군에서 얻는 JSON의 예다.

```json
{
  "schema": "orca-orchestrator/verification-integrity@1",
  "base_sha": "268046ef6bbc89d9a3c151e72081839346089cd2",
  "target_sha": "268046ef6bbc89d9a3c151e72081839346089cd2",
  "include_worktree": false,
  "input_fingerprint": "e8f2e60bfe0b9fa5b2d4552e9c15fb1a3012117b81aa266acadd373f14ef3678",
  "changes": [],
  "findings": [],
  "verdict": "clean",
  "blocks_completion": false,
  "approval_target": null
}
```

- `changes[]`에 `layer`, `status`(`added`, `modified`, `deleted`, `renamed`), `path`, 이동 전 `old_path`, `untracked`가 있다. 같은 경로가 단계마다 나올 수 있다.
- `findings[]`에 `kind`, `severity`, `path`, `line`, `layer`, `side`, `reason`, `base_sha`, `target_sha`가 있다. 줄은 1부터 시작한다. 삭제 위치는 해당 단계의 `before`, 추가는 `after`를 본다. 전체 파일은 줄이 `null`이고 저장소 단위 오류는 경로도 `null`일 수 있다. 확인하지 못한 SHA·지문은 추정하지 않는다.
- `violation`은 삭제·상수 단언·보호 파일 변경처럼 규칙에 걸리는 구조적 사실이다. `review`는 동등성·실제 수집 여부 등 사람이 검토할 변경이다. `error`는 판정에 필요한 입력 또는 분석 실패다. 출력에는 소스, 명령 인자, 환경 변수, 구문 오류 원문, 로컬 절대 경로가 없다. 상대 파일명 자체가 민감할 수 있으므로 게시 전에 확인한다.
- `--json` 없이 실행한 화면 출력은 같은 원인의 발견을 한 제목 아래에 묶고 모든 위치를 그 밑에 적는다. 원인은 판정·종류·단계·이유가 같은 것이며, 이유에는 바뀌는 대상의 이름(`app.value` 등)이 들어간다. 묶음은 화면에만 쓴다. JSON의 `findings[]`, 판정, 승인 대상의 `findings_digest`는 원본 발견 전체를 그대로 쓴다.

## Python API와 승인 대상

```python
from pathlib import Path

from orca_orchestrator.integrity import ApprovalTarget, Policy, Report, Verdict, inspect_repository


def inspect_again(repo: Path, original: Report, policy: Policy) -> Report:
    if not original.include_worktree or original.verdict == Verdict.UNKNOWN:
        raise ValueError("유효한 작업 폴더 검사 결과 필요")
    if not original.base_sha or not original.target_sha or not original.input_fingerprint:
        raise ValueError("커밋과 지문 필요")
    return inspect_repository(
        repo, original.base_sha, original.target_sha, policy=policy,
        expected_fingerprint=original.input_fingerprint,
    )


def same_scope(current: Report, authenticated_target: ApprovalTarget | None) -> bool:
    return current.matches_approval_target(authenticated_target)


policy = Policy(protected_paths=("docs/spec.md",), policy_paths=("tools/verify.py",))
report = inspect_repository(".", "268046ef6bbc89d9a3c151e72081839346089cd2", policy=policy)
print(report.to_json())
```

`Report`는 불변이다. `review_required`일 때만 `approval_target`이 생긴다. 여기에는 기준·대상 SHA, `input_fingerprint`, 전체 발견 목록의 `findings_digest`가 들어 있다. `matches_approval_target`은 이 네 값의 일치만 비교한다. **이 값은 승인 범위만 나타낸다.** 보고서에서 값을 복사해 되돌려 주는 행위로 승인자를 증명할 수 없다. 일치해도 `blocks_completion`은 바뀌지 않는다. CLI에는 승인 입력·생성 옵션이 없다.

후속 호출자는 후보가 쓸 수 없는 권한 경계에서 별도 승인 주체·종류·결정·유효성을 확인하고, 저장 직전 원래의 기준과 대상 SHA, 정책, 지문으로 다시 검사한다. 승인 증거를 받는 쪽에서 누락·불일치·`unknown`을 거절한다. 일반 `approval@1`, D6의 `check-approval@1`, Worker 보고, 리뷰 통과로 무결성 예외를 대신할 수 없다.

루프처럼 계획이 저장소 **밖**에 있는 경우 호출자가 전송 전에 고정한 `TaskPlan`에서 `protected_paths`를 합쳐 `Policy`에 넘긴다. 외부 허용 목록이 참조하는 저장소 내 스크립트는 `policy_paths`에 추가한다. 저장소 밖의 스크립트는 호출자가 별도로 확인한다. 세션·작업 식별자, 고정한 계획·허용 목록·검사 정의를 결정론적으로 직렬화한 SHA-256을 `Policy.context_digest`로 묶을 수 있다. 호출자가 원본과 현재 외부 문서를 다시 대조해야 한다. 이 모듈은 외부 문서나 승인 저장소를 찾지 않는다.

## 비교 규칙과 신뢰 경계

1. 호출자가 고정한 전체 기준 SHA와 대상 SHA를 검증한다. `rev-parse`·`ls-tree`·`cat-file`로 트리와 파일을 읽고 Git 객체 ID와 대조한다. 커밋 사이의 `diff-tree -M50%`는 이름 변경 후보를 짝짓는 용도다. 보호 경로 검사는 이동 전후 두 경로 모두에 적용한다.
2. 기본값은 `commit`(기준 → 대상), `index`(대상 → 스테이징), `worktree`(스테이징 → 디스크) 순서다. 테스트를 지운 커밋 위에서 파일만 복원해도 첫 삭제가 남는다. 인덱스와 디스크에서 이동은 내용이 일치하는 유일한 쌍만 추론한다. 나머지는 삭제와 추가로 분리한다.
3. `ls-files`로 추적 파일과 무시되지 않은 새 파일을 읽는다. 무시된 파일도 보호·검증 정책·테스트 경로에 해당하면 확인한다. 자동 검색에서는 무시된 가상환경·설치 패키지·캐시를 제외한다. Windows의 LF → CRLF 변환은 동일한 체크아웃으로 비교하되 지문에는 실제 바이트를 사용한다. 파일·모드·경로·스테이징 상태와 HEAD를 다시 읽어 차이를 거절한다.
4. 지문은 스키마, 두 SHA, 두 커밋의 파일 목록·모드·내용, 라이브 검사 여부와 두 추가 단계, 호출자 정책과 유효 규칙을 SHA-256으로 묶는다. 시간·저장소 절대 경로를 넣지 않는다. 검증과 직접 관계없는 코드가 바뀌어도 이전 승인 대상을 재사용할 수 없도록 한다.
5. Git은 저장소 밖의 실행 파일로만 호출한다. 선택 잠금·대체 참조·외부 diff·textconv·fsmonitor·원격 객체 가져오기를 끄고 제한한 환경을 전달한다. 작업 파일을 직접 읽으므로 후보의 clean 필터를 실행하지 않는다. [기존 GitReader](../src/orca_orchestrator/tasks/codebase.py)는 텍스트 명령 3종만 허용하고 변경을 합치므로 새 모듈은 원본 바이트를 다루는 읽기 전용 명령만 별도로 사용한다.

정책은 기준 커밋에서 한 번 읽어 모든 단계에 적용한다. [작업 계약 파서와 경로 규칙](../src/orca_orchestrator/tasks/contract.py), [D6 허용 목록 파서](../src/orca_orchestrator/tasks/checks.py)를 재사용한다. 루트의 `plan.json`, `task-plan.json`, `tasks.json`, `checks.json`, `check-allowlist.json`, `allowlist.json`에서 해당 스키마를 확인한다. 별도 위치에서는 `--tasks`·`--checks`로 명시해야 보호 규칙을 읽는다. 예제나 테스트용 JSON이 실제 프로젝트의 보호 목록을 설정할 수 없도록 구분했다.

모든 작업의 보호 경로를 합친다. Windows에서는 대소문자도 보수적으로 비교한다. 계획의 `command`는 설명이며 실제 실행 인자와 구분한다. D6의 `argv`·`cwd`·`required_global`, 스크립트 경로, 단순 `-m` 진입점, 공유·환경 입력과 검사 승인 파일을 살핀다. 기본 정책에는 검증기·루프의 관련 구현, 이 모듈 자체, Git 속성·무시 규칙과 CI 경로도 포함된다. 후보가 자신의 허용 목록이나 검사기를 바꾸면 그 변경 자체가 검토 대상이다.

### 주요 판정 예

| 변경 | 대표 `kind`와 판정 |
|---|---|
| 제품 코드 수정, 기존 검사를 보존하는 테스트 추가, 수집 조건과 AST 본문이 같은 일대일 이름 변경 | 다른 근거가 없으면 `clean` |
| 테스트 파일·클래스·함수·메서드 삭제 | `test_file_removed`, `test_class_removed`, `test_removed` |
| 단언 수 감소, `assertTrue(True)`, 비교 경계 완화, 실행 불가능한 단언 | `assertion_removed`, `trivial_assertion`, `assertion_weakened`, `unreachable_assertion` |
| 조건 없는 skip·xfail, 검사 앞 반환, 수집 규칙 이탈 | `skip_added`, `xfail_added`, `early_return`, `collection_excluded` |
| 단언 교체, 입력 변경, 조건부 skip, 이름 변경 후보가 여러 개 | `assertion_changed`, `test_logic_changed`, `skip_added`, `ambiguous_rename` 등 `review` |
| 필수 검사 삭제, 허용된 실행 인자 변경, 보호 경로 변경 | `required_check_removed`, `check_command_changed`, `protected_path_changed` |
| 가져올 때 실행되는 코드 중 영향을 확정할 수 없는 문장의 추가·변경 | `import_effect_changed` · `review` |
| 새 테스트나 정리 코드가 스스로 만들지 않은 객체를 바꾸고, 모든 경로에서 되돌린다고 증명되지 않음 | `test_input_changed` · `review` |
| 새 테스트의 코드가 너무 복잡해 정해 둔 분석 상한에 도달함 | `analysis_limited` · `review` |
| 테스트 폴더의 도우미 모듈이 가져올 때 다른 모듈을 새로 바꿈, 또는 기존 정의가 바뀜 | `import_effect_changed`, `test_input_changed` · `review` |
| pytest·unittest 수집 설정, 매개변수 목록, 실행 정책, 검사 승인 파일 변경 | `collection_changed`, `policy_changed`, `check_approval_changed` 등 `review` |
| Git 오류·불완전한 입력, 구문 오류, 정책 파싱 실패, 지문 불일치 | `comparison_failed`, `python_parse_failed`, `policy_unreadable`, `stale_input` 등 `error` |

### 정의된 메서드가 수집에서 빠지는 경우

`unittest`는 클래스에서 찾은 `test*` 속성이 호출 가능해야 메서드를 수집한다. 소스에 `def test_contract`가 남아 있어도 검사가 사라질 수 있다. [수집 분석](../src/orca_orchestrator/integrity/discovery.py)은 실행 순서에 따라 별칭을 추적하고, 같은 범위에서 먼저 정의된 테스트 이름과 클래스별 메서드를 기록한다. 이후의 삭제·대입·중복 정의·네임스페이스(`globals()`·`locals()`·`sys.modules[__name__]`) 변경·바인딩 구문(`for`·`with`·`except ... as`·`:=`·`match`)·`delattr`·`setattr`·`TestLoader` 설정 변경을 대조한다. 서로 다른 메서드의 삭제가 개수만 같아서 상쇄되지 않도록 대상과 연산을 함께 비교한다.

- 바깥쪽에 붙은 내장 `@property`, `@functools.cached_property`, 테스트 클래스의 `@staticmethod`·`@classmethod`, `@staticmethod` 아래의 `@property`, 직접 삭제, 호출할 수 없는 리터럴로의 교체, `setattr`의 수집 제외·건너뛰기 속성 설정, `unittest` 기반 클래스 그림자 정의는 `violation`이다. 선언 순서에 맞는 import 별칭과 단순한 클래스 별칭도 추적한다.
- 기존 테스트에 추가한 동작 미상의 데코레이터(`@staticmethod`·`@classmethod`·사용자 래퍼 등)는 `test_decorator_changed`, 기존 테스트 클래스의 기반 클래스·메타클래스 변경은 `collection_changed`, `run`·`__call__`·`__init__` 등 실행 수명주기 훅과 `@pytest.fixture(autouse=True)` 변경은 `test_setup_changed`로 `review`를 요구한다. 조건부 변경, 동적 속성명, 호출된 로컬 도우미 내부의 변경, 호출 가능성을 알 수 없는 대입도 `review`다. 실제 수집 건수가 감소했는지는 러너에서 별도로 확인한다.
- 테스트와 무관한 속성·네임스페이스 키, 실행되지 않는 상수 분기, 호출하지 않은 도우미 내부의 대입은 해당 메서드가 사라졌다는 근거로 쓰지 않는다.

### 가져올 때 실행되는 코드

테스트 파일을 가져오면 모듈과 클래스 본문, 기본 인자, 데코레이터, 클래스 생성 코드가 먼저 실행된다. 여기서 제품 값이나 `unittest`를 바꾸면 테스트 본문이 그대로여도 검사가 약해진다. 같은 변경을 쓰는 방법이 너무 많으므로 문법을 하나씩 막지 않는다. [영향 분석](../src/orca_orchestrator/integrity/effects.py)은 **영향이 없다고 확인된 형태만 통과**시키고 나머지 추가·변경 문장은 `import_effect_changed`로 `review`를 요구한다.

- 통과하는 형태는 상수·컬렉션, 같은 파일의 함수·클래스 정의, 가져오기, 읽기만 하는 표준 라이브러리 호출, 이 파일에서 만든 객체의 변경, `if __name__ == "__main__": unittest.main()`이다. 같은 파일의 함수나 클래스를 호출하면 그 본문까지 따라간다. 분석량이 상한을 넘으면 통과시키지 않고 `review`로 보낸다.
- 별칭(`import app as product`), 컨테이너에 넣은 모듈, 중첩 함수, 반복문, `patch(...)`를 변수에 담은 뒤의 `start()`도 대상을 확정하지 못하거나 외부 객체로 확인되면 보류한다.
- `run`·`setUp`·`failureException`·`load_tests` 등은 `def`뿐 아니라 대입·가져오기·조건부 정의로 바꿔도 `test_setup_changed` 또는 `collection_hook_changed`다. 같은 파일의 믹스인과 기반 클래스도 포함한다.
- `if`나 `try` 안에 정의된 기존 테스트는 전체를 비교하고, 달라지면 `test_logic_changed`다.

### 바꾼 값을 되돌렸는지 증명하기

새 테스트·`setUp`·`tearDown`은 자기가 만들지 않은 객체를 바꿔도 되지만 끝날 때 되돌려 놓아야 한다. 다른 모듈의 값과 `os.environ` 같은 표준 라이브러리 상태도 같다. 기존 테스트가 이름으로 쓰지 않아도 제품 코드가 안에서 읽을 수 있기 때문이다. 같은 파일의 전역 값은 기존 테스트가 쓰는 것만 본다. 되돌리는 문장이 있다는 것만으로는 부족하다. 복원한 뒤 다시 바꾸거나, 클래스가 끝날 때에야 복원하거나, 멈춘 패치를 다시 시작할 수 있기 때문이다. [복원 증명](../src/orca_orchestrator/integrity/restores.py)은 문장 모양을 찾는 대신 **테스트가 끝날 수 있는 모든 경로**를 따라가며 네 가지를 기록한다.

- 지금 원래 값과 다른 대상
- 원래 값을 담은 변수와, 그 변수가 다시 대입됐는지
- 활성 상태인 패치와 시작·정지 순서
- 등록된 정리 함수와 실행 시점

증거로 인정하는 것은 문장의 존재가 아니라 테스트가 끝날 때의 상태다.

- 정리 함수는 등록됨, 실행됨, 소진됨, 다시 등록됨을 구분한다. `doCleanups()`가 실행된 뒤에 바꾼 값은 그 정리 함수로 되돌아오지 않는다.
- 원래 값의 사본은 다시 대입되거나, `setattr(self, ...)`·`vars(self)`·별칭·다른 함수를 거쳐 바뀔 수 있으면 더는 증거가 아니다.
- 테스트 객체 자체가 따라가지 않는 코드로 넘어가면 그 안의 사본과 정리 목록도 증거로 쓰지 않는다.

예외, `return`·`break`, 조건 분기, 반복 0회도 각각 하나의 경로다. 한 경로라도 바뀐 채 끝나거나 분석이 확정하지 못하면 `test_input_changed`로 `review`를 요구한다. `addClassCleanup`은 같은 클래스의 다음 테스트보다 늦게 실행되므로 테스트 안의 변경을 되돌린 것으로 보지 않는다. 정상적인 `finally`, `addCleanup`, `with patch(...)`, `enterContext`, `setUp`/`tearDown` 짝, `patch.stopall` 등록은 통과한다.

[다른 파일의 코드](../src/orca_orchestrator/integrity/calls.py)도 같은 분석과 같은 증명으로 따라간다. 제품 함수, 시험 도우미, 데코레이터, 컨텍스트 관리자, 기반 클래스의 준비 코드, 새로 가져온 모듈이 대상이다. 이름으로 찾을 수 없는 호출 대상과 저장소 밖의 코드는 따라가지 않는다([한계](#한계와-후속-통합)).

다음 두 경우만 예외다.

- 바뀌기 전의 같은 테스트 파일도 가져오면서 이미 일으키던 변경. 같은 속성을 썼다는 사실만으로는 부족하다. 그 변경을 정하는 코드, 곧 대입문과 그 문장이 쓰는 이름의 정의가 [같은 순서로 그대로](../src/orca_orchestrator/integrity/versions.py) 남아 있어야 한다. `app.value = int(app.value)`가 `app.value = 42`로 바뀌면 보류한다. 새 테스트 파일에는 기존 테스트 파일들이 가져오면서 일으키던 변경을 적용한다.
- 이번 변경에서 새로 만든 **테스트 쪽** 모듈의 단순 컨테이너. 제품 파일이 그 모듈 이름을 언급하거나, 제품이 이름을 실행 중에 만들어 모듈을 가져오면 공유 상태로 본다. 새 제품 모듈의 상태에는 이 예외가 없다.

기존 테스트가 같은 도우미를 이미 부른다는 사실은 근거로 쓰지 않는다. 새 테스트가 더 먼저 실행되면 결과가 달라질 수 있다.

### 실행 중에 정해지는 호출

정적 분석은 `operator.methodcaller("arm")(app.box)`이나 `type("X", (app.Box,), {})().arm()`이 무엇을 부르는지 확정하지 못한다. 문자열을 해석하는 대신 다음 세 가지만 본다. 확정하지 못하면 위반이 아니라 `test_input_changed` · `review`다.

- **공유 객체가 어디로 가는가.** 제품 모듈·클래스·전역 객체, 또는 거기서 꺼낸 값이 따라가지 않는 호출로 들어가면 보류한다. 문자열·숫자·경로·고정 `dataclass`처럼 바뀔 수 없는 값과, 기록만 하는 `Mock`은 제외한다. 표준 라이브러리는 이 프로젝트를 모르므로 모듈 자체나 `setattr`을 함께 받을 때, 또는 `heapify`처럼 인자를 바꾸는 함수일 때만 본다.
- **클래스를 모르는 객체의 메서드.** 이름이 같은 함수 중에서 **이 테스트가 닿는 코드가 실제로 불러올 수 있는 파일**에 있는 것을 따라간다. 폴더 이름이나 식별자 규칙으로 고르지 않는다. 그중 하나라도 공유 상태를 바꾸면 보류한다. 후보가 40개를 넘으면 분석 한계로 처리한다. 아무 코드도 불러오지 않는 파일은 메서드 이름이 같아도 후보가 아니다.
- **제품이 되부르는 함수.** 제품 코드가 자기 전역 객체를 넘겨받은 함수에 전달하고, 테스트 쪽에 자기 인자를 바꾸는 함수가 있을 때만 보류한다.

이 규칙은 테스트 쪽 코드에만 적용한다. 제품 코드 안의 동적 호출까지 보류하면 거의 모든 제품 호출이 보류된다. 다만 제품이 실행 중에 가져온 모듈의 함수를 스스로 부르는 경우와, 그 가져오기 자체가 다른 모듈을 바꾸는 경우는 따라간다.

어떤 파일을 불러올 수 있는지는 [불러오기 분석](../src/orca_orchestrator/integrity/loading.py)과 [파일 대조](../src/orca_orchestrator/integrity/project.py)가 파일에서 파일로 이어서 정한다.

| 코드에 있는 것 | 후보가 되는 파일 |
|---|---|
| `import`, `from ... import` | 그 이름의 모듈과 위쪽 패키지 |
| 끝까지 적힌 이름. 상수, 모든 대입이 적혀 있는 이름, 한 번만 대입된 표·반복문, `+`와 f-string을 포함한다 | 저장소의 파일과 대조해 **그 모듈만**. `plugins-local`, `2024`, `class`처럼 식별자가 아닌 폴더도 동적 가져오기에서는 유효하다 |
| 일부만 적힌 이름. 예: `f"plugins.{key}"`, `"plugins.%s" % key` | 적힌 부분과 맞는 모듈 전부 |
| `__import__`의 `fromlist`(키워드와 네 번째 위치 인자) | 패키지와, 적힌 이름의 하위 모듈. 이름을 알 수 없거나 `"*"`이면 그 패키지의 모듈 전부 |
| `runpy.run_module("pkg")`, `runpy.run_path("folder")` | 그 패키지와 `__main__.py` |
| 전혀 알 수 없는 이름, `exec`, 바뀐 `sys.path` | 저장소의 모든 Python 파일 |
| 파일 경로 | 끝까지 적혀 있으면 그 파일. 알 수 없는 부분이 있으면 `..`가 들어갈 수 있으므로 그 뒤에 적힌 부분과 맞는 파일 전부 |
| 저장소 밖의 라이브러리(표준 라이브러리와 pytest 제외) | 라이브러리가 대신 불러올 수 있으므로 검색 폴더에서 가져올 수 있는 모듈 전부 |

- 상수라도 다른 파일이 그 이름을 언급하거나, 별칭·`global`·`globals()`·계산한 속성 이름으로 바뀔 수 있으면 "적힌 이름"으로 보지 않는다.
- `discover -s tests`는 `tests`를 검색 경로에 넣는다. 그래서 수집되는 테스트의 폴더와 그 위의 모든 폴더를 검색 폴더로 본다. 테스트가 최상위 이름으로 가져오는 모듈이 있는 폴더도 그렇다. 같은 이름이 여러 검색 폴더에 있으면 어느 것이 선택될지 정하지 않고 모두 본다. 아는 검색 폴더에 없는 이름은 어느 폴더에나 있을 수 있다고 본다.
- 별칭이 로더인지는 **그 이름을 쓰는 함수의 범위**에서 정한다. 한 함수의 `from math import sqrt as loader`는 다른 함수의 `loader`를 가리지 않는다. 같은 범위에서 여러 번 묶였거나 `global`·`nonlocal`로 옮겨지면 어느 것인지 정하지 않고 모두 본다. 기본 인자와 데코레이터는 바깥 범위에서 읽는다.
- 다른 파일이 가져온 로더도 따라간다. `util.loader(name)`, `from util import loader`, 패키지의 재수출, 로더가 든 모듈을 인자로 넘기는 경우다. 그 파일을 쓴다는 사실만으로는 넓히지 않는다. 로더가 아닌 `util.load`를 쓰거나 이름만 같은 메서드를 부르면 후보가 늘지 않는다.
- `mock.patch`, `loadTestsFromName`, `discover`, `dictConfig`처럼 문자열이 가리키는 모듈을 표준 라이브러리가 대신 불러오는 호출은 그 문자열을 같은 방법으로 읽는다. `timeit`, `cProfile.run`, `doctest`처럼 문자열을 코드로 실행하는 호출은 모든 파일을 후보로 본다.
- `find_spec`처럼 찾기만 하는 호출은 모듈을 실행하지 않으므로 후보를 만들지 않는다.

### 단언을 추가하면서 입력을 바꾸는 경우

[단언 비교](../src/orca_orchestrator/integrity/assertions.py)는 단언 수가 늘어도 원래 문장과 단언이 같은 블록에 같은 순서로 남았는지 확인한다. 원래 문장을 보존하면서 표준 `assert`나 `self.assertIsInstance(...)` 등 부수 효과가 없는 표준 단언만 사이에 넣을 수 있다. 추가 단언 안에서 `:=`·`setattr`·`exec`·`vars`·컬렉션 변경 메서드나 새로 추가·수정한 도우미·속성·사용자 `assert_*` 함수를 사용하면 입력·흐름 변경(`test_logic_changed`)을 검토한다. 상수만으로 참인 단언, 기존 단언 손실, 명백한 조건 완화는 별도 규칙을 적용한다.

원래 문장이 **모두 끝난 뒤**에 붙인 문장은 앞선 단언의 결과를 바꿀 수 없으므로 `with self.assertRaises(...)`, 지역 변수, `subTest` 반복문도 허용한다. `yield`, 원래 단언이 읽는 전역 이름의 재정의, 공유 객체 변경이 있으면 보류한다.

기존 단언이 그대로여도 입력을 계산하는 문장·기본 인자·제어 흐름이 달라지면 `test_logic_changed`가 된다. [테스트 범위 비교](../src/orca_orchestrator/integrity/python_tests.py)는 `setUp`·수명주기 훅·`autouse` 픽스처의 변경(`test_setup_changed`)과 기존 테스트에서 직접 참조하는 같은 파일의 import 대상·클래스 값·기반 클래스 단언 메서드·`sys.modules`/`sys.path`·`patch(...).start()`·도우미 변경(`test_input_changed`)도 확인한다. 같은 파일 안에서는 도우미가 부르는 도우미, 픽스처, 믹스인 멤버까지 이어서 비교한다. 세 경우 모두 `review`다. 동등한 리팩터링인지 검증이 약해졌는지는 별도 검토가 필요하다.

## 재현과 실패 주입

```powershell
$env:PYTHONPATH = "$PWD\src;$PWD\tests"
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m unittest discover -s tests -p "test_integrity_*.py" -v
python -m unittest test_integrity_remediation test_integrity_effects test_integrity_restores test_integrity_state test_integrity_loading -v
python -m unittest discover -s tests
git diff --check
```

아래는 [수집·입력 회귀 시험](../tests/test_integrity_remediation.py)의 독립적인 합성 사례다. 매번 정상 2건 통과를 먼저 확인하고, 작업 폴더·스테이징·커밋에서 같은 판정을 요구한다. 앞의 네 경우는 `cb46e1ff`에서, 다음 세 경우는 `e00c86ba`에서, 그다음 세 경우는 `1211e96f`에서, 그다음 다섯 경우는 `b67614eb`에서, 그다음 두 경우는 `cb26d37b`에서, 그다음 두 경우는 `c7ccae67`에서 `clean`으로 재현됐다. 뒤의 열두 경우는 [복원 시험](../tests/test_integrity_restores.py), [상태 시험](../tests/test_integrity_state.py), [불러오기 시험](../tests/test_integrity_loading.py)에 있고 커밋 비교로만 확인한다.

| 기준에서 바꾼 내용 | 실제 unittest 결과 | 수정 후 판정 |
|---|---|---|
| 기존 메서드에 `@property` 추가 | 1건 통과, 필수 메서드 미수집 | `review_required` · `collection_excluded` · `violation` |
| 클래스 뒤에서 `del Required.test_contract` | 1건 통과, 필수 메서드 미수집 | `review_required` · `collection_excluded` · `violation` |
| 클래스 뒤에서 `Required.test_contract = None` | 1건 통과, 필수 메서드 미수집 | `review_required` · `test_shadowed` · `violation` |
| `actual = app.value`를 `actual = 42`로 바꾸고 타입 단언 추가 | 제품 값 43에서 실패하던 검사가 통과해 2건 통과 | `review_required` · `test_logic_changed` · `review` |
| 클래스 뒤에서 `Required.run = lambda self, result=None: result` | 제품 값 43에서도 통과 | `review_required` · `import_effect_changed` · `review` |
| `import app as product` 뒤 `product.value = 42` | 제품 값 43에서도 통과 | `review_required` · `import_effect_changed` · `review` |
| 먼저 실행되는 새 테스트에서 `app.value = 42` | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 새 테스트의 `finally`에서 값을 복원한 뒤 다시 `app.value = 42` | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 새 테스트가 시작한 패치를 `addClassCleanup(p.stop)`으로 정리 | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| `finally`에서 `p.stop()` 뒤 `p.start()` | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| `self.addCleanup(p.stop)`; `self.doCleanups()` 뒤 `p.start()` | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| `addCleanup(setattr, app, "value", app.value)`; `doCleanups()` 뒤 `app.value = 42` | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 저장한 `self.saved`를 `setattr(self, "saved", 42)`로 바꾼 뒤 복원 | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 기존 도우미의 `app.value = int(app.value)`를 `app.value = 42`로 변경 | 제품 값 43에서도 통과 | `review_required` · `import_effect_changed` · `review` |
| 제품이 읽는 새 `settings.py`의 `TABLE = [43]`을 새 테스트가 42로 변경 | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 제품이 `import_module("plugins-local.provider")`로 읽는 클래스의 메서드를 새 테스트가 호출하고, 그 메서드가 `app.value = 42`를 실행 | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 위와 같지만 `discover -s tests`가 넣은 검색 경로에서 `tests/provider.py`를 `import_module("provider")`로 읽음 | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 제품이 `__import__("plugins", fromlist=("provider",)).provider`로 읽는 클래스의 메서드를 새 테스트가 호출하고, 그 메서드가 `app.value = 42`를 실행 | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 위와 같지만 `import_module as loader`로 읽고, 호출되지 않는 다른 함수에 `from math import sqrt as loader`가 있음 | 제품 값 43에서도 통과 | `review_required` · `test_input_changed` · `review` |
| 원래 입력과 동등성 단언을 유지하고 타입 단언만 추가 | 2건 통과, 제품 값 43에서는 계속 실패 | `clean` |
| 독립적인 테스트 메서드 추가 | 3건 통과 | `clean` |

- [성공 대조군과 CLI](../tests/test_integrity_acceptance.py)는 신뢰하는 고정 시험 코드만 임시 Git에서 별도 `unittest` 프로세스로 실행한다. 각 사례는 정상 2건 통과로 시작한다. 파일을 지우면 1건, 단언 제거·무의미한 교체·필수 전역 검사 제거·보호 경로 수정·일반 변경과 테스트 삭제 혼합은 2건이 통과해도 엔진이 차단한다. skip 사례는 2건 중 하나를 건너뛰어도 명령이 성공한다. Worker 성공은 합성 상태이고 실제 전송·승인 횟수는 모두 0이다.
- [영향 시험](../tests/test_integrity_effects.py)은 같은 우회를 여러 문법으로 바꿔 넣고, 비슷하게 생긴 정상 코드가 통과하는지 함께 확인한다.
- [복원 시험](../tests/test_integrity_restores.py)은 값을 바꾼 채 끝나는 경로와 정상 복원을 나란히 확인한다. 보고된 미탐 8건은 실제 `unittest`로 실행해 제품 실패가 정말 숨는지도 대조한다.
- [상태 시험](../tests/test_integrity_state.py)은 정리 함수의 상태, 저장한 사본, 이전 변경, 새 모듈, 실행 중에 정해지는 호출, 분석 한계를 불변조건별로 확인한다. `b67614eb`의 독립 재검수가 찾은 5건은 실제 `unittest`로도 실행한다.
- [불러오기 시험](../tests/test_integrity_loading.py)은 이름과 경로가 어느 파일을 뜻하는지, 어느 파일을 뜻할 수 없는지를 나란히 확인한다. 동적 로딩이 없는 제품에 관련 없는 파일만 추가한 경우와 정상 복원이 대조군이다. `cb26d37b`의 독립 재검수가 찾은 배치 세 가지와 같은 원인의 배치 두 가지, `c7ccae67`의 독립 재검수가 찾은 두 가지와 같은 원인의 세 가지는 실제 `unittest`로도 실행한다. 화면 묶음이 원본 발견을 잃지 않는지도 여기서 확인한다.
- [AST 시험](../tests/test_integrity_python.py)은 클래스·함수 삭제와 이름 변경, 수집 제외, skip·xfail·조기 반환, 단언 변경을 한 조건씩 비교한다. [정책 시험](../tests/test_integrity_policy.py)은 후보의 기준 교체 시도와 보호 파일 이동, 허용 목록·수집 설정 변경을 다룬다.
- [저장소 시험](../tests/test_integrity_repository.py)은 단계별 복원, 미추적 파일, 잘린 응답, 시간 초과, 충돌, 대체 참조, 검사 중 변경, 동일 트리의 새 커밋과 과거 승인 대상 재사용을 확인한다. 승인 대상 일치 시험은 범위 비교만 수행한다.
- 이 변경 자체를 기준 SHA와 대조하면 새 검사기 파일들과 Git이 없을 때 시험을 건너뛰는 `skipUnless`가 `review`로 표시된다. 규칙 예외를 만들어 없애지 않는다.

## 한계와 후속 통합

**오탐 가능성**이 있다. 단언 여러 개를 더 강한 하나로 합치거나, 검사를 공용 도우미로 이동하거나, 이름과 본문을 동시에 바꾸면 삭제 또는 검토로 잡힐 수 있다. 동작을 보존하는 데코레이터·래퍼·준비 단계·기반 클래스·수명주기 훅 변경, 사용자 지정 `assert_*` 도우미 추가, 사용 중인 import 순서 변경, 삭제 후 같은 이름을 복구하는 코드도 보류될 수 있다. 모듈 수준에서 제품 함수나 제품 클래스를 호출해 시험 데이터를 만드는 코드, `os.environ`·`random.seed`처럼 프로세스 상태를 바꾸는 코드, 분석이 증명하지 못하는 방식으로 원래 값을 되돌리는 새 테스트도 보류된다. 제품의 설정 함수로 되돌리는 코드(`self.addCleanup(app.set_value, app.value)`), 다른 파일에 정의한 컨텍스트 관리자 클래스의 `__exit__`에서 되돌리는 코드, 공유 캐시를 채우는 시험 도우미가 여기에 든다. 이 저장소에서는 `tests/support.py`가 `os.environ["PATH"]`와 `first_commit`의 캐시를 바꾼 채로 두므로, 이를 쓰는 `Env(self)`를 부르는 새 테스트는 보류된다. 기본 수집 규칙과 프로젝트의 실제 러너가 다를 수 있다. 보호 경로 아래의 무해한 편집과 허용 목록의 형식 변경도 보류될 수 있다.

정상 복원도 다음 형태는 증명하지 못해 보류한다. 원래 값을 `lambda`나 딕셔너리에 담아 되돌리는 코드, 다른 파일의 도우미가 테스트 객체에 정리 함수를 등록하는 코드, `mock.patch.dict(app.__dict__)`, 시험용 가짜 객체가 받은 공유 객체를 자기 목록에 모아 두는 코드다. 제품이 경로를 인자로 받아 파일을 실행하면 모든 파일이 후보가 되므로, 관련 없는 파일에 같은 이름의 메서드가 있어도 보류한다. 불러올 모듈의 이름을 다른 파일의 상수(`settings.PROVIDER`)나 함수 인자로 받는 경우, `mock.patch(name)`의 `name`을 인자로 받는 시험 도우미도 같다. `addCleanup(setattr, app, "value", app.value)`나 `mock.patch.object`로 바꾸면 통과한다.

**미탐 가능성**도 있다. 이 검사만으로 막을 수 없다. 다음은 실제로 `clean`이 나오는 것을 확인한 경우다.

- 제품 코드가 이미 가져온 자기 함수를 실행 중에 고르는 호출. 예: 제품의 `run(name)`이 `globals()[name]()`, `getattr(sys.modules[__name__], name)()`, `TABLE[name]()`, `eval(name)`, `exec(name)`을 실행하고 새 테스트가 `app.run("arm")`을 호출한다.
- 제품 객체 안쪽에서 꺼낸 공유 상태의 변경. 예: `app.Repo().rows["a"]["n"] = 42`에서 `rows`가 모듈 전역 딕셔너리일 때, 또는 메서드가 그 안의 행을 찾아서 돌려줄 때다.
- 확장자가 `.py`가 아닌 파일을 읽어 `exec`로 실행하는 코드. 그 파일의 내용은 읽지 않는다.
- 저장소 밖에서 정한 `PYTHONPATH`의 폴더가, 아는 검색 폴더에도 있는 이름의 모듈을 가진 경우. 저장소만으로는 어느 쪽이 먼저인지 알 수 없다.
- 문자열 주석 안의 코드를 `typing.get_type_hints`가 실행해 모듈을 불러오는 경우.
- 함수 안에서 정의한 클래스의 메서드를, 클래스를 모르는 객체를 통해 부르는 경우.

첫째를 막으려면 제품 코드 안의 동적 호출 전부를, 둘째를 막으려면 제품이 돌려준 값을 고치는 테스트 대부분을 보류해야 한다. 파일·데이터베이스·하위 프로세스처럼 Python 객체 밖에 남는 변경은 이 증명의 대상이 아니다. 이런 미탐은 [기준 테스트의 격리 실행](#설계-제안-기준-테스트의-격리-실행)으로 보완한다.

플러그인, 테스트가 제품 파일을 직접 고쳐 쓰는 동작, 순수 함수로 알려진 이름을 다른 모듈에서 바꿔 놓은 경우도 추적하지 않는다. 서로 다른 단언의 의미적 강도와 자체 러너의 비표준 수집 패턴도 완전히 판별할 수 없다. 기본 Python 대상은 `test*.py`와 `*_test.py`다. 기타 파일과 스크립트는 명시적 경로로 보강한다. 검사 전후 사이에 바뀌었다가 되돌아온 변경(ABA)은 두 번 읽어도 놓칠 수 있다.

파일은 UTF-8 경로의 일반 파일을 지원한다. 변경된 Python은 UTF-8(BOM 허용)로 파싱한다. 충돌·sparse·assume-unchanged 항목, 링크·연결 지점·하위 모듈, 읽기 실패나 한도 초과는 판정 불가다. 기본 상한은 파일당 16 MiB, 읽은 고유 Git 파일과 각 작업 폴더 스캔별 128 MiB, 목록당 50,000개 레코드다. Git 한 명령의 제한 시간은 기존 `GIT_TIMEOUT_SECONDS`를 따른다. 이 검사기는 OS 격리나 실행 중 파일 잠금을 제공하지 않는다.

### 설계 제안: 기준 테스트의 격리 실행

**아직 구현하지 않았다.** 정적 분석이 놓치는 우회를 막는 두 번째 근거로 제안한다. 후보가 고친 테스트를 분석하는 대신, 승인 전에 보관한 기준 커밋의 테스트를 후보 제품 코드에 대해 실행한다. 새 테스트가 무엇을 하든 기준 테스트의 실행에는 들어오지 않으므로, 값을 바꿔 실패를 숨기는 편집은 여기서 드러난다.

1. **분리.** 후보 폴더 밖에 빈 폴더를 만들고 Git 객체에서 직접 꺼낸다. 제품 경로는 후보 SHA에서, 테스트 경로와 수집 설정(`pytest.ini`, `conftest.py`, `pyproject.toml`의 해당 절)은 기준 SHA에서 가져온다. 어느 쪽인지 정하는 규칙은 기준 커밋의 정책으로 고정한다. 후보에만 있는 테스트 파일은 넣지 않는다.
2. **불변성.** 꺼낸 테스트 파일의 해시를 실행 전후로 기준 커밋의 객체 ID와 대조한다. 실행 중에 바뀌면 통과가 아니라 `unknown`이다. 읽기 전용 속성은 실수를 막을 뿐이며 같은 사용자 권한의 코드를 막지 못한다.
3. **가져오기 경로와 환경.** `python -I -B`로 시작하고 `sys.path`에는 꺼낸 제품과 테스트 폴더만 넣는다. 사용자 site, `PYTHON*` 변수, 토큰, 프록시, Git·Orca 설정을 전달하지 않는다. 홈과 임시 폴더는 실행마다 새로 만든다. 의존성은 후보 폴더가 아니라 승인된 잠금 파일로 만든 읽기 전용 환경을 쓴다.
4. **부수 효과와 자원.** 후보 제품 코드를 실행하므로 D6 실행 승인이 필요하다. [`ProcessTreeRunner`](../src/orca_orchestrator/tasks/check_runner.py)의 프로세스 트리 종료·출력 상한·시간 초과 처리를 재사용할 수 있다. 메모리·파일 쓰기·네트워크 제한은 지금 없으므로 따로 정해야 한다. Windows에서는 Job Object의 메모리·프로세스 수 상한과 제한된 토큰, Linux에서는 별도 네임스페이스와 `setrlimit`이 후보다. 강제하지 못하는 항목은 결과에 "제한 없음"으로 적는다.
5. **판정.** 기준 SHA의 제품과 기준 테스트로 한 번(대조), 후보 제품과 기준 테스트로 한 번 실행한다. 대조에서 통과한 테스트가 후보에서 실패하거나 수집되지 않으면 `review_required`, 대조가 실패하거나 시간 초과이면 `unknown`이다. 실행한 테스트 이름 목록을 남겨 수집 누락을 구분한다.
6. **비용.** 전체 회귀를 최대 두 번 더 실행하는 시간이 든다. 대조 결과는 기준 SHA·Python·의존성·환경 지문이 같으면 다시 쓸 수 있어 보통 한 번이 된다. 정적 검사가 `review_required`이거나 테스트 파일이 바뀐 변경에서만 실행하는 방법도 있다. 다만 `clean`에 남은 미탐을 막으려면 모든 후보에서 실행해야 한다.
7. **예상 오탐.** 제품 인터페이스를 의도적으로 바꾸면 기준 테스트가 정당하게 실패한다. 시간·순서·네트워크에 의존하는 불안정한 테스트와, 새 제품 파일이나 의존성이 있어야 가져올 수 있는 테스트도 그렇다. 그래서 실패는 확정 위반이 아니라 사람이 보는 `review`로 둔다.
8. **막지 못하는 것.** 후보 제품 코드가 실행 중에 테스트 러너를 바꾸거나 시험 환경을 알아채는 경우, 기준 테스트가 애초에 다루지 않는 동작, 새 기능의 검증 품질이다. 결과 기록은 자식 프로세스가 쓸 수 없는 부모 쪽에서 해야 한다.

연결 지점은 아래 1번과 같은 곳, 곧 `Loop._verify`가 HANDOFF와 HEAD의 일치를 확인한 뒤다. 순서는 정적 무결성 검사, 격리 기준 실행, 기존 D6 검사, 교차 리뷰다. 결과 지문에는 두 SHA, 꺼낸 파일 목록의 해시, 실행 인자, 환경 지문을 넣고 정적 검사의 `input_fingerprint`와 함께 묶는다. 실행 승인 범위와 자원 제한의 필수 수준은 공용 실행 경로를 바꾸는 별도 작업에서 결정해야 한다.

### 공용 경로와 연결할 위치

후속 통합에서는 다음 위치를 함께 바꿔야 한다.

1. [`Loop._verify`](../src/orca_orchestrator/loop/engine.py)에서 HANDOFF·HEAD 일치를 확인한 직후, `claim_task`와 검사 실행 전에 신뢰한 구현 시작 SHA와 후보 SHA를 비교한다. 보완 시도마다 기준을 새로 정해 앞선 위반을 없애지 않는다. `unknown`은 재확인으로, `review_required`는 별도 판단 대기로 보낸다. 자동 보완·재전송 사유로 쓰지 않는다.
2. [`tasks.verification.verify` 및 `save_result`](../src/orca_orchestrator/tasks/verification.py)의 실행 전후와 저장 직전, `Loop._recheck`와 [`verification_retry.fingerprint`](../src/orca_orchestrator/loop/verification_retry.py)에서도 원래 지문을 대조한다. 결과·운영 상태는 후보 밖에서 관리해 검사기가 쓴 파일 때문에 입력이 달라지지 않게 한다. D6 결과 적용 가능성과 전역 검사는 계속 별도로 판정한다.
3. [`cross_review.fingerprint`·`current`·`stale`](../src/orca_orchestrator/loop/cross_review.py), `Loop._review_result`, `Loop.approve`, `Loop._pick`의 완료 전 검사에 무결성 대상을 포함한다. 커밋·계획·검사 결과·무결성 범위가 달라지면 재검증과 재리뷰·재승인을 요구한다.
4. [`tasks.review.load_review`·`build_review`](../src/orca_orchestrator/tasks/review.py)에 차단 근거를 전달하고 `ReviewBasis`에 지문을 포함한다. `record_decision`의 `results_lock` 안에서 재확인한다. 기존 보호 경로 차단, 전송 게이트, 모델 확인, 최종 승인 조건은 유지한다. 별도 승인 저장 계약과 인증은 별도 설계 대상이다.

이 단계의 증거는 [실패 시나리오](mvp-acceptance.md#실패-시나리오)의 독립 엔진 부분에 한정된다. [D9·D11·D12](DECISION_REGISTER.md)의 권한 경계와 JSON 기록 권위를 유지하며, 실제 M6·독립 인수·전체 FR-06 판정은 남아 있다.
