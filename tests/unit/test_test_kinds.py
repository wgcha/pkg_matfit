"""시험 종류 설명서(TestKind) 카탈로그: 예전 하드코딩 목록·이름·기본값과 똑같은 값을 내는가(순수 리팩터 확인).

OLD_* 상수는 리팩터 전 코드(stage_page·test_data_page·project_service·fit_keys·model_editors·run_data·
recipe_compiler·solver provider)에 있던 값을 그대로 옮겨 둔 스냅샷이다."""
from __future__ import annotations

import math
import random

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.pipeline import material_rate
from ap_pkg_matfit.application.project_service import infer_tests
from ap_pkg_matfit.application.tape_fit import LABELS
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import (
    BUILTIN_TEST_KINDS, TAPE_IMPACT, TEST_KINDS, TestKind, TestKindCatalog, end_time_by_displacement,
)
from ap_pkg_matfit.domain.tests import auto_end_time_s
from ap_pkg_matfit.infrastructure.solvers.lsdyna.provider import LsDynaProvider
from ap_pkg_matfit.infrastructure.solvers.mock import MockSolverProvider
from ap_pkg_matfit.plugins.test_types import chit_impact, compact_impact, four_point, three_point
from ap_pkg_matfit.ui import fit_keys, run_data

# ---------------------------------------------------------------- 리팩터 전 상수(스냅샷)

OLD_TESTS = ("bending.3point@1", "bending.4point@1", "impact.compact@1", "impact.chit@1")
NEW_TESTS = ("tape.static@1", "tape.impact@1", "tape.shear@1",    # 리팩터 뒤에 더한 시험(맨 끝, 옛 목록의 순서와 값은 그대로)
             "compression.static@1", "compression.impact@1")     # 단계 29 C3: 준정적·충격 압축(같은 압축 탭)
OLD_JIG_BY_TEST = {"bending.3point@1": "jig.3pt.std@1", "bending.4point@1": "jig.4pt.std@1",
                   "impact.compact@1": "jig.impact.std@1", "impact.chit@1": "jig.chit@1"}
OLD_LOAD_DEFAULTS = {"bending": (("end_time", 0.015), ("velocity", 100.0)),
                     "impact": (("end_time", 0.001), ("mass", 1e-5), ("velocity", 1000.0)),
                     "chit": (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0))}
OLD_TEST_SHORT = {"bending.3point@1": "3점 굽힘", "bending.4point@1": "4점 굽힘",
                  "impact.compact@1": "소형 충격", "impact.chit@1": "CHIT 충격"}
OLD_TEST_DEFAULTS = {"bending": ("bending_stiffness_v1", "bending_qualification_v1"),
                     "impact": ("impact_curve_damage_v2", "impact_qualification_v1")}   # v2: 이슈 88
OLD_SUGGEST = {"bending": (("static_e",), ("sigma_y", "etan")),
               "impact": (("dynamic_e",), ("tens_stress", "tens_strain", "comp_pressure", "comp_strain"))}
OLD_MODEL_TESTS = {"bending": ("3점굽힘", "bending."), "impact": ("소형충격", "impact.")}
OLD_JIG_KINDS = (("3point", "three_point"), ("4point", "four_point"), ("chit", "chit_impact"),
                 ("impact", "compact_impact"))
OLD_ROLE_METRIC = {"bending": "max_load", "impact": "peak_force"}
OLD_JIG_GROUPS = {
    "3point": ("3점 굽힘 지그", (("support_span_mm", "지지 스팬 [mm]"), ("support_radius_mm", "지지 R [mm]"),
                             ("punch_radius_mm", "가압 R [mm]"), ("jig_length_mm", "지그 길이 [mm]"))),
    "4point": ("4점 굽힘 지그", (("support_span_mm", "지지 스팬 [mm]"), ("load_span_mm", "가압 스팬 [mm]"),
                             ("support_radius_mm", "지지 R [mm]"), ("punch_radius_mm", "가압 R [mm]"),
                             ("jig_length_mm", "지그 길이 [mm]"))),
    "impact": ("소형 충격 지그·충격체", (("punch_radius_mm", "충격체 반경 R [mm]"),
                                  ("support_span_mm", "지지 스팬 [mm]"), ("support_radius_mm", "지지 R [mm]"))),
}
# 예전 분기를 시험 ID 그대로 다시 쓴 것(비교 기준)
ODD_IDS = ("bending", "impact", "bending.3point@2", "impact.chit@2", "impact.other@1", "tension.uniaxial@1",
           "foo@1", "")


def _old_family(test: str) -> str:
    return "impact" if test.startswith("impact") else "bending"


def _old_curve_label(test_id: str) -> str:
    if test_id.startswith("bending"):
        return "굽힘 F–δ"
    if test_id.startswith("impact"):
        return "충격 F–t"
    return test_id.partition("@")[0]


def _old_old_jig_kind(test_id: str) -> str | None:
    return next((kind for token, kind in OLD_JIG_KINDS if token in test_id), None)


def _old_end_time(kind: str, x0: float, x1: float, v: float, gap: float) -> float:
    if kind in ("three_point", "four_point"):
        return x1 / v
    return 1.5 * (x1 - x0) + gap / v       # 충격: 해석 창 1.5배(이슈 88, 센서 전달 지연 여유)


# ---------------------------------------------------------------- 목록·이름·기본값

def test_builtin_order_and_ids_match_old_lists():
    now = OLD_TESTS + NEW_TESTS
    assert TEST_KINDS.ids() == now
    assert tuple(k.test_id for k in BUILTIN_TEST_KINDS) == now
    assert MockSolverProvider(None).capabilities().tests == now          # type: ignore[arg-type]
    assert LsDynaProvider(None, None).capabilities().tests == now        # type: ignore[arg-type]


@pytest.mark.parametrize("test_id", OLD_TESTS)
def test_descriptor_fields_match_old_constants(test_id):
    k = TEST_KINDS.require(test_id)
    fam = _old_family(test_id)
    assert k.label == OLD_TEST_SHORT[test_id]
    assert k.default_jig == OLD_JIG_BY_TEST[test_id]
    assert k.load_defaults == OLD_LOAD_DEFAULTS["chit" if test_id == "impact.chit@1" else fam]
    assert (k.objective, k.gate_profile) == OLD_TEST_DEFAULTS[fam]
    assert k.fit_keys == OLD_SUGGEST[fam]
    assert k.role_metric == OLD_ROLE_METRIC[fam]
    assert k.jig_kind == _old_old_jig_kind(test_id)
    tab = next(key for key, (_n, pre) in OLD_MODEL_TESTS.items() if test_id.startswith(pre))
    assert (k.model_tab, k.model_tab_label) == (tab, OLD_MODEL_TESTS[tab][0])
    assert k.x_axis == ("time" if test_id.startswith("impact.") else "displacement")
    assert k.rate == ("dynamic" if test_id.startswith("impact.") else "static")
    assert k.curve_label == _old_curve_label(test_id)
    # 예전 model_editors: "chit"이면 지그 칸 없음(하중은 소형충격 탭), 그 밖은 3point/4point/impact 묶음
    old_group = "" if "chit" in test_id else next(g for g in ("3point", "4point", "impact") if g in test_id)
    assert (k.input_panel == "chit") == ("chit" in test_id)
    assert ((k.jig_title, k.jig_fields) == OLD_JIG_GROUPS[old_group]) if old_group else not k.jig_fields
    assert k.elastic_jig == k.placement == (test_id == "bending.3point@1")
    assert k.impactor == (old_group == "impact")
    assert k.legacy == (test_id == "impact.compact@1")


def test_model_tabs_match_old_model_tests():
    assert TEST_KINDS.model_tabs() == (*((key, v[0]) for key, v in OLD_MODEL_TESTS.items()), ("tape", "테이프 정적"),
                                       ("tape_impact", "테이프 고속"), ("tape_shear", "테이프 고속 전단"),
                                       ("compression", "압축"))
    assert TEST_KINDS.model_tabs(include_legacy=True) == TEST_KINDS.model_tabs()


@pytest.mark.parametrize("test_id", OLD_TESTS + ODD_IDS)
def test_rules_by_test_id_match_old_branches(test_id):
    fam = _old_family(test_id)
    assert run_data.test_label(test_id) == _old_curve_label(test_id)
    assert TEST_KINDS.resolve(test_id).fit_keys == OLD_SUGGEST[fam]
    assert TEST_KINDS.resolve(test_id).role_metric == OLD_ROLE_METRIC[fam]
    assert (TEST_KINDS.resolve(test_id).objective, TEST_KINDS.resolve(test_id).gate_profile) == OLD_TEST_DEFAULTS[fam]
    want_tab = next((key for key, (_n, pre) in OLD_MODEL_TESTS.items() if test_id.startswith(pre)), None)
    if test_id not in ("bending", "impact"):           # 계열 이름만(접두 '.' 없음)은 진행 그림 기본값에서만 쓴다
        assert TEST_KINDS.model_tab_of(test_id) == want_tab
        assert material_rate(test_id) == ("dynamic" if test_id.startswith("impact.") else "static")


def test_fit_key_rules_match_old():
    class Opt:
        def __init__(self, key: str, base: bool) -> None:
            self.key, self.has_baseline, self.enabled = key, base, True

    names = ("static_e", "dynamic_e", "sigma_y", "etan", "swift_k", "tens_stress", "comp_strain", "rho")
    opts = [Opt(f"emc.{n}", b) for n in names for b in (True, False)]
    for test in OLD_TESTS + ODD_IDS:
        always, if_base = OLD_SUGGEST[_old_family(test)]
        want = tuple(o.key for o in opts if o.key.partition(".")[2] in always
                     or (o.key.partition(".")[2] in if_base and o.has_baseline))
        assert fit_keys.suggest_keys(test, opts) == want, test
        static = _old_family(test) == "bending"
        for n in names:
            w = fit_keys.identifiability_warning(test, f"emc.{n}")
            assert bool(w) == (n in (("dynamic_e", "tens_stress", "comp_strain", "sigma_y", "etan", "swift_k")
                                     if static else ("swift_k", "static_e"))), (test, n)


def test_auto_end_time_same_as_old_formulas():
    rnd = random.Random(7)
    for kind in ("three_point", "four_point", "compact_impact", "chit_impact"):
        for _ in range(50):
            x0, x1 = rnd.uniform(0, 1e-4), rnd.uniform(1e-3, 5.0)
            v, gap = rnd.uniform(1.0, 5000.0), rnd.uniform(0.0, 0.1)
            assert auto_end_time_s(kind, x0, x1, v, gap) == _old_end_time(kind, x0, x1, v, gap)
    with pytest.raises(MatfitError) as e:
        auto_end_time_s("nope", 0.0, 1.0, 1.0, 0.0)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_infer_tests_same_as_old():
    def old(ids, enabled):
        found = {k for k, (_n, pre) in OLD_MODEL_TESTS.items() if any(i.startswith(pre) for i in ids)}
        found |= set(enabled) & set(OLD_MODEL_TESTS)
        if ids and not found:                # 모르는 시험뿐인 프로젝트 = 전부
            return (*OLD_MODEL_TESTS, "tape", "tape_impact", "tape_shear", "compression")
        return tuple(k for k in OLD_MODEL_TESTS if k in found)             # 새 프로젝트 = 없음(화면이 묻는다)

    class M:
        def __init__(self, ids, enabled):
            self.cases = tuple(CaseSpec(f"c{i}", "s", t, "j", "front", None, "fit", ())  # type: ignore[arg-type]
                               for i, t in enumerate(ids))
            self.enabled_tests = enabled

    for ids in ((), ("bending.3point@1",), ("impact.compact@1",), ("impact.chit@1", "bending.4point@1"),
                ("foo@1",), ("impact.other@1",)):
        for enabled in ((), ("impact",), ("bending", "nope")):
            assert infer_tests(M(ids, enabled)) == old(ids, enabled), (ids, enabled)  # type: ignore[arg-type]


def test_validate_messages_unchanged():
    from ap_pkg_matfit.domain.tests import validate_case

    case = CaseSpec("c", "s", "bending.4point@1", "jig.4pt.std@1", "front", None, "fit",  # type: ignore[arg-type]
                    (("end_time", 1.0), ("velocity", 1.0)), span_offset_mm=1.0, support_material="steel")
    msgs = {i.path: i.message for i in validate_case(case, test_ref="bending.4point@1",
                                                       profiles=four_point.JIG_PROFILES, kind="four_point",
                                                       load_keys=("velocity", "end_time"))}
    assert msgs["bend_line"] == "굽힘선·스팬 이동은 bending.3point@1 케이스에서만 쓸 수 있다"
    assert msgs["support_material"] == "지그 탄성 재질은 bending.3point@1 케이스에서만 쓸 수 있다"


# ---------------------------------------------------------------- 플러그인과 설명서 정합

@pytest.mark.parametrize("mod,cls", [(three_point, three_point.ThreePointBending),
                                     (four_point, four_point.FourPointBending),
                                     (compact_impact, compact_impact.CompactImpact),
                                     (chit_impact, chit_impact.ChitImpact)])
def test_plugin_and_descriptor_agree(mod, cls):
    k = cls.kind
    assert TEST_KINDS.get(cls.test_ref) is k and k.test_id == cls.test_ref
    assert mod._KIND == k.jig_kind
    assert mod.JIG_PROFILES[k.default_jig].kind == k.jig_kind
    assert {key for key, _v in k.load_defaults} == set(mod._LOAD_KEYS)
    assert tuple(sorted(k.load_defaults)) == k.load_defaults           # CaseSpec.load처럼 키 정렬
    assert all(v > 0 and math.isfinite(v) for _key, v in k.load_defaults)


def test_templates_do_not_use_legacy_tests():
    legacy = {k.test_id for k in TEST_KINDS.all() if k.legacy}
    assert legacy == {"impact.compact@1"}
    for t in pt.list_templates():
        assert not {c.test_id for c in t.cases} & legacy, t.template_id
        assert not any(i in t.recipe_yaml for i in legacy), t.template_id


# ---------------------------------------------------------------- 카탈로그 동작

def _tension(**kw) -> TestKind:
    base = dict(test_id="tension.uniaxial@1", label="단축 인장", model_tab="tension", model_tab_label="인장",
                jig_kind="uniaxial_tension", default_jig="jig.tension.std@1", x_axis="displacement", rate="static",
                load_defaults=(("end_time", 0.01), ("velocity", 10.0)), end_time=end_time_by_displacement,
                curve_label="인장 F–δ", fit_keys=(("static_e",), ()), objective="bending_stiffness_v1",
                gate_profile="bending_qualification_v1", role_metric="max_load")
    base.update(kw)
    return TestKind(**base)  # type: ignore[arg-type]


def test_a_test_with_a_speed_choice_names_what_it_finds():
    """속도 고르기의 설명은 공용 문장에 이 이름을 넣어 만든다(`speed_plan.choice_note`)."""
    for k in TEST_KINDS.all():
        assert [bool(v) for v in (*k.speed_values, k.rate_name, k.rate_params)] == [k.rate_by_stage] * 4, k.test_id
        assert len(k.rate_labels) == len(k.rate_params), k.test_id
    names = dict(zip(TAPE_IMPACT.rate_params, TAPE_IMPACT.rate_labels))
    assert {k: v for k, v in LABELS.items() if k in names}.items() <= names.items()          # 재료 표와 같은 이름


def test_catalog_register_rules():
    cat = TestKindCatalog(BUILTIN_TEST_KINDS)
    cat.register(BUILTIN_TEST_KINDS[0])                     # 같은 설명서 다시 등록 = 그대로
    assert cat.ids() == OLD_TESTS + NEW_TESTS
    with pytest.raises(MatfitError) as e:
        cat.register(_tension(test_id="bending.3point@1"))
    assert e.value.code == ErrorCode.REGISTRY_CONFLICT
    with pytest.raises(MatfitError) as e:
        cat.register(_tension(test_id="Tension"))
    assert e.value.code == ErrorCode.INVALID_INPUT
    cat.register(_tension())
    assert cat.ids()[-1] == "tension.uniaxial@1"
    assert cat.model_tabs() == (("bending", "3점굽힘"), ("impact", "소형충격"), ("tape", "테이프 정적"),
                                ("tape_impact", "테이프 고속"), ("tape_shear", "테이프 고속 전단"), ("compression", "압축"),
                                ("tension", "인장"))
    assert cat.by_jig_kind("uniaxial_tension").test_id == "tension.uniaxial@1"
    assert cat.resolve("tension.other@1").test_id == "tension.uniaxial@1"
    assert cat.resolve("zzz@1").test_id == "bending.3point@1"          # 모르는 계열 = 첫 시험(기본)
    cat.register(_tension(test_id="drop.legacy@1", model_tab="drop", model_tab_label="낙하", legacy=True))
    assert ("drop", "낙하") not in cat.model_tabs() and ("drop", "낙하") in cat.model_tabs(include_legacy=True)
    assert "drop.legacy@1" in cat.ids() and "drop.legacy@1" not in cat.ids(include_legacy=False)
    cat.unregister("tension.uniaxial@1")
    cat.unregister("tension.uniaxial@1")                    # 없으면 그대로
    assert "tension.uniaxial@1" not in cat.ids()
    with pytest.raises(MatfitError) as e:
        cat.require("tension.uniaxial@1")
    assert e.value.code == ErrorCode.NOT_FOUND
