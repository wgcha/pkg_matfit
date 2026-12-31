# 단계 25 — 시험 레시피 라이브러리(전역)

2026-12-23 사용자 요청·승인("검토안대로 구현"). 표준이 된 시험기·지그 조합을 **조건으로** 저장해 두고, PKG를 바꿔 가며 스터디할 때 불러와 하중만 정하고 확정한다. 불러오기 → 값 변경 → 확정 → 등록이면 라이브러리의 새 버전이 된다.

범위: PR 1 = 이 문서 전부(저장소·버전·기본 레시피 5개·불러오기·등록·화면). PR 2 = 에이전트 도구(목록·불러오기, §10). 범위 밖: 홈 폭 자동(PKG 폭 + 여유), 템플릿과의 연결, CLI.

## 1. 저장하는 것·하지 않는 것

| 저장한다 | 저장하지 않는다 |
| --- | --- |
| 방법(`BendMethod`·`RigMethod`)에서 `method_id`·`applies_to`·`library_ref`·`note`를 뺀 전부: 시험·위치 조건·지그 치수·재질·마찰·메쉬 크기·ID 기저, 시험기 참조(`rig_id`+`rig_sha256`)와 파트 역할·인터페이스 | PKG 형상·재료·적용 PKG, 케이스와 하중(속도·질량·종료 시간·dt2ms), 확정본(메쉬·덱), 시험기 `.k`(시험기 라이브러리에 있다) |

저장소는 공개다. 기본 레시피·시험·문서에 사내 치수·경로를 넣지 않는다(대역 시험기 `chit_standin`과 표준 지그 값만).

## 2. 파일 배치 (전역 라이브러리 루트 = `rig_library.default_library_root`)

```
test_recipes/index.json            {"schema": 1, "recipes": [ID…]}  정렬
test_recipes/<id>/recipe.json      {"schema": 1, "recipe_id", "kind", "base": "builtin"|"user", "hidden": bool,
                                    "versions": [{"rev", "sha256", "registered_utc", "note"}…]}  rev 오름차순
test_recipes/<id>/v0002.json       {"schema": 1, "recipe_id", "kind", "rev", "body", "context"}  쓰기 1회
test_recipes/.lock                 쓰기 잠금(OsProjectLock(library_root, label, rel="test_recipes/.lock"))
```

- `sha256` = 버전 파일 바이트의 해시. 읽을 때 확인한다(다르면 `HASH_MISMATCH`).
- 버전 파일은 덮어쓰지 않는다. 쓰기 순서는 버전 파일 → `recipe.json` → `index.json`. 도중에 끊겨 목록에 없는 버전 파일이 남았으면 그 번호는 건너뛴다. 같은 이유로 색인은 있는데 그 안에 없는 ID(`recipe.json`만 있음)는 목록에 나오지 않고, 다음 등록 때 이어 쓴다(색인에 넣는다).
- 쓰기(`add_version`·`set_hidden`)만 잠금 안에서 `recipe.json`을 다시 읽고 한다. 읽기는 잠그지 않는다.
- 기본 레시피는 프로그램 리소스 `resources/test_recipes/builtin.yaml`에만 있고 라이브러리 폴더로 복사하지 않는다. 늘 **v1**이다. 사용자가 기본 레시피를 갱신하면 `test_recipes/<id>/`에 `base: "builtin"`으로 v2부터 쓴다. 그래서 프로그램 업데이트가 사용자 갱신본을 덮지 않는다.
- 사용자가 만든 ID(`base: "user"`, v1부터)와 같은 ID의 기본 레시피가 나중에 프로그램에 생기면 사용자 것이 이기고 기본은 목록에 나오지 않는다.
- 한 항목이 손상돼도(형식·해시) 나머지 목록은 나온다. 손상된 항목은 `error`가 채워진 행으로 나오고 고를 수 없다. `entries()`는 `recipe.json`만 읽으므로 버전 파일 변조는 서비스의 `recipes()`가 최신 버전을 읽을 때 잡아 `RecipeRow.error`에 넣는다.
- `index.json`이 없거나 깨졌으면 `recipe.json`이 있는 폴더를 훑어 목록을 만들고 다음 쓰기 때 다시 쓴다. 처음 쓰는 라이브러리(폴더 없음)는 빈 목록이다. 형식이 맞는 색인은 비어 있어도 그대로 믿는다.
- 레시피 ID는 폴더 이름이므로 Windows 예약어(`con`·`prn`·`aux`·`nul`·`com1`~`com9`·`lpt1`~`lpt9`)를 거절한다(`check_recipe_id` = `check_method_id` + `project_folder.folder_name_problem`). 방법 ID 규칙(`check_method_id`)은 그대로다.

### 2.1 기본 레시피 6개

```yaml
schema: 1
recipes:
  - {recipe_id: comp_front, kind: rig,  template: {load_type: compression, side: front}}
  - {recipe_id: comp_rear,  kind: rig,  template: {load_type: compression, side: rear}}
  - {recipe_id: bend_front, kind: rig,  template: {load_type: bending, side: front}}
  - {recipe_id: bend_rear,  kind: rig,  template: {load_type: bending, side: rear}}
  - recipe_id: bend3_std
    kind: bend
    body: {test_id: "bending.3point@1", jig_profile_id: "jig.3pt.std@1", jig_overrides: [], mesh_id: aligned_hexa_v1,
           support_material: steel, punch_material: steel, conditions: [{key: front, orientation: front}, {key: rear, orientation: rear}]}
  - {recipe_id: tape_static_std, kind: tape, body: {jig: …}}      # 단계 27 T2-2: `TapeStaticJig`의 처음 값 전부
```

- `template` = 값을 적지 않고 만드는 법만 적은 기본 레시피. 불러올 때 고른 시험기의 대체 파트 치수로 채운다(`RigRecipeService.draft_method`, 지금 [새로 만들기]와 같은 계산). 고른 시험기가 없으면 `chit_standin`(`domain/rig.py`의 `STANDIN_RIG_ID`. 이 이름은 한 곳에만 적는다).
- `body` = 값이 다 있는 레시피(사용자 버전도 모두 이 모양).
- 기본 레시피의 `sha256` = 그 항목의 `content_hash({"kind", "template"|"body"})`.

## 3. 버전 참조 `library_ref`

- `BendMethod`·`RigMethod`에 `library_ref: str = ""`를 더한다(`OMIT_DEFAULT`). 형식 `<recipe_id>@<rev>:<sha256 앞 12자>`. 불러오기·바꾸기·등록 때 쓰고, 값을 고쳐도 그대로 둔다. 방법 복사는 그대로 물려받는다.
- 확정 해시·조합 상태·미리보기 '변경됨' 판정(`combo_model.method_key`)에 들어가지 않는다.
- `domain/recipe_library.py`: `LibraryRef(recipe_id, rev, sha12)`, `parse_ref(text) -> LibraryRef | None`(형식 오류는 None), `format_ref(...)`.

## 4. 공용 모듈 / 모드별 계획 표 / 독립성

| 모듈 | 내용 | 모르는 것 |
| --- | --- | --- |
| `domain/recipe_library.py` | `LibraryRef`, `flatten(obj, skip)`, `ValueChange(path, old, new)`, `diff_values(a, b)` | 시험 종류, IO |
| `application/recipe_library_store.py` | §2 파일 읽기·쓰기(`RecipeLibraryStore`). `body`는 뜻을 모르는 JSON | 방법 DTO, 프로젝트 |
| `application/recipe_library_kinds.py` | 종류별 어댑터 `RecipeLibraryKind`와 등록표 `RECIPE_LIBRARY_KINDS` | 저장소, 화면 |
| `application/recipe_library.py` | `RecipeLibraryService`: 목록·불러오기·바꾸기·등록. 종류 분기 없이 어댑터만 부른다 | 굽힘·시험기 DTO의 칸 이름 |
| `application/rig_library.py` `ProjectRigs` | 시험기 설정 맞춤(§6). 시험 레시피 라이브러리를 모른다 | 시험 레시피 |

독립성(`tests/unit/test_module_independence.py`에 추가): `recipe_library.py`·`recipe_library_store.py`는 `bend_recipes`·`rig_recipes`를 import하지 않는다. 어댑터 모듈만 import한다. `bend_recipes`·`rig_recipes`·`recipe_links`는 `recipe_library*`를 import하지 않는다.

`flatten(obj, skip)`은 JSON이 아니라 **DTO**를 펴고(`skip`은 경로), `diff_values`는 편 결과 두 벌을 비교한다. 한쪽에만 있는 경로의 없는 쪽은 `None`이다(기본값이라 저장에서 빠진 칸도 값으로 보이게). 규칙: 데이터클래스 → `a.b`, `[이름, 값]` 쌍 목록 → `jig_overrides.<이름>`·`rig.roles.<PID>`, `key` 칸이 있는 데이터클래스 목록 → `conditions.<key>.<칸>`, 그 밖의 목록은 통째로 값. 목록 순서만 바뀐 것은 변경이 아니다. 비교는 정확히 같음(`==`).

### 4.1 종류별 계획 표

| 종류(`TestKind.recipe_link`) | 방법 DTO | 대상 이름 | 대상 거르기 `supports` | 치수 검사 `package_issues` | 시험기 | `context` |
| --- | --- | --- | --- | --- | --- | --- |
| `bend` | `BendMethod` | PKG | 적층 PKG(`kind == "layered"`) | `BendRecipeService.package_issues` | 없음 | `{"mesh_spec_hash": …}` |
| `rig` | `RigMethod` | PKG | 적층·가져온 PKG(`kind`가 `layered`·`imported`, 새 시편 종류는 자동으로 섞이지 않는다) | `RigRecipeService.package_issues`(= `validate_chit`) | `rig`(역할·인터페이스 적용) | `{}` |
| (예정) 테이프 정적·고속 | 그 PR의 방법 | 시편 | 테이프 시편만 | 시편 ↔ 레시피 치수 | 정적 없음, 고속 `rig` | 그 PR |

### 4.2 새 종류 더하기 (테이프 등)

1. 방법 DTO에 `library_ref: str`(`OMIT_DEFAULT`)을 둔다. 확정 서비스는 `ComboSource`(`recipe_combos.py`)를 구현하고 `RecipeLinkService`에 붙인다(지금 규칙 그대로).
2. `RecipeLibraryKind`를 이어 받아 `RECIPE_LIBRARY_KINDS.register(어댑터)`. 종류 이름은 `TestKind.recipe_link`와 같다.
3. `resources/test_recipes/builtin.yaml`에 기본 레시피를 더한다.
4. 화면: `ui/recipe_library_model.py`의 `VALUE_LABELS[kind]`(경로 → 표시 이름·단위)를 더하고, 패널이 `RecipeLibraryActions`(§8)를 섞어 쓴다.

저장소·서비스·창은 고치지 않는다.

```python
class RecipeLibraryKind:                      # application/recipe_library_kinds.py
    kind: str
    method_type: type
    subject: str = "PKG"                      # 화면 글: 테이프는 "시편"
    skip: tuple[str, ...] = ("method_id", "applies_to", "library_ref", "note")     # body·비교에서 빼는 칸
    hidden: tuple[str, ...] = ()              # body에는 넣지만 비교·표시에서 빼는 경로(rig: "rig.rig_id")

    def body(self, method) -> dict: ...                                  # to_jsonable − skip
    def method(self, body: Mapping, method_id: str): ...                 # decode(applies_to=(), library_ref="", note="")
    def draft(self, service, template: Mapping, rig_id: str | None): ... # template → 방법(없는 종류는 INVALID_INPUT)
    def rig(self, method) -> RigConfig | None: return None               # 시험기를 쓰는 종류만
    def with_rig(self, method, config: RigConfig): ...
    def with_rigs(self, service, rigs): return service                   # 시험기 목록 rigs(해 보는 사본)를 보는 확정 서비스
    def values(self, method) -> Mapping[str, object]: ...                # flatten − skip − hidden
    def summary(self, method) -> tuple[str, str]: ...                    # 목록의 "시험"·"방향" 글
    def template_summary(self, template) -> tuple[str, str]: ...         # 같은 글을 시험기 없이 template에서(목록용)
    def supports(self, package) -> bool: ...                             # 이 종류를 적용할 수 있는 대상(PKG·시편)
    def package_issues(self, service, method, package) -> tuple[Issue, ...]: ...    # 치수 검사(메쉬 없이, 쓰기 없음)
    def context(self, service, method) -> dict[str, str]: ...            # 등록 때 함께 남길 외부 설정 해시
    def context_warnings(self, service, method, context) -> tuple[str, ...]: ...    # 그 해시가 이 프로젝트와 다를 때 글
```

`method(body, …)`는 이 프로그램의 DTO에 없는 칸이 있으면 INVALID_INPUT이다(새 프로그램에서 등록한 값을 조용히 버리지 않는다).

`service` = 그 종류 확정 서비스(`RecipeLinkService.service(kind)`).

확정 서비스에 더하는 공개 메서드(지금 계산을 밖으로 낸 것, 동작 불변):
- `RigRecipeService.draft_method(method_id, rig_id, load_type, side) -> RigMethod`: ID 중복 검사·적용 PKG 없이 초안(쓰기 없음). `new_method`가 이것을 쓴다.
- `BendRecipeService.package_issues(method, package)`·`RigRecipeService.package_issues(method, package) -> tuple[Issue, ...]`: 저장하지 않은 방법 × PKG 치수 검사. `method_issues`가 이것을 쓴다(결과 글·경로 불변).
- `check_method(method) -> method`(두 서비스, `ComboSource`): `save_method`의 저장 검사와 정리만(쓰기 없음). `save_method`가 이것을 쓴다. 계획이 저장 거절(없는 메쉬 설정, 케이스가 쓰는 조건 지우기 등)을 미리 같은 글로 알린다.
- `combo_status(method_id, package_id, method=None)`: `method`를 주면 저장본 대신 그 값으로 본다(등록은 한 번 읽은 저장본, 바꾸기 계획은 저장할 값).
- `RigRecipeService.with_rigs(rigs)`: 다른 시험기 목록(`ProjectRigs.trial()`)을 보는 사본. `BendRecipeService.mesh_hash(mesh_id)`: 메쉬 설정 내용 해시.

## 5. 저장소 API

```python
@dataclass(frozen=True, slots=True)
class LibraryVersion:  rev: int; sha256: str; registered_utc: str; note: str; builtin: bool
@dataclass(frozen=True, slots=True)
class LibraryEntry:    recipe_id: str; kind: str; base: Literal["builtin", "user"]; hidden: bool
                       versions: tuple[LibraryVersion, ...]; error: str = ""      # latest = versions[-1]
class RecipeLibraryStore:
    def __init__(self, files: ProjectFiles, lock: ProjectLock, clock: Clock, builtins: Sequence[Mapping]) -> None
    def entries(self, kind: str | None = None, include_hidden: bool = False) -> tuple[LibraryEntry, ...]   # 기본 먼저(리소스 순서), 이어 사용자(ID 순)
    def entry(self, recipe_id: str) -> LibraryEntry                       # 없으면 NOT_FOUND
    def content(self, recipe_id: str, rev: int) -> Mapping                # {"template": …} | {"body": …, "context": …}
    def add_version(self, recipe_id, kind, body, context, note, base_rev: int | None) -> LibraryVersion
    def set_hidden(self, recipe_id: str, hidden: bool) -> LibraryEntry
```

`add_version`: ID는 `check_recipe_id`(§2). `base_rev=None` = 새 레시피(이미 있는 ID면 INVALID_INPUT, 숨긴 것도 포함). 정수 = 갱신(없는 ID면 NOT_FOUND, 종류가 다르면 INVALID_INPUT, 최신 버전 ≠ `base_rev`면 `CONFLICT` "그 사이 v4가 등록됐습니다"). 갱신하면 숨김을 푼다.

## 6. 시험기 설정 맞춤 (`ProjectRigs`, 시험 레시피와 무관한 공용 규칙)

프로젝트의 시험기 설정(파트 역할·인터페이스)은 시험기마다 하나이고, 확정은 늘 지금 설정으로 한다(`RigRecipeService._current`). 그래서 레시피의 방법만 옮기면 설정이 조용히 바뀐다. 불러올 때 설정도 맞춘다.

```python
RigAction = Literal["same", "apply", "conflict", "missing", "unfit"]
@dataclass(frozen=True, slots=True)
class RigMatch:  action: RigAction; rig_id: str; current: RigConfig | None; changes: tuple[ValueChange, ...]
                 source_changed: bool = False                                        # 원본이 등록 때와 달라 지금 원본으로 판정했다
def match_config(self, want: RigConfig, in_use: Collection[str]) -> RigMatch        # 쓰기 없음
def apply_config(self, want: RigConfig, rig_id: str) -> RigRecord                    # 역할·인터페이스 → 그 시험기 설정
def add_variant(self, want: RigConfig, source_id: str) -> RigRecord                  # 같은 .k를 새 ID로 프로젝트에 추가하고 설정 적용
def restore_config(self, config: RigConfig) -> RigRecord                             # 불러오기 실패 때 되돌리기
def global_rig_id(self, rig_id: str) -> str | None                                   # 원본이 같은 내장·라이브러리 시험기 ID(등록 때)
def global_config(self, rig_id: str) -> RigConfig | None                             # 그 시험기의 전역 설정(프로젝트에서 바꾸기 전 값)
def trial(self) -> TrialRigs                                                         # 쓰지 않고 해 보는 사본: 위 판정·맞춤과 같은 코드
def drop_variant(self, rig_id: str) -> None                                          # 불러오기 실패 때 방금 추가한 시험기 지우기
```

`match_config` 판정(원본 sha256이 같은 시험기만 후보, 같은 ID 먼저):

1. 후보 없음 → 같은 ID의 시험기를 본다.
   - 같은 ID도 없음 → `missing`(불러올 수 없음: "시험기 X가 이 PC에 없습니다. 시험기 탭에서 먼저 등록하세요").
   - 같은 ID가 있고 원본(.k)만 바뀌었는데(프로그램이 내장 시험기를 갱신한 경우 등) 레시피의 설정이 지금 원본에도 맞음 → 지금 원본의 sha256으로 바꿔 2~4를 이어서 판정하고 `source_changed=True`. 불러오기·바꾸기 계획의 `warnings`에 "시험기 X의 원본이 등록 때와 달라졌습니다. 지금 원본으로 불러옵니다 — [미리보기]로 확인하세요"를 넣는다.
   - 맞지 않음 → `unfit`(불러올 수 없음: "시험기 X의 원본이 등록 때와 달라 이 레시피의 파트 역할을 쓸 수 없습니다").
2. 설정이 같은 후보 → `same`(그 시험기를 쓴다).
3. 이 프로젝트의 다른 시험 레시피가 쓰지 않는(`in_use`에 없는) 후보 → `apply`(설정을 레시피 값으로 바꾼다).
4. 그 밖 → `conflict`. 사용자가 고른다: **`add`(기본)** = 같은 시험기를 새 이름(`<id>_2` …)으로 추가해 두 설정을 함께 둔다 / `replace` = 시험기 설정을 바꾼다(그 시험기를 쓰는 다른 시험 레시피의 조합은 재확정 필요).

- "설정이 원본에 맞는다" = `domain/rig.py`의 `rig_config_issues(model, config)`가 비었다: 역할이 원본의 모든 PID를 한 번씩 가짐, 장착 파트·단면 센서 파트 = `fixed`, 힘 채널의 접촉이 원본에 있음. 시험 레시피 저장 검사(`RigRecipeService`), `match_config`, `apply_config`·`add_variant`가 이 함수 하나를 쓴다.
- `add_variant`는 프로젝트 폴더 `inputs/fixtures/<새 ID>`에 원본 바이트를 복사한다(`RigService.copy_from`). 복사하거나 설정을 쓰다가 실패하면 쓰다 만 사본을 치운다(`RigService.discard`). 라이브러리를 늘리지 않게 `migrate_to_library`는 같은 원본 sha256이 라이브러리에 이미 있으면 복사하지 않는다(`same`).
- 등록 때는 반대로 방법의 시험기를 전역 라이브러리 시험기로 바꿔 적는다: 원본 sha256이 방법의 `rig_sha256`과 같은 내장·라이브러리 시험기(같은 ID 먼저). 없으면 등록하지 않는다(§7 등록).

## 7. 서비스 API (`RecipeLibraryService`, `App.recipe_library`)

```python
@dataclass(frozen=True, slots=True)
class RecipeRow:       entry: LibraryEntry; test: str; side: str; rig_id: str; loaded: tuple[str, ...]; error: str
@dataclass(frozen=True, slots=True)
class LoadPick:        recipe_id: str; rev: int | None = None; method_id: str | None = None; rig_choice: Literal["add", "replace"] = "add"
@dataclass(frozen=True, slots=True)
class PackageCheck:    package_id: str; errors: tuple[str, ...]; warnings: tuple[str, ...]
@dataclass(frozen=True, slots=True)
class LoadPlan:        pick: LoadPick; rev: int; method_id: str; rig: RigMatch | None; affected: tuple[str, ...]
                       checks: tuple[PackageCheck, ...]; warnings: tuple[str, ...]; error: str; shared: tuple[str, ...] = ()
@dataclass(frozen=True, slots=True)
class LoadResult:      recipe_id: str; rev: int; method_id: str; error: str
@dataclass(frozen=True, slots=True)
class LibraryStatus:   ref: LibraryRef | None; state: Literal["none", "same", "changed", "unknown"]; changes: tuple[ValueChange, ...]
                       latest_rev: int; newer: bool; can_register: bool; why: str; error: str = ""
@dataclass(frozen=True, slots=True)
class UpdatePlan:      recipe_id: str; rev: int; changes: tuple[ValueChange, ...]; rig: RigMatch | None
                       affected: tuple[str, ...]; error: str; warnings: tuple[str, ...] = (); shared: tuple[str, ...] = ()
@dataclass(frozen=True, slots=True)
class RegisterPlan:    recipe_id: str; is_new: bool; base_rev: int | None; next_rev: int; changes: tuple[ValueChange, ...]
                       same: bool; notes: tuple[str, ...]; error: str

def recipes(self, kind, include_hidden=False) -> tuple[RecipeRow, ...]
def versions(self, recipe_id) -> tuple[LibraryVersion, ...]
def set_hidden(self, recipe_id, hidden) -> None
def packages(self, kind) -> tuple[str, ...]                                         # supports를 통과한 PKG ID
def plan_load(self, kind, picks, package_ids, rig_id=None) -> tuple[LoadPlan, ...]  # 쓰기 없음
def load(self, kind, picks, package_ids, rig_id=None) -> tuple[LoadResult, ...]
def status(self, kind, method_id) -> LibraryStatus
def plan_update(self, kind, method_id, rev=None, rig_choice="add") -> UpdatePlan
def update(self, kind, method_id, rev=None, rig_choice="add") -> LoadResult
def register_targets(self, kind, method_id) -> tuple[str, ...]                      # 갱신할 수 있는 같은 종류 ID(지금 참조가 맨 앞)
def plan_register(self, kind, method_id, recipe_id, new: bool) -> RegisterPlan
def register(self, kind, method_id, recipe_id, new: bool, base_rev, note="") -> LibraryVersion
```

- **불러오기.** 새 방법으로 저장한다(기존 방법을 덮어쓰지 않는다). ID는 `pick.method_id` → 레시피 ID → `<id>_2` …. 적용 PKG = 고른 PKG 중 `supports`를 통과하고 조합 ID 규칙에 맞는 것. 치수 검사에 걸린 PKG도 적용은 하고 사유만 알린다(불러온 뒤 고친다). `template` 레시피는 `rig_id`(없으면 `chit_standin`)로 채운다. `body` 레시피는 `rig_id`를 무시하고 저장된 시험기를 쓴다.
- `pick.method_id`를 직접 주었는데 이미 있는 ID면 오류다(번호를 붙이지 않는다). 적용하지 않은 PKG는 `warnings`에 사유를 넣는다.
- `affected`는 고른 `rig_choice` 기준이다: `conflict`에서 `add`면 비고, `replace`면 그 시험기를 쓰는 다른 방법의 확정 조합이 든다. `error`가 있으면 비운다.
- `shared` = `conflict`에서 `replace`를 골랐을 때 시험기 설정이 함께 바뀌는 다른 방법 ID: 그 시험기를 쓰는 프로젝트의 방법(확정하지 않아 `affected`에 나오지 않는 것도)과 한 번에 고른 앞 레시피. `add`면 비운다.
- `UpdatePlan.warnings`는 `LoadPlan.warnings`와 같은 뜻이다(시험기 원본이 바뀜, `context`가 다름).
- 여러 개를 한 번에 불러올 때 계획은 앞 레시피가 바꿀 시험기 설정·새 ID까지 반영해 순서대로 계산한다. 하나가 실패해도 나머지는 계속한다(실패 = `error`). 실패한 레시피가 바꾼 시험기 설정은 되돌린다(새로 추가한 시험기·저장된 방법은 지운다).
- `context`의 메쉬 설정 해시가 이 프로젝트와 다르면 경고("메쉬 설정 X의 내용이 등록 때와 다릅니다").
- 저장은 `RecipeLinkService.save_method`로만 한다(조건 사본 동기화). 라이브러리는 케이스를 만들거나 고치지 않는다.
- **상태.** `same`/`changed` = 참조 버전의 값과 저장된 방법의 값 비교. `template` 버전은 방법의 시험기로 채워 비교한다(시험기 설정이 없는 레시피이므로 설정 차이는 바뀐 값이 아니다). 참조한 레시피·버전이 이 PC에 없거나 sha가 다르면 `unknown`(`error` 비움). 라이브러리 파일을 읽지 못했거나 손상됐으면 `unknown`에 `error` = 사유. `newer` = 최신 버전 번호가 참조보다 크거나, 같은 번호의 기본 레시피 sha가 달라졌다. 자동으로 바꾸지 않는다.
- **바꾸기(`update`).** 방법 값을 그 버전으로 바꾼다(ID·적용 PKG·`note`는 유지). 케이스가 쓰는 조건 키를 지우게 되면 확정 서비스가 거절한다(그 글 그대로). `affected` = 재확정이 필요해지는 조합 ID(확정 상태인 것만. 그 값의 예전 확정본이 남아 있으면 빠진다). 원본이 같으면 지금 쓰는 시험기를 먼저 후보로 본다(시험기 이름만 바뀌어 재확정하는 일이 없게).
- **등록.** 조건: 그 방법의 조합 중 상태가 `확정`인 것이 하나 이상(`combo_status`). 대상마다 방법의 일부 값만 쓰는 종류(`RecipeLibraryKind.confirm_all`, 테이프)는 모든 대상이 확정이어야 한다: DCB 확정은 ENF 지그 값을 보지 않는다. 확정 뒤 값·시험기 설정·PKG가 바뀌면 확정이 아니므로 그것은 따로 검사하지 않는다. 확정된 조합이 없으면 INVALID_STATE. 최신 버전과 값이 같으면 새 버전을 만들지 않고 참조만 그 버전으로 바꾼다. 등록하면 `library_ref`를 새 버전으로 쓴다.
- **등록 전 시험기 검사.** 시험기 **원본(.k)** 이 바뀐 것은 조합 상태에 나오지 않으므로(조합은 `확정` 그대로) 라이브러리에 쓰기 전에 따로 본다. `status`의 `can_register`·`why`, `plan_register`의 `error`, `register`가 같은 판정(`_register_block`)을 쓴다.
  - 방법의 시험기가 이 PC에 없음 → NOT_FOUND(§6 `missing`과 같은 글).
  - 지금 시험기의 원본 ≠ 방법의 `rig_sha256` → INVALID_STATE. 예전 원본의 시험기가 다른 이름으로 남아 있어도 거절한다: 방법 저장 검사가 지금 원본과 견주므로 `library_ref`를 적을 수 없다. 사유에는 실제로 되는 방법을 적는다: "시험기 설정을 확인하고, 값을 하나 바꿔 [미리보기]를 누른 다음 원래 값으로 되돌려 [시험 레시피 확정]으로 다시 확정한 뒤 등록하세요". [복사]는 예전 원본의 설정을 그대로 옮겨 저장이 거절되고, 모든 조합이 `확정`이라 [시험 레시피 확정]은 값을 바꾸기 전에는 꺼져 있다.
  - 같은 원본이 내장·라이브러리에 없음(프로젝트에만 있는 시험기) → INVALID_INPUT("시험기를 먼저 라이브러리에 등록하세요").
- 참조 버전이 최신보다 오래됐는데 갱신하면 `notes`에 "지금 레시피는 v2에서 시작했습니다. v3에서 바뀐 값도 지금 값으로 바뀝니다"를 넣는다. 비교 표는 늘 **최신 버전** 대비다. 최신이 `template`이면 방법 시험기의 **전역 설정**으로 채워 비교한다: 프로젝트에서 바꾼 시험기 설정은 v1을 다시 불러와도 따라오지 않으므로 바뀐 값이고, 새 버전에 담긴다.
- 등록은 됐는데 방법의 `library_ref` 저장이 실패하면 버전은 그대로 두고 INVALID_STATE(detail `reason=ref_not_saved`)로 알린다. 다시 갱신하면 값이 같으므로 연결만 한다.
- 라이브러리에 쓰는 것은 `register`·`set_hidden`뿐이다. 프로젝트 저장은 지금 잠금 규칙을 따른다.

## 8. 화면 (2. 모델 › 3점굽힘·소형충격)

목업: 검토안 1번 그림. 새 탭은 없다. 화면 글은 쉬운 말로 쓴다.

**상태 줄**(`TestPanelFrame.library_bar`, 시험 레시피 줄 바로 아래, 방법 화면만): 글 한 줄 + [vN로 바꾸기](새 버전이 있을 때만) + [불러오기] + [라이브러리에 등록].

| 상태 | 글 |
| --- | --- |
| 방법 없음 | 라이브러리에서 표준 시험 레시피를 불러올 수 있습니다. |
| `none` | 라이브러리에 없는 시험 레시피 |
| `same` | 라이브러리 **comp_rear v2** |
| `changed` | 라이브러리 **comp_rear v2** · 바뀐 값 2개 (도구 설명에 바뀐 값) |
| `unknown` | 라이브러리 comp_rear v2에서 불러옴 (이 PC 라이브러리에 같은 버전 없음) |
| `unknown` + `error` | 라이브러리 comp_rear v2에서 불러옴 (이 PC 라이브러리를 읽지 못함: 사유) (주의 색) |
| `newer` | … · 새 버전 v3 있음 |

[라이브러리에 등록]은 등록 조건을 채우면 켜지고, 아니면 꺼지고 도구 설명에 사유. 저장 안 된 편집이 있으면 꺼진다("먼저 확정하세요"). 배경 작업 중에는 세 버튼 모두 꺼진다.

**불러오기 창** `RecipeLoadDialog`: 표(체크 · 시험 레시피 · 시험 · 방향 · 버전 콤보 · 구분[기본/내가 갱신함/등록] · 프로젝트에 있음), [숨기기]/[다시 보이기]와 "숨긴 레시피도 보기", 시험기 콤보(기본 레시피에만 씀, 기본값 = 시험기 탭에서 고른 시험기, `rig` 종류만), 적용 PKG 체크 목록(기본 전부), 치수 검사 표(레시피 × PKG → 맞음 / 사유), 시험기 설정이 다르면 그 레시피 줄 아래 고르기([새 시험기로 추가] 기본 / [지금 시험기 설정 바꾸기 — 조합 n개 재확정 필요]). [지금 시험기 설정 바꾸기]를 고르면 그 줄에 `shared`를 한 문장으로 보인다("시험 레시피 a, b의 시험기 설정도 함께 바뀝니다."). 시험기 콤보의 기본값은 화면 편집을 저장하기 전에 고른 시험기다(저장하면 시험기 탭이 지금 방법의 시험기로 돌아간다). `warnings`는 표 아래 안내에 보인다. 확인 버튼 [불러오기 (n)]. 닫힌 뒤 첫 레시피를 고르고 '케이스별 하중' 탭을 연다.

**등록 창** `RecipeRegisterDialog`: (•) `<id>` 갱신(v2 → v3, v2는 남음) — 여러 개면 콤보 / ( ) 새 레시피로 등록 [ID], 바뀐 값 표(값 · 최신 버전 · 지금), 메모 한 줄(선택), 안내(`notes`), [등록]. 참조가 있으면 갱신이 기본, 없으면 새 레시피가 기본. 바뀐 값이 없으면 [등록]은 "이 버전에 연결"이 된다. `CONFLICT`면 창을 닫지 않는다. 그 사이 새 버전이 생겼으면(detail `reason=newer_version`) 비교를 다시 계산해 보이고, 잠금 시간 초과면(`reason=lock_timeout`) "다른 창에서 라이브러리를 쓰는 중입니다. 잠시 뒤 다시 누르세요."만 보인다.

**바꾸기 확인 창** `RecipeUpdateDialog`: 바뀌는 값 표(값 · 지금 · 새 버전), 재확정이 필요한 조합 목록, 시험기 설정 고르기(있을 때, `shared` 문장도 같다), 안내(`warnings`), [vN로 바꾸기].

구현 규칙: 두 패널에 같은 코드를 두지 않는다. 동작은 `ui/pages/recipe_library_actions.py`의 `RecipeLibraryActions`(믹스인) 하나, 창은 `ui/pages/recipe_library_dialogs.py`(표·고르기·버튼 줄은 시편 라이브러리와 함께 쓰는 `library_dialogs.py`, 단계 40), 표시 이름·글은 Qt 없는 `ui/recipe_library_model.py`. 값 표시 이름은 `rig`는 `chit_model.FIELDS`, `bend`는 지금 지그 칸 이름을 다시 쓰고, 없는 경로는 경로 그대로 보인다. 삭제 기능은 없다(숨기기만).

도움말(PR 111)이 main에 들어가면 `features.yaml`(버튼 4개·창 3개)과 `changelog.yaml`에 더한다. 그 전이면 PR 본문에 적는다.

## 9. 필수 시험

- `tests/unit/test_recipe_library_store.py`: 기본 5개 목록, v1 → 갱신 v2(기본 리소스 불변), 버전 파일 불변·다음 번호, 끊긴 쓰기 복구(고아 버전·색인 누락), 색인 파일이 없을 때 폴더 훑기, Windows 예약어 거절, `base_rev` 불일치 CONFLICT, 두 저장소 객체 동시 등록(스레드)에서 버전이 겹치지 않음, 해시 변조, 손상 항목 격리, 숨기기, 사용자 ID 우선, 잠금 시간 초과.
- `tests/unit/test_recipe_library_diff.py`: `flatten`·`diff_values`(기본값 칸, 쌍 목록, 조건 키, 순서만 바뀜), `parse_ref`.
- `tests/integration/test_recipe_library.py`: 굽힘·CHIT 각각 불러오기 → 하중 케이스 → 확정 → 값 변경 → 재확정 → 등록 v2 → 다른 프로젝트에서 불러와 확정하면 **확정 해시가 같다**(같은 PKG 형상·같은 시험기 ID. CHIT 확정 해시에는 `rig_id`가 들어가므로 시험기 이름이 다르면 값만 같고 해시는 다르다), 확정 전 등록 거절, 같은 값 등록 = 새 버전 없음, 새 버전 알림·바꾸기·재확정 필요, 시험기 설정 판정과 `add`·`replace`, 시험기 원본이 바뀐 뒤의 불러오기(맞음 = 경고, 안 맞음 = 사유)·바꾸기 경고·등록 거절, `shared`, 읽지 못한 라이브러리와 없는 버전의 구분, 여러 개 불러오기에서 하나 실패 시 나머지 유지·시험기 설정 되돌림, 시험기 이름이 다른 같은 원본, 라이브러리 없는 PC(`unknown`), `migrate_to_library`가 `add_variant` 사본을 복사하지 않음, 케이스가 쓰는 조건을 지우는 바꾸기 거절.
- `tests/unit/test_rig_config_match.py`: `match_config` 5가지 판정과 `source_changed`, `add_variant`의 단계별 실패에서 쓰다 만 사본이 남지 않음.
- 기존 해시 불변: 방법 JSON에 `library_ref`가 없을 때 바이트가 그대로다. 골든·`test_hashing`·`test_combo_*` 그대로 통과.
- `tests/ui/test_recipe_library_ui.py`: 상태 줄 글 7가지, 등록 버튼 켜짐 조건, 불러오기(여러 개·버전·숨기기·치수 검사·시험기 고르기, 시험기 2개에서 탭 선택이 기본값, 저장 대기 중인 인터페이스 편집을 먼저 저장), 등록(갱신·새 레시피·CONFLICT 다시 계산·잠금 시간 초과·원본이 바뀐 뒤 사유대로 다시 확정), 바꾸기, 작업 중 잠금. 두 패널 모두.
- 가드: `test_layering`·`test_module_independence`(§4, 대역 시험기 ID가 한 곳에만 있음)·`test_ui_no_legacy_api`.

## 10. PR 2 — 에이전트 도구 (toolset 0.7.0)

도구 2개를 더한다(full 46 → 48, core 24 그대로). 파일 `agent/tools/recipe_library.py`(`RECIPE_LIBRARY_TOOLS`), 등록은 `toolset.py`. 판단은 모두 `App.recipe_library`가 하고 도구는 인자 확인과 결과 정리만 한다(§5의 규칙을 다시 만들지 않는다).

| 도구 | 등급 | core | 기대 해시 | 앱 함수 |
| --- | --- | --- | --- | --- |
| `recipe_library_list` | R0 | | — | `recipes`·`versions`·`packages`·`status`, `rigs.list` |
| `recipe_library_load` | R1 | | 필수 | `plan_load` → `load` |

**사람만 하는 일**: 등록·새 버전 바꾸기·숨기기, 그리고 다른 시험 레시피가 쓰는 시험기의 설정을 바꾸는 불러오기(`rig_choice="replace"`). 도구에 칸을 두지 않고, 설명에 "사람이 GUI에서"라고 적고 hint로 `request_human_action`을 준다. 이유: 등록은 모든 프로젝트에 보이는 표준을 바꾸고, 바꾸기·`replace`는 확정된 조합을 다시 확정하게 만든다. 시험 레시피 값을 읽고 고치는 도구는 테이프 T2에서 만든다.

**`recipe_library_list`** 입력 `kind`(선택, `combo_status`의 kind. 라이브러리가 지원하지 않는 종류 → INVALID_INPUT). data:
- `recipes[{kind, recipe_id, title, test, side, builtin, rev(최신), versions_n, rig_id, loaded(이 프로젝트에서 이 레시피를 쓰는 방법 ID), error}]` — 숨긴 레시피는 뺀다. 손상된 레시피는 `error`만 채우고 나머지 목록은 그대로 준다.
- `methods[{kind, method_id, recipe_id, rev, state(LibraryStatus.state), newer, latest_rev, error}]` — 라이브러리를 참조하는 방법만.
- `targets[{kind, package_ids, rig_ids}]` — 불러올 때 고를 수 있는 PKG와 시험기(시험기를 쓰지 않는 종류는 `rig_ids` 빈 목록).
- 글은 `clip_text`, 8 KB는 `fit_budget`(`recipes`·`methods`·`targets`). 쓰기 없음(색인도 고쳐 쓰지 않는다). 레시피가 아주 많으면 뒤쪽이 잘린다(`recipes_more`, `kind`로 좁힌다. 이어 보기 인자는 아직 없다).
- 시험기 목록을 읽지 못하면 그 `targets` 줄에만 `error`를 단다. 시험기를 쓰지 않는 종류의 목록·불러오기는 시험기를 읽지 않는다.
- `title`은 라이브러리에 제목 칸이 없어 레시피 ID와 같다. 숨긴 레시피도 ID를 알면 불러올 수 있다(숨기기는 목록 정리일 뿐이다).

**`recipe_library_load`** 입력 `kind`·`recipes[{recipe_id, rev(선택, 없으면 최신)}]`(1~8, 같은 레시피 두 번 → INVALID_INPUT)·`package_ids`(1~20, 없는 PKG → NOT_FOUND, 이 종류가 지원하지 않는 PKG → INVALID_INPUT)·`rig_id`(선택, 기본 레시피를 채울 시험기. 없으면 대역 시험기. 프로젝트에 없는 시험기 → NOT_FOUND)·`expected_manifest_hash`. 순서: `guard.write_project` 안에서 레시피마다 `plan_load` → `load`(둘 다 `rig_choice="add"`, 하나씩 — 앞 레시피의 저장이 실패해도 계획이 지금 상태와 같다). 저장되면 바로 감사 `created`에 방법(`method`)과 새로 생긴 시험기(`rig`)를 적는다. 레시피 하나에서 예기치 않은 예외가 나도 앞에서 저장한 결과를 잃지 않게 그 레시피만 `ok: false` 행으로 만든다. data:
- `results[{recipe_id, rev, method_id, ok, message(실패 사유), rig_id, rig_action(same|apply|add|null), checks[{package_id, errors, warnings}], warnings}]` — 레시피별 실패는 오류가 아니라 `ok: false` 행이다(`combo_confirm`과 같은 규칙). 기존 방법은 덮어쓰지 않고 ID가 겹치면 `_2`, `_3` …
- `rig_action`: `conflict` 판정은 새 시험기를 더하므로 `add`로 적고 `rig_id`는 새 시험기 ID다.
- 행에는 `applies_to`(실제로 적용한 PKG)·`rig_changes[{path, before, after}]`(`apply`로 바뀐 시험기 설정, 예전 값을 남긴다)·`errors_n`(치수 검사 오류가 있는 PKG 수, 줄인 것도 센다)도 넣는다. 줄인 수는 `checks_more`·`warnings_more`·`rig_changes_more`.
- `rig_id`는 저장된 시험기가 없는 레시피(목록의 `rig_id`가 null인 시험기 종류)에만 쓴다. 쓰지 않았으면 그 행의 `warnings`에 적는다.
- `added_rigs`, `hint`, `manifest_hash`, `project_root`.
- 하중은 정하지 않고 케이스도 만들지 않는다. 다음 단계는 `combo_confirm`(확정)이고, 하중 케이스가 없으면 사람이 GUI에서 만든다(`request_human_action`; 에이전트에는 케이스를 만드는 도구가 없다). 케이스가 있으면 하중은 `case_set`. hint는 `combo_confirm`·`request_human_action`.

서버 안내문(`mcp_server.instructions`)의 설정 흐름에 `recipe_library_list → recipe_library_load`를 `combo_status` 앞에 한 번 넣는다(한국어 한 줄·영어 한 줄). 영어 줄의 순서도 한국어와 같다(불러오기 → 확정).

**서비스 보완**(화면에도 적용): 읽을 수 없는 방법 파일이 있으면 그 방법이 어떤 시험기를 쓰는지 모르므로 모든 시험기를 쓰는 것으로 보고 `conflict`로 판정한다(조용히 `apply`하지 않는다). 라이브러리 폴더 오류 글에는 절대 경로를 넣지 않는다(오류 종류와 라이브러리 안 상대 경로만). 읽기 함수 `kinds`·`uses_rigs`·`rig_ids`·`method_rig_id`·`method_statuses`와 `LoadPlan.rig_id_used`(고른 `rig_id`로 채웠는가)·`LoadResult.added_rig`(새로 더한 시험기 ID)를 더한다. 읽을 수 없는 방법은 `shared`·`affected`에 넣지 않고 `warnings`로 알린다. 방법 목록에는 있는데 파일이 없는 것도 읽을 수 없는 것으로 센다.

**시험**: `tests/integration/test_agent_tools_recipe_library.py` — 기본 5개 목록과 `targets`, 사용자 v2 등록 뒤 `methods[].newer`, 숨긴 것 제외, 손상 항목 격리, 지원하지 않는 kind; 불러오기 → `combo_confirm`까지 이어짐(굽힘·소형충격), 여러 개 중 하나 실패, 시험기 설정이 다를 때 `add`(원래 시험기와 확정 조합 그대로), 해시 틀림 → CONFLICT, `read_only` → POLICY_DENIED, 없는 PKG·시험기, 감사 `created`, 저장 뒤 예외가 나도 앞 결과가 남음, 읽을 수 없는 방법이 있을 때 `add`, `rig_changes`, 쓰지 않은 `rig_id` 경고, 깨진 시험기가 있어도 굽힘은 됨, 오류 글에 절대 경로 없음, 목록 호출이 파일을 하나도 바꾸지 않음. `test_agent_compat`·`schema_*`·`mcp`·`workspace`·`r0`·`e2e_a2`의 개수·버전 갱신, 호환 스냅샷 재생성(기존 46개 항목은 그대로).
