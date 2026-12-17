# 시험 종류 설명서(TestKind)

상태: 확정(2026-12-14). 목적: 새 시험(예: 단축 인장, 압축)을 더할 때 목록·이름·기본값을 여러 파일에서 복사·수정하지 않게 한다.
위치: `src/ap_pkg_matfit/domain/test_kinds.py`. 시험 플러그인(`TestDefinition`)은 검증·셋업·지표를, 설명서는 "어디에 어떤 이름으로 보이고 무엇이 기본값인가"를 가진다.

## 1. 필드

| 필드 | 뜻 | 읽는 곳 |
| --- | --- | --- |
| `test_id` | `<계열>.<이름>@<버전>`, 플러그인 `test_ref`와 같다 | 전부 |
| `label` | 표시 이름 | 3번 케이스 표·추가 콤보 |
| `model_tab`, `model_tab_label` | 2. 모델 하위 탭 키·이름(여러 시험이 한 탭을 나눠 쓴다) | 모델 탭 목록, [+ 시험], `infer_tests`, `enable_test` |
| `jig_kind`, `default_jig` | `JigProfile.kind`, 새 케이스 지그 프로필 | 새 케이스, `apply_auto_end_time` |
| `x_axis` | `displacement`/`time` | 데이터 등록 기본 x, 종료 시간 전 관측 x 검사 |
| `rate` | `static`/`dynamic` | `material_rate`(static_e/dynamic_e), 피팅 키 경고 규칙, 충격체 허용 |
| `load_defaults` | 새 케이스 `load`(키 정렬) | 3번 [추가] |
| `end_time` | 종료 시간 공식 `(x_first, x_last, v, gap) → t` | `auto_end_time_s` |
| `curve_label` | 진행 그림 Stage 부제 | `run_data.test_label` |
| `fit_keys` | 기본 체크 제안 `(항상, 기준값이 있으면)` | 4번 피팅 키 창 |
| `objective`, `gate_profile` | 4번 새 Stage 기본 | 4번 Stage 표 |
| `role_metric` | 역할 기반 검증 비교 지표 | 컴파일러 `role.<test_id>` 세트 |
| `input_panel` | 2단계 시험 탭 패널: `"jig"` = 공용 지그 패널(`JigTestPanel`), 그 밖 = 전용 패널(`"chit"`) — 둘 다 공통 틀(§6) | `PANEL_FACTORIES`, 하중 표 필터 |
| `jig_title`, `jig_fields` | 공용 지그 편집기 묶음 제목·덮어쓰기 칸 | `JigEditor` |
| `placement`, `elastic_jig`, `impactor` | 굽힘선·스팬 이동 / 지그 탄성 재질 / 충격체 칸 허용 | `validate_case`, `set_jig_materials`, `JigEditor` |
| `legacy` | 예전 프로젝트용(읽기·실행 그대로, 새 프로젝트·템플릿·[+ 시험]에서 숨김) | `model_tabs()`, 템플릿 검사 |
| `recipe_link` | 시험 레시피 연결 종류 `"bend"`/`"rig"`/None — `RECIPE_LINKS`의 어댑터를 고른다(§5) | 컴파일러·평가·발행·S9·연결·3번 상태 열·4번 ⚠ |
| `mass_scaling` | 케이스 하중 키 `dt2ms`(화면 "Time step", *CONTROL_TIMESTEP DT2MS) 허용·덱 반영. 기본 4종 모두 참 | `validate_case`, 케이스별 하중 표 Time step 칸 |

카탈로그 `TEST_KINDS`(등록 순서 = 화면 순서, 첫 설명서 = 기본 시험): `ids()`, `all()`, `get`/`require`, `match`(정확히 → 같은 계열),
`resolve`(match → 기본 시험), `by_jig_kind`, `model_tabs(include_legacy)`, `model_tab_of`, `input_panel`. 같은 설명서 재등록은 무시,
같은 ID 다른 설명서는 `REGISTRY_CONFLICT`. bootstrap은 플러그인 `kind`를 플러그인과 함께 등록한다(`_register_test`).
솔버 지원 목록(`mock@1`·`lsdyna@1` `capabilities().tests`) = 등록된 시험 전체.

기본 4종: `bending.3point@1`, `bending.4point@1`, `impact.compact@1`(legacy), `impact.chit@1`.

## 2. 새 시험 더하기

1. `domain/test_kinds.py`: `TestKind` 하나를 만들고 `BUILTIN_TEST_KINDS`에 더한다.
2. `plugins/test_types/<이름>.py`: 플러그인(`kind = <설명서>`, `test_ref = kind.test_id`, 지그 프로필, 검증·셋업·지표).
3. `bootstrap.build_registry`: 플러그인을 시험 튜플에 더한다.

여기까지로 3번 목록·4번 콤보·[+ 시험]·모델 하위 탭(`input_panel="jig"`면 공통 틀 전체, §6)·솔버 지원 목록·종료 시간·기본값이 따라온다
(`tests/ui/test_test_kinds_ui.py`가 가짜 `tension.uniaxial@1`로 확인).

## 3. 시험마다 꼭 따로 만들어야 하는 것

- 형상·메쉬: `domain/geometry.py`(`build_geometry`의 지그 종류 분기), `domain/mesh.py`, CHIT는 `application/evaluations.py` 조립 경로.
- 덱 작성기: `infrastructure/solvers/lsdyna/deck.py`(지그 종류 분기), Mock 응답 `infrastructure/solvers/mock.py`(`_respond`).
- 출력 매핑: `deck.py`·`mock.py`의 채널 매핑(`_output_mapping`/`_mapping`).
- 지표: 플러그인 `profile()`의 곡선·지표.
- 2단계 입력 패널: 공용 지그 패널로 모자라면 공통 틀을 이어 받은 전용 패널 + `model_page.PANEL_FACTORIES` 한 줄(§6).

## 4. 아직 시험 ID로 분기하는 곳(다음 단계)

- 가져온 패키지 지원 시험 `domain/geometry.IMPORTED_TESTS`.
- CHIT 전용 패널(`chit_panel.py`) 안의 시험기 흐름(연결 종류 `"rig"`를 직접 쓴다). 모델 탭 패널은 `input_panel` →
  `PANEL_FACTORIES`로 만들고, `ModelPage.bend`/`chit`/`bend_tab_index`/`impact_tab_index`는 기본 탭 별칭으로만 남았다.
- 솔버 덱·Mock 응답의 CHIT 스냅샷 판독(`infrastructure/solvers/lsdyna/chit_deck.py`·`mock.py`의 `test_recipes/`·
  `test_recipe_hash`): 덱 작성기는 시험마다 따로 만든다(§3).
- 템플릿(`application/project_templates.py`)은 시험별 내용이라 그대로 둔다(legacy 시험을 쓰지 않는지만 시험이 확인).

## 5. 시험 레시피 연결(RecipeLink)

위치: `src/ap_pkg_matfit/application/recipe_links.py`. 흐름은 시험과 무관하다: 2단계 확정 → 불변 스냅샷(ID + 해시) →
3단계 케이스 연결 → 확정 뒤 조건이 바뀌면 재확정 안내 → 컴파일러가 연결·해시 검사 → (스냅샷이 모델을 정하면)
평가·S9·발행이 스냅샷으로 형상을 다시 만든다. `TestKind.recipe_link`가 등록부 `RECIPE_LINKS`의 어댑터를 고르고,
컴파일러·`ModelBuilder`·파이프라인 카드 컨텍스트·발행·설계안 비교(S9)·`ProjectService.link_recipe`·종료 시간 간극·
3번 레시피 상태 열·4번 고르기 창 ⚠·새 케이스 기본 방향·자동 연결은 시험 ID 분기 없이 어댑터를 부른다.

| 멤버 | 뜻(기본값) |
| --- | --- |
| `kind`, `label`, `case_label` | 연결 종류(= `recipe_link`), 메시지 이름(“굽힘 시험 레시피”), 연결 가능한 케이스 이름 |
| `id_field`, `hash_field` | 케이스 저장 칸(굽힘 `bend_recipe_*`, 시험기 `test_recipe_*`) |
| `builds_model`, `plan_field` | 모델을 스냅샷에서 만드는가(False), 그 스냅샷을 싣는 `RunPlan` 칸(`"rig_recipes"`) |
| `recompute_end_time` | 연결하면 데이터 있는 케이스의 종료 시간 재계산(False) |
| `handles(case)`, `fields`, `linked`, `with_link`, `link_case` | 케이스 칸 읽기·쓰기, 연결 때 케이스에 하는 일(시험기: 방향 = 레시피 side) |
| `status(case, stale)` | 3·4번 상태 글 `✓ id@hash8`/`⚠ 재확정 필요 id@hash8`/`미연결` |
| `latest_hash`, `load` | 확정 스냅샷 판독(없음 NOT_FOUND, 변조 HASH_MISMATCH) |
| `stale(env)` | 재확정이 필요한 연결 케이스 → 사유(PKG 형상, 지그·위치, 시험기 설정, 예전 하중 포함 해시 호환 포함) |
| `check_compile(scope, case, path)` | 컴파일 오류·경고(`scope.bad`/`warn`), `builds_model`이면 플랜에 실을 스냅샷 |
| `build_model`, `card_context`, `preview_scene` | 스냅샷으로 형상·메쉬 조립, 재료 카드 MID 기저, 모델 미리보기 장면 |
| `initial_gap`, `for_package` | 종료 시간 공식의 초기 간극(None = 지그 표준), S9 설계안별 패키지 스냅샷 파생 |
| `package_of(snapshot)` | 스냅샷이 쓴 패키지 ID(기본 `snapshot.package_id`, 시험기 `snapshot.package.package_id`) — 4번 계획 PKG 맞춤 |
| `new_case_orientation`, `autolink_new_case` | 3번 새 케이스 기본 방향, 확정본이 하나면 바로 연결 |
| `snapshot_file`, `summary` | 2단계 확정 목록 한 줄: 확정 시각을 읽을 스냅샷 파일(None = '-'), 조건 글(기본 "n개", 굽힘 "2개(전면·후면)", 시험기 "압축 · 후면") |

확정 대상(두 시험 같은 규칙, `link_targets(link, cases, recipe_id, candidates)` → `LinkTarget(case_id, current, default,
note)`): 후보는 그 레시피가 적용되는 케이스(굽힘 = 레시피 조건 케이스, 시험기 = 같은 방향 케이스 — 화면이 넘긴다) 중
어댑터가 다루는 케이스다(굽힘 레시피 조건 = 미리보기 대상 + 조건이 바뀐 연결 케이스 중 같은 레시피 ID에 연결된 케이스 —
다른 레시피에 연결된 케이스는 그 레시피를 다시 확정할 때 들어간다). 기본 체크 = 미연결이거나 같은 레시피 ID의
확정본(옛 해시)에 연결된 케이스, 다른 레시피에 연결된 케이스는 체크하지 않은 채 보인다(체크하면 옮김). 확정하면 체크한 케이스만 연결한다
(`ProjectService.link_recipe`: 종료 시간 직접 입력 유지, 시험기는 `RigRecipeService.link_confirmed`가 다른 방향 케이스를
INVALID_INPUT으로 거절 — 방향을 몰래 바꾸지 않는다, `last_unmatched` 안내 유지). 확정 목록 행은
`confirmed_rows(link, files, service, cases)` → `ConfirmedRow(recipe_id, recipe_hash, latest, snapshot_file, summary,
cases)`(`RecipeLinkService.confirmed_rows(kind)`·`link_targets(kind, …)`).

시험 레시피 삭제(시험기 `RigRecipeService.delete(recipe_id)`, 2단계 [조건 삭제]): 미확정 초안은 바로, 확정본은 그 레시피
(어느 해시든)에 연결된 케이스가 없을 때만 지운다 — 있으면 INVALID_INPUT, 사유에 연결 케이스 목록. 끝나지 않았거나
이어서 실행할 수 있는(재시도 가능 오류로 실패) 실행의 동결 계획(`RunPlan.rig_recipes`)이 그 레시피의 확정 스냅샷을 쓰면
지우지 않는다 — worker가 실행 중에 스냅샷 파일을 읽기 때문(INVALID_INPUT, 사유에 실행 id 목록,
`RunService.runs_using_snapshot(plan_field, recipe_id)`, bootstrap이 `RigRecipeService.attach_run_usage`로 붙인다). 지우는 것은
`test_recipes/<id>/` 폴더 하나와 목록(`index.json`)의 그 ID뿐이고, `ProjectFiles.remove_dir(rel, within)`가 실제 경로가
`within` 바로 아래의 같은 이름 폴더인지(링크·Windows 연결 지점·`..` 거부, 링크 판별을 놓쳐도 실제 경로로 다시 확인)
확인한 뒤에만 지운다. 거절 사유에는 내부 저장 경로 대신 레시피 ID(@해시)를 쓰고, [조건 삭제] 확인창은 그 레시피
폴더의 다른 파일도 함께 지워진다고 알린다.

`LinkEnv(files, registry, project, services)`의 `services`는 연결 종류 → 그 종류의 확정 서비스(bootstrap이
`RecipeLinkService`에 붙인다: `"rig"` → `RigRecipeService`, `"bend"` → `BendRecipeService`). 화면은
`App.recipe_links`(`RecipeLinkService`)만 부른다. 방법·조합 화면(단계 18 E, 굽힘·CHIT, 3·4단계)은 `combo_table`·
`confirm_combos`·`save_method`·`set_applies_to`·`case_for_condition`·`assign_case`·`autolink_new_case`·`case_combo`·
`case_status`·`stale_cases`·`plan_package`를 쓴다. `confirmed_rows`·`link_targets`는 조합 API가 없는 예전 지그 시험 화면
(`JigTestPanel` + `recipe_confirm.py`)만 쓴다(D3가 함께 정리, 가드 `tests/unit/test_ui_no_legacy_api.py`).

계획 PKG(이슈 76): 시험 레시피는 2단계에서 고른 PKG(예: 가져온 모델)로 확정되고, 계획(`project_inputs.package`)은 PKG
하나를 쓴다. `plan_package(env, case_ids)` → `PlanPackage(package_id, cases)`: 케이스에 연결된 확정 스냅샷의 PKG ID별
케이스(없음·변조 스냅샷과 미연결 케이스는 뺌). PKG가 하나이고 프로젝트에 있으면 `package_id`, 둘 이상이면 `conflict`.
4번 화면은 레시피를 불러올 때(바뀌면 바로 저장)·케이스를 고를 때·저장할 때 계획 PKG를 그 PKG로 맞추고, 충돌이면 바꾸지
않고 경고한다. 컴파일 검사는 계획 PKG와 스냅샷 PKG의 ID가 다르고 형상 해시도 다르면 '재확정'이 아니라
`plan_package_message`(“시험 레시피 R은 패키지 A로 확정됐는데 이 계획의 패키지는 B — 계획 패키지를 A로 바꾸세요”)로
막는다(같은 ID의 형상 변경은 예전처럼 재확정 안내). 조합 확정본(단계 18, `method_id` 있음)은 이 안내를 연결 검사가 아니라
조합 검사(`check_combo_compile`)가 한 번만 낸다(stage18-recipe-combos §컴파일러).
기본 어댑터: `bend_recipes.BEND_LINK`(모델은 manifest 조건, 스냅샷은 고정·검증), `rig_recipes.RIG_LINK`(모델 = 스냅샷).
`RigRecipeService.stale_cases`·`BendRecipeService.stale`·`link_rig_recipe`·`link_bend_recipe`는 어댑터를 부르는 얇은 층이다.

새 시험이 레시피 연결을 쓰려면:

1. 어댑터: `RecipeLink`를 이어 받아 `kind`·칸 이름·`latest_hash`·`load`·`stale`·`check_compile`을 정한다
   (스냅샷이 모델을 정하면 `builds_model`·`plan_field`·`build_model`·`card_context`도). `RECIPE_LINKS.register`.
2. 설명서 `TestKind.recipe_link`에 그 `kind`. 확정 서비스가 있으면 bootstrap에서 `links.attach(kind, 서비스)`.
3. 여기까지로 3번 상태 열·4번 ⚠·컴파일 검사·`link_recipe`가 따라온다
   (`tests/ui/test_recipe_link_ui.py`가 가짜 `probe` 연결로 확인). 공용 지그 시험이면 2단계 확정 화면([시험 레시피 확정]·
   확정 목록·재확정 안내)도 공통 확정 패널(`RecipeConfirmPanel`)이 확정 서비스를 불러 만든다(§6).

제약: 케이스 저장 칸은 종류마다 그대로다(디스크 스키마 불변, 예전 프로젝트·계획 해시 불변:
`tests/integration/test_recipe_link_parity.py`가 템플릿 3종의 `plan_hash`·재확정·상태 글을 공통화 전 값과 비교).
`builds_model` 연결의 `plan_field`는 `RunPlan`에 있는 칸이어야 한다(새 칸은 `OMIT_DEFAULT`로 예전 해시 유지).

후속(이 단계 범위 밖): `bend_recipe_*`·`test_recipe_*`를 공통 칸(예: `recipe_link: {kind, id, hash}`)으로 합치기 —
`project.json` 이관(읽기 호환·저장 형식 버전)과 `RunPlan.rig_recipes`의 일반화가 필요하다.

## 6. 2단계 패널 틀(TestPanelFrame)

위치: `src/ap_pkg_matfit/ui/pages/test_panel.py`. 2. 모델의 시험 탭 패널은 모두 이 틀을 이어 받는다(3점굽힘 =
`jig_panel.JigTestPanel`, 소형충격 = `chit_panel.ChitPanel`). 시험마다 다른 프로그램처럼 보이지 않게 모양·순서·글은 틀이
정하고, 시험은 칸 내용과 [미리보기]·[시험 레시피 확정] 뒤의 흐름만 채운다.

틀이 정하는 것:

- 왼쪽 카드(최소 폭 `LEFT_MIN_WIDTH`): 제목·설명 → 단계 표시줄 `RecipeSteps`(① PKG → ② 미리보기·검사 → ③ 시험 레시피
  확정) → 시험 레시피 줄(콤보·새 ID·[새 시험 레시피]) → 하위 탭 → 변수 도식(`set_diagram`, 위치 조건·지그·치수 탭일 때만
  탭 아래, 제목 `DIAGRAM_TITLE`, 칸 포커스 → 시험별 `diagram_key(위젯)`이 돌려준 칸을 빨간 치수선으로; 그림은
  `variable_diagram.VariableDiagram`을 이은 `BendDiagram`·`ChitDiagram`) → 재확정 안내 띠(`notice`, 문구 틀 `stale_notice`) →
  버튼 줄 [미리보기] [시험 레시피 확정] · 진행 막대 · 상태 배지 `StatusBadge`(확정됨 · hash / 미확정 변경 / 재확정 필요 /
  미확정 초안 / 미저장 / 초안 없음) → 메시지(`say`) → 진행 로그(접힘, `set_log`, 있는 시험만).
- 오른쪽: 3D 미리보기(`viewer`, 보조 보기 탭 `set_side_view`, 모델 콤보, [덱 폴더 열기]) + 메쉬 검사
  (`show_checks(요약, [CheckRow])`, 실패 행 빨강, 실패 위치 목록·[고칠 칸으로]·[강조 해제]).
- 강조 버튼 = 단계 표시줄의 다음 단계(② 미완 → [미리보기], ③ 미완 → [시험 레시피 확정], 꺼진 버튼은 강조 안 함).
- 공통 글·모양: 빈 화면 `empty_text`("[미리보기]를 누르면 …가 표시됩니다."), 방향 `side_label`("전면 / 후면" + 설명),
  삭제 확인 `ask`(예/아니오, 기본 아니오), 숫자 칸 폭 `FIELD_WIDTH`, 단위는 묶음 제목 "[mm]", 하중 탭
  `load_tab_widgets`(`CaseLoadTable` + [하중 저장]). 영문 용어는 한국어 뒤 괄호(예: 스팬(span), 야코비안(Jacobian)),
  방향 값은 전면/후면으로(`SIDE_NAMES`). 화면 안내에 내부 저장 경로(`test_recipes/…` 등)를 쓰지 않는다.
- (예전 레시피 화면만: 조합 API 없는 지그 시험) 확정 목록 탭 `recipe_confirm.RecipeConfirmList`: 열 `CONFIRM_COLUMNS` = 시험 레시피 / 해시 / 확정 시각 /
  조건 / 연결 케이스(조건 글 = 어댑터 `summary`) + "이번 확정으로 연결될 케이스" 체크 목록(§5 확정 대상 규칙; 같은
  레시피 ID를 고른 동안은 사용자 체크 유지). [시험 레시피 확정]은 체크한 케이스만 연결한다.
- 위치 조건 탭 버튼 줄: [조건 추가]·[조건 삭제](확인창 `ask("위치 조건 삭제", …)`). 소형충격의 조건 = 시험 레시피라
  삭제는 §5 삭제 규칙을 따른다.
- 설명·지그 안내는 설명서에서: 공용 지그 패널 설명은 `placement` 시험이 있을 때만 "위치 조건"을 말하고
  (`jig_panel.panel_description`), "지그 값 0 = 프로필 기본값" 안내 값은 그 시험의 기본 지그 프로필
  (`TestKind.default_jig`, 시험 플러그인 `jig_profiles`, `ProjectService.jig_defaults`)에서 온다. 값을 모르면 일반 문구.

시험이 채우는 칸: `add_tab(key, widget)`. 채운 칸만 공통 순서 `TAB_ORDER`, 이름은 `TAB_LABELS`.

| 키 | 탭 | 3점굽힘(`MethodTestPanel`, 단계 18 E) | 소형충격(`ChitPanel`) |
| --- | --- | --- | --- |
| `rig` | 시험기 | – | 시험기 .k·변수 |
| `conditions` | 위치 조건 | 방법 조건 표(키·전면/후면·굽힘선·스팬 이동·케이스 수), [조건 추가]·[조건 삭제] | 하중 조건·방향·타점 a·b, [조건 추가] |
| `jig` | 지그·치수 | `BendMethodEditor`(지그·재질·마찰 = 방법 값) | 지그·팁 치수·마찰 |
| `loads` | 케이스별 하중 | `CaseLoadTable`(조건·PKG 칸) + [하중 저장] | 같음 |
| `applies` | 적용 PKG | `combo_tabs.AppliesTable` | 같음 |
| `matrix` | 조합 현황 | `combo_tabs.ComboMatrix` | 같음 |
| `confirmed` | 확정 목록 | 조합 API 없는 지그 시험(`JigTestPanel`)만: `RecipeConfirmPanel` | – |

페이지와 주고받는 것(틀의 기본 구현 = 할 일 없음): `reload_project`, `packages_changed`, `package_saved() → 재확정 대상`,
`refresh_steps`, `unsaved`, `run_panels()`; 신호 `recipe_confirmed(id, hash)`, `pkg_tab_requested`, `run_submitted(run_id)`.
페이지는 `PanelContext(app, tab, label, kinds, owns, pkg_step, apply_package, reload_project)`를 준다(① PKG 상태,
[미리보기] 전 PKG 저장). 탭 → 패널 = `model_page.PANEL_FACTORIES[input_panel]`(탭 시험 중 "jig"가 아닌 값이 있으면 그것,
없는 값이면 안내 자리 탭). 자기 탭이 전용 패널인 공용 지그 시험(legacy `impact.compact@1`)과 모르는 시험의 지그·하중은
첫 공용 지그 탭이 가진다(예전과 같다).

새 시험이 칸을 채우는 법:

1. 공용 지그 시험(`input_panel="jig"`, 인장·압축 등): 설명서에 `jig_title`·`jig_fields`(필요하면 `placement`). 레시피
   연결을 쓰면 `recipe_link` + 어댑터(§5) + 확정 서비스(`RecipeLinkService.attach(kind, 서비스)`; 서비스는 `list()`·
   `confirmed(id, hash)`·`stale()`·`confirm(id, recipe_path, case_ids)`). 이것으로 새 탭에 틀 전체(단계·버튼·배지·지그·
   하중·확정 목록·3D·검사)가 나온다 — `model_page.py` 수정 없음. 3D·검사 내용은 그 시험의 형상·메쉬·덱 작성기(§3)가
   만든다. `tests/ui/test_test_panel.py`가 가짜 `tension.uniaxial@1` + 가짜 연결로 확인한다.
2. 전용 패널이 필요하면 `TestPanelFrame`을 이어 받아 `add_tab`으로 칸을 채우고 [미리보기]·[시험 레시피 확정]에 자기 흐름을
   이은 뒤 `PANEL_FACTORIES`에 한 줄, 설명서 `input_panel`에 그 키.
