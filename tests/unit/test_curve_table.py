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


# ---------------------------------------------------------------- 저장 빈도가 높은 기록

def test_repeated_x_from_fast_sampling_is_used_to_the_end():
    """앞의 몇 행이 모두 0이고 같은 변위가 여러 행 이어지는 기록."""
    t = np.linspace(0.0, 2.0, 5001)
    data = ("Stroke(mm),Load(N)\n" + "\n".join(f"{x:.3f},{50 * x:.4f}" for x in t) + "\n").encode()
    pv = ct.preview(data)
    assert not pv.issues and pv.trim.recommended_end_index == 5000 and pv.trim.n_raw == 5001
    curve, trim = ct.build_curve(data, pv.mapping, None, "ab" * 32, "r01")
    assert trim.end_index == 5000 and curve.x[-1] == 2.0 and curve.y[-1] == pytest.approx(100.0)
    assert curve.x.size > 4990 and any(h.startswith("x_order:") for h in curve.history)
    early, _ = ct.build_curve(data, pv.mapping, 2500, "ab" * 32, "r01")        # 끝점은 원본의 행 번호
    assert early.y[-1] == pytest.approx(50.0) and early.x[-1] == pytest.approx(1.0, abs=1e-3)


def test_failure_index_is_the_row_of_the_file():
    rows = [(0.0, 0.0)] * 3 + [(0.1 * i, 10.0 * i) for i in range(1, 11)] + [(1.1, 5.0)]
    pv = ct.preview(("Stroke,Load\n" + "\n".join(f"{x},{y}" for x, y in rows)).encode())
    assert pv.trim.failure_observed is True and pv.trim.failure_index == 12 and pv.y[12] == 100.0


def test_wrong_x_is_told():
    flat = ct.preview(b"Stroke,Load\n1,0\n1,2\n1,3\n1,4\n")
    assert flat.trim is None and "커지는 구간이 없습니다" in flat.issues[0].message
    down = b"Stroke,Load\n0,0\n-1,2\n-2,3\n-3,4\n"
    assert ct.preview(down).mapping.sign_x == -1.0 and ct.preview(down).trim is not None
    flipped = ct.preview(down, replace(ct.preview(down).mapping, sign_x=1.0))
    assert flipped.trim is None and "x 부호를 반전하세요" in flipped.issues[0].message
    with pytest.raises(MatfitError, match="x 부호를 반전하세요"):
        ct.build_curve(down, flipped.mapping, None, "", "r01")


def test_load_sign_ignores_a_long_rest():
    y = np.r_[np.full(300, 0.01), -np.linspace(0.0, 50.0, 100)]
    x = np.r_[np.zeros(300), np.linspace(0.0, 1.0, 100)]
    pv = ct.preview(("Stroke,Load\n" + "\n".join(f"{a},{b}" for a, b in zip(x, y))).encode())
    assert pv.mapping.sign_y == -1.0 and pv.trim is not None


# ---------------------------------------------------------------- 글자 인코딩·표 형식(MatNexus와 같은 규칙)

ROWS = "0,0\n0.1,5\n0.2,9\n0.3,14\n"


@pytest.mark.parametrize(("head", "codec", "encoding", "x_unit"), [
    ("Weg (mm),Kraft (N) ±1 %²\n", "cp1252", "cp1252", "mm"),
    ("Displacement (µm),Force (N)\n", "cp1252", "cp1252", "µm"),      # CP949로도 읽히지만 단위가 사라진다
    ("변위(mm),하중(N)\n", "cp949", "cp949", "mm"),
    ("변위(mm),하중(N)\n", "utf-16", "utf-16", "mm"),
    ("변위(mm),하중(N)\n", "utf-16-le", "utf-16", "mm"),
    ("변위(mm),하중(N)\n", "utf-8-sig", "utf-8", "mm"),
])
def test_encodings(head, codec, encoding, x_unit):
    s = ct.sniff_table((head + ROWS).encode(codec))
    m = ct.recommend_mapping(s)
    assert s.encoding == encoding and (m.x_unit, m.y_unit) == (x_unit, "N") and s.data.shape == (4, 2)
    assert bool(s.notes) == (encoding == "cp1252")


def test_utf8_with_a_broken_letter_keeps_the_units():
    """시험자 이름 한 글자가 상한 UTF-8: 다른 인코딩으로 내려가면 단위(µm)까지 깨진다."""
    good = "시험자,홍길동\n온도,23 °C\n변위 (µm),하중 (N)\n".encode()
    s = ct.sniff_table(good.replace("동".encode(), "동".encode()[:2] + b"?") + ROWS.encode())
    assert s.encoding == "utf-8" and s.header == ("변위 (µm)", "하중 (N)") and "1행" in s.notes[0]
    assert any(i.severity == "warning" for i in ct.preview(good.replace("동".encode(), "동".encode()[:2] + b"?") + ROWS.encode()).issues)


def test_bytes_of_no_known_encoding_are_still_read():
    s = ct.sniff_table(b"Operator \x81\x8d\x90\n" + b"Stroke (mm),Load (N)\n" + ROWS.encode())
    assert s.encoding == "latin-1" and s.header == ("Stroke (mm)", "Load (N)") and s.notes


def test_excel_file_is_refused_with_a_reason():
    with pytest.raises(MatfitError, match="CSV로 저장"):
        ct.sniff_table(b"PK\x03\x04" + bytes(100))


def test_units_in_their_own_row():
    """MatNexus가 읽는 인장시험 CSV 모양: 요약 → 이름 줄 → 단위 줄 → 수치."""
    text = ('"Specimen number",4\n"Operator","홍길동"\n\n"Test time","Standard travel","Standard force","Strain"\n'
            '"s","mm","kN","%"\n0,0,0,\n0.1,0.01,0.5,\n0.2,0.02,1.1,\n0.3,0.03,1.4,\n')
    s = ct.sniff_table(text.encode("cp949"))
    assert s.header == ("Test time [s]", "Standard travel [mm]", "Standard force [kN]", "Strain [%]")
    assert s.data.shape == (4, 4) and np.isnan(s.data[:, 3]).all()
    m = ct.recommend_mapping(s)
    assert (m.x_column, m.x_unit, m.y_column, m.y_unit) == ("Standard travel [mm]", "mm", "Standard force [kN]", "kN")
    assert ct.preview(text.encode()).trim.recommended_end_index == 3


def test_german_file_with_semicolons_and_decimal_commas():
    text = "Prüfer;Müller\nStandardweg;Standardkraft\nmm;N\n0,000;0,0\n0,125;1.234,5\n0,250;2.468,0\n0,375;3.100,25\n"
    s = ct.sniff_table(text.encode("cp1252"))
    m = ct.recommend_mapping(s)
    assert s.delimiter == ";" and (m.x_column, m.y_column, m.x_unit, m.y_unit) == ("Standardweg [mm]", "Standardkraft [N]", "mm", "N")
    assert s.data[:, 0].tolist() == [0.0, 0.125, 0.25, 0.375] and s.data[:, 1].tolist() == [0.0, 1234.5, 2468.0, 3100.25]


@pytest.mark.parametrize(("text", "last"), [
    ('Stroke,Load\n0.1,"900.5"\n0.2,"1,234.5"\n0.3,"2,000"\n', 2000.0),
    ("Stroke\tLoad\n0,1\t900,5\n0,2\t1234,5\n0,3\t2000,5\n", 2000.5),
    ("Stroke|Load\n0.1|900\n0.2|1,234\n0.3|2,000\n", 2000.0),
])
def test_commas_inside_numbers(text, last):
    s = ct.sniff_table(text.encode())
    assert s.data.shape == (3, 2) and s.data[-1].tolist() == [0.3, last]


def test_blank_cells_do_not_drop_the_row():
    s = ct.sniff_table(b",Stroke,Load,Note\n,0,0,\n,0.1,5,7\n,0.2,,\n,0.3,9,\n,0.4,11,\n")
    assert s.header == ("col1", "Stroke", "Load", "Note") and s.data.shape[0] in (4, 5)
    curve, _ = ct.build_curve(b",Stroke,Load,Note\n,0,0,\n,0.1,5,7\n,0.2,,\n,0.3,9,\n,0.4,11,\n", ct.recommend_mapping(s), None, "", "r")
    assert curve.x.tolist() == [0.0, 0.1, 0.3, 0.4] and curve.y.tolist() == [0.0, 5.0, 9.0, 11.0]


def test_second_table_is_not_joined():
    one = "Stroke (mm),Load (N)\n" + ROWS
    s = ct.sniff_table((one + "\n" + one).encode())
    assert s.data.shape == (4, 2) and "표가 2개" in s.notes[0]
    broken = ct.sniff_table(b"Stroke,Load\n0,0\n0.1,5\n#DIV/0!,#DIV/0!\n0.2,9\n")      # 값을 못 잰 줄은 표를 나누지 않는다
    assert broken.data.shape == (3, 2) and not broken.notes


def test_header_with_spaces_in_a_space_separated_file():
    s = ct.sniff_table(b"Time (ms)  Force (kN)\n0.0  0.0\n0.1  0.5\n0.2  0.9\n")
    m = ct.recommend_mapping(s, "time")
    assert s.header == ("Time(ms)", "Force(kN)") and (m.x_unit, m.y_unit) == ("ms", "kN")


def test_same_names_are_told_apart():
    s = ct.sniff_table(b"Load,Load,Stroke\n1,2,0\n3,4,1\n5,6,2\n")
    assert s.header == ("Load", "Load (2)", "Stroke")
