# Graph Foundation Audit · Architecture Addendum v1

[기본 조사 및 후보 계약](README.md)의 연장이다. **PARTIALLY FEASIBLE.** 현재 Core의 전역 검증 판정과 직접 경로 관계, 제한된 실행 이력은 표시할 수 있다. 불변 검증 증거 이력, 구조화된 독립 리뷰, Task–Agent Session binding과 topology v2 호환성은 추가 증거 또는 계약이 필요하다.

## A. Digest 영향 분류

**구현 확인.** `tasks/codebase.py:source_state`는 대상 저장소의 검증 범위에서 정렬된 (상대 경로, 내용 해시) 집합을 해시한다. 선택한 저장소/Worktree의 on-disk 범위에 대한 하나의 지문이며 Task마다 계산하는 값이 아니다. `FileTaskSource`와 `build_review`는 같은 현재 `SourceState`로 여러 Task의 결과를 판정한다. 별도 Worktree·수집 범위라면 이 값의 적용 범위를 함께 확인해야 한다. `check_digest`는 Task ID, check ID, 설명, 명령 표기만 해시한다. `compare_changes`의 base 대비 목록과 변경 지문은 별도다. `path_matches`는 대소문자를 유지하고 끝 슬래시를 제거한 뒤 정확 일치 또는 `prefix/` 경계를 검사한다. glob이나 단순 문자열 prefix가 아니다. `paths`와 `protected_paths`는 독립 매칭하며 하나의 경로가 여러 Task 및 두 종류에 같이 걸릴 수 있다.

| 코드 | 계산 근거 | 표시 제안 |
| --- | --- | --- |
| `DIRECT_PATH_CHANGE` | 유효한 변경 비교에서 `review.tasks[].changes`에 있는 실제 파일. | 파일 아이콘과 실선, `경로 연결` 라벨. 변경 작성자나 stale의 원인이라는 해석은 하지 않는다. |
| `GLOBAL_DIGEST_STALE` | Core check `stale_reason=code_changed`가 입증하는 공통 소스 지문 불일치. 모든 **적용 가능한 과거 결과**가 영향을 받을 수 있다. | 증거 카드에 `소스 기준 변경`. 직접 경로가 없는 Task도 별도 아이콘으로 영향 표시. |
| `CHECK_DIGEST_STALE` | Core check `stale_reason=changed`. 두 지문이 동시에 바뀌어도 Core의 공개 사유는 check 변경을 우선한다. | 해당 검증 조건의 `정의 변경`. 전역 사유가 함께 있었다고 현재 사유 하나에서 역추론하지 않는다. |
| `DEPENDENCY_IMPACT` | 검증된 `depends_on`을 따라 찾은 후행 후보. 실제 `waiting_on` 및 증거 무효화와 별개다. | 점선 `후행 영향 후보`. 실제 대기 분기는 Core가 보고한 사유만 실선 강조. |
| `PROTECTED_PATH_CHANGE` | 유효한 `review.tasks[].protected`에서 확인된 파일. 비교 실패는 보호 여부 미확인 blocker이지 확인된 변경이 아니다. | 방패 아이콘과 `보호 경로 변경`. 승인 blocker와 함께 표시. |

분류는 다중 레이블이다. Digest mismatch만 알고 비교가 실패했다면 전역 stale은 표시하되 파일 노드나 직접 원인 링크를 만들지 않는다. 파일 목록이 가용해도 그 목록은 Git base 대비 결과다. 검증 당시 파일 manifest가 없으면 그 이후 정확히 어떤 파일이 바뀌었는지는 설명할 수 없다. `no_source/source_unknown/no_digest`는 해당 불일치가 확인됐다는 의미가 아니다. Task별 scope digest는 검증 의존성, 공유 코드·설정, 테스트 도구 변경, 승인 적용 범위를 증명해야 하므로 별도 안전성 검토 대상으로 남긴다.

**검증.** 임시 Git 저장소에서 A의 코드와 보호 문서를 수정하고 이름이 비슷한 경로도 추가로 수정했다. B는 직접 변경 매칭이 0개였지만 A와 B의 기존 결과 모두 `code_changed`였다. 보호 문서는 직접·보호 양쪽에 걸렸고 접두어만 일치하는 경로는 미연결이었다. A의 `paths`를 바꿔도 소스 지문은 유지됐다. 공통 소스와 A의 check 설명을 모두 바꾸면 A의 보고 사유는 `changed`, B는 `code_changed`였다. 기존 Task, Verify, Review, Handoff, Worker, Snapshot, Topology 신뢰성 테스트 200개도 통과했다.

## B. 실행·인수인계·과거 증거

| 엔티티 | 현재 구현 | Graph 경계 |
| --- | --- | --- |
| Execution | `.handoff.json`의 `Attempt.attempt_id`로 Task당 여러 시도를 구분한다. Attempt 하나에 여러 `CheckRun`이 있으며 로컬 PID, Worker Dispatch, 미관측 실행 ID를 구분한다. Snapshot recovery는 Task별 마지막 시도를, recorded Worker는 보존된 Worker 기록의 목록을 제공한다. | **별도 Execution 노드**. 우선 공개된 attempt와 `attempt_of`만 투영하고, 로컬 verification과 기록된 Worker에 다른 executor 종류를 표시한다. 공개 attempt/run 참조는 수집 범위 안에서 불투명하게 발행한다. |
| Handoff | `Attempt`에 시작 기준, 완료/남은 check, 다음 행동, 처리 여부가 있다. `reconcile`은 `check_run/waiting/finishing` 등을 판정한다. `resolved_by`는 해소 주체 기록이며 후속 시도 ID가 아니다. | **현재는 Execution의 기록/Inspector 속성**. 명시적 인수인계 이벤트와 두 끝점이 보존되는 경우에만 별도 Handoff 노드를 발행한다. |
| Review | Core의 변경 검토와 계획 단위 Approval은 존재한다. 승인 시 증거 요약을 저장하나 독립 리뷰어·finding·검토 대상 증거 버전은 모델에 없다. | 변경 검토는 Review 화면의 계획 요약으로 유지. **독립 Review 노드**는 리뷰 ID, 범위, 입력 지문, 판정과 증거 참조가 추가된 경우에만 발행한다. |

| 제안 관계 | 발행 조건 |
| --- | --- |
| `Execution → Task attempt_of` | 명시적 Task 참조 및 계획 범위가 일치하는 공개 attempt. 현재 가능. |
| `Execution → Agent Session ran_on` | §C의 유효한 `VERIFIED_LINK`. 로컬 시험은 외부 Agent Session이 필수가 아니다. 현재 발행 금지. |
| `Execution → Evidence produced` | 불변 evidence ID와 정확한 run 참조. 현재 `result_ref`는 Task·check의 가변 슬롯을 가리켜 재실행 후 같은 문자열로 다른 결과를 읽을 수 있다. 현재는 회고 edge를 발행하지 않는다. |
| `Execution → Execution retry_of` | 명시적으로 기록하고 검증한 이전 attempt 참조. 시간 순서, 같은 Task, 실패 다음의 성공, Provider 변경으로 생성하지 않는다. |
| `Handoff → Execution from_execution / to_execution` | 이벤트와 각 끝점의 명시적 참조. 인계가 기록됐지만 후속 시도가 없으면 `to_execution`은 없을 수 있다. |
| `Review → Evidence reviews`, `Approval → Review approves` | 독립 리뷰가 지정한 불변 evidence 버전 및 사용자가 명시적으로 승인한 review/scope/기준. 현재 계획 승인에서 유추하지 않는다. |

**이력 한계.** `merge_results`는 동일 Task·check 슬롯의 옛 결과를 교체한다. Handoff에는 종료·outcome·지문과 결과 참조가 남을 수 있지만, 종료된 옛 attempt는 200건 기준으로 정리된다. Snapshot도 전체 로컬 attempt 이력을 공개하지 않는다. 그래프가 보이지 않는 원본을 UI에서 재생성하지 않는다. 장기 이력 지원에는 범위 있는 stable execution ID, check run ID, 불변 evidence ID/내용 버전, 명시적 전환/재시도 참조, 수집·보존·공개 정책이 필요하다. 최신 Task 노드는 현재 상태의 보기이고, 과거 Execution 또는 Evidence 노드는 보존된 증거의 별도 보기다. 재검증은 새 evidence를 추가하고 현재 선택 포인터를 옮기는 것으로 제안한다.

실패 → 재시도 성공, 모델/Provider 전환은 실행마다 분리한다. timeout·`stop_unknown` 등 종료 근거 없음은 Core의 미확인 또는 reconcile 대기로 보이며 종료나 재실행을 합성하지 않는다. 이후 명시적으로 확인된 실행과 근거만 추가한다. Worker 정산이나 결과 슬롯 교체로 과거 실행이 성공으로 바뀌지 않는다. 과거 pass가 stale이어도 outcome은 pass였으며 적용 여부만 바뀐다. 최종 사용자 승인 역시 별도의 계획 범위 결정이다.

## C. 교차 평면 식별자와 연결

확인한 것은 `topology@1`이다. Phase 2.7-R2의 `topology@2` 자료는 이 조사에서 접근할 수 있는 refs와 worktree에 없었다. 아래 v2 구분은 요구 조건이며 v2의 현재 필드명이나 동작을 주장하지 않는다.

| 키 | namespace와 수명 | 출처·유일성·공개 |
| --- | --- | --- |
| `task_id` | 한 계획 정의/프로젝트. 다른 계획에서 재사용 가능. | 계획과 Snapshot, Attempt의 직접 참조. 계획 안에서는 validate가 유일성을 보장. 공개 시 계획 범위 필요. |
| `execution_id` | 후보 공개 ID. 현재 `attempt_id`와 개별 `CheckRun.run_id`를 분리해야 한다. | Attempt의 생성 ID는 기록 범위로 한정. PID는 로컬이며 재사용될 수 있다. PID·파일 이름은 공개 ID로 사용하지 않는다. |
| `dispatch_id` | Orca Run 및 확인된 Runtime/호스트 범위의 Worker dispatch. | worker 응답·handoff·Snapshot recorded. cross-runtime 유일성은 미확인. 공개 정책으로 제한하고 Session과 직접 비교하지 않는다. |
| `session_id` | v1 canonical은 고정 Live 대상의 host·kind·Orca session ID. 공개 참조는 불투명하고 임시는 host/pane/incarnation 근거로 한정된다. | 원본 `orcaSessionId`, v1 공개 참조, Handoff 프로세스 `s-…`는 별도 namespace. 잠정 UI ID가 확정 참조의 표시 연속성을 이어받는 경우에도 과거 실행 주체를 입증하지 않는다. |
| `runtime_id` | 조회 대상 Runtime의 관측된 instance 식별자. 재시작/전환에서 달라질 수 있다. | status/응답 메타데이터. v1은 교차 Runtime 응답 방지와 Recorded 구간 분리에 사용하며 공개 join 키로 내보내지 않는다. |
| `host_id` | 공급원/실행 환경 단위. `local`은 전역 식별자가 아니다. | agent `hostId`, terminal `executionHostId`, 확인된 Worktree/host scope. remote 값은 v1에서 불투명 참조이며 누락 시 미확인. |
| `worktree_id` | 호스트와 Worktree instance 범위. fallback locator hash는 이동 시 안정적이지 않을 수 있다. | topology의 관측 구조를 연결. Core의 코드 비교 대상과 매핑하는 신뢰 가능한 공개 Worktree 귀속은 현재 없음. 경로명 일치로 매핑하지 않는다. |
| `terminal_id` | v1의 탭·leaf를 Worktree로 범위 지정. PTY incarnation과 terminal handle은 다른 값이다. | 읽기 전용 topology의 pane 참조만 제한 공개한다. raw handle·PTY ID는 공개하지 않고, 탭 이동/프로세스 교체를 세션 수명과 동일시하지 않는다. |
| binding record | 출처·환경·Run/Dispatch·Execution 및 canonical session·유효기간 범위가 명시된 검증 기록. | 현재 두 평면 사이의 신뢰할 수 있는 persisted binding 없음. 권한 있는 Core가 검증하고 외부에는 불투명 공용 참조와 적용 범위만 제공해야 한다. |

v2 검토 시 **canonical identity**는 관측 주체의 동일성과 binding 검증에, **presentation identity**는 방·좌석·Sprite 연속성에 쓰는 독립 값으로 확인한다. 원본 ID, 공개 ID, 캐릭터 표시 키 사이의 관계는 적법한 매핑 근거가 필요하다. Dormant/Dismissed는 표시 수명 주기의 상태로 설계하며 Agent Session 종료나 binding 해소를 뜻하지 않는다. 추적에서 사라져도 이미 입증된 과거 Execution/Evidence는 보존한다.

| 분류 | 조건 | 현재 가능 여부와 반례 |
| --- | --- | --- |
| `VERIFIED_LINK` | 명시적 실행·권위 있는 매핑과 관측 범위의 일치. 현재 링크는 freshness와 binding 유효기간을 함께 검사한다. | 실제 예시는 미입증. 한 Worktree에 잠금 하나와 세션 하나가 있어도 승격하지 않는다. 미래 양성 fixture만 제안 가능. |
| `WORKTREE_SCOPED` | 양쪽의 정확한 동일 Worktree 귀속이 증명됨. | Session 쪽은 현재 가능. Task 쪽 매핑이 없으므로 일반 제품 경로에서는 미입증. 동일 브랜치명만으로 판정 금지. 미래 양성 fixture. |
| `AMBIGUOUS` | 근거가 일부 있으나 복수 후보, 식별 범위 누락, 충돌 또는 현재 결합의 시간 불확실성. | 동명이인·같은 ID의 다른 호스트·오래된 기록 등 반례로 검증 가능. 확인 후보를 execution edge로 내보내지 않는다. |
| `UNLINKED` | 허용된 연결 근거 없음. | 기존 Core–topology 결합의 기본값. Provider·제목·시간 근접성이나 합성 링크만으로 바뀌지 않는다. |

합성 [반례 fixture](examples/architecture-counterexamples.json)는 current-policy 재현 사례와 future-policy 기대를 구분한다. 어느 사례도 실제 Live 증거가 아니다.

## D. 캡처 일관성

| 메타데이터 | 현재 | 후보 capture 정책 |
| --- | --- | --- |
| Snapshot revision·시각 | `snapshot@1.taken_at`, section source, code/plan 지문 등. 독립적으로 증가하는 revision은 없음. | 수집 계층의 scope 및 불변 capture ref/revision을 붙인다. 화면 상태나 Git HEAD만으로 수집의 최신성을 판단하지 않는다. |
| Topology revision·시각 | `sequence`는 tracker 인스턴스 내부, `observed_at`과 session `last_seen_at` 및 `observed_now`는 관측 근거다. | 입력 scope/epoch, contract version, 독립 revision과 관측·수신 시각을 구분한다. tracker 재시작이나 epoch 변경에서 순번 숫자만 비교하지 않는다. |
| Projection 시각·provenance | 현재 Graph builder 없음. 입력마다 다른 출처·판정·가용성을 이미 명시한다. | `generated_at`은 투영 생성 시각이다. 입력 캡처들의 동일 시각 판정을 보장하지 않는다. 복합 revision으로 캐시·무효화하고 원본을 쓰지 않는다. |

각 수집 scope에서 순서가 오래된 응답을 거르고, 읽은 입력 벡터의 참조를 확정해 하나의 **표시** 리비전으로 게시한다. Snapshot과 Topology의 원자적 동시 관측을 보장하지 않는다. mode 호환성은 권한 있는 캡처 분류로 확인한다. 하나의 제품 Live 화면의 local-recorded Snapshot section을 가상의 Recorded replay와 동일시하지 않는다. Demo와 비합성 inputs, 과거 replay와 별개의 현재 Live 입력으로 현재의 교차 edge를 만들지 않는다. 오래된 Snapshot + 최신 Topology 조합은 두 화면을 독립적으로 표시하며, binding의 scope, 유효 기간, 근거 시점을 만족할 수 없으면 현재 연결을 내려놓고 마지막으로 확인된 연결을 과거로만 표기한다. 미래의 freshness 예산은 소스와 갱신 주기에 맞춰 정책으로 정의하고 임의 TTL로 종료를 선언하지 않는다. Core 상태는 그대로 투영하며 탭 재방문이나 프런트엔드 이벤트에서 재판정하지 않는다.

## E. React/PixiJS 상태 소유권

| 계층 | 소유 데이터 | 갱신·구독 |
| --- | --- | --- |
| Read-only domain documents | Snapshot, Topology, Graph 캡처, 최신성/가용성, 권한이 있는 원본 참조 | 한 리비전 참조씩 교체. Core의 승인·검증·Digest·생애 주기 판정을 복사 또는 재계산하지 않는다. |
| Shared application state | `activeView`, 범위 있는 `selectedEntityId`와 Task/Execution/Session 선택, filters, 입력 revision 벡터. `impactedTaskIds`는 Core 효과와 후행 후보를 별도 selector로 제공 | 한 선택의 별도 ID들이 충돌하지 않도록 종류 있는 기본 선택에서 읽기 전용 파생한다. Graph와 Inspector는 좁은 selector를 구독하고, 장면 어댑터는 적용 대상 ID 차이만 구독한다. |
| Renderer-local frame state | Sprite 위치·프레임·interpolation, 카메라 전환, 효과·hover | PixiJS 독립 ticker에서 계산. 프레임/포인터 이벤트를 매번 React store로 보내지 않는다. 포커스 이동·명시 선택 같은 의미 단위만 공유한다. |

작은 독립 store와 React `useSyncExternalStore`는 의존성이 작고 명시적이다. 대신 subscribe 안정성, immutable snapshot 캐싱, 좁은 구독을 직접 설계해야 한다. Zustand vanilla `createStore`는 React와 Pixi 어댑터가 같은 상태의 구독·읽기 API를 쓸 수 있다. selector 미들웨어와 테스트·정리 정책이 필요하며 프레임 상태까지 넣는 비용은 두 선택 모두에서 동일하게 피해야 한다. UI 구현이 승인될 때 문서 리비전 갱신 중 React 렌더 횟수와 Pixi 프레임 시간을 기준으로 정한다. [React useSyncExternalStore](https://react.dev/reference/react/useSyncExternalStore) · [Zustand createStore](https://zustand.docs.pmnd.rs/reference/apis/create-store) · [PixiJS Ticker](https://pixijs.com/8.x/guides/components/ticker)

Scene registry는 scope와 안정적인 presentation key로 Sprite를 찾아 추가·갱신·제거를 나눈다. 검증된 동일 Sprite가 바뀌면 기존 좌석/전환 상태를 유지하고 필요한 속성만 바꾼다. 위치가 바뀌어도 canonical binding을 바꾸지 않는다. 새 mode/epoch에서 ID 충돌 가능성이 있으면 registry를 구분한다. 관계를 여전히 주장할 수 있는지는 canonical 근거로 검사한다. Dormant/Dismissed는 렌더링 정책이고 과거 이력은 projection과 함께 보존한다.

## F. Walnut 상태 표시 대비

**실측.** 별도 Art Sandbox의 C v3 `master-hero.png`와 2.8-B의 `viewport-{640,1280,1440}{,-tile64}.png`를 사용했다. 두 후보는 사용자 아트 승인 대기 상태의 자료다. C v3 원본은 1774×887이라 비율을 유지한 nearest fit·여백으로 세 크기를 측정했다. 2.8-B의 32·64 타일은 각각 네이티브 출력 크기 그대로 읽었다. Pillow로 RGB를 로드해 각 배경 픽셀에 sRGB 90% `#1B1815`를 합성한다고 가정하고 WCAG 상대 휘도 대비를 계산했다. 이미지 파일과 아트 팔레트에는 변경을 가하지 않았다. 측정 파일의 SHA-256 앞 12자는 C v3 `618df3cc4278`, 2.8-B 32 타일 `f7d115cb59e3`·`29321ef23e99`·`655db1b3bbfc`, 64 타일 `9bac6c1c35ec`·`f4827666baa5`·`5149a2796ed4`다(뷰포트 순).

테스트 텍스트 `#F4E9DB`, 1 logical px 안쪽 윤곽 후보 `#C19871`(2.8-B 오크), 선택 밝은선 후보 `#FFDB91` 및 어두운선 `#1B1815`. 마지막 열은 같은 배경색에서 밝은선과 어두운선 중 큰 대비의 최솟값이다. 서로 다른 픽셀에 그리는 외곽선이 모든 배경에서 이 값을 달성한다는 뜻은 아니다.

| 실제 이미지 | 뷰포트 | 텍스트/배경판 최저 | 오크/배경판 최저 | 오크 단독/밝은 선택선 단독 3:1 미달 픽셀 | 밝고 어두운 후보 중 큰 대비의 최저 |
| --- | --- | ---: | ---: | ---: | ---: |
| C v3 hero | 640×480 | 11.10 | 5.07 | 30.3% / 20.1% | 3.65 |
| 2.8-B 32 / 64 | 640×480 | 11.55 / 11.55 | 5.27 / 5.27 | 28.3% / 24.1%; 28.2% / 24.2% | 3.65 / 3.65 |
| C v3 hero | 1280×720 | 11.10 | 5.07 | 40.3% / 26.7% | 3.65 |
| 2.8-B 32 / 64 | 1280×720 | 11.55 / 11.55 | 5.27 / 5.27 | 37.7% / 32.1%; 37.6% / 32.2% | 3.65 / 3.65 |
| C v3 hero | 1440×900 | 11.10 | 5.07 | 36.3% / 24.0% | 3.65 |
| 2.8-B 32 / 64 | 1440×900 | 11.55 / 11.55 | 5.27 / 5.27 | 26.8% / 22.8%; 26.7% / 22.9% | 3.65 / 3.65 |

90% 어두운 배경판은 후보 텍스트로 일반 텍스트 목표 4.5:1을 넘었다. 밝은 벽·오크·창빛과 어두운 모니터 위를 단일 윤곽색으로 가로지르는 방식은 피한다. 1 logical px 선은 배경판 내부의 보조 표시로 검토하고, 선택과 키보드 포커스는 밝고 어두운 이중선 또는 배경판이 있는 별도 마커와 Inspector의 선택 텍스트로 표시한다. 640×480에서는 겹치기 쉬운 의자·캐릭터 주변에 긴 배지를 중첩시키지 않고 선택 항목만 상세 표시하며 나머지 라벨은 DOM 목록/Inspector에서 읽을 수 있게 한다. 1280×720 및 1440×900에서는 같은 월드 배율을 유지하면서 패널 너비를 사용한다. 수치는 전체 이미지 픽셀에 대한 대비 점검이다. 실제 글리프·외곽선 렌더링, DPR/안티앨리어싱, placement와 가림은 구현 후 별도 확인한다. [WCAG 텍스트 대비](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) · [WCAG 비텍스트 대비](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html)

| 의미 | 아이콘과 텍스트 후보 | 표시 위치와 근거 |
| --- | --- | --- |
| Local verification | 플라스크 · `로컬 검증` | Evidence/Task. 방의 에이전트 활동으로 그리지 않는다. |
| Observed agent activity | 파형 · `에이전트 활동 관측` | Studio, 현재 topology 행. 오래된 행이면 마지막 관측으로 낮춘다. |
| Confirmed worker dispatch | 발행표 아이콘 · `Worker 전송 확인` | Execution, 확인된 Dispatch 기록이 있을 때. 연결 근거가 없으면 Mascot에 붙이지 않는다. |
| Verification failure | X · `검증 실패` | Evidence 및 Task 결과. 과거 실패면 관측 시점/적용 여부를 함께 표시한다. |
| Approval pending | 모래시계 · `사용자 승인 대기` | Review 카드. held/reapprove와 상태 텍스트를 구분한다. |
| Unknown observation | 물음표 · `관측 불가` | Studio, 명시적으로 모르는 상태. |
| Stale observation | 시계 · `이전 관측` | 마지막 관측 시각과 함께 표시한다. 검증 증거의 stale과 라벨 영역을 분리한다. |
| Dormant presentation | 달 또는 축소 마커 · `화면에서 휴면` | 렌더러의 표시 상태. Session 종료·검증·binding 상태를 변경하지 않는다. |

색은 보조 신호다. 에이전트 활동과 Worker 관측을 과금 발생의 근거로 사용하지 않는다. 이 측정에서 디자인 토큰이나 아트 승인을 확정하지 않았다.

## G. 필요한 Core 능력과 다음 게이트

초기 Graph를 만들려면 읽기 전용 capture envelope, 범위가 있는 참조와 명시적 적용 여부 및 공개 상태/근거 허용 목록을 먼저 고정한다. 이력에는 결과 슬롯과 별도의 불변 evidence 기록, 불변 run 참조와 보존 정책이 필요하다. 독립 리뷰에는 리뷰어 분리·증거 버전과 승인 범위가 필요하며, 실제 Task–Agent 연결에는 검증된 binding과 출처/수명 정책이 필요하다. v2 계약이 제공되면 canonical/presentation identity와 Dormant/Dismissed의 의미를 읽기 전용으로 다시 검토한다. Phase 2.7-R2 및 Art Sandbox의 작업과 기존 독립 검수 판정은 이 제안의 승인 대상이 아니다.
