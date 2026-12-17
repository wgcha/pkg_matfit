# 단계 18 — 시험 레시피(방법)·PKG 분리와 N:M 조합 계약 (PR D1·D2·D3)

배경(사용자 결정 12-14): 시험 레시피 = 시험법(지그·하중·조건·마찰), PKG 레시피 = 시료 설계(PackageSpec). 둘을 따로 저장하고 N:M으로 조합한다.
확정은 조합 단위다(시험 레시피@해시 × PKG@형상 해시). 검사·메쉬가 조합에서만 정해지기 때문이다. 4단계는 지금처럼 케이스를 고르고, 케이스가 조합을 참조한다. 다중 PKG 동시 피팅은 범위 밖이다.
예전 프로젝트는 v1→v2 **한 번 변환(복사본, 원본 보존) + 재확정**으로 옮긴다(사용자 결정 12-14).
경로는 `src/ap_pkg_matfit/` 기준, 줄 번호는 main 83946ad 기준이며 참고용이다.

## 0. PR 나누기와 파일 소유
- **D1 조합 백엔드**(이 계약 §1–§3). 추가만 하고 schema 1을 유지한다. 기존 API·UI·parity fixture는 그대로 통과해야 한다.
  - 소유: application/recipe_combos.py(새), bend_recipes.py, rig_recipes.py(`RigRecipeLink.check_compile`은 PR B 소유라 건드리지 않음), recipe_links.py, recipe_compiler.py의 연결 검사 부분, domain/specimens.py, domain/chit_spec.py(RigMethod·method_id만), bootstrap.py.
- **D2 마찰 백엔드**(§5). D1과 PR B 병합 뒤.
- **E 분리 화면** → **D3 schema 2·v1 변환·옛 API 삭제**(§4). D3는 E와 같은 배포로 낸다(옛 UI가 지울 API를 부르기 때문).
- PR C(PKG 탭)는 `update_package`와 새 PKG ID 21자 검사를 맡는다. D는 combo_id·set_applies_to에서만 막는다.
- PR B(블록 CHIT)는 chit_geometry·chit_mesh·chit_deck·mock·check_compile을 맡는다. D1은 건드리지 않는다.

## 1. 디스크 구조(D1에서 추가, D3에서 schema 2)
- `project.json`의 `packages`는 그대로 PKG 레시피다(파일 분리 없음). D3에서만 schema_version 2가 된다.
- **굽힘 방법** `bend_recipes/<m>/method.json` = `BendMethod{method_id, test_id, jig_profile_id, jig_overrides, mesh_id, conditions, applies_to, support_material*, punch_material*, friction_static*, friction_dynamic*, friction_decay*, note*}`.
  - 조건 `BendMethodCondition{key, orientation, bend_line*, span_offset_mm*, jig_profile_id*, jig_overrides*, support_material*, punch_material*}`. 조건 단위 지그 칸은 v1 변환에서만 쓰고, None이면 방법 값이다. (* = OMIT_DEFAULT)
  - 마찰 3칸은 D2에서 채운다(D1에서는 필드만 두지 않는다 — D2가 추가).
- **CHIT 방법** `test_recipes/<m>/method.json` = `RigMethod{method_id, rig, chit, ids = IdPlan(), note = "", applies_to = ()}`. 조건 1개 = 방법 1개, 복사본은 `<m>_tN`. v1 레시피와 같은 ID는 거절한다.
  - 지금의 `RigRecipeDraft`(package_id 포함)는 내부 "조합 초안"으로 남긴다(chit_panel 수정 없음).
- **조합 확정본**: 경로·파일·구조·해시 식은 지금 그대로이고 폴더 ID만 `<m>--<p>`다.
  - 굽힘 `bend_recipes/<m>--<p>/{confirmed.json, <h12>/recipe.json}`, CHIT `test_recipes/<m>--<p>/{confirmed.json, <h12>/…}`.
  - `BendRecipe`·`RigRecipe`에 `method_id = ""`(OMIT, 해시 밖)를 더한다. 읽을 때 combo_id(method_id, package_id) ≠ recipe_id이면 HASH_MISMATCH.
- `index.json`(두 폴더) = `{"recipes": [조합 ID], "methods": [방법 ID]}`. `recipes`는 지금 읽는 그대로다.
  - method.json과 index.json은 따로 쓴다(method.json 먼저). 목록에 없는 method.json(고아)은 `save_method`가 목록에 넣고(경고 로그), `new_method`·`copy_method(new_id)`는 그 폴더를 밝혀 INVALID_INPUT으로 거절한다. 깨진 고아는 `save_method`가 덮어쓴다.
- **폴더 충돌**(예전 레시피 ↔ 방법·조합): 적용 PKG의 조합 폴더(`<m>--<p>`)에 예전 레시피(S9 파생 `x--p`, 40자로 잘린 옛 ID 등)의 초안(draft.json)이나 method_id 없는 확정본이 있으면 `save_method`·`set_applies_to`·`confirm_combo`는 INVALID_STATE(폴더 이름), `combo_status`는 미확정 + 같은 사유다(예전 스냅샷을 조합 확정으로 보지 않는다).
  - 예전 API는 방법·조합 폴더를 쓰거나 지우지 않는다: CHIT `save_draft`·`confirm`, 굽힘 `confirm`은 method.json이 있는 폴더나 method_id 있는 확정본 폴더면 INVALID_STATE, CHIT `delete`는 method.json이 있는 폴더나 method_id 있는 확정본(조합) 폴더면 INVALID_STATE(지우지 않음: 방법은 `delete_method`, 조합은 적용 PKG에서 뺀다 `set_applies_to`).
- **ID 규칙**
  - 방법 = 기존 ID 정규식 + 40자 이하 + `--` 금지 + `-`로 시작·끝 금지(끝 `-`면 `bz-` + `--` + `p` = `bz---p`가 첫 `--`에서 ("bz", "-p")로 나뉜다).
  - 조합 = `f"{m}--{p}"`. 자르지 않고 결과가 ID 정규식(64자 이하)에 맞아야 한다. 넘으면 INVALID_INPUT.
  - `derive_for_package`의 `[:40]`/`[:20]` 자르기는 D3에서 derive와 함께 지운다(D1에서는 S9 경로만 조합으로 돌림, §3).
- **CaseSpec.condition_id**: `str | None`(OMIT). 값: 굽힘 `"<m>:<key>"`, CHIT `"<m>"`. 케이스의 조합 = combo_id(조건의 m, 케이스 시편 PKG).
  - 조건 사본 칸(지그 프로필·덮어쓰기·방향·굽힘선·스팬 이동·지그 재질)은 케이스에 남긴다. 굽힘 모델은 지금처럼 케이스 → setup으로 만들고, 사본은 방법에서 `sync_cases`로만 덮어쓴다.
  - 연결 칸 `bend_recipe_*`·`test_recipe_*`는 이름 그대로, 값만 조합 ID@해시다.
- D1·D2는 추가만이라 `tests/fixtures/recipe_link_parity.json`과 레거시 골든을 **고치지 않고** 통과해야 한다.

## 2. 해시
- 조합 해시 = 확정본 recipe_hash, 식은 그대로다(굽힘 bend_recipe_hash(pgh, mesh_spec_hash, setup 해시 집합), CHIT recipe_hash(rig, rig_fixed_sha256, pgh, chit, ids)).
- 시험 레시피 몫 = 조합 해시에서 pgh를 뺀 나머지. 굽힘은 조건마다 가상 케이스(case_id = condition_id, load = TestKind 기본 하중)로 setup_hash를 만든다(setup_hash가 case_id·하중을 중립화).
- PKG 몫 = package_geometry_hash, 그대로다.
- 해시 밖: method_id·package_id·condition_id/key·applies_to·note·하중·메쉬 지문·검사 결과·model sha.
- 입력이 같으면 v1 레시피 해시 = v2 조합 해시다(요구 사항은 아니고 시험에서 기록만).

## 3. API(D1, application/)
- `recipe_combos.py`(새): `combo_id(m, p) -> str`(어기면 INVALID_INPUT, path method_id|package_id), `split_combo(rid) -> tuple[str, str] | None`(첫 `--`에서 나눈다. `--`가 없거나 앞쪽이 방법 ID 규칙, 뒤쪽이 ID 정규식에 맞지 않으면 None — `combo_id`로 만든 ID는 늘 왕복), `condition_method(cid) -> str`, `ComboStatus(kind, method_id, package_id, combo_id, state: Literal["확정", "재확정 필요", "미확정"], reason, recipe_hash: str | None, cases: tuple[str, ...])`, `ComboResult(combo_id, snapshot | None, error: Issue | None, linked: tuple[str, ...])`.
- Protocol `ComboSource`를 BendRecipeService·RigRecipeService가 같은 이름으로 구현한다.
  - 공통: `methods()`, `method(m)`, `save_method(x) -> ArtifactRef`, `delete_method(m)`(연결 케이스·끝나지 않은 실행이 있으면 INVALID_INPUT), `applies_to(m)`, `set_applies_to(m, pkgs) -> tuple`, `method_issues(m) -> tuple[Issue, ...]`(CHIT는 저장 뒤 시험기 설정이 바뀌었으면 경고 `rig`, 검사는 지금 설정으로), `combo_status(m, p)`, `confirm_combo(m, p)`, `sync_cases(m, p) -> tuple[str, ...]`, `autolink_combo(rec) -> tuple[str, ...]`.
  - CHIT만: `new_method(m, rig_id, load_type, side, applies_to=())`, `copy_method(m, new_id=None)`(`<m>_tN`이 40자를 넘으면 INVALID_INPUT), `generate_combo(m, p) -> ChitPreview`.
  - 굽힘만: `case_from_condition(method, key, base) -> CaseSpec`(모듈 함수), `preview_combo(m, p) -> tuple[BuiltModel, ...]`.
- `RecipeLinkService`에 추가(화면은 이것만 부름): `combo_table(kind=None)`(방법 × applies_to. 목록에 있는데 읽을 수 없는 방법은 package_id·combo_id가 빈 행 하나, 상태 미확정 + 사유), `set_applies_to(kind, m, pkgs)`, `confirm_combos(kind, m, pkgs) -> tuple[ComboResult, ...]`(PKG마다 confirm_combo → sync_cases → autolink_combo, 하나가 실패해도 계속. 예기치 않은 예외는 추적 정보를 로그에 남기고 INTERNAL Issue), `case_combo(case)`, `case_status(case, stale)`(연결 케이스는 지금 status, 미연결이고 condition_id가 있으면 "⚠ 재확정 필요 <조합>" 또는 "미확정 <조합>"), `case_for_condition(kind, condition_id, case_id, specimen_id) -> CaseSpec`(저장 안 함).
- **굽힘 상태 판정(메쉬 없이)**: expected = bend_recipe_hash(지금 pgh, 방법 메쉬 해시, 방법 조건 setup).
  - expected ∈ 조합 확정본 해시 → 확정.
  - 확정본은 있는데 expected가 없으면 재확정 필요. 최신 확정본의 pgh가 지금과 다르면 사유 "PKG <p> 형상이 확정 때와 다르다", 아니면 "시험 레시피 <m> 조건이 확정 때와 다르다".
  - 그 밖은 미확정(D3에서 v1 변환 기록이 있으면 "v1 변환 — 다시 확정").
- **CHIT 상태 판정**: 최신 확정본부터, pgh 같음 ∧ chit·rig 같음 ∧ 방법 ids의 0이 아닌 칸 = 확정본 ids ∧ `rig_config_change(지금, rec.rig) is None`을 모두 만족하면 확정. 없으면 같은 순서로 사유를 단다(방법 rig만 다르고 지금 시험기 설정이 확정 때와 다르면 사유는 시험기 설정 변경).
  - 결과: PKG를 고치면 그 PKG 행만, 방법을 고치면 그 방법 열만 상태가 바뀐다.
- **확정 경로 재사용**
  - 굽힘: 지금 `confirm`을 `_conditions(cases, pkg, mesh)`(ModelBuilder 검사 실패 → MESH_INVALID)와 `_write(rid, recipe)`로 나눠 같이 쓴다. `confirm_combo`는 계획을 컴파일하지 않고 `ModelBuilder(registry, pkg, catalog.mesh(m.mesh_id))`를 쓴다. BendRecipeService에 ProfileCatalog를 주입한다(bootstrap).
  - CHIT: 지금 `confirm`을 `_confirm(draft: RigRecipeDraft, method_id)`로 뺀다. `confirm_combo(m, p, source=None)` = `_confirm(RigRecipeDraft(combo_id, src.rig, p, src.chit, src.ids), m)`. `generate_combo`는 같은 초안으로 generate.
  - CHIT 재확정(사용자 결정, 단계 2: 시험기·지그 변수를 고친 뒤 재확정 = 새 확정본): source가 없으면 2단계 CHIT 초안(`current_draft`)처럼 방법의 rig를 지금 시험기 설정으로 갱신하고(역할이 바뀌면 `rig_board_pid`도 `rig_board_candidate`를 따른다) 확정한 뒤, 바뀌었으면 방법을 저장한다. 결과 그 조합은 확정, 다른 조합 확정본은 그대로(재확정 필요 유지). 시험기를 읽을 수 없어 갱신할 수 없으면 그 오류(같은 해시를 조용히 돌려주지 않음), 갱신한 설정으로 확정이 실패하면 사유(`rig_config_change`, 그것이 보지 않는 차이(rig 원본 sha만 다름 등)면 `method_issues` 경고와 같은 기본 글 "시험기 <id> 설정이 시험 레시피 저장 때와 다르다")를 붙인 오류. `generate_combo`도 갱신한 방법으로 미리 본다(쓰기 없음).
- **S9**: `RigRecipeLink.for_package`는 연결이 조합이면 `confirm_combo(m, pkg, source=RigMethod(m, r0.rig, r0.chit, 방법 ids))`를 쓴다(방법이 없으면 ids = IdPlan() 자동). r0의 확정 ids(시험기 ID와 겹쳐 옮겨진 기저일 수 있다)를 요청으로 넘기지 않으므로 방법 ids가 자동이면 derive_for_package(ids 자동)와 해시 같다. 조합이 아니면 지금 derive를 쓴다.
- **자동 연결**: `sync_cases`는 condition 방법이 m이고 시편 PKG가 p이며 미연결이거나 같은 조합에 연결된 케이스에 조건 사본을 쓴다(굽힘만). `autolink_combo`는 그 케이스 중 굽힘은 setup_hash ∈ 확정본, CHIT는 condition = m인 것을 `project_service.link_recipe`로 연결한다. 다른 조합에 연결된 케이스는 건드리지 않는다.
- `set_applies_to`: PKG 존재·ID 규칙 검사, 중복 제거·순서 유지. 빼는 PKG에 그 조합에 연결된 케이스나 그 조건의 케이스가 있으면 INVALID_INPUT(케이스 목록). 해시·확정본은 그대로.
- **컴파일러**: 연결 ID가 조합이면 조합 PKG ≠ 계획 PKG 또는 ≠ 시편 PKG → 오류(path `cases.<id>.bend_recipe|test_recipe`). condition_id의 조합 ≠ 연결된 조합 → 오류 `cases.<id>.condition_id`. 조합이 아니거나 미연결이면 지금 경고 그대로.
  계획 PKG ≠ 조합 PKG는 조합 검사(`check_combo_compile`)만 한 번 알린다(연결 검사의 이슈 76 `plan_package_message`는 조합 확정본이면 내지 않는다): 시편 PKG = 계획 PKG면 "이 PKG의 조합(`<m>--<계획 PKG>`)에 연결하세요"(시편 오류는 따로 내지 않음), 아니면 `plan_package_message`(계획 PKG를 조합 PKG로 — 4번 계획 PKG는 연결 케이스의 확정 PKG를 따른다, test-kind §5).
- 오류 코드: INVALID_INPUT, NOT_FOUND, MESH_INVALID, HASH_MISMATCH, INVALID_STATE. (D3에서 MIGRATION_REQUIRED 추가.)

## 4. v1→v2 변환(D3, 요약 — D3 착수 때 상세 계약)
- **상세 계약은 [stage18d3-v1-migration.md](stage18d3-v1-migration.md)**(D3a 변환, D3b 옛 API 삭제). 아래는 처음 요약이고, 다르면 그 문서가 맞다. D3b 뒤 옛 확정 API·`recipe_link_parity.json`·`recipe-chit confirm`은 없다(`recipe-combo confirm`).
- 감지: schema 1이면 load가 MIGRATION_REQUIRED("v1 프로젝트 — v2 복사본으로 변환해야 엽니다"). v1 읽기 코드는 `application/migrate_v1.py` 한 곳에만 둔다.
- `plan_v1(src, dest=None) -> MigrationPlan`(쓰기 없음), `convert_v1(src, copier, dest=None)`. 형제 tmp 폴더에 복사 → 변환 → v2 load 검사 → rename. 원본은 읽기만 한다. 대상 폴더가 있으면 INVALID_STATE(제안 `<폴더>_v2_2`).
- 매핑: 케이스 연결 칸 비우고 condition_id, 옛 레시피는 `legacy_v1/`(읽기 전용), runs는 복사(같은 볼륨이면 하드링크, sqlite는 복사), `legacy_v1/migration.json`. 조합은 모두 "재확정 필요"로 시작.
- 연결 안 된 v1 굽힘 케이스: 시험별 방법 `bend3pt_v1`/`bend4pt_v1`을 만들어 조건으로 넣는다(권장안, 사용자 확인 전 가정).
- 검증: 덱 바이트 동일(템플릿 3종 + 작은 R 굽힘 + CHIT 전·후면), 원본 트리 불변(sha·mtime), 해시 동일은 기록만.

## 5. 마찰(D2 상세, 12-15)
사용자 결정(12-14): 마찰 GUI를 넣는다. 값은 시험 레시피(방법) 속성이고 기본은 0이다. 입력 칸은 두 시험의 지그·치수 탭에 둔다. LS-DYNA 규칙 μ = FD + (FS − FD)·e^(−DC·|v|)이라 DC = 0이면 FD는 쓰이지 않는다.
- **불변**: 마찰이 기본값(0, None, 0)이면 JSON·setup_hash·recipe_hash·덱 바이트가 그대로다. `tests/fixtures/legacy_bend_decks.json`·`legacy_chit_goldens.json`·`recipe_link_parity.json`을 고치지 않고 통과해야 한다.
- **굽힘 데이터**: `BendMethod`·`BendMethodCondition`(조건 단위는 None = 방법 값)·`CaseSpec`·`TestSetup`에 `friction_static: float = 0.0`, `friction_dynamic: float | None = None`(None = μs), `friction_decay: float = 0.0`. 모두 OMIT_DEFAULT. 플러그인(3점·4점)이 케이스 → setup으로 복사한다. 간이 충격은 0. `case_from_condition`·`sync_cases`가 방법 → 케이스로 옮긴다.
- **CHIT 데이터**: `ContactOptions.friction`(정적, 이름·직렬화 그대로) + `friction_dynamic: float | None = None` + `friction_decay: float = 0.0`(OMIT). recipe_hash에 들어간다(기본값이면 빠짐).
- **덱 칸**: 해당 `*CONTACT_*` 카드의 "fs fd dc vc vdc penchk bt dt" 줄 1~3칸 = (μs, μd가 None이면 μs, DC). 지금 쓰는 float 형식 함수를 그대로 쓴다. VC 이후 칸은 그대로.
  - 굽힘(deck.py): 지그↔시편 AUTOMATIC 접촉 전부(3점 3개, 4점 4개). 블록 TIED는 0 그대로.
  - CHIT(chit_deck.py `_contact`에 fs·fd·dc 인자): 팁↔대상, 비접합 층, 후면 홈, PCB↔고정구(board="automatic"일 때). TIED 카드와 rig_fixed.k 원본 접촉은 그대로.
- **검사** `domain/friction.py`: `friction_issues(fs, fd, dc, path) -> tuple[Issue, ...]`.
  - 오류(INVALID_INPUT): "마찰계수는 0 이상 1 이하여야 한다(μs = …)"(μd도 같은 규칙, NaN 포함), "감쇠 계수(DC)는 0 이상이어야 한다".
  - 경고: "동적 마찰계수 μd(…)가 정적 μs(…)와 다른데 감쇠 DC = 0이라 LS-DYNA는 μd를 쓰지 않는다 — μd를 쓰려면 DC > 0", "동적 μd가 정적 μs보다 크다(보통 μd ≤ μs) — 값 확인".
  - 부르는 곳: validate_chit(지금 friction 범위 검사 대체), 굽힘 setup 검사, `save_method`·`method_issues`, 컴파일(경고, path `cases.<id>.friction`). Mock은 마찰을 무시한다.
  - (12-15 검증 반영) CHIT도 μ > 1이 이제 오류다(예전에는 ≥ 0만 봤다). μd = μs는 저장 때 비움(None)으로 바꾼다(굽힘 케이스·방법·조건 사본, CHIT 초안·방법·확정, 화면 값) — 같은 값을 적어도 JSON·해시가 그대로다.
- **화면(지그·치수 탭, 공통 틀)**: 두 시험 모두 "지그↔시편 마찰" 묶음에 칸 3개 — "정적 μs"(0~1), "동적 μd"(비우면 = μs), "감쇠 DC"(≥ 0, μd가 μs와 다를 때만 활성). 칸 아래에 경고·오류 문구. 굽힘은 지금처럼 케이스 지그 칸을 고치는 경로로 저장(E에서 방법 단위로 옮김), CHIT은 초안 `chit.contacts`에 저장. 값이 바뀌면 지금 규칙대로 "재확정 필요". 새 칸은 기존 지그 칸과 같은 위젯·저장 흐름을 쓴다.
- **D2 테스트**: (1) 기본값 → 골든·parity 무수정 통과, (2) 값 입력 → 굽힘 AUTOMATIC 접촉마다·CHIT 4종 접촉의 FS·FD·DC 칸 값, TIED는 0, (3) 해시: 기본값이면 그대로, 값이면 바뀌고 그 방법 열만 재확정 필요, (4) 검사 표(음수·> 1·NaN·DC 음수 오류, μd ≠ μs ∧ DC = 0·μd > μs 경고), (5) UI 실제 키 입력 → 저장 → 다시 읽기, DC 칸 활성 규칙, 재확정 표시.

## 6. D1 필수 테스트
1. combo_id: 한도, `--` 금지, 자르기 없음, split 왕복, 예전 긴 PKG 합계 규칙.
2. 굽힘 방법: method.json 왕복. 조건 → setup_hash가 같은 칸 케이스의 setup_hash와 같다(덮어쓰기 정렬·-0.0·재질 기본값 생략·4점 배치).
3. N:M: PKG 2 × 방법 2(굽힘·CHIT). PKG A 층 두께를 바꾸면 A 행만, 방법 1을 바꾸면 1 열만 "재확정 필요"가 되고 사유 글이 맞다.
4. confirm_combos → sync_cases → autolink, 하나 실패해도 나머지 계속.
5. 컴파일러: 조합 PKG ≠ 계획·시편 PKG 오류, condition_id 불일치 오류, 비조합은 지금 경고.
6. S9 조합 해시 = derive 해시(PKG마다 시험기 ID 겹침 옮김이 다를 때도). set_applies_to 거절(연결 케이스 있음).
7. parity·레거시 골든 무수정 통과. unit·integration·ui 전체(기존 실패 외 0).
8. 검증 보완: 방법 ID 끝 `-` 거절·split 첫 `--`(자동 연결·컴파일·삭제 실행 검사), 시험기 설정 변경 → 재확정 = 새 해시·확정(다른 조합 그대로), 조합 폴더의 예전 레시피 거절, 고아 method.json·예전 API 방법 폴더 거절, 읽을 수 없는 방법 행·INTERNAL 로그.

## 7. 위험
1. 조건 → setup 재구성 차이(덮어쓰기 정렬·float·재질 기본값·4점) → setup_hash 단위 테스트와 덱 행렬.
2. D3와 E 사이에 옛 UI가 지운 API를 부름 → 같은 배포.
3. v1 열기만 해도 원본이 바뀜(worker 재개·sqlite 생성) → 열기 금지 + mtime 테스트.
4. B·C 파일 충돌 → §0 소유 규칙.
