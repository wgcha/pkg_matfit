"""CHIT 시험기 패널의 화면 값 변환(Qt 비의존): 시험 레시피(방법) ↔ 폼 값, 즉시 검사, 파트 표 행, 3D 면 배열, 기본 시점.

폼 값은 평평한 dict(`"supports.thickness_mm"` 같은 키)다. 표시 정밀도로 반올림돼 되돌아온 값은 원래 값을
유지한다(`apply_values`) — 아무것도 안 바꾼 초안은 해시가 그대로여야 하기 때문이다. 최종 검사는 서비스
(`RecipeLinkService.save_method`·`RigRecipeService.generate_combo`)가 한다.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.application.method_fields import METHOD_RULES
from ap_pkg_matfit.domain.chit_geometry import NEW_DRAFT_MESH, pin_faults
from ap_pkg_matfit.domain.chit_spec import (ChitMeshSpec, ChitSpec, ElasticSpec, PcbSpec, PlacementSpec, PlateSpec,
                                            RigRecipeDraft, SupportSpec, TipPart, TipSpec)
from ap_pkg_matfit.domain.friction import normalize_friction
from ap_pkg_matfit.domain.labels import DIRECT_NAME
from ap_pkg_matfit.domain.pkg_mesh import PKG_MESH_LIMITS
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.ui.pkg_mesh_note import mesh_note
from ap_pkg_matfit.ui.view_models import quality_text

RIG_LINK_KIND = "rig"      # 이 패널이 다루는 시험 레시피 연결 종류(TestKind.recipe_link)

ROLE_LABELS: Mapping[str, str] = {"fixed": "그대로 사용", "replace": "새로 생성", "drop": "빼기"}
LOAD_LABELS: Mapping[str, str] = {"compression": "압축(받침판)", "bending": "굽힘(지지 L/R)",
                                   "direct": f"{DIRECT_NAME}(지그·PCB 없음)"}
SIDE_LABELS: Mapping[str, str] = {"front": "전면(패키지 쪽 충격)", "rear": "후면(PCB 쪽 충격)"}
# 직접 부착에는 PCB가 없다: 후면 = 패키지를 뒤집어 놓고 밑면(솔더볼 쪽)을 친다
DIRECT_SIDE_LABELS: Mapping[str, str] = {"front": "전면(패키지 윗면 충격)", "rear": "후면(뒤집어 놓고 밑면 충격)"}
TIP_MATERIALS: Mapping[str, str] = {"rigid": "강체", "steel": "Steel", "aluminum": "Al", "urethane": "Urethane"}
# 팁 형상 유형. 저장 값은 돌출 핀의 지름·길이(둘 다 0 = 원통형)이고 유형을 따로 저장하지 않는다
CYLINDER, PIN = "cylinder", "pin"
TIP_SHAPES: Mapping[str, str] = {CYLINDER: "원통형", PIN: "돌출 핀형"}
PIN_KEYS = ("tip.pin_diameter_mm", "tip.pin_length_mm")
# 핀형일 때 다르게 부르는 칸(핀이 생기면 지름·길이가 무엇의 것인지 헷갈린다)
PIN_LABELS: Mapping[str, str] = {"tip.diameter_mm": "몸통 지름", "tip.length_mm": "전체 길이"}
SOURCE_LABELS: Mapping[str, str] = {"mesh": "메쉬", "header": "파일 머리 주석(크기만)", "none": "없음"}
# 메쉬 검사 결과에 저장돼 들어오는 옛 표기(recipe.json에 남는 글이라 저장 값은 그대로) → 화면 표기
_MESH_TEXT_KO = (("rig_clearance로 검사", "시험기 간섭 항목으로 확인"), ("rig ID", "시험기 ID"), ("rig와", "시험기와"), ("rig_clearance", "시험기 간섭 검사"), ("rig", "시험기"))


def side_label(load_type: str, side: str) -> str:
    """방향 이름. 직접 부착은 PCB가 없어 말이 다르다."""
    return (DIRECT_SIDE_LABELS if load_type == "direct" else SIDE_LABELS).get(side, side)


def plain_mesh_text(text: object) -> str:
    """메쉬 검사 한 행의 기준·상세 글을 화면 표기로(rig → 시험기). 저장된 글은 바꾸지 않는다."""
    out = str(text)
    for old, new in _MESH_TEXT_KO:       # 낱말 단위로만(origin·rig_fixed.k 같은 이름은 그대로)
        out = re.sub(rf"(?<![A-Za-z_]){re.escape(old)}(?![A-Za-z_])", new, out)
    return out


CHECK_LABELS: Mapping[str, str] = {
    "scaled_jacobian": "야코비안(scaled Jacobian)", "aspect_ratio": "종횡비", "id_range": "ID 범위", "tie_gap": "TIED 간격",
    "tip_gap": "팁 초기 간격", "penetration": "새로 만든 파트 관통", "rig_clearance": "시험기 간섭",
    "rear_clearance": "후면 여유", "shared_interface_nodes": "접합 경계 절점",
    "tied_interface": "블록 TIED 면", "min_inplane_size": "면내 최소 요소 폭",
}
RHO_SCALE = 1.0e9          # t/mm³ → g/cm³(표시)
# 팁 재질 밀도 [t/mm³](계산 질량 표시용). 강체는 Steel 밀도로 본다.
TIP_DENSITY: Mapping[str, float] = {"rigid": 7.85e-9, "steel": 7.85e-9, "aluminum": 2.70e-9, "urethane": 1.20e-9}


def tip_shape(values: Mapping[str, Any]) -> str:
    """폼 값의 팁 형상 유형: 돌출 핀 칸에 값이 있으면 핀형."""
    return PIN if any(float(values.get(k) or 0.0) > 0 for k in PIN_KEYS) else CYLINDER


def shape_values(values: Mapping[str, Any], shape: str) -> dict[str, float]:
    """팁 형상 유형을 바꿀 때 채울 칸(핀 치수·끝 R·곡면 메쉬)의 처음 값. 핀형은 몸통 지름에 비례한 예시 치수이고, 메쉬는 가는 핀에서
    요소가 지나치게 많아지지 않는 크기다."""
    m = NEW_DRAFT_MESH
    if shape != PIN:
        return {**dict.fromkeys(PIN_KEYS, 0.0), "tip.cap_radius_mm": max(100.0, float(values.get("tip.diameter_mm") or 0.0)),
                "mesh.tip_cap_size_mm": m.tip_cap_size_mm, "mesh.tip_cap_angle_deg": m.tip_cap_angle_deg,
                "mesh.tip_front_size_mm": m.tip_front_size_mm}
    d = float(values.get("tip.diameter_mm") or 0.0) or 20.0
    pin = round(d / 4.0, 3)
    length = float(values.get("tip.length_mm") or 0.0)
    return {"tip.pin_diameter_mm": pin, "tip.pin_length_mm": round(min(d, length or d) / 2.0, 3),
            "tip.cap_radius_mm": round(0.6 * pin, 3), "mesh.tip_cap_size_mm": round(pin / 10.0, 3),
            "mesh.tip_cap_angle_deg": 6.0, "mesh.tip_front_size_mm": m.tip_front_size_mm}


def tip_volume_mm3(diameter: float, length: float, cap_radius: float, pin_diameter: float = 0.0,
                   pin_length: float = 0.0) -> float:
    """팁 체적 [mm³]: 지름 D·길이 L(앞 꼭짓점 → 뒷면) 원기둥에서 구면 캡(R, 0 = 평팁) 바깥 부분을 뺀 값.
    돌출 핀형은 핀(둥근 끝 포함) + 몸통(L − 핀 길이)이다.

    메쉬(`chit_mesh._tip_block`)와 같은 형상: 앞면 n = apex + sag(ρ), sag = R − √(R² − ρ²), 뒷면 n = apex + L.
    V = πr²L − ∫₀ʳ 2πρ·sag dρ = πr²L − [πRr² − (2π/3)(R³ − (R² − r²)^{3/2})].
    """
    r = diameter / 2.0
    if diameter <= 0 or length <= 0:
        return 0.0
    if pin_diameter > 0 and pin_length > 0:
        return tip_volume_mm3(pin_diameter, pin_length, cap_radius) + tip_volume_mm3(diameter, length - pin_length, 0.0)
    v = math.pi * r * r * length
    if cap_radius > 0:
        R = max(cap_radius, r)          # R < r는 검사(check_values)가 막는다
        h = r * r / (R + math.sqrt(R * R - r * r))      # 가장자리 sag(큰 R에서도 소거 오차 없음)
        v -= math.pi * r * r * h - math.pi * h * h * (3.0 * R - h) / 3.0
    return max(v, 0.0)


# 팁 재질 (E MPa, ν) — 시간 간격 추정용(IMPACTOR_PRESETS와 같은 값). 강체는 시간 간격에 영향 없음.
def _tip_elastic(material: str) -> tuple[float, float] | None:
    from ap_pkg_matfit.domain.tests import IMPACTOR_PRESETS
    pr = IMPACTOR_PRESETS.get(material)
    return None if material == "rigid" or not pr else (float(pr[0]), float(pr[1]))


def tip_mesh_summary(values: Mapping[str, Any]) -> str:
    """폼 값 → 팁 메쉬 요약 한 줄: 분할·층·요소 수, 곡면 면 각, 최소 길이와 팁 시간 간격 추정."""
    from dataclasses import replace as _rep

    from ap_pkg_matfit.domain.chit_mesh import tip_mesh_plan
    from ap_pkg_matfit.domain.tip_pin import pin_mesh_plan
    try:
        d, L = float(values["tip.diameter_mm"]), float(values["tip.length_mm"])
        R = float(values.get("tip.cap_radius_mm", 0.0)) or None
        spec = _rep(ChitMeshSpec(),
                    tip_axial_size_mm=float(values["mesh.tip_axial_size_mm"]),
                    tip_quadrant_divisions=int(values["mesh.tip_quadrant_divisions"]),
                    tip_radial_divisions=int(values["mesh.tip_radial_divisions"]),
                    tip_cap_size_mm=float(values.get("mesh.tip_cap_size_mm", 0.0)),
                    tip_cap_angle_deg=float(values.get("mesh.tip_cap_angle_deg", 0.0)),
                    tip_front_size_mm=float(values.get("mesh.tip_front_size_mm", 0.0)))
        if d <= 0 or L <= 0 or spec.tip_axial_size_mm <= 0:
            return "-"
        if tip_shape(values) == PIN:
            if _pin_problems(values):
                return "-"
            pd, pl = (float(values[k]) for k in PIN_KEYS)
            p: Any = pin_mesh_plan(TipPart(0.0, 0.0, 0.0, d, L, R, pd, pl), spec)
            cut = (f"핀 원주 {4 * p.quadrant_divisions} · 반경 {p.radial_divisions} · 층 {len(p.pin_planes) - 1}, "
                   f"몸통 반경 +{len(p.body_radii[0]) - 1} · 층 {len(p.body_planes) - 1}")
        else:
            p = tip_mesh_plan(d, L, R, spec)
            cut = f"원주 {4 * p.quadrant_divisions} · 반경 {p.radial_divisions} · 층 {len(p.tau) - 1}"
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return "-"
    face = f"곡면 이웃 면 각 {p.cap_facet_deg:.2g}°" if p.cap_facet_deg is not None else "평팁"
    txt = (f"{cut} → 팁 요소 {p.elements:,} · {face} · 최소 길이 ≈ {p.min_edge_mm:.3g} mm")
    mat = str(values.get("tip.material", ""))
    el = _tip_elastic(mat)
    rho = TIP_DENSITY.get(mat)
    if el is None or rho is None:
        txt += " · 강체: 시간 간격 영향 없음"
    else:
        e, nu = el
        c = math.sqrt(e * (1 - nu) / ((1 + nu) * (1 - 2 * nu) * rho))      # mm/s
        txt += f" · 팁 Δt ≈ {p.min_edge_mm / c:.2e} s"
    if p.capped:
        txt += " · 분할 상한 도달(목표보다 거칠다)"
    return txt


def tip_volume_of(values: Mapping[str, Any]) -> float:
    """폼 값 → 팁 체적 [mm³]."""
    return tip_volume_mm3(*(float(values.get(k) or 0.0) for k in ("tip.diameter_mm", "tip.length_mm", "tip.cap_radius_mm",
                                                                  *PIN_KEYS)))


def tip_mass_g(values: Mapping[str, Any]) -> float | None:
    """폼 값 → 팁 계산 질량 [g]. 재질 밀도를 모르면 None."""
    rho = TIP_DENSITY.get(str(values.get("tip.material")))
    if rho is None:
        return None
    return tip_volume_of(values) * rho * 1.0e6          # t → g


def recipe_tip_mass_g(chit: ChitSpec) -> float | None:
    """확정 레시피 팁의 계산 질량 [g](폼 `tip_mass_g`와 같은 식). 재질 밀도를 모르면 None."""
    tip = chit.tip
    return tip_mass_g({"tip.material": tip.material.material, "tip.diameter_mm": tip.diameter_mm,
                       "tip.length_mm": tip.length_mm, "tip.cap_radius_mm": tip.cap_radius_mm or 0.0,
                       "tip.pin_diameter_mm": tip.pin_diameter_mm, "tip.pin_length_mm": tip.pin_length_mm})


MASS_MISMATCH_TOL = 0.10


def mass_mismatch(case_mass_ton: float, tip_mass_g_: float | None, tol: float = MASS_MISMATCH_TOL) -> float | None:
    """케이스 충격체 질량[ton]이 팁 계산 질량[g]과 tol(상대) 넘게 다르면 (케이스 − 계산) / 계산, 아니면 None."""
    if tip_mass_g_ is None or not tip_mass_g_ > 0 or not case_mass_ton > 0:
        return None
    diff = (case_mass_ton * 1.0e6 - tip_mass_g_) / tip_mass_g_
    return diff if abs(diff) > tol else None


@dataclass(frozen=True, slots=True)
class Field:
    key: str                # "그룹.필드"
    label: str
    lo: float
    hi: float
    decimals: int = 3
    integer: bool = False
    step: float = 1.0       # 칸의 위아래 단추 한 번에 바뀌는 양


# 탄성 재료 값(E·ν·ρ)을 칸으로 두는 묶음: 지그 지지·받침판·PCB(`ElasticSpec`)
ELASTIC_GROUPS = ("supports", "plate", "pcb")
_ELASTIC_NAMES = ("e_mpa", "nu", "rho")


def value_path(key: str) -> str:
    """폼 칸 키 → 방법 값의 경로(`application.method_fields`)."""
    group, _, name = key.partition(".")
    return f"chit.{group}.material.{name}" if group in ELASTIC_GROUPS and name in _ELASTIC_NAMES else f"chit.{key}"


def value_scale(key: str) -> float:
    """저장 단위 → 화면 단위 배율(밀도만 t/mm³ → g/cm³)."""
    return RHO_SCALE if key.endswith(".rho") else 1.0


def _f(key: str, label: str, decimals: int = 3, integer: bool = False, step: float = 1.0) -> Field:
    """숫자 칸. 범위는 도구와 같은 `METHOD_RULES`의 값을 화면 단위로."""
    lo, hi = (round(v * value_scale(key), 6) for v in METHOD_RULES[RIG_LINK_KIND].limits[value_path(key)])
    return Field(key, label, lo, hi, decimals, integer, step)


# 그룹 → (제목, 숫자 칸). 선택 칸(load_type·side·rotation·tip.material·plate.pocket)은 패널이 따로 둔다.
GROUPS: tuple[tuple[str, str, tuple[Field, ...]], ...] = (
    ("supports", "지그 지지 L/R [mm]", (
        _f("supports.thickness_mm", "두께"), _f("supports.width_mm", "폭 a"),
        _f("supports.length_mm", "길이 b"), _f("supports.span_mm", "간격(중심)"),
        _f("supports.offset_a_mm", "오프셋 a"), _f("supports.offset_b_mm", "오프셋 b"),
        _f("supports.e_mpa", "E [MPa]", 0), _f("supports.nu", "ν"), _f("supports.rho", "ρ [g/cm³]"))),
    ("plate", "받침판 [mm]", (
        _f("plate.thickness_mm", "두께"), _f("plate.size_a_mm", "크기 a"),
        _f("plate.size_b_mm", "크기 b"), _f("plate.offset_a_mm", "오프셋 a"),
        _f("plate.offset_b_mm", "오프셋 b"), _f("plate.groove_width_mm", "홈 폭 a"),
        _f("plate.groove_offset_mm", "음각 오프셋", step=0.01),
        _f("plate.e_mpa", "E [MPa]", 0), _f("plate.nu", "ν"), _f("plate.rho", "ρ [g/cm³]"))),
    ("pcb", "PCB [mm]", (
        _f("pcb.thickness_mm", "두께"), _f("pcb.size_a_mm", "크기 a"), _f("pcb.size_b_mm", "크기 b"),
        _f("pcb.offset_a_mm", "오프셋 a"), _f("pcb.offset_b_mm", "오프셋 b"),
        _f("pcb.e_mpa", "E [MPa]", 0), _f("pcb.nu", "ν"), _f("pcb.rho", "ρ [g/cm³]"))),
    ("placement", "패키지 위치 [mm]", (
        _f("placement.offset_a_mm", "오프셋 a"), _f("placement.offset_b_mm", "오프셋 b"))),
    ("tip", "충격체 팁 [mm]", (
        _f("tip.diameter_mm", "지름"), _f("tip.length_mm", "길이"),
        _f("tip.pin_diameter_mm", "돌출 지름"), _f("tip.pin_length_mm", "돌출 길이"),
        _f("tip.cap_radius_mm", "곡률 R (0=평팁)"), _f("tip.initial_gap_mm", "초기 간격", 4),
        _f("tip.offset_a_mm", "오프셋 a"), _f("tip.offset_b_mm", "오프셋 b"))),
    ("mesh", "메쉬 크기 [mm]", (
        _f("mesh.fixture_size_mm", "지그"), _f("mesh.pcb_size_mm", "PCB"), _f("mesh.pkg_size_mm", "패키지"),
        _f("mesh.pkg_max_size_n_mm", "패키지 n 최대"), _f("mesh.min_elements_per_layer", "패키지 층당 최소", 0, True),
        Field("mesh.max_aspect_ratio", "종횡비 한도", *PKG_MESH_LIMITS["max_aspect_ratio"], 1),   # 도구는 읽기만 하는 검사 기준
        _f("mesh.tip_axial_size_mm", "팁 축 방향"),
        _f("mesh.tip_quadrant_divisions", "팁 사분면 분할", 0, True),
        _f("mesh.tip_radial_divisions", "팁 반경 분할", 0, True),
        _f("mesh.tip_cap_size_mm", "팁 곡면 요소 (0=끔)"), _f("mesh.tip_cap_angle_deg", "팁 곡면 각도 [°] (0=끔)", 2),
        _f("mesh.tip_front_size_mm", "팁 앞면 첫 층 (0=끔)"))),
)
# 지그↔시편 마찰(단계 18 D2, `ContactOptions`): 패널 '지그↔시편 마찰' 묶음(FrictionBox)이 채운다. 동적 μd는 None = μs
FRICTION_FIELDS: tuple[Field, ...] = (
    _f("contacts.friction", "정적 μs"), _f("contacts.friction_dynamic", "동적 μd"),
    _f("contacts.friction_decay", "감쇠 DC", 6))
FRICTION_KEYS = tuple(f.key for f in FRICTION_FIELDS)
FIELDS: dict[str, Field] = {f.key: f for _, _, fs in GROUPS for f in fs}
FIELDS.update({f.key: f for f in FRICTION_FIELDS})
_GROUP_TITLES: dict[str, str] = {gk: title.split(" [")[0] for gk, title, _ in GROUPS}


def field_label(key: str) -> str:
    """입력 칸 키 → '그룹 칸' 표시 이름(예: 'PCB 오프셋 a')."""
    f = FIELDS.get(key)
    return f"{_GROUP_TITLES.get(key.partition('.')[0], '')} {f.label}".strip() if f else key


CHOICE_KEYS = ("load_type", "side", "direct_contact", "placement.rotation_deg", "tip.material", "plate.pocket")

_FALLBACK_ELASTIC = ElasticSpec(7.0e4, 0.33, 2.7e-9)


def _support(c: ChitSpec) -> SupportSpec:
    return c.supports or SupportSpec(5.0, 10.0, 60.0, 40.0, _FALLBACK_ELASTIC)


def _plate(c: ChitSpec) -> PlateSpec:
    return c.plate or PlateSpec(5.0, c.pcb.size_a_mm, c.pcb.size_b_mm, _FALLBACK_ELASTIC)


def to_values(draft: RigRecipeDraft) -> dict[str, Any]:
    """초안 → 폼 값(평평한 dict, 표시 단위)."""
    c = draft.chit
    s, p = _support(c), _plate(c)
    v: dict[str, Any] = {"load_type": c.load_type, "side": c.side, "direct_contact": c.direct_contact,
                         "placement.rotation_deg": int(c.placement.rotation_deg),
                         "tip.material": c.tip.material.material, "plate.pocket": bool(p.pocket)}
    for k in ("thickness_mm", "width_mm", "length_mm", "span_mm", "offset_a_mm", "offset_b_mm"):
        v[f"supports.{k}"] = float(getattr(s, k))
    for k in ("thickness_mm", "size_a_mm", "size_b_mm", "offset_a_mm", "offset_b_mm", "groove_width_mm",
              "groove_offset_mm"):
        v[f"plate.{k}"] = float(getattr(p, k))
    for k in ("thickness_mm", "size_a_mm", "size_b_mm", "offset_a_mm", "offset_b_mm"):
        v[f"pcb.{k}"] = float(getattr(c.pcb, k))
    for group, m in (("supports", s.material), ("plate", p.material), ("pcb", c.pcb.material)):
        v |= {f"{group}.e_mpa": float(m.e_mpa), f"{group}.nu": float(m.nu), f"{group}.rho": float(m.rho) * RHO_SCALE}
    v["placement.offset_a_mm"] = float(c.placement.offset_a_mm)
    v["placement.offset_b_mm"] = float(c.placement.offset_b_mm)
    for k in ("diameter_mm", "length_mm", "pin_diameter_mm", "pin_length_mm", "initial_gap_mm", "offset_a_mm", "offset_b_mm"):
        v[f"tip.{k}"] = float(getattr(c.tip, k))
    v["tip.cap_radius_mm"] = float(c.tip.cap_radius_mm or 0.0)
    m = c.mesh
    for k in ("fixture_size_mm", "pcb_size_mm", "pkg_size_mm", "pkg_max_size_n_mm", "tip_axial_size_mm",
              "tip_cap_size_mm", "tip_cap_angle_deg", "tip_front_size_mm", "max_aspect_ratio"):
        v[f"mesh.{k}"] = float(getattr(m, k))
    v["mesh.min_elements_per_layer"] = int(m.min_elements_per_layer)
    v["mesh.tip_quadrant_divisions"] = int(m.tip_quadrant_divisions)
    v["mesh.tip_radial_divisions"] = int(m.tip_radial_divisions)
    co = c.contacts
    v["contacts.friction"] = float(co.friction)
    v["contacts.friction_dynamic"] = None if co.friction_dynamic is None else float(co.friction_dynamic)
    v["contacts.friction_decay"] = float(co.friction_decay)
    return v


def pkg_mesh_text(values: Mapping[str, Any], packages: Sequence[Any]) -> tuple[str, bool]:
    """폼 값 → (대상 PKG의 요소 수 어림·경고 글, 경고가 있는가). 굽힘강성 경고는 굽힘 하중일 때만."""
    size, n, least = (values[f"mesh.{k}"] for k in ("pkg_size_mm", "pkg_max_size_n_mm", "min_elements_per_layer"))
    first = ChitMeshSpec()
    return mesh_note(packages, (size, size, n, least),
                     (first.pkg_size_mm, first.pkg_size_mm, first.pkg_max_size_n_mm, first.min_elements_per_layer),
                     float(values["mesh.max_aspect_ratio"]), bending=values.get("load_type") == "bending")


def _close(a: Any, b: Any, decimals: int) -> bool:
    try:
        return abs(float(a) - float(b)) <= 0.5 * 10.0 ** (-decimals) + 1e-12 * max(1.0, abs(float(b)))
    except (TypeError, ValueError):
        return False


def _pick(values: Mapping[str, Any], old: Mapping[str, Any], key: str, orig: Any) -> Any:
    """폼 값이 표시 정밀도 안에서 원래 값과 같으면 원래 값(정확한 float)을 쓴다."""
    if key not in values:
        return orig
    f = FIELDS.get(key)
    new = values[key]
    if f is None:
        return new
    if _close(new, old[key], f.decimals):
        return orig
    return int(round(float(new))) if f.integer else float(new)


def apply_values(draft: RigRecipeDraft, values: Mapping[str, Any]) -> RigRecipeDraft:
    """폼 값 → 새 초안. 바꾸지 않은 칸은 원래 값을 그대로 둔다(해시 보존)."""
    c = draft.chit
    old = to_values(draft)
    s, p = _support(c), _plate(c)

    def pk(obj: Any, group: str, names: Sequence[str]) -> dict[str, Any]:
        return {n: _pick(values, old, f"{group}.{n}", getattr(obj, n)) for n in names}

    def elastic(m: ElasticSpec, group: str) -> ElasticSpec:
        rho = _pick(values, old, f"{group}.rho", m.rho * RHO_SCALE)
        return ElasticSpec(_pick(values, old, f"{group}.e_mpa", m.e_mpa), _pick(values, old, f"{group}.nu", m.nu),
                           m.rho if rho == m.rho * RHO_SCALE else float(rho) / RHO_SCALE)

    supports = replace(s, material=elastic(s.material, "supports"),
                       **pk(s, "supports", ("thickness_mm", "width_mm", "length_mm", "span_mm", "offset_a_mm",
                                            "offset_b_mm")))
    plate = replace(p, material=elastic(p.material, "plate"), pocket=bool(values.get("plate.pocket", p.pocket)),
                    **pk(p, "plate", ("thickness_mm", "size_a_mm", "size_b_mm", "offset_a_mm", "offset_b_mm",
                                      "groove_width_mm", "groove_offset_mm")))
    pcb = replace(c.pcb, material=elastic(c.pcb.material, "pcb"),
                  **pk(c.pcb, "pcb", ("thickness_mm", "size_a_mm", "size_b_mm", "offset_a_mm", "offset_b_mm")))
    rot = int(values.get("placement.rotation_deg", c.placement.rotation_deg))
    placement = replace(c.placement, rotation_deg=90 if rot == 90 else 0,  # type: ignore[arg-type]
                        **pk(c.placement, "placement", ("offset_a_mm", "offset_b_mm")))
    cap = _pick(values, old, "tip.cap_radius_mm", c.tip.cap_radius_mm or 0.0)
    tmat = str(values.get("tip.material", c.tip.material.material))
    tip = replace(c.tip, cap_radius_mm=(c.tip.cap_radius_mm if cap == (c.tip.cap_radius_mm or 0.0)
                                        else (float(cap) if float(cap) > 0 else None)),
                  material=c.tip.material if tmat == c.tip.material.material else ImpactorSpec(tmat),  # type: ignore[arg-type]
                  **pk(c.tip, "tip", ("diameter_mm", "length_mm", "pin_diameter_mm", "pin_length_mm", "initial_gap_mm",
                                      "offset_a_mm", "offset_b_mm")))
    mesh = replace(c.mesh, **pk(c.mesh, "mesh", ("fixture_size_mm", "pcb_size_mm", "pkg_size_mm",
                                                "pkg_max_size_n_mm", "tip_axial_size_mm",
                                                "tip_quadrant_divisions", "tip_radial_divisions",
                                                "tip_cap_size_mm", "tip_cap_angle_deg", "tip_front_size_mm",
                                                "min_elements_per_layer", "max_aspect_ratio")))
    co = c.contacts
    fd = co.friction_dynamic
    if "contacts.friction_dynamic" in values:       # None = μs(비움)
        new_fd = values["contacts.friction_dynamic"]
        fd = (None if new_fd is None else
              fd if fd is not None and _close(new_fd, old["contacts.friction_dynamic"], 3) else float(new_fd))
    fs = _pick(values, old, "contacts.friction", co.friction)
    _fs, fd, _dc = normalize_friction(fs, fd, co.friction_decay)            # μd = μs → 비움(저장 경로와 같은 규칙)
    contacts = replace(co, friction=fs, friction_dynamic=fd,
                       friction_decay=_pick(values, old, "contacts.friction_decay", co.friction_decay))
    chit = replace(c, load_type=str(values.get("load_type", c.load_type)),  # type: ignore[arg-type]
                   side=str(values.get("side", c.side)),  # type: ignore[arg-type]
                   direct_contact=str(values.get("direct_contact", c.direct_contact)),  # type: ignore[arg-type]
                   supports=supports if (c.supports is not None or supports != _support(c)) else None,
                   plate=plate if (c.plate is not None or plate != _plate(c)) else None,
                   pcb=pcb, placement=placement, tip=tip, mesh=mesh,
                   contacts=co if contacts == co else contacts)
    return replace(draft, chit=chit)


def _same_value(key: str, a: Any, b: Any) -> bool:
    f = FIELDS.get(key)
    return a == b or (f is not None and _close(a, b, f.decimals))       # a == b: None(동적 μd 비움)도 같은 값


def same_values(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """폼 값 두 벌이 표시 정밀도 안에서 같은가(미확정 변경 표시용)."""
    return set(a) == set(b) and all(_same_value(k, a[k], b[k]) for k in a)


def edited_values(values: Mapping[str, Any], shown: Mapping[str, Any]) -> dict[str, Any]:
    """폼을 채운 직후에 보이던 값(`shown`)과 달라진 칸만. 저장된 값이 칸 범위 밖이거나 목록에 없어 화면에 다르게 보인 칸은
    사람이 고친 것이 아니므로 빠진다."""
    return {k: v for k, v in values.items() if k not in shown or not _same_value(k, v, shown[k])}


def _pin_problems(values: Mapping[str, Any]) -> list[tuple[str, str]]:
    """돌출 핀 치수 문제(서비스와 같은 규칙): (칸, 까닭)."""
    d, length, pd, pl = (float(values.get(k) or 0.0) for k in ("tip.diameter_mm", "tip.length_mm", *PIN_KEYS))
    tip = TipSpec(d, length, float(values.get("tip.cap_radius_mm") or 0.0) or None, ImpactorSpec("rigid"),
                  pin_diameter_mm=pd, pin_length_mm=pl)
    return [(f"tip.{f}", msg) for f, msg in pin_faults(tip)]


def check_values(values: Mapping[str, Any]) -> list[tuple[str, str]]:
    """즉시 검사(입력 중 표시용): 치수 양수, 지지 간격 > 폭, 팁 분할. 최종 판정은 서비스."""
    out: list[tuple[str, str]] = []
    load = values.get("load_type")
    need = ["tip.diameter_mm", "tip.length_mm", "mesh.pkg_size_mm", "mesh.pkg_max_size_n_mm", "mesh.tip_axial_size_mm"]
    if load != "direct":                # 직접 부착은 지그·PCB 칸을 쓰지 않는다
        need += ["pcb.thickness_mm", "pcb.size_a_mm", "pcb.size_b_mm", "pcb.e_mpa", "pcb.rho", "mesh.fixture_size_mm",
                 "mesh.pcb_size_mm"]
    if load == "bending":
        need += ["supports.thickness_mm", "supports.width_mm", "supports.length_mm", "supports.span_mm",
                 "supports.e_mpa", "supports.rho"]
    elif load != "direct":
        need += ["plate.thickness_mm", "plate.size_a_mm", "plate.size_b_mm", "plate.e_mpa", "plate.rho"]
    for k in need:
        v = values.get(k)
        if v is None or not math.isfinite(float(v)) or float(v) <= 0:
            out.append((k, f"{field_label(k)}은(는) 0보다 커야 합니다"))
    if load == "bending":
        if float(values.get("supports.span_mm", 0)) <= float(values.get("supports.width_mm", 0)):
            out.append(("supports.span_mm", "지지 간격은 지지 폭보다 커야 합니다(두 지지가 겹침)"))
    out += _pin_problems(values)
    if float(values.get("tip.initial_gap_mm", 0)) <= 0:
        out.append(("tip.initial_gap_mm", "초기 간격은 0보다 커야 합니다"))
    for k in ("mesh.tip_quadrant_divisions", "mesh.tip_radial_divisions"):
        if int(values.get(k, 0)) < 1:
            out.append((k, f"{FIELDS[k].label}은(는) 1 이상"))
    if int(values.get("mesh.tip_quadrant_divisions", 2)) < 2:
        out.append(("mesh.tip_quadrant_divisions", "팁 사분면 분할은 2 이상"))
    return out


# ---------------------------------------------------------------- 시험기 표

def bbox_text(part: Any) -> str:
    bb = part.bbox
    if bb is None:
        return "-"
    d = [hi - lo for lo, hi in zip(bb.lo, bb.hi)]
    return " × ".join(f"{x:.4g}" for x in d)


def part_rows(model: Any, config: Any) -> list[tuple[int, str, int, int, str, str, str]]:
    """(PID, 이름, 요소 수, 절점 수, bbox 치수, bbox 출처, 역할)."""
    roles = dict(config.roles)
    return [(p.pid, p.name.strip(), int(p.n_elements), int(p.n_nodes), bbox_text(p),
             SOURCE_LABELS.get(p.bbox_source, p.bbox_source), str(roles.get(p.pid, "fixed")))
            for p in sorted(model.parts, key=lambda q: q.pid)]


BASE_FIX_LABELS: Mapping[str, str] = {"all": "모든 자유도 고정", "slide": "충격 방향 병진만 자유, 나머지 고정"}


def base_fix_text(model: Any, config: Any) -> str:
    """시험기 밑면 구속 한 줄: 그대로 쓰는 파트마다 이름과 고정 방식."""
    names = {p.pid: p.name.strip() for p in model.parts}
    roles = dict(config.roles)
    rows = [f"{names[pid]} 밑면: {BASE_FIX_LABELS[fix]}" for pid, fix in config.interface.base_fix
            if roles.get(pid) == "fixed"]
    return "\n".join(rows) or ("프로그램이 넣는 구속 없음(그대로 쓰는 파트에 SUPPORT·STAGE가 없거나, 시험기 파일에 "
                               "*BOUNDARY_SPC가 이미 있음)")


def recipe_label(recipe_id: str, recipe_hash: str | None) -> str:
    return f"{recipe_id}@{recipe_hash[:8]}" if recipe_hash else recipe_id


def safe_rig_id(stem: str) -> str:
    """파일 이름 → rig ID 후보(소문자·숫자·_-, 64자)."""
    out = "".join(ch if (ch.isascii() and (ch.isalnum() or ch in "_-")) else "_" for ch in stem.lower())
    out = out.strip("_-") or "rig"
    if not out[0].isalnum():
        out = "r" + out
    return out[:64]


# ---------------------------------------------------------------- 3D 면 배열

_BOX_CORNERS = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)])
_BOX_FACES = np.array([(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)])


def scene_arrays(scene: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """RigScene → (nodes (K,3), quads (F,4) 행 인덱스, 면별 PID). bbox 상자(`boxes`)는 상자 6면으로 바꾼다."""
    nodes = [np.asarray(scene.nodes, dtype=float).reshape(-1, 3)]
    quads = [np.asarray(scene.quads, dtype=np.int64).reshape(-1, 4)]
    pids = [np.asarray(scene.face_part_ids, dtype=np.int64).reshape(-1)]
    base = len(nodes[0])
    for pid, _name, bb in scene.boxes:
        lo, hi = np.asarray(bb.lo, dtype=float), np.asarray(bb.hi, dtype=float)
        nodes.append(lo + _BOX_CORNERS * (hi - lo))
        quads.append(_BOX_FACES + base)
        pids.append(np.full(6, int(pid), dtype=np.int64))
        base += 8
    return np.concatenate(nodes), np.concatenate(quads), np.concatenate(pids)


def mesh_arrays(mesh: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray, tuple[tuple[int, str, str, str | None], ...]]:
    """MeshResult → 뷰어 입력(nodes, elements 행 인덱스 (M,8), 요소별 part id, (pid, 이름, 역할, 재료))."""
    ids = np.asarray(mesh.node_ids)
    order = np.argsort(ids, kind="stable")
    idx = order[np.searchsorted(ids, np.asarray(mesh.elements), sorter=order)]
    parts = tuple((p.part_id, p.name, p.role, p.material) for p in mesh.parts)
    epids = np.asarray(mesh.element_part_ids)
    nodes, els = split_part_nodes(np.asarray(mesh.nodes, dtype=float), idx, epids)   # 층마다 외곽면이 보이게
    return nodes, els, epids, parts


def split_part_nodes(nodes: np.ndarray, elements: np.ndarray, element_part_ids: np.ndarray
                     ) -> tuple[np.ndarray, np.ndarray]:
    """파트 경계에서 공유된 절점(접합 패키지 층)을 파트마다 복제한다(표시 전용: 분해 보기·파트별 외곽면)."""
    els = np.asarray(elements, dtype=np.int64).reshape(-1, 8)
    if not len(els):
        return np.asarray(nodes, dtype=float).reshape(-1, 3), els
    _, prank = np.unique(np.asarray(element_part_ids).reshape(-1), return_inverse=True)
    key = els.reshape(-1) * (int(prank.max()) + 1) + np.repeat(prank.reshape(-1), 8)
    uniq, inv = np.unique(key, return_inverse=True)
    src = uniq // (int(prank.max()) + 1)
    return np.asarray(nodes, dtype=float).reshape(-1, 3)[src], inv.reshape(-1, 8).astype(np.int64)


def explode_offsets(nodes: np.ndarray, elements: np.ndarray, element_part_ids: np.ndarray,
                    impact_dir: Sequence[float], gap: float | None = None, spread: float = 2.0) -> np.ndarray:
    """분해 보기용 절점 이동량 (N,3): 파트를 n(= −충격 방향) 중심 순서로 정렬해 k·gap씩 n 방향으로 띄우고,
    면내 중심에서 벗어난 파트(지지 L/R)는 그 거리 × spread만큼 바깥으로 민다(가운데 패키지가 가려지지 않게).

    입력은 `split_part_nodes`로 파트마다 절점을 나눈 배열이어야 한다(절점마다 파트 하나). 표시 전용.
    """
    nodes = np.asarray(nodes, dtype=float).reshape(-1, 3)
    els = np.asarray(elements, dtype=np.int64).reshape(-1, 8)
    epid = np.asarray(element_part_ids).reshape(-1)
    e_n = -np.asarray(impact_dir, dtype=float)
    e_n = e_n / (np.linalg.norm(e_n) or 1.0)
    out = np.zeros_like(nodes)
    if not len(els):
        return out
    node_part = np.full(len(nodes), -1, dtype=np.int64)
    node_part[els.reshape(-1)] = np.repeat(epid, 8)
    n = nodes @ e_n
    if gap is None:
        gap = 0.3 * float(np.ptp(nodes[node_part >= 0], axis=0).max())
    pids = [int(p) for p in np.unique(epid)]
    centers = {p: round(float(n[node_part == p].mean()), 6) for p in pids}
    ranks = {c: k for k, c in enumerate(sorted(set(centers.values())))}   # 같은 높이(지지 L/R)는 같은 단
    used = nodes[node_part >= 0]
    mid = (used.max(axis=0) + used.min(axis=0)) / 2
    for p in pids:
        sel = node_part == p
        c = nodes[sel].mean(axis=0) - mid
        lateral = c - (c @ e_n) * e_n           # 중심에서 벗어난 파트(지지 L/R)는 면내 바깥으로 한 번 더
        out[sel] = ranks[centers[p]] * gap * e_n + lateral * spread
    return out


def rear_view(axis: str) -> tuple[float, float]:
    """장착면 쪽(충격 반대편 뒤)에서 보는 (yaw, pitch): 후면 패키지·구면 캡이 보인다."""
    return {"-x": (50.0, 22.0), "+x": (-50.0, 22.0), "-y": (40.0, 22.0), "+y": (-140.0, 22.0),
            "-z": (-35.0, -25.0), "+z": (-35.0, 25.0)}.get(axis, (50.0, 22.0))


_AXIS_VIEWS ={"-x": (-35.0, 20.0), "+x": (35.0, 20.0), "-y": (125.0, 20.0), "+y": (-55.0, 20.0),
               "-z": (-35.0, 25.0), "+z": (-35.0, -25.0)}
_AXIS_DIR = {"-x": (-1.0, 0.0, 0.0), "+x": (1.0, 0.0, 0.0), "-y": (0.0, -1.0, 0.0), "+y": (0.0, 1.0, 0.0),
             "-z": (0.0, 0.0, -1.0), "+z": (0.0, 0.0, 1.0)}


def default_view(axis: str) -> tuple[float, float]:
    """충격 축이 화면에서 가로로 보이고 팁 쪽이 앞에 오는 (yaw, pitch)."""
    return _AXIS_VIEWS.get(axis, (-35.0, 20.0))


def impact_direction(axis: str) -> tuple[float, float, float]:
    return _AXIS_DIR.get(axis, (-1.0, 0.0, 0.0))


def check_summary(quality: Any) -> str:
    return quality_text(quality.n_nodes, quality.n_elements, quality.min_scaled_jacobian, quality.max_aspect_ratio)


__all__ = ["field_label", "FRICTION_FIELDS", "FRICTION_KEYS", "TIP_DENSITY", "TIP_SHAPES", "PIN_KEYS", "PIN_LABELS", "tip_shape",
           "shape_values", "tip_volume_mm3", "tip_volume_of", "tip_mass_g", "GROUPS", "FIELDS", "CHOICE_KEYS", "ROLE_LABELS", "LOAD_LABELS", "SIDE_LABELS",
           "DIRECT_SIDE_LABELS", "side_label", "TIP_MATERIALS",
           "CHECK_LABELS", "to_values", "apply_values", "same_values", "check_values", "part_rows", "bbox_text",
           "recipe_label", "safe_rig_id", "scene_arrays", "mesh_arrays", "default_view", "impact_direction",
           "check_summary", "explode_offsets", "rear_view", "RIG_LINK_KIND"]


# ---------------------------------------------------------------- 소형충격 타점 조건
_MOVING_GROUPS = ("supports", "plate", "pcb", "placement")   # 지그(받침·누름판)·PCB·패키지가 함께 움직인다


def impact_point(values: Mapping[str, Any]) -> tuple[float, float]:
    """타점 = 패키지 중심에서 팁 축까지 (a, b) [mm] = 팁 오프셋."""
    return float(values.get("tip.offset_a_mm", 0.0)), float(values.get("tip.offset_b_mm", 0.0))


def move_impact_point(values: Mapping[str, Any], a: float, b: float) -> dict[str, Any]:
    """시험기·팁은 고정하고 지그·PCB·패키지를 a·b(충격 축에 수직인 평면)로 옮겨 타점을 (a, b)로 맞춘다.

    팁 절대 위치 = 패키지 배치 + 팁 오프셋이 그대로 남도록, 움직이는 파트 오프셋에서 Δ를 빼고 팁 오프셋을 (a, b)로 둔다."""
    da = float(a) - float(values.get("tip.offset_a_mm", 0.0))
    db = float(b) - float(values.get("tip.offset_b_mm", 0.0))
    out = dict(values)
    for g in _MOVING_GROUPS:
        for k, d in (("offset_a_mm", da), ("offset_b_mm", db)):
            key = f"{g}.{k}"
            if key in out:
                out[key] = round(float(out[key]) - d, 6)
    out["tip.offset_a_mm"] = round(float(a), 6)
    out["tip.offset_b_mm"] = round(float(b), 6)
    return out


def tip_absolute(values: Mapping[str, Any]) -> tuple[float, float]:
    """장착 중심 기준 팁 축 위치(시험기에 고정)."""
    return (float(values.get("placement.offset_a_mm", 0.0)) + float(values.get("tip.offset_a_mm", 0.0)),
            float(values.get("placement.offset_b_mm", 0.0)) + float(values.get("tip.offset_b_mm", 0.0)))
