# 단계 17 B — 추가 탐색(이전 실행 최선점 중심 새 범위로 이어서 실행)

예산을 다 써도 게이트를 못 넘었을 때(또는 더 다듬고 싶을 때) 이전 결과를 버리지 않고 이어 간다. 단계 17 A(절대 한계, `stage17-search-limits.md`) 위에 얹는다.

## 0. 이전 동작(문제)
- 실행 간 이어하기가 없었다. [이어서 실행]은 중단·재시도 가능한 실행의 재개뿐이고, `parent_run_id` 칼럼은 쓰이지 않았다.
- 범위를 고쳐 다시 돌리면 앞 Stage(정적 굽힘 Lock 등)까지 처음부터 다시 풀고, 이전 최선점도 다시 평가했다.

## 1. 새 범위 규칙 (`domain/continuation.py`, 순수 함수)
- `plan_continue(space, explored_lower, explored_upper, points, best) -> ContinueBox`. 계산은 탐색 공간 좌표(t: log 키는 log10)에서 한다.
- 탐색한 범위 = 이전 계획 상자 ∪ 평가점. 최선점의 상대 위치 d ∈ [-1, 1].
- 키별 판정(`KeyContinue.status`):
  - `edge`(가장자리 → 이동): |d| ≥ 0.8이고 그 방향이 hard(모델 ∩ 절대 한계)에서 폭 1% 밖. 폭 = 지금 계획 폭(자동 범위면 ×0.5~×2 = 4배), 최선점을 뒤쪽 1/4 지점에 둔다(4배 폭이면 최선 ÷1.41 ~ ×2.83).
  - `limit`(한계에 막힘): 가장자리인데 그 방향이 hard에 붙음. 최선점 중심, 아래 폭 규칙.
  - `inside`(안쪽 → 좁힘): 최선점 중심, 폭 = 상위 20% 평가점 펼침 × 1.5, [계획 폭의 0.5, 계획 폭]으로 자름(점이 적으면 0.5).
- 새 상자는 hard 안으로 밀어 넣고 항상 최선점을 포함한다. 절대 한계(17 A)를 넘지 않는다.
- 기록(`notes`): 가장자리 키 `추가 탐색: <키> ↑|↓ — …가장자리…`, 한계 키 `…한계에 막힘…`, 모든 키가 안쪽이면 `…안쪽입니다 … 모델·케이스·판정 기준 문제일 수 있습니다`, 그리고 `새 범위: …`.

## 2. 실행 만들기 (`RunService`)
- 대상: 끝난 실행(`SUCCEEDED`, `COMPLETED_WITH_WARNINGS`, `GATE_BLOCKED`)의 fit Stage. 모델 생성 실행은 안 된다.
- `continue_stages(run_id)`: fit Stage별 게이트·예산·최선 후보(대화상자 목록).
- `preview_continue(run_id, stage_id, budget=None)`: 제출 없이 새 범위·판정·가져올 Stage·예산.
- `continue_run(run_id, stage_id, budget=None) -> RunId`:
  - 이전 실행의 동결 레시피(`snapshot/recipe_resolved.json`)·실행 프로필을 **지금 프로젝트**(기준값·절대 한계·데이터)로 다시 컴파일한다.
  - Stage 구성·탐색 키가 이전과 다르면 오류.
  - 대상 Stage 탐색 공간: lower/upper = 새 상자, initial = 이전 최선점(첫 후보 c0001), 출처 `continued`("추가 탐색"). 예산 기본값 = 이전 예산.
  - 가져오기(`carried`): 앞 Wave 전부 + 같은 Wave의 다른 Stage. fit은 결과·게이트 통과(stop 아님)·Lock이 있어야 하고, 없으면 "그 단계부터 추가 탐색하세요" 오류.
  - `RunPlan.continuation = Continuation(parent_run_id, stage_id, parent_candidate_id, carried, notes)`(OMIT_DEFAULT, 없으면 예전 해시와 같다). 스냅샷·`manifest.json`의 `parent_run_id` = 이전 실행.
- 뒤 Wave(대상 Stage 결과에 의존)는 새로 푼다.

## 3. 파이프라인 (`application/pipeline.py`)
- 새 실행 처음(체크포인트 없음)에 `_carry_in`: 가져올 Stage의 `stage_result`·`evaluations`·`gate`·`best_curves`·`locked_material`·`rank_summary`·`lsdyna_check`·Lock 확인 파일을 이전 실행에서 바이트 그대로 복사하고 상태·게이트·Lock을 채운다. 이벤트 `STAGE_STARTED("이전 실행 …에서 가져옴")`·`GATE_DECIDED`·`LOCK_WRITTEN`·`STAGE_FINISHED("carried …")`. 대상 Stage의 Wave부터 실행한다.
- 가져온 Stage는 다시 풀지도, 검증하지도 않는다. 재개 시에도 결과를 파일에서 읽는다.
- 대상 Stage 시작 직후 `SEARCH_SHIFTED`: `추가 탐색: 이전 실행 <id>의 최선 후보 <cand>에서 시작` + 규칙 notes(모니터 "탐색 범위" 줄·리포트).
- 이전 평가 재사용(`_Ledger.reuse_parent`): 새 c0001 잡 ↔ 이전 최선 후보 잡(케이스별). 이전 잡이 FINISHED이고 입력 지문이 같으면 솔버에 내지 않고 결과를 읽어 `JOB_REUSED`(detail "이전 실행 <job>")로 기록. 지문이 다르면(프로젝트가 바뀜) 새로 푼다.
- 결정적: 같은 이전 실행·같은 프로젝트면 새 실행 결과가 같고, 중단·재개해도 같다.

## 4. GUI
- 5. 실행 모니터 > 실행 패널: **[추가 탐색…]** 버튼(끝난 실행에서만 켜짐). 기존 [이어서 실행](재개)은 그대로.
- 대화상자 "추가 탐색 — 이전 최선점 중심 새 범위로 이어서 실행": Stage 고르기(기본 = 게이트 stop인 첫 Stage, 없으면 마지막), 예산, 표(계수, 이전 탐색 범위, 최선값(첫 후보), 새 하한, 새 상한, 판정), 메모·가져올 단계·오류 줄, [실행]. 실행하면 새 실행으로 모니터가 바로 옮긴다.

## 5. 범위 밖(제안만)
- 파라미터 간 제약(예: a < b), 여러 이전 실행 합치기, 이전 평가 전부를 대리 모형에 넣기.

## 6. 테스트
- 단위 `tests/unit/test_continue_box.py`: edge 이동·inside 좁힘·한계 막힘·hard 안·최선점 포함.
- 통합 `tests/integration/test_search_continue.py`: 미리보기, c0001 = 이전 최선·솔버 미제출·`JOB_REUSED`, notes, `parent_run_id`, 가져온 파일 바이트 동일·앞 Stage 미제출·Lock 불변, 재실행 결정성, 중단·재개 결정성, 오류(끝나지 않은 실행·앞 Stage 게이트 stop·없는 Stage·예산 0).
- UI `tests/ui/test_continue_dialog.py`: 기본 Stage(게이트 stop)·예산·표·제출, 모니터 [추가 탐색…] → 새 실행으로 이동.
