"""시험을 추가할 때([+ 시험]) 함께 만드는 처음 시편. 화면 없이 부를 수 있다.

시험마다 만들 시편은 설명서(`TestKind.first_specimens`)에 이름으로 적고, 이름의 뜻(처음 치수, 이미 있는지 보는 법)은 여기 `FIRST`에
있다. 그 시험에 쓸 이런 시편이 프로젝트에 하나라도 있으면 아무것도 만들지 않는다: 있는 시편은 고치거나 지우지 않는다. 치수는 시편 설계
탭의 [새로 만들기]와 같은 처음 값이고, 재료의 기준값은 저장하지 않는다(사람이 재료 표를 보고 [시편 저장]을 누를 때 저장된다).
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace

from ap_pkg_matfit.domain.compression_spec import default_specimen
from ap_pkg_matfit.domain.dupont_shear_geometry import suits
from ap_pkg_matfit.domain.geometry import (PackageSpec, compression_package, frame_package, is_compression, is_specimen,
                                           is_tape, package_test_issue, tape_package)
from ap_pkg_matfit.domain.tape_coupon import TapeCoupon, TapeKind, new_coupon
from ap_pkg_matfit.domain.tape_frame import TapeFrame, new_frame
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from .project_service import ProjectManifest, ProjectService
from .project_templates import CHIT_PACKAGE

NEW_PACKAGE = replace(CHIT_PACKAGE, package_id="")       # 새 PKG의 처음 치수(두 층). ID는 만들 때 정한다
# 고속 전단용 듀폰 프레임: (ID, 처음 치수). 나머지는 새 듀폰 프레임과 같다
SHEAR_FRAME: tuple[str, Mapping[str, float]] = ("dupont_shear",
                                                {"tape_a_mm": 23.0, "tape_b_mm": 23.0, "panel_shift_b_mm": 5.0})


def free_id(base: str, taken: Collection[str]) -> str:
    """겹치지 않는 이름: base, 이미 쓰면 base_2, base_3 …"""
    new, n = base, 2
    while new in taken:
        new, n = f"{base}_{n}", n + 1
    return new


def next_tape_specimen(kind: TapeKind | None, seen: Sequence[TapeCoupon | TapeFrame],
                       taken: Collection[str]) -> TapeCoupon | TapeFrame:
    """새 테이프 시편(kind None = 듀폰 프레임). 테이프 재료 이름은 `seen`의 첫 시편을, DCB·ENF의 폭·두께와 판 재료 이름은 `seen`의 첫
    DCB·ENF를 이어받는다. 듀폰 창판과 DCB·ENF 판은 서로 다른 금속이라 이름을 물려받지 않는다: 한쪽의 E를 고치면 다른 쪽도 말없이
    바뀐다. `taken` = 새로 짓는 재료 이름이 피할 이름."""
    tape = seen[0].tape_material if seen else None
    used = {*taken, *(c.panel_material if isinstance(c, TapeFrame) else c.arm_material for c in seen
                      if isinstance(c, TapeFrame) != (kind is None))}
    if kind is None:
        return new_frame(tape, None, used)
    like = next((c for c in seen if isinstance(c, TapeCoupon)), None)
    if like is not None or tape is None:
        return new_coupon(kind, like, used)
    return replace(new_coupon(kind, None, used | {tape}), tape_material=tape)


# ---------------------------------------------------------------- 이름 → 처음 시편

@dataclass(frozen=True, slots=True)
class FirstSpecimen:
    """처음 시편 하나."""
    base: str                                                   # 새 ID(이미 쓰면 _2, _3 …)
    is_one: Callable[[PackageSpec], bool]                       # 프로젝트에 있는 것이 이런 시편인가
    make: Callable[[str, ProjectManifest], PackageSpec]


def _taken(m: ProjectManifest, mine: Callable[[PackageSpec], bool]) -> set[str]:
    """새 재료 이름이 피할 이름: 재료카드가 연결된 재료와, 다른 종류의 PKG·시편이 쓰는 재료(모르는 사이에 값을 함께 쓰지 않게)."""
    out = {lk.material for lk in m.material_cards}
    for p in m.packages:
        if not mine(p):
            out |= {la.material for la in p.layers}
            out |= {lk.material for lk in (p.imported.links if p.imported is not None else ()) if lk.material}
    return out


def _tape(kind: TapeKind | None, pid: str, m: ProjectManifest, sizes: Mapping[str, float] | None = None) -> PackageSpec:
    seen = [c for p in m.packages if is_tape(p) and (c := p.tape or p.frame) is not None]
    new = next_tape_specimen(kind, seen, _taken(m, is_tape))
    if isinstance(new, TapeFrame):
        return frame_package(pid, replace(new, **(sizes or {})))        # type: ignore[arg-type]
    return tape_package(pid, new)


def _cylinder(pid: str, m: ProjectManifest) -> PackageSpec:
    spec = default_specimen("cylinder")
    return compression_package(pid, replace(spec, material=free_id(spec.material, _taken(m, is_compression))))


FIRST: Mapping[str, FirstSpecimen] = {
    "pkg": FirstSpecimen("pkg_a", lambda p: not is_specimen(p), lambda pid, _m: replace(NEW_PACKAGE, package_id=pid)),
    "dcb": FirstSpecimen("dcb", lambda p: p.tape is not None and p.tape.kind == "dcb", lambda pid, m: _tape("dcb", pid, m)),
    "enf": FirstSpecimen("enf", lambda p: p.tape is not None and p.tape.kind == "enf", lambda pid, m: _tape("enf", pid, m)),
    # 창판을 벗어나게 붙인 전단용 시편은 노멀 시험에 쓸 수 없다
    "dupont": FirstSpecimen("dupont", lambda p: p.frame is not None and not p.frame.panel_shift_b_mm,
                            lambda pid, m: _tape(None, pid, m)),
    "dupont_shear": FirstSpecimen(SHEAR_FRAME[0], lambda p: p.frame is not None and suits(p.frame),
                                  lambda pid, m: _tape(None, pid, m, SHEAR_FRAME[1])),
    "cylinder": FirstSpecimen("cyl", is_compression, _cylinder),
}


def first_specimens(m: ProjectManifest, tab: str) -> tuple[PackageSpec, ...]:
    """시험 탭 `tab`(TestKind.model_tab)을 추가할 때 만들 시편. 그 시험에 쓸 시편이 이미 있으면 빈 튜플."""
    kinds = [k for k in TEST_KINDS.all(include_legacy=False) if k.model_tab == tab]
    wanted = [FIRST[name] for name in dict.fromkeys(n for k in kinds for n in k.first_specimens)]
    if any(w.is_one(p) and any(package_test_issue(p, k.test_id) is None for k in kinds) for w in wanted for p in m.packages):
        return ()
    out: list[PackageSpec] = []
    for w in wanted:
        now = replace(m, packages=(*m.packages, *out))          # 뒤의 시편이 앞의 시편과 같은 재료를 쓰게
        out.append(w.make(free_id(w.base, {p.package_id for p in now.packages}), now))
    return tuple(out)


def add_test(projects: ProjectService, tab: str) -> tuple[str, ...]:
    """[+ 시험]: 시험 탭을 켜고, 그 시험에 쓸 시편이 하나도 없으면 처음 시편을 만들어 저장한다(케이스·시험 레시피는 만들지 않는다).
    반환 = 만든 시편 ID."""
    with projects.hold_lock():
        made = first_specimens(projects.enable_test(tab), tab)
        for p in made:
            projects.update_package(p)
    return tuple(p.package_id for p in made)


__all__ = ["FIRST", "FirstSpecimen", "NEW_PACKAGE", "SHEAR_FRAME", "add_test", "first_specimens", "free_id",
           "next_tape_specimen"]
