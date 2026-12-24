# 단계 29 — 압축 시험: 위·아래 평판 지그, 압축 시편, 가져온 상세 모델(.k)

사용자 요청 "압축 시험도 추가해줘. 압축지그는 위아래 평판, 마찰계수. 압축시편은 원기둥, 직육면체, 사다리꼴 원기둥(위면 아랫면 지름이 다른 경우), 실물 임의 모델 k 받기"를 시험 종류 하나로 실행까지 잇는다. 시편 저장 → 시험 레시피 확정 → 하중 케이스·데이터 → 피팅 → 결과 확정이 화면·CLI·에이전트 도구에서 되면 끝이다.

**줄 번호는 main 커밋 418d76c, 경로는 `src/ap_pkg_matfit/` 기준이다.** T3 브랜치(`origin/feat/tape-impact-core` f80101c, main과 갈라진 곳 30a51a9)와 겹치는 곳은 §12에 따로 적는다. "확인"은 코드를 읽어 본 것이고 "가정"은 아직 확인하지 못했거나 조정자가 정한 전제(G1~G11, §14.1)다. 저장소는 공개다 — 예시 값은 교과서 수준(알루미늄 합금: ρ 2.7e-9 t/mm³, ν 0.33, E 70 000 MPa, σy 250 MPa)만 쓴다.
C1은 main 956b708(418d76c를 품은 뒤 커밋) 위에서 구현했다. 줄 번호는 몇 줄 안쪽으로 맞고, 코드와 달랐던 곳은 그 자리에 "(C1 확인)"으로 고쳐 적었다.

**사용자 결정(바꾸지 않는다)**
- 2·3단계 설정이 4단계와 실제 실행까지 끝까지 이어진다.
- 단계·화면은 3점굽힘·소형충격·테이프 정적과 같은 틀(`TestPanelFrame`, 단계 표시줄, [미리보기]·[시험 레시피 확정])이다.
- 버튼·칸은 꼭 필요한 것만 더한다. 새 칸·버튼에는 도움말(`features.yaml`)과 이력(`changelog.yaml`)을 함께 적는다.
- 템플릿은 출발점이고 [+ 시험]으로 탭을 켠다.
- 화면·메시지는 쉬운 말로 쓴다(개발 용어 금지, 영문은 한국어 뒤 괄호).
- 인장 시험은 계속 보류한다(이 문서도 제안하지 않는다).

**고정 제약**: PKG·테이프 프로젝트의 저장 파일·계획 해시·덱 golden·화면은 그대로다. 새 필드는 모두 `OMIT_DEFAULT`다. 설치 PC는 Python 3.11.9라 3.12 전용 문법(`type X = …`, `class C[T]`, `def f[T]`, f-string 안의 같은 따옴표·백슬래시, `itertools.batched` 등)을 쓰지 않는다. scipy·gmsh는 쓰지 않는다. 공용 파일은 목록 끝에 더하는 작은 수정으로 한다(§12).

**이번에 하지 않는 것**: 고속 압축(`compression.impact@1`), 장비 휨(컴플라이언스) 보정, 고무·폼(초탄성·저밀도 폼 재료), 대칭(1/4·1/8) 모델, 변형체(탄성) 평판, 위·아래 다른 마찰, 압축 시편의 가상검증, 시편을 만드는 에이전트 도구, 공칭 응력–변형률 보기(§9.4 제안만), 압축 시편과 PKG 시험을 한 계획에 섞기.

## 1. 핵심 결정

| # | 결정 | 이유 |
| --- | --- | --- |
| D1 | 시험 종류는 **하나** `compression.static@1`, 표시 이름 "압축", 2. 모델 탭 키 `compression`(탭 이름 "압축"). 조정자 제안 `compression.platen@1`은 쓰지 않는다 | 확인: ID 첫 마디가 계열(`TestKind.family`, `test_kinds.py` 70 근처)이고 둘째 마디는 테이프(`tape.static@1`·T3의 `tape.impact@1`)처럼 속도 구분을 담는다. 지그는 늘 평판이라 이름에 넣을 정보가 없고, 나중의 고속 압축은 `compression.impact@1`로 같은 계열에 선다 |
| D2 | 시편 종류(`PackageSpec.kind`)를 **하나** 더한다: `"compression"`. 원기둥·직육면체·원뿔대는 `CompressionSpecimen.shape`가 정한다 | 테이프의 DCB·ENF(`TapeCoupon.kind`)와 같은 방식. 모양마다 kind를 두면 판정 함수·저장 갈래가 셋이 된다. 확인: 시험↔시편 짝은 `geometry.package_test_issue`(123) 하나가 정한다 |
| D3 | 실물 .k는 **A안**: 지금 PKG 쪽의 "상세 모델 가져오기"(kind `imported`)를 그대로 쓰고 압축 시험이 그 PKG를 받는다(§8). 구현은 T3 PR A 병합 뒤의 C4 | 새 저장 갈래가 없고, 가져오기 화면·검사·저장을 하나만 고치며, 같은 모델을 CHIT와 압축에 함께 쓴다(§8 비교 표) |
| D4 | 확정본이 모델을 만든다(`builds_model=True`): 새 연결 종류 `"compression"`, 테이프(`TapeRecipeLink`, `tape_recipes.py` 169)를 본뜬다 | 테이프와 같은 이유(27c D3): 케이스마다 시편이 다르고, 마찰 셋·메쉬 값이 `CaseSpec` 지그 칸(양수 실수만)에 맞지 않으며, `bend` 방식이면 발행이 `build_geometry(plan.package)`를 부른다. `test-kind.md` §6의 공용 지그 시험(`input_panel="jig"`)은 확정이 꺼지고 시편 설계 탭의 시편을 받지 못해 쓰지 않는다 |
| D5 | **요소 크기는 시험 레시피(방법)**의 메쉬 칸 `CompressionMeshSpec.size_mm`(절대 mm, 기본 0.5)다. 시편 설계 탭은 치수·재료만 가진다 | 굽힘(방법 메쉬 설정, 단계 18)·테이프(`TapeStaticJig.mesh`)와 같은 자리다. 라이브러리에 메쉬가 함께 저장되고, 같은 시편을 다른 메쉬로 확정해 비교할 수 있으며, 시편 해시가 메쉬로 바뀌지 않는다. 가져온 모델은 원본 메쉬 그대로이고 크기 칸은 평판에만 쓴다 |
| D6 | 평판 = **강체 고체 요소 한 겹**(셸 아님). 아래는 고정, 위는 −z로 내려온다. 처음 간극 0: 평판 면이 시편 윗면·아랫면과 같은 높이이고 절점은 따로 둔다 | 고체 요소의 접촉 두께가 0이라 같은 면에 두어도 처음 관통이 없다. 셸이면 두께 절반만큼 띄워야 하고 변위 원점이 어긋난다. `MeshResult`·검사가 육면체 전용이고 셸을 쓰는 덱이 아직 없다. 강체 고체 지그 + 처방 운동은 기본 굽힘 덱이 이미 쓰는 키워드다 |
| D7 | 하중 F = **아래 평판 접촉 반력**(로드셀), 변위 δ = **위 평판 이동량**(크로스헤드). 장비 휨 보정 없음, F–δ 곡선을 맞춘다 | G2(가정). 아래 평판은 움직이지 않아 강체 관성이 섞이지 않는다 |
| D8 | 마찰은 두 평판에 **같은 값 하나**(정지 μs, 운동 μd, 감쇠 DC), 기본 μs = 0.1, μd = 비움(= μs), DC = 0. 화면은 `FrictionBox`(`ui/pages/friction_box.py`)를 그대로 쓴다(DC 칸은 μd ≠ μs일 때만 켜짐, μd ≠ μs·DC = 0이면 경고) | G4. 검사는 `domain/friction.py` `friction_issues`·`friction_fields`·`normalize_friction` 재사용 |
| D9 | 시편 재료 모드는 **"plastic" 고정**(`*MAT_024`, 침식 없음). 재료 하나 | G3. 고무·폼은 범위 밖. 압축에서 요소 삭제는 뜻이 없다 |
| D10 | GPU 프로필을 **거절하지 않는다**. 결과는 "확인 전"으로 표시한다 | 확인: 쓰는 키워드가 GPU가 받는 굽힘 덱 키워드 안이고, GPU 판독기가 접촉 `c<i>_fz`·강체 `rb<pid>_dz`를 읽는다(`stage11-gpu.md` §2). 다만 GPU 실파일로 맞춰 본 것은 탄성 지그 덱뿐이다(§14.2 확인 목록) |
| D11 | 전체 모델(대칭 없음) | 가져온 모델은 대칭이 아니고, 세 모양이 메쉬 길 하나를 쓴다. 기본 크기에서 요소 수는 수만 개 수준(가정, C1에서 잰다) |
| D12 | Mock은 해석식(탄성 컴플라이언스 + 부피 일정 + 마찰 보정)이다(§7) | 피팅 흐름 시험용. 실제 해석과 값을 비교하지 않는다 |
| D13 | 한 계획에 **압축 시편과 PKG를 섞지 않는다**. 가져온 PKG는 PKG이므로 같은 PKG의 CHIT 단계와 한 계획에 둘 수 있다 | 계획 하나는 PKG나 시편 하나만 해석한다(`MIXED_PLAN_MSG`, `geometry.py` 114와 같은 규칙) |
| D14 | 목적 `compression_curve_v1`(지표 stiffness·max_load·absorbed_energy, r2 0.5, `stiffness_fraction` 0.2), 게이트 `compression_qualification_v1`(세 지표 10 %), 역할 비교 지표 `max_load` | 압축 곡선은 경화로 끝까지 올라 최대 하중 = 끝 하중이다. 테이프의 0.5를 쓰면 기울기 구간이 항복 뒤까지 들어간다(가정: C1에서 Mock 곡선으로 확인) |
| D15 | **위 평판 질량**(사용자 12-24 "윗지그 압축 속도랑 질량도 넣자. 부피를 가지고 밀도로 조절해도 되고"): 케이스 하중 키 `mass`(t, 화면 g)를 새로 받고, 위 평판 `*MAT_RIGID` 밀도 = mass / 위 평판 부피로 자동 계산한다. 비우면 `STEEL` 밀도(지금과 같음). 속도는 `velocity`. 준정적(처방 속도) 방식에서는 질량이 반력에 거의 들어가지 않는다는 한 줄 안내를 하중 칸 말풍선에 둔다 | 사용자 요구. 질량은 처음 속도로 누르는 충격 압축에서 뜻이 있다. 방식(속도 유지 / 질량·처음 속도 / 케이스마다 고르기)은 사용자 카드 답 대기 — 추천안(케이스마다 고르기)이면 `compression.impact@1`(같은 압축 탭, rate dynamic, F–t, 위 평판 `*INITIAL_VELOCITY_RIGID_BODY`+처방 운동 없음)을 C1b로 더한다. C1의 `mass`·밀도 계산은 어느 답이든 그대로 쓴다 |

## 2. 지금 코드 전수 표

grep으로 세고(`is_tape(`·`TAPE_TESTS`·`IMPORTED_TESTS`·`package_test_issue(`·`.kind ==`·`"tape"`·`TAPE_LINK`·`tape_recipes`), 의심스러운 곳은 읽어서 확인했다. "compression"이라는 글은 CHIT 하중 종류(`chit_spec.py` 17 `LoadType`, `rig_recipes.py` 451, `method_fields.py` 148, `mock.py` 425, `chit_deck.py` 305, `project_templates.py` 299, `recipe_library_kinds.py` 32)에도 쓰이므로 시편 종류는 반드시 `is_compression`으로 묻는다. 묶음 이름은 §13이다.

**시편 종류(kind)로 갈리는 곳**

| 파일:줄 | 지금 | 처리(묶음) |
| --- | --- | --- |
| `domain/package_import.py` 20·21 | `PackageKind`·`PACKAGE_KINDS` = layered·imported·tape | 끝에 `"compression"`(C1) |
| `domain/geometry.py` 61~85 `PackageSpec`, 75 `tape` 칸, 77~85 `__post_init__` | 테이프만 파생값을 다시 만든다 | 75 다음에 `compression: CompressionSpecimen \| None`(`OMIT_DEFAULT`), `__post_init__`에 압축 갈래(§3.3)(C1) |
| 같은 파일 88~90 `tape_package` | — | 90 다음에 `compression_package(package_id, spec)`(C1) |
| 같은 파일 93~105 판정 함수 | `is_layered`·`is_imported`·`is_tape` | 105 다음에 `is_compression`, `is_specimen`(= 테이프 또는 압축 시편)(C1) |
| 같은 파일 108 `IMPORTED_TESTS`, 109~110 글 | `("impact.chit@1",)`. 글은 `tests/unit/test_tape_coupon.py` 150~153이 글자 그대로 고정 | C4에서 `"compression.static@1"`을 더하고 글을 고친다(§8). C1~C3은 그대로 |
| 같은 파일 123~132 `package_test_issue` | 테이프 짝, 가져온 모델은 CHIT만 | 128(`msg = IMPORTED_UNSUPPORTED_MSG`) 다음에 `elif` 한 갈래(§3.4)(C1) |
| 같은 파일 132 다음 | — | `COMPRESSION_TESTS`·`COMPRESSION_UNSUPPORTED_MSG`·`COMPRESSION_ONLY_MSG`·`MIXED_SPECIMEN_MSG`·`mixed_package_text(pkgs)`(함수 뒤에 두어 T3가 고친 108~129를 건드리지 않는다)(C1) |
| 같은 파일 222~241 `Geometry`, 240 `tape` | 조립 형상 칸 | 240 다음에 `compression: CompressionAssembly \| None`(`OMIT_DEFAULT`)(C1) |
| 같은 파일 247 `validate_package`, 251 | 테이프는 시편 검사만 | 251 앞에 `if is_compression(pkg): return _validate_compression(pkg)` 두 줄(C1) |
| 같은 파일 435 `material_modes` | 일반 길이 층 모드를 본다 | 그대로 됨: 파생 층의 모드가 "plastic" |
| 같은 파일 657 `build_geometry`, 659 | 적층이 아니면 테이프 글 또는 가져온 모델 글 | 659를 `COMPRESSION_UNSUPPORTED_MSG if is_compression(pkg) else …`로(C1) |
| `domain/chit_spec.py` 238 `package_geometry_hash` | 테이프·가져온 모델·적층 | 254(`if pkg.blocks:`) 앞에 압축 갈래(§3.3)(C1) |
| `application/project_service.py` 166~167·176 `check_package_slot` | PKG↔테이프 ID 덮기 거절, 글의 "시편/PKG" | 비교를 시편 종류 셋(pkg·tape·compression)으로, 글에 "압축 시편"(C1) |
| 같은 파일 843 `update_package` | `what = "시편" if is_tape` | `is_specimen`으로(C1) |
| 같은 파일 875·881~886 `delete_package` | 테이프 시편만 지움, 탭 이름 "테이프 정적" | 875를 `is_specimen`으로, 881 앞에 압축 시편이면 "압축 탭의 대상 시편에서 먼저 끄세요"로 거절하는 두 줄(C1) |
| 같은 파일 1202 `fit_key_options` | `package_id`가 없으면 테이프 시편을 뺀다 | `not is_specimen(p)`(같은 재료 이름의 PKG 모드가 "plastic"으로 덮이지 않게)(C1) |
| `ui/pages/model_page.py` 57 `SIDES`, 78~80 `tab_side`, 155 `_has`, 181~183 종류 콤보, 205~218 쪽 단추, 367~369 `_tape_side()`(22곳에서 씀), 376~384 `_sync_side` | PKG \| 테이프 시편 두 쪽 | 셋째 쪽 "압축 시편"(§9.1)(C2) |
| 같은 파일 532·709·783·1217 | `is_tape`로 PKG 목록을 거름 | `is_specimen`(C2) |
| `ui/pages/method_panel.py` 133, `chit_panel.py` 461 `takes` | `not is_tape(package)` | `not is_specimen(package)`(C3) |
| `ui/pages/combo_tabs.py` 45 `package_makeup` | DCB·ENF | 압축 시편이면 모양 이름(원기둥·직육면체·원뿔대)(C2) |
| `ui/pages/stage_page.py` 250~266·334·355·412 | 테이프 단계면 테이프 시편만 | 압축 단계는 `package_test_issue(p, test) is None`인 것만. 테이프·PKG 줄은 글자 그대로(C3) |
| `ui/pages/verify_plan.py` 308~309, `application/verify_service.py` 199·222 | 테이프 시편·테이프 시험 제외 | `is_specimen`·`COMPRESSION_TESTS`도 뺀다(가상검증 범위 밖)(C3) |
| `ui/pages/test_data_page.py` 358·452 | 테이프면 `TAPE_CAPS`·"시편" | 압축이면 "시편", 머리글은 PKG와 같은 `CASE_CAPS`(C3) |
| `ui/run_data.py` 402 `is_tape_run` | 테이프 실행 카드 | 그대로 둔다: 압축은 PKG와 같은 F–δ 카드 |
| `ui/fit_keys.py` 35~50 `identifiability_warning` | 정적이면 "정적 굽힘으로는 …" | `kind.family == "compression"` 갈래(§9.3)(C3) |
| `agent/tools/plan.py` 288 `bounds_set` | 테이프 시편 재료를 후보에 넣는다 | 그대로 됨: 압축 재료 키는 PKG와 같은 이름 규칙 |
| `ui/pages/material_table.py` 96~114 `VIEWS` | "pkg"·"tape" 보기 | "compression" 보기 하나(§9.1)(C2) |
| `application/plan_builder.py` 211~213, `fit_advisor.py` 499·515 | 테이프 전용 | 그대로 둔다 |

**시험 종류 등록·목록 고정**

| 파일:줄 | 지금 | 처리(묶음) |
| --- | --- | --- |
| `domain/test_kinds.py` 195~203 `CHIT_IMPACT` 다음 | — | `COMPRESSION_STATIC` 정의(§5.1)를 203 다음에(C1, 등록 전) |
| 같은 파일 218 `BUILTIN_TEST_KINDS`, 224~226 `__all__` | 시험 다섯 | 끝에 하나(C3 마지막 커밋) |
| `application/recipe_links.py` 237~242 `_builtin_links` | bend·rig·tape | 끝에 `COMPRESSION_LINK`(C3 마지막 커밋) |
| 같은 파일 321 `_shared_package` 글 | "판·테이프 재료 이름을 맞추세요" | 압축 시편이면 "압축 시편의 재료 이름을 맞추세요"(테이프 글은 그대로)(C1) |
| 같은 파일 324~352 `plan_package` | `mixed_plan_text`만 | 343 다음에 `mixed_package_text`(D13) 한 갈래(C1) |
| `application/recipe_compiler.py` 43, 163 | `TapeRecipe` import, `RunPlan.tape_recipes` | 43 다음 import 한 줄, 163 다음 `compression_recipes`(`OMIT_DEFAULT`). 싣는 코드는 `plan_field`로 돌아 그대로 됨(C1) |
| `bootstrap.py` 35·92~93·173~175·280~281·301·303~304·573 | 테이프 서비스·플러그인·사용 중 검사 | §12의 자리에 한 줄씩(C1: 플러그인은 설명서가 켜졌을 때만 등록, 서비스·`links.attach`. C3: 설명서·연결 등록으로 켜짐) |
| `application/method_fields.py` 234 `METHOD_RULES` | bend·rig·tape | `_compression_rules()` 하나(C3). 시험이 `set(METHOD_RULES) == set(RECIPE_LINKS.kinds())`를 본다 |
| `application/recipe_library_kinds.py` 194~205·250, `ui/recipe_library_model.py` 244·251~252, `resources/test_recipes/builtin.yaml` 22 | 테이프 어댑터·이름표·기본 레시피 | 각각 끝에 하나(C3) |
| `application/project_templates.py` 41 `TEMPLATE_IDS`, 250~256 | 템플릿 넷 | `compression_static` 하나(C3) |
| `cli.py` 1409 `--kind choices=RECIPE_LINKS.kinds()` | 목록을 연결에서 읽는다 | 그대로 됨 |

**솔버**

| 파일:줄 | 지금 | 처리(묶음) |
| --- | --- | --- |
| `infrastructure/solvers/lsdyna/deck.py` 383~427 `build` | CHIT 분기 383, 테이프 GPU 거절 385, 테이프 덱 393~427 | 394 다음에 압축 분기(늦은 import, §6.2)(C1) |
| 같은 파일 163~181 `_output_mapping` | 굽힘: 압자 접촉 z × −1, 강체 z × −1 | 그대로(압축 매핑은 `compression_deck.output_mapping`) |
| `infrastructure/solvers/mock.py` 63~67 `_deck_payload`, 206~207 `_respond`, 520~528 `_mapping` | 테이프 payload·응답 | 67 다음 압축 payload, 207 앞 압축 응답(§7). `_mapping` 기본값(punch_force·punch_displacement)이 그대로 맞다(C1) |
| `infrastructure/solvers/lsdyna/gpu_output.py` | `c<i>_fz`·`rb<pid>_dz` 판독 | 그대로 됨 |
| `infrastructure/solvers/lsdyna/package_writer.py` `imported_cards` | 가져온 모델 카드 | C4에서 그대로 부른다 |

## 3. 압축 시편 — `domain/compression_spec.py`(새, IO 없음, `errors`·`friction`·`hashing`만 import)

### 3.1 DTO

```text
CompressionShape = Literal["cylinder", "box", "frustum"]
SHAPES = ("cylinder", "box", "frustum")
SHAPE_LABELS = {"cylinder": "원기둥", "box": "직육면체", "frustum": "원뿔대(위·아래 지름이 다름)"}
SHAPE_SIZES = {"cylinder": ("height_mm", "diameter_mm"),
               "box": ("height_mm", "length_mm", "width_mm"),
               "frustum": ("height_mm", "diameter_mm", "top_diameter_mm")}

@dataclass(frozen=True, slots=True)
class CompressionSpecimen:
    shape: CompressionShape = "cylinder"
    height_mm: float = 10.0          # H: 평판 사이 방향(z)
    diameter_mm: float = 10.0        # 원기둥 지름, 원뿔대 아랫면 지름(아래 평판에 닿는 면)
    top_diameter_mm: float = 8.0     # 원뿔대 윗면 지름(아랫면보다 커도 된다)
    length_mm: float = 10.0          # 직육면체 x
    width_mm: float = 10.0           # 직육면체 y
    material: str = "metal"          # 재료 이름(프로젝트 재료 키, ^[a-z0-9_]+$)
```

- `cleaned(spec) -> CompressionSpecimen`: 그 모양이 쓰지 않는 칸을 처음 값으로 되돌리고 정수를 실수로. 저장·해시는 늘 이것을 거친다(안 쓰는 칸의 옛 값이 파일에 남지 않게). 편집기는 모양을 바꿔도 화면이 열린 동안 칸 값을 기억한다.
- `default_specimen(shape) -> CompressionSpecimen`, `volume(spec) -> float`, `area_at(spec, z) -> float`, `footprint(spec) -> tuple[float, float]`(바닥·윗면 중 큰 쪽 외곽의 x·y).
- 좌표: 아랫면 중심이 원점, z = 0 아랫면, z = H 윗면.

### 3.2 검사

| 함수 | 내용(path = `package.compression.<칸>`) |
| --- | --- |
| `specimen_errors(spec) -> tuple[Issue, ...]`(저장을 막음) | 모양 값, 쓰는 치수가 유한한 양수이고 1000 mm 이하, 재료 이름 형식, 원뿔대의 작은 지름 ≥ 큰 지름 × 0.1("한쪽 지름이 너무 작아 요소가 찌그러집니다") |
| `specimen_warnings(spec) -> tuple[Issue, ...]`(저장은 됨) | H/D(직육면체는 짧은 변) > 2 "높이가 지름의 2배를 넘으면 휘어 꺾일(좌굴) 수 있습니다", < 0.5 "납작한 시편은 마찰 영향이 커서 항복 응력이 크게 보입니다", 원뿔대 위·아래 지름이 같음 "위·아래 지름이 같으면 원기둥을 고르세요", 원뿔대 옆면 기울기 > 30° "옆면이 많이 기울어 요소가 비뚤어집니다" |

### 3.3 저장·해시

- `PackageSpec(kind="compression", compression=spec)`. `__post_init__`이 늘 다시 만드는 파생값: `length_mm`·`width_mm` = `footprint`, `layers = (Layer("specimen", H, material, material_model="plastic"),)`. 만들 때는 `compression_package`만 쓴다(테이프 `tape_package`와 같은 규칙).
- `package_geometry_hash`: `content_hash({"kind": "compression", "compression": {"shape", "material", 그 모양의 SHAPE_SIZES 칸만(실수)}})`. 파생 층은 넣지 않는다.
- `_validate_compression(pkg)`: `pkg.compression`이 없으면 오류, 있으면 `specimen_errors`. 경고는 화면·도구가 `specimen_warnings`로 따로 읽는다.
- 재료카드: PKG와 같은 규칙(제한 없음). 테이프의 `_coupon_card_issue`는 압축 시편에 쓰지 않는다.

### 3.4 시험과 시편의 짝(`package_test_issue`에 더하는 한 갈래)

128 다음: `elif is_compression(pkg) != (test_id in COMPRESSION_TESTS) and not is_imported(pkg): msg = COMPRESSION_UNSUPPORTED_MSG if is_compression(pkg) else COMPRESSION_ONLY_MSG`.

| 시편 \ 시험 | 압축 | 굽힘·CHIT | 테이프 |
| --- | --- | --- | --- |
| 압축 시편 | 받음 | "압축 시편은 압축 시험에서만 씁니다 — PKG를 고르세요" | 지금 글(`TAPE_ONLY_MSG`) — T3가 고친 줄이라 건드리지 않는다(§14.3) |
| 적층 PKG | "이 시험에는 압축 시편이나 가져온 상세 모델을 고르세요" | 지금 그대로 | 지금 그대로 |
| 가져온 PKG | C1~C3: 지금 글(`IMPORTED_UNSUPPORTED_MSG`), C4부터 받음 | 지금 그대로 | 지금 그대로 |
| 테이프 시편 | 지금 글(`TAPE_UNSUPPORTED_MSG`) | 지금 그대로 | 지금 그대로 |

`tests/unit/test_package_kind_rules.py` `ALLOWED["domain/geometry.py"]`에 `'pkg.kind == "compression"'`을 더하고, "compression"도 "tape"처럼 상대가 `.kind`일 때만 본다(CHIT 하중 종류와 겹치므로).

## 4. 지그·메쉬

### 4.1 지그 DTO(`domain/compression_spec.py`)

```text
@dataclass(frozen=True, slots=True)
class CompressionMeshSpec:
    size_mm: float = 0.5               # 시편 요소 크기(평판 면 안 크기도 같다)

@dataclass(frozen=True, slots=True)
class CompressionJig:
    friction_static: float = 0.1       # 두 평판 ↔ 시편
    friction_dynamic: float | None = None   # None = 정지 마찰과 같음
    friction_decay: float = 0.0
    mesh: CompressionMeshSpec = CompressionMeshSpec()

@dataclass(frozen=True, slots=True)
class CompressionAssembly:
    specimen: CompressionSpecimen | None   # None = 가져온 모델(C4)
    jig: CompressionJig
    height_mm: float                   # 평판 사이 처음 거리 = 시편 높이
    footprint_mm: tuple[float, float]  # 시편 외곽 x·y(가져온 모델은 국소 좌표 bbox)
    platen_mm: float                   # 평판 한 변 = PLATEN_SCALE × max(footprint)
    platen_thickness_mm: float         # max(1.0, 2 × size_mm)
```

- 상수: `PLATEN_SCALE = 2.0`(부피 일정이면 지름이 2배가 되는 압하율 75 %까지 덮음), `MAX_REDUCTION = 0.7`, `MAX_ELEMENTS = 2_000_000`(테이프와 같음), `SLOW_ELEMENTS = 300_000`, 크기 범위 0.05~5 mm.
- 평판은 지그 프로필 칸이 아니라 시편에서 자동으로 정한다(G4). 평판 크기·두께 칸은 화면에 두지 않는다.
- `jig_errors(jig) -> tuple[Issue, ...]`: `friction_issues`의 오류, 크기 범위. `build_assembly(spec, jig) -> CompressionAssembly`(오류면 `INVALID_INPUT`과 issues). `assembly_warnings(asm) -> tuple[Issue, ...]`: `friction_issues`의 경고, 어림 요소 수 > `SLOW_ELEMENTS` "해석이 오래 걸립니다(어림 N개)", 가장 짧은 치수에 요소가 4개보다 적음 "요소가 너무 큽니다". 어림 요소 수 > `MAX_ELEMENTS`는 메쉬를 만들기 전에 오류(테이프와 같은 이유).

### 4.2 메쉬(`domain/compression_mesh.py`, 새)

- `estimate_elements(asm) -> int`(시편 검사가 요소 수 한도를 보므로 `compression_spec.py`에 둔다, C1 확인), `mesh_assembly(asm) -> MeshResult`, `check_compression_mesh(mesh, asm) -> tuple[CheckResult, ...]`, `PART_IDS = {"specimen": 1, "platen_bottom": 2, "platen_top": 3}`. 파트 역할: 시편 `"layer"`, 평판 `"jig"`.
- 직육면체: 구조 육면체, 칸 수 = ceil(치수 / size).
- 원기둥·원뿔대: `chit_mesh._disk(1.0, q, m, core_fraction)`(버터플라이 O-그리드, 점이 반지름에 비례 — 확인 301~345)의 단위 원을 높이마다 r(z) = r아래 + (r위 − r아래)·z/H로 늘린다. q = 사분면 둘레 / size(짝수, 최소 2), m = 링 두께 / size(최소 1), 층 수 = ceil(H / size). `_disk`·`_fix_orientation`만 `chit_mesh`에서 import한다(T3가 `rig_blocks.py`로 옮기면서 `chit_mesh`에서 다시 내보내므로 import 줄은 병합 전후 같다). `_axis`는 `chit_mesh`가 아니라 `domain/mesh.py`에 있고 쓰지 않는다. 검사 도우미(`scaled_jacobians`·`aspect_ratios`)는 `domain/mesh.py`에서 가져온다(C1 확인).
- 평판: 한 변 `platen_mm`, 두께 한 요소, 면 안 크기 = size. 아래 평판 윗면 z = 0, 위 평판 아랫면 z = H. 시편과 절점을 나누지 않는다.
- 세트: `specimen_skin`(시편 바깥 면 전체 — 많이 누르면 옆면이 평판에 접혀 닿으므로), `platen_bottom_face`, `platen_top_face`.
- 검사 이름: `jacobian_positive`, `aspect_ratio`(테이프 `check_tape_mesh`와 같은 기준), `platen_gap`(시편 아랫면·윗면과 평판 면의 높이 차 ≤ 1e-6 mm), `platen_margin`(평판이 시편 외곽 × 1/√(1 − MAX_REDUCTION)을 덮음). 화면 이름표는 패널의 `CHECK_LABELS`에 둔다(공용 `MESH_CHECK_KO`는 T3에만 있다).

## 5. 시험 종류와 시험 레시피

### 5.1 시험 종류(`domain/test_kinds.py`, 203 다음)

`COMPRESSION_STATIC = TestKind(test_id="compression.static@1", label="압축", model_tab="compression", model_tab_label="압축", jig_kind="compression_platen", default_jig="jig.compression.std@1", x_axis="displacement", rate="static", load_defaults=(("end_time", 0.03), ("velocity", 100.0)), end_time=end_time_by_displacement, curve_label="압축 F–δ", fit_keys=_STATIC_KEYS, objective="compression_curve_v1", gate_profile="compression_qualification_v1", role_metric="max_load", input_panel="compression", recipe_link="compression", mass_scaling=True, data_note="하중은 아래 평판(로드셀) 값, 변위는 위 평판이 내려온 거리입니다. 장비가 휜 양이 섞이면 처음 기울기(탄성계수)가 작게 나옵니다")`.

- `_STATIC_KEYS = (("static_e",), ("sigma_y", "etan"))`(155, G3). 경화식 계수는 기본 체크하지 않는다(사용자가 고름).
- 플러그인 `plugins/test_types/compression_static.py`: `tape_static.py`를 본뜬다. 지그 프로필 `jig.compression.std@1`(자리표시, `initial_gap_mm = 0`), `validate`는 `jig_overrides`·충격체를 거절, `setup`은 처방 속도, `profile()` 지표 stiffness·max_load·absorbed_energy.
- 목적·게이트 파일: `resources/profiles/objectives/compression_curve_v1.json`(곡선 `force_displacement`, 세 지표 가중 1·요구 10 %·도전 5 %, r2 0.5, `min_overlap_fraction` 0.5, `stiffness_fraction` 0.2), `resources/profiles/gates/compression_qualification_v1.json`(세 지표 10 %). 파일 이름으로 찾으므로 등록 코드는 없다.

### 5.2 DTO와 파일 — `application/compression_recipes.py`(새, `tape_recipes.py`를 본뜸)

```text
COMPRESSION_FOLDER = RecipeFolder("compression_recipes", …)     # tape_recipes의 TAPE_FOLDER와 같은 모양

@dataclass(frozen=True, slots=True)
class CompressionMethod:
    method_id: str
    jig: CompressionJig = CompressionJig()
    applies_to: tuple[str, ...] = ()
    note: str = ""
    library_ref: str = field(default="", metadata={OMIT_DEFAULT: True})

@dataclass(frozen=True, slots=True)
class CompressionRecipe:
    recipe_id: str
    method_id: str
    package: PackageSpec               # 압축 시편(C4부터 가져온 PKG도)
    package_geometry_hash: str
    jig: CompressionJig                # cleaned(마찰 정규화·정수 → 실수)
    mesh_fingerprint: str
    mesh_checks: tuple[CheckResult, ...]
    recipe_hash: str

@dataclass(frozen=True, eq=False, slots=True)
class CompressionPreview:
    package: PackageSpec
    assembly: CompressionAssembly
    mesh: MeshResult
    checks: tuple[CheckResult, ...]
    warnings: tuple[Issue, ...]
    ok: bool
```

- `compression_recipe_hash(package_hash, jig) = content_hash({"compression_recipe": package_hash, "mesh": jig.mesh, "friction": (fs, fd, dc)})`.
- `load_compression_recipe`, `changed_reason`, `_unfit_reason`(= `package_test_issue`), `compression_geometry(package, asm, setup) -> Geometry`(`jigs=()`, `flexure=None`, `compression=asm`).
- `CompressionRecipeLink(RecipeLink)`: kind `"compression"`, `id_field` `test_recipe_id`, `builds_model=True`, `plan_field="compression_recipes"`, `recompute_end_time=True`(데이터 끝 변위 / 속도), `auto_velocity=False`, `by_materials=True`, `rank_group` 빈 글, `noun="시편"`, `stale`·`check_compile`(§6.3)·`build_model`(`builder.cached` + 메쉬 지문 불일치면 `HASH_MISMATCH`)·`auto_load`·`for_package`. `COMPRESSION_LINK`.
- `CompressionRecipeService(MethodStore[CompressionMethod, CompressionRecipe])`: `new_method`·`method_issues`·`package_issues`·`generate`·`generate_combo`·`confirm_combo`·`case_for_condition`은 `TapeRecipeService`와 같은 이름·뜻.

## 6. 실행 연결

### 6.1 하중

키 `velocity`·`end_time`·`dt2ms`와 위 평판 질량 `mass`(D15, 비우면 강 밀도)를 쓴다. `mass`를 받으려고 설명서를 고칠 일은 없다: `validate_case`는 모르는 하중 키를 거절하지 않고, 저장 때 `set_case_loads`가 mass > 0을 본다(C1 확인). 플러그인 `validate`가 손으로 고친 파일의 mass ≤ 0을 막고("위 평판 질량은 0보다 커야 합니다(…) — 비우면 강 밀도로 계산합니다"), `setup`이 `LoadSpec.impactor_mass_t`로 넘긴다. 밀도 = mass / (platen_mm² × platen_thickness_mm), 덱 메타에 위 평판 질량·밀도를 적는다. 속도 기본 100 mm/s(실제 시험보다 빠른 준정적, G1), 종료 시간 = `end_time_by_displacement(x_first, x_last, v, 0)`(어댑터 `auto_load` = 끝 변위 / 속도)이고 데이터를 바꾸거나 속도를 고치면 다시 계산한다. 속도는 사람이 정하고(`auto_velocity` False), 직접 정한 종료 시간은 속도를 바꾸지 않는다. 새 열이 없어 저장 형식이 그대로다.

### 6.2 덱 — `infrastructure/solvers/lsdyna/compression_deck.py`(새)

- `deck.py` 394 다음: `if case.geometry.compression is not None:` → 함수 안에서 `from . import compression_deck` → `return compression_deck.build(self._files, case, bundle, request, target)`. 단위·메쉬 검사·`_check_lock`·재료 인코딩은 그 앞에서 이미 끝난다. 32의 import 줄은 T3가 고치므로 건드리지 않는다.
- `build`는 `deck.py` 395~427과 같은 순서로 `model.k`(잡 폴더면 `models/m-<sha12>/`에 나눠 씀)·`material.k`·`main.k`·메타를 쓴다(약 40줄 겹침은 T3 병합 뒤 정리, §14.3). 도우미는 `chit_deck`에서 가져온다(`STEEL`·`_check_ids`·`_check_lines`·`_contact`·`_f`·`_hdr`·`_row` — T3가 `rig_deck.py`로 옮기고 다시 내보냄). 파일 이름 상수와 잡 폴더 정규식은 `deck.py`를 import하면 순환이 되어 따로 둔다(C1 확인).
- `build`는 덱을 쓰기 전에 재료 법칙을 본다(`require_valid`: 접선계수 ≥ 탄성계수 → NUMERICAL_FAILURE, Mock과 같다). 그런 후보는 파일 없이 계산 실패가 된다(C1에서 더함).

| 카드 | 내용 |
| --- | --- |
| `*NODE`·`*ELEMENT_SOLID` | 시편 pid 1, 아래 평판 2, 위 평판 3 |
| `*PART`·`*SECTION_SOLID` | 시편·평판 모두 elform 1, 모래시계 카드 없음(LS-DYNA 기본값 — §14.2 ③에서 확인, C1 확인) |
| `*MAT_RIGID` | 아래 평판 CON1 7·CON2 7(고정), 위 평판 CON1 4·CON2 7(z만 움직임). E·ν와 아래 평판 밀도는 `STEEL`, 위 평판 밀도는 D15(mass / 부피, 비우면 `STEEL`) |
| 시편 재료 | `material.k`(인코더 MID, `*MAT_024`) |
| `*SET_SEGMENT` | `specimen_skin`, `platen_top_face`, `platen_bottom_face` |
| `*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE` | 순서 고정: 1 = 위 평판 면(슬레이브) ↔ 시편 바깥 면(마스터), 2 = 아래 평판 면 ↔ 시편. 마찰 = `friction_fields(fs, fd, dc)`. 슬레이브·마스터 배치는 굽힘 덱(`deck.py` 288~299)과 같다 |
| `*BOUNDARY_PRESCRIBED_MOTION_RIGID` | pid 3, dof 3, vad 0, lcid 1, sf = −v(굽힘 압자와 같음) |
| `main.k` | 테이프 덱과 같이 제어·출력·하중을 `main.k`에 둔다: `*CONTROL_TERMINATION`·`*CONTROL_TIMESTEP`(TSSFAC 0.9, DT2MS)·`*CONTROL_ENERGY`(2 2 2 2)·`*DATABASE_RCFORC`·`RBDOUT`·`GLSTAT`·`NODOUT`(간격 = 종료 시간/1000, 출력 형식 3 = ASCII와 binout)·`*DATABASE_HISTORY_NODE`(위 평판 절점 하나)·`*DATABASE_BINARY_D3PLOT`(종료 시간/20)·`*DEFINE_CURVE`·`*BOUNDARY_PRESCRIBED_MOTION_RIGID`·`*INCLUDE`. 바뀌는 것은 속도·종료 시간·DT2MS뿐(C1 확인) |

- `output_mapping(inp) -> OutputMapping`: `punch_force` = rcforc 접촉 2의 z × **+1**, `punch_displacement` = nodout 위 평판 절점(`track_node` = 위 평판 절점 중 가장 작은 ID)의 z × −1, `rigid_pid` = 3(GPU 판독기는 rbdout pid 3으로 읽는다), 곡선 `("force_displacement", "punch_displacement", "punch_force")`. 부호 근거: 위 평판은 굽힘 압자와 같은 자리라 같은 부호(−1, GPU 실파일로 확인된 규칙)이고, 아래 평판은 힘의 방향이 반대라 +1이다(가정, §14.2). rbdout이 아니라 nodout인 까닭: LS-DYNA 판독기의 binout 읽기는 rcforc·nodout·secforc만 되고 rbdout은 ASCII로만 읽혀, binout만 쓰는 MPP 실행에서 변위를 못 읽는다(C1 확인, 테이프 ENF 덱과 같은 방식).
- `tools/compression_decks.py`(새, `tools/tape_static_decks.py`를 본뜸): `deck`(모양·치수·마찰로 덱 폴더), `compare`(LS-DYNA 결과의 위·아래 하중 차이와 Mock 곡선 비교).

### 6.3 컴파일 검사(`domain/compression_case.py`, 새)

`load_issues(asm, law, load) -> tuple[Issue, ...]`. 어댑터 `check_compile`이 `specimen_warnings`·`assembly_warnings`와 함께 낸다. 경로는 `cases.<케이스>.load.end_time`(끝 변위·많이 누름)·`load.velocity`(준정적)·`load.dt2ms`(계산 단계 수)이고 글 앞에 "케이스 <ID>: "가 붙는다(C1 확인).

| 검사 | 기준 | 종류·글 |
| --- | --- | --- |
| 끝 변위 | v·t_end > 0.7 H | 오류 "끝 변위가 시편 높이의 70%를 넘습니다(끝 변위 N mm, 높이 H mm) — 데이터 끝을 줄이거나 높은 시편을 쓰세요" |
| 많이 누름 | > 0.5 H | 경고 "옆면이 평판에 접혀 닿기 시작합니다 — 결과는 확인 전입니다" |
| 준정적 | t_end < 50 × T1, T1 = 4H·√(ρ/E) | 경고 "누르는 시간이 시편이 떨리는 주기의 50배보다 짧아 관성 하중이 섞입니다 — 속도를 낮추세요" |
| 계산 단계 수 | t_end / (0.9·size·√(ρ/E)) > 5e6 | 경고 "계산 단계가 너무 많습니다(어림 N회) — 속도를 높이거나 시간 간격 늘리기(DT2MS)를 쓰세요" |

### 6.4 GPU·판정·결과

- GPU: 거절하지 않는다(D10). 실행 결과 화면에 테이프의 "확인 전"과 같은 표시를 단다(§14.2 확인 목록이 끝날 때까지).
- 판정·역할 검증: `role.compression.static@1`(시험 ID 묶음, `rank_group` 없음). 지표는 플러그인 `profile()`.
- 발행·리포트: 확정본이 모델을 만들므로 테이프와 같은 길(27c §2의 `publish_service.py` 194 처리)을 탄다. 고칠 곳이 더 나오면 C1에서 표에 더한다.

## 7. Mock(`infrastructure/solvers/mock.py` + `domain/compression_case.py`)

- `_deck_payload` 67 다음: `if g.compression is not None: return _compression_payload(case, payload)`(함수 안 늦은 import). payload 키 `"compression"` = {`assembly`(조립 형상: 시편·지그·평판), `load`(속도·종료 시간·위 평판 질량·DT2MS), `samples`}. 재료 값은 payload의 재료 칸에서 읽는다. 실제 덱 작성기와 같이 재료 법칙을 먼저 본다(NUMERICAL_FAILURE, C1 확인).
- `_respond` 207 앞: `if "compression" in d: return _respond_compression(d)`(파일 끝 새 함수). `_case_mapping`은 그대로(`_mapping("compression_platen")` = 기본 매핑, 배율 1).
- 식(`curve_of(asm, law, load) -> (δ, F)`):
  - 탄성 강성 k = E / ∫₀ᴴ dz / A(z)(원기둥·직육면체 EA/H, 원뿔대 πE·D아래·D위 / (4H)).
  - 소성: 참변형률 ε = ln(H / (H − δ)), εp = max(0, ε − σy/E), 현재 단면 A = V / (H − δ), 흐름 응력 σf(εp)(이선형 σy + E·Et/(E − Et)·εp, 경화식이 있으면 `hardening.law_from_params`), 마찰 보정 f = 1 + μ·d / (3(H − δ)), d = √(4A/π).
  - F = min(k·δ, σf·A·f). 모양 차이는 V·A(z)로만 들어간다(원뿔대의 먼저 항복하는 좁은 쪽은 무시).
  - 표본 δ = 끝 변위 × s², s는 0~1 등간격(앞쪽에 촘촘히). 등간격이면 짧은 탄성 구간(장비 휨이 없어 0.03 mm쯤)에 점이 모자라 처음 기울기를 못 잰다(C1 확인). 관측 밴드(201점 등간격)도 같은 문제가 있어, 시험 고정 장치의 데이터 끝 변위는 0.5 mm다(§14.3).
- C4 가져온 모델: 같은 부피·높이의 원기둥으로 보고, E는 부피 가중 평균, σy·Et는 연결 재료 중 가장 큰 부피의 재료.

## 8. 실물 모델(.k) — A안

| 기준 | A: 가져온 PKG를 압축이 받음 | B: [압축 시편] 모양 콤보에 "가져온 모델(.k)" |
| --- | --- | --- |
| 저장 형식 | 그대로(`kind="imported"`, `ImportedPackage`) | 압축 시편 안에 가져온 모델 칸이 하나 더 생기거나 kind가 하나 더 |
| 목록 노출 | PKG 목록에 보이고, 압축 탭 대상에 `package_test_issue`로 함께 보임 | 시편 목록에만 보임. 같은 .k를 CHIT에도 쓰려면 두 번 가져옴 |
| 재사용 | 가져오기 패널·장착면 찾기·검사·`package_writer.imported_cards`·`local_frame` 그대로 | 가져오기 패널(큰 화면)을 시편 쪽에 하나 더 두거나 옮겨야 함 |
| 화면 혼란 | 압축 시편 편집기에 안내 한 줄이 필요 | 시편 설계 탭에 가져오기 화면이 둘 |
| 고칠 곳 | `IMPORTED_TESTS` 한 줄, 압축 메쉬·덱·Mock의 가져온 모델 길 | 위 전부 + 저장 갈래·해시·판정 함수·도구 칸 |

**권고: A.** 근거는 위 표의 저장 형식·한 곳 수정·CHIT와 같은 모델 재사용이다. 사용자가 "압축 시편 쪽에서 .k를 고르고 싶다"고 하면 B 대신 압축 시편 편집기의 안내 줄에 [PKG 쪽에서 가져오기] 바로 가기 하나만 더한다.

C4(T3 PR A 병합 뒤 — `chit_mesh`·`chit_deck` 도우미가 옮겨지는 중이라):
- `IMPORTED_TESTS`에 `"compression.static@1"`, `IMPORTED_UNSUPPORTED_MSG`를 "가져온 상세 모델은 소형충격(CHIT)과 압축 시험에서 씁니다 — 굽힘에는 파라미터 적층 PKG를 쓰세요"로(고정한 시험 `test_tape_coupon.py` 150~165도 함께 고친다).
- 압축 방향 = 장착면 수직. 장착면(`ImportedPackage.mount`)이 아래 평판에 닿고 `local_frame`이 장착면을 z = 0에 둔다. 위 평판 처음 높이 = 국소 좌표 z 최대(`LocalFrame` 높이). `CompressionAssembly.specimen = None`, `footprint_mm` = 국소 bbox.
- 메쉬: 원본 메쉬는 `ModelBuilder(package_mesh=package_mesh_loader(files))`로 읽고(CHIT와 같은 길, `chit_mesh._mesh_imported` 709 참고), 평판만 만든다. `specimen_skin` = 원본 바깥 면 전체(`boundary_faces`). 검사: `platen_gap`은 장착면 쪽만 정확히 0이고 위쪽은 가장 높은 점 기준.
- 덱: 원본은 `package_source_rel`로 읽고 `package_writer.imported_cards(source, name, ids, imp)`로 단면·재료(keep)·세트·안쪽 접촉을 쓴다. 평판·평판 접촉·처방 운동은 §6.2와 같다.
- 화면: 압축 탭 대상 목록에 가져온 PKG가 "가져온 모델"로 함께 보인다(`package_makeup` 그대로). 압축 시편 편집기 안내: "실물 모델(.k)은 PKG 쪽의 '상세 모델 가져오기'로 가져오면 압축 탭에서 고를 수 있습니다".

## 9. 화면

### 9.1 시편 설계 탭 [PKG | 테이프 시편 | 압축 시편](C2)

- `SIDES`에 `"compression": "압축 시편"`, `TAPE_HINT`(58) 다음에 `COMPRESSION_HINT = "원기둥·직육면체·원뿔대 시편의 치수와 재료를 정합니다."`. `_has`에 `"compression"`.
- 쪽 단추 줄: 지금 쪽이 PKG가 아니거나 저장된 시편이 한 종류라도 있으면 보이고, 단추는 PKG + (저장된 것이 있거나 지금 보는) 시편 쪽만 보인다. 그래서 PKG만 있는 프로젝트는 줄이 없고, 테이프만 있는 프로젝트는 지금처럼 [PKG | 테이프 시편]이다.
- 종류 콤보(181~183) 넷째 항목 "압축 시편(원기둥·직육면체·원뿔대)": 고르면 압축 쪽을 연다(값은 앞의 것으로 되돌림, 테이프와 같음). 압축 시편을 받는 시험이 카탈로그에 있을 때만 넣는다(`tab_side`가 "compression"인 탭이 있을 때). 그래서 C2만 병합되면 화면이 그대로다.
- `_tape_side()` 22곳: 첫 커밋에서 "시편 쪽인가"(`_specimen_side()`)와 "지금 시편 편집기"(`_specimen_editor()` → `CouponEditor` 또는 `CompressionEditor`)로 나누기만 한다(테이프 화면 픽셀 불변). 둘째 커밋에서 압축 쪽을 더한다. `CompressionEditor`는 `CouponEditor`와 같은 신호·메서드(`edited`·`checked`·`materials_changed`·`opened`·`focused`, `coupon_id`·`saved`·`package`·`material_rows`·`sync_materials`·`reload`·`ids`·`show_first`·`check_now`·`tell`·`select_coupon`·`new/copy/delete_coupon`)를 가진다.
- `ui/pages/compression_editor.py`(새): 시편 ID 콤보·[새 시편]·[복사]·[삭제]·[시편 저장](테이프와 같은 줄), 모양 콤보(원기둥·직육면체·원뿔대), 치수 칸은 그 모양의 `SHAPE_SIZES`만 보임(높이 H, 지름 D 또는 아랫면 지름 D아래, 윗면 지름 D위, 길이 L, 폭 W), 재료 이름 칸, 검사 글. 재료 표는 공용 `MaterialTable`을 `set_view("compression")`으로.
- `MaterialTable.VIEWS["compression"]`: 늘 보이는 열 ρ·ν·E(static_e)·σy·Etan, 체크 칸 "경화식 열 보기"(HARDENING), 저장 단추 "시편 저장", 안내 "칸을 두 번 눌러 초기값(기준값)을 고치고 [시편 저장]을 누르면 저장됩니다. 경화식을 쓰면 Etan은 비웁니다."
- `ui/compression_diagram.py` `CompressionDiagram(VariableDiagram)`: 옆에서 본 면 + 위에서 본 면, 칸 포커스 → 그 치수선 빨강. 1280 × 720에서 잘리지 않는다.

### 9.2 압축 탭(C3)

- `ui/pages/compression_panel.py` `CompressionPanel(RecipeLibraryActions, ComboLinkState, MethodFlow, TestPanelFrame)`: `TapePanel`과 같은 뼈대. 단계 표시줄 = `combo_model.step_titles("시편")`("① 시험 조건", "② 대상 시편 검사", "③ 시편별 확정")로 테이프와 같다(조정자 글의 "① PKG · ② 미리보기·검사 · ③ 시험 레시피 확정"은 조합 없는 옛 틀 `recipe_steps.TITLES`다). 하위 탭: 지그·치수 | 케이스별 하중 | 대상 시편 | 시편별 확정 현황. `takes(pkg) = package_test_issue(pkg, COMPRESSION_STATIC.test_id) is None`.
- `ui/pages/compression_jig_editor.py` `CompressionJigEditor`: "평판↔시편 마찰" `FrictionBox`(기본 μs 0.1), "요소 크기 [mm]" 칸 하나. 평판 크기는 자동이라 칸이 없고 그림에 "평판: 시편의 2배, 자동"으로 적는다. 지그 그림은 `CompressionDiagram`에 평판을 더한 보기를 쓴다(새 그림 클래스 없음).
- `EMPTY_TEXT`: "압축 시편이 없습니다 — 시편 설계 탭에서 [압축 시편]을 만드세요". `CHECK_LABELS`: 야코비안(Jacobian) 양수, 요소 길이 비, 평판 간격, 평판 여유.
- `model_page.py`: `PANEL_FACTORIES["compression"] = CompressionPanel` 한 줄, `tab_side`에 압축 갈래 한 줄(그래서 `_pkg_hint` 글은 그대로다), 머리 주석 9("새 인장·압축 …" 공용 지그 패널)를 고친다.

### 9.3 변수 고르기(`ui/fit_keys.py`)

`kind.family == "compression"` 갈래: `static_e` "크로스헤드 변위면 장비가 휜 양이 섞여 탄성계수가 작게 나옵니다(신율계 데이터 권장)", 속도·파손 키 "정적 압축으로는 변형률 속도·파손 변수를 정할 수 없음", 경화 키 "압축 하중이 항복을 넘어야 정해지고, 마찰이 크면 경화가 크게 보임". 기본 체크는 `fit_keys` 그대로(§14 질문 1).

### 9.4 4~6번

- 4번 시험 고르기에 "압축" 한 줄(설명서에서 자동). 압축 단계의 대상 목록은 §2의 `stage_page.py` 처리.
- 6번 결과는 PKG와 같은 F–δ 카드다. 공칭 응력–변형률(F/A₀, δ/H) 보기는 제안만 한다(다음 단계).

## 10. 라이브러리·템플릿·도움말·CLI(C3)

- 라이브러리: `CompressionLibraryKind`(`TapeLibraryKind`를 본뜸, 지그·마찰·메쉬만 저장), `RECIPE_LIBRARY_KINDS` 끝에 하나, `VALUE_LABELS["compression"]`, `builtin.yaml`에 `compression_std`(μs 0.1, size 0.5, 속도 100 mm/s).
- 템플릿 `compression_static` "압축 탄소성 피팅(원기둥·직육면체)": 시편 둘(원기둥 D10·H10, 직육면체 10 × 10 × 15, 같은 재료 `metal`), 케이스 둘(Mock 가짜 곡선), 단계 하나(static_e·sigma_y·etan), 실행 프로필 `mock_test`, 최적화 `adaptive_lhs@3` 평가 40회 안팎. 되찾기 기준(가정): 가짜 곡선을 만든 값에서 σy·Etan 5 % 안, E 10 % 안. C3에서 재서 문서에 적는다. 기존 템플릿 바이트(`v2_template_bytes.json`)는 그대로.
- 도움말(`stage24-help.md` 규칙): `features.yaml`에 `ModelPage.side_buttons.compression`, `CompressionEditor.{shape,height,diameter,top_diameter,length,width,material,new_btn,copy_btn,delete_btn,save_btn}`, `CompressionJigEditor.{friction,mesh_size}`, 공용 id 목록(`load_save_btn`·`check_table`·`issue_*`)에 `CompressionPanel.*`. `guide.yaml`에 압축 한 단락(하중·변위 위치, 마찰, 많이 누를 때). `changelog.yaml` 맨 위에 "- 추가: 압축 시험(위·아래 평판, 마찰) — 원기둥·직육면체·원뿔대 시편, 가져온 상세 모델(.k)은 C4 병합 때 한 줄 더".
- CLI: 연결 종류가 `RECIPE_LINKS`에서 오므로 고칠 곳 없음.

## 11. 에이전트 도구

- C2: `package_get`이 압축 시편에 `compression` 칸(모양·치수·재료)을 낸다(`agent/tools/model.py` 186~207, `_compression_row`). `package_patch`가 `compression` 객체를 받는다(`_COMPRESSION_ITEM` 스키마: `shape` enum 셋, 치수 칸, `material`, 준 칸만 바뀜; 압축 시편이 아니면 "PKG <id>는 압축 시편이 아닙니다"). 스키마 모양이 바뀌므로 `TOOLSET_VERSION` 마이너 하나(지금 0.11.0 → 병합 때의 다음 마이너), 스냅숏 `tests/fixtures/agent_toolset_snapshot.json`과 호환 시험을 고친다. 도구 수 51은 그대로.
- C3: `method_get`·`method_patch`·`case_add`는 `METHOD_RULES`의 `_compression_rules()`(칸 `friction_static`·`friction_dynamic`·`friction_decay`·`mesh.size_mm`, 한계 §4.1)로 다룬다. `model_preview`는 `generate_combo`로 그대로 된다. 설명 글(`model.py` 505·562, `recipe_library.py` 109)에 "compression 압축". 설명만 바뀌면 버전 그대로이고(`agent/compat.py`가 설명을 모양 비교에서 뺌), 스키마 모양이 바뀌면 마이너 하나 더.
- 시편을 만드는 도구는 만들지 않는다(27c와 같음: 사람이 시편 설계 탭에서 만든다).

## 12. T3 브랜치와 겹치는 공용 파일

T3 = 30a51a9..f80101c(32커밋). T3는 `ui/`·`agent/`·도움말·`method_store.py`·`method_fields.py`·`recipe_library_kinds.py`·`project_templates.py`·`package_import`·`verify_service.py`를 아직 고치지 않았다. 다만 T3 계약(`stage28-tape-impact.md` §B2~B5)이 PR B에서 `model_page`·`material_table`·`combo_tabs`·`test_data_page`·`stage_page`·`fit_keys`·`run_data`·등록 줄·`agent/**`·`method_fields`·`recipe_library_kinds`·`builtin.yaml`·`recipe_library_model`·`project_templates`·`cli`·도움말 yaml 셋을 고친다고 적었다 → C2·C3는 T3 PR B와 같은 파일을 만진다.

| 파일 | 우리 수정(어떻게) | T3 수정 | 충돌 |
| --- | --- | --- | --- |
| `domain/geometry.py` import | 9 앞에 `from .compression_spec import …` 한 줄 추가 | 15에 import, 17~19 TYPE_CHECKING | 낮음 |
| 같은 파일 `PackageSpec` 75 | 칸 한 줄 추가 | 75 다음에 `frame` | **확실(쉬움: 두 줄 다 둠)** |
| 같은 파일 `__post_init__` 77~85 | 압축 갈래 추가 | 다시 씀 | **확실(쉬움: 갈래 둘 다 둠)** |
| 같은 파일 90·105 다음 | 함수 추가 | 90 다음 `frame_package`·`tape_material_of` | 90 쪽 **중간**(105 쪽 낮음). 압축 함수는 105 다음에 몰아 둔다 |
| 같은 파일 128 다음, 132 다음 | `elif` 한 갈래 추가, 상수·함수 추가 | 111~128 다시 씀 | 128 쪽 **중간**(T3 바뀐 줄과 두 줄 떨어짐), 132 쪽 낮음 |
| 같은 파일 `Geometry` 240 | 칸 한 줄 추가 | 240 다음 `dupont` | **확실(쉬움)** |
| 같은 파일 251·659 | 분기 두 줄·글 한 줄 | 289~360 | 없음 |
| `domain/chit_spec.py` 254 앞 | 해시 갈래 추가 | 238~249 | 낮음 |
| `domain/test_kinds.py` 203 다음 / 218 / 224~226 | 정의 추가 / 튜플 끝 / `__all__` 끝 | 63~68 칸, 216 다음 `TAPE_IMPACT`, 218·226 | 정의 없음, 218·226 **확실(쉬움)** |
| `application/recipe_compiler.py` 43 다음 / 163 다음 | import 한 줄 / 칸 한 줄 | 38 import, 163 다음 칸 둘 | 43 낮음, 163 **확실(쉬움)** |
| `application/recipe_links.py` 237~242, 321, 343 | 등록 줄, 글 갈래, 섞기 갈래 | 71·80(CompileScope) | 없음 |
| `application/project_service.py` import 23~25 | 23 앞에 `from ap_pkg_matfit.domain.geometry import is_compression, is_specimen` 새 줄(묶음 import 24는 건드리지 않는다) | 24에 `tape_material_of`, 35 줄 지움 | 낮음(24를 고치면 **확실**) |
| 같은 파일 166~167·176·843·875·881·1202 | 갈래·글 | 180~191·855~866·883~886·1142 | 176 낮음(T3는 180부터 — 176은 글만 바꾸고 줄을 나누지 않는다), 881 낮음(T3는 882 다음), 나머지 없음 |
| `bootstrap.py` | 35 다음 import(`cohesive_check` 다음), 92~93 사이 플러그인 import, 175(`reg.register("material", …)`) 다음에 "설명서가 켜졌을 때만 등록" 두 줄(T3의 `TapeImpact`와 같은 모양, 173 튜플은 건드리지 않는다), 304 다음에 서비스 만들기·`attach_run_usage`·`links.attach(COMPRESSION_LINK.kind, …)` 세 줄(281의 `links` 딕셔너리와 301은 건드리지 않는다), 573 다음 `links.attach` 한 줄 | 44 다음·93 다음·174 다음·282~285·301 다음·570~571 | 낮음(모두 한 줄 이상 떨어짐) |
| `infrastructure/solvers/lsdyna/deck.py` 394 다음 | 분기 세 줄 | 385, 392 다음 | 낮음(두 줄 떨어짐) |
| `infrastructure/solvers/mock.py` 67 다음, 207 앞, 파일 끝 | 분기 한 줄씩, 함수 | 64 docstring, 91 다음, 208 다음, 265 다음 | 207 **중간**(T3는 208 다음 — 207 앞에 넣으면 한 줄 떨어짐) |
| `docs/contracts/README.md` | 27 C 다음 줄 | 27 C 다음 28 줄 | **확실(쉬움: 28 다음에 29)** |
| C2·C3의 화면·등록·도구·도움말 파일 | §9~§11 | T3 PR B(아직 없음) | **높음**: 특히 `model_page.py`(22곳 나누기), `material_table.py`, `TOOLSET_VERSION`·스냅숏, `changelog.yaml` 맨 위 |

순서 권고: C1은 지금 T3와 함께 진행한다(겹침은 위의 쉬운 것뿐). C2·C3는 T3 PR B 병합 뒤에 시작하거나, 먼저 하면 `model_page.py` 나누기 커밋을 T3 쪽에 먼저 넘겨 같은 바탕에서 고친다. C4는 T3 PR A 병합 뒤.

## 13. PR과 구현 묶음

C1·C2는 혼자 병합돼도 화면에 압축이 나타나지 않는다(C2의 종류 콤보 항목은 압축 시험이 등록돼야 보인다, §9.1). `COMPRESSION_STATIC`을 `BUILTIN_TEST_KINDS`에, `COMPRESSION_LINK`를 `_builtin_links`에 넣는 일은 C3의 마지막 커밋이고, 그 전의 시험은 등록·해제하는 pytest 고정 장치로 돌린다(27c와 같음).

| PR | 파일(새 *) | 새 시험 | 지킬 기존 시험 | 완료 기준 |
| --- | --- | --- | --- | --- |
| **C1 백엔드(숨김)** | `domain/compression_spec.py`*·`compression_mesh.py`*·`compression_case.py`*, `plugins/test_types/compression_static.py`*, `application/compression_recipes.py`*, `lsdyna/compression_deck.py`*, 프로필 json 2*, `tools/compression_decks.py`*; `package_import.py`, `geometry.py`, `chit_spec.py`, `test_kinds.py`(정의만), `recipe_compiler.py`, `recipe_links.py`, `project_service.py`, `deck.py`, `mock.py`, `bootstrap.py`(서비스) — 약 20 | `unit/test_compression_spec.py`, `test_compression_mesh.py`, `test_compression_deck.py`, `test_compression_case.py`, `test_compression_kind.py`, `test_compression_independence.py`; `integration/test_compression_recipes.py`, `test_compression_run.py`, `test_compression_solver.py` — 9 | `unit/test_legacy_goldens.py`, `test_legacy_chit_goldens.py`, `test_recipe_compiler.py`, `test_tape_*.py` 전부(특히 `test_tape_deck.py`·`test_tape_coupon.py`·`test_tape_static_kind.py`·`test_tape_independence.py`), `test_package_kind_rules.py`(ALLOWED 한 줄), `test_layering.py`, `test_module_independence.py`, `test_test_kinds.py`; `integration/test_nondefault_snapshot.py`, `test_knowledge_hash_invariance.py`, `test_tape_run.py`, `test_tape_*.py` 전부 | 저장·해시(모양별 쓰는 칸만)·`cleaned` 왕복, 짝 표(§3.4) 전 칸, 세 모양 메쉬 검사 통과·요소 수 어림 ±10 %, 덱 = `tools/compression_decks.py` 결과와 같은 바이트(두 번 만들어도 같음), 채널 부호, 컴파일 검사 네 글, Mock 피팅 → 합격 → 확정 → 발행(등록 고정 장치), 섞인 계획 거절, PKG·테이프 저장 파일·계획 해시·덱 golden 불변, `python3.11 tools/ci/check_syntax.py` 통과(이 도구는 저장소에 있다 — C1 확인) |
| **C2 시편 설계 탭** | `ui/pages/compression_editor.py`*, `ui/compression_diagram.py`*; `model_page.py`, `material_table.py`, `combo_tabs.py`, `agent/tools/model.py`, `agent/__init__.py`, 스냅숏 json, `features.yaml`, `changelog.yaml` — 약 10 | `ui/test_compression_tab.py`, `integration/test_agent_tools_compression.py` — 2 | `ui/test_coupon_tab.py`, `test_six_tabs.py`, `test_tape_*.py`, `test_help.py`, `test_ui_terms_leftover`·`test_ui_terms_stored`; `unit/test_help_content.py`; 에이전트 스냅숏 시험(`test_cli`·`test_agent_e2e_a2`·`test_agent_mcp`·`test_agent_tools_r0`·`test_agent_schema_rules`·`test_agent_workspace`·`test_agent_compat`·`test_agent_schema_export`) | (등록 고정 장치로) 모양 바꾸기 → 칸 바뀜 → 저장·복사·삭제, 검사 글, 1280 × 720. 고정 장치 없이는 PKG만·테이프만 프로젝트의 시편 설계 탭 픽셀 불변(종류 콤보 항목도 없음). `package_get`·`package_patch` 왕복, 컴파일 확인 |
| **C3 압축 탭·켜기** | `ui/pages/compression_panel.py`*·`compression_jig_editor.py`*; `model_page.py`, `method_panel.py`, `chit_panel.py`, `stage_page.py`, `verify_plan.py`, `test_data_page.py`, `ui/fit_keys.py`, `verify_service.py`, `test_kinds.py`·`recipe_links.py`(등록 줄), `bootstrap.py`, `method_fields.py`, `recipe_library_kinds.py`, `builtin.yaml`, `ui/recipe_library_model.py`, `project_templates.py`, `agent/tools/{model,recipe_library}.py`, 도움말 yaml 셋, `docs/decisions.md` — 약 25 | `ui/test_compression_panel.py`, `test_compression_flow.py`, `test_compression_screens.py`; `integration/test_compression_template.py`, `test_compression_library.py` — 5 | C2의 목록 + `unit/test_tape_static_kind.py` 50~59(연결 목록 고정 → 새 값으로), `test_test_kinds.py` 85·117·243, `ui/test_recipe_link_ui.py` 100, `ui/test_model_test_tabs.py` 37, `integration/test_project_templates.py` 18·25, `test_recipe_library.py` 1063, `test_agent_tools_method.py` 104 | 템플릿 → Mock 피팅 → 합격 → 결과 확정이 화면과 MCP에서 각각 끝까지, 되찾기 기준(§10), [+ 시험] → 압축 탭, 시편 없음 안내, 기존 템플릿 바이트·PKG 화면 갈무리 불변(의도한 차이: [+ 시험] 메뉴·4번 시험 고르기 항목 하나, 시편 설계 탭 종류 콤보 항목 하나), 컴파일 확인 |
| **C4 가져온 모델 압축**(T3 PR A 뒤) | `geometry.py`(`IMPORTED_TESTS`·글), `compression_mesh.py`, `compression_deck.py`, `compression_recipes.py`, `compression_case.py`, `compression_panel.py`, `compression_editor.py`(안내), `changelog.yaml` — 약 8 | `integration/test_compression_imported.py`, `unit/test_compression_imported_mesh.py` — 2 | `unit/test_tape_coupon.py` 147~165(고정 글 → 새 글), CHIT 가져온 모델 시험 전부(`integration/test_package_import*.py`, `test_legacy_chit_goldens.py`) | 가져온 PKG가 압축 탭 대상에 보이고 확정·실행, 장착면 = 아래 평판, 원본 카드 keep, CHIT 덱 golden 불변 |

## 14. 위험과 가정

### 14.1 조정자 가정(G1~G11)과 바뀌면 고칠 곳

| 가정 | 이 문서의 결정 | 바뀌면 고칠 곳 |
| --- | --- | --- |
| G1 준정적만, 종료 시간 = 끝 변위 / 속도 | §6.1 | 고속이면 새 시험 `compression.impact@1`(설명서 하나 + Mock·지표) |
| G2 F = 아래 평판, δ = 위 평판, 휨 보정 없음 | D7, §6.2 매핑 | `compression_deck.output_mapping`과 Mock 한 곳. 휨 보정이면 지그에 장비 강성 칸 하나(직렬 스프링) |
| G3 `plastic_erosion@1` 탄소성, `_STATIC_KEYS` | D9, §5.1 | 설명서 `fit_keys`, `__post_init__`의 층 모드 |
| G4 강체 평판·자동 크기·같은 마찰·간극 0 | D6·D8, §4 | 위·아래 다른 마찰이면 `CompressionJig`에 칸 셋과 `FrictionBox` 하나 더, 덱 접촉 2의 마찰 |
| G5 시편 셋·재료 하나·kind 하나 | D2, §3 | `SHAPES`·`SHAPE_SIZES`·메쉬 갈래 |
| G6 .k = 가져오기 재사용 | D3, §8 A안 | B안이면 §8 표의 B 열 전부 |
| G7 구조 육면체·O-그리드·검사 재사용 | §4.2 | `compression_mesh` 하나 |
| G8 시험 하나·전용 패널·`builds_model` | D1·D4, §5 | 설명서와 어댑터 |
| G9 새 덱 작성기·Mock 해석식·GPU | §6.2·§7, D10 | `compression_deck`·`mock`·`deck.py` 분기 한 곳 |
| G10 공용 도구로 다룸 | §11 | `METHOD_RULES` 한 줄·`package_patch` 칸 |
| G11 템플릿·라이브러리 하나씩·도움말 | §10 | `project_templates`·`builtin.yaml` |

### 14.2 위험

- **마찰과 장비 휨이 값을 바꾼다.** 배럴링은 마찰에 크게 좌우되고(Siebel 보정 1 + μd/(3H)), 크로스헤드 변위는 장비 휨을 포함해 E가 작게 나온다. 곡선은 잘 맞아도 E·σy가 틀릴 수 있다. 화면 글(§9.3)과 데이터 안내(`data_note`)로 줄이지만 합격 기준으로는 못 거른다.
- **LS-DYNA로 아직 돌려 보지 않았다.** 확인 목록: ① rcforc 접촉 2의 z 부호(+1 가정) ② 같은 면에 둔 고체 접촉의 처음 관통 0 ③ 50 % 압하에서 모래시계 에너지 < 내부 에너지 10 %(GLSTAT) ④ 위·아래 하중 차이 < 5 %(준정적) ⑤ GPU에서 `c2_fz`·`rb3_dz`가 LS-DYNA와 같음 ⑥ 옆면 접힘(70 % 압하) 때 접촉 안정 ⑦ nodout 위 평판 절점 z 부호(−1)와 `_ID` 접촉의 rcforc 행 번호 = 접촉 ID ⑧ 100 mm/s에서 위 평판 질량을 넣었을 때 관성 하중(`tools/compression_decks.py compare`가 위·아래 하중 차이와 끌려가는 ½mv²를 뺀 운동 에너지를 본다). 부호가 틀리면 `compression_deck`의 상수만 고친다. 그전까지 실제 솔버 결과는 "확인 전"이다.
- **`model_page.py` 세 쪽 나누기**(22곳)가 테이프 화면을 바꾸거나 T3 PR B와 크게 겹친다. 첫 커밋을 옮기기만 하는 커밋으로 하고 테이프 화면 갈무리를 먼저 비교한다.
- **가져온 모델 길이 복잡하다**(ID 계획·원본 카드 keep·바깥 면 전체 접촉, 요소 수 제한 없음). C4로 떼고, 요소 수 어림이 `MAX_ELEMENTS`를 넘으면 미리보기 전에 막는다.
- **질량 배율과 속도**: 100 mm/s·DT2MS는 관성 하중을 섞을 수 있다. §6.3의 준정적 경고가 유일한 방어다.

### 14.3 남는 정리(T3 병합 뒤)

- `package_test_issue`에서 압축 시편을 테이프 시험에 넣을 때 나오는 글이 "PKG는 …"이다(T3가 고친 줄이라 지금은 건드리지 않는다).
- `compression_deck.build`와 `deck.py` 395~427의 파일 쓰기 겹침(약 40줄)을 도우미 하나로 뺀다.
- `IMPORTED_UNSUPPORTED_MSG`의 "impact.chit@1에서만" 글(C4에서 고침).
- Mock 곡선은 장비 휨이 없어 탄성 구간이 아주 짧다. 데이터 끝 변위가 길면 밴드(201점)에서 처음 기울기(최대 하중 20 % 아래 점 3개 이상)를 못 재 `stiffness`가 판정 불가가 된다. 시험 고정 장치는 끝 변위 0.5 mm로 피한다. 실제 데이터는 휨이 섞여 탄성 구간이 길어 덜하다(가정) — C3에서 템플릿 예시를 만들 때 다시 본다.

### 14.4 사용자에게 물을 것(결과를 바꾸는 것만)

1. 시험기 변위는 크로스헤드 값인가, 신율계(시편에 붙인 변위계) 값인가? 권장: 크로스헤드면 탄성계수(static_e)를 기본 체크에서 빼고 입력값을 쓴다. 섞인 장비 휨을 E가 떠안아 E가 작게 나오고 항복 위치도 밀린다.
2. 마찰계수는 아는 값을 넣는가, 피팅으로 함께 찾아야 하는가? 권장: 입력값(기본 0.1)으로 두고 피팅하지 않는다. 마찰을 찾으려면 높이/지름 비가 다른 시편 둘이 필요하고 마찰이 재료 변수처럼 탐색돼야 해 범위가 커진다.
3. 실물 모델(.k)은 지금처럼 PKG 쪽 "상세 모델 가져오기"로 가져와 압축 탭에서 고르는 방식(A안)이고 T3 병합 뒤(C4)에 켜도 되는가? 권장: 그렇게 한다. 압축 시편 쪽에 가져오기 화면을 하나 더 두면 같은 화면이 둘이 된다.

## 15. 구현 때 `docs/decisions.md`에 쓸 문장(앞에 "단계 29: "를 붙인다)

- 압축은 시험 종류 하나 `compression.static@1`로 하고 원기둥·직육면체·원뿔대는 시편이 정한다 · 테이프 DCB·ENF와 같은 방식이고 고속 압축이 같은 계열에 설 수 있게.
- 압축 시편은 시편 종류 `compression` 하나이며 시험과 시편의 짝은 `package_test_issue`만 정한다 · 판정 함수가 흩어지지 않게.
- 실물 모델(.k)은 PKG의 상세 모델 가져오기를 그대로 쓰고 압축 시험이 그 PKG를 받는다 · 저장 형식과 가져오기 화면을 하나로 두고 CHIT와 같은 모델을 쓰게.
- 요소 크기는 시험 레시피(방법)에 둔다 · 굽힘·테이프와 같은 자리이고 시편 해시가 메쉬로 바뀌지 않게.
- 평판은 강체 고체 요소 한 겹을 시편 면에 맞붙인다 · 고체 접촉은 두께가 0이라 처음 관통 없이 변위 원점이 맞음.
- 하중은 아래 평판 반력, 변위는 위 평판 이동량이다 · 시험기의 로드셀·크로스헤드와 같은 자리.
- GPU 프로필은 압축을 받고 결과를 "확인 전"으로 표시한다 · 쓰는 키워드가 GPU가 받는 굽힘 덱 안에 있음.
- 위 평판 질량은 케이스 하중 `mass`로 받고, 위 평판 `*MAT_RIGID` 밀도 = 질량 / 위 평판 부피로 정한다(비우면 강 밀도) · 사용자 요구이고, 평판 크기를 바꾸지 않고 질량만 맞추게(C1에서 더함).
- 위 평판 변위는 rbdout이 아니라 위 평판 절점 하나의 nodout으로 읽는다(GPU 판독기는 강체 번호로 rbdout을 읽는다) · 판독기가 binout에서 rbdout을 읽지 못해 binout만 쓰는 MPP 실행에서 변위가 빠짐(C1에서 더함).
