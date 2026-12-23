"""테이프 정적 시험(단계 27c)의 공용 시험 장치. 시험 종류와 연결을 프로그램에 켜기 전이라, 시험이 도는 동안에만 등록했다가
되돌린다(이미 켜져 있으면 그대로 둔다). 치수·재료 값은 모두 일반 예시값이고 솔버는 Mock이다.

쓰는 법: conftest의 고정 장치 `tape_static`(전역 등록부) + `attach_tape(app)`(앱마다: 플러그인과 확정 서비스),
또는 그 둘과 프로젝트까지 만드는 `make_tape_project`.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ap_pkg_matfit.application.project_service import ProjectManifest
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.application.tape_recipes import TAPE_LINK, TapeRecipeService
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, tape_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.domain.tape_coupon import default_coupon, new_coupon
from ap_pkg_matfit.domain.test_kinds import TAPE_STATIC, TEST_KINDS
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from ap_pkg_matfit.plugins.test_types.tape_static import TapeStatic
from tests.fixtures.make_project import FakeClock, Sleeper

DCB, ENF = "dcb", "enf"                       # 시편 ID
METHOD = "tape_std"
CASES = {"dcb_1": (DCB, 10.0), "enf_1": (ENF, 2.5)}         # 케이스 → (시편, 데이터 끝 변위 mm)
BASELINE = {
    "arm.rho": 2.7e-9, "arm.nu": 0.33, "arm.static_e": 7.0e4,
    "tape.rho": 1.2e-9, "tape.nu": 0.4, "tape.static_e": 200.0, "tape.coh_e": 200.0, "tape.coh_g": 80.0,
    "tape.coh_t0": 4.0, "tape.coh_s0": 8.0, "tape.coh_g1c": 0.5, "tape.coh_g2c": 1.3,
}


@contextmanager
def tape_static_registered() -> Iterator[None]:
    """`TAPE_STATIC`·`TAPE_LINK`를 전역 등록부에 넣었다가 되돌린다."""
    kinds, links = TEST_KINDS.get(TAPE_STATIC.test_id) is None, RECIPE_LINKS.get(TAPE_LINK.kind) is None
    TEST_KINDS.register(TAPE_STATIC)
    RECIPE_LINKS.register(TAPE_LINK)
    try:
        yield
    finally:
        if links:
            RECIPE_LINKS.unregister(TAPE_LINK.kind)
        if kinds:
            TEST_KINDS.unregister(TAPE_STATIC.test_id)


def attach_tape(app: App) -> TapeRecipeService:
    """앱에 시험 플러그인과 테이프 확정 서비스를 붙인다(이미 있으면 그대로)."""
    if TAPE_STATIC.test_id not in app.registry.refs("test"):
        app.registry.register("test", TAPE_STATIC.test_id, TapeStatic())
    svc = app.recipe_links.service(TAPE_LINK.kind)
    if svc is None:
        svc = TapeRecipeService(app.project_files, app.project_service)
        svc.attach_run_usage(lambda rid: app.run_service.runs_using_snapshot(str(TAPE_LINK.plan_field), rid))
        app.recipe_links.attach(TAPE_LINK.kind, svc)
    return svc


@dataclass
class TapeProject:
    root: Path

    def app(self, mock_options: MockOptions | None = None) -> App:
        """새로 연 앱(테이프 연결까지 붙인 것)."""
        app = build_app(self.root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False,
                                                             mock_options=mock_options))
        attach_tape(app)
        return app


def make_tape_project(tmp_path: Path, *, confirm: bool = True, datasets: bool = True) -> tuple[TapeProject, App]:
    """PKG `pkg_a`, 같은 재료 이름의 시편 `dcb`·`enf`, 방법 `tape_std`(두 시편), 케이스 `dcb_1`·`enf_1`이 있는 프로젝트.
    `tape_static_registered` 안에서 부른다. confirm = 두 시편을 확정하고 케이스에 반영, datasets = 직선 데이터 등록."""
    fx = TapeProject(Path(tmp_path) / "tape")
    app = fx.app()
    ps, svc = app.project_service, app.recipe_links.service(TAPE_LINK.kind)
    ps.init_project("tape_demo", "Tape demo")
    m: ProjectManifest = ps.load()
    first = default_coupon("dcb")
    ps.save(ProjectManifest(
        schema_version=m.schema_version, project_id=m.project_id, name=m.name, unit_system=m.unit_system,
        packages=(PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))),
                  tape_package(DCB, first), tape_package(ENF, new_coupon("enf", like=first))),
        specimens=(Specimen("spec_a", "pkg_a"), Specimen("spec_dcb", DCB), Specimen("spec_enf", ENF)), cases=(),
        baseline=ParameterSet.of(BASELINE), search_bounds=(), default_profile="mock_test"))
    svc.save_method(svc.new_method(METHOD, (DCB, ENF)))
    for cid, (package_id, end_mm) in CASES.items():
        ps.add_case(svc.case_for_condition(METHOD, cid, f"spec_{package_id}"), join_stages=False)
        if datasets:
            add_line_dataset(app, cid, end_mm)
    if confirm:
        for r in app.recipe_links.confirm_combos(TAPE_LINK.kind, METHOD, (DCB, ENF)):
            assert r.error is None, r.error
    return fx, app


def add_line_dataset(app: App, case_id: str, end_mm: float) -> None:
    """끝 변위만 뜻이 있는 직선 데이터(합성)."""
    x = np.linspace(0.0, end_mm, 21)
    curves = [CurveSeries(x, x * s, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None,
                          synthetic=True, label=f"r{k + 1:02d}") for k, s in enumerate((9.9, 10.1))]
    app.project_service._register_dataset(case_id, curves, BandSpec())  # noqa: SLF001 - 시험 보조


__all__ = ["BASELINE", "CASES", "DCB", "ENF", "METHOD", "TapeProject", "add_line_dataset", "attach_tape",
           "make_tape_project", "tape_static_registered"]
