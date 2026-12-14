# Plan Bootstrap 표적 재검수

작성자 시험 대상은 daa1162097059ee24774171d8793439619233036, 부모는 c0f36d201cdb654aa1377a9cd5a5976c178cf0be다. 기존 제품 41a50d6b9145ec820e59d7bbd81f10c7b2ae8fce 및 작성자 6e5e3bb4455f7b13c6be387fc44c3c9124bd3165의 계약을 기준으로 한다.

## 증거 및 판정

원본은 사용자 홈의 pb-evidence-c0f36d2에 로컬 보존했다. REPORT.md는 검수 transcript_full의 해당 답변 content 전체이며 324 및 331은 원본 실행 출력이다. 아래 수정 전 결과는 당시 기록을 인용했다. 원본 스크립트 자체의 전후 재실행은 NOT RUN이다.

- C4 및 JUNCTION_EXTRA에서 상위 Junction 아래 상대 경로가 게시됐다. 수정 후 실제 단일 및 중첩 Junction 아래 자식 프로세스에서 생략, 점, grand, 상위, 절대 경로 총 10회 모두 exit 2, 출력 파일 0개.
- C7b와 C7c에서 다른 위치로 게시됐고 C7d는 exit 2와 임시 파일 잔류가 관측됐다. 수정 후 NTFS에서 FILE_LIST_DIRECTORY 접근과 읽기·쓰기 공유, 삭제 공유 제외로 상위부터 핸들을 유지한다. 별도 Python 프로세스의 부모와 루트 rename 모두 공유 위반 32였다. 처음 시도한 읽기 전용 공유는 정상 링크 게시까지 거부하여 수정했다. 이전 NamedTemporaryFile 지점은 사라졌다. 원본과 동등한 게시 시점 전체 경쟁 검증이 필요하며 단순 훅 미호출은 PASS가 아니다.
- PB-IND-03은 제어 문자, 공백·점 및 예약 이름을 검사한다. 게시 성공 이후 정리 실패와 기존 파일 충돌 후 정리 실패를 오류 코드 2로 구분하며 원시 경로를 출력하지 않는다.
- Windows 집중 16건 중 15 통과, 파일 symlink 권한으로 1 스킵. 일반 파일·하드링크 및 실행 기록 보존, stdout, 의존성, FileTaskSource, dry-run, review를 포함한다. 8개 CLI 프로세스에서 유효한 계획 1개, 종료 0 한 건 및 2 일곱 건. 하드링크 미지원은 오류 주입으로 확인했고 실제 미지원 볼륨은 NOT RUN이다.

## 남은 경계

Windows NTFS 로컬 디렉터리에서 관측한 범위다. POSIX는 O_NOFOLLOW와 dir_fd로 디렉터리를 열고 같은 FD에서 생성·신규 링크·정리를 한다. rename 자체는 막지 못하며 게시 직전 확인 이후 디렉터리가 이동하면 원래 열린 자원과 현재 경로가 달라질 수 있다. OS가 소거한 CWD 별칭 이력은 판별할 수 없다. 파일시스템 루트 저장 및 Windows 비로컬·드라이브 상대 주소는 거부한다. 이 지원 제한 및 POSIX에서 원래 디렉터리 자원을 기준으로 허용할지는 정책 결정이 필요하다. 임시 파일 이름 자체를 제3자가 조작할 수 있는 디렉터리의 무결성은 입증하지 않았다. 불확실한 환경에서는 기존 stdout 경로를 사용한다.

대상 SHA만 추출한 사본에서 PYTHONPATH에 src와 tests를 넣고 실제 Orca 명령을 비활성화한다. python -B -m unittest -v test_init_plan 후 python -B -m unittest discover -s tests -v 를 사용한다. 기존 경쟁 생성 대조군은 POSIX dir_fd 인자를 전달하도록 시험 대역만 조정했다. Mac 양쪽 APFS 및 Linux에서 실링크, 디렉터리 이동과 정리, 동시 생성, stdout과 읽기 전용 소비를 확인한다. 원본 검수의 게시 대상·원본 바이트·잔류 파일·종료 코드까지 비교한다. 미검증 경계는 BLOCKED로 남긴다. Gate CLOSED, EX0 Gate H 및 NFR-01 유지.

## 원본 SHA-256

- B0780EF1914AB6CD55E39974D40F184E5F2168B60A545FE7C25B55FC24E6C7E8 324.txt
- 99C48AB00F8EE25A896F50F8666CC92ADED5C0439B508D3A055B7E0A2CCDFBBF 331.txt
- 30AD33506A497E6B4624BA933B4445E77054B420BAA6DB1361DCA9AFCBCB733D followup_probes.py
- 5D95C0550D5DC02F085E76529B8D4BF278A549B8C519519D5F2C69185101F56B independent_probes.py
- 6B851CD20B2B58175449C105ECB256422FA6CC7FD33CAD80E86A09A019C9D1D9 REPORT.md

## Windows 전체 회귀

제품 SHA의 git archive, Python 3.11.9, Textual 8.2.8. 595건 중 592 통과, 실패·오류 0, 3 스킵(jsonschema 미설치, Windows 파일 symlink 권한, Textual 미설치 전용 시험). exit 0, 340.134초. TEMP/pb-daa1162-4vwm_dll/suite.log SHA-256 5E0C0B7107D2CCF6D4425B82F78DFB2DA604B9744EC7E71C8048EFE4D5F310C4
