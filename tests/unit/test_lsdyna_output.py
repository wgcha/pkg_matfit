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
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader, parse_rbdout, parse_rcforc

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna"
BEND = OutputMapping((ChannelMap("punch_force", "rcforc", 3, "z", -1.0),
                      ChannelMap("punch_displacement", "rbdout", 103, "z", -1.0)),
                     (("force_displacement", "punch_displacement", "punch_force"),))


def _job(tmp_path, end_time=0.01, files=("rcforc", "rbdout"), extra: dict | None = None):
    wd = tmp_path / "job"
    wd.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copy(FIX / f, wd / f)
    (wd / "deck_meta.json").write_text(json.dumps({"end_time_s": end_time}), encoding="utf-8")
    for name, text in (extra or {}).items():
        (wd / name).write_text(text, encoding="utf-8")
    return LsDynaResultReader(LocalProjectFiles(tmp_path)), RawResultRef("r.s.c0001.case_a", WorkspaceRef("job"), ())


def test_parse_fixtures():
    rc = parse_rcforc((FIX / "rcforc").read_text(encoding="utf-8"))
    assert set(rc) == {("master", 1), ("slave", 1), ("master", 3), ("slave", 3), ("master", 4)}
    assert rc[("master", 3)].shape == (5, 4) and rc[("master", 3)][-1].tolist() == [0.01, 0.0, 0.0, -40.0]
    rb = parse_rbdout((FIX / "rbdout").read_text(encoding="utf-8"))
    assert set(rb) == {101, 103}
    assert rb[103][:, 0].tolist() == [0.0, 0.0025, 0.005, 0.0075, 0.01]
    assert rb[103][1].tolist() == [0.0025, 0.0, 0.0, -0.25]   # 다음 줄로 넘어간 displacements


def test_read_sign_and_force_displacement(tmp_path):
    reader, raw = _job(tmp_path)
    res = reader.read(raw, BEND)
    assert res.termination == "normal" and res.quality_flags == () and res.case_id == "case_a"
    fd = res.curve("force_displacement")
    assert fd.x_unit == "mm" and fd.y_unit == "N"
    assert fd.x.tolist() == [0.0, 0.25, 0.5, 0.75, 1.0]        # rbdout z × −1
    assert fd.y.tolist() == [0.0, 10.0, 20.0, 30.0, 40.0]      # rcforc master z × −1


def test_two_contacts_summed(tmp_path):
    reader, raw = _job(tmp_path)
    four = OutputMapping((ChannelMap("punch_force", "rcforc", 3, "z", -1.0),
                          ChannelMap("punch_force", "rcforc", 4, "z", -1.0),
                          ChannelMap("punch_displacement", "rbdout", 103, "z", -1.0)), BEND.curves)
    fd = reader.read(raw, four).curve("force_displacement")
    assert np.allclose(fd.y, [0.0, 12.0, 24.0, 36.0, 48.0])


def test_force_time_curve(tmp_path):
    reader, raw = _job(tmp_path)
    m = OutputMapping((ChannelMap("contact_force", "rcforc", 3, "z", -1.0),
                       ChannelMap("impactor_displacement", "rbdout", 103, "z", -1.0)),
                      (("force_time", "time", "contact_force"),
                       ("force_displacement", "impactor_displacement", "contact_force")))
    res = reader.read(raw, m)
    assert [n for n, _ in res.curves] == ["force_displacement", "force_time"]
    ft = res.curve("force_time")
    assert ft.x_unit == "s" and ft.x.tolist()[-1] == 0.01 and ft.y.tolist()[-1] == 40.0


def test_missing_channel_or_file(tmp_path):
    reader, raw = _job(tmp_path)
    m = OutputMapping((ChannelMap("punch_force", "rcforc", 9, "z", -1.0),
                       BEND.channels[1]), BEND.curves)
    with pytest.raises(MatfitError) as e:
        reader.read(raw, m)
    assert e.value.code == ErrorCode.OUTPUT_MISSING
    reader, raw = _job(tmp_path / "b", files=("rcforc",))
    with pytest.raises(MatfitError) as e:
        reader.read(raw, BEND)
    assert e.value.code == ErrorCode.OUTPUT_MISSING


def test_early_termination_flag(tmp_path):
    reader, raw = _job(tmp_path, end_time=0.02)
    res = reader.read(raw, BEND)
    assert res.termination == "error" and res.quality_flags == ("early_termination",)


def test_error_termination_is_numerical_failure(tmp_path):
    reader, raw = _job(tmp_path, extra={"messag": " *** E r r o r   t e r m i n a t i o n\n"})
    with pytest.raises(MatfitError) as e:
        reader.read(raw, BEND)
    assert e.value.code == ErrorCode.NUMERICAL_FAILURE
