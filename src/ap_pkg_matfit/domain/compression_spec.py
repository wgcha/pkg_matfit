"""압축 시험의 시편(원기둥·직육면체·원뿔대)과 지그(위·아래 평판, 마찰·메쉬), 조립 형상, 검사(계약 stage29-compression §3·§4.1).
가져온 상세 모델(.k, §8 C4)을 시편으로 쓸 때의 배치 값(`ImportedModel`)도 여기 둔다(원본 메쉬·카드는 PKG 보관 폴더에 있다).
IO 없음. `errors`·`friction`·`hashing`만 쓴다(geometry가 이 모듈을 import하므로 거꾸로는 쓰지 않는다).

좌표(mm): 시편 아랫면 중심이 원점, z = 0 아랫면(아래 평판 윗면), z = H 윗면(위 평판 아랫면). 위 평판이 −z로 내려온다.
프로젝트에는 `geometry.PackageSpec.compression`으로 저장한다(만들 때는 `geometry.compression_package`만 쓴다).
"""
from __future__ import annotations

import dataclasses
import math
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Literal

from .errors import ErrorCode, Issue, MatfitError
from .friction import friction_issues
from .hashing import OMIT_DEFAULT

CompressionShape = Literal["cylinder", "box", "frustum"]
SHAPES: tuple[str, ...] = ("cylinder", "box", "frustum")
SHAPE_LABELS = {"cylinder": "원기둥", "box": "직육면체", "frustum": "원뿔대(위·아래 지름이 다름)"}
# 모양마다 쓰는 치수 칸(저장·해시·화면은 이 칸만 본다)
SHAPE_SIZES: dict[str, tuple[str, ...]] = {
    "cylinder": ("height_mm", "diameter_mm"),
    "box": ("height_mm", "length_mm", "width_mm"),
    "frustum": ("height_mm", "diameter_mm", "top_diameter_mm"),
}
_SIZE_LABELS = {"height_mm": "높이", "diameter_mm": "지름", "top_diameter_mm": "윗면 지름", "length_mm": "길이",
                "width_mm": "폭"}
MAX_SIZE_MM = 1000.0
MIN_DIAMETER_RATIO = 0.1          # 원뿔대: 작은 지름 ≥ 큰 지름 × 0.1
SLENDER_RATIO = 2.0               # H / D가 이보다 크면 좌굴 경고
FLAT_RATIO = 0.5                  # H / D가 이보다 작으면 마찰 경고
MAX_SIDE_ANGLE_DEG = 30.0         # 원뿔대 옆면 기울기 경고

PLATEN_SCALE = 2.0                # 평판 한 변 = 시편 외곽 큰 쪽 × 2(부피 일정이면 압하율 75 %까지 덮음)
MAX_REDUCTION = 0.7               # 끝 변위 한도(시편 높이의 몫)
MAX_ELEMENTS = 2_000_000          # 어림 요소 수 한도(테이프와 같은 이유: 메쉬를 만들기 전에 막는다)
SLOW_ELEMENTS = 300_000           # 이보다 많으면 오래 걸린다는 경고
SIZE_RANGE: tuple[float, float] = (0.05, 5.0)     # 요소 크기 mm
MIN_ELEMENTS_ACROSS = 4           # 가장 짧은 치수에 이보다 적게 들면 경고
CORE_FRACTION = 0.5               # 원형 단면 O-그리드 중심 정사각형 반대각 / 반지름(= ChitMeshSpec.tip_core_fraction)
_MATERIAL_RE = re.compile(r"^[a-z0-9_]+$")
_TOL = 1e-9


@dataclass(frozen=True, slots=True)
class CompressionSpecimen:
    """압축 시편. 모양이 쓰지 않는 치수 칸은 저장할 때 처음 값으로 되돌린다(`cleaned`)."""
    shape: CompressionShape = "cylinder"
    height_mm: float = 10.0          # H: 평판 사이 방향(z)
    diameter_mm: float = 10.0        # 원기둥 지름, 원뿔대 아랫면 지름(아래 평판에 닿는 면)
    top_diameter_mm: float = 8.0     # 원뿔대 윗면 지름(아랫면보다 커도 된다)
    length_mm: float = 10.0          # 직육면체 x
    width_mm: float = 10.0           # 직육면체 y
    material: str = "metal"          # 재료 이름(프로젝트 재료 키, ^[a-z0-9_]+$)


@dataclass(frozen=True, slots=True)
class CompressionMeshSpec:
    size_mm: float = 0.5             # 시편 요소 크기(평판 면 안 크기도 같다)


@dataclass(frozen=True, slots=True)
class CompressionJig:
    """시험 레시피의 지그 부분: 두 평판 ↔ 시편 마찰 하나와 메쉬. 평판 크기·두께는 시편에서 자동으로 정한다."""
    friction_static: float = 0.1
    friction_dynamic: float | None = None    # None = 정지 마찰과 같음
    friction_decay: float = 0.0
    mesh: CompressionMeshSpec = CompressionMeshSpec()


@dataclass(frozen=True, slots=True)
class ModelPart:
    """가져온 상세 모델의 고체 파트 하나: Mock 등가 원기둥·재료 평균(계약 §7 끝)과 덱의 재료 연결에 쓰는 값만."""
    pid: int                           # 원본 PID
    name: str
    n_elements: int
    volume_mm3: float
    material: str = ""                 # 연결(link)한 재료 이름. 빈 글 = 원본 재료 카드를 그대로 씀(keep)
    keep_e: float = 0.0                # keep 파트의 원본 탄성계수 MPa(원본 카드에 없으면 가져오기의 대리 값)
    mid: int = 0                       # 원본 MID(keep 파트의 원본 재료 카드를 찾는다)


@dataclass(frozen=True, slots=True)
class ImportedModel:
    """압축 시편으로 쓰는 가져온 상세 모델(.k, C4). 장착면(`mount`, 원본 좌표의 면)이 아래 평판에 닿고 위 평판은 모델 맨 위에
    닿은 채 시작한다. 원본 메쉬·카드는 PKG 보관 폴더(`source_sha256`)에서 다시 읽는다."""
    package_id: str
    source_name: str
    source_sha256: str
    mount: str
    parts: tuple[ModelPart, ...]       # 원본 PID 오름차순
    min_edge_mm: float = 0.0           # 원본 메쉬의 가장 짧은 요소 변(계산 단계 수 어림, 0 = 아직 메쉬를 읽지 않음)

    @property
    def n_elements(self) -> int:
        return sum(int(p.n_elements) for p in self.parts)

    @property
    def volume_mm3(self) -> float:
        return float(sum(abs(float(p.volume_mm3)) for p in self.parts))

    def dominant_material(self, among: Collection[str] | None = None) -> str:
        """연결 재료(`among`을 주면 그 가운데) 중 부피가 가장 큰 재료(같으면 이름 순서 앞). 그런 연결 파트가 없으면 빈 글."""
        vol: dict[str, float] = {}
        for p in self.parts:
            if p.material and (among is None or p.material in among):
                vol[p.material] = vol.get(p.material, 0.0) + abs(float(p.volume_mm3))
        return max(sorted(vol), key=lambda m: vol[m]) if vol else ""


@dataclass(frozen=True, slots=True)
class CompressionAssembly:
    """검사를 통과한 시편 + 지그 배치. `specimen`이 None이면 가져온 모델(`imported`, C4)이다."""
    specimen: CompressionSpecimen | None
    jig: CompressionJig
    height_mm: float                   # 평판 사이 처음 거리 = 시편 높이
    footprint_mm: tuple[float, float]  # 시편 외곽 x·y(가져온 모델은 국소 좌표 bbox)
    platen_mm: float                   # 평판 한 변 = PLATEN_SCALE × max(footprint)
    platen_thickness_mm: float         # max(1.0, 2 × size_mm)
    # 가져온 모델(C4). 원기둥·직육면체·원뿔대면 None이고 저장·payload에서 빠진다(C1~C3 바이트 그대로)
    imported: ImportedModel | None = field(default=None, metadata={OMIT_DEFAULT: True})

    @property
    def platen_volume_mm3(self) -> float:
        """평판 하나의 부피(위 평판 밀도 = 질량 / 이 값)."""
        return float(self.platen_mm) ** 2 * float(self.platen_thickness_mm)


# ---------------------------------------------------------------- 치수

def _num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _show(v: object) -> str:
    return f"{float(v):.6g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else repr(v)


def size_label(shape: str, name: str) -> str:
    """치수 칸의 쉬운 이름(원뿔대의 `diameter_mm`은 아랫면 지름)."""
    return "아랫면 지름" if shape == "frustum" and name == "diameter_mm" else _SIZE_LABELS.get(name, name)


def default_specimen(shape: CompressionShape = "cylinder") -> CompressionSpecimen:
    """처음 값의 시편: 원기둥 D10·H10, 직육면체 10 × 10 × 10, 원뿔대 아래 D10·위 D8·H10(일반 예시값)."""
    if shape not in SHAPES:
        raise MatfitError(ErrorCode.INVALID_INPUT, _shape_msg(shape))
    return CompressionSpecimen(shape=shape)


def cleaned(spec: CompressionSpecimen) -> CompressionSpecimen:
    """그 모양이 쓰지 않는 칸을 처음 값으로, 정수를 실수로. 저장·해시는 늘 이것을 거친다(안 쓰는 칸의 옛 값이 남지 않게).
    모양이 틀렸으면 정수만 실수로 바꾼다(검사가 모양 칸을 알린다)."""
    base = CompressionSpecimen()
    used = SHAPE_SIZES.get(spec.shape) if isinstance(spec.shape, str) else None
    changes: dict[str, object] = {}
    for name in ("height_mm", "diameter_mm", "top_diameter_mm", "length_mm", "width_mm"):
        v = getattr(spec, name)
        if used is not None and name not in used:
            changes[name] = getattr(base, name)
        elif isinstance(v, int) and not isinstance(v, bool):
            changes[name] = float(v)
    return dataclasses.replace(spec, **changes) if changes else spec


def _diameters(spec: CompressionSpecimen) -> tuple[float, float]:
    """(아랫면, 윗면) 지름. 원기둥은 둘이 같다."""
    d = float(spec.diameter_mm)
    return (d, float(spec.top_diameter_mm)) if spec.shape == "frustum" else (d, d)


def volume(spec: CompressionSpecimen) -> float:
    """부피 mm³."""
    h = float(spec.height_mm)
    if spec.shape == "box":
        return float(spec.length_mm) * float(spec.width_mm) * h
    a, b = _diameters(spec)
    return math.pi * h * (a * a + a * b + b * b) / 12.0


def area_at(spec: CompressionSpecimen, z: float) -> float:
    """높이 z의 단면적 mm²(z는 0 ~ H로 자른다)."""
    if spec.shape == "box":
        return float(spec.length_mm) * float(spec.width_mm)
    d = diameter_at(spec, z)
    return math.pi * d * d / 4.0


def diameter_at(spec: CompressionSpecimen, z: float) -> float:
    """높이 z의 지름(원기둥·원뿔대). 아랫면에서 윗면까지 곧게 바뀐다."""
    a, b = _diameters(spec)
    h = float(spec.height_mm)
    t = min(max(float(z) / h, 0.0), 1.0) if h > 0 else 0.0
    return a + (b - a) * t


def footprint(spec: CompressionSpecimen) -> tuple[float, float]:
    """바닥·윗면 중 큰 쪽 외곽의 (x, y) mm. 값이 숫자가 아니면 (0, 0)(검사가 그 칸을 알린다)."""
    try:
        if spec.shape == "box":
            return float(spec.length_mm), float(spec.width_mm)
        d = max(_diameters(spec))
        return d, d
    except (TypeError, ValueError):
        return 0.0, 0.0


def lateral_min(spec: CompressionSpecimen) -> float:
    """가장 짧은 가로 치수(직육면체 짧은 변, 원뿔대 작은 지름)."""
    if spec.shape == "box":
        return min(float(spec.length_mm), float(spec.width_mm))
    return min(_diameters(spec))


def elastic_length(spec: CompressionSpecimen) -> float:
    """∫₀ᴴ dz / A(z) [1/mm]: 탄성 강성 k = E / 이 값. 원뿔대는 4H / (π·D아래·D위)."""
    h = float(spec.height_mm)
    if spec.shape == "frustum":
        a, b = _diameters(spec)
        return 4.0 * h / (math.pi * a * b)
    return h / area_at(spec, 0.0)


# ---------------------------------------------------------------- 시편 검사

def _shape_msg(shape: object) -> str:
    return f"모양은 원기둥(cylinder)·직육면체(box)·원뿔대(frustum) 중 하나여야 합니다(넣은 값 {shape!r})"


def _issue(path: str, msg: str, severity: str = "error") -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg, severity)  # type: ignore[arg-type]


def specimen_errors(spec: CompressionSpecimen, base: str = "package.compression") -> tuple[Issue, ...]:
    """저장을 막는 오류(경로 `<base>.<칸>`): 모양 값, 쓰는 치수가 0보다 크고 1000 mm 이하, 재료 이름 형식, 원뿔대 지름 비."""
    out: list[Issue] = []
    if spec.shape not in SHAPES:
        out.append(_issue(f"{base}.shape", _shape_msg(spec.shape)))
    sized = spec.shape in SHAPES
    for name in SHAPE_SIZES.get(spec.shape, ()) if sized else ():
        v = getattr(spec, name)
        label = size_label(spec.shape, name)
        if not (_num(v) and v > 0):
            out.append(_issue(f"{base}.{name}", f"{label} 값은 0보다 큰 수여야 합니다(넣은 값 {_show(v)} mm)"))
            sized = False
        elif v > MAX_SIZE_MM:
            out.append(_issue(f"{base}.{name}", f"{label} {_show(v)} mm는 {MAX_SIZE_MM:g} mm 이하여야 합니다"))
            sized = False
    if not isinstance(spec.material, str) or not _MATERIAL_RE.fullmatch(spec.material):
        out.append(_issue(f"{base}.material", f"재료 이름에는 영문 소문자·숫자·_만 쓸 수 있습니다(넣은 값 {spec.material!r})"))
    if sized and spec.shape == "frustum":
        a, b = _diameters(spec)
        if min(a, b) < MIN_DIAMETER_RATIO * max(a, b) - _TOL:
            name = "diameter_mm" if a < b else "top_diameter_mm"
            out.append(_issue(f"{base}.{name}", f"한쪽 지름이 너무 작아 요소가 찌그러집니다 — 작은 지름은 큰 지름의 "
                                                f"{MIN_DIAMETER_RATIO:g}배 이상이어야 합니다"))
    return tuple(out)


def specimen_warnings(spec: CompressionSpecimen, base: str = "package.compression") -> tuple[Issue, ...]:
    """저장은 되는 경고(오류가 없을 때만): 가늘고 긴 시편(좌굴), 납작한 시편(마찰), 원뿔대 지름이 같음·옆면이 많이 기욺.
    H / D의 D는 가장 짧은 가로 치수(직육면체 짧은 변, 원뿔대 작은 지름)다."""
    if specimen_errors(spec, base):
        return ()
    out: list[Issue] = []
    h, d = float(spec.height_mm), lateral_min(spec)
    if h / d > SLENDER_RATIO + _TOL:
        out.append(_issue(f"{base}.height_mm", f"높이가 지름의 {SLENDER_RATIO:g}배를 넘으면 휘어 꺾일(좌굴) 수 있습니다"
                                               f"(지금 {h / d:.3g}배)", "warning"))
    elif h / d < FLAT_RATIO - _TOL:
        out.append(_issue(f"{base}.height_mm", f"납작한 시편은 마찰 영향이 커서 항복 응력이 크게 보입니다(높이/지름 "
                                               f"{h / d:.3g})", "warning"))
    if spec.shape == "frustum":
        a, b = _diameters(spec)
        if abs(a - b) <= _TOL:
            out.append(_issue(f"{base}.top_diameter_mm", "위·아래 지름이 같으면 원기둥을 고르세요", "warning"))
        elif math.degrees(math.atan(abs(a - b) / 2.0 / h)) > MAX_SIDE_ANGLE_DEG + _TOL:
            out.append(_issue(f"{base}.top_diameter_mm", f"옆면이 많이 기울어 요소가 비뚤어집니다(옆면 기울기 "
                                                         f"{math.degrees(math.atan(abs(a - b) / 2.0 / h)):.3g}°, "
                                                         f"{MAX_SIDE_ANGLE_DEG:g}° 이하 권장)", "warning"))
    return tuple(out)


# ---------------------------------------------------------------- 지그 검사

def jig_errors(jig: CompressionJig) -> tuple[Issue, ...]:
    """시편 없이 보는 지그 오류: 마찰 값(`friction_issues`의 오류, 경로 `jig.friction`), 요소 크기 범위."""
    out = [i for i in friction_issues(jig.friction_static, jig.friction_dynamic, jig.friction_decay, "jig.friction")
           if i.severity == "error"]
    size = jig.mesh.size_mm
    lo, hi = SIZE_RANGE
    if not (_num(size) and lo - _TOL <= size <= hi + _TOL):
        out.append(_issue("jig.mesh.size_mm", f"요소 크기는 {lo:g} ~ {hi:g} mm여야 합니다(넣은 값 {_show(size)} mm)"))
    return tuple(out)


def jig_warnings(jig: CompressionJig) -> tuple[Issue, ...]:
    """시편 없이 보는 지그 경고(마찰 값이 맞을 때만): 운동 마찰을 쓰지 않는 감쇠 0 등(`friction_issues`의 경고)."""
    return tuple(i for i in friction_issues(jig.friction_static, jig.friction_dynamic, jig.friction_decay, "jig.friction")
                 if i.severity == "warning")


def jig_issues(jig: CompressionJig) -> tuple[Issue, ...]:
    """지그 오류 다음 경고."""
    return (*jig_errors(jig), *jig_warnings(jig))


# ---------------------------------------------------------------- 메쉬 분할(어림과 메쉬가 같은 식을 쓴다)

def _cells(length: float, size: float) -> int:
    return max(1, math.ceil(float(length) / float(size) - _TOL))


def disk_divisions(diameter_mm: float, size_mm: float) -> tuple[int, int]:
    """원형 단면 O-그리드의 (사분면 분할 q(짝수, 2 이상), 링 분할 m(1 이상)). 큰 쪽 지름으로 정해 높이 내내 같다."""
    r = float(diameter_mm) / 2.0
    q = _cells(math.pi * r / 2.0, size_mm)
    q += q % 2
    s = CORE_FRACTION * r / math.sqrt(2.0)
    return max(2, q), _cells(r - s, size_mm)


def specimen_divisions(spec: CompressionSpecimen, size_mm: float) -> tuple[int, ...]:
    """직육면체 (nx, ny, nz), 원기둥·원뿔대 (q, m, nz)."""
    nz = _cells(spec.height_mm, size_mm)
    if spec.shape == "box":
        return _cells(spec.length_mm, size_mm), _cells(spec.width_mm, size_mm), nz
    return (*disk_divisions(max(_diameters(spec)), size_mm), nz)


def min_edge_mm(spec: CompressionSpecimen, size_mm: float) -> float:
    """시편 요소의 가장 짧은 변 mm(메쉬 없이 분할식에서, 계산 단계 수 어림용). 직육면체는 구조 격자가 각 변 L을
    ceil(L/크기)칸으로 고르게 나누므로 세 변의 L/칸 수 중 작은 것이다(크기 이하, 예: 9.3×4.1×7 mm, 크기 1 → 4.1/5 = 0.82).
    원기둥·원뿔대는 O-그리드의 중심 칸 변 2s/q(s = CORE_FRACTION·r/√2, 약 0.45 × 크기), 대각선 링 두께
    (1 − CORE_FRACTION)·r/m, 층 높이 H/nz 중 작은 것이다. 분할은 큰 쪽 지름으로 정하므로 r은 작은 쪽 반지름이다."""
    if spec.shape == "box":
        nx, ny, nz = specimen_divisions(spec, size_mm)
        return min(float(spec.length_mm) / nx, float(spec.width_mm) / ny, float(spec.height_mm) / nz)
    q, m, nz = specimen_divisions(spec, size_mm)
    r = min(_diameters(spec)) / 2.0
    core = 2.0 * CORE_FRACTION * r / math.sqrt(2.0) / q
    return min(core, (1.0 - CORE_FRACTION) * r / m, float(spec.height_mm) / nz)


def platen_divisions(asm: CompressionAssembly) -> int:
    """평판 한 변의 분할 수(한 겹)."""
    return _cells(asm.platen_mm, asm.jig.mesh.size_mm)


def estimate_elements(asm: CompressionAssembly) -> int:
    """만들 메쉬의 요소 수(시편 + 두 평판). `compression_mesh.mesh_assembly`와 같은 분할식이라 정확하다. 가져온 모델은 원본
    요소 수(PKG에 적힌 파트별 수)에 평판 둘을 더한다(원본 메쉬를 읽지 않고 센다)."""
    if asm.imported is not None:
        return asm.imported.n_elements + 2 * platen_divisions(asm) ** 2
    if asm.specimen is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "압축 시편 정보가 없습니다")
    d = specimen_divisions(asm.specimen, asm.jig.mesh.size_mm)
    per_layer = d[0] * d[1] if asm.specimen.shape == "box" else d[0] * d[0] + 4 * d[0] * d[1]
    return per_layer * d[2] + 2 * platen_divisions(asm) ** 2


# ---------------------------------------------------------------- 조립

def _platen(size: tuple[float, float], jig: CompressionJig) -> tuple[float, float]:
    """(평판 한 변, 두께): 시편 외곽 큰 쪽 × PLATEN_SCALE, max(1, 2 × 요소 크기)."""
    return PLATEN_SCALE * max(size), max(1.0, 2.0 * float(jig.mesh.size_mm))


def _too_many(n: int, jig: CompressionJig, own: int = 0) -> Issue:
    """요소 수 한도 오류. 가져온 모델 자체가 한도를 넘으면(`own`) 그 글, 아니면 평판 요소 크기를 키우라는 글."""
    if own > MAX_ELEMENTS:
        return _issue("package.imported", f"가져온 모델의 요소가 약 {own / 1e4:,.0f}만 개로 {MAX_ELEMENTS // 10_000}만 개를 "
                                          "넘습니다 — 요소가 더 적은 모델을 가져오세요")
    return _issue("jig.mesh.size_mm", f"요소가 약 {n / 1e4:,.0f}만 개로 {MAX_ELEMENTS // 10_000}만 개를 넘습니다 "
                                      f"— 요소 크기({_show(jig.mesh.size_mm)} mm)를 키우세요")


def build_assembly(spec: CompressionSpecimen, jig: CompressionJig) -> CompressionAssembly:
    """검사 뒤 배치를 정한다. 오류(시편·지그, 요소 수 > MAX_ELEMENTS)가 있으면 INVALID_INPUT(issues = 오류 목록).
    요소 수는 메쉬를 만들기 전에 센다(잘못 넣은 크기로 메모리를 다 쓰지 않게). 경고는 막지 않는다(`assembly_warnings`)."""
    errors = [*specimen_errors(spec), *jig_errors(jig)]
    asm = None
    if not errors:
        spec = cleaned(spec)
        platen, thick = _platen(footprint(spec), jig)
        asm = CompressionAssembly(spec, jig, float(spec.height_mm), footprint(spec), platen, thick)
        n = estimate_elements(asm)
        if n > MAX_ELEMENTS:
            errors.append(_too_many(n, jig))
    if errors or asm is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"압축 시편·지그 값을 고쳐야 합니다: {errors[0].message}",
                          issues=tuple(errors))
    return asm


def imported_assembly(model: ImportedModel, size: tuple[float, float], height_mm: float,
                      jig: CompressionJig) -> CompressionAssembly:
    """가져온 상세 모델의 배치(계약 §8): 장착면 = 아래 평판 위(z = 0), 위 평판 = 모델 맨 위(z = 높이, 간극 0), 평판 한 변 =
    국소 바깥 상자(`size` = 가로·세로) 큰 쪽 × PLATEN_SCALE. 요소 크기는 평판에만 쓴다(원본 메쉬는 그대로). 지그 오류, 모델
    값 오류, 요소 수(원본 + 평판) > MAX_ELEMENTS면 INVALID_INPUT(issues) — 원본 메쉬를 읽기 전에 센다."""
    errors = list(jig_errors(jig))
    lx, ly, h = (float(v) for v in (*size, height_mm))
    if not (model.parts and all(_num(v) and v > 0 for v in (lx, ly, h, model.volume_mm3))):
        errors.append(_issue("package.imported", "가져온 모델의 크기·부피를 읽을 수 없습니다 — PKG 쪽에서 다시 가져오세요"))
    asm = None
    if not errors:
        platen, thick = _platen((lx, ly), jig)
        asm = CompressionAssembly(None, jig, h, (lx, ly), platen, thick, imported=model)
        n = estimate_elements(asm)
        if n > MAX_ELEMENTS:
            errors.append(_too_many(n, jig, model.n_elements))
    if errors or asm is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"가져온 모델·지그 값을 고쳐야 합니다: {errors[0].message}",
                          issues=tuple(errors))
    return asm


def equivalent_specimen(asm: CompressionAssembly) -> CompressionSpecimen:
    """Mock 해석식·하중 검사가 쓰는 시편: 압축 시편은 그대로, 가져온 모델은 같은 부피·높이의 원기둥(계약 §7 끝, 재료 이름 =
    부피가 가장 큰 연결 재료)."""
    if asm.specimen is not None:
        return asm.specimen
    model = asm.imported
    if model is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "압축 시편 정보가 없습니다")
    h = float(asm.height_mm)
    d = math.sqrt(4.0 * model.volume_mm3 / (math.pi * h))
    return CompressionSpecimen("cylinder", h, d, material=model.dominant_material() or "metal")


def assembly_warnings(asm: CompressionAssembly) -> tuple[Issue, ...]:
    """조립의 경고: 마찰 경고, 요소가 많아 오래 걸림, 가장 짧은 치수에 요소가 너무 적음."""
    out = list(jig_warnings(asm.jig))
    size = float(asm.jig.mesh.size_mm)
    n = estimate_elements(asm)
    if n > SLOW_ELEMENTS:
        out.append(_issue("jig.mesh.size_mm", f"해석이 오래 걸립니다(어림 {n:,}개) — 요소 크기를 키우면 빨라집니다", "warning"))
    spec = asm.specimen
    if spec is not None:
        short = min(float(spec.height_mm), lateral_min(spec))
        if short / size < MIN_ELEMENTS_ACROSS - _TOL:
            out.append(_issue("jig.mesh.size_mm", f"요소가 너무 큽니다 — 가장 짧은 치수 {_show(short)} mm에 요소가 "
                                                  f"{MIN_ELEMENTS_ACROSS}개 이상 들게 요소 크기를 줄이세요", "warning"))
    return tuple(out)


__all__ = ["CORE_FRACTION", "FLAT_RATIO", "MAX_ELEMENTS", "MAX_REDUCTION", "MAX_SIZE_MM", "PLATEN_SCALE", "SHAPES",
           "SHAPE_LABELS", "SHAPE_SIZES", "SIZE_RANGE", "SLENDER_RATIO", "SLOW_ELEMENTS", "CompressionAssembly",
           "CompressionJig", "CompressionMeshSpec", "CompressionShape", "CompressionSpecimen", "ImportedModel", "ModelPart",
           "area_at", "assembly_warnings", "build_assembly", "cleaned", "default_specimen", "diameter_at", "disk_divisions",
           "elastic_length", "equivalent_specimen", "estimate_elements", "footprint", "imported_assembly", "jig_errors",
           "jig_issues", "jig_warnings", "lateral_min", "min_edge_mm", "platen_divisions", "size_label",
           "specimen_divisions", "specimen_errors", "specimen_warnings", "volume"]
