"""시험 레시피(방법) 값의 펼치기·고치기·합치기(계약 stage27c-tape-tab §9). 에이전트 도구 `method_get`·`method_patch`와 시험
레시피 화면의 저장(`merge_edits`: 사람이 고친 칸만 지금 파일에 얹기)이 쓴다. IO 없음.

방법 DTO를 점 경로(`chit.tip.diameter_mm`, `conditions.front.span_offset_mm`)로 펴고, 글로 받은 값을 그 칸의 타입으로 바꿔
다시 넣는다. 칸 목록과 타입은 데이터클래스에서 만들므로 시험 종류마다 코드를 더하지 않는다. 경로는 라이브러리 비교
(`domain.recipe_library.flatten`)와 같다. 종류마다 다른 것(이름, 못 고치는 칸, 값의 범위, 쓸 수 있는 지그 항목, 값 검사)은
`METHOD_RULES`의 한 줄이고, 표에 없는 종류는 이름 없이 경로만으로 동작한다.
"""
from __future__ import annotations

import dataclasses
import difflib
import math
import re
import types
import typing
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Union

from ap_pkg_matfit.domain.chit_geometry import validate_chit
from ap_pkg_matfit.domain.compression_spec import SIZE_RANGE as COMPRESSION_SIZE_RANGE
from ap_pkg_matfit.domain.dupont_geometry import MESH_COUNT_RANGE, MESH_SIZE_RANGE_MM, TIP_GAP_RANGE_MM
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.opening import OFFSET_RANGE_MM, OPENING_SIZES, SIZE_RANGE_MM
from ap_pkg_matfit.domain.pkg_mesh import PKG_MESH_LABELS, PKG_MESH_LIMITS
from ap_pkg_matfit.domain.recipe_library import ValueChange, diff_values
from ap_pkg_matfit.domain.tape_static import ARM_ELEMENTS_RANGE
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from ._codec import _hints
from .bend_recipes import BEND_LINK
from .bend_recipes import method_path as bend_method_path
from .compression_recipes import COMPRESSION_LINK
from .compression_recipes import method_path as compression_method_path
from .recipe_combos import CONDITION_SEP
from .rig_recipes import RIG_LINK
from .rig_recipes import method_path as rig_method_path
from .tape_impact_recipes import TAPE_IMPACT_LINK
from .tape_impact_recipes import method_path as tape_impact_method_path
from .tape_recipes import TAPE_LINK
from .tape_recipes import method_path as tape_method_path
from .tape_shear_recipes import TAPE_SHEAR_FOLDER, TAPE_SHEAR_LINK

SIMILAR_MAX = 5
CLASH_MAX = 3                         # 안내 한 줄에 이름을 적는 칸 수
_NUMBER_RE = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", re.ASCII)
_NONE_TEXTS = frozenset({"", "null", "none", "없음"})
_BOOL_TEXTS: Mapping[str, bool] = {"true": True, "예": True, "false": False, "아니요": False}
_EMPTY = "비우려면 빈 글을 넣으세요"

# 칸 이름의 끝 → 단위(저장 값 그대로의 단위: ton-mm-s)
_UNITS: tuple[tuple[str, str], ...] = (
    ("friction_decay", "s/mm"), ("e_mpa", "MPa"), ("rho", "t/mm^3"), ("_mm", "mm"), ("_s", "s"), ("_deg", "deg"))


@dataclass(frozen=True, slots=True)
class MethodField:
    """고칠 수 있는 값 한 칸. `value` None = 비어 있음, `choices` = 고를 수 있는 값(정해져 있을 때만)."""
    path: str
    value: object
    unit: str = ""
    label: str = ""
    choices: tuple[object, ...] = ()
    read_only: str = ""                                 # 읽기만 되는 값이면 못 고치는 까닭
    type: Any = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class MethodRules:
    """시험 종류 하나의 규칙. 경로의 한 마디를 `*`로 쓰면 아무 이름에나 맞고, `labels`에서는 그 이름이 `{}` 자리에 들어간다."""
    kind: str
    method_path: Callable[[str], str] | None = None     # 방법 파일(실패했을 때 되돌린다). None = 서비스로 다시 저장
    labels: Mapping[str, str] = field(default_factory=dict)
    locked: Mapping[str, str] = field(default_factory=dict)      # 경로(그 아래까지) → 못 고치는 까닭
    read_only: Mapping[str, str] = field(default_factory=dict)   # 보이지만 도구로는 못 고치는 칸 → 까닭
    limits: Mapping[str, tuple[float, float]] = field(default_factory=dict)      # 넣을 수 있는 가장 작은·큰 값(화면 칸도 쓴다)
    if_set: Mapping[str, str] = field(default_factory=dict)      # 값이 있을 때만 보이는 칸 → 비어 있을 때의 안내
    # 다른 칸에서 고른 값에 따라 쓰는 칸 → (고르는 칸, 그 값). 다른 값이면 보이지 않고, 고르는 칸과 함께 주면 받는다
    when: Mapping[str, tuple[str, object]] = field(default_factory=dict)
    names: Callable[[Any], Sequence[str]] = lambda _method: ()   # 이름-값 목록(지그 항목)에 쓸 수 있는 이름
    check: Callable[[Any], Sequence[Issue]] = lambda _method: ()    # 저장 검사가 보지 않는 값 오류
    # (방법, 시험 ID → {지그 항목: 기본 지그 값}) → 비어 있는 칸이 쓰는 값(아는 칸만)
    defaults: Callable[[Any, Callable[[str], Mapping[str, float]]], Mapping[str, object]] = lambda _method, _jig: {}
    unused: Callable[[Any], Sequence[str]] = lambda _method: ()     # 지금 값에서는 모델에 쓰지 않는 묶음(화면이 숨기는 칸)


# ---------------------------------------------------------------- 종류마다 다른 것

_COMMON_LOCKED: Mapping[str, str] = {
    "method_id": "시험 레시피 이름은 바꿀 수 없습니다",
    "test_id": "시험 종류는 바꿀 수 없습니다. 그 시험의 시험 레시피를 새로 만들어야 합니다",
    "applies_to": "대상은 여기서 고치지 않습니다. 더하기는 combo_confirm이 하고 빼기는 사람이 화면에서 합니다",
    "library_ref": "라이브러리에서 불러온 기록이라 고칠 수 없습니다",
}
_FRICTION: Mapping[str, str] = {
    "friction_static": "정적 마찰 μs", "friction_dynamic": "동적 마찰 μd(비우면 정적과 같음)", "friction_decay": "마찰 감쇠 DC"}
# 입력 칸의 범위. 화면의 칸(지그·치수, 마찰 묶음, 위치 조건 표)이 이 값을 그대로 쓴다: 고칠 곳은 여기뿐이다
FRICTION_LIMITS: Mapping[str, tuple[float, float]] = {
    "friction_static": (0.0, 1.0), "friction_dynamic": (0.0, 1.0), "friction_decay": (0.0, 1000.0)}
JIG_LIMITS = (0.0, 1000.0)                              # 굽힘 지그 치수 [mm]
SPAN_OFFSET_LIMITS = (-1000.0, 1000.0)                  # 위치 조건의 스팬 이동 [mm]
_CRITERIA = "검사 기준은 사람이 화면이나 파일에서 정합니다"     # 합격 여부를 정하는 값: 도구가 느슨하게 하지 못하게


def _bend_rules() -> MethodRules:
    jig = {key: re.sub(r" \[[^]]*\]", "", label)
           for k in TEST_KINDS.all() if k.recipe_link == BEND_LINK.kind for key, label in k.jig_fields}
    own = {"jig_profile_id": "기본 지그", "support_material": "받침 재질", "punch_material": "압자 재질", **_FRICTION}
    labels = {"note": "메모", "mesh_id": "메쉬 설정", **own,
              **{f"jig_overrides.{k}": f"{v}(비우면 기본 지그 값)" for k, v in jig.items()},
              **{f"pkg_mesh.{k}": f"패키지 메쉬 {v}(비우면 메쉬 설정 값)" for k, v in PKG_MESH_LABELS.items()},
              "pkg_element": "요소 계산 방식",
              "conditions.*.orientation": "조건 {} 방향", "conditions.*.bend_line": "조건 {} 굽힘선",
              "conditions.*.span_offset_mm": "조건 {} 스팬 이동",
              **{f"conditions.*.{k}": f"조건 {{}} {v.partition('(')[0]}(비우면 시험 레시피 값)" for k, v in own.items()},
              **{f"conditions.*.jig_overrides.{k}": f"조건 {{}} {v}" for k, v in jig.items()}}
    follow = "이 조건은 시험 레시피 값을 따릅니다. 모든 조건에 쓰는 {}을(를) 고치세요"
    return MethodRules(
        BEND_LINK.kind, bend_method_path, labels, _COMMON_LOCKED,
        read_only={"pkg_mesh.max_aspect_ratio": _CRITERIA},
        limits={**{f"pkg_mesh.{k}": v for k, v in PKG_MESH_LIMITS.items() if k != "max_aspect_ratio"},
                "jig_overrides.*": JIG_LIMITS, "conditions.*.jig_overrides.*": JIG_LIMITS,
                "conditions.*.span_offset_mm": SPAN_OFFSET_LIMITS, **FRICTION_LIMITS,
                **{f"conditions.*.{k}": v for k, v in FRICTION_LIMITS.items()}},
        if_set={f"conditions.*.{k}": follow.format(k) for k in (*own, "jig_overrides")},
        names=lambda m: tuple(k for k, _label in getattr(TEST_KINDS.get(m.test_id), "jig_fields", ())),
        defaults=_bend_defaults)


def _bend_defaults(method: Any, jig_defaults: Callable[[str], Mapping[str, float]]) -> Mapping[str, object]:
    kind = TEST_KINDS.get(method.test_id)
    if kind is None or method.jig_profile_id != kind.default_jig:
        return {}
    return {f"jig_overrides.{k}": v for k, v in jig_defaults(method.test_id).items()}


_PROBE = PackageSpec("probe", 1.0e-3, 1.0e-3, (Layer("probe", 1.0e-4, "probe"),))     # 대상과 무관하게 보려고 쓰는 아주 작은 시편


def _rig_value_issues(method: Any) -> tuple[Issue, ...]:
    """대상과 무관한 값 오류. 저장 검사는 마찰만 보므로 나머지 치수·재료·메쉬 값을 여기서 본다."""
    out = [i for i in validate_chit(method.chit, _PROBE) if i.severity == "error"]
    tip = method.chit.tip.material

    def bad(name: str, msg: str) -> None:
        out.append(Issue(ErrorCode.INVALID_INPUT, f"chit.tip.material.{name}", msg))

    custom = tip.material == "custom"
    if (custom or tip.e_mpa is not None) and not (tip.e_mpa is not None and tip.e_mpa > 0):
        bad("e_mpa", "팁 재질이 custom이면 0보다 큰 E가 필요합니다" if tip.e_mpa is None else "0보다 커야 합니다")
    if (custom or tip.nu is not None) and not (tip.nu is not None and 0 <= tip.nu < 0.5):
        bad("nu", "팁 재질이 custom이면 0 이상 0.5 미만의 ν가 필요합니다" if tip.nu is None else "0 이상 0.5 미만이어야 합니다")
    return tuple(out)


def _rig_unused(method: Any) -> tuple[str, ...]:
    """시험기 지그와 PCB를 그대로 쓰거나 직접 부착이면 지그·PCB 칸을, 아니면 지금 하중 조건이 쓰지 않는 쪽 지그를 모델에
    넣지 않는다."""
    if method.chit.rig_board_pid > 0 or method.chit.load_type == "direct":
        return ("chit.supports", "chit.plate", "chit.pcb")
    return ("chit.supports",) if method.chit.load_type == "compression" else ("chit.plate",)


# 팁의 재질·메쉬 칸: 소형충격과 테이프 고속이 같은 팁(`TipSpec`·`tip_*`)을 쓴다
_TIP_MATERIAL: Mapping[str, str] = {
    "material.material": "재질", "material.e_mpa": "E(비우면 재질 기본값)", "material.nu": "ν(비우면 재질 기본값)",
    "material.hourglass": "요소 떨림 억제(비우면 재질 기본값)"}
_TIP_MESH: Mapping[str, str] = {
    "tip_axial_size_mm": "크기 팁 축 방향", "tip_quadrant_divisions": "크기 팁 사분면 분할",
    "tip_radial_divisions": "크기 팁 반경 분할", "tip_cap_size_mm": "크기 팁 곡면 요소(0 = 끔)",
    "tip_cap_angle_deg": "크기 팁 곡면 각도(0 = 끔)", "tip_front_size_mm": "크기 팁 앞면 첫 층(0 = 끔)"}
_TIP_CAP_LIMITS, _TIP_ANGLE_LIMITS, _TIP_DIVISION_LIMITS = (0.0, 1.0e4), (0.0, 44.0), (1, 64)
_CHECKS: Mapping[str, str] = {"max_aspect_ratio": "검사 종횡비 기준", "min_scaled_jacobian": "검사 야코비안 기준"}


def _rig_limits() -> dict[str, tuple[float, float]]:
    """소형충격 화면 칸의 범위(저장 단위)."""
    size, offset, mesh = (0.0, 1000.0), (-500.0, 1000.0), (0.0, 100.0)
    blocks = {"supports": ("thickness_mm", "width_mm", "length_mm", "span_mm"),
              "plate": ("thickness_mm", "size_a_mm", "size_b_mm", "groove_width_mm"),
              "pcb": ("thickness_mm", "size_a_mm", "size_b_mm"), "placement": (),
              "tip": ("diameter_mm", "length_mm", "pin_diameter_mm", "pin_length_mm")}
    out = {f"chit.{g}.{k}": size for g, names in blocks.items() for k in names}
    out |= {f"chit.{g}.offset_{ab}_mm": offset for g in blocks for ab in "ab"}
    out |= {f"chit.{g}.material.{k}": lim for g in ("supports", "plate", "pcb")
            for k, lim in (("e_mpa", (0.0, 1.0e7)), ("nu", (0.0, 0.499)), ("rho", (0.0, 1.0e-7)))}
    out |= {"chit.tip.cap_radius_mm": _TIP_CAP_LIMITS, "chit.tip.initial_gap_mm": (0.0, 100.0),
            "chit.plate.groove_offset_mm": (0.0, 100.0)}
    out |= {f"chit.mesh.{k}": mesh for k in ("fixture_size_mm", "pcb_size_mm", "pkg_size_mm", "tip_axial_size_mm",
                                             "tip_cap_size_mm", "tip_front_size_mm")}
    out |= {"chit.mesh.pkg_max_size_n_mm": (0.0, 10.0), "chit.mesh.tip_cap_angle_deg": _TIP_ANGLE_LIMITS,
            "chit.mesh.tip_quadrant_divisions": _TIP_DIVISION_LIMITS, "chit.mesh.tip_radial_divisions": _TIP_DIVISION_LIMITS,
            "chit.mesh.min_elements_per_layer": PKG_MESH_LIMITS["min_elements_per_layer"]}
    return out | {"chit.contacts.friction": FRICTION_LIMITS["friction_static"],
                  **{f"chit.contacts.{k}": FRICTION_LIMITS[k] for k in ("friction_dynamic", "friction_decay")}}


_RIG_LOCKED: Mapping[str, str] = {"rig": "시험기 설정은 사람이 화면에서 고칩니다", "ids": "번호 시작값은 사람이 화면에서 고칩니다"}


def _rig_rules() -> MethodRules:
    block = {"thickness_mm": "두께", "offset_a_mm": "오프셋 a", "offset_b_mm": "오프셋 b", "material.e_mpa": "E",
             "material.nu": "ν", "material.rho": "ρ"}
    board = {**block, "size_a_mm": "크기 a", "size_b_mm": "크기 b"}
    parts = {
        "supports": ("지그 지지 L/R", {**block, "width_mm": "폭 a", "length_mm": "길이 b", "span_mm": "간격(중심)"}),
        "plate": ("받침판", {**board, "groove_width_mm": "홈 폭 a", "groove_offset_mm": "음각 오프셋(0 = 패키지가 홈 바닥에 닿음)",
                             "pocket": "후면 홈(음각)"}),
        "pcb": ("PCB", board),
        "placement": ("패키지", {"offset_a_mm": "위치 오프셋 a", "offset_b_mm": "위치 오프셋 b", "rotation_deg": "회전"}),
        "tip": ("충격체 팁", {
            "diameter_mm": "지름", "length_mm": "길이",
            "pin_diameter_mm": "돌출 지름(0 = 원통형. 충격면 가운데에 튀어나온 핀)",
            "pin_length_mm": "돌출 길이(0 = 원통형. 둥근 끝을 포함하고, 팁 길이 안에 들어간다)",
            "cap_radius_mm": "곡률 R(비우면 평팁)", "initial_gap_mm": "초기 간격",
            "offset_a_mm": "오프셋 a", "offset_b_mm": "오프셋 b", **_TIP_MATERIAL}),
        "mesh": ("메쉬", {
            "fixture_size_mm": "크기 지그", "pcb_size_mm": "크기 PCB", "pkg_size_mm": "크기 패키지",
            "pkg_max_size_n_mm": "크기 패키지 n 최대", **_TIP_MESH, "pcb_min_layers": "PCB 최소 층 수",
            "min_elements_per_layer": "패키지 층당 최소 요소 수", "tip_core_fraction": "팁 중심부 비율", **_CHECKS,
            "gap_tolerance_mm": "검사 간격 허용"}),
    }
    labels = {f"chit.{g}.{k}": f"{title} {v}" for g, (title, names) in parts.items() for k, v in names.items()}
    labels |= {"note": "메모", "chit.load_type": "하중 조건", "chit.side": "방향", "chit.output_dt_s": "출력 간격(비우면 자동)",
               "chit.mesh.solid_elform": "요소 계산 방식(ELFORM)", "chit.contacts.board": "PCB와 지그 연결",
               "chit.direct_contact": "충격면 연결",
               "chit.contacts.friction": _FRICTION["friction_static"],
               **{f"chit.contacts.{k}": _FRICTION[k] for k in ("friction_dynamic", "friction_decay")}}
    return MethodRules(
        RIG_LINK.kind, rig_method_path, labels,
        {**_COMMON_LOCKED, **_RIG_LOCKED, "chit.rig_board_pid": _RIG_LOCKED["rig"],
         "chit.plate.pocket_clearance_mm": "더는 쓰지 않는 값입니다. 홈 폭은 chit.plate.groove_width_mm입니다"},
        {f"chit.mesh.{k}": _CRITERIA for k in ("max_aspect_ratio", "min_scaled_jacobian", "gap_tolerance_mm")},
        _rig_limits(), when={"chit.direct_contact": ("chit.load_type", "direct")}, check=_rig_value_issues,
        unused=_rig_unused)


def _tape_limits() -> dict[str, tuple[float, float]]:
    """테이프 정적 화면 칸의 범위."""
    block, roller, size = (0.1, 500.0), (0.1, 1000.0), (0.05, 50.0)
    return {**{f"jig.dcb.{k}": block for k in ("block_length_mm", "block_height_mm", "pin_height_mm")},
            **{f"jig.enf.{k}": roller for k in ("span_mm", "support_radius_mm", "load_radius_mm", "roller_length_mm")},
            "jig.enf.specimen_offset_mm": (-500.0, 500.0),
            "jig.mesh.size_x_mm": size, "jig.mesh.size_y_mm": size, "jig.mesh.arm_elements": ARM_ELEMENTS_RANGE,
            **{f"jig.{k}": v for k, v in FRICTION_LIMITS.items()}, "jig.crack_friction": FRICTION_LIMITS["friction_static"]}


def _tape_rules() -> MethodRules:
    """값 사이의 관계는 저장 검사(`TapeRecipeService`)가 본다. 못 고치는 칸은 공통 칸뿐이다(검사 기준 값이 없다)."""
    parts = {
        "dcb": ("DCB", {"load_mode": "하중 전달", "material": "블록 재질", "block_length_mm": "블록 길이",
                        "block_height_mm": "블록 높이", "pin_height_mm": "핀 높이(판 표면에서)"}),
        "enf": ("ENF", {"span_mm": "스팬", "support_radius_mm": "받침 R", "load_radius_mm": "누름 R",
                        "roller_length_mm": "롤러 길이", "specimen_offset_mm": "시편 민 거리", "material": "롤러 재질"}),
        "mesh": ("메쉬 크기", {"size_x_mm": "길이 방향", "size_y_mm": "폭 방향", "arm_elements": "판 두께 요소 수"}),
    }
    labels = {f"jig.{g}.{k}": f"{title} {v}" for g, (title, names) in parts.items() for k, v in names.items()}
    labels |= {"note": "메모", "jig.friction_static": "ENF 롤러 정지 마찰 μs",
               "jig.friction_dynamic": "ENF 롤러 운동 마찰 μd(비우면 정지와 같음)", "jig.friction_decay": "ENF 롤러 마찰 감쇠",
               "jig.crack_friction": "ENF 균열면 마찰"}
    return MethodRules(TAPE_LINK.kind, tape_method_path, labels, _COMMON_LOCKED, limits=_tape_limits())


_HOLE = "spec.jig_plate.opening"


def _tape_impact_limits() -> dict[str, tuple[float, float]]:
    """테이프 고속 화면 칸의 범위. 0이나 정해진 범위만 받는 팁 메쉬 칸은 저장 검사가 마저 본다."""
    sizes = {"supports": ("thickness_mm", "width_mm", "length_mm", "span_mm"), "tip": ("diameter_mm", "length_mm"),
             "jig_plate": ("size_a_mm", "size_b_mm", "thickness_mm"),
             "jig_plate.opening": ("diameter_mm", "size_a_mm", "size_b_mm")}
    out = {f"spec.{g}.{k}": SIZE_RANGE_MM for g, names in sizes.items() for k in names}
    out |= {f"spec.{g}.offset_{ab}_mm": OFFSET_RANGE_MM for g in sizes for ab in "ab"}
    out |= {f"spec.specimen_offset_{ab}_mm": OFFSET_RANGE_MM for ab in "ab"}
    out |= {f"spec.mesh.{k}": MESH_SIZE_RANGE_MM for k in ("metal_size_mm", "support_size_mm", "tip_axial_size_mm")}
    out |= {f"spec.mesh.{k}": (0.0, MESH_SIZE_RANGE_MM[1]) for k in ("tip_cap_size_mm", "tip_front_size_mm")}
    out |= {f"spec.mesh.{k}": MESH_COUNT_RANGE for k in ("plate_layers", "panel_layers", "tape_width_elements")}
    out |= {f"spec.mesh.{k}": _TIP_DIVISION_LIMITS for k in ("tip_quadrant_divisions", "tip_radial_divisions")}
    return out | {
        "spec.tip.cap_radius_mm": _TIP_CAP_LIMITS, "spec.tip.initial_gap_mm": TIP_GAP_RANGE_MM,
        "spec.mesh.tip_cap_angle_deg": _TIP_ANGLE_LIMITS, "spec.contacts.friction": FRICTION_LIMITS["friction_static"],
        **{f"spec.contacts.{k}": FRICTION_LIMITS[k] for k in ("friction_dynamic", "friction_decay")}}


def _tape_impact_rules() -> MethodRules:
    """값 사이의 관계는 저장 검사(`TapeImpactRecipeService`)가 본다. 이름은 화면(`TapeImpactEditor`)의 말과 같다."""
    at = {"offset_a_mm": "위치 a", "offset_b_mm": "위치 b"}
    steel = {"material.e_mpa": "재질 E", "material.nu": "재질 ν", "material.rho": "재질 밀도"}
    parts = {
        "supports": ("받침", {"thickness_mm": "높이", "width_mm": "폭", "length_mm": "길이", "span_mm": "중심 간격",
                            **steel, **at}),
        "jig_plate": ("지그 판", {"size_a_mm": "가로", "size_b_mm": "세로", "thickness_mm": "두께", **steel, **at}),
        "jig_plate.opening": ("구멍", {"shape": "모양", "diameter_mm": "지름", "size_a_mm": "가로", "size_b_mm": "세로", **at}),
        "tip": ("팁", {"diameter_mm": "지름", "length_mm": "길이", "cap_radius_mm": "끝 R(비우면 평평)",
                      "initial_gap_mm": "처음 틈", **_TIP_MATERIAL, **at}),
        "mesh": ("메쉬", {"metal_size_mm": "크기 지그 판·창판", "support_size_mm": "크기 받침", "tape_width_elements": "테이프 폭 요소 수",
                        "plate_layers": "지그 판 두께 요소 수", "panel_layers": "창판 두께 요소 수", **_TIP_MESH,
                        "tip_core_fraction": "팁 중심부 비율", **_CHECKS}),
    }
    labels = {f"spec.{g}.{k}": f"{title} {v}" for g, (title, names) in parts.items() for k, v in names.items()}
    labels |= {"note": "메모", "spec.specimen_offset_a_mm": "시편 위치 a", "spec.specimen_offset_b_mm": "시편 위치 b",
               "spec.contacts.board": "지그 판과 받침 연결", "spec.contacts.friction": _FRICTION["friction_static"],
               **{f"spec.contacts.{k}": _FRICTION[k] for k in ("friction_dynamic", "friction_decay")}}
    return MethodRules(
        TAPE_IMPACT_LINK.kind, tape_impact_method_path, labels,
        {**_COMMON_LOCKED, **_RIG_LOCKED,
         **{f"spec.tip.{k}": "테이프 시험의 팁은 원통형만 씁니다" for k in ("pin_diameter_mm", "pin_length_mm")}},
        {f"spec.mesh.{k}": _CRITERIA for k in _CHECKS}, _tape_impact_limits(),
        when={f"{_HOLE}.{name}": (f"{_HOLE}.shape", shape) for shape, names in OPENING_SIZES.items() for name, _label in names})


def _tape_shear_rules() -> MethodRules:
    """노멀과 같은 칸에서, 한 가지 값만 받아 화면에 없는 네 칸을 숨긴다. 이름은 화면(`TapeShearEditor`)의 말과 같다."""
    base = _tape_impact_rules()
    centered = "앞뒤 자리는 창판 두께의 가운데가 팁의 축에 오게 자동으로 맞춥니다"
    fixed = {"spec.supports.offset_b_mm": centered, "spec.tip.offset_b_mm": centered,
             "spec.contacts.board": "전단 시험의 지그 판은 받침 앞면에 붙입니다", "spec.tip.material": "전단 시험의 팁은 강체만 씁니다"}
    names = {"spec.supports.length_mm": "받침 깊이", "spec.jig_plate.offset_b_mm": "지그 판 높이 위치",
             f"{_HOLE}.offset_b_mm": "구멍 높이 위치", "spec.specimen_offset_b_mm": "시편 높이 위치"}
    labels = {path: text for path, text in {**base.labels, **names}.items() if not path.startswith(tuple(fixed))}
    return replace(base, kind=TAPE_SHEAR_LINK.kind, method_path=TAPE_SHEAR_FOLDER.method_path, labels=labels,
                   locked={**base.locked, **fixed})


def _compression_rules() -> MethodRules:
    """압축(단계 29): 두 평판 ↔ 시편 마찰 하나와 요소 크기. 평판 크기는 시편에서 자동이라 칸이 없다. 값 사이의 관계(요소 수
    한도)는 저장·확정 검사(`CompressionRecipeService`)가 본다. 이름은 화면(`CompressionJigEditor`)의 말과 같다."""
    labels = {"note": "메모", "jig.friction_static": "평판 정지 마찰 μs",
              "jig.friction_dynamic": "평판 운동 마찰 μd(비우면 정지와 같음)", "jig.friction_decay": "평판 마찰 감쇠 DC",
              "jig.mesh.size_mm": "요소 크기"}
    limits = {**{f"jig.{k}": v for k, v in FRICTION_LIMITS.items()}, "jig.mesh.size_mm": COMPRESSION_SIZE_RANGE}
    return MethodRules(COMPRESSION_LINK.kind, compression_method_path, labels, _COMMON_LOCKED, limits=limits)


METHOD_RULES: Mapping[str, MethodRules] = {r.kind: r for r in (_bend_rules(), _rig_rules(), _tape_rules(),
                                                               _tape_impact_rules(), _tape_shear_rules(),
                                                               _compression_rules())}


def rules_for(kind: str) -> MethodRules:
    """연결 종류의 규칙. 표에 없으면 공통 규칙만(이름은 칸 이름 그대로)."""
    return METHOD_RULES.get(kind) or MethodRules(kind, locked=_COMMON_LOCKED)


# ---------------------------------------------------------------- 펼치기

def method_hash(method: Any) -> str:
    """방법 내용의 식별값(`base_hash`). 저장본이 그사이 바뀌었는지 볼 때 쓴다."""
    return content_hash(method)


def condition_ids(method: Any) -> tuple[str, ...]:
    """하중 케이스를 만들 수 있는 조건 ID: 조건 목록이 있으면 `<방법>:<조건>`, 없으면 방법 ID 하나."""
    rows = getattr(method, "conditions", None)
    return (method.method_id,) if rows is None else tuple(f"{method.method_id}{CONDITION_SEP}{c.key}" for c in rows)


def method_fields(kind: str, method: Any) -> tuple[MethodField, ...]:
    """고칠 수 있는 칸(DTO 칸 순서). 못 고치는 칸, 비어 있어 다른 값을 따르는 칸, 지금 고른 값에서 쓰지 않는 칸은 뺀다."""
    rules = rules_for(kind)
    leaves = tuple(_leaves(method, type(method), "", tuple(rules.names(method))))
    now = {path: value for path, value, _tp in leaves}
    out = []
    for path, value, tp in leaves:
        pick = rules.when.get(path)
        if pick is not None and now[pick[0]] != pick[1]:
            continue
        if _under(rules.locked, path) is None and (value is not None or _under(rules.if_set, path) is None):
            out.append(MethodField(path, value, _unit(path), _label(rules, path), _choices(tp),
                                   _under(rules.read_only, path) or "", tp))
    return tuple(out)


def _leaves(obj: Any, tp: Any, path: str, names: tuple[str, ...]) -> Iterator[tuple[str, object, Any]]:
    """(경로, 값, 타입). 데이터클래스·`key` 칸이 있는 목록·이름-값 목록은 그 아래로 내려간다. 없는 부품(None)은 내지 않는다."""
    base = _bare(tp)
    if _is_dto(base):
        if obj is None:
            return
        hints = _hints(base)
        for f in dataclasses.fields(base):
            yield from _leaves(getattr(obj, f.name), hints[f.name], f"{path}.{f.name}" if path else f.name, names)
        return
    item = _item(base)
    if _is_keyed(item):
        hints = _hints(item)
        for row in obj or ():
            for f in dataclasses.fields(item):
                if f.name != "key":
                    yield from _leaves(getattr(row, f.name), hints[f.name], f"{path}.{row.key}.{f.name}", names)
    elif (value_type := _pair_value(item)) is not None:
        if obj is None:
            yield path, None, tp
            return
        rows = dict(obj)
        for name in dict.fromkeys((*names, *rows)):
            yield f"{path}.{name}", rows.get(name), Union[value_type, None]
    elif _readable(base):
        yield path, obj, tp


# ---------------------------------------------------------------- 고치기

def apply_changes(kind: str, method: Any, changes: Sequence[tuple[str, str]]) -> Any:
    """(경로, 글) 목록을 모두 넣은 방법(저장 안 함). 값 사이의 관계는 보지 않는다: 마지막 상태로 한 번에 검사하므로 주는 순서가
    상관없다. 없는 칸·못 고치는 칸·읽을 수 없는 글이 하나라도 있으면 모두 모아 INVALID_INPUT(path `changes[i].…`)."""
    rules = rules_for(kind)
    fields = {f.path: f for f in method_fields(kind, method)}
    picks = {pick for pick, _value in rules.when.values()}
    for path, text in changes:                  # 고르는 칸(구멍 모양)을 먼저 넣어야 그 값에서 쓰는 칸을 함께 받을 수 있다
        if path in picks:
            try:
                method = _put(method, type(method), path.split("."), parse_text(fields[path].type, text))
            except _Refused:                    # 아래에서 다른 오류와 함께 알린다
                continue
            fields = {f.path: f for f in method_fields(kind, method)}
    issues: list[Issue] = []
    values: dict[str, object] = {}
    for i, (path, text) in enumerate(changes):
        try:
            if path not in fields:
                raise _Refused("path", _missing(rules, path, tuple(fields)))
            if fields[path].read_only:
                raise _Refused("path", fields[path].read_only)
            if path in values:
                raise _Refused("path", "같은 값을 두 번 고칠 수 없습니다")
            value = parse_text(fields[path].type, text)
            _check_limits(_under(rules.limits, path), value, fields[path].unit)
            values[path] = value
        except _Refused as e:
            issues.append(Issue(ErrorCode.INVALID_INPUT, f"changes[{i}].{e.where}", f"{path}: {e.message}"))
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"고칠 수 없는 값이 {len(issues)}개 있어 아무것도 바꾸지 않았습니다: "
                                                   f"{issues[0].message}", issues=tuple(issues))
    for path, value in values.items():
        method = _put(method, type(method), path.split("."), value)
    return method


def new_value_issues(kind: str, old: Any, new: Any) -> tuple[Issue, ...]:
    """이번에 고쳐서 새로 생긴 값 오류(종류마다의 검사). 전부터 있던 오류는 뺀다: 하나씩 고쳐 나갈 수 있어야 한다."""
    check = rules_for(kind).check
    before = {(i.path, i.message) for i in check(old)}
    return tuple(i for i in check(new) if (i.path, i.message) not in before)


def changed_values(kind: str, old: Any, new: Any) -> tuple[ValueChange, ...]:
    """두 방법의 차이(고칠 수 있는 칸만)."""
    a, b = ({f.path: f.value for f in method_fields(kind, m)} for m in (old, new))
    return diff_values(a, b) if a != b else ()


# ---------------------------------------------------------------- 합치기(고친 칸만 저장)

def merge_edits(base: Any, mine: Any, theirs: Any) -> tuple[Any, tuple[str, ...]]:
    """같은 방법의 세 값을 합친다: 읽어 온 값(`base`)에서 사람이 고친 칸(`mine`)만 지금 파일의 값(`theirs`)에 얹는다.
    (합친 방법, 양쪽에서 서로 다르게 바꾼 칸의 경로)를 돌려준다. 그런 칸은 사람이 고친 값을 쓴다. 조건 목록은 키마다,
    이름-값 목록은 이름마다, 대상 목록은 넣고 뺀 이름마다 본다."""
    clashes: list[str] = []
    return _merge(base, mine, theirs, type(theirs), "", clashes), tuple(clashes)


def _merge(base: Any, mine: Any, theirs: Any, tp: Any, path: str, clashes: list[str]) -> Any:
    if mine == base or mine == theirs:
        return theirs
    if theirs == base:
        return mine

    def sub(b: Any, m: Any, t: Any, sub_tp: Any, name: str) -> Any:
        return _merge(b, m, t, sub_tp, f"{path}.{name}" if path else name, clashes)

    if base is not None and mine is not None and theirs is not None:
        bare = _bare(tp)
        item = _item(bare)
        if _is_dto(bare):
            hints = _hints(bare)
            return replace(theirs, **{f.name: sub(getattr(base, f.name), getattr(mine, f.name), getattr(theirs, f.name),
                                                  hints[f.name], f.name) for f in dataclasses.fields(bare) if f.init})
        if _is_keyed(item) or _pair_value(item) is not None:
            keyed = _is_keyed(item)
            b, m, t = ({r.key: r for r in rows} if keyed else dict(rows) for rows in (base, mine, theirs))
            out = {k: sub(b.get(k), m.get(k), t.get(k), item if keyed else None, k) for k in dict.fromkeys((*t, *m))}
            return tuple(v if keyed else (k, v) for k, v in out.items() if v is not None)
        if item is str:                             # 대상 목록: 사람이 넣고 뺀 이름만
            return tuple(x for x in dict.fromkeys((*theirs, *(x for x in mine if x not in base)))
                         if x in mine or x not in base)
    clashes.append(path)
    return mine


def clash_note(kind: str, paths: Sequence[str]) -> str:
    """양쪽에서 바꾼 칸의 안내 한 줄(없으면 빈 글)."""
    if not paths:
        return ""
    names = list(dict.fromkeys(_label(rules_for(kind), p).partition("(")[0] for p in paths))
    more = f" 외 {len(names) - CLASH_MAX}개" if len(names) > CLASH_MAX else ""
    return f"다른 곳에서도 바꾼 값은 화면 값으로 저장했습니다: {', '.join(names[:CLASH_MAX])}{more}"


class _Refused(Exception):
    """받을 수 없는 변경 하나. `where` = path | value."""

    def __init__(self, where: str, message: str) -> None:
        super().__init__(message)
        self.where, self.message = where, message


def _check_limits(limits: tuple[float, float] | None, value: object, unit: str) -> None:
    """숫자가 화면 칸의 범위 밖이면 `_Refused`(범위를 적는다). 비움(None)은 범위가 없다."""
    if limits is None or not isinstance(value, (int, float)) or limits[0] <= value <= limits[1]:
        return
    lo, hi = limits
    raise _Refused("value", f"{lo:,.12g} ~ {hi:,.12g}{f' {unit}' if unit else ''} 사이의 값을 넣으세요(넣은 값 {value:,.12g})")


def parse_text(tp: Any, text: str) -> object:
    """글 → 그 타입의 값. 읽을 수 없으면 `_Refused`(까닭과 쓸 수 있는 값)."""
    def bad(message: str) -> _Refused:
        return _Refused("value", f"{message}: {text!r}" + (f"({_EMPTY})" if optional else ""))

    base, optional = _bare(tp), _is_optional(tp)
    word = text.strip()
    if optional and word.lower() in _NONE_TEXTS:
        return None
    if base is str:
        if "\x00" in text:
            raise bad("글에 넣을 수 없는 문자(널 문자)가 있습니다")
        return text
    if base is bool:
        if word.lower() not in _BOOL_TEXTS:
            raise bad("true 또는 false를 넣으세요")
        return _BOOL_TEXTS[word.lower()]
    if base in (int, float):
        number = float(word) if _NUMBER_RE.fullmatch(word) else math.nan
        if not math.isfinite(number):
            raise bad("단위 없이 숫자만 넣으세요")
        if base is float:
            return number
        if not number.is_integer():
            raise bad("정수를 넣으세요")
        return int(word) if word.lstrip("+-").isdigit() else int(number)
    if options := _choices(tp):
        hit = next((v for v in options if str(v) == word), None)
        if hit is None:
            raise bad(f"{', '.join(map(str, options))} 중 하나를 넣으세요")
        return hit
    if typing.get_origin(base) is tuple:                        # 목록: 쉼표로 나눈 글([ ]로 싸도 된다)
        args = typing.get_args(base)
        inner = word[1:-1] if word[:1] + word[-1:] == "[]" else word
        items = [s.strip() for s in inner.split(",")] if inner.strip() else []
        many = len(args) == 2 and args[1] is Ellipsis
        if not many and len(items) != len(args):
            raise bad(f"쉼표로 나눈 값 {len(args)}개를 넣으세요")
        try:
            return tuple(parse_text(a, s) for a, s in zip([args[0]] * len(items) if many else args, items))
        except _Refused:
            raise bad("쉼표로 나눈 값을 넣으세요") from None
    raise bad("고칠 수 없는 값입니다")


def _missing(rules: MethodRules, path: str, known: tuple[str, ...]) -> str:
    """목록에 없는 경로의 까닭: 지금 고른 값에서 쓰지 않는 칸, 못 고치는 칸, 다른 값을 따르는 칸, 그 밖에는 비슷한 이름."""
    if path in rules.when:
        pick, value = rules.when[path]
        return f"{_label(rules, pick)}이(가) {value}일 때만 쓰는 값입니다. {pick}을(를) {value}(으)로 함께 바꾸세요"
    for table in (rules.locked, rules.if_set):
        if (why := _under(table, path)) is not None:
            return why
    last = path.rpartition(".")[2]
    near = [p for p in known if p.startswith(f"{path}.") or (last and p.rpartition(".")[2] == last)]
    near += [p for p in difflib.get_close_matches(path, known, SIMILAR_MAX, 0.5) if p not in near]
    return ("없는 값입니다." + (f" 비슷한 이름: {', '.join(near[:SIMILAR_MAX])}" if near else "")
            + " (조건이나 부품을 더하고 빼는 일은 사람이 화면에서 합니다)")


def _put(obj: Any, tp: Any, parts: Sequence[str], value: object) -> Any:
    """경로의 칸만 바꾼 사본. 이름-값 목록은 자리를 지키고, 비우면(None) 그 이름을 뺀다."""
    base = _bare(tp)
    if not parts:
        return value
    if _is_dto(base):
        name = parts[0]
        return replace(obj, **{name: _put(getattr(obj, name), _hints(base)[name], parts[1:], value)})
    item = _item(base)
    if _is_keyed(item):
        return tuple(_put(row, item, parts[1:], value) if row.key == parts[0] else row for row in obj)
    rows = dict(obj)
    rows[parts[0]] = value
    return tuple((k, v) for k, v in rows.items() if v is not None)


# ---------------------------------------------------------------- 타입·경로

def _is_optional(tp: Any) -> bool:
    return typing.get_origin(tp) in (Union, types.UnionType) and type(None) in typing.get_args(tp)


def _bare(tp: Any) -> Any:
    """`X | None` → X."""
    if not _is_optional(tp):
        return tp
    rest = [a for a in typing.get_args(tp) if a is not type(None)]
    return rest[0] if len(rest) == 1 else tp


def _is_dto(tp: Any) -> bool:
    return isinstance(tp, type) and dataclasses.is_dataclass(tp)


def _item(tp: Any) -> Any:
    """`tuple[X, ...]`의 X(아니면 None)."""
    args = typing.get_args(tp)
    return args[0] if typing.get_origin(tp) is tuple and len(args) == 2 and args[1] is Ellipsis else None


def _is_keyed(item: Any) -> bool:
    return _is_dto(item) and any(f.name == "key" for f in dataclasses.fields(item))


def _pair_value(item: Any) -> Any:
    """`tuple[str, V]`의 V(아니면 None)."""
    args = typing.get_args(item)
    return args[1] if typing.get_origin(item) is tuple and len(args) == 2 and args[0] is str else None


def _choices(tp: Any) -> tuple[object, ...]:
    base = _bare(tp)
    return typing.get_args(base) if typing.get_origin(base) is Literal else ()


def _readable(base: Any) -> bool:
    """글 한 줄로 주고받을 수 있는 타입."""
    if base in (str, bool, int, float) or typing.get_origin(base) is Literal:
        return True
    return typing.get_origin(base) is tuple and all(a is Ellipsis or _readable(a) and typing.get_origin(a) is not tuple
                                                    for a in typing.get_args(base))


def _match(pattern: str, path: str) -> str | None:
    """경로가 `pattern`과 같거나 그 아래면 `*` 자리의 이름(`*`가 없으면 ""), 아니면 None."""
    want, have = pattern.split("."), path.split(".")
    if len(have) < len(want) or any(w not in ("*", h) for w, h in zip(want, have)):
        return None
    return next((h for w, h in zip(want, have) if w == "*"), "")


def _under(table: Mapping[str, Any], path: str) -> Any:
    """경로(또는 그 위)의 규칙. 없으면 None."""
    return next((rule for pattern, rule in table.items() if _match(pattern, path) is not None), None)


def _label(rules: MethodRules, path: str) -> str:
    for pattern, text in rules.labels.items():
        if pattern.count(".") == path.count(".") and (name := _match(pattern, path)) is not None:
            return text.replace("{}", name)
    return path.rpartition(".")[2]


def _unit(path: str) -> str:
    return next((unit for tail, unit in _UNITS if path.endswith(tail)), "")


__all__ = ["FRICTION_LIMITS", "JIG_LIMITS", "METHOD_RULES", "SPAN_OFFSET_LIMITS", "MethodField", "MethodRules",
           "apply_changes", "changed_values", "clash_note", "condition_ids", "merge_edits", "method_fields",
           "method_hash", "new_value_issues", "parse_text", "rules_for"]
