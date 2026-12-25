"""압축 시험 종류와 시험 플러그인(계약 stage29-compression §5.1·§6.1·§13): 설명서 값, C1에서는 기본 등록부에 없음(고정 장치로만
켬), 케이스 검사(레시피 반영·지그 덮어쓰기·충격체·위 평판 질량), 하중 설정, 지표, 목적·게이트 파일, 연결 어댑터의 칸."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application.compression_recipes import COMPRESSION_LINK, compression_recipe_hash
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, link_for
from ap_pkg_matfit.bootstrap import build_registry
from ap_pkg_matfit.domain.compression_spec import CompressionJig
from ap_pkg_matfit.domain.curves import ABSORBED_ENERGY
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.domain.test_kinds import BUILTIN_TEST_KINDS, COMPRESSION_STATIC, TEST_KINDS
from ap_pkg_matfit.domain.tests import auto_end_time_s
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.plugins.test_types.compression_static import JIG_PROFILES, CompressionStatic

LINKED = CaseSpec("cyl_1", "spec_cyl", COMPRESSION_STATIC.test_id, COMPRESSION_STATIC.default_jig, "front", None, "fit",
                  COMPRESSION_STATIC.load_defaults, test_recipe_id="comp_std--cyl", test_recipe_hash="a" * 64)


class _Clock:
    def now_utc(self) -> str:
        return "2026-12-24T00:00:00Z"


def paths(issues) -> list[str]:  # noqa: ANN001
    return [i.path for i in issues]


# ---------------------------------------------------------------- 설명서·등록

def test_the_kind_describes_a_static_compression_test():
    k = COMPRESSION_STATIC
    assert (k.test_id, k.label, k.family, k.model_tab, k.model_tab_label, k.input_panel, k.recipe_link) == (
        "compression.static@1", "준정적 압축", "compression", "compression", "압축", "compression", "compression")
    assert (k.jig_kind, k.default_jig, k.x_axis, k.rate, k.curve_label) == (
        "compression_platen", "jig.compression.std@1", "displacement", "static", "압축 F–δ")
    assert k.load_defaults == (("end_time", 0.03), ("velocity", 100.0)) and "mass" not in dict(k.load_defaults)
    assert k.fit_keys == (("static_e",), ("sigma_y", "etan")) and k.mass_scaling
    assert (k.objective, k.gate_profile, k.role_metric) == ("compression_curve_v1", "compression_qualification_v1", "max_load")
    assert "아래 평판(로드셀)" in k.data_note and "위 평판이 내려온 거리" in k.data_note
    assert k.end_time(0.0, 2.0, 100.0, 5.0) == pytest.approx(0.02)             # 끝 변위 / 속도(간극 없음)


def test_registered_by_default_from_c3():
    """C3(압축 탭)부터 기본 등록부에 있다: 내장 목록 끝(테이프 뒤), 연결 종류 끝, 시험 플러그인."""
    assert BUILTIN_TEST_KINDS[-2] is COMPRESSION_STATIC and TEST_KINDS.get(COMPRESSION_STATIC.test_id) is COMPRESSION_STATIC
    assert RECIPE_LINKS.get("compression") is COMPRESSION_LINK and link_for(LINKED) is COMPRESSION_LINK
    assert RECIPE_LINKS.kinds()[-1] == "compression"
    reg = build_registry(LocalProjectFiles(Path(".")), None, _Clock())        # type: ignore[arg-type]
    assert isinstance(reg.get("test", COMPRESSION_STATIC.test_id), CompressionStatic)


def test_the_fixture_turns_it_on_and_off(compression):
    assert TEST_KINDS.get(COMPRESSION_STATIC.test_id) is COMPRESSION_STATIC
    assert link_for(LINKED) is COMPRESSION_LINK and TEST_KINDS.by_jig_kind("compression_platen") is COMPRESSION_STATIC
    assert auto_end_time_s("compression_platen", 0.0, 1.5, 100.0, 0.0) == pytest.approx(0.015)
    reg = build_registry(LocalProjectFiles(Path(".")), None, _Clock())        # type: ignore[arg-type]
    assert isinstance(reg.get("test", COMPRESSION_STATIC.test_id), CompressionStatic)
    assert TEST_KINDS.ids()[:len(BUILTIN_TEST_KINDS)] == tuple(k.test_id for k in BUILTIN_TEST_KINDS)   # 기존 순서 그대로


def test_link_fields():
    link = COMPRESSION_LINK
    assert (link.kind, link.label, link.case_label, link.noun, link.id_field, link.hash_field) == (
        "compression", "압축 시험 레시피", "압축 케이스", "시편", "test_recipe_id", "test_recipe_hash")
    assert (link.builds_model, link.plan_field, link.recompute_end_time, link.auto_velocity, link.by_materials) == (
        True, "compression_recipes", True, False, True)
    assert link.rank_group(object()) == ""
    assert link.auto_load(None, None, replace(LINKED, load=(("end_time", 1.0), ("velocity", 50.0))), 2.0) == {
        "end_time": pytest.approx(0.04)}
    with pytest.raises(MatfitError) as e:
        link.auto_load(None, None, LINKED, 0.0)
    assert e.value.code is ErrorCode.INVALID_INPUT and "끝 변위는 0보다 커야" in e.value.message


def test_recipe_hash_holds_the_mesh_and_friction():
    base = compression_recipe_hash("p" * 64, CompressionJig())
    assert compression_recipe_hash("p" * 64, CompressionJig(friction_dynamic=0.1)) == base      # 같은 값이면 같은 해시
    assert compression_recipe_hash("p" * 64, CompressionJig(friction_static=0.2)) != base
    assert compression_recipe_hash("p" * 64, CompressionJig(friction_decay=0.5)) != base
    assert compression_recipe_hash("q" * 64, CompressionJig()) != base


# ---------------------------------------------------------------- 시험 플러그인

def test_a_linked_case_sets_up_a_pushed_test(compression):
    plugin = CompressionStatic()
    assert plugin.validate(LINKED) == ()
    setup = plugin.setup(LINKED)
    assert (setup.load.kind, setup.load.velocity_mm_s, setup.load.end_time_s) == ("prescribed_velocity", 100.0, 0.03)
    assert setup.load.impactor_mass_t is None and setup.load.dt2ms_s is None and setup.flexure is None
    assert setup.jig is JIG_PROFILES["jig.compression.std@1"] and setup.jig.initial_gap_mm == 0.0
    assert [(c.name, c.sampling_dt_s) for c in setup.output_request.channels] == [
        ("punch_force", pytest.approx(3e-5)), ("punch_displacement", pytest.approx(3e-5))]
    heavy = replace(LINKED, load=(*LINKED.load, ("dt2ms", -1e-7), ("mass", 2e-3)))
    load = plugin.setup(heavy).load
    assert (load.impactor_mass_t, load.dt2ms_s) == (2e-3, -1e-7)               # 위 평판 질량(D15)


@pytest.mark.parametrize(("change", "path", "text"), [
    ({"test_recipe_id": None, "test_recipe_hash": None}, "test_recipe_id", "압축 탭에서 [시험 레시피 확정]"),
    ({"jig_overrides": (("support_span_mm", 5.0),)}, "jig_overrides", "압축 탭의 시험 레시피에서 고치세요"),
    ({"impactor": ImpactorSpec("rigid")}, "impactor", "위 평판 질량은 하중 칸에"),
    ({"load": (("end_time", 0.03), ("mass", 0.0), ("velocity", 100.0))}, "load.mass", "위 평판 질량은 0보다 커야"),
    ({"load": (("end_time", 0.03),)}, "load.velocity", "필수 load 항목 누락"),
    ({"friction_static": 0.3}, "friction", "마찰"),
])
def test_case_checks(compression, change, path, text):
    issues = CompressionStatic().validate(replace(LINKED, **change))
    assert path in paths(issues)
    assert text in next(i.message for i in issues if i.path == path)
    with pytest.raises(MatfitError) as e:
        CompressionStatic().setup(replace(LINKED, **change))
    assert e.value.code is ErrorCode.INVALID_INPUT


def test_profile_metrics():
    p = CompressionStatic().profile(LINKED)
    assert (p.curve, p.curves, p.metrics) == ("force_displacement", ("force_displacement",),
                                              ("stiffness", "max_load", ABSORBED_ENERGY))


def test_objective_and_gate_files(tmp_path):
    cat = FileProfileCatalog(tmp_path, machine_optional=True)
    obj = cat.objective("compression_curve_v1")
    assert obj.curve == "force_displacement" and obj.stiffness_fraction == 0.2 and obj.min_overlap_fraction == 0.5
    assert [(m.name, m.weight, m.required_pct, m.challenge_pct) for m in obj.metrics] == [
        (n, 1.0, 10.0, 5.0) for n in ("stiffness", "max_load", "absorbed_energy")]
    gate = cat.gate("compression_qualification_v1", "stop")
    assert tuple(gate.required_metrics) == ("stiffness", "max_load", "absorbed_energy") and gate.max_rel_error_pct == 10.0
