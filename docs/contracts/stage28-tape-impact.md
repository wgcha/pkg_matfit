# 단계 28 — 테이프 고속 시험: 듀폰 지그, 두께 방향(T3)

테이프의 고속 물성(모드 I 속도 항)을 소형충격 시험기로 구한다. [단계 26](stage26-tape-cohesive.md)의 `coh_t1`·`coh_g1c_inf`와 [단계 27c](stage27c-tape-tab.md)의 정적 확정값을 이어받아 시편 → 시험 레시피 확정 → 하중·데이터 → 피팅 → 결과 확정이 화면·CLI·에이전트 도구에서 되면 끝이다. 경로는 `src/ap_pkg_matfit/` 기준(커밋 1da15e3)이다. "확인" = 코드나 공개 문헌을 읽은 것, "시험 계산" = 검토용 numpy 스크립트로 계산한 것(저장소에 없음, 실제 해석과 비교하지 않음), "가정" = 아직 확인하지 못한 것.

**사용자 결정(바꾸지 않는다)**
- 소형충격 스테이지에 좌우 직육면체 받침을 고정하고 그 위에 **듀폰 지그 판 하나**를 붙인다. 판 아랫면에 사각 테두리 테이프를 바로 붙이고 거기에 창판이 매달린다. 팁이 판의 구멍을 지나 창판을 때린다(2026-12-24). 이번에는 두께(노멀) 방향만 한다.
- 지그 판의 구멍은 기본이 원형이다. **구멍의 모양(원형·사각)·치수·오프셋을 파라미터로 고른다**(2026-12-24).
- 탭은 시험 목적별이다. 새 탭 "테이프 고속"을 두고 소형충격 탭은 PKG 시험용 그대로 둔다. 시편은 시편 설계 > 테이프 시편의 [듀폰 프레임]을 켠다.
- 저속 시험을 따로 만들지 않는다. 속도를 낮춘 케이스로 대신하고, 그때는 속도 항을 끄고 정적 단계에서 피팅한다.
- 지그 치수 파라미터·화면·MCP 도구·라이브러리(기본 레시피 1개)는 기본 범위다. 화면 단계는 다른 시험과 같다. 필수가 아닌 UI는 넣지 않고 §12에 제안만 적는다.

**고정 제약**: PKG·소형충격·테이프 정적(DCB·ENF)의 저장 파일·해시·덱은 바이트까지, 화면은 픽셀까지 그대로다. 새 필드는 모두 `OMIT_DEFAULT`다. scipy 금지, GPU 프로필은 거절. Python 3.11에서 읽혀야 한다(f-string 안에 바깥과 같은 따옴표·역슬래시 금지). 공개 저장소이므로 치수·재료 값은 모두 예시다.

**이번에 하지 않는 것**: 면내(전단) 방향, 모드 II 속도 값의 피팅, 혼합 모드 식, 장비 응답 보정, 팁을 일정 속도로 미는 시험, 원형 테두리 테이프(테이프는 사각 테두리만), 테이프 시편의 가상검증. 면내용 빈 분기나 자리는 만들지 않는다(더하는 법은 §13).

## 1. 핵심 결정
| # | 결정 | 이유 |
| --- | --- | --- |
| D1 | 시험 종류는 하나 `tape.impact@1`(x축 시간, `rate="dynamic"`). `TAPE_TESTS`에 더한다 | 확인: `TAPE_TESTS`는 "테이프 시편을 받는 시험"의 목록이라 섞기 금지·가상검증 제외·"시편" 문구가 따라온다. 테이프 정적만 뜻하는 곳은 `TAPE_STATIC.test_id`로 좁힌다(§3) |
| D2 | 시편은 `TapeCoupon`을 늘리지 않고 새 DTO `TapeFrame`(테이프 테두리와 창판만), 저장 칸은 `PackageSpec.frame` | `TapeCoupon`의 길이·균열·팔 칸은 프레임에 뜻이 없고, 종류를 더하면 `tape_static`·`tape_mesh`의 모든 갈래가 셋이 된다. `kind="tape"`는 그대로 쓴다 |
| D3 | 시험 레시피는 **소형충격 방식**(시험기 사본·`rig_fixed.k`·ID 계획·`model.k` 지문)을 따르되 DTO·폴더·링크 종류는 새로 둔다 | 시험기가 있어 테이프 정적의 저장 방식으로는 센서와 ID를 고정할 수 없다. `RigRecipe`를 나눠 쓰지 못하는 까닭(확인): `ChitSpec.pcb`가 필수이고, `chit_deck._load_recipe`·`mock._recipe`·v1 변환이 `test_recipes/`를 `RigRecipe`로 읽으며, `case_for_condition`이 링크 종류로 첫 시험을 고른다 |
| D4 | 소형충격과 둘 다 쓰는 계산만 옮긴다(§4). 첫 커밋은 **옮기기만** 한다 | 두 곳이 쓰는 것이 확실하다. 옮기기와 고치기를 섞으면 golden이 깨진 까닭을 알 수 없다 |
| D5 | 속도 항은 `TestKind.rate_by_stage`로 켜고 끈다. 앞 단계 확정값이 없는 피팅 단계 = 끔, 있는 단계 = 켬 | 확인: `recipe_compiler`가 확정값 없는 단계는 static 변수만, 있는 단계는 dynamic 변수만 받는다. 같은 규칙이라 새 칸 없이 "속도를 낮춘 케이스는 정적 단계에서"가 된다 |
| D6 | 후보는 `coh_t1`·`coh_g1c_inf`뿐. 기준 속도 `coh_edot_t`·`coh_edot_g1`과 모드 II 속도 값은 고정 | 시험 계산: 두 속도를 함께 써도 T1과 EDOT_T의 상관이 조합 6개에서 −0.93 ~ −1.00이다. EDOT_G1은 이 속도에서 곡선을 거의 바꾸지 않는다(민감도 0.0004 이하) |
| D7 | 초기값 추정과 "정할 수 있는가" 판정은 간이 계산기로 한다. 추정값은 어림이라고 알린다 | 속도를 정하는 시점이 LS-DYNA와 다를 수 있다(§8.3). 최종 값은 해석으로 피팅한다 |
| D8 | 목적함수·게이트는 새 프로필 `tape_impact_v1`·`tape_impact_qualification_v1` | 확인: 충격용 프로필의 파단 일치는 하중이 절반으로 떨어지면 참이라 0으로 돌아오는 충격 곡선에서는 늘 참이다. 기울기·접촉 시간은 후보에 둔하거나 울림에 흔들린다(§9) |
| D9 | 화면은 `MethodFlow`를 쓰고 소형충격 패널에서 시험기 칸(`RigBox`)만 떼어 낸다 | 시험기 불러오기·역할·센서·부착 설정은 똑같다. 타점·PCB·블록 칸은 여기 쓰지 않는다 |
| D10 | 한 계획의 테이프 시편 조건을 "재료 이름 전부 같음"에서 "**테이프 이름이 같음**" 하나로 바꾼다(PR B) | 재료 값은 이름으로 프로젝트에 하나라 DCB 팔(강철)과 창판(다른 금속)은 이름이 달라야 한다. 지금 규칙(`recipe_links._shared_package`)이면 정적 → 고속 두 단계를 한 계획에 넣지 못하고, 화면에서는 `project:` 확정값을 고를 수 없다. 모드 충돌 검사는 필요 없다: 시편마다 금속 이름 ≠ 테이프 이름을 이미 검사하므로 테이프 이름이 같으면 한 이름이 두 모드가 될 수 없다 |
| D11 | 듀폰 지그 판은 **시험 조건** `DupontSpec.jig_plate`가 갖는다(바깥 치수·두께·구멍·재질·위치). 시편을 붙이는 위치도 시험 조건이다 | 시편이 바뀌어도 그대로 쓰는 지그다. 시험 레시피 라이브러리가 저장하는 "시험기 + 지그 조합"에 그대로 들어간다. 재질이 받침처럼 `ElasticSpec`이라 재료 표에 지그 재료가 섞이지 않는다 |
| D12 | 구멍은 자료형 하나 `Opening`(원형 = 지름, 사각 = 가로·세로, 지그 판 중심에서의 오프셋 a·b) | 모양과 치수가 시험실마다 다르다. 검사·메쉬·계산기·도식이 모양을 이 자료형으로만 안다 |
| D13 | 원형 구멍은 구멍을 감싼 사각 상자 안에서만 전이 격자로 만든다(§6) | 상자 밖 격자가 그대로라 지그 판·테이프·창판의 절점 공유와 `build_stack`을 고치지 않는다 |
| D14 | 판–받침의 강성은 받침까지 넣은 **닫힌 식**(§8.2), 지그 판의 기본 두께는 강철 **5 mm** | 식의 오차가 −29 ~ +23 %이고 한 번에 0.3 ms다. 5 mm면 강성이 그만큼 틀려도 판정이 같다(§8.5) |

## 2. 배치와 형상
정준 좌표 (n, a, b), 스테이지 윗면 n = 0, 팁은 −n으로 움직인다. 치수는 예시(mm)이고 기본값이다.

| 부품 | 어디서 고치나 | 치수 | n 범위 | a 범위 |
| --- | --- | --- | --- | --- |
| 받침 2개(`SupportSpec` 그대로) | 시험 조건 | 높이 15, 폭 10, 길이 60, 안쪽 간격 40 → `span_mm` **50**(중심 간격) | 0 ~ 15 | ±20 ~ ±30 |
| 듀폰 지그 판 | 시험 조건 | 60×60×5, 원형 구멍 지름 25 | 15 ~ 20 | ±12.5 ~ ±30 |
| 테이프 테두리 | 시편 | 바깥 33×33, 폭 2, 두께 0.2 | 14.8 ~ 15 | ±14.5 ~ ±16.5 |
| 창판 | 시편 | 35×35×3 | 11.8 ~ 14.8 | 0 ~ ±17.5 |
| 팁(`TipSpec` 그대로) | 시험 조건 | 지름 20, 길이 20, 평평, 틈 0.01 | 14.81부터 | 0 ~ ±10 |

- 하중 길: 팁 → 창판 윗면 → 테이프(당김 = 모드 I) → 지그 판 → 받침 → 스테이지 → 시험기 센서. 힘 채널은 소형충격과 같은 센서 채널이다(가정: 데이터도 같은 채널).
- 지그 판과 받침은 기본 `tied`, 얹기만 한 배치는 `automatic`이다(`ContactOptions.board`). 가정: 판을 누르는 별도 틀은 없다.
- 재질은 소형충격과 같은 방식이다. 받침·지그 판 = `ElasticSpec`(기본 강철 2.1e5 / 0.3 / 7.85e-9), 팁 = `ImpactorSpec`(기본 강체).
- **위치의 기준은 조립 순서를 따른다**: 받침 = 스테이지 중심, 지그 판 = 받침 중심, 구멍 = 지그 판 중심, 시편(테이프·창판) = 지그 판 중심, 팁 = 시편 중심(소형충격의 "팁 = PKG 중심"과 같다). 앞의 것을 옮기면 뒤의 것이 따라간다. 구멍 둘레의 간격은 구멍 오프셋과 시편 오프셋의 **차이**로 정해지므로, 둘을 똑같이 옮기면 간격이 그대로다.
- 화면에는 소형충격과 같은 "받침 중심 간격"(50)을 보이고, 도식에 안쪽 간격(40)을 함께 적는다. 같은 이름의 값이 두 탭에서 다른 뜻이면 틀리기 쉽다.

## 3. 자료형·저장·해시
```python
# domain/opening.py
class Opening:         shape: Literal["circle", "rect"]; diameter_mm: float | None = None; size_a_mm: float | None = None; size_b_mm: float | None = None
                       offset_a_mm: float = 0.0; offset_b_mm: float = 0.0          # 지그 판 중심에서
# domain/tape_frame.py
class TapeFrame:       tape_a_mm; tape_b_mm; tape_width_mm; tape_thickness_mm       # a·b = 바깥 치수
                       panel_a_mm; panel_b_mm; panel_thickness_mm; tape_material: str; panel_material: str
                       @property area_mm2                                           # 바깥 넓이 − 안쪽 넓이(기본 248 mm²)
# domain/dupont_spec.py
class JigPlateSpec:    size_a_mm; size_b_mm; thickness_mm; opening: Opening; material: ElasticSpec; offset_a_mm=0.0; offset_b_mm=0.0   # 받침 중심에서
class DupontMeshSpec:  metal_size_mm=1.5(지그 판·창판); plate_layers=3; panel_layers=3; tape_width_elements=4; support_size_mm=2.0
                       tip_*(ChitMeshSpec와 같은 이름. 새 방법의 값은 소형충격 새 방법과 같다); max_aspect_ratio=20; min_scaled_jacobian=0.2
                       def tip_spec(self) -> ChitMeshSpec                           # A0의 _tip_block·tip_mesh_plan에 넘긴다
class DupontSpec:      supports: SupportSpec; jig_plate: JigPlateSpec; specimen_offset_a_mm=0.0; specimen_offset_b_mm=0.0   # 지그 판 중심에서
                       tip: TipSpec; contacts: ContactOptions; mesh: DupontMeshSpec  # contacts.board = 받침 ↔ 지그 판
class DupontAssembly:  axis; origin; frame; spec; supports; plate; hole_center; tape_outer; tape_inner; panel; tip: TipPart   # 상자는 정준 (lo, hi). Geometry.dupont
class TapeImpactMethod: method_id; rig: RigConfig; spec: DupontSpec; ids: IdPlan; applies_to; note; library_ref
class TapeImpactRecipe: RigRecipe와 같은 칸에서 chit → spec                        # 덱 작성기와 서비스가 함께 읽으므로 domain에 둔다
```

- `PackageSpec.frame: TapeFrame | None`(`OMIT_DEFAULT`). `kind="tape"`이면 `tape`·`frame` 가운데 **정확히 하나**여야 하고 `_validate_tape`가 검사한다. `__post_init__`이 층 둘을 만들고(아래→위 창판 elastic·테이프 cohesive) 길이·너비는 창판의 가로·세로다. 지그 판은 층이 아니다. `package_geometry_hash`에 frame 갈래를 더한다(지금의 쿠폰 갈래처럼 치수와 재료 이름).
- 예전 프로그램이 새 파일을 열면(확인: `_codec.decode`는 모르는 칸을 버리고 알린다) "테이프 시편의 치수와 재료가 없습니다"로 막힌다. 틀린 형상으로 풀지 않는다.
- 시편↔시험의 짝은 지금처럼 `package_test_issue`만 정한다: `tape.static@1` ↔ `pkg.tape`, `tape.impact@1` ↔ `pkg.frame`. 문구: "듀폰 프레임 시편은 '테이프 고속'에서 씁니다", "이 시험에는 듀폰 프레임 시편을 고르세요".
- `Geometry.dupont`(`OMIT_DEFAULT`), `RunPlan.tape_impact_recipes`(`OMIT_DEFAULT`), 확정 폴더 `tape_impact_recipes/<id>/<hash12>/`. 케이스 열은 `test_recipe_id`·`test_recipe_hash`를 그대로 쓴다.
- 새 링크 `TAPE_IMPACT_LINK`: `kind="tape_impact"`, `noun="시편"`, `builds_model=True`, `by_materials=True`, `recompute_end_time=True`, `auto_velocity=False`, `plan_field="tape_impact_recipes"`.
- **불변식**: 확정 해시는 `RigRecipe`와 같은 항목으로 만든다(시험기 설정·`rig_fixed` 지문·시편 해시·사양·ID). 재료 표의 값은 해시에 넣지 않는다 — 테이프·창판의 값을 고쳐도 다시 확정하지 않는다. 받침·지그 판의 재질은 사양이라 들어간다. 확정 뒤 바꿀 수 있는 것은 하중 셋(`velocity`·`mass`·`end_time`)과 `dt2ms`다. 구멍은 `normalized`한 값으로 해시하므로 원형으로 바꾼 뒤 남은 가로·세로가 해시를 바꾸지 않는다. **다시 확정하는 범위**: 지그 판·받침·팁을 고치면 그 시험 레시피의 모든 시편, 테이프·창판 치수를 고치면 그 시편만이다.

**`TAPE_TESTS`를 읽는 곳(전부 확인)**
- 그대로 둔다(새 시험도 같은 뜻): `geometry.py` 섞기 검사, `plan_builder.py` 212, `verify_service.py` 200, `ui/pages/verify_plan.py` 310, `test_data_page.py` 358·452, `stage_page.py` 250·334·412·729, `model_page.py` 80
- `TAPE_STATIC`으로 좁힌다: `tape_fit.py` 251·264·287·312(DCB·ENF 계산기), `fit_advisor.py` 499·515(고속은 §8.5의 판정), `ui/run_data.py` 402(고속 실행은 충격 지표 카드), `model_page.py` 410 근처의 `coupon.tape.kind`
- `pkg.tape`가 있다고 믿는 곳도 프레임을 받게 고친다. 테이프 재료 이름은 새 함수 `geometry.tape_material_of(pkg)`로 읽는다: `project_service._coupon_card_issue`(점착 재료에 재료카드 금지)와 1141, `publish_service._given_tape_values`(49), `recipe_compiler` 337의 `empty_value_text`, `pipeline.py` 1340의 `geometry.tape is None`, `ui`의 `tape_panel` 108·`combo_tabs` 45·`test_data_page` 352·`stage_page` 590·`model_page` 413·`coupon_editor` 222, `agent/tools/model.py`의 `_tape_row`·`_patched_tape`·`_classified_rekey`.

## 4. 공용으로 뽑는 것과 뽑지 않는 것
| 새 모듈 | 옮기는 것 | 소형충격이 쓰는 방법 |
| --- | --- | --- |
| `domain/rig_blocks.py` | `chit_mesh`의 `_axis`·`_box_block`·`_disk`·`tip_mesh_plan`·`_tip_block`·`_fix_orientation`·`_hex_volumes`·`part_volume`·`resolve_ids`·`_overlaps`. `_tip_block`만 `ChitAssembly` 대신 팁 치수와 팁 메쉬 값을 받는다 | `chit_mesh`가 같은 이름으로 다시 내보낸다. 부르는 코드와 시험은 고치지 않는다 |
| `infrastructure/solvers/lsdyna/rig_deck.py` | `chit_deck`의 `section_plane`·`section_sign`·`_sensor_section`·`_velocity`·`tip_elastic`·`tip_density`·`_contact`·`_part_list`·`_shared`·`_artifact`·`rig_with_dt2ms`·`case_text`·`output_mapping`. `RigRecipe` 대신 시험기 설정·`rig_parts`·충격체·제목을 받는다 | `chit_deck`에 `RigRecipe`를 풀어 넘기는 얇은 함수를 남긴다. 제목 "matfit chit case"는 인자로 그대로 |
| `application/rig_methods.py` | `RigRecipeService`의 `with_rigs`·`current_rig_config`·시험기 사본 갱신·다시 확정 사유·`_fixed_parts`·ID 검사(기반 클래스, `MethodStore`를 이어받음) | `RigRecipeService`가 이어받는다. PCB 관련(`rig_board`)은 거기 남긴다 |

- 뽑지 않는 것: `mock._respond_chit`(식이 다름), 소형충격의 검사 목록 `_checks`(PCB·층·홈 전용), 시험 레시피의 상태 이름(`MethodStore`가 이미 공용). `tape_stack.build_stack`은 이미 공용이라 그대로 쓴다. 옮긴 함수의 인자는 A0가 만든 시그니처를 따른다.
- 새 domain 모듈은 `tape_frame`만 `tape_*`이고, `opening`·`opening_mesh`(도형만 아는 모듈) 말고는 `dupont_*`다. 확인: `test_tape_independence.py`가 모든 `domain/tape_*`에 `chit_`·`rig` import를 금지한다. 목록 `TAPE`에 `tape_frame`을 더하고 import 규칙을 더한다: `opening`·`tape_frame`은 `errors`만, `opening_mesh`는 `opening`·`tape_stack`·`mesh`·`errors`만, `dupont_plate`는 `dupont_spec`·`tape_frame`·`opening`·`errors`만, `dupont_calc`는 `cohesive`·`errors`만, `dupont_identify`는 `dupont_calc`·`cohesive`·`tape_identify`(`ParamSense`와 문턱)·`errors`만, `chit_*`는 `dupont_*`를 import하지 않는다.
- 지키는 시험: `test_legacy_chit_goldens.py`·`test_lsdyna_chit_deck.py`·`test_chit_mesh.py`·`test_rig_recipes.py`를 **고치지 않고** 통과. 옮기기 전에 확정 폴더 전체(적층·가져온 PKG·블록·팁 R)의 파일 지문을 임시 golden으로 떠서 앞뒤를 비교한다.

## 5. 형상·조건 검사
문구는 "무엇이 얼마라서 → 무엇을 고치면 된다" 한 문장이다. 보는 시점은 넷이다. **시편** = 시편을 저장할 때(`validate_frame`), **조건** = 시험 레시피를 저장할 때(`spec_issues`), **조합** = 시편과 조건이 만날 때(`check`, 미리보기·확정). **하중** = 케이스를 실행할 때(`dupont_plan.load_issues`. 계산기가 낸 창판 이동과 최대 접촉력은 인자로 받아 계산기를 import하지 않는다).

구멍 검사는 `opening`의 두 함수로만 한다. d = (상대의 중심) − (구멍 중심), 원형 반지름 R, 사각 반폭 A·B일 때
- `circle_gap`(원 r이 구멍을 지날 때 가장 좁은 틈) = 원형 `R − |d| − r`, 사각 `min(A − |da|, B − |db|) − r`
- `edge_gap`(구멍 가장자리에서 둘러싼 사각 HA·HB까지) = 원형 `min(HA − |da|, HB − |db|) − R`, 사각 `min(HA − |da| − A, HB − |db| − B)`

오프셋은 모두 지그 판 중심 기준으로 바꿔 넣는다. 테이프 안쪽을 볼 때 d = 시편 오프셋 − 구멍 오프셋, 팁을 볼 때 d = 시편 오프셋 + 팁 오프셋 − 구멍 오프셋, 판 바깥을 볼 때 d = −구멍 오프셋이다. 기본 치수의 원형 구멍이면 구멍과 시편의 어긋남은 한 축에 1.5 mm까지 된다(2.0 − 0.5). "기본값" 칸의 값은 시험에 고정한다.

| 검사 | 시점 | 기준 | 기본값 | 수준 | 문구 방향 |
| --- | --- | --- | --- | --- | --- |
| 치수·재질·마찰의 범위 | 시편·조건 | §10의 범위, 유한한 값, 고른 모양의 구멍 치수가 있음. 받침·팁·마찰은 소형충격과 같은 규칙 | — | 오류 | 칸 이름과 범위 |
| 테두리와 창판 | 시편 | 폭 × 2 < 바깥 치수, 폭 ≥ 두께, 창판 − 테이프 바깥 ≥ 0, 테이프 이름 ≠ 창판 이름 | 여유 1.0 | 오류 | "테두리 모양이 되지 않습니다", "테이프가 창판 밖으로 나갑니다", "테이프와 창판의 재료 이름이 같습니다" |
| 구멍 둘레 폭 | 조건 | `edge_gap`(지그 판 바깥) ≥ 4.0(근거 §6) | 17.5 | 오류 | "지그 판의 구멍 둘레가 너무 얇습니다" |
| 받침에 걸침 | 조건 | 지그 판이 양쪽 받침과 a·b 방향으로 ≥ 1 mm 겹침. 바깥으로 넘으면 안내만 | 10 | 오류 | "지그 판(반폭 30 mm)이 받침(안쪽 30 mm)에 닿지 않습니다. 받침 중심 간격을 줄이거나 판을 키우세요" |
| 팁이 구멍을 통과 | 조건 | `circle_gap`(팁) > 0 | 2.5 | 오류 | "팁이 구멍 가장자리에 걸립니다. 팁 지름이나 위치를 줄이세요". 0.5 mm 미만은 경고 |
| 구멍이 테이프 안쪽 안 | 조합 | `edge_gap`(테이프 안쪽) ≥ 0.5. 사각 구멍은 0(같은 선)도 된다 | 2.0 | 오류 | "구멍(지름 28.6)이 테이프 안쪽 변에 0.2 mm까지 다가갑니다. 0.5 mm 이상 떨어지게 지름이나 위치를 고치세요". 음수면 "테이프가 구멍에 걸쳐 판에 다 붙지 않습니다". 원형이고 1.0 미만이면 경고("구멍 둘레 요소가 모서리 쪽에서 약 8 mm로 길어집니다") |
| 테이프가 지그 판 안 | 조합 | 판 반폭 − \|시편 오프셋\| − 테이프 반폭 ≥ 0 | 13.5 | 오류 | "테이프가 지그 판 밖으로 나갑니다" |
| 창판이 받침 사이에 들어감 | 조합 | 받침 안쪽 − \|판 오프셋 + 시편 오프셋\| − 창판 반폭 > 0(a 방향) | 2.5 | 오류 | "창판(35 mm)이 받침 사이(34 mm)보다 넓습니다. 받침 간격을 늘리거나 창판을 줄이세요" |
| 떨어질 여유 | 조합 | 받침 높이 − 테이프 두께 − 창판 두께 > 0 | 11.8 | 오류 | "창판이 스테이지에 닿은 채 시작합니다. 받침을 높이세요" |
| 메쉬 크기 | 조합 | 요소 수 어림 ≤ `MAX_ELEMENTS`(100만) | — | 오류 | 소형충격 `_check_size`와 같은 방식: 가장 많은 부품과 그 크기 칸을 이름으로 말한다 |
| 끝 시간 안의 이동 | 하중 | 계산기의 창판 이동 < 여유 | — | 경고 | "끝 시간 전에 창판이 스테이지까지 떨어집니다(어림 13 mm, 여유 11.8 mm). 끝 시간을 줄이세요" |
| 충격 에너지 | 하중 | ½mv² ≥ 1.5 × G·면적(G = 그 단계의 G1C 또는 G1C_INF) | — | **경고** | "충격 에너지(17.5 mJ)가 테이프를 다 떼는 데 드는 에너지(198 mJ)보다 작아 떨어지지 않을 수 있습니다. 떨어지지 않은 시험도 쓸 수 있지만 고속 파괴에너지는 정하기 어렵습니다" |
| 창판 항복 | 하중 | 창판 재료에 `sigma_y`가 있을 때만 어림 응력 `3F/(2πt²)·((1+ν)·ln(2a/(π·r)) + 0.435)`(네 변을 받친 정사각 판, F = 팁 접촉력, r = 팁 반지름, 가정: 교과서 식)와 비교 | — | 경고 | "창판이 항복할 수 있습니다. 창판은 탄성으로 계산합니다". 지그 판은 항복 값이 없는 탄성 재질이라 보지 않는다 |

메쉬를 만든 뒤에는 소형충격과 같은 품질 검사(뒤집힘·자코비안·종횡비·부피·초기 겹침·ID 겹침)를 `CheckResult`로 남긴다. cohesive 요소는 종횡비 검사에서 뺀다(두께 0.2가 정상).

## 6. 메쉬
- 전체 모델(대칭 없음). 팁·구멍의 오프셋과 시험기가 대칭이 아니기 때문이다.
- `build_stack` 하나로 **창판 → 테이프 → 지그 판**을 쌓는다. 지그 판이 시편 재료가 아니어도 같은 메쉬에 쌓는 까닭은 테이프 위아래의 절점을 지그 판·창판과 나눠 써야 하기 때문이다. 격자선은 지그 판 바깥·창판 바깥·테이프 바깥과 안쪽에 놓고, 사각 구멍이면 구멍 가장자리를 더한다. 그 사이는 `metal_size_mm` 이하로 나눈다. 테이프는 두께 방향 1요소다. 사각 구멍은 지그 판 층에서 칸을 뺀다.
- 받침의 안쪽 모서리는 다른 격자선과 0.5 mm 넘게 떨어질 때만 격자선으로 더한다. 받침은 따로 만든 메쉬이고 접촉으로 이으므로 선이 맞지 않아도 된다. 가까운 선을 억지로 넣으면 얇은 요소가 시간 간격을 줄인다.
- **원형 구멍**(`domain/opening_mesh.py`):
  1. 상자 = 원을 감싸는 사각. 변은 원에서 `max(요소 크기, 0.15·R)`만큼 떼고, 한계 선(테이프 안쪽 변)까지 남는 폭이 요소 하나보다 좁으면 한계 선으로, 요소 하나 안에 다른 격자선이 있으면 그 선으로 옮긴다.
  2. 지그 판 층은 상자 **안**의 칸을 빼고 직교 격자로 쌓는다. 창판과 테이프는 그대로 쌓는다(한계 선보다 안쪽에 잡힌 상자 변은 세 층이 함께 쓰는 격자선에 더해질 뿐이다).
  3. 상자 둘레의 격자점마다 구멍 중심으로 그은 **반직선**이 원과 만나는 점을 잇고 그 사이를 m층으로 고르게 나눈다. 둘레 절점은 `StackMesh.grids`의 번호를 그대로 쓴다. `m = min(⌈(가장 좁은 폭 + 꼭짓점까지의 폭) / (2·요소 크기)⌉, ⌊가장 좁은 폭 / 0.5⌋)`, 1 이상. 두께 방향 층은 판과 같다.
  4. 고리의 밑면·윗면을 함께 돌려줘 접촉 세트(§7)에 넣는다.
- **구멍과 테이프 안쪽 변의 간격**(시험 계산: 원형 구멍 반지름 3 ~ 24.5·테이프 안쪽 반폭 6 ~ 25·오프셋을 섞은 조합 300개씩, 자코비안 최소 / 종횡비 최대): 2 mm 이상 0.61 / 5.7, 1 ~ 2 mm 0.61 / 10.7은 정상. **0.5 ~ 1 mm** 0.57 / 18.7은 경고(고리가 1층, 가장 긴 변 12 mm). **0.5 mm 미만** 0.50 / 22는 오류. 자코비안(하한 0.2)은 닿기 직전까지 괜찮고, 막는 까닭은 종횡비(한도 20)와 시간 간격이다: 가장 짧은 변이 0.5 mm까지는 0.4 mm 안팎이지만 그 아래로는 간격과 같아진다. 고리가 1층이어도 판의 휨 강성은 0.3 % 안에서 같다. 원 넓이는 변 80개로 0.12 % 작다. 상자 변 안에서 **각을 고르게** 나누는 방식은 오프셋이 크면 요소가 뒤집혀(−0.03) 쓰지 않는다. 구멍 둘레 폭이 4 mm보다 좁으면 바깥쪽 요소의 종횡비가 51까지 나와 4 mm를 하한으로 둔다.
- 기본 배치(시험 계산, 원·사각 × 구멍·시편·지그 판 오프셋 24가지): 자코비안 ≥ 0.66, 종횡비 ≤ 12.0, 가장 짧은 변 0.5 mm, 부피와 테이프 넓이 오차 1e-13 이하, 테이프 위아래 절점은 모두 지그 판·창판과 같은 번호. 기본 요소 수(원형 구멍 / 사각 25×25): 창판 2,700 / 2,883, 테이프 384 / 400, 지그 판 6,672 / 6,336, 받침 2,400, 팁 11,264. 합계 약 2.3만(시험기 제외). 구현 뒤 정확한 수를 시험에 고정한다.
- **테이프 폭 방향 4요소 이상**(기본 4 = 0.5 mm). 근거: 파괴 진행대 길이 `(E·G/T²)^¼·h^¾`(E·h = 금속 판, 단계 27의 어림)는 연한 점착제(T 0.5, G 1.0)에서 약 52 mm, 구조용 예(T 8, G 0.8)에서 약 12 mm로 폭 2 mm보다 훨씬 크다. 띠 전체가 거의 함께 벌어지므로 필요한 것은 진행대 해상도가 아니라 폭 방향의 휨 기울기다. 규칙은 `요소 ≤ min(폭/4, 진행대/4)`이고 어기면 늘릴 요소 수를 알린다.
- 지그 판·창판은 두께 3요소, ELFORM 1 + 아워글래스 IHQ 6·QM 1.0(요소 하나로도 탄성 굽힘을 맞추려고 고른 단계 27의 설정. 실제 해석 확인은 단계 27 §9 ①에서 아직 남아 있다). 받침은 2 mm, 팁은 소형충격의 팁 메쉬 그대로다.
- 시간 간격: 테이프 `t·√(ρ/E)`는 예시 값에서 4.5e-7 s, 금속은 0.5 mm 요소에서 약 7.5e-8 s라 **금속이 정한다**. 뻣뻣한 테이프(두께 0.05, E 2000)는 테이프가 정할 수 있으므로 `dupont_plan.estimate_steps`가 `tape_plan`의 식으로 둘을 견준다. 1.0e-3 s에 약 1.4만 스텝. TSSFAC·DT2MS는 시험기 덱의 값을 쓴다(소형충격과 같다). 질량 스케일링을 켜면 얇은 테이프 요소에 질량이 붙지 않는지 `tape_plan.MASS_LIMIT`(5 %)로 경고한다.

## 7. 덱과 확인 도구
파일은 소형충격과 같게 나눈다. 앞의 둘은 확정할 때 만들어 지문을 고정하고, 뒤의 둘은 계산마다 만든다.

| 파일 | 내용 |
| --- | --- |
| `rig_fixed.k` | 시험기(`write_fixed` 그대로) |
| `model.k` | 받침·지그 판·시편·팁의 절점·요소·파트·단면(솔리드 1, cohesive 19)·아워글래스, 세그먼트 세트, 접촉, 센서 단면, **받침과 지그 판의 `*MAT_ELASTIC`**(시험 조건 값이라 확정본에 고정된다) |
| `case.k` | 종료 시간, 출력 간격, 팁 재료(밀도 = 질량/부피), 초기 속도, 이력 절점 |
| `material.k` | **테이프·창판 카드**(피팅과 재료 표의 값). 테이프는 `*MAT_240`이고 속도 항은 재료 상태의 rate가 "dynamic"일 때만 켜진다(`_cohesive_fields(rated)`, 이미 있음) |

| 접촉 | 두 면 | 종류 | 이유 |
| --- | --- | --- | --- |
| k0 `matfit_support_mount` | 받침 밑면 ↔ 스테이지 | TIED | 소형충격 `matfit_fixture_mount`와 같다 |
| k1 `matfit_plate_support` | 지그 판 밑면의 받침 자리 ↔ 받침 윗면 | TIED 또는 AUTOMATIC | `ContactOptions.board` |
| k2 `matfit_tip_target` | 팁 앞면 ↔ 창판 윗면 | AUTOMATIC | 지그 판과의 접촉은 넣지 않는다. 팁이 구멍 안에 있는 것을 §5가 보장한다 |
| k3 `matfit_panel_plate` | 창판 윗면 ↔ 지그 판 밑면 | AUTOMATIC | 테이프 요소가 지워진 뒤 튀어 오른 창판이 판을 뚫지 않게 한다. 테이프 두께만큼 떨어져 시작하므로 처음에는 힘이 없다 |

창판 ↔ 스테이지·받침 접촉은 넣지 않는다. 이동 경고(§5)와 형상 검사가 막고, 시험에서 창판이 떨어져 치는 두 번째 봉우리는 데이터에서 잘라 낸다(`data_note`).

- **번호 규칙**: 접촉 `ids.contact + k`, 파트 = 받침 왼쪽·오른쪽·지그 판·창판·테이프·팁(+0 ~ +5), 절점·요소도 이 순서, 시험 조건 재료 `mid + 100 +` 받침 0·1, 지그 판 2, 팁 3(`chit_deck._Parts`와 같은 규칙). 시편 재료 둘의 번호는 `card_context`가 준다. 번호 예약(`id_counts`)은 쓰는 만큼만 센다.
- 출력: 소형충격과 같은 `secforc` 센서 단면·`nodout` 팁 이력·`rcforc`·`glstat`. 창판과 지그 판의 테이프 옆 절점 4쌍을 같은 이력 세트에 더해 벌어짐과 파단을 확인 도구가 읽는다. 프로그램의 결과 읽기는 팁 절점만 쓰므로 `output.py`는 고치지 않는다.
- 초기 속도는 `*INITIAL_VELOCITY_*`(강체·탄성 팁, 소형충격 코드 그대로). 기본 하중(예시, 무게는 사용자 결정 2026-12-24): 속도 2000 mm/s, 질량 5.0e-5 t(50 g), 종료 1.0e-3 s → 100 mJ. **기본 예 테이프**(템플릿·확인 덱·도움말이 함께 쓰는 예시값) = E 200·T0 3·T1 0.3·G1C 0.15·G1C_INF 0.25·기준 속도 둘 다 2 /s, 두께 0.2. 계산기로 1 m/s 유지, 2 m/s 이상에서 떨어진다. 종료 시간 자동 계산은 `end_time_by_duration`을 그대로 쓴다.
- 새 키워드는 없다. 모두 `chit_deck`·`tape_deck`·`material_cards`에 있는 카드다. **확인하지 못한 칸·동작**: ① `secforc` 부호(단계 27 §9와 같음) ② TIED가 솔리드 윗면끼리 0.0 mm 틈에서 모두 붙는지(k1) ③ `*MAT_240`이 속도를 정하는 시점(§8.3)과 `G1C_INF < G1C` 허용 여부 ④ 지워진 cohesive 요소의 에너지가 `glstat` 내부 에너지에 남는지 ⑤ 아주 얇은 cohesive 요소와 AUTOMATIC 접촉(k3)이 처음부터 겹침으로 보지 않는지.

**확인 덱** `tools/tape_impact_decks.py deck|compare`(`tools/tape_static_decks.py`와 같은 틀: `check.json`, 종료 코드 0·1·2, 프로그램의 `OutputMapping`으로 읽음). 덱은 넷: 기본 예 테이프로 ① 떨어지는 조건(4 m/s·50 g) ② 떨어지지 않는 조건(1 m/s·50 g) ③ ①에서 속도 항을 끈 것 ④ ①에서 구멍만 사각 25×25로 바꾼 것(고리 요소의 영향, §14 #8).

| 비교 | 기준 |
| --- | --- |
| 센서 힘의 부호 | 주 충격 동안 + |
| 충격량 | 센서 ∫F dt = 팁·창판·지그 판 운동량 변화(팁 이력과 이력 절점 속도로 계산), 차이 5 % 이하 |
| 파단 여부 | 이력 절점의 마지막 벌어짐 > 파단 벌어짐 ↔ 계산기의 판정과 같음 |
| 파괴 에너지 | 떨어진 덱에서 팁이 잃은 에너지 ≥ G·면적 |
| 속도 항 | 켠 덱의 최대 하중 > 끈 덱의 최대 하중 |
| 최대 하중, 지그 판 강성 | 계산기의 값과 나란히 **보이기만** 한다(최대 하중은 30 % 넘게 다르면 표시). 강성 = 센서 힘 ÷ 테이프 옆 지그 판 절점의 처짐(하중이 가장 클 때). 계산기는 어림이라 합격 기준이 아니다 |
| 에너지 | 전체 에너지 변화 5 % 이하, 아워글래스 5 % 이하(`energies.py`) |

## 8. 간이 계산기와 추정
### 8.1 모델
`domain/dupont_calc.py`. 질점 넷: 팁 m / 창판 가운데(창판 질량의 40 %) / 창판 가장자리(60 %) / 지그 판(§8.2의 유효 질량).

| 사이 | 요소 |
| --- | --- |
| 팁–창판 가운데 | 한쪽 접촉 스프링 `2·E*·팁 반지름`(당기면 0) |
| 가운데–가장자리 | 창판 휨 `D/(0.0116·a²)`, a = 마주 보는 테이프 띠의 중심 간격(네 변을 받친 정사각 판). 직사각이면 짧은 변 |
| 가장자리–지그 판 | 테이프: 넓이 × `ModeLaw`(모드 I). 되돌릴 수 없는 벌어짐, 눌림은 강성 K |
| 지그 판–땅 | `dupont_plate.plate_spring`의 강성(판 휨·받침 휨·받침 압축을 모두 담았으므로 따로 더하지 않는다) |

감쇠비 0.05: 휨 스프링 둘에 `c = 2·0.05·√(k·m)`(m = 창판 가운데 질량, 지그 판 유효 질량). 센서 힘 = 지그 판–땅 힘. 테이프 넷이 고르게 벌어진다고 보므로 팁이나 시편이 가운데서 벗어나면 정확하지 않다(오프셋이 있으면 알린다). 쓰임은 Mock 응답·초기값·판정·조건 어림뿐이다.

### 8.2 지그 판의 강성과 유효 질량
`domain/dupont_plate.py`. 받침 안쪽 모서리 사이(길이 L)의 넓은 보로 보고 a 방향 400칸에서 적분한다. s = 왼쪽 모서리에서의 거리, 하중의 합 = 1.
- **하중**: 테이프 자리. a 방향으로 세로 띠 둘(각각 b 길이 `tape_b`, 폭 w)과 가로 띠 둘(합쳐 b 길이 2w)로 나눈다. 테이프의 절반이 받침 바로 옆에 걸리는 것을 이 분포가 담는다.
- **폭**: 한쪽(시편 중심의 왼쪽·오른쪽)마다 유효 폭 `b_e` = 테이프 b 범위를 그쪽 세로 띠 중심에서 받침 모서리까지의 거리만큼 양쪽으로 넓히고(45° 퍼짐) 판의 b 범위로 자른 것. `b(s) = b_e − 그 자리의 구멍 현`. `EI = E/(1−ν²)·b·t³/12`, `GA = 5/6·G·b·t`.
- **뿌리**: 판이 받침 모서리에서 도는 유연도 `5.3·(1−ν²)/(E·t²·b_e)`(반무한체에 붙은 보의 뿌리 회전 계수로 알려진 값. 0 ~ 12를 훑어 5.3 ~ 7에서 오차 범위가 가장 좁았다. 가정: 문헌을 직접 확인하지 않음).
- **받침**: 위 끝이 옆으로 밀리지 않는 기둥. 회전 유연도 `h(1+φ)/((4+φ)·E_s·I_s)`가 모멘트 `M + R·폭/2`를 받고, 압축 유연도 `h/(E_s·b_s·폭)`가 반력 R을 받는다. `φ = 2.4(1+ν_s)(폭/h)²`, `I_s = b_s·폭³/12`, `b_s = min(받침 길이, b_e)`.
- **풀이**: 미지수 = 왼쪽 뿌리 모멘트 M0와 반력 R0. `M(s) = −M0 + R0·s − ∬q`, `V(s) = R0 − ∫q`, 오른쪽은 평형으로 정한다. 유연도 `C = ∫M²/EI + ∫V²/GA + 뿌리·받침 항(유연도 × 힘²)`을 가장 작게 하는 2×2 선형식을 푼다. 얹기(`automatic`)는 두 뿌리 모멘트를 0으로 두고 뿌리 항을 뺀다. **강성 = 1/C, 유효 질량 = ρt∫b·w²ds / C²**(w = 처짐 곡선). 하중으로 가중 평균한 처짐이 C와 같은지가 검산이다(시험 계산 1e-14).

기준값은 지그 판과 받침을 함께 푼 3차원 육면체 유한요소(시험 계산, 1/4 모델)다. 판 유한요소에서 받침 모서리를 완전히 고정하면 3차원보다 1.1 ~ 3.0배 뻣뻣해 기준이 되지 못한다(받침이 함께 휜다). 두께 2·3·4·6·8, 구멍 원·사각, 크기 15·20·25·28, 간격 40·50·60, 지그 판 알루미늄·강철의 240조건(강철 받침 15×10)에서 식 ÷ 3차원은 **강성 0.71 ~ 1.23**(중앙 0.97. 간격 40에서 0.71 ~ 0.95, 50에서 0.86 ~ 1.10, 60에서 0.99 ~ 1.23), **유효 질량 0.74 ~ 1.49**(중앙 1.06. 큰 쪽은 간격 60)다. 하중이 가운데 한 줄에 걸린다고 보는 `192·E·I/L³`은 0.16 ~ 0.88이라 쓰지 않는다. ±30 % 안이므로 작은 유한요소는 넣지 않는다. 범위 밖 확인: 판 세로 40·100, 간격 36·80, 테이프 25·45, 받침 높이 8·30·폭 20, 알루미늄 받침에서 0.74 ~ 1.13. **받침 폭 5 mm에 강철 6 mm이면 0.64**로 벗어난다. 오프셋이 있을 때와 얹기는 판 유한요소와만 비교했다(오프셋 14 % 안, 얹기 0.67 ~ 1.22배).

| 기본 배치(원형 25, 간격 40) | 강철 3 mm | **강철 5 mm** | 강철 6 mm | 알루미늄 3 mm | 알루미늄 6 mm |
| --- | --- | --- | --- | --- | --- |
| 3차원 기준값(kN/mm, g) | 222, 48 | 625, 73 | 851, 85 | 86, 17 | 368, 30 |
| **닫힌 식**(kN/mm, g) | 180.7, 39.1 | **498.3, 57.8** | 658.7, 66.4 | 66.7, 13.9 | 304.1, 24.4 |

강철 5 mm에서 다른 배치의 식 값: 사각 25×25 484.6·49.8(3차원 571·62), 간격 60 149.6·86.6, 시편 (1, 1)·구멍 (1, −0.5) 499.3·58.5, 얹기 121.5·57.2.

### 8.3 속도 항
- 확인: `*MAT_240`의 바탕 논문은 변형률 속도를 벌어지는 속도 ÷ 두께로 정의하고 **항복이 시작될 때의 값으로 굳힌다**([Marzi 외 2009](https://www.dynalook.com/conferences/european-conf-2009/B-VI-02.pdf), 식 5). 지금 LS-DYNA가 같은지는 확인하지 못했다.
- 계산기는 "당기기 시작한 때부터 항복까지의 **평균** 벌어짐 속도 ÷ 두께"를 쓴다. 시험 계산에서 항복 순간의 값을 그대로 쓰면 판의 울림 때문에 5 /s가 나와 강도가 5.5 MPa, 평균이면 840 /s라 8.0 MPa가 됐다. 값을 조금만 바꿔도 뛰므로 기울기를 구할 수 없다.
- 속도는 팁 속도 ÷ 두께(2e4 /s)가 아니다. 뻣뻣한 테이프는 항복 벌어짐이 작아 300 ~ 2900 /s, 연한 테이프는 약 2e4 /s다. 화면에는 계산기가 낸 값을 보인다. 이 차이가 T1 추정값의 치우침(속도가 e배 틀리면 T1만큼)이 된다.

### 8.4 적분
속도 Verlet. `Δt = min(0.1 × 2/ω_max, δf/(30·v))`, ω_max = 테이프 초기 강성·접촉이 모두 붙은 선형계의 고유값(numpy `eigvalsh`). 스텝 상한 2e5를 넘으면 NUMERICAL_FAILURE. 시험 계산: 0.6 ms에 약 2,000스텝, 한 번 5 ~ 20 ms. Δt를 반으로 줄이면 최대 하중이 0.1 % 안에서 같다.

| 검산 시험 | 허용 |
| --- | --- |
| 에너지: 처음 운동에너지 = 남은 운동 + 스프링 + 감쇠 + 테이프가 쓴 일 | 0.5 %(시험 계산 0.1 ~ 0.3 %) |
| 운동량: 센서 ∫F dt = 네 질점의 운동량 변화 | 0.5 %(시험 계산 0.15 %) |
| 떨어진 뒤 테이프가 쓴 일 = G·넓이 | 0.5 % |
| 속도 항 끔: 벌어짐–응력 기록 = `ModeLaw.traction`(정적 식), 속도 항 켬: 굳은 속도의 `strength_at`·`energy_at` | 1e-9 |
| 기준 속도 이하이면 끈 결과와 같음 · Δt 반으로 | 1e-9 · 0.5 % |
| 감쇠 0, 지그 판·창판 질량을 아주 작게, 테이프를 아주 뻣뻣하게: 최대 하중 = `v·√(k·m)`(반사인, k = 스프링들의 직렬) | 2 % |

### 8.5 판정과 추정
`domain/dupont_identify.py`: 후보의 로그 값을 5 % 바꿔 곡선이 달라지는 양(최대 하중 기준 rms, 로그 변화 1마다)과 후보끼리의 상관을 본다. 문턱은 테이프 정적과 같고(rms 0.01, 상관 0.9), 민감도가 문턱 아래인 값은 상관을 보지 않는다. 하나를 더한다: **떨어지지 않았고 벌어짐이 파단 벌어짐의 10 %에 못 미치면 `coh_g1c_inf`는 어려움**이다. 민감도만으로는 가리지 못한다 — 2.5 m/s의 민감도는 판 강성을 0.75 ~ 1.4배로 바꾸면 0.010 ~ 0.057로 문턱을 넘나든다. 측정 곡선이 있으면 두 값을 감쇠 최소제곱으로 맞추고(시작점 정렬 뒤 비교, 시작값은 참값의 아래쪽과 위쪽 둘을 써서 오차가 작은 쪽) 맞춤 오차가 5 %를 넘으면 "참고용"이다. 표시는 `StartValue.level`의 **예/주의/어려움**이고 §5의 에너지 경고가 있으면 G1C_INF는 "주의"다. 고속 추정값은 §8.3의 치우침 때문에 "예"여도 "어림값" 설명이 붙는다.

시험 계산으로 본 예(기본 배치의 강철 지그 판, 팁 50 g, 창판 알루미늄 35×35×3, 0.6 ms, 구조용 예 = E 200·T0 5·T1 0.5·G 0.4→0.8, 연한 예 = E 1·T0 0.5·T1 0.1·G 1→2, 기준 속도 2 /s). 칸이 셋이면 지그 판 3 / **5** / 6 mm:

| 조건 | 결과 | 센서 / 테이프 최대(kN) | T1 민감도 | G1C_INF 민감도 | 상관 | 판정 |
| --- | --- | --- | --- | --- | --- | --- |
| 구조용, 4 m/s | 96 / 97 / 97 µs에 떨어짐, 테이프 속도 960 / 2,080 / 2,120 /s | 2.97 / 3.13 / 3.23, 테이프 2.1 | 0.21 / 0.15 / 0.15 | 0.33 / 0.33 / 0.31 | 0.48 / 0.07 / −0.09 | 예 |
| 구조용, 2.5 m/s | 안 떨어짐, 벌어짐 7 / 6 / 6 %, 약 860 /s | 2.35 / 2.27 / 2.31, 테이프 2.0 | 0.22 / 0.23 / 0.27 | 0.03 / 0.01 / 0.02 | — | T1 예, G1C_INF 어려움 |
| 구조용, 1 m/s | 항복 전 | 0.95 / 0.93 / 0.94, 테이프 1.05 | 0.00 | 0.00 | — | 둘 다 어려움 |
| 연한, 4 m/s | 0.6 ms까지 안 떨어짐, 벌어짐 44 %, 약 20,600 /s | 0.51 / 0.44 / 0.43, 테이프 0.35 | 0.37 / 0.41 / 0.43 | 0.19 / 0.22 / 0.23 | 0.55 / 0.58 / 0.58 | T1 예, G1C_INF 주의(에너지) |

- **기본 두께 = 강철 5 mm.** 3 mm도 두 값이 나뉘지만 여유가 작다: 받침 간격이 60이면 3 mm는 경계(상관 −0.90), 5 mm는 예(0.83)다. 5 mm는 강성을 0.75 ~ 1.4배로 흔들어도 상관이 −0.25 ~ 0.32라 §8.2의 오차가 판정을 바꾸지 않는다. 3.1 kN에서 판의 굽힘 응력은 어림 53 MPa(3 mm는 156 MPa)다.
- 나뉘지 않는 쪽의 예: 알루미늄 2 mm(강성 23 kN/mm)는 상관 0.90, 떨어진 시각 134 µs. 상관이 문턱을 넘으면 안내는 "속도를 바꾸세요"가 아니라 "**지그 판을 두껍게 하거나 받침 간격을 줄이세요**"다.
- 되찾기(강철 5 mm, 센서 곡선에 최대 하중의 1 % 잡음): 구조용 4 m/s에서 T1 0.99 ~ 1.11배·G1C_INF 1.00 ~ 1.01배, 연한 4 m/s에서 둘 다 1.00배. 2.5 m/s에서 둘을 함께 맞추면 T1 1.2 ~ 1.5배·G1C_INF 0.2 ~ 1.4배로 틀리지만, G1C_INF를 참값의 0.5 ~ 1.5배에 고정하고 **T1만 맞추면 0.98 ~ 1.08배**다. 그래서 어려움인 후보는 체크를 풀어 시작값에 고정한다. 판 강성이 1.25배 틀리면 T1 0.90배·G1C_INF 0.76배에 맞춤 오차 5 %다.
- 떨어질까 말까 한 속도(구조용 50 g에서 2.8 ~ 3.2 m/s)는 해가 여럿이라 되찾지 못했다(G1C_INF 0.5 ~ 1.3배). 그 구간은 §5의 에너지 경고에 걸린다.
- 속도 수준이 하나뿐이면 **경고**: "이 값은 이 속도(약 2,000 /s)에서만 맞는 것이 확인됩니다. 다른 속도의 케이스를 하나 더 피팅하거나 검증 역할로 넣으세요". 속도 수준은 계산기의 속도가 2배 이상 다르면 둘로 센다. 팁 속도가 달라도 테이프 속도는 비슷할 수 있다: 기본 배치에서 2 m/s·200 g 840 /s, 4 m/s·50 g 2,080 /s, 6 m/s·50 g 2,900 /s라 4와 6은 한 수준이고 2와 6은 둘이다.

## 9. 피팅
- **속도 구분**: `evaluations.stage_rate(test_id, lock_source)`를 더해 `pipeline.py` 965만 바꾼다. `rate_by_stage`가 거짓이면 지금 값 그대로다. 최종 확인·검증 역할·발행은 `material_rate`(dynamic)를 쓴다. 재료에 T1·G1C_INF가 없으면 dynamic이어도 속도 항이 꺼지므로(확인: `plastic_erosion._cohesive_fields`) 정적 단계만 하는 사람의 결과는 같다.
- **단계 구성**: ① 테이프 정적(`coh_t0`·`coh_g1c`·…) → ② 테이프 고속(`lock_from` = ①, 후보 `coh_t1`·`coh_g1c_inf`). 저속 프레임 케이스는 ①의 **대신**(확정값 없이 `coh_t0`·`coh_g1c`)이거나 ② 뒤의 검증 역할이다. ① 뒤에 저속 케이스로 정적 값을 다시 맞추는 단계는 받지 않는다(확정값이 있는 단계는 dynamic 변수만).
- 저속 케이스도 초기 속도를 준 팁으로 때린다. 에너지가 모자라면 질량을 올린다(예: 1 m/s면 800 g에 400 mJ — 시험 계산에서 약 250 µs에 떨어지고 테이프 속도 290 /s). §5의 에너지 경고가 필요한 질량을 말해 준다.
- **목적함수**: 확인 — `objectives.evaluate`는 `force_time`에 시작점 정렬(`time_align "onset"`, 최대의 5 %)을 이미 한다. 코드는 고치지 않고 프로필만 더한다. `tape_impact_v1` = 최대 하중 1·충격량 1·R² 0.5, `rise_time`·`contact_time`·`loading_slope`는 무게 0(보이기만), 파단 무게 0·필수 아님. `tape_impact_qualification_v1` = 최대 하중·충격량 10 % 이내, 파단 일치 요구 안 함.
- 확인: `impact_features`의 충격량은 기록 전체를 적분하고 접촉 시간은 최대의 5 %를 넘는 마지막 점이다. 울림은 충격량에서 상쇄되지만 접촉 시간은 크게 흔든다. 데이터에 두 번째 충격이 있으면 충격량이 커지므로 `data_note`: "첫 충격이 끝난 곳까지만 자른 하중–시간 곡선을 넣으세요. 창판이 떨어져 부딪힌 뒤의 하중은 빼세요".
- `fit_keys`: 앞 단계 확정값이 있으면 (`coh_t1`, `coh_g1c_inf`), 없으면 (`coh_t0`, `coh_g1c`)를 처음부터 체크한다. 변수 고르기 창이 §8.5의 판정으로 체크를 풀고 이유를 붙인다(테이프 정적과 같은 창).
- 기준 속도는 비어 있을 수 없다(확인: T1이 있으면 `coh_edot_t` 필수). 비어 있으면 [초기값 추정]이 2 /s를 함께 제안한다(카탈로그 `polymer.psa` `coh_t0` 메모의 출발점). 정적 시험의 속도보다 낮으면 정적 값과 어긋난다고 알린다.
- **D10**: `recipe_links._shared_package`와 `recipe_combos`의 `by_materials` 검사가 `material_names` 튜플 대신 `tape_material_of`를 견준다(확인: 튜플은 DCB의 팔·테이프·팔과 프레임의 창판·테이프로 늘 다르다). 컴파일의 재료·모드는 연결된 시편들의 합집합이고(많아야 창판 금속 하나가 는다), `_mid_card_context`는 계획 시편의 재료 ∪ `plan.material_modes`의 이름으로 번호를 매긴다. 지그 판과 받침의 재질은 시험 조건이라 여기 나오지 않는다. 시편이 하나거나 이름이 모두 같으면 합집합 = 지금 값이라 계획 해시·재료 번호가 그대로다(golden으로 고정). 테이프가 서로 다르면 계속 거절한다.

## 10. 화면(PR B)
**시편 설계 > 테이프 시편**: `CouponEditor.kind_buttons`의 [듀폰 프레임]을 켜고 `DUPONT_TIP`을 지운다. 칸은 **테이프 테두리**(바깥 가로·세로·폭·두께) / **창판**(가로·세로·두께)과 재료 이름 둘(테이프·창판)이다. 도식은 위에서 본 그림과 단면 하나씩이고 테이프와 창판만 그린다. 지그 판과 구멍은 "테이프 고속 탭의 지그·치수에서 고칩니다" 한 줄로 알린다. 새 시편은 이미 있는 테이프 시편의 테이프·팔 재료 이름을 물려받는다(`new_frame`). 재료 표의 "tape" 보기에 `coh_t1`·`coh_edot_t`·`coh_g1c_inf`·`coh_edot_g1` 네 열을 더하고 지금의 [강성·평탄 비율 열 보기] 체크 칸에 묶는다(이름을 "강성·평탄 비율·속도 열 보기"로). 프레임 시편을 열면 처음부터 켜져 있다. 열 순서가 맨 뒤라 다른 보기는 그대로다.

**2. 모델 > 테이프 고속**(`model_tab "tape_impact"`, `input_panel "tape_impact"`). 하위 탭 줄은 하나, 단계는 ① 시험 조건 → ② 대상 시편 검사(미리보기) → ③ 시편별 확정으로 다른 시험과 같다.

| 하위 탭 | 내용 | 쓰는 부품 |
| --- | --- | --- |
| 시험기 | 시험기 고르기·불러오기·대역, 파트 역할, 축·부착면·중심·하중 채널 | `RigBox`(새 파일, 소형충격과 공용) |
| 지그·치수 | 아래 표의 칸 + 오른쪽 도식(받침·지그 판·구멍·테이프 테두리·창판·팁) | 새 `TapeImpactEditor`(`TapeJigEditor`와 같은 인터페이스) |
| 케이스별 하중 | 속도·질량·종료 시간·Time step, 어림 줄(충격 에너지 / 필요한 에너지 / 테이프 속도 / 떨어짐 예상) | `CaseLoadTable` |
| 대상 시편 · 시편별 확정 현황 | 지금 부품 | `TestPanelFrame`·`MethodFlow` |

| 묶음(지그·치수) | 칸 | 기본 | 범위 |
| --- | --- | --- | --- |
| 받침 | 높이 / 폭 / 길이 / 중심 간격 / 재질, 위치 a·b(스테이지 중심에서) | 15 / 10 / 60 / 50 / 강철, 0 / 0 | 치수 0.1 ~ 500, 위치 −100 ~ 100(아래도 같다) |
| 듀폰 지그 판 | 가로 / 세로 / 두께 / 재질, 위치 a·b(받침 중심에서), 받침에 고정 | 60 / 60 / 5 / 강철, 0 / 0, 붙임 | 붙임 / 얹기 |
| 구멍 | 모양 / 지름 또는 가로·세로, 위치 a·b(지그 판 중심에서) | 원형 / 25, 0 / 0 | 원형 / 사각 |
| 시편 | 붙이는 위치 a·b(지그 판 중심에서) | 0 / 0 | |
| 팁 | 지름 / 길이 / 끝 R / 재질 / 처음 틈, 때리는 위치 a·b(시편 중심에서) | 20 / 20 / 비움 = 평평 / 강체 / 0.01, 0 / 0 | 소형충격과 같음 |
| 마찰 | 정지 / 운동 / 감쇠 | 0 / 비움 / 0 | `FrictionBox` |
| 메쉬 크기 | 지그 판·창판 / 테이프 폭 요소 수 / 두께 방향 요소 수(지그 판, 창판) / 받침 / 팁 | 1.5 / 4 / 3, 3 / 2 / 자동 | 0.05 ~ 50, 2 ~ 16 |

**구멍 칸**(`ui/opening_fields.py`): [원형 | 사각]을 고르면 그 모양의 치수 칸만 보인다. 모양을 바꾸면 새 칸은 지금 크기에서 채운다(지름 = 가로·세로 중 작은 쪽, 가로 = 세로 = 지름). 위치 a·b는 두 모양에 다 있다. 도식은 `VariableDiagram`의 방식대로 고른 모양으로 그리고, 칸을 누르면 그 치수를 빨간 치수선으로 강조한다(지름 = 원을 가로지르는 선, 위치 = 지그 판 중심에서 구멍 중심까지).

**`RigBox` 떼어내기**: `chit_panel.py`의 시험기 칸(`rig_combo`·`rig_id_edit`·`import_btn`·`standin_btn`·`part_table`·축·부착·중심·하중 콤보·저장 타이머·`issue_table`)과 메서드 `import_rig`·`use_standin`·`select_rig`·`_fill_parts`·`set_role`·`_fill_interface`·`_flush_interface`·`save_interface`를 새 `ui/pages/rig_box.py`로 옮긴다. 상태 글·작업 실행·3차원 보기·낙하 비교는 콜백으로 받는다. `ChitPanel`에는 같은 이름의 별칭을 남겨 기존 시험과 도움말 키(`ChitPanel.*`)를 지킨다. 두 탭은 같은 시험기 파일을 고치므로, 저장하면 다른 탭이 다시 읽는다. **완료 기준**: 소형충격의 하위 탭 전부를 1280×720과 1920×1080으로 앞뒤 갈무리해 픽셀 차이 0, `test_chit_panel.py`·`test_chit_model.py` 수정 없음.

칸을 고쳐 검사에 걸려도 다른 칸을 말없이 바꾸지 않는다. §5의 문구가 고칠 칸을 알린다. 3차원 미리보기는 소형충격의 뷰어 장면(`preview_scene`)을 쓴다. 단추·상태 이름·빈 화면 안내는 테이프 정적의 글을 따르고, 시편이 없으면 [듀폰 프레임 만들기]로 시편 설계 탭을 연다.

## 11. 에이전트·라이브러리·템플릿·도움말
- **도구**: `TOOLSET_VERSION` 0.11.0, 도구 수 51과 필수 24는 그대로. 새 도구는 없다. 호환 스냅숏(`test_agent_compat.py`)에 0.10.0 → 0.11.0을 더하고 버전을 적은 시험(`test_agent_schema_rules`·`test_agent_schema_export`·`test_agent_compat`)과 `stage20-agent-tools.md` 표를 고친다.
  - `package_get`·`package_patch`: 선택 칸 `frame`(테이프 테두리·창판의 치수와 재료 이름 둘. 구멍과 지그 판은 없다). DCB·ENF 응답은 그대로.
  - `method_get`·`method_patch`: `METHOD_RULES`에 한 줄. 받침·팁·메쉬의 이름과 한계는 `_rig_rules`·`_rig_limits`를 같이 쓰고 시험기·ID는 잠근다. 지그 판은 `spec.jig_plate.*`, 구멍은 `spec.jig_plate.opening.*`, 시편 위치는 `spec.specimen_offset_*`. 구멍 모양을 바꾸면 그 모양의 치수를 함께 줘야 하고 쓰지 않는 치수는 서버가 비운다. 쓰지 않는 모양의 치수 칸은 응답에서 숨긴다(`MethodRules.if_set`).
  - `case_add`·`case_set`·`model_preview`·`combo_status`·`combo_confirm`: `kind`에 `tape_impact`(확인: 확정·미리보기는 링크 표를 돌아 코드가 그대로고 설명 글만 는다). `fit_advise`: 고속 케이스의 `start_values`(판정·주의)와 속도 수준 경고. `project_create` 계열: 템플릿 목록에 하나.
- **라이브러리**: `TapeImpactLibraryKind`(`subject` "시편", `hidden=("rig.rig_id",)`, 시험기 후크는 `RigLibraryKind`와 같은 방식). 지그 판이 사양에 있으므로 "시험기 + 지그 판·구멍·받침·팁" 조합이 한 레시피로 저장되고, 비교 표에 구멍 모양·치수가 한 줄씩 나온다(확인: `diff_values`). 기본 레시피 `tape_impact_std` 하나는 시험기가 필요하므로 `template`로 만든다. `VALUE_LABELS["tape_impact"]`. 기본 레시피는 7개가 된다.
- **템플릿** `tape_static_fast`: 시편 `dcb_demo`·`enf_demo`·`frame_demo`, 시험 조건은 §10의 기본값, 대역 시험기, 방법 둘 확정, 케이스 `frame_2`(2 m/s·50 g·1.0e-3 s)·`frame_4`(4 m/s·50 g·6.0e-4 s) — 기본 예 테이프(§7)에서 테이프 속도가 약 540과 1,830 /s로 3.4배 달라 속도 수준이 둘이고 판정도 둘 다 "예"다. 단계 ① 정적 4변수(지금 `tape_static`과 같음), ② `lock_from` ①, 후보 둘. 데이터는 계산기로 만든 가상 데이터(하중 ±1 %)라 프로필은 `mock_test`다. 진값은 기본 예 테이프(T1 0.3·G1C_INF 0.25, 정적 T0 3·G1C 0.15와 전단 S0 6·G2C 0.5), 시작값은 진값의 절반 안팎에서 정하고 되찾는 것을 시험으로 확인한다(전단 값으로 ENF가 "예"가 안 되면 전단 값만 바꾼다). 기존 템플릿 넷의 파일 바이트는 그대로다.
- **도움말**: `features.yaml`에 `TapeImpactPanel.*`·`TapeImpactEditor.*`·`OpeningFields.*`·프레임 칸, `CouponEditor.kind_buttons.dupont`의 "준비 중" 글 교체. `guide.yaml`의 테이프 절에 "고속 시험(듀폰 지그)" 한 단락: 하중 길, 구멍 모양과 위치 기준, 떨어지지 않은 시험의 뜻, 지그 판 두께, 데이터 자르기. `changelog.yaml`에 "- 추가: 테이프 고속 시험(듀폰 지그, 두께 방향) — …" 한 줄.
- **CLI**: 종류 선택에 `tape_impact`만 더한다.

## 12. PR과 작업 패키지
한 PR 안에서 파일은 한 묶음만 고친다. PR A가 병합돼도 화면·도구에는 아무것도 나타나지 않는다. `TAPE_IMPACT`를 `BUILTIN_TEST_KINDS`에, 링크를 `_builtin_links`에 넣는 것은 B5의 마지막 커밋이고, 그 전의 시험은 등록·해제하는 pytest 고정 장치로 돌린다(단계 27c와 같다). 새 구현 파일마다 같은 이름의 시험 파일(`tests/unit/test_<파일>.py`)을 둔다.

| 묶음 | 소유 파일(새 파일은 *) | 앞서야 할 것 | 완료 기준 시험(핵심 단언) |
| --- | --- | --- | --- |
| **A0** 옮기기만 | `domain/rig_blocks.py`*·`chit_mesh.py`, `lsdyna/rig_deck.py`*·`chit_deck.py`, `application/rig_methods.py`*·`rig_recipes.py` | 없음 | §4의 golden·확정 폴더 지문 앞뒤 같음, 기존 시험 수정 0 |
| **A1** 시편·자료형 | `domain/opening.py`*·`tape_frame.py`*·`dupont_spec.py`*·`geometry.py`·`chit_spec.py`(해시 갈래만), `project_service.py`, `publish_service.py`, `test_tape_independence.py` | 없음 | `test_opening`: 원 25·사각 25×25에서 d (1, −0.5)의 `edge_gap`(14.5) 둘 다 1.0, d (3, 4)의 `circle_gap`(10) −2.5·−1.5, 어긋남 0에서 2.5·2.0. `test_tape_frame`: 넓이 248, 층은 창판·테이프 둘, `tape`·`frame` 정확히 하나, 짝 표 전체. `test_dupont_spec`: 저장 왕복, 쓰지 않는 구멍 치수가 남아도 같은 해시, 지그 판·재질·시편 위치를 바꾸면 다른 해시. 기존 PKG·쿠폰의 해시와 파일 바이트 불변 |
| **A2** 형상·메쉬·검사 | `domain/opening_mesh.py`*·`dupont_geometry.py`*·`dupont_mesh.py`*·`dupont_plan.py`* | A0, A1 | `test_dupont_geometry`: §2 표의 n·a 범위, §5 검사마다 경계 양쪽과 "기본값" 칸, 구멍과 시편을 함께 옮기면 간격 불변, 지그 판을 옮기면 시편·팁이 따라감. `test_opening_mesh`: 무작위 구멍 300개가 §6의 한계 안. `test_dupont_mesh`: 원·사각 × 구멍 오프셋 × 시편 오프셋 × 지그 판 오프셋 24가지에서 절점 공유 수·부피(다각형 넓이 기준)와 테이프 넓이 1e-9·자코비안 ≥ 0.5·종횡비 ≤ 20·초기 겹침 없음·면 방향, 기본 요소 수(§6), 같은 입력 같은 지문. `test_dupont_plan`: 스텝 어림, 에너지·이동·항복 경고 |
| **A3** 계산기 | `domain/dupont_plate.py`*·`dupont_calc.py`*·`dupont_case.py`*·`dupont_identify.py`* | A1 | `test_dupont_plate`: §8.2의 닫힌 식 값 9개 0.5 %, 3차원 기준값 6개와 ±30 %, 처짐 검산 1e-9, 5 ms 이하. `test_dupont_calc`: §8.4 검산표, 한 번 50 ms 이하. `test_dupont_identify`: §8.5 표의 판정 12개, 잡음 1 % 곡선에서 되찾기(20 seed. 4 m/s 두 값 ±20 %, 2.5 m/s는 T1만 ±15 %) |
| **A4** 덱·확인 도구 | `lsdyna/dupont_deck.py`*·`deck.py`·`keyword_reader.py`, `application/ports.py`(한 메서드), `mock.py`, `tools/tape_impact_decks.py`* | A0, A2, A3 | `test_dupont_deck`: golden 3개(붙임·얹기·사각 구멍 + 오프셋), 받침·지그 판 카드는 `model.k`에 테이프·창판 카드는 `material.k`에만, 접촉 k0 ~ k3와 파트 +0 ~ +5, 줄 80자·ID 겹침 없음, 속도 항 켬/끔 카드, 지문이 다르면 거절, GPU 거절. `test_dupont_mock`: 응답 = 계산기. `test_tape_impact_tool`: 만든 결과 파일로 §7 비교표의 통과·실패 각각 |
| **A5** 시험·레시피·실행 | `domain/test_kinds.py`(정의만), `plugins/test_types/tape_impact.py`*, `application/tape_impact_recipes.py`*·`recipe_links.py`·`recipe_compiler.py`·`evaluations.py`·`pipeline.py`, `resources/profiles/**/tape_impact*.json`*, `bootstrap.py` | A0, A1. 끝은 A4 뒤 | `test_tape_impact_recipes`: 저장·확정·다시 확정 사유(지그 판 = 모든 시편, 시편 치수 = 그 시편만), 시험기 갱신. `test_tape_impact_run`: 확정값 유무에 따른 속도 항, Mock 피팅으로 한 단계 끝까지, 기존 계획 해시 불변 |
| **B1** 시험기 칸 | `ui/pages/rig_box.py`*·`chit_panel.py` | PR A | §10 픽셀 0 |
| **B2** 시편 화면 | `ui/pages/coupon_editor.py`·`material_table.py`, `ui/coupon_diagram.py` | PR A | 세 종류 바꾸기·검사 글·저장, DCB·ENF·PKG 보기 픽셀 불변(버튼 켜짐과 체크 칸 이름만 다름) |
| **B3** 테이프 고속 탭 | `ui/pages/tape_impact_panel.py`*·`tape_impact_editor.py`*, `ui/opening_fields.py`*·`tape_impact_diagram.py`*·`tape_impact_model.py`*, `ui/pages/{model_page,tape_panel,combo_tabs,test_data_page}.py`, `ui/combo_model.py` | B1 | 만들기 → 미리보기 → 확정 → 케이스, 모양을 바꾸면 그 모양의 칸만 보이고 칸마다 도식의 강조가 바뀜, 1280×720, 시편·시험기 없음 안내, 저장하지 않은 값 경고 |
| **B4** 피팅·계획 | `application/dupont_fit.py`*·`tape_fit.py`·`fit_advisor.py`·`recipe_links.py`·`recipe_combos.py`·`recipe_compiler.py`·`evaluations.py`·`publish_service.py`, `ui/fit_keys.py`·`ui/run_data.py`, `ui/pages/{stage_page,stage_pick,tape_estimate}.py` | PR A | D10의 같은/다른 금속·다른 테이프 거절·golden 불변, 두 단계 피팅으로 T1·G1C_INF ±15 %(가상 데이터 ±1 %), 속도 수준 경고, 추정 → 적용 → 저장 |
| **B5** 등록·도구·배포 | `test_kinds.py`·`recipe_links.py`(등록 줄만, B4 뒤), `agent/**`, `method_fields.py`, `recipe_library_kinds.py`, `builtin.yaml`, `ui/recipe_library_model.py`, `project_templates.py`, `cli.py`, 도움말 yaml 셋, `docs/decisions.md` | B1 ~ B4 | 템플릿 → 바로 실행, 라이브러리 왕복, 도구만으로 끝까지, 호환 스냅숏, 화면 갈무리 |

순서: A0·A1을 함께 → A2·A3을 함께(서로 부르지 않는다) → A4. A5는 A0·A1 뒤에 저장·확정부터 시작하고 실행 시험은 A4 뒤에 마친다. B1·B2·B4를 함께 → B3 → B5.

**A1 ~ A3을 합친 뒤의 보완(2026-12-24)**
- `DupontSpec`의 칸 순서는 코드가 기준이다(`tip`이 시편 위치보다 앞). `levels`·`notes`는 (계수 이름, 값) 쌍이고 계수 이름은 `ModeLaw`의 것이다.
- `TAPE_TESTS`는 B5가 등록할 때 넓힌다. 그때까지 고속 시험을 아는 표는 `geometry.FRAME_TESTS`다.
- 에너지 여유 `ENERGY_MARGIN`(1.5)은 `dupont_calc` 한 곳에만 두고, 추정의 시작값은 둘에서 **셋**으로 늘린다(무작위 78조건 중 1건이 둘에서 틀렸다). 둘 다 A4가 고친다.
- `dupont_plan.step_issues`(DT2MS 질량 경고)는 A5가, `dupont_case.offset_note`(오프셋이면 계산기가 덜 맞음)는 B4가 부른다.
- 원형 구멍의 간격 0.5 ~ 1 mm에서는 종횡비가 22까지 나올 수 있다. 막지 않고 메쉬 검사의 안내에 맡긴다.
- §8.5의 "알루미늄 2 mm는 나뉘지 않는다"의 실제 상관은 0.897로 문턱 바로 아래다. 나뉘지 않는 예는 알루미늄 1.5 mm(0.95)다.

**PR A의 공개 함수**(묶음끼리 부르는 것 전부. 밑줄 함수는 자유. 검사 함수의 반환은 `tuple[Issue, ...]`, 오류로 끝나는 함수는 `MatfitError(issues=…)`)
```python
# A1 opening.py        normalized(o) -> Opening · opening_issues(o, path) · circle_gap(o, da, db, radius) -> float · edge_gap(o, da, db, half_a, half_b) -> float
#    tape_frame.py     new_frame(tape_material=None, panel_material=None, taken=()) -> TapeFrame · validate_frame(f, base="frame")
#    geometry.py       frame_package(package_id, frame) -> PackageSpec · tape_material_of(pkg) -> str | None
#    dupont_spec.py    default_spec() -> DupontSpec · cleaned_spec(spec) -> DupontSpec(구멍·마찰 정규화) · tape_impact_hash(rig, rig_fixed_sha256, package_hash, spec, ids) -> str
# A2 opening_mesh.py   ring_box(o, center, limits, size_mm, lines_a, lines_b) -> RingBox · ring_block(o, center, box, stack: StackMesh, layer, size_mm) -> RingBlock(nodes, elements, bottom, top)
#    dupont_geometry.py spec_issues(spec) · check(frame, spec)(시편 + 조건 + 조합) · fall_room(frame, spec) -> float · build_assembly(config, rig_parts, frame, spec) -> DupontAssembly
#    dupont_mesh.py    mesh_dupont(asm, ids: IdPlan, rig_use, rig_parts) -> tuple[MeshResult, IdPlan] · element_estimate(frame, spec) -> dict[str, float]
#                      파트 support_left·support_right·jig_plate·panel·tape·tip, 면 세트 support_bottom·support_top·plate_seat(k1)·plate_bottom·panel_top·tip_front, 절점 세트 tip_history·tape_pairs
#    dupont_plan.py    estimate_steps(asm, mesh, panel: ArmElastic, law: CohesiveLaw, end_time_s, dt2ms_s=None) -> StepEstimate
#                      load_issues(asm, panel, law, *, velocity, mass_t, end_time_s, rated, panel_travel_mm, tip_force_n)
# A3 dupont_plate.py   plate_spring(frame, spec) -> PlateSpring(stiffness, mass_t)
#    dupont_calc.py    ImpactCase(질량 넷·스프링 둘·접촉·넓이·두께·속도·끝 시간·감쇠비, 모두 float) · simulate(case, law: ModeLaw, *, rated) -> ImpactCurve(time, force, tape_force, tip_x, panel_x, opening, rate, break_time, opening_ratio, tip_force_max, steps)
#    dupont_case.py    laws_of(frame, materials) -> tuple[ArmElastic, CohesiveLaw] · case_of(frame, spec, panel, velocity, mass_t, end_time_s) -> ImpactCase
#    dupont_identify.py judge(case, law, *, rated) -> ImpactJudgement(curve, senses, levels, notes) · estimate(case, law, time, force, keys) -> ImpactEstimate(values, error, judgement) · speed_levels(rates) -> int
# A4 dupont_deck.py    model_text(recipe, mesh, mid_map) -> str · load_recipe(files, case) -> TapeImpactRecipe · build(files, encoder, case, request, target) -> DeckRef
#    ports.py          RigKeywordIO.write_dupont(recipe: TapeImpactRecipe, mesh, mid_map) -> bytes(구현 keyword_reader.py)
# A5 tape_impact_recipes.py TAPE_IMPACT_LINK · load_tape_impact_recipe(files, recipe_id, recipe_hash) · TapeImpactRecipeService(RigMethodStore): new_method(method_id, rig_id, applies_to=()) · generate_combo · confirm_combo(method_id, package_id)
#    evaluations.py    stage_rate(test_id, lock_source) -> str   # test_kinds.py: TestKind.rate_by_stage: bool = False, TAPE_IMPACT
```

**PR마다의 완료 기준**
1. `/root/v311/bin/python`(Python 3.11)으로 `src`·`tests`·`tools`의 모든 `.py`를 `compile()`해 오류 0, 이어 같은 인터프리터로 전체 시험 통과. 3.12 이상에서만 돌린 결과는 인정하지 않는다.
2. `test_layering.py`·`test_module_independence.py`·`test_tape_independence.py`·`test_package_kind_rules.py` 통과. 기존 golden·템플릿 바이트·계획 해시를 고치지 않는다.
3. PR B: 소형충격·3점굽힘·테이프 정적·PKG 화면의 앞뒤 갈무리가 같다. 의도한 차이는 [+ 시험] 메뉴와 시험 고르기의 항목 하나, [듀폰 프레임] 단추, 재료 표 체크 칸 이름이다.
4. 실제 LS-DYNA 실행은 사용자가 한다. 그전까지 PR 본문·도움말에 "확인 전"이라고 적는다.

**제안만(넣지 않음)**: 원형 테두리 테이프(고리 메쉬를 테이프·창판까지 넓혀야 함), 계산기 곡선과 데이터를 겹쳐 보는 그림, 팁을 일정 속도로 미는 조건, 듀폰 지그의 규격 치수 목록, 3차원 보기의 파단 애니메이션, 창판 ↔ 스테이지 접촉 선택 칸, `*MAT_240`의 속도 평활 카드(`rfiltf`, 단계 26에서 쓰지 않기로 함) 지원.

## 13. 나중에 면내 방향을 더하는 법
시편(`TapeFrame`)·시험기 칸·재료·저장 구조는 그대로 두고 시험 조건의 배치와 메쉬만 새로 만든다. 판을 세워 창판의 옆면을 때리므로 `DupontSpec`에 방향 칸(`OMIT_DEFAULT`, 기본 두께 방향)을 더하고, `dupont_geometry`에 세운 배치, 계산기에 모드 II 법칙과 `coh_s1`·`coh_g2c_inf` 후보를 더한다. 방향은 링크의 `rank_group`과 새 케이스의 조건으로 나눈다. 세운 판을 잡는 지그의 모양은 그때 정한다.

## 14. 위험과 실제 해석에서 확인할 것
| # | 위험 | 대비 |
| --- | --- | --- |
| 1 | **속도를 굳히는 시점**: 항복 순간의 값이면 판의 울림에 따라 요소마다 강도가 달라진다. 계산기에서도 4 m/s의 테이프 속도가 지그 판 3 mm와 4 mm 사이에서 960 → 1,990 /s로 뛴다 | 확인 덱에서 속도 항 켬/끔을 비교하고 요소별 최대 응력의 흩어짐을 본다. 크면 `rfiltf` 지원을 다시 정한다 |
| 2 | **센서 힘 ≠ 테이프 힘**: 판·받침·센서까지의 울림과 전달 시간(시험 계산: 센서 3.1 kN, 테이프 2.1 kN) | 해석도 같은 시험기 모델의 같은 센서로 읽는다. 시작점 정렬, 울림에 둔한 지표, 지그 판 두께 안내. 시험기의 낙하 비교를 먼저 맞춘다 |
| 3 | **붙임 가정**: 판을 누르는 별도 틀이 있거나 접착이 무르면 지그 판의 강성이 달라진다(얹기는 강성이 1/4) | 붙임/얹기·치수·재질은 고칠 수 있다. 누르는 틀이 있으면 형상을 더해야 하므로 A2 전에 답을 받는다 |
| 4 | T1과 G1C_INF가 함께 움직이거나 한 속도에서만 맞는 값을 확정함 | 판정·속도 수준 경고(막지는 않는다) |
| 5 | 공용 코드를 옮기거나 D10을 넣다가 소형충격의 덱·확정본·화면, 재료 번호가 바뀜 | A0·B1은 옮기기만 하는 커밋으로 하고 지문·픽셀로 비교한다. D10은 "시편 하나·같은 이름이면 값이 같다"는 시험을 먼저 쓴다 |
| 6 | **강성 식의 오차**(−29 ~ +23 %, 좁은 받침에서 더 큼)와 스테이지·시험기의 휨을 뺀 것 | 판정은 이 오차에 둔하다(§8.5). 어긋나면 확인 덱의 지그 판 강성 줄로 고친다. 최종 값은 해석으로 피팅하므로 결과 카드에는 들어가지 않는다 |
| 7 | 추정 해가 시작값에 따라 다른 곳에서 멈춘다(시험 계산: 시작값이 참값의 1.5배면 맞춤 오차 9 %에서 멈춤) | 시작값 둘 가운데 오차가 작은 쪽, 5 % 초과는 "참고용" |
| 8 | 원형 구멍 둘레의 고리 요소(ELFORM 1)가 두께 방향 휨에서 직교 요소와 다르게 떨릴 수 있다 | 확인 덱 ①과 ④의 아워글래스 에너지와 최대 하중을 비교한다 |

**사내 LS-DYNA에서 볼 것**: §7의 다섯 칸, 확인 덱 넷의 비교표, 실제 시간 간격과 실행 시간, 창판과 지그 판의 아워글래스 에너지, 테이프가 지워지는 순서(모서리부터인지 고르게인지 — 계산기의 고른 벌어짐 가정), 얹기(`automatic`)에서 판이 튀는지.

**기본 가정**(답이 오면 기본값·템플릿의 값만 바꾼다): 지그 판의 재질은 강철이다. 측정 데이터는 소형충격과 같은 센서의 하중–시간이고, 창판이 떨어진 시각은 따로 재지 않는다. 측정한 속도 수준은 둘 이상이고 하나면 경고와 함께 진행한다. 모드 II 속도 값은 비워 둔다(두께 방향에서는 곡선에 거의 영향이 없다). 창판·지그 판은 탄성, 테이프는 네 변이 이어진 테두리(모서리 틈 없음)다.

## 15. 구현 때 `docs/decisions.md`에 쓸 문장(앞에 "단계 28 T3: "를 붙인다. 지그 판의 자리와 원형 구멍 메쉬 두 줄은 이미 적었다)
- 듀폰 시험은 소형충격 시험기를 쓰되 시험 종류·시험 레시피·탭을 따로 둔다 · PCB가 필수인 소형충격 레시피를 넓히면 기존 확정본의 해시가 바뀜.
- 앞 단계 확정값이 없으면 속도 항을 끄고, 있으면 켠다 · 저속 시험을 따로 만들지 않고도 정적 값과 속도 값을 나눠 구하게.
- 기준 속도는 피팅하지 않는다 · 속도 수준이 둘이어도 T1과 나뉘지 않음(상관의 크기 0.93 이상).
- 떨어지지 않았고 벌어짐이 파단 벌어짐의 10 %에 못 미치면 고속 파괴에너지의 체크를 푼다 · 민감도만으로는 판 강성의 오차에 따라 판정이 뒤집힘.
- 파단 여부와 접촉 시간은 점수에 넣지 않는다 · 충격 곡선은 늘 0으로 돌아와 파단으로 읽히고 울림이 접촉 시간을 흔듦.
- 한 계획의 테이프 시편은 테이프 이름만 같으면 된다 · DCB 팔과 창판의 금속이 다른 것이 보통임.
