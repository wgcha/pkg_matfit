"""GPU Dyna 출력으로 CHIT(센서 단면력·팁 변위) 곡선 판독(이슈 #34, 2026-12-21 코멘트).

GPU는 nodout이 없다: 초기 속도로 나가는 탄성 팁의 변위 절점은 출력에 없고, 강체 팁은 `rb<pid>_d*`로 나온다.
센서 단면력은 `gpu_secforc.csv`(`time_s,fx_N,fy_N,fz_N,fres_N`)로 나온다.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import RawResultRef
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.lsdyna.gpu_output import (
    DISP_MISSING_FLAG, GpuResultReader, parse_gpu_secforc)
from tests.unit.test_lsdyna_chit_deck import _case, _recipe

WD = "runs/r1/jobs/s.c0001.chit/attempt-0001"
N = 6
END = 2.6e-4


@pytest.fixture(scope="module")
def elastic():
    return _recipe(axis_force=None)                              # 기본: 알루미늄(탄성) 팁 + 센서 단면


@pytest.fixture(scope="module")
def rigid():
    return _recipe(tip=ImpactorSpec("rigid"), axis_force=None)


def _job(tmp_path, cols: str = "", vals=(), secforc: bool = True):
    t = np.linspace(0.0, END, N)
    head = "time_s,cycle,c1_fx,c1_fy,c1_fz,c1_CE" + cols
    rows = [head] + [",".join(f"{v:.8g}" for v in (ti, 10 * k, 0, 0, 0, 0, *(f(ti) for f in vals)))
                     for k, ti in enumerate(t)]
    wd = tmp_path / WD
    wd.mkdir(parents=True)
    (wd / "gpu_hist.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    if secforc:      # 단면 힘 −x(압축) → 하중 채널 +(section_sign = −1)
        sec = ["time_s,fx_N,fy_N,fz_N,fres_N"] + [f"{ti:.8g},{-10.0 * k:.8g},0.5,0,{10.0 * k:.8g}"
                                                 for k, ti in enumerate(t)]
        (wd / "gpu_secforc.csv").write_text("\n".join(sec) + "\n", encoding="utf-8")
    (wd / "deck_meta.json").write_text(json.dumps({"end_time_s": END}), encoding="utf-8")
    return GpuResultReader(LocalProjectFiles(tmp_path)), RawResultRef("r1.s.c0001.chit", WorkspaceRef(WD), ()), t


def test_parse_gpu_secforc_header_with_resultant():
    a = parse_gpu_secforc("time_s,fx_N,fy_N,fz_N,fres_N\n0,0,0,0,0\n1e-6,-1,2,3,3.7\n")
    assert a.tolist() == [[0, 0, 0, 0], [1e-6, -1, 2, 3]]
    with pytest.raises(MatfitError):
        parse_gpu_secforc("time_s,fx_N,fy_N\n0,0,0\n")


def test_elastic_tip_force_time_from_secforc_without_displacement(tmp_path, elastic):
    """탄성 팁(초기 속도) 변위는 GPU 출력에 없다 → 하중-시간만 읽고 하중-변위는 빼며 플래그를 단다."""
    mapping = chit_deck.output_mapping(_case(elastic), elastic.recipe)
    disp = next(c for c in mapping.channels if c.channel == "impactor_displacement")
    assert disp.source == "nodout" and disp.rigid_pid == 0
    reader, raw, t = _job(tmp_path)
    res = reader.read(raw, mapping)
    ft = res.curve("force_time")
    assert np.allclose(ft.x, t) and np.allclose(ft.y, 10.0 * np.arange(N))
    assert res.curve("force_displacement") is None
    assert DISP_MISSING_FLAG in res.quality_flags and res.termination == "normal"


def test_rigid_tip_displacement_from_rigid_body(tmp_path, rigid):
    mapping = chit_deck.output_mapping(_case(rigid), rigid.recipe)
    disp = next(c for c in mapping.channels if c.channel == "impactor_displacement")
    pid = disp.rigid_pid
    assert pid > 0 and (disp.component, disp.sign) == ("x", -1.0)           # 충격 축 −x
    reader, raw, t = _job(tmp_path, f",rb{pid}_dx,rb{pid}_dy,rb{pid}_dz",
                          (lambda ti: -20.0 * ti, lambda ti: 0.0, lambda ti: 0.0))
    res = reader.read(raw, mapping)
    fd = res.curve("force_displacement")
    assert np.allclose(fd.x, 20.0 * t) and np.allclose(fd.y, 10.0 * np.arange(N))
    assert DISP_MISSING_FLAG not in res.quality_flags


def test_missing_secforc_file_is_output_missing(tmp_path, elastic):
    mapping = chit_deck.output_mapping(_case(elastic), elastic.recipe)
    reader, raw, _ = _job(tmp_path, secforc=False)
    with pytest.raises(MatfitError) as e:
        reader.read(raw, mapping)
    assert e.value.code == ErrorCode.OUTPUT_MISSING and "gpu_secforc.csv" in e.value.message


def test_rcforc_force_still_read_when_no_section(tmp_path):
    """예전(rcforc 센서 접촉) 레시피: 하중은 c<i>, 변위 없으면 하중-시간만."""
    b = _recipe()
    mapping = chit_deck.output_mapping(_case(b), b.recipe)
    force = mapping.channels[0]
    assert force.source == "rcforc"
    reader, raw, t = _job(tmp_path, f",c{force.entity_id}_fx,c{force.entity_id}_fy,c{force.entity_id}_fz",
                          (lambda ti: 4.0e4 * ti, lambda ti: 0.0, lambda ti: 0.0), secforc=False)
    res = reader.read(raw, mapping)
    exp = force.sign * -4.0e4 * t                                            # master = −슬레이브
    assert np.allclose(res.curve("force_time").y, exp) and res.curve("force_displacement") is None
