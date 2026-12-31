"""볼층 등가 재료(계약 ball-layer)가 든 PKG로 굽힘·충격 단계를 끝까지 돌리고, 내보낸 카드를 다시 읽는다. 값은 모두 지어낸 값(가상 솔버)."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.fit_goals import SLOPE
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import KW_002, decode_cards, decoded_to_parameters
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.approval_helpers import decision
from tests.fixtures.broken_bend import write_recipe
from tests.fixtures.make_project import BASELINE, CASES, RECIPE_PATH, make_project, submit_and_run, truth_curve
from tests.fixtures.specimen_library import PKG, VALUES, Pc, load, project_of, register

BALLS = {"emc.rho": 7.0e-9, "emc.nu": 0.35, "emc.static_e": 4.8e4, "emc.ball_fill": 0.25}
TRUE = {"die.static_e": 1.2e5, "die.dynamic_e": 1.5e5}


def test_the_stiff_layer_is_found_through_a_ball_layer(tmp_path: Path) -> None:
    fx = make_project(tmp_path, n_cases=1, validation=False)
    app = fx.app()
    ps = app.project_service
    pkg = ps.load().package("pkg_a")
    ps.update_package(dataclasses.replace(pkg, layers=(pkg.layers[0], dataclasses.replace(pkg.layers[1], material_model="ball_layer"))))
    base = {k: v for k, v in BASELINE.items() if k.startswith("die.")} | BALLS | {"die.dynamic_e": 1.3e5}
    ps.save(dataclasses.replace(ps.load(), baseline=ParameterSet.of(base)))
    pkg = ps.load().package("pkg_a")
    for case, e in ((CASES[0], TRUE["die.static_e"]), (CASES[2], TRUE["die.dynamic_e"])):
        c = truth_curve(app, pkg, case, ParameterSet.of(base | {"die.static_e": e, "die.dynamic_e": e}), (("emc", "ball_layer"),))
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, None, synthetic=True, label=f"r{i}")
                for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(case.case_id, reps, BandSpec())                                  # noqa: SLF001
    path = Path(fx.root) / write_recipe(fx, SLOPE.key, keys=("die.static_e",), stages=2, budgets=(24, 24))
    path.write_text(path.read_text(encoding="utf-8").replace("- emc.dynamic_e", "- die.dynamic_e"), encoding="utf-8", newline="\n")
    run_id = submit_and_run(app, RECIPE_PATH)
    assert RunStatus(str(app.run_service.status(run_id).status)) == RunStatus.SUCCEEDED
    app.approval_service.record(run_id, decision(app, run_id, "approved", fx.clock))
    app.publish_service.publish(run_id)
    text = (fx.root / "runs" / run_id / "publish" / "material.k").read_text(encoding="utf-8")
    cards = decode_cards(text)
    got = decoded_to_parameters(cards, {c.mid: c.title for c in cards if c.title}).as_dict()
    assert KW_002 in text and {k: got[k] for k in BALLS} == pytest.approx(BALLS)
    assert got["die.static_e"] == pytest.approx(TRUE["die.dynamic_e"], rel=0.05)                # 충격 카드의 E = 동적 E


def test_a_ball_layer_specimen_comes_back_from_the_library(tmp_path: Path) -> None:
    """시편 라이브러리(단계 40)에 등록해 다른 프로젝트에서 불러와도 모델과 채움 비율이 그대로다."""
    pc = Pc(tmp_path)
    pkg = dataclasses.replace(PKG, layers=(PKG.layers[0], dataclasses.replace(PKG.layers[1], material_model="ball_layer")))
    a = pc.project("a", pkg, values={k: v for k, v in VALUES.items() if k.startswith("die.")} | BALLS | {"emc.ball_eta": 0.8})
    register(a, pkg.package_id, "balls")
    b = pc.project("b")
    load(b, "balls")
    m = project_of(b)
    assert [la.material_model for la in m.packages[0].layers] == ["auto", "ball_layer"]
    assert m.baseline == project_of(a).baseline and m.baseline.as_dict()["emc.ball_fill"] == 0.25
