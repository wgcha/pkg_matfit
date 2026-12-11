"""이슈 #15: MPP `binout`(LSDA)에서 rcforc·nodout 판독.

fixture `tests/fixtures/lsdyna/binout0000`은 LSTC LSDA 쓰기 코드(lasso-python `lsda_py3.Lsda`)로 만든 합성
파일이다: rcforc ids (109,109,9003,9003)·side (0,1,0,1), nodout ids (90000001, 90000002), 시각 3개,
두 번째 시각 뒤에 기호표가 나뉜다(flush).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping, RawResultRef
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.lsda import binout_nodout, binout_rcforc, read_lsda
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna"
BLOB = (FIX / "binout0000").read_bytes()
MAP = OutputMapping((ChannelMap("contact_force", "rcforc", 109, "x", 1.0),
                     ChannelMap("impactor_displacement", "nodout", 90000001, "x", -1.0)),
                    (("force_time", "time", "contact_force"),
                     ("force_displacement", "impactor_displacement", "contact_force")))


def test_read_tree_and_split_symbol_tables():
    tree = read_lsda([BLOB])
    assert tree["/rcforc/metadata/ids"].tolist() == [109, 109, 9003, 9003]
    assert {p for p in tree if p.startswith("/rcforc/d")} >= {"/rcforc/d000003/x_force"}


def test_rcforc_and_nodout_shapes():
    tree = read_lsda([BLOB])
    rc = binout_rcforc(tree)
    assert set(rc) == {("slave", 109), ("master", 109), ("slave", 9003), ("master", 9003)}
    assert rc[("master", 109)][:, 1].tolist() == [10.0, 20.0, 30.0]
    assert rc[("slave", 9003)][:, 3].tolist() == [0.25, 0.25, 0.25]
    nd = binout_nodout(tree)
    assert np.allclose(nd[90000001][:, 1], [-0.001, -0.002, -0.003])
    assert np.allclose(nd[90000002][:, 0], [0.0, 1e-6, 2e-6])


def test_reader_falls_back_to_binout(tmp_path):
    wd = tmp_path / "job"
    wd.mkdir()
    shutil.copy(FIX / "binout0000", wd / "binout0000")
    (wd / "deck_meta.json").write_text(json.dumps({"end_time_s": 2e-6}), encoding="utf-8")
    res = LsDynaResultReader(LocalProjectFiles(tmp_path)).read(RawResultRef("r.s.c0001.case_a", WorkspaceRef("job"), ()), MAP)
    ft = res.curve("force_time")
    assert ft.y.tolist() == [10.0, 20.0, 30.0] and res.termination == "normal"
    fd = res.curve("force_displacement")
    assert np.allclose(fd.x, [0.001, 0.002, 0.003])


def test_ascii_preferred_over_binout(tmp_path):
    wd = tmp_path / "job"
    wd.mkdir()
    (wd / "binout0000").write_bytes(b"\x08\x08\x08\x01\x01\x01\x00\x00garbage")   # 읽히면 실패할 파일
    shutil.copy(FIX / "rcforc", wd / "rcforc")
    shutil.copy(FIX / "rbdout", wd / "rbdout")
    m = OutputMapping((ChannelMap("punch_force", "rcforc", 3, "z", -1.0),
                       ChannelMap("punch_displacement", "rbdout", 103, "z", -1.0)),
                      (("force_displacement", "punch_displacement", "punch_force"),))
    res = LsDynaResultReader(LocalProjectFiles(tmp_path)).read(RawResultRef("r.s.c0001.a", WorkspaceRef("job"), ()), m)
    assert res.curve("force_displacement").y.tolist() == [0.0, 10.0, 20.0, 30.0, 40.0]


@pytest.mark.parametrize("blob", [b"", b"\x08\x03\x08\x01\x01\x01\x00\x00", BLOB[:200]])
def test_bad_or_truncated_binout(blob):
    with pytest.raises(MatfitError) as e:
        binout_rcforc(read_lsda([blob]))
    assert e.value.code == ErrorCode.OUTPUT_MISSING


def test_no_ascii_no_binout(tmp_path):
    (tmp_path / "job").mkdir()
    with pytest.raises(MatfitError) as e:
        LsDynaResultReader(LocalProjectFiles(tmp_path)).read(RawResultRef("r.s.c0001.a", WorkspaceRef("job"), ()), MAP)
    assert e.value.code == ErrorCode.OUTPUT_MISSING and "binout" in e.value.message
