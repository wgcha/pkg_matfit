"""단계 22 K3 변수 추천 서비스(§7.6): Mock 실행 DOE → basis doe(표본 수 = A1 식별성 n), 실행 없음 → prior/rule,
카탈로그 규칙·고정값, 반복 곡선 잡음, 블록·가져온 PKG 플래그, 모니터 캐시. 값은 모두 합성."""
from __future__ import annotations

import json
import math
from dataclasses import replace

import pytest
import yaml

from ap_pkg_matfit.application.fit_advisor import NOTE_PRIOR, FitAdvisor, advisor_for
from ap_pkg_matfit.bootstrap import user_settings_dir
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Block, Layer
from ap_pkg_matfit.domain.knowledge import identify as I
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.run_view import last_box, last_optimizer_state
from tests.fixtures.make_project import make_project, submit_and_run

BEND = "bending.3point@1"
IMPACT = "impact.compact@1"
BEND_CASES = ("bend_a_front", "bend_a_rear")
STATIC = ("die.static_e", "emc.static_e")


def _json(adv: I.FitAdvice) -> str:
    return json.dumps(adv.as_json(), sort_keys=True, ensure_ascii=False)


@pytest.fixture(scope="module")
def lhs(tmp_path_factory):
    """lhs_search 두 Stage 실행(굽힘 12회, 충격 8회) 하나."""
    fx = make_project(tmp_path_factory.mktemp("lhs"), n_cases=2, budgets=(12, 8))
    app = fx.app()
    rid = submit_and_run(app, fx.recipe_path)
    return fx, app, rid


def test_lhs_run_doe_basis_matches_a1_identifiability_sample(lhs):
    fx, app, rid = lhs
    ident = app.run_reader.stage_digest(rid, "static_fit")["identifiability"]
    adv = advisor_for(app).advise_run(rid, "static_fit")
    assert adv.basis == "doe" and adv.estimate and adv.as_json()["estimate"] is True
    assert adv.n_samples == ident["n"] == 12 and ident["basis"] == "lhs_all"
    assert adv.budget == 12 and adv.r_eff == 1 and adv.cap == 1
    assert "bend_a_front:stiffness" in adv.features and "bend_a_rear:max_load" in adv.features
    # Mock 굽힘 강성 = 48·EI/L³: 두 탄성계수는 한 조합(EI)으로만 정해진다 → 함께 움직임, 몫이 큰 emc 하나만 fit
    assert [g.keys for g in adv.groups] == [STATIC] and adv.groups[0].gamma > I.GAMMA_MAX
    assert adv.keys_with("fit") == ("emc.static_e",)
    die = adv.key("die.static_e")
    assert die.action == "either" and die.reasons == ("COLLINEAR",)
    assert (die.fixed_value, die.fixed_source) == (1.3e5, "baseline")
    assert die.delta_ci is not None and adv.key("emc.static_e").cr < I.CR_MAX
    assert "DEFAULT_NOISE" in adv.flags                  # 반복 곡선 2개 < 3
    assert adv.notes[0] == f"실행 {rid} DOE 기준"
    # 같은 입력 → 같은 바이트(부트스트랩 시드 고정), 새 FitAdvisor로도 같다
    assert _json(adv) == _json(advisor_for(app).advise_run(rid, "static_fit"))
    # A1 식별성은 그대로(추가이지 대체 아님)
    assert app.run_reader.stage_digest(rid, "static_fit")["identifiability"] == ident


def test_doe_data_is_the_a1_sample(lhs):
    fx, app, rid = lhs
    d = app.run_reader.doe_data(rid, "static_fit")
    assert d.keys == STATIC and d.sample_basis == "lhs_all" and d.complete
    assert d.n == len(d.points) == len(d.evaluations) == len(d.candidate_ids) == 12
    assert d.box == {"die.static_e": (1.0e5, 1.6e5), "emc.static_e": (1.5e4, 2.5e4)} and d.search_box == {}
    assert all(len(evs) == 2 for evs in d.evaluations)
    with pytest.raises(MatfitError) as e:
        app.run_reader.doe_data(rid, "nope")
    assert e.value.code == ErrorCode.NOT_FOUND
    with pytest.raises(MatfitError) as e:
        app.run_reader.doe_data("run-missing", "static_fit")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_impact_stage_doe_and_errors(lhs):
    fx, app, rid = lhs
    fa = advisor_for(app)
    adv = fa.advise_run(rid, "impact_fit")
    assert adv.basis == "doe" and adv.n_samples == 8 and adv.keys_with("fit") == ("emc.dynamic_e",)
    val = next(s["stage_id"] for s in app.run_reader.run_status(rid)["stages"] if s["kind"] == "validate")
    for sid, code in ((val, ErrorCode.INVALID_INPUT), ("nope", ErrorCode.NOT_FOUND)):
        with pytest.raises(MatfitError) as e:
            fa.advise_run(rid, sid)
        assert e.value.code == code


def test_advise_plan_uses_most_recent_matching_run(lhs):
    fx, app, rid = lhs
    fa = advisor_for(app)
    adv = fa.advise_plan("static_fit", BEND, BEND_CASES, (*STATIC, "emc.sigma_y"), 40)
    assert adv.basis == "doe" and adv.n_samples == 12
    assert adv.notes[0] == f"최근 실행 {rid} DOE 기준"
    assert any(n.startswith("실행에 없는 변수 1개") for n in adv.notes)
    assert adv.keys_with("fit") == ("emc.static_e", "emc.sigma_y")
    assert adv.key("emc.sigma_y").reasons == ("NO_ESTIMATE",)
    assert [k.key for k in adv.keys] == [*STATIC, "emc.sigma_y"]          # 후보 순서 그대로
    # 같은 Stage지만 케이스 집합이 다르면 그 실행을 쓰지 않는다 → 사전 근거
    one = fa.advise_plan("static_fit", BEND, ("bend_a_front",), STATIC)
    assert one.basis == "prior" and one.n_samples == 0 and NOTE_PRIOR in one.notes


def test_monitor_advice_waits_for_complete_doe_and_caches(lhs):
    fx, app, rid = lhs
    fa = advisor_for(app)
    first = fa.monitor_advice(rid, "static_fit")
    assert first is not None and first.basis == "doe"
    assert fa.monitor_advice(rid, "static_fit") is first                 # (실행, Stage, 표본 수) 캐시
    assert fa.monitor_advice("run-missing", "static_fit") is None


def test_mixed_doe_and_prior_are_stacked_not_block_diagonal(tmp_path, lhs):
    """검증 지적 M1: 최근 실행이 die.static_e만 탐색(굽힘·충격 병렬)했고 계획 후보가 두 static_e 키일 때. DOE가 이미
    pkg_a 굽힘 강성을 쟀으므로 사전 행(pkg_a:bending_stiffness)을 더하지 않고, DOE 행이 emc 열을 적층 몫으로 채운다
    → Mock 굽힘(48EI/L³)처럼 한 방향: r_eff 1, γ = ∞, emc만 fit. DOE만·사전만과 같은 판정(예전 블록 대각은 둘 다 fit)."""
    fx = make_project(tmp_path, n_cases=2, budgets=(12, 8), parallel_impact=True)
    app = fx.app()
    rid = submit_and_run(app, fx.recipe_path)
    assert app.run_reader.doe_data(rid, "static_fit").keys == ("die.static_e",)
    fa = advisor_for(app)
    mixed = fa.advise_plan("static_fit", BEND, BEND_CASES, STATIC, 40)
    assert mixed.basis == "doe" and mixed.r_eff == 1 and mixed.cap == 1
    assert mixed.keys_with("fit") == ("emc.static_e",)
    die, emc = mixed.key("die.static_e"), mixed.key("emc.static_e")
    assert die.action == "either" and die.reasons == ("COLLINEAR",)
    assert [g.keys for g in mixed.groups] == [STATIC] and math.isinf(mixed.groups[0].gamma)
    assert "pkg_a:bending_stiffness" not in mixed.features                 # 같은 양 이중 계산 없음
    assert mixed.notes[0] == f"최근 실행 {rid} DOE 기준"
    assert any(n.startswith("실행에 없는 변수 1개") for n in mixed.notes)
    assert emc.share is not None and emc.delta_ci is None and die.delta_ci is not None and die.share is None
    assert _json(mixed) == _json(advisor_for(app).advise_plan("static_fit", BEND, BEND_CASES, STATIC, 40))
    _fx, app_l, _rid = lhs
    doe_only = advisor_for(app_l).advise_plan("static_fit", BEND, BEND_CASES, STATIC, 40)
    prior_only = fa.advise_plan("static_fit", BEND, ("bend_a_front",), STATIC, 40)
    assert (doe_only.basis, prior_only.basis) == ("doe", "prior")
    for other in (doe_only, prior_only):
        assert other.keys_with("fit") == mixed.keys_with("fit") and other.r_eff == 1
        assert [g.keys for g in other.groups] == [STATIC] and math.isinf(other.groups[0].gamma)


# ---------------------------------------------------------------- 실행 없음: prior / rule

def test_no_run_bending_prior_and_impact_rule(project):
    app = project.app()
    fa = advisor_for(app)
    adv = fa.advise_plan("static_fit", BEND, BEND_CASES, STATIC)
    assert adv.basis == "prior" and adv.n_samples == 0 and adv.features == ("pkg_a:bending_stiffness",)
    assert adv.notes == (NOTE_PRIOR,) and adv.budget is None
    die, emc = adv.key("die.static_e"), adv.key("emc.static_e")
    # 2층(die 0.2 mm·1.3e5 아래, emc 0.3 mm·2.0e4 위): 손계산 몫
    zn = (1.3e5 * 0.2 * 0.1 + 2.0e4 * 0.3 * 0.35) / (1.3e5 * 0.2 + 2.0e4 * 0.3)
    ei_die = 1.3e5 * (0.2 ** 3 / 12 + 0.2 * (0.1 - zn) ** 2)
    ei_emc = 2.0e4 * (0.3 ** 3 / 12 + 0.3 * (0.35 - zn) ** 2)
    assert emc.share == pytest.approx(ei_emc / (ei_die + ei_emc), rel=1e-12)
    assert die.share + emc.share == pytest.approx(1.0, rel=1e-12)
    assert emc.delta == pytest.approx(emc.share * math.log(2) / I.DEFAULT_NOISE, rel=1e-12)
    assert adv.keys_with("fit") == ("emc.static_e",) and die.reasons == ("COLLINEAR",)
    assert adv.flags == ("DEFAULT_NOISE",)
    imp = fa.advise_plan("impact_fit", IMPACT, ("impact_a_30", "impact_a_44"), ("emc.dynamic_e", "emc.tens_strain"),
                         10)
    assert imp.basis == "rule" and imp.r_eff == 0 and imp.cap == 1
    assert imp.keys_with("fit") == ("emc.dynamic_e",) and imp.key("emc.tens_strain").reasons == ("BUDGET",)
    assert imp.key("emc.tens_strain").fixed_value == 0.03                  # 기준값
    with pytest.raises(MatfitError) as e:
        fa.advise_plan("static_fit", BEND, BEND_CASES, STATIC, 0)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_replicate_noise_replaces_default(project):
    app = project.app()
    ps = app.project_service
    before = advisor_for(app).advise_plan("static_fit", BEND, BEND_CASES, STATIC)
    for cid in BEND_CASES:
        c = ps.dataset_curves(cid)[0]
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None, synthetic=True,
                            label=f"r{i + 1:02d}") for i, s in enumerate((0.9, 1.0, 1.1))]
        ps._register_dataset(cid, reps, BandSpec())
    after = advisor_for(app).advise_plan("static_fit", BEND, BEND_CASES, STATIC)
    assert "DEFAULT_NOISE" not in after.flags
    # 강성 CoV = std(0.9, 1.0, 1.1)/1 = 0.1 → σ가 5% → 10%, δ는 절반
    assert after.key("emc.static_e").delta == pytest.approx(0.5 * before.key("emc.static_e").delta, rel=1e-9)


def _user_catalog(families: dict) -> None:
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    data = {"schema": 1, "units": "ton-mm-s", "sources": {"syn_src": {"kind": "internal_test", "note": "합성"}},
            "families": families}
    (d / "catalog.local.yaml").write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


SYN = {"polymer.local_syn_k3": {
    "label_ko": "합성 수지(K3)", "aliases": ["syn_resin_k"],
    "params": {
        "static_e": {"typical": 2.0e4, "range": [1.0e4, 4.0e4], "limit": [5.0e3, 8.0e4], "limit_basis": "source",
                     "src": ["syn_src"]},
        "nu": {"typical": 0.3, "range": [0.28, 0.32], "limit": [0.1, 0.49], "limit_basis": "source",
               "src": ["syn_src"], "fix": "always"},
        "sigma_y": {"typical": 80.0, "range": [50.0, 120.0], "limit": [10.0, 300.0], "limit_basis": "source",
                    "src": ["syn_src"]}},
    "identifiable_by": {"tens_strain": [IMPACT]}}}


def test_catalog_rules_fixed_values_and_range_width(project):
    _user_catalog(SYN)
    app = project.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_k3"})
    fa = advisor_for(app)
    keys = (*STATIC, "emc.nu", "emc.tens_strain", "emc.sigma_y")
    adv = fa.advise_plan("static_fit", BEND, BEND_CASES, keys, 10)
    assert adv.key("emc.nu").action == "fix" and adv.key("emc.nu").reasons == ("RULE_FIX_ALWAYS",)
    assert (adv.key("emc.nu").fixed_value, adv.key("emc.nu").fixed_source) == (0.3, "baseline")
    ts = adv.key("emc.tens_strain")
    assert ts.action == "fix" and ts.reasons == ("NOT_IDENTIFIABLE_BY_TEST",)
    sy = adv.key("emc.sigma_y")                       # 기준값 없음 → 카탈로그 typical, 예산 10 → 1개만 fit
    assert sy.action == "either" and sy.reasons == ("BUDGET",) and (sy.fixed_value, sy.fixed_source) == (80.0, "catalog")
    emc = adv.key("emc.static_e")                     # w = 카탈로그 range의 ln 반폭 = ln 2(1e4~4e4)
    assert emc.delta == pytest.approx(emc.share * 0.5 * math.log(4.0) / I.DEFAULT_NOISE, rel=1e-12)
    # 충격 시험에는 identifiable_by 규칙이 맞다 → 고정 아님
    imp = fa.advise_plan("impact_fit", IMPACT, ("impact_a_30",), ("emc.tens_strain",))
    assert imp.key("emc.tens_strain").action == "fit"


class _Projects:
    """manifest만 바꿔 보이는 ProjectService 대역(나머지는 진짜)."""

    def __init__(self, real, manifest) -> None:
        self._real, self._m = real, manifest

    def load(self):
        return self._m

    def dataset_curves(self, case_id):
        return self._real.dataset_curves(case_id)


def test_block_and_imported_package_flags(project):
    app = project.app()
    m = app.project_service.load()
    pkg = m.packages[0]
    block = replace(pkg, layers=(Layer("die", 0.2, "die", block=0), Layer("emc", 0.3, "emc", block=1)),
                    blocks=(Block("base", 14.0, 2.0), Block("cap", 6.0, 2.0, 0, 0.0, 0.0)))
    fa = FitAdvisor(app.knowledge, _Projects(app.project_service, replace(m, packages=(block,))), app.run_reader)
    adv = fa.advise_plan("static_fit", BEND, BEND_CASES, STATIC)
    assert adv.basis == "prior" and "BLOCK_PKG_APPROX" in adv.flags
    assert adv.key("die.static_e").share + adv.key("emc.static_e").share == pytest.approx(1.0)
    imported = replace(pkg, kind="imported")
    fa = FitAdvisor(app.knowledge, _Projects(app.project_service, replace(m, packages=(imported,))), app.run_reader)
    adv = fa.advise_plan("static_fit", BEND, BEND_CASES, STATIC)
    assert adv.basis == "rule" and "NO_STACK" in adv.flags
    assert adv.keys_with("fit") == STATIC and all(k.reasons == ("NO_ESTIMATE",) for k in adv.keys)
    base = {k: v for k, v in m.baseline.as_dict().items() if k != "die.static_e"}   # 탄성계수 없음(카탈로그도 없음)
    fa = FitAdvisor(None, _Projects(app.project_service, replace(m, baseline=ParameterSet.of(base))), app.run_reader)
    adv = fa.advise_plan("static_fit", BEND, BEND_CASES, STATIC)
    assert adv.basis == "rule" and "NO_STACK" in adv.flags and any("die" in n for n in adv.notes)


# ---------------------------------------------------------------- adaptive_lhs: 첫 DOE 라운드·표본 부족

def test_adaptive_first_round_sample_and_insufficient_stage(tmp_path):
    from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import split_budget

    fx = make_project(tmp_path, n_cases=1, budgets=(20, 3), optimizer="adaptive_lhs@3")
    app = fx.app()
    rid = submit_and_run(app, fx.recipe_path)
    fa = advisor_for(app)
    ident = app.run_reader.stage_digest(rid, "static_fit")["identifiability"]
    adv = fa.advise_run(rid, "static_fit")
    assert adv.basis == "doe" and adv.n_samples == ident["n"] == split_budget(20)[0] - 1
    d = app.run_reader.doe_data(rid, "static_fit")
    assert d.sample_basis == "initial_doe" and d.complete
    # K1 판정 상자(`KnowledgeService._box`)는 공개 판독 doe_data의 마지막 탐색 상자 = run_view.last_box
    from ap_pkg_matfit.application.run_reader import _Checkpoints
    _jobs, last = app.run_reader._jobs(rid)
    want = last_box("static_fit", _Checkpoints(app.run_reader, rid, last))
    assert want and d.search_box == want and app.knowledge._box(rid, "static_fit") == want
    assert last_optimizer_state("static_fit", _Checkpoints(app.run_reader, rid, last)) is not None
    # 충격 Stage: 3회 → 표본 부족 → INSUFFICIENT_SAMPLES, 충격은 사전 근거가 없어 rule
    imp = fa.advise_run(rid, "impact_fit")
    assert imp.basis == "rule" and "INSUFFICIENT_SAMPLES" in imp.flags
    assert imp.n_samples < I.min_samples(1) and any(n.startswith("DOE 표본") for n in imp.notes)
    assert imp.keys_with("fit") == ("emc.dynamic_e",)
    assert fa.monitor_advice(rid, "impact_fit").basis == "rule"
