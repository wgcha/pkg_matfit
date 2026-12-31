"""패키지 시편 형상과 지그 배치 (단계 2). 좌표: x 길이, y 폭, z 두께(위 +), 단위 mm."""
from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Iterable, Literal, Sequence

from .ball_array import BallArray, BallPlan, array_errors, ball_plan, roller_sag, uncovered
from .ball_layer import BALL_LAYER
from .compression_spec import CompressionAssembly, CompressionSpecimen, cleaned, footprint, specimen_errors
from .curves import FlexureGeometry
from .errors import ErrorCode, Issue, MatfitError
from .hashing import OMIT_DEFAULT
from .package_import import ImportedPackage, PackageKind, validate_imported_config
from .tape_coupon import TapeCoupon, coupon_issues
from .tape_frame import TapeFrame, validate_frame
from .tests import JigProfile, TestSetup

if TYPE_CHECKING:   # chit_spec이 이 모듈(PackageSpec)을 import하므로 순환을 피한다
    from .chit_spec import ChitAssembly
    from .dupont_shear_spec import ShearAssembly
    from .dupont_spec import DupontAssembly
    from .tape_static import TapeAssembly

_MATERIAL_RE = re.compile(r"^[a-z0-9_]+$")
_COUPON_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# "cohesive"는 테이프 시편(kind="tape")의 파생 층에만 있다: 저장 파일을 읽을 수 있게 타입에만 둔다.
MaterialMode = Literal["auto", "elastic", "brittle", "plastic", "plastic_erosion", "ball_layer", "cohesive"]
# 층 입력으로 받는 모드. 유효 모드(`material_cards.effective_material_modes`)에는 원본 재료카드 "card"가 더 있다(단계 18).
LAYER_MATERIAL_MODES: tuple[str, ...] = ("auto", "elastic", "brittle", "plastic", "plastic_erosion", "ball_layer")
MATERIAL_MODES: tuple[str, ...] = (*LAYER_MATERIAL_MODES, "card")
MAX_LAYERS: int = 10
# 다단 블록(단계 16): 블록 수·PKG 전체 층 수 한도, 블록 이름 형식, 평면 비교 허용차
MAX_BLOCKS: int = 5
MAX_TOTAL_LAYERS: int = 50
_BLOCK_NAME_RE = re.compile(r"^[a-z0-9_]{1,32}$")
_BLOCK_TOL = 1e-9
_SUPPORT_TILT_MM = 0.01      # 두 받침이 닿는 높이가 이보다 다르면 경고(실제 시험에서는 PKG가 기운다)
_PUNCH_Z_TOL = 1e-6          # 4점 두 가압 원통 중심 z 차이 한도(mm)
BLOCK_BEND_TESTS_MSG = "블록 PKG는 3점·4점굽힘과 CHIT 충격에서만 지원한다"     # 간이 충격 등 그 밖 시험 거절
BALL_BEND_TESTS_MSG = "볼 배열 PKG는 3점·4점굽힘과 소형충격에서만 쓸 수 있습니다"


@dataclass(frozen=True, slots=True)
class Layer:
    name: str
    thickness_mm: float
    material: str
    bonded_to_below: bool = True
    material_model: MaterialMode = "auto"
    # 소속 블록 인덱스(PackageSpec.blocks). 블록이 없는 PKG는 0. 블록 사이는 TIED, 블록 안은 bonded_to_below 규칙
    block: int = field(default=0, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class Block:
    """다단 블록(복합재) 한 개. 위치·치수는 PKG 좌표(x 길이, y 폭)."""
    name: str                 # PKG 안에서 유일, ^[a-z0-9_]+$
    length_mm: float          # PKG x(길이) 방향
    width_mm: float           # PKG y(폭) 방향
    on_block: int = -1        # 놓이는 블록 인덱스. blocks[0]만 -1(바닥 기준), 나머지는 0 ≤ on_block < 자기 인덱스
    offset_x_mm: float = 0.0  # 놓이는 블록 중심 → 이 블록 중심(PKG x)
    offset_y_mm: float = 0.0  # (PKG y)
    # 오버몰드(단계 34): 이 블록(몰딩)이 같은 윗면에 놓인 블록(다이)을 감싼다. 몰딩 두께는 놓이는 면(기판 윗면)부터 잰 높이다
    overmold: bool = field(default=False, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class PackageSpec:
    """`kind="layered"`: 층 적층(기존). `kind="imported"`: 가져온 .k 조립(단계 9) — `layers`는 연결 재료 키마다
    1개인 '재료 슬롯'(두께 합 = 패키지 높이), length/width = 배치 회전 뒤 장착면 투영 bbox(파생값).
    `blocks`(단계 16)가 있으면 다단 블록 PKG: `blocks[0]` = PKG 외곽(length/width), `layers`는 블록 순서로 평탄화.
    `balls`가 있으면 맨 아래 층(layers[0])을 솔더 볼 하나하나로 만든다(계약 ball-array). 형상·메쉬는 `split_balls`로 본다.
    `kind="tape"`: 테이프 시편 — `tape`(DCB·ENF, 단계 27)나 `frame`(듀폰 프레임, 단계 28) 가운데 하나가 원본이고
    length/width·`layers`(판·테이프·판 또는 창판·테이프)는 거기서 늘 다시 만드는 파생값이다. 만들 때는 `tape_package`나
    `frame_package`만 쓴다.
    `kind="compression"`: 압축 시편(단계 29 C1) — `compression`이 원본이고 length/width(외곽)·`layers`(시편 한 층)는
    파생값이다. 만들 때는 `compression_package`만 쓴다."""
    package_id: str
    length_mm: float
    width_mm: float
    layers: tuple[Layer, ...]
    kind: PackageKind = "layered"
    imported: ImportedPackage | None = None
    blocks: tuple[Block, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    tape: TapeCoupon | None = field(default=None, metadata={OMIT_DEFAULT: True})
    frame: TapeFrame | None = field(default=None, metadata={OMIT_DEFAULT: True})
    compression: CompressionSpecimen | None = field(default=None, metadata={OMIT_DEFAULT: True})
    balls: BallArray | None = field(default=None, metadata={OMIT_DEFAULT: True})

    def __post_init__(self) -> None:
        if is_compression(self) and self.compression is not None:
            sp = self.compression
            length, width = footprint(sp)
            derived = (("length_mm", length), ("width_mm", width),
                       ("layers", (Layer("specimen", sp.height_mm, sp.material, material_model="plastic"),)))
            for name, value in derived:
                object.__setattr__(self, name, value)
            return
        c, f = self.tape, self.frame
        if not is_tape(self):
            return
        if c is not None:
            size = (c.length_mm, c.width_mm)
            layers = (Layer("arm_lower", c.arm_thickness_mm, c.arm_material, material_model="elastic"),
                      Layer("tape", c.tape_thickness_mm, c.tape_material, material_model="cohesive"),
                      Layer("arm_upper", c.arm_thickness_mm, c.arm_material, material_model="elastic"))
        elif f is not None:
            size = (f.panel_a_mm, f.panel_b_mm)
            layers = (Layer("panel", f.panel_thickness_mm, f.panel_material, material_model="elastic"),
                      Layer("tape", f.tape_thickness_mm, f.tape_material, material_model="cohesive"))
        else:
            return
        for name, value in (("length_mm", size[0]), ("width_mm", size[1]), ("layers", layers)):
            object.__setattr__(self, name, value)


def tape_package(package_id: str, coupon: TapeCoupon) -> PackageSpec:
    """테이프 시편을 프로젝트에 저장하는 모양으로 싼다."""
    return PackageSpec(package_id, coupon.length_mm, coupon.width_mm, (), "tape", tape=coupon)


def frame_package(package_id: str, frame: TapeFrame) -> PackageSpec:
    """듀폰 프레임 시편을 프로젝트에 저장하는 모양으로 싼다."""
    return PackageSpec(package_id, frame.panel_a_mm, frame.panel_b_mm, (), "tape", frame=frame)


def tape_material_of(pkg: PackageSpec) -> str | None:
    """테이프 시편(DCB·ENF·듀폰 프레임)의 테이프 재료 이름. 테이프 시편이 아니거나 정보가 없으면 None."""
    specimen = pkg.tape or pkg.frame
    return None if specimen is None else specimen.tape_material


def compression_package(package_id: str, spec: CompressionSpecimen) -> PackageSpec:
    """압축 시편을 프로젝트에 저장하는 모양으로 싼다(정수 → 실수, 모양이 쓰지 않는 칸은 기본값)."""
    return PackageSpec(package_id, 0.0, 0.0, (), "compression", compression=cleaned(spec))


def is_layered(pkg: PackageSpec) -> bool:
    """적층 PKG(블록 PKG 포함)인가."""
    return pkg.kind == "layered"


def is_imported(pkg: PackageSpec) -> bool:
    """가져온 모델 PKG인가."""
    return pkg.kind == "imported"


def is_tape(pkg: PackageSpec) -> bool:
    """테이프 시편인가."""
    return pkg.kind == "tape"


def is_compression(pkg: PackageSpec) -> bool:
    """압축 시편인가(CHIT 하중 종류 "compression"과 다르다 — 시편 종류는 늘 이 함수로 묻는다)."""
    return pkg.kind == "compression"


def is_specimen(pkg: PackageSpec) -> bool:
    """PKG가 아닌 시편(테이프 시편·압축 시편)인가."""
    return is_tape(pkg) or is_compression(pkg)


# 가져온 상세 모델(.k)을 받는 시험: CHIT 충격(단계 9)과 압축 두 방식(단계 29 C4 — 장착면이 아래 평판에 닿는다)
IMPORTED_TESTS: tuple[str, ...] = ("impact.chit@1", "compression.static@1", "compression.impact@1")
IMPORTED_UNSUPPORTED_MSG = ("가져온 상세 모델은 CHIT 충격과 압축 시험(준정적·충격)에서 씁니다 — 굽힘·소형 충격에는 파라미터 "
                            "적층 PKG를 쓰세요(지지·압자가 닿는 면과 스팬을 정할 수 없습니다)")
FRAME_TEST, SHEAR_TEST = "tape.impact@1", "tape.shear@1"
FRAME_TESTS: tuple[str, ...] = (FRAME_TEST, SHEAR_TEST)      # 듀폰 프레임 시편을 쓰는 시험
TAPE_TESTS: tuple[str, ...] = ("tape.static@1", *FRAME_TESTS)    # 테이프 시편을 쓰는 시험
TAPE_UNSUPPORTED_MSG = "테이프 시편은 이 시험에 쓸 수 없습니다 — PKG를 고르세요"
TAPE_ONLY_MSG = "PKG는 이 시험에 쓸 수 없습니다 — 테이프 시편(DCB·ENF)을 고르세요"
FRAME_UNSUPPORTED_MSG = "듀폰 프레임 시편은 '테이프 고속'과 '테이프 고속 전단'에서 씁니다 — DCB·ENF 시편을 고르세요"
FRAME_ONLY_MSG = "이 시험에는 듀폰 프레임 시편을 고르세요"
MIXED_PLAN_MSG = ("PKG 시험과 테이프 시험은 한 계획에 함께 넣을 수 없습니다(계획 하나는 PKG나 시편 하나만 해석합니다) — "
                  "테이프 시험은 계획 파일을 따로 만드세요")


def mixed_plan_text(test_ids: Iterable[str]) -> str:
    """한 계획의 시험들에 PKG 시험과 테이프 시험이 섞였으면 안내 글, 아니면 빈 글."""
    return MIXED_PLAN_MSG if len({t in TAPE_TESTS for t in test_ids}) > 1 else ""


def package_test_issue(pkg: PackageSpec, test_id: str) -> Issue | None:
    """이 PKG·시편을 그 시험에 쓸 수 있으면 None, 없으면 이유(시험과 시편의 짝은 이 함수만 정한다)."""
    if test_id in FRAME_TESTS:
        if is_tape(pkg) and pkg.frame is not None:
            return None
        msg = FRAME_ONLY_MSG
    elif is_tape(pkg) != (test_id in TAPE_TESTS):
        msg = TAPE_UNSUPPORTED_MSG if is_tape(pkg) else TAPE_ONLY_MSG
    elif is_tape(pkg) and pkg.frame is not None:
        msg = FRAME_UNSUPPORTED_MSG
    elif is_imported(pkg) and test_id not in IMPORTED_TESTS:
        msg = IMPORTED_UNSUPPORTED_MSG
    elif is_compression(pkg) != (test_id in COMPRESSION_TESTS) and not is_imported(pkg):
        msg = COMPRESSION_UNSUPPORTED_MSG if is_compression(pkg) else COMPRESSION_ONLY_MSG
    else:
        return None
    return Issue(ErrorCode.INVALID_INPUT, "package.kind", msg)


COMPRESSION_TESTS: tuple[str, ...] = ("compression.static@1", "compression.impact@1")
COMPRESSION_UNSUPPORTED_MSG = "압축 시편은 압축 시험에서만 씁니다 — PKG를 고르세요"
COMPRESSION_ONLY_MSG = "이 시험에는 압축 시편이나 가져온 상세 모델을 고르세요"
MIXED_SPECIMEN_MSG = ("압축 시편과 PKG는 한 계획에 함께 넣을 수 없습니다(계획 하나는 PKG나 시편 하나만 해석합니다) — "
                      "압축 시험은 계획 파일을 따로 만드세요")


def mixed_package_text(pkgs: Iterable[PackageSpec]) -> str:
    """한 계획의 대상에 압축 시편과 PKG(가져온 PKG 포함)가 섞였으면 안내 글, 아니면 빈 글."""
    return MIXED_SPECIMEN_MSG if len({is_compression(p) for p in pkgs if not is_tape(p)}) > 1 else ""


def split_balls(pkg: PackageSpec) -> PackageSpec:
    """형상·메쉬에서 보는 PKG: 볼 배열이면 볼층만 블록 1(블록 0번)로 떼고, 그 위 층을 같은 크기의 블록으로 올린다. 볼과 그 위 층은
    절점을 공유하지 않고 블록끼리처럼 TIED로 묶인다. 층 순서(= 파트 ID)는 그대로다. 볼 배열이 아니거나 이미 볼층만의 블록이면 그대로."""
    if pkg.balls is None or not is_layered(pkg) or not pkg.layers:
        return pkg
    blocks = pkg.blocks or (Block("pkg", float(pkg.length_mm), float(pkg.width_mm)),)
    if sum(la.block == 0 for la in pkg.layers) < 2:
        return pkg if pkg.blocks else dataclasses.replace(pkg, blocks=blocks)
    taken, name = {b.name for b in blocks}, "balls"
    while name in taken:
        name += "_"
    base = dataclasses.replace(blocks[0], on_block=0)
    upper = tuple(dataclasses.replace(b, on_block=b.on_block + 1) for b in blocks[1:])
    layers = tuple(la if i == 0 else dataclasses.replace(la, block=la.block + 1) for i, la in enumerate(pkg.layers))
    return dataclasses.replace(pkg, layers=layers, blocks=(
        Block(name, float(pkg.length_mm), float(pkg.width_mm)), base, *upper))


def split_shift(pkg: PackageSpec) -> int:
    """`split_balls`가 블록 번호를 민 만큼(0 또는 1). 저장된 PKG의 칸을 가리키는 알림 경로를 되돌릴 때 쓴다."""
    return len(split_balls(pkg).blocks) - len(pkg.blocks)


def package_balls(pkg: PackageSpec) -> BallPlan | None:
    """볼 배열의 놓인 모양(PKG 밑면 가운데 기준). 볼 배열이 아니면 None."""
    if pkg.balls is None:
        return None
    return ball_plan(pkg.balls, float(pkg.layers[0].thickness_mm), float(pkg.length_mm), float(pkg.width_mm))


def package_height(pkg: PackageSpec) -> float:
    if is_imported(pkg) and pkg.imported is not None:
        return float(pkg.imported.height_mm)
    if getattr(pkg, "blocks", ()):
        return max(top for _, top in block_z_ranges(pkg))
    return float(sum(float(la.thickness_mm) for la in pkg.layers))


# ---------------------------------------------------------------- 다단 블록 배치(PKG 좌표, 단계 16)

def block_layer_indices(pkg: PackageSpec) -> tuple[tuple[int, ...], ...]:
    """블록별 평탄 층 인덱스(블록 순서, 블록 안 아래→위). 블록이 없으면 층 전체 한 묶음."""
    if not pkg.blocks:
        return (tuple(range(len(pkg.layers))),)
    out: list[list[int]] = [[] for _ in pkg.blocks]
    for i, la in enumerate(pkg.layers):
        if isinstance(la.block, int) and 0 <= la.block < len(out):
            out[la.block].append(i)
    return tuple(tuple(x) for x in out)


def _parent(pkg: PackageSpec, k: int) -> int | None:
    p = pkg.blocks[k].on_block
    return p if k > 0 and isinstance(p, int) and 0 <= p < k else None


def block_z_ranges(pkg: PackageSpec) -> tuple[tuple[float, float], ...]:
    """블록별 (밑면 z, 윗면 z), 전면 기준. 블록 밑면 = 놓이는 블록 윗면, 바닥 블록 밑면 = 0."""
    groups = block_layer_indices(pkg)
    out: list[tuple[float, float]] = []
    for k, idx in enumerate(groups):
        p = _parent(pkg, k) if pkg.blocks else None
        z0 = out[p][1] if p is not None else 0.0
        z = z0
        for i in idx:
            z = z + float(pkg.layers[i].thickness_mm)
        out.append((z0, z))
    return tuple(out)


def block_centers(pkg: PackageSpec) -> tuple[tuple[float, float], ...]:
    """블록 중심(PKG 좌표, PKG 중심 기준) = 누적 오프셋."""
    out: list[tuple[float, float]] = []
    for k, b in enumerate(pkg.blocks):
        p = _parent(pkg, k)
        base = out[p] if p is not None else (0.0, 0.0)
        out.append((base[0] + float(b.offset_x_mm), base[1] + float(b.offset_y_mm)) if k > 0 else (0.0, 0.0))
    return tuple(out)


def _plane_overlap(pkg: PackageSpec, centers: tuple[tuple[float, float], ...], i: int, j: int) -> tuple[float, float]:
    """두 블록 평면이 겹치는 길이 (x, y). 둘 다 양수여야 면적이 겹친다."""
    a, b = pkg.blocks[i], pkg.blocks[j]
    return tuple(min(ci + sa / 2, cj + sb / 2) - max(ci - sa / 2, cj - sb / 2)  # type: ignore[return-value]
                 for ci, cj, sa, sb in zip(centers[i], centers[j], (a.length_mm, a.width_mm), (b.length_mm, b.width_mm)))


def mold_indices(pkg: PackageSpec) -> tuple[int, ...]:
    """블록마다 그 블록을 감싸는 몰딩(오버몰드 블록) 인덱스, 없으면 -1(계약 stage34 §1). 몰딩과 같은 블록 위에 놓이고 평면이
    겹치는 블록과, 그 위에 쌓인 블록이 몰딩 안에 든다."""
    n = len(pkg.blocks)
    molds = [k for k, b in enumerate(pkg.blocks) if k > 0 and b.overmold]
    if not molds:
        return (-1,) * n
    centers = block_centers(pkg)
    out = [-1] * n
    for k in range(1, n):
        p = _parent(pkg, k)
        if p is None:
            continue
        if out[p] >= 0:                       # 몰딩 안 블록 위에 쌓은 블록
            out[k] = out[p]
        elif not pkg.blocks[k].overmold:
            out[k] = next((m for m in molds if _parent(pkg, m) == p
                           and min(_plane_overlap(pkg, centers, k, m)) > _BLOCK_TOL), -1)
    return tuple(out)


def material_slots(link_keys: tuple[str, ...], height_mm: float,
                   modes: dict[str, str] | None = None) -> tuple[Layer, ...]:
    """imported 재료 슬롯: 키 정렬, 두께 = H/n(합 = H), 같은 키의 기존 재료 모드 유지."""
    keys = sorted(set(link_keys))
    if not keys:
        return ()
    t = float(height_mm) / len(keys) if height_mm > 0 else 1.0
    modes = modes or {}
    return tuple(Layer(k, t, k, True, modes.get(k, "auto")) for k in keys)  # type: ignore[arg-type]

@dataclass(frozen=True, slots=True)
class RigidCylinder:
    name: str
    role: Literal["support", "punch"]
    center_x: float
    center_z: float
    radius: float
    y_min: float
    y_max: float
    material: str = field(default="rigid", metadata={OMIT_DEFAULT: True})   # rigid | steel | aluminum


@dataclass(frozen=True, slots=True)
class BlockGeom:
    """굽힘 좌표의 블록 한 개(배치 방향 적용). x = span 방향(중심 0), y = 0~폭, z = 두께(위 +)."""
    name: str
    index: int
    on_block: int
    x0: float
    x1: float
    y0: float
    y1: float
    layers: tuple[Layer, ...]                # 배치 방향 적용, 아래→위
    layer_z: tuple[float, ...]               # 층 경계 절대 z (len = 층 수 + 1)
    part_ids: tuple[int, ...] = ()           # layers와 같은 순서의 층 파트 ID(= 평탄 층 순서 1..N)
    mold: int = field(default=-1, metadata={OMIT_DEFAULT: True})    # 이 블록을 감싸는 몰딩 블록 인덱스(없으면 -1)
    balls: BallPlan | None = field(default=None, metadata={OMIT_DEFAULT: True})   # 볼 배열 블록(블록 0번만): (u, v) = (x, y)


@dataclass(frozen=True, slots=True)
class Geometry:
    package_id: str
    test_id: str
    orientation: str
    layers: tuple[Layer, ...]
    layer_z: tuple[float, ...]
    length_mm: float
    width_mm: float
    jigs: tuple[RigidCylinder, ...]
    initial_gap_mm: float
    flexure: FlexureGeometry | None          # None = 보의 굽힘 응력 식이 맞지 않는 시편(테이프)
    jig: JigProfile                          # 사용한 지그 프로필: 메쉬 분할·검사 허용차의 출처
    chit: ChitAssembly | None = None         # impact.chit@1 조립 형상(정준 좌표). 그 외 None
    # 3점굽힘 안착: along_length면 length_mm·width_mm가 PKG 폭·길이(span 방향이 x). 지그 x = span_offset_mm 기준
    bend_line: str = field(default="along_width", metadata={OMIT_DEFAULT: True})
    span_offset_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    # 다단 블록(단계 16). 있으면 layers·layer_z는 블록 1(바닥 블록)의 층·경계이고 나머지 블록은 여기로만 본다
    blocks: tuple[BlockGeom, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    tape: TapeAssembly | None = field(default=None, metadata={OMIT_DEFAULT: True})   # tape.static@1 조립 형상
    dupont: DupontAssembly | None = field(default=None, metadata={OMIT_DEFAULT: True})   # tape.impact@1 조립 형상(정준 좌표)
    compression: CompressionAssembly | None = field(default=None, metadata={OMIT_DEFAULT: True})  # 압축 조립 형상
    dupont_shear: ShearAssembly | None = field(default=None, metadata={OMIT_DEFAULT: True})   # tape.shear@1 조립 형상


def _pos(x: object) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x) and x > 0


def validate_package(pkg: PackageSpec) -> tuple[Issue, ...]:
    """패키지 자체 검사(모두 INVALID_INPUT): 길이·폭 양수, 1 ≤ 층 수 ≤ MAX_LAYERS, 층 이름 중복,
    두께 양수, 재료 키 형식, 재료 모드 값. 같은 재료의 모드 일치는 `material_modes`가 검사한다.
    테이프 시편은 시편 검사만 하고, 저장을 막지 않는 경고는 `tape_coupon.coupon_issues`로 따로 읽는다."""
    if is_compression(pkg):
        return _validate_compression(pkg)
    if is_tape(pkg):
        return _validate_tape(pkg)
    issues: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    if not _pos(pkg.length_mm):
        bad("package.length_mm", "길이는 양수여야 한다")
    if not _pos(pkg.width_mm):
        bad("package.width_mm", "폭은 양수여야 한다")
    blocks = getattr(pkg, "blocks", ())
    if not pkg.layers:
        bad("package.layers", "층이 1개 이상 필요하다")
    elif len(pkg.layers) > MAX_LAYERS and not blocks:
        bad("package.layers", f"층은 최대 {MAX_LAYERS}개다: {len(pkg.layers)}")
    names = [la.name for la in pkg.layers]
    if len(set(names)) != len(names):
        bad("package.layers", "층 이름이 중복된다")
    for i, la in enumerate(pkg.layers):
        if not _pos(la.thickness_mm):
            bad(f"package.layers[{i}].thickness_mm", "두께는 양수여야 한다")
        if not isinstance(la.material, str) or not _MATERIAL_RE.match(la.material):
            bad(f"package.layers[{i}].material", f"재료 이름 형식 오류: {la.material!r}")
        if la.material_model not in LAYER_MATERIAL_MODES:
            bad(f"package.layers[{i}].material_model", f"알 수 없는 재료 모드: {la.material_model!r}")
    if is_imported(pkg):
        if pkg.imported is None:
            bad("package.imported", "kind=imported에는 가져온 모델 정보가 필요하다")
        else:
            issues.extend(validate_imported_config(pkg.imported, pkg.length_mm, pkg.width_mm))
            if sorted(la.material for la in pkg.layers) != list(pkg.imported.link_keys()):
                bad("package.layers", "가져온 패키지의 재료 자리가 연결 재료 이름과 다르다")
    elif is_layered(pkg):
        if pkg.imported is not None:
            bad("package.imported", "kind=layered에는 가져온 모델 정보가 없어야 한다")
    else:
        bad("package.kind", f"알 수 없는 패키지 종류: {pkg.kind!r}")
    for name in ("tape", "frame"):
        if getattr(pkg, name) is not None:
            bad(f"package.{name}", "PKG에는 테이프 시편 정보를 함께 둘 수 없습니다")
    if pkg.compression is not None:
        bad("package.compression", "PKG에는 압축 시편 정보를 함께 둘 수 없습니다")
    if blocks:
        if is_imported(pkg):
            bad("package.blocks", "가져온 패키지(kind=imported)에는 블록을 둘 수 없다")
        _validate_blocks(pkg, bad)
    else:
        for i, la in enumerate(pkg.layers):
            if getattr(la, "block", 0) != 0:
                bad(f"package.layers[{i}].block", f"블록이 없는 PKG의 층 block은 0이어야 한다: {la.block!r}")
    if pkg.balls is not None:
        _validate_balls(pkg, bad, ok=not issues)
    return tuple(issues)


def _validate_balls(pkg: PackageSpec, bad, ok: bool) -> None:  # noqa: ANN001
    """볼 배열 규칙(계약 ball-array §2). 경로 `package.balls.<칸>`. `ok` = 층·블록에 다른 오류가 없음(배치까지 본다)."""
    if not is_layered(pkg):
        bad("package.balls", "볼 배열은 층을 쌓은 PKG에서만 씁니다")
        return
    if not pkg.layers:
        return
    first = pkg.layers[0]
    if first.material_model == BALL_LAYER:
        bad("package.layers[0].material_model", f"층 {first.name}: 볼 배열은 볼을 하나씩 만들므로 솔더 본래 재료를 씁니다. 재료 모델 "
                                                "'볼층 등가(방향별)'와 함께 쓰면 두 번 약해집니다")
    array_errors(pkg.balls, float(first.thickness_mm) if _pos(first.thickness_mm) else 0.0, pkg.length_mm, pkg.width_mm,
                 lambda name, msg: bad(f"package.balls.{name}" if name else "package.balls", msg))
    same = [i for i, la in enumerate(pkg.layers) if i > 0 and la.block == first.block]
    if same and not pkg.layers[same[0]].bonded_to_below:
        bad(f"package.layers[{same[0]}].bonded_to_below", f"볼 배열 위 층 {pkg.layers[same[0]].name}은 볼에 붙어 있어야 합니다")
    if not ok:
        return
    if not same and len(pkg.blocks) < 2:
        bad("package.balls", "볼 위에 붙을 층이 없습니다. 볼층 위에 기판 층을 더하세요")
        return
    if same:
        return
    view, centers = split_balls(pkg), block_centers(pkg)
    rects = [(cx - b.length_mm / 2, cx + b.length_mm / 2, cy - b.width_mm / 2, cy + b.width_mm / 2)
             for b, (cx, cy) in zip(view.blocks, centers) if b.on_block == 0]
    try:
        loose = uncovered(package_balls(pkg), rects)  # type: ignore[arg-type]
    except (ValueError, ZeroDivisionError, OverflowError):      # 볼 치수 오류는 위에서 알렸다
        return
    if loose:
        bad("package.balls.masks", f"볼 {loose:,}개가 위 블록 밑면을 벗어나 붙을 곳이 없습니다. 그 자리를 마스킹하세요")


def _validate_tape(pkg: PackageSpec) -> tuple[Issue, ...]:
    """테이프 시편의 오류(모두 INVALID_INPUT, 치수·재료 경로 `package.tape.<칸>` 또는 `package.frame.<칸>`). 경고는 빼고
    돌려준다. DCB·ENF(`tape`)와 듀폰 프레임(`frame`) 가운데 정확히 하나가 있어야 한다."""
    issues: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    if not isinstance(pkg.package_id, str) or not _COUPON_ID_RE.fullmatch(pkg.package_id):
        bad("package.package_id", f"시편 ID는 영문 소문자나 숫자로 시작하고 영문 소문자·숫자·_·-만 쓸 수 있습니다"
                                  f"(64자까지, 넣은 값 {pkg.package_id!r})")

    def materials(specimen: object, base: str, names: tuple[str, str]) -> None:
        for name in names:
            material = getattr(specimen, name)
            if not isinstance(material, str) or not _MATERIAL_RE.fullmatch(material):
                bad(f"{base}.{name}", f"재료 이름에는 영문 소문자·숫자·_만 쓸 수 있습니다(넣은 값 {material!r})")

    if pkg.tape is not None and pkg.frame is not None:
        bad("package.frame", "DCB·ENF 시편과 듀폰 프레임 시편을 한 ID에 함께 둘 수 없습니다 — 시편을 따로 만드세요")
    elif pkg.tape is not None:
        issues += [i for i in coupon_issues(pkg.tape, "package.tape") if i.severity == "error"]
        materials(pkg.tape, "package.tape", ("arm_material", "tape_material"))
    elif pkg.frame is not None:
        issues += validate_frame(pkg.frame, "package.frame")
        materials(pkg.frame, "package.frame", ("panel_material", "tape_material"))
    else:
        bad("package.tape", "테이프 시편의 치수와 재료가 없습니다")
    if pkg.imported is not None:
        bad("package.imported", "테이프 시편에는 가져온 모델을 함께 둘 수 없습니다")
    if pkg.blocks:
        bad("package.blocks", "테이프 시편에는 블록을 둘 수 없습니다")
    return tuple(issues)


def _validate_compression(pkg: PackageSpec) -> tuple[Issue, ...]:
    """압축 시편의 오류(모두 INVALID_INPUT, 경로 `package.compression.<칸>`). 경고는 `specimen_warnings`로 따로 읽는다."""
    issues: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    if not isinstance(pkg.package_id, str) or not _COUPON_ID_RE.fullmatch(pkg.package_id):
        bad("package.package_id", f"시편 ID는 영문 소문자나 숫자로 시작하고 영문 소문자·숫자·_·-만 쓸 수 있습니다"
                                  f"(64자까지, 넣은 값 {pkg.package_id!r})")
    if pkg.compression is None:
        bad("package.compression", "압축 시편의 모양·치수와 재료가 없습니다")
    else:
        issues += specimen_errors(pkg.compression, "package.compression")
    if pkg.imported is not None:
        bad("package.imported", "압축 시편에는 가져온 모델을 함께 둘 수 없습니다")
    if pkg.blocks:
        bad("package.blocks", "압축 시편에는 블록을 둘 수 없습니다")
    for name in ("tape", "frame"):
        if getattr(pkg, name) is not None:
            bad(f"package.{name}", "압축 시편에는 테이프 시편 정보를 함께 둘 수 없습니다")
    return tuple(issues)


def _mm(v: float) -> str:
    """메시지용 mm 값: 소수 셋째 자리까지, 끝 0 제거(최소 한 자리), 음수는 '−'."""
    t = f"{float(v) + 0.0:.3f}".rstrip("0")
    return (t + "0" if t.endswith(".") else t).replace("-", "−")


def _excess_mm(v: float) -> str:
    """넘친 양(양수) 메시지용: 소수 셋째 자리에서 0이 되는 작은 넘침은 '<0.001'로 보인다."""
    t = _mm(v)
    return "<0.001" if t == "0.0" else t


def _validate_blocks(pkg: PackageSpec, bad) -> None:  # noqa: ANN001
    """블록 규칙(계약 stage16 §2). 모두 INVALID_INPUT, 경로 `package.blocks[i].<필드>`."""
    blocks = pkg.blocks
    n = len(blocks)
    if n > MAX_BLOCKS:
        bad("package.blocks", f"블록은 1~{MAX_BLOCKS}개다: {n}")
    names = [b.name for b in blocks]
    if len(set(names)) != len(names):
        bad("package.blocks", "블록 이름이 중복된다")
    sized: list[bool] = []
    for i, b in enumerate(blocks):
        p = f"package.blocks[{i}]"
        if not isinstance(b.name, str) or not _BLOCK_NAME_RE.match(b.name):
            bad(f"{p}.name", f"블록 이름 형식 오류(소문자·숫자·_, 1~32자): {b.name!r}")
        ok = True
        for f, what in (("length_mm", "길이"), ("width_mm", "폭")):
            if not _pos(getattr(b, f)):
                bad(f"{p}.{f}", f"블록 {what}는 양수여야 한다")
                ok = False
        for f in ("offset_x_mm", "offset_y_mm"):
            v = getattr(b, f)
            if not (isinstance(v, (int, float)) and math.isfinite(v)):
                bad(f"{p}.{f}", "유한한 값이어야 한다")
                ok = False
        if i == 0:
            if b.on_block != -1:
                bad(f"{p}.on_block", f"첫 블록(바닥)은 on_block = -1이어야 한다: {b.on_block!r}")
            for f in ("offset_x_mm", "offset_y_mm"):
                if ok and getattr(b, f) != 0:
                    bad(f"{p}.{f}", "첫 블록(바닥)의 오프셋은 0이어야 한다")
            if ok and _pos(pkg.length_mm) and abs(b.length_mm - pkg.length_mm) > _BLOCK_TOL:
                bad(f"{p}.length_mm", f"첫 블록 길이 {_mm(b.length_mm)} mm는 PKG 길이 {_mm(pkg.length_mm)} mm와 "
                                      f"같아야 한다")
            if ok and _pos(pkg.width_mm) and abs(b.width_mm - pkg.width_mm) > _BLOCK_TOL:
                bad(f"{p}.width_mm", f"첫 블록 폭 {_mm(b.width_mm)} mm는 PKG 폭 {_mm(pkg.width_mm)} mm와 같아야 한다")
        elif not (isinstance(b.on_block, int) and not isinstance(b.on_block, bool) and 0 <= b.on_block < i):
            bad(f"{p}.on_block", f"on_block은 0 이상 {i} 미만이어야 한다: {b.on_block!r}")
            ok = False
        sized.append(ok)
    for i, b in enumerate(blocks[1:], start=1):
        if not sized[i] or not sized[b.on_block]:
            continue
        p = f"package.blocks[{i}]"
        par = blocks[b.on_block]
        fits = True
        for f, what, off, axis in (("length_mm", "길이", "offset_x_mm", "dx"), ("width_mm", "폭", "offset_y_mm", "dy")):
            size, psize = float(getattr(b, f)), float(getattr(par, f))
            if size > psize + _BLOCK_TOL:
                bad(f"{p}.{f}", f"블록 {b.name} {what} {_mm(size)} mm가 놓이는 블록 {par.name} {what} "
                                f"{_mm(psize)} mm보다 크다")
                fits = False
                continue
            lim = (psize - size) / 2.0
            d = float(getattr(b, off))
            if abs(d) > lim + _BLOCK_TOL:
                bad(f"{p}.{off}", f"블록 {b.name} {axis} {_mm(d)} mm: 놓이는 블록 {par.name} 엣지를 "
                                  f"{_excess_mm(abs(d) - lim)} mm 넘는다 — 허용 {_mm(-lim)} ~ {_mm(lim)} mm")
                fits = False
        sized[i] = sized[i] and fits
    # 같은 블록 위 형제끼리 평면 내부 겹침(변 맞닿음 허용)
    centers = block_centers(pkg)
    for j in range(1, n):
        for i in range(1, j):
            a, b = blocks[i], blocks[j]
            if a.on_block != b.on_block or not (sized[i] and sized[j]):
                continue
            if bool(a.overmold) != bool(b.overmold):       # 몰딩과 다이: _validate_overmold가 감싸는지 본다
                continue
            ox, oy = _plane_overlap(pkg, centers, i, j)
            if ox > _BLOCK_TOL and oy > _BLOCK_TOL:
                bad(f"package.blocks[{j}]", f"블록 {b.name}와 {a.name}가 같은 블록 {blocks[b.on_block].name} 위에서 "
                                           f"겹친다({_mm(ox)} × {_mm(oy)} mm, 변 맞닿음만 허용)")
    if any(b.overmold for b in blocks):
        _validate_overmold(pkg, bad, sized)
    # 층: 소속 범위, 블록 순서 연속, 블록마다 1~MAX_LAYERS, 전체 ≤ MAX_TOTAL_LAYERS
    prev = 0
    in_order = True
    for i, la in enumerate(pkg.layers):
        blk = getattr(la, "block", 0)
        if not (isinstance(blk, int) and not isinstance(blk, bool) and 0 <= blk < n):
            bad(f"package.layers[{i}].block", f"층 {la.name}의 블록 인덱스가 범위(0~{n - 1}) 밖이다: {blk!r}")
            in_order = False
            continue
        if blk < prev:
            in_order = False
        prev = blk
    if not in_order:
        bad("package.layers", "층은 블록 순서(블록 0의 층 → 블록 1의 층 …)로 이어져야 한다")
    for k, idx in enumerate(block_layer_indices(pkg)):
        if not idx:
            bad(f"package.blocks[{k}]", f"블록 {blocks[k].name}에 층이 없다")
        elif len(idx) > MAX_LAYERS:
            bad(f"package.blocks[{k}]", f"블록 {blocks[k].name}의 층은 최대 {MAX_LAYERS}개다: {len(idx)}")
    if len(pkg.layers) > MAX_TOTAL_LAYERS:
        bad("package.layers", f"PKG 전체 층은 최대 {MAX_TOTAL_LAYERS}개다: {len(pkg.layers)}")


def _validate_overmold(pkg: PackageSpec, bad, sized: list[bool]) -> None:  # noqa: ANN001
    """오버몰드 규칙(계약 stage34 §2). 평면 문제는 `package.blocks[몰딩].overmold`, 높이 문제는 몰딩 맨 위 층의
    `thickness_mm`, 비접합 층은 그 층의 `bonded_to_below`에 건다. 치수·위치가 틀린 블록은 위 검사가 이미 알렸으므로 건너뛴다."""
    blocks = pkg.blocks
    n = len(blocks)
    for k, b in enumerate(blocks):
        if not isinstance(b.overmold, bool):
            bad(f"package.blocks[{k}].overmold", f"오버몰드는 켬(true)이나 끔(false)이어야 한다: {b.overmold!r}")
            return
    if blocks[0].overmold:
        bad("package.blocks[0].overmold", "블록 1(바닥, 기판)은 오버몰드로 쓸 수 없다 — 기판 위 몰딩 블록에서 켠다")
    centers = block_centers(pkg)
    groups = block_layer_indices(pkg)
    inside = mold_indices(pkg)
    zr = block_z_ranges(pkg)
    for m in range(1, n):
        b = blocks[m]
        if not b.overmold or not sized[m]:
            continue
        path = f"package.blocks[{m}].overmold"
        if inside[m] >= 0:
            bad(path, f"몰딩 {b.name}이 다른 몰딩 {blocks[inside[m]].name} 안에 있다 — 몰딩 안에 몰딩을 둘 수 없다")
            continue
        inner = [j for j in range(1, n) if inside[j] == m]
        if not inner:
            bad(path, f"몰딩 {b.name}이 감쌀 블록이 없다 — 다이를 같은 {blocks[b.on_block].name} 윗면, 몰딩 평면 안에 놓는다")
            continue
        if not all(sized[j] for j in inner):
            continue
        out = []
        for j in inner:
            if blocks[j].on_block != b.on_block:            # 다이 위에 쌓은 블록은 다이 평면 안이다(블록 크기·위치 검사)
                continue
            size = (blocks[j].length_mm, blocks[j].width_mm)
            over = max(abs(cj - cm) + sj / 2 - sm / 2
                       for cj, cm, sj, sm in zip(centers[j], centers[m], size, (b.length_mm, b.width_mm)))
            if over > _BLOCK_TOL:
                out.append(f"블록 {blocks[j].name}가 몰딩 {b.name} 밖으로 {_excess_mm(over)} mm 나간다")
        if out:
            bad(path, " · ".join(out) + " — 몰딩 크기나 dx·dy를 고친다")
            continue
        layers = [i for j in (m, *inner) for i in groups[j]]
        if not groups[m] or not all(_pos(pkg.layers[i].thickness_mm) for i in layers):
            continue                                        # 층 두께 오류는 층 검사가 알린다
        loose = [i for j in (m, *inner) for i in groups[j][1:] if not pkg.layers[i].bonded_to_below]
        for i in loose:
            bad(f"package.layers[{i}].bonded_to_below",
                f"층 {pkg.layers[i].name}: 오버몰드 안에서는 층을 떼어 둘 수 없다(다이와 몰딩은 절점을 공유한다)")
        top = max(inner, key=lambda j: zr[j][1])
        short = zr[top][1] - zr[m][1]
        if short > _BLOCK_TOL:
            bad(f"package.layers[{groups[m][-1]}].thickness_mm",
                f"몰딩 {b.name} 높이 {_mm(zr[m][1] - zr[m][0])} mm가 감싸는 블록 {blocks[top].name} 윗면 "
                f"{_mm(zr[top][1] - zr[m][0])} mm보다 낮다 — 몰딩 두께(놓이는 면부터 잰 높이)를 {_excess_mm(short)} mm 이상 키운다")
            continue
        z = zr[m][0]
        area = float(b.length_mm) * float(b.width_mm)
        for i in groups[m]:                                 # 층마다 몰딩 재료가 남는가
            z0, z = z, z + float(pkg.layers[i].thickness_mm)
            filled = sum(float(blocks[j].length_mm) * float(blocks[j].width_mm)
                         * max(0.0, min(z, zr[j][1]) - max(z0, zr[j][0])) for j in inner)
            if filled >= area * (z - z0) * (1.0 - 1e-9):
                bad(path, f"몰딩 {b.name}의 층 {pkg.layers[i].name} 자리를 안쪽 블록이 모두 차지한다 — 몰딩을 다이보다 크게 한다")


def material_modes(pkg: PackageSpec) -> tuple[tuple[str, MaterialMode], ...]:
    """재료 키 → 모드(재료 키 정렬, "auto" 재료는 생략). 같은 재료 키의 층끼리 모드가 다르거나
    모드 값이 잘못되면 INVALID_INPUT(path "package.layers[i].material_model"). 테이프 시편은 모드가 시편에서 정해지므로
    검사 없이 판 = elastic, 테이프 = cohesive다(재료 이름은 `validate_package`가 본다)."""
    if is_tape(pkg):
        return tuple(sorted({la.material: la.material_model for la in pkg.layers}.items()))
    seen: dict[str, tuple[int, str]] = {}
    issues: list[Issue] = []
    for i, la in enumerate(pkg.layers):
        path = f"package.layers[{i}].material_model"
        if la.material_model not in LAYER_MATERIAL_MODES:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path,
                                f"알 수 없는 재료 모드: {la.material_model!r}"))
            continue
        prev = seen.get(la.material)
        if prev is None:
            seen[la.material] = (i, la.material_model)
        elif prev[1] != la.material_model:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path,
                                f"재료 {la.material!r}의 모드가 층 {prev[0]}({prev[1]!r})와 다르다: "
                                f"{la.material_model!r}"))
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, "층별 재료 모드가 올바르지 않다", issues=tuple(issues))
    return tuple((m, mode) for m, (_, mode) in sorted(seen.items())  # type: ignore[misc]
                 if mode != "auto")


def _validate(pkg: PackageSpec, setup: TestSetup) -> list[Issue]:
    issues: list[Issue] = list(validate_package(pkg))

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    jig = setup.jig
    if setup.orientation not in ("front", "rear"):
        bad("setup.orientation", f"알 수 없는 배치 방향: {setup.orientation!r}")
    for f in ("support_radius_mm", "support_span_mm", "punch_radius_mm",
              "radial_thickness_fraction"):
        if not _pos(getattr(jig, f)):
            bad(f"jig.{f}", "양수여야 한다")
    if not (0 < jig.radial_thickness_fraction < 1):
        bad("jig.radial_thickness_fraction", "0과 1 사이여야 한다")
    if jig.arc_divisions < 2 or jig.arc_divisions % 2:
        bad("jig.arc_divisions", "2 이상 짝수여야 한다")
    if not (isinstance(jig.initial_gap_mm, (int, float)) and jig.initial_gap_mm >= 0):
        bad("jig.initial_gap_mm", "0 이상이어야 한다")
    for f in ("gap_tolerance_mm", "penetration_tolerance_mm", "symmetry_tolerance_mm"):
        v = getattr(jig, f)
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v >= 0):
            bad(f"jig.{f}", "0 이상 유한값이어야 한다")
    span_len = pkg.width_mm if setup.bend_line == "along_length" else pkg.length_mm
    if setup.bend_line not in ("along_width", "along_length"):
        bad("setup.bend_line", f"알 수 없는 굽힘선: {setup.bend_line!r}")
    off = setup.span_offset_mm
    if not (isinstance(off, (int, float)) and math.isfinite(off)):
        bad("setup.span_offset_mm", "유한한 값이어야 한다")
        off = 0.0
    if _pos(span_len) and _pos(jig.support_span_mm):
        if jig.support_span_mm >= span_len:
            bad("jig.support_span_mm", "지지 스팬은 시편의 스팬 방향 길이보다 작아야 한다")
        elif jig.support_span_mm / 2.0 + abs(off) >= span_len / 2.0:
            bad("setup.span_offset_mm", f"스팬 이동 {off:g} mm면 지지 지그가 시편 밖으로 나간다 "
                                        f"(|이동| < {(span_len - jig.support_span_mm) / 2.0:g} mm)")
    if jig.kind == "four_point":
        ls = jig.load_span_mm
        if not _pos(ls) or not ls < jig.support_span_mm:
            bad("jig.load_span_mm", "4점 하중 스팬은 0보다 크고 지지 스팬보다 작아야 한다")
    if (pkg.blocks or pkg.balls) and not issues:
        issues.extend(i for i in _block_layout(pkg, setup)[1] if i.severity == "error")
    return issues


def validate_setup(pkg: PackageSpec, setup: TestSetup) -> list[Issue]:
    """메쉬 없이 시험 설정이 이 PKG에 맞는지만 검사한다(지그 치수·span·스팬 이동 등). PKG 자체 문제는 뺀다."""
    if not is_layered(pkg):
        return []
    own = set(validate_package(pkg))
    return [i for i in _validate(pkg, setup) if i not in own]


def setup_warnings(pkg: PackageSpec, setup: TestSetup) -> list[Issue]:
    """검사 실패가 아닌 형상 경고(severity="warning"). 블록 PKG 전면에서 가압선 열린 구간 (x − R, x + R) 안에
    블록 엣지가 있으면 경고한다(엣지 = x ± R은 경고 없음). 블록이 없거나 형상 오류가 있으면 빈 목록."""
    if not is_layered(pkg) or not (pkg.blocks or pkg.balls) or _validate(pkg, setup):
        return []
    return [i for i in _block_layout(pkg, setup)[1] if i.severity == "warning"]


def _orient_layers(layers: tuple[Layer, ...], orientation: str) -> tuple[Layer, ...]:
    """rear: 층 순서를 뒤집고 접합 플래그를 새 순서의 '아래층과의 경계'에 맞게 옮긴다."""
    if orientation != "rear" or len(layers) < 2:
        return layers
    flags = [la.bonded_to_below for la in layers]
    new_flags = [flags[0], *reversed(flags[1:])]
    return tuple(dataclasses.replace(la, bonded_to_below=f)
                 for la, f in zip(reversed(layers), new_flags))


def _body(blocks: Sequence[BlockGeom]) -> BlockGeom:
    """PKG 외곽을 덮는 바닥 블록. 볼 배열이면 볼 위에 놓인 블록 가운데 가장 넓은 것이다."""
    if blocks[0].balls is None:
        return blocks[0]
    return max((b for b in blocks if b.on_block == 0), key=lambda b: (b.x1 - b.x0) * (b.y1 - b.y0))


def _block_layout(pkg: PackageSpec, setup: TestSetup
                  ) -> tuple[tuple[BlockGeom, ...], list[Issue], tuple[RigidCylinder, ...], float]:
    """블록 PKG의 굽힘 좌표 배치(계약 stage16 §3): (블록들, 오류·경고, 지그, 총 높이 H).
    PKG·지그 치수 검사를 통과한 입력에서만 부른다. 볼 배열은 `split_balls`로 나눈 블록으로 돌려준다(알림 경로는 저장된 PKG 기준)."""
    issues: list[Issue] = []
    jig = setup.jig
    shift, has_blocks = split_shift(pkg), bool(pkg.blocks)
    pkg = split_balls(pkg)
    ball0 = package_balls(pkg)

    def where(k: int) -> str:
        return f"package.blocks[{k - shift}]" if has_blocks and k >= shift else "package.balls"

    if jig.kind not in ("three_point", "four_point"):
        issues.append(Issue(ErrorCode.INVALID_INPUT, "package.blocks" if has_blocks else "package.balls",
                            f"{BLOCK_BEND_TESTS_MSG if has_blocks else BALL_BEND_TESTS_MSG}: {setup.test_id}"))
    along_length = setup.bend_line == "along_length"
    rear = setup.orientation == "rear"
    length = float(pkg.width_mm if along_length else pkg.length_mm)
    width = float(pkg.length_mm if along_length else pkg.width_mm)
    groups = block_layer_indices(pkg)
    zr = block_z_ranges(pkg)
    total = max(top for _, top in zr)
    centers = block_centers(pkg)
    inside = mold_indices(pkg)
    blocks: list[BlockGeom] = []
    for k, b in enumerate(pkg.blocks):
        cx, cy = centers[k]
        if k == 0:
            sx, sy, xc, yc = length, width, 0.0, width / 2.0
        elif along_length:
            sx, sy, xc, yc = float(b.width_mm), float(b.length_mm), cy, width / 2.0 + cx
        else:
            sx, sy, xc, yc = float(b.length_mm), float(b.width_mm), cx, width / 2.0 + cy
        x0, x1, y0, y1 = xc - sx / 2.0, xc + sx / 2.0, yc - sy / 2.0, yc + sy / 2.0
        layers = tuple(pkg.layers[i] for i in groups[k])
        z = [zr[k][0]]
        for la in layers:
            z.append(z[-1] + float(la.thickness_mm))
        pids = tuple(i + 1 for i in groups[k])
        if rear:   # span 축(x) 기준 180° 회전: y → 폭 − y, z → H − z, 블록 안 층 순서·접합 플래그는 _orient_layers
            y0, y1 = width - y1, width - y0
            z = [total - v for v in reversed(z)]
            layers = _orient_layers(layers, "rear")
            pids = tuple(reversed(pids))
        balls = None
        if k == 0 and ball0 is not None:                      # PKG (x, y) → 시험 (x, y): 위 블록 식과 같은 회전·뒤집기
            balls = ball0.moved(along_length, 1.0, -1.0 if rear else 1.0, 0.0, width / 2.0)
        blocks.append(BlockGeom(b.name, k, int(b.on_block), x0, x1, y0, y1, layers, tuple(z), pids, inside[k], balls))

    off = float(setup.span_offset_mm)
    jl = jig.jig_length_mm if jig.jig_length_mm > 0 else width + 2.0
    jy0 = width / 2.0 - jl / 2.0
    jy1 = width / 2.0 + jl / 2.0
    half = jig.support_span_mm / 2.0
    rs = float(jig.support_radius_mm)
    rp = float(jig.punch_radius_mm)
    gap = float(jig.initial_gap_mm)
    tol = _BLOCK_TOL

    def punch_z(x: float) -> float:
        """가압 원통 중심 z(보완 12-14): 원호와 시편 윗면의 실제 최소 연직 간격 = gap.
        max_b(top_b + √(R² − d_b²)) + gap, b = x 범위(닫힌 구간)가 [x − R, x + R]와 겹치는 블록,
        d_b = x에서 블록 b의 x 범위까지 거리(덮으면 0). 덮는 블록은 지금 식(top + gap + R) 그대로 더한다.
        후면은 바닥 블록(맨 위, 전 길이)이 최댓값을 정한다."""
        best = -math.inf
        for bg in blocks:
            if bg.balls is not None:            # 후면에서 볼을 누른다: 볼 사이로 들어가는 만큼 낮다
                sag = roller_sag(bg.balls, x, rp, jy0, jy1)
                if rear and sag is not None:
                    best = max(best, bg.layer_z[-1] + gap + rp - sag)
                continue
            if bg.x0 <= x + rp + tol and bg.x1 >= x - rp - tol:
                d = max(0.0, bg.x0 - x, x - bg.x1)
                top = bg.layer_z[-1]
                best = max(best, top + gap + rp if d == 0.0 else top + math.sqrt(max(0.0, rp * rp - d * d)) + gap)
        return best

    # 지지: 윗점 = 블록 1 밑면(전면 0, 후면 = 위 블록들 사이 높이). 후면은 위 블록이 지지선에 걸리면 안 된다.
    # 후면에서 몰딩(오버몰드)이 두 지지선을 모두 덮으면 몰딩 면이 받침에 닿는다(계약 stage34 §3)
    base = _body(blocks)
    if rear:
        base = min((bg for bg in blocks if pkg.blocks[bg.index].overmold and bg.x0 <= off - half - rs + tol
                    and bg.x1 >= off + half + rs - tol), key=lambda bg: bg.layer_z[0], default=base)
    zs = base.layer_z[0] - rs
    lifts = [0.0, 0.0]
    if ball0 is not None and not rear:         # 받침은 볼 바닥(z = 0)에, 볼이 없으면 기판 밑면에 닿는다
        plan, floor = blocks[0].balls, blocks[0].layer_z[-1]
        assert plan is not None
        zs = -rs
        for k, xs in enumerate((off - half, off + half)):
            sag = roller_sag(plan, xs, rs, jy0, jy1)
            lifts[k] = floor if sag is None else min(sag, floor)
        if abs(lifts[0] - lifts[1]) > _SUPPORT_TILT_MM:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "package.balls.masks", (
                f"두 받침이 닿는 높이가 {abs(lifts[0] - lifts[1]):.3g} mm 다릅니다(한쪽만 볼에 닿음). 해석은 PKG를 기울이지 않고 받침 "
                "높이를 맞춥니다. 마스킹이나 스팬 이동을 확인하세요"), "warning"))
    for xs in (off - half, off + half) if rear else ():
        for bg in blocks[1:]:
            if bg.mold >= 0 or bg.index == base.index or (base.index > _body(blocks).index and bg.layer_z[0] >= base.layer_z[0] - tol):
                continue                                # 몰딩 안이거나, 받침에 닿은 몰딩 면보다 튀어나오지 않는다
            if bg.x0 <= xs + rs + tol and bg.x1 >= xs - rs - tol:
                issues.append(Issue(ErrorCode.INVALID_INPUT, where(bg.index),
                                    f"블록 {bg.name}이 지지선 x={xs:g}에 걸린다 — dx 또는 스팬 조정"))
    sm, pm = setup.support_material, setup.punch_material
    jigs = [RigidCylinder("support_left", "support", off - half, zs + lifts[0], rs, jy0, jy1, sm),
            RigidCylinder("support_right", "support", off + half, zs + lifts[1], rs, jy0, jy1, sm)]
    if jig.kind == "four_point":
        lh = float(jig.load_span_mm) / 2.0  # type: ignore[arg-type]
        zl, zr_ = punch_z(off - lh), punch_z(off + lh)
        if abs(zl - zr_) > _PUNCH_Z_TOL:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "package.blocks" if has_blocks else "package.balls",
                                f"4점 가압선 아래 높이가 다르다(x={off - lh:g}: {_mm(zl - gap - rp)} mm, "
                                f"x={off + lh:g}: {_mm(zr_ - gap - rp)} mm, 차이 {abs(zl - zr_):.2g} mm) — 블록 배치 또는 하중 스팬 조정"))
        jigs += [RigidCylinder("punch_left", "punch", off - lh, zl, rp, jy0, jy1),
                 RigidCylinder("punch_right", "punch", off + lh, zr_, rp, jy0, jy1)]
    else:
        jigs.append(RigidCylinder("punch", "punch", off, punch_z(off), rp, jy0, jy1, pm))
    if not rear:   # 가압선 열린 구간 (x − R, x + R) 안 블록 엣지: 경고(검사 실패 아님). 엣지 = x ± R은 경고 없음
        for cyl in jigs:
            if cyl.role != "punch":
                continue
            for bg in blocks:
                if bg.mold >= 0 or bg.balls is not None:    # 몰딩 안 블록의 엣지와 볼에는 압자가 닿지 않는다
                    continue
                edges = [e for e in (bg.x0, bg.x1) if cyl.center_x - rp + tol < e < cyl.center_x + rp - tol]
                if edges:
                    issues.append(Issue(ErrorCode.INVALID_INPUT, where(bg.index),
                                        f"가압선이 블록 모서리에 걸린다: {cyl.name} x={cyl.center_x:g} ± R {rp:g} mm "
                                        f"안에 블록 {bg.name} 엣지 x={edges[0]:g}", "warning"))
    return tuple(blocks), issues, tuple(jigs), total


def _build_block_geometry(pkg: PackageSpec, setup: TestSetup) -> Geometry:
    jig = setup.jig
    blocks, _, jigs, total = _block_layout(pkg, setup)
    width = float(pkg.length_mm if setup.bend_line == "along_length" else pkg.width_mm)
    length = float(pkg.width_mm if setup.bend_line == "along_length" else pkg.length_mm)
    return Geometry(
        package_id=pkg.package_id,
        test_id=setup.test_id,
        orientation=setup.orientation,
        layers=blocks[0].layers,
        layer_z=blocks[0].layer_z,
        length_mm=length,
        width_mm=width,
        jigs=jigs,
        initial_gap_mm=float(jig.initial_gap_mm),
        flexure=FlexureGeometry(
            span_mm=float(jig.support_span_mm),
            width_mm=width,
            thickness_mm=total,
            load_span_mm=None if jig.kind != "four_point" else float(jig.load_span_mm),  # type: ignore[arg-type]
        ),
        jig=jig,
        bend_line=setup.bend_line,
        span_offset_mm=float(setup.span_offset_mm),
        blocks=blocks,
    )


def build_geometry(pkg: PackageSpec, setup: TestSetup) -> Geometry:
    if not is_layered(pkg):
        msg = COMPRESSION_UNSUPPORTED_MSG if is_compression(pkg) else (
            TAPE_UNSUPPORTED_MSG if is_tape(pkg) else IMPORTED_UNSUPPORTED_MSG)
        raise MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "package.kind", msg),))
    issues = _validate(pkg, setup)
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, "형상 입력이 올바르지 않다", issues=tuple(issues))
    if pkg.blocks or pkg.balls:
        return _build_block_geometry(pkg, setup)
    jig = setup.jig
    layers = _orient_layers(tuple(pkg.layers), setup.orientation)
    z = [0.0]
    for la in layers:
        z.append(z[-1] + float(la.thickness_mm))
    total = z[-1]

    # 굽힘선이 길이 방향이면 span 방향(x)이 PKG 폭이 된다(형상은 x = span 방향, y = 굽힘선 방향 그대로)
    along_length = setup.bend_line == "along_length"
    length = float(pkg.width_mm if along_length else pkg.length_mm)
    width = float(pkg.length_mm if along_length else pkg.width_mm)
    off = float(setup.span_offset_mm)
    jl = jig.jig_length_mm if jig.jig_length_mm > 0 else width + 2.0
    y0 = width / 2.0 - jl / 2.0
    y1 = width / 2.0 + jl / 2.0
    half = jig.support_span_mm / 2.0
    rs = float(jig.support_radius_mm)
    rp = float(jig.punch_radius_mm)
    pz = total + float(jig.initial_gap_mm) + rp
    sm, pm = setup.support_material, setup.punch_material
    jigs = [
        RigidCylinder("support_left", "support", off - half, -rs, rs, y0, y1, sm),
        RigidCylinder("support_right", "support", off + half, -rs, rs, y0, y1, sm),
    ]
    if jig.kind == "four_point":
        lh = float(jig.load_span_mm) / 2.0  # type: ignore[arg-type]
        jigs += [RigidCylinder("punch_left", "punch", off - lh, pz, rp, y0, y1),
                 RigidCylinder("punch_right", "punch", off + lh, pz, rp, y0, y1)]
    elif jig.kind == "compact_impact":
        jigs.append(RigidCylinder("impactor", "punch", off, pz, rp, y0, y1))
    else:
        jigs.append(RigidCylinder("punch", "punch", off, pz, rp, y0, y1, pm))

    return Geometry(
        package_id=pkg.package_id,
        test_id=setup.test_id,
        orientation=setup.orientation,
        layers=layers,
        layer_z=tuple(z),
        length_mm=length,
        width_mm=width,
        jigs=tuple(jigs),
        initial_gap_mm=float(jig.initial_gap_mm),
        flexure=FlexureGeometry(
            span_mm=float(jig.support_span_mm),
            width_mm=width,
            thickness_mm=total,
            load_span_mm=None if jig.kind != "four_point" else float(jig.load_span_mm),  # type: ignore[arg-type]
        ),
        jig=jig,
        bend_line=setup.bend_line,
        span_offset_mm=off,
    )
