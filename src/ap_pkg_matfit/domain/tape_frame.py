"""듀폰 프레임 시편: 창판 윗면에 붙인 사각 테두리 테이프의 치수·재료 이름, 처음 값, 시편만 보는 검사(계약 stage28-tape-impact
§2·§3·§5). IO 없음.

프로젝트에는 `geometry.PackageSpec.frame`으로 저장한다. 테이프를 붙이는 지그 판과 받침은 시험 조건(`dupont_spec`)이 갖는다
(이 모듈은 `errors`와 `hashing`만 쓴다).
"""
from __future__ import annotations

import math
from collections.abc import Collection
from dataclasses import dataclass, field

from .errors import ErrorCode, Issue
from .hashing import OMIT_DEFAULT

# 치수 칸(필드 이름, 사용자에게 보이는 이름, 하한, 상한 mm)
FRAME_SIZES: tuple[tuple[str, str, float, float], ...] = (
    ("tape_a_mm", "테이프 바깥 가로", 0.1, 500.0), ("tape_b_mm", "테이프 바깥 세로", 0.1, 500.0),
    ("tape_width_mm", "테이프 폭", 0.1, 500.0), ("tape_thickness_mm", "테이프 두께", 0.01, 500.0),
    ("panel_a_mm", "창판 가로", 0.1, 500.0), ("panel_b_mm", "창판 세로", 0.1, 500.0),
    ("panel_thickness_mm", "창판 두께", 0.1, 500.0))
_TOL = 1e-9


@dataclass(frozen=True, slots=True)
class TapeFrame:
    """창판에 붙인 사각 테두리 테이프. a·b는 시험기의 가로·세로이고 `tape_a_mm`·`tape_b_mm`는 테두리의 바깥 치수다."""
    tape_a_mm: float
    tape_b_mm: float
    tape_width_mm: float
    tape_thickness_mm: float
    panel_a_mm: float
    panel_b_mm: float
    panel_thickness_mm: float
    tape_material: str
    panel_material: str
    # 창판 중심 − 테이프 중심(세로, + = 전단 시험에서 팁 쪽). 노멀 시험은 0만 쓴다. 0이면 저장·해시에서 빠진다(계약 stage30 §3)
    panel_shift_b_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})

    @property
    def area_mm2(self) -> float:
        """테이프가 붙은 넓이(바깥 넓이 − 안쪽 넓이)."""
        a, b, w = float(self.tape_a_mm), float(self.tape_b_mm), float(self.tape_width_mm)
        return a * b - (a - 2.0 * w) * (b - 2.0 * w)


def new_frame(tape_material: str | None = None, panel_material: str | None = None,
              taken: Collection[str] = ()) -> TapeFrame:
    """일반 예시 치수의 새 시편. 재료 이름은 넣은 것을 그대로 쓰고, 넣지 않은 것은 `taken`(재료카드가 연결된 이름)과 다른 쪽
    이름을 피해 짓는다(tape → tape_2)."""
    def free(name: str, other: str | None) -> str:
        out, n = name, 2
        while out in taken or out == other:
            out, n = f"{name}_{n}", n + 1
        return out

    tape = tape_material or free("tape", panel_material)
    return TapeFrame(33.0, 33.0, 2.0, 0.1, 35.0, 35.0, 3.0, tape, panel_material or free("panel", tape))


def validate_frame(f: TapeFrame, base: str = "frame") -> tuple[Issue, ...]:
    """시편만 본 오류(경로 `<base>.<칸>`). 테두리와 창판의 크기 비교는 치수가 모두 범위 안일 때만 한다."""
    out: list[Issue] = []

    def bad(name: str, msg: str) -> None:
        out.append(Issue(ErrorCode.INVALID_INPUT, f"{base}.{name}", msg))

    for name, label, lo, hi in FRAME_SIZES:
        v = getattr(f, name)
        number = isinstance(v, (int, float)) and not isinstance(v, bool)
        if not (number and math.isfinite(v) and lo <= v <= hi):
            bad(name, f"{label} 값이 {f'{v:.6g}' if number else repr(v)} mm입니다 — {lo:g} ~ {hi:g} mm 사이로 넣으세요")
    shift = f.panel_shift_b_mm
    if not (isinstance(shift, (int, float)) and not isinstance(shift, bool) and math.isfinite(shift)):
        bad("panel_shift_b_mm", f"창판이 벗어난 거리는 수로 넣으세요(넣은 값 {shift!r})")
    sized = not out
    if f.tape_material == f.panel_material:
        bad("tape_material", f"테이프와 창판의 재료 이름이 같습니다(둘 다 {f.tape_material!r}) — 서로 다른 이름을 쓰세요")
    if not sized:
        return tuple(out)
    w, t, short = f.tape_width_mm, f.tape_thickness_mm, min(f.tape_a_mm, f.tape_b_mm)
    if short - 2.0 * w <= _TOL:
        bad("tape_width_mm", f"테이프 폭 {w:.6g} mm의 두 배가 바깥 치수 {short:.6g} mm보다 작지 않아 테두리 모양이 되지 "
                             "않습니다 — 폭을 줄이거나 바깥 치수를 키우세요")
    if w < t - _TOL:
        bad("tape_width_mm", f"테이프 폭 {w:.6g} mm가 테이프 두께 {t:.6g} mm보다 좁습니다 — 폭을 넓히거나 두께를 줄이세요")
    for name, side, tape, panel in (("tape_a_mm", "가로", f.tape_a_mm, f.panel_a_mm),
                                    ("tape_b_mm", "세로", f.tape_b_mm, f.panel_b_mm)):
        if tape - panel > _TOL:
            bad(name, f"테이프 바깥 {side} {tape:.6g} mm가 창판 {side} {panel:.6g} mm보다 커서 테이프가 창판 밖으로 나갑니다 — "
                      "테이프를 줄이거나 창판을 키우세요")
    room = (f.panel_b_mm - f.tape_b_mm) / 2.0                   # 창판이 테이프 가운데에서 벗어날 수 있는 거리
    if room > -_TOL and abs(f.panel_shift_b_mm) - room > _TOL:
        fits = f.panel_b_mm - 2.0 * abs(f.panel_shift_b_mm)     # 이만큼 벗어나도 창판 안에 드는 테이프 세로
        shorter = f", 또는 테이프 세로를 {fits:.4g} mm 이하로" if fits > 2.0 * w else ""
        bad("panel_shift_b_mm", f"창판이 테이프 가운데에서 {abs(f.panel_shift_b_mm):.6g} mm 벗어나 테이프가 창판 밖으로 "
                                f"{abs(f.panel_shift_b_mm) - room:.4g} mm 나갑니다 — 벗어난 거리를 {room:.4g} mm 이하로{shorter} 줄이거나 "
                                "창판 세로를 키우세요")
    return tuple(out)


__all__ = ["FRAME_SIZES", "TapeFrame", "new_frame", "validate_frame"]
