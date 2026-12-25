"""충격 압축 시험 종류와 시험 플러그인(계약 stage29-compression §16.2·§16.3·§16.9): 설명서 값, 지그 종류로 두 시험이 갈림, 종료
시간 1.5배 식, C1과 같이 기본 등록부에 없음, 케이스 검사(질량 필수·0 이하·충격체·지그 덮어쓰기·레시피 없음), 처음 속도 하중,
지표·곡선, 목적·게이트 파일, 시험과 시편의 짝, 시험 ID 글이 정한 곳 밖에 없음."""
from __future__ import annotations

import math
import re
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application.compression_recipes import COMPRESSION_LINK, load_kind
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, link_for
from ap_pkg_matfit.bootstrap import build_registry
from ap_pkg_matfit.domain.compression_case import MASS_REQUIRED_MSG
from ap_pkg_matfit.domain.compression_spec import CompressionSpecimen
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (
    COMPRESSION_ONLY_MSG, COMPRESSION_TESTS, COMPRESSION_UNSUPPORTED_MSG, IMPORTED_UNSUPPORTED_MSG, TAPE_UNSUPPORTED_MSG,
    Layer, PackageSpec, compression_package, package_test_issue, tape_package,
)
from ap_pkg_matfit.domain.package_import import ImportedPackage
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.test_kinds import (
    BUILTIN_TEST_KINDS, COMPRESSION_IMPACT, COMPRESSION_STATIC, IMPACT_WINDOW_FACTOR, TEST_KINDS,
)
from ap_pkg_matfit.domain.tests import auto_end_time_s
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.plugins.test_types.compression_impact import JIG_PROFILES, CompressionImpact

SRC = Path(__file__).resolve().parents[2] / "src" / "ap_pkg_matfit"
LINKED = CaseSpec("cyl_hit", "spec_cyl", COMPRESSION_IMPACT.test_id, COMPRESSION_IMPACT.default_jig, "front", None, "fit",
                  COMPRESSION_IMPACT.load_defaults, test_recipe_id="comp_std--cyl", test_recipe_hash="a" * 64)


class _Clock:
    def now_utc(self) -> str:
        return "2026-12-24T00:00:00Z"


def paths(issues) -> list[str]:  # noqa: ANN001
    return [i.path for i in issues]


# ---------------------------------------------------------------- 설명서·등록

def test_the_kind_describes_an_impact_compression_test():
    k = COMPRESSION_IMPACT
    assert (k.test_id, k.label, k.family, k.model_tab, k.model_tab_label, k.input_panel, k.recipe_link) == (
        "compression.impact@1", "충격 압축", "compression", "compression", "압축", "compression", "compression")
    assert (k.jig_kind, k.default_jig, k.x_axis, k.rate, k.curve_label) == (
        "compression_impact", "jig.compression.impact@1", "time", "dynamic", "충격 압축 F–t")
    assert k.load_defaults == (("end_time", 1.5e-3), ("mass", 5.0e-3), ("velocity", 5000.0))
    assert k.fit_keys == (("sigma_y", "etan", "cs_c", "cs_p"), ()) and k.mass_scaling and not k.impactor and not k.legacy
    assert (k.rate_by_stage, k.rate_params, k.rate_base) == (True, ("cs_c", "cs_p"), "joint")       # 속도 고르기(§17, C3b)
    assert (k.objective, k.gate_profile, k.role_metric) == (
        "compression_impact_v1", "compression_impact_qualification_v1", "peak_force")
    assert "아래 평판(하중계)" in k.data_note and "가로축은 시간" in k.data_note and "다시 떨어져 부딪힌 하중은 빼세요" in k.data_note
    assert k.end_time(0.2e-3, 1.2e-3, 5000.0, 0.0) == pytest.approx(IMPACT_WINDOW_FACTOR * 1.0e-3)
    # 같은 탭의 준정적 시험은 표시 이름이 "준정적 압축", 탭 이름은 그대로 "압축"
    assert (COMPRESSION_STATIC.label, COMPRESSION_STATIC.model_tab, COMPRESSION_STATIC.model_tab_label) == (
        "준정적 압축", k.model_tab, k.model_tab_label)
    assert (load_kind(k), load_kind(COMPRESSION_STATIC)) == ("initial_velocity", "prescribed_velocity")


def test_registered_by_default_from_c3():
    """C3부터 기본 등록: 준정적 바로 뒤(내장 목록 맨 끝), 같은 연결, 시험 플러그인."""
    assert BUILTIN_TEST_KINDS[-1] is COMPRESSION_IMPACT and TEST_KINDS.get(COMPRESSION_IMPACT.test_id) is COMPRESSION_IMPACT
    assert link_for(LINKED) is COMPRESSION_LINK
    reg = build_registry(LocalProjectFiles(Path(".")), None, _Clock())        # type: ignore[arg-type]
    assert isinstance(reg.get("test", COMPRESSION_IMPACT.test_id), CompressionImpact)


def test_the_fixture_turns_on_both_tests_of_the_tab(compression):
    """지그 종류가 시험마다 하나라 지그 종류로 설명서를 찾는 곳(종료 시간 식·Mock 출력)이 둘을 가른다."""
    assert TEST_KINDS.by_jig_kind("compression_impact") is COMPRESSION_IMPACT
    assert TEST_KINDS.by_jig_kind("compression_platen") is COMPRESSION_STATIC
    assert auto_end_time_s("compression_impact", 0.0, 1.0e-3, 5000.0, 0.0) == pytest.approx(1.5e-3)
    assert auto_end_time_s("compression_platen", 0.0, 1.5, 100.0, 0.0) == pytest.approx(0.015)
    assert link_for(LINKED) is COMPRESSION_LINK and RECIPE_LINKS.get("compression") is COMPRESSION_LINK
    assert TEST_KINDS.model_tabs().count(("compression", "압축")) == 1                     # 탭은 하나
    reg = build_registry(LocalProjectFiles(Path(".")), None, _Clock())        # type: ignore[arg-type]
    assert isinstance(reg.get("test", COMPRESSION_IMPACT.test_id), CompressionImpact)
    assert TEST_KINDS.ids()[:len(BUILTIN_TEST_KINDS)] == tuple(k.test_id for k in BUILTIN_TEST_KINDS)


def test_link_takes_a_test_per_case():
    assert COMPRESSION_LINK.per_case_test and [k for k in RECIPE_LINKS.kinds() if RECIPE_LINKS.require(k).per_case_test] == [
        "compression"]                                                         # 다른 연결(굽힘·CHIT·테이프)은 그대로
    assert COMPRESSION_LINK.initial_gap(None, LINKED) == 0.0                   # type: ignore[arg-type]


# ---------------------------------------------------------------- 시험 플러그인

def test_a_linked_case_sets_up_an_initial_velocity(compression):
    plugin = CompressionImpact()
    assert plugin.validate(LINKED) == ()
    setup = plugin.setup(LINKED)
    assert (setup.load.kind, setup.load.velocity_mm_s, setup.load.end_time_s, setup.load.impactor_mass_t) == (
        "initial_velocity", 5000.0, 1.5e-3, 5.0e-3)
    assert setup.load.dt2ms_s is None and setup.flexure is None and setup.impactor is None
    assert setup.jig is JIG_PROFILES["jig.compression.impact@1"] and setup.jig.initial_gap_mm == 0.0
    assert setup.jig.kind == "compression_impact"
    assert [(c.name, c.sampling_dt_s) for c in setup.output_request.channels] == [
        ("contact_force", pytest.approx(1.5e-6)), ("impactor_displacement", pytest.approx(1.5e-6))]
    scaled = replace(LINKED, load=(*LINKED.load, ("dt2ms", -1e-8)))
    assert plugin.setup(scaled).load.dt2ms_s == -1e-8


def _without_mass(case: CaseSpec) -> CaseSpec:
    return replace(case, load=tuple((k, v) for k, v in case.load if k != "mass"))


@pytest.mark.parametrize(("change", "path", "text"), [
    ({"test_recipe_id": None, "test_recipe_hash": None}, "test_recipe_id", "압축 탭에서 [시험 레시피 확정]"),
    ({"jig_overrides": (("support_span_mm", 5.0),)}, "jig_overrides", "압축 탭의 시험 레시피에서 고치세요"),
    ({"impactor": ImpactorSpec("rigid")}, "impactor", "충격 압축의 위 평판은 강체입니다 — 질량은 하중 칸에 넣으세요"),
    ({"load": (("end_time", 1.5e-3), ("mass", 0.0), ("velocity", 5000.0))}, "load.mass", "위 평판 질량은 0보다 커야"),
    ({"load": (("end_time", 1.5e-3), ("mass", math.nan), ("velocity", 5000.0))}, "load.mass", "위 평판 질량은 0보다 커야"),
    ({"load": (("end_time", 1.5e-3), ("mass", 5e-3))}, "load.velocity", "필수 load 항목 누락"),
    ({"jig_profile_id": "jig.compression.std@1"}, "jig_profile_id", "알 수 없는 지그 프로필"),
    ({"friction_static": 0.3}, "friction", "마찰"),
])
def test_case_checks(compression, change, path, text):
    issues = CompressionImpact().validate(replace(LINKED, **change))
    assert path in paths(issues)
    assert text in next(i.message for i in issues if i.path == path)
    with pytest.raises(MatfitError) as e:
        CompressionImpact().setup(replace(LINKED, **change))
    assert e.value.code is ErrorCode.INVALID_INPUT


def test_mass_is_required(compression):
    issues = CompressionImpact().validate(_without_mass(LINKED))
    assert [(i.path, i.message) for i in issues] == [("load.mass", MASS_REQUIRED_MSG)]
    assert MASS_REQUIRED_MSG == "충격 압축에는 위 평판 질량이 필요합니다 — 케이스별 하중의 질량 [g]에 넣으세요"
    # 준정적 플러그인은 질량이 없어도 된다(강 밀도), 시험 ID가 다르면 공통 검사가 막는다
    assert "test_id" in paths(CompressionImpact().validate(replace(LINKED, test_id=COMPRESSION_STATIC.test_id)))


def test_profile_metrics():
    p = CompressionImpact().profile(LINKED)
    assert (p.curve, p.curves, p.metrics) == ("force_time", ("force_time", "force_displacement"),
                                              ("peak_force", "impulse", "rise_time", "contact_time", "loading_slope"))


def test_objective_and_gate_files(tmp_path):
    """F–t 시작점 맞춤, 파손 가중 0. 충격량은 재료가 아니라 입력(질량·속도)을 보아 가중 0이고 게이트에서만 본다."""
    cat = FileProfileCatalog(tmp_path, machine_optional=True)
    obj = cat.objective("compression_impact_v1")
    assert (obj.curve, obj.time_align, obj.onset_fraction, obj.min_overlap_fraction) == ("force_time", "onset", 0.05, 0.5)
    assert (obj.r2_weight, obj.failure_weight, obj.failure_required) == (0.5, 0.0, False)
    assert [(m.name, m.weight, m.required_pct, m.challenge_pct) for m in obj.metrics] == [
        ("peak_force", 1.0, 10.0, 5.0), ("contact_time", 1.0, 10.0, 5.0), ("loading_slope", 1.0, 10.0, 5.0),
        ("impulse", 0.0, 10.0, 5.0), ("rise_time", 0.0, 10.0, 5.0)]
    gate = cat.gate("compression_impact_qualification_v1", "stop")
    assert tuple(gate.required_metrics) == ("peak_force", "contact_time", "impulse")
    assert (gate.max_rel_error_pct, gate.min_r2, gate.require_failure_match) == (10.0, None, False)


# ---------------------------------------------------------------- 시험과 시편의 짝(§3.4 표의 충격 열)

def test_specimen_pairs_for_the_impact_test():
    test = COMPRESSION_IMPACT.test_id
    assert test in COMPRESSION_TESTS
    cyl = compression_package("cyl", CompressionSpecimen("cylinder", 10.0, 10.0, material="al"))
    layered = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    tape = tape_package("dcb", default_coupon("dcb"))
    imported = PackageSpec("imp", 10.0, 10.0, (), kind="imported", imported=ImportedPackage("x.k", "0" * 64, (), ()))

    def msg(pkg) -> str | None:  # noqa: ANN001
        issue = package_test_issue(pkg, test)
        return None if issue is None else issue.message

    assert msg(cyl) is None
    assert msg(layered) == COMPRESSION_ONLY_MSG
    assert msg(tape) == TAPE_UNSUPPORTED_MSG
    assert msg(imported) == IMPORTED_UNSUPPORTED_MSG                           # C4 전까지
    assert package_test_issue(cyl, "impact.chit@1").message == COMPRESSION_UNSUPPORTED_MSG     # type: ignore[union-attr]


# ---------------------------------------------------------------- 시험 ID로 가르지 않는다

def test_the_test_id_is_written_only_where_it_is_defined():
    """덱·Mock·연결 어댑터는 하중 계획 종류(`LoadSpec.kind`)와 설명서 칸으로 가른다: 시험 ID 글은 설명서와 짝 목록에만 있다."""
    pattern = re.compile(r"[\"']compression\.(impact|static)@1[\"']")        # 코드의 글자 값(설명 글·지그 프로필 ID는 빼고)
    found = sorted(p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if pattern.search(p.read_text(encoding="utf-8")))
    assert found == ["domain/geometry.py", "domain/test_kinds.py"]
