"""테이프 고속 전단 시험(세운 듀폰 지그)의 시험 조건 검사, 시편 + 조건 검사, 조립 형상(계약 stage30-tape-shear §2·§5). 순수 계산, IO 없음.

치수의 범위, 구멍 둘레, 구멍 ~ 테이프, 테이프 ~ 지그 판, 요소 수는 노멀(`dupont_geometry`)의 검사를 함께 쓴다. 속도와 끝 시간을 알아야
볼 수 있는 경고는 `dupont_shear_case`가 한다.
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence

from .chit_geometry import _mount_part, assembly_origin
from .chit_spec import TipPart
from .dupont_geometry import (
    MIN_SEAT_MM, PANEL_TRAVEL_MM, _errors, _Found, _nearer, _on_stage, _rim_issues, _seat_over, _seat_reach, _size_issues, _stage_box,
    _strip_issues, _supports_apart, _tape_gap_issues, _tape_on_plate, _tip_issues, _value_issues,
)
from .dupont_shear_spec import ShearAssembly
from .dupont_spec import Box, DupontSpec
from .dupont_stack import GAP_TOL_MM, support_first_row
from .errors import ErrorCode, Issue, MatfitError
from .rig import RigConfig, RigPart
from .tape_frame import TapeFrame, validate_frame

MIN_RISE_MM = PANEL_TRAVEL_MM   # 창판이 지그 위로 이보다 조금 나오면 떨어지기 전에 팁이 지그에 닿을 수 있다
MAKE_FRAME = "시편 설계에서 테이프를 작게 하고 창판 벗어남을 넣은 새 시편을 만드세요"
TIED_SHARE = 0.8                # 메쉬에서 붙는 높이가 판과 받침이 맞닿는 높이의 이 몫보다 작으면 알린다
_TOL = 1e-9
_SUPPORT_SIZES = (("thickness_mm", "받침 높이"), ("width_mm", "받침 폭"), ("length_mm", "받침 깊이"),
                  ("span_mm", "받침 중심 간격"))


# ---------------------------------------------------------------- 시험 조건

def _shear_values(spec: DupontSpec) -> list[Issue]:
    """칸 하나씩의 범위(노멀과 같다)와, 자료형은 같지만 이 시험이 한 가지 값만 받는 칸."""
    out = _Found()
    out.items += _value_issues(spec, _SUPPORT_SIZES)
    bad = {i.path for i in out.items}
    for path, what, v in (("supports.offset_b_mm", "받침 위치 b", spec.supports.offset_b_mm),
                          ("tip.offset_b_mm", "팁 위치 b", spec.tip.offset_b_mm)):
        if v != 0 and f"spec.{path}" not in bad:
            out.bad(path, f"{what} 값이 {v:.6g} mm입니다. 전단 시험에서는 팁이 창판 두께의 가운데를 때리게 앞뒤 자리를 정하므로 0으로 "
                          "두세요")
    if spec.contacts.board == "automatic":
        out.bad("contacts.board", "전단 시험의 지그 판은 받침 앞면에 고정합니다. 지그 판과 받침을 tied(붙임)로 하세요")
    if spec.tip.material.material != "rigid" and "spec.tip.material.material" not in bad:
        out.bad("tip.material.material", f"팁 재질이 {spec.tip.material.material}입니다. 전단 시험에서는 탄성 팁이 옆으로 기울 수 "
                                         "있으니 rigid(강체)로 하세요")
    return out.items


def _shear_layout(spec: DupontSpec) -> list[Issue]:
    """시편 없이 볼 수 있는 치수 사이의 관계. 값은 모두 범위 안이어야 한다."""
    out = _Found()
    if not _supports_apart(out, spec):
        return out.items
    _rim_issues(out, spec)
    over = _seat_reach(out, spec)
    _plate_on_support(out, spec)
    _seat_over(out, over)
    _tip_issues(out, spec)
    _strip_issues(out, spec)
    return out.items


def _plate_on_support(out: _Found, spec: DupontSpec) -> None:
    """지그 판이 스테이지 위에서 받침에 높이 방향으로 닿고 붙는가."""
    s = spec.supports
    low, high = _plate_height(spec)
    sunk, unseated = low < -_TOL, min(high, s.thickness_mm) - max(low, 0.0) < MIN_SEAT_MM - _TOL
    if sunk:
        fix = "올리세요" if high < MIN_SEAT_MM - _TOL else "올리거나 판의 세로를 줄이세요"
        out.bad("jig_plate.offset_b_mm", f"지그 판 아랫변이 스테이지보다 {-low:.4g} mm 아래입니다. 판을 {fix}")
    elif unseated:
        fix = "판을 올리세요" if high < MIN_SEAT_MM - _TOL else "판을 내리거나 받침을 높이세요"
        out.bad("jig_plate.offset_b_mm", f"지그 판(높이 {low:.6g} ~ {high:.6g} mm)이 받침(높이 {s.thickness_mm:.6g} mm)에 "
                                         f"{MIN_SEAT_MM:g} mm 이상 닿지 않습니다. {fix}")
    if not unseated:
        _tied_height(out, spec)


def _tied_height(out: _Found, spec: DupontSpec) -> None:
    """메쉬에서 받침에 붙는 지그 판의 높이. 받침의 첫 요소 줄에 걸친 판의 요소는 붙이지 않는다(`dupont_stack._specimen`)."""
    low, high = _plate_height(spec)
    row, top = support_first_row(spec), min(high, float(spec.supports.thickness_mm))
    if low >= row - _TOL:
        return
    held, touching = top - row - float(spec.mesh.metal_size_mm), top - max(low, 0.0)
    if held < TIED_SHARE * touching - _TOL:
        text = (f"지그 판과 받침이 맞닿는 높이 {touching:.4g} mm 가운데 약 {max(held, 0.0):.4g} mm만 붙습니다. 받침의 첫 요소 줄({row:.4g} mm)에 "
                "걸친 곳은 붙이지 않으니 받침 요소 크기를 줄이거나 판을 올리세요")
        (out.bad if held < MIN_SEAT_MM - _TOL else out.warn)("mesh.support_size_mm", text)


def _plate_height(spec: DupontSpec) -> tuple[float, float]:
    """지그 판의 아랫변과 윗변의 높이(스테이지 윗면에서)."""
    p = spec.jig_plate
    middle = float(spec.supports.thickness_mm) / 2.0 + float(p.offset_b_mm)
    return middle - float(p.size_b_mm) / 2.0, middle + float(p.size_b_mm) / 2.0


def spec_issues(spec: DupontSpec) -> tuple[Issue, ...]:
    """시편 없이 볼 수 있는 시험 조건의 오류·경고(경로 `spec.<칸>`). 치수 사이의 관계는 값이 모두 맞을 때만 본다."""
    values = _shear_values(spec)
    return _named(values if _errors(values) else values + _shear_layout(spec))


def _named(issues: Sequence[Issue]) -> tuple[Issue, ...]:
    """노멀과 함께 쓰는 검사의 "위치 b"를 이 시험의 방향으로 부른다: 지그 판·구멍·시편은 높이, 받침과 팁은 앞뒤."""
    depth = ("spec.supports.offset_b_mm", "spec.tip.offset_b_mm")
    def name(i: Issue) -> str:
        return i.message.replace("위치 b", "앞뒤 위치" if i.path in depth else "높이 위치").replace(
            "높이 위치를 0 쪽으로 키우", "높이 위치를 0 쪽으로 올리")
    return tuple(dataclasses.replace(i, message=name(i)) for i in issues)


# ---------------------------------------------------------------- 시편 + 시험 조건

def _panel_height(frame: TapeFrame, spec: DupontSpec) -> tuple[float, float]:
    """창판의 아랫변과 윗변의 높이."""
    middle = sum(_plate_height(spec)) / 2.0 + float(spec.specimen_offset_b_mm) + float(frame.panel_shift_b_mm)
    return middle - float(frame.panel_b_mm) / 2.0, middle + float(frame.panel_b_mm) / 2.0


def standout(frame: TapeFrame, spec: DupontSpec) -> float:
    """지그 위로 나온 높이 mm = 창판 윗변 − 지그 판 윗변. 팁은 이만큼 내려가면 지그에 닿는다."""
    return _panel_height(frame, spec)[1] - _plate_height(spec)[1]


def rise_limit(frame: TapeFrame) -> float:
    """이 시편으로 낼 수 있는 지그 위로 나온 높이 mm: 테이프의 윗변을 지그 판의 윗변에 맞춰 붙였을 때."""
    return float(frame.panel_shift_b_mm) + (float(frame.panel_b_mm) - float(frame.tape_b_mm)) / 2.0


def suits(frame: TapeFrame) -> bool:
    """이 시험에 쓸 수 있는 시편인가: 창판이 지그 위로 `MIN_RISE_MM` 이상 나올 수 있다."""
    return rise_limit(frame) >= MIN_RISE_MM - _TOL


def _support_overlap(frame: TapeFrame, spec: DupontSpec) -> float:
    """위에서 볼 때 팁과 받침이 겹친 깊이 mm(0 이하 = 받침이 팁의 길 밖에 있다). 메쉬의 겹침 검사처럼 팁의 외곽 상자로 본다."""
    s, r = spec.supports, float(spec.tip.diameter_mm) / 2.0
    front = _support_front(frame, spec)
    along = min(r, front) - max(-r, front - float(s.length_mm))
    away = abs(float(spec.jig_plate.offset_a_mm) + float(spec.specimen_offset_a_mm) + float(spec.tip.offset_a_mm))
    inner, outer = (s.span_mm - s.width_mm) / 2.0, (s.span_mm + s.width_mm) / 2.0
    return min(along, min(outer, away + r) - max(inner, away - r))


def travel_room(frame: TapeFrame, spec: DupontSpec) -> tuple[float, str]:
    """(창판 윗변에 닿은 팁이 지그에 닿을 때까지 내려가는 거리 mm, 먼저 닿는 부품): 지그 판, 또는 팁의 길에 있는 더 높은 받침."""
    top, plate = _panel_height(frame, spec)[1], _plate_height(spec)[1]
    support = float(spec.supports.thickness_mm)
    if support > plate and _support_overlap(frame, spec) > GAP_TOL_MM:
        return top - support, "받침"
    return top - plate, "지그"


def fall_room(frame: TapeFrame, spec: DupontSpec) -> float:
    """창판 아랫변에서 스테이지까지의 거리 mm."""
    return _panel_height(frame, spec)[0]


def check(frame: TapeFrame, spec: DupontSpec) -> tuple[Issue, ...]:
    """시편, 시험 조건, 둘이 만날 때의 오류·경고. 치수 사이의 관계는 시편과 조건의 값이 모두 맞을 때만 본다."""
    own, values = validate_frame(frame), _shear_values(spec)
    if _errors(own) or _errors(values):
        return (*own, *_named(values))
    return (*own, *_frame_issues(frame, spec), *_named([*values, *_shear_layout(spec), *_shear_joint(frame, spec)]))


def _tape_over(frame: TapeFrame, spec: DupontSpec) -> bool:
    """테이프가 지그 판의 윗변이나 아랫변 밖으로 나가는가."""
    return abs(spec.specimen_offset_b_mm) + frame.tape_b_mm / 2.0 > spec.jig_plate.size_b_mm / 2.0 + _TOL


def _frame_issues(frame: TapeFrame, spec: DupontSpec) -> tuple[Issue, ...]:
    """전단용으로 만들지 않은 시편의 안내. 시험 조건을 어떻게 고쳐도 창판이 지그 위로 거의 나오지 않으므로 다른 글보다 먼저 보인다."""
    limit, above = rise_limit(frame), standout(frame, spec)
    wrong = _tape_over(frame, spec) or above <= _TOL
    if suits(frame) and not (wrong and frame.panel_shift_b_mm <= 0):
        return ()
    rises = f"최대 {limit:.4g} mm만 나옵니다" if limit > _TOL else "나오지 않습니다"
    if wrong:
        text = f"이 시편은 테이프를 지그 판 안에 붙이면 창판이 지그 위로 {rises}. {MAKE_FRAME}"
    elif above < MIN_RISE_MM - _TOL:
        text = f"창판이 지그 위로 {above:.4g} mm만 나와 팁이 지그 판을 먼저 때릴 수 있습니다. 이 시편으로는 {rises}. {MAKE_FRAME}"
    else:
        return ()
    return (Issue(ErrorCode.INVALID_INPUT, "frame.panel_shift_b_mm", text, "error" if wrong else "warning"),)


def _shear_joint(frame: TapeFrame, spec: DupontSpec) -> list[Issue]:
    out, t = _Found(), spec.tip
    _tape_gap_issues(out, frame, spec)
    if suits(frame) or not _tape_over(frame, spec):             # 전단용이 아닌 시편은 옮기라고 하지 않는다(`_frame_issues`)
        _tape_on_plate(out, frame, spec)
    above, room = standout(frame, spec), fall_room(frame, spec)
    if above <= _TOL:
        where = f"지그 판보다 {-above:.4g} mm 낮아" if above < -_TOL else "지그 판과 높이가 같아"
        out.bad("specimen_offset_b_mm", f"창판이 {where} 팁이 지그를 때립니다. 시편이나 창판을 올리세요")
    clear, first = travel_room(frame, spec)
    if clear <= _TOL and first == "받침":
        s, top = spec.supports, _panel_height(frame, spec)[1]
        path, fix = _support_fix(frame, spec, f"받침 중심 간격을 {_clear_span(spec):.6g} mm 이상으로")
        if top > _TOL:                                         # 스테이지보다 낮은 창판은 아래의 글이 올리라고 한다
            out.bad(path, f"받침 윗변(높이 {s.thickness_mm:.6g} mm)이 창판 윗변(높이 {top:.6g} mm)보다 낮지 않아 팁이 받침을 때립니다. {fix}")
    elif _TOL < clear < MIN_RISE_MM - _TOL and above > _TOL:
        _little_rise(out, frame, spec, clear, first)
    if room <= _TOL:
        low = f"스테이지보다 {-room:.4g} mm 아래입니다" if room < -_TOL else "스테이지에 닿은 채 시작합니다"
        out.bad("supports.thickness_mm", f"창판 아랫변이 {low}. 받침을 높이거나 시편을 올리세요")
    if t.diameter_mm < frame.panel_thickness_mm - _TOL:
        out.bad("tip.diameter_mm", f"팁 지름 {t.diameter_mm:.6g} mm가 창판 두께 {frame.panel_thickness_mm:.6g} mm보다 작아 윗변을 고르게 "
                                   "누르지 못합니다. 팁 지름을 키우세요")
    half, away = float(frame.panel_a_mm) / 2.0, abs(float(t.offset_a_mm))
    if away >= half - _TOL:
        out.bad("tip.offset_a_mm", f"팁 가운데가 창판 가운데에서 {away:.6g} mm 벗어나 창판(반폭 {half:.6g} mm) 밖에 있습니다. 팁 위치 a를 "
                                   f"{_nearer(t.offset_a_mm)}세요")
    elif away + t.diameter_mm / 2.0 > half + _TOL:
        path, fix = ("offset_a_mm", f"팁 위치 a를 {_nearer(t.offset_a_mm)}") if away > _TOL else ("diameter_mm", "팁 지름을 줄이")
        out.warn(f"tip.{path}", f"팁이 창판 옆으로 {away + t.diameter_mm / 2.0 - half:.4g} mm 나갑니다. {fix}거나 창판을 넓히세요")
    _size_issues(out, frame, spec)
    return out.items


def _clear_span(spec: DupontSpec) -> float:
    """받침이 팁의 길에서 벗어나는 가장 좁은 받침 중심 간격 mm."""
    moved = spec.jig_plate.offset_a_mm + spec.specimen_offset_a_mm + spec.tip.offset_a_mm
    return spec.supports.width_mm + spec.tip.diameter_mm + 2.0 * abs(moved)


def _seats_at(spec: DupontSpec, span: float) -> bool:
    """받침 중심 간격이 `span`이어도 지그 판이 두 받침에 걸치는가. 아니면 벌리라는 글과 줄이라는 글(`_seat_reach`)이 서로 되돌린다."""
    p = spec.jig_plate
    return p.size_a_mm / 2.0 - abs(p.offset_a_mm) - (span - spec.supports.width_mm) / 2.0 >= MIN_SEAT_MM - _TOL


def _support_fix(frame: TapeFrame, spec: DupontSpec, wider: str) -> tuple[str, str]:
    """팁의 길에 있는 받침을 고칠 (칸, 글). 벌려도 지그 판이 두 받침에 걸칠 때만 벌리라는 글(`wider`)을 앞에 둔다."""
    if _seats_at(spec, _clear_span(spec)):
        return "supports.span_mm", f"{wider} 벌리거나 받침을 낮추세요"
    height = _support_goal(frame, spec)
    return "supports.thickness_mm", "받침을 낮추세요" if height is None else f"받침 높이를 {height:.6g} mm 이하로 낮추세요"


def _support_goal(frame: TapeFrame, spec: DupontSpec) -> float | None:
    """한 번에 낮추면 창판이 받침 위로 `MIN_RISE_MM` 나오는 받침 높이 mm(0.1 단위로 내림). 지그 판과 창판도 낮춘 길이의 절반만큼
    내려간다. 그래도 창판이 지그 위로 모자라거나, 지그 판이나 창판이 놓일 자리가 없어지면 None."""
    now, top = float(spec.supports.thickness_mm), _panel_height(frame, spec)[1]
    height = math.floor(10.0 * (2.0 * (top - MIN_RISE_MM) - now) + 1e-8) / 10.0
    if height <= 0 or standout(frame, spec) < MIN_RISE_MM - _TOL:
        return None
    out, low = _Found(), dataclasses.replace(spec, supports=dataclasses.replace(spec.supports, thickness_mm=height))
    _plate_on_support(out, low)
    return None if _errors(out.items) or fall_room(frame, low) <= _TOL else height


def _little_rise(out: _Found, frame: TapeFrame, spec: DupontSpec, clear: float, first: str) -> None:
    """팁이 내려가다 곧 닿는 부품. 어느 하중으로 때릴지는 아직 모르지만 확정하기 전에 알린다."""
    if first == "받침":
        path, fix = _support_fix(frame, spec, "받침 중심 간격을")
        out.warn(path, f"창판 윗변이 받침 윗변보다 {clear:.4g} mm만 높아 팁이 받침을 먼저 때릴 수 있습니다. {fix}")
    elif suits(frame):
        out.warn("specimen_offset_b_mm", f"창판이 지그 위로 {clear:.4g} mm만 나와 팁이 지그 판을 먼저 때릴 수 있습니다. {MIN_RISE_MM:g} mm 이상 "
                                         "나오게 시편을 올리세요")


# ---------------------------------------------------------------- 시험 조건 + 시험기

def _support_front(frame: TapeFrame, spec: DupontSpec) -> float:
    """받침 앞면의 b. 창판 두께의 가운데가 충격 축(b = 0)에 온다."""
    return -(float(frame.panel_thickness_mm) / 2.0 + float(frame.tape_thickness_mm) + float(spec.jig_plate.thickness_mm))


def mount_issues(config: RigConfig, rig_parts: Sequence[RigPart], spec: DupontSpec, frame: TapeFrame | None = None
                 ) -> tuple[Issue, ...]:
    """받침 밑면이 스테이지(장착 파트의 외곽 상자) 위에 있는가. 전혀 겹치지 않으면 오류, 일부만 걸치면 경고. 받침의 앞뒤 자리는 시편
    두께가 정하므로 `frame`이 있을 때만 본다. `spec`은 `spec_issues`를 통과한 값이어야 한다."""
    stage = _stage_box(config, rig_parts)
    if stage is None:
        return ()
    out = _Found()
    out.items += _on_stage(stage, spec.supports, 1.0)
    if frame is not None:
        front = _support_front(frame, spec)
        out_back = float(stage[0][2]) - (front - float(spec.supports.length_mm))
        if front <= stage[0][2] + _TOL:
            out.bad("supports.length_mm", f"받침 앞면이 스테이지 뒤쪽 끝보다 {float(stage[0][2]) - front:.4g} mm 뒤에 있어 받침이 스테이지에 "
                                          "얹히지 않습니다. 지그 판을 얇게 하거나 다른 시험기를 고르세요")
        elif out_back > _TOL:
            out.warn("supports.length_mm", f"받침 뒤쪽이 스테이지 밖으로 {out_back:.4g} mm 나갑니다. 깊이를 줄이세요")
    return tuple(out.items)


# ---------------------------------------------------------------- 조립

def _box(n: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> Box:
    """정준 상자: n과 b는 (낮은 쪽, 높은 쪽), a는 (가운데, 폭)."""
    middle, half = a[0], float(a[1]) / 2.0
    return (n[0], middle - half, b[0]), (n[1], middle + half, b[1])


def build_assembly(config: RigConfig, rig_parts: Sequence[RigPart], frame: TapeFrame, spec: DupontSpec) -> ShearAssembly:
    """검사 뒤 정준 좌표의 배치를 정한다. 오류가 있으면 INVALID_INPUT(issues = 오류 목록). 경고는 막지 않는다."""
    errors = _errors(check(frame, spec)) or _errors(mount_issues(config, rig_parts, spec, frame))
    if errors:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"테이프 고속 전단 시험의 값을 고쳐야 합니다: {errors[0].message}", issues=errors)
    s, p, t = spec.supports, spec.jig_plate, spec.tip
    panel_n, plate_n = _panel_height(frame, spec), _plate_height(spec)
    middle_n = sum(plate_n) / 2.0
    base_a = float(s.offset_a_mm)
    plate_a = base_a + float(p.offset_a_mm)
    specimen_a, specimen_n = plate_a + float(spec.specimen_offset_a_mm), middle_n + float(spec.specimen_offset_b_mm)
    # 앞뒤 자리: 창판 두께의 가운데(0)에서 거꾸로 테이프 → 지그 판 → 받침 앞면
    panel_b = float(frame.panel_thickness_mm) / 2.0
    tape_front, front = -panel_b, _support_front(frame, spec)
    tape_back = tape_front - float(frame.tape_thickness_mm)
    half, w = float(s.span_mm) / 2.0, 2.0 * float(frame.tape_width_mm)

    def tape(cut: float) -> Box:
        side = (float(frame.tape_b_mm) - cut) / 2.0
        return _box((specimen_n - side, specimen_n + side), (specimen_a, frame.tape_a_mm - cut), (tape_back, tape_front))

    def support(at: float) -> Box:
        return _box((0.0, float(s.thickness_mm)), (base_a + at, s.width_mm), (front - float(s.length_mm), front))

    return ShearAssembly(
        axis=config.interface.impact_axis, origin=assembly_origin(config, _mount_part(config, rig_parts)), frame=frame,
        spec=spec, supports=(support(-half), support(half)),
        plate=_box(plate_n, (plate_a, p.size_a_mm), (front, tape_back)),
        hole_center=(plate_a + float(p.opening.offset_a_mm), middle_n + float(p.opening.offset_b_mm)),
        tape_outer=tape(0.0), tape_inner=tape(w), panel=_box(panel_n, (specimen_a, frame.panel_a_mm), (tape_front, panel_b)),
        tip=TipPart(panel_n[1] + float(t.initial_gap_mm), specimen_a + float(t.offset_a_mm), 0.0, float(t.diameter_mm),
                    float(t.length_mm), None if t.cap_radius_mm is None else float(t.cap_radius_mm)))


__all__ = ["MAKE_FRAME", "MIN_RISE_MM", "build_assembly", "check", "fall_room", "mount_issues", "rise_limit", "spec_issues", "standout",
           "suits", "travel_room"]
