# 단계 9 — 가져온 패키지 모델(`kind: imported`) + 설계안별 패키지 계약

원문: 이슈 "패키지 .k 가져오기"(사용자 결정: 패키지 종류 옵션 `kind: layered | imported`). 공통 규칙은 [README.md](README.md)(레이어·단위·해시·오류), 재사용하는 구조는 [stage8-chit.md](stage8-chit.md)(키워드 판독·ID 대역·확정 시험 레시피·덱 조립), 층·재료 모드는 [stage7-current.md](stage7-current.md), 설계안 비교는 [stage5-library.md](stage5-library.md). 이 문서는 공개 이름·판정 규칙·필수 테스트만 정한다. 상용 전·후처리기(LS-PrePost, HyperMesh)는 쓰지 않는다 — 판독·배치·재번호·덱 작성은 모두 내장 코드다.

## 0. 흐름

```
사내 패키지 상세 .k ─► [가져오기] inputs/packages/<package_id>/<sha12>/{package.k, mesh.npz, model.json}
        │                    판독 요약(파트·요소 종류·절점 수·재료·세트·내부 접촉·경고)
        ▼
PackageSpec(kind="imported", imported=ImportedPackage)  ← 파트별 link/keep, 장착면(자동·수동), 배치(회전·오프셋)
        │
        ▼  (CHIT 시험 레시피 확정: 패키지 형상 해시 = 원본 sha + 연결 + 장착면 + 배치)
rig_fixed.k + model.k(생성 파트 + 가져온 파트 재번호·이동·회전 + 장착면 TIED) + case.k + material.k(link 재료만)
```

## 1. 용어·데이터 모델

| 용어 | 뜻 |
| --- | --- |
| 적층 패키지(`layered`) | 기존: 같은 가로세로 층을 두께만 달리 쌓은 정렬 육면체(1~10층) |
| 가져온 패키지(`imported`) | 사내 패키지 상세 `.k`의 부품 조립. 형상·메쉬·부품 경계·내부 접촉은 원본 그대로, ID만 재번호, 강체 이동·90° 단위 회전만 한다 |
| 연결(link) | 파트의 재료를 최적화 대상 재료 키(예 `emc`)에 연결. 그 파트 MID = 프로그램 재료 카드(material.k) |
| 유지(keep) | 원본 재료 카드를 그대로(MID만 재번호) 쓴다. 최적화 대상 아님 |
| 장착면 | PCB에 붙는 면. 원본 좌표의 6방향(±x, ±y, ±z) 중 하나의 최외곽 평면 위 외부 면 세그먼트 |
| 재료 슬롯 | `imported`의 `PackageSpec.layers`: 연결 재료 키마다 1개(파생값, §1.3-2) |

### 1.1 저장 배치

| 경로 | 내용 | 변경 |
| --- | --- | --- |
| `inputs/packages/<package_id>/<sha12>/package.k` | 원본 바이트 | 불변(내용 주소) |
| `.../<sha12>/mesh.npz` | 판독한 고체 메쉬(`RigMesh` 배열, NumPy npz) | 불변 |
| `.../<sha12>/model.json` | `{"model": RigModel(판독 요약), "detection": MountDetection}` | 불변 |
| `project.json`의 `packages[]` | `PackageSpec(kind="imported", imported=ImportedPackage)` | 연결·장착면·배치 변경 시 |

같은 `package_id`에 다른 원본을 다시 가져오면 새 `<sha12>` 폴더가 생기고 옛 폴더는 남는다(옛 확정 레시피 재현). 확정 시험 레시피 스냅샷은 원본을 복사하지 않고 `source_sha256`로 이 폴더를 참조한다(읽을 때 sha 대조, 불일치 `HASH_MISMATCH`).

### 1.2 DTO (`domain/package_import.py`, IO 없음)

```python
PackageKind = Literal["layered", "imported"]          # 새 값은 계약 추가로만(디코더가 모르는 값은 거부)
MountFace = Literal["-z", "+z", "-x", "+x", "-y", "+y"]   # 장착면 바깥 법선(원본 좌표)
LinkMode = Literal["link", "keep"]
class PartLink:           pid: int; mode: LinkMode; material: str = ""      # link면 재료 키
class ImportedPlacement:  rotation_deg: Literal[0, 90, 180, 270] = 0; offset_x_mm: float = 0.0; offset_y_mm: float = 0.0
class ImportedPart:       pid: int; name: str; mid: int; secid: int; n_elements: int; element_kinds: tuple[str, ...]
                          volume_mm3: float; keep_e: float | None; keep_pr: float | None; keep_ro: float | None
class ImportedPackage:    source_name: str; source_sha256: str; parts: tuple[ImportedPart, ...]
                          links: tuple[PartLink, ...]             # PID 정렬, 모든 고체 파트 정확히 1번
                          mount: MountFace = "-z"; mount_auto: MountFace = "-z"; mount_tol_mm: float = 0.0  # 0 = 자동
                          placement: ImportedPlacement = ImportedPlacement(); height_mm: float = 0.0       # 파생
class MountCandidate:     face: MountFace; plane: float; area_mm2: float; n_segments: int; pids: tuple[int, ...]
class MountDetection:     auto: MountFace; tol_mm: float; candidates: tuple[MountCandidate, ...]   # 6방향 순서 고정
def detect_mount(mesh: RigMesh, tol_mm: float = 0.0) -> MountDetection
def mount_segments(mesh: RigMesh, face: MountFace, tol_mm: float) -> tuple[np.ndarray, float]   # (K,4) 원본 NID, 면적
def local_frame(mesh: RigMesh, face: MountFace, placement: ImportedPlacement) -> LocalFrame        # R, t, L, W, H
def imported_ranks(mesh: RigMesh) -> ImportedRanks          # 재번호 순서(§4)
def validate_imported(pkg: PackageSpec) -> tuple[Issue, ...]
def material_slots(links, height_mm, modes) -> tuple[Layer, ...]
```

`PackageSpec`에 기본값 있는 필드 둘만 더한다: `kind: PackageKind = "layered"`, `imported: ImportedPackage | None = None`. `PartInfo.role`은 바꾸지 않는다(가져온 파트는 `"layer"`, `material` = 연결 키 또는 `"keep:<원본 MID>"`).

### 1.3 불변식

1. `kind="layered"`면 `imported is None`, 지금과 같은 검사·형상·덱(옛 `project.json`은 `kind` 없음 → `layered`로 decode). `kind="imported"`면 `imported`가 있어야 한다.
2. 재료 슬롯: `layers` = 연결 키 정렬 순서로 `Layer(name=key, thickness_mm=H/n, material=key, bonded_to_below=True, material_model=모드)`. 두께 합 = 패키지 높이 H. 그래서 `validate_package`(1~10개), `material_modes`, MID 매핑(`_mid_card_context`), 레시피 컴파일러 재료 키, S9 카드 호환 검사가 고치지 않고 그대로 돈다. 슬롯은 서비스가 연결 변경 때 다시 만든다(모드는 같은 키면 유지).
3. `length_mm`·`width_mm` = 배치 회전 뒤 장착면 투영 bbox 가로·세로(파생). `height_mm` = 장착면 법선 방향 두께.
4. `package_geometry_hash`: layered는 지금 식 그대로(바이트 불변). imported = `content_hash({"kind": "imported", "source_sha256", "links", "mount", "mount_tol_mm", "placement", "length_mm", "width_mm", "height_mm"})`. 재료 모드·파트 요약은 넣지 않는다. 이 값이 `recipe_hash` 입력이라 **패키지 내용·연결·장착면·배치가 바뀌면 확정 해시가 바뀐다**.
5. 연결 검사(`validate_imported`, 경로 `package.imported.*`): 모든 고체 파트 PID 정확히 1번, link 키 형식 `^[a-z0-9_]+$`, link 1개 이상, 서로 다른 키 ≤ 10, 회전 ∈ {0,90,180,270}, 오프셋 유한, `mount_tol_mm ≥ 0`, H·L·W > 0.

## 2. 가져오기 (`application/package_import.py`)

```python
@dataclass(frozen=True, slots=True)
class PackageImportRecord: package: PackageSpec; model: RigModel; detection: MountDetection
class PackageImportService:
    def __init__(self, files: ProjectFiles, io: PackageKeywordIO, projects: ProjectService) -> None
    def import_package(self, source: Path, package_id: str) -> PackageImportRecord
    def get(self, package_id: str) -> PackageImportRecord
    def mesh(self, package_id: str) -> RigMesh
    def set_links(self, package_id: str, links: Mapping[int, tuple[LinkMode, str]]) -> PackageSpec
    def set_mount(self, package_id: str, face: MountFace | None, tol_mm: float = 0.0) -> PackageSpec  # None = 자동
    def set_placement(self, package_id: str, placement: ImportedPlacement) -> PackageSpec
    def preview(self, package_id: str) -> PackagePreview      # 국소 좌표 경계면 + 장착면 마스크
def load_package_mesh(files: ProjectFiles, pkg: PackageSpec) -> RigMesh   # sha 대조, ModelBuilder·레시피 공용
```

포트 `PackageKeywordIO.read_package(data: bytes, name: str) -> RigReadResult`(구현 `LsDynaRigIO`, stage8 판독기 재사용)와 `RigKeywordIO.write_model(..., package_source: bytes | None = None)`(imported일 때만 넘긴다).

1. 판독: stage8 블록 분할·필드 규칙 그대로. 단일 파일(`*INCLUDE` → `INVALID_INPUT`). 요약 = 파트(PID·이름·SECID·MID·요소 수·종류·절점 수·bbox), 재료 카드, 단면, 세트, 내부 접촉, 경고.
2. 요소: `*ELEMENT_SOLID` hex8은 그대로, penta6·tet4는 LS-DYNA 퇴화 8절점 패턴으로 받고 경고(`package.import.degenerate`: 품질 검사 제외, 부피 양수만 검사). tet10·`*ELEMENT_SHELL*`·`*ELEMENT_BEAM*`·`*ELEMENT_DISCRETE*`·`*ELEMENT_TSHELL*` → `INVALID_INPUT`(`package.import.elements`, 판독 요약에 개수). 고체 파트 0개 → `INVALID_INPUT`. 요소 없는 `*PART`는 경고 후 제외.
3. 모르는 키워드: 아래 "통과 키워드" 밖은 버리고 경고 `package.import.unknown_keyword`(키워드별 1건, 위치). `*CONTROL_*`·`*DATABASE_*`·`*TITLE`은 덱 소유라 버림(경고 1건). 통과 키워드: `*NODE`, `*ELEMENT_SOLID`, `*PART`, `*SECTION_SOLID[_TITLE]`, `*MAT_*`(keep만 출력), `*HOURGLASS`, `*SET_PART_LIST`·`*SET_NODE_LIST`·`*SET_SEGMENT`(`_TITLE` 포함), `*CONTACT_*`(§3).
4. 단위계 확인: 파일에 단위 정보가 없으므로 ton-mm-s를 가정하고 의심 신호만 경고 `package.import.units`: L·W·H 중 하나가 0.05 mm 미만 또는 200 mm 초과, 탄성형 원본 카드 RO가 [1e-11, 1e-7] t/mm³ 밖, E가 [1, 1e7] MPa 밖. 경고는 GUI 요약에 표시하고 사용자가 판단한다(자동 변환 없음).
5. 기본 연결: 탄성·소성 원본 재료를 쓰는 파트는 link, 키 = 재료 제목(없으면 파트 이름) 정규화(소문자, `[^a-z0-9]`→`_`, 앞뒤 `_` 제거, 비면 `m<MID>`). 같은 원본 MID는 같은 키. `*MAT_RIGID`·카드 없음 → keep. 키가 10개를 넘으면 키 정렬 11번째부터 keep(경고).
6. 쓰기: 원본 바이트·`mesh.npz`·`model.json`을 쓰고, 기존 패키지가 있으면 같은 ID를 덮는 `PackageSpec`(kind imported)을 `ProjectService.update_package`로 저장. ID 형식 오류·같은 ID의 layered 패키지를 imported로 바꾸는 것은 허용(사용자 선택), 반대도 GUI의 종류 콤보로.

## 3. 파트별 재료·원본 카드 처리 (덱)

| 원본 항목 | link 파트 | keep 파트 |
| --- | --- | --- |
| `*PART` | 새로 쓴다: pid·secid·hgid 재번호, mid = `mid_map[key]`(material.k) | mid = 재번호된 원본 MID |
| `*MAT_*`(+`*MAT_ADD_*`) | 쓰지 않는다 | 원문 그대로, 첫 카드 MID 필드만 재번호(고정폭 10자 자리 또는 쉼표 첫 토큰) |
| `*SECTION_SOLID` | 원본 재번호(요소 정식화 유지 — 퇴화·특수 요소의 elform을 바꾸지 않는다) | 같음 |
| `*HOURGLASS` | 파트가 참조하면 hgid 재번호해 원문 | 같음 |
| 세트 | `*SET_*` 3종: sid·멤버(PID·NID) 재번호. 요소가 참조하지 않는 절점 멤버는 빼고 경고 | |
| 내부 접촉 `*CONTACT_*` | `_ID`·`_TITLE`이면 cid 재번호, `_MPP` 카드 건너뜀, 카드 1의 ssid·msid를 sstyp·mstyp에 따라 재번호(0 세그먼트 세트, 2 파트 세트, 3 파트, 4 절점 세트). 그 밖 유형(5·6·7 등)은 버리고 경고. 카드 2 이후는 원문 | |

`*PART`의 eosid·tmid ≠ 0, `*PART_<옵션>`, 원본 MAT이 참조하는 `*DEFINE_CURVE`는 옮기지 않는다(경고). 그래서 곡선 참조형 keep 재료는 실행 전에 사내에서 확인해야 한다(§8).

## 4. ID 재번호 — CHIT 생성 대역 안의 전용 하위 대역 (결정적)

가져온 파트의 ID는 CHIT 확정 `IdPlan`(stage8 Q2 규칙 8: 기본 기저 90,000,001 등, rig ID와 겹치면 이동) 안에 넣는다. 순서는 원본 ID 오름차순 순위(rank)다.

| 종류 | 가져온 파트 | 생성 파트 |
| --- | --- | --- |
| 절점 | `ids.node + rank`(요소가 참조하는 원본 NID만) | 그 뒤 연속 |
| 요소 | `ids.element + rank` | 그 뒤 연속 |
| 파트 | `ids.part + rank`(고체 파트 PID) | 그 뒤(고정구·PCB·팁) |
| 단면 | `ids.secid + 1 + rank`(쓰인 원본 SECID) | `ids.secid` |
| MID | link = `ids.mid + j`(재료 키 정렬, stage8 `card_context_for`), keep = `ids.mid + 200 + rank` | 고정구·PCB·팁 `ids.mid + 100 + k` |
| hgid | `ids.mid + 300 + rank` | 팁 = 팁 MID(stage8 그대로) |
| 세트 | `ids.set + 200 + rank`((종류, 원본 sid) 정렬) | `ids.set + 0..2`, 파트 목록 `+100..` |
| 접촉 | `ids.contact + 4 + rank`(cid 있는 것만, cid 오름차순) | `ids.contact + 0..3` |

`resolve_ids`의 개수에 가져온 절점·요소·파트·단면·세트·접촉 수를 더한다(mid = 300 + hg 수). 같은 입력 → 같은 ID(테스트). layered 레시피의 ID 규칙·`model.k` 바이트는 바뀌지 않는다.

## 5. 장착면 검출·배치

**검출 `detect_mount`**: 경계면 = 고체 요소 면 중 패키지 전체에서 한 번만 나오는 면(stage8 `rig_surface`와 같은 키). 허용 오차 `tol = mount_tol_mm`(0이면 `max(1e-3, 1e-4 × bbox 대각선)` mm). 방향 d마다 평면값 s = max(p·d), 장착 세그먼트 = 모든 절점이 |p·d − s| ≤ tol이고 바깥 법선·d ≥ cos 5°인 경계면. 자동 선택(2026-12-15 개정): 두께 축 = 고체 절점 bbox가 가장 얇은 축(z가 가장 얇거나 동률이면 z). 두께 축이 z면 `-z`에 세그먼트가 있으면 `-z`(사내 모델 관례: z 위, 바닥 = 장착면, 솔더볼 끝면이 작아도 우선 — 예전과 같음). 두께 축이 x·y면(충격 축이 x인 시험기 모델에서 잘라 온 패키지 등) 그 축의 두 면 중 면적이 다른 면의 0.5배 미만인 면(솔더볼 끝면), 비슷하면 `-` 방향, 한쪽만 세그먼트가 있으면 그 면. 예전 규칙(`-z` 우선)은 두께가 x인 모델에서 옆면을 장착면으로 잡아 높이가 가로 폭이 됐다(후면 압축 '홈 깊이 > 받침판 두께'). 두께 축 면에 세그먼트가 없으면(기울어진 모델) 6방향 중 면적 최대(동률은 표 순서 `-z,+z,-x,+x,-y,+y`). 같은 ID로 다시 가져오면 장착면이 자동(저장된 `mount == mount_auto`)이었을 때만 새 판정을 쓰고, 사용자가 고른 장착면은 유지한다. 배치 뒤 높이 > min(가로, 세로)이면 옆면 장착 의심(`side_mount_suspect`): PKG 패널 경고 띠, CHIT 후면 받침판·지지 두께 오류 문구에 장착면 안내. 사용자는 6방향 중 하나로 수정하며(`set_mount`), 선택 방향에 세그먼트가 0개면 `INVALID_INPUT`(`package.imported.mount`).

**국소 좌표 `local_frame`**: (1) 장착 회전 R_m: d → −z(행렬식 +1, 표 고정: `-z` 단위, `+z` x축 180°, `-x` (−z, y, x), `+x` (z, y, −x), `-y` (x, −z, y), `+y` (x, z, −y)), (2) 배치 회전 R_z(rotation_deg)(z축 반시계), (3) 평행이동: 회전 뒤 bbox 최소 x·y를 0으로, 장착 평면(최소 z)을 0으로, 그다음 `offset_x/y` 더하기. 결과 x ∈ [ox, ox+L], y ∈ [oy, oy+W], z ∈ [0, H]. 모든 변환은 적절 회전이라 요소 절점 순서·부피 부호가 보존된다(반사 금지).

**CHIT 배치**: 국소 → 정준은 stage8 §4 층 패키지 식과 같다(패키지 중심 (L/2, W/2)가 `PlacementSpec` 오프셋 점, `rotation_deg=90`은 먼저 z +90°). 그래서 국소 오프셋은 "배치점 대비 패키지 이동"이다(예: AP 다이 중심을 팁 축에 맞출 때). front는 장착면이 PCB 앞면, rear는 PCB 뒷면(장착면 법선이 PCB를 향한다). `validate_chit`의 외곽 검사는 오프셋을 반영한 실제 외곽(a0, a1, b0, b1)을 쓴다.

**TIED**: 장착 세그먼트(재번호 NID, 바깥 법선 = PCB 쪽)가 세그먼트 세트 `package_bottom`(= `ids.set + 0`)이 되고, stage8 접촉 k2 `TIED_SURFACE_TO_SURFACE_OFFSET`(package_bottom ↔ PCB 파트 세트)으로 붙인다. 팁 대상 파트 세트(k3) = 가져온 파트 전부 + PCB.

**CHIT 검사(이름 고정, stage8 Q2 규칙 9 + 2개)**: `scaled_jacobian`·`aspect_ratio`는 생성 파트만(가져온 메쉬 품질은 원본 책임), `imported_volume`(가져온 요소 부피 > 0, 퇴화 포함), `mount_segments`(장착 세그먼트 ≥ 1, n이 PCB 면과 |Δ| ≤ tol), `tie_gap`·`tip_gap`·`penetration`·`rig_clearance`·`rear_clearance`는 패키지 외곽 상자 하나(국소 bbox의 정준 상자)로 판정. `shared_interface_nodes`는 해당 없음(통과).

## 6. 시험 종류별 지원

| 시험 | imported | 사유·오류 |
| --- | --- | --- |
| `impact.chit@1` | **지원** | PCB 위 장착 + TIED, 팁 대상 = 가져온 파트 + PCB |
| `impact.compact@1` | 미지원(v1) | 지지 원통 2개 위에 시편을 걸치는 굽힘형 배치라 굽힘과 같은 문제(아래)가 있다 |
| `bending.3point@1`, `bending.4point@1` | 미지원(v1) | 지지·압자 접촉면(솔더볼 끝면 vs 몰드 윗면), span 대칭·중앙 gap 검사(정렬 격자 절점 전제)를 가져온 메쉬에 정의하지 못했다 |

미지원 조합은 컴파일러·`build_geometry`·S9 검증에서 `INVALID_INPUT`(경로 `package.kind`): "가져온 패키지(kind=imported)는 impact.chit@1에서만 지원한다(v1). 굽힘·소형 충격은 지지·압자 접촉면과 span 검사가 정의되지 않았다 — 적층 패키지를 쓰거나 CHIT 시험으로 비교하라".

## 7. Mock 대리 응답·설계안 비교

**Mock**: imported CHIT 덱 payload의 `chit`에만 `"imported": ImportedPackage(JSON)`를 더한다(layered payload 바이트 불변). 유효 탄성률 E_eff = Σ V_i E_i / Σ V_i(link = 후보 필드 `e`, keep = 원본 `keep_e`, 없으면 1.0e4 MPa), ν도 같은 가중. 그 뒤 stage8 식을 층 하나(두께 H, 면적 L·W, 굽힘 EI = E_eff·W·H³/12)로 쓴다. 접촉 강성도 같은 부피 가중 E_eff·ν를 쓴다(구현 결정: 최상단 파트 대신 — 합성 모델에서 얇은 상단 파트 하나가 응답을 좌우하지 않게). 파손 변위는 link 재료 `mxeps`만.

**설계안 비교(S9)**:
```python
DesignVariant + package_id: str | None = None      # None = 스펙의 package_id
def study_spec_hash(spec: DesignStudySpec) -> str  # 설계안의 package_id가 None이면 키를 빼고 해시 → 옛 spec_hash와 같다
VirtualTestService.__init__(..., recipes: RigRecipeService | None = None, package_mesh=None)
RigRecipeService.derive_for_package(base: RigRecipe, package_id: str) -> RigRecipe
```
1. 설계안별 유효 패키지 = `variant.package_id or spec.package_id`. 패키지마다 `ModelBuilder`·MID 매핑·재료 키 집합을 따로 만든다. 스펙 패키지가 쓰이면 그 모델은 먼저 만들고 실패는 지금처럼 스터디 전체 `MESH_INVALID`, 설계안 전용 패키지의 실패는 그 설계안만 `failed`.
2. CHIT 케이스를 S9에서 허용한다(`recipes` 서비스가 있을 때). 케이스에 연결된 레시피의 패키지 형상 해시가 유효 패키지와 같으면 그대로, 다르면 `derive_for_package`: 같은 rig·ChitSpec·요청 ID 기저로 그 패키지의 레시피를 확정(ID `<원래 id 앞 40자>--<package_id 앞 20자>`, 멱등)하고 케이스의 레시피 고정만 바꿔 쓴다. 배치가 맞지 않으면(외곽이 PCB 밖 등) 그 설계안만 `INVALID_INPUT`.
3. 카드 재료 ⊆ 유효 패키지의 재료(imported는 link 키) — 아니면 그 설계안만 실패(지금 규칙).
4. 리포트·manifest의 설계안 행에 `package_id`를 더한다. `study_spec.json`에는 `package_id: null`이 써질 수 있으나 해시는 1의 규칙.
5. CLI: `matfit study run`의 스펙 JSON에 설계안별 `package_id` 선택 키.

## 8. 오류 코드·제한

| 코드 | 경우 |
| --- | --- |
| `INVALID_INPUT` | 형식·숫자 오류(줄 번호), 미지원 요소·`*INCLUDE`·긴 형식, 고체 파트 없음, 연결 검사, 장착면 세그먼트 없음, 미지원 시험 조합, CHIT 배치(외곽·rear 높이) |
| `NOT_FOUND` | 패키지 ID 없음, `inputs/packages/...` 원본·메쉬 없음 |
| `HASH_MISMATCH` | 원본·메쉬 sha가 `ImportedPackage.source_sha256`와 다름 |
| `MESH_INVALID` | CHIT 검사 실패(`imported_volume`·`mount_segments`·`penetration` 등) |
| `CARD_INVALID` | keep 카드 MID 필드 재작성 실패, 80자 초과, ID 필드 초과 |

제한(v1): 치수·형상 변경 불가(강체 이동·90° 회전만), SHELL·BEAM·TSHELL·tet10·`*INCLUDE`·`*PARAMETER`·긴 형식 미지원, 곡선 참조 keep 재료·`*CONSTRAINED_*`·`*DEFINE_*` 미전달, 장착면은 축 정렬 평면만(기울어진 장착면 불가), 굽힘·소형 충격 미지원(§6), 단위 자동 변환 없음, 가져온 메쉬 품질(종횡비·Jacobian)은 검사하지 않음.

## 9. 작업·필수 테스트

| 묶음 | 파일 | 필수 테스트 |
| --- | --- | --- |
| DTO·검출·배치 | `domain/package_import.py`(신규), `domain/geometry.py`(필드·검사 분기), `domain/chit_spec.py`(해시 분기) | `tests/unit/test_package_import_domain.py`: 장착 회전 6종 행렬식 +1·d→−z; 자동 −z(볼 끝면), −z 없는 모델 → 면적 최대, 수동 변경, 세그먼트 0 오류; 배치 bbox(회전 4종·오프셋); `package_geometry_hash` layered 불변·imported는 sha·연결·장착면·배치에 반응; 옛 project.json decode |
| 판독·카드 | `infrastructure/solvers/lsdyna/package_reader.py`·`package_writer.py`(신규), `keyword_reader.py`(메서드 추가) | `tests/unit/test_package_import_domain.py`(판독·재번호 시험 포함): 합성 모델 요약(파트·종류·재료·세트·접촉), SHELL·tet10·INCLUDE 거부, 모르는 키워드·단위 경고; 재번호 결정성·rig/생성 ID와 충돌 0; keep 카드 MID만 바뀜, link 카드 없음 |
| 서비스·CHIT | `application/package_import.py`(신규), `chit_geometry.py`·`chit_mesh.py`·`chit_deck.py`(imported 분기), `rig_recipes.py`, `evaluations.py`, 컴파일러·파이프라인·발행 호출부 | `tests/integration/test_package_import_chit.py`: 가져오기→연결→확정; 메쉬 bbox가 PCB 위; golden `tests/fixtures/lsdyna/chit_imported_cards.k`(가져온 카드 부분); 해시가 원본·연결·배치마다 변함; Mock model_only·1단계 성공; 굽힘 조합 오류; 기존 layered golden 무수정 통과 |
| S9 | `virtual_test_service.py`, `cli.py`, `ui/pages/library_page.py` | `tests/integration/test_design_study_packages.py`: 설계안별 패키지(imported 2종) 결과 다름, 옛 스펙 JSON·`spec_hash` 같음 |
| GUI | `ui/pages/package_import_panel.py`(신규), `model_page.py`, `library_page.py`, `mesh_view.py` | `tests/ui/test_package_import_panel.py`: 종류 전환, 가져오기 → 파트 표·경고, 연결 콤보 저장, 장착면 수정, 설계안 표 패키지 열 |

합성 모델: `tests/fixtures/package_models.py`(가상 치수 — 실제 제품 치수가 아님), 데모·캡처는 `resources/packages/synthetic_pop_a.k`·`synthetic_pop_b.k`(같은 생성 함수, 수백 KB 이내).
