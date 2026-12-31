"""CHIT 지그·받침판·PCB·배치·팁·메쉬 사양과 시험 레시피(RigRecipe) DTO, 해시 (단계 8, Q0). IO 없음.

치수는 정준 좌표 (n, a, b) 기준(rig.py·계약 §4). 단위 ton-mm-s-N-MPa.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .ball_array import BallPlan
from .geometry import PackageSpec, is_imported, is_tape
from .compression_spec import SHAPE_SIZES
from .geometry import is_compression
from .hashing import OMIT_DEFAULT, content_hash, to_jsonable
from .mesh import CheckResult
from .rig import IdUse, ImpactAxis, RigConfig, RigPart, Vec3
from .specimens import ImpactorSpec
from .tape_coupon import COUPON_SIZES
from .tape_frame import FRAME_SIZES

# "direct" = 직접 부착(단계 35): 지그·PCB 없이 패키지를 시험기 충격면(장착 파트의 앞면)에 바로 놓는다
LoadType = Literal["compression", "bending", "direct"]
Side = Literal["front", "rear"]


@dataclass(frozen=True, slots=True)
class ElasticSpec:
    e_mpa: float
    nu: float
    rho: float                          # t/mm^3


@dataclass(frozen=True, slots=True)
class SupportSpec:
    thickness_mm: float
    width_mm: float
    length_mm: float
    span_mm: float                      # a 방향 중심 간격
    material: ElasticSpec
    offset_a_mm: float = 0.0
    offset_b_mm: float = 0.0


@dataclass(frozen=True, slots=True)
class PlateSpec:
    thickness_mm: float
    size_a_mm: float
    size_b_mm: float
    material: ElasticSpec
    offset_a_mm: float = 0.0
    offset_b_mm: float = 0.0
    pocket: bool = True                 # rear에서만 의미: 윗면 홈(패키지가 들어가는 음각)
    pocket_clearance_mm: float = 0.5    # 예전 관통 창 여유(홈 방식에서는 쓰지 않음, 저장 호환용)
    # 홈 a 폭. 홈은 패키지 a 중심에 두고 b 방향 받침판 전체, 깊이 = 패키지 높이 + 음각 오프셋(바닥은 받침판으로 남음)
    groove_width_mm: float = field(default=30.0, metadata={OMIT_DEFAULT: True})
    # 음각 오프셋: 홈을 패키지 높이보다 더 판 깊이 = 처음에 패키지 윗면과 홈 바닥 사이의 틈(0 = 닿음, 음수 불가)
    groove_offset_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class PcbSpec:
    thickness_mm: float
    size_a_mm: float
    size_b_mm: float
    material: ElasticSpec
    offset_a_mm: float = 0.0
    offset_b_mm: float = 0.0


@dataclass(frozen=True, slots=True)
class PlacementSpec:
    offset_a_mm: float = 0.0
    offset_b_mm: float = 0.0
    rotation_deg: Literal[0, 90] = 0


@dataclass(frozen=True, slots=True)
class TipSpec:
    """충격체 팁. 형상 유형은 둘이다: 원통형(`pin_diameter_mm` = 0)과 돌출 핀형(몸통 원통의 충격면 가운데에 가는 원기둥이
    튀어나옴). `length_mm`은 두 유형 모두 앞 꼭짓점에서 뒷면까지이고, `cap_radius_mm`은 때리는 끝(핀이 있으면 핀 끝)의 R이다."""
    diameter_mm: float                  # 몸통 지름
    length_mm: float                    # 전체 길이(핀 포함)
    cap_radius_mm: float | None         # None = 평팁
    material: ImpactorSpec
    offset_a_mm: float = 0.0
    offset_b_mm: float = 0.0
    initial_gap_mm: float = 0.01
    # 돌출 핀: 지름(0 = 돌출 없음)과 몸통 앞면에서 앞 꼭짓점까지 길이(둥근 끝 포함). 0이면 저장·해시에서 빠진다
    pin_diameter_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    pin_length_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class ChitMeshSpec:
    fixture_size_mm: float = 1.0
    pcb_size_mm: float = 0.5
    pcb_min_layers: int = 2
    pkg_size_mm: float = 0.25
    pkg_max_size_n_mm: float = 0.1
    min_elements_per_layer: int = 2
    tip_quadrant_divisions: int = 4
    tip_radial_divisions: int = 3
    tip_axial_size_mm: float = 1.0
    tip_core_fraction: float = 0.5
    # 팁 곡면(타격면) 매끄러움(0 = 끔, 기본값은 저장·해시에서 생략 → 예전 레시피 메쉬 그대로).
    # 곡면 목표 요소 크기·각도 허용치(이웃 면 법선 각)로 원주·반경 분할을 자동으로 늘리고,
    # 앞면 첫 층 두께에서 축 방향 요소 크기까지 1.25배씩 키운다.
    tip_cap_size_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    tip_cap_angle_deg: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    tip_front_size_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    max_aspect_ratio: float = 20.0
    min_scaled_jacobian: float = 0.2
    gap_tolerance_mm: float = 1e-4
    solid_elform: Literal[1, 2, -1] = 1


@dataclass(frozen=True, slots=True)
class ContactOptions:
    board: Literal["tied", "automatic"] = "tied"
    friction: float = 0.0               # 정적 μs(이름·직렬화 그대로: 늘 저장·해시에 들어간다)
    # 동적 μd(None = μs)·감쇠 DC [s/mm](단계 18 D2). 기본값이면 저장·해시에서 빠진다(예전 레시피 해시 불변)
    friction_dynamic: float | None = field(default=None, metadata={OMIT_DEFAULT: True})
    friction_decay: float = field(default=0.0, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class IdPlan:
    """생성 ID 기저. 0 = 자동(요청), 확정 레시피에서는 모든 필드 > 0."""
    node: int = 0
    element: int = 0
    part: int = 0
    mid: int = 0
    secid: int = 0
    set: int = 0
    contact: int = 0


@dataclass(frozen=True, slots=True)
class ChitSpec:
    load_type: LoadType
    side: Side
    supports: SupportSpec | None
    plate: PlateSpec | None
    pcb: PcbSpec
    placement: PlacementSpec
    tip: TipSpec
    mesh: ChitMeshSpec = ChitMeshSpec()
    contacts: ContactOptions = ContactOptions()
    output_dt_s: float | None = None
    # > 0: 시험기의 이 고정 PCB 파트를 그대로 쓴다(지그·PCB를 만들지 않고 패키지를 그 면에 TIED). 0 = 지그·PCB 생성
    rig_board_pid: int = 0
    # 직접 부착(load_type "direct")에서 패키지 ↔ 시험기 충격면: tied = 붙임, automatic = 닿아 있기만 하는 일반 접촉.
    # 다른 하중 조건에서는 쓰지 않는다. 기본값이면 저장·해시에서 빠진다(예전 레시피 해시 불변)
    direct_contact: Literal["tied", "automatic"] = field(default="tied", metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class RigRecipeDraft:
    recipe_id: str
    rig: RigConfig
    package_id: str
    chit: ChitSpec
    ids: IdPlan = IdPlan()
    note: str = ""


@dataclass(frozen=True, slots=True)
class RigRecipe:
    recipe_id: str
    recipe_hash: str
    rig: RigConfig
    rig_fixed_sha256: str
    rig_has_mesh: bool
    rig_standin: bool
    rig_parts: tuple[RigPart, ...]          # fixed 파트만(검사·미리보기·Mock)
    rig_id_use: tuple[IdUse, ...]
    package: PackageSpec
    package_geometry_hash: str
    chit: ChitSpec
    ids: IdPlan                             # 확정 값, 모든 필드 > 0
    mesh_fingerprint: str
    mesh_checks: tuple[CheckResult, ...]
    model_sha256: str
    # 조합 확정본(단계 18)의 시험 레시피(방법) ID. recipe_id = "<method_id>--<PKG ID>". 해시 밖, 기본값이면 저장에서 빠진다
    method_id: str = field(default="", metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class RigMethod:
    """CHIT 시험 레시피(방법, 단계 18): 시험기 설정·CHIT 사양·ID 기저. PKG와 따로 저장하고 `applies_to` PKG마다
    조합(`<method_id>--<PKG ID>`)으로 확정한다. 조건 1개 = 방법 1개."""
    method_id: str
    rig: RigConfig
    chit: ChitSpec
    ids: IdPlan = IdPlan()
    note: str = ""
    applies_to: tuple[str, ...] = ()
    # 시험 레시피 라이브러리 버전 참조 `<recipe_id>@<rev>:<sha 앞 12자>`(단계 25). 확정 해시·조합 상태에 들어가지 않는다
    library_ref: str = field(default="", metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class BoxPart:
    name: str
    role: Literal["fixture", "board", "layer"]
    material: str                           # 층 = 재료 키, 그 외 "fixture:<name>"
    lo: Vec3                                # 정준 (n, a, b)
    hi: Vec3
    window: tuple[float, float, float, float] | None = None   # (a0, a1, b0, b1) 창
    window_n0: float | None = None          # 창 바닥 n: None = 관통, 값 = 그 위만 비운 홈(음각)


@dataclass(frozen=True, slots=True)
class TipPart:
    apex_n: float
    center_a: float
    center_b: float
    diameter: float
    length: float
    cap_radius: float | None
    pin_diameter: float = field(default=0.0, metadata={OMIT_DEFAULT: True})     # 돌출 핀(`TipSpec`). 0 = 원통형
    pin_length: float = field(default=0.0, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class ChitBlock:
    """다단 블록 PKG(단계 16 PR B)의 블록 한 개, 정준 좌표. 층 상자는 `ChitAssembly.boxes`의 평탄 층 순서 그대로다."""
    name: str
    index: int
    on_block: int                           # 놓이는 블록 인덱스(블록 0은 −1)
    a0: float
    a1: float
    b0: float
    b1: float
    first_layer: int                        # 이 블록 첫 층의 평탄 층 인덱스(PackageSpec.layers)
    layer_n: tuple[float, ...]              # 층 경계 n: PCB 쪽부터 바깥쪽 순(len = 블록 층 수 + 1)
    mold: int = field(default=-1, metadata={OMIT_DEFAULT: True})    # 이 블록을 감싸는 몰딩 블록 인덱스(없으면 -1)
    balls: BallPlan | None = field(default=None, metadata={OMIT_DEFAULT: True})   # 볼 배열 블록(블록 0번만): (u, v) = (a, b)


@dataclass(frozen=True, slots=True)
class ChitAssembly:
    axis: ImpactAxis
    origin: Vec3
    boxes: tuple[BoxPart, ...]
    tip: TipPart
    layer_n: tuple[float, ...]              # 블록 PKG는 블록 0의 경계
    target: Literal["package", "pcb"]
    mount_pid: int
    # 패키지가 놓이는 시험기 파트의 정준 bbox(메쉬하지 않음, role "board"): 시험기 PCB, 또는 직접 부착의 장착 파트
    rig_board: BoxPart | None = None
    # 다단 블록 PKG(단계 16 PR B). 블록이 없으면 ()이고 저장·해시에서 빠진다
    blocks: tuple[ChitBlock, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 직접 부착(단계 35): 패키지가 장착면(n = 0) 바로 위에 놓인다. 후면이면 뒤집혀 layer_n이 위에서 아래로 줄어든다
    direct: bool = field(default=False, metadata={OMIT_DEFAULT: True})


# ---------------------------------------------------------------- 해시 (계약 §1.3)

def package_geometry_hash(pkg: PackageSpec) -> str:
    """패키지 형상 해시. material_model(재료 모드)은 넣지 않는다 — material.k만 바꾸기 때문.
    imported(단계 9)는 원본 sha·연결·장착면·배치·파생 치수(계약 stage9 §1.3-4). layered 식은 바이트 그대로.
    테이프 시편(단계 27 T2-1, 듀폰 프레임은 단계 28)은 시편 치수·종류·재료 이름이다(파생 층은 넣지 않는다).
    압축 시편(단계 29)도 같은 규칙. 볼 배열(계약 ball-array)은 있을 때만 들어간다."""
    c, f = pkg.tape, pkg.frame
    if is_tape(pkg) and c is not None:
        return content_hash({"kind": "tape", "tape": {
            "kind": c.kind, "arm_material": c.arm_material, "tape_material": c.tape_material,
            **{name: float(getattr(c, name)) for name, _label in COUPON_SIZES}}})
    if is_tape(pkg) and f is not None:
        moved = {"panel_shift_b_mm": float(f.panel_shift_b_mm)} if f.panel_shift_b_mm else {}    # 0이면 예전 해시 그대로
        return content_hash({"kind": "tape", "frame": {
            "tape_material": f.tape_material, "panel_material": f.panel_material,
            **{name: float(getattr(f, name)) for name, *_ in FRAME_SIZES}, **moved}})
    sp = pkg.compression
    if is_compression(pkg) and sp is not None:   # 압축 시편(단계 29): 모양·재료·그 모양이 쓰는 치수만
        return content_hash({"kind": "compression", "compression": {
            "shape": sp.shape, "material": sp.material,
            **{name: float(getattr(sp, name)) for name in SHAPE_SIZES.get(sp.shape, ())}}})
    imp = pkg.imported
    if is_imported(pkg) and imp is not None:
        return content_hash({
            "kind": "imported", "source_sha256": imp.source_sha256, "links": imp.links, "mount": imp.mount,
            "mount_tol_mm": float(imp.mount_tol_mm), "placement": imp.placement,
            "length_mm": float(pkg.length_mm), "width_mm": float(pkg.width_mm), "height_mm": float(imp.height_mm),
        })
    ball = {"balls": pkg.balls} if pkg.balls is not None else {}
    if pkg.blocks:   # 다단 블록(단계 16): 같은 dict + 블록, 층 튜플에 블록 인덱스. 블록이 없으면 아래 식 그대로
        molds = [k for k, b in enumerate(pkg.blocks) if b.overmold]          # 없으면 예전 해시 그대로(단계 34)
        return content_hash({
            **({"overmold": molds} if molds else {}),
            **ball,
            "length_mm": float(pkg.length_mm),
            "width_mm": float(pkg.width_mm),
            "layers": [(la.name, float(la.thickness_mm), la.material, bool(la.bonded_to_below), int(la.block))
                       for la in pkg.layers],
            "blocks": [(b.name, float(b.length_mm), float(b.width_mm), int(b.on_block), float(b.offset_x_mm),
                        float(b.offset_y_mm)) for b in pkg.blocks],
        })
    return content_hash({
        **ball,
        "length_mm": float(pkg.length_mm),
        "width_mm": float(pkg.width_mm),
        "layers": [(la.name, float(la.thickness_mm), la.material, bool(la.bonded_to_below))
                   for la in pkg.layers],
    })


def recipe_hash(rig: RigConfig, rig_fixed_sha256: str, package_geometry_hash: str,
                chit: ChitSpec, ids: IdPlan) -> str:
    """시험 레시피 해시. recipe_id·메쉬 지문·model_sha256·검사·시각은 넣지 않는다(파생값)."""
    chit_d = to_jsonable(chit)
    if isinstance(chit_d, dict) and chit_d.get("rig_board_pid") == 0:
        del chit_d["rig_board_pid"]         # 기본값은 해시에서 뺀다: 이전에 확정한 레시피 해시 유지
    return content_hash({
        "rig": rig,
        "rig_fixed_sha256": rig_fixed_sha256,
        "package_geometry_hash": package_geometry_hash,
        "chit": chit_d,
        "ids": ids,
    })
