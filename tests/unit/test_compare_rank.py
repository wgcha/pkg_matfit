from ap_pkg_matfit.domain.objectives import ComparisonSet, RankEntry, compare_rank, is_tie


def cs(entries, tol=0.03):
    return ComparisonSet("g", "cond", "max_load", "higher",
                         tuple(RankEntry(*e) for e in entries), tie_tolerance=tol)


def test_agree_and_inversion():
    r = compare_rank(cs([("a", 100, 100), ("b", 200, 220), ("c", 300, 150)]))
    outcomes = {(p.a, p.b): p.outcome for p in r.pairs}
    assert outcomes[("a", "b")] == "agree"
    assert outcomes[("a", "c")] == "agree"
    assert outcomes[("b", "c")] == "inversion"
    assert r.comparable_pairs == 3 and r.inversions == 1 and r.status == "evaluated"


def test_tie_boundary():
    assert is_tie(100, 97, 0.03)
    assert not is_tie(100, 96.9, 0.03)
    assert is_tie(0, 0, 0.03)
    r = compare_rank(cs([("a", 100, 100), ("b", 97, 120)]))
    assert r.pairs[0].outcome == "tie" and r.ties == 1
    assert r.status == "not_evaluated"
    r = compare_rank(cs([("a", 100, 100), ("b", 96.9, 80)]))
    assert r.pairs[0].outcome == "agree" and r.comparable_pairs == 1


def test_simulated_tie():
    r = compare_rank(cs([("a", 100, 100), ("b", 200, 98)]))
    assert r.pairs[0].outcome == "tie"


def test_undetermined():
    r = compare_rank(cs([("a", 100, None), ("b", 200, 220)]))
    assert r.undetermined == 1 and r.status == "not_evaluated" and r.comparable_pairs == 0


def test_tie_boundary_float_rounding_and_lower_direction():
    # 1.0 vs 0.97: 부동소수 결과 0.030000000000000027 도 경계 포함이어야 한다
    assert is_tie(1.0, 0.97, 0.03) and is_tie(0.97, 1.0, 0.03)
    assert not is_tie(1.0, 0.969, 0.03)
    r = ComparisonSet("g", "c", "rise_time", "lower",
                      (RankEntry("a", 1.0, 2.0), RankEntry("b", 2.0, 1.0)))
    assert compare_rank(r).inversions == 1
