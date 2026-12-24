from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application import curve_table as ct
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError


def _rows(n=6, scale=1.0):
    return [(i * 0.1, 10.0 * i * scale) for i in range(n)]


def test_cp949_korean_header():
    text = "변위(mm),하중(N)\n" + "\n".join(f"{x},{y}" for x, y in _rows()) + "\n"
    data = text.encode("cp949")
    s = ct.sniff_table(data)
    assert s.encoding == "cp949" and s.delimiter == "," and s.header == ("변위(mm)", "하중(N)")
    assert s.data.shape == (6, 2) and not s.data.flags.writeable
    m = ct.recommend_mapping(s)
    assert m is not None and (m.x_column, m.y_column, m.x_kind, m.x_unit, m.y_unit) == (
        "변위(mm)", "하중(N)", "displacement", "mm", "N")


def test_utf8_bom_decodes_as_utf8():
    s = ct.sniff_table("﻿Stroke,Load\n0,0\n1,2\n2,3\n".encode("utf-8"))
    assert s.encoding == "utf-8" and s.header == ("Stroke", "Load")


def test_undecodable_bytes_rejected():
    with pytest.raises(MatfitError) as ei:
        ct.sniff_table(b"\xff\xfe\x81\x00\x80\xff\xff")
    assert ei.value.code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize("sep,name", [(",", ","), ("\t", "\t"), (" ", "whitespace"), ("   ", "whitespace")])
def test_delimiters(sep, name):
    text = f"Stroke{sep}Load\n" + "\n".join(f"{x}{sep}{y}" for x, y in _rows()) + "\n"
    s = ct.sniff_table(text.encode("utf-8"))
    assert s.delimiter == name and s.header == ("Stroke", "Load") and s.data.shape == (6, 2)


@pytest.mark.parametrize("head", ["Time (us)", "Time (µs)", "Time (\u03bcs)", "time_usec", "Time [microsec]", "Time (Microseconds)"])
def test_microsecond_headers_are_not_read_as_seconds(head):
    s = ct.sniff_table(f"{head},Load (N)\n0,0\n10,5\n20,9\n".encode())
    m = ct.recommend_mapping(s, "time")
    assert m is not None and (m.x_kind, m.x_unit) == ("time", "us")
    assert ct.convert_columns(s, m)[0] == pytest.approx([0.0, 1.0e-5, 2.0e-5])
    assert ct.convert_columns(s, replace(m, x_unit="μs"))[0][-1] == pytest.approx(2.0e-5)      # 에이전트가 기호로 준 단위


def test_header_units_kn_and_msec_conversion():
    text = "Time(msec),Load(kN)\n0,0\n1,0.5\n2,1.0\n3,1.5\n"
    s = ct.sniff_table(text.encode())
    m = ct.recommend_mapping(s, prefer_x="time")
    assert m is not None and (m.x_kind, m.x_unit, m.y_unit) == ("time", "ms", "kN")
    x, y = ct.convert_columns(s, m)
    assert x == pytest.approx([0, 1e-3, 2e-3, 3e-3]) and y == pytest.approx([0, 500, 1000, 1500])


def test_stroke_load_defaults_and_msec_alias_in_mapping():
    s = ct.sniff_table(b"Stroke,Load\n0,0\n1,2\n2,3\n")
    m = ct.recommend_mapping(s)
    assert m is not None and (m.x_unit, m.y_unit) == ("mm", "N")
    x, _ = ct.convert_columns(s, ct.TableMapping("Stroke", "Load", "time", "msec", "N"))
    assert x == pytest.approx([0, 1e-3, 2e-3])


def test_prefer_time_falls_back_to_displacement():
    s = ct.sniff_table(b"Stroke(mm),Load(N)\n0,0\n1,2\n2,3\n")
    m = ct.recommend_mapping(s, prefer_x="time")
    assert m is not None and m.x_kind == "displacement"
    assert ct.recommend_mapping(ct.sniff_table(b"a,b\n0,0\n1,2\n2,3\n")) is None


def test_negative_load_sets_sign():
    s = ct.sniff_table(b"Disp,Force\n0,0\n1,-2\n2,-5\n3,-6\n")
    m = ct.recommend_mapping(s)
    assert m is not None and m.sign_y == -1.0 and m.sign_x == 1.0
    _, y = ct.convert_columns(s, m)
    assert y.min() == 0 and y.max() == 6


def test_endcurve_and_comments():
    text = "$ comment\n# note\n*KEYWORD\nStroke,Load\n0,0\n1,2\n2,3\nendcurve\n0,9\n1,9\n2,9\n"
    s = ct.sniff_table(text.encode())
    assert s.stopped_at_endcurve and s.data.shape == (3, 2) and s.skipped_lines == 3


def test_endcurve_case_insensitive_whitespace_file():
    s = ct.sniff_table(b"0 0\n1 2\n2 3\nENDCURVE\n5 5\n6 6\n")
    assert s.stopped_at_endcurve and s.data.shape == (3, 2) and s.header == ("col1", "col2")


def test_monotonic_end_index():
    assert ct.monotonic_end_index(np.array([0, 1, 2, 2, 3])) == 2
    assert ct.monotonic_end_index(np.array([0, 1, 2, 3])) == 3
    assert ct.monotonic_end_index(np.array([1.0])) == 0


def _spec_curve(n=827):
    """명세 예: 824에서 피크 13.35 N, 825에서 4.34 N, 826부터 x 역전."""
    x = np.arange(n, dtype=float) * 0.001
    y = np.linspace(0.0, 13.35, 825)
    y = np.concatenate([y, [4.34, 3.0]])
    x[826] = x[825] - 0.0005
    lines = ["Stroke(mm),Load(N)"] + [f"{a:.6f},{b:.6f}" for a, b in zip(x, y)]
    return ("\n".join(lines) + "\n").encode()


def test_spec_example_recommended_end_and_failure():
    data = _spec_curve()
    s = ct.sniff_table(data)
    m = ct.recommend_mapping(s)
    assert m is not None and s.data.shape[0] == 827
    curve, trim = ct.build_curve(data, m, None, "ab" * 32, "r01")
    assert trim.recommended_end_index == 825 and trim.end_index == 825 and trim.n_raw == 827
    assert trim.failure_observed is True and trim.failure_index == 824
    assert curve.x.size == 826 and curve.y[-1] == pytest.approx(4.34)
    assert any(h.startswith("trim:0..825/827") for h in curve.history)
    assert any(h.startswith("decode:utf-8/,") for h in curve.history)
    assert curve.history[0].startswith("import:r01#" + "ab" * 6)

    curve2, trim2 = ct.build_curve(data, m, 824, "ab" * 32, "r01")
    assert curve2.x.size == 825 and trim2.failure_observed is not True


def test_end_index_validation():
    data = _spec_curve()
    m = ct.recommend_mapping(ct.sniff_table(data))
    for bad in (826, 1, 0, -1):
        with pytest.raises(MatfitError) as ei:
            ct.build_curve(data, m, bad, "00" * 32, "r01")
        assert ei.value.code == ErrorCode.INVALID_INPUT


def test_preview_full_and_trim():
    data = _spec_curve()
    pv = ct.preview(data)
    assert pv.mapping is not None and pv.x.size == 827 and pv.trim is not None
    assert pv.trim.recommended_end_index == 825 and pv.trim.failure_observed is True and not pv.issues


def test_preview_without_recommendation_reports_issue():
    pv = ct.preview(b"a,b\n0,0\n1,2\n2,3\n")
    assert pv.mapping is None and pv.trim is None and pv.issues
