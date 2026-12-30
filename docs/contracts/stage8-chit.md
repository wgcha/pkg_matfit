# 단계 8 — CHIT 시험기 고정 모델 + 파라미터 지그·PCB·PKG·충격체 + 시험 레시피 계약

원문: [CHIT_TEST.md](../reference/CHIT_TEST.md), [chit_rig_skeleton.k](../reference/chit_rig_skeleton.k)(이슈 #9 요약본, `*NODE`·`*ELEMENT` 없음). 공통 규칙은 [README.md](README.md)(레이어·단위·해시·오류·§6), 직전 계약은 [stage7-current.md](stage7-current.md). 이 문서는 공개 이름·시그니처·판정 규칙·필수 테스트만 정한다. 문서에 없는 내부 함수는 자유다. 상용 전처리기(LS-PrePost, HyperMesh)는 쓰지 않는다. 형상·메쉬·키워드 판독/작성은 모두 내장 코드다.

## 0. 흐름

```
rig.k 가져오기 ─► RigModel(판독 요약) ─► 파트 역할(fixed/replace/drop)·인터페이스 지정
                                                      │
PackageSpec(기존) + ChitSpec(지그·받침판·PCB·배치·팁·메쉬) ─► 형상(ChitAssembly) ─► Hexa 메쉬·검사
                                                      │
                          [시험 레시피 확정] → test_recipes/<id>/<hash12>/ 불변 스냅샷
                                                      │
CaseSpec(impact.chit@1, v0·질량·종료시간, 레시피 id+hash 고정) ─► 기존 레시피·Stage·최적화
     덱 = rig_fixed.k(레시피) + model.k(레시피) + case.k(케이스) + material.k(후보) — 반복 중 바뀌는 것은 material.k
```

## 1. 용어·데이터 모델

| 용어 | 뜻 |
| --- | --- |
| 시험기(rig) | 가져온 LS-DYNA 키워드 파일. 원본 바이트를 고치지 않는다 |
| 고정 파트 | 역할 `fixed`. `rig_fixed.k`에 남는다 |
| 대체 파트 | 역할 `replace`. 생성 파트로 바꾸고 `rig_fixed.k`에서 뺀다. 초기 치수·재료 추천의 출처 |
| 정준 좌표 (n, a, b) | n = 충격 반대 방향(장착면 → 팁), a·b = 장착면 안 두 축. §4 |
| 시험 레시피(`RigRecipe`) | rig + 역할·인터페이스 + ChitSpec + 패키지 형상 + ID 계획을 확정한 불변 스냅샷. 최적화 레시피(`RecipeSpec`)와 다르다 |
| 케이스 조건 | v0·충격체 질량·종료 시간. `CaseSpec.load`에 둔다(레시피 밖) |

### 1.1 저장 배치 (프로젝트 루트 기준)

| 경로 | 내용 | 변경 |
| --- | --- | --- |
| `inputs/fixtures/<rig_id>/rig.k` (+ `includes/<이름>`) | 원본 바이트 | 불변 |
| `inputs/fixtures/<rig_id>/rig.json` | `{"model": RigModel, "config": RigConfig}` | 역할·인터페이스 변경 시 원자 저장 |
| `test_recipes/<recipe_id>/draft.json` | `RigRecipeDraft` | 편집 가능 |
| `test_recipes/<recipe_id>/<recipe_hash[:12]>/` | `recipe.json`(RigRecipe), `rig_fixed.k`, `rig_fixed.json`(RigFixedReport), `model.k`, `mesh_summary.json`(품질·검사·파트) | 불변. 같은 해시 재확정은 쓰지 않음 |
| `runs/<run_id>/models/rig-<sha12>/rig_fixed.k` | 실행 안 공유 사본(실행당 1회 복사, sha 확인). 케이스 Time step(`dt2ms`)이 있으면 `*CONTROL_TIMESTEP` 첫 카드 DT2MS 칸만 바꾼 사본(sha12 = 그 바이트, 카드가 없으면 case.k에 더함) | — |

### 1.2 DTO (`@dataclass(frozen=True, slots=True)`, README §3 규칙)

```python
# domain/rig.py (Q0) ─ IO 없음
PartRole = Literal["fixed", "replace", "drop"]
ImpactAxis = Literal["-x", "+x", "-y", "+y", "-z", "+z"]
ElementKind = Literal["hex8", "penta6", "tet4", "tet10"]
REPLACE_PATTERNS = (r"^JIG_SUPPORT", r"^BENDING_JIG", r"^PCB", r"^TIP")   # IGNORECASE, 이름 strip 후
OWNED_KEYWORD_PREFIXES = ("*CONTROL_TERMINATION", "*DATABASE_", "*TITLE", "*KEYWORD", "*END")
class Bbox:        lo: tuple[float, float, float]; hi: tuple[float, float, float]
class RigPart:     pid: int; name: str; secid: int; mid: int; n_elements: int; n_nodes: int
                   element_kinds: tuple[ElementKind, ...]; bbox: Bbox | None
                   bbox_source: Literal["mesh", "header", "none"]
class RigMaterial: mid: int; keyword: str; title: str; ro: float | None; e: float | None; pr: float | None
class RigSet:      sid: int; kind: Literal["part", "node", "segment"]; name: str; size: int
                   members: tuple[int, ...]            # part 세트만 PID, 그 외 ()
class RigContact:  cid: int; keyword: str; title: str; surfa: int; surfb: int; surfa_type: int; surfb_type: int
class IdUse:       kind: Literal["node", "element", "part", "mid", "secid", "set", "contact"]
                   lo: int; hi: int; count: int; ids: tuple[int, ...] = ()   # node·element는 범위만(ids 비움)
class RigModel:    rig_id: str; source_name: str; sha256: str; size_bytes: int; has_mesh: bool; standin: bool
                   parts: tuple[RigPart, ...]; materials: tuple[RigMaterial, ...]; sets: tuple[RigSet, ...]
                   contacts: tuple[RigContact, ...]; controls: tuple[str, ...]; end_time_s: float | None
                   id_use: tuple[IdUse, ...]; includes: tuple[tuple[str, str], ...]; issues: tuple[Issue, ...]
@dataclass(frozen=True, eq=False, slots=True)
class RigMesh:     node_ids; nodes(N,3); element_ids; element_part_ids; conn(M,10, 빈칸 −1); kinds(M,) int8
class RigScene:    nodes(K,3); quads(F,4)(삼각형은 n4=n3); face_part_ids(F,); boxes: tuple[tuple[int, str, Bbox], ...]
class ForceChannelSpec: contact: Literal["rig", "tip", "section"] = "rig"; entity_id: int = 0   # rig이면 rig 접촉 cid, section이면 센서 PID
    # section_plane: tuple[float, ...] = ()  (OMIT_DEFAULT, 9성분 xct..zhev; 비면 센서 bbox 중심·법선 e_n)
                   component: Literal["x", "y", "z"] = "x"; sign: float = 1.0
class RigInterface: impact_axis: ImpactAxis = "-x"; mount_pid: int = 0
                   mount_center: tuple[float, float, float] = (0.0, 0.0, 0.0)   # 전역, n 성분 무시
                   # base_fix: tuple[tuple[int, "all" | "slide"], ...] = ()  (OMIT_DEFAULT) 밑면 구속, 아래 "시험기 밑면 구속"
                   # base_sets: tuple[int, ...] = ()  (OMIT_DEFAULT) 그 밑면 절점 세트 번호(base_fix 순서)
                   force: ForceChannelSpec = ForceChannelSpec()
class RigConfig:   rig_id: str; rig_sha256: str; roles: tuple[tuple[int, PartRole], ...]; interface: RigInterface
DROP_PATTERNS = (r"^PKG", r"^PACKAGE", r"^DIE", r"^EMC", r"^MOLD", r"^SUBSTRATE", r"^SOLDER", r"^UNDERFILL", r"^CHIP")  # 패키지(이슈 #15)
def suggest_roles(parts: Sequence[RigPart]) -> tuple[tuple[int, PartRole], ...]   # REPLACE 일치 replace, DROP 일치 drop, 나머지 fixed
def frame(axis: ImpactAxis) -> tuple[Vec3, Vec3, Vec3]                              # (e_n, e_a, e_b), §4 표
def to_global(axis: ImpactAxis, origin: Vec3, nab: np.ndarray) -> np.ndarray
def to_canonical(axis: ImpactAxis, origin: Vec3, xyz: np.ndarray) -> np.ndarray
def mount_face(part: RigPart, axis: ImpactAxis) -> float     # bbox의 n 최댓값(장착 기준면 n0)

# domain/chit_spec.py (Q0)
LoadType = Literal["compression", "bending"]; Side = Literal["front", "rear"]
class ElasticSpec:   e_mpa: float; nu: float; rho: float                                      # t/mm^3
class SupportSpec:   thickness_mm: float; width_mm: float; length_mm: float; span_mm: float   # span = a 방향 중심 간격
                     material: ElasticSpec; offset_a_mm: float = 0.0; offset_b_mm: float = 0.0
class PlateSpec:     thickness_mm: float; size_a_mm: float; size_b_mm: float; material: ElasticSpec
                     offset_a_mm: float = 0.0; offset_b_mm: float = 0.0
                     pocket: bool = True; pocket_clearance_mm: float = 0.5                    # rear에서만 의미
class PcbSpec:       thickness_mm: float; size_a_mm: float; size_b_mm: float; material: ElasticSpec
                     offset_a_mm: float = 0.0; offset_b_mm: float = 0.0
class PlacementSpec: offset_a_mm: float = 0.0; offset_b_mm: float = 0.0; rotation_deg: Literal[0, 90] = 0
class TipSpec:       diameter_mm: float; length_mm: float; cap_radius_mm: float | None        # None = 평팁
                     material: ImpactorSpec; offset_a_mm: float = 0.0; offset_b_mm: float = 0.0
                     initial_gap_mm: float = 0.01
                     pin_diameter_mm: float = 0.0; pin_length_mm: float = 0.0                 # 돌출 핀형(§7). 0이면 저장·해시에서 빠짐
class ChitMeshSpec:  fixture_size_mm: float = 1.0; pcb_size_mm: float = 0.5; pcb_min_layers: int = 2
                     pkg_size_mm: float = 0.25; pkg_max_size_n_mm: float = 0.1; min_elements_per_layer: int = 2
                     tip_quadrant_divisions: int = 4; tip_radial_divisions: int = 3; tip_axial_size_mm: float = 1.0
                     tip_core_fraction: float = 0.5; max_aspect_ratio: float = 20.0
                     min_scaled_jacobian: float = 0.2; gap_tolerance_mm: float = 1e-4
                     solid_elform: Literal[1, 2, -1] = 1
class ContactOptions: board: Literal["tied", "automatic"] = "tied"; friction: float = 0.0
class IdPlan:        node: int = 0; element: int = 0; part: int = 0; mid: int = 0; secid: int = 0
                     set: int = 0; contact: int = 0                                          # 0 = 자동
class ChitSpec:      load_type: LoadType; side: Side; supports: SupportSpec | None; plate: PlateSpec | None
                     pcb: PcbSpec; placement: PlacementSpec; tip: TipSpec; mesh: ChitMeshSpec = ChitMeshSpec()
                     contacts: ContactOptions = ContactOptions(); output_dt_s: float | None = None
class RigRecipeDraft: recipe_id: str; rig: RigConfig; package_id: str; chit: ChitSpec; ids: IdPlan = IdPlan(); note: str = ""
class RigRecipe:     recipe_id: str; recipe_hash: str; rig: RigConfig; rig_fixed_sha256: str
                     rig_has_mesh: bool; rig_standin: bool
                     rig_parts: tuple[RigPart, ...]          # fixed 파트만(검사·미리보기·Mock)
                     rig_id_use: tuple[IdUse, ...]; package: PackageSpec; package_geometry_hash: str
                     chit: ChitSpec; ids: IdPlan             # 확정 값, 모든 필드 > 0
                     mesh_fingerprint: str; mesh_checks: tuple[CheckResult, ...]; model_sha256: str
class BoxPart:       name: str; role: Literal["fixture", "board", "layer"]; material: str   # 층 = 재료 키, 그 외 "fixture:<name>"
                     lo: Vec3; hi: Vec3                       # 정준 (n, a, b)
                     window: tuple[float, float, float, float] | None = None   # (a0, a1, b0, b1) 관통 창
class TipPart:       apex_n: float; center_a: float; center_b: float; diameter: float; length: float; cap_radius: float | None
                     pin_diameter: float = 0.0; pin_length: float = 0.0                       # §7
class ChitAssembly:  axis: ImpactAxis; origin: Vec3; boxes: tuple[BoxPart, ...]; tip: TipPart
                     layer_n: tuple[float, ...]; target: Literal["package", "pcb"]; mount_pid: int
def package_geometry_hash(pkg: PackageSpec) -> str
def recipe_hash(rig: RigConfig, rig_fixed_sha256: str, package_geometry_hash: str, chit: ChitSpec, ids: IdPlan) -> str
```

기존 DTO에 기본값 있는 필드만 더한다(Q0).

```python
CaseSpec  + test_recipe_id: str | None = None; test_recipe_hash: str | None = None
JigProfile.kind  Literal에 "chit_impact" 추가
Geometry  + chit: ChitAssembly | None = None
PartInfo.role  Literal에 "fixture", "board", "impactor" 추가
auto_end_time_s: kind "chit_impact"는 compact_impact와 같은 식
```

### 1.3 불변식·해시 입력

1. `package_geometry_hash` = `content_hash({"length_mm", "width_mm", "layers": [(name, thickness_mm, material, bonded_to_below)…]})`. `material_model`은 빠진다(재료 모드는 material.k만 바꾼다).
2. `recipe_hash` = `content_hash({"rig": RigConfig, "rig_fixed_sha256", "package_geometry_hash", "chit": ChitSpec, "ids": 확정 IdPlan})`. `recipe_id`·메쉬 지문·`model_sha256`·검사 결과·시각은 넣지 않는다(파생값, 확정·로드 때 재계산해 비교). 스냅샷 폴더 = `<recipe_hash[:12]>`.
3. `RigConfig.roles`는 rig의 모든 PID를 정확히 한 번 가진다(PID 정렬). `mount_pid`는 `fixed`여야 한다. `replace`·`drop` 파트가 rig의 유일한 장착 파트가 될 수 없다.
4. 생성 파트 ID는 rig의 같은 종류 ID와 겹치지 않고 i8 필드(≤ 99,999,999, set·contact·mid·secid는 i10) 안에 든다.
5. 확정 레시피 폴더는 쓰기 1회. 로드 때 `recipe.json` 재해시 ≠ 폴더 해시 또는 `rig_fixed.k`·`model.k` sha 불일치 → `HASH_MISMATCH`.
6. `impact.chit@1` 케이스는 `test_recipe_id`·`test_recipe_hash`를 모두 가진다. 다른 시험은 둘 다 None.
7. 레시피의 `package_geometry_hash` ≠ 현재 프로젝트 패키지의 값이면 컴파일 오류(재확정 필요).

## 2. 작업 패키지

의존 순서: **G0(Q0) → G1(Q1·Q2·Q3 병렬) → G2(Q4·Q5 병렬) → G3(Q6 GUI)**. 파일 소유는 겹치지 않는다. 새 테스트 파일은 만든 패키지 소유. 각 패키지 완료 기준: 자기 테스트 + `.venv\Scripts\python.exe -m pytest -q` 전체(기존 약 580개 무수정) + `tests/unit/test_layering.py`·`test_module_independence.py`.

| 패키지 | 그룹 | 소유 파일 |
| --- | --- | --- |
| Q0 DTO | 0 | `domain/rig.py`(신규), `domain/chit_spec.py`(신규), `domain/specimens.py`, `domain/tests.py`, `domain/geometry.py`(필드만), `domain/mesh.py`(PartInfo Literal만), `application/ports.py` |
| Q1 시험기 판독·작성 | 1 | `infrastructure/solvers/lsdyna/keyword_reader.py`, `.../rig_writer.py`, `.../standin_rig.py`, `domain/rig_surface.py`, `application/rig_service.py`(모두 신규), `resources/rigs/chit_standin/rig.k`, `tools/make_standin_rig.py`, `tests/fixtures/lsdyna/rig_tet10_small.k` |
| Q2 형상·메쉬 | 1 | `domain/chit_geometry.py`, `domain/chit_mesh.py`(신규) |
| Q3 시험 정의·Mock | 1 | `plugins/test_types/chit_impact.py`(신규), `infrastructure/solvers/mock.py` |
| Q4 LS-DYNA 덱 | 2 | `infrastructure/solvers/lsdyna/chit_deck.py`(신규), `.../deck.py`(분기 1곳), `.../output.py`, `.../provider.py` |
| Q5 레시피·실행 연결 | 2 | `application/rig_recipes.py`(신규), `application/{evaluations,recipe_compiler,pipeline,run_service,project_service,project_templates,publish_service,virtual_test_service}.py`, `bootstrap.py`, `cli.py`, `tests/fixtures/make_project.py`(추가만), `tests/fixtures/chit_project.py`(신규) |
| Q6 GUI | 3 | `ui/**`, `tools/capture_screenshots.py`, `tests/ui/**`, `docs/HANDOVER.md`·`docs/decisions.md`(마지막 1회) |

Q4와 Q5는 Q0 Protocol만 공유한다. Q5의 `confirm`은 `RigKeywordIO.write_model`(Q4 구현)을 포트로 부른다. Q5 단위 테스트는 가짜 IO, model.k 실물 검사는 G2 병합 뒤 `tests/integration/test_chit_end_to_end.py`(Q5 소유)로 돈다.

### Q0 — 공용 DTO·포트 (G0)

§1.2·§1.3 그대로. 추가로 `application/ports.py`:

```python
@dataclass(frozen=True, slots=True)
class RigReadResult: model: RigModel; mesh: RigMesh | None
@dataclass(frozen=True, slots=True)
class RigFixedReport: source_sha256: str; fixed_sha256: str; roles_hash: str
    kept_parts: tuple[int, ...]; dropped: tuple[tuple[str, int, str], ...]   # (종류, ID, 사유) 정렬
class RigKeywordIO(Protocol):
    def read(self, data: bytes, name: str, includes: Mapping[str, bytes] = MappingProxyType({})) -> RigReadResult: ...
    def write_fixed(self, data: bytes, includes: Mapping[str, bytes], config: RigConfig) -> tuple[bytes, RigFixedReport]: ...
    def write_model(self, recipe: RigRecipe, mesh: MeshResult, mid_map: tuple[tuple[str, int], ...]) -> bytes: ...
```

> 시험기 PCB 사용(`ChitSpec.rig_board_pid` > 0): replace PCB가 없고 fixed `PCB*`가 있으면 `default_spec`이 고른다. 지그·PCB를 만들지 않고(`ChitAssembly.rig_board` = 그 파트의 정준 bbox, 메쉬 안 함), 패키지는 그 면에 놓고 `model.k`는 패키지↔시험기 PCB TIED OFFSET과 팁 접촉만 쓴다(k0·k1 생략, 시험기 조립은 `rig_fixed.k` 원본 접촉). 기본값 0은 `recipe_hash`에서 빼서 이전 해시를 유지한다.

`frame`·`to_global`·`to_canonical`·`suggest_roles`·`mount_face`·`package_geometry_hash`·`recipe_hash`는 Q0가 구현한다(순수).

필수 테스트 `tests/unit/test_stage8_dto.py`: 옛 `project.json`(새 필드 없음) decode·기본값; 6개 축의 `frame` 행렬식 +1·직교; `to_global∘to_canonical` 항등(1e-12); `suggest_roles`가 요약본 10파트에서 6534843·6534844·6534847·22·6534850만 replace; `package_geometry_hash`가 `material_model` 변경에 불변·두께 변경에 변함; `auto_end_time_s("chit_impact", 0, 2e-4, 2500, 0.09) == 2e-4 + 3.6e-5`. 완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_stage8_dto.py tests/unit -q`.

### Q1 — 시험기 키워드 판독·rig_fixed 작성·대역 시험기 (G1)

**판독기 `keyword_reader.py`** — `class LsDynaRigIO`(RigKeywordIO의 read·write_fixed, write_model은 `chit_deck.model_text`로 위임: Q4 병합 전엔 `NotImplementedError`).

1. 블록 분할: `*`로 시작하는 줄 = 키워드(대문자화, 뒤 공백 제거), 다음 키워드 전까지 데이터. `$` 줄은 주석(블록에 보존). 원본 줄 바이트·줄끝은 블록에 그대로 둔다.
2. 필드: 줄에 `,`가 있으면 쉼표 자유 형식, 아니면 고정폭(기본 10, `*NODE` = i8+3×e16+2×i8, `*ELEMENT_SOLID` = i8). `*KEYWORD LONG=Y`·키워드 끝 `+`(긴 형식) → `INVALID_INPUT`("긴 형식 미지원").
3. 판독 키워드: `*PART`(제목 줄 + 카드, 블록 안 여러 파트), `*SECTION_SOLID[_TITLE]`, `*MAT_*`(MID·RO·E·PR은 `*MAT_ELASTIC`·`*MAT_RIGID`만, 그 외 None), `*SET_PART_LIST[_TITLE]`, `*SET_NODE_LIST`, `*SET_SEGMENT`(크기만), `*CONTACT_*_ID`(cid·제목, 카드1 ssid·msid·sstyp·mstyp), `*NODE`, `*ELEMENT_SOLID`(한 줄 10×i8, 또는 2카드: `eid pid` / `n1..n10`; 노드 패턴으로 hex8·penta6·tet4·tet10 판별), `*CONSTRAINED_NODAL_RIGID_BODY`(SID), `*CONTROL_*`(이름), `*CONTROL_TERMINATION`(endtim), `*INCLUDE`(상대 이름, `includes`에서 찾고 깊이 ≤ 3, 없으면 `NOT_FOUND`). 나머지 키워드는 보존만. `*PARAMETER`(R·I·C)는 먼저 모아 필드의 `&이름`·`-&이름`을 치환한다(블록은 보존, `*PARAMETER_EXPRESSION`은 계산하지 않고 실수 필드 None + 경고, 이슈 #19).
4. HyperMesh/LS-PrePost 머리 주석: `$HMNAME SETS <sid><name>`은 세트 이름. 요약 표 줄 정규식 `^\$\s+(\d+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+\[\s*(-?[\d.]+),\s*(-?[\d.]+)\]\s+\[\s*(-?[\d.]+),\s*(-?[\d.]+)\]\s+\[\s*(-?[\d.]+),\s*(-?[\d.]+)\]` → 메쉬 없는 파트의 `bbox`(`bbox_source="header"`)·요소·절점 수. `$ MATFIT STANDIN RIG` 줄이 있으면 `standin=True`.
5. `has_mesh` = 모든 파트가 요소를 1개 이상 가짐. 메쉬가 없으면 `id_use`의 node 범위는 `*SET_NODE_LIST`·`*SET_SEGMENT`가 참조한 절점 ID로 채운다. 참조 누락(세트의 PID가 rig에 없음 등)은 `issues`(warning).

**작성기 `rig_writer.py`** — `write_fixed(data, includes, config)`. 결정적 규칙(같은 입력 → 같은 바이트):
1. 머리 `*KEYWORD` + `$ matfit rig_fixed source=<sha256> roles=<roles_hash>`, 끝 `*END`. include는 펼쳐 한 파일로 쓴다.
2. 제외 파트(`replace`·`drop`)의 `*PART` 항목, 그 파트 요소 줄(2카드는 두 줄) 삭제. 절점은 참조 요소가 모두 삭제된 것만 삭제(요소가 참조하지 않는 절점은 유지).
3. `*SET_PART_LIST`에서 제외 PID 삭제, 비면 세트 삭제. `*SET_NODE_LIST`·`*SET_SEGMENT`에서 삭제 절점 항목 제거, 비면 삭제. 삭제·부재 세트(또는 type 3 제외 PID)를 참조하는 `*CONTACT_*`·`*CONSTRAINED_NODAL_RIGID_BODY` 삭제. 요약본의 `391 BGA_BLR`처럼 rig에 없는 파트만 가진 세트도 같은 규칙으로 삭제된다.
4. `OWNED_KEYWORD_PREFIXES` 블록 삭제(종료 시간·출력은 case.k가 소유). 그 밖 `*CONTROL_*`, 모든 `*MAT_*`·`*SECTION_*`(미사용이어도 무해)는 바이트 그대로.
5. 삭제는 모두 `RigFixedReport.dropped`에 (종류, ID, 사유)로 남긴다. `roles_hash = content_hash(config.roles)`.
6. **시험기 밑면 구속**(2026-12-29): `interface.base_fix`의 fixed 파트마다 밑면(전역 z 최소면, 허용차 1e-3 mm) 절점을 이름 붙은 `*SET_NODE_LIST_TITLE`(`SUPPORT_BOTTOM_FIX_ALL`, `STAGE_BOTTOM_FREE_X`)로 묶고 `*BOUNDARY_SPC_SET` 한 줄씩을 `*END` 앞에 더한다. all = 6자유도, slide = 충격 축 병진만 0. 두 파트가 나눠 쓰는 절점은 더 많이 고정하는 세트에만 넣는다. 세트 번호 `interface.base_sets`는 시험기 세트 최대 번호 다음부터이고, 새로 만드는 파트의 번호는 이것도 피한다(`used_ids` → `resolve_ids`·`id_range` 검사). 세트 번호가 없는 설정(절점마다 `*BOUNDARY_SPC_NODE`를 쓰던 첫 판)으로 확정한 레시피는 재확정을 알린다. 값은 `RigService`가 채운다(이름 SUPPORT = all, STAGE = slide, 강체 재료 제외, 원본·include에 `*BOUNDARY_SPC`가 있으면 비움). 예전에 저장한 설정도 읽을 때 채우고, `set_interface`·설정 맞춤으로는 바뀌지 않는다. 비면 저장·해시·rig_fixed.k가 예전과 같다.

**`domain/rig_surface.py`**: `boundary_scene(mesh: RigMesh, pids, max_faces=300_000) -> RigScene` — 요소 면 중 한 번만 나오는 면(정렬 절점 키), tet10은 꼭짓점 4개만. 초과 또는 메쉬 없음 → 파트 bbox 상자만.

**`application/rig_service.py`**

```python
@dataclass(frozen=True, slots=True)
class RigRecord: model: RigModel; config: RigConfig; rig_ref: ArtifactRef
class RigService:
    def __init__(self, files: ProjectFiles, io: RigKeywordIO) -> None
    def import_rig(self, source: Path, rig_id: str, includes: Sequence[Path] = ()) -> RigRecord
        # ID 형식·중복 → INVALID_INPUT. 원본 바이트 보존, 역할 = suggest_roles, 인터페이스 기본:
        # axis "-x", mount_pid = 이름 POP_BODY 파트(없으면 fixed 중 bbox n 최댓값이 가장 큰 파트… 동률 작은 PID),
        # mount_center = replace 파트 중 PCB* bbox 중심(없으면 mount 파트 bbox 중심), force = 제목 "SENSOR" 포함 TIED 접촉 cid(없으면 contact="tip")
    def list(self) -> tuple[RigRecord, ...]
    def get(self, rig_id: str) -> RigRecord
    def set_roles(self, rig_id: str, roles: Mapping[int, PartRole]) -> RigRecord   # 병합. 모르는 PID·역할, mount가 fixed 아님 → INVALID_INPUT
    def set_interface(self, rig_id: str, interface: RigInterface) -> RigRecord     # mount_pid 존재·fixed, force rig cid 존재
    def scene(self, rig_id: str, roles: tuple[PartRole, ...] = ("fixed",)) -> RigScene
```

**대역 시험기**: `standin_rig.py`의 `standin_rig_text(element_size_mm: float = 10.0) -> str` — 요약본의 10파트(PID·이름·SECID·MID·bbox)를 축 정렬 상자 Hexa(축마다 `max(1, ceil(길이/크기))`, 0.8 mm PCB는 2층)로, 요약본의 `*MAT`·`*SECTION`·`*SET_*`·`*CONTACT`·`*CONSTRAINED_NODAL_RIGID_BODY`·`*CONTROL_*`·`*DATABASE_*` 블록을 그대로 복사하고, 머리 요약 표와 `$ MATFIT STANDIN RIG v1`을 넣는다. 절점 ID 1부터, 요소 ID 1부터(rig 원본과 다름을 주석에 명시). `tools/make_standin_rig.py`가 `resources/rigs/chit_standin/rig.k`를 쓴다(커밋, 300 KB 이하).

필수 테스트
- `tests/unit/test_keyword_reader.py`: 요약본 판독 → 10파트 이름·PID·SECID·MID, `has_mesh False`, bbox header값(PCB x −3.01..−2.21), 접촉 cid {101, 109, 110, 111, 391}, `end_time_s == 2.6e-4`, MID 6534843 `e == 250000`; 쉼표 형식 `*NODE`; `rig_tet10_small.k`(tet10 2카드 1개 + hex8 1개) 요소 종류; 긴 형식 거부; 깨진 숫자 → `INVALID_INPUT`(줄 번호 detail).
- `tests/unit/test_rig_writer.py`: 대역 rig + 기본 역할 → 제외 파트 요소·전용 절점 없음, 세트 16·23 삭제, 접촉 110·111·391 삭제, 101·109 유지, `*CONTROL_TERMINATION`·`*DATABASE_*` 없음, `*CONTROL_HOURGLASS` 바이트 동일; 두 번 작성 바이트 동일; 결과를 다시 판독하면 fixed 파트 요소 수 원본과 같음; `dropped` 내용.
- `tests/unit/test_standin_rig.py`: `standin_rig_text()` == 리소스 파일 바이트; 판독 bbox가 요약본 표와 0.01 mm 이내; `standin True`.
- `tests/unit/test_rig_surface.py`: 상자 1개 Hexa 경계면 수 = 6·면 분할; tet4 1개 → 삼각형 4개; 한도 초과 → 상자.
- `tests/integration/test_rig_service.py`: 가져오기 → 원본 sha 보존·`rig.json`; 기본 인터페이스(mount POP_BODY 10011, force cid 109); `set_roles` 오류 3종; 요약본 가져오기 → `has_mesh False`, scene은 상자만.

완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_keyword_reader.py tests/unit/test_rig_writer.py tests/unit/test_standin_rig.py tests/unit/test_rig_surface.py tests/integration/test_rig_service.py -q` + 전체.

### Q2 — CHIT 형상·Hexa 메쉬·검사 (G1, 순수 domain)

```python
# domain/chit_geometry.py
def default_spec(rig_parts: Sequence[RigPart], config: RigConfig, load_type: LoadType, side: Side,
                 materials: Sequence[RigMaterial] = ()) -> ChitSpec
def validate_chit(spec: ChitSpec, pkg: PackageSpec) -> tuple[Issue, ...]
def build_assembly(config: RigConfig, rig_parts: Sequence[RigPart], spec: ChitSpec, pkg: PackageSpec) -> ChitAssembly
def chit_geometry(recipe: RigRecipe, setup: TestSetup) -> Geometry
# domain/chit_mesh.py
def resolve_ids(requested: IdPlan, counts: Mapping[str, int], use: Sequence[IdUse]) -> IdPlan
def mesh_chit(asm: ChitAssembly, spec: ChitMeshSpec, ids: IdPlan, rig_use: Sequence[IdUse],
              rig_parts: Sequence[RigPart]) -> tuple[MeshResult, IdPlan]      # checks 포함
def part_volume(mesh: MeshResult, part_id: int) -> float
```

규칙
1. `default_spec`: replace 파트 bbox를 정준 좌표로 바꿔 초기값. JIG_SUPPORT* 2개 → 두께 = n 폭, 폭 = a 폭, 길이 = b 폭, span = a 중심 간격, 오프셋 = 중심 − mount_center. BENDING_JIG → 받침판. PCB* → PCB. TIP* → 지름 = `round(max(a폭, b폭), 3)`, 길이 = n 폭, `cap_radius_mm = 100.0`, gap = 팁 n 최솟값 − 대상면 n. 재료 = 그 파트 MID의 `*MAT_ELASTIC`(없으면 Al 7.0e4/0.33/2.7e-9). 팁 재질 = `ImpactorSpec("aluminum")`. 요약본에서 두께 5.0, span 40.0, PCB 0.8, 팁 지름 20.0이 나와야 한다.
2. 적층(정준 n, n0 = `mount_face`): compression = 받침판 [n0, n0+t_p] → PCB [n0+t_p, +t_pcb]. bending = 지지 2개 [n0, n0+t_s] → PCB [n0+t_s, +t_pcb]. front = 패키지 [PCB 앞면, +H], 대상 = 패키지 최상층. rear = 패키지 [PCB 뒷면 − H, PCB 뒷면], 대상 = PCB 앞면. rear·compression은 받침판에 관통 창(패키지 외곽 + clearance)을 낸다(`pocket=False`이면 오류: 패키지가 받침판과 겹침). rear·bending은 `H ≤ t_s − gap_tol`이어야 한다.
3. 패키지 층은 순서를 뒤집지 않는다: `layers[0]`이 PCB에 붙는 층. §4 변환을 쓴다.
4. 팁: 축 = n, 중심 = 패키지 중심 + 팁 오프셋, 앞 끝(apex) = 대상면 + `initial_gap_mm`.
5. `chit_geometry`: `Geometry(package_id, test_id, orientation=spec.side, layers=pkg.layers, layer_z=0..H 누적, length/width=패키지, jigs=(), initial_gap_mm=gap, flexure=FlexureGeometry(span, 패키지 폭, H), jig=setup.jig, chit=asm)`. span = bending은 지지 안쪽 간격(span − width), compression은 PCB `size_a_mm`(참고값).
6. 메쉬(정준 좌표에서 만들고 끝에 `to_global`): 상자 파트는 축 정렬 구조 격자(크기 = 부품별 요소 크기, 축마다 최소 1, PCB는 n 방향 `pcb_min_layers` 이상), 창은 해당 셀 제거(창 경계를 격자선에 포함). 패키지는 `mesh_hexa`와 같은 층 규칙(`bonded_to_below` → 절점 공유, 아니면 분리, 층당 `min_elements_per_layer`, n 크기 ≤ `pkg_max_size_n_mm`). 파트끼리 절점은 공유하지 않는다(접촉으로 연결).
7. 팁: butterfly O-grid. 중심 정사각형(반대각 = `tip_core_fraction`·r, `q×q` 요소) + 링 4개(`q × tip_radial_divisions`), 축 방향 `ceil(L / tip_axial_size)`. 앞면 절점 n = apex + (R − √(R² − ρ²)), 뒤로 선형 보간(평팁은 0). `q`는 2 이상.
8. ID: 기본 기저 node·element 90,000,001, part·mid·secid·set 9,000,001, contact 9,001. 겹침 판정은 node·element = 범위, 그 밖 = 실제 ID 집합. 겹치면 rig 최대값 위 다음 1,000,000 배수 + 1(contact 1,000 배수 + 1). 넘치면 `MESH_INVALID`. 파트 순서·번호: 상자 파트(지지 L·R | 받침판, PCB, 층 아래→위) 다음 팁. MID: 층 재료 = `mid + j`(재료 키 정렬), 고정구·PCB·팁 = `mid + 100 + k`. 세그먼트 세트 `package_bottom` = set+0, `tip_front` = set+1, 절점 세트 `tip_history`(뒷면 중심 절점 1개) = set+2.
9. 검사(`CheckResult` 이름 고정): `scaled_jacobian ≥ min`, `aspect_ratio ≤ max`, `id_range`, `tie_gap`(지지·받침판–장착면, PCB–지지·받침판, 패키지 바닥–PCB의 n 간격 |Δ| ≤ tol), `tip_gap`(|apex − 대상 − gap| ≤ tol), `penetration`(생성 파트끼리: 상자 내부 겹침 깊이 > tol, 팁은 원기둥), `rig_clearance`(생성 파트 bbox와 fixed rig 파트 bbox 겹침 깊이 > tol, 장착 파트와 면 접촉은 허용), `rear_clearance`(rear에서 패키지–장착면·받침판 간격 ≥ tol).

필수 테스트
- `tests/unit/test_chit_geometry.py`: 요약본(rig 판독 대신 `RigPart` 직접 생성) `default_spec` 값; 4조건(compression/bending × front/rear) 적층 좌표; rear·bending H 초과 오류; `rotation_deg=90`이 a·b 치수 교환; `validate_chit` 음수·0 치수·`q` 홀수 아님/1 오류.
- `tests/unit/test_chit_mesh.py`: 4조건 × 축 {−x, +z} 모두 `ok`, 최소 scaled Jacobian > 0(적절 회전 보존); 같은 입력 두 번 → `fingerprint` 동일; 팁 체적이 해석값(원기둥 − 구면 캡)과 1% 이내; 창 셀 없음; ID 기저가 rig ID와 겹치면 이동, 넘치면 `MESH_INVALID`; 패키지를 PCB 안으로 0.05 mm 밀면 `penetration` 실패; gap 변경이 `tip_gap`에 반영.

완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_chit_geometry.py tests/unit/test_chit_mesh.py tests/unit/test_layering.py -q` + 전체.

### Q3 — 시험 정의 `impact.chit@1`·Mock 대리 모델 (G1)

**`plugins/test_types/chit_impact.py`**: `JIG_PROFILES = {"jig.chit@1": JigProfile("jig.chit@1", "chit_impact", 1.0, 1.0, 1.0, initial_gap_mm=0.0)}`(자리표시: 실제 치수는 레시피). `validate`: `validate_case`(load 키 `velocity`·`mass`·`end_time` 양수) + `test_recipe_id` ID 형식 + `test_recipe_hash` 64자 hex + `impactor is None`(재질은 레시피) + `jig_overrides == ()`. `setup`: `LoadSpec("initial_velocity", v, end, impactor_mass_t=mass)`, 채널 `contact_force`·`impactor_displacement`(dt = end/1000), `flexure=None`. `profile`: `impact.compact@1`과 같은 곡선·지표. 레시피 존재·해시는 컴파일러(Q5)가 본다.

**Mock** (`mock.py`): `_TESTS`에 `impact.chit@1`. `_deck_payload`는 `geometry.chit`이 있을 때만 `"chit": {asm, recipe_hash, rig_has_mesh}` 키를 더한다(기존 payload 바이트 불변). `_respond`에서 `kind == "chit_impact"`면 `_respond_chit`:
- 대상 재료: front = 패키지 최상층 재료 필드 `e`(`pr` 없으면 0.3), rear = PCB `ElasticSpec`. 팁: 강체면 순응도 0, 아니면 프리셋/사용자 E·ν. `E* = 1/((1−ν_t²)/E_t + (1−ν_s²)/E_s)`.
- 접촉 강성 `k_c = 2·E*·a`, `a = D/2`(평팁) 또는 `min(D/2, √(R·0.01))`.
- 보드 강성: compression·front = 직렬 축 강성 Σ t_i/(E_i·A) (층 + PCB + 받침판, A = 패키지 면적), compression·rear = PCB + 받침판(A = π a²), bending = `48·(E_pcb·b_pcb·t³/12 + EI_pkg)/S³`(S = 지지 안쪽 간격, `EI_pkg`는 `_bending_ei`와 같은 식).
- `k = 1/(1/k_c + 1/k_b)`, 반정현 F–t·F–δ는 기존 충격 식, 파손 변위 = `min(mxeps)·S²/(6H)`(compression은 `min(mxeps)·H`).

필수 테스트
- `tests/unit/test_chit_plugin.py`: 정상 케이스 setup; 레시피 id·hash 누락·형식, impactor 지정, jig_overrides 지정 각 `INVALID_INPUT`.
- `tests/unit/test_mock_chit.py`(`_respond` dict 입력): 결정성; 피크 ∝ v0; PCB 두께↑ → bending 피크↑; 강체 팁 피크 > 알루미늄; compression 피크 > bending(같은 치수); 비-chit 입력 결과가 기존 값과 바이트 동일.

완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_chit_plugin.py tests/unit/test_mock_chit.py tests/unit/test_mock_solver.py -q` + 전체.

### Q4 — LS-DYNA 덱 (G2, Q1·Q2 뒤)

`deck.py`의 `LsDynaDeckBuilder.build` 첫머리에 `if case.geometry.chit is not None: return chit_deck.build(self._files, self._encoder, case, request, target)` 한 줄만 더한다. 기존 경로·golden(`three_point_small.k`, `impact_urethane_small.k`) 바이트 불변.

```python
# chit_deck.py
def model_text(recipe: RigRecipe, mesh: MeshResult, mid_map: tuple[tuple[str, int], ...]) -> str
def case_text(case: SimulationCase, recipe: RigRecipe, request: OutputRequest) -> str
def output_mapping(case: SimulationCase, recipe: RigRecipe) -> OutputMapping
def build(files, encoder, case: SimulationCase, request: OutputRequest, target: WorkspaceRef) -> DeckRef
```

1. `main.k` = `*KEYWORD`, `*INCLUDE` rig_fixed.k, model.k, case.k, material.k 순, `*END`. 잡 폴더면 rig_fixed.k는 `runs/<run>/models/rig-<sha12>/`(없을 때만 복사, sha 확인), model.k는 `runs/<run>/models/m-<key12>/`(기존 공유 규칙). 아니면 대상 폴더에 둔다.
2. `model.k`(레시피만 의존; 케이스·후보 무관): `*NODE`, `*ELEMENT_SOLID`, `*SECTION_SOLID`(secid, `solid_elform`), `*PART`(층 = mid_map, 고정구·PCB·팁 = mid+100+k), 고정구·PCB `*MAT_ELASTIC_TITLE`, 생성 `*SET_PART_LIST`(set+100부터), `*SET_SEGMENT`(package_bottom, tip_front), `*DATABASE_HISTORY_NODE`(tip_history), 접촉 `_ID`(cid = contact+k): k0 `TIED_SURFACE_TO_SURFACE`(지지/받침판 ↔ mount 파트 세트), k1 PCB ↔ 지지/받침판(`board` 선택: TIED 또는 `AUTOMATIC_SURFACE_TO_SURFACE`), k2 `TIED_SURFACE_TO_SURFACE_OFFSET`(package_bottom ↔ PCB), k3 `AUTOMATIC_SURFACE_TO_SURFACE`(tip_front ↔ 대상 파트 세트: 패키지 층 + PCB), k4~ 비접합 층 사이 AUTOMATIC. 80자·탭 검사.
3. `case.k`: `*CONTROL_TERMINATION`(end_time), `*DATABASE_RCFORC`·`*DATABASE_NODOUT`·`*DATABASE_GLSTAT`(dt = `output_dt_s` 또는 요청 dt), 팁 재료(강체 `*MAT_RIGID` ro = m/V, E·ν = 강; 변형체 `*MAT_ELASTIC` ro = m/V, hourglass 규칙은 stage7과 같음 → `*HOURGLASS`), 초기속도(강체 `*INITIAL_VELOCITY_RIGID_BODY`, 변형체 `*INITIAL_VELOCITY_GENERATION` styp 2), 속도 벡터 = v0 × 충격 방향 단위벡터.
4. 출력 매핑: `contact_force` = `ChannelMap("contact_force", "rcforc", cid, force.component, force.sign)`(cid = rig cid 또는 k3).
   `force.contact == "section"`(이슈 #24, 2026-12-14부터 기본)이면 model.k에 센서 파트 하나만 담은 `*SET_PART_LIST`(sid = ids.set + 4)와
   `*DATABASE_CROSS_SECTION_PLANE_ID`(csid 1, 평면 = 시험기 원본 단면 또는 센서 bbox 중심·법선 e_n), case.k에 `*DATABASE_SECFORC`(binary 3)를 넣고
   `ChannelMap("contact_force", "secforc", 1, component, force.sign × (−sign(n_c)))`로 binout `/secforc`를 읽는다(단면력 인장 양 가정 → 압축 하중 양, 실파일 미검증). `impactor_displacement` = nodout tip_history, 성분 = 충격 축, 부호 = 충격 방향이 음이면 −1. 곡선 이름은 `impact.compact@1`과 같다.
5. `model_text` sha ≠ `recipe.model_sha256` → `HASH_MISMATCH`. rig 메쉬 없음 → `INVALID_INPUT`("시험기 메쉬 없음 — LS-DYNA 실행 불가"). `deck_meta.json`에 `recipe_id`·`recipe_hash`·`rig_fixed_sha256` 추가.
6. `provider.py`: `_TESTS`에 `impact.chit@1`. `output.py`: rcforc·nodout의 `x`·`y` 성분 판독(합성 fixture 기준, 실파일 미검증 문구 유지). `keyword_reader.LsDynaRigIO.write_model`이 `model_text`를 부른다.

필수 테스트 `tests/unit/test_lsdyna_chit_deck.py`(대역 rig + Q2 메쉬로 만든 `RigRecipe` fixture): include 순서; 모든 줄 ≤ 80자; 생성 ID가 rig 판독 ID와 겹치지 않음; 두 케이스(v0·질량 다름)·두 후보에서 `model.k` 바이트 동일, `case.k`만 다름; 팁 ro×V = 질량(카드에 찍힌 10자 ro 기준 상대 1e-4); material.k MID = mid 기저부터; rcforc 매핑 cid 109·성분 x; `model.k` 변조 레시피 → `HASH_MISMATCH`; 메쉬 없는 rig → `INVALID_INPUT`; 기존 `test_lsdyna_deck*.py` 무수정 통과.

완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_lsdyna_chit_deck.py tests/unit/test_lsdyna_deck.py tests/unit/test_lsdyna_deck_impactor.py -q` + 전체.

### Q5 — 레시피 확정·컴파일·실행 연결 (G2, Q1·Q2·Q3 뒤)

```python
# application/rig_recipes.py
@dataclass(frozen=True, eq=False, slots=True)
class ChitPreview: draft: RigRecipeDraft; assembly: ChitAssembly; mesh: MeshResult; ids: IdPlan
    checks: tuple[CheckResult, ...]; rig_scene: RigScene; ok: bool
@dataclass(frozen=True, slots=True)
class RecipeSummary: recipe_id: str; confirmed: tuple[str, ...]; latest_hash: str | None; has_draft: bool
class RigRecipeService:
    def __init__(self, files: ProjectFiles, rigs: RigService, io: RigKeywordIO, projects: ProjectService) -> None
    def list(self) -> tuple[RecipeSummary, ...]
    def new_draft(self, recipe_id: str, rig_id: str, package_id: str, load_type: LoadType, side: Side) -> RigRecipeDraft
    def save_draft(self, draft: RigRecipeDraft) -> ArtifactRef          # validate_chit + 역할 검사 오류면 INVALID_INPUT
    def draft(self, recipe_id: str) -> RigRecipeDraft
    def generate(self, draft: RigRecipeDraft) -> ChitPreview              # 쓰기 없음
    def confirm(self, recipe_id: str) -> RigRecipe                        # 검사 실패 → MESH_INVALID(issues)
    def confirmed(self, recipe_id: str, recipe_hash: str | None = None) -> RigRecipe   # None = 최신 확정
def load_recipe(files: ProjectFiles, recipe_id: str, recipe_hash: str) -> RigRecipe   # §1.3-5 검사
def card_context_for(base: CardContext, recipe: RigRecipe | None) -> CardContext
    # None → base. chit → mid_map 값을 recipe.ids.mid + j로, mid_range = (mid, mid+99)
```

1. `confirm`: `rig_fixed.k` 작성(`io.write_fixed`) → `generate` → `ok` 아니면 오류 → `recipe_hash` → 같은 해시 폴더가 있으면 확정 목록만 맞추고 그대로 반환(stage27c §3.2) → `model.k` = `io.write_model(recipe, mesh, card_context_for(...).mid_map)` → 폴더 원자 작성(`recipe.json`은 마지막).
2. `ProjectService.link_rig_recipe(case_ids, recipe_id, recipe_hash=None) -> ProjectManifest`: 최신(또는 지정) 확정 해시를 케이스에 고정. `impact.chit@1`이 아니면 `INVALID_INPUT`. `apply_auto_end_time`은 chit 케이스에 레시피 팁 gap을 쓴다.
3. 컴파일러: `RunPlan + rig_recipes: tuple[RigRecipe, ...] = ()`(recipe_hash 정렬, plan_hash 입력). chit 케이스마다 `load_recipe`; 오류(`INVALID_INPUT` 경로 `cases.<id>.test_recipe`): 미확정·없음(`NOT_FOUND`), 패키지 형상 해시 불일치, 케이스 `orientation ≠ side`, 레시피 rig sha ≠ 현재 `rig.json` sha(경고만: 스냅샷이 자립). `rig_has_mesh False`: solver `lsdyna@1` → 오류, 그 밖 → warning Issue `chit.rig_mesh_missing`.
4. `ModelBuilder(registry, package, mesh_spec, rig_recipes: Mapping[str, RigRecipe] = MappingProxyType({}))`(스냅샷의 (recipe_id, recipe_hash)로 찾는다, stage27c §3.2). `setup.jig.kind == "chit_impact"`면 `chit_geometry` + `mesh_chit(…, recipe.ids, …)`, 지문 ≠ `recipe.mesh_fingerprint` → `HASH_MISMATCH`. 캐시 키에 recipe_hash. 다른 시험은 지금 그대로.
5. `pipeline`(model_only·recipe), `run_service.model_preview`, `publish_service`(flexure는 `ModelBuilder` 결과에서)가 `plan.rig_recipes`를 넘기고 요청별 `card_context_for`를 쓴다. `ModelPreview + rig_scene: RigScene | None = None`. `VirtualTestService`는 chit 케이스 → `INVALID_INPUT`("S9 미지원").
6. 템플릿 `chit_impact`(`TEMPLATE_IDS`에 추가): `create_project(..., rig_source: Path | None = None, rigs=None, recipes=None)` — 대역 rig 가져오기(`chit_standin`) → 초안 `chit_rear_comp`(compression·rear) 확정 → 패키지 `pkg_pop` 14×14 mm(die 0.2, emc 0.3), 케이스 `chit_25`(v 2500, m 5.6e-6, end 2.6e-4)·`chit_32`(v 3200) 연결, 레시피 YAML 1단계 `emc.static_e`. `bootstrap`: `App.rigs`, `App.rig_recipes`, `App.standin_rig: Path`, `LsDynaRigIO` 조립, 두 provider 등록 변경 없음. CLI: `matfit rig import PATH --id ID`, `matfit rig roles ID PID=ROLE…`, `matfit recipe-chit confirm ID`. (D3b 뒤 이 명령은 없다 — `matfit recipe-combo confirm --kind rig METHOD [--package P …]`, stage18d3 §5.1.)

필수 테스트
- `tests/unit/test_rig_recipes.py`(가짜 IO): 해시가 recipe_id·시각에 무관; 같은 초안 재확정 → 같은 폴더·쓰기 없음; 치수 변경 → 새 폴더; 스냅샷 `recipe.json` 변조 → `HASH_MISMATCH`; `card_context_for` 값.
- `tests/integration/test_chit_mock_run.py`: 템플릿 프로젝트 → Mock 레시피 실행 성공, warning `chit.rig_mesh_missing` 없음(대역 rig은 메쉬 있음); 모든 잡이 같은 `model_id`; 미확정·패키지 변경·orientation 불일치 컴파일 오류; 요약본 rig으로 만든 레시피 → Mock은 warning 후 성공, `local_dyna` 프로필은 오류; model_only 성공·`model_summary.json`; 제출 뒤 초안 수정해도 워커는 동결 플랜으로 성공.
- `tests/integration/test_chit_end_to_end.py`(G2 병합 뒤): 확정 스냅샷에 `model.k`·`rig_fixed.k` sha 일치; `LsDynaDeckBuilder`로 잡 덱 2개 → model.k 공유 경로 하나, rig 사본 하나; `tests/fixtures/fake_lsdyna.py` 실행기로 rcforc 판독까지.
- 기존 `test_run_two_stage`, `test_determinism`, `test_resume`, `test_snapshot_plan`, `test_project_templates` 무수정 통과(템플릿 수 증가는 새 파일에서 확인).

완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_rig_recipes.py tests/integration/test_chit_mock_run.py tests/integration/test_chit_end_to_end.py tests/integration -q` + 전체.

### Q6 — GUI (G3, 마지막)

UI는 `App` 서비스만 호출한다(기존 독립성 규칙). 새 파일 `ui/pages/chit_panel.py`, `ui/chit_model.py`(Qt import 금지: 초안 ↔ 폼 값 변환·즉시 검사).

| 위치 | 위젯 | 호출 |
| --- | --- | --- |
| "2. PKG·지그 모델" 탭 안 서브탭 "시험기(CHIT)" | [시험기 가져오기](.k 선택) → 파트 표(PID·이름·요소 수·bbox·bbox 출처·역할 콤보), "메쉬 없음 — 검토만 가능, 실행 불가"/"대역 시험기" 배지, 인터페이스(축·장착 파트·중심·힘 채널) | `rigs.import_rig/set_roles/set_interface` |
| 같은 서브탭 | 레시피 선택·새로 만들기, load_type·side, 지지/받침판/PCB/배치/팁/메쉬 칸, [형상·메쉬 생성] → `MeshViewer`(fixed rig 회색 면 또는 상자, 생성 파트 색), 검사 표, [시험 레시피 확정](검사 통과 시만) | `rig_recipes.new_draft/save_draft/generate/confirm` |
| "4. 절차" 탭 | 케이스 표에 "시험 레시피" 열(chit 케이스만 콤보: 확정본 `id@hash8`, 새 확정본 있으면 표시) | `link_rig_recipe` |

- `mesh_view.MeshViewer.set_preview(preview)`가 `preview.rig_scene`이 있으면 회색으로 먼저 그린다(`part_colors`에 역할 `fixture`·`board`·`impactor` 색 추가).
- 캡처: `02c_chit_rig.png`(파트 표), `02d_chit_mesh.png`(3D), `04b_chit_link.png`. 템플릿 `chit_impact`로 만든 프로젝트 사용.

필수 테스트 `tests/ui/test_chit_panel.py`: 대역 rig 가져오기 → 표 10행·기본 역할; 역할 콤보 변경 저장; 생성 → 뷰어에 회색 파트·검사 전부 통과; 확정 버튼 → 확정 목록 1개; 절차 탭에서 연결 → 케이스 hash 설정; 요약본 가져오기 → 배지 표시. `tests/ui/test_chit_model.py`: 폼 값 ↔ 초안 왕복. 기존 UI 테스트 무수정. 완료 명령: `.venv\Scripts\python.exe -m pytest tests/ui -q` + 전체 + `tools\capture_screenshots.py`.

## 3. 기존 계약과의 호환

| 항목 | 변경 | 호환 규칙 |
| --- | --- | --- |
| `CaseSpec`, `Geometry`, `JigProfile.kind`, `PartInfo.role`, `RunPlan`, `ModelPreview` | 기본값 있는 필드·Literal 값 추가 | 옛 JSON은 기본값 decode. chit 없는 플랜의 `plan_hash`는 새 필드 기본값만큼 달라질 수 있으나 옛 실행 재개는 동결 플랜 원본 dict 해시(stage7 H3)로 통과 |
| 레시피 v1 스키마 | 변경 없음 | chit은 케이스·프로젝트 쪽 정보 |
| 덱 | chit만 새 경로 | 3점·4점·소형충격 `model.k`·golden 바이트 동일. Mock payload는 chit일 때만 키 추가 |
| `ModelBuilder`·`EvalRequest.card_context` | 레시피 매핑·요청별 컨텍스트 | 레시피 없으면 지금과 같은 키·MID |
| 템플릿 | `chit_impact` 추가 | 기존 3종 값 불변 |
| 테스트 | 기존 약 580개 | 수정 금지. 새 테스트는 별도 파일 |

## 4. 좌표·단위 규약

- 단위 ton-mm-s-N-MPa(README §2). 질량 g → t(5.6 g = 5.6e-6 t), 속도 m/s → mm/s(2.5 → 2500)는 UI·템플릿 입력 경계에서만.
- 정준 프레임 (e_n, e_a, e_b), e_n = −(충격 방향). 모두 오른손계(행렬식 +1):

| 충격 축 | e_n | e_a | e_b |
| --- | --- | --- | --- |
| −x (기본) | +x | +y | +z |
| +x | −x | +y | −z |
| −y | +y | +z | +x |
| +y | −y | +z | −x |
| −z | +z | +x | +y |
| +z | −z | +x | −y |

- 원점 = 장착 중심을 장착 기준면(n0 = `mount_face`)에 투영한 점. 전역 = 원점 + n·e_n + a·e_a + b·e_b.
- 패키지 국소 좌표(x 길이, y 폭, z 적층, z=0 = `layers[0]` 바닥, 중심 (L/2, W/2)) → 정준: front `n = n_PCB앞 + z, a = a_c + (x − L/2), b = b_c + (y − W/2)`, rear `n = n_PCB뒤 − z, a = a_c + (x − L/2), b = b_c − (y − W/2)`. `rotation_deg=90`은 먼저 z축 +90°(x→y, y→−x). 모든 변환은 적절 회전이라 Hexa 절점 순서·Jacobian 부호가 보존된다(반사 금지, 테스트로 확인).
- 층 적층 방향은 항상 충격 축과 평행: front는 바깥(+n, 팁 쪽)으로, rear는 안쪽(−n, 장착면 쪽)으로 쌓인다.
- 출력 부호: 힘은 `ForceChannelSpec.sign`(압축 양수가 되게 사용자가 지정, 기본 +1), 변위는 충격 방향 이동이 양수.

## 5. 위험·미검증

| 항목 | 내용 | 대응 |
| --- | --- | --- |
| 원본 rig 실행 | 9 MB 원본·솔버 없음. 대역 rig은 상자 Hexa라 강성·질량 분포가 다르다 | 사내에서 빈 지그 2.5·3.2 m/s F–t를 원본 rig_fixed + 생성 파트로 재현해 밴드 비교 |
| 시험 조건 형상 | compression = 받침판만, bending = 지지만, rear·compression = 받침판 윗면 홈(깊이 = 패키지 높이 + 음각 오프셋)으로 정함. 원본은 BENDING_JIG와 지지가 같은 공간에 겹쳐 TIED(111) — 실제 지그 형상(포켓·홈)을 모름 | 사내 도면과 홈 치수(`groove_width_mm`, `groove_offset_mm`) 비교 |
| 질량 → 밀도 | 질량을 팁 밀도로 맞추므로 실제 길이가 다른 충격체의 파동 전파와 다름 | 질량별 팁 길이 레시피를 따로 확정하는 운용 권장 |
| rcforc ID·부호 | `_ID` 접촉의 rcforc가 cid로 나오는지, TIED 센서 접촉 힘 부호 | 실파일 1건으로 `ForceChannelSpec` 확정 |
| secforc 부호·변수명 | binout `/secforc` ids·x_force 이름, 단면력 부호(인장 양 가정) | 실파일 1건으로 확인 |
| rig_fixed 정리 | 제외 파트 참조 접촉·세트 삭제가 원본 의도(예 391 패키지 TIED)와 다를 수 있음 | `RigFixedReport.dropped`를 GUI에 표시, 검토 후 확정 |
| 간섭 검사 | rig 파트와의 간섭은 bbox 기준(보수적이지 않음: 오목 형상 rig 파트 안쪽 겹침을 놓침) | rig 메쉬가 있으면 절점 포함 검사로 강화(후속) |
| 제어 카드 | rig의 `*CONTROL_*`(Hourglass ihq 5 등)를 생성 파트에도 적용 | 생성 파트 elform·hourglass를 실해석으로 확인 |
| 요약본 판독 | 요약 표 형식은 Gemini 생성 주석 하나뿐 | 정규식 실패 시 bbox 없음(warning)으로 진행 |

## 6. 범위 밖과 사유

| 항목 | 사유 |
| --- | --- |
| 실제 원본 rig 실행 검증 | 파일·솔버·라이선스 없음 |
| STEP/IGES CAD 가져오기 | 상용 CAD 커널 없이 B-rep 판독·메싱 불가. 파라미터 형상으로 대체 |
| 생성 파트 TET 메싱 | 생성 형상이 상자·원기둥이라 Hexa로 충분. rig의 TET은 판독·포함만 |
| JH-1 등 취성 재료 모델 | 재료 모델 플러그인 과제로 기록만(`plastic_erosion@1` 유지) |
| S9 설계안 비교의 chit 케이스 | v1은 `INVALID_INPUT`. 레시피 단위 비교는 후속 |
| 긴 형식(`LONG=Y`)·`*PARAMETER`·`*ELEMENT_SHELL` rig | 판독 거부·보존만. 필요 시 판독기 확장 |

## 7. 돌출 핀형 충격체 팁 (2026-12-30)

팁의 형상 유형은 원통형과 돌출 핀형 두 가지다. 핀형은 몸통 원통의 충격면 가운데에 가는 원기둥(핀)이 튀어나온 모양이다. 유형을 따로
저장하지 않고 핀 치수가 있으면 핀형이다(둘 다 0 = 원통형, 저장·해시에서 빠져 확정한 시험 레시피는 그대로).

| 칸 | 뜻 |
| --- | --- |
| `diameter_mm` | 몸통 지름 |
| `length_mm` | 핀 끝 꼭짓점에서 몸통 뒷면까지 전체 길이(원통형과 같은 정의) |
| `pin_diameter_mm`, `pin_length_mm` | 핀 지름, 몸통 앞면에서 핀 끝 꼭짓점까지 길이(둥근 끝 포함) |
| `cap_radius_mm` | 때리는 끝, 곧 핀 끝의 구면 R(None = 평평, 핀 반지름과 같으면 반구). 몸통 앞면은 평평하다 |

- 검사(`chit_geometry.pin_faults`, 저장·확정과 화면이 함께 씀): 핀 지름과 길이는 둘 다 있거나 둘 다 0, 핀 지름 < 몸통 지름, 핀 길이 <
  전체 길이, R ≥ 핀 반지름, 핀 길이 > 끝 곡면의 높이. 이때 원통형의 "R ≥ 팁 반지름"은 보지 않는다.
- 앞면 높이(`tip_rise`): 핀 안에서는 끝 곡면의 높이, 핀 밖에서는 핀 길이. 다단 패키지에서 먼저 닿는 블록과 꼭짓점 위치, `tip_gap`, 겹침
  검사가 모두 이것을 쓴다. 핀 길이가 옆 블록의 단차보다 짧으면 몸통 앞면이 옆 블록에 먼저 닿는 것으로 놓는다.
- 메쉬(`domain/tip_pin.py`): 핀 단면은 원통형 팁과 같은 O-grid이고 둘레 분할을 바깥으로 이어 몸통 고리를 만든다. 핀과 몸통은 절점을
  공유한다. 핀의 잔 격자는 몸통 안에서 깊이(몸통 반지름만큼)에 따라 단면 전체로 퍼지고, 축 방향 층은 핀 끝에서 뒤로 가며 커진다.
  팁 메쉬 칸(곡면 요소·각도·분할·앞면 첫 층)은 핀 끝에 적용한다. 반구에 가까운 끝은 마지막 고리를 넓혀 요소가 찌그러지지 않게 하고,
  종횡비 기준을 넘길 자동 분할은 그 안으로 줄인다(직접 넣은 분할은 그대로).
- 접촉면 `tip_front` = 핀 끝 + 핀 옆면 + 몸통 앞면. 핀이 깊이 들어가 몸통이 닿아도 접촉이 이어진다.
- 처음 값(화면에서 형상을 바꿀 때, `chit_model.shape_values`): 핀 지름 = 몸통 지름 / 4, 핀 길이 = min(몸통 지름, 전체 길이) / 2,
  R = 0.6 × 핀 지름, 곡면 요소 = 핀 지름 / 10, 곡면 각도 6°. 예시일 뿐이다. 원통형으로 되돌리면 그 레시피에서 쓰던 값이 돌아온다.
- 시험용 가상 솔버는 접촉 반지름에 핀 지름을 쓴다(핀의 휘어짐과 몸통이 닿는 것은 반영하지 않는다).
- 테이프 고속·고속 전단 시험은 같은 `TipSpec`을 쓰지만 원통형만 받는다(핀 값이 있으면 오류).
- 확인하지 못한 것: 실제 LS-DYNA 실행. 핀 끝은 닿는 자리가 좁아 패키지 요소 크기가 결과에 크게 작용할 수
  있다. 팁 접촉은 원통형과 같은 `*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE`라, 패키지 요소가 침식으로 지워진 뒤 새로 드러난 면까지 핀이
  닿는지도 실제 해석에서 확인해야 한다.
- 시험: `tests/unit/test_tip_pin.py`, `tests/ui/test_chit_model.py`·`test_chit_panel.py`·`test_variable_diagram.py`의 핀 항목.
