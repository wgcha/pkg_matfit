"""패키지 시편 형상과 지그 배치 (단계 2). 좌표: x 길이, y 폭, z 두께(위 +), 단위 mm."""
from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from .curves import FlexureGeometry
from .errors import ErrorCode, Issue, MatfitError
from .hashing import OMIT_DEFAULT
from .package_import import ImportedPackage, PackageKind, validate_imported_config
from .tests import JigProfile, TestSetup

if TYPE_CHECKING:   # chit_spec이 이 모듈(PackageSpec)을 import하므로 순환을 피한다
    from .chit_spec import ChitAssembly

_MATERIAL_RE = re.compile(r"^[a-z0-9_]+$")

MaterialMode = Literal["auto", "elastic", "plastic", "plastic_erosion"]
MATERIAL_MODES: tuple[str, ...] = ("auto", "elastic", "plastic", "plastic_erosion")
MAX_LAYERS: int = 10


@dataclass(frozen=True, slots=True)
class Layer:
    name: str
    thickness_mm: float
    material: str
    bonded_to_below: bool = True
    material_model: MaterialMode = "auto"


@dataclass(frozen=True, slots=True)
class PackageSpec:
    """`kind="layered"`: 층 적층(기존). `kind="imported"`: 가져온 .k 조립(단계 9) — `layers`는 연결 재료 키마다
    1개인 '재료 슬롯'(두께 합 = 패키지 높이), length/width = 배치 회전 뒤 장착면 투영 bbox(파생값)."""
    package_id: str
    length_mm: float
    width_mm: float
    layers: tuple[Layer, ...]
    kind: PackageKind = "layered"
    imported: ImportedPackage | None = None


IMPORTED_TESTS: tuple[str, ...] = ("impact.chit@1",)
IMPORTED_UNSUPPORTED_MSG = ("가져온 패키지(kind=imported)는 impact.chit@1에서만 지원한다(v1). 굽힘·소형 충격은 "
                            "지지·압자 접촉면과 span 검사가 정의되지 않았다 — 적층 패키지를 쓰거나 CHIT 시험으로 비교하라")


def package_height(pkg: PackageSpec) -> float:
    if pkg.kind == "imported" and pkg.imported is not None:
        return float(pkg.imported.height_mm)
    return float(sum(float(la.thickness_mm) for la in pkg.layers))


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
    flexure: FlexureGeometry
    jig: JigProfile                          # 사용한 지그 프로필: 메쉬 분할·검사 허용차의 출처
    chit: ChitAssembly | None = None         # impact.chit@1 조립 형상(정준 좌표). 그 외 None
    # 3점굽힘 안착: along_length면 length_mm·width_mm가 PKG 폭·길이(span 방향이 x). 지그 x = span_offset_mm 기준
    bend_line: str = field(default="along_width", metadata={OMIT_DEFAULT: True})
    span_offset_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})


def _pos(x: object) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x) and x > 0


def validate_package(pkg: PackageSpec) -> tuple[Issue, ...]:
    """패키지 자체 검사(모두 INVALID_INPUT): 길이·폭 양수, 1 ≤ 층 수 ≤ MAX_LAYERS, 층 이름 중복,
    두께 양수, 재료 키 형식, 재료 모드 값. 같은 재료의 모드 일치는 `material_modes`가 검사한다."""
    issues: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    if not _pos(pkg.length_mm):
        bad("package.length_mm", "길이는 양수여야 한다")
    if not _pos(pkg.width_mm):
        bad("package.width_mm", "폭은 양수여야 한다")
    if not pkg.layers:
        bad("package.layers", "층이 1개 이상 필요하다")
    elif len(pkg.layers) > MAX_LAYERS:
        bad("package.layers", f"층은 최대 {MAX_LAYERS}개다: {len(pkg.layers)}")
    names = [la.name for la in pkg.layers]
    if len(set(names)) != len(names):
        bad("package.layers", "층 이름이 중복된다")
    for i, la in enumerate(pkg.layers):
        if not _pos(la.thickness_mm):
            bad(f"package.layers[{i}].thickness_mm", "두께는 양수여야 한다")
        if not isinstance(la.material, str) or not _MATERIAL_RE.match(la.material):
            bad(f"package.layers[{i}].material", f"재료 키 형식 오류: {la.material!r}")
        if la.material_model not in MATERIAL_MODES:
            bad(f"package.layers[{i}].material_model", f"알 수 없는 재료 모드: {la.material_model!r}")
    kind = getattr(pkg, "kind", "layered")
    if kind == "imported":
        if pkg.imported is None:
            bad("package.imported", "kind=imported에는 가져온 모델 정보가 필요하다")
        else:
            issues.extend(validate_imported_config(pkg.imported, pkg.length_mm, pkg.width_mm))
            if sorted(la.material for la in pkg.layers) != list(pkg.imported.link_keys()):
                bad("package.layers", "가져온 패키지의 재료 슬롯이 연결 재료 키와 다르다")
    elif kind == "layered":
        if pkg.imported is not None:
            bad("package.imported", "kind=layered에는 가져온 모델 정보가 없어야 한다")
    else:
        bad("package.kind", f"알 수 없는 패키지 종류: {kind!r}")
    return tuple(issues)


def material_modes(pkg: PackageSpec) -> tuple[tuple[str, MaterialMode], ...]:
    """재료 키 → 모드(재료 키 정렬, "auto" 재료는 생략). 같은 재료 키의 층끼리 모드가 다르거나
    모드 값이 잘못되면 INVALID_INPUT(path "package.layers[i].material_model")."""
    seen: dict[str, tuple[int, str]] = {}
    issues: list[Issue] = []
    for i, la in enumerate(pkg.layers):
        path = f"package.layers[{i}].material_model"
        if la.material_model not in MATERIAL_MODES:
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
            bad("jig.support_span_mm", "지지 span은 시편의 span 방향 길이보다 작아야 한다")
        elif jig.support_span_mm / 2.0 + abs(off) >= span_len / 2.0:
            bad("setup.span_offset_mm", f"스팬 이동 {off:g} mm면 지지 지그가 시편 밖으로 나간다 "
                                        f"(|이동| < {(span_len - jig.support_span_mm) / 2.0:g} mm)")
    if jig.kind == "four_point":
        ls = jig.load_span_mm
        if not _pos(ls) or not ls < jig.support_span_mm:
            bad("jig.load_span_mm", "4점 하중 span은 0 < load_span < support_span")
    return issues


def validate_setup(pkg: PackageSpec, setup: TestSetup) -> list[Issue]:
    """메쉬 없이 시험 설정이 이 PKG에 맞는지만 검사한다(지그 치수·span·스팬 이동 등). PKG 자체 문제는 뺀다."""
    if pkg.kind != "layered":
        return []
    own = set(validate_package(pkg))
    return [i for i in _validate(pkg, setup) if i not in own]


def _orient_layers(layers: tuple[Layer, ...], orientation: str) -> tuple[Layer, ...]:
    """rear: 층 순서를 뒤집고 접합 플래그를 새 순서의 '아래층과의 경계'에 맞게 옮긴다."""
    if orientation != "rear" or len(layers) < 2:
        return layers
    flags = [la.bonded_to_below for la in layers]
    new_flags = [flags[0], *reversed(flags[1:])]
    return tuple(dataclasses.replace(la, bonded_to_below=f)
                 for la, f in zip(reversed(layers), new_flags))


def build_geometry(pkg: PackageSpec, setup: TestSetup) -> Geometry:
    if pkg.kind != "layered":
        raise MatfitError(ErrorCode.INVALID_INPUT, IMPORTED_UNSUPPORTED_MSG,
                          issues=(Issue(ErrorCode.INVALID_INPUT, "package.kind", IMPORTED_UNSUPPORTED_MSG),))
    issues = _validate(pkg, setup)
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, "형상 입력이 올바르지 않다", issues=tuple(issues))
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
