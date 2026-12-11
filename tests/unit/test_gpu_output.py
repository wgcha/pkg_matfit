"""GPU Dyna 이력 CSV 판독·GPU 대 LS-DYNA 곡선 차이."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import ExecutionProfile
from ap_pkg_matfit.application.solver_check import CaseCheck, StageCheck, compare_curves
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.infrastructure.execution.local_process import _command
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.solvers.lsdyna.gpu_output import parse_gpu_hist

HIST = """time_s,cycle,dt_s,KE_mJ,rb103_dx,rb103_dy,rb103_dz,c1_fx,c1_fy,c1_fz,c1_CE,c3_fx,c3_fy,c3_fz,c3_CE
0,0,1e-7,0,0,0,0,0,0,0,0,0,0,0,0
1e-3,10,1e-7,0.1,0,0,-0.5,0.1,0,2.0,0,0,0,7.0,0
2e-3,20,1e-7,0.2,0,0,-1.0,0.2,0,4.0,0,0,0,9.0,0
"""


def test_parse_gpu_hist_maps_contacts_and_rigid_bodies():
    rc, rb = parse_gpu_hist(HIST)
    assert set(rc) == {("slave", 1), ("master", 1), ("slave", 3), ("master", 3)}
    assert np.allclose(rc[("slave", 1)][:, 3], [0, 2, 4]) and np.allclose(rc[("master", 1)][:, 3], [0, -2, -4])
    assert np.allclose(rc[("master", 1)][:, 1], [0, -0.1, -0.2])
    assert np.allclose(rc[("slave", 3)][:, 0], [0, 1e-3, 2e-3])
    assert np.allclose(rb[103], [[0, 0, 0, 0], [1e-3, 0, 0, -0.5], [2e-3, 0, 0, -1.0]])


@pytest.mark.parametrize("text", ["", "a,b\n1,2\n", "time_s,c1_fx\n", "time_s,c1_fx\n1,x\n", "time_s,c1_fx\n1\n"])
def test_parse_gpu_hist_rejects_bad_files(text):
    with pytest.raises(MatfitError):
        parse_gpu_hist(text)


def _c(x, y):
    return CurveSeries(np.asarray(x, float), np.asarray(y, float), AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N",
                       source_sha256=None)


def test_compare_curves_metrics():
    x = np.linspace(0, 1, 11)
    d = compare_curves(_c(x, 100 * x), _c(np.linspace(0, 1.2, 25), 102 * np.linspace(0, 1.2, 25)))
    assert d.overlap == (0.0, 1.0)
    assert d.peak_diff_pct == pytest.approx(100 * (102 * 1.2 - 100) / 100)
    assert d.area_diff_pct == pytest.approx(2.0)
    expect = 100 * np.sqrt(np.mean((2 * x) ** 2)) / 100
    assert d.nrmse_pct == pytest.approx(expect)
    same = compare_curves(_c(x, 100 * x), _c(x, 100 * x))
    assert same.nrmse_pct == 0 and same.peak_diff_pct == 0 and same.area_diff_pct == 0
    none = compare_curves(_c(x, 100 * x), _c([2, 3], [1, 1]))
    assert none.nrmse_pct is None and none.overlap is None


def test_stage_check_summary():
    x = np.linspace(0, 1, 11)
    big = compare_curves(_c(x, 100 * x), _c(x, 120 * x))
    chk = StageCheck("s1", "bending.3point@1", "c0007", "gpu", "dyna", "force_displacement",
                     (CaseCheck("a", "compared", "", 0.01, 0.03, big), CaseCheck("b", "lsdyna_failed", "X")))
    s = chk.summary()
    assert s.startswith("s1 c0007: NRMSE 최대") and "차이 큼" in s and "비교 못함 b" in s and "손실 GPU 0.01" in s


def test_gpu_command_placeholders_and_args():
    p = ExecutionProfile("g", "lsdyna@1", solver_mode="gpu", solver_command=("cmd", "/c", "gpu.bat", "{input}",
                                                                             "--out", "{out}"),
                         gpu_device="cuda:1", gpu_precision="fp64")
    cmd = _command(p, "main.k", "/w/job")
    assert cmd[3:6] == ["main.k", "--out", "/w/job/gpu"] and cmd[-3:] == ["--device", "cuda:1", "--fp64"]
    manual = ExecutionProfile("g", "lsdyna@1", solver_mode="gpu", solver_command=("x.bat", "{input}", "--fp64"),
                              gpu_precision="fp64")
    assert _command(manual, "main.k", "/w") == ["x.bat", "main.k", "--fp64"]   # 직접 넣은 인자는 겹쳐 붙이지 않음
    cpu = ExecutionProfile("c", "lsdyna@1", solver_command=("a.exe", "i={input}"), gpu_device="cuda:1")
    assert _command(cpu, "main.k", "/w") == ["a.exe", "i=main.k"]


def test_builtin_gpu_profile_and_validation(tmp_path):
    cat = FileProfileCatalog(tmp_path / "proj", machine_file=tmp_path / "m.json", machine_optional=True)
    g = cat.execution("local_dyna_gpu")
    assert g.solver_mode == "gpu" and g.verify_profile == "local_dyna_mpp" and g.license_patterns == ()
    with pytest.raises(MatfitError):
        cat.save_machine_execution("bad_gpu", {"solver_mode": "gpu", "gpu_precision": "fp16"})
    cat.save_machine_execution("ok_gpu", {"solver_mode": "gpu", "solver_command": ["g.bat", "{input}"]})
    ok = cat.execution("ok_gpu")
    assert ok.solver_mode == "gpu" and ok.verify_profile == "local_dyna_mpp" and ok.max_attempts == 2
