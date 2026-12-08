import pytest

from ap_pkg_matfit.domain.curves import compute_instrument_qc, cov_percent


def test_cov_formula():
    r = cov_percent([100, 101, 99])
    assert r.status == "ok" and r.value_pct == pytest.approx(1.0)
    assert r.n == 3 and r.mean == pytest.approx(100.0)


def test_cov_undetermined():
    assert cov_percent([5.0]).status == "undetermined"
    assert cov_percent([5.0]).reason == "n<2"
    r = cov_percent([1.0, -1.0, 0.0])
    assert r.status == "undetermined" and r.value_pct is None


def test_qc_pass_fail_boundary():
    q = compute_instrument_qc("g", "stiffness", "N/mm", [100, 101, 99], ["a", "b", "c"])
    assert q.verdict == "pass" and q.cov_pct == pytest.approx(1.0)
    q = compute_instrument_qc("g", "f", "N", [100, 101.01, 98.99], [])
    assert q.verdict == "fail"
    assert q.source_refs == ()


def test_qc_undetermined():
    q = compute_instrument_qc("g", "f", "N", [100, 101], ["a"])
    assert q.verdict == "undetermined" and "n<3" in q.reason
    q = compute_instrument_qc("g", "f", "N", [0, 0, 0], [])
    assert q.verdict == "undetermined"
