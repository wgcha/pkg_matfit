# 단계 18 D3 — v1→v2 한 번 변환·schema 2·옛 시험 레시피 API 삭제 계약 (D3a·D3b)

배경: D1·D2(`stage18-recipe-combos.md`)가 방법·조합 백엔드를 넣었고, E(PR 89, `stage18e-recipe-split-ui.md`)가 화면을 방법·조합 기준으로 바꿨다. 이 계약은 `stage18-recipe-combos.md` §4 요약의 상세판이고, **E와 같은 배포**로 낸다(PR 89 + D3를 함께 병합).
사용자 결정(12-14·12-15, 다시 열지 않음):
- 예전 프로젝트는 **복사본으로 한 번 변환**하고 원본 폴더는 읽기만 한다. 변환 뒤 사용자가 다시 확정한다. 해시 같음은 보장하지 않는다.
- 보장: 덱 바이트 같음(템플릿 3종·작은 R 굽힘·CHIT 전/후면), 데이터 수·값 같음, 원본 트리 불변(sha·mtime).
- v1 읽기 코드는 `application/migrate_v1.py`에만 둔다. 새 코드는 legacy_setup_hash 호환과 "옛 레시피 = 1-PKG 조합" 읽기 경로를 두지 않는다.
- 매핑: 케이스 연결 칸은 비우고 condition_id, 옛 레시피는 `legacy_v1/`(읽기 전용) + `legacy_v1/migration.json`, runs는 복사(같은 볼륨이면 하드링크, sqlite는 복사), 조합은 모두 "재확정 필요"(사유 "v1 변환 — 다시 확정"), CHIT 초안은 PKG를 떼고 applies_to = [원래 PKG]·마찰 값 그대로, 굽힘은 케이스 조건 → 방법 조건(케이스마다 지그가 다르면 조건마다 보존), 연결 안 된 v1 굽힘 케이스는 방법 `bend3pt_v1`/`bend4pt_v1`.
- schema 1을 열면 MIGRATION_REQUIRED("v1 프로젝트 — v2 복사본으로 변환해야 엽니다"). `plan_v1(src, dest=None) -> MigrationPlan`(쓰기 없음), `convert_v1(src, copier, dest=None)`: 형제 tmp 폴더에서 변환 → v2 load 검사 → rename. 대상이 있으면 INVALID_STATE(제안 `<폴더>_v2_2`).
- 장력 시험은 이번 범위 밖이다. 공통 TestKind 틀은 동작해야 하지만 장력 기능은 더하지 않는다.
경로는 `src/ap_pkg_matfit/` 기준이고, 기준 커밋은 feat/recipe-split-ui 3761424(main a7ea441 + E)다.

## 0. 원칙
- **원본 아래에는 아무것도 쓰지 않는다.** 원본 sqlite도 sqlite로 열지 않는다(WAL이 `-shm`을 만들고 BEGIN IMMEDIATE가 쓰기 때문). 원본에서는 바이트를 읽기만 한다. 복사기는 쓰기 경로마다 "resolve(dst)가 resolve(src) 아래가 아님"을 확인한다(어기면 INTERNAL).
- 열기 게이트는 `build_app` 첫 줄에 있다. `build_app`은 `.runtime/runs.sqlite3`을 만들고 `rigs.migrate_to_library()`로 전역 라이브러리에 쓰므로, 게이트가 그보다 먼저 막아야 한다.
- 레이어(README §1): application은 infrastructure·sqlite3를 import하지 않는다. 파일 복사·하드링크·sqlite·임시 폴더는 새 포트 `TreeCopier`(application/ports.py)로만 하고, 구현은 `infrastructure/files/tree_copier.py`다. ui는 bootstrap을 `ui/__main__.py`에서만 import한다.
- 변환은 결정적이다. 같은 원본을 두 번 변환하면 project.json·method.json·index.json·migration.json 바이트가 같다(시각·절대 경로를 넣지 않음).
- 변환이 끝난 v2 프로젝트를 읽는 코드는 `legacy_v1/migration.json`만 본다. 읽기는 `application/legacy_record.py`가 맡는다. v1 확정본·초안 파일을 v2 코드가 해석하지 않는다.

## 1. schema 2
### 1.1 project.json 차이(구조는 같고 값만 다름)
| 칸 | v1 | v2 |
|---|---|---|
| `schema_version` | 1 | 2 |
| `cases[].bend_recipe_id/hash`, `test_recipe_id/hash` | v1 레시피 ID@해시 | 조합 ID `m--p`@해시. 변환 직후에는 비어 있고, 확정하면 자동 연결된다 |
| `cases[].condition_id` | 없음(E로 만든 케이스만 있음) | 굽힘 `m:key`, CHIT `m`. 시험 레시피가 없는 종류의 케이스와 조건을 못 정한 CHIT 케이스는 없음 |
| 그 밖(packages·specimens·baseline·search_bounds·default_profile·enabled_tests·bounds_auto·search_limits·material_cards) | — | 같음 |
- `ProjectManifest` 필드는 바뀌지 않는다. schema 2라도 모든 케이스에 condition_id가 있을 필요는 없다.

### 1.2 디스크 불변식(v2, D3b부터 코드가 지킨다)
- `bend_recipes/`와 `test_recipes/` 아래 폴더는 두 가지뿐이다.
  - 방법 폴더: `<m>/method.json`.
  - 조합 폴더: `<m>--<p>/{confirmed.json, <h12>/…}`. 스냅샷마다 method_id가 있다.
- `draft.json`은 없다. index.json은 `{"recipes": [조합 ID], "methods": [방법 ID]}`다.
- `legacy_v1/`은 변환 복사본에만 있다. 앱은 이 폴더를 읽기만 하고, 쓰거나 지우지 않는다(가드 §5.4).
- 확정본 로더(D3b):
  - `bend_recipes.load_bend_recipe`와 `rig_recipes.load_recipe`는 method_id가 비면 INVALID_STATE "조합 확정본이 아니다(v1 확정본): <경로>"를 낸다.
  - method_id가 있는데 combo_id가 맞지 않으면 지금처럼 HASH_MISMATCH다.
  - RunPlan 안 스냅샷 decode(`runs/<id>/snapshot/plan.json`)는 바꾸지 않는다. v1 실행을 보는 데 쓴다.

### 1.3 열기·저장
| project.json | `ProjectService.load` | `build_app` | GUI | CLI |
|---|---|---|---|---|
| 없음 | NOT_FOUND(지금) | 진행(새 폴더·`project init`) | 지금대로 | 지금대로 |
| 깨진 JSON | INVALID_INPUT(지금) | 같은 오류 | 오류 창 | exit 3 |
| `schema_version` 1 | **MIGRATION_REQUIRED** "v1 프로젝트 — v2 복사본으로 변환해야 엽니다" | 첫 줄에서 같은 오류(`.runtime`·라이브러리를 건드리지 않음) | 변환 창(§6) | exit 5 + 안내 줄 `matfit project convert-v1 --project <폴더>` |
| 2 | 정상 | 정상 | 정상 | 정상 |
| 그 밖 | INVALID_INPUT "알 수 없는 프로젝트 스키마: N(이 버전은 2까지 읽음)" | 같은 오류 | 오류 창, 아무것도 열지 않음 | exit 3 |
- `ErrorCode.MIGRATION_REQUIRED`를 새로 둔다(domain/errors.py, 재시도 아님). `cli.EXIT_CODES`에 5로 넣고, README §5 오류 표에 한 줄을 더한다.
- `project_service.PROJECT_SCHEMA = 2`.
  - `init_project`와 템플릿은 2를 쓴다.
  - `save(m)`은 `m.schema_version != PROJECT_SCHEMA`면 INVALID_STATE다(코드 버그 방지).
  - load는 schema를 decode보다 먼저 본다.
- `migrate_v1.read_schema(files) -> int | None`: project.json의 `schema_version`만 읽는다. 파일이 없으면 None, 정수가 아니면 INVALID_INPUT이다.
- `bootstrap.project_schema(root: Path) -> int | None`가 이것을 `LocalProjectFiles(root)`로 감싼다(폴더를 만들지 않음). `build_app` 첫 줄은 `_ensure_openable(root)`다.
- worker(`worker.py`)도 build_app을 거치므로 v1 폴더에서는 exit 5로 끝난다.

### 1.4 템플릿·새 프로젝트(project_templates.py)
- **굽힘**: 굽힘 케이스가 있는 템플릿(standard_2stage, bending_3point)은 방법 `bend_std`를 저장한다.
  - `BendMethod("bend_std", "bending.3point@1", "jig.3pt.std@1", (), <레시피 yaml project_inputs.mesh>, (front, rear), applies_to=(템플릿 PKG,))`.
  - 케이스는 `condition_id = "bend_std:front|rear"`이고, 그 밖 칸은 v1 템플릿과 같다.
  - 확정하지 않는다. v1 템플릿도 굽힘을 확정하지 않았고, 연결 안 된 굽힘은 컴파일 경고만 내고 실행된다.
- **CHIT**(standard_2stage, chit_impact):
  - 방법 `chit_rear_comp`(rear·compression, applies_to `("pkg_pop",)`)를 저장한다.
  - 그다음 `links.confirm_combos("rig", "chit_rear_comp", ["pkg_pop"])`를 부른다.
  - 상수는 `CHIT_METHOD_ID = "chit_rear_comp"`, `CHIT_COMBO_ID = "chit_rear_comp--pkg_pop"`다. `CHIT_RECIPE_ID`는 지운다.
- `create_project(service, template_id, project_id, name, *, profile, links: RecipeLinkService | None = None)`.
  - 굽힘·CHIT 템플릿은 links가 필요하다. 없으면 지금 문구 형식으로 INVALID_STATE "… 템플릿에는 RecipeLinkService가 필요하다"를 낸다.
  - env_page, cli, tools는 `app.recipe_links`를 넘긴다.
- `add_chit_examples(service, links)`:
  - 케이스마다 `links.case_for_condition("rig", CHIT_METHOD_ID, cid, specimen_for("pkg_pop"))`로 시작한다.
  - 하중은 지금 값이다: 2500·3200 mm/s, 5.6e-6 t, 2.6e-4 s.
  - 이어서 `add_case`, `autolink_new_case`를 부른다. `link_rig_recipe`는 쓰지 않는다.
- **바이트 기대**:
  - 골든 `tests/fixtures/v2_template_bytes.json`(환경 무관 JSON만)에 sha를 둔다.
    - `init`: project.json.
    - 템플릿마다: project.json, `bend_recipes/index.json`, `bend_recipes/bend_std/method.json`, `test_recipes/index.json`, `test_recipes/chit_rear_comp/method.json`.
  - load → save 하면 같은 바이트다.
  - CHIT 조합 해시 = v1 템플릿 `chit_rear_comp` 해시(환경 무관, §7.3).
- **레거시 골든**: `tests/fixtures/legacy_bend_decks.json`은 고치지 않는다.
  - `test_legacy_template_project_json_unchanged`는 비교 전에 `v1_view(raw)`를 거친다(schema_version → 1, cases의 condition_id 삭제).
  - 이것으로 v2 템플릿이 v1과 schema·condition_id만 다르다는 것을 증명한다.
- 템플릿 덱 = v1 템플릿 덱(§7.3 행렬의 "새 템플릿" 열).

## 2. API
### 2.1 application/migrate_v1.py(새, v1을 읽는 유일한 모듈)
```python
def read_schema(files: ProjectFiles) -> int | None
def plan_v1(src: str, dest: str | None = None, *, env: MigrationEnv) -> MigrationPlan        # 쓰기 없음
def convert_v1(src: str, copier: TreeCopier, dest: str | None = None, *, env: MigrationEnv,
               hardlink: bool = True, progress: Callable[[MigrationProgress], None] | None = None,
               cancel: Callable[[], bool] | None = None) -> MigrationResult
def default_dest(src: str) -> str                      # 형제 "<이름>_v2"
def suggest_dest(dest: str, exists: Callable[[str], bool]) -> str   # "<dest 이름>_2", "_3"…(exists는 Windows에서 대소문자 무시)
def check_dest_name(name: str) -> None                 # INVALID_INPUT: 빈 이름·<>:"/\|?*·끝 점/공백·CON/PRN/AUX/NUL/COM1-9/LPT1-9
def v1_method_id(raw: str, taken: set[str], pkgs: Sequence[str]) -> tuple[str, str | None]   # (새 ID, 바꾸기 전 ID)
def condition_keys(orientations: Sequence[str]) -> list[str]   # front, rear, front_2, rear_2 …
```
- `MigrationEnv`(Protocol, bootstrap이 만든다):
  - `copier: TreeCopier`.
  - `registry(root) -> Registry`: TEST_KINDS 등록 포함. bootstrap `_register_test` 경로를 따른다.
  - `catalog(root) -> ProfileCatalog`: 메쉬를 읽기만 한다.
  - `check(root) -> V2Check`: v2 load 검사용 서비스 묶음 `projects, links, bend, rig`이다. SqliteRunStore를 만들지 않고, `ensure_builtin`·`migrate_to_library`를 부르지 않는다. 라이브러리는 읽기만 한다.
- bootstrap에는 `build_v1_migration(library_root=None) -> V1Migration`을 둔다.
  - `.plan(src, dest=None)`과 `.convert(src, dest=None, *, hardlink, progress, cancel)`를 가진다. 화면·CLI는 이것만 부른다.
  - D3a 동안은 `BendRecipeService(…, runs=None)`이다. D3b에서 runs 인자를 지운다.

### 2.2 DTO(frozen dataclass, 경로는 str이라 `to_jsonable` 통과, 목록은 정렬된 tuple)
```python
@dataclass(frozen=True, slots=True)
class MethodPlan:
    kind: Literal["bend", "rig"]
    method_id: str
    source: Literal["bend_recipe", "bend_unlinked", "rig_draft", "rig_snapshot", "s9_merge", "kept"]
    test_id: str
    conditions: tuple[str, ...]           # 굽힘 조건 키(CHIT은 ())
    applies_to: tuple[str, ...]
    cases: tuple[str, ...]
    v1_ref: str | None                    # "R@h12"(v1에서 확정·연결했던 것), 없으면 None
    renamed_from: str | None
    notes: tuple[str, ...]                # "조건마다 지그 다름", "메쉬 설정을 찾지 못해 기본" …

@dataclass(frozen=True, slots=True)
class CaseMapping:
    case_id: str
    condition_id: str | None              # None = 조건 못 정함(목록에 남김)
    old_link: str | None                  # "R@h12"
    note: str

@dataclass(frozen=True, slots=True)
class MigrationPlan:
    src: str; dest: str; dest_exists: bool; suggestion: str | None; schema: int | None
    counts: tuple[tuple[str, int], ...]   # packages·specimens·cases(종류별)·datasets·material_cards·runs·files
    methods: tuple[MethodPlan, ...]; cases: tuple[CaseMapping, ...]
    legacy: tuple[str, ...]               # legacy_v1/로 옮길 폴더(상대 경로)
    unfinished_runs: tuple[str, ...]      # 복사본에서 취소할 실행
    files: int; bytes_total: int; bytes_linkable: int; free_bytes: int; same_volume: bool
    longest_path: int                     # 복사본에서 가장 긴 절대 경로 길이(legacy_v1 추가분 포함)
    blockers: tuple[str, ...]; warnings: tuple[str, ...]
    @property
    def ok(self) -> bool: return not self.blockers and not self.dest_exists

@dataclass(frozen=True, slots=True)
class MigrationProgress:
    phase: Literal["scan", "copy", "convert", "verify", "finish"]
    done: int; total: int; bytes_done: int; bytes_total: int

@dataclass(frozen=True, slots=True)
class MigrationResult:
    dest: str
    linked_files: int; copied_files: int
    combos_to_reconfirm: tuple[str, ...]  # 조합 ID 전부(정렬; 굽힘·CHIT에 같은 ID가 있으면 종류마다 한 번씩)
    unassigned_cases: tuple[str, ...]
    renamed_methods: tuple[tuple[str, str], ...]   # (옛 ID, 새 ID)
    cancelled_runs: tuple[str, ...]
    warnings: tuple[str, ...]
```

### 2.3 포트 `TreeCopier`(application/ports.py) — 구현 `infrastructure/files/tree_copier.py`
```python
class TreeCopier(Protocol):
    def scan(self, root: str) -> TreeScan                    # 파일(rel, size, mtime_ns, readonly, nlink)·폴더·링크/정션 목록
    def files(self, root: str, *, read_only: bool) -> ProjectFiles   # read_only면 모든 쓰기가 INTERNAL "원본 쓰기 금지"
    def probe_runtime(self, root: str) -> RuntimeProbe       # 바이트 사본(시스템 임시 폴더)으로만 연다: live_workers, unfinished_runs
    def make_tmp(self, parent: str, name: str) -> str        # "<name>.tmp-<6hex>" + 표지 파일 .matfit-migrating(pid·host)
    def stale_tmps(self, parent: str, name: str) -> tuple[StaleTmp, ...]   # 같은 이름의 남은 tmp, pid가 살아 있는지
    def copy_file(self, src: str, dst: str, *, link: bool) -> Literal["linked", "copied"]
    def copy_sqlite(self, src_db: str, dst_db: str) -> None  # db + -wal 바이트, 앞뒤 sha 같을 때까지 3회, integrity_check
    def cancel_runs(self, dst_db: str, run_ids: Sequence[str], detail: str) -> tuple[str, ...]
    def move(self, src: str, dst: str) -> None               # tmp 안에서만, rename_dir과 같은 재시도(§3.5)
    def rename_dir(self, src: str, dst: str) -> None         # 재시도·백오프(§3.5)
    def remove_tree(self, root: str) -> None                 # 읽기 전용 풀고 재시도
    def free_bytes(self, path: str) -> int
    def same_volume(self, a: str, b: str) -> bool
    def file_sha(self, path: str) -> str                     # v2 검사의 sha 비교(긴 경로·잠김 재시도, 읽지 못하면 예외)
```
- `cancel_runs`는 새 `SqliteRunStore.cancel_for_migration(run_id, detail)`를 부른다. 이 메서드는 종료 상태가 아닌 모든 상태를 CANCELLED로 바꾸고 RUN_CANCELLED 이벤트를 남긴다. detail = "v1 변환: 복사본에서 취소(원본은 그대로)". 지금의 `request_cancel`은 RUNNING을 끝내지 못해서 따로 둔다.

### 2.4 application/legacy_record.py(새, v2 쪽에서 변환 기록을 읽는 유일한 모듈)
- 상수는 `LEGACY_DIR = "legacy_v1"`, `MIGRATION_FILE = "legacy_v1/migration.json"`이다.
- `MigrationRecord(source_name, combos: Mapping[str, str | None], runs_v1: frozenset[str], methods, cases, warnings)`.
  - combos는 조합 ID → 예전 확정 "R@h12" 또는 None이다.
  - 굽힘·CHIT 방법 ID가 같아 두 종류에 같은 조합 ID가 있으면 그 ID는 `combos_by_kind`(종류 → 조합 ID → R@h12)에 있다. 조회는 `combo_ref(kind, combo_id) -> (있음, R@h12)`로 종류마다 따로 한다.
- `read_migration(files) -> MigrationRecord | None`. 파일이 없으면 None, 깨졌으면 경고 로그를 남기고 None이다.
- 쓰는 곳은 세 곳이다:
  - 조합 상태(§4.7).
  - RunService의 v1 실행 막기(§4.8).
  - 화면의 결과·안내 글.
- 서비스는 처음 읽을 때 한 번 캐시한다. 기록은 변환 뒤 바뀌지 않는다.

## 3. 변환 알고리즘
### 3.1 단계(convert_v1)
1. **계획**(=`plan_v1`, 읽기 전용).
   - `read_schema(src)`: 1이 아니면 INVALID_STATE "이미 v2 프로젝트" 또는 INVALID_INPUT "알 수 없는 스키마"다.
   - 원본은 `copier.files(src, read_only=True)`로 읽는다.
   - 대상 = `dest or default_dest(src)`. 대상이 있으면 `suggest_dest`다.
   - **막는 것(blockers)**:
     - 대상이 원본 안에 있음.
     - 원본에 심볼릭 링크·정션이 있음(경로 목록을 보이고 "실제 폴더로 바꾼 뒤 다시").
     - 살아 있는 worker가 있음(`probe_runtime`: heartbeat 15 s 안 + pid 살아 있음 → "원본 프로젝트의 작업자가 돌고 있음 — 이전 버전을 닫고 다시").
     - 같은 이름의 tmp가 살아 있는 pid의 것임("다른 변환이 진행 중").
     - 남은 공간 < 필요(아래 식).
     - PKG ID가 61자를 넘어 어떤 조합도 못 만드는 케이스는 막지 않는다. 경고하고 미배정으로 둔다.
   - 필요 공간 = `bytes_total − (같은 볼륨이고 hardlink면 bytes_linkable)` × 1.05 + 64 MiB.
2. **tmp 만들기**:
   - 죽은 pid의 남은 tmp(같은 host)는 지우고 경고를 남긴다.
   - 그다음 `make_tmp(dest 부모, dest 이름)`.
   - 대상과 tmp는 같은 부모에 있어야 rename이 원자적이다.
3. **복사**(§3.2 정책, 진행·취소). 시작 전 원본 scan 결과 `(rel, size, mtime_ns)`를 기억한다.
4. **변환**(tmp 안에서만). 매핑은 tmp 사본에서 다시 계산한다. 순수 함수라 원본이 그대로면 계획과 같다.
   1. `legacy_v1/project.v1.json` ← 원본 project.json 바이트.
   2. v1 레시피 폴더와 원래 index.json을 `legacy_v1/{bend_recipes,test_recipes}/`로 **먼저 옮긴다**. 같은 이름의 방법 폴더나 S9 파생 `R--p`와 겹치지 않게 하려는 순서다.
   3. 방법(method.json)과 index.json을 쓴다. 방법 저장은 `save_method` 규칙을 거치지 않고 codec으로 직접 쓴다(조합 확정·sync_cases 없음).
   4. project.json을 다시 쓴다. schema 2, 케이스 연결 칸은 None, condition_id를 채운다. 조건에서 만든 값은 `case_from_condition`의 정규화 값이다.
   5. 실행 sqlite에서 끝나지 않은 실행을 `cancel_runs`로 취소한다.
   6. `legacy_v1/migration.json`을 쓴다(§4.9).
5. **v2 검사**(`env.check(tmp)`). 실패하면 INTERNAL(사유 목록)과 정리다.
   - load가 schema 2로 통과하고, 모든 method.json이 decode되며, `method_issues`에 오류가 없다.
   - 모든 조합 ID가 규칙을 통과한다.
   - `legacy_v1` 밖에 draft.json이나 method_id 없는 확정본이 없다.
   - 굽힘 케이스마다 `case_from_condition(m, key, 새 케이스) == 새 케이스`이고, `setup_hash(옛 케이스) == setup_hash(새 케이스)`다.
   - CHIT 케이스마다 orientation이 방법 chit 방향과 같다.
   - `combo_table(kind)`가 migration의 조합 전부를 "재확정 필요"로 보인다.
   - 수가 같다: PKG·시편·케이스·데이터셋·재료카드·실행. 케이스의 연결·condition_id 밖 칸은 값이 같다(−0.0 = 0.0).
   - 복사한 파일은 크기가 같다. 16 MiB 이하 파일은 sha까지 같다. 하드링크는 같은 inode라 건너뛴다.
6. **원본 불변 재확인**: 원본을 다시 scan해 3단계 기억과 다르면 INVALID_STATE "변환 중 원본이 바뀌었다(다른 프로그램이 쓰는 중) — 닫고 다시"이고 정리한다.
7. **rename** tmp → 대상(§3.5 재시도). 그사이 대상이 생겼으면 INVALID_STATE "대상 폴더가 이미 있다: X — 제안 X_2"(detail `suggestion`)이고 정리한다. 표지 파일은 rename 직전에 지운다.
8. `MigrationResult`를 돌려준다.

### 3.2 복사 정책
| 대상 | 방법 |
|---|---|
| `runs/**` 일반 파일 | `hardlink=True`이고 같은 볼륨이면 하드링크, 아니면 복사 |
| `runs/**/*.jsonl`, `*.log`, 끝나지 않은 실행의 `runs/<id>/**`, 읽기 전용 속성 파일 | 항상 복사(제자리 덧붙이기·속성 공유를 피함) |
| `.runtime/runs.sqlite3`(+`-wal`) | `copy_sqlite`(§3.3). `-shm`은 건너뜀 |
| `.runtime/worker.sqlite3`, `worker.log` | 버림(새 프로그램이 새로 만듦) |
| `.tmp-*`(원자적 쓰기 남은 것), `__pycache__/` | 버림 |
| 그 밖 모든 파일(모르는 파일 포함) | 복사(`copy2`: mtime·속성 유지) |
- 링크가 안 되면(`OSError`: EXDEV·EPERM·ENOTSUP·EMLINK, winerror 17·1·50·1142) 그 파일은 복사한다. 지원하지 않는 종류(17·1·50·EXDEV·ENOTSUP)면 그 뒤로 링크를 그만 시도하고 경고 한 번을 남긴다.
- **하드링크 쓰기 보호**: `LocalProjectFiles.write_bytes_atomic`은 tmp + os.replace라 안전하다. 제자리 쓰기인 `append_line`은 대상 `st_nlink > 1`이면 먼저 사본으로 바꾼다(같은 폴더 tmp에 복사 → os.replace). 그 밖의 제자리 쓰기가 runs/ 아래에 없음을 가드 테스트로 확인한다(§5.4).
- 큰 파일은 8 MiB 단위로 읽고 쓴다. 단위마다 취소를 확인한다.

### 3.3 sqlite(`.runtime/runs.sqlite3`)
- 원본은 바이트로만 읽는다. db와 `-wal`을 읽고, 앞뒤 sha가 같을 때까지 최대 3회(0.5 s 간격)다. 계속 바뀌면 INVALID_STATE "원본 실행 기록을 다른 프로그램이 쓰는 중 — 이전 버전을 닫고 다시"다.
- 사본에서는 `wal_checkpoint(TRUNCATE)` → `integrity_check`를 한다. ok가 아니면 INVALID_STATE "실행 기록 사본이 깨졌다"다.
- 끝나지 않은 실행(queued·interrupted·awaiting_lock·running(리스 만료))은 사본에서만 `cancel_runs`로 취소한다. 살아 있는 worker는 1단계에서 이미 막았다.
- 계획 단계의 실행 목록(`probe_runtime`)도 시스템 임시 폴더의 바이트 사본을 열어 읽고 지운다.

### 3.4 원자성·정리
- 모든 실패(예외·취소)는 `remove_tree(tmp)`로 정리한다. `onerror`가 읽기 전용을 풀고 0.1·0.2·0.4 s로 재시도한다.
  - 정리에 실패하면 오류 message 끝에 "임시 폴더를 지우지 못했다: <tmp> — 직접 지우세요"를 붙이고 detail `tmp`를 남긴다.
  - 다음 변환은 죽은 pid의 tmp를 지운다(3.1-2).
- rename이 끝나기 전에는 대상 이름이 보이지 않는다. 원본은 어느 경우에도 그대로다.
- 취소는 rename 시작 전까지만 받는다. 취소하면 CANCELLED "변환을 취소했다(원본은 그대로)"이고 정리한다.

### 3.5 Windows
- **긴 경로**: 복사기는 모든 OS 호출에 `\\?\`(UNC는 `\\?\UNC\`)를 붙인다(`_long(path)`, 순수 함수).
  - legacy_v1이 경로를 최대 10자 늘린다.
  - `longest_path > 240`이면 경고 "경로가 길어 다른 프로그램(탐색기·LS-DYNA)이 못 열 수 있음 — 짧은 위치를 고르세요". 막지는 않는다.
- **하드링크**: NTFS 같은 볼륨에서만 된다. FAT/exFAT·일부 네트워크 공유는 winerror 1/50이고 복사로 대체한다. 파일당 1023개 한도는 1142이고 그 파일만 복사한다.
  - 읽기 전용 속성은 하드링크가 원본과 공유하므로 그런 파일은 링크하지 않는다.
- **잠긴 파일**: 읽다 winerror 32(공유 위반)·33이면 0.2·0.5·1 s로 재시도한다. 그래도 안 되면 INVALID_STATE "다른 프로그램이 파일을 열고 있어 읽지 못함: <rel>"이고 정리한다.
  - sqlite는 다른 프로세스가 열어도 읽기 공유를 허락하므로 §3.3 규칙으로 처리한다.
- **rename**: 백신·검색 색인이 새 파일을 잡으면 winerror 5/32다. 0.1 s부터 2배씩 늘리며 합계 15 s까지 재시도한다. 실패하면 INVALID_STATE "복사본 폴더 이름을 바꾸지 못함(백신·탐색기가 잡고 있을 수 있음)"이고 정리한다.
  - tmp 안 `move`(v1 항목 → legacy_v1/)도 같은 재시도다. 실패하면 INVALID_STATE "복사본 안 항목을 옮기지 못함(백신·탐색기가 잡고 있을 수 있음): <상대 경로>"이고 정리한다.
- **대소문자**: 대상 존재 확인과 제안은 Windows에서 대소문자를 무시한다(`suggest_dest`의 exists가 맡음). 대상 이름은 `check_dest_name`으로 검사한다.
- 클라우드 자리표시자(OneDrive 등)는 읽을 때 내려받는다. 위험 §9에만 둔다.

### 3.6 진행·취소
- `progress`는 단계가 바뀔 때와 0.1 s마다 최대 한 번 부른다.
- 단계와 화면 글:
  - scan = "원본 검사".
  - copy = "복사 n/N 파일 · a/b GB".
  - convert = "변환".
  - verify = "v2 검사".
  - finish = "마무리". 이 단계에서는 취소 버튼을 끈다.
- `cancel()`은 파일 사이, 8 MiB 단위, 단계 사이마다 본다.

## 4. v1→v2 매핑
### 4.1 전체 표
| v1 산출물 | 위치 | v2 처리 |
|---|---|---|
| 프로젝트 정의 | `project.json` | **다시 씀**(§1.1). 원본 바이트 → `legacy_v1/project.v1.json` |
| PKG(적층·블록·가져온 .k) | project.json `packages`, `inputs/packages/<p>/{package.k, mesh.npz, model.json}` | 복사(값 그대로) |
| 시편 | project.json `specimens` | 그대로 |
| 케이스 | project.json `cases` | 연결 칸 → None, condition_id 채움(§4.2·4.3). 순서·그 밖 칸 그대로 |
| 시험 데이터 | `inputs/raw`, `inputs/normalized`, `scatter/` | 복사 |
| 재료카드 | project.json `material_cards`, `inputs/material_cards/<id>/{card.k, card.json}`, `library/materials`, `library/matnexus_cache` | 복사 |
| 탐색 범위·기준값·프로필 | project.json, `config/profiles/{execution,preauthorization}`, `config/project_defaults.json` | 그대로·복사 |
| 시험기·지그 참조 | `inputs/fixtures`, `inputs/rig_refs` | 복사. 복사본을 처음 열 때 `migrate_to_library`가 전역 라이브러리로 복사만 한다(지금 규칙) |
| 굽힘 v1 확정본 | `bend_recipes/<R>/{confirmed.json, <h12>/recipe.json}` | `legacy_v1/bend_recipes/<R>/`로 이동. 방법 `bend_recipes/<M>/method.json`을 새로 만든다(§4.2) |
| CHIT v1 초안 | `test_recipes/<R>/draft.json` | `legacy_v1/test_recipes/<R>/`로 이동. 방법 `<M>`의 근거(§4.3) |
| CHIT v1 확정본 | `test_recipes/<R>/{confirmed.json, <h12>/{recipe.json, rig_fixed.k, rig_fixed.json, model.k, mesh_summary.json}}` | `legacy_v1/test_recipes/<R>/`로 이동. 조합 확정본은 만들지 않는다(재확정) |
| S9 파생본 | `test_recipes/<R'>/`(note "S9 파생: base@h → pkg") | `legacy_v1/`로 이동. 기준 방법 applies_to에 PKG를 더한다(§4.4) |
| index.json(v1) | `bend_recipes/index.json`, `test_recipes/index.json` | `legacy_v1/…/index.json`으로 이동, v2 index를 새로 씀 |
| E로 만든 방법·조합(혼합) | `<m>/method.json`, `<m>--<p>/`(method_id 있음) | 그대로 둠(§4.6) |
| 실행 레시피·단계 계획 | `recipes/*.yaml`(레시피 schema_version 1, 프로젝트 schema와 별개) | 복사(케이스 ID가 그대로라 단계 참조도 그대로) |
| 실행 | `runs/<id>/{snapshot/plan.json, jobs, locks, publish/{manifest.json, material.k, approved_material.json, reviews, history}, verify}` | 하드링크·복사(§3.2). 보기 전용(§4.8) |
| 실행 기록 db | `.runtime/runs.sqlite3` | 사본 + 끝나지 않은 실행 취소(§3.3) |
| 작업자 기록 | `.runtime/worker.sqlite3`, `worker.log` | 버림 |
| 가상 검증 | `verify/study.json`, `runs/<id>/verify/` | 복사. 조합을 다시 확정하기 전에는 VerifyService가 칸을 제외한다(no_link), 확정하면 들어간다 |
| 설계 스터디(S9) | `design_studies/<study>/…` | 복사. 변형 PKG의 조합은 재확정 필요 |
| 원자적 쓰기 남은 것·캐시 | `.tmp-*`, `__pycache__` | 버림 |
| 모르는 파일 | 어디든 | 복사 |

### 4.2 굽힘
- **묶기**: 연결된 케이스(`bend_recipe_id = R`)를 (R, test_id)로 묶는다. 방법 1개 = v1 레시피 1개이고 같은 사양끼리 합치지 않는다(열린 질문 3).
  - 방법 값은 스냅샷이 아니라 **케이스**에서 만든다. 덱은 케이스 → setup이기 때문이다.
  - 기준 케이스 = manifest 순서의 첫 케이스.
  - test_id가 둘 이상이면 두 번째부터 `<R>_4pt`/`<R>_3pt`로 나눈다(경고).
- **방법 칸**: test_id, jig_profile_id, jig_overrides(키 정렬), support/punch_material, friction_static/dynamic/decay는 기준 케이스 값이다. friction_dynamic이 μs와 같으면 None으로 정규화한다.
- **mesh_id**:
  1. 카탈로그 메쉬 중 spec 해시가 스냅샷 mesh_spec_hash와 같은 것.
  2. 레시피 yaml `project_inputs.mesh`.
  3. `aligned_hexa_v1` + 경고 "메쉬 설정을 찾지 못해 기본 — 확정 뒤 덱이 다를 수 있음".
- **조건**:
  - 케이스마다 서명 = (orientation, bend_line, span_offset_mm, jig_profile_id, jig_overrides, support_material, punch_material, friction 3칸)이다. 서로 다른 서명마다 조건 하나다.
  - 키는 `condition_keys`로 정한다. 첫 front = "front", 둘째 = "front_2"이고 rear도 같다.
  - 조건의 지그·재질·마찰 칸은 방법 값과 다를 때만 채우고, 같으면 None이다.
  - 조건이 둘 이상이고 지그 칸이 하나라도 다르면 MethodPlan.notes에 "조건마다 지그 다름"을 넣는다(E 지그 탭 경고 줄이 보임).
- **applies_to** = 케이스 시편 PKG(manifest 순서, 중복 제거).
  - 스냅샷 PKG ≠ 케이스 시편 PKG이면 경고 "케이스 c의 PKG ≠ v1 확정 PKG — 조합은 시편 PKG 기준"이다. 이런 케이스는 덱 같음을 보장하지 않는다.
- **케이스**: `condition_id = "<M>:<key>"`. 값은 `case_from_condition(M, key, 옛 케이스)`이고 정규화된 같은 값이다. 연결 칸은 None이다.
- **연결 안 된 굽힘 케이스**와 확정본 폴더가 없는 연결(경고): test_id별 방법 `bend3pt_v1`/`bend4pt_v1`을 위와 같은 규칙으로 만든다. v1_ref는 None이다.
- **케이스 없는 v1 레시피**:
  - 스냅샷의 조건(setup들)에서 방법을 만든다. 조건은 스냅샷 setup의 방향·안착값이다.
  - applies_to = 스냅샷 PKG. 경고 "연결된 케이스 없음 — 확정본 조건으로 만듦".
  - 스냅샷이 여러 개면 confirmed.json의 마지막 것을 쓴다.

### 4.3 CHIT
- **방법 `<R>`** = 초안(`draft.json`)에서 PKG를 뗀 값이다.
  - `RigMethod(R, draft.rig, draft.chit, draft.ids, draft.note, applies_to)`. chit에 마찰(contacts)이 그대로 들어 있다.
  - applies_to = [draft.package_id] + 이 방법에 배정된 케이스 PKG.
- **연결 케이스**(`test_recipe_id = R`, 해시 h):
  - 그 스냅샷의 (rig, chit)가 초안과 같으면 `condition_id = R`이다.
  - 다르면 그 스냅샷에서 따로 방법 `R_<h6>`을 만들고 그 케이스를 배정한다(열린 질문 2). ids = 스냅샷의 확정 ids이고, 덱 ID가 같게 유지된다.
- **초안이 없고 스냅샷만 있음**: confirmed.json 마지막 스냅샷으로 `<R>`을 만든다. ids = 스냅샷 ids, 경고.
- **연결 안 된 CHIT 케이스**:
  - (방향 = chit 방향, 시편 PKG ∈ applies_to)인 변환 방법이 **정확히 하나**면 배정한다.
  - 아니면 condition_id None으로 두고 `unassigned_cases`에 넣는다. 화면 결과 목록에 보인다.
- 확정본 폴더가 없는 연결은 미배정 + 경고다.

### 4.4 S9 파생본
- note가 `S9 파생: <base>@<h> → <pkg>`이고 (rig, chit)가 기준 방법과 같으면, 기준 방법 applies_to에 pkg를 더하고 폴더는 legacy로 옮긴다.
- 파생본에 연결된 케이스는 `condition_id = <base 방법>`이다.
- 사양이 다르거나 기준이 없으면 파생본을 자기 방법으로 바꾼다. ID는 §4.5를 따른다. 파생본 ID `x--p`는 `--`를 정리한다.

### 4.5 방법 ID(`v1_method_id`)
- 원래 ID를 그대로 쓰는 조건은 세 가지다:
  - `check_method_id`(40자, `--`·앞뒤 `-` 금지)를 통과한다.
  - 이미 쓴 ID와 겹치지 않는다.
  - applies_to의 모든 PKG에서 `combo_id`가 64자 이하다.
- 아니면:
  1. `--`를 `-`로 줄인다(반복).
  2. 앞뒤 `-`를 떼고, 정규식 밖 글자를 `_`로 바꾼다.
  3. 길이를 맞춰 자른다: `40 − len(접미사)`, 그리고 `64 − 2 − max(len(p)) − len(접미사)`.
  4. 접미사 `_v1`, `_v1_2`, `_v1_3` 중 처음 빈 것을 붙인다. renamed_from을 기록한다.
- 그래도 안 되는 PKG(61자 초과)는 applies_to에서 빼고, 그 케이스는 미배정 + 경고다.

### 4.6 혼합 schema 1(E로 만든 방법·조합이 있는 v1 프로젝트)
- E·D3가 같은 배포라 사용자 프로젝트에는 생기지 않는다. 개발 중 프로젝트를 위해 보존만 한다.
- method.json 폴더와 method_id 있는 조합 폴더는 그대로 둔다.
- 그 케이스의 condition_id와 조합 연결도 그대로 둔다. v2 값이기 때문이다.
- 상태는 보통 규칙이다. migration `combos`에 넣지 않는다.
- v1 레시피 ID가 E 방법과 겹치면 v1 쪽이 `_v1` 접미사를 받는다.

### 4.7 조합 상태(변환 뒤)
- migration `combos` = 변환이 만든 방법 × applies_to 전부다.
- `combo_status` 규칙은 D1 §3에 한 줄을 더한다. **확정본 폴더(confirmed.json)가 없고 migration combos에 있으면** "재확정 필요"다. recipe_hash는 None이다.
  - 사유는 "v1 변환 — 다시 확정 (예전 확정 R@h8)"이다.
  - v1_ref가 None이면 "v1 변환 — 다시 확정 (v1에서 확정한 적 없음)"이다.
- 사용자가 확정하면 그다음부터 보통 규칙(확정·재확정 필요·미확정)이다.
- 화면(E)은 recipe_hash None인 "재확정 필요"를 그려야 한다. 툴팁 해시는 "-"다(D3a에서 확인·보완).
- 확정하면 E의 `link_combos`·autolink가 condition_id + PKG로 케이스를 연결한다. 별도 연결 단계는 없다.

### 4.8 v1 실행
- migration `runs_v1` = 변환 때 있던 실행 ID 전부다. 복사본에서 **보기 전용**이다(5·6탭 결과·리포트·재료카드 보기).
- `RunService.resume`, `continue_run`, `continue_stages`는 `runs_v1`에 있으면 INVALID_STATE "v1에서 변환한 실행은 보기만 됩니다 — 새로 실행하세요"다.
  - 조합 재확정 뒤 새 실행·재실행(새 run)은 된다.
- 끝나지 않은 실행은 §3.3대로 사본에서 취소되고 `cancelled_runs`로 알린다(열린 질문 1).
- jobs가 `test_recipes/<R>/<h12>`를 읽으므로 v1 실행을 다시 돌릴 수 없다. 위 막기가 그 이유다.

### 4.9 `legacy_v1/migration.json`
```json
{"format": 1, "source_name": "<원본 폴더 이름만>", "source_schema": 1, "converted_by": "<패키지 버전>",
 "methods": [{"kind": "bend", "method_id": "…", "source": "bend_recipe", "v1_ref": "R@h12", "renamed_from": null,
              "conditions": ["front", "rear"], "applies_to": ["…"], "cases": ["…"], "notes": []}],
 "combos": {"<m>--<p>": "R@h12 또는 null"},
 "cases": {"<case_id>": {"condition_id": "…", "old_link": "R@h12"}},
 "unassigned_cases": [], "runs_v1": [], "cancelled_runs": [], "warnings": []}
```
- canonical_json으로 쓴다(키 정렬). 시각·절대 경로·파일 수는 넣지 않는다. 파일 수는 환경마다 달라서 MigrationResult에만 둔다.
- 굽힘·CHIT에 같은 조합 ID가 있을 때만 `"combos_by_kind": {"bend": {"<m>--<p>": "R@h12 또는 null"}, "rig": {…}}`를 더하고 그 ID는 `combos`에서 뺀다(겹침이 없으면 이 칸이 없어 바이트는 예전과 같다).

## 5. 옛 API 삭제(D3b)
### 5.1 지우는 것
| 모듈 | 지우는 것 | 대신 |
|---|---|---|
| application/bend_recipes.py | `legacy_setup_hash`, `_setup_matches`(하중을 넣은 옛 해시 대체), `BendRecipeSummary`, `list`, `confirm(recipe_id, recipe_path, case_ids)`, 서비스 `stale`·`stale_cases`, `check_id`, `BendRecipeLink.summary`, `_combo_records`·`_combo_conflict`·`_check_combo_folder`, save/delete_method의 "같은 ID의 예전 굽힘 시험 레시피" 검사, 생성자 `runs` 인자 | `confirm_combo`·`combo_status`. `_conditions`·`_write`는 남김 |
| application/rig_recipes.py | `RecipeSummary`, `list`, `draft`, `linked_cases`, `delete`, `new_draft`, `save_draft`, `confirm`, `stale`·`stale_cases`, `confirmed_sides`, `link_candidates`, `link_targets`, `link_confirmed`, `autolink`, `derive_for_package`, `last_unmatched`, `rig_change`, `_check_legacy_target`, `_legacy_exists`, `_combo_records`·`_combo_conflict`·`_check_combo_folder`, `draft_path`, `RigRecipeLink.summary`·`autolink_new_case`·`new_case_orientation`, `LOAD_NAMES`, `for_package`의 derive 분기 | 방법 API·`confirm_combo`. `_confirm(draft, method_id)`·`generate(draft)`·`RigRecipeDraft`는 남김(조합 초안). `_confirm`은 method_id ""를 거절 |
| application/recipe_links.py | `LinkTarget`·`link_targets`, `ConfirmedRow`·`confirmed_rows`, `RecipeLink.summary`·`snapshot_file`, `RecipeLinkService.confirmed_rows`·`link_targets`, `autolink_new_case`·`new_case_orientation`의 조건 없는 분기 | combo_* API. `plan_package_message`는 남김 |
| application/recipe_combos.py | 예전 레시피 충돌 도우미(`combo_folder_error`의 v1 분기, `snapshot_method_ids`의 "method_id 없음" 처리) | 로더가 v1 확정본을 거절(§1.2) |
| application/project_service.py | `link_rig_recipe`, `link_bend_recipe` | `link_recipe`(조합 연결이 씀) |
| application/verify_plan.py | `LEGACY_STATE`, `legacy_package` 제외, 조건 없는 연결의 §3.2 분기 | 조건 없는 케이스는 모두 `no_condition` |
| cli.py | `recipe-chit confirm` | `recipe-combo confirm --kind {bend,rig} METHOD [--package P …]` → `recipe_links.confirm_combos`(P가 없으면 applies_to 중 확정 아닌 것). 줄마다 조합·결과·사유 |
| ui/pages/recipe_confirm.py | 파일 전체(RecipeConfirmPanel·RecipeConfirmList) | — |
| ui/pages/jig_panel.py | 확정 목록 탭(TAB "confirmed"), `br.stale()`, `recipe.confirm()`, RecipePicker의 확정 ID 흐름 | §5.3 |
| ui/pages/case_loads.py | 조합 없는 종류의 `new_case_orientation`·`autolink_new_case` 호출 | 기본 방향 "front", 연결 없음 |
| bootstrap.py | `BendRecipeService(… runs …)` | — |
| tools/chit_sweep.py | new_draft·save_draft·confirm·link_rig_recipe(351·432·460–461·581·624–625 근처) | 방법 저장 + `confirm_combos` + `case_for_condition` |
| tools/capture_screenshots.py | `create_project` 호출(809·891 근처)에 links 전달, `ch.confirm()`(542·634)는 패널 메서드라 그대로 확인 | — |
| tests | `tests/integration/test_recipe_link_parity.py`, `tests/fixtures/recipe_link_parity.json` | §7 변환 골든이 대신함 |

### 5.2 남기는 것
- `ProjectService.link_recipe`.
- RecipeLink의 공통 칸: fields, linked, with_link, link_case, status, latest_hash, load, stale, check_compile, build_model, card_context, preview_scene, package_of, initial_gap.
- 레거시 골든(legacy_bend·legacy_chit)과 그 테스트. 템플릿 project.json 비교만 §1.4대로 바꾼다.
- `RigRecipeDraft`. 이름은 그대로 두고, E chit_panel의 내부 조합 초안으로만 쓴다.

### 5.3 조합 API가 없는 지그 시험(예: 시험용 장력 종류)
- 기본 종류 가운데 JigTestPanel을 쓰는 것은 없다(굽힘은 MethodTestPanel, CHIT은 chit 패널, compact는 레거시). 그래서 가장 싼 길을 고른다.
- `JigTestPanel`에 남는 것: 지그·치수 편집, 케이스별 하중, [미리보기](model_only).
- 하위 탭은 "지그·치수", "케이스별 하중" 두 개이고, "확정 목록"은 없다.
- [시험 레시피 확정]·레시피 콤보·새 ID 칸은 끄고 툴팁을 단다: "이 시험(<label>)은 시험 레시피 조합(방법·PKG)을 지원하지 않아 확정할 수 없습니다 — 지그·하중 편집과 [미리보기]만 됩니다".
- 단계 표시줄 ③은 "확정 없음"이다.
- 이유:
  - 가짜 ComboSource나 MethodTestPanel을 장력에 붙이면 사용자 범위 밖 기능을 만드는 셈이다.
  - 옛 확정 경로를 남기면 v1 읽기 경로가 다시 생긴다.
  - 공통 TestKind 등록·플러그인 setup·덱은 그대로라 틀은 동작한다.
- 이 종류에 조합이 필요해지면 그때 `combo_capable` 종류로 올린다(test-kind.md §5).

### 5.4 가드 테스트
- `tests/unit/test_ui_no_legacy_api.py`:
  - `EXEMPT = ∅`. `test_exempt_files_are_only_the_legacy_jig_path`는 "recipe_confirm.py가 없다"로 바꾼다.
  - 패턴을 더한다: `RecipeConfirmPanel`, `RecipeConfirmList`, `link_rig_recipe`, `link_bend_recipe`, `confirmed_sides`, `last_unmatched`, `\.autolink\(`.
- 새 `tests/unit/test_no_v1_paths.py`(src 전체, `application/migrate_v1.py`·`application/legacy_record.py` 제외)는 아래를 확인한다.
  - §5.1의 지운 이름이 없다.
  - `"draft.json"`, `draft_path`, `LEGACY_STATE`, `legacy_package`가 없다.
  - 정규식 `schema_version\s*[!=]=\s*1`에 맞는 곳이 없다.
  - `"legacy_v1"` 글자는 위 두 파일에만 있다.
  - runs/ 아래 제자리 쓰기(`open(…, "a")`·`"r+"`)는 `append_line` 한 곳뿐이다.
  - 덮어쓰기(`open(…, "w"/"wb")`·`write_text`·`write_bytes`)는 같은 함수에서 임시 파일 → `os.replace`이거나 이유가 적힌 목록(`TRUNCATE_OK`: 솔버 .log, 변환 tmp 안 새 파일, 시스템 임시 폴더)에 있다.
  - 서비스에 지운 메서드가 없다: `hasattr(RigRecipeService, "new_draft") is False` 등 목록 전부.
- `tests/unit/test_layering.py`: migrate_v1·legacy_record가 infrastructure·sqlite3를 import하지 않는다(기존 규칙으로 잡힘).

### 5.5 문서
- 이 PR이 고친다:
  - test-kind.md §5: 확정 목록·`confirmed_rows`·`link_targets` 문단을 지우고 §5.3 규칙을 넣는다.
  - stage19 §3.2: "D3 뒤 이 경로 없음" 한 줄.
  - stage18-recipe-combos §4: 이 문서를 가리키는 줄.
  - README §5: MIGRATION_REQUIRED.

## 6. 화면·CLI
### 6.1 여는 흐름(ui/__main__.py)
- `open_project(path) -> bool`. 먼저 `bootstrap.project_schema(path)`를 본다.
  - 1이면 `V1ConvertDialog(path, build_v1_migration())`.
    - [복사본 열기]면 `open_project(dest)`이고 최근 목록에 dest가 들어간다.
    - 그 밖이면 False를 돌려주고 지금 창을 그대로 둔다.
  - 알 수 없는 schema나 깨진 JSON이면 오류 창 "이 프로젝트를 열 수 없습니다: <message>"이고 False다.
  - 2와 None은 지금대로 build_app이다.
- **시작 때**:
  - `--project`로 준 v1을 취소하면 아무 창 없이 exit 0이다.
  - 자동으로 고른 것(현재 폴더·최근)을 취소하면 최근 목록에서 schema 2인 다음 프로젝트를 연다.
  - 열 것이 없으면 exit 0이다. `qapp.exec()`를 창 없이 부르지 않는다.
- env_page의 [폴더 열기]와 최근 목록은 `project_open_requested`를 거쳐 같은 흐름이다. 취소하면 지금 창이 그대로다.
- 템플릿 새 프로젝트(`factory`)는 빈 폴더라 영향이 없다.

### 6.2 변환 창(새 ui/v1_convert.py, 1280×720 안, 한국어)
- 창 제목 "v1 프로젝트 변환".
- **1쪽(계획)**: 열자마자 BackgroundTask로 `plan`을 돌린다. 그동안 "원본 검사 중…"을 보인다.
  - 안내:
    - "이 프로젝트는 예전 형식(v1)입니다. 이 버전에서는 v2 복사본으로 한 번 변환해야 열 수 있습니다."
    - "· 원본 폴더는 그대로 둡니다(읽기만 함). 변환한 복사본을 엽니다."
    - "· 시험 레시피는 '방법 + PKG 조합'으로 바뀌고 모든 조합은 '재확정 필요'로 시작합니다. 2. 모델의 각 시험 탭에서 [시험 레시피 확정]을 누르세요."
    - "· 예전 확정본·실행 결과는 기록으로 남아 보기만 됩니다."
  - 요약:
    - "PKG n · 시편 n · 케이스 n(굽힘 a · CHIT b · 그 밖 c) · 데이터 n · 실행 n(끝나지 않은 k개는 복사본에서 취소)".
    - 방법 줄 "굽힘 bend_x — 조건 2 · PKG 1 · 케이스 4"(이름이 바뀌었으면 "(R에서 바뀜)", 조건마다 지그가 다르면 "조건마다 지그 다름").
    - "다시 확정할 조합 n개".
    - "크기 1.2 GB(하드링크로 공유 0.9 GB · 새로 복사 0.3 GB) · 남은 공간 50 GB".
  - "복사본 위치" [칸] [찾아보기…]:
    - 처음 값은 `<부모>/<이름>_v2`, 이미 있으면 제안이다.
    - 고칠 때마다 다시 확인한다(이름 검사·존재·공간). 이미 있으면 빨간 글 "이미 있는 폴더 — <제안>"과 [제안 쓰기]다.
  - 체크 "실행 결과 파일은 하드링크로 공유(빠름·공간 절약)":
    - 기본 켬이고, 같은 볼륨일 때만 켤 수 있다.
    - 툴팁: "같은 디스크면 runs/ 결과 파일을 복사하지 않고 원본과 공유합니다. 프로그램은 공유 파일을 고치지 않습니다."
  - 경고 n개는 접힌 목록이다. 막는 것은 빨간 목록이고, 하나라도 있으면 [복사본으로 변환]을 끈다.
  - 버튼: **[복사본으로 변환]**(기본) **[취소]**.
- **2쪽(진행)**:
  - 단계 글(§3.6)과 진행 막대, [취소]가 있다.
  - [취소]를 누르면 확인 "변환을 취소할까요? 만들던 복사본은 지웁니다."를 띄운다.
  - 마무리 단계에서는 취소를 끈다.
  - 창 닫기(X)도 취소와 같다.
- **3쪽(결과)**:
  - "변환 완료: <dest>".
  - "다시 확정할 조합 n개(굽힘 a · CHIT b)"와 방법별 한 줄.
  - "조건을 못 정한 CHIT 케이스 n개: c1, c2 — 2. 모델 > CHIT > 케이스별 하중에서 조건을 고르세요".
  - "이름을 바꾼 방법: R → R_v1".
  - "복사본에서 취소한 실행: …".
  - "예전 확정본은 legacy_v1/에 있습니다(보기만)".
  - 하드링크면 "runs/ 파일 n개는 원본과 공유합니다".
  - "원본은 그대로입니다 — 이전 버전에서 원본을 계속 고치면 복사본에 반영되지 않습니다".
  - 버튼: **[복사본 열기]**(기본) **[닫기]**.
- **실패**:
  - 같은 쪽에 오류 코드·message, "원본은 바뀌지 않았습니다."를 보인다.
  - tmp를 남겼으면 그 경로를 보인다.
  - 버튼: [다시 시도](1쪽, 계획 다시) [닫기].
- 작업은 QThread(BackgroundTask)에서 돈다. progress는 신호(queued)로 받는다. 취소는 `threading.Event`다.

### 6.3 최근 목록
- `RecentEntry`에 `schema: int | None`을 더한다. recent_projects가 project.json을 읽을 때 같이 읽는다.
- env_page 최근 목록에서 schema 1은 "(v1 — 열면 변환)"을 붙인다. 알 수 없는 schema는 "(열 수 없음)"이다.

### 6.4 CLI
- `matfit project convert-v1 [--project SRC] [--dest DEST] [--dry-run] [--no-hardlink] [--json]`.
  - `--dry-run`은 계획을 출력한다. 막는 것이나 대상 존재가 없으면 exit 0, 있으면 5다.
  - 변환 중 진행은 stderr에 단계와 10%마다 한 줄이다(`--json`이면 없음).
  - 결과는 §6.2 3쪽과 같은 줄들이다. JSON은 `{"plan": …}` 또는 `{"result": …}`다.
  - 같은 대상으로 두 번째 실행하면 exit 5이고 message와 detail `suggestion`이 따른다.
  - 이미 v2이면 exit 5, 깨진 이름은 3, project.json이 없으면 4다.
  - Ctrl+C는 cancel 플래그를 세운다 → CANCELLED, 정리, exit 130.
- v1 폴더에 그 밖 명령(`gui` 포함, gui는 창을 띄움)을 쓰면 exit 5다. stderr에 MIGRATION_REQUIRED message와 안내 줄을 낸다. `.runtime`은 생기지 않는다.

## 7. 테스트
### 7.1 fixture 선택: 빌더(커밋 폴더 아님)
- 빌더를 고른 이유:
  - CHIT 확정본은 시험기 `chit_standin/rig.k`(407 KB)를 사본으로 담아 v1 폴더를 커밋하면 시나리오마다 MB 단위다.
  - 메쉬·스냅샷 바이트는 플랫폼마다 다르고, 실행 db·절대 경로가 들어간다.
  - 공개 저장소에 쓸 수 있는 값만 넣어야 한다(예시 값만).
- `tests/fixtures/v1_projects.py`:
  - `build_v1(root, scenario) -> V1Info`다. 남는 저수준 함수로 v1 프로젝트를 쓴다.
    - CHIT: `RigRecipeService._confirm(draft, "")` + draft.json 직접 쓰기.
    - 굽힘: `BendRecipeService._conditions/_write`.
    - 그 밖: `rigs.import_rig`, `join_case_refs`.
  - 마지막에 schema 1·v1 연결 칸으로 project.json을 쓴다. 고정 Clock을 쓴다.
  - 실행은 변환기가 바이트로만 다룬다. 그래서 빌더는 v2 경로(조합 확정 → Mock 실행)로 실행 1개를 끝까지 돌린 뒤 v1 모양으로 바꾼다.
  - 그 밖 상태(queued·interrupted·awaiting_lock·running + 리스 만료)는 SqliteRunStore로 행과 `snapshot/plan.json`만 만든다.
- 골든 `tests/fixtures/v1_migration_goldens.json`(**D3a 커밋 1, 삭제 전 코드로 생성**, legacy_bend와 같은 `__main__` 방식):
  - `_environment`, `_generated_at`.
  - 시나리오별 `v1_tree`(빌더 출력 트리 digest).
  - 케이스별 덱 파일 sha.
  - v1 레시피 해시.
- 커밋 1의 동등성 테스트: 옛 공개 API(new_draft·save_draft·confirm·link_rig_recipe·BendRecipeService.confirm)로 같은 시나리오를 만든 트리 digest == 빌더 digest(`.runtime`·시각 제외). D3b에서 옛 API와 함께 지운다.
- 그 뒤로 v1_tree 비교는 `SAME_ENV`일 때만 한다.

### 7.2 시나리오(값은 예시)
| 이름 | 내용 |
|---|---|
| `tpl_<3종>` | v1 템플릿 3종 + `add_chit_examples`(chit_25·chit_32 연결) |
| `small_r` | 3점 `punch_radius_mm` 0.1 강철 front, 0.05 알루미늄 rear `along_length` 스팬 이동 1.5, 4점 rigid. 한 레시피 안에 케이스마다 압자 R이 다름(조건마다 지그) |
| `chit_sides` | CHIT front compression, rear bending, contacts 마찰 0.2. 초안 ≠ 연결 스냅샷 1건 |
| `s9` | S9 파생 2개(같은 사양 1, 다른 사양 1) + 긴 ID(40자 레시피, 21자 PKG, `--` 들어간 파생 ID) |
| `mixed` | E로 만든 방법·확정 조합 + 같은 ID의 v1 레시피 |
| `runs` | 실행 5개(succeeded·queued·interrupted·awaiting_lock·running 리스 만료), jsonl·log·읽기 전용 publish 파일 |
| `extras` | 재료카드 2개, `verify/study.json`, `design_studies/` 1개, 모르는 파일 |
| `unlinked` | 연결 안 된 3점·4점 굽힘, 미연결 CHIT(배정 1, 모호 1) |

### 7.3 덱 바이트 행렬(`tests/integration/test_v1_migration_decks.py`)
- **v1 쪽**: 테스트 helper `v1_deck_files(tree, case_id) -> {파일: sha}`.
  - 원본의 scratch 복사본에서 v1 스냅샷 파일(메쉬 스펙·rig_fixed.k·model.k)과 케이스로 SimulationCase를 만들고 `LsDynaDeckBuilder`·`chit_deck.build`를 부른다.
  - 지울 서비스 코드를 쓰지 않는다. 원본에는 쓰지 않는다.
- **v2 쪽**: 변환 → `confirm_combos` 전부 → autolink → 앱 경로로 같은 helper 틀(같은 WorkspaceRef 상대 경로)에서 덱을 만든다.
- **비교**:
  - `.k` 파일 바이트를 같은 세션에서 비교하므로 모든 플랫폼에서 돈다. 덱 manifest(recipe_id가 들어감)는 뺀다.
  - SAME_ENV이면 v1 쪽 sha도 골든(삭제 전 앱이 만든 덱)과 같아야 한다.
- 환경 무관 단언(모든 플랫폼):
  - 굽힘 케이스 `setup_hash` 같음.
  - `package_geometry_hash` 같음.
  - mesh_spec_hash 같음.
  - CHIT 조합 해시 == v1 해시(사양이 같은 방법).
- 해시 같음은 기록만 하는 것이 원칙이다. 위 단언은 덱 입력이 같다는 것을 보는 것이다.

| 시나리오 | 케이스 | 덱 같음 | 새 템플릿 열 |
|---|---|---|---|
| tpl standard_2stage | bend_pop_front·rear, chit_25·32 | 단언 | v2 새 템플릿 덱 = v1 템플릿 덱 |
| tpl bending_3point | bend_a_front·rear | 단언 | 같음 |
| tpl chit_impact | chit_25·32 | 단언 | 같음 |
| small_r | 전부(조건마다 지그 포함) | 단언 | — |
| chit_sides | front·rear·마찰, 초안 ≠ 스냅샷 케이스(`R_<h6>`) | 단언 | — |
| s9·mixed·unlinked | 전부 | 단언(메쉬 기본 대체 경고가 난 방법만 기록) | — |

### 7.4 원본 불변
- `tree_snapshot(src)` = 모든 파일(rel, size, sha, mtime_ns) + 폴더 목록·폴더 mtime_ns다.
- 다음 시점마다 같아야 한다: `plan_v1` 뒤, 성공 뒤, §7.5 실패마다, 취소 뒤, GUI에서 v1 열기·취소 뒤, CLI v1 명령 뒤.
- 원본에 `-shm`·`.runtime/` 새 파일·`__pycache__`가 생기지 않는다.
- 전역 라이브러리(테스트 `library_root`)가 GUI v1 열기·취소로 바뀌지 않는다.

### 7.5 실패 주입(가짜 TreeCopier 감싸기, monkeypatch)
| 주입 | 기대 |
|---|---|
| 복사 중간 `OSError(ENOSPC)` | INTERNAL/INVALID_STATE message, tmp 없음, 원본 불변 |
| 변환 4단계 예외(방법 쓰기) | 같음 |
| v2 검사 실패(일부러 깬 조건) | INTERNAL, 사유 목록 |
| 취소(복사 n번째 파일) | CANCELLED, tmp 없음 |
| rename PermissionError 2회 뒤 성공 / 계속 실패 | 성공 / INVALID_STATE + 정리 |
| 복사 중 원본 파일 하나 수정 | INVALID_STATE "원본이 바뀌었다" |
| 정리 실패 | message·detail에 tmp 경로, 다음 변환이 죽은 pid tmp를 지움 |
| 남은 tmp(살아 있는 pid) | 막는 것 |
| 대상 있음 | INVALID_STATE, 제안 `_v2_2`, 다음 `_v2_3` |
| 대상이 원본 안 / 이미 v2 / 알 수 없는 schema | 막는 것 / INVALID_STATE / INVALID_INPUT |
| 살아 있는 worker(바이트 사본으로 판정) | 막는 것, 원본 worker.sqlite3 불변 |
| sqlite 사본 integrity 실패, 원본 db 계속 바뀜 | INVALID_STATE |
| 링크 `OSError(EXDEV)`·winerror 1142 | 복사로 대체, 결과 같음 |

### 7.6 Windows 경로
- 순수 함수(모든 OS)는 `_long`이다(드라이브·UNC·이미 붙은 것).
- `suggest_dest`는 대소문자를 무시한다(`Proj_V2`가 있으면 `proj_v2_2`).
- `check_dest_name`: CON·`aux.txt`·끝 점/공백·금지 글자를 거절한다.
- 실제 FS(모든 OS)에서 260자가 넘는 중첩 경로 원본을 변환한다.
- winerror 32/5/1142/17 monkeypatch: 재시도·대체 동작을 본다.
- `@skipif(sys.platform != "win32")`에서 볼 것:
  - 실제 NTFS 하드링크와 읽기 전용 파일(링크 안 함, 정리 성공).
  - 열린 파일 잠금(공유 거부 핸들)으로 winerror 32 경로.

### 7.7 단위·통합(그 밖)
- **단위**:
  - `v1_method_id`(겹침·`--`·64자·61자 PKG), `condition_keys`, 서명 묶기·정규화(−0.0, μd = μs).
  - `read_schema`.
  - schema 2 load/save 표(§1.3).
  - `legacy_record`(없음·깨짐).
  - `append_line`이 nlink > 1이면 먼저 분리해 원본이 그대로인지.
  - tree_copier(링크 정책 표, 읽기 전용, sqlite WAL 사본, `cancel_runs`).
  - 결정성(두 번 변환 바이트 같음).
- **통합**:
  - 데이터 수·값 같음.
  - 조합 상태가 전부 "재확정 필요"이고 사유 두 종류가 맞음.
  - `confirm_combos` → autolink → Mock 실행 성공.
  - S9 applies_to 병합.
  - 혼합 보존.
  - v1 실행 resume/continue 거절, 새 실행은 됨.
  - 끝나지 않은 실행이 사본에서만 CANCELLED.
  - VerifyService가 재확정 전에는 제외하고 뒤에는 포함.
  - 재료카드·스터디 파일 같음.
  - 템플릿 v2 바이트 골든·load/save 안정.
  - `build_app(v1)`이 `.runtime`을 만들지 않음.
- **CLI**: dry-run, 변환, 두 번째 실행(exit 5 + suggestion), 그 밖 명령 exit 5, `--no-hardlink`, `--json` 모양, `recipe-combo confirm`.

### 7.8 화면(`tests/ui/test_v1_convert_dialog.py`, 실제 키 입력)
- v1 열기 → 창, 요약 글. 대상 칸에 키 입력으로 있는 폴더 → 빨간 글·[제안 쓰기].
- 막는 것이 있으면 버튼 꺼짐. Return = 변환. 진행 중 [취소] → 확인 → 정리.
- 결과 [복사본 열기] → 새 창이 dest이고 최근 목록에 dest. 조합 현황 칸 툴팁이 v1 사유.
- 시작 때 취소 → 다음 v2 최근 프로젝트(없으면 종료). env_page 취소 → 지금 창 유지.
- 최근 목록 "(v1 — 열면 변환)". 알 수 없는 schema는 오류 창.
- `tests/ui/test_test_panel.py`(장력 TestKind)를 다시 쓴다: 탭 2개, 확정 버튼 꺼짐 + 툴팁 글, [미리보기]는 됨.
- 캡처 34a(계획)·34b(진행)·34c(결과)·34d(복사본의 조합 현황 "재확정 필요")를 `tools/capture_screenshots.py`에 넣는다.

### 7.9 다시 쓰는 기존 테스트(D3b, 옛 API 사용처 → 조합 API·빌더)
- integration:
  - test_bend_recipes, test_chit_blocks_mock, test_chit_diagnose, test_chit_mock_run.
  - test_design_study_packages, test_fit_key_options, test_friction, test_package_import_chit.
  - test_pkg_change_reconfirm, test_recipe_combos(v1 충돌 경우는 지우고 변환 테스트로 옮김), test_recipe_delete_targets, test_stage_links.
- ui: test_chit_model, test_package_import_panel, test_six_tabs, test_stage_links_ui, test_test_panel.
- unit: test_rig_recipes, test_project_templates.
- fixture:
  - `chit_project.link_summary_rig` → `confirm_chit_method`.
  - schema_version=1을 만드는 곳(combo_project.py, make_project.py, test_stage7_dto, test_stage8_dto)은 **D3a**에서 `PROJECT_SCHEMA`로 바꾼다.
- 원칙: 옛 API로 v1 모양을 만들어 v2 동작을 보던 테스트는 v2 API로 바꾼다. v1 모양 자체가 필요하면 빌더 + 변환을 쓴다.

## 8. PR 나누기·파일 소유
feat/recipe-split-ui 위에 PR 두 개를 쌓는다. 병합 순서는 PR 89 → D3a → D3b이고, 같은 배포다. main에 D3a만 들어간 상태로 배포하지 않는다.
- **D3a "v1 변환·schema 2"**(feat/v1-migration):
  - 커밋 1: `tests/fixtures/v1_projects.py` + 골든 + 커밋 1 동등성 테스트(삭제 전 코드).
  - 그다음 순서: errors(MIGRATION_REQUIRED), project_service(schema 2), ports(TreeCopier), legacy_record, migrate_v1, infrastructure/files/tree_copier.py, sqlite_runs `cancel_for_migration`, project_files `append_line`, bootstrap(게이트·`project_schema`·`build_v1_migration`·`build_v2_check`), combo_status v1 규칙(recipe_combos 상태 계산 한 곳), run_service v1 실행 막기, project_templates v2, cli `convert-v1`·exit 5, ui/__main__·ui/v1_convert.py·recent_projects·env_page 최근 글, E 화면의 recipe_hash None 표시, fixture schema 2, 테스트 §7.1–7.8, README §5.
  - D3a 동안 옛 API는 남는다. 로더도 아직 v1 확정본을 받는다. 그래서 옛 API 테스트가 그대로 통과한다.
- **D3b "옛 API 삭제"**(feat/v1-api-removal, D3a 위):
  - §5.1 표 전부, 로더 엄격화(§1.2), jig_panel·case_loads, cli `recipe-combo`, tools 2개, 테스트 §7.9, 가드 §5.4, 문서 §5.5, parity 테스트·json 삭제.
- 남의 소유: chit_geometry·chit_mesh·chit_deck·mock은 바꾸지 않는다(읽기 경로 그대로). E 화면 파일은 recipe_hash None 표시와 §5.3 jig_panel만 건드린다.

## 9. 위험
- **하드링크 쓰기 전파**: 제자리 쓰기 하나가 원본을 바꾼다.
  - 막는 장치: runs/만 링크한다. jsonl·log·끝나지 않은 실행·읽기 전용은 복사한다. `append_line`은 분리 후 쓴다.
  - 가드 테스트로 다른 제자리 쓰기를 막는다. 체크를 꺼서 전체 복사도 할 수 있다.
  - 원본 불변 테스트는 링크 켬으로 돈다.
- **플랫폼별 덱·메쉬 바이트**: 같은 세션 비교 + SAME_ENV 골든 + 환경 무관 해시 단언으로 나눴다.
- **큰 runs를 다른 볼륨에**: 시간·공간이 든다. 계획 창에 크기·공간을 보이고 공간 부족은 막는다.
- **이전 버전이 원본을 열고 있음**(sqlite 쓰기·worker):
  - 살아 있는 worker는 막는다.
  - db는 sha가 안정될 때까지 재시도한다.
  - 원본 재scan이 바뀜을 잡는다.
- **원본을 계속 쓰면 복사본과 갈라짐**: 결과 쪽 안내만 한다. 동기화는 하지 않는다.
- **매핑 모호**(CHIT 초안 ≠ 스냅샷, 미배정 CHIT, 메쉬 못 찾음):
  - 경고·결과 목록·migration.json에 남긴다.
  - 덱 같음을 깨는 경우는 메쉬 기본 대체와 PKG 불일치뿐이고, 둘 다 경고한다.
- **Windows 백신·색인 잠금**: rename·정리를 재시도하고, 남은 tmp는 다음 변환이 정리한다. OneDrive 자리표시자는 읽을 때 내려받아 느리다(경고 없음).
- **긴 경로**: legacy_v1 중첩과 tmp 이름 때문에 길어진다. `\\?\`와 240자 경고로 다룬다.
- **테스트 재작성 양**(약 20개 파일·200곳): D3b를 파일 단위 커밋으로 나눈다. 빌더가 v1 모양이 필요한 곳을 대신한다.
- **도구·스크립트 깨짐**(chit_sweep·capture_screenshots·사용자 스크립트의 `recipe-chit confirm`): D3b에서 함께 고친다. 배포 노트에 `recipe-combo confirm`을 적는다.

## 10. 열린 질문(권장안)
1. **끝나지 않은 v1 실행**: 복사본에서 취소하고 변환한다(권장) vs 변환을 거절하고 원본에서 먼저 끝내게 한다. 권장 이유: 원본을 건드리지 않고 바로 열 수 있다. 어차피 v1 실행은 재개할 수 없다(§4.8).
2. **CHIT 케이스가 초안과 다른 확정본에 연결됨**: 그 스냅샷으로 따로 방법 `R_<h6>`을 만들어 덱을 지킨다(권장) vs 초안 방법 `R`에 붙인다(다시 확정하면 덱이 초안 기준으로 바뀜).
3. **같은 사양 v1 굽힘·CHIT 레시피가 PKG만 다를 때**: 합치지 않고 v1 레시피 1개 = 방법 1개로 둔다(권장, 예측 가능·legacy 추적 1:1) vs 한 방법 + applies_to 여러 PKG로 합친다(v2 취지에 가깝지만 방법 ID·조건 키가 바뀜). S9 파생본만 합친다(§4.4).
- 결정(12-16, 오케스트레이터): 세 질문 모두 권장안으로 구현한다. 사용자 결정(12-14 "한 번 변환(복사본)+재확정", 덱 바이트 동일)과 맞고 되돌리기 쉬움. 사용자가 바꾸면 매핑만 고친다.

## 11. 구현 메모(D3a)
- `TreeCopier`에 `remove_marker(tmp)`·`exists(path)`를 더했다. `copy_file`은 `cancel=`·`on_bytes=`(8 MiB마다 취소·진행)를 받고, 구현은 `take_warnings()`(하드링크 대체 경고 한 번)를 둔다.
- `MigrationEnv`에 `recipes(root)`(읽기 전용 레시피 판독기)를 더했다. 저장 레시피 yaml이 flow 형식이라 `project_inputs.mesh`를 글자 검색으로 못 읽는다.
- `plan_v1(…, hardlink=True)` 인자를 더했다(필요 공간이 하드링크 여부에 따름). 대상 검사는 `check_dest(plan, dest, copier, hardlink) -> DestCheck`·`source_blockers(plan)`로 떼어 변환 창이 칸을 고칠 때마다 계획을 다시 돌리지 않고 본다(`V1Migration.check_dest`).
- 굽힘 템플릿 방법 `bend_std`는 지그 재질(support·punch "steel")을 갖는다(§1.4 리터럴은 `()`). 템플릿 케이스 값과 같아야 `case_from_condition`이 v1 템플릿 케이스를 그대로 만든다.
- v2 검사에서 CHIT 방법의 시험기(`rig`) NOT_FOUND 문제는 막지 않고 경고로 둔다(복사본 라이브러리에 시험기가 아직 없는 경우). 그 밖 error 문제는 검사 실패다.
- `MethodPlan.source`의 `s9_merge`·`kept`는 만들지 않는다. S9 병합은 기준 방법 notes("S9 파생: …")에 남고, E로 만든 방법·조합(§4.6)은 계획 methods·migration.json combos 밖에 그대로 둔다.
- 빈 폴더는 복사하지 않는다(파일만 복사하고 폴더는 파일과 함께 생긴다).
- 복사 중 원본이 바뀌어 v2 검사(복사 크기·sha)가 먼저 어긋나면, 원본 재확인을 앞당겨 INVALID_STATE "변환 중 원본이 바뀌었다…"로 알린다.
- CLI: CANCELLED → exit 130은 `convert-v1` 안에서만이다(전역 EXIT_CODES에는 넣지 않음). 대상 있음의 detail `suggestion`은 stderr에 `suggestion: <경로>` 줄로 낸다. worker도 v1 폴더면 stderr 한 줄 + exit 5로 끝난다.
- `create_project`는 위치 인자 `profile`과 `rig_source`·`rigs` 키워드를 그대로 둔다(호출처 호환).
- UI 모듈은 threading을 import하지 않는다(test_module_independence 가드). 그래서 변환 창 취소는 `threading.Event` 대신 같은 꼴(`set`·`is_set`)의 `CancelFlag`다.
- 진행 쪽 [취소]로 취소하면 실패 쪽("변환을 취소했다(원본은 그대로)", [다시 시도]·[닫기])을 보이고, 닫기(X)·Esc로 취소하면 정리가 끝난 뒤 창을 닫는다. 쪽마다 기본 버튼(Return)을 다시 정한다.
- GUI 여는 흐름은 `ui/__main__.ProjectOpener`(`open_project`·`start`)로 묶었다. 시작 때 아무것도 못 열면(오류 창 뒤 포함) 창 없이 exit 0이다.
- 최근 목록: schema_version이 없는 project.json도 "(열 수 없음)"이다(`read_schema`가 INVALID_INPUT).
- D3a 동안 옛 API 시험은 `make_chit_project(v1=True)`·`tests/fixtures/v1_template.py`(옛 API로 v1 템플릿 모양)를 쓴다. D3b에서 §7.9와 함께 지운다. test_chit_end_to_end·test_case_loads_ui·test_chit_panel 한 건은 v2 템플릿(`CHIT_COMBO_ID`·v1 모양 fixture)에 맞췄다.
- §7.7 CLI `recipe-combo confirm`은 이 브랜치에 그 명령이 없어 뺐다. §7.8 test_test_panel(장력 TestKind) 재작성은 §5.3 jig_panel과 함께 D3b로 넘긴다.

## 11. 구현 메모(D3b)
- §7.1 v1 빌더는 지운 `_confirm(draft, "")` 대신 임시 방법 ID로 `_confirm`한 뒤 recipe.json에서 method_id를 빼고 sha를 다시 쓴다(§5.1 "_confirm은 "" 거절"과 §7.1 "옛 확정 바이트"를 함께 지키는 길). 골든 바이트는 그대로다.
- `RecipeLinkService.new_case_orientation`은 조건 없는 분기만이 아니라 통째로 지웠다(남는 분기가 없다). 새 케이스 방향은 `case_for_condition`, 조건 없는 케이스는 "front"(case_loads).
- verify_plan: 조건 없는 케이스가 조합 확정본(`<m>--<p>`)에 연결돼 있으면 그 방법으로 본다(`linked_combo` 대체 유지). 둘 다 없으면 `no_condition`.
- `linked_combo`는 `link.load`(엄격 로더)로 읽는다. v1 모양 스냅샷이면 조합 연결이 아니다.
- 굽힘 `combo_status`: 예상 해시가 확정 목록에 있어도 그 확정본이 조합 확정본으로 읽히지 않으면(v1 모양·변조) "재확정 필요" + 사유 "확정본을 읽을 수 없다: …"(지운 `_combo_conflict` 대신).
- CLI `recipe-combo confirm`: 실패가 있으면 종료 코드 = 첫 실패의 `EXIT_CODES`. `--package`를 주면 방법이 없을 때 조합마다가 아니라 한 번 NOT_FOUND다.
- test_verify_run 동결 계획 해시(chit_recipe·chit_model_only)는 v1 fixture 대신 v2 템플릿 기준으로 D3b 앞(c036b2e)에서 재고 D3b 뒤 같은지 확인해 고정했다.
- §7.9 장력 미리보기 테스트: 가짜 종류에 플러그인이 없어 실제 실행은 컴파일에서 막힌다. 제출 요청(`model_only`, 케이스)·저장된 지그 값·오류 글을 확인한다.
- tools/chit_sweep의 `chit_case`는 템플릿 케이스가 없어 깨져 있던 것(D3a부터)을 `case_for_condition`으로 고쳤다.
- test_recipe_delete_targets의 옛 확정 대상(`link_targets`) 절은 조합 확정 대상 규칙 시험으로, test_stage_links의 옛 하중 포함 해시 시험은 지웠다(v1 해시 호환 경로 없음).
- 공통 틀 `TAB_ORDER`·`TAB_LABELS`에서 "confirmed"(확정 목록) 칸을 지웠다(쓰는 패널이 없다).

## 11. 구현 메모(D3 검증 후속)
- `TreeCopier.move`는 `rename_dir`과 같은 백오프(PermissionError·winerror 5/32, 0.1 s부터 2배, 합계 15 s)다. 막 복사한 파일을 백신·색인기가 잡아 legacy_v1/로 옮기기가 실패하던 경우다.
- v2 검사의 sha 비교는 `TreeCopier.file_sha`(긴 경로 `\\?\`·잠김 재시도)로 읽는다. 읽지 못한 파일은 건너뛰지 않고 검사 실패 "복사한 파일을 확인하려고 원본|복사본에서 읽지 못했다: <rel> — <이유>"다(tmp 정리, 원본 그대로).
- 조합 키 = (종류, 조합 ID). v2는 방법 ID를 종류마다 따로 둔다(`bend_recipes/<m>`·`test_recipes/<m>`, 목록·`RecipeLinkService`의 조합 API가 모두 kind를 받고 종류 간 ID 규칙이 없다). 그래서 같은 ID의 v1 굽힘·CHIT 레시피는 이름을 바꾸지 않고 둘 다 방법 `<m>`이 된다. migration.json은 그 ID만 `combos_by_kind`에 두고(§4.9), 조합 상태는 `MigrationRecord.combo_ref(kind, …)`로 본다. `combos`의 ID는 그 ID를 만든 방법 행의 종류에만 맞는다(변환 뒤 다른 종류로 같은 ID를 새로 만들면 보통 규칙).
- 변환 창: X·Esc·[취소] → [예]가 마지막 취소 확인 뒤(마무리 진입, 진행 콜백이 작업 스레드에서 `CancelFlag.reach`로 바로 적는다)에 오면 취소 플래그를 세우지 않는다. 플래그가 선 뒤에도 변환이 성공으로 끝나면 창을 닫지 않고 결과 쪽 + "취소하기 전에 변환이 끝나 복사본을 만들었습니다(지우지 않음)…"를 보인다.
- 가드 `test_no_v1_paths`는 덮어쓰기(`"w"`·`write_text`·`write_bytes`)도 본다(§5.4). 변이 자기 시험이 있다.
