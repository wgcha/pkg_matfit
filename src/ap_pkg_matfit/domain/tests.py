"""시험 정의 DTO와 TestDefinition Protocol (단계 2)."""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, Protocol

from .curves import FailureRule, FlexureGeometry
from .errors import ErrorCode, Issue, MatfitError
from .friction import friction_issues, is_default
from .hashing import OMIT_DEFAULT
from .pkg_mesh import DEFAULT_PKG_ELEMENT, DEFAULT_PKG_MESH, PKG_ELEMENT_LABELS, PkgElement, pkg_mesh_issues
from .specimens import BEND_LINES, JIG_MATERIALS, BendLine, CaseSpec, ImpactorSpec, JigMaterial
from .test_kinds import TEST_KINDS

# 표준 굽힘 프로필의 span 중앙 초기 gap(설계서 §1, 이슈 요구 0.01 mm)
STANDARD_BENDING_GAP_MM: float = 0.01
# 케이스 하중(`CaseSpec.load`)의 선택 키: *CONTROL_TIMESTEP DT2MS [s](화면 "Time step"). 음수 = mass scaling.
# 없으면 지정 안 함(생성 덱 0, CHIT는 시험기 .k 값 그대로)
DT2MS_KEY = "dt2ms"


@dataclass(frozen=True, slots=True)
class JigProfile:
    profile_id: str
    kind: str                       # 등록된 TestKind.jig_kind(three_point·four_point·compact_impact·chit_impact …)
    support_radius_mm: float
    support_span_mm: float
    punch_radius_mm: float
    load_span_mm: float | None = None
    jig_length_mm: float = 0.0
    initial_gap_mm: float = 0.01
    gap_tolerance_mm: float = 1e-4
    penetration_tolerance_mm: float = 1e-6
    symmetry_tolerance_mm: float = 1e-6
    arc_divisions: int = 16
    radial_thickness_fraction: float = 0.2


@dataclass(frozen=True, slots=True)
class LoadSpec:
    kind: Literal["prescribed_velocity", "initial_velocity"]
    velocity_mm_s: float
    end_time_s: float
    impactor_mass_t: float | None = None
    # *CONTROL_TIMESTEP DT2MS [s](케이스 하중 키 `dt2ms`, 화면 이름 "Time step"). 음수 = mass scaling.
    # None = 지정 안 함(생성 덱 0, CHIT는 시험기 .k 값 그대로). 기본값이면 저장·해시에서 빠진다(예전 해시 불변)
    dt2ms_s: float | None = field(default=None, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class ChannelRequest:
    name: str
    sampling_dt_s: float


@dataclass(frozen=True, slots=True)
class OutputRequest:
    channels: tuple[ChannelRequest, ...]


@dataclass(frozen=True, slots=True)
class MetricProfile:
    test_id: str
    curve: Literal["force_displacement", "force_time"]
    curves: tuple[str, ...]
    metrics: tuple[str, ...]
    failure_rule: FailureRule


@dataclass(frozen=True, slots=True)
class TestSetup:
    __test__ = False  # pytest 수집 대상 아님

    test_id: str
    case_id: str
    jig: JigProfile
    load: LoadSpec
    output_request: OutputRequest
    orientation: Literal["front", "rear"]
    flexure: FlexureGeometry | None
    impactor: ImpactorSpec | None = None
    bend_line: BendLine = field(default="along_width", metadata={OMIT_DEFAULT: True})
    span_offset_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    support_material: JigMaterial = field(default="rigid", metadata={OMIT_DEFAULT: True})
    punch_material: JigMaterial = field(default="rigid", metadata={OMIT_DEFAULT: True})
    # 지그↔시편 마찰(단계 18 D2): 굽힘 덱 AUTOMATIC 접촉 "fs fd dc" 칸. 기본값이면 해시에서 빠진다(덱 바이트 불변)
    friction_static: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    friction_dynamic: float | None = field(default=None, metadata={OMIT_DEFAULT: True})
    friction_decay: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    # 패키지 요소 계산 방식(굽힘 덱의 ELFORM·*HOURGLASS). 기본값이면 해시에서 빠진다
    pkg_element: PkgElement = field(default=DEFAULT_PKG_ELEMENT, metadata={OMIT_DEFAULT: True})


# 케이스별로 덮어쓸 수 있는 지그 치수(mm). profile_id·initial_gap_mm·허용차는 제외.
JIG_OVERRIDABLE: tuple[str, ...] = (
    "jig_length_mm", "load_span_mm", "punch_radius_mm", "support_radius_mm", "support_span_mm",
)

# 충격체 재질 프리셋: material → (E MPa, ν). 우레탄 값은 사내 확정 전 임시값.
IMPACTOR_PRESETS: Mapping[str, tuple[float, float]] = MappingProxyType({
    "steel": (2.1e5, 0.30),
    "aluminum": (7.0e4, 0.33),
    "urethane": (25.0, 0.49),
})


def apply_jig_overrides(
    jig: JigProfile, overrides: tuple[tuple[str, float], ...],
) -> tuple[JigProfile, tuple[Issue, ...]]:
    """허용 키의 양수·유한값만 반영한 지그와 Issue 목록을 돌려준다(문제 있는 키는 반영하지 않는다).
    profile_id·initial_gap_mm는 바꾸지 않는다. 형상 정합(4점 load_span < span 등)은 호출자 몫."""
    issues: list[Issue] = []
    changes: dict[str, float] = {}
    for key, value in overrides:
        path = f"jig_overrides.{key}"
        if key not in JIG_OVERRIDABLE:
            issues.append(_issue(path, f"덮어쓸 수 없는 지그 항목: {key!r}"))
            continue
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0):
            issues.append(_issue(path, f"양수 유한값이어야 한다: {value!r}"))
            continue
        changes[key] = float(value)
    return (dataclasses.replace(jig, **changes) if changes else jig), tuple(issues)


def auto_end_time_s(kind: str, x_first: float, x_last: float,
                    velocity_mm_s: float, initial_gap_mm: float) -> float:
    """해석 종료 시간(s). 공식은 지그 종류(`kind`)의 TestKind.end_time:
    준정적(three_point·four_point) x_last / v (x = 변위 mm), 충격(compact_impact·chit_impact)
    (x_last − x_first) + gap / v (x = 시간 s). 결과가 양수 유한이 아니면 INVALID_INPUT."""
    vals = (x_first, x_last, velocity_mm_s, initial_gap_mm)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"종료 시간 입력이 유한값이 아니다: {vals!r}")
    if velocity_mm_s <= 0:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"속도는 양수여야 한다: {velocity_mm_s!r}")
    test_kind = TEST_KINDS.by_jig_kind(kind)
    if test_kind is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 지그 종류: {kind!r}")
    t = test_kind.end_time(x_first, x_last, velocity_mm_s, initial_gap_mm)
    if not (math.isfinite(t) and t > 0):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"계산한 종료 시간이 양수가 아니다: {t!r}")
    return float(t)


class TestDefinition(Protocol):
    __test__ = False

    test_ref: str

    def validate(self, case: CaseSpec) -> Sequence[Issue]: ...

    def setup(self, case: CaseSpec) -> TestSetup: ...

    def profile(self, case: CaseSpec) -> MetricProfile: ...


def _issue(path: str, msg: str) -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg)


def _only_in(flag: str, what: str) -> str:
    """메시지 `<what> <허용 시험 ID들> 케이스에서만 쓸 수 있다`(허용 시험은 TestKind 플래그로 고른다)."""
    ids = "·".join(k.test_id for k in TEST_KINDS.all() if getattr(k, flag))
    return f"{what} {ids} 케이스에서만 쓸 수 있다" if ids else f"{what} 쓸 수 있는 시험이 없다"


def friction_allowed(test_id: str) -> bool:
    """지그↔시편 마찰을 케이스에 둘 수 있는 시험: 굽힘 레시피 연결 시험(TestKind.recipe_link == "bend", 3점·4점).
    CHIT 마찰은 시험 레시피 `ContactOptions`, 간이 충격(impact.compact@1)은 0."""
    return getattr(TEST_KINDS.get(test_id), "recipe_link", None) == "bend"


def friction_only_message() -> str:
    ids = "·".join(k.test_id for k in TEST_KINDS.all() if k.recipe_link == "bend")
    return f"지그↔시편 마찰은 {ids} 케이스에서만 쓸 수 있다" if ids else "지그↔시편 마찰을 쓸 수 있는 시험이 없다"


def validate_case(
    case: CaseSpec,
    *,
    test_ref: str,
    profiles: Mapping[str, JigProfile],
    kind: str,
    load_keys: Sequence[str],
    required_gap_mm: float | None = None,
    jig_check: Callable[[JigProfile], Sequence[Issue]] | None = None,
) -> tuple[Issue, ...]:
    """시험 플러그인 공통 검증(모두 INVALID_INPUT): 시험 ID, 지그 프로필 존재·종류,
    (지정 시) 프로필 initial_gap_mm == required_gap_mm, 플러그인 고유 지그 검사, 필수 load 키 양수."""
    issues: list[Issue] = []
    if case.test_id != test_ref:
        issues.append(_issue("test_id", f"시험 ID 불일치: {case.test_id!r} != {test_ref!r}"))
    jig = profiles.get(case.jig_profile_id)
    if jig is None:
        issues.append(_issue("jig_profile_id", f"알 수 없는 지그 프로필: {case.jig_profile_id!r}"))
    elif jig.kind != kind:
        issues.append(_issue("jig_profile_id", f"프로필 종류 {jig.kind!r}는 {kind!r} 시험에 쓸 수 없다"))
    else:
        if required_gap_mm is not None and jig.initial_gap_mm != required_gap_mm:
            issues.append(_issue("jig_profile_id",
                                 f"표준 프로필 initial_gap_mm는 {required_gap_mm} mm여야 한다: "
                                 f"{jig.initial_gap_mm!r}"))
        if jig_check is not None:
            issues.extend(jig_check(jig))
    if case.bend_line not in BEND_LINES:
        issues.append(_issue("bend_line", f"알 수 없는 굽힘선: {case.bend_line!r}"))
    off = case.span_offset_mm
    if isinstance(off, bool) or not isinstance(off, (int, float)) or not math.isfinite(off):
        issues.append(_issue("span_offset_mm", f"유한한 값이어야 한다: {off!r}"))
    test_kind = TEST_KINDS.get(test_ref)
    if not (test_kind and test_kind.placement) and (case.bend_line != "along_width" or off != 0.0):
        issues.append(_issue("bend_line", _only_in("placement", "굽힘선·스팬 이동은")))
    for f in ("support_material", "punch_material"):
        v = getattr(case, f)
        if v not in JIG_MATERIALS:
            issues.append(_issue(f, f"알 수 없는 지그 재질: {v!r}"))
        elif v != "rigid" and not (test_kind and test_kind.elastic_jig):
            issues.append(_issue(f, _only_in("elastic_jig", "지그 탄성 재질은")))
    # 지그↔시편 마찰(단계 18 D2): 값 오류, 굽힘 레시피 연결 시험(3점·4점)이 아니면 기본값만
    fric = (case.friction_static, case.friction_dynamic, case.friction_decay)
    issues.extend(i for i in friction_issues(*fric, "friction") if i.severity == "error")
    if not is_default(*fric) and not friction_allowed(test_ref):
        issues.append(_issue("friction", friction_only_message()))
    # 패키지 메쉬 크기: 값 오류, 굽힘 레시피 연결 시험이 아니면 빈 값만
    issues.extend(pkg_mesh_issues(case.pkg_mesh))
    if case.pkg_mesh != DEFAULT_PKG_MESH and not friction_allowed(test_ref):
        issues.append(_issue("pkg_mesh", "패키지 메쉬 크기는 굽힘 케이스에서만 쓸 수 있다"))
    if case.pkg_element not in PKG_ELEMENT_LABELS:
        issues.append(_issue("pkg_element", f"알 수 없는 요소 계산 방식: {case.pkg_element!r}"))
    elif case.pkg_element != DEFAULT_PKG_ELEMENT and not friction_allowed(test_ref):
        issues.append(_issue("pkg_element", "요소 계산 방식은 굽힘 케이스에서만 바꿀 수 있다"))
    # 굽힘 시험 레시피 칸(bend_recipe_*)은 굽힘 레시피 연결 시험(TestKind.recipe_link == "bend")의 것
    rid, rh = case.bend_recipe_id, case.bend_recipe_hash
    if (rid is None) != (rh is None):
        issues.append(_issue("bend_recipe", "굽힘 시험 레시피 ID와 식별값은 함께 지정해야 한다"))
    elif rid is not None and getattr(test_kind, "recipe_link", None) != "bend":
        issues.append(_issue("bend_recipe", "굽힘 시험 레시피는 bending.* 케이스에서만 쓸 수 있다"))
    load = dict(case.load)
    for key in load_keys:
        v = load.get(key)
        if v is None:
            issues.append(_issue(f"load.{key}", "필수 load 항목 누락"))
        elif not (math.isfinite(v) and v > 0):
            issues.append(_issue(f"load.{key}", f"양수여야 한다: {v!r}"))
    issues += _dt2ms_issues(load, test_kind)
    return tuple(issues)


def _dt2ms_issues(load: Mapping[str, float], test_kind) -> list[Issue]:  # noqa: ANN001 - TestKind | None
    """선택 하중 키 `dt2ms`(*CONTROL_TIMESTEP DT2MS, s): 유한한 수(음수 = mass scaling: 시간 간격이 |값|×TSSFAC보다
    작은 요소에만 질량을 더함), 덱이 반영하는 시험(TestKind.mass_scaling)에서만."""
    v = load.get(DT2MS_KEY)
    if v is None:
        return []
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return [_issue(f"load.{DT2MS_KEY}", f"Time step(DT2MS)은 유한한 수여야 한다: {v!r}")]
    if not (test_kind and test_kind.mass_scaling):
        return [_issue(f"load.{DT2MS_KEY}", _only_in("mass_scaling", "Time step(DT2MS)은"))]
    return []


def load_dt2ms(load: Mapping[str, float]) -> float | None:
    """케이스 하중의 DT2MS [s] → `LoadSpec.dt2ms_s`(키가 없으면 None = 지정 안 함)."""
    v = load.get(DT2MS_KEY)
    return None if v is None else float(v)
