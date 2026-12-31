from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application import curve_table as ct
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.toe_table import toe_csv


def _csv_bytes(n=40, peak=30, velocity_col="변위(mm)", drop_tail=True) -> bytes:
    """n개 점: peak까지 증가, 다음 점 급강하, 그 뒤 x 역전."""
    x = [0.01 * i for i in range(n)]
    y = [1000.0 * (i / peak) for i in range(peak + 1)] + [200.0] * (n - peak - 1)
    if drop_tail:
        x[-1] = x[-2] - 0.001
    lines = [f"{velocity_col},Load(N)"] + [f"{a},{b}" for a, b in zip(x, y)]
    return ("\n".join(lines) + "\n").encode("cp949")


def _mapping():
    return ct.TableMapping("변위(mm)", "Load(N)", "displacement", "mm", "N")


def test_case_add_copy_delete_update_roundtrip(project):
    ps = project.app().project_service
    base = ps.load().case("bend_a_front")
    m = ps.copy_case("bend_a_front", "bend_a_copy")
    assert m.case("bend_a_copy") == replace(base, case_id="bend_a_copy")
    assert [c.case_id for c in m.cases][-1] == "bend_a_copy"
    m = ps.update_case(replace(m.case("bend_a_copy"), orientation="rear"))
    assert ps.load().case("bend_a_copy").orientation == "rear"
    m = ps.delete_case("bend_a_copy")
    assert m.case("bend_a_copy") is None
    added = replace(base, case_id="bend_new", specimen_id="spec_new", dataset_id=None)
    m = ps.add_case(added)
    assert m.case("bend_new") == added and any(s.specimen_id == "spec_new" for s in m.specimens)
    assert next(s for s in m.specimens if s.specimen_id == "spec_new").package_id == m.packages[0].package_id


def test_case_errors(project):
    ps = project.app().project_service
    base = ps.load().case("bend_a_front")
    with pytest.raises(MatfitError) as e:
        ps.add_case(base)
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        ps.add_case(replace(base, case_id="Bad ID"))
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        ps.copy_case("nope", "x1")
    assert e.value.code == ErrorCode.NOT_FOUND
    with pytest.raises(MatfitError) as e:
        ps.copy_case("bend_a_front", "bend_a_rear")
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        ps.delete_case("nope")
    assert e.value.code == ErrorCode.NOT_FOUND
    with pytest.raises(MatfitError) as e:
        ps.update_case(replace(base, case_id="nope"))
    assert e.value.code == ErrorCode.NOT_FOUND


def test_add_case_without_package_is_not_found(tmp_path):
    from tests.fixtures.make_project import FakeClock, Sleeper, ProjectFixture
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app

    root = tmp_path / "empty"
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    app.project_service.init_project("p", "P")
    from ap_pkg_matfit.domain.specimens import CaseSpec

    with pytest.raises(MatfitError) as e:
        app.project_service.add_case(CaseSpec("c1", "s1", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", ()))
    assert e.value.code == ErrorCode.NOT_FOUND


def test_import_table_preserves_raw_and_records_trim_and_end_time(project, tmp_path):
    ps = project.app().project_service
    data = _csv_bytes()
    src = tmp_path / "측정1.csv"
    src.write_bytes(data)
    pv = ps.preview_table(src, None, "bend_a_front")
    assert pv.mapping is not None and pv.trim is not None and pv.trim.recommended_end_index == 38

    obs = ps.import_table([src], pv.mapping, "bend_a_front")
    sha = sha256_bytes(data)
    raw = project.root / "inputs" / "raw" / f"in-{sha[:12]}" / "측정1.csv"
    assert raw.read_bytes() == data
    meta = json.loads((project.root / "inputs" / "normalized" / obs.dataset_id / "meta.json").read_bytes())
    assert meta["raw"][0]["sha256"] == sha
    imp = meta["import"]
    assert imp["encoding"] == "cp949" and imp["delimiter"] == "," and imp["mapping"]["x_unit"] == "mm"
    assert imp["trim"][0]["n_raw"] == 40 and imp["trim"][0]["recommended_end_index"] == 38
    assert imp["trim"][0]["failure_observed"] is True
    assert obs.failure_observed is True
    case = ps.load().case("bend_a_front")
    assert case.dataset_id == obs.dataset_id
    x_end = 0.01 * 38
    assert dict(case.load)["end_time"] == pytest.approx(x_end / dict(case.load)["velocity"])
    assert obs.target.x[-1] == pytest.approx(x_end)


def test_import_table_explicit_end_and_errors(project, tmp_path):
    ps = project.app().project_service
    src = tmp_path / "a.csv"
    src.write_bytes(_csv_bytes())
    obs = ps.import_table([src], _mapping(), "bend_a_front", end_indices=(30,), update_end_time=False)
    assert obs.target.x[-1] == pytest.approx(0.30) and obs.failure_observed is not True
    assert dict(ps.load().case("bend_a_front").load)["end_time"] == pytest.approx(0.015)
    with pytest.raises(MatfitError) as e:
        ps.import_table([src], _mapping(), "bend_a_front", end_indices=(39,))
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        ps.import_table([src], _mapping(), "nope")
    assert e.value.code == ErrorCode.NOT_FOUND
    with pytest.raises(MatfitError) as e:
        ps.import_table([], _mapping(), "bend_a_front")
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_import_table_impact_time_axis_end_time(project, tmp_path):
    ps = project.app().project_service
    t = np.arange(0, 21) * 1e-4          # s -> ms 열로 기록
    lines = ["Time(msec),Load(kN)"] + [f"{a * 1e3},{0.01 * i if i < 15 else 0.001}" for i, a in enumerate(t)]
    src = tmp_path / "imp.csv"
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pv = ps.preview_table(src, None, "impact_a_30")
    assert pv.mapping is not None and pv.mapping.x_kind == "time" and pv.mapping.x_unit == "ms"
    ps.import_table([src], pv.mapping, "impact_a_30")
    load = dict(ps.load().case("impact_a_30").load)
    assert load["end_time"] == pytest.approx(1.5 * 2e-3 + 0.01 / load["velocity"])   # 충격 해석 창 1.5배(이슈 88)


def test_update_package_validation(project):
    ps = project.app().project_service
    pkg = ps.load().package("pkg_a")
    eleven = replace(pkg, layers=tuple(Layer(f"l{i}", 0.05, "emc") for i in range(11)))
    with pytest.raises(MatfitError) as e:
        ps.update_package(eleven)
    assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues
    mixed = replace(pkg, layers=(Layer("a", 0.1, "die", material_model="plastic"), Layer("b", 0.1, "die", material_model="elastic")))
    with pytest.raises(MatfitError) as e:
        ps.update_package(mixed)
    assert e.value.code == ErrorCode.INVALID_INPUT
    ten = replace(pkg, layers=tuple(Layer(f"l{i}", 0.05, "emc") for i in range(10)))
    m = ps.update_package(ten)
    assert len(m.package("pkg_a").layers) == 10 and len(m.packages) == 1
    new = PackageSpec("pkg_b", 14.0, 2.0, (Layer("x", 0.2, "emc"),))
    assert len(ps.update_package(new).packages) == 2


def test_set_jig_overrides_and_model_only(project):
    app = project.app()
    ps = app.project_service
    m = ps.set_jig_overrides(["bend_a_front"], {"support_span_mm": 12.0, "punch_radius_mm": 1.5})
    assert m.case("bend_a_front").jig_overrides == (("punch_radius_mm", 1.5), ("support_span_mm", 12.0))
    assert m.case("bend_a_rear").jig_overrides == ()
    run_id = submit_and_run(app, project.recipe_path, mode="model_only", case_ids=("bend_a_front",))
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    with pytest.raises(MatfitError) as e:
        ps.set_jig_overrides(["bend_a_front"], {"initial_gap_mm": 0.5})
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        ps.set_jig_overrides(["nope"], {"support_span_mm": 12.0})
    assert e.value.code == ErrorCode.NOT_FOUND
    assert ps.set_jig_overrides(["bend_a_front"], {}).case("bend_a_front").jig_overrides == ()


def test_set_impactor(project):
    ps = project.app().project_service
    imp = ImpactorSpec("steel")
    m = ps.set_impactor(["impact_a_30", "impact_a_44"], imp)
    assert m.case("impact_a_30").impactor == imp
    with pytest.raises(MatfitError) as e:
        ps.set_impactor(["bend_a_front"], imp)
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert ps.set_impactor(["impact_a_30"], None).case("impact_a_30").impactor is None


def test_baseline_and_bounds(project):
    ps = project.app().project_service
    m = ps.set_baseline({"die.nu": 0.25, "emc.new_key": 1.0})
    assert m.baseline.get("die.nu") == 0.25 and m.baseline.get("die.rho") == 2.33e-9
    with pytest.raises(MatfitError):
        ps.set_baseline({"bad key": 1.0})
    m = ps.set_search_bounds([("emc.static_e", 1.0, 2.0), ("die.static_e", 3.0, 4.0)])
    assert m.search_bounds == (("die.static_e", 3.0, 4.0), ("emc.static_e", 1.0, 2.0))
    for bad in ([("a.b", 2.0, 1.0)], [("a.b", 1.0, 2.0), ("a.b", 1.0, 3.0)], [("ab", 1.0, 2.0)]):
        with pytest.raises(MatfitError) as e:
            ps.set_search_bounds(bad)
        assert e.value.code == ErrorCode.INVALID_INPUT


def test_execution_overrides_reflected_in_catalog_and_machine_limit(project, tmp_path, monkeypatch):
    app = project.app()
    ps = app.project_service
    assert ps.execution_overrides("mock_test") == {}
    ps.save_execution_overrides("mock_test", ncpu=3, max_parallel_jobs=4)
    ps.save_execution_overrides("mock_test", ncpu=2)
    assert ps.execution_overrides("mock_test") == {"ncpu": 2, "max_parallel_jobs": 4}
    assert "solver_command" not in (project.root / "config/profiles/execution/mock_test.json").read_text("utf-8")
    p = app.profile_catalog.execution("mock_test")
    assert (p.ncpu, p.max_parallel_jobs) == (2, 4)
    for bad in (0, -1):
        with pytest.raises(MatfitError) as e:
            ps.save_execution_overrides("mock_test", ncpu=bad)
        assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        ps.save_execution_overrides("no_such_profile", ncpu=2)
    assert e.value.code == ErrorCode.NOT_FOUND

    machine = tmp_path / "machine.json"
    machine.write_text(json.dumps({"limits": {"ncpu": 1, "max_parallel_jobs": 2}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    p = project.app().profile_catalog.execution("mock_test")
    assert (p.ncpu, p.max_parallel_jobs) == (1, 2)


def test_delete_case_prunes_recipe_stage_refs(tmp_path):
    """템플릿 레시피 단계가 참조하는 케이스를 지우면 단계에서도 빠져 '알 수 없는 케이스'가 나지 않는다."""
    from tests.fixtures.chit_project import make_chit_project
    fx = make_chit_project(tmp_path, datasets=False)
    app = fx.app()
    ps = app.project_service
    ps.delete_case("chit_32")
    text = (fx.root / fx.recipe_path).read_text(encoding="utf-8")
    assert "chit_32" not in text and "chit_25" in text
    assert ps.last_recipe_refs and ps.last_recipe_refs[0][1] == ("chit_fit",)
    assert "계획 파일의 단계에서도 뺐습니다" in ps.recipe_refs_note()
    msgs = [i.message for i in app.run_service.validate_recipe(fx.recipe_path, None)]
    assert not any("알 수 없는 케이스" in m for m in msgs), msgs
    # 마지막 케이스까지 지우면 빈 단계를 알려 준다
    ps.delete_case("chit_25")
    assert "케이스가 없으니" in ps.recipe_refs_note()


def test_refresh_auto_end_times_only_touches_stale_auto_cases(project, tmp_path):
    """이슈 88: 공식이 바뀐 뒤 자동 종료 시간 케이스만 다시 계산(직접 정한 값·데이터 없는 케이스는 그대로)."""
    ps = project.app().project_service
    t = np.arange(0, 21) * 1e-4
    src = tmp_path / "imp.csv"
    src.write_text("\n".join(["Time(msec),Load(kN)"] + [f"{a * 1e3},{0.01 * i if i < 15 else 0.001}"
                                                         for i, a in enumerate(t)]) + "\n", encoding="utf-8")
    ps.import_table([src], ps.preview_table(src, None, "impact_a_30").mapping, "impact_a_30")
    case = ps.load().case("impact_a_30")
    want = dict(case.load)["end_time"]
    old = 2e-3 + 0.01 / dict(case.load)["velocity"]                     # 예전 공식(1배 창)으로 저장된 값
    ps.update_case(replace(case, load=tuple(sorted({**dict(case.load), "end_time": old}.items()))))
    assert ps.refresh_auto_end_times(("impact_a_30", "bend_a_front", "nope")) == ("impact_a_30",)
    assert dict(ps.load().case("impact_a_30").load)["end_time"] == pytest.approx(want)
    assert ps.refresh_auto_end_times(("impact_a_30",)) == ()            # 이미 최신이면 쓰지 않는다
    ps.set_end_time("impact_a_30", 9e-4)                                 # 직접 정한 값은 지킨다
    assert ps.refresh_auto_end_times(("impact_a_30",)) == ()
    assert dict(ps.load().case("impact_a_30").load)["end_time"] == 9e-4


def _meta(project, obs) -> dict:
    return json.loads((project.root / "inputs" / "normalized" / obs.dataset_id / "meta.json").read_bytes())


def test_import_table_removes_the_toe_of_each_file(project, tmp_path):
    """휜 길이가 파일마다 달라도 곡선마다 찾아 없앤다. 원본은 그대로 보관하고, 고르지 않으면 예전과 같은 기록이다."""
    ps = project.app().project_service
    files = [toe_csv(tmp_path / "a.csv", 0.12), toe_csv(tmp_path / "b.csv", 0.08), toe_csv(tmp_path / "c.csv", 0.0)]
    plain = ps.import_table(files, _mapping(), "bend_a_front")
    assert not any(k.startswith("toe") for t in _meta(project, plain)["import"]["trim"] for k in t)
    assert ps.toe_shifts("bend_a_front") == () and ps.last_data_notes == ()

    obs = ps.import_table(files, _mapping(), "bend_a_front", toe=True)
    trims = _meta(project, obs)["import"]["trim"]
    assert [t.get("toe") for t in trims] == ["found", "found", "none"]
    assert ps.toe_shifts("bend_a_front") == pytest.approx((0.06, 0.04), abs=0.003)
    assert obs.dataset_id != plain.dataset_id and obs.failure_observed is True and ps.last_data_notes == ()
    for c in ps.dataset_curves("bend_a_front"):
        assert (c.x[0], c.y[0]) == (0.0, 0.0) and c.x[-1] == pytest.approx(0.315, abs=0.003)
        rise = c.x < 0.25
        np.testing.assert_allclose(c.y[rise], 200.0 * c.x[rise], atol=1.0)         # 처음부터 곧다
    assert (project.root / _meta(project, obs)["raw"][0]["path"]).read_bytes() == files[0].read_bytes()
    assert dict(ps.load().case("bend_a_front").load)["end_time"] == pytest.approx(
        obs.target.x[-1] / dict(ps.load().case("bend_a_front").load)["velocity"])


def test_import_table_tells_when_the_toe_is_unclear_or_mixed(project, tmp_path):
    ps = project.app().project_service
    x = np.linspace(0.0, 0.3, 100)
    curved = tmp_path / "curved.csv"
    curved.write_text("변위(mm),Load(N)\n" + "".join(f"{a:.6f},{b:.6f}\n" for a, b in zip(x, 900 * x ** 3)), encoding="utf-8")
    toe, straight = toe_csv(tmp_path / "toe.csv"), toe_csv(tmp_path / "straight.csv", 0.0)
    ps.import_table([curved], _mapping(), "bend_a_front", toe=True)
    assert len(ps.last_data_notes) == 1 and "보정하지 않고 그대로" in ps.last_data_notes[0]
    assert ps.toe_shifts("bend_a_front") == ()

    ps.import_table([toe], _mapping(), "bend_a_front")
    ps.import_table([toe], _mapping(), "bend_a_front", append=True, toe=True)       # 보정하지 않은 곡선에 보정한 곡선을 더함
    assert any("0점이 서로 달라" in n for n in ps.last_data_notes)
    ps.import_table([toe], _mapping(), "bend_a_front", toe=True)
    ps.import_table([straight], _mapping(), "bend_a_front", append=True, toe=True)  # 찾아 봤지만 없앨 것이 없는 곡선은 섞어도 된다
    assert ps.last_data_notes == () and len(ps.toe_shifts("bend_a_front")) == 1
    ps.import_table([toe], _mapping(), "bend_a_front", append=True)
    assert any("0점이 서로 달라" in n for n in ps.last_data_notes)


def test_import_table_ignores_the_toe_option_outside_bending(project, tmp_path):
    ps = project.app().project_service
    src = tmp_path / "impact.csv"
    t = np.linspace(0.0, 0.001, 60)
    src.write_text("Time(s),Load(N)\n" + "".join(f"{a},{b}\n" for a, b in zip(t, 50 * np.sin(np.pi * t / 0.001))), encoding="utf-8")
    mapping = ps.preview_table(src, None, "impact_a_30").mapping
    a = ps.import_table([src], mapping, "impact_a_30")
    assert ps.import_table([src], mapping, "impact_a_30", toe=True).dataset_id == a.dataset_id
