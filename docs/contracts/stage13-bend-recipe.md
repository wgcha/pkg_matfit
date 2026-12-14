# 단계 13 — 굽힘(3점·4점) 시험 레시피 확정

상태: 확정(2026-12-14, 사용자: 권장안 Q1 b·Q2 포함·Q3 그대로). 근거: 이슈 #34 후속(3점굽힘 탭에 확정 버튼이 없어 [모델 생성]만 누르게 됨).
원칙: CHIT(단계 8)의 "초안 → 생성·검사 → 불변 스냅샷 → 케이스 연결" 흐름을 그대로 따르되, 시험기 .k가 없으므로 훨씬 작다.

## 0. 흐름
```
3점굽힘 탭: 지그·하중·위치 조건 편집 → [모델 생성](model_only, 지금 그대로)
           → 검사 통과 + 미저장 변경 없음 → [시험 레시피 확정] → test_recipes/<id>/<hash12>/ 불변 스냅샷
4. 최적화 계획: bending.3point@1 케이스 "시험 레시피" 열 → 확정본 id@hash8 연결 → 실행(recipe)
```

## 구현 메모(초안 대비 바뀐 점)
- CaseSpec는 CHIT 필드(`test_recipe_*`)를 재사용하지 않고 `bend_recipe_id`·`bend_recipe_hash`(기본 None, 저장·해시 생략)를 새로 둔다. CHIT 경로(평가·가상 시험·리포트)가 `test_recipe_*`를 CHIT 레시피로 해석하기 때문.
- 저장 폴더도 `test_recipes/`가 아니라 `bend_recipes/`(CHIT 목록에 섞이지 않게).
- 해시 입력 = 패키지 형상 해시 + 메쉬 스펙 해시 + 케이스별 `TestSetup`(case_id 비움) 해시 집합. 지그·하중·안착 조건·재질이 같으면 같은 해시.
- 확정하면 체크한 굽힘 케이스에 바로 연결한다(4탭 콤보 생략 — 필수 버튼만 원칙). 확정 목록은 3점굽힘 > "시험 레시피" 탭.
- 연결된 레시피와 조건이 다르면: 최적화(recipe) 컴파일 오류, [모델 생성](model_only)은 경고만.
- `RunService.compile_models(recipe_path, case_ids)`: 제출 없이 model_only 계획만 컴파일(확정이 같은 검사를 씀).

## 1. 데이터 모델(초안)
```python
# domain/bend_recipe.py (순수)
@dataclass(frozen=True, slots=True)
class BendCondition:  case_id: str; jig_profile_id: str; jig_overrides: tuple[tuple[str, float], ...]
                      orientation: str; bend_line: BendLine; span_offset_mm: float
                      support_material: JigMaterial; punch_material: JigMaterial; load: tuple[tuple[str, float], ...]
@dataclass(frozen=True, slots=True)
class BendRecipe:     recipe_id: str; recipe_hash: str; test_id: str           # bending.3point@1
                      package_geometry_hash: str; mesh_spec_hash: str
                      conditions: tuple[BendCondition, ...]                  # case_id 정렬
                      mesh_fingerprints: tuple[tuple[str, str], ...]         # case_id → 지문(파생, 해시 제외)
                      checks_ok: bool; confirmed_at: str                     # 파생, 해시 제외
def bend_recipe_hash(test_id, package_geometry_hash, mesh_spec_hash, conditions) -> str   # content_hash
```
- 저장: `test_recipes/<recipe_id>/<hash12>/recipe.json` + 조건별 `model_summary.json`. CHIT와 같은 폴더 규칙, `kind = "bend"`로 구분.
- 같은 해시 재확정은 쓰지 않음(기존 폴더 반환). 스냅샷 변조 → `HASH_MISMATCH`.

## 2. 서비스
```python
# application/bend_recipes.py
class BendRecipeService:
    def confirm(self, recipe_id: str, case_ids: Sequence[str]) -> BendRecipe   # 현재 manifest 케이스로 ModelBuilder 생성·검사, 실패 → MESH_INVALID
    def confirmed(self, recipe_id: str, recipe_hash: str | None = None) -> BendRecipe
def load_bend_recipe(files, recipe_id, recipe_hash) -> BendRecipe
```
- `ProjectService.link_rig_recipe` 확장: bending 케이스도 허용, 케이스 `test_recipe_id/hash`에 고정(CaseSpec 필드 재사용, 새 필드 없음).
- 컴파일러: bending 케이스에 레시피가 연결돼 있으면 `load_bend_recipe` 후 **현재 케이스 조건·패키지 형상 해시·메쉬 스펙 해시가 스냅샷과 같은지** 비교. 다르면 `INVALID_INPUT`(경로 `cases.<id>.test_recipe`, "확정 후 조건이 바뀜 — 다시 확정"). 연결이 없으면 §4-Q1 결정에 따름.
- ModelBuilder 변경 없음(3PB는 manifest 조건으로 결정적 생성). 확정은 "고정·검증" 역할만 함.

## 3. UI (필수 요소만)
| 위치 | 추가 |
| --- | --- |
| 3점굽힘 탭 하단 버튼줄 | [시험 레시피 확정] 1개. 마지막 model_only가 성공·검사 통과·이후 미저장 변경 없음일 때만 활성. 아니면 툴팁으로 사유 |
| 3점굽힘 탭 | 확정 목록 표(레시피, 해시8, 시각, 조건 수, 연결 케이스) — CHIT ③ 확정 목록과 같은 위젯 재사용 |
| 4. 최적화 계획 케이스 표 | "시험 레시피" 열을 bending 케이스에도 표시(콤보) |

## 4. 사용자 결정 필요
- **Q1 필수 여부**: recipe 실행에서 bending 케이스의 레시피 연결을 (a) 필수(CHIT와 동일, 기존 프로젝트·템플릿은 재확정 필요) / (b) 권장(미연결이면 경고 Issue만, 기존 프로젝트 불변). 권장: (b)로 시작.
- **Q2 4점굽힘**: `bending.4point@1`도 같은 메커니즘에 포함할지. 권장: 포함(조건 구조 동일, 추가 비용 작음).
- **Q3 단위**: 레시피 1개 = 3점굽힘 탭에서 체크한 케이스 전체(위치 조건 여러 개 묶음). 권장안 그대로.

## 5. 테스트(완료 기준)
- `tests/unit/test_bend_recipes.py`: 해시가 recipe_id·시각과 무관 / 재확정 같은 폴더·쓰기 없음 / 스팬·하중·bend_line 변경 → 새 해시 / 변조 → `HASH_MISMATCH`.
- `tests/integration/test_bend_recipe_run.py`(Mock): 확정 → 연결 → recipe 실행 성공 / 확정 후 지그 변경 → 컴파일 `INVALID_INPUT`.
- `tests/ui`: 버튼 활성 조건(검사 실패·미저장 변경 시 비활성), 확정 후 목록·4탭 콤보 갱신.
- 기존 CHIT·3PB 테스트 무수정 통과, 기존 프로젝트 `plan_hash` 불변(레시피 미연결 시).

## 6. 범위 밖
- 지그 CAD 가져오기(3PB는 파라미터 지그만). GPU 경로 변경 없음.
