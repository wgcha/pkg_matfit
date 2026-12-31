"""지그·치수의 패키지 메쉬 크기 칸 아래 안내(3점굽힘·소형충격 공용, Qt 없음): 대상 PKG마다 요소 수 어림과, 메쉬 검사에서 막히거나
굽힘강성이 낮게 나올 크기일 때의 경고. 계약 docs/contracts/pkg-mesh-size.md §4."""
from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

from ap_pkg_matfit.domain.geometry import is_imported
from ap_pkg_matfit.domain.pkg_mesh_estimate import PackageMeshEstimate, estimate_package

SHOWN_MAX = 3                          # 한 번에 적는 대상 수
LOSS_WARN = 0.05                       # 굽힘강성이 처음 크기보다 이만큼 넘게 빠지면 알린다
_AR_TOL = 1.0 + 1e-9

Sizes = tuple[float, float, float, int]        # 평면 두 방향, 두께 방향 최대, 층당 최소 요소 수


def _worst(package: Any, sizes: Sizes, swaps: Collection[bool]) -> PackageMeshEstimate | None:
    """PKG를 놓는 방향마다 어림해 요소가 가장 많은 것. `True` = 첫째 크기가 PKG 폭 방향."""
    a, b, n, least = sizes
    found = [estimate_package(package, *((b, a) if swap else (a, b)), n, least) for swap in swaps]
    return max((e for e in found if e is not None), key=lambda e: (e.elements, e.aspect), default=None)


def mesh_note(packages: Sequence[Any], sizes: Sizes, base: Sizes, aspect_limit: float, *,
              swaps: Collection[bool] = (False,), bending: bool = True) -> tuple[str, bool]:
    """(글, 경고가 있는가). `base` = 처음 크기(줄어든 정도를 보인다), `bending` = 굽힘강성 경고를 볼 시험인가."""
    lines: list[str] = []
    slender, loss = 0.0, 0.0
    for p in packages[:SHOWN_MAX]:
        est = _worst(p, sizes, swaps)
        if est is None:
            if is_imported(p):
                lines.append(f"{p.package_id}: 가져온 모델은 원본 메쉬를 씁니다")
            continue
        first = _worst(p, base, swaps) or est
        was = f"(처음 크기면 {first.elements:,}개)" if first.elements != est.elements else ""
        lines.append(f"{p.package_id}: 요소 약 {est.elements:,}개{was} · 두께 {est.rows}줄 · 종횡비 {est.aspect:.3g}")
        slender = max(slender, est.aspect)
        loss = max(loss, 1.0 - (1.0 - est.bending_loss) / max(1.0 - first.bending_loss, 1e-9))
    if len(packages) > SHOWN_MAX:
        lines.append(f"외 {len(packages) - SHOWN_MAX}개")
    warned = False
    if slender > aspect_limit * _AR_TOL:
        warned = True
        lines.append(f"⚠ 종횡비가 한도 {aspect_limit:g}을 넘어 메쉬 검사에서 막힙니다. 층당 최소 요소 수나 평면 크기를 줄이고, "
                     "얇은 층 때문이면 종횡비 한도를 올리세요")
    if bending and loss > LOSS_WARN:
        warned = True
        lines.append(f"⚠ 두께 방향 요소가 줄어 굽힘강성이 처음 크기보다 약 {loss:.0%} 낮게 계산됩니다. 그만큼 탄성계수가 높게 "
                     "맞춰질 수 있습니다")
    return "\n".join(lines), warned


__all__ = ["LOSS_WARN", "SHOWN_MAX", "mesh_note"]
