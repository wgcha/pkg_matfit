# 단계 27b — 시편 설계 탭 (T2-1)

[단계 27](stage27-tape-static.md) A부의 `TapeCoupon`(DCB·ENF 시편)을 프로젝트에 저장하고 화면·에이전트에서 고친다. 시험·레시피·실행은 T2-2, 듀폰 프레임은 T3이다. 줄 번호는 커밋 7ec4f62, 경로는 `src/ap_pkg_matfit/` 기준이다. 저장소는 공개다 — 사내 치수·테이프 값·제품 이름을 넣지 않는다.

**사용자 결정(바꾸지 않는다)**: 2번 큰 탭 안의 "PKG" 탭 이름을 "시편 설계"로 하고 위쪽에 [PKG | 테이프 시편] 단추를 둔다(하위 탭 줄을 새로 만들지 않음). 프로젝트에 한 종류만 있으면 단추를 숨긴다. PKG 화면은 지금 그대로다. 시편 치수는 시편에, 지그 치수는 시험 레시피(T2-2)에 둔다. 테이프 층이 든 PKG는 PKG 쪽이다. 시험별 탭은 프로젝트에 그 시험이 있을 때만 보인다. 기존 PKG 프로젝트의 저장 파일·해시·덱은 바이트까지 같다.

**이번에 하지 않는 것**: 시험 종류·레시피·지그 화면, 속도 계수 칸(T3), 3D 미리보기(§5.4), 시편을 만드는 에이전트 도구(§6), 프로젝트 템플릿.

## 1. 저장 형식

`domain/tape_coupon.py`(새 파일, `errors`만 import). `TapeKind`·`TAPE_KINDS`·`TapeCoupon`·`default_coupon`·`MIN_BONDED_MM`을 `tape_static`에서 옮긴다. `geometry`가 이 파일을 쓰는데 `tape_static`은 `geometry`를 쓰므로, 그대로 두면 순환한다. `tape_static`은 같은 이름을 다시 내보내 A부 코드를 고치지 않는다.

```python
ARM_DEFAULTS = {"rho": 2.7e-9, "nu": 0.33, "static_e": 7.0e4}      # 알루미늄(chit_geometry.DEFAULT_ELASTIC과 같음을 시험으로 고정)
def new_coupon(kind: TapeKind, like: TapeCoupon | None = None, taken: Collection[str] = ()) -> TapeCoupon
    # default_coupon + like의 폭·두께·재료 이름. like가 없으면 taken(재료카드가 붙은 재료 이름)을 피해 tape_2처럼 짓는다
def coupon_issues(coupon: TapeCoupon, base: str = "coupon") -> tuple[Issue, ...]   # 시편만 본 오류·경고(붙은 길이 < 20 mm)
```

`validate_assembly`는 시편 부분을 `coupon_issues`에 맡긴다. 문구와 경로(`coupon.<칸>`), 치수 오류가 있으면 경고를 내지 않는 규칙은 그대로다(기존 시험으로 확인).

`domain/geometry.py`:

```python
class PackageSpec:  ...; tape: TapeCoupon | None = None            # 맨 끝, OMIT_DEFAULT
def tape_package(package_id: str, coupon: TapeCoupon) -> PackageSpec      # kind="tape". 만드는 곳은 이것만 쓴다
def is_layered(pkg) -> bool;  def is_imported(pkg) -> bool;  def is_tape(pkg) -> bool
def package_test_issue(pkg: PackageSpec, test_id: str) -> Issue | None    # §3
```

- `PackageKind`·`PACKAGE_KINDS`(`package_import.py` 20·21)에 `"tape"`를 더한다. `MaterialMode`에는 `"cohesive"`를 더하고(읽기용) `LAYER_MATERIAL_MODES`는 그대로 둔다 — PKG 층은 계속 거절한다(T4).
- **파생 값**: `PackageSpec.__post_init__`는 `kind == "tape"`이고 `tape`가 있으면 `length_mm`·`width_mm`·`layers`를 시편에서 다시 만든다. 층은 `arm_lower`(elastic)·`tape`(cohesive)·`arm_upper`(elastic) 순이다. 파일에도 저장되지만 읽을 때 늘 덮어쓰므로 두 곳이 어긋날 수 없고, `layers`로 재료를 모으는 기존 코드가 그대로 동작한다.
- **검사**: `validate_package`는 tape면 ID 형식과 전용 검사만 하고 끝낸다. 오류 = `coupon_issues(…, "package.tape")`의 오류, 재료 이름 형식, `tape` 없음, `imported`·`blocks`가 있음. 경고는 돌려주지 않는다(`update_package`가 하나라도 있으면 거절하므로). 경고는 화면·에이전트가 `coupon_issues`로 따로 읽는다. tape가 아닌데 `tape`가 있으면 오류다. `material_modes`는 tape면 `LAYER_MATERIAL_MODES` 검사를 건너뛴다.
- **해시**: `package_geometry_hash`는 tape면 `content_hash({"kind": "tape", "tape": {치수는 float(), 종류·재료 이름은 글}})`이다. 재료 이름은 넣고(적층과 같은 규칙) 값은 넣지 않는다. 나머지 식은 건드리지 않는다.
- **옛 버전**: `kind`가 Literal에 없어 프로젝트 전체가 열리지 않는다(INVALID_INPUT). 시편만 몰래 사라지는 것보다 안전하다. 버전을 올려 배포하면 `version_guard`가 먼저 "더 새 버전"이라고 알린다. 테이프 시편을 저장하지 않은 프로젝트에는 영향이 없고, 시편을 지우면 다시 열린다. 프로젝트 형식 번호와 `__version__`은 이 PR에서 올리지 않는다.
- **삭제**(단계 41에서 바뀜: PKG도 지우고, 케이스까지 함께 지울 수 있음 — [stage41-specimen-manage.md](stage41-specimen-manage.md)): `ProjectService.delete_package(package_id) -> ProjectManifest`. 테이프 시편만 지운다(PKG면 INVALID_INPUT). 케이스의 시편으로 쓰면 케이스 이름과 함께 거절한다. 재료 값은 남긴다. T2-2는 여기에 "시험 레시피가 쓰면 거절"을 더한다.

## 2. `kind`로 갈리는 곳

규칙: 적층 PKG에만 되는 일은 `is_layered`, 가져온 모델 원본을 쓰는 일은 `is_imported`, 테이프 시편은 `is_tape`로 묻는다. "적층이 아니면 가져온 모델"로 읽는 곳을 남기지 않는다.

| 위치 | 지금 뜻 | tape일 때 |
| --- | --- | --- |
| `domain/geometry.py` 77 | 가져온 모델 높이 | 층 두께 합(그대로 맞음) |
| 같은 파일 213·215~230·354 | 층 모드·종류 검사 | §1 전용 검사 |
| 같은 파일 418·427 | 적층만 굽힘 배치 검사 | 빈 목록(그대로 맞음) |
| 같은 파일 567 | 적층이 아니면 가져온 모델 문구 | 테이프 문구로 거절 |
| `domain/chit_spec.py` 241 | 가져온 모델 해시 | §1 해시 |
| `domain/chit_geometry.py` 290 (`_validate_chit` 첫머리) | — | `package_test_issue`가 있으면 그것만 돌려준다. 소형충격은 여기 한 곳에서 막힌다 |
| `chit_geometry.py` 121·392·439·479·494·531·542·546·669, `chit_mesh.py` 506, `chit_deck.py` 322·670, `rig_recipes.py` 337·424·468 | 가져온 모델 원본·블록 | 오지 않음. 비교만 판정 함수로 바꾼다(동작 불변) |
| `domain/knowledge/stack.py` 33 | 가져온 모델 = 층 위치 모름(None) | None. 판을 기판·몰드로 추측하지 않게 |
| `application/fit_advisor.py` 424, `domain/knowledge/identify.py` 71 | "적층 … 없음(가져온 PKG …)" | 문구의 "가져온 PKG"를 "적층 PKG가 아님"으로 |
| `application/project_service.py` 1088 `fit_key_options` | PKG를 안 주면 전부 모음 | PKG를 안 줬을 때만 뺀다. 같은 재료 이름을 쓰는 PKG의 모델이 점착 요소로 덮이지 않게(시편 ID를 주면 그 시편의 `coh_*`가 나온다) |
| `application/recipe_compiler.py` 356, `virtual_test_service.py` 197, `bend_recipes.py` 545 | 가져온 모델을 거절 | `package_test_issue` 문구(앞에 붙는 케이스·PKG 이름은 그대로) |
| `application/verify_service.py` 207 | 설계안 PKG 존재 확인 | 케이스의 시험으로 `package_test_issue`, 경로 `variants.<id>.package_id` |
| `application/recipe_library_kinds.py` 144·194 | 시험 레시피를 붙일 PKG | `package_test_issue(package, 그 종류의 시험) is None` |
| `application/material_advisor.py` 83, `package_import.py` 99·159 | 가져온 모델인가 | 아님(`is_imported`) |
| `agent/tools/model.py` 134·142·295 | 목록·상세·수정 거절 | §6 |
| `ui/pages/model_page.py` 503·547·582·956·965 | 적층이 아니면 가져온 모델 | 콤보에서 뺌(§5) |
| 같은 파일 323·328·385·399·406·641·842 | "만드는 방법" 콤보 값 | 테이프 쪽이면 먼저 갈라진다(§5) |
| `ui/pages/method_panel.py` 255, `chit_panel.py` 484, `verify_plan.py` 303, `stage_page.py` 237 | 프로젝트 PKG 전부 | 읽는 자리에서 테이프 시편을 뺀다(§3) |
| `method_panel.py` 528, `combo_tabs.py` 42, `package_import_panel.py` 136 | 적층·가져온 모델 구분 | 오지 않음. 판정 함수로 바꾼다 |

파생 `layers`만으로 맞아 고치지 않는 곳: `project_service.py` 134, `verify_plan.py` 197, `knowledge_service.py` 469·586, `material_cards.py` 113, `stage_page.py` 326, `agent/tools/status.py` 121, `cli.py` 503~555. `packages[0]`을 기본값으로 쓰는 `project_service.py` 630·752, `verify_service.py` 194, `agent/tools/plan.py` 621도 이번에는 그대로 둔다. 새 시편은 목록 끝에 붙고 템플릿이 PKG를 먼저 만들기 때문이다. T2-2에서 테이프만 있는 프로젝트가 생기면 다시 본다.

**고정하는 시험** `tests/unit/test_package_kind_rules.py`: `src` 전체를 AST로 훑어 비교식에 `"layered"`·`"imported"`가 있으면 실패한다. `"tape"`는 비교 상대가 `.kind`일 때만 본다(재료·파트 이름에도 쓰는 말이라서). 허용은 `domain/geometry.py`의 판정 함수·검사와 `model_page.py`의 `kind_combo.currentData()`(화면 콤보 값)뿐이고, 허용 목록은 시험 파일에 적는다.

## 3. 시험과 시편의 짝

```python
TAPE_UNSUPPORTED_MSG = "테이프 시편은 이 시험에 쓸 수 없습니다 — PKG를 고르세요"
def package_test_issue(pkg, test_id):   # 쓸 수 있으면 None, 아니면 INVALID_INPUT · 경로 "package.kind"
    # tape → TAPE_UNSUPPORTED_MSG / imported이고 test_id가 IMPORTED_TESTS 밖 → IMPORTED_UNSUPPORTED_MSG(글자 그대로) / 그 밖 None
```

- 지금은 테이프 시편을 받는 시험이 없으므로 tape는 늘 막힌다. T2-2가 이 함수에 `tape.dcb@1`·`tape.enf@1`과 시편 종류의 짝(그리고 PKG를 테이프 시험에 쓰는 경우)을 더한다. 부르는 곳은 고치지 않는다. 미리 빈 목록이나 분기를 두지 않는다.
- **시험 화면은 테이프 시편을 목록에서 뺀다**(흐리게 보이지 않음). 고를 수 없는 줄이 "대상 PKG" 표에 늘 남는 것이 더 헷갈린다. 에이전트·CLI·손으로 고친 파일은 위 함수가 문구와 함께 막는다.
- 화면에서 빼는 조건은 `is_tape`다. `package_test_issue`로 거르면 지금 보이는 가져온 모델까지 3점굽힘 목록에서 사라진다.

## 4. 재료

- **모델은 고정**: 판 = 탄성, 테이프 = 점착 요소(cohesive). 고르는 칸을 두지 않는다. 계산기(`tape_beam`)와 하중 시간이 탄성 판을 전제로 하고, 판이 항복하는 시편은 판을 두껍게 하는 것이 맞다(A부가 경고한다). 값 카드로 소성을 넣는 길은 남는다.
- **재료 표**는 지금 `MaterialTable` 하나를 함께 쓴다(저장·탐색 범위·재료 추천·물리 타당성 표시를 다시 만들지 않는다). 행은 재료 이름마다 하나, 즉 판·테이프 두 줄이다.
  - `COLUMNS` 끝에 더한다: `coh_t0` "수직 강도 [MPa]", `coh_s0` "전단 강도 [MPa]", `coh_g1c` "파괴에너지 I [N/mm]", `coh_g2c` "파괴에너지 II [N/mm]", `coh_e` "수직 강성 [MPa]", `coh_g` "전단 강성 [MPa]", `coh_fg1` "평탄 비율 I", `coh_fg2` "평탄 비율 II".
  - `set_view("pkg" | "tape")`: pkg는 새 열을 모두 숨긴다(지금 화면 그대로). tape는 ρ·ν·E와 앞의 네 열만 보이고 뒤의 네 열은 기존 체크 칸으로 연다. 1280 × 720 첫 화면에서 값이 보이게 tape의 열 순서는 재료 이름 | 값 열 | 재료 종류 | 재료카드이고(머리글의 단위는 아랫줄), 재료 종류는 150 px까지(긴 글은 줄임표, 말풍선에 전체), 모델 열은 숨기고 재료 이름의 말풍선에 보인다. 체크 칸의 글은 tape에서 "강성·평탄 비율 열 보기"다. 비우면 자동(E, E/(2(1+ν)), 0)이라 평소에는 필요 없다.
  - `MODE_NAMES["cohesive"] = "점착 요소(cohesive)"`.
- **기본값**: 기준값이 없는 칸은 지금처럼 기울임 흐린 글씨로 채우고 저장할 때 함께 저장한다. 판 = `ARM_DEFAULTS`, 테이프 = 카탈로그 `polymer.psa`의 대표값(ρ·ν·E·`coh_t0`·`coh_s0`·`coh_g1c`). `KnowledgeService.coupon_defaults(coupon) -> dict[재료 이름, dict[칸, 값]]`가 만들고 `set_rows(…, defaults=…)`로 넘긴다. 이름으로 고르는 기존 `_DEFAULTS`에는 넣지 않는다 — `tape`라는 층이 이미 있는 PKG 화면의 기본값이 바뀐다.
- **`coh_g2c`는 공개 값이 없어 비어 있다.** 비워도 저장된다. 저장 안내에 "테이프의 파괴에너지 II가 비어 있습니다. 해석하기 전에 넣으세요."를 붙인다. 막으면 DCB만 하려는 사람이 근거 없는 값을 지어 넣게 되고, 빠진 값은 컴파일이 이미 막는다(단계 26).
- **재료 종류**는 자동으로 정하지 않는다. 테이프는 이름으로 `polymer.psa` 제안이 뜨고 사람이 [재료 추천]에서 확정한다. 알루미늄은 카탈로그에 종류가 없어 판에는 제안이 뜨지 않고, 물리 타당성도 판정하지 않는다(§9 제안).
- **재료카드**: 테이프 재료에는 연결할 수 없다. 카드가 재료 모델을 정해 점착 요소가 아니게 되기 때문이다. 판에는 값 카드만 된다. 원본 카드는 E·밀도를 읽을 수 없어 하중 시간을 정하지 못한다. `_card_for_apply`와 `update_package`(이미 카드가 붙은 재료 이름으로 바꿀 때)가 같은 함수로 막고, 화면은 테이프 줄의 카드 칸을 끈다. 문구: "테이프 재료에는 재료카드를 쓸 수 없습니다 — 값을 직접 넣으세요", "시편의 판에는 원본 카드를 쓸 수 없습니다 — 값 카드를 고르거나 값을 직접 넣으세요", 이름을 바꿀 때는 "재료 <이름>에 재료카드가 연결돼 있습니다 — 다른 재료 이름을 쓰세요".
- 재료 이름은 PKG와 함께 쓸 수 있다(값은 프로젝트 전체에서 이름으로 하나). 같은 이름을 쓰는 PKG가 있으면 값을 고칠 때 함께 바뀌므로, 재료 이름 칸 아래에 "PKG <이름>도 이 재료를 씁니다." 한 줄을 보인다. 다른 시편과 함께 쓸 때도 같다("시편 <이름>, <이름>도 이 재료를 씁니다."). 한쪽을 저장해도 다른 쪽만 쓰는 계수(판은 탄성이라 σy가 없음 등)의 기준값·탐색 범위·절대 한계는 저장된 대로 남는다(`material_modes_in_use`). 다른 곳에서 안 쓰는 계수는 지금처럼 정리한다.
- 재료 이름을 프로젝트에 없는 새 이름으로 바꾸면 표에 있던 값·재료 종류·범위·한계를 새 이름으로 옮긴다(옛 이름의 저장값은 남는다). 이미 있는 재료 이름이면 그 재료의 값을 보인다.

## 5. 화면

### 5.1 전환과 처음 만들기
- 카드 머리에 [PKG | 테이프 시편] 단추(`QToolButton` role `seg`, `mesh_view.py` 419와 같은 방식)를 둔다. **보이는 조건**: 저장된 테이프 시편이 있거나, 테이프 시편을 쓰는 시험을 [+ 시험]으로 추가했거나, 테이프 쪽을 보고 있을 때(PKG가 없는 프로젝트에서도 PKG 쪽으로 돌아갈 수 있게). 숨었을 때 카드 제목은 지금처럼 "PKG", 보일 때는 "시편 설계".
- **처음 만들기**: "만드는 방법" 콤보에 셋째 항목 "테이프 시편(DCB·ENF)"을 더한다. 고르면 콤보는 앞 값으로 되돌리고 테이프 쪽을 연다. 단추가 숨어 있는 프로젝트에서 유일한 입구이고 새 단추가 필요 없다. T2-2부터는 [+ 시험] → 테이프 정적도 이쪽을 연다.
- **아직 시험이 없을 때**: 테이프 쪽 위에 "이 시편을 쓰는 시험(테이프 정적)은 아직 없습니다. 치수와 재료를 저장해 두면 시험이 추가될 때 그대로 씁니다."를 보인다. 조건은 `TEST_KINDS` 가운데 `package_test_issue`가 None인 시험이 하나도 없을 때라, T2-2가 시험을 더하면 저절로 사라진다.
- 쪽을 바꿀 때 저장하지 않은 편집이 있으면 지금 PKG를 바꿀 때와 같은 물음(저장/버림/취소)을 쓴다. 한쪽을 떠날 때 늘 정리되므로 두 쪽이 동시에 미저장일 수 없다.
- **창을 닫거나 다른 프로젝트를 열 때**(`MainWindow.confirm_leave`): 저장하지 않은 PKG·시편, 시험 레시피·하중, 4. 해석 계획의 이름을 한 창에 모아 저장/버림/취소를 한 번만 묻는다. 저장하지 못하면 닫지 않고 그 화면을 보인다. 사람이 닫을 때(`QCloseEvent.spontaneous()`)만 묻고, 프로그램이 닫는 `close()`(프로젝트를 바꾼 뒤의 옛 창, 시험)는 묻지 않는다.
- 시험 패널의 ① PKG 단계(`_pkg_step`)와 [미리보기] 전 저장(`_apply_package` 연결)은 PKG 쪽만 본다. 테이프 쪽이 열려 있으면 PKG는 "저장됨"이고 저장을 부르지 않는다. 시험 패널에서 시편 설계 탭으로 옮길 때는 PKG 쪽을 연다.

### 5.2 편집 칸 (`ui/pages/coupon_editor.py` `CouponEditor`, `pkg_stack`의 셋째 쪽)

| 줄 | 내용 |
| --- | --- |
| 시편 종류 | [DCB][ENF][듀폰 프레임]. 저장된 시편 가운데 그 종류만 콤보에 보인다(거르기). 듀폰은 꺼져 있고 말풍선은 "듀폰 충격 시험이 추가되면 만들 수 있습니다." |
| 시편 | [시편 ▾][새 ID][새로 만들기][복사][삭제] — 3점굽힘·소형충격의 시험 레시피 줄과 같은 틀 |
| 치수 | 길이 · 폭 · 초기 균열 길이 [mm] |
| 판(위·아래 같음) | 두께 [mm] · 재료 이름 |
| 테이프 | 두께 [mm](소수 4자리) · 재료 이름 |
| 카드 제목 줄(함께 씀) | 오른쪽에 [시편 저장](PKG 쪽에서는 [PKG 저장]), 바로 아래에 저장 결과 글. 글이 없을 때는 같은 자리에 카드 설명을 보인다. 스크롤하지 않아도 1280 × 800 첫 화면에서 보인다 |
| 재료 이름 아래 | ENF와 듀폰은 시편이 아니라 시험 조건인 것(ENF 돌출, 듀폰 지그 판과 구멍)을 어디서 고치는지 한 줄 |
| 아래(함께 씀) | 재료 표, [재료 추천] |

- 목업의 부품 표(위 판·테이프·아래 판)는 넣지 않는다. 위아래 판은 늘 같아 같은 값을 두 번 보이고, 그림이 같은 정보를 준다. PKG 줄·만드는 방법 줄은 테이프 쪽에서 숨긴다.
- **[새로 만들기]**: 새 ID(비우면 `dcb`·`enf`, 있으면 `_2` …)로 `new_coupon(kind, like=마지막으로 연 테이프 시편, taken=카드가 붙은 재료)`을 바로 저장한다. 같은 테이프로 DCB와 ENF를 만들 때 재료 이름이 갈라지지 않게 한다. **[복사]**: 저장본을 새 ID로. 미저장이면 먼저 저장하라고 알린다(PKG 복사와 같음). 새 ID는 편집을 버릴지 묻기 전에 검사한다(PKG가 쓰는 ID 포함). **[삭제]**: 저장하지 않은 편집이 있으면 저장/버림/취소를 먼저 묻고(재료 값은 남으므로 고친 값을 말없이 버리지 않는다), 확인창 뒤 지운다(단계 41부터 `SpecimenManager.delete`).
- **저장값 지키기**: 고치지 않은 칸은 칸의 자릿수·최댓값(10000)과 상관없이 저장값 그대로 저장한다. 다른 곳에서 지운 시편은 [시편 저장]으로 되살리지 않고 알린다.
- **정보가 없는 시편**(`kind: "tape"`인데 `tape`가 빈 손상 파일)은 어느 종류에서나 목록 끝에 "dcb (정보 없음)"으로 보이고 [삭제]만 된다.
- **종류를 바꿔도 값은 옮기지 않는다.** 종류 단추는 보이는 시편을 바꿀 뿐 저장된 시편의 종류를 고치지 않는다. DCB와 ENF는 길이·균열이 달라 옮기면 대개 틀린 시편이 된다. 그 종류의 시편이 없으면 칸을 끄고 "DCB 시편이 없습니다. [새로 만들기]를 누르세요."를 보인다.
- **오류**(균열 ≥ 길이, 0 이하, 재료 이름이 같음 등)는 입력하는 동안 안내 글에 빨갛게 보이고 [시편 저장]을 끈다. 여러 개면 첫 문구 + " 외 N건"(블록 PKG와 같음). **경고**(붙은 길이 < 20 mm)는 노랗게 보이고 저장은 된다.
- 저장 안내: "시편 저장됨" + (있으면) 경고 · 파괴에너지 II 안내. ID 검사 문구는 `check_package_id`에 이름("PKG"·"시편")을 넘겨 바꾼다.

### 5.3 1280 × 720
- 왼쪽 편집 60 : 오른쪽 그림 40(PKG 화면과 같은 `_PkgSplitter`). 가로 스크롤이 생기지 않는다(재료 표 안쪽은 제외). 첫 화면에 시편 줄부터 테이프 줄까지와 그림 전체가 보인다.

### 5.4 그림 (`ui/coupon_diagram.py` `CouponDiagram(VariableDiagram)`)
- 위 = "옆면(두께 과장)": 위아래 판, 테이프, 붙지 않은 구간. 아래 = "위에서 본 면": 폭, 붙은 구간. 지그(블록·롤러)는 그리지 않는다. 판 = 회청, 테이프 = 주황. ENF도 같은 그림이다.
- 누른 칸은 빨간 치수선, 아래에 설명 한 줄(다른 도식과 같음). 칸 → 키는 `TapeCoupon`의 필드 이름이다. 균열이 길이 이상이어도 그림은 깨지지 않는다(길이에서 자름).
- `VariableDiagram`은 두 그림 자리를 정하는 메서드 하나(`view_rects(w, h)`, 기본 = 지금의 좌우 반반)만 더한다. 기존 도식의 픽셀은 그대로다.
- **3D는 넣지 않는다.** `tape_stack.build_stack`으로 지그 없이 그릴 수는 있지만 판 두 장과 0.2 mm 테이프라 옆면 그림보다 알려 주는 것이 없다. 실제 메쉬(블록·롤러 포함)는 T2-2 시험 탭의 미리보기가 보인다.

### 5.5 새 위젯과 도움말(`features.yaml`, 버튼·칸마다 설명과 예시)
`ModelPage.side_buttons.pkg`·`.tape`, `CouponEditor.kind_buttons.dcb`·`.enf`·`.dupont`, `.coupon_combo`, `.new_id_edit`, `.new_btn`, `.copy_btn`, `.delete_btn`, `.length_spin`, `.width_spin`, `.crack_spin`, `.arm_thickness_spin`, `.arm_material_edit`, `.tape_thickness_spin`, `.tape_material_edit`, 재료 표 새 열 8개. 고치는 항목: `ModelPage.sub_tabs`(탭 "시편 설계"), `ModelPage.kind_combo`(셋째 항목), `ModelPage.pkg_save_btn`, `MaterialTable.extra_check`·`.table`·`.propose_btn`([PKG 저장]·[시편 저장]). DCB·ENF는 처음 나올 때 풀어 쓴다: "DCB(두 판을 벌리는 시험)", "ENF(굽혀서 미끄러뜨리는 시험)". `changelog.yaml` 맨 위에 "추가" 한 줄.

## 6. 에이전트 도구

- `package_get`: 목록의 `kind`에 `tape`. 상세에 `tape{kind, length_mm, width_mm, arm_thickness_mm, tape_thickness_mm, crack_length_mm, arm_material, tape_material}`를 더한다(테이프 시편만). `layers`는 파생 값 그대로 보인다.
- `package_patch`: 선택 필드 `tape`(위에서 `kind`만 뺀 칸, 준 칸만 바뀜). `changed`는 `tape.<칸>`. 붙은 길이 경고는 응답 `warnings`(글 목록, 테이프 시편만)로 준다.
  - 테이프 시편에 `length_mm`·`width_mm`·`layers`·`blocks` → INVALID_INPUT "테이프 시편은 tape 칸으로 고칩니다". PKG에 `tape` → INVALID_INPUT "PKG <ID>는 테이프 시편이 아닙니다". 치수 정보가 없는 시편에 `tape` → INVALID_INPUT(화면에서 지우고 새로 만들라고 안내). 종류가 지정된 재료 이름 바꾸기는 지금 규칙(MATERIAL_CLASSIFIED)을 그대로 쓰고, 경로만 `tape.arm_material`·`tape.tape_material`로 낸다.
- **만들기·삭제 도구는 더하지 않는다.** PKG도 만드는 도구가 없고 삭제는 되돌릴 수 없다. T2-2에서 테이프 프로젝트를 도구로 시작할 때 다시 본다. 재료 값은 기존 재료 도구로 읽고 쓴다.
- `combo_confirm`: 확정에 성공한 PKG만 대상 PKG에 더한다. 테이프 시편처럼 그 시험에 쓸 수 없는 것은 결과 행(`ok` false)으로만 알리고 대상에 남기지 않는다.
- `TOOLSET_VERSION` 0.8.0(선택 필드 추가 = 마이너), 스냅숏 다시 쓰기, 도구 수 48 그대로. 다른 PR이 먼저 0.8.0을 쓰면 병합할 때 다음 번호로 바꾼다.

## 7. 바뀌는 문구

| 바꿈 | 위치 |
| --- | --- |
| 탭 "PKG" → "시편 설계" | `model_page.py` 258, `features.yaml` 313·320, `guide.yaml` 19, `docs/HANDOVER.md` 4.1절 |
| "PKG 탭(에서)" → "시편 설계 탭(에서)" | `combo_model.py` 149, `combo_tabs.py` 94, `jig_panel.py` 68·332, `method_panel.py` 179, `test_panel.py` 824, `model_page.py` 378·380·384·392, `chit_geometry.py` 442, `chit_diagnose.py` 273·292, `project_service.py` 777 |
| "2. 모델 › PKG" → "2. 모델 › 시편 설계" | `material_cards_page.py` 47, `verify_plan.py` 52·512 |
| "화면: 2. 모델(PKG)" → "화면: 2. 모델(시편 설계)" | `agent/tools/model.py` 173·334 |
| "팔" → "판"(사용자가 보는 글만) | `tape_coupon.py`(옮긴 문구), `tape_static.py` 166, `tape_plan.py` 81·83·266·284·290·300·337~342·351, `tape_beam.py` 88, `tape_mesh.py` 194·212, `tape_identify.py` 227 |

그대로 두는 것: 큰 탭 "2. 모델(PKG·시험)"(사용자는 하위 탭만 바꾸라고 했고 목업도 그대로), [PKG 저장]·[PKG 복사]·"PKG 미리보기"(PKG 화면은 지금 그대로), "대상 PKG"·"PKG별 확정 현황"과 3~6번 탭·리포트의 PKG(이 시험들은 PKG만 받는다 — 테이프 시험의 말은 T2-2가 정한다), 코드 이름 `arm_*`과 주석의 "팔".

## 8. 구현 묶음과 시험

두 묶음은 파일이 겹치지 않는다. **뒷단이 첫 커밋으로 §1·§3의 함수를 넣고**(그 뒤 서명을 바꾸지 않음) 화면은 그 위에서 시작한다.

| 묶음 | 파일 |
| --- | --- |
| ① 뒷단 | `domain/**`, `application/**`, `infrastructure/**`, `agent/**`, `cli.py`, `tests/unit/**`, `tests/integration/**`, `tests/fixtures/**`, `docs/decisions.md` |
| ② 화면 | `ui/**`, `resources/help/**`, `tests/ui/**`, `tools/capture_screenshots.py`, `docs/HANDOVER.md` |

화면이 쓰는 것: `is_layered`·`is_imported`·`is_tape`·`package_test_issue`·`tape_package`(geometry), `TapeCoupon`·`new_coupon`·`coupon_issues`(tape_coupon), `ProjectService.update_package`·`check_material_card`, `SpecimenManager`(단계 41), `KnowledgeService.coupon_defaults`.

| 시험(①) | 고정하는 것 |
| --- | --- |
| 저장·복원 | DCB·ENF 왕복이 같음. 파일의 `layers`·`length_mm`를 손으로 고쳐도 시편 값으로 복원. 적층 PKG의 JSON에 `tape` 칸 없음 |
| 해시 | 기존 PKG·덱·계획 golden 불변. 시편은 치수 한 칸·재료 이름이 바뀌면 달라지고, 정수 150과 150.0은 같음 |
| 검사 | 오류 종류마다 경로 `package.tape.<칸>`. 붙은 길이 15 mm는 저장됨. 적층 PKG의 `cohesive` 층은 계속 거절 |
| 짝 | 등록된 모든 시험 × (적층·블록·가져온·테이프) 표. 가져온 모델 문구는 글자까지 그대로. 컴파일·가상 시험·굽힘·소형충격·가상검증·라이브러리에서 테이프 시편 거절 |
| `kind` 비교 | §2의 AST 시험(`ui`는 두 묶음을 합친 뒤 통과) |
| 재료 | `coupon_defaults` = 카탈로그 대표값, `ARM_DEFAULTS` = `DEFAULT_ELASTIC`. 카드 거절 3경우(테이프, 판의 원본 카드, 카드 붙은 이름으로 바꾸기). `fit_key_options("static", 시편)`에 `tape.coh_*`가 나오고 판은 탄성 사유 |
| 삭제 | 테이프만, 케이스가 쓰면 거절, 재료 값 남음 |
| 에이전트 | get → patch → get 왕복, 거절 문구 3개, 스냅숏 0.8.0 |
| 고칠 기존 시험 | `test_tape_independence.py`(TAPE에 `tape_coupon`), `test_tape_{plan,beam}.py`의 "팔", `test_agent_{compat,schema_rules,workspace}.py`의 버전, `test_package_import_chit.py` 263 |

| 시험(②) | 고정하는 것 |
| --- | --- |
| PKG만 있는 프로젝트 | 단추 숨음, 카드 제목·표 열·저장 결과가 지금과 같음, 저장 파일 바이트 같음 |
| 만들기·저장·다시 열기 | "만드는 방법" → 새로 만들기 → 치수·재료 저장 → 프로젝트를 다시 열어도 같음. ENF가 DCB의 재료 이름을 이어받음 |
| 전환 | 미저장 저장/버림/취소 세 갈래, 시험 패널 ① 단계가 테이프 편집에 흔들리지 않음, [미리보기]가 시편을 저장하지 않음 |
| 오류·경고 | 균열 ≥ 길이면 저장 꺼짐, 붙은 길이 15 mm면 경고와 저장됨, 파괴에너지 II를 비워도 저장됨 |
| 목록 | 3점굽힘·소형충격 대상 PKG, 가상검증 설계안, 계획 PKG에 테이프 시편 없음. 가져온 모델은 그대로 보임 |
| 그림·도움말 | 칸 7개의 강조, 기존 도식 픽셀 불변, 모든 새 위젯·열에 설명 |
| 고칠 기존 시험 | 탭 이름: `test_six_tabs.py` 373, `test_test_kinds_ui.py` 59, `test_model_test_tabs.py` 44·48·53·62, `test_pkg_blocks_ui.py` 399 |

**화면 캡처**(1280 × 720): PKG만(지금 화면과 나란히) · 두 종류가 있을 때 PKG 쪽 · DCB · ENF · 균열 칸 강조 · 균열 오류 · 붙은 길이 경고 · 시편이 없는 종류 · 듀폰 말풍선 · 열 보기를 켠 재료 표 · 3점굽힘 대상 PKG.

**완료 기준**: 위 시험과 기존 전체 시험 통과. 테이프 시편 만들기 → 저장 → 다시 열기 → 재료 지정을 화면에서, `package_get` ↔ `package_patch` 왕복을 도구에서 확인. PKG만 있는 프로젝트의 화면 차이는 탭 이름과 "만드는 방법" 셋째 항목뿐.

**위험**
- `COLUMNS` 끝에 열을 더하면 재료카드·재료 종류 열의 번호가 밀린다 → 번호를 직접 적은 곳이 없는지 먼저 찾는다(`C_CARD = 2 + len(COLUMNS)`를 쓰면 안전).
- `model_page.py`는 `kind_combo` 값으로 갈리는 곳이 많다 → 테이프 쪽 여부를 메서드 하나(`_tape_side()`)로 묻고 각 자리에서 먼저 가른다.
- 숨은 시편 편집기가 왼쪽 칸의 최소 폭을 넓힐 수 있다 → 기존 `pkg_stack.setMinimumWidth` 처리에 셋째 쪽을 포함한다.

## 9. 넘기는 것 · 제안 · `docs/decisions.md`에 쓸 문장

T2-2로 넘김: `Geometry.tape: TapeAssembly | None`과 `deck.build`의 갈림(소형충격 `chit`과 같은 자리), §3 함수의 테이프 시험 짝, `delete_package`의 시험 레시피 검사, PKG 없이 부르는 `fit_key_options`, 테이프만 있는 프로젝트의 `packages[0]`, 에이전트의 시편 만들기.

제안(이번에 하지 않음): 카탈로그에 알루미늄·스테인리스 종류 추가(판의 물리 타당성 판정) · PKG 삭제 · 시편 3D 보기.

- 단계 27 T2-1: 테이프 시편은 `PackageSpec`의 새 종류로 저장하고 층은 치수에서 만든 파생 값으로 둔다 · 재료·추천·탐색 범위 코드를 그대로 쓰고 두 값이 어긋나지 않음.
- 단계 27 T2-1: 시험과 시편의 짝은 `package_test_issue` 한 함수가 정하고, 시험 화면은 맞지 않는 시편을 목록에서 뺀다 · 고를 수 없는 줄이 늘 남는 것이 더 헷갈림.
- 단계 27 T2-1: 테이프의 파괴에너지 II는 비워도 저장된다 · 공개 값이 없어, 막으면 근거 없는 값을 넣게 됨.
