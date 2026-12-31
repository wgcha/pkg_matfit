# 단계 27c — 테이프 정적 탭: 시험·시험 레시피·실행 연결 (T2-2)

[단계 27](stage27-tape-static.md) A부의 계산과 [단계 27b](stage27b-coupon-tab.md)의 시편을 실행까지 잇는다. 시편 저장 → 시험 레시피 확정 → 하중 케이스·데이터 → 피팅 → 결과 확정이 화면·CLI·에이전트 도구에서 되면 끝이다. 줄 번호는 커밋 2db56ab, 경로는 `src/ap_pkg_matfit/` 기준이다. "확인"은 코드를 읽거나 돌려 본 것이고 "가정"은 아직 확인하지 못한 것이다. 저장소는 공개다 — 사내 치수·재료 값·경로를 넣지 않는다.

**사용자 결정(바꾸지 않는다)**
- 2. 모델에 탭 "테이프 정적" 하나를 두고 그 안에서 DCB와 ENF를 다룬다. 하위 탭 줄은 단계마다 한 줄이고, 단계 순서·배치·단추 이름은 3점굽힘·소형충격과 같다. 템플릿은 출발점이고 [+ 시험]으로 탭을 켠다.
- 지그 치수는 시험 레시피에서 고치는 기본 값이고 시편 치수는 시편 설계 탭에 있다. 라이브러리에는 지그와 조건만 넣는다. 새 단추와 칸은 꼭 필요한 것만 더한다. 케이스는 2. 모델에서 등록하고 데이터는 3. 시험 케이스·데이터에서 붙인다.
- 정적 단계는 속도 항을 끈다. 저속용 듀폰 시험은 만들지 않는다. 연한 점착제의 모드 II 정적 값은 T3의 듀폰 면내 시험에서 속도를 낮춘 케이스(준정적 하중 시간, 속도 항 끔)로 구하고, 그때까지는 "정할 수 없음"으로 알리고 입력값을 쓴다.

**고정 제약**: PKG 프로젝트의 저장 파일·계획 해시·덱·화면은 바이트와 픽셀까지 그대로다. 새 필드는 모두 `OMIT_DEFAULT`다. GPU 프로필은 테이프 시험을 거절한다. scipy는 쓰지 않는다.

**이번에 하지 않는 것**: 듀폰·속도 계수(T3), 장비 컴플라이언스 보정, 테이프 시편의 가상검증, 시편을 만드는 에이전트 도구, 목업의 "시험 조건" 하위 탭과 "계산기 비교" 그림.

## 1. 핵심 결정

| # | 결정 | 이유 |
| --- | --- | --- |
| D1 | 시험 종류는 **하나** `tape.static@1`이다. DCB·ENF는 시편의 `TapeCoupon.kind`가 정한다(단계 27 B2와 27b §3의 "둘"을 바꾼다) | 확인: 단계 하나는 시험 하나만 돌리고(`recipe_compiler.py` 337), 앞 단계 확정값은 원천 하나만 받으며, 앞 단계 값을 받는 단계는 속도 항만 탐색한다. 시험이 둘이면 네 계수를 한 단계에서 맞출 수 없고 T3의 고속 단계가 두 결과를 함께 받지 못한다. 목업의 계획(한 단계에 dcb_1·enf_1, 변수 4개)과도 맞는다 |
| D2 | 시험 레시피(방법)는 **하나**에 `TapeStaticJig` 전체(DCB·ENF 지그, 마찰, 메쉬)를 담고, 대상 시편마다 확정한다 | 지금의 "방법 × 대상 PKG" 구조가 그대로 맞는다. 시편 종류에 맞는 지그만 쓰므로(`validate_assembly`) 한쪽 시편만 있으면 그쪽만 확정된다 |
| D3 | 확정본이 모델을 만드는 `rig` 방식(`builds_model=True`)을 본뜬다 | 확인: 지그 값에 글과 정수가 있어 `CaseSpec`의 지그 칸(양수 실수만)에 못 넣고, 한 계획에서 케이스마다 시편이 다르며, `bend` 방식이면 발행이 `build_geometry(plan.package)`를 부른다(`publish_service.py` 194) |
| D4 | 한 계획에 시편이 여럿이어도 **판·테이프 재료 이름이 같으면** 받는다 | 확인: 확정본이 모델을 만들면 계획의 PKG는 재료 번호·모드·카드와 모델 요약에만 쓰인다(`pipeline.py` 526·545·559·636, `publish_service.py` 43·112). 요약만 고치면(§2) 이름이 같은 어느 시편을 넣어도 결과가 같다 |
| D5 | 하중은 기존 키 `velocity`·`end_time`·`dt2ms`만 쓰고, 데이터 끝 변위에서 자동 계산한다 | 새 열이 없고 저장 형식이 그대로다(§4.1) |
| D6 | [초기값 추정]은 **필수**다 | 탐색만으로는 최대 응력을 찾지 못한다(§6.1의 측정값) |

## 2. 지금 코드 전수 표

grep으로 세고(`"bend"`·`"rig"`·`BEND_LINK`·`RIG_LINK`, `test_id`·`jig_kind`·`input_panel` 비교, `feature_value(`, `is_tape`·`package_test_issue(`), 의심스러운 곳은 읽어서 확인했다. 표에 없는 `migrate_v1.py`·`legacy_record.py`는 옛 형식 변환 전용이라 그대로 둔다. "묶음"은 §10의 이름이다.

**레시피 종류를 둘로 가정한 곳**

| 파일:줄 | 지금 | 처리(묶음) |
| --- | --- | --- |
| `application/recipe_links.py` 220 | 기본 어댑터 둘 | 고침: `TAPE_LINK`를 더한다(3-나) |
| 같은 파일 265·286 `plan_package` | PKG가 둘이면 충돌 | 고침: D4 규칙(1-가) |
| 같은 파일 `assign_case` | 방향만 사본으로 쓴다 | 그대로 됨: 테이프 방향은 늘 `front` |
| `application/recipe_combos.py` 333 `check_combo_compile` | 확정 PKG ≠ 계획 PKG면 오류 | 고침: D4 규칙. 확정 시편 ≠ 케이스 시편은 계속 오류(1-가) |
| `application/recipe_compiler.py` 143·666 | 스냅숏 칸 `rig_recipes` | 고침: `tape_recipes`(`OMIT_DEFAULT`). 싣는 코드는 `plan_field`로 돌아가 그대로 됨(1-다) |
| 같은 파일 41 `BLOCK_LINK_KINDS`, `domain/tests.py` 170·226, `agent/tools/recipe_library.py` 225, `ui/pages/model_editors.py` 1238 | 블록 PKG·케이스 마찰·시험기·굽힘 지그 | 그대로 됨: 테이프 마찰은 시험 레시피에 있다 |
| `application/verify_plan.py` 135·491·499 | `rig_recipes`만 모은다 | 그대로 둔다: 가상검증에 테이프 케이스가 들어오지 않는다(아래) |
| `bootstrap.py` 165·276·294·563 | 서비스 연결 두 곳, 사용 중 스냅숏 검사 | 고침: 같은 줄을 하나씩 더한다(3-나) |
| `cli.py` 1318, `agent/tools/model.py` 71 | 종류 선택·방법 파일이 둘 | 고침: `tape`를 더한다(3-나) |
| `application/recipe_library_kinds.py`, `ui/recipe_library_model.py` 234 | 종류별 어댑터·이름표 | 고침(3-나) |

**시험·지그 종류를 비교하는 곳**

| 파일:줄 | 지금 | 처리(묶음) |
| --- | --- | --- |
| `domain/geometry.py` 107~122 `package_test_issue` | 테이프 시편은 늘 거절 | 고침: `TAPE_TESTS`를 두고 테이프 시편↔테이프 시험만 짝으로 받는다. PKG를 테이프 시험에 쓰면 "PKG는 이 시험에 쓸 수 없습니다 — 테이프 시편(DCB·ENF)을 고르세요"(1-가) |
| `application/recipe_compiler.py` 50·624, `pipeline.py` 1207 | 검증 역할 케이스를 시험 ID로 묶어 최대 하중 순위를 비교 | 고침: DCB와 ENF 하중을 비교하지 않게 어댑터의 `rank_group`(시편 종류)으로 나눈다. 묶음 이름은 `role.<시험>/<종류>`, 소속은 묶음에 든 케이스 ID로 본다(1-다) |
| `application/fit_advisor.py` 53 `_is_bending` | 정적 + 변위 축이면 굽힘 | 고침: 시험 계열 `bending`으로 좁힌다. 지금 식이면 테이프도 굽힘 계산을 탄다(1-다) |
| `ui/fit_keys.py` 23·31 | 시험 종류의 기본 변수, 문구 "정적 굽힘으로는" | 고침: §6.2(3-다) |
| `ui/pages/model_page.py` 188 `_pkg_hint` | 등록된 시험 탭 이름을 모두 나열 | 고침: PKG를 받는 시험만 나열한다. 고치지 않으면 PKG 화면의 글이 바뀐다(3-가) |
| 같은 파일 383 `_coupon_has_test` | 짝이 되는 시험이 없으면 안내를 보인다 | 그대로 됨: 시험을 등록하는 순간 "아직 없습니다" 안내가 사라진다 |
| 같은 파일 45·302, `test_tabs.py` | 입력 화면 종류로 패널을 고른다 | `PANEL_FACTORIES["tape"]`만 더한다(3-가) |
| `ui/pages/stage_page.py` 238, `ui/pages/verify_plan.py` 305 | 테이프 시편을 뺀 PKG 목록 | 앞은 고침(테이프 단계면 테이프 시편만, 3-다). 뒤는 케이스 목록에서도 `TAPE_TESTS`를 뺀다(막음, 3-다) |
| `method_panel.py` 256, `chit_panel.py` 485, `project_templates.py`, `case_loads.py` 660, `jig_panel.py` | 자기 시험만 다룬다 | 그대로 됨 |

**지표·목적함수·판정·발행·리포트**

| 파일:줄 | 지금 | 처리(묶음) |
| --- | --- | --- |
| `application/pipeline.py` 460·461, `verify_run.py` 245, `virtual_test_service.py` 207·305, `fit_advisor.py` 283·287 | 곡선을 넘기지 않아 `absorbed_energy`가 비거나 예외가 난다 | 고침: `curve=`를 넘긴다. 207은 지표 이름 검사이고, 곡선이 없으면 `absorbed_energy`는 예외 없이 None이라 그대로 둔다(1-다, 확인) |
| `application/pipeline.py` 559 | 모델 요약에 계획의 PKG를 적는다 | 고침: 케이스마다 시편이 다를 수 있는 연결(`by_materials`)이면 스냅숏의 시편을 적는다. 소형충격은 확정한 뒤 PKG의 재료 설정만 바뀔 수 있어 두 값이 같다고 할 수 없으므로 지금처럼 계획의 PKG를 적는다(1-다) |
| `application/evaluations.py` 401 | 덱 작성 예외의 글을 버린다 | 고침: `detail=e.message`. 후보가 실패한 이유가 진행 기록과 요약에 나온다(1-다) |
| `domain/objectives.py` 163, `plan_builder.py`, `nondefault.py`, `publish_service.py` 190, `infrastructure/reporting/render.py` 512 | 곡선·시험 종류 기본값·스냅숏 모델·변위 축을 읽는다 | 그대로 됨 |
| `project_service.py` 1531 `_auto_end_time` | 속도를 받아 시간을 계산 | 고침: §4.1(1-다) |
| 같은 파일 1158 `fit_key_options`(PKG 없이), `agent/tools/plan.py` 285 `bounds_set` | 테이프 시편 재료가 빠져 `coh_*` 범위를 거절 | 고침: `bounds_set`이 테이프 시편마다 한 번 더 물어 합친다(3-나) |
| 같은 파일 677·799, `agent/tools/plan.py` 621, `verify_service.py` 198 | `packages[0]`을 기본값으로 쓴다 | 677·799는 그 시험에 쓸 수 있는 첫 시편으로 고침(1-다). 621은 확정 연결이 있으면 오지 않고, 없으면 컴파일이 막아 그대로 둔다. 198은 기본 설정에서 테이프 시편과 케이스를 뺀다(막음, 3-다) |
| 같은 파일 835 `delete_package`(단계 41에서 `SpecimenManager.delete`로) | 케이스가 쓰는 시편만 거절 | 고침: 그 시편의 시험이 쓰는 레시피가 대상으로 켜 두었어도 이름과 함께 거절한다. 굽힘 방법에 남은 테이프 대상처럼 쓰이지 않는 것은 막지 않는다(3-나) |
| `run_service.py` 214, `agent_policy.py` 248 | GPU 뒤 LS-DYNA 확인 | 막음: 컴파일이 GPU를 먼저 거절하므로 오지 않는다. 열지 않는다 |

3번 상태 열(`recipe_steps.case_status`)과 4번의 다시 확정 경고(`stale_cases`)는 등록된 모든 어댑터를 돌므로 그대로 된다(확인). 가상검증은 테이프 시편 설계안을 이미 막고 있고(`verify_service.py` 221), 이번에 케이스도 뺀다.

## 3. 시험 종류와 시험 레시피

### 3.1 시험 종류
`TAPE_STATIC = TestKind(test_id="tape.static@1", label="테이프 정적", model_tab="tape", model_tab_label="테이프 정적", jig_kind="tape_static", default_jig="jig.tape.std@1", x_axis="displacement", rate="static", load_defaults=(("end_time", 0.03), ("velocity", 100.0)), curve_label="테이프 F–δ", fit_keys=(("coh_t0", "coh_g1c", "coh_s0", "coh_g2c"), ()), objective="tape_static_v1", gate_profile="tape_static_qualification_v1", role_metric="max_load", input_panel="tape", recipe_link="tape", mass_scaling=True)`. 필수 칸 `end_time`에는 `end_time_by_displacement`를 넣지만 §4.1의 계산이 대신하므로 쓰이지 않는다.

플러그인은 `plugins/test_types/tape_static.py`이고, 케이스에 지그 덮어쓰기·충격체·케이스 마찰이 있으면 거절한다. 지그 프로필은 자리만 채우며 값은 확정본에서 온다. 갈라지는 두 판에는 보의 굽힘 응력 식이 맞지 않으므로 `flexure`는 None이고 "파괴 응력" 지표는 빈 값이다. `TestKind`에 `data_note: str = ""`를 더해 3번 데이터 등록 자리의 한 줄 안내로 쓴다(빈 글이면 아무것도 보이지 않는다). 테이프의 글은 "하중은 시편 전체 폭 값, 변위는 하중점 사이가 벌어진 거리(DCB)·누른 거리(ENF)입니다. 장비가 휜 양이 섞이면 처음 기울기가 낮게 나옵니다"이다.

### 3.2 DTO와 파일 — `application/tape_recipes.py`

```python
class TapeMethod:   method_id: str; jig: TapeStaticJig = TapeStaticJig(); applies_to: tuple[str, ...] = (); note: str = ""
                    library_ref: str = ""     # OMIT_DEFAULT
class TapeRecipe:   recipe_id: str; method_id: str; package: PackageSpec; package_geometry_hash: str
                    jig: TapeStaticJig; mesh_fingerprint: str; mesh_checks: tuple[CheckResult, ...]; recipe_hash: str
class TapeRecipeLink(RecipeLink):  kind="tape"; id_field="test_recipe_id"; hash_field="test_recipe_hash"
                    builds_model=True; plan_field="tape_recipes"; recompute_end_time=True; auto_velocity=True; by_materials=True; noun="시편"
class TapeRecipeService: ...   # ComboSource 전부, RigRecipeService와 같은 이름의 메서드
```

- **저장 위치**는 `tape_recipes/`이고 배치는 `test_recipes/`와 같다(`index.json`, `<방법>/method.json`, `<방법>--<시편>/confirmed.json`, `<방법>--<시편>/<해시 12자>/recipe.json`). 옛 형식 변환과 덱 작성기가 `test_recipes/`를 시험기 레시피로 읽으므로 폴더를 섞지 않는다. 케이스의 칸은 `test_recipe_id`·`test_recipe_hash`를 그대로 쓴다.
- **확정이 굳히는 것**: 시편 형상 해시(치수·종류·재료 이름), 지그·마찰·메쉬 값, 메쉬 지문이다. `recipe_hash`는 시편 형상 해시와 **그 시편 종류가 쓰는 값만** 담는다. 즉 DCB는 `jig.dcb`와 메쉬, ENF는 `jig.enf`와 마찰·메쉬다. 그래야 ENF 스팬을 고쳐도 DCB 확정이 풀리지 않는다. 메쉬 지문은 확정과 컴파일에서 다시 만들어 비교한다(DCB 0.10 s, ENF 0.05 s, 확인).
- **다시 확정해야 하는 때**: 시편 치수나 재료 이름, 그 종류의 지그·마찰·메쉬 값이 바뀌었을 때, 또는 프로그램이 같은 값으로 만드는 메쉬가 바뀌었을 때다. 같은 값을 다시 확정하면 확정본을 새로 쓰지 않는다. 다만 해시에는 메쉬 지문이 들어가지 않으므로, 확정본의 메쉬 지문이 지금과 다르거나 파일이 손상됐으면 같은 폴더에 새로 쓴다. 재료 값·하중·메모·대상 시편 목록이 바뀐 때는 아니다.
- **확정 목록**: 끝이 최신이고, 최신은 방법으로 마지막에 확정한 것이다. 그래서 A→B→A로 되돌려 확정하면 A가 다시 끝으로 간다. 확정본은 있는데 목록에서 빠졌으면(`confirmed.json`을 잃었거나 `recipe.json`만 쓰고 끊김) 다시 확정할 때 목록과 목록 파일의 조합 ID를 채운다(`RecipeFolder.relist`, 소형충격도 같다). 바뀔 것이 없으면 쓰지 않고, S9처럼 다른 확정본의 지그로 확정할 때는 이미 있던 순서를 바꾸지 않는다.
- **계획에 싣는 확정본**: `recipe_hash`에는 `recipe_id`가 들어가지 않아 치수가 같고 ID만 다른 시편 둘, 복사한 방법 둘은 해시가 같다. 그래서 `RunPlan`·`VerifyPlan`·`ModelBuilder`·카드 컨텍스트는 (recipe_id, recipe_hash)로 찾고(`recipe_links.snapshot_key`), 계획에는 recipe_hash, 같으면 recipe_id 순서로 싣는다. 소형충격도 같고, 해시가 겹치지 않는 계획의 바이트는 그대로다.
- 위치 조건은 없으므로 `condition_id`는 소형충격처럼 방법 ID이고 `sync_cases`는 빈 목록을 돌려준다.
- **지그만의 검사**: 시편 없이 볼 수 있는 지그·마찰·메쉬 값은 `domain/tape_static.py`의 `jig_issues(jig)`가 보고, 틀리면 저장을 막는다. 시편 치수와의 관계는 대상 시편마다 방법 검사와 확정이 알린다(저장은 막지 않는다).
- **공용으로 뺄 것**: 목록 파일, 방법 저장·복사·삭제, 대상 켜기·끄기, 고아 폴더, 확정 상태 계산은 `rig_recipes.py`와 글자까지 거의 같다(확인). `application/method_store.py`의 `MethodStore[M, R]`로 빼고 소형충격과 테이프가 쓴다. 굽힘은 조건 사본과 연결 순서가 달라 이번에는 옮기지 않는다. 소형충격의 파일 바이트는 `legacy_chit_goldens.json`과 기존 시험으로 고정한다.

### 3.3 어댑터에 더하는 것(기본값이면 굽힘·소형충격은 지금과 같다)

```python
noun: str = "PKG"                                                # 안내 글의 대상 이름("PKG별 시험 모델"), 테이프는 "시편"
by_materials: bool = False                                       # D4
def auto_load(self, files, project, case, end_mm: float) -> Mapping[str, float] | None: return None      # §4.1
def rank_group(self, snapshot) -> str: return ""                 # §2 검증 순위 묶음
auto_velocity: bool = False                                      # 속도도 데이터 끝 변위에서 정한다 → 속도를 직접 고칠 수 없다(§4.1)
                                                                 # 속도가 자동인지는 이 값 하나로 정한다(auto_load를 바꿨는지로 보지 않는다)
```

`CompileScope`에는 `material_fields(rate)`를 더한다: 계획의 기준값으로 푼 재료 필드(풀 수 없으면 None)이고, 테이프의 `check_compile`이 `deck_issues`를 부를 때 쓴다.

`plan_package`는 모든 케이스의 어댑터가 `by_materials`이고 시편들의 재료 이름 짝(판, 테이프)이 같으면 매니페스트 순서의 첫 시편을 고르고 충돌로 보지 않는다. 이름이 다르면 "단계의 시편들이 서로 다른 재료 이름을 씁니다: … . 시편 설계 탭에서 판·테이프 재료 이름을 맞추세요"로 막는다. 화면(`sync_package`)과 에이전트(`_plan_package`)는 이 함수만 부르므로 고른 시편은 그대로 따라온다. 충돌 글은 두 곳이 `cases`로 직접 만들므로, `PlanPackage.message`가 비어 있지 않으면 그 글을 쓰도록 한 줄씩 고친다(화면 3-다, 에이전트 3-나).

## 4. 실행 연결

순수 변환은 새 파일 `domain/tape_case.py` 하나에 모은다: `arm_of(fields) -> ArmElastic`, `tape_law(fields) -> CohesiveLaw`(속도 항이 있으면 INTERNAL), `load_of(asm, arm, velocity, end_time) -> TapeLoad`, `curve_of(asm, arm, law, load) -> BeamCurve`. 덱·Mock·추정이 같은 함수를 쓴다.

### 4.1 하중
- `_auto_end_time`은 먼저 `link.auto_load`를 부른다. 값이 있으면 그 사전(`end_time`, `velocity`)을 케이스에 쓰고, None이면 지금 식을 쓴다. 테이프는 데이터의 마지막 변위와 확정본으로 `plan_load`를 불러 시간 T = 30·T1(DCB)·15·T1(ENF), 속도 v = 끝 변위 / (0.95·T)를 준다.
- 확정본이나 판의 E·푸아송비·밀도가 아직 없으면 `auto_load`가 INVALID_INPUT을 내고, 부르는 쪽은 지금처럼 예전 값을 그대로 둔다(소형충격의 미연결 케이스와 같다). 데이터 등록도 성공으로 끝나고, 맞추지 못한 이유는 등록 완료 글 뒤에 안내로 붙는다(`ProjectService.last_load_gap`). 가로축이 틀린 데이터는 저장하기 전에 거절한다. 확정하면 `recompute_end_time`으로 다시 계산된다. 판의 E·밀도를 고친 뒤에는 실행 전의 `refresh_auto_end_times`가 맞춘다. 이때 2번 탭의 하중 표도 파일을 다시 읽고, 사람이 고치고 있는 칸은 그대로 둔다(세 시험 공통).
- 종료 시간을 직접 정하면 속도만 다시 계산한다. 속도 칸은 테이프 케이스에서 읽기 전용이고(질량 칸과 같은 방식) 툴팁은 "끝 변위와 종료 시간에서 계산합니다"이다. 속도를 직접 고치는 것은 서비스 `set_case_loads`가 INVALID_INPUT으로 거절하므로(`auto_velocity`) `case_set`의 `velocity_mm_s`도 함께 막힌다. 실행할 때는 끝 변위 = 0.95·v·T로 되돌려 `TapeLoad`를 만든다. 데이터가 없는 케이스는 기본 하중으로 미리보기만 된다.
- 데이터의 끝 변위가 0 이하이면 `auto_load`가 거절해 처음 하중이 그대로 남는다. 그 하중으로는 실행하지 않는다: 컴파일이 케이스 이름과 함께 막고 '3. 시험 케이스·데이터'에서 부호를 바꿔 다시 등록하라고 알린다(`auto_velocity`인 연결만). 하중이 음수인 데이터(크기가 가장 큰 점의 부호로 본다)도 같은 자리에서 막는다. 해석 하중은 양수라 비교할 수 없기 때문이다.
- 데이터가 있는데 판의 재료 값이 비어 하중을 맞추지 못하는 케이스가 있으면, 케이스별 하중 탭의 안내 첫 줄에 빈 값의 이름과 케이스를 적는다(`missing_arm_text`, `auto_load`가 거절할 때와 같은 글). 칸이나 단추는 더하지 않는다.

### 4.2 덱과 컴파일
- `Geometry.tape: TapeAssembly | None`(`OMIT_DEFAULT`)을 더하고 `Geometry.flexure`는 None을 받는다(지표 계산은 이미 None을 받는다). 어댑터의 `build_model`은 소형충격처럼 `builder.package`로 조립하지 않고 **확정본의 `package`**로 조립한다(D4). `LsDynaDeckBuilder.build`는 `geometry.chit` 다음에 `geometry.tape`를 보고 `tape_deck`으로 간다. `model.k` 공유와 `deck_meta.json`은 지금 경로를 쓰고, meta에는 테이프일 때만 `tape_load`와 `carried_mass_t`를 더한다. 완성 예는 `tools/tape_static_decks.py`의 `_case`다.
- 하중 ×2와 부호는 `tape_deck.output_mapping`이 이미 정한다. 받는 쪽에서 다시 곱하지 않는다. 채널 이름은 굽힘과 같아(`punch_force`·`punch_displacement`) 판독 코드는 그대로 된다.
- `deck_issues`는 컴파일(`check_compile`)에서 케이스마다 한 번 부른다. 기준값으로 만든 법칙을 쓰고, 오류는 막고 경고는 4번 경고로 보낸다. 너무 작은 시간 간격과 권장 DT2MS도 여기서 나온다. DT2MS는 비워 두면 쓰지 않는다.
- **성립하지 않는 후보**(예: 최대 응력에 비해 파괴 에너지가 작음)는 덱 작성기와 Mock이 모두 `NUMERICAL_FAILURE`로 낸다. 그래야 탐색이 벌점으로 처리한다(확인: 다른 코드는 "평가 안 함"이 된다). 글은 `ModeLaw.issue`의 문장을 쓴다.
- **비어 있는 값**: 확인: `coh_g2c`는 비워도 저장되지만 재료 카드가 네 값을 모두 요구해 DCB만 돌려도 컴파일이 "필수 파라미터 누락"으로 막는다. 막는 것은 그대로 두고 글을 바꾼다: "파괴에너지 II가 비어 있습니다 — 시편 설계 탭에서 넣으세요. DCB만 할 때는 결과에 거의 영향이 없으니 파괴에너지 I과 같은 값으로 시작해도 됩니다". 리포트는 피팅하지 않은 `coh_*`를 "입력값(이 시험으로 정하지 않음)"으로 적어 구한 값과 구분한다(`ReportData.given`, 앞 단계나 프로젝트의 확정값으로 받은 것은 뺀다). 지표 표는 이 시험에 없는 파괴 지표 셋 대신 흡수 에너지를 보인다.
- **GPU**: `check_compile`이 `profile.solver_mode == "gpu"`면 "테이프 요소는 GPU Dyna가 지원하지 않습니다 — LS-DYNA 프로필을 고르세요"로 막고, 덱 작성기가 한 번 더 막는다.

### 4.3 결과 판독과 점검
- `output.py`의 `_extra_flags`가 meta에 `tape_load`가 있을 때만 에너지를 읽어 `energy_flags(hist, load.time_at(0.1), carried=…)`를 낸다. `energy_invalid`(숫자가 아닌 에너지)는 결과를 믿을 수 없으므로 `NUMERICAL_FAILURE`로 올린다. 에너지 출력이 없으면 점검하지 못했다는 메모만 남긴다.
- 확인: 지금 `quality_flags`는 어디에도 저장되지 않는다. 보일 글이 있는 표시(`energy_check.FLAG_NOTES`의 `kinetic_energy_high`·`energy_unchecked`)만 `Evaluation.notes`에 넣는다. 이 표시는 테이프에서만 나오므로 기존 결과의 바이트는 바뀌지 않는다. 요약 플래그가 되는 것은 `kinetic_energy_high`뿐이다(`domain/digest.py` `case_flags`). 결과 요약 플래그 `KINETIC_ENERGY_HIGH:<케이스>`와 6번 탭·리포트의 경고 한 줄 "하중을 너무 빠르게 주어 정적 결과로 보기 어렵습니다 — 속도를 낮추거나 종료 시간을 늘리세요"로 보인다.
- 결과를 읽지 못한 이유는 쉬운 말로만 적고, 출력 번호·파일 이름 같은 말은 프로그램 로그에 남긴다. PKG 시험의 글은 지금 그대로다.
- 해석은 끝났는데 비교할 값을 계산하지 못한 후보(예: 최대 하중이 너무 일찍 나와 초기 강성을 구할 점이 모자람)는 이유를 `Evaluation.notes`와 진행 기록(`METRIC_MISSING` "지표 계산 못 함")에 남긴다(`objectives.unmeasured_reason`). 테이프만이고 PKG 시험의 저장 결과는 그대로다.

### 4.4 목적함수와 합격 기준
`tape_static_v1`은 stiffness·max_load·absorbed_energy 가중치 1씩, `r2_weight` 0.5, `stiffness_fraction` 0.5다. `tape_static_qualification_v1`은 세 지표 오차 10 % 이하이고 나머지는 굽힘 기준과 같다. 둘 다 `resources/profiles/`의 새 JSON이다. 케이스 손실은 평균이므로 DCB와 ENF의 무게가 같다.

## 5. Mock
- `_deck_payload`는 `geometry.tape`가 있을 때만 `"tape"` 키(시편·지그·하중)를 더하고, `_respond`는 `curve_of`로 답한다. 반폭 모델과 같게 하중의 절반을 내고 출력 정의의 배율 2를 거치게 해, Mock 실행도 ×2 경로를 지나게 한다.
- 계산 시간은 한 번에 0.03~0.1 s, 40번 × 시편 2개가 4~9 s다(확인, 1코어). 시험에서는 평가 수를 12 이하로 줄이고, 되찾기 시험 하나만 40번을 돌린다. 데모는 진행 화면이 10초쯤 움직이는 정도라 캐시를 두지 않는다.

## 6. 변수 고르기와 [초기값 추정]

### 6.1 측정한 것(구조용 접착제 수준의 예시 값, 계산기로 만든 데이터, 확인)

| 방법 | 파괴 에너지 | 최대 응력 | 하중 지표 오차 |
| --- | --- | --- | --- |
| 변수 4개 탐색 40~60번, 시작값 20~30 % 어긋남, 씨앗 4개 × 조건 4개 | DCB 0.92~1.04배, ENF 0.74~1.32배 | 0.62~1.54배 | 모두 8.1 % 이하 → 합격 기준 통과 |
| [초기값 추정]만, 잡음 0 % / 1 % | 1.00배 / 1.00배 | 1.00배 / 0.99~1.05배 | 0에 가까움 |
| 추정값에서 시작해 탐색 40번 | 추정값 유지 | 추정값 유지 | 손실 0.002 이하 |

데이터를 같은 계산기로 만들었으므로 실제 측정에서는 추정이 이보다 나쁘다. 단계 27 B2의 완료 기준 "탐색으로 5 %·10 % 되찾음"은 성립하지 않는다. 합격 기준을 통과해도 최대 응력은 50 % 틀릴 수 있다. 완료 기준을 "탐색만: 합격 기준 통과, `coh_g1c` 10 % 안"과 "추정값에서 시작: 파괴 에너지 5 %, 최대 응력 10 % 안"으로 나눈다.

### 6.2 정할 수 있는 변수 알리기
- **기본 체크**: `suggest_keys`는 단계 케이스의 시편 종류를 받아 DCB가 없으면 `coh_t0`·`coh_g1c`를, ENF가 없으면 `coh_s0`·`coh_g2c`를 뺀다. 이 판단은 계산이 필요 없어 바로 나온다.
- **계산 판정**: `application/tape_fit.py`의 `key_notes(case_ids)`가 케이스마다 `identify`를 돌린다(케이스당 0.15~0.65 s). 변수 고르기 창은 바로 열고 `BackgroundTask`로 계산해, 정하기 어려운 변수에 "⚠ ENF로 정하기 어려움: 곡선이 거의 바뀌지 않음"을 붙인다. 계획에 저장된 변수가 없고 사람이 아직 손대지 않은 칸만 체크를 풀고 아래 줄에 몇 개를 풀었는지 적는다. 막지는 않는다.
- [변수 추천]과 에이전트 `fit_advise`는 같은 결과를 `either` 추천의 이유로 쓴다. DOE 결과가 있는 변수는 DOE 근거를 그대로 쓰고, 시도 횟수 한도의 자리는 정할 수 있는 변수부터 채운다. 결과는 확정 해시·재료 값·끝 변위로 캐시한다. "정적 굽힘으로는 …" 문구는 굽힘 시험에서만 지금 글 그대로 쓰고, 테이프에는 `coh_*`의 문구만 쓴다.

### 6.3 [초기값 추정]
- **자리**: 시편 설계 탭 테이프 쪽 재료 표의 [재료 추천] 옆이다. 재료 시작값을 고치는 곳이고 [시편 저장]으로 확정하는 흐름이 이미 있다. 이 시편으로 확정된 케이스에 데이터가 없으면 꺼 두고 이유를 툴팁으로 알린다.
- **동작**: 이 시편의 피팅 케이스마다 `estimate`를 화면 스레드 밖에서 부른다(두 시편 3.4~4.9 s). 창에 계수 | 지금 값 | 추정값 | 정할 수 있음을 보이고, 변위는 하중점에서 잰 값이어야 한다는 줄(계산 결과와 상관없이 늘 보임)과 메모(`notes`)를 아래에 적는다. 케이스가 여럿이면 케이스별 값을 함께 보이고 기하 평균을 제안한다. 케이스별 값이 4배 넘게 다르면 평균의 자동 탐색 범위가 모든 값을 담지 못하므로 정하기 어려운 계수로 본다. [적용]은 체크한 줄만 재료 표에 저장 전 값으로 넣는다.
- **정할 수 있음은 세 단계다**(`StartValue.level`): "예" / "주의 — 변위가 5 % 어긋나면 약 N % 달라짐"(영점 쪽이 크면 "변위 영점이 0.05 mm 어긋나면", 50 % 이상은 "절반 넘게") / "어려움 — 이유". N은 `tape_identify`의 흔들림(stage27 §6)이고 케이스가 여럿이면 평균에 넣은 케이스 가운데 가장 큰 것이다. 계산 곡선이 5 % 넘게 다르거나 처음 기울기가 있을 수 없는 값이면 N 대신 그 이유를 "주의"로 적는다. 틀린 변위로도 곡선은 잘 맞으므로 이 표시가 없으면 0.23배인 강성도 "예"가 된다.
- **처음 체크**(`StartValue.suggested`): "예"는 켜고 "어려움"은 끈다. "주의"는 강도·파괴 에너지만 켠다. 측정한 것(stage27 §6의 사례와 무작위 1100개): 휨 10 %·영점 0.05 mm까지에서 "주의"인 추정값이 참값의 1/2~2배(자동 탐색 범위) 안인 몫은 강도 98 %, 에너지 89 %, 강성 38 %다(문턱을 정한 뒤의 무작위 600개에서는 100 %·88 %·43 %, 처음에 체크되는 에너지만 보면 95 %). 강도와 에너지는 탐색이 바로잡을 수 있지만 강성은 탐색하지 않아 틀린 값을 넣으면 되돌릴 기회가 없으므로, 변위를 하중점에서 쟀는지 확인한 사람이 켠다. "절반 넘게"인 강도·에너지와, 곡선이 맞지 않거나 처음 기울기가 이상한 자료의 값은 모두 끈다.
- 추정한 강성이 지금 재료 값과 2배 넘게 다르면(정하기 어려운 강성은 빼고) 시험한 테이프가 표의 재료와 같은지, 변위에 다른 휨이 섞이지 않았는지 확인하라고 메모에 적는다.
- 평탄 구간 비율은 재료의 값(`coh_fg1`·`coh_fg2`, 비어 있으면 0)을 `estimate(fg=…)`로 넘긴다. 확인: 비율이 0인 재료의 곡선을 기본값 0.3으로 추정하면 최대 응력이 14 % 작게 나와 §6.1의 10 %를 넘는다.
- 강성 계수(`coh_e`·`coh_g`)는 탐색할 수 없는 값이라 추정값이 유일한 보정 길이다. 변위 오차에 가장 약한 값이기도 해서 확인한 사례에서는 늘 "주의"나 "어려움"이다. 확인: 자동 탐색 범위는 시작값의 1/2~2배라 추정값을 적용하면 함께 옮겨진다. 사람이 직접 정한 범위는 바꾸지 않고, 추정값이 그 밖이면 창에서 알린다. 4번 변수 고르기 창에는 단추를 더하지 않고 "시작값은 시편 설계 탭의 [초기값 추정]으로 맞추면 강도를 더 잘 찾습니다" 한 줄만 둔다(재료 표의 열 이름이 수직 강도·전단 강도다).

## 7. 화면 — 테이프 정적 탭

| 자리 | 쓰는 부품 | 새로 만드는 것 |
| --- | --- | --- |
| 틀(단계 표시줄·레시피 줄·하위 탭·[미리보기]·[시험 레시피 확정]·검사 표·3D) | `TestPanelFrame`, `RecipeSteps`, `MeshViewer` | 없음 |
| 방법 고르기·복사·삭제·저장·미리보기·확정·상태 | `method_panel.py`의 메서드 | `ui/pages/method_flow.py` `MethodFlow`로 빼서 3점굽힘과 테이프가 함께 쓴다. 소형충격은 시험기 흐름이 달라 두지 않는다 |
| 라이브러리 단추 | `RecipeLibraryActions` | 없음 |
| 케이스별 하중 | `CaseLoadTable(combo=True)` | 속도 칸 읽기 전용 |
| 대상·확정 현황 | `AppliesTable`, `ComboMatrix`, `ComboLinkState`, `combo_model` | 말을 바꾸는 인자 `noun`("PKG" 기본, 테이프 "시편") |
| 지그·치수 | — | `ui/pages/tape_jig_editor.py` `TapeJigEditor` |
| 변수 도식 / 옆면 그림 | `VariableDiagram`(왼쪽·오른쪽 두 그림) / `set_side_view` 자리 | `ui/tape_jig_diagram.py` `TapeJigDiagram`(왼쪽 DCB, 오른쪽 ENF, 초점이 간 칸의 치수 강조) / `ui/tape_model.py` `draw_side`(판·테이프·블록이나 롤러·균열 끝) |

- 패널은 `ui/pages/tape_panel.py` `TapePanel(RecipeLibraryActions, ComboLinkState, MethodFlow, TestPanelFrame)`이다. 하위 탭은 **지그·치수 | 케이스별 하중 | 대상 시편 | 시편별 확정 현황**이다. 위치 조건이 없으므로 그 탭은 두지 않는다.
- 단계 표시줄은 지금 3점굽힘·소형충격이 쓰는 `COMBO_TITLES`에서 말만 바꾼 "① 시험 조건 → ② 대상 시편 검사 → ③ 시편별 확정"이다. 대상이 프로젝트에 하나도 없거나 시편이 저장되지 않았으면 ②가 시편 설계 탭으로 보낸다(3점굽힘·소형충격도 같다: "PKG 없음"). 오른쪽 미리보기는 시편마다 3D와 옆면을 보인다. 모델 고르기 칸에는 시편 ID가 나온다.
- 폼 열 너비는 `FIELD_WIDTH`와 왼쪽 최소 560 px 안에서 두 열(왼쪽 DCB 지그 + 마찰, 오른쪽 ENF 지그 + 메쉬)로 둔다. 1280×720에서 가로 스크롤이 없어야 하고, 세로는 폼 안에서 스크롤한다. 시험이 크기를 확인한다.
- **시편이 없을 때**: 대상 시편 표의 빈 글 "테이프 시편이 없습니다. 시편 설계 탭에서 DCB나 ENF 시편을 만드세요." 한 줄만 보인다. 한 종류만 있어도 지그 칸은 둘 다 보인다.

- 시험 레시피 고르기 칸에서 대상이 하나도 없는 레시피는 "대상 없음"으로 적는다(세 시험 공통).
- **시험 레시피를 먼저 만들었을 때**(네 시험 공통, `ComboLinkState.aim`): 새 시편·PKG를 처음 저장하면(만들기·복사·가져오기) 대상이 하나도 없는 시험 레시피에 켠다. 처음 켜는 대상은 새 시험 레시피와 같은 규칙(`valid_targets`: 3점굽힘은 적층 PKG만)이다. 대상이 이미 있는 시험 레시피와, 저장돼 있던 시편을 다시 저장할 때는 건드리지 않는다(사람이 끈 것을 되켜지 않게).
- 미리보기 뒤 값을 고쳤는지는 **그 시편 종류가 쓰는 값만** 보고 정한다(`used_jig`, 확정 해시와 같은 규칙). ENF 스팬을 고쳐도 DCB의 미리보기는 그대로다.

**지그 칸**(기본값은 `domain/tape_static.py`, 관계 검사는 `validate_assembly`가 하고 문구도 그대로 쓴다. 입력 범위는 `application/method_fields.py` `METHOD_RULES["tape"].limits` 한 곳에 두고 화면 칸과 `method_patch`가 함께 쓴다)

| 묶음 | 칸(단위 mm) | 기본 | 입력 범위 |
| --- | --- | --- | --- |
| DCB 지그 | 하중 전달(블록·힌지) / 재질(강철·알루미늄) | 블록 / 강철 | 고르기 |
| | 블록 길이 / 블록 높이 / 핀 높이(판 표면에서) | 20 / 12 / 6 | 0.1~500 |
| ENF 지그 | 스팬 / 받침 R / 누름 R / 롤러 길이 | 100 / 5 / 5 / 30 | 0.1~1000 |
| | 시편 민 거리 / 재질(강체·강철·알루미늄) | 0 / 강체 | −500~500 / 고르기 |
| 마찰(ENF) | 롤러 정지 μs / 운동 μd / 감쇠 [s/mm] / 균열면 | 0 / 비움 = μs / 0 / 0 | 0~1, 감쇠 0~1000 |
| 메쉬 크기 | 길이 방향 / 폭 방향 / 판 두께 요소 수 | 1 / 2 / 2 | 0.05~50 / 0.05~50 / 2~8 |

3번 탭은 지금 열 그대로 쓰고, 시험 이름만으로는 DCB·ENF가 구분되지 않으므로 케이스 툴팁에 시편 이름과 종류를 더한다. 4번 케이스 목록의 PKG 자리에는 이미 시편 ID가 나온다. 변수 고르기 창은 테이프 변수에 추정 창과 같은 우리말 이름을 함께 보인다(`tape.coh_t0 · 수직 강도`). 한 계획에 PKG 시험과 테이프 시험을 섞으면 까닭과 나누는 방법을 알리고 저장 검사에서 막는다(`mixed_plan_text`).

6번 탭은 테이프 실행이면 지표 카드 다섯 대신 강성·최대 하중·흡수 에너지 셋을 보인다. DCB와 ENF는 하중 크기가 달라 평균하지 않고, 지표마다 오차가 가장 큰 케이스의 값과 그 이름을 보인다(나머지 케이스는 툴팁). 최적 후보의 해석에 운동 에너지 표시가 있으면 카드 아래 한 줄로 알린다. PKG 실행의 카드와 그래프는 그대로다.

## 8. 라이브러리·템플릿·도움말·CLI
- **라이브러리**: `TapeLibraryKind`(`subject` "시편")가 `TapeMethod`에서 방법 ID·대상·메모·참조를 뺀 값(지그·마찰·메쉬)만 싣는다. 내장 기본 레시피는 `tape_static_std` 하나이고 값은 위 표의 기본값이다. 등록은 대상 시편이 **모두** 확정돼 있어야 된다(`confirm_all`): DCB 확정은 ENF 지그 값을 보지 않으므로(§3.2) 하나만 확정된 것으로는 검사하지 않은 ENF 값이 실릴 수 있다. `VALUE_LABELS["tape"]`에 칸 이름을 넣는다.
- **템플릿** `tape_static`: 시편 `dcb_demo`·`enf_demo`(기본 치수, 재료 이름 공통), 방법 `tape_std` 확정, 케이스 `dcb_1`(끝 변위 10 mm)·`enf_1`(2.5 mm)에 반복 데이터 두 개씩(하중 ±1 %), 단계 하나(변수 4개, 40번, `adaptive_lhs@3`), Mock 프로필이다. 데이터는 `curve_of`로 만들어 `synthetic=True`로 등록한다. 진값은 구조용 접착제 수준의 일반 예시(E 200·T0 5·G1c 0.4, G 80·S0 10·G2c 1.0, 단위 MPa·N/mm)이고 시작값은 T0 4·G1c 0.5·S0 8·G2c 0.8이다. 확인: 이 값이면 두 시편에서 네 변수가 모두 정해지고, 모든 시도가 성립 조건을 지키며, 씨앗 1·2·3·4·5·7에서 40번 탐색이 모두 합격한다. G2c를 1.3에서 시작하면 끝 변위 2.5 mm에서 ENF 균열이 자라지 않아(벌어짐이 분리 변위의 0.75배) "파괴 에너지를 정할 수 없습니다" 경고가 뜬다. 0.8이면 1.36배다. 4번 경고로는 판의 항복 응력 확인 안내가 시편마다 하나씩 남는다(판을 탄성으로 풀어 항복 응력 값이 이 검사에 오지 않는다). 단계가 하나뿐인 계획은 결과 확정을 기다리지 않으므로 흐름은 실행 → 합격 → 승인 → 발행이다.
- `ProjectTemplate.package`는 하나뿐이므로 `packages`, `curves`((케이스, 끝 변위)), `profile`(기본 모두 빈 값)을 더하되 기존 템플릿 세 개의 파일 바이트는 그대로다(`v2_template_bytes.json`). 사용자의 기본 프로필이 무엇이든 이 템플릿은 `mock_test`로 만든다(`profile`, LS-DYNA가 없어도 바로 돌아간다. 2026-12-28부터 4번 탭에서 실제 솔버로 바꿔 실행할 수 있다). 템플릿 설명에 "예시 데이터라 실제 해석에는 측정 데이터로 바꾸세요"를 적는다. **CLI**는 시험 레시피 명령의 `--kind`를 등록된 연결 종류에서 읽고, 실행을 맡기기 전에 화면처럼 하중을 다시 맞춘다(`refresh_auto_end_times`). 속도까지 자동인 테이프 케이스만 맞추므로 PKG 케이스의 저장 값은 그대로다. 새 명령은 없다.
- **도움말**: `features.yaml`에 `TapePanel.*`·`TapeJigEditor.*`·[초기값 추정], `guide.yaml`에 여섯 단계 뒤의 "테이프 시험(DCB·ENF)" 한 절(키 `more`. 하중 전달, 끝 변위, "정하기 어려움"의 뜻)을 더한다. `changelog.yaml`은 시편과 시험이 같은 날짜로 나가므로 테이프 두 줄로 합치고 "시험은 다음 업데이트에서"를 지운다.

## 9. 에이전트 도구

확인: 지금 48개이고, 단계 20의 "40개 이하"는 이미 넘은 목표이며 코드의 강제 상한은 없다.

| 일 | 지금 | 이번 |
| --- | --- | --- |
| 프로젝트 만들기(템플릿), 시편 읽기·고치기, 재료 값 제안, 데이터 등록 | 됨 | 그대로 |
| 미리보기·확정 상태·확정, 라이브러리 목록·불러오기, 계획·실행·결과 확정 | 서비스와 어댑터를 붙이면 됨 | 방법 파일 표(§2)와 `bounds_set`만 고친다 |
| 시험 레시피의 지그 값 읽기·고치기 | **없음**(세 시험 모두) | `method_get`·`method_patch` |
| 하중 케이스 만들기 | **없음**(산포 대표 케이스 파생만) | `case_add` |
| 시편 만들기 | 없음 | 더하지 않는다. 템플릿으로 시작해 `package_patch`로 고치거나 사람이 만든다 |

- **`method_get`(R0)** `{kind, method_id?}`: 방법이 없으면 목록, 있으면 `values[{path, value, unit, label}]`·`applies_to`·`confirmed`·`base_hash`를 준다. 값은 DTO를 펼친 점 경로다(`jig.dcb.block_length_mm`, `chit.tip.diameter_mm`, `conditions.front.span_offset_mm`). 펼치기와 되돌리기는 새 파일 `application/method_fields.py`가 dataclass에서 만들어 세 종류가 같은 코드를 쓴다.
- **`method_patch`(R1)** `{kind, method_id, base_hash, expected_manifest_hash, changes[{path, value(글)}], reconfirm}`: 준 값만 바꾸고 기존 `save_method` 검사를 거친다. 하나라도 틀리면 아무것도 쓰지 않는다. 시험기·ID 계획·시험 종류·대상 목록·라이브러리 참조는 고칠 수 없다. 확정된 대상이 다시 확정해야 하는 상태가 되면 `reconfirm: true`가 없을 때 INVALID_STATE로 멈추고 대상 이름을 알려 준다. 확정은 `combo_confirm`(R2)이 한다.
- **`case_add`(R1)** `{kind, condition_id, package_id, case_id?, role?}`: `links.case_for_condition`으로 **새 ID의 케이스만** 만들고, 확정된 대상이면 바로 잇는다. 대상이 아닌 시편·이미 있는 ID는 거절한다. 되돌리기 쉽고 해석 비용이 없어 R1이면 충분하다. 이 도구가 없으면 라이브러리에서 레시피를 불러와도 사람이 화면에서 케이스를 만들어야 한다.
- `fit_advise`에 테이프 케이스일 때만 `start_values[{key, value, can_fit, suggested, note}]`를 더한다. `suggested`는 창에서 처음부터 체크하는 값과 같고, `note`는 정하기 어려운 이유나 "주의: …"다. 에이전트는 `suggested`인 값만 `material_propose`로 제안하고(사람이 적용), 나머지는 `note`를 알리고 묻는다.
- `TOOLSET_VERSION`은 0.9.0(도구 셋 추가), 도구 수 51, 필수 묶음(core) 24는 그대로다. 스냅숏과 48을 적은 시험(`test_cli`·`test_agent_e2e_a2`·`test_agent_mcp`·`test_agent_tools_r0`·`test_agent_schema_rules`·`test_agent_workspace`·`test_agent_compat`·`test_agent_schema_export`)을 고친다. `fit_advise`의 새 칸은 3번 PR에서 0.10.0으로 올린다.

## 10. PR과 구현 묶음

PR 1·2는 파일이 겹치지 않아 함께 진행한다. 둘 다 혼자 병합돼도 화면에 테이프 시험이 나타나지 않는다. `TAPE_STATIC`을 `BUILTIN_TEST_KINDS`에, `TAPE_LINK`를 `_builtin_links`에 넣는 일은 3-나의 마지막 커밋이고, 그 전의 시험은 등록·해제하는 pytest 고정 장치로 돌린다.

| PR · 묶음 | 파일 | 앞서야 할 것 | 필수 시험과 완료 기준 |
| --- | --- | --- | --- |
| **1 뼈대(숨김)** 1-가 레시피 | 새 `application/tape_recipes.py`·`method_store.py`, `plugins/test_types/tape_static.py`; `rig_recipes.py`, `recipe_links.py`, `recipe_combos.py`, `domain/geometry.py`·`test_kinds.py`(정의만) | 없음 | 저장·확정·다시 확정 사유(ENF 값을 고쳐도 DCB 유지)·고아·삭제, D4의 같은/다른 재료 이름, 소형충격 golden 불변 |
| 1-나 솔버 | 새 `domain/tape_case.py`; `lsdyna/{deck,output}.py`, `mock.py` | §4 시그니처 | 덱 = `tools/tape_static_decks.py` 결과와 같은 바이트, ×2, 성립 안 하는 후보·GPU 거절, 에너지 표시, 기존 덱·Mock payload 불변 |
| 1-다 실행 | `recipe_compiler.py`, `project_service.py`, `pipeline.py`, `evaluations.py`, `verify_run.py`, `virtual_test_service.py`, `fit_advisor.py`, `resources/profiles/**/tape_static*.json` | 1-가, 1-나 | 하중 자동 계산, 검증 묶음 나누기, 흡수 에너지, 예외 글 전달, Mock 피팅 → 합격 → 확정 → 발행(등록 고정 장치로), 기존 계획 해시 불변 |
| **2 공용 부품** 2-가 화면 | 새 `ui/pages/method_flow.py`; `method_panel.py`, `combo_tabs.py`, `case_loads.py`, `test_panel.py`, `ui/combo_model.py`, `recipe_steps.py` | 없음 | 3점굽힘·소형충격 화면 픽셀 불변(앞뒤 갈무리 비교), 기존 UI 시험 |
| 2-나 에이전트 | 새 `application/method_fields.py`; `agent/tools/model.py`, `agent/__init__.py`, 스냅숏·`stage20-agent-tools.md` 표 | 없음 | 굽힘·소형충격 값 왕복, `base_hash` 충돌, `reconfirm`, `case_add` 중복·대상 아님, 스키마 규칙 |
| **3 켜기** 3-가 패널 | 새 `ui/pages/{tape_panel,tape_jig_editor}.py`, `ui/{tape_jig_diagram,tape_model}.py`; `model_page.py` | 1, 2-가 | 만들기→미리보기→확정→케이스, 1280×720, 시편 없음 안내, `_pkg_hint` 글 불변 |
| 3-나 등록·템플릿 | `test_kinds.py`·`recipe_links.py`(등록 줄), `bootstrap.py`, `cli.py`, `project_templates.py`, `recipe_library_kinds.py`, `builtin.yaml`, `ui/recipe_library_model.py`, `project_service.py`(`delete_package`), `agent/tools/{plan,model}.py` | 1, 2-나 | 템플릿 만들기 → 바로 실행, 라이브러리 왕복, `bounds_set`의 `coh_*`, 기존 템플릿 바이트 |
| 3-다 추정·계획 | 새 `application/tape_fit.py`; `ui/fit_keys.py`, `ui/pages/{stage_pick,stage_page,test_data_page,material_table,verify_plan}.py`, `fit_advisor.py`, `agent/tools/knowledge.py`, 결과 표시 | 1 | 판정 이유와 기본 해제(연한 점착제 ENF), 추정 → 적용 → 저장, 화면이 멈추지 않음 |
| 3-라 마무리 | 도움말 yaml 셋, 화면 갈무리, E2E, `docs/decisions.md` | 3-가~다 | 아래 전체 완료 기준 |

3-가·3-나·3-다는 함께 진행할 수 있다. `model_page.py`는 3-가만 고치고, [초기값 추정] 단추는 3-다의 `material_table.py`가 스스로 만든다.

**전체 완료 기준**: ① 템플릿 → Mock 피팅 → 합격 → 결과 확정이 화면과 MCP에서 각각 끝까지 된다. ② §6.1의 두 되찾기 기준을 지킨다. ③ PKG 프로젝트의 저장 파일·계획 해시·덱 golden과 PKG 화면 갈무리가 그대로다. 의도한 차이는 [+ 시험] 메뉴와 4번 시험 고르기의 항목 하나, 빈 프로젝트의 탭 하나다. ④ GPU 프로필 실행이 쉬운 말로 거절된다(가상 데이터의 실제 솔버 실행은 2026-12-28부터 거절 대신 경고). ⑤ `test_ui_terms*`·`test_help_content`·`test_layering`·`test_package_kind_rules` 통과.

## 11. 위험과 가정

- **강도가 틀려도 합격한다**(§6.1). 화면 문구와 추정 단추로 줄이지만 합격 기준 자체로는 못 거른다.
- **소형충격 코드에서 공용 부분을 빼는 일**이 확정 파일 바이트나 확정 순서를 바꿀 수 있다. 1-가의 첫 커밋을 옮기기만 하는 커밋으로 하고 golden을 먼저 돌린다.
- **D4 규칙이 새는 곳**: 계획 PKG가 곧 케이스 형상이라고 믿는 코드가 더 있으면 다른 시편으로 푼다. 1-다의 시험이 두 시편의 하중 곡선이 서로 다른지 확인한다.
- 단계 27 §9의 LS-DYNA 확인 여섯 가지(특히 `secforc` 부호와 IHQ 6 강성)가 아직 끝나지 않았다. 부호가 틀리면 `tape_deck`의 상수만 고친다. 그전까지 실제 솔버 결과는 "확인 전"이다. 가정: DCB 하중은 블록으로 전달하고 변위는 두 하중점이 벌어진 거리다. 측정 하중은 전체 폭 값이다.

**사용자에게 물을 것**

1. DCB 시험기의 하중 전달(블록·힌지)과 변위 측정 위치는? 권장: 블록, 하중점 사이의 벌어짐. 크로스헤드 변위면 처음 기울기가 낮아져 강성과 최대 응력이 함께 틀린다.
2. 확정된 시험 레시피의 지그 값을 에이전트가 고쳐도 되는가? 권장: 된다. 다만 다시 확정할 대상을 먼저 알리고, 부르는 쪽이 `reconfirm`을 켜야 바꾼다. 단계 25는 라이브러리 새 버전 바꾸기를 사람만 하게 했다.
3. 정하기 어려운 최대 응력이 섞인 결과도 확정하게 둘 것인가? 권장: 막지 않고 경고만 한다. 막으면 연한 점착제의 DCB 결과까지 확정하지 못한다.

## 12. 구현 때 `docs/decisions.md`에 쓸 문장(앞에 "단계 27 T2-2: "를 붙인다)
- 테이프 정적은 시험 종류 하나로 하고 DCB·ENF는 시편이 정한다 · 한 단계에서 네 계수를 함께 맞추고 다음 단계가 확정값을 한 번에 받게.
- 한 계획에 판·테이프 재료 이름이 같은 테이프 시편을 여럿 쓸 수 있다 · 계획의 시편은 재료 번호와 카드를 정하는 데만 쓰임.
- 테이프 케이스의 속도와 종료 시간은 데이터의 끝 변위에서 함께 계산한다 · 정적 해석이 되려면 두 값이 팔의 진동 주기에 맞아야 함.
- 재료 표에 [초기값 추정]을 둔다 · 탐색만으로는 하중 지표가 합격해도 최대 응력이 50 %까지 틀림.
- 추정값에 변위 오차 5 %·0.05 mm에 달라지는 정도를 함께 보이고, 7 %를 넘으면 "주의"로 하며 강성은 기본 체크를 끈다 · 장비 휨이 섞인 변위로도 곡선은 잘 맞아 틀린 값을 알아낼 수 없음.
- 에이전트는 시험 레시피의 값을 고치고(`method_patch`) 새 케이스를 만들 수 있다(`case_add`), 확정된 대상이 풀리는 변경은 대상을 알리고 다시 부르게 한다 · 도구만으로 시험 설정을 끝내게.
