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

**이번에 하지 않는 것**: 변형률 속도에 따른 항복 증가를 기본으로 켜는 일(충격 압축 시험 자체는 §16 C1b, 고를 수 있는 속도 항은 §17 C1c), 장비 휨(컴플라이언스) 보정, 고무·폼(초탄성·저밀도 폼 재료), 대칭(1/4·1/8) 모델, 변형체(탄성) 평판, 위·아래 다른 마찰, 압축 시편의 가상검증, 시편을 만드는 에이전트 도구, 공칭 응력–변형률 보기(§9.4 제안만), 압축 시편과 PKG 시험을 한 계획에 섞기.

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
| D15 | **위 평판 질량**(사용자 12-24 "윗지그 압축 속도랑 질량도 넣자. 부피를 가지고 밀도로 조절해도 되고"): 케이스 하중 키 `mass`(t, 화면 g)를 새로 받고, 위 평판 `*MAT_RIGID` 밀도 = mass / 위 평판 부피로 자동 계산한다. 비우면 `STEEL` 밀도(지금과 같음). 속도는 `velocity`. 준정적(처방 속도) 방식에서는 질량이 반력에 거의 들어가지 않는다는 한 줄 안내를 하중 칸 말풍선에 둔다 | 사용자 요구. 질량은 처음 속도로 누르는 충격 압축에서 뜻이 있다. 방식은 사용자 답 "케이스마다 두 방식 중 고르기"(D16, §16) — `compression.impact@1`(같은 압축 탭, rate dynamic, F–t, 위 평판 `*INITIAL_VELOCITY_RIGID_BODY`+처방 운동 없음)을 C1b로 더한다. C1의 `mass`·밀도 계산은 두 방식이 그대로 쓴다 |
| D16 | **충격 압축**(D15의 답): 같은 압축 탭·같은 확정본(시편 × 방법)에 시험 `compression.impact@1`("충격 압축", 지그 종류 `compression_impact`, x 축 시간(F–t), rate dynamic, 질량 필수, 위 평판은 처방 운동 없이 처음 속도)을 더하고 케이스마다 방식을 고른다. C1 시험의 표시 이름은 "준정적 압축". 목적·게이트는 새것(`compression_impact_v1`·`compression_impact_qualification_v1`) | §16. 덱·Mock은 하중 계획 종류 `LoadSpec.kind`, 연결 어댑터는 설명서 `x_axis`로 가르고 시험 ID로 가르지 않는다. 재료 모델에 변형률 속도 항이 없어 정적 확정 뒤 충격 단계가 찾을 수 있는 값은 dynamic_e뿐이다(§16.8·§16.14) |
| D17 | **속도 항 옵션**(C1c, 사용자 12-24 "기본은 단일 속도 단독피팅할래. 대신 속도항은 속도가 2개이상 하중커브면 옵션으로 할수는 잇게하고싶어", "압축이든 테이프든 … 선택이 통일성 잇어야해"): 기본은 한 속도 곡선의 카드(충격 압축 단계 하나·확정값 없음·σy·Etan·속도 항 없음), 속도 항(Cowper–Symonds `cs_c`·`cs_p` → `*MAT_024` C·P)은 테이프 고속 계약 §9.1의 공용 고르기("한 속도 카드 · v m/s" / "속도 항까지 · v1, v2 m/s", 같은 속도 1.15배, `lock_from`으로 구별)로 고른다. 압축의 바탕 단계는 준정적 압축이고 가장 느린 충격 속도는 쓰지 않는다. 값이 없으면 C·P 칸은 지금처럼 0.0이고 단위 표·후보 행에도 나타나지 않아 모든 덱·계획 해시 바이트가 그대로다. C1c는 재료 쪽, 공용 고르기·화면은 C3 | §17. 한 곡선으로는 항복 응력과 C가 서로 메워진다(Mock: σy ±10 %를 C가 곡선 차이 1 % 안으로 메움, §17.6). Cowper–Symonds는 기준 속도가 없어 가장 느린 충격 곡선을 정적 값으로 쓸 수 없다(같은 곳) |

## 2. 지금 코드 전수 표

grep으로 세고(`is_tape(`·`TAPE_TESTS`·`IMPORTED_TESTS`·`package_test_issue(`·`.kind ==`·`"tape"`·`TAPE_LINK`·`tape_recipes`), 의심스러운 곳은 읽어서 확인했다. "compression"이라는 글은 CHIT 하중 종류(`chit_spec.py` 17 `LoadType`, `rig_recipes.py` 451, `method_fields.py` 148, `mock.py` 425, `chit_deck.py` 305, `project_templates.py` 299, `recipe_library_kinds.py` 32)에도 쓰이므로 시편 종류는 반드시 `is_compression`으로 묻는다. 묶음 이름은 §13이다.

**시편 종류(kind)로 갈리는 곳**

| 파일:줄 | 지금 | 처리(묶음) |
| --- | --- | --- |
| `domain/package_import.py` 20·21 | `PackageKind`·`PACKAGE_KINDS` = layered·imported·tape | 끝에 `"compression"`(C1) |
| `domain/geometry.py` 61~85 `PackageSpec`, 75 `tape` 칸, 77~85 `__post_init__` | 테이프만 파생값을 다시 만든다 | 75 다음에 `compression: CompressionSpecimen \| None`(`OMIT_DEFAULT`), `__post_init__`에 압축 갈래(§3.3)(C1) |
| 같은 파일 88~90 `tape_package` | — | 90 다음에 `compression_package(package_id, spec)`(C1) |
| 같은 파일 93~105 판정 함수 | `is_layered`·`is_imported`·`is_tape` | 105 다음에 `is_compression`, `is_specimen`(= 테이프 또는 압축 시편)(C1) |
| 같은 파일 108 `IMPORTED_TESTS`, 109~110 글 | `("impact.chit@1",)`. 글은 `tests/unit/test_tape_coupon.py` 150~153이 글자 그대로 고정 | C4에서 두 압축 시험(`"compression.static@1"`·`"compression.impact@1"`)을 더하고 글을 고쳤다(§8). C1~C3은 그대로 |
| 같은 파일 123~132 `package_test_issue` | 테이프 짝, 가져온 모델은 CHIT만 | 128(`msg = IMPORTED_UNSUPPORTED_MSG`) 다음에 `elif` 한 갈래(§3.4)(C1). 그 갈래가 `not is_imported(pkg)`라 C4는 `IMPORTED_TESTS`만 고쳐 가져온 PKG가 두 압축 시험을 받는다 |
| 같은 파일 132 다음 | — | `COMPRESSION_TESTS`·`COMPRESSION_UNSUPPORTED_MSG`·`COMPRESSION_ONLY_MSG`·`MIXED_SPECIMEN_MSG`·`mixed_package_text(pkgs)`(함수 뒤에 두어 T3가 고친 108~129를 건드리지 않는다)(C1) |
| 같은 파일 222~241 `Geometry`, 240 `tape` | 조립 형상 칸 | 240 다음에 `compression: CompressionAssembly \| None`(`OMIT_DEFAULT`)(C1) |
| 같은 파일 247 `validate_package`, 251 | 테이프는 시편 검사만 | 251 앞에 `if is_compression(pkg): return _validate_compression(pkg)` 두 줄(C1) |
| 같은 파일 435 `material_modes` | 일반 길이 층 모드를 본다 | 그대로 됨: 파생 층의 모드가 "plastic" |
| 같은 파일 657 `build_geometry`, 659 | 적층이 아니면 테이프 글 또는 가져온 모델 글 | 659를 `COMPRESSION_UNSUPPORTED_MSG if is_compression(pkg) else …`로(C1) |
| `domain/chit_spec.py` 238 `package_geometry_hash` | 테이프·가져온 모델·적층 | 254(`if pkg.blocks:`) 앞에 압축 갈래(§3.3)(C1) |
| `application/project_service.py` 166~167·176 `check_package_slot` | PKG↔테이프 ID 덮기 거절, 글의 "시편/PKG" | 비교를 시편 종류 셋(pkg·tape·compression)으로, 글에 "압축 시편"(C1) |
| 같은 파일 843 `update_package` | `what = "시편" if is_tape` | `is_specimen`으로(C1) |
| 같은 파일 875·881~886 `delete_package`(단계 41에서 `SpecimenManager.delete`로) | 테이프 시편만 지움, 탭 이름 "테이프 정적" | 875를 `is_specimen`으로, 881 앞에 압축 시편이면 "압축 탭의 대상 시편에서 먼저 끄세요"로 거절하는 두 줄(C1) |
| 같은 파일 1202 `fit_key_options` | `package_id`가 없으면 테이프 시편을 뺀다 | `not is_specimen(p)`(같은 재료 이름의 PKG 모드가 "plastic"으로 덮이지 않게)(C1) |
| `ui/pages/model_page.py` 57 `SIDES`, 78~80 `tab_side`, 155 `_has`, 181~183 종류 콤보, 205~218 쪽 단추, 367~369 `_tape_side()`(22곳에서 씀), 376~384 `_sync_side` | PKG \| 테이프 시편 두 쪽 | 셋째 쪽 "압축 시편"(§9.1)(C2). 구현: 편집기·미리보기를 쪽 이름 사전(`_editors`·`_previews`)에 두고, `_tape_side()`는 테이프 전용 갈래(카드·빠진 재료 안내·기본 재료)에만 남겼다. `side_of(package)`, `tab_side`의 압축 갈래(시험이 모두 `COMPRESSION_TESTS`면 "compression")도 C2에서 했다 |
| 같은 파일 532·709·783·1217 | `is_tape`로 PKG 목록을 거름 | `is_specimen`(C2) |
| `ui/pages/method_panel.py` 133, `chit_panel.py` 461 `takes` | `not is_tape(package)` | `not is_specimen(package)`(C2에서 함: 압축 시편이 3점굽힘·소형충격 대상 목록에 끼지 않게) |
| `ui/pages/combo_tabs.py` 45 `package_makeup` | DCB·ENF | 압축 시편이면 모양 이름(원기둥·직육면체·원뿔대)(C2) |
| `ui/pages/stage_page.py` 250~266·334·355·412 | 테이프 단계면 테이프 시편만 | 압축 단계는 `package_test_issue(p, test) is None`인 것만. 테이프·PKG 줄은 글자 그대로(C3) |
| `ui/pages/verify_plan.py` 308~309, `application/verify_service.py` 199·222 | 테이프 시편·테이프 시험 제외 | `is_specimen`·`COMPRESSION_TESTS`도 뺀다(가상검증 범위 밖)(C3) |
| `ui/pages/test_data_page.py` 358·452 | 테이프면 `TAPE_CAPS`·"시편" | 압축이면 "시편", 머리글은 PKG와 같은 `CASE_CAPS`(C3) |
| `ui/run_data.py` 402 `is_tape_run` | 테이프 실행 카드 | 그대로 둔다: 압축은 PKG와 같은 F–δ 카드 |
| `ui/fit_keys.py` 35~50 `identifiability_warning` | 정적이면 "정적 굽힘으로는 …" | `kind.family == "compression"` 갈래(§9.3)(C3) |
| `agent/tools/plan.py` 288 `bounds_set` | 테이프 시편 재료를 후보에 넣는다 | 그대로 됨: 압축 재료 키는 PKG와 같은 이름 규칙 |
| `ui/pages/material_table.py` 96~114 `VIEWS` | "pkg"·"tape" 보기 | "compression" 보기 하나(§9.1)(C2). 1002의 `view == "tape"`는 `view != "pkg"`로(시편 보기는 고치지 않은 기준값을 그대로 보인다) |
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
| 계산 단계 수 | t_end / (0.9·L_min·√(ρ/E)) > 5e6, L_min = 가장 짧은 요소 변(`min_edge_mm`: 직육면체는 세 변 L/ceil(L/size) 중 최소, 원기둥·원뿔대는 O-그리드 중심 칸 변 약 0.45·size — C1b 앞 R2에서 고침) | 경고 "계산 단계가 너무 많습니다(어림 N회) — 속도를 높이거나 시간 간격 늘리기(DT2MS)를 쓰세요" |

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
- C4 가져온 모델(구현): 같은 부피·높이의 원기둥으로 본다(`compression_spec.equivalent_specimen`: D = √(4V/(πH)), V = PKG에 적힌 파트 부피 합). 재료는 `compression_case.imported_law`: E = 파트 부피 가중 평균(연결 파트는 그 재료의 `e`, keep 파트는 원본 카드의 E `keep_e` — 없으면 가져오기의 대리 값 `DEFAULT_KEEP_E`), 나머지(σy·Et·경화식·ρ·ν·속도 항)는 소성 값(σy 또는 경화식, `is_plastic`)이 있는 연결 재료 중 부피가 가장 큰 재료(소성 대표 재료, 같으면 이름 순서 앞) — 부피가 더 큰 연결 재료가 탄성뿐이어도(예: 기판 탄성 + 솔더 소성) 소성 재료를 고른다(탄성 재료에 σy를 넣으라고 하면 실제 덱의 그 카드가 소성으로 바뀐다). 연결 재료가 없으면(모든 파트 keep) "가져온 모델에 연결한 재료가 없습니다 — PKG 쪽에서 맞출 재료를 연결하세요", 연결 재료에 E가 없거나 소성 대표 재료에 ρ·ν가 없으면 INVALID_INPUT(재료 이름을 적은 글). 소성 연결 재료가 하나도 없으면 Mock만 막는다(`NO_PLASTIC_MSG`, 컴파일의 하중 계획 검사와 Mock 실행). 덱은 연결 재료마다 카드를 써서 대표 재료가 필요 없으므로, LS-DYNA 프로필의 하중 계획 검사는 탄성만의 등가 재료(σy = ∞, ρ·ν = 부피가 가장 큰 연결 재료, `imported_law(..., elastic_ok=True)`)로 어림한다. Mock 곡선은 같은 부피 원기둥 근사라 흐름 확인용이다(압축 탭 메쉬 검사 카드에 한 줄, §8 화면). 덱·Mock의 재료 검사는 `check_laws`: 압축 시편은 그 재료, 가져온 모델은 소성 값(σy 또는 경화식)이 있는 연결 재료마다(실제 덱이 재료마다 카드를 쓰므로). 계산 단계 수 어림(`element_time`)은 원본 메쉬의 가장 짧은 요소 변(`ImportedModel.min_edge_mm`)을 쓴다. payload `assembly`에 `imported`(파트별 PID·이름·요소 수·부피·연결 재료·keep_e·원본 MID)가 들어가고, 압축 시편은 그 칸이 빠져 C1~C3 payload·해시가 그대로다(`OMIT_DEFAULT`).

## 8. 실물 모델(.k) — A안

| 기준 | A: 가져온 PKG를 압축이 받음 | B: [압축 시편] 모양 콤보에 "가져온 모델(.k)" |
| --- | --- | --- |
| 저장 형식 | 그대로(`kind="imported"`, `ImportedPackage`) | 압축 시편 안에 가져온 모델 칸이 하나 더 생기거나 kind가 하나 더 |
| 목록 노출 | PKG 목록에 보이고, 압축 탭 대상에 `package_test_issue`로 함께 보임 | 시편 목록에만 보임. 같은 .k를 CHIT에도 쓰려면 두 번 가져옴 |
| 재사용 | 가져오기 패널·장착면 찾기·검사·`package_writer.imported_cards`·`local_frame` 그대로 | 가져오기 패널(큰 화면)을 시편 쪽에 하나 더 두거나 옮겨야 함 |
| 화면 혼란 | 압축 시편 편집기에 안내 한 줄이 필요 | 시편 설계 탭에 가져오기 화면이 둘 |
| 고칠 곳 | `IMPORTED_TESTS` 한 줄, 압축 메쉬·덱·Mock의 가져온 모델 길 | 위 전부 + 저장 갈래·해시·판정 함수·도구 칸 |

**권고: A.** 근거는 위 표의 저장 형식·한 곳 수정·CHIT와 같은 모델 재사용이다. 사용자가 "압축 시편 쪽에서 .k를 고르고 싶다"고 하면 B 대신 압축 시편 편집기의 안내 줄에 [PKG 쪽에서 가져오기] 바로 가기 하나만 더한다.

C4(구현 — 계획 글과 다른 곳은 코드를 따랐다):
- 짝: `IMPORTED_TESTS = ("impact.chit@1", "compression.static@1", "compression.impact@1")`. 글 `IMPORTED_UNSUPPORTED_MSG` = "가져온 상세 모델은 CHIT 충격과 압축 시험(준정적·충격)에서 씁니다 — 굽힘·소형 충격에는 파라미터 적층 PKG를 쓰세요(지지·압자가 닿는 면과 스팬을 정할 수 없습니다)". 계획 글의 "소형충격(CHIT)"은 쓰지 않았다 — 화면에서 "소형 충격"은 `impact.compact@1`(가져온 모델을 받지 않음)이고 CHIT는 "CHIT 충격"이다. 고정 시험 `test_tape_coupon.py::test_which_tests_accept_which_package`를 함께 고쳤다.
- 배치(`compression_spec.imported_assembly`): `CompressionAssembly.specimen = None`, 새 칸 `imported: ImportedModel`(`OMIT_DEFAULT` — 압축 시편 저장·payload 바이트 그대로). `ImportedModel` = PKG ID·원본 이름·sha256·장착면·파트(`ModelPart`: 원본 PID·이름·요소 수·부피·연결 재료(빈 글 = keep)·keep_e·원본 MID)·가장 짧은 요소 변. 높이 = `ImportedPackage.height_mm`, `footprint_mm` = PKG 가로·세로(국소 bbox), 평판 한 변 = PLATEN_SCALE × 큰 쪽, 두께 = max(1, 2 × 요소 크기). 요소 크기는 평판에만 쓴다.
- 국소 고체(`compression_recipes.imported_solid`, 응용 층 — `compression_*` 도메인 모듈은 `package_import`·`rig`를 import하지 않는다): `local_frame`(장착면 z = 0·위 +z)으로 옮긴 뒤 x·y는 바깥 상자 가운데가 0이 되게 옮긴다(평판 가운데와 맞춤). 배치 치수가 PKG와 상대 1e-9 넘게 다르면 "…다시 가져오세요"(INVALID_INPUT). 원본 ID·PID 오름차순, 원본 요소의 절점 순서는 그대로(적절 회전이라 부피 부호 그대로). 시편 쪽 접촉 면 = `boundary_faces` 전체(삼각형 n4 = n3), 장착면 세그먼트 = `mount_segments`(없으면 가져오기와 같은 글 "장착면 -z에 외부 면 세그먼트가 없다(…)", 경로 `package.imported.mount`).
- 순서: 요소 수 어림(PKG에 적힌 파트별 요소 수 + 평판 2 × 분할²)이 `MAX_ELEMENTS`(200만)를 넘으면 원본 메쉬를 읽기 전에 막는다 — 모델만으로 넘으면 경로 `package.imported` "가져온 모델의 요소가 약 N만 개로 200만 개를 넘습니다 — 요소가 더 적은 모델을 가져오세요", 평판까지 더해 넘으면 기존 요소 크기 글(`jig.mesh.size_mm`). 그다음 원본 메쉬를 `package_mesh_loader`(CHIT와 같은 길, 늦은 import)로 읽는다.
- 메쉬(`compression_mesh.mesh_imported`): 번호 = 원본 절점·요소(순번 + 1) → 아래 평판 → 위 평판. 원본 파트 PID = `IMPORTED_PART_BASE`(101) + 파트 순번, 평판 2·3(압축 시편과 같음). 세그먼트 세트 1 = 원본 바깥 면, 2·3 = 평판 면. `PartInfo` 재료 = 연결 재료 이름 또는 `"keep:<원본 MID>"`(CHIT와 같은 규칙). 검사 `IMPORTED_CHECK_NAMES` = `imported_volume`(원본 요소 부피 > 0) · `jacobian_positive`(평판 요소) · `mount_segments`(장착면 절점이 z = 0, 상세 "장착면 -z 세그먼트 N개") · `platen_gap` · `platen_margin`(압축 시편과 같은 계산 `_gap_and_margin`, 위쪽은 모델 맨 위 = 높이). 길이 비는 원본 메쉬를 바꿀 수 없어 보지 않는다. 메쉬 지문은 확정본(`mesh_fingerprint`)과 실행 계획에 실리는 메쉬 전체의 지문이라 원본 sha + 배치 입력값으로 바꾸지 않는다(바꾸면 계획 해시가 바뀐다). 대신 만드는 비용을 줄였다: 원본 바깥 면은 한 번만 구해 장착면 찾기에 넘기고(`mount_segments(boundary=)`), 메쉬 검사는 절점 ID가 1부터 차례면 ID − 1로 행을 찾는다(결과 바이트는 같다).
- 확정본 해시·바뀜: 확정 메쉬 지문은 원본 메쉬를 읽어 만든 메쉬의 지문이고, 바뀜 검사(`changed_reason`)는 원본 sha·연결·장착면·배치가 든 `package_geometry_hash`로 먼저 본다(글 "가져온 모델 <id>의 원본·재료 연결·장착면이 확정 때와 다릅니다"). 지문 다시 계산은 (기하 해시, 지그) 열쇠로 64개까지 기억한다.
- 덱(`compression_deck._imported_model_text`): `package_source_rel`로 원본을 읽고 sha를 확인한 뒤 `package_writer.imported_cards(source, name, IMPORTED_IDS, imp)`, `IMPORTED_IDS = IdPlan(node=1, element=1, part=101, mid=1000, secid=100, set=100, contact=10)` — 단면 101~, keep 재료 1200~, 아워글라스 1300~, 원본 세트 300~, 안쪽 접촉 14~(CHIT 덱과 같은 함수, CHIT 번호 계획은 그대로). `*PART` = 원본 파트(단면·아워글라스는 원본 카드, MID = 연결 재료의 `material.k` MID 또는 keep 재료의 새 MID)와 평판 둘(`*MAT_RIGID` 1001·1002, 단면 2). 평판↔시편 접촉·처방 운동·충격 질량은 §6.2·§16.5와 같다. 머리 주석 "$ imported package <id> sha256 <12> mount <면>", 원본 카드 묶음 "$ ---- imported package cards (renumbered from source) ----". 모든 줄 80칸 이하.
- 화면: 압축 탭 '대상 시편'에 가져온 PKG가 "가져온 모델"로 함께 보인다(`package_makeup` 그대로, `takes` = `package_test_issue`). 검사 이름 `imported_volume` "원본 요소 부피", `mount_segments` "장착면이 아래 평판에"와 고칠 곳(시편 설계 탭). 3D 범례: 연결 재료 "시편(<재료>)", keep 파트 "시편(원본 재료 번호(MID) n)", 범례가 창보다 길면 다음 줄로(`mesh_view._draw_legend`, 한 줄에 들어가면 그대로). 지그 도식은 바닥 외곽 × 높이의 직육면체로 그린다(실제 모양은 3D). 압축 시편 편집기 안내: "실물 모델(.k)은 PKG 쪽의 '상세 모델 가져오기'로 가져오면 압축 탭에서 고를 수 있습니다." `EMPTY_TEXT`·`DESIGN_HINT`에 상세 모델 가져오기를 더했다. 가져온 모델을 고르면 메쉬 검사 카드의 경고 줄(`package_warnings`)에 `IMPORTED_MOCK_NOTE` "가져온 모델의 시험용 가상 솔버 결과는 같은 부피 원기둥 근사입니다 — 흐름 확인용(값은 실제 해석으로 판정)" 한 줄(새 칸·버튼 아님).
- 에이전트 도구: 바꾸지 않았다(0.13.0 그대로). `combo_confirm`·`case_add`가 `package_test_issue`·확정 서비스를 그대로 부르므로 가져온 PKG를 압축 대상으로 확정·케이스 추가한다(시험 `integration/test_compression_imported.py::test_agent_confirms_the_imported_package_as_a_compression_target`).

## 9. 화면

### 9.1 시편 설계 탭 [PKG | 테이프 시편 | 압축 시편](C2)

- `SIDES`에 `"compression": "압축 시편"`, `TAPE_HINT` 다음에 `COMPRESSION_HINT = "원기둥·직육면체·원뿔대 시편의 치수와 재료를 정합니다."`. `_has`는 `{"pkg": …, **{쪽: … for 쪽 in _editors}}`.
- 압축 쪽(편집기·미리보기·[압축 시편] 단추·종류 콤보 항목)은 `tab_side`가 "compression"인 시험 탭이 카탈로그에 있을 때만 만든다. 그래서 C1·C2만 병합되면 화면이 그대로이고, 시험은 등록 고정 장치(`tests/conftest.py`의 `compression`)로 켠다.
- 쪽 단추 줄: 지금 쪽이 PKG가 아니거나 저장된 시편이 한 종류라도 있으면 보이고, 단추는 PKG + (저장된 것이 있거나 지금 보는) 시편 쪽만 보인다. 그래서 PKG만 있는 프로젝트는 줄이 없고, 테이프만 있는 프로젝트는 지금처럼 [PKG | 테이프 시편]이다. 압축 시편만 있는 프로젝트는 처음 열 때 압축 쪽이 열린다.
- 종류 콤보 항목 "압축 시편(원기둥·직육면체·원뿔대)": 고르면 압축 쪽을 연다(값은 앞의 것으로 되돌림, 테이프와 같음).
- `_tape_side()`: 첫 커밋에서 "시편 쪽인가"(`_specimen_side()`)와 "지금 시편 편집기"(`_specimen_editor()` → `CouponEditor` 또는 `CompressionEditor`)로 나누기만 했다(테이프 화면 픽셀 불변). 둘째 커밋에서 압축 쪽을 더했다. `CompressionEditor`는 `CouponEditor`와 같은 신호·메서드(`edited`·`checked`·`materials_changed`·`opened`·`focused`, `coupon_id`·`saved`·`coupon`·`package`·`material_rows`·`sync_materials`·`reload`·`ids`·`show_first`·`check_now`·`tell`·`select_coupon`·`new/copy/delete_coupon`·`errors`·`warnings`, 걸이 `leave`·`unsaved`·`created`·`confirm_delete`)를 가진다. 저장은 페이지의 [시편 저장](`pkg_save_btn`) 하나를 함께 쓴다.
- `ui/pages/compression_editor.py`(새): 줄 순서는 테이프와 같다 — 시편(ID 콤보·새 ID 칸·[새로 만들기]·[복사]·[삭제]), 모양 콤보(원기둥·직육면체·원뿔대(위·아래 지름이 다름))와 한 줄 안내, 치수(그 모양의 `SHAPE_SIZES` 칸만: 높이 H, 지름 D 또는 아랫면 지름, 윗면 지름, 길이 L, 폭 W), 재료 이름, 같은 재료를 쓰는 다른 시편 글, 실물 모델 안내, 검사 글(오류는 빨강·저장 막음, 경고는 주황 — PKG·테이프와 같은 틀).
  - 모양 콤보는 열린 시편을 고치는 칸이다(저장 전까지 "저장 안 됨"). 시편이 없으면 [새로 만들기]가 만들 모양만 고른다. [새로 만들기]는 지금 보이는 모양으로 만들고, 재료는 열린 시편의 재료를 잇는다(처음이면 `metal`, 교과서 금속 기준값). 저장 안 한 고침이 있으면 테이프와 같이 저장·버리기·취소를 묻는다.
  - 실물 모델 안내: C4 전 임시 글("… 압축 시험에서 고르는 기능은 준비 중입니다.")을 C4에서 §8 글로 바꿨다(`KFILE_NOTE`).
  - 재료 표는 공용 `MaterialTable`을 `set_view("compression")`으로.
- `MaterialTable.VIEWS["compression"]`: 늘 보이는 열 ρ·ν·E(static_e)·σy·Etan, 체크 칸 "경화식·동적 계수 열 보기"(dynamic_e + HARDENING, 기본 꺼짐), 저장 단추 "시편 저장", 빈 글 "시편 재료가 없습니다.", 안내 "칸을 두 번 눌러 초기값(기준값)을 고치고 [시편 저장]을 누르면 저장됩니다. 기울임 흐린 값은 기본값입니다. 경화식(Swift·HS)을 쓰면 Etan은 비웁니다."
- `ui/compression_diagram.py` `CompressionDiagram(VariableDiagram)`: 위 칸 옆에서 본 면(사다리꼴·직사각형, 둥근 시편은 가운데 축), 아래 칸 위에서 본 면(원·직사각형; 원뿔대는 윗면이 넓으면 가려진 아랫면을 점선으로). 두 면은 같은 축척. 칸 포커스 → 그 치수선·글 빨강, 그림 아래에 그 칸 설명과 현재 값(모양은 짧은 이름). 1280 × 720에서 세 모양 모두 잘리지 않는다.
- 다른 탭 목록: `combo_tabs.package_makeup`은 압축 시편의 모양 이름을 보이고, 3점굽힘·소형충격 대상(`takes`)과 PKG 콤보에서는 압축 시편을 뺀다.
- C2에서 화면이 쓰는 압축 모듈은 `domain.compression_spec` 하나다(`tests/unit/test_compression_independence.py`가 지킨다). 레시피·서비스는 C3에서 쓴다.

### 9.2 압축 탭(C3, 구현)

- `ui/pages/compression_panel.py` `CompressionPanel(RecipeLibraryActions, ComboLinkState, SpecimenFlow, TestPanelFrame)`: `TapePanel`과 같은 뼈대. 단계 표시줄 = `combo_model.step_titles("시편")`("① 시험 조건", "② 대상 시편 검사", "③ 시편별 확정")로 테이프와 같다. 하위 탭: 지그·치수 | 케이스별 하중 | 대상 시편 | 시편별 확정 현황. `takes(pkg) = package_test_issue(pkg, COMPRESSION_STATIC.test_id) is None`(PKG는 대상에 없다). 왼쪽 카드 최소 폭 `LEFT_WIDTH = 680`(1280 폭에서 하중 표 8열이 가로 스크롤 없이 보이게, 테이프 고속 705와 같은 방식 `split.widget(0).setMinimumWidth`).
- 시편이 없을 때: 공용 `MethodFlow` 안내(②가 "시편 없음", `DESIGN_HINT` "시편 설계 탭에서 압축 시편(원기둥·직육면체·원뿔대)을 만드세요", 누르면 시편 설계 탭)를 테이프와 똑같이 쓴다. 압축만의 단계 덮어쓰기는 두지 않는다(①은 시험 조건이 저장되면 이미 끝난 단계라 안내 자리가 아니다). `EMPTY_TEXT` "압축 시편이 없습니다. 시편 설계 탭에서 [압축 시편]을 만드세요."
- `ui/pages/compression_jig_editor.py` `CompressionJigEditor`: "평판↔시편 마찰" `FrictionBox`(기본 μs 0.1), 메쉬 "요소 크기 [mm]" 칸 하나와 평판 설명 한 단락(평판은 움직이지 않는 아래 평판과 내려오는 위 평판, 크기는 시편 바닥 큰 쪽의 2배로 자동, 속도·질량·방식은 '케이스별 하중' 탭). 지그 그림은 `CompressionDiagram`의 평판 보기(옆에서 본 평판·시편: μs·요소 크기·"속도 v · 질량 m (케이스별 하중)" 화살표, 위에서 본 평판: "평판: 시편의 2배, 자동"). 새 그림 클래스는 없다.
- 메쉬 검사 이름(`CHECK_LABELS`, 일반 말): `jacobian_positive` "요소 찌그러짐 없음", `aspect_ratio` "요소 길이 비", `platen_gap` "평판·시편 틈", `platen_margin` "평판 여유". 3D 범례는 "시편(<재료>)"·"평판(위·아래)".
- 케이스별 하중(`CaseLoadTable(combo=True, modes=...)`): 8열 케이스 · 조건 · 시편 · 방식 · 속도 [mm/s] · 질량 [g] · 종료 시간 [s] · Time step [s], 열 폭 상한 `LOAD_CAPS`. 방식 칸 글은 두 설명서 이름에 함께 든 말("압축")을 뺀 "준정적"·"충격"이고 말풍선에 전체 이름을 적는다(§16.10 구현 메모). 표 아래 안내 `LOAD_HINT`에 두 방식의 뜻·종료 시간 식·Time step을 적는다.
- `model_page.py`: `PANEL_FACTORIES["compression"] = CompressionPanel`. 열린 프로젝트가 없는 창에서도 `_has`가 모든 쪽(`SIDES`)을 갖게 고쳤다(C2에서 남은 KeyError).

### 9.3 변수 고르기(`ui/fit_keys.py`)

`kind.family == "compression"` 갈래(구현): 준정적(`rate == "static"`)은 `static_e` "크로스헤드 변위면 장비가 휜 양이 섞여 탄성계수가 작게 나옵니다(신율계 데이터 권장)", 속도·파손 키 "정적 압축으로는 변형률 속도·파손 변수를 정할 수 없음", 경화 키 "압축 하중이 항복을 넘어야 정해지고, 마찰이 크면 경화가 크게 보임". 충격은 `dynamic_e` "충격 압축의 처음 기울기는 하중계 떨림이 섞여 탄성계수를 정하기 어렵습니다"(§16.10). 시험 ID로 가르지 않고 설명서의 계열·속도로 가른다. 기본 체크는 `fit_keys` 그대로(§14 질문 1).

### 9.4 4~6번

- 4번 시험 고르기에 "준정적 압축"·"충격 압축"(설명서에서 자동). `stage_page.py`: 케이스·변수 고르기 창의 대상 목록은 압축 시험이면 `package_test_issue`가 받는 시편만, 테이프면 테이프 시편만, 나머지는 PKG만(`same_kind`로 단계 사이 섞임을 판정, 섞인 계획 글은 `mixed_text`). 가져온 상세 모델은 PKG이면서 압축 시험(`IMPORTED_TESTS`)의 대상이라 `same_kind`가 참이고, 피팅 변수 검사(`mark_unknown_keys`)가 그 재료로 키를 본다(QA 통합). 단계 기본 목적·게이트는 설명서에서.
- 3번: 압축 케이스는 시편 케이스로 묶이고(`is_specimen`) 이름은 "시편", 표 열 폭은 테이프와 같은 `TAPE_CAPS`("준정적 압축"이 `CASE_CAPS` 82에서 잘려서). 데이터 안내는 설명서 `data_note`.
- 5번 가상검증(`verify_service`·`verify_plan`): 압축 케이스는 테이프처럼 가상검증 대상에서 빠지고, 빠진 까닭 글과 PKG 콤보 이름에 "압축 시편"이 나온다.
- 6번 결과는 PKG와 같은 F–δ 카드(충격은 F–t). 공칭 응력–변형률(F/A₀, δ/H) 보기는 제안만 한다(다음 단계).

## 10. 라이브러리·템플릿·도움말·CLI(C3)

- 라이브러리(구현): `CompressionLibraryKind`(`TapeLibraryKind`를 본뜸, 본문은 `jig`(마찰·메쉬)뿐 — 속도·질량은 케이스 몫이라 실리지 않는다), `RECIPE_LIBRARY_KINDS` 끝에 하나, 목록의 "시험" 글 "압축(준정적·충격)"(한 레시피를 두 방식이 같이 쓴다), `VALUE_LABELS["compression"]`(`METHOD_RULES` 이름과 같은 표), `builtin.yaml`에 `compression_std`(μs 0.1, 요소 0.5 mm). 속도 100 mm/s는 레시피가 아니라 설명서의 케이스 하중 처음 값이다.
- 템플릿(구현) `compression_static` "압축 경화 곡선 피팅(준정적)": 원기둥 하나 `cyl_demo`(D10·H10 mm, 재료 `al` — 교과서 알루미늄 E 70 GPa·ν 0.33·ρ 2.7 g/cm³), 확정한 시험 레시피 `comp_std--cyl_demo`, 케이스 둘 — `cyl_1` 준정적 100 mm/s에 Mock 가짜 곡선(끝 변위 0.5 mm), `cyl_impact` 충격(설명서 처음 하중, 데이터 없음, 계획에 없음 — 방식 칸의 예시), 단계 하나 `compression_fit`(σy·Etan, 시작값 200·1000 MPa, 자동 범위 ×0.5~×2), 실행 프로필 `mock_test`, `adaptive_lhs@3` 평가 60회(seed 7). E는 찾지 않는다(크로스헤드 변위에는 장비 휨이 섞이고 §9.3·전문가 문서 §4, 기준값 70 GPa를 쓴다).
- 끝 변위 0.5 mm(높이 10의 5 %)를 고른 까닭: Mock 곡선에는 장비 휨이 없어 탄성 구간이 아주 짧고, `stiffness` 지표는 최대 하중의 20 % 아래 밴드 점이 3개 이상 있어야 잰다. 0.5 mm면 201점 밴드에서 그 조건을 넘고(약 7 % 변형률이 한계), 1 mm 이상이면 `stiffness`가 판정 불가가 된다(§14.3).
- 되찾기(Mock, 잰 값 — 가짜 곡선 σy 250·Etan 700 MPa): 평가 40회 σy −4.6 %·Etan +34 %, **60회 σy −1.0 %·Etan +0.2 %(채택)**, 80회 σy +2.8 %·Etan −25.6 %. 5 % 변형률까지는 경화 기울기가 약하게 정해져(전문가 문서 §1: Etan은 10 % 넘게 눌러야 잘 정해진다) 평가 수에 따라 Etan이 크게 흔들린다. 시험 기준은 σy 5 %·Etan 30 %(`tests/integration/test_compression_template.py`, `tests/ui/test_compression_flow.py`). 기존 템플릿 바이트(`v2_template_bytes.json`)는 그대로.
- 도움말(`stage24-help.md` 규칙): `features.yaml`에 `ModelPage.side_buttons.compression`, `CompressionEditor.{coupon_combo,new_id_edit,new_btn,copy_btn,delete_btn,shape_combo,height_spin,diameter_spin,top_diameter_spin,length_spin,width_spin,material_edit}`(C2에서 함, 저장은 공용 `ModelPage.pkg_save_btn`), `CompressionJigEditor.{friction,size_spin}`(구현 이름), 새 케이스의 방식 `CaseLoadTable.new_test`, 공용 id 목록(`load_save_btn`·`check_table`·`issue_*`)에 `CompressionPanel.*`. `guide.yaml`에 압축 한 단락(하중·변위 위치, 마찰, 많이 누를 때). `changelog.yaml` 맨 위에 "- 추가: 압축 시험(위·아래 평판, 마찰) — 원기둥·직육면체·원뿔대 시편, 가져온 상세 모델(.k)은 C4 병합 때 한 줄 더". C2는 같은 묶음에 시편 설계 탭 한 줄("- 추가: 시편 설계 탭에 압축 시편 — … (압축 시험 탭과 함께 켜짐)")을 먼저 넣었다. C3는 그 줄을 그대로 두고 새 판 "2026.12.25"(제목 "압축 시험")에 압축 시험 한 줄을 넣었다(준정적·충격 방식, 예시 템플릿·기본 레시피, LS-DYNA 확인 전). `guide.yaml`의 템플릿 문장에 '압축 경화 곡선 피팅(준정적)'을 넣었다. C4는 같은 판의 압축 줄에 "가져온 상세 모델(.k, 장착면이 아래 평판에 닿음)"을 넣고, `features.yaml`의 압축 탭 설명과 `CompressionJigEditor.size_spin`(가져온 모델은 평판만 이 크기로 나눔)에 한 문장씩 더했다(새 칸·단추 없음).
- CLI: 연결 종류가 `RECIPE_LINKS`에서 오므로 고칠 곳 없음.

## 11. 에이전트 도구

C3b에서 구현했다(`TOOLSET_VERSION` 0.13.0, 도구 수 51·필수 묶음 그대로, 스냅숏 `tests/fixtures/agent_toolset_snapshot.json`, 호환 시험 `unit/test_agent_compat.py::test_compression_added_only_optional_fields_in_0_13_0`).

- `package_get`: 압축 시편(kind `compression`)에 `compression{shape, 그 모양이 쓰는 치수만(height_mm·diameter_mm·length_mm·width_mm·top_diameter_mm 중), material}`(`agent/tools/model.py` `_compression_row`). 마찰·요소 크기는 시험 레시피라 `method_get kind compression`으로 읽는다.
- `package_patch`: 선택 칸 `compression`(`_COMPRESSION_ITEM`: `shape` enum 셋, 치수 칸, `material`, 준 칸만 바뀜). 모양을 바꾸면 새 모양이 쓰지 않는 칸은 처음 값(`compression_package`). 압축 시편이 아닌 PKG에 주면 "PKG <id>는 압축 시편이 아닙니다", 압축 시편에 층·블록·테이프 칸을 주면 "압축 시편은 compression 칸으로 고칩니다", 치수 ≤ 0·모르는 모양은 INVALID_INPUT(아무것도 쓰지 않음). 결과에 `warnings`(화면 시편 설계 탭과 같은 `specimen_warnings`, 예: 낮은 H/D). 분류된 재료 이름 바꾸기 거절(`MATERIAL_CLASSIFIED`)은 `compression.material`에도 걸린다.
- `method_get`·`method_patch`: C3a의 `METHOD_RULES` `_compression_rules()`(평판 마찰 μs·μd·DC, `jig.mesh.size_mm`, 한계 §4.1)로 이미 된다 — 코드 변경 없음, 시험만 더함.
- `case_add`: 선택 칸 `test`(케이스마다 방식을 고르는 연결만: `compression.static@1` 처음 값·`compression.impact@1`, `RecipeLink.retarget`), `velocity_mm_s`(> 0), `mass_g`(> 0, 질량 칸이 있는 충격만 — 준정적에 주면 INVALID_INPUT `mass_g`). 모두 `_undo_on_error` 안이라 하나라도 틀리면 프로젝트·방법 파일이 그대로다.
- 속도 고르기: 테이프 고속이 쓰는 도구 그대로(`plan_draft`·`plan_validate`·`fit_key_options`). `fit_key_options`에 선택 칸 `test`(주면 그 시험의 `rate_params` cs_c·cs_p를 기준값이 없어도 후보로 낸다)와 role enum `joint`(함께 맞춤 단계, §17.13). `plan_draft` 설명에 충격 압축 규칙 한 문장, `cases` 설명에 "충격 압축은 lock_from이 없으면 가장 빠른 속도만, material_keys에 cs_c가 있으면 모든 속도"(`plan_builder._draft_cases`).
- 합격 기준은 사람만 바꾼다(`plan_draft` 입력에 gate·objective가 없음) — 그대로.
- 설명 글: 종류 설명(`model_preview`·`combo_status`·`recipe_library_list`)에 "compression 압축". OpenAI 함수 설명 1024자 한도 때문에 `package_get`·`plan_draft` 설명을 줄였다(1022·1008자).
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
| **C1b 충격 압축(숨김, §16)** | `plugins/test_types/compression_impact.py`*, 프로필 json 2*; `test_kinds.py`(정의·준정적 표시 이름), `geometry.py`(`COMPRESSION_TESTS`), `compression_case.py`, `compression_deck.py`, `mock.py`(`_mapping` 한 줄 + 압축 함수), `compression_recipes.py`, `recipe_links.py`(`per_case_test`·`retarget`), `project_service.py`(`set_case_test`), `bootstrap.py`(등록 두 줄), `tools/compression_decks.py`, `tests/fixtures/compression.py`, 구현 때 더한 `compression_static.py`(질량 함수를 도메인에서 가져옴) — 새 4·고침 14. 화면은 C3(§16.10) | `unit/test_compression_impact_kind.py`, `test_compression_impact_case.py`, `test_compression_impact_deck.py`; `integration/test_compression_impact_run.py`, `test_compression_impact_solver.py` — 5 | C1 목록 + C1 압축 시험 9개, `unit/test_mock_chit.py`·`test_mock_solver.py`·`test_lsdyna_chit_deck.py`·`test_gpu_chit_output.py`, `integration/test_project_editing.py`. 고치는 것은 `unit/test_compression_kind.py` 41(표시 이름)과 `test_compression_independence.py`(§16.12) | §16.12: 흐름 A(정적 → 확정 → 충격)·흐름 B(충격만) Mock 끝까지, 한 확정본에 두 방식, 방식 바꾸기, 종료 시간 1.5 × 데이터 길이, 준정적 덱·계획 해시 바이트 불변, 준정적 곡선·payload는 C1 값과 같음, 시험 ID 분기 0, 3.11 문법 |
| **C1c 속도 항 재료 계산(숨김, §17)** — 공용 고르기·화면은 PR 135 병합 뒤 C3 | `plugins/materials/plastic_erosion.py`, `domain/hardening.py`, `domain/materials.py`(`PARAM_UNITS`), `lsdyna/material_cards.py`, `application/recipe_compiler.py`(단위 표), `application/project_service.py`(후보 행·규칙), `domain/compression_case.py`(Mock 배율), `tools/compression_decks.py`(`--rate`) — 고침 8, 새 모듈 없음. `mock.py`·`test_kinds.py`·`speed_plan.py`·화면은 고치지 않는다 | `unit/test_mat024_rate.py`, `test_compression_rate_case.py`; `integration/test_compression_rate_run.py` — 3 | C1·C1b 목록과 압축 시험 14개 + `unit/test_hardening.py`·`test_material_cards.py`·`test_material_card_reader.py`·`test_local_library.py`·`test_cohesive_*`·`test_knowledge_*`·`test_ui_terms_stored.py`, `integration/test_agent_tools_knowledge*.py`·`test_plausibility_guard.py`. 고친 것: `unit/test_plastic_erosion.py`(파라미터 목록), `test_cohesive_material.py`(키 순서), `integration/test_agent_tools_knowledge_verify.py`(큰 참고값표에서 cs 두 키 뺌) | §17.9: 값이 없으면 모든 덱·payload·계획 해시 바이트 불변(C1b 흐름 A·B 해시 고정), 단위 표 규칙 셋, 카드 C·P·판독 왕복, ① 준정적 → 충격 두 속도 cs_c·cs_p 합격·확정·발행, Mock 배율과 §17.6 세 줄, 시험 ID 분기 0, 3.11 문법 |
| **C2 시편 설계 탭** | `ui/pages/compression_editor.py`*, `ui/compression_diagram.py`*; `model_page.py`, `material_table.py`, `combo_tabs.py`, `method_panel.py`·`chit_panel.py`(`takes`), `features.yaml`, `changelog.yaml` — 새 2·고침 7. 에이전트 도구는 C3로(§11) | `ui/test_compression_tab.py`(15), `ui/test_specimen_kinds_tour.py`(빈 프로젝트에서 PKG·DCB·ENF·듀폰 틀·원기둥·직육면체·원뿔대를 같은 방식으로 만들기·바꾸기·저장·버리기·취소·복사·삭제·다시 열기) — 2. 고친 것: `unit/test_compression_independence.py`(화면은 `domain.compression_spec`만) | `ui/test_coupon_tab.py`, `test_specimen_design*.py`, `test_frame_coupon.py`, `test_six_tabs.py`, `test_tape_*.py`, `test_help.py`, `test_model_test_tabs.py`, `test_pkg_blocks_ui.py`, `test_material_table.py`, `test_chit_panel.py`, `test_test_panel.py`, `test_recipe_link_ui.py`; `unit/test_help_content.py`, `test_package_kind_rules.py`, `test_module_independence.py`, `test_ui_terms_leftover`·`test_ui_terms_stored`, 압축 시험 전부 | (등록 고정 장치로) 모양 바꾸기 → 칸 바뀜 → 저장·복사·삭제·다시 열기, 검사 글(오류는 저장 막음), 그림 강조, 1280 × 720. 고정 장치 없이는 PKG만·테이프만 프로젝트의 시편 설계 탭 불변(단추·종류 콤보 항목 없음) |
| **C3a 압축 탭·켜기(구현)** | `ui/pages/compression_panel.py`*·`compression_jig_editor.py`*; `case_loads.py`(방식 칸)·`method_flow.py`, `ui/compression_diagram.py`(평판 보기), `model_page.py`, `stage_page.py`, `verify_plan.py`, `test_data_page.py`, `ui/fit_keys.py`, `verify_service.py`, `test_kinds.py`·`recipe_links.py`(등록 줄), `bootstrap.py`(플러그인 등록은 설명서가 켜졌을 때만 — 해제 고정 장치가 듣게), `method_fields.py`, `recipe_library_kinds.py`, `builtin.yaml`, `ui/recipe_library_model.py`, `project_templates.py`, 도움말 yaml 셋, `docs/decisions.md` — 새 2·고침 약 21. 에이전트 도구·속도 고르기는 C3b | `ui/test_compression_panel.py`(10, 고침 묶음에서 거절된 방식 바꾸기가 아무것도 쓰지 않는 시험 1을 더해 11), `test_compression_flow.py`(1: 템플릿 → 미리보기 → 케이스 추가 → CSV → 4번 고르기 → 실행 → 합격 → 승인·발행); `integration/test_compression_template.py`(3), `test_compression_library.py`(2). `test_compression_screens.py`는 두지 않았다(3·4·5번은 흐름 시험과 기존 화면 시험이 본다) — 4 | C2의 목록 + 에이전트 스냅숏 시험(바뀌지 않음, 통과) + 등록 때문에 고친 기대값: `unit/test_compression_kind.py`·`test_compression_impact_kind.py`(기본 등록), `test_tape_static_kind.py`(내장 목록·연결 종류·`all()` 끝), `test_tape_impact.py`(등록 순서), `test_test_kinds.py`(새 시험·모델 탭·빈 프로젝트 `infer_tests`), `test_compression_independence.py`(화면이 레시피 서비스를 씀), `test_tape_coupon.py`·`test_tape_frame.py`(PKG 짝 고리에서 압축 시험 뺌), `test_speed_plan.py`(가짜 설명서 ID를 `probe.*`로); `integration/test_project_templates.py`(목록·데이터 규칙); `ui/test_compression_tab.py`(숨김 시험은 해제 고정 장치 `compression_unregistered`), `test_model_test_tabs.py`, `test_recipe_link_ui.py`, `test_six_tabs.py`, `test_test_kinds_ui.py`, `test_coupon_tab.py`(빈 프로젝트에 압축 단추), `test_stage_speed.py`(가짜 ID). C3a에서 빠져 GitHub CI(PR 139)가 잡은 뒤 고친 기대값: `unit/test_recipe_library_store.py`(내장 목록·종류에 `compression_std`), `test_registry.py`(시험 플러그인 목록에 압축 둘), `test_legacy_goldens.py`(`tests/fixtures/legacy_bend.py`가 테이프처럼 압축 시편 템플릿을 옛 PKG 골든에서 건너뜀 — 골든 파일은 그대로), `integration/test_agent_tools_recipe_library.py`(내장 `compression_std`, C3b에서), `ui/test_material_propose.py`(패널 목록에 `compression`), `test_specimen_design.py`(숨은 [압축 시편] 단추는 처음 크기 640×480을 갖고 있어 겹침 비교에서 뺌 — 보이는 단추만, 실제 화면 겹침 없음). `integration/test_recipe_library.py`·`test_agent_tools_method.py`는 고칠 필요가 없었다 | 템플릿 → Mock 피팅 → 합격 → 결과 확정이 화면에서 끝까지, 되찾기(§10 표), [+ 시험] → 압축 탭, 시편 없음 안내(②), 기존 템플릿 바이트 불변, 의도한 차이: [+ 시험] 메뉴·4번 시험 고르기 항목, 빈 프로젝트에도 압축 탭(테이프와 같음), 3.11 문법 |
| **C3b 속도 고르기·에이전트(구현, §17.13·§11)** | `domain/test_kinds.py`(`rate_base`·`finds_rates`·압축 충격 속도 칸), `domain/hardening.py`(`RATE_EXAMPLE`·`RateStart`), `domain/search_bounds.py`(출처 reference), `application/speed_plan.py`(함께 맞춤·`stage_role`), `speed_scope.py`(셋째 칸), `evaluations.py`(`stage_rate` 키), `pipeline.py`, `recipe_compiler.py`(함께 맞춤 역할·검사, 시작값·고정 p), `knowledge_service.py`(`rate_starts`), `run_service.py`, `project_service.py`(`fit_key_options` test·joint), `plan_builder.py`(초안 케이스), `resources/knowledge/catalog.yaml`(identifiable_by 넷, 속도 항만), `agent/__init__.py`·`agent/tools/{model,plan,recipe_library}.py`, `ui/pages/stage_page.py`·`stage_pick.py`, 도움말 yaml 셋 — 고침 약 22, 새 모듈 없음 | `unit/test_speed_plan_compression.py`(16), `integration/test_compression_rate_joint.py`(2), `integration/test_agent_tools_compression.py`(17), `ui/test_compression_speed.py`(4), `unit/test_compression_knowledge.py`에 identifiable_by(4)·[변수 추천] 규칙(24), `unit/test_agent_compat.py`에 0.13.0(1) — 새 파일 4 | `test_speed_plan`, `test_stage_speed`, 테이프 고속 전부(unit·integration·ui), 에이전트 스냅숏·스키마·MCP, `test_knowledge_*`, 압축 전부, `test_help`·`test_help_content`, `test_module_independence`. 고친 기대값: `unit/test_tape_impact.py`(rate_by_stage 시험이 둘), `test_compression_impact_kind.py`(fit_keys·속도 칸), `integration/test_compression_rate_run.py`(흐름 B는 한 속도라 cs가 빠짐 → 흐름 A로, 확정값 없는 cs 단계는 한 속도면 함께 맞춤 오류), 에이전트 판 번호 넷, `test_agent_tools_recipe_library.py`(C3a 내장 `compression_std`를 기대 목록에 — C3a에서 빠졌던 것), `unit/test_compression_independence.py`(에이전트도 화면처럼 `compression_spec`만) | 기본 한 속도, 2속도 함께 맞춤(p 고정)·3속도(p도)·준정적 바탕①·1속도면 회색, ④ 안 씀, 함께 맞춤으로 Mock이 σy(정적 값 ±10 %)와 C(참값 3배 안)를 되찾음, 테이프·PKG 계획 해시·덱 불변(C1b 흐름 A·B 해시 고정 통과), 시험 ID 분기 0, 3.11 문법 |
| **C4 가져온 모델 압축(구현)** | `geometry.py`(`IMPORTED_TESTS`·글), `compression_spec.py`(`ModelPart`·`ImportedModel`·`imported_assembly`·`equivalent_specimen`), `compression_mesh.py`(`ImportedSolid`·`mesh_imported`), `compression_case.py`(`imported_law`·`check_laws`), `compression_recipes.py`(`imported_model`·`imported_solid`·`assembly_of`), `package_import.py`(`mount_segments(boundary=)`), `compression_deck.py`(가져온 모델 `model.k`), `mock.py`(재료 검사), `compression_panel.py`·`compression_editor.py`(안내)·`mesh_view.py`(범례 줄바꿈), `features.yaml`·`changelog.yaml` — 14 | `integration/test_compression_imported.py` 8, `unit/test_compression_imported_mesh.py` 15, `ui/test_compression_panel.py::test_imported_model_is_listed_picked_and_previewed` 1 | `unit/test_tape_coupon.py`(고정 글 → 새 글)·`test_compression_spec.py`·`test_compression_impact_kind.py`(짝 표: 가져온 PKG도 압축을 받음)·`test_compression_independence.py`(`compression_spec`이 `hashing`도 import), CHIT 가져온 모델 시험 전부(`integration/test_package_import*.py`, `test_legacy_chit_goldens.py`), 압축 시편 덱·payload 기준값(C1~C3) | 가져온 PKG가 압축 탭 대상에 보이고 준정적·충격 모두 확정·미리보기·Mock 실행, 장착면 = 아래 평판, 원본 카드 keep, 요소 수 한도는 메쉬를 읽기 전에, CHIT 덱 golden·압축 시편 해시 불변, 에이전트 도구 모양 그대로(0.13.0) |

## 14. 위험과 가정

### 14.1 조정자 가정(G1~G11)과 바뀌면 고칠 곳

| 가정 | 이 문서의 결정 | 바뀌면 고칠 곳 |
| --- | --- | --- |
| G1 준정적만, 종료 시간 = 끝 변위 / 속도 | §6.1 | 바뀜(D16): 충격 압축은 새 시험 `compression.impact@1`(§16 C1b) |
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
- **가져온 모델 길이 복잡하다**(ID 계획·원본 카드 keep·바깥 면 전체 접촉, 요소 수 제한 없음). C4로 뗐고, 요소 수 어림(PKG에 적힌 파트별 요소 수 + 평판)이 `MAX_ELEMENTS`를 넘으면 원본 메쉬를 읽기 전에(미리보기·확정·컴파일 모두) 막는다(§8 C4).
- **질량 배율과 속도**: 100 mm/s·DT2MS는 관성 하중을 섞을 수 있다. §6.3의 준정적 경고가 유일한 방어다.
- **가져온 모델(C4)도 LS-DYNA로 아직 돌려 보지 않았다.** 확인 목록: ① 장착면(솔더볼 끝면)과 아래 평판, 모델 맨 위와 위 평판의 처음 관통 0(같은 면에 둔 자동 접촉) ② 원본 안쪽 접촉(TIED)·원본 세트와 평판 접촉이 함께 돌 때 경고·관통 ③ keep 재료(원본 `*MAT_RIGID` 수동소자 등)가 눌림에 끼칠 영향 ④ 가장 짧은 원본 요소 변이 정하는 시간 간격(질량 배율이 필요하면 하중에 섞이는 관성) ⑤ Mock 등가 원기둥(부피 가중 E)과 실제 하중의 차이 — 가져온 모델의 Mock 곡선은 흐름 확인용이고 값 판정에는 실제 해석이 필요하다.

### 14.3 남는 정리(T3 병합 뒤)

- `package_test_issue`에서 압축 시편을 테이프 시험에 넣을 때 나오는 글이 "PKG는 …"이다(T3가 고친 줄이라 지금은 건드리지 않는다).
- `compression_deck.build`와 `deck.py` 395~427의 파일 쓰기 겹침(약 40줄)을 도우미 하나로 뺀다.
- ~~`IMPORTED_UNSUPPORTED_MSG`의 "impact.chit@1에서만" 글~~ — C4에서 고쳤다(§8).
- Mock 곡선은 장비 휨이 없어 탄성 구간이 아주 짧다. 데이터 끝 변위가 길면 밴드(201점)에서 처음 기울기(최대 하중 20 % 아래 점 3개 이상)를 못 재 `stiffness`가 판정 불가가 된다. 시험 고정 장치는 끝 변위 0.5 mm로 피한다. 실제 데이터는 휨이 섞여 탄성 구간이 길어 덜하다(가정) — C3에서 템플릿 예시를 만들 때 다시 봤다: 템플릿도 끝 변위 0.5 mm(5 % 변형률)를 쓰고, 그 대가로 Etan은 약하게 정해진다(§10 되찾기 표).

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

## 16. 충격 압축 `compression.impact@1`(C1b)

사용자 12-24 "윗지그 압축 속도랑 질량도 넣자. 부피를 가지고 밀도로 조절해도 되고" → 결정 카드 답 "케이스마다 두 방식 중 고르기". 같은 압축 탭에서 케이스마다 (가) **준정적** = 위 평판을 정한 속도로 계속 내림(C1 `compression.static@1`, 처방 운동), (나) **충격** = 질량 m·처음 속도 v₀로 닿은 위 평판이 시편을 누르며 느려지다 되튐(새 `compression.impact@1`) 중 하나를 고른다. 질량 → 밀도 계산(D15)은 두 방식이 같이 쓴다. **이 절의 줄 번호는 `feat/compression-core` 6fac77f 기준**이다(앞 절의 main 418d76c가 아니다).

### 16.1 결정 요약

| # | 결정 | 근거(파일:줄) |
| --- | --- | --- |
| 16a | 시험 하나를 더한다: `compression.impact@1`, 표시 이름 "충격 압축". 같은 탭(`model_tab="compression"`)·같은 패널(`input_panel="compression"`)·같은 연결(`recipe_link="compression"`). C1 시험의 표시 이름은 "압축" → "준정적 압축"(탭 이름은 "압축" 그대로) | 탭은 `model_tab`으로 묶인다(`test_kinds.py` 134~139). 케이스 방식 콤보에 "압축 / 충격 압축"이 나란히 서면 앞의 것이 무엇인지 모른다. 표시 이름은 저장 파일에 들어가지 않는다(케이스는 `test_id`만 저장) |
| 16b | `jig_kind`는 **다르게** `"compression_impact"`(프로필 `jig.compression.impact@1`, 간극 0) | `by_jig_kind`는 첫 설명서를 돌려준다(`test_kinds.py` 131~132). 이 값을 종료 시간 식(`tests.py` 138, `project_service.py` 1598~1617)과 Mock 출력 매핑(`mock.py` 526~544)이 쓴다. 같은 값이면 충격 케이스의 종료 시간이 변위 식(끝 x / v)으로 나오고 Mock이 F–t 곡선을 내지 않는다 |
| 16c | x 축 = **시간**(F–t), 종료 시간 = `end_time_by_duration`(1.5 × 데이터 길이 + 간극 0 / v) | 데이터 등록은 시험마다 x 종류 하나만 받는다(`project_service.py` 226~230). 낙하 충격 시험의 기본 측정은 하중계 + 시간이고 변위는 따로 재거나 적분해야 한다(가정, §16.14 질문 2). CHIT·테이프 고속과 같은 길: F–t 시작점 맞춤(`objectives.py` 42~47·150~155), 1.5배 창(`test_kinds.py` 28~36) |
| 16d | `rate="dynamic"`, `fit_keys=(("dynamic_e",), ())`, 재료 모드 plastic 고정(D9) 그대로 | dynamic이면 e = dynamic_e(없으면 static_e)(`plastic_erosion.py` 189, `evaluations.py` 152~156). plastic 모드는 침식 키를 카드에 쓰지 않는다(`plastic_erosion.py` 203, `project_service.py` 76~77) → CHIT의 `_DYNAMIC_KEYS`(156) 넷째까지는 쓸 데가 없다. **재료 모델에 변형률 속도 항이 없다**: `plastic_erosion@1` 파라미터에 C·P가 없고(`plastic_erosion.py` 22~89), `*MAT_024` 둘째 카드의 C·P 칸(`material_cards.py` 37)은 늘 비어 있다 → 남는 dynamic 키는 dynamic_e 하나(§16.8, §16.14 질문 1) |
| 16e | 목적 `compression_impact_v1`, 게이트 `compression_impact_qualification_v1`을 새로 둔다. 역할 비교 지표 `peak_force` | CHIT 목적(`impact_curve_damage_v2.json`)은 `failure_required: true`라 파손 판정이 없으면 평가가 판정 불가가 되고(`objectives.py` 194~195), CHIT 게이트는 `require_failure_match`다(`objectives.py` 350~353). 압축은 파손이 없다(D9). T3의 `tape_impact_v1`과 같은 모양(F–t, 시작점 맞춤, 파손 가중 0) |
| 16f | 덱·Mock은 **하중 계획 종류** `LoadSpec.kind`로 가른다(`tests.py` 44: 이미 `"prescribed_velocity" \| "initial_velocity"`). 연결 어댑터(컴파일 검사·종료 시간)는 설명서 `x_axis`로 가른다. 시험 ID 비교는 없다 | 덱은 `case.setup`만 본다(CHIT 플러그인이 `"initial_velocity"`를 넣는 것과 같다, `chit_impact.py` 77). 어댑터의 컴파일 검사에는 setup이 없어 설명서를 읽는다 |
| 16g | 위 평판: 처방 운동 없음, `*INITIAL_VELOCITY_RIGID_BODY`(pid 3, vz = −v₀). 구속은 C1 그대로(CON1 4 = x·y 고정, CON2 7 = 회전 고정, z 자유, `compression_deck.py` 45). 질량 `mass` **필수**(비우면 오류), 밀도 = mass / 위 평판 부피(D15 함수 `platen_density` 그대로). 처음 간극 0, 중력 없음 | CHIT 강체 팁과 같은 카드(`chit_deck.py` 494~500). 중력(예시 49 N)은 하중(수십 kN)에 견주어 무시한다 |
| 16h | 확정본(시편 × 방법)을 **두 시험이 함께 쓴다**. 방식은 케이스의 시험·하중이 정한다. 케이스 방식 바꾸기는 새 `RecipeLink.per_case_test`(기본 거짓, 압축만 참)·`retarget`·`ProjectService.set_case_test` | 확정 해시에 시험이 없다(`compression_recipes.py` 90~93). 모델 키에는 시험·지그가 들어가 모델 ID만 갈린다(266) — 메쉬 지문은 같다. 굽힘은 방법이 시험을 정하므로(`bend_recipes.py` 751~758) 모든 연결에 열지 않는다 |
| 16i | 하중 = 아래 평판 반력(D7 그대로), 위 평판 변위도 남긴다(F–δ 보기). 펄스가 끝나기 전에 잘리면 기존 `sim_pulse_incomplete` | `objectives.py` 151~152, `curves.py` 416~421 |

### 16.2 설명서(`domain/test_kinds.py`, `COMPRESSION_STATIC`(207~216) 다음)

```text
_IMPACT_COMPRESSION_KEYS = (("dynamic_e",), ())
COMPRESSION_IMPACT = TestKind(
    test_id="compression.impact@1", label="충격 압축", model_tab="compression", model_tab_label="압축",
    jig_kind="compression_impact", default_jig="jig.compression.impact@1", x_axis="time", rate="dynamic",
    load_defaults=(("end_time", 1.5e-3), ("mass", 5.0e-3), ("velocity", 5000.0)), end_time=end_time_by_duration,
    curve_label="충격 압축 F–t", fit_keys=_IMPACT_COMPRESSION_KEYS,
    objective="compression_impact_v1", gate_profile="compression_impact_qualification_v1", role_metric="peak_force",
    input_panel="compression", recipe_link="compression", mass_scaling=True,
    data_note="하중은 아래 평판(하중계) 값, 가로축은 시간입니다. 첫 충격이 끝난 곳까지만 자른 곡선을 넣으세요(되튄 위 평판이 "
              "다시 떨어져 부딪힌 하중은 빼세요). 질량과 닿는 순간의 속도는 시험의 실제 값을 넣으세요")
```

- C1 `COMPRESSION_STATIC.label`을 "준정적 압축"으로(208 한 줄, 고정한 시험 `unit/test_compression_kind.py` 41도 고침).
- 예시 값(교과서 수준): 위 평판 질량 5 kg(화면 5000 g)·닿는 속도 5 m/s(낙하 높이 약 1.3 m, ½mv₀² = 62.5 J). §10 예시 시편(알루미늄 원기둥 D10·H10, σy 250 MPa·Etan 700 MPa, μ 0.1)을 §16.4 식으로 풀면 최대 압하 2.08 mm(높이의 21 %), 최대 하중 약 42.8 kN, 접촉 시간 약 0.86 ms, 충격량 28.2 N·s(mv₀ = 25 N·s, 되튐 몫 약 0.13)다(C1b 구현의 1자유도 식으로 잰 값 — 설계 때 어림은 43 kN·0.88 ms·29 N·s). 종료 시간 1.5 ms는 접촉 시간의 1.7배라 펄스가 다 나온다. 데이터를 넣으면 1.5 × 데이터 길이로 다시 계산한다.
- T3 칸(`rate_by_stage`·`unseen_keys`·`unseen_reason`)은 쓰지 않는다. 기본값이라 T3 병합 뒤에도 정의 글자가 그대로 맞다. `rate_by_stage`를 켜지 않는 까닭: 확정값 없이 도는 충격 단계(§16.8 흐름 B)는 충격 속도의 재료 값을 찾는 뜻이라 그때도 e는 dynamic_e여야 한다.
- 등록은 C1과 같이 C3 마지막 커밋에서 `BUILTIN_TEST_KINDS`·`__all__` 끝에 하나. 그 전까지는 고정 장치(`tests/fixtures/compression.py`의 `compression_registered()`가 둘 다 등록·해제, `attach_compression`이 플러그인 둘)로 돈다. `bootstrap.py` 177~178은 `for t in (CompressionStatic(), CompressionImpact()):` + "설명서가 켜졌을 때만 등록"으로 바꾼다.
- `domain/geometry.py` 163 `COMPRESSION_TESTS`에 `"compression.impact@1"`을 더한다. 짝 표(§3.4)·가상검증 제외(§2 `verify_*`)·4번 대상 목록·`_unfit_reason`(`compression_recipes.py` 142~147)이 그대로 따라온다. C4의 `IMPORTED_TESTS`에도 둘 다 넣었다.

### 16.3 시험 플러그인 `plugins/test_types/compression_impact.py`(새, `compression_static.py`를 본뜸)

- `JIG_PROFILES = {"jig.compression.impact@1": JigProfile("jig.compression.impact@1", "compression_impact", 1.0, 1.0, 1.0, initial_gap_mm=0.0)}`(자리표시, C1과 같은 뜻).
- `_LOAD_KEYS = ("velocity", "end_time")`(질량은 쉬운 글로 따로 본다), `_CHANNELS = ("contact_force", "impactor_displacement")`(CHIT·테이프 고속과 같은 이름 — Mock의 시간 축 매핑과 맞춘다, §16.6), `_METRICS = ("peak_force", "impulse", "rise_time", "contact_time", "loading_slope")`, `_SAMPLES = 1000`. 채널 이름은 솔버·플러그인 밖에서 쓰이지 않는다(확인: grep).
- `validate`: `validate_case`(`tests.py` 180) + C1과 같은 레시피 반영·지그 덮어쓰기 거절 + 충격체 거절("충격 압축의 위 평판은 강체입니다 — 질량은 하중 칸에 넣으세요") + 질량: 없으면 "충격 압축에는 위 평판 질량이 필요합니다 — 케이스별 하중의 질량 [g]에 넣으세요", 0 이하·숫자 아님이면 C1 글(`compression_static.py` 60).
- `setup`: `LoadSpec("initial_velocity", v₀, end, impactor_mass_t=mass, dt2ms_s=load_dt2ms(load))`.
- `profile`: `curve="force_time"`, `curves=("force_time", "force_displacement")`, 위 지표, `FailureRule()`.
- `platen_mass`·`MASS_KEY`는 `domain/compression_case.py`로 옮겨 두 플러그인이 함께 가져온다(새 상수 없음). 구현 때 고침: 같은 종류의 플러그인끼리는 서로 가져오지 않는다(`unit/test_module_independence.py`). `compression_static.py`는 두 이름을 그대로 내보인다(기존 `from …compression_static import MASS_KEY` 그대로).

### 16.4 하중 계획·1자유도 식·검사(`domain/compression_case.py`)

- `CompressionLoad`(44~55)에 `kind: Literal["prescribed_velocity", "initial_velocity"] = field(default="prescribed_velocity", metadata={OMIT_DEFAULT: True})`. 기본값이면 Mock payload와 덱 메타(`compression_deck.py` 188 `to_jsonable(inp.load)`)에서 빠져 준정적 바이트가 그대로다. `end_mm`은 처방 운동에서만 뜻이 있다(독스트링에 적고 충격 길은 쓰지 않는다 — 예시에서 v₀·t_end = 7.5 mm라 쓰면 70 % 검사가 잘못 걸린다).
- `load_of(velocity, end_time, mass=None, dt2ms=None, kind="prescribed_velocity")`: `"initial_velocity"`인데 질량이 없으면 INVALID_INPUT(플러그인 글과 같음).
- `resistance(asm, law, delta) -> np.ndarray`: `curve_of`(143~163)의 `F = min(k·δ, σf(εp)·A·f)`를 떼어 낸 함수. `curve_of`는 이것을 부른다(연산 순서가 같아 `curve_of`와 `resistance`가 바이트까지 같고 C1 곡선과 같음을 시험으로 고정).
- `impact_history(asm, law, load, t_stop) -> ImpactHistory(time, force, delta, separated_s)`(`separated_s` = 떨어진 시각, 안 떨어졌으면 None — `pulse_incomplete`·`delta_max`·`loading()`을 함께 둔다): m = `load.mass_t`, 처음 속도 v₀, 1자유도 m·ü = −F(아래로 + δ).
  - 누름(u̇ > 0): F = resistance(δ)(0 ~ 0.95 H를 8,192점 표로 만들어 선형 보간 — 걸음마다 부르지 않는다). 되돌기(u̇가 처음 0 이하가 된 뒤): F = max(0, F_max − k_u·(δ_max − δ)), k_u = k·(H/(H − δ_max))², k = E / `elastic_length`(처음 탄성 강성). 원기둥·직육면체에서는 눌려 짧고 굵어진 시편의 E·A_now/(H − δ_max)(A_now = V/(H − δ_max))와 같은 값이고, 원뿔대에도 같은 식을 쓴다(구현 때 일반화 — 설계 글의 E·A_now 식은 기둥꼴에서만 뜻이 섬). F가 0이 되면 떨어짐(그 뒤 F = 0, 다시 닿지 않음 — 중력 없음).
  - 적분: 속도를 먼저 고치는 반암시 오일러, 고정 간격 Δt = min(t_y / 20, t_stop / 4000)(걸음 수 상한 200,000, 넘으면 간격을 늘림), t_y = F_y / (k·v₀)(탄성 올라감 시간, F_y = 처음 항복 하중 = σ₀·A₀·(1 + μ·d/(3H))). 예시에서 Δt 0.37 μs, 4,065걸음, 한 번 약 2~4 ms.
  - δ가 `MAX_REDUCTION`·H를 넘으면 NUMERICAL_FAILURE(`TOO_DEEP_MSG` "시편이 높이의 70%보다 많이 눌렸습니다 — 이 재료 값으로는 충격 에너지를 다 받지 못합니다"): 탐색 중 무른 후보를 나쁜 후보로 돌린다(`require_valid`와 같은 길).
- `impact_estimate(asm, law, load) -> (δ_max, t_sep)`: 같은 적분을 떨어질 때까지(상한 t = 2·m·v₀/F_y + π·√(m/k)). 0.95 H를 넘게 눌리면 거기서 멈추고 (그 δ, inf).
- `load_issues`(122~138)는 `load.kind`로 나눈다. 처방 운동은 지금 네 검사 그대로, 처음 속도는 `impact_issues`(경로 앞에 "케이스 <ID>: ", §6.3과 같은 규칙). 준정적 검사(t_end < 50·T1)는 충격에 걸지 않는다.

| 검사 | 기준 | 종류·글(경로) |
| --- | --- | --- |
| 많이 눌림 | δ_max > 0.7 H | 오류 "충격 에너지가 커서 시편이 높이의 70%보다 많이 눌립니다(어림 N mm, 높이 H mm) — 질량이나 속도를 줄이세요"(`load.mass`). 이때는 떨어지는 시각이 뜻이 없어 아래 옆면 접힘·펄스 잘림을 보지 않는다(구현 때 정함) |
| 옆면 접힘 | δ_max > 0.5 H | 경고 `FOLD_MSG` "옆면이 평판에 접혀 닿기 시작합니다 — 결과는 확인 전입니다"(`load.mass`) |
| 펄스 잘림 | t_end < t_sep | 경고 "종료 시간이 하중이 끝나는 어림 시간(N s)보다 짧아 펄스가 잘립니다 — 종료 시간을 늘리세요"(`load.end_time`) |
| 계산 단계 수 | `estimate_steps` > 5e6 | 경고 §6.3과 같은 글(`load.dt2ms`) |
| 질량 더하기 | DT2MS < 0이고 \|DT2MS\| > 시편 요소 시간 간격 | 경고 "충격 시험에서 시편에 질량을 더하면(mass scaling) 하중이 바뀝니다 — Time step을 비우거나 줄이세요"(`load.dt2ms`) |

### 16.5 덱 분기(`infrastructure/solvers/lsdyna/compression_deck.py`)

- 분기 = `inp.load.kind`(16f). `deck_input`(193~200)이 `load_of(…, kind=load.kind)`로 넘긴다. `deck.py`의 압축 갈래(394 다음)는 그대로다.
- `model.k`(137~146): 그대로. 위 평판 밀도는 이미 `top_density`(74~76) = mass / 부피이고, 질량이 필수라 강 밀도 갈래를 타지 않는다. 같은 시편·같은 질량이면 준정적과 충격의 `model.k` 글이 같아 실행 폴더에서 나눠 쓴다(211~222).
- `main.k`(149~175): 처음 속도면 `*DEFINE_CURVE`·`*BOUNDARY_PRESCRIBED_MOTION_RIGID`(166~170) 대신 아래 한 카드를 쓴다. `*TITLE` 줄은 `matfit compression impact <shape>`. 제어·출력 카드는 같다(출력 간격 = 종료 시간 / 1000). 준정적 `main.k`는 바이트 그대로다.

```text
*INITIAL_VELOCITY_RIGID_BODY
$#     pid        vx        vy        vz       vxr       vyr       vzr
         3       0.0       0.0       -v₀       0.0       0.0       0.0
```

- `output_mapping`(178~182): 처음 속도면 `contact_force` = rcforc 접촉 2의 z × +1(D7과 같은 자리·부호), `impactor_displacement` = nodout `track_node`의 z × −1(`rigid_pid` 3), 곡선 `("force_time", "time", "contact_force")`·`("force_displacement", "impactor_displacement", "contact_force")`. 판독기는 시간 곡선을 그대로, 변위 곡선은 늘어나는 구간만 읽는다(`output.py` 303, 124~131) → F–δ는 되튐 전까지다.
- `meta_of`(185~190)는 그대로(`load`에 `kind`가 함께 적힌다).
- `tools/compression_decks.py`: 예시 넷째 `cylinder_impact`(5 kg·5 m/s·1.5 ms), 명령줄 `--impact --mass M [--velocity V] [--end-time T]`(충격이면 속도 기본 5000 mm/s, 질량 필수). `compare`의 충격 확인(구현): 최대 하중·접촉 시간이 Mock과 ±15 %, 위·아래 접촉 최대 하중 차이 5 %, 펄스 잘림, 끝의 (내부 + 운동 + 모래시계) / 처음 운동 에너지 ½mv₀²가 0.90 ~ 1.01(아래쪽 여유는 도구가 읽지 않는 GLSTAT 미끄럼 에너지 몫), 모래시계 / 내부 10 %, 되튐 속도(끝 5 % 구간의 기울기, 보이기만). 화면 덱과 예시 덱이 바이트까지 같음을 `integration/test_compression_impact_solver.py`가 고정한다.

### 16.6 Mock(`infrastructure/solvers/mock.py`)

- `_compression_payload`(698~707): `c_load(…, kind=load.kind)`. 준정적 payload 바이트는 그대로다.
- `_respond_compression`(710~): `kind`가 `"initial_velocity"`면 `impact_history(asm, law, load, end_time)`를 1,001점 등간격 시각으로 옮겨 `("force_time", "time", …)`, 누름 구간(δ 최대까지)을 `("force_displacement", "displacement", …)`로 낸다(T3 테이프 고속 Mock과 같은 점 수·자르기). 끝 = 케이스 종료 시간 그대로라 펄스가 잘리면 마지막 하중이 남아 평가에 `sim_pulse_incomplete`가 붙는다.
- 마찰은 `resistance`의 Siebel 보정으로 들어간다(μ가 크면 최대 하중이 오르고 접촉 시간이 준다). 시편 관성·응력파·변형률 속도 영향은 없다(시편 질량 약 2 g ≪ 위 평판). dynamic 단계에서는 e = dynamic_e가 재료 필드 `e`로 온다.
- 출력 매핑: `_mapping`(526~540)의 조건 `kind in ("compact_impact", "chit_impact")`(527)를 "그 지그 종류의 설명서 x 축이 시간이면"(`TEST_KINDS.by_jig_kind(kind)`)으로 바꾼다. 소형충격·CHIT는 지금과 같은 결과이고 충격 압축은 F–t 매핑을 받는다. `_case_mapping`(543~544)은 건드리지 않는다(T3가 다시 썼다, §16.11).

### 16.7 연결 어댑터·서비스(`application/compression_recipes.py`·`recipe_links.py`·`project_service.py`)

- `_check_load`(241~258): `kind = TEST_KINDS.require(case.test_id)`, 재료는 `scope.material_fields(kind.rate)`(246의 `COMPRESSION_STATIC.rate` 대신), 하중 계획은 `case_load(case, "initial_velocity" if kind.x_axis == "time" else "prescribed_velocity")`. 질량이 없으면 검사를 건너뛴다(플러그인 오류가 알린다). T3 병합 뒤에는 `scope.rate`를 써도 값이 같다(`rate_by_stage` 거짓).
- `auto_load`(283~291): 설명서 x 축이 시간이면 None → 공용 길(`project_service.py` 1598~1617의 `auto_end_time_s(jig_kind, x_first, x_last, v, gap)`)이 `end_time_by_duration`을 쓴다. 지금의 `auto_load`는 x_first를 받지 않아 데이터 길이를 셀 수 없다.
- `initial_gap`(새 재정의, 기본형 `recipe_links.py` 175): 0.0(위 평판이 시편에 닿은 채 시작). 기본은 표준 간극 0.01 mm(`project_service.py` 64·1615~1616)다. 준정적 길은 `auto_load`가 먼저 값을 돌려 영향이 없다.
- `recompute_end_time`·`auto_velocity`·`by_materials`·`builds_model`·`stale`·`build_model`·`for_package`·`case_for_condition`은 그대로다.
- **확정본 공유 검토(16h)**: `compression_recipe_hash`(90~93)·`changed_reason`·`stale`·`check_compile`의 확정 검사는 시험을 보지 않는다. 시험에 따라 달라지는 것은 `_check_load`(위에서 고침)와 `build_model` 키(266, 시험·지그 포함 → 모델 ID만 다르고 메쉬 지문은 같다)뿐이다. 그래서 케이스 방식을 바꿔도 다시 확정하지 않는다. 메쉬는 계획 안에서 시험마다 한 번씩 만든다(원기둥 0.1초 남짓).
- **케이스 방식 바꾸기**:
  - `RecipeLink.per_case_test: bool = False`(기본형 끝, `for_package` 189 다음), `CompressionRecipeLink.per_case_test = True`.
  - `RecipeLink.retarget(case, test_id) -> CaseSpec`(순수). 거절(INVALID_INPUT, 이슈 경로 `test_id`, 데이터면 `dataset_id`): `per_case_test` 거짓이거나 이 연결의 케이스가 아님, 새 시험의 `recipe_link`·`model_tab`이 지금과 다름, 데이터가 붙은 케이스("케이스 X에 시험 데이터가 붙어 있어 방식을 바꿀 수 없습니다(준정적 압축은 하중–변위, 충격 압축은 하중–시간 데이터) — [하중 추가]로 새 케이스를 만드세요", 괄호 안 이름은 설명서 `label`). 같은 시험이면 그대로 돌려준다. 바꿈: `test_id`, `jig_profile_id` = 새 `default_jig`, 하중 = 새 설명서 `load_defaults`에 지금의 `RecipeLink.CARRIED_LOADS`(`mass`·`dt2ms`)를 얹음(속도·종료 시간은 뜻이 달라 처음 값), `end_time_manual = False`. 레시피 연결·조건·시편·역할은 그대로다.
  - `ProjectService.set_case_test(case_id, test_id)`(`update_case` 817 다음): `retarget` → 저장 → 옛 시험의 단계에서 빼고(`_prune_recipes`) 새 시험의 피팅 단계에 넣는다(`_join_recipes`, `add_case` 717~718과 같은 규칙). 안내 글은 `recipe_refs_note`·`recipe_joins_note`. 없는 케이스는 NOT_FOUND, 연결이 없는 케이스는 INVALID_INPUT(`test_id`), 같은 시험이면 아무것도 쓰지 않고 두 내역을 비운다. `ProjectService.check_case_test(case_id, test_id)`는 같은 판정을 읽기만으로 미리 본다(거절이면 같은 오류, 화면이 하중 편집을 저장하기 전에 부른다).
  - 새 충격 케이스는 `case_for_condition`(398~402, 준정적 케이스) 뒤에 `retarget`한다. 서비스 함수 모양은 그대로다.

### 16.8 4번 단계 흐름(기존 규칙으로 됨 — 확인)

- 단계 하나 = 시험 하나(`recipe_compiler.py` 362~363). 확정값을 받는 단계는 dynamic 키만, 받지 않는 단계는 static 키만 찾는다(506, 534~535). 후보 목록은 다른 단계의 키에 "정적 결과 확정 뒤 동적 단계에서 탐색" 이유를 단다(`project_service.py` 1221~1232).
- **흐름 A(권장)**: 단계 1 `compression.static@1`(static_e·σy·Etan, 확정값 내보냄) → 단계 2 `compression.impact@1`(`lock_from` 단계 1, dynamic_e). 단계 2의 재료 = 확정 σy·Etan + dynamic_e(rate dynamic). CHIT의 "굽힘 → 충격"과 같은 길이고 새 코드가 없다.
- **흐름 B**: 충격 단계만(`lock_from` 없음) → static 키(σy·Etan)를 충격 곡선으로 찾는다 = "충격 속도에서의 등가 항복". e는 dynamic_e(기준값에 있으면)라 그때 static_e는 곡선을 바꾸지 못한다(`ui/fit_keys.py` 48~49의 dynamic 갈래가 이미 "정적 탄성계수는 정적 시험에서 정하는 것이 안정적"을 낸다).
- **한계**: 흐름 A에서 찾을 수 있는 것은 dynamic_e(처음 기울기)뿐이다. 금속의 E는 속도에 거의 무관하고, 하중계 떨림이 처음 기울기를 흐린다. 그래서 흐름 A의 단계 2는 사실상 "정적 결과로 충격 곡선이 맞는가"의 확인이다. 최대 하중이 모자라면 속도에 따른 항복 증가 항(Cowper–Symonds C·p)이 필요하고, 이는 재료 모델에 키를 더하는 별도 작업(C1c)이다 — §16.14 질문 1.
- 한 계획에 준정적·충격 압축 케이스를 함께 둘 수 있다(같은 시편 종류, D13·`by_materials`). 검증 역할 묶음은 시험마다다(`role.compression.impact@1`).

### 16.9 출력·지표·목적

- 하중 = 아래 평판 반력(D7), 가로축 = 시간. 위 평판 변위는 F–δ 보기와 진단용으로 남긴다(목적은 F–t 하나).
- `resources/profiles/objectives/compression_impact_v1.json`: `curve` force_time, 지표 peak_force 1·contact_time 1·loading_slope 1·impulse 0·rise_time 0(요구 10 %·도전 5 %), `r2_weight` 0.5, `failure_weight` 0, `failure_required` false, `min_overlap_fraction` 0.5, `time_align` onset, `onset_fraction` 0.05. 까닭: 최대 하중·접촉 시간이 흐름 응력을, 처음 기울기가 dynamic_e를 담는다. 충격량은 ≈ m·v₀(1 + 되튐 몫)이라 재료가 아니라 입력(질량·속도)을 본다 → 가중 0, 게이트에서만 본다.
- `resources/profiles/gates/compression_impact_qualification_v1.json`: `required_metrics` peak_force·contact_time·impulse, 10 %, `min_r2` null, `require_failure_match` false. 충격량만 떨어지면 질량·속도 입력부터 의심하라는 뜻이다(화면 글은 C3).
- 펄스 잘림: 평가가 이미 `sim_pulse_incomplete`를 단다(`objectives.py` 151~152). 컴파일 검사(§16.4)가 미리 경고한다. 해석이 일찍 멈추면 판독기의 `early_termination`.
- 시작점 맞춤: 해석은 닿은 순간(t = 0)부터, 시험은 트리거부터다. 같은 절대 하중(시험 최대의 5 %)을 넘는 시점으로 맞춘다(`curves.py` 395~413). 그 하중은 탄성 올라감 안이라 이동량이 작다(예시에서 1 μs 아래).

### 16.10 화면(C3에 넘길 것만)

- 압축 탭 "케이스별 하중" 표(`CaseLoadTable(combo=True)`)에 "방식" 칸 콤보(준정적·충격) 하나. 바꾸면 `set_case_test`. 데이터가 붙은 케이스는 칸을 잠그고 말풍선으로 까닭을 적는다. 열 8개를 1280 폭에 맞춘다(`COMBO_CAPS` 조정, 갈무리로 확인). 추가 줄의 [방식 ▾]는 지금 방법 화면에서 숨긴 `new_test`(`case_loads.py` 263)를 켜는 선택 인자로 — 굽힘·CHIT 방법 화면 픽셀은 그대로.
- 질량 칸(g): 충격은 필수(비우면 저장 거절), 준정적은 선택(D15). 지금은 하중에 `mass`가 없으면 칸이 잠긴다(`case_loads.py` 349) — 압축 탭에서는 두 방식 모두 연다.
- 속도 칸 말풍선: 준정적 "위 평판이 계속 내려오는 속도", 충격 "위 평판이 시편에 닿는 순간의 속도(낙하 높이 h면 √(2gh)), 그 뒤 느려집니다". 종료 시간 말풍선: 준정적 "끝 변위 / 속도", 충격 "데이터 길이 × 1.5".
- 방식을 바꿔도 보이는 칸은 같고 값·말풍선만 바뀐다(Time step은 둘 다 — 충격에서 음수면 경고).
- 표 아래 안내(`hint.setText`)에 두 방식을 한 줄씩. `features.yaml`에 방식 칸, `changelog.yaml` 한 줄("- 추가: 충격 압축 — 위 평판 질량과 닿는 속도로 누르는 시험, 케이스마다 고름").
- 4번 시험 고르기에 "충격 압축"(설명서에서 자동), 단계 기본 목적·게이트도 설명서에서. 6번은 CHIT와 같은 F–t 카드(시작점 맞춤 이동량·펄스 잘림 표시).
- 에이전트: `case_add`·`case_set`에 선택 칸 `test_id`(같은 연결의 시험만) → 스키마 모양이 바뀌므로 `TOOLSET_VERSION` 마이너 하나와 스냅숏 갱신.
- `ui/fit_keys.py` 압축 갈래(§9.3)의 충격 글: dynamic_e "충격 압축의 처음 기울기는 하중계 떨림이 섞여 탄성계수를 정하기 어렵습니다".

구현 메모(C3a, 코드를 따른다):

- 방식 칸은 `CaseLoadTable(modes=per_case_test)`의 `C_MODE` 열이다. 콤보 글은 두 이름에 함께 든 말을 뺀 "준정적"·"충격"(8열을 1280 폭에 넣으려고), 전체 이름은 말풍선. 바꾸면 `set_case_test` 후 "{케이스}: 방식을 {이름}(으)로 바꿔 저장했습니다 — 속도·종료 시간이 그 방식의 처음 값이 됐으니 확인하세요."
- 데이터가 붙은 케이스의 방식 칸은 잠그지 않고 열어 두되, 바꾸면 서비스 거절 글을 그대로 보이고 콤보를 되돌린다(말풍선에 까닭). 잠긴 칸은 왜 못 고치는지 보이지 않아서다.
  거절은 저장 안 한 하중 편집을 저장하기 **전에** 서비스와 같은 판정(`ProjectService.check_case_test`, `set_case_test`와 같은 `_retargeted`)으로 본다 — 거절될 바꾸기에서는 프로젝트 파일을 쓰지 않고, 고치던 글자는 칸에 남는다(`ui/test_compression_panel.py` 거절 전후 바이트 같음).
- 방법 화면 [하중 추가]의 새 케이스 ID 짓는 법은 연결 속성 `RecipeLink.new_case_id`("" 굽힘·CHIT·테이프 정적, `"target"` 테이프 고속, `"target_tag"` 압축)가 정한다. 화면은 연결 종류 이름을 나열하지 않는다(`test-kind.md` 표).
- 질량 칸: 충격은 필수(비우면 저장 거절), **준정적은 잠근다**(설명서 `load_defaults`에 `mass`가 없음 — 처방 속도에서는 질량이 반력에 거의 들지 않는다, D15 안내). 위 "두 방식 모두 연다"와 다르다. 준정적 질량이 필요해지면 `COMPRESSION_STATIC.load_defaults`에 `mass`를 더하면 칸이 열린다.
- 속도 단위는 지금 하중 표처럼 mm/s다(m/s로 바꾸지 않았다).
- 추가 줄의 방식 콤보(`new_test`)는 선택한 줄의 방식을 따른다. 굽힘·CHIT 방법 화면은 `modes`를 주지 않아 그대로다.

### 16.11 T3와 겹치는 곳

| 파일 | C1b 수정 | T3(f80101c) 수정 | 충돌 |
| --- | --- | --- | --- |
| `domain/test_kinds.py` | 216 다음 정의, 208 표시 이름 | 69~71 칸 셋, `TAPE_STATIC` 뒤 `TAPE_IMPACT`, `__all__` | 낮음(사이에 `TAPE_STATIC` 12줄). 새 칸을 쓰지 않으므로 병합 순서와 무관 |
| `infrastructure/solvers/mock.py` | 527 한 줄(`_mapping` 조건), 파일 끝 압축 함수 | `_case_mapping`(543~544) 다시 씀, 상수·`_respond_dupont` 추가 | 낮음(527과 543은 15줄 떨어짐). `_case_mapping`은 건드리지 않는다 |
| `lsdyna/compression_deck.py` | 분기·카드 | — | 없음. `chit_deck`에서 새로 가져오는 도우미가 없다(처음 속도 카드는 글로 쓴다 — `_velocity`·`tip_density`는 T3가 `rig_deck`로 옮긴다) |
| `domain/geometry.py` 163 | 튜플에 하나 | 111~128 | 없음 |
| `bootstrap.py` 177~178 | 등록 두 줄을 반복문으로 | 174 다음 두 줄 | 낮음(C1 때와 같이 한 줄 떨어짐) |
| `application/recipe_links.py` | `RecipeLink` 끝(189 다음)에 칸 하나·메서드 하나 | 71~84(`CompileScope.rate`) | 없음 |
| `application/project_service.py` | 817 다음 메서드 하나 | 180~191·855~866·883~886·1142 | 낮음(855와 38줄 떨어짐) |
| `application/compression_recipes.py` | 241~291 | — | 없음(T3 뒤 `scope.rate`로 바꿀 수 있음, 선택) |
| `recipe_compiler.py`·`evaluations.py`·`pipeline.py` | 고치지 않는다 | `stage_rate`·`unseen_keys` 검사 | 없음. `rate_by_stage` 거짓이라 `stage_rate` = `material_rate` = dynamic |

- `impact_record`라는 칸은 T3 f80101c에 없다(확인: `git grep`). 나중에 생겨도 C1b가 그 칸을 쓰지 않으므로 영향이 없다.
- C3의 화면 몫(§16.10)은 §12 권고대로 T3 PR B 병합 뒤에 한다.

### 16.12 시험·완료 기준

새 시험(5):
- `unit/test_compression_impact_kind.py`: 설명서 값, `by_jig_kind`가 두 시험을 가름(지그 종류가 시험마다 하나), `auto_end_time_s("compression_impact", …)` = 1.5 × 길이, 플러그인 검사 글(질량 없음·0 이하·충격체·지그 덮어쓰기·레시피 없음), setup의 `initial_velocity`·질량, 지표·곡선, 목적·게이트 파일, `package_test_issue` 짝 표의 충격 열, 시험 ID 글이 정한 곳(설명서·`COMPRESSION_TESTS`·플러그인) 밖에 없음.
- `unit/test_compression_impact_case.py`: 탄성만이면(σy를 아주 크게) 반정현과 같음(최대 v₀√(km), 접촉 π√(m/k), 1 % 안), 충격량 = m(v₀ + v_되튐)(1e-3 안), δ_max가 에너지 균형(½mv₀² = ∫F dδ)과 1 % 안, 마찰이 크면 최대↑·접촉↓, 짧은 종료 시간이면 `pulse_incomplete`, 70 %를 넘으면 NUMERICAL_FAILURE, 같은 입력 두 번 같은 바이트, 컴파일 검사 다섯 글, `resistance`로 바꾼 `curve_of`가 `resistance`와 같은 바이트이고 C1 곡선과 같음(아래 기준값, 실수 상대 1e-9).
- `unit/test_compression_impact_deck.py`: `main.k`에 처음 속도 카드(pid 3, vz −v₀)만 있고 처방 운동·속도 곡선이 없음, `model.k` 밀도 = m / 부피, 같은 질량이면 준정적·충격 `model.k`가 같은 글, 채널·부호·곡선, 줄 80자, 준정적 `main.k`·`model.k`·메타 바이트 불변(첫 커밋에서 C1 결과의 지문을 떠서 고정 — T3 A0와 같은 방식).
- `integration/test_compression_impact_run.py`: 등록 고정 장치 + Mock. 흐름 A(정적 → 확정 → 충격 dynamic_e) 합격·확정·발행, 흐름 B(충격만, σy·Etan)로 가짜 측정값 되찾기(σy 5 % 안), 한 확정본에 두 방식 케이스, 데이터 등록 → 종료 시간 1.5 × 길이(간극 0), `set_case_test`(데이터 없으면 바뀜·단계 옮김·질량 유지, 데이터 있으면 거절, 굽힘 케이스 거절), 준정적 계획 해시 불변.
- `integration/test_compression_impact_solver.py`: 가짜 LS-DYNA 결과(`tests/fixtures/lsda_writer.py`)로 F–t·F–δ 판독, GPU 판독(`c2_fz`·`rb3_dz`), 펄스 잘림 표시.

고칠 기존 시험: `unit/test_compression_kind.py` 41(표시 이름), 그리고 구현 때 더한 `unit/test_compression_independence.py`(플러그인 둘을 함께 보고, `compression_case`가 가져올 수 있는 모듈에 `hashing`을 더함 — `CompressionLoad.kind`의 OMIT_DEFAULT). 고정 장치 `tests/fixtures/compression.py`는 충격도 등록하도록 넓힌다(기존 호출 그대로; 더한 것: `KINDS`·`IMPACT_LOAD`·`TRIGGER_S`, `compression_case(impact=, end_time=)`, `write_results(time=, top_scale=, energies=)`, `measured_impact`·`add_impact_dataset`).
지킬 기존 시험: C1 압축 시험 9개 전부, `unit/test_mock_chit.py`·`test_mock_solver.py`(매핑 조건 변경), `test_lsdyna_chit_deck.py`·`test_gpu_chit_output.py`·`test_legacy_chit_goldens.py`·`test_legacy_goldens.py`, `test_test_kinds.py`, `test_recipe_compiler.py`, `test_tape_*.py`, `test_package_kind_rules.py`, `test_module_independence.py`·`test_layering.py`; `integration/test_nondefault_snapshot.py`·`test_knowledge_hash_invariance.py`·`test_project_editing.py`.
완료 기준: 위 시험 통과, 시험 ID로 가르는 코드 0, 준정적 덱·계획 해시 바이트 불변, 준정적 곡선·Mock payload는 C1 값과 같음, `python3.11 tools/ci/check_syntax.py` 통과. 화면에는 아직 보이지 않는다(등록은 C3 마지막 커밋).
바이트 불변은 C1 커밋(R2 뒤 c04cc5b)에서 뜬 지문으로 고정했다: 준정적 덱(세 모양 × 하중 둘, main.k·model.k·메타·출력 정의) `d030d6c9…f185`(`unit/test_compression_impact_deck.py`), 세 모양 준정적 계획 해시 `a7ddcb08…c68b`(`integration/test_compression_impact_run.py`, Linux에서만: 계획에 든 확정본 메쉬 지문(cos·sin 좌표 바이트)·메쉬 검사 실수와 합성 곡선의 dataset_id 끝자리가 Windows numpy에서 달라 같은 해시가 나올 수 없고, 메쉬 값은 시험 입력을 반올림해도 막을 수 없다). 준정적 곡선(`unit/test_compression_impact_case.py`)과 Mock payload(`integration/test_compression_impact_solver.py`)는 log·pow·cos·sin의 끝자리가 OS·numpy 판마다 달라 바이트 지문이 Windows에서 갈리므로, 같은 C1 코드로 만든 값(`tests/fixtures/compression_c1_reference.json`)과 비교한다: 구조·키·글·정수는 그대로, 실수는 상대 1e-9, payload의 메쉬 지문은 케이스 메쉬의 지문인지와 좌표 1e-9 mm 반올림 지문(`legacy_bend.rounded_mesh_digest`)으로 본다.

### 16.13 위험·LS-DYNA 확인 항목

- **변형률 속도 항이 없다**(16d): 속도에 민감한 재료면 정적 σy로 푼 충격 최대 하중이 모자라고 흐름 A의 dynamic_e로는 메울 수 없다. 게이트가 떨어지면 C1c(재료 모델 키 추가)가 답이다.
- **하중계 떨림**: 시험 F–t에는 하중계·받침의 떨림이 섞이고 해석에는 없어 R²·처음 기울기가 흔들린다. 필터는 넣지 않는다(T3와 같음).
- **질량 배율**: Time step이 음수면 시편에 질량이 붙어 하중이 바뀐다(경고만).
- **질량 비**: 위 평판(예시 5 kg)이 시편(약 2 g)의 2천 배다. 접촉 벌점 강성은 시편 쪽에서 정해져 괜찮다고 보지만(가정) 확인한다.
- LS-DYNA로 돌려 볼 것(§14.2 목록에 ⑨~⑭로 더한다): ⑨ `*INITIAL_VELOCITY_RIGID_BODY`가 CON1 4·CON2 7 강체에 z 속도만 주는지 ⑩ 처음 운동 에너지 ½mv₀² = 끝의 내부 + 운동 + 미끄럼 에너지(GLSTAT, 1 % 안 — 확인 도구는 미끄럼 에너지를 읽지 않아 (내부 + 운동 + 모래시계)를 0.90 ~ 1.01로 본다) ⑪ 충격에서 모래시계 에너지 < 내부 에너지 10 % ⑫ 위·아래 접촉 최대 하중 차이(응력파·시편 관성, 5 % 안 기대) ⑬ 되튐 뒤 접촉이 떨어지고 다시 붙지 않는지 ⑭ GPU에서 처음 속도 강체의 `rb3_dz`·`c2_fz`. 출력 간격(종료 시간/1000, 예시 1.5 μs)이면 탄성 올라감(예시 7 μs)에 점이 다섯 개다 — 모자라면 충격만 간격을 줄인다(덱 상수 하나).

### 16.14 사용자에게 물을 것(결과를 바꾸는 것만)

1. 충격 압축으로 무엇을 찾으려는가? 지금 재료 모델에는 속도에 따라 항복 응력이 오르는 항이 없어, 정적 결과를 고정한 충격 단계는 탄성계수(dynamic_e)만 바꿀 수 있다. 권장: C1b는 (가) 정적 결과로 충격 곡선이 맞는지 보는 흐름 A와 (나) 충격 데이터만으로 항복·경화를 찾는 흐름 B까지만 한다. 속도 영향(Cowper–Symonds C·p, `*MAT_024`에 칸이 있다)을 함께 찾아야 하면 재료 모델에 값 둘을 더하는 작업을 따로 잡는다(C1c — 재료 모델 목록·후보·도구 스냅숏이 바뀐다).
2. 충격 시험 데이터는 하중–시간이고 하중계는 아래 받침 쪽인가? 권장: 그렇다고 보고 만든다. 하중계가 떨어지는 추(위 평판) 쪽이면 하중을 위 접촉에서 읽어야 하고(덱 상수 하나), 하중–변위 데이터만 있으면 가로축을 변위로 둔 다른 설명서가 필요하다.

### 16.15 구현 때 `docs/decisions.md`에 쓸 문장(앞에 "단계 29: ")

- 충격 압축은 시험 종류 `compression.impact@1`로 두고 같은 압축 탭·같은 시험 레시피를 쓴다 · 확정본은 시편 × 방법이고 방식은 케이스의 시험·하중이 정한다.
- 충격 압축은 준정적과 다른 지그 종류(`compression_impact`)를 쓴다 · 지그 종류로 설명서를 찾는 곳(종료 시간 식·Mock 출력)이 첫 설명서를 돌려주므로.
- 압축 덱은 하중 계획의 종류(처방 속도 / 처음 속도)로 위 평판 카드를 고른다 · 시험 ID로 가르지 않고 CHIT와 같은 칸을 쓴다.
- 케이스 방식은 시험 데이터가 없을 때만 바꾼다 · 준정적은 하중–변위, 충격은 하중–시간 데이터라 한 데이터를 둘이 쓸 수 없음.

## 17. 속도 항 옵션(C1c 재료 계산 · 공용 속도 고르기는 C3)

사용자 12-24 "기본은 단일 속도 단독피팅할래. 대신 속도항은 속도가 2개이상 하중커브면 옵션으로 할수는 잇게하고싶어." 그리고 "속도 관련에서 압축이든 테이프든 속도의존없이 단일 커브에 단일 속도가 기본이야. 둘다 gui나 속도 의존 옵션에 선택이 통일성 잇어야해." → (가) 충격 압축의 **기본**은 한 속도의 하중–시간 곡선으로 그 속도의 카드(σy·Etan, 속도 항 없음)를 정하는 것이다. (나) 변형률 속도 항(Cowper–Symonds, σ = σs(εp)·(1 + (ε̇/C)^(1/p)), `*MAT_024` 둘째 카드 C·P)은 **고를 수 있는 옵션**이다. (다) 고르는 방법·화면·글은 테이프 고속과 **같은 것**을 쓴다.

**공용 규칙은 테이프 고속 계약 `stage28-tape-impact.md` §9.1**(PR 135 `feat/tape-impact-tab`, 아직 main에 없음)이다. 그 절의 시험과 무관한 부분을 그대로 쓴다: `application/speed_plan.py`(속도 묶음 `SAME_SPEED = 1.15`, 고르기 "한 속도 카드 · v m/s"(처음 값) / "속도 항까지 · v1, v2 m/s", `current_choice`·`choose_speed`), 자료형을 늘리지 않고 계획 파일의 `lock_from`으로 두 방식을 구별, `TestKind.rate_by_stage`·`TestKind.rate_params`, 한 속도 계획이면 `RunPlan.baseline`에서 `rate_params`를 뺌, 바탕 단계 순서 ①같은 계열 정적 단계 → ②방금 뺀 단계 → ③같은 계열 정적 시험의 피팅 케이스 → ④가장 느린 속도 묶음, `speed_scope` 알림. 이 절의 첫 초안(압축 전용 판정 함수 `domain/rate_terms.py`·10 % 기준·`TestKind.rate_terms`·역할 검사 예외)은 이 결정으로 **버렸다**.

C1c는 그와 겹치지 않는 **재료 쪽만** 한다(재료 키·카드·판독·단위 표·후보 행·Mock). 공용 부분과 화면·설명서 칸·템플릿·도움말·에이전트는 PR 135가 main에 들어간 뒤 C3에서 얹는다(§17.7). 화면·도움말·컴파일 경고의 예는 **시험으로 잰 값** "6061-T6 시험 평균 C 1.288e6 /s · p 4(Hsu & Jones 2004)"(`domain/hardening.py` `RATE_EXAMPLE`, C3b)를 쓴다. 이 절과 시험·Mock의 예시 값 C 6500 /s·p 4는 **교과서 값**(알루미늄 합금, Jones, *Structural Impact*)이고 실제 합금보다 속도 효과가 크게 나온다. 줄 번호는 C1c 구현 커밋 기준이다.

### 17.1 결정 요약

| # | 결정 | 근거·확인 |
| --- | --- | --- |
| 17a | 재료 모델 `plastic_erosion@1`의 `_SPECS` 끝(`coh_*` 뒤)에 선택 키 둘: `cs_c`(C, 1/s, 1e-2 ~ 1e8)·`cs_p`(p, -, 0.5 ~ 20). role `dynamic`, optional, 기본값 없음, `bound_rule` ratio, `scale_kind` "" | 같은 모델의 속도 계수 `coh_t1`·`coh_s1`도 dynamic·optional이다. 끝에 두어 다른 키의 순서·후보 행 순서가 그대로다(`plastic_erosion.py` 93~98) |
| 17b | **값이 없으면 어디에도 나타나지 않는다**: 재료 필드 c·p 없음 → 카드 C·P 칸은 지금처럼 0.0, 컴파일러 단위 표·`fit_key_options` 행에도 없다 → 모든 기존 덱(PKG·CHIT·굽힘·테이프·테이프 고속·압축 C1·C1b)·payload·계획 해시가 바이트 그대로 | 확인: 레거시 golden·CHIT golden·테이프·압축 시험 통과, C1b 흐름 A·B 계획 해시를 C1c 앞 코드로 뜬 값으로 고정(`integration/test_compression_rate_run.py`) |
| 17c | 짝 규칙: 둘 중 하나만 있으면 INVALID_INPUT, 경로 = 있는 키, 글 `RATE_PAIR_MSG` "속도 항 C(cs_c)와 p(cs_p)는 함께 있어야 합니다 — 재료 값에 둘 다 넣거나 함께 찾으세요" | 점착 요소 속도 계수 짝 규칙과 같은 모양. 기준값의 반쪽은 컴파일 `baseline.<키>`, 찾는 키의 반쪽은 `fit_key_conflicts`가 `material_keys`로 알린다(따로 짝 검사를 두지 않음) |
| 17d | 필드는 **rate가 "static"이 아니고 `*MAT_024` 카드(sigy 필드)인 재료에만** 싣는다: elastic·cohesive·card 모드와 항복 값이 없는 auto 재료(→ `*MAT_001`), 준정적으로 푼 단계에는 값이 있어도 쓰지 않는다 | `resolve`의 기존 규칙(static이면 e = static_e, 점착 요소는 static이면 속도 항 끔)과 같은 자리(`plastic_erosion.py` 216~217) |
| 17e | 공용 속도 고르기는 테이프 §9.1을 그대로 쓴다. "속도 2개 이상" 문턱은 **`SAME_SPEED = 1.15`로 정해졌다**(첫 초안의 10 %·`WIDE_SPEED` 질문은 닫음) | 사용자 "둘다 … 통일성". 압축 전용 판정 함수를 두지 않는다 |
| 17f | 두 방식은 **단계 구성**으로 갈린다(`lock_from`): 한 속도 카드 = 충격 압축 단계 하나·확정값 없음·정적 이름 값 σy·Etan, 속도 항까지 = 바탕 단계 → 충격 압축 단계(`lock_from` = 바탕)·`rate_params` cs_c·cs_p. **역할 검사는 그대로다**(cs는 dynamic이라 확정값을 받는 단계에서만 찾는다) | 첫 초안의 "역할 검사의 예외"(단독 단계에서 σy와 C를 함께 찾음)는 버렸다 — 한 곡선으로는 σy와 C가 서로 메워진다(§17.6). **C3b 고침**: 준정적 곡선 없이 속도가 다른 충격 곡선이 2개 이상일 때만 함께 맞춤 단계(확정값 없음, σy·Etan·C(·p))를 허용한다 — 속도가 둘 이상이면 메워지지 않는다(§17.6 첫 줄 둘째 칸). 한 속도면 컴파일 오류(§17.13) |
| 17g | 압축의 바탕 단계는 **①준정적 압축(`compression.static@1`) 단계 또는 ③그 피팅 케이스**다. **④(가장 느린 충격 속도)는 압축에 쓰지 않는다** — C3b 구현: 설명서 칸 `TestKind.rate_base`("slowest" 테이프 고속 = ④를 씀, "joint" 충격 압축 = ④ 대신 함께 맞춤, §17.13). 시험 이름을 적지 않는다 | Cowper–Symonds 배율은 어느 속도에서도 1보다 크다(기준 속도가 없다). Mock: 2.5 m/s 곡선을 속도 항 없이 맞춘 σy가 정적 값의 1.46배, 그 위에 5 m/s로 C·p를 찾으면 C가 범위 끝으로 가고 곡선이 6 % 어긋남(§17.6). 테이프의 로그 1차식은 기준 속도에서 속도 항이 0이라 ④가 맞는다 |
| 17h | 기준 속도 바꾸기 없음 | Cowper–Symonds에는 기준 속도 칸이 없다(`REFERENCE_RATES`에 cs 키 없음) |
| 17i | 처음 값 묶음(`default_speed`) = 테이프처럼 **가장 빠른 묶음** | 같은 질량이면 빠를수록 많이 눌려 항복·경화가 가장 잘 드러난다(Mock 5 kg 원기둥: 최대 압하 1.25 m/s 2 % · 2.5 m/s 5 % · 5 m/s 16 % · 10 m/s 37 %) |
| 17j | 한 속도 카드가 찾는 정적 이름 값 = **σy·Etan**. static_e는 넣지 않는다 | 충격 F–t의 처음 기울기에는 하중계 떨림이 섞여 탄성계수를 정하기 어렵다(§16.10). 경화식 재료는 기존 `law_key_conflict`가 Etan(·Swift σy)을 회색으로 만든다 |
| 17k | Mock(충격 1자유도)은 재료 필드 c·p가 있을 때만 흐름 하중에 β(ε̇)를 건다. 없으면 C1b와 같은 연산(배열이 비트 단위로 같음) | §17.5 |
| 17l | 재료카드 가져오기(단계 18 판독기)는 바꾸지 않는다: C·P가 0이 아닌 카드는 지금처럼 원본 카드 | `card_reader.py` 51 `_MAPPED_024`. 값 카드로 읽게 하면 같은 파일을 가져온 결과가 바뀐다. 시험으로 고정(`unit/test_mat024_rate.py`) |
| 17m | 물리 타당성 가드·재료 지식(단계 22): cs 값은 참고값표에 **추정 항목으로만** 둔다(EMC·솔더·알루미늄·스테인리스, stage22 §3.11, 2026-12-25 고침 — 처음에는 두지 않기로 했다). 판정은 그대로 "unchecked"이고 절대 한계는 모델 범위다. [재료 추천]은 재료가 이미 cs 값을 쓸 때만 cs 값을 내고, 그 밖에는 메모로만 참고값을 알린다 | 사용자 12-24 "압축시험 전문가 문서도 보충해". C·p는 합금·열처리마다 몇 자리씩 달라 출처로 확인한 한계를 둘 수 없으므로 출발점으로만 쓴다. 확인: 추정 항목은 `basis_from`이 빼고(`unchecked`), `proposal._plan_params`가 cs를 거른다(`unit/test_compression_knowledge.py`) |

### 17.2 재료 키(구현, `plugins/materials/plastic_erosion.py`, `domain/hardening.py`)

| 키 | 단위 | 모델 범위 | role | 칸 | description |
| --- | --- | --- | --- | --- | --- |
| `cs_c` | `U.STRAIN_RATE`(1/s) | 1e-2 ~ 1e8 | dynamic | optional, ratio | "속도 항 C: σ = σs·(1 + (ε̇/C)^(1/p)), *MAT_024 C" |
| `cs_p` | `U.DIMENSIONLESS` | 0.5 ~ 20 | dynamic | optional, ratio | "속도 항 p(*MAT_024 P)" |

- 이름·짝·배율은 `domain/hardening.py` 끝(154~165)에 둔다: `RATE_KEYS`, `RATE_FIELDS`(파라미터 → 재료 필드 c·p), `RATE_PAIR_MSG`, `rate_factor(ε̇, C, p)`(C·p가 0 이하이거나 ε̇ ≤ 0이면 1). 재료 모델·인코더·컴파일러·서비스·압축 Mock이 함께 가져온다. 압축 Mock의 import 집합이 그대로라(`test_compression_independence`) 새 모듈을 만들지 않았다.
- `domain/materials.py` `PARAM_UNITS`에 두 줄(솔버 덱이 확정값 정적 필드 지문을 다시 계산할 때 쓴다. 모델 단위와 같음을 시험이 고정).
- **단위 표**(`application/recipe_compiler.py` 348~353): cs 키는 (1) 기준값에 있거나 (2) 계획의 어느 단계가 찾거나 (3) 계획이 받는 프로젝트 확정값 파일(`lock_from: project:…`)의 키일 때만 넣는다(`_project_lock_keys` 224~). (2)는 실행이 확정값을 만들 때 찾은 키의 단위를 이 표에서 꺼내므로, (3)은 확정값 검사(`verify_lock`)가 단위를 맞춰 보므로 꼭 필요하다. 세 규칙은 변이 시험으로 확인했다(규칙을 빼면 C1b 해시 고정·확정값 파일 시험이 실패).
- **후보 행**(`application/project_service.py` `fit_key_options` 1283): cs 행은 기준값에 그 재료의 값이 있을 때만 낸다 → 인자 없는 지금 호출(4번 변수 창·에이전트 `fit_key_options`·`set_search_bounds`의 아는 키)의 결과가 그대로다. C3에서 "속도 항까지" 단계의 후보로 늘 보이게 넓힐지는 §17.7.
- **규칙 검사**: `law_key_conflict`(87~88)·`fit_key_conflicts`(109~112)에 한 갈래 — 항복 값(sigma_y·경화식 계수)이 없는 재료의 cs 키는 `NO_YIELD_RATE` "항복 응력이 없는 재료는 탄성 카드라 속도 항이 쓰이지 않음(…)". elastic 모드는 기존 검사가, cohesive는 `uses_param`이 막는다. 원본 카드 재료는 기존 `raw_key`가 막는다(표를 가질 수 있는 유일한 카드).

### 17.3 `*MAT_024` 카드·판독·LS-DYNA 규칙(`infrastructure/solvers/lsdyna/material_cards.py`)

- 쓰기: 둘째 카드 두 곳(경화식 178, 이선형 195)을 `(f.get("c", 0.0), f.get("p", 0.0), lcss, 0, 0.0)`로. 값이 없으면 글자가 지금과 같다(시험: 같은 재료의 카드가 둘째 카드 한 줄만 다르고, 값이 없으면 `       0.0       0.0         0         0       0.0`).
- 읽기: `decoded_to_parameters`의 `*MAT_024` 갈래(386~391)에서 C·P가 둘 다 0이 아니면 `cs_c`·`cs_p`를 넣고, 둘 다 0이면 넣지 않아 예전 카드의 판독 결과가 그대로다. 하나만 0이 아니면 CARD_INVALID "C·P 중 하나만 0이 아니다 — 값으로 바꿀 수 없는 카드"(이 인코더는 반쪽을 쓰지 않는다). 발행 카드(`publish/material.k`)를 라이브러리가 되읽을 때(`local_library.py` 85·303) 속도 항이 빠지지 않는다(시험: 이선형·경화식 왕복, 발행 카드 왕복).
- 발행·승인: `mat_export`·`local_library`·`approval_service`는 기본 rate("dynamic")로 풀므로 속도 항까지 계획의 발행 카드에 C·P가 실린다(시험으로 확인). 한 속도 계획은 C3의 "`RunPlan.baseline`에서 `rate_params`를 뺌"으로 C·P가 없는 카드가 된다.
- LS-DYNA 규칙(매뉴얼 기준, 실기 확인 ⑮~⑲):
  - C·P가 0이면 속도 효과가 없다. 지금 모든 덱이 0.0·0.0으로 돌고 있어 이미 기대하는 동작이다.
  - LCSS가 **곡선**이면 C·P가 곡선 전체를 β = 1 + (ε̇/C)^(1/p)배 한다. LCSS가 **표**(속도별 곡선)면 C·P·LCSR이 무시된다. 이 인코더는 표를 쓰지 않는다.
  - LCSR(속도 배율 곡선) = 0, VP = 0(기본: 전체 변형률 속도로 배율 — 교과서 Cowper–Symonds 값과 같은 뜻). 하중이 떨리면 VP = 1(소성 변형률 속도)로 바꾸는 상수 하나이고, 바꾸면 찾은 C·p의 뜻이 달라지므로 `ENCODER_VERSION`을 올린다.

### 17.4 공용 속도 고르기에 압축을 얹는 값(C3, PR 135 병합 뒤)

| 칸·규칙 | 압축 값 | 비고 |
| --- | --- | --- |
| `COMPRESSION_IMPACT.rate_by_stage` | True | 확정값이 없는 단계는 "static"으로 푼다 → 한 속도 카드 단계에 C·P가 실리지 않는다. **함께 바뀌는 것**: 그 단계의 탄성계수가 dynamic_e에서 static_e로(C1b 흐름 B처럼 기준값에 dynamic_e가 있으면 payload가 달라진다 — 의도한 차이로 시험 기대값을 고친다). 흐름 A(확정값을 받는 단계)는 그대로 |
| `COMPRESSION_IMPACT.rate_params` | `("cs_c", "cs_p")` | 한 속도 계획이면 `RunPlan.baseline`에서 뺀다(경고 "한 속도 카드라서 재료 표의 속도 값(…)은 쓰지 않습니다") |
| `COMPRESSION_IMPACT.fit_keys` | `(("sigma_y", "etan", "cs_c", "cs_p"), ())` | 테이프 고속과 같은 모양(정적 이름 + 속도 항, role로 가른다): 한 속도 카드 = σy·Etan, 속도 항까지의 충격 단계 = cs_c·cs_p. C1b의 dynamic_e 기본 체크는 빠진다(흐름 A의 dynamic_e는 "직접 고름"으로 남음) |
| 한 속도 카드가 찾는 값 | σy·Etan | 17j |
| 처음 값 묶음 | 가장 빠른 묶음 | 17i |
| 바탕 단계 | ① → ② → ③(준정적 압축). **④ 없음** | 17g. "속도 항까지"는 속도가 다른 곡선 2개 이상(준정적 압축 곡선도 하나로 셈)이면 고를 수 있다. 준정적 곡선이 있으면 그 단계가 바탕, 충격 속도만 둘 이상이면 함께 맞춤(§17.11 답 (나), §17.13) |
| `COMPRESSION_IMPACT.rate_base`(C3b) | `"joint"` | 테이프 고속은 처음 값 `"slowest"`(바뀌지 않음) |
| `rate_labels`·`speed_values`·`rate_name`(C3b) | `("속도 항 C", "속도 항 p")`, `("항복 응력·경화 기울기(σy·Etan)", "속도 항 C·p")`, "변형률 속도" | 고르기 칸 옆 글과 "이 속도에서만" 글의 이름(테이프와 같은 글 틀) |
| 기준 속도 바꾸기 | 없음 | 17h |
| `speed_scope` | "이 카드는 시험 속도 5 m/s 곡선만으로 맞췄고 속도 항이 없습니다. 다른 속도에서는 맞지 않을 수 있습니다" | 테이프 글과 같은 공용 글("시험 속도", `application/speed_scope.py` `speed_scope`) — 시험마다 속도 이름을 바꾸지 않는다. Mock: 5 m/s 카드(σy 395, 정적 참값 220)를 2.5 m/s에 쓰면 곡선이 14 % 어긋남 |
| 고르기 글 | "한 속도 카드 · 5 m/s" / "속도 항까지 · 2.5, 5 m/s" | 테이프와 같은 글·자리 |

### 17.5 Mock(`domain/compression_case.py`)

- `CompressionLaw`에 `rate_c`·`rate_p`(0 = 없음, `rated` 속성). payload에 싣지 않는다(Mock은 payload의 재료 필드에서 다시 읽는다) → `mock.py`는 고치지 않았다. `law_of`가 필드 c·p를 읽는다 — dynamic으로 푼 재료에만 있다.
- `resistance`를 탄성 선과 `flow_load`(소성 갈래, 정적 값)로 나눴다(같은 연산 순서). `curve_of`(준정적)는 속도 항을 쓰지 않는다.
- `_integrate`: `rated`가 아니면 지금 코드 그대로. `rated`면 표 = `flow_load`이고 누름 갈래에서 F = min(k·u, β(ε̇)·표 보간), ε̇ = u̇ / (H − u)(위 평판 속도로 본 시편의 참변형률 속도). 되돌기 갈래·적분 간격(정적 처음 항복 하중으로 정함)은 그대로. `impact_estimate`·컴파일 검사(§16.4)가 같은 적분을 써서 속도 항이 든 재료로 압하·펄스 길이를 어림한다.
- 확인: 속도 항이 없으면 C1c 앞 코드와 `impact_history`·`impact_estimate`·`resistance` 배열이 비트 단위로 같다(이선형·Swift × 원기둥 둘 × 2.5·5·10 m/s, 구현 때 C1c 앞 모듈과 직접 견줌). 예시(§16.2 시편·5 kg·5 m/s, C 6500·p 4): 처음 ε̇ 500 /s에서 β 1.53, 최대 하중 42.8 kN → 48.3 kN(+12.7 %), 최대 압하 높이의 21 % → 16 % — 첫 초안의 어림과 같다.

### 17.6 한 속도·두 속도로 정해지는 것(Mock 해석식, 결정적 확인)

최적화기 없이 확인했다: 한 값을 틀리게 고정하고 다른 값 하나만 황금분할 탐색으로 맞춘 뒤 곡선 차이(최대 하중 대비 RMS)를 본다. 하중계 반복 곡선의 흩어짐(1 % 쯤)보다 작으면 데이터로 가를 수 없다는 뜻이다(가상 측정값 σy 220·Etan 900·C 6500·p 4, 원기둥, 5 kg).

| 물음 | 한 속도(5 m/s) | 두 속도(2.5·5 m/s) | 뜻 |
| --- | --- | --- | --- |
| σy ±10 %를 C가 메우는가(p 고정) | 메운다: C 2.1 ~ 2.3배 틀린 값으로 곡선 차이 0.5 ~ 0.8 % | 못 메운다: 1.2 ~ 1.5 %(한 속도의 1.8 ~ 2.4배) | 한 곡선의 σy는 그 속도의 값이고(속도 효과가 섞임) 속도 항과 가를 수 없다 → 사용자 규칙 "속도 2개 이상"의 근거, 17f |
| σy·Etan을 정적 단계에서 받은 뒤 p를 두 배 틀리게 하면 C가 메우는가 | 못 메운다: 2.0 ~ 3.1 % | — | 정적 바탕(①)이 있으면 **한 충격 속도로도** C·p가 정해진다 — 한 펄스 안에서 ε̇가 500 /s → 0으로 훑이는 이상적인 Mock 곡선 덕이다(실제 곡선에서는 약하다, §17.10). 테이프 규칙의 둘째 갈래(정적 + 충격 묶음 1개)와 맞는다 |
| 가장 느린 충격 곡선을 바탕(④)으로 쓸 수 있는가 | 2.5 m/s를 속도 항 없이 맞춘 σy = 정적 값의 1.46배(1.25 m/s 1.33배) | 그 위에 5 m/s로 C·p를 찾으면 C가 범위 끝, 곡선 6 % 어긋남 | ④ 제외, 17g |

시험: `unit/test_compression_rate_case.py`(위 세 줄을 결정적 탐색으로 고정). 처음에 쓰려던 K3식 민감도(유한 차분 야코비안의 γ·σ_min)는 Mock의 고정 간격 되돌기 전환 때문에 차분 간격에 따라 값이 크게 흔들려(σy·Etan·C 한 속도 γ 3.8 ~ 79) 시험 근거로 쓰지 않았다.

### 17.7 C3에 넘길 것(PR 135 병합 뒤)

| 일 | 파일 | 내용 |
| --- | --- | --- |
| 설명서 칸 | `domain/test_kinds.py` | `COMPRESSION_IMPACT`에 `rate_by_stage=True`, `rate_params=("cs_c", "cs_p")`, `fit_keys` 바꿈(§17.4). 설명서 글 "재료 모델에 변형률 속도 항이 없어…"를 고친다 |
| 바탕 ④ 제외 | `application/speed_plan.py` | ④를 기준 속도 어댑터 함수가 있는 시험에서만 쓰는 규칙(시험 이름 없이), 고를 수 없을 때의 이유 글(§17.9 답에 따름) |
| 후보 행 | `application/project_service.py` | 속도 항까지 단계(`lock_from` 있음, 설명서 `rate_params`)에서는 기준값이 없어도 cs 행을 낼지. 내면 시작값이 없을 때 컴파일 경고(테이프 고속 시작값 경고와 같은 모양). **C3b 구현**: 단계의 시험(`test`)을 주면 그 시험의 `rate_params`를 낸다, 시작값은 §17.13 |
| 재료 이름 공유 경고 | `application/recipe_compiler.py` | 기준값에 그 재료의 cs 값이 있고 `rate_params`에 cs가 없는 dynamic 시험(CHIT·소형충격)의 단계면 경고 "재료 {m}의 속도 항(C·p)이 이 시험의 덱에도 쓰입니다 — 쓰지 않으려면 재료 값에서 지우세요" |
| 화면 | `ui/pages/stage_page.py`(고르기 줄), `material_table.py`(COLUMNS 끝 `("cs_c", "속도 항 C [1/s]", 1.0)`·`("cs_p", "속도 항 p", 1.0)`, 압축 보기의 접는 열, pkg 보기는 값이 있을 때만), `ui/fit_keys.py`(압축 갈래 글) | 테이프 고속과 같은 자리·같은 글 모양 |
| 템플릿·도움말·에이전트 | `project_templates.py`, `features.yaml`·`changelog.yaml`, `agent/tools/plan.py` 설명 한 줄 | changelog "- 추가: 충격 압축 속도 항(C·p) — 속도가 다른 하중 곡선이 2개 이상이면(준정적 압축 포함) '속도 항까지'를 고를 수 있음" |
| 확인 덱 | `tools/compression_decks.py` | C1c에서 `deck --impact --rate C P`(이름 `<모양>_impact_rate`)를 더했다. 실기 결과는 ⑮ |

C3b에서 한 것: 설명서 칸, 바탕 ④ 제외(`rate_base`), 후보 행, 화면 고르기 줄(`stage_page.py`·`stage_pick.py`), 도움말 셋, 에이전트(§11). changelog는 위 글 대신 C3a의 "추가: 압축 시험…" 줄에 덧붙였다(같은 판에 한 줄). **하지 않은 것(남은 일)**: 재료 이름 공유 경고, `material_table.py` cs 열, `ui/fit_keys.py` 압축 cs 글, 템플릿.

### 17.8 T3와 겹치는 곳

| 파일 | C1c 수정 | PR 135 | 충돌 |
| --- | --- | --- | --- |
| `plugins/materials/plastic_erosion.py` | `_SPECS` 끝 두 키, `resolve` 두 갈래 | — | 없음 |
| `domain/hardening.py` | 끝에 이름·배율 | — | 없음 |
| `domain/materials.py` | `PARAM_UNITS` 한 줄 | — | 없음 |
| `lsdyna/material_cards.py` | 둘째 카드 두 줄, 판독 여섯 줄 | — | 없음 |
| `application/recipe_compiler.py` | 단위 표 줄과 `_project_lock_keys` | 역할 검사 글·한 속도 계획 규칙·루프 앞뒤 | 낮음 — 다른 줄 |
| `application/project_service.py` | `law_key_conflict`·`fit_key_conflicts` 한 갈래, `fit_key_options` 두 줄 | 데이터 등록 쪽 | 낮음 |
| `domain/compression_case.py`·`tools/compression_decks.py` | Mock 배율, `--rate` | — | 없음 |
| `domain/test_kinds.py`·`speed_plan.py`·화면 | 안 고침(C3) | 새 칸·새 파일 | C3에서 얹는다 |

### 17.9 시험·완료 기준(C1c)

새 시험(3 파일 + 1 고침):
- `unit/test_mat024_rate.py`(19): 파라미터 표·`PARAM_UNITS`·β, 짝 오류(경로 = 있는 키)·범위 밖 넷, 필드는 dynamic `*MAT_024`에만(이선형·경화식), elastic·항복 없는 auto·cohesive·card는 무시, 이선형·경화식(LCSS 곡선) 카드 둘째 줄에 C·P와 값이 없으면 지금 글자(바뀌는 줄은 둘째 카드 하나), static으로 풀면 같은 카드, 발행 카드 판독 왕복(이선형·경화식), 반쪽 카드는 CARD_INVALID, 재료카드 가져오기는 C·P 카드를 원본 카드로.
- `unit/test_compression_rate_case.py`(9): dynamic 필드에서만 속도 항을 읽음, 속도 항이 없거나 반쪽이면 배열이 같음·`resistance` = min(탄성, `flow_load`), 예시 +13 %·압하 21 → 16 %·빨리 떨어짐·어림도 따라옴, 준정적 곡선은 그대로, §17.6 세 줄.
- `integration/test_compression_rate_run.py`(9): C1b 흐름 A·B 계획 해시 고정(Linux, C1c 앞 코드로 뜬 값), 값이 없으면 단위 표·후보 행에 cs 없음, 단위 표 규칙 셋(기준값·찾는 단계·프로젝트 확정값 파일), 값이 있으면 후보 행(dynamic 켜짐·static 회색), 확정값 없는 단계에서는 역할 오류·짝 오류 두 길, ① 준정적 → 충격 2.5·5 m/s에서 cs_c·cs_p 합격·확정·발행(준정적 단계 payload에는 C·P 없음, 발행 카드에 C·P, 되읽기 같은 값), 확인 덱 `--rate`.
- 고친 기존 시험: `unit/test_plastic_erosion.py`(파라미터 목록 끝·dynamic 집합), `unit/test_cohesive_material.py`(점착 요소 키 뒤에 cs 두 키), `integration/test_agent_tools_knowledge_verify.py`(모든 파라미터로 만드는 큰 사용자 참고값표에서 cs 두 키를 뺌 — 수치 칸이 늘면 메모가 하나도 남지 않아 '잘렸다는 표시' 확인이 뜻을 잃는다. 제품 규칙(수치 먼저, 남는 자리에 메모)은 그대로).

지킨 기존 시험: 압축 C1·C1b 전부, 레거시·CHIT golden, 테이프·테이프 고속(듀폰) 덱·Mock·실행, CHIT Mock·끝까지, `test_recipe_compiler`, 재료 카드·판독기·라이브러리·경화식, 점착 요소·재료 지식·타당성 가드·`test_ui_terms_stored`, `test_knowledge_hash_invariance`·`test_nondefault_snapshot`, `test_layering`·`test_module_independence`·`test_compression_independence`. `python3.11 tools/ci/check_syntax.py` 통과. 시험 ID로 가르는 코드 0.

### 17.10 위험·LS-DYNA 확인 항목

- **변형률 속도의 뜻이 해석기마다 다르다**: Mock은 위 평판 속도로 본 평균 변형률 속도, LS-DYNA는 요소마다의 유효 변형률 속도(배럴링으로 가운데가 더 빠름)를 쓴다. 같은 C·p에서 최대 하중이 다를 수 있다(⑲). Mock으로 찾은 값은 흐름 시험용이다.
- **한 충격 속도로 C·p가 정해지는 것은 Mock의 이상화 덕이다**(§17.6 둘째 줄): 실제 곡선(하중계 떨림, 요소마다 다른 속도)에서는 p가 흐리게 정해질 수 있다. 정적 바탕 + 충격 한 속도로 C·p를 함께 찾으면 첫 DOE 뒤 K3 [변수 추천]이 함께 움직이는 조합을 알린다(새 코드 없음). 속도가 다른 충격 케이스 하나를 검증 역할로 두길 권한다.
- **같은 재료 이름 공유**: 압축으로 찾은 C·p가 같은 이름의 PKG 충격 덱(CHIT·소형충격)에 쓰인다. 물리로 맞는 동작이지만 PKG 화면에 보이지 않으므로 C3 경고(§17.7).
- **×2 범위가 C에는 좁다**: 시작값이 몇 배 틀리면 경계에 붙는다 — 단계 17 추가 탐색이 넓힌다(새 규칙 없음).
- LS-DYNA로 돌려 볼 것(§14.2·§16.13 목록 뒤): ⑮ `tools/compression_decks.py deck --impact --mass 0.005 --rate 6500 4`의 최대 하중이 Mock의 48 kN 쪽(± 15 %, `compare`가 본다) — 이선형 카드에서 C·P가 항복 응력을 β배 하는지 ⑯ C = P = 0.0이 속도 효과 없음인지(지금 덱과 같은 결과) ⑰ VP 0에서 하중 떨림 — 크면 VP 1과 견주어 상수를 정한다 ⑱ GPU Dyna가 `*MAT_024` C·P를 쓰는지(같은 덱의 CPU 결과와 최대 하중 비교, 그전까지 GPU 결과는 D10대로 "확인 전") ⑲ 배럴링 시편에서 LS-DYNA 유효 변형률 속도와 Mock의 u̇ / (H − u) 차이가 최대 하중에 주는 몫. 경화식(LCSS 곡선) 카드로도 ⑮를 한 번.

### 17.11 사용자에게 물을 것(결과를 바꾸는 것만)

1. **충격 압축 곡선만 둘 이상 있고 준정적 압축 곡선이 없을 때** "속도 항까지"를 어떻게 할지. 테이프는 가장 느린 곡선을 바탕(④)으로 쓰지만, 압축의 속도 항(Cowper–Symonds)은 어느 속도에서도 강도를 올려 가장 느린 충격 곡선의 항복 응력에 이미 속도 효과가 섞인다(Mock: 정적 값의 1.46배, 그 위에서 속도 항을 찾으면 곡선이 6 % 어긋남). 권장: (가) 이때는 "속도 항까지"를 회색으로 두고 이유 "준정적 압축 곡선이 하나 이상 있어야 속도 항까지를 고를 수 있습니다 — 충격 곡선만으로는 속도 항이 없는 항복 응력을 정할 수 없습니다"를 단다(준정적 압축 곡선도 '속도 하나'로 센다: 준정적 + 충격 한 속도 = 2개). 다른 길: (나) 속도 항까지 단계 하나가 σy·Etan과 C(p 고정)를 함께 찾게 한다 — 두 충격 속도면 Mock에서 정해지지만, 확정값 없는 단계에서 dynamic 키를 찾는 예외가 생겨 테이프와 구조가 달라진다. (다) ④를 그대로 두고 경고만 한다 — 카드가 정적 하중에서 크게 나온다.
   - **답(C3b, 조정자 권고)**: (나). 2속도면 σy·Etan·C(p는 재료 값 → 없으면 참고값표 추정값으로 고정), 3속도 이상이면 p도 찾는다. 설명서 칸 `rate_base`로 가르고 시험 ID로 가르지 않는다. 구조 차이는 역할 검사의 한 갈래(§17.13)로 가둔다.

### 17.12 구현 때 `docs/decisions.md`에 쓸 문장(앞에 "단계 29: ")

- 충격 압축도 테이프 고속처럼 한 속도 곡선의 카드(σy·Etan, 속도 항 없음)가 기본이고, 속도 항(Cowper–Symonds C·p, `*MAT_024` C·P)은 테이프 고속 계약 §9.1의 공용 고르기("한 속도 카드 · v m/s" / "속도 항까지 · v1, v2 m/s", 같은 속도 1.15배, `lock_from`으로 구별)로 고른다 · 사용자 결정(12-24) "압축이든 테이프든 … 선택이 통일성 잇어야해", 압축 전용 판정 함수(10 %)와 설명서 칸은 버림.
- 속도 항 키 `cs_c`·`cs_p`는 값이 있거나 찾거나 받는 확정값에 있을 때만 단위 표·카드·후보 행에 나타난다 · 예전 계획 해시와 덱 바이트를 그대로 두려고(점착 요소 키와 같은 규칙).
- 압축의 속도 항 바탕 단계는 준정적 압축이고 가장 느린 충격 속도(④)는 쓰지 않는다 · Cowper–Symonds 배율은 어느 속도에서도 1보다 커 기준 속도가 없다(Mock: 2.5 m/s 곡선의 σy가 정적 값의 1.46배).
- (C3b) 충격 압축 곡선만 속도가 다르게 2개 이상이면 "속도 항까지"는 바탕 단계 없이 한 단계가 모든 속도의 곡선으로 σy·Etan·C를 함께 찾고(속도 3개 이상이면 p도) p는 재료 값 → 참고값표 추정값으로 고정한다 · 가장 느린 충격 곡선의 σy에는 이미 속도 효과가 섞여(Mock 1.46배) 바탕(④)으로 쓸 수 없고, 속도가 둘 이상이면 σy와 C가 서로 메워지지 않는다(§17.6). 설명서 칸 `TestKind.rate_base`로 가르고 시험 이름으로 가르지 않는다.
- (C3b) 비어 있는 속도 항 키의 시작값·탐색 범위와 찾지 않는 짝의 고정값은 분류된 재료의 참고값표 추정 항목(대표값·일반 범위)에서 오고, 재료 값이 있으면 재료 값을 쓴다. 출처는 "참고값표 추정"으로 표시한다 · C·p는 합금마다 몇 자리씩 달라 모델 범위 전체(1e-2 ~ 1e8)에서 찾으면 경계에 붙는다. [재료 추천]은 여전히 cs 값을 채우지 않는다(메모만).

### 17.13 C3b 구현(함께 맞춤·시작값·후보 행·에이전트)

| 칸·규칙 | 구현 | 확인 |
| --- | --- | --- |
| 설명서 | `TestKind.rate_base: Literal["slowest", "joint"] = "slowest"`, `finds_rates(keys)` = 키 이름 중 하나라도 `rate_params`에 있음. `COMPRESSION_IMPACT`: `rate_by_stage`, `rate_params` cs_c·cs_p, `rate_base` "joint", 글 칸(§17.4) | `unit/test_speed_plan_compression.py` |
| 고르기 | `speed_plan._with_rates`: 바탕 후보 ①~③이 없고 `rate_base` "joint"이면 `_joint` — 이 시험의 단계 하나에 데이터가 있는 모든 속도의 케이스, `lock_from` 없음, 변수 = 정적 구분 기본 변수 + 속도 값 `joint_rate_count` = min(속도 묶음 수 − 1, 2)개(C → C·p). 이 시험의 다른 단계는 뺀다. 글 "{속도} 곡선을 한 단계에서 함께 맞추도록 바꿨습니다(속도 항 p는 고정)". `_is_slow_base`·`_base_for`는 joint 시험에서 ④를 쓰지 않는다. **준정적 바탕은 σy·Etan을 찾는다**(`_joint_base`): 준정적 압축의 σy·Etan은 기준값이 있을 때만 기본 변수라(`fit_keys` 둘째 칸) 새 준정적 단계나 계획에 있는 준정적 단계가 static_e만 찾을 수 있다 — 그래도 바탕으로 쓰고, 충격 압축의 정적 구분 기본 변수 가운데 준정적 시험도 정하는 것(두 설명서의 `fit_keys`, 속도 값 빼고)을 더 찾게 한다(시도 횟수는 권장값이던 단계만 따라감, 계획에 있던 단계면 글 "… · {단계}에서 항복 응력·경화 기울기(σy·Etan)도 찾습니다"). **바탕은 static_e를 찾지 않는다**(QA): σy·Etan을 더 찾게 할 때와, 속도 칸이 기본 변수로 새로 채운 바탕 단계(기준값이 있어 static_e·σy·Etan)에서 준정적 시험의 기본 변수 가운데 충격 압축이 정하지 않는 것(`_base_only` = 두 설명서 `fit_keys`의 차, 지금은 static_e)을 뺀다 — 크로스헤드 변위로는 작게 나와 [변수 추천]도 고르지 않는 값이고(`ui/fit_keys.key_caution` "off"), 빼면 재료 값을 쓴다. 계획에 있던 단계에서 뺐으면 글 끝에 "(static_e는 뺐습니다)". 사용자가 σy·Etan까지 고른 단계는 고른 대로 두고, 빼면 충격 압축이 정하는 값이 남지 않으면 빼지 않는다. 준정적 곡선을 버리고 함께 맞춤으로 가지 않는다(고친 것: 예전에는 함께 맞춤 단계를 만든 뒤 "직접 고름"으로 읽혔다). 테이프 고속(`rate_base` "slowest")은 그대로. `current_choice`는 함께 맞춤 모양을 "속도 항까지"로 읽는다(고른 것을 저장하지 않고 표에서 다시 읽는 규칙 그대로) | 2속도·3속도·준정적 바탕(static_e만 찾는 새 단계·계획의 단계 포함)·1속도 회색·섞인 표 = 직접 고름 |
| 단계 역할 | `speed_plan.stage_role(row)`: 확정값을 받으면 dynamic, joint 시험에서 확정값 없이 속도 값을 찾으면 joint, 그 밖 static. 화면(`stage_page.py` 변수 고르기·변수 검사·속도 칸이 넣는 단계)이 쓴다 | `ui/test_compression_speed.py` |
| 풀이 rate | `evaluations.stage_rate(test, lock, keys)`: `rate_by_stage` 시험이라도 단계가 속도 값을 찾으면 dynamic(재료 필드에 c·p). `pipeline.py`가 단계의 찾는 키를 넘긴다 | 함께 맞춤 payload에 c·p(`integration/test_compression_rate_joint.py`) |
| 한 속도 판정 | `speed_scope.one_speed_kinds`가 셋째 칸(찾는 키)을 받는다: 확정값을 받는 단계가 있거나 **그 시험의 `rate_params` 중 하나라도 찾는 단계가 있으면 한 속도가 아니다**(시험 이름 무관). 인자 모양·이름 그대로, 두 칸만 주면 예전과 같다. 호출부 둘(`recipe_compiler._one_speed`, `speed_scope._one_speed`)이 키를 넘긴다 | 함께 맞춤 계획의 `speed_scope` = "", 기준값 cs_p가 남음 |
| 역할 검사 | `recipe_compiler`: joint 시험이면 확정값 없는 단계에서도 그 시험의 `rate_params` 키를 역할 오류로 막지 않는다(다른 dynamic 키는 그대로 `_WRONG_ROLE`). 대신 `_check_joint`: 속도 묶음 < 2면 오류 "{키}: 앞 단계 확정값 없이 속도 항을 찾으려면 속도가 다른 곡선이 2개 이상 있어야 합니다 — …", 찾는 속도 값 수 > `joint_rate_count`면 경고 "속도 {n}개의 곡선으로 {이름}를 정적 값과 함께 찾습니다 — …" | `integration/test_compression_rate_run.py`(한 속도 오류), `test_compression_rate_joint.py`(2속도 cs_p 경고) |
| 짝 규칙 | 기준값의 반쪽(cs_p만) + 다른 반쪽을 단계가 찾음 → 짝 오류를 내지 않는다(recipe 모드). 찾지 않는 반쪽이 재료 값에 없으면 참고값표 추정값으로 채우고 경고 "{키}는 찾지 않고 참고값표 {계열}의 추정값 {값}로 고정합니다(재료 값이 없어서) — …". 분류도 재료 값도 없으면 `RATE_PAIR_MSG` 오류(4번 검사에 보임) | `ui/test_compression_speed.py`(분류 없으면 오류 1건) |
| 시작값 | 찾는 cs 키에 기준값도 직접 정한 범위도 없으면 `RunService._rate_starts` → `KnowledgeService.rate_starts`(분류된 재료의 참고값표 `cs_c`·`cs_p` 추정 항목 대표값·일반 범위, `domain/hardening.py` `RateStart`)로 처음 값·범위를 정하고 출처 `reference`("참고값표 추정"), 경고 "{키}의 시작값이 비어 있어 참고값표 {계열}의 추정값 {대표값}(범위 {하} ~ {상})에서 찾습니다 — …". 분류가 없으면 "…모델 범위 전체에서 찾습니다 — 재료 값에 시작값(예: 6061-T6 시험 평균 C 1.288e6 /s · p 4, Hsu & Jones 2004)을 넣거나 …". 추정 항목은 판정 근거(`basis_from`)에서 빠지므로 카탈로그를 직접 읽는다 | `integration/test_compression_rate_joint.py` |
| 후보 행 | `ProjectService.fit_key_options(role, package_id=None, test=None)`: cs 행은 기준값에 값이 있거나 `test`의 `rate_params`일 때. role "joint" = static 키 + 그 시험의 `rate_params`. 인자 없는 호출 결과는 그대로 | `integration/test_agent_tools_compression.py` |
| 초안 | `plan_builder._draft_cases`: joint 시험·`lock_from` 없음·속도 값을 찾는 단계면 모든 피팅 케이스(에이전트 `plan_draft`의 `cases` 생략) | `unit/test_speed_plan_compression.py` |
| 참고값표 | `catalog.yaml`의 `polymer.emc`·`metal.aluminum`·`metal.stainless_steel`·`metal.solder`에 `identifiable_by` cs_c·cs_p: [compression.impact@1]만. **sigma_y·etan 줄은 넣지 않는다** — σy·Etan은 굽힘 등 다른 시험도 정할 수 있어, 그 값을 정하는 시험 목록을 정확히 만들기 전에 압축 둘만 적으면 굽힘·CHIT·테이프 정적의 K3 [변수 추천]이 σy·Etan을 "이 시험으로 정해지지 않음"(고정 권장)으로 잘못 띄운다(규칙 고정이 DOE 근거보다 먼저). `models`는 더하지 않았다. **딸린 변화**: 이 네 계열 재료의 cs_c·cs_p를 충격 압축이 아닌 시험에서 후보로 넣으면(기준값에 값이 있을 때만 행이 보임) [변수 추천]이 고정을 권한다 — 정적 굽힘·준정적 압축은 속도 항이 효과가 없고, CHIT 같은 한 속도 충격은 속도 배율이 σy와 섞여 C·p를 따로 정하지 못하므로 맞는 권고다. σy·Etan 등 다른 키의 규칙은 C3b 전과 같다. 계획 해시·덱은 그대로. 에이전트 상세 크기 최대 7298 B ≤ 7300(PSA, EMC 7139, 솔더 6956) | `unit/test_compression_knowledge.py`(identifiable_by, 시험 여섯 × 계열 넷의 규칙 고정이 C3b 전과 속도 항만 다름) |
| 에이전트 | §11 | `integration/test_agent_tools_compression.py`, `unit/test_agent_compat.py` |

- 테이프 고속: `rate_base` 처음 값 "slowest", 속도 값(coh_*)은 `RATE_KEYS`가 아니라 후보 행·시작값 규칙이 닿지 않는다 → 테이프 고속 시험 전부와 테이프·PKG 계획 해시가 그대로다.
- Mock 확인(2.5·5 m/s, 참값 σy 220·C 6500·p 4, p 고정, adaptive_lhs 60회, C 범위 참값의 0.1 ~ 10배): 함께 맞춤 σy 214.6(−2.5 %), C 5990(참값 0.92배). 같은 데이터를 한 속도 카드(5 m/s)로 맞추면 σy 387(1.76배) — 속도 효과가 섞인다. C는 예산·범위에 따라 2400 ~ 11000으로 흔들려 시험은 "참값의 3배 안"만 본다.

