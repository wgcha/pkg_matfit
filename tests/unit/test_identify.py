"""단계 22 K3 변수 선택 계산(§7, `domain/knowledge/identify.py`): 굽힘 강성 몫, DOE 민감도, δ·γ·r_eff·탐욕 선택·cap·
Cramér–Rao·부트스트랩, 특징·잡음 규칙. 데이터는 모두 합성."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.digest import DigestThresholds
from ap_pkg_matfit.domain.knowledge import identify as I
from ap_pkg_matfit.domain.knowledge.stack import StackLayer, center_stack
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec

LN2 = math.log(2.0)


def _layer(m: str, t: float, z0: float, b: float = 1.0) -> StackLayer:
    return StackLayer(m, t, z0, b, 10.0)


def _doe(n: int, p: int, seed: int = 0) -> np.ndarray:
    """[-1, 1] 균등 합성 표본(LHS 대용)."""
    return np.random.default_rng(seed).uniform(-1.0, 1.0, size=(n, p))


# ---------------------------------------------------------------- 굽힘 강성 몫

def test_two_equal_layers_share_half_each_and_sum_to_one():
    sh = I.bending_shares((_layer("a", 1.0, 0.0), _layer("b", 1.0, 1.0)), {"a": 7.0, "b": 7.0})
    assert sh == pytest.approx({"a": 0.5, "b": 0.5}, rel=1e-12)
    assert sum(sh.values()) == pytest.approx(1.0, rel=1e-12)


def test_thin_outer_layer_matches_hand_calculation():
    # 손계산: 아래 h1=1, E1=1, 위 h2=0.1, E2=10(폭 1). EA = 1 + 1 = 2, z_n = (1·0.5 + 1·1.05)/2 = 0.775
    # EI1 = 1·(1/12 + 1·0.275²) = 0.0833333 + 0.075625 = 0.1589583
    # EI2 = 10·(0.001/12 + 0.1·0.275²) = 10·(0.0000833333 + 0.0075625) = 0.0764583
    # D = 0.2354167, s2 = 0.0764583/0.2354167 = 0.3247788
    sh = I.bending_shares((_layer("core", 1.0, 0.0), _layer("skin", 0.1, 1.0)), {"core": 1.0, "skin": 10.0})
    ei1 = 1.0 / 12 + 0.275 ** 2
    ei2 = 10.0 * (0.001 / 12 + 0.1 * 0.275 ** 2)
    assert sh["skin"] == pytest.approx(ei2 / (ei1 + ei2), rel=1e-12)
    assert sh["skin"] == pytest.approx(0.3247788, rel=1e-6)
    assert sum(sh.values()) == pytest.approx(1.0, rel=1e-12)


def test_shares_merge_same_material_and_width_counts():
    pkg = PackageSpec("syn", 10.0, 8.0, (Layer("L0", 0.3, "sub"), Layer("L1", 0.1, "die"), Layer("L2", 0.3, "sub")))
    sh = I.bending_shares(center_stack(pkg), {"sub": 2.0e4, "die": 1.3e5})
    assert set(sh) == {"die", "sub"} and sum(sh.values()) == pytest.approx(1.0, rel=1e-12)
    # 대칭 샌드위치: 가운데 die는 중립축 위 → 몫이 작다(h³/12 항만)
    d = 1.3e5 * 0.1 ** 3 / 12
    s = 2 * 2.0e4 * (0.3 ** 3 / 12 + 0.3 * 0.2 ** 2)
    assert sh["die"] == pytest.approx(d / (d + s), rel=1e-12)
    # 폭은 모든 층이 같으면 몫에 영향 없음
    wide = tuple(StackLayer(x.material, x.thickness, x.z_bottom, 3.0 * x.width, x.length) for x in center_stack(pkg))
    assert I.bending_shares(wide, {"sub": 2.0e4, "die": 1.3e5}) == pytest.approx(sh, rel=1e-12)


def test_missing_modulus_means_no_prior():
    assert I.bending_shares((_layer("a", 1.0, 0.0), _layer("b", 1.0, 1.0)), {"a": 1.0}) == {}
    assert I.bending_shares((), {"a": 1.0}) == {}
    assert I.bending_shares((_layer("a", 1.0, 0.0),), {"a": -1.0}) == {}


def test_prior_sensitivity_matches_draft_rule():
    """사전 S = s·w/σ, δ < 0.5 ⇔ s·(전폭 2w) < CoV(초안 규칙 s_i·Δ_i < CoV)."""
    shares = [{"a": 0.9, "b": 0.1}]
    S = I.prior_sensitivity(shares, ["a.static_e", "b.static_e"], {"a.static_e": LN2}, [0.05])
    assert S[0, 0] == pytest.approx(0.9 * LN2 / 0.05) and S[0, 1] == pytest.approx(0.1 * I.AUTO_HALF_WIDTH / 0.05)
    tiny = I.prior_sensitivity([{"a": 0.99, "b": 0.01}], ["a.static_e", "b.static_e"], {}, [0.05])
    d = I.importance(tiny)
    assert (d[1] < I.DELTA_MIN) == (0.01 * 2 * LN2 < 0.05)
    adv = I.advise(tiny, ["a.static_e", "b.static_e"], basis="prior")
    assert adv.key("b.static_e").action == "fix" and adv.key("b.static_e").reasons == ("INSENSITIVE",)
    assert adv.key("a.static_e").action == "fit" and adv.r_eff == 1


# ---------------------------------------------------------------- DOE 회귀·판정

def test_product_of_two_keys_is_collinear_and_only_one_selected():
    """y = θ1·θ2(로그 키) → ln y = ln θ1 + ln θ2: 두 열이 비례 → γ = ∞(> 10) 묶음, 한 키만 fit."""
    n, w = 24, LN2
    u = _doe(n, 3, seed=1)
    theta = np.exp(w * u)                                   # 로그 상자 [½, 2]의 점
    y = theta[:, 0] * theta[:, 1]
    flat = 1.0 + 1e-4 * u[:, 2]                             # 거의 평평한 특징(θ3에만 아주 약하게)
    z, logs = I.log_features(np.column_stack([y, flat]))
    assert logs == (True, True)
    fit = I.doe_sensitivity(z, u, [0.05, 0.05])
    assert fit.S[0, 0] == pytest.approx(w / 0.05, rel=1e-9) and fit.S[0, 1] == pytest.approx(w / 0.05, rel=1e-9)
    adv = I.advise(fit.S, ["m.t1", "m.t2", "m.t3"], budget=60)
    assert [g.keys for g in adv.groups] == [("m.t1", "m.t2")]
    assert adv.groups[0].gamma > I.GAMMA_MAX
    assert I.collinearity_index(fit.S, (0, 1)) > 10
    assert adv.keys_with("fit") == ("m.t1",)                # 동률은 앞 키
    assert adv.key("m.t2").action == "either" and adv.key("m.t2").reasons == ("COLLINEAR",)
    assert adv.key("m.t3").action == "fix" and adv.key("m.t3").reasons == ("INSENSITIVE",)
    assert adv.key("m.t3").delta < I.DELTA_MIN
    assert adv.r_eff == 1 and adv.cap == 1


def test_importance_gamma_cr_reff_closed_form():
    """다른 방법(정규방정식·고유값)으로 다시 계산해도 같다."""
    S = np.array([[3.0, 2.9, 0.1], [0.0, 1.0, 0.2], [0.5, 0.0, 0.0]])
    d = I.importance(S)
    assert d == pytest.approx(np.array([math.sqrt(9.25), math.sqrt(2.9 ** 2 + 1), math.sqrt(0.05)]), rel=1e-12)
    # γ 쌍: 열 정규화 후 2×2 Gram [[1, c], [c, 1]] → λ_min = 1 − |c|
    c = float(S[:, 0] @ S[:, 1]) / (d[0] * d[1])
    assert I.collinearity_index(S, (0, 1)) == pytest.approx(1.0 / math.sqrt(1.0 - abs(c)), rel=1e-9)
    # r_eff: SᵀS 고유값의 제곱근 ≥ 1인 개수
    ev = np.linalg.eigvalsh(S.T @ S)
    assert I.effective_rank(S) == int((np.sqrt(np.clip(ev, 0, None)) >= 1.0).sum())
    # CR: 정규방정식 (SᵀS)⁻¹ 대각
    F = S[:, :2].T @ S[:, :2]
    inv = np.linalg.solve(F, np.eye(2))
    assert I.cramer_rao(S, (0, 1)) == pytest.approx(np.sqrt(np.diag(inv)), rel=1e-12)


def test_greedy_order_follows_residual_norm():
    """열 피벗: 가장 큰 열 → 그 방향을 뺀 잔차가 큰 열 순서. 잔차 < 1이면 멈춘다."""
    S = np.array([[1.5, 0.0, 4.0, 3.9], [0.0, 2.0, 0.0, 0.3], [1.2, 0.0, 0.0, 0.0]])
    # 노름 4 → 2번. 잔차: 0번 (0, 0, 1.2), 1번 (0, 2, 0), 3번 (0, 0.3, 0) → 1번. 다음 0번(1.2 ≥ 1). 3번은 0 → 멈춤
    picked, over = I._greedy(S, [0, 1, 2, 3], cap=10)
    assert picked == [2, 1, 0] and over == []
    picked, over = I._greedy(S, [0, 1, 2, 3], cap=2)
    assert picked == [2, 1] and over == [0]                   # cap을 넘은 키(잔차 ≥ 1) = 예산 초과


def test_cap_formula_budget_and_auto():
    S = np.diag([5.0, 4.0, 3.0])                            # r_eff = 3, 서로 직교
    keys = ["a.x", "b.x", "c.x"]
    assert I.advise(S, keys, budget=None).cap == 3
    for budget, cap in ((5, 1), (19, 1), (20, 2), (30, 3), (100, 3)):
        adv = I.advise(S, keys, budget=budget)
        assert adv.cap == max(1, min(3, budget // I.EVALS_PER_KEY)) == cap
        assert len(adv.keys_with("fit")) == cap
        assert all(adv.key(k).reasons == ("BUDGET",) for k in adv.keys_with("either"))
    adv = I.advise(S, keys, budget=20)
    assert adv.keys_with("fit") == ("a.x", "b.x") and adv.key("c.x").action == "either"


def test_cramer_rao_pruning_keeps_at_least_one():
    """diag(4, 1.5): 둘 다 잔차 ≥ 1(r_eff = 2)로 골리지만 CR_b = 1/1.5 > 0.5 → b를 뺀다(POORLY_DETERMINED).
    하나만 남으면 CR > 0.5여도 그대로 둔다(1개까지)."""
    adv = I.advise(np.diag([4.0, 1.5]), ["m.a", "m.b"])
    assert adv.r_eff == 2 and adv.cap == 2
    assert adv.keys_with("fit") == ("m.a",) and adv.key("m.a").cr == pytest.approx(0.25)
    b = adv.key("m.b")
    assert b.action == "either" and b.reasons == ("POORLY_DETERMINED",) and b.cr is None
    one = I.advise(np.array([[1.5]]), ["m.a"])
    assert one.keys_with("fit") == ("m.a",) and one.key("m.a").cr == pytest.approx(1 / 1.5)
    # 상관된 둘(a = (3, 0), b = (2.9, 1)): b(노름 3.07)를 고르면 a의 잔차 0.98 < 1 → a는 약함
    corr = I.advise(np.array([[3.0, 2.9], [0.0, 1.0]]), ["m.a", "m.b"])
    assert corr.keys_with("fit") == ("m.b",) and corr.key("m.a").reasons == ("WEAK",)
    good = I.advise(np.diag([4.0, 3.0]), ["m.a", "m.b"])
    assert good.keys_with("fit") == ("m.a", "m.b")
    assert good.key("m.a").cr == pytest.approx(0.25) and good.key("m.b").cr == pytest.approx(1 / 3)


def test_effective_rank_counts_singular_values_above_noise():
    S = np.array([[2.0, 0.0], [0.0, 0.9]])
    assert I.effective_rank(S) == 1
    adv = I.advise(S, ["m.a", "m.b"])
    assert adv.r_eff == 1 and adv.keys_with("fit") == ("m.a",) and adv.key("m.b").reasons == ("WEAK",)


def test_rules_and_no_estimate_keys_share_budget():
    S = np.array([[3.0, 0.2]])
    adv = I.advise(S, ["m.e", "m.nu"], others=("m.sy", "m.et", "m.x"), rules={"m.x": "RULE_FIX_ALWAYS"},
                   budget=20, fixed={"m.nu": (0.3, "catalog"), "m.et": (100.0, "baseline")})
    assert adv.key("m.e").action == "fit"
    assert adv.key("m.nu").action == "fix" and adv.key("m.nu").fixed_value == 0.3
    assert adv.key("m.nu").fixed_source == "catalog"
    assert adv.key("m.sy").action == "fit" and adv.key("m.sy").reasons == ("NO_ESTIMATE",)
    assert adv.key("m.et").action == "either" and adv.key("m.et").reasons == ("BUDGET",)
    assert adv.key("m.et").fixed_value == 100.0
    assert adv.key("m.x").action == "fix" and adv.key("m.x").reasons == ("RULE_FIX_ALWAYS",)
    rule_only = I.advise(np.zeros((0, 0)), [], others=("m.a", "m.b"), budget=None, basis="rule")
    assert rule_only.keys_with("fit") == ("m.a", "m.b") and rule_only.r_eff == 0 and rule_only.cap == 0


def test_bootstrap_is_deterministic_bytes():
    u = _doe(30, 3, seed=4)
    noise = np.random.default_rng(5).normal(0, 0.02, size=(30, 2))
    z = np.column_stack([0.3 * u[:, 0] + 0.1 * u[:, 1], 0.2 * u[:, 2]]) + noise
    sig = [0.02, 0.02]

    def run() -> str:
        fit = I.doe_sensitivity(z, u, sig)
        boot = I.bootstrap_sensitivities(z, u, sig, seed=123)
        assert len(boot) == I.BOOTSTRAP_B == 200
        return json.dumps(I.advise(fit.S, ["m.a", "m.b", "m.c"], budget=50, bootstrap=boot).as_json(),
                          sort_keys=True)

    one, two = run(), run()
    assert one == two
    data = json.loads(one)
    assert data["estimate"] is True and all(k["delta_ci"] is not None for k in data["keys"])
    other = I.bootstrap_sensitivities(z, u, sig, seed=124)
    assert not np.array_equal(other[0], I.bootstrap_sensitivities(z, u, sig, seed=123)[0])


def test_bootstrap_instability_flag():
    """같은 크기의 두 키(한 특징) + 잡음 → 부트스트랩마다 고른 키가 바뀐다 → fit이던 키가 UNSTABLE."""
    n, sig = 40, 0.05
    u = _doe(n, 2, seed=7)
    z = np.column_stack([0.2 * u[:, 0] + 0.2 * u[:, 1] + np.random.default_rng(8).normal(0, sig, n)])
    fit = I.doe_sensitivity(z, u, [sig])
    boot = I.bootstrap_sensitivities(z, u, [sig], seed=9)
    plain = I.advise(fit.S, ["m.a", "m.b"])
    adv = I.advise(fit.S, ["m.a", "m.b"], bootstrap=boot)
    first = plain.keys_with("fit")
    assert len(first) == 1 and "BOOTSTRAP_UNSTABLE" in adv.flags
    assert adv.key(first[0]).action == "either" and adv.key(first[0]).reasons == ("UNSTABLE",)
    assert adv.keys_with("fit") == ()


def test_bootstrap_insensitive_near_threshold_is_unstable():
    """δ ≈ 0.47(< 0.5 → 둔감 고정)인데 부트스트랩 90% 분위 ≥ 0.5 → 고정 대신 UNSTABLE."""
    n, sig = 40, 0.05
    u = _doe(n, 1, seed=11)
    z = np.column_stack([0.4 * sig * u[:, 0] + np.random.default_rng(21).normal(0, 0.4 * sig, n)])
    fit = I.doe_sensitivity(z, u, [sig])
    assert I.importance(fit.S)[0] < I.DELTA_MIN
    adv = I.advise(fit.S, ["m.c"], bootstrap=I.bootstrap_sensitivities(z, u, [sig], seed=31))
    c = adv.key("m.c")
    assert c.action == "either" and c.reasons == ("UNSTABLE",) and "BOOTSTRAP_UNSTABLE" in adv.flags
    assert c.delta_ci[0] < c.delta < I.DELTA_MIN <= c.delta_ci[1]


def test_nonlinear_feature_flag_and_no_insensitive_fix():
    """z = u1²(대칭 곡률): 선형 R² ≈ 0, 잔차 ≫ σ → 비선형. 그 Stage는 둔감 고정을 하지 않는다."""
    u = np.column_stack([np.linspace(-1, 1, 21), np.random.default_rng(1).uniform(-1, 1, 21)])
    z = np.column_stack([u[:, 0] ** 2])
    fit = I.doe_sensitivity(z, u, [0.01])
    assert fit.nonlinear == (True,) and fit.r2[0] < I.NONLINEAR_R2 and fit.resid_ratio[0] >= I.NONLINEAR_RESID
    adv = I.advise(fit.S, ["m.a", "m.b"], allow_insensitive=False)
    assert adv.keys_with("fix") == ()
    lin = I.doe_sensitivity(np.column_stack([0.5 * u[:, 0]]), u, [0.01])
    assert lin.nonlinear == (False,) and lin.r2[0] == pytest.approx(1.0)
    const = I.doe_sensitivity(np.ones((21, 1)), u, [0.01])
    assert const.nonlinear == (False,) and np.allclose(const.S, 0.0)


# ---------------------------------------------------------------- 특징·잡음

def _ev(case: str, fm, **metrics) -> dict:
    return {"case_id": case, "failure_match": fm,
            "metrics": [{"name": k, "simulated": v, "observed": 2.0} for k, v in metrics.items()]}


def test_features_drop_non_finite_and_event_metrics():
    evs = [
        [_ev("c1", True, stiffness=1.0, failure_energy=5.0, max_load=None), _ev("c2", True, stiffness=2.0,
                                                                              failure_energy=1.0)],
        [_ev("c1", False, stiffness=1.1, failure_energy=6.0, max_load=3.0), _ev("c2", True, stiffness=2.2,
                                                                              failure_energy=1.5)],
    ]
    ft = I.doe_features(evs, ["c1", "c2"], ["stiffness", "max_load", "failure_energy"])
    assert ft.ids == ("c1:stiffness", "c2:stiffness", "c2:failure_energy")
    assert ft.excluded_event is True                    # c1 파손 여부가 표본 사이에서 바뀜 → c1:failure_energy 제외
    assert ft.values.shape == (2, 3) and ft.observed == (2.0, 2.0, 2.0)
    same = I.doe_features([[_ev("c1", True, stiffness=1.0)], [_ev("c1", True, stiffness=2.0)]], ["c1"],
                          ["stiffness"])
    assert same.excluded_event is False and same.ids == ("c1:stiffness",)


def test_log_transform_and_noise_rules():
    z, logs = I.log_features(np.array([[1.0, -1.0], [math.e, 2.0]]))
    assert logs == (True, False) and z[1, 0] == pytest.approx(1.0) and z[0, 1] == -1.0
    assert I.feature_noise(None, True, None) == (I.DEFAULT_NOISE, True)
    assert I.feature_noise(0.001, True, None) == (I.MIN_NOISE, False)             # 하한 1%
    assert I.feature_noise(0.03, False, -200.0) == (pytest.approx(6.0), False)    # CoV × |관측 평균|
    assert I.DEFAULT_NOISE == 0.05 and I.MIN_NOISE == 0.01


def test_normalize_points_log_and_linear():
    pts = [{"a": 1e3, "b": 0.1}, {"a": 1e4, "b": 0.3}, {"a": math.sqrt(1e7), "b": 0.2}]
    u = I.normalize_points(pts, ["a", "b"], {"a": (1e3, 1e4), "b": (0.1, 0.3)}, log_keys={"a"})
    assert u[:, 0] == pytest.approx([-1.0, 1.0, 0.0]) and u[:, 1] == pytest.approx([-1.0, 1.0, 0.0])
    lin = I.normalize_points(pts, ["a"], {"a": (1e3, 1e4)})
    assert lin[2, 0] == pytest.approx((math.sqrt(1e7) - 5500.0) / 4500.0)


# ---------------------------------------------------------------- 기준값 고정

def test_thresholds_match_digest_and_ui():
    from ap_pkg_matfit.ui.stage_model import EVALS_PER_VARIABLE

    thr = DigestThresholds()
    assert I.EVALS_PER_KEY == EVALS_PER_VARIABLE == 10
    assert (I.IDENT_MIN, I.IDENT_PER_KEY) == (thr.ident_min, thr.ident_per_key) == (8, 3)
    assert I.min_samples(2) == 8 and I.min_samples(3) == 9 and I.min_samples(5) == 15
    assert (I.DELTA_MIN, I.GAMMA_MAX, I.CR_MAX, I.BOOTSTRAP_B, I.STABLE_MIN) == (0.5, 10.0, 0.5, 200, 0.8)
    assert I.AUTO_HALF_WIDTH == pytest.approx(LN2)
    assert I.budget_cap(None) is None and I.budget_cap(9) == 1 and I.budget_cap(35) == 3


def test_as_json_marks_estimate_and_infinite_gamma_null():
    adv = I.advise(np.array([[1.0, 1.0], [2.0, 2.0]]), ["m.a", "m.b"], stage_id="s1", basis="doe", n_samples=9,
                   flags=("DEFAULT_NOISE", "INSUFFICIENT_SAMPLES", "DEFAULT_NOISE"))
    data = adv.as_json()
    assert data["estimate"] is True and data["groups"] == [{"keys": ["m.a", "m.b"], "gamma": None}]
    assert data["flags"] == ["INSUFFICIENT_SAMPLES", "DEFAULT_NOISE"]       # 어휘 순서, 중복 없음
    assert set(I.FLAG_KO) == set(I.FLAGS) and set(I.REASON_KO) == set(I.REASONS)
    with pytest.raises(ValueError):
        I.advise(np.zeros((1, 3)), ["m.a"])
