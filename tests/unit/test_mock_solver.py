from __future__ import annotations

import json

import numpy as np
import pytest

from ap_pkg_matfit.application.evaluations import ModelBuilder
from ap_pkg_matfit.application.ports import CardContext, ExecutionProfile, JobSpec, JobState, SimulationCase
from ap_pkg_matfit.bootstrap import build_registry
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.mock import (
    InjectedCrash, MockOptions, MockSolverProvider, mock_response, payload_curves,
)
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

PKG = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
SPEC = MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0)
BASE = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
        "emc.rho": 2e-9, "emc.nu": 0.3, "emc.static_e": 2e4}
CTX = CardContext("mock@1", "ton-mm-s-N-MPa", (("die", 1), ("emc", 2)))
BEND = CaseSpec("b1", "s", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                (("end_time", 0.015), ("velocity", 100.0)))
IMPACT = CaseSpec("i1", "s", "impact.compact@1", "jig.impact.std@1", "front", None, "fit",
                  (("end_time", 0.001), ("mass", 1e-5), ("velocity", 1000.0)))


class _Clock:
    def now_utc(self) -> str:
        return "2026-12-08T00:00:00Z"


@pytest.fixture(scope="module")
def models(tmp_path_factory):
    reg = build_registry(LocalProjectFiles(tmp_path_factory.mktemp("m")), None, _Clock())
    mb = ModelBuilder(reg, PKG, SPEC)
    return {c.case_id: mb.build(c) for c in (BEND, IMPACT)}


def _sc(models, cid, **over):
    m = models[cid]
    mat = PlasticErosion().resolve(ParameterSet.of({**BASE, **over}))
    return SimulationCase(f"run.s.c0001.{cid}", m.case, m.setup, m.geometry, m.mesh, mat, CTX)


def _curve(models, cid, name, **over):
    return payload_curves(mock_response(_sc(models, cid, **over)))[name]


def test_same_input_same_curve(models):
    a = mock_response(_sc(models, "b1"))
    assert a == mock_response(_sc(models, "b1"))
    c = _curve(models, "b1", "force_displacement")
    assert c.x.size == 101 and c.x[-1] == pytest.approx(1.5)
    t = _curve(models, "i1", "force_time")
    assert t.x.size == 201


def test_stiffer_material_stiffer_response(models):
    soft = _curve(models, "b1", "force_displacement")
    stiff = _curve(models, "b1", "force_displacement", **{"emc.static_e": 4e4})
    assert stiff.y[10] > soft.y[10]
    soft_i = _curve(models, "i1", "force_time")
    stiff_i = _curve(models, "i1", "force_time", **{"emc.dynamic_e": 4e4})
    assert stiff_i.y.max() > soft_i.y.max() and stiff_i.x[-1] < soft_i.x[-1]


def test_failure_strain_drops_force(models):
    c = _curve(models, "b1", "force_displacement", **{"emc.tens_strain": 0.02})
    d_fail = 0.02 * 10.0**2 / (6 * 0.5)
    assert np.all(c.y[c.x > d_fail] == 0.0) and np.all(c.y[1:][c.x[1:] <= d_fail] > 0)
    no_fail = _curve(models, "b1", "force_displacement")
    assert np.all(no_fail.y[1:] > 0)


def test_yield_reduces_slope(models):
    elastic = _curve(models, "b1", "force_displacement")
    plastic = _curve(models, "b1", "force_displacement", **{"emc.sigma_y": 20.0, "emc.etan": 100.0})
    assert plastic.y[-1] < elastic.y[-1]


def _submit(tmp_path, models, options, job="runs/r1/jobs/s.c0001.b1", cid="b1"):
    files = LocalProjectFiles(tmp_path)
    provider = MockSolverProvider(files, options, _Clock())
    comps = provider.components(ExecutionProfile("p", "mock@1", executor="in_process"))
    sc = _sc(models, cid)
    ws = WorkspaceRef(f"{job}/attempt-0001")
    deck = comps.deck_builder.build(sc, models[cid].setup.output_request, ws)
    spec = JobSpec(sc.job_id, ws, deck, 1, "", 60.0, sc.input_fingerprint())
    return files, comps, spec


def test_executor_writes_result_and_submission_log(tmp_path, models):
    files, comps, spec = _submit(tmp_path, models, MockOptions())
    h = comps.executor.submit(spec)
    assert comps.executor.poll(h).state == JobState.FINISHED
    assert files.exists(f"{spec.workdir.path}/done.json")
    deck = json.loads(files.read_bytes(f"{spec.workdir.path}/deck.json"))
    assert deck["material"]["parameters"]["values"]
    log = (tmp_path / "runs" / "r1" / "mock_submissions.jsonl").read_text().splitlines()
    assert [json.loads(x)["job_id"] for x in log] == [spec.job_id]
    from ap_pkg_matfit.application.ports import RawResultRef
    res = comps.reader.read(RawResultRef(spec.job_id, spec.workdir, ()), spec.deck.output_mapping)
    assert res.curve("force_displacement") is not None


def test_fail_jobs_injection(tmp_path, models):
    _, comps, spec = _submit(tmp_path, models, MockOptions(fail_jobs=(("c0001.b1", ErrorCode.NUMERICAL_FAILURE),)))
    st = comps.executor.poll(comps.executor.submit(spec))
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.NUMERICAL_FAILURE
    _, comps, spec = _submit(tmp_path, models, MockOptions(fail_jobs=(("b1", ErrorCode.OUTPUT_MISSING),)))
    assert comps.executor.poll(comps.executor.submit(spec)).state == JobState.FINISHED
    from ap_pkg_matfit.application.ports import RawResultRef
    from ap_pkg_matfit.domain.errors import MatfitError
    with pytest.raises(MatfitError) as e:
        comps.reader.read(RawResultRef(spec.job_id, spec.workdir, ()), spec.deck.output_mapping)
    assert e.value.code == ErrorCode.OUTPUT_MISSING


def test_license_busy_polls(tmp_path, models):
    _, comps, spec = _submit(tmp_path, models, MockOptions(license_busy_polls=2))
    states = [comps.executor.poll(comps.executor.submit(spec)) for _ in range(3)]
    assert [s.error_code for s in states] == [ErrorCode.LICENSE_UNAVAILABLE, ErrorCode.LICENSE_UNAVAILABLE, None]
    assert states[-1].state == JobState.FINISHED


def test_crash_after_jobs(tmp_path, models):
    files, comps, spec = _submit(tmp_path, models, MockOptions(crash_after_jobs=1))
    comps.executor.poll(comps.executor.submit(spec))
    with pytest.raises(InjectedCrash):
        comps.executor.submit(spec)
    comps.executor.poll(comps.executor.submit(spec))  # 한 번만 중단
    log = (tmp_path / "runs" / "r1" / "mock_submissions.jsonl").read_text().splitlines()
    assert len(log) == 2  # 중단된 제출은 기록되지 않는다
