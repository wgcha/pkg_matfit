# 단계 38 — 3점굽힘 맞출 목표(기울기만 · 기울기와 강도 · 파손까지)와 다시 고르기

2026-12-31 사용자 질문: "3점굽힘에서 시험 하중이 파손에 의해서 하중이 떨어져. 해석은 탄성계수로만 피팅을 해. 그러다 보니 증가되는 하중과 떨어진 하중 사이 어딘가로 수렴하려 해", "2순위로 기울기와 강도만 얻고 싶다". 같은 날 구체안을 보고 '기울기와 강도까지'를 골랐다. '파손까지'에서 파손값을 찾거나 보정하는 일은 이번 범위가 아니다.

**원인**: 기본 목적함수(`bending_stiffness_v1`)는 강성·최대 하중·파손 변위 오차와 곡선 전체의 R²을 더한다. 탄성계수로는 파손 시점을 옮길 수 없어, 기울기를 낮춰 강하 뒤 구간의 오차를 줄이는 쪽이 이긴다. 시도 횟수를 늘려도 같다.

**고정 제약**
- 저장된 계획·끝난 실행의 계획 해시, 목적함수, 결과는 바이트까지 그대로다. 새 필드는 모두 기본값이면 해시와 JSON에서 빠진다(`OMIT_DEFAULT`).
- 판정은 LLM이 아니라 공용 순수 함수가 한다. 화면과 에이전트는 같은 결과를 읽는다.
- 화면에 더하는 것은 4번 탭 고르기 하나, 5번 탭 단추 하나, 6번 탭 표 하나뿐이다. 필요한 때만 보인다.
- 공개 저장소: 사내 경로·치수·재료값을 넣지 않는다. 시험 값은 모두 지어낸 값이다.

**확인하지 못한 것**: 실제 LS-DYNA, 실제 시험 데이터. 기준값(20 %, 10–50 %, 0.9, 8)은 제안값이다.

## 1. 목표 (`domain/fit_goals.py`, 새 파일)
```python
@dataclass(frozen=True, slots=True)
class FitGoal: key: str; label: str; objective: str; gate: str; tip: str
SLOPE    = FitGoal("slope", "기울기만", "bending_slope_v1", "bending_slope_qualification_v1", …)
STRENGTH = FitGoal("slope_strength", "기울기와 강도", "bending_slope_strength_v1", "bending_slope_qualification_v1", …)
FULL     = FitGoal("full", "파손까지", "bending_stiffness_v1", "bending_qualification_v1", …)
BEND_GOALS = (SLOPE, STRENGTH, FULL)
def goal_of(goals, objective_id, gate_id) -> FitGoal | None      # 목적함수와 합격 기준이 모두 같은 목표. 직접 고친 계획은 None
def default_goal(goals, keys, fallback_objective) -> FitGoal | None   # 찾는 변수가 모두 static_e면 SLOPE, 아니면 fallback(=TestKind.objective)
def judges_before_failure(goal) -> bool                          # SLOPE·STRENGTH
```
- `TestKind.goals: tuple[FitGoal, ...] = ()`. 3점·4점굽힘만 `BEND_GOALS`. 다른 시험은 비고 아무것도 달라지지 않는다. `TestKind.objective`·`gate_profile`은 그대로다.
- 목표는 따로 저장하지 않는다. 계획 파일의 `objective`와 `gate.profile`이 곧 목표다.
- 새 단계의 기본값: `plan_builder.stage_defaults(test, keys=())`가 `default_goal`을 쓴다(4번 탭 새 행·`plan_draft`·에이전트 초안). 화면에서 피팅 변수를 바꿀 때 지금 목표가 바꾸기 전 변수의 기본 목표와 같으면 새 변수의 기본 목표로 따라가고, 다르면(사람이 골랐거나 저장된 계획) 그대로 둔다.
- 예시 템플릿의 계획은 바꾸지 않는다(가상 데이터의 파손이 재료 표의 파손값으로 만든 것이라 파손 시점이 맞는다).

## 2. 첫 파손 (`domain/first_failure.py`, 새 파일)
```python
FIRST_DROP = 0.2      # 앞선 최대의 20 % 이상 떨어지면 첫 파손
PEAK_FLOOR = 0.2      # 앞선 최대가 곡선 최대의 20 % 미만일 때의 강하는 접촉 초기 잡음으로 본다
HOLD_SPAN, HOLD_SHARE, NOISE_FACTOR = 0.02, 0.25, 6.0      # 떨어진 상태가 이어지는지 보는 폭과 두 조건
@dataclass(frozen=True, slots=True)
class FirstFailure: index: int; x: float; load: float; dropped: bool
def first_failure(curve: CurveSeries, drop: float = FIRST_DROP, *, noisy: bool = True) -> FirstFailure     # 해석 곡선은 noisy=False
def bend_ratio(curve, until: float) -> float | None    # (50~90 % 하중 구간 기울기) / (10~50 % 구간 기울기). 점이 모자라면 None
```
`dropped`가 참이면 `index` = 떨어지기 직전의 최대점(원래 곡선의 점). 떨어지지 않으면 곡선의 최대점이고 `dropped=False`.
- **떨어진 상태가 이어질 때만 파손이다**: 20 % 떨어진 점마다 앞과 뒤에서 이웃한 k점(최대 하중까지의 점 수 × 2 %, 홀수, 최소 1)의 가운뎃값을 구한다. 뒤의 값이 앞의 최대보다 `drop`의 1/4과, 가운뎃값 곡선에 남은 잡음(이웃 두 점을 이은 직선에서 벗어난 크기의 가운뎃값으로 구한 표준편차)의 6배만큼 모두 낮아야 한다. 점이 조밀하면 잡음 1 %로도 어딘가에서 20 %가 떨어지기 때문이다. 기록이 파손 직후에 끝나면 남은 점으로 본다.
- 잡음이 없는 곡선의 `index`·`x`·`load`는 이 확인을 더하기 전과 같다(단위 시험으로 고정). 최대 하중까지 점이 20개보다 적으면 잡음을 0으로 본다.
- `load`는 그 점의 하중이다. 잡음의 6배가 위의 1/4 조건보다 크고 k가 3 이상이면 가운뎃값 곡선의 최대로 한다: 조밀한 곡선의 최대점은 위로 튄 값이라 잡음 3 %에서 하중이 평균 7 % 크게 읽힌다.
- **한계**: 접촉 전 하중 0 구간이 파손 변위의 절반을 넘으면 곡선 전체를 견주는 값(R²) 때문에 기울기가 작게 나올 수 있다. 시험 파일에서 그 앞부분을 지우고 변위를 0부터 시작하게 고친 뒤 3번 탭에서 다시 넣는다(3번 탭은 끝점만 자른다).
- **한계**: 첫 부분 파손까지 점이 적고(약 150개 이하) 잡음이 2 % 이상이면 작은 강하를 놓칠 수 있다. 겹쳐 보기의 '여기까지 맞춤' 선이 첫 강하에 있는지 확인한다.

결과 지표의 파손 판정(`curves.detect_failure`: 50 % 급락, 봉우리는 곡선 최대의 5 % 초과)과는 따로 둔다. 20 % 바닥이 5 %보다 엄해서, 지표가 잡음으로 거르는 봉우리는 첫 파손으로도 잡히지 않는다.

## 3. 목적함수 (`domain/objectives.py`, `resources/profiles`)
`ObjectiveSpec`에 더하는 것(모두 `OMIT_DEFAULT`):
- `compare_range`에 `"before_failure"`(force_displacement 전용): 시험 곡선을 첫 파손(`failure_rule.drop_fraction`)까지 자르고 해석도 그 변위까지만 견준다.
- `stiffness_range: tuple[float, float] | None = None`: 강성을 읽는 하중 구간(자른 시험 곡선의 최대 하중 비율). 시험에서 이 두 하중을 처음 넘는 변위 `[xa, xb]`를 정하고, 시험과 해석 모두 그 변위 구간의 최소제곱 기울기를 쓴다(절편 자유, 등간격 보간 점). `before_failure`와 함께만 쓴다.
- `strength: bool = False`: 결과에 층별 강도 계산(§7)을 붙인다.

프로필: `bending_slope_v1` = 강성(가중치 1, 합격 10 %, 도전 5 %) + `r2_weight 0.2`, `stiffness_range [0.1, 0.5]`, `failure_rule.drop_fraction 0.2`. `bending_slope_strength_v1` = 같은 값 + `strength true`. 합격 기준 `bending_slope_qualification_v1` = 필수 지표 `stiffness`만, 10 %.
- R² 가중치를 0.5가 아니라 0.2로 두는 까닭: 강성 오차는 절댓값, 1−R²은 제곱으로 자라, 초기 눌림이나 휨이 있는 곡선에서도 최적점이 기울기가 맞는 자리에서 움직이지 않게 한다. 단위 시험으로 고정한다(초기 눌림·휨이 있는 가상 곡선에서 손실 최소점의 강성 오차 1 % 이하).
- 해석이 먼저 파손했는지는 그 해석을 푼 조건으로 정한다. 파손을 켠 채 푼 해석은 `first_failure(noisy=False)`의 첫 강하(잡음 조건은 보지 않음)에서 자른다: 한 층만 먼저 깨졌다가 하중을 되찾은 후보는 탄성계수가 1.5~2배여도 기울기가 맞아 보인다. 파손을 모두 끄고 푼 해석(`SimulationResult.failure_off`)은 떨어진 뒤 시험의 첫 파손 변위까지 봉우리 하중을 되찾지 못할 때만 자른다: 되찾은 강하는 누르개가 부딪히며 생긴 떨림이다.
- `SimulationResult.failure_off: bool = False`(OMIT_DEFAULT)는 `StagePlan.no_failure`이고 계획에 원본 재료카드가 하나도 없을 때만 참이다(원본 카드는 파손이 들었는지 다 알 수 없어 엄한 쪽으로 둔다). 해석 결과 파일에 적으므로 평가·결과 요약·다시 고르기·제안이 같은 답을 낸다.
- 해석이 시험보다 먼저 파손해 `xb`를 못 덮으면 강성은 계산 못 함이고, `unmeasured_reason`이 그 까닭을 쉬운 말로 준다. `xb`는 덮지만 `compare_until` 앞에서 파손하면 R²은 해석이 파손하기 전까지로 잰다.
- `Evaluation.compare_until: float | None`(OMIT_DEFAULT) = 견준 마지막 변위. 5·6번 탭 겹쳐 보기와 리포트가 그 자리에 점선과 '여기까지 맞춤'을 그린다. 시험 곡선은 전체를 보인다.
- 결과 요약의 `CURVE_TRUNCATED`·`POST_PEAK_MISMATCH`·구간 오차는 이 목표에서 `compare_until`까지의 시험 곡선으로 잰다(해석을 일부러 거기까지만 푼다).
- 6번 탭 지표 카드와 리포트 표에서 견주지 않은 지표는 미달로 보이지 않게 한다.

## 4. 해석 조건 (`recipe_compiler`, `pipeline._requests`)
목적함수가 `before_failure`인 피팅 단계는
- `StagePlan.no_failure: bool = False`(OMIT_DEFAULT)를 참으로 둔다. 요청을 만들 때 재료 상태에서 침식 필드(`sigp1·mxeps·mxpres·mneps`)를 뺀다. 파라미터·확정값·발행 카드는 그대로다.
- 케이스의 `load.end_time`을 `min(지금 값, 첫 파손 변위 × 1.05로 구한 자동 종료 시간)`으로 줄인다(`StagePlan.cases`에만, 프로젝트 케이스는 그대로). `end_time_manual`이면 그대로 둔다.
- 원본 재료카드(raw)에 `*MAT_ADD_EROSION`이 있으면 끌 수 없으므로 경고한다.
- 검증 단계와 충격 단계는 그대로다. 리포트는 '물성 카드의 파손값은 재료 표의 값이고 이 단계에서 확인하지 않았다'고 적는다(카드에 파손값이 있을 때만).

## 5. 판정과 제안 (`domain/goal_advice.py`, `application/goal_advisor.py`, 새 파일)
```python
@dataclass(frozen=True, slots=True)
class GoalAdvice: code: str; message: str; recommend: str | None; others: tuple[str, ...] = ()
```
**실행 전** `advise_before(kind, goal, keys, material_names, curves)`:

| 코드 | 조건 | 먼저 제안 | 다른 방법 |
| --- | --- | --- | --- |
| `FAILURE_NOT_SEARCHED` | 목표 `full`, 실제 데이터(synthetic 아님)에 50 % 이상 떨어지는 첫 파손이 있음 | `slope` | 기울기와 강도, 재료 표의 인장 파단변형률을 시험의 파손 변위에 맞추기 |
| `CURVE_BENDS` | 첫 파손 전 `bend_ratio` < 0.9이고 PKG 재료 어디에도 항복·경화 값이 없고 찾지도 않음 | 없음 | 2번 탭에서 재료 모델을 탄소성으로 바꾸고 항복 응력 추가 |
| `NO_FAILURE_IN_DATA` | 목표 `full`, 데이터에 파손이 없음(지금의 `NO_FAILURE_DATA_MSG` 조건) | `slope` | 급락까지 잰 데이터 등록 |

데이터에 파손이 있는지는 `first_failure`로 본다(`FAILURE_NOT_SEARCHED`·`NO_FAILURE_IN_DATA`는 '파손까지'가 점수를 내는 50 % 강하, `CURVE_BENDS`는 20 %). 점 하나가 튄 잡음은 파손으로 알리지 않는다.

컴파일 경고(`warn`)로 나가 4번 탭 '검사'와 에이전트의 계획 검사가 함께 보인다. 지금 있는 두 경고(`NO_FAILURE_*`)에도 "파손이 필요 없으면 '맞출 목표'를 '기울기만'으로" 한 마디를 더하고, 같은 뜻의 경고를 두 번 내지 않는다.

**실행 뒤** `GoalAdvisor.after(run_id, stage_id) -> RunAdvice | None`: 끝난 실행의 `full` 단계에서, 풀어 둔 모든 후보를 `bending_slope_v1`로 다시 계산한다(해석 없음, 읽기 전용).
- `REPICK`: 강성 오차가 기준(10 %) 이하인 후보가 있는데 지금 최적 후보는 기준을 넘거나 최적 후보가 없다.
- `RERUN_SLOPE`: 지금 최적 후보가 기준을 넘거나 없고, 풀어 둔 후보에도 맞는 것이 없다. 목표를 바꿔 새로 실행하기를 권한다.
- 그 밖에는 None. 값: 지금 최적(id, 강성 오차), 다시 고른 후보(id, 강성 오차, 재료 값), 쓴 후보 수. 끝난 실행은 (run, stage)로 기억해 두 번 계산하지 않는다.

## 6. 다시 고르기 (`RunService.preview_repick` / `repick_run`)
이전 실행이 푼 후보를 목표만 바꿔 다시 계산하는 새 실행이다. 그 단계의 해석은 0회다.
- 계획 = 이전 실행의 **동결 계획**(다시 컴파일하지 않음)에서 그 단계의 `objective`·`gate`(정책은 유지)·`optimizer_ref="replay@1"`·`max_evaluations`(= 후보 수)만 바꾼 것. `no_failure`와 케이스는 이전 값 그대로다(이전 해석이 그 조건이므로).
- `Continuation.repick: bool = False`(OMIT_DEFAULT). `parent_candidate_id`는 이전 최적(없으면 ""). 앞 단계는 추가 탐색처럼 가져온다(같은 검사). 최적 후보가 없던 실행도 된다.
- 최적화기 `replay@1`: 이전 `stage_result.json`의 후보(같은 id·값)를 순서대로 내놓는다. 상태에 후보 목록과 이전 탐색 상자를 담아 중단 뒤에도 이어진다(`box_of`가 읽는 이름).
- 잡 결과는 이전 실행의 끝난 잡 결과를 입력 지문 비교 없이 그대로 쓴다(같은 동결 계획이므로 지문은 기록만). 결과 파일이 없거나 내용이 깨진 후보는 빼고 수를 알린다(미리보기·제안이 파일을 모두 읽어 확인한다). **절대로 해석을 새로 내지 않는다**: 쓸 수 없으면 그 후보만 실패로 둔다.
- 파손 판정은 처음 푼 실행의 조건을 따른다(§3 `failure_off`가 옮긴 결과에 그대로 남는다). 다시 고른 실행을 또 다시 고르거나, 그 단계를 가져온 추가 탐색에서 `no_failure`로 다시 컴파일돼도 같다.
- 뒤 단계(다음 차례)는 새 확정값으로 이어서 해석한다. 미리보기가 그 단계와 GPU의 LS-DYNA 검증이 있음을 알린다.
- 승인 방식은 언제나 '검토 후 승인'(`manual`)이다. 결과를 보고 목표를 낮춘 실행이라, 원래 목표로 허가받은 자동 승인 기준을 쓰지 않는다. 스냅샷의 레시피도 같이 바꿔 이 실행에서 이어 가는 추가 탐색도 사람이 승인한다. 이전 계획이 자동 승인이었으면 미리보기의 `notes`가 알린다.
- 스냅샷의 레시피에도 바뀐 목표를 적어 [추가 탐색…]이 새 목표로 이어진다. 프로젝트의 계획 파일은 바꾸지 않는다.
- `RepickPreview(run_id, stage_id, goal, used, skipped, before, after, next_stages, lsdyna_check, notes)`.
- 화면의 [기울기로 다시 고르기]는 목표 `slope_strength`로 만든다(강도 계산에는 해석이 들지 않는다).

## 7. 층별 강도 (`domain/bend_strength.py`, `application/bend_strength.py`, 새 파일)
목적함수의 `strength`가 참인 피팅 단계에만 붙는다. 해석 결과가 아니라 시험 하중과 찾은 탄성계수로 계산한다.
- 식: σ_i = (F(L − L_p)/4) · E_i (z_i − z_n)/D. 3점이면 L_p = 0. 층마다 인장이 가장 큰 면의 값이고, 인장이 없는 층은 값 없이 '압축'으로 적는다. 단층이면 `flexural_stress`와 같다.
- 단면: 누르개 자리(스팬 이동·굽힘선 방향·앞뒤 배치 반영)의 층과 폭. `center_stack`과 같은 규칙을 그 자리에서 쓴다. 인장면 = 누르개 반대쪽.
- 탄성계수: 기준값 ← 앞 확정값 ← 이 단계의 최적값의 `static_e`.
- 하중: 케이스의 **반복 시험마다** 원래 곡선의 첫 파손 하중(`first_failure`). 평균 곡선의 최대 하중은 쓰지 않는다(산포 때문에 낮아진다). 값 = 평균, 표준편차(2개 이상), 개수.
- 계산하지 않고 까닭만 적는 경우: 층 사이의 연질층(`soft_interlayers`), 붙지 않은 층(`bonded_to_below` 거짓), 층 구성을 모르는 가져온 PKG, 탄성계수가 없는 층(원본 카드 등).
- 값과 함께 알리는 경우: 스팬/두께 < 8, 첫 파손 전 휨(`bend_ratio` < 0.9, 실제보다 크게 나옴), 첫 파손 변위가 스팬의 10 % 초과, 급락이 없는 반복(강도의 하한), 합격 기준에 못 미친 단계.
- 파손한 층은 사람이 고른다(케이스마다, 시험을 본 사람만 안다). 고르기 전 = '최대 하중 때의 응력', 고른 층 = '강도', 나머지 층 = '이 응력까지 견딤'. `runs/<id>/strength_choice.json`에 저장하고(원자적 쓰기), 결과·확정값·해시에는 넣지 않는다.
- 참고값: 분류된 재료의 참고값표 `tens_stress` 범위. 고른 층의 값이 범위 밖이면 '파손한 층을 잘못 골랐거나 층이 떨어진(박리) 것일 수 있음'을 알린다.
```python
class BendStrengthService:
    def read(self, run_id) -> tuple[StageStrength, ...]
    def choose(self, run_id, stage_id, case_id, layer: int | None) -> None
```
- 리포트: 그 단계의 곡선 아래 '강도(시험 최대 하중에서 계산)' 표. 표면 응력이라 해석의 파손값으로 바로 넣지 말라는 한 줄을 함께 적는다. `publish/bend_strength.csv`: `stage_id,case_id,replicate,force_n,layer,material,stress_mpa,meaning`(meaning = strength|at_least|at_peak). 읽기 실패는 발행을 막지 않는다.

## 8. 화면
- **4번 탭** 단계 표 아래 한 줄: `맞출 목표 [기울기만 ▾] 까닭 한 줄`. 고른 행(아니면 첫 굽힘 행)에 대한 것이고, 목표가 있는 시험이 계획에 없으면 숨긴다. 직접 고친 계획은 '직접 고름'. 굽힘 행이 둘 이상이면 단계 ID를 앞에 적는다. 까닭 = 제안(§5)이 있으면 그 글(경고색), 없으면 목표 설명.
- **5번 탭** 메시지 줄 아래: `RunAdvice`가 있을 때만 한 줄과 [기울기로 다시 고르기]. 누르면 확인 창에 지금 최적과 새 최적(재료 값, 강성 오차), 이어서 풀 단계를 보이고 [실행]. `RERUN_SLOPE`면 단추 없이 글만. 계산은 배경 작업.
- **6번 탭** `BendStrengthService.read`가 비지 않을 때만 '강도' 카드: 케이스 고르기, '파손한 층' 고르기, 표(층·재료·인장응력 평균 ± 표준편차·참고값표 범위·뜻), 알림 글.
- 용어: 사용자 글에 게이트·Lock·Stage 같은 말을 쓰지 않는다(계약 stage23-ui-terms). `features.yaml`·`guide.yaml`(3점굽힘 안내)·`changelog.yaml`을 함께 고친다.

## 9. 에이전트 (`agent/tools`, TOOLSET 0.17.0)
- `plan_draft` 단계에 선택 칸 `goal`(slope|slope_strength|full). 비우면 기본 목표. 허용: 기본 목표, 규칙이 권한 목표, 더 엄한 목표(`full`), `slope`가 허용이면 `slope_strength`도. 그 밖(기준을 낮추는 것)은 `HUMAN_ONLY`.
- 케이스의 시험 데이터마다 가장 최근에 나온 피팅 결과(결과 확정 대기처럼 끝나지 않은 실행도 결과 파일이 있으면 센다)를 보고, 하나라도 '파손까지'면 초안의 목표를 낮추는 것은 `HUMAN_ONLY`다(결과를 보고 기준을 바꾸지 않게). `goal: "full"`로 이전 목표를 유지할 수 있고, 사람이 화면에서 다시 고르거나 낮춰 실행한 뒤에는 그 목표를 이어 쓴다. 에이전트가 `GOAL_LOWERED`를 달고 제출한 실행의 그 단계는 건너뛰고 그 앞의 결과로 판정한다.
- 같은 시험 데이터: 데이터셋, 정리한 곡선, 원본 파일과 하중 열이 같거나, 산포에서 만든 대표 케이스의 원본이 같은 것(이미 있는 데이터셋 기록으로 본다). 한계: 내용을 고쳐 다시 저장한 파일은 다른 데이터로 보고, 결과 파일이 생기기 전에 취소한 실행은 세지 않는다.
- `run_submit`·`run_continue`는 같은 판정으로 막지 않고 `GOAL_LOWERED:<단계>` 플래그로 알린다(계획 검사, 제출 응답, 실행·단계 요약). 4번 탭에서 그대로 저장한 초안은 바이트와 `created_by`가 같아, 그 목표를 사람이 정했는지 가릴 수 없다.
- 계획 검사·초안 응답과 단계 요약에 `goal`(key, label)과 `goal_advice`(code, message, recommend, others)를 더한다. 강도 목표면 단계 요약에 `strength`.
- 실행 뒤 제안이 있으면 `suggestions`에서 그 단계 때문에 나온 `increase_budget`·`review_bounds_or_budget` 대신 `repick_by_slope` 또는 `rerun_slope_goal`을 준다. 다시 고르기는 사람 전용이라 도구를 만들지 않고 `request_human_action`을 안내한다.
- `NONDEFAULT_OBJECTIVE`·`NONDEFAULT_GATE`: 기본 목표, `full`, (기본이 `slope`일 때) `slope_strength`는 표시하지 않는다. 기준을 낮춘 목표는 표시한다.

## 10. 시험
- 단위: 첫 파손(잡음·부분 강하·급락 없음), 목적함수(초기 눌림·휨·먼저 파손한 해석·짧은 해석), 기본 목표와 따라가기, 판정표 전부, 강도 식(단층 = 3FL/2bh², 다층 손계산, 앞뒤 뒤집기, 블록·스팬 이동, 4점, 막는 경우 전부), 예전 계획·목적함수 해시 불변.
- 통합(가상 솔버): 시험이 해석보다 먼저 파손하는 E 하나 계획에서 `full`은 합격 기준에 못 미치고 → `REPICK` → 다시 고른 실행이 새 해석 0회로 강성 오차 10 % 이하, 앞 단계 가져오기, 뒤 단계 이어 풀기, 중단 뒤 재개, 최적 후보가 없던 실행. `slope` 목표로 처음부터 실행하면 합격하고 파손 없이 짧게 푼다. 급락이 없는 데이터·30 % 강하 데이터도 점수가 난다.
- 화면: 목표 고르기와 따라가기, 저장된 계획 그대로, 5번 탭 제안·확인 창, 6번 탭 강도 카드와 파손한 층 저장.
- 에이전트: `goal` 허용·거절, 요약·제안, 도구 묶음 호환 스냅샷.
