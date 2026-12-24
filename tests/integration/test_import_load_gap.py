"""데이터 등록 뒤 하중(종료 시간·속도)을 데이터에 맞추지 못해도 등록은 끝나고 이유가 남는다. 쓸 수 없는 가로축은 등록 전에 거절한다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application.curve_table import TableMapping
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from tests.fixtures.tape_static import BASELINE, make_tape_project

FORCE = TableMapping("x", "f", "displacement", "mm", "N")


@pytest.fixture
def src(tmp_path):  # noqa: ANN001, ANN201
    p = tmp_path / "curve.csv"
    p.write_text("x,f\n" + "\n".join(f"{i * 0.5},{i * 1.0}" for i in range(21)), encoding="utf-8")
    return p


@pytest.mark.parametrize("bad", [{"arm.static_e": None}, {"arm.rho": 0.0}, {"arm.static_e": 0.0}, {"arm.nu": -2.0}])
def test_registration_survives_missing_or_wrong_arm_values(tmp_path, src, bad):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    ps = app.project_service
    ps.save(replace(ps.load(), baseline=ParameterSet.of({k: v for k, v in {**BASELINE, **bad}.items() if v is not None})))
    before = dict(ps.load().case("dcb_1").load)
    obs = ps.import_table([src], FORCE, "dcb_1")
    case = ps.load().case("dcb_1")
    assert case.dataset_id == obs.dataset_id and dict(case.load) == before and ps.last_load_gap
    ps.save(replace(ps.load(), baseline=ParameterSet.of(BASELINE)))
    assert ps.refresh_auto_end_times(["dcb_1"]) == ("dcb_1",)
    ps.import_table([src], FORCE, "dcb_1")
    assert ps.last_load_gap == ""


def test_registration_survives_an_unconfirmed_case(tmp_path, src):
    _fx, app = make_tape_project(tmp_path, datasets=False, confirm=False)
    ps = app.project_service
    ps.import_table([src], FORCE, "dcb_1")
    assert ps.load().case("dcb_1").dataset_id and "확정" in ps.last_load_gap


def test_unusable_axis_is_refused_before_anything_is_written(tmp_path, src):
    fx, app = make_tape_project(tmp_path, datasets=False)
    ps = app.project_service
    before = ps.load()
    with pytest.raises(MatfitError, match="가로축이 변위여야"):
        ps.import_table([src], TableMapping("x", "f", "time", "s", "N"), "dcb_1")
    assert ps.load() == before and not (fx.root / "inputs" / "raw").exists()
