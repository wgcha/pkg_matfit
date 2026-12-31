"""시편 라이브러리(단계 39) 시험이 같이 쓰는 것: 라이브러리 폴더 하나를 나눠 쓰는 프로젝트들(= 같은 PC의 다른 프로젝트)과 예시
PKG. 치수·값은 모두 예시다."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ap_pkg_matfit.application.specimen_library import SpecimenPick
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from tests.fixtures.make_project import FakeClock, Sleeper

PKG = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
BLOCKS = PackageSpec("pkg_blk", 14.0, 14.0, (
    Layer("sub", 0.2, "sub"), Layer("die", 0.1, "die", block=1), Layer("mold", 0.5, "emc", block=2)), blocks=(
    Block("base", 14.0, 14.0), Block("die_b", 8.0, 8.0, 0), Block("mold_b", 12.0, 12.0, 0, overmold=True)))
VALUES = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5, "emc.rho": 1.9e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4}


class Pc:
    """라이브러리 폴더 하나를 같이 쓰는 프로젝트들."""

    def __init__(self, tmp: Path) -> None:
        self.tmp, self.lib = tmp, tmp / "lib"

    def open(self, name: str) -> App:
        return build_app(self.tmp / name, "mock_test", AppOverrides(
            clock=FakeClock(), sleep=Sleeper(), launch_worker=False, library_root=self.lib))

    def project(self, name: str, *packages: PackageSpec, values: dict[str, float] | None = None) -> App:
        app = self.open(name)
        ps = app.project_service
        ps.save(replace(ps.init_project(name, name), packages=packages, default_profile="mock_test"))
        if values:
            ps.update_baseline(values)
        return app

    def files(self, *roots: Path) -> dict[str, bytes]:
        return {p.relative_to(self.tmp).as_posix(): p.read_bytes() for r in roots for p in sorted(r.rglob("*"))
                if p.is_file() and ".runtime" not in p.parts and not p.name.startswith(".lock")}


def register(app: App, pid: str, sid: str | None = None, new: bool = True, note: str = ""):  # noqa: ANN201
    lib = app.specimen_library
    plan = lib.plan_register(pid, sid or pid, new)
    assert plan.error == "", plan
    return lib.register(pid, sid or pid, new, plan.base_rev, note)


def load(app: App, *ids: str, **kw):  # noqa: ANN003, ANN201
    out = app.specimen_library.load([SpecimenPick(i, **kw) for i in ids])
    assert [r.error for r in out] == [""] * len(ids), out
    return out


def project_of(app: App):  # noqa: ANN201
    return app.project_service.load()
