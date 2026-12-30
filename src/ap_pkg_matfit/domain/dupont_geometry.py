"""테이프 고속 시험(듀폰 지그)의 시험 조건 검사, 시편 + 조건 검사, 조립 형상(계약 stage28-tape-impact §2·§5). 순수 계산, IO 없음.

위치의 기준은 조립 순서를 따른다: 받침 = 스테이지 중심, 지그 판 = 받침 중심, 구멍·시편 = 지그 판 중심, 팁 = 시편 중심.
시편만 보는 검사는 `tape_frame.validate_frame`, 실행 직전 하중 경고는 `dupont_plan.load_issues`가 한다.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from .chit_geometry import _mount_part, assembly_origin, canonical_bbox
from .chit_mesh import MAX_ELEMENTS
from .chit_spec import ElasticSpec, SupportSpec, TipPart
from .dupont_mesh import element_estimate
from .dupont_spec import Box, DupontAssembly, DupontSpec
from .dupont_tip import tip_faults
from .errors import ErrorCode, Issue, MatfitError
from .friction import friction_issues
from .opening import OFFSET_RANGE_MM, OPENING_SIZES, SIZE_RANGE_MM, Opening, circle_gap, edge_gap, opening_issues
from .rig import RigConfig, RigPart
from .specimens import ImpactorSpec
from .tape_frame import TapeFrame, validate_frame
from .tests import IMPACTOR_PRESETS

MIN_PLATE_RIM_MM = 4.0          # 구멍 가장자리에서 지그 판 바깥까지(이보다 좁으면 둘레 요소가 지나치게 가늘다)
MIN_SEAT_MM = 1.0               # 지그 판이 받침 하나와 겹치는 폭
MIN_TAPE_GAP_MM = 0.5           # 구멍 가장자리에서 테이프 안쪽 변까지
NARROW_TAPE_GAP_MM = 1.0        # 원형 구멍: 이보다 좁으면 둘레 요소가 길어진다고 알린다
NARROW_TIP_GAP_MM = 0.5         # 팁과 구멍 가장자리 사이가 이보다 좁으면 알린다
TIP_GAP_RANGE_MM = (0.0, 1.0)   # 팁이 이 틈을 지나는 동안에는 하중이 없다: 1 m/s면 1 mm에 1 ms(처음 종료 시간 전부)
PANEL_TRAVEL_MM = 3.0           # 끝날 때까지 팁이 창판을 미는 길이 어림: 3 m/s × 처음 종료 시간 1 ms
MESH_SIZE_RANGE_MM = (0.05, 50.0)
CAP_ANGLE_RANGE_DEG = (0.5, 45.0)
MESH_COUNT_RANGE = (2, 16)
MIN_TAPE_ELEMENTS = 4           # 테이프 폭 방향 요소 수가 이보다 적으면 알린다
_TOL = 1e-9

_SUPPORT_SIZES = (("thickness_mm", "받침 높이"), ("width_mm", "받침 폭"), ("length_mm", "받침 길이"),
                  ("span_mm", "받침 중심 간격"))
_PLATE_SIZES = (("size_a_mm", "지그 판 가로"), ("size_b_mm", "지그 판 세로"), ("thickness_mm", "지그 판 두께"))
_TIP_SIZES = (("diameter_mm", "팁 지름"), ("length_mm", "팁 길이"))
_MESH_SIZES = (("metal_size_mm", "지그 판·창판 요소 크기"), ("support_size_mm", "받침 요소 크기"),
               ("tip_axial_size_mm", "팁 축 방향 요소 크기"))
_MESH_COUNTS = (("plate_layers", "지그 판 두께 방향 요소 수"), ("panel_layers", "창판 두께 방향 요소 수"),
                ("tape_width_elements", "테이프 폭 요소 수"))
_ESTIMATE_LABELS = {"metal_size_mm": "지그 판·창판", "tape_width_elements": "테이프", "support_size_mm": "받침",
                    "tip_axial_size_mm": "팁"}


def _number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


class _Found:
    """경로 `spec.<칸>`의 오류·경고 목록."""

    def __init__(self) -> None:
        self.items: list[Issue] = []

    def bad(self, path: str, msg: str) -> None:
        self.items.append(Issue(ErrorCode.INVALID_INPUT, f"spec.{path}", msg))

    def warn(self, path: str, msg: str) -> None:
        self.items.append(Issue(ErrorCode.INVALID_INPUT, f"spec.{path}", msg, "warning"))

    def within(self, path: str, label: str, v: object, limits: tuple[float, float], unit: str = " mm") -> None:
        lo, hi = limits
        if not (_number(v) and lo <= v <= hi):  # type: ignore[operator]
            now = f"{v:.6g}" if _number(v) else repr(v)
            self.bad(path, f"{label} 값이 {now}{unit}입니다 — {lo:g} ~ {hi:g}{unit} 사이로 넣으세요")

    def fields(self, obj: object, base: str, fields: Sequence[tuple[str, str]], limits: tuple[float, float]) -> None:
        for name, label in fields:
            self.within(f"{base}.{name}", label, getattr(obj, name), limits)

    def offsets(self, obj: object, base: str, label: str) -> None:
        self.fields(obj, base, (("offset_a_mm", f"{label} 위치 a"), ("offset_b_mm", f"{label} 위치 b")), OFFSET_RANGE_MM)

    def positive(self, path: str, label: str, v: object) -> None:
        if not (_number(v) and v > 0):  # type: ignore[operator]
            self.bad(path, f"{label} 값은 0보다 큰 수로 넣으세요(넣은 값 {v!r})")

    def poisson(self, path: str, label: str, v: object) -> None:
        if not (_number(v) and 0 <= v < 0.5):  # type: ignore[operator]
            self.bad(path, f"{label} 푸아송비는 0 이상 0.5 미만으로 넣으세요(넣은 값 {v!r})")

    def elastic(self, m: ElasticSpec, base: str, label: str) -> None:
        self.positive(f"{base}.e_mpa", f"{label} 탄성계수", m.e_mpa)
        self.poisson(f"{base}.nu", label, m.nu)
        self.positive(f"{base}.rho", f"{label} 밀도", m.rho)


# ---------------------------------------------------------------- 시험 조건

def _value_issues(spec: DupontSpec, support_sizes: Sequence[tuple[str, str]] = _SUPPORT_SIZES) -> list[Issue]:
    """칸 하나씩의 범위. 받침·팁·마찰의 규칙은 소형충격과 같다. `support_sizes` = 받침 치수의 칸과 부르는 이름."""
    out = _Found()
    s, p, t, m = spec.supports, spec.jig_plate, spec.tip, spec.mesh
    out.fields(s, "supports", support_sizes, SIZE_RANGE_MM)
    out.offsets(s, "supports", "받침")
    out.elastic(s.material, "supports.material", "받침 재질의")
    out.fields(p, "jig_plate", _PLATE_SIZES, SIZE_RANGE_MM)
    out.offsets(p, "jig_plate", "지그 판")
    out.elastic(p.material, "jig_plate.material", "지그 판 재질의")
    out.items += opening_issues(p.opening, "spec.jig_plate.opening")
    for axis in ("a", "b"):
        name = f"specimen_offset_{axis}_mm"
        out.within(name, f"시편을 붙이는 위치 {axis}", getattr(spec, name), OFFSET_RANGE_MM)
    out.fields(t, "tip", _TIP_SIZES, SIZE_RANGE_MM)
    out.offsets(t, "tip", "팁")
    out.within("tip.initial_gap_mm", "팁의 처음 틈", t.initial_gap_mm, TIP_GAP_RANGE_MM)
    if t.cap_radius_mm is not None:
        if _number(t.cap_radius_mm) and t.cap_radius_mm <= 0:       # 화면의 0은 비움으로 저장한다: 도구로 넣은 값만 여기 온다
            out.bad("tip.cap_radius_mm", f"팁 끝 R 값은 0보다 큰 수로 넣으세요(넣은 값 {t.cap_radius_mm!r}). 평평한 팁이면 값을 비우세요")
        else:
            out.positive("tip.cap_radius_mm", "팁 끝 R", t.cap_radius_mm)
        if _number(t.cap_radius_mm) and _number(t.diameter_mm) and 0 < t.cap_radius_mm < t.diameter_mm / 2.0:
            out.bad("tip.cap_radius_mm", f"팁 끝 R {t.cap_radius_mm:.6g} mm가 팁 반지름 {t.diameter_mm / 2.0:.6g} mm보다 "
                                         "작습니다 — R을 키우거나 0(평평)으로 하세요")
    if t.pin_diameter_mm or t.pin_length_mm:
        out.bad("tip.pin_diameter_mm", "테이프 시험의 팁은 원통형만 씁니다 — 돌출 핀 지름과 길이를 0으로 하세요")
    _tip_material(out, t.material)
    c = spec.contacts
    out.items += friction_issues(c.friction, c.friction_dynamic, c.friction_decay, "spec.contacts.friction")
    if c.board not in ("tied", "automatic"):
        out.bad("contacts.board", f"지그 판과 받침은 tied(붙임)와 automatic(얹기) 중에서 고르세요(넣은 값 {c.board!r})")

    out.fields(m, "mesh", _MESH_SIZES, MESH_SIZE_RANGE_MM)
    lo, hi = MESH_COUNT_RANGE
    for name, label in _MESH_COUNTS:
        v = getattr(m, name)
        if not (isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi):
            out.bad(f"mesh.{name}", f"{label} 값은 {lo} ~ {hi} 사이의 정수로 넣으세요(넣은 값 {v!r})")
    q, n = m.tip_quadrant_divisions, m.tip_radial_divisions
    if not (isinstance(q, int) and not isinstance(q, bool) and q >= 2 and q % 2 == 0):
        out.bad("mesh.tip_quadrant_divisions", f"팁 둘레 1/4의 요소 수는 2 이상의 짝수로 넣으세요(넣은 값 {q!r})")
    if not (isinstance(n, int) and not isinstance(n, bool) and n >= 1):
        out.bad("mesh.tip_radial_divisions", f"팁 반지름 방향 요소 수는 1 이상의 정수로 넣으세요(넣은 값 {n!r})")
    for name, label, (lo, hi), unit in (("tip_cap_size_mm", "팁 끝 요소 크기", MESH_SIZE_RANGE_MM, " mm"),
                                        ("tip_cap_angle_deg", "팁 끝 요소 각도", CAP_ANGLE_RANGE_DEG, "°"),
                                        ("tip_front_size_mm", "팁 앞면 첫 층 두께", MESH_SIZE_RANGE_MM, " mm")):
        v = getattr(m, name)
        if not (_number(v) and (v == 0 or lo <= v <= hi)):
            out.bad(f"mesh.{name}", f"{label} 값은 {lo:g} ~ {hi:g}{unit} 사이로 넣으세요. 쓰지 않으려면 0을 넣으세요(넣은 값 {v!r})")
    if not (_number(m.tip_core_fraction) and 0 < m.tip_core_fraction < 1):
        out.bad("mesh.tip_core_fraction", f"팁 가운데 사각 영역의 비율은 0과 1 사이로 넣으세요(넣은 값 {m.tip_core_fraction!r})")
    out.positive("mesh.max_aspect_ratio", "종횡비 한도", m.max_aspect_ratio)
    if not (_number(m.min_scaled_jacobian) and -1 <= m.min_scaled_jacobian < 1):
        out.bad("mesh.min_scaled_jacobian", f"자코비안 하한은 -1 이상 1 미만으로 넣으세요(넣은 값 {m.min_scaled_jacobian!r})")
    return out.items


def _tip_material(out: _Found, imp: ImpactorSpec) -> None:
    if imp.material == "custom":
        out.positive("tip.material.e_mpa", "팁 재질의 탄성계수", imp.e_mpa)
        out.poisson("tip.material.nu", "팁 재질의", imp.nu)
    elif imp.material != "rigid" and imp.material not in IMPACTOR_PRESETS:
        out.bad("tip.material.material", f"팁 재질은 rigid, {', '.join(IMPACTOR_PRESETS)}, custom 중에서 고르세요"
                                         f"(넣은 값 {imp.material!r})")
    else:
        if imp.e_mpa is not None:
            out.positive("tip.material.e_mpa", "팁 재질의 탄성계수", imp.e_mpa)
        if imp.nu is not None:
            out.poisson("tip.material.nu", "팁 재질의", imp.nu)


def _nearer(at: float) -> str:
    """부호가 있는 위치 칸을 기준 가운데로 당기라는 말: "줄이" 또는 "0 쪽으로 키우"(뒤에 "세요"·"거나"를 붙인다)."""
    return "줄이" if at > 0 else "0 쪽으로 키우"


def _hole_path(o: Opening) -> str:
    """구멍의 크기를 고치는 칸."""
    return f"jig_plate.opening.{OPENING_SIZES[o.shape][0][0]}"


def _supports_apart(out: _Found, spec: DupontSpec) -> bool:
    """두 받침이 떨어져 있는가."""
    s = spec.supports
    if s.span_mm > s.width_mm + _TOL:
        return True
    out.bad("supports.span_mm", f"받침 중심 간격 {s.span_mm:.6g} mm가 받침 폭 {s.width_mm:.6g} mm보다 크지 않아 두 받침이 "
                                "겹칩니다 — 간격을 늘리거나 폭을 줄이세요")
    return False


def _rim_issues(out: _Found, spec: DupontSpec) -> None:
    """구멍 둘레에 남는 지그 판의 폭."""
    p, o = spec.jig_plate, spec.jig_plate.opening
    rim = edge_gap(o, -o.offset_a_mm, -o.offset_b_mm, p.size_a_mm / 2.0, p.size_b_mm / 2.0)
    if rim < MIN_PLATE_RIM_MM - _TOL:
        now = f"구멍이 지그 판 밖으로 {-rim:.4g} mm 나갑니다 — 둘레가" if rim < -_TOL else (
            f"지그 판의 구멍 둘레가 {max(rim, 0.0):.4g} mm로 너무 얇습니다 —")
        out.bad(_hole_path(o), f"{now} {MIN_PLATE_RIM_MM:g} mm 이상 남게 구멍을 줄이거나 옮기거나 판을 키우세요")


def _tip_issues(out: _Found, spec: DupontSpec) -> None:
    """이 지름·길이·끝 R로 팁의 메쉬가 되는가."""
    for path, text in tip_faults(spec.tip, spec.mesh):
        out.bad(path, text)


def _strip_issues(out: _Found, spec: DupontSpec) -> None:
    """테이프 폭 방향 요소 수."""
    if spec.mesh.tape_width_elements < MIN_TAPE_ELEMENTS:
        out.warn("mesh.tape_width_elements", f"테이프 폭 방향 요소가 {spec.mesh.tape_width_elements}개뿐이라 폭 안의 응력 차이를 "
                                             f"담지 못합니다 — {MIN_TAPE_ELEMENTS}개 이상으로 늘리세요")


def _layout_issues(spec: DupontSpec) -> list[Issue]:
    """시편 없이 볼 수 있는 치수 사이의 관계. 값은 모두 범위 안이어야 한다."""
    out = _Found()
    t, o = spec.tip, spec.jig_plate.opening
    if not _supports_apart(out, spec):
        return out.items
    _rim_issues(out, spec)
    _seat_issues(out, spec)
    gap = circle_gap(o, spec.specimen_offset_a_mm + t.offset_a_mm - o.offset_a_mm,
                     spec.specimen_offset_b_mm + t.offset_b_mm - o.offset_b_mm, t.diameter_mm / 2.0)
    if gap <= _TOL:
        out.bad("tip.diameter_mm", f"팁(지름 {t.diameter_mm:.6g} mm)이 구멍 가장자리에 {max(-gap, 0.0):.4g} mm 걸립니다 — 팁 지름을 줄이거나 "
                                   "팁·구멍 위치를 맞추세요")
    elif gap < NARROW_TIP_GAP_MM - _TOL:
        out.warn("tip.diameter_mm", f"팁과 구멍 가장자리 사이가 {gap:.4g} mm뿐이라 실제 시험에서 닿을 수 있습니다 — "
                                    f"{NARROW_TIP_GAP_MM:g} mm 이상으로 하세요")
    _tip_issues(out, spec)
    _strip_issues(out, spec)
    return out.items


def _seat_reach(out: _Found, spec: DupontSpec) -> float:
    """지그 판이 두 받침에 a 방향으로 걸치는가. 받침 바깥으로 나간 길이를 돌려준다(음수 = 안쪽)."""
    s, p = spec.supports, spec.jig_plate
    half_a, da = p.size_a_mm / 2.0, p.offset_a_mm
    inner, outer = (s.span_mm - s.width_mm) / 2.0, (s.span_mm + s.width_mm) / 2.0
    if min(half_a - abs(da), outer) - inner < MIN_SEAT_MM - _TOL:
        moved = f", 옮긴 거리 {abs(da):.6g} mm" if da else ""
        out.bad("supports.span_mm", f"지그 판(반폭 {half_a:.6g} mm{moved})이 받침(안쪽 {inner:.6g} mm, 폭 {s.width_mm:.6g} mm)에 "
                                    f"{MIN_SEAT_MM:g} mm 이상 걸치지 않습니다 — 받침 중심 간격을 줄이거나 판을 키우세요")
    return half_a + abs(da) - outer


def _seat_over(out: _Found, over: float) -> None:
    if over > _TOL:
        out.warn("jig_plate", f"지그 판이 받침 바깥으로 {over:.4g} mm 나가 있습니다 — 뜻한 배치가 아니면 판이나 받침의 치수·위치를 "
                              "고치세요")


def _seat_issues(out: _Found, spec: DupontSpec) -> None:
    """지그 판이 두 받침에 얹히는가. 판의 위치는 받침 중심에서 잰다."""
    s, p = spec.supports, spec.jig_plate
    half_b, db = p.size_b_mm / 2.0, p.offset_b_mm
    over_a = _seat_reach(out, spec)
    seat_b = min(half_b + db, s.length_mm / 2.0) - max(db - half_b, -s.length_mm / 2.0)
    if seat_b < MIN_SEAT_MM - _TOL:
        out.bad("jig_plate.offset_b_mm", f"지그 판이 받침(길이 {s.length_mm:.6g} mm)에 b 방향으로 {MIN_SEAT_MM:g} mm 이상 걸치지 "
                                         f"않습니다 — 판의 위치 b를 {_nearer(db)}거나 받침을 늘리세요")
    _seat_over(out, max(over_a, half_b + abs(db) - s.length_mm / 2.0))


def spec_issues(spec: DupontSpec) -> tuple[Issue, ...]:
    """시편 없이 볼 수 있는 시험 조건의 오류·경고(경로 `spec.<칸>`). 치수 사이의 관계는 값이 모두 맞을 때만 본다."""
    values = _value_issues(spec)
    return tuple(values if _errors(values) else values + _layout_issues(spec))


def _errors(issues: Sequence[Issue]) -> tuple[Issue, ...]:
    return tuple(i for i in issues if i.severity == "error")


# ---------------------------------------------------------------- 시편 + 시험 조건

def fall_room(frame: TapeFrame, spec: DupontSpec) -> float:
    """창판 밑면에서 스테이지까지의 거리 mm(창판이 떨어질 수 있는 여유)."""
    return float(spec.supports.thickness_mm) - float(frame.tape_thickness_mm) - float(frame.panel_thickness_mm)


def check(frame: TapeFrame, spec: DupontSpec) -> tuple[Issue, ...]:
    """시편, 시험 조건, 둘이 만날 때의 오류·경고. 치수 사이의 관계는 시편과 조건의 값이 모두 맞을 때만 본다."""
    own, values = validate_frame(frame), _value_issues(spec)
    if _errors(own) or _errors(values):
        return (*own, *values)
    return (*own, *values, *_layout_issues(spec), *_joint_issues(frame, spec))


def _joint_issues(frame: TapeFrame, spec: DupontSpec) -> list[Issue]:
    out = _Found()
    s, p = spec.supports, spec.jig_plate
    if frame.panel_shift_b_mm:
        return [Issue(ErrorCode.INVALID_INPUT, "frame.panel_shift_b_mm",
                      f"창판이 테이프 가운데에서 {abs(frame.panel_shift_b_mm):.6g} mm 벗어나 있어 이 시험에 쓸 수 없습니다. "
                      "벗어난 거리가 0인 시편을 고르세요")]
    _tape_gap_issues(out, frame, spec)
    _tape_on_plate(out, frame, spec)
    inner, moved = (s.span_mm - s.width_mm) / 2.0, abs(p.offset_a_mm + spec.specimen_offset_a_mm)
    if inner > _TOL and inner - moved - frame.panel_a_mm / 2.0 <= _TOL:      # 두 받침이 겹치면 `_supports_apart`가 먼저 알린다
        shift = f", 가운데에서 {moved:.6g} mm 옮김" if moved > _TOL else ""
        out.bad("supports.span_mm", f"창판({frame.panel_a_mm:.6g} mm{shift})이 받침 사이({2.0 * inner:.6g} mm)에 들어가지 않습니다 — "
                                    f"받침 중심 간격을 늘리거나 창판{'이나 옮긴 거리를' if shift else '을'} 줄이세요")
    room = fall_room(frame, spec)
    if room <= _TOL:
        out.bad("supports.thickness_mm", f"받침 높이 {s.thickness_mm:.6g} mm가 테이프와 창판의 두께 "
                                         f"{s.thickness_mm - room:.6g} mm보다 크지 않아 창판이 스테이지에 닿은 채 시작합니다 — "
                                         "받침을 높이세요")
    push = min(PANEL_TRAVEL_MM, max(room, 0.0))
    reach = p.thickness_mm + frame.tape_thickness_mm + push
    if spec.tip.length_mm < reach - _TOL:
        out.warn("tip.length_mm", f"팁 길이 {spec.tip.length_mm:.6g} mm가 지그 판 {p.thickness_mm:.6g} mm, 테이프 "
                                  f"{frame.tape_thickness_mm:.6g} mm, 창판을 미는 길이 약 {push:.3g} mm를 더한 {reach:.4g} mm보다 "
                                  "짧아 팁의 뒤쪽(팁을 잡은 부분)이 지그 판에 닿을 수 있습니다 — 팁을 늘리세요")
    _size_issues(out, frame, spec)
    return out.items


def _tape_on_plate(out: _Found, frame: TapeFrame, spec: DupontSpec) -> None:
    """테이프 테두리가 지그 판 안에 있는가."""
    p = spec.jig_plate
    for axis, plate, at, tape in (("a", p.size_a_mm, spec.specimen_offset_a_mm, frame.tape_a_mm),
                                  ("b", p.size_b_mm, spec.specimen_offset_b_mm, frame.tape_b_mm)):
        room = plate / 2.0 - abs(at) - tape / 2.0
        if room < -_TOL:
            # 테이프가 판보다 크면 시편을 어디에 붙여도 나간다
            fix = "테이프를 줄이세요" if tape > plate + _TOL else f"시편을 붙이는 위치 {axis}를 {_nearer(at)}세요"
            out.bad(f"jig_plate.size_{axis}_mm", f"테이프가 지그 판 밖으로 {-room:.4g} mm 나갑니다 — 판을 키우거나 {fix}")


def _size_issues(out: _Found, frame: TapeFrame, spec: DupontSpec) -> None:
    """어림한 요소 수의 한도."""
    parts = element_estimate(frame, spec)
    total = sum(parts.values())
    if total > MAX_ELEMENTS:
        key = max(parts, key=parts.__getitem__)
        value, unit = getattr(spec.mesh, key), "개" if key == "tape_width_elements" else " mm"
        change = "줄이거나" if key == "tape_width_elements" else "키우거나"
        out.bad(f"mesh.{key}", f"요소가 약 {total / 1e4:,.0f}만 개로 {MAX_ELEMENTS // 10_000}만 개를 넘습니다. 가장 많은 곳은 "
                               f"{_ESTIMATE_LABELS[key]}입니다 — 메쉬 크기 칸의 {_ESTIMATE_LABELS[key]}({value:g}{unit})를 "
                               f"{change} 치수를 확인하세요")


def _tape_gap_issues(out: _Found, frame: TapeFrame, spec: DupontSpec) -> None:
    """구멍이 테이프 안쪽에 있는가. 사각 구멍은 테이프 안쪽 변과 같은 선이어도 된다."""
    o = spec.jig_plate.opening
    da, db = spec.specimen_offset_a_mm - o.offset_a_mm, spec.specimen_offset_b_mm - o.offset_b_mm
    half_a, half_b = frame.tape_a_mm / 2.0 - frame.tape_width_mm, frame.tape_b_mm / 2.0 - frame.tape_width_mm
    gap = edge_gap(o, da, db, half_a, half_b)
    circle = o.shape == "circle"
    if not circle and gap >= -_TOL:             # 같은 선에 놓인 변을 빼고 가장 가까운 변
        near_a, near_b = edge_gap(o, da, db, half_a, math.inf), edge_gap(o, da, db, math.inf, half_b)
        sides = (near_a, near_a + 2.0 * abs(da), near_b, near_b + 2.0 * abs(db))
        gap = min((g for g in sides if g > _TOL), default=math.inf)
    size = f"지름 {o.diameter_mm:.6g}" if circle else f"{o.size_a_mm:.6g}×{o.size_b_mm:.6g}"
    fix = "지름이나 위치를" if circle else "가로·세로나 위치를"
    path = _hole_path(o)
    if gap < -_TOL:
        out.bad(path, f"구멍({size} mm)이 테이프 안쪽 변을 {-gap:.4g} mm 넘어 테이프가 판에 다 붙지 않습니다 — "
                                     f"구멍의 {fix} 고치세요")
    elif gap < MIN_TAPE_GAP_MM - _TOL:
        also = "" if circle else "(같은 선이어도 됩니다)"
        out.bad(path, f"구멍({size} mm)이 테이프 안쪽 변에 {gap:.4g} mm까지 다가갑니다 — {MIN_TAPE_GAP_MM:g} mm 이상 "
                                     f"떨어지게 {fix} 고치세요{also}")
    elif circle and gap < NARROW_TAPE_GAP_MM - _TOL:
        out.warn(path, f"구멍({size} mm)과 테이프 안쪽 변 사이가 {gap:.4g} mm라 구멍 둘레 요소가 모서리 쪽에서 "
                                      f"길어집니다 — {NARROW_TAPE_GAP_MM:g} mm 이상이면 고르게 나뉩니다")


# ---------------------------------------------------------------- 시험 조건 + 시험기

def mount_issues(config: RigConfig, rig_parts: Sequence[RigPart], spec: DupontSpec) -> tuple[Issue, ...]:
    """받침 밑면이 스테이지(장착 파트) 위에 있는가: 하나라도 전혀 겹치지 않으면 오류, 일부만 걸치면 경고. 스테이지의 범위는 메쉬의 외곽
    상자로 본다(메쉬가 없는 시험기는 보지 않는다). `spec`은 `spec_issues`를 통과한 값이어야 한다."""
    stage = _stage_box(config, rig_parts)
    if stage is None:
        return ()
    s = spec.supports
    return _on_stage(stage, s, _overlap(s.offset_b_mm, s.length_mm, stage[0][2], stage[1][2]))


def _stage_box(config: RigConfig, rig_parts: Sequence[RigPart]
               ) -> tuple[Sequence[float], Sequence[float]] | None:
    """스테이지(장착 파트)의 외곽 상자(정준 좌표). 메쉬가 없으면 None."""
    stage = next((p for p in rig_parts if p.pid == config.interface.mount_pid), None)
    if stage is None or stage.bbox is None or stage.bbox_source != "mesh":
        return None
    return canonical_bbox(config.interface.impact_axis, assembly_origin(config, stage), stage.bbox)


def _on_stage(stage: tuple[Sequence[float], Sequence[float]], s: SupportSpec, b_on: float) -> tuple[Issue, ...]:
    """두 받침의 밑면이 스테이지에 걸치는 몫. `b_on` = b 방향으로 걸친 몫(0 ~ 1)."""
    lo, hi = stage
    share = {side: _overlap(s.offset_a_mm + at, s.width_mm, lo[1], hi[1]) * b_on
             for side, at in (("왼쪽", -s.span_mm / 2.0), ("오른쪽", s.span_mm / 2.0))}
    least = min(share.values())
    if least >= 1.0 - _TOL:
        return ()
    out = _Found()
    off = [side for side, v in share.items() if v < 1.0 - _TOL and (v > _TOL) == (least > _TOL)]
    path = "offset_b_mm" if b_on < 1.0 - _TOL else "offset_a_mm" if abs(s.offset_a_mm) > _TOL else "span_mm"
    where = f"{'·'.join(off)} 받침"
    stage_at = f"스테이지 윗면(중심에서 a {lo[1]:.4g} ~ {hi[1]:.4g}, b {lo[2]:.4g} ~ {hi[2]:.4g} mm)"
    fix = "받침을 가운데로 옮기거나 중심 간격을 줄이세요"
    if least <= _TOL:
        out.bad(f"supports.{path}", f"{where}이 {stage_at} 밖에 있습니다 — {fix}")
    else:
        out.warn(f"supports.{path}", f"{where}의 밑면이 {stage_at}에 {100.0 * least:.0f} %만 걸칩니다 — 뜻한 배치가 아니면 {fix}")
    return tuple(out.items)


def _overlap(center: float, size: float, lo: float, hi: float) -> float:
    """[lo, hi] 안에 든 몫(0 ~ 1)."""
    return max(min(center + size / 2.0, float(hi)) - max(center - size / 2.0, float(lo)), 0.0) / size


# ---------------------------------------------------------------- 조립

def _box(n: tuple[float, float], center: tuple[float, float], size_a: float, size_b: float) -> Box:
    (ca, cb), ha, hb = center, float(size_a) / 2.0, float(size_b) / 2.0
    return (float(n[0]), ca - ha, cb - hb), (float(n[1]), ca + ha, cb + hb)


def _moved(at: tuple[float, float], a: float, b: float) -> tuple[float, float]:
    return at[0] + float(a), at[1] + float(b)


def build_assembly(config: RigConfig, rig_parts: Sequence[RigPart], frame: TapeFrame, spec: DupontSpec
                   ) -> DupontAssembly:
    """검사 뒤 정준 좌표의 배치를 정한다. 오류가 있으면 INVALID_INPUT(issues = 오류 목록). 경고는 막지 않는다."""
    errors = _errors(check(frame, spec)) or _errors(mount_issues(config, rig_parts, spec))
    if errors:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"테이프 고속 시험의 값을 고쳐야 합니다: {errors[0].message}", issues=errors)
    s, p, t = spec.supports, spec.jig_plate, spec.tip
    base = (float(s.offset_a_mm), float(s.offset_b_mm))
    plate = _moved(base, p.offset_a_mm, p.offset_b_mm)
    specimen = _moved(plate, spec.specimen_offset_a_mm, spec.specimen_offset_b_mm)
    top = float(s.thickness_mm)                                 # 받침 윗면 = 지그 판 밑면 = 테이프 윗면
    low = top - float(frame.tape_thickness_mm)                  # 창판 윗면
    half, w = float(s.span_mm) / 2.0, 2.0 * float(frame.tape_width_mm)
    tip_a, tip_b = _moved(specimen, t.offset_a_mm, t.offset_b_mm)
    axis = config.interface.impact_axis
    return DupontAssembly(
        axis=axis, origin=assembly_origin(config, _mount_part(config, rig_parts)), frame=frame, spec=spec,
        supports=(_box((0.0, top), _moved(base, -half, 0.0), s.width_mm, s.length_mm),
                  _box((0.0, top), _moved(base, half, 0.0), s.width_mm, s.length_mm)),
        plate=_box((top, top + float(p.thickness_mm)), plate, p.size_a_mm, p.size_b_mm),
        hole_center=_moved(plate, p.opening.offset_a_mm, p.opening.offset_b_mm),
        tape_outer=_box((low, top), specimen, frame.tape_a_mm, frame.tape_b_mm),
        tape_inner=_box((low, top), specimen, frame.tape_a_mm - w, frame.tape_b_mm - w),
        panel=_box((low - float(frame.panel_thickness_mm), low), specimen, frame.panel_a_mm, frame.panel_b_mm),
        tip=TipPart(low + float(t.initial_gap_mm), tip_a, tip_b, float(t.diameter_mm), float(t.length_mm),
                    None if t.cap_radius_mm is None else float(t.cap_radius_mm)))


__all__ = ["MIN_PLATE_RIM_MM", "MIN_SEAT_MM", "MIN_TAPE_GAP_MM", "NARROW_TAPE_GAP_MM", "NARROW_TIP_GAP_MM",
           "build_assembly", "check", "fall_room", "mount_issues", "spec_issues"]
