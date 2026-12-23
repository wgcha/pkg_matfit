"""테이프 정적 시험의 실행 연결 가운데 순수 규칙(계약 stage27c-tape-tab §4): 빈 값 안내 글, 결과 요약의 운동 에너지 표시, 검증 묶음 소속,
굽힘 판정, 기본 시편 고르기, 리포트에 보이는 지표, 빈 `tape_recipes`가 계획 해시를 바꾸지 않는 것."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application.fit_advisor import _is_bending
from ap_pkg_matfit.application.project_service import ProjectManifest, _first_fit
from ap_pkg_matfit.application.publish_service import StageReport
from ap_pkg_matfit.application.recipe_compiler import RunPlan, in_comparison_set
from ap_pkg_matfit.domain import digest as D
from ap_pkg_matfit.domain.curves import MetricSummary
from ap_pkg_matfit.domain.energy_check import FLAG_NOTES
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, tape_package
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.objectives import ComparisonSet, Evaluation, MetricResult, RankEntry
from ap_pkg_matfit.domain.optimization import CandidateEvaluation
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_case import empty_value_text
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.infrastructure.reporting.render import _kpis, _shown_metrics

COUPON = default_coupon("dcb")
ARM, TAPE = COUPON.arm_material, COUPON.tape_material


@pytest.mark.parametrize("key,start", [
    (f"{TAPE}.coh_g2c", "테이프 재료의 파괴에너지 II가 비어 있습니다"), (f"{TAPE}.coh_t0", "테이프 재료의 수직 강도가 비어 있습니다"),
    (f"{TAPE}.coh_g1c", "테이프 재료의 파괴에너지 I이 비어 있습니다"), (f"{ARM}.static_e", "판 재료의 탄성계수가 비어 있습니다")])
def test_empty_value_says_what_and_where(key, start):
    text = empty_value_text(COUPON, key)
    assert text is not None and text.startswith(start) and "시편 설계 탭에서 넣으세요" in text
    assert ("DCB만 할 때는" in text) == key.endswith("coh_g2c")


@pytest.mark.parametrize("key", [f"{ARM}.coh_g2c", f"{ARM}.sigma_y", "other.static_e", f"{TAPE}.coh_fg1"])
def test_values_the_coupon_does_not_need_keep_the_usual_text(key):
    assert empty_value_text(COUPON, key) is None


def test_kinetic_energy_note_becomes_a_result_flag():
    assert D.case_flags("dcb_1", notes=("kinetic_energy_high",)) == ("KINETIC_ENERGY_HIGH:dcb_1",)
    assert D.case_flags("dcb_1", notes=("energy_unchecked", "other")) == D.case_flags("dcb_1") == ()
    assert "KINETIC_ENERGY_HIGH" in D.FLAG_NAMES and D.SUGGESTION_RULES["KINETIC_ENERGY_HIGH"]
    assert "kinetic_energy_high" in FLAG_NOTES


def _case(cid: str, test: str = "tape.static@1", role: str = "validation", group: str = "") -> CaseSpec:
    return CaseSpec(cid, "spec", test, "jig", "front", None, role, (), comparison_group=group)     # type: ignore[arg-type]


def _group(set_id: str, *labels: str) -> ComparisonSet:
    return ComparisonSet(set_id=set_id, condition_id="tape.static@1", metric="max_load", better="higher",
                         entries=tuple(RankEntry(n, 1.0, 1.0) for n in labels))


def test_check_group_membership():
    dcb = _group("role.tape.static@1/dcb", "dcb_1", "dcb_2")
    assert in_comparison_set(_case("dcb_1"), dcb) and not in_comparison_set(_case("enf_1"), dcb)
    assert not in_comparison_set(_case("dcb_1", role="fit"), dcb)
    plain = _group("role.bending.3point@1")                                # 묶음이 없는 시험은 예전 규칙
    assert in_comparison_set(_case("b", "bending.3point@1"), plain) and not in_comparison_set(_case("b"), plain)
    named = _group("holdout")
    assert in_comparison_set(_case("x", group="holdout"), named) and not in_comparison_set(_case("x"), named)


def test_only_bending_tests_use_bending_stiffness(tape_static):
    assert _is_bending("bending.3point@1") and not _is_bending("impact.compact@1")
    assert not _is_bending("tape.static@1")


def test_default_package_is_one_the_test_can_use(tape_static):
    pkg = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"),))
    coupon = tape_package("dcb", COUPON)
    m = ProjectManifest(1, "p", "p", "ton-mm-s-N-MPa", (coupon, pkg), (), (), ParameterSet.of({}), (), "mock_test")
    assert _first_fit(m, "bending.3point@1") is pkg and _first_fit(m, "tape.static@1") is coupon
    assert _first_fit(replace(m, packages=(pkg, coupon)), "tape.static@1") is coupon
    assert _first_fit(replace(m, packages=(pkg,)), "tape.static@1") is pkg     # 맞는 시편이 없으면 첫 PKG(컴파일이 알린다)


def test_plan_without_tape_recipes_keeps_its_hash():
    field = RunPlan.__dataclass_fields__["tape_recipes"]
    assert field.default == () and field.metadata.get(OMIT_DEFAULT) is True


def test_report_shows_absorbed_energy_instead_of_failure_values():
    ms = MetricSummary(35.0, 104.0, None, None, None, False)
    energy = MetricResult("absorbed_energy", "mJ", 700.0, 690.0, 1.4, "challenge_pass")
    ev = Evaluation("dcb_1", (energy,), 0.99, None, "evaluated", 0.01)
    best = CandidateEvaluation("c0001", "s", ParameterSet.of({}), ("j",), (ev,), "evaluated", 0.01)
    sums = (("dcb_1:observed", ms), ("dcb_1:simulated", ms))
    st = StageReport("s", None, best, (best,), sums, ())
    assert [(n, v) for n, _u, v in _shown_metrics(st, "dcb_1", "simulated", ms)] == [
        ("stiffness", 35.0), ("max_load", 104.0), ("absorbed_energy", 690.0)]
    assert "<h3>지표 · dcb_1</h3>" in _kpis(st) and "흡수 에너지" in _kpis(st)
    bend = replace(st, best=replace(best, evaluations=(replace(ev, metrics=()),)))
    assert "<h3>5대 지표 · dcb_1</h3>" in _kpis(bend) and "흡수 에너지" not in _kpis(bend)
