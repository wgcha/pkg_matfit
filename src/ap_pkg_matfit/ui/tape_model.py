"""테이프 정적 미리보기의 화면 자료(계약 stage27c-tape-tab.md §7): 파트 색·이름(3D 범례와 옆면이 같이 쓴다)과 옆면 그림.

옆면 그림은 길이와 두께가 같은 비율이다. 테이프는 매우 얇아 비율대로면 보이지 않을 수 있으므로 선 굵기를 최소로 둔다.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ap_pkg_matfit.domain.tape_static import TapeAssembly
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.coupon_diagram import TAPE_COLOR
from ap_pkg_matfit.ui.widgets import empty_axes

JIG_COLOR = "#64748B"                     # 블록·롤러(3D·옆면·변수 도식이 같다)
FILM_COLOR = "#2DD4BF"                    # ENF 균열면 사이의 삽입 필름
_ARM = ("#93C5FD", "판")                  # 시편 도식의 판보다 밝다: 3D는 촘촘한 메쉬 선 때문에 어두워져 블록과 구분되지 않는다
_BLOCK, _ROLLER = (JIG_COLOR, "하중 블록"), (JIG_COLOR, "롤러")
PARTS: Mapping[str, tuple[str, str]] = {  # 메쉬 파트 이름 → (색, 범례 이름)
    "arm_lower": _ARM, "arm_upper": _ARM, "tape": (TAPE_COLOR.name(), "테이프"), "insert": (FILM_COLOR, "삽입 필름"),
    "block_lower": _BLOCK, "block_upper": _BLOCK, "support_left": _ROLLER, "support_right": _ROLLER, "punch": _ROLLER,
}


def draw_side(fig: Any, summary: Mapping[str, Any] | None) -> None:
    """옆면: 판·테이프·블록이나 롤러·균열 끝·하중 방향. 요약 = {"assembly": `TapeAssembly`, "title": 글}, None이면 안내 글."""
    fig.clear()
    ax = fig.add_subplot(111)
    if not summary:
        empty_axes(ax, "[미리보기]를 누르면 옆면이 표시됩니다.")
        return
    from matplotlib.patches import Rectangle

    asm: TapeAssembly = summary["assembly"]
    c = asm.coupon
    length, arm, tape, tip = c.length_mm, c.arm_thickness_mm, c.tape_thickness_mm, asm.crack_tip_x
    top = 2 * arm + tape
    used: dict[str, Any] = {}                       # 범례 이름 → 도형(하나씩)

    def box(part: str, x: float, z: float, w: float, h: float, thin: bool = False) -> None:
        color, name = PARTS[part]
        used.setdefault(name, ax.add_patch(Rectangle((x, z), w, h, facecolor=color, edgecolor=color if thin else "#334155",
                                                     linewidth=1.6 if thin else 0.6, zorder=3 if thin else 2)))

    box("arm_lower", 0.0, 0.0, length, arm)
    box("arm_upper", 0.0, arm + tape, length, arm)
    box("tape", tip, arm, length - tip, tape, thin=True)
    if c.kind == "dcb":
        low, high = _draw_dcb(ax, asm, top, box)
    else:
        box("insert", 0.0, arm, tip, tape, thin=True)
        low, high = _draw_enf(ax, asm, top, used)
    ax.plot([tip], [arm + tape / 2], marker="o", markersize=4, color="#DC2626", zorder=5)
    ax.annotate("균열 끝", (tip, arm + tape / 2), xytext=(tip + 0.04 * length, low * 0.55), fontsize=8.5, color="#B91C1C",
                va="center", arrowprops={"arrowstyle": "->", "color": "#B91C1C", "linewidth": 0.9})
    pad = 0.05 * length
    ax.set_xlim(-pad, length + pad, auto=True)               # auto: 비율을 맞추느라 범위를 넓힐 때 matplotlib이 경고를 남기지 않게
    ax.set_ylim(low - pad, high + pad, auto=True)
    ax.set_aspect("equal", adjustable="datalim")
    theme.style_axes(ax, grid_axis="both")
    ax.set_xlabel("길이 방향 x [mm]")
    ax.set_ylabel("높이 z [mm]")
    ax.set_title(str(summary.get("title", "")))
    ax.legend(list(used.values()), list(used), loc="upper right", ncol=len(used), fontsize=7.5)


def _dim(ax: Any, x0: float, x1: float, z: float, text: str, above: bool) -> None:
    """가로 치수선과 글."""
    ax.annotate("", xy=(x0, z), xytext=(x1, z), arrowprops={"arrowstyle": "<->", "color": "#374151", "linewidth": 1.0,
                                                            "shrinkA": 0, "shrinkB": 0})
    ax.annotate(text, ((x0 + x1) / 2, z), xytext=(0, 3 if above else -3), textcoords="offset points", ha="center",
                va="bottom" if above else "top", fontsize=8.5, color="#111827")


def _pull(ax: Any, x: float, z0: float, z1: float) -> None:
    """하중 방향 화살표(z0 → z1)."""
    ax.annotate("", xy=(x, z1), xytext=(x, z0), arrowprops={"arrowstyle": "->", "color": "#DC2626", "linewidth": 1.6})


def _draw_dcb(ax: Any, asm: TapeAssembly, top: float, box: Any) -> tuple[float, float]:
    """위아래 블록(힌지 판)과 핀, 당기는 방향, 하중점에서 균열 끝까지. 반환 = 그림의 (아래, 위) z."""
    d = asm.jig.dcb
    arrow = 0.05 * asm.coupon.length_mm
    box("block_lower", 0.0, -d.block_height_mm, d.block_length_mm, d.block_height_mm)
    box("block_upper", 0.0, top, d.block_length_mm, d.block_height_mm)
    for pin, edge in ((-d.pin_height_mm, -d.block_height_mm - arrow), (asm.pin_z, top + d.block_height_mm + arrow)):
        ax.plot([asm.pin_x], [pin], marker="o", markersize=4.5, markerfacecolor="white", markeredgecolor="#111827", zorder=5)
        _pull(ax, asm.pin_x, pin, edge)
    high = top + d.block_height_mm + arrow
    _dim(ax, asm.pin_x, asm.crack_tip_x, high + 0.02 * asm.coupon.length_mm,
         f"하중점에서 균열 끝까지 {asm.free_arm_mm:g} mm", above=True)
    return -d.block_height_mm - arrow, high + 0.06 * asm.coupon.length_mm


def _draw_enf(ax: Any, asm: TapeAssembly, top: float, used: dict[str, Any]) -> tuple[float, float]:
    """롤러 셋과 누르는 방향, 스팬, 받침에서 균열 끝까지. 반환 = 그림의 (아래, 위) z."""
    from matplotlib.patches import Circle

    e, length = asm.jig.enf, asm.coupon.length_mm
    for r in asm.rollers:
        used.setdefault(_ROLLER[1], ax.add_patch(Circle((r.center_x, r.center_z), r.radius, facecolor=JIG_COLOR,
                                                        edgecolor="#334155", linewidth=0.6, zorder=2)))
    left, right = asm.crack_tip_x - asm.free_arm_mm, asm.crack_tip_x - asm.free_arm_mm + e.span_mm
    high = top + 2 * e.load_radius_mm + 0.06 * length
    _pull(ax, (left + right) / 2, high, top + 2 * e.load_radius_mm)
    _dim(ax, left, asm.crack_tip_x, top + 0.02 * length, f"받침에서 균열 끝까지 {asm.free_arm_mm:g} mm", above=True)
    low = -2 * e.support_radius_mm - 0.03 * length
    _dim(ax, left, right, low, f"스팬 {e.span_mm:g} mm", above=False)
    return low, high


__all__ = ["FILM_COLOR", "JIG_COLOR", "PARTS", "draw_side"]
