"""GPU Dyna 이력 CSV 판독·GPU 대 LS-DYNA 곡선 차이."""
from __future__ import annotations

import dataclasses
import os

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import ExecutionProfile
from ap_pkg_matfit.application.solver_check import CaseCheck, StageCheck, compare_curves
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.application.ports import RawResultRef
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.execution.local_process import _command
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.gpu_output import GpuResultReader, parse_gpu_hist, parse_node_sets

HIST = """time_s,cycle,dt_s,KE_mJ,rb103_dx,rb103_dy,rb103_dz,c1_fx,c1_fy,c1_fz,c1_CE,c3_fx,c3_fy,c3_fz,c3_CE
0,0,1e-7,0,0,0,0,0,0,0,0,0,0,0,0
1e-3,10,1e-7,0.1,0,0,-0.5,0.1,0,2.0,0,0,0,7.0,0
2e-3,20,1e-7,0.2,0,0,-1.0,0.2,0,4.0,0,0,0,9.0,0
"""


def test_parse_gpu_hist_maps_contacts_and_rigid_bodies():
    rc, rb, ns = parse_gpu_hist(HIST)
    assert ns == {}
    assert set(rc) == {("slave", 1), ("master", 1), ("slave", 3), ("master", 3)}
    assert np.allclose(rc[("slave", 1)][:, 3], [0, 2, 4]) and np.allclose(rc[("master", 1)][:, 3], [0, -2, -4])
    assert np.allclose(rc[("master", 1)][:, 1], [0, -0.1, -0.2])
    assert np.allclose(rc[("slave", 3)][:, 0], [0, 1e-3, 2e-3])
    assert np.allclose(rb[103], [[0, 0, 0, 0], [1e-3, 0, 0, -0.5], [2e-3, 0, 0, -1.0]])


def test_parse_gpu_hist_prescribed_node_set_columns():
    """`pm<k>_set<sid>_dof<d>_disp`(처방 운동 절점 세트 변위) → {sid: [t, dx, dy, dz]}, 처방 안 된 방향은 NaN."""
    text = ("time_s,cycle,c3_fx,c3_fy,c3_fz,c3_CE,pm1_set303_dof3_disp,pm2_set305_dof1_disp,max_eff_plastic_strain\n"
            "0,0,0,0,0,0,0,0,0\n1e-3,10,0,0,5,0,-0.1,0.2,0\n2e-3,20,0,0,9,0,-0.2,0.4,0\n")
    hist = parse_gpu_hist(text)
    assert set(hist.node_sets) == {303, 305} and hist.rbdout == {}
    a = hist.node_sets[303]
    assert np.allclose(a[:, 0], [0, 1e-3, 2e-3]) and np.allclose(a[:, 3], [0, -0.1, -0.2])
    assert np.isnan(a[:, 1]).all() and np.isnan(a[:, 2]).all()
    assert np.allclose(hist.node_sets[305][:, 1], [0, 0.2, 0.4]) and np.isnan(hist.node_sets[305][:, 3]).all()


def test_parse_node_sets_fixed_free_title_and_includes():
    text = ("*KEYWORD\n*INCLUDE\n../models/m-1/model.k\n"
            "*SET_NODE_LIST\n$#     sid\n       303       0.0\n$# nid1\n"
            "        11        12        13        14        15        16        17        18\n        19\n"
            "*SET_NODE_LIST\n       304\n         1         2\n"
            "*SET_NODE_LIST_TITLE\npunch inner\n305,0.0\n21,22,0\n*END\n")
    sets, inc = parse_node_sets(text, {303, 305})
    assert sets == {303: [11, 12, 13, 14, 15, 16, 17, 18, 19], 305: [21, 22]}     # 304은 요청 밖, 0은 빈 칸
    assert inc == ["../models/m-1/model.k"]


def _elastic_case():
    from conftest import make_case
    from ap_pkg_matfit.application.ports import SimulationCase
    from ap_pkg_matfit.domain.geometry import build_geometry
    from ap_pkg_matfit.domain.materials import ParameterSet
    from ap_pkg_matfit.domain.mesh import mesh_hexa
    from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
    from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
    from tests.fixtures.lsdyna_cases import BASE, SMALL_SPEC, card_ctx, small_pkg
    spec = dataclasses.replace(make_case("bending.3point@1"), support_material="steel", punch_material="steel",
                               jig_overrides=(("punch_radius_mm", 0.1), ("support_radius_mm", 0.1)))
    setup = ThreePointBending().setup(spec)
    geo = build_geometry(small_pkg(), setup)
    mesh = mesh_hexa(geo, SMALL_SPEC)
    return SimulationCase("job.c1", spec, setup, geo, mesh, PlasticErosion().resolve(ParameterSet.of(BASE)),
                          card_ctx())


def _gpu_job(tmp_path, pm_cols: str, pm_vals):
    """탄성 압자 덱을 잡 시도 폴더에 쓰고(공유 model.k = ../../models/…), GPU 이력 CSV를 둔다."""
    from ap_pkg_matfit.infrastructure.solvers.lsdyna import deck as D
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
    case = _elastic_case()
    files = LocalProjectFiles(tmp_path)
    wd = "runs/r1/jobs/s.c0001.bend/attempt-0001"
    deck = D.LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request,
                                                                     WorkspaceRef(wd))
    assert deck.includes[0].path.startswith("runs/r1/models/")              # 공유 model.k 경로 따라감
    t = np.linspace(0.0, case.setup.load.end_time_s, 6)
    head = "time_s,cycle,c1_fx,c1_fy,c1_fz,c2_fx,c2_fy,c2_fz,c3_fx,c3_fy,c3_fz" + pm_cols
    rows = [head] + [",".join(f"{v:.8g}" for v in (ti, 10 * k, 0, 0, -1.5 * k, 0, 0, -1.5 * k, 0, 0, 3.0 * k,
                                                    *(f(ti) for f in pm_vals)))
                     for k, ti in enumerate(t)]
    (tmp_path / wd / "gpu_hist.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return GpuResultReader(files), RawResultRef("r1.s.c0001.bend", WorkspaceRef(wd), ()), deck, t


def test_gpu_reader_elastic_punch_displacement_from_prescribed_set(tmp_path):
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import JIG_INNER_SET_BASE
    sid = JIG_INNER_SET_BASE + 2                                            # 받침 2개 다음 압자(지그 순번 2)
    reader, raw, deck, t = _gpu_job(tmp_path, f",pm1_set{sid}_dof3_disp", [lambda ti: -50.0 * ti])
    disp = next(c for c in deck.output_mapping.channels if c.channel == "punch_displacement")
    assert disp.source == "nodout"
    fd = reader.read(raw, deck.output_mapping).curve("force_displacement")
    assert np.allclose(fd.x, 50.0 * t)                                     # 변위 = −(−z 처방 변위)
    assert np.allclose(fd.y, 3.0 * np.arange(t.size))                      # 하중 = −master = c3_fz(압자 접촉)


def test_gpu_reader_elastic_punch_missing_set_or_direction(tmp_path):
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import JIG_INNER_SET_BASE
    reader, raw, deck, _ = _gpu_job(tmp_path, "", [])                       # 처방 세트 열 없음(예전 GPU)
    with pytest.raises(MatfitError) as e:
        reader.read(raw, deck.output_mapping)
    assert e.value.code == ErrorCode.OUTPUT_MISSING and "punch_displacement" in e.value.message
    sid = JIG_INNER_SET_BASE + 2
    reader, raw, deck, _ = _gpu_job(tmp_path, f",pm1_set{sid}_dof1_disp", [lambda ti: 0.0])   # z가 아닌 방향만
    with pytest.raises(MatfitError) as e:
        reader.read(raw, deck.output_mapping)
    assert e.value.code == ErrorCode.OUTPUT_MISSING and "z 방향" in e.value.message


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
    assert s.startswith("s1 c0007: NRMSE 최대") and "차이 큼" in s and "비교 못함 b" in s and "목적함수 GPU 0.01" in s


def test_gpu_command_placeholders_and_args():
    p = ExecutionProfile("g", "lsdyna@1", solver_mode="gpu", solver_command=("cmd", "/c", "gpu.bat", "{input}",
                                                                             "--out", "{out}"),
                         gpu_device="cuda:1", gpu_precision="fp64")
    cmd = _command(p, "main.k", "/w/job")
    # {out}은 실행 PC의 경로 규칙으로 잇는다(Windows: '/w/job\\gpu')
    assert cmd[3:6] == ["main.k", "--out", os.path.join("/w/job", "gpu")] and cmd[-3:] == ["--device", "cuda:1", "--fp64"]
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
