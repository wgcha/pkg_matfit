"""단계 39: 취성 재료 모델 '탄성+파단(취성)' — 소성 없이 강도에서 깨지고, 다른 값은 적혀 있어도 쓰지 않는다(계약 stage39).
값은 모두 지어낸 값."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from ap_pkg_matfit.application import example_loads as EX
from ap_pkg_matfit.application.project_service import fit_key_conflicts
from ap_pkg_matfit.domain import material_modes as MM
from ap_pkg_matfit.domain.cohesive import COHESIVE
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import LAYER_MATERIAL_MODES, material_modes
from ap_pkg_matfit.domain.goal_advice import used_material_names
from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.history import hardening_of
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import KW_001, KW_EROSION, Mat024ErosionEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.ui.fit_keys import key_caution, recommended_keys
from tests.fixtures.lsdyna_cases import BASE, card_ctx
from tests.fixtures.make_project import BASELINE, make_project
from tests.unit.test_mock_chit import _d, _ft, _nofail
from tests.unit.test_name_matching import CAT, SPECS

BRITTLE = (("die", MM.BRITTLE),)
STRONG = {**BASE, "die.tens_stress": 310.0}
LEFT = {"die.sigma_y": 300.0, "die.etan": 100.0, "die.tens_strain": 0.05, "die.comp_strain": 0.1, "die.cs_c": 1e3, "die.cs_p": 4.0}


def die_fields(values: dict[str, float], modes=BRITTLE, rate: str = "dynamic") -> dict[str, float]:
    return dict(PlasticErosion().resolve(ParameterSet.of(values), modes, rate).materials[0].fields)


def card(values: dict[str, float], modes) -> str:
    return Mat024ErosionEncoder().encode(PlasticErosion().resolve(ParameterSet.of(values), modes), card_ctx()).text


# ---------------------------------------------------------------- 규칙과 카드

def test_the_rule_of_each_mode() -> None:
    names = ("rho", "nu", "static_e", "dynamic_e", "sigma_y", "etan", "swift_k", "cs_c", *MM.FAILURE_PARAMS, "coh_t0", "ball_fill")
    used = {m: {n for n in names if MM.mode_uses(m, n)} for m in (*LAYER_MATERIAL_MODES, COHESIVE)}
    assert used["brittle"] == {"rho", "nu", "static_e", "dynamic_e", "tens_stress", "comp_pressure"}
    assert used["elastic"] == {"rho", "nu", "static_e", "dynamic_e"}
    assert used["plastic"] == set(names) - {*MM.FAILURE_PARAMS, "coh_t0", "ball_fill"}
    assert used["auto"] == used["plastic_erosion"] == set(names) - {"coh_t0", "ball_fill"}
    assert used["ball_layer"] == {"rho", "nu", "static_e", "ball_fill"}
    assert "coh_t0" in used[COHESIVE] and "tens_stress" not in used[COHESIVE]
    assert set(MM.MODE_KO) == {*LAYER_MATERIAL_MODES, COHESIVE}


def test_strength_is_the_only_failure_value_and_leftovers_are_ignored() -> None:
    fields = die_fields(STRONG)
    assert fields["sigp1"] == 310.0 and not {"sigy", "etan", "mxeps", "mneps", "mxpres"} & set(fields)
    assert die_fields({**STRONG, **LEFT}) == fields
    assert die_fields({**STRONG, "die.comp_pressure": 900.0}) == {**fields, "mxpres": 900.0}
    assert die_fields({**STRONG, "die.dynamic_e": 1.5e5})["e"] == 1.5e5
    assert die_fields({**STRONG, "die.dynamic_e": 1.5e5}, rate="static")["e"] == BASE["die.static_e"]


def test_same_card_as_auto_with_the_same_values() -> None:
    text = card(STRONG, BRITTLE)
    assert text == card(STRONG, ()) and [ln for ln in text.splitlines() if ln.startswith("*")] == [KW_001, KW_EROSION, KW_001]
    back = next(c for c in LsDynaMaterialCardReader().split(text.encode("utf-8"), "out.k") if c.title == "die")
    assert (back.status, back.mode, dict(back.values)["tens_stress"]) == ("value", "auto", 310.0)     # 가져온 카드는 전처럼 읽는다


def test_missing_strength_is_told() -> None:
    with pytest.raises(MatfitError) as e:
        PlasticErosion().resolve(ParameterSet.of({**BASE, "die.tens_strain": 0.05}), BRITTLE)
    assert e.value.code == ErrorCode.INVALID_INPUT and [i.path for i in e.value.issues] == ["die.tens_stress"]
    assert "탄성+파단(취성)" in e.value.issues[0].message


# ---------------------------------------------------------------- 피팅 변수

def _brittle_project(tmp_path: Path):
    app = make_project(tmp_path, validation=False).app()
    ps = app.project_service
    pkg = ps.load().package("pkg_a")
    ps.update_package(dataclasses.replace(pkg, layers=(pkg.layers[0], dataclasses.replace(pkg.layers[1], material_model="brittle"))))
    m = ps.load()
    ps.save(dataclasses.replace(m, baseline=ParameterSet.of({**BASELINE, "emc.sigma_y": 80.0, "emc.tens_stress": 90.0})))
    return ps


def test_fit_key_choices(tmp_path: Path) -> None:
    ps = _brittle_project(tmp_path)
    assert material_modes(ps.load().package("pkg_a")) == (("emc", "brittle"),)

    def choices(role: str, test: str | None = None) -> dict[str, str]:
        return {o.key: o.reason for o in ps.fit_key_options(role, "pkg_a", test)}
    bend = choices("static", "bending.3point@1")
    assert bend["emc.static_e"] == bend["emc.tens_stress"] == ""
    assert "정적 결과 확정 뒤" in bend["die.tens_stress"] and "정적 결과 확정 뒤" in bend["emc.comp_pressure"]      # 다른 모델은 그대로
    assert bend["emc.sigma_y"] == bend["emc.tens_strain"] == bend["emc.swift_k"] == MM.BRITTLE_UNUSED
    assert "확정 뒤" in choices("static", "compression.static@1")["emc.tens_stress"]                   # 눌러서는 인장으로 깨지지 않는다
    hit = choices("dynamic", "impact.chit@1")
    assert hit["emc.dynamic_e"] == hit["emc.tens_stress"] == hit["emc.comp_pressure"] == ""
    assert hit["emc.tens_strain"] == MM.BRITTLE_UNUSED
    # 굽힘에서는 처음부터 체크하지 않고 주의를 보인다. 충격 단계는 값이 있으면 전처럼 권한다
    assert "emc.tens_stress" not in recommended_keys("bending.3point@1", ps.fit_key_options("static", "pkg_a", "bending.3point@1"))
    assert "요소 크기" in key_caution("bending.3point@1", "emc.tens_stress").text
    assert "emc.tens_stress" in recommended_keys("impact.chit@1", ps.fit_key_options("dynamic", "pkg_a", "impact.chit@1"))


def test_unused_keys_conflict() -> None:
    got = fit_key_conflicts(PlasticErosion(), ParameterSet.of(STRONG), dict(BRITTLE), [*LEFT, "die.tens_stress"], {
        **LEFT, "die.tens_stress": 300.0})
    assert got == dict.fromkeys(LEFT, MM.BRITTLE_UNUSED)


# ---------------------------------------------------------------- 재료 추천·기록·제안·예제

def test_proposal_keeps_to_the_values_of_the_mode() -> None:
    fam = next(f for f in CAT.families if f.param("sigma_y") is not None and f.param("tens_stress") is None)
    got = P.propose_for(P.MaterialInput("x", ("x",), (), (("sigma_y", 50.0),), frozenset(), "brittle"), fam.family_id, CAT, SPECS)
    assert {v.param for v in got.values} <= set(MM.BRITTLE_PARAMS) and got.clears == ()
    assert any("tens_stress" in n and "직접 넣으세요" in n for n in got.notes)


def test_history_and_goal_rules() -> None:
    assert hardening_of("brittle", ("sigma_y", "etan")) == "none"
    assert used_material_names(("a",), {"a": "brittle"}, ("a.sigma_y", "a.tens_strain", "a.tens_stress")) == {"tens_stress"}


def test_example_data_uses_the_strength(tmp_path: Path) -> None:
    ps = _brittle_project(tmp_path)
    m = ps.load()
    pkg = m.package("pkg_a")
    # 남아 있는 파단변형률은 정답이 되지 않는다
    assert EX._chit_break(dict(EX._movable(m, pkg, m.baseline.as_dict()))["emc"]) == {"tens_stress": pytest.approx(90.0 * 1.15)}
    none = dataclasses.replace(m, baseline=ParameterSet.of({k: v for k, v in BASELINE.items() if k.startswith("die.")}))
    got = EX.missing_values(none, pkg, breaks=True)
    assert set(got) == {"emc.rho", "emc.nu", "emc.static_e", "emc.tens_stress"}
    some = dataclasses.replace(m, baseline=ParameterSet.of(BASELINE))                 # 강도만 비었다
    assert set(EX.missing_values(some, pkg, breaks=True)) == {"emc.tens_stress"}


# ---------------------------------------------------------------- 가상 솔버

def test_mock_breaks_at_the_strength_only_without_plasticity() -> None:
    """강도/탄성계수가 파단변형률과 같으면 같은 곡선이다. 소성이 있는 재료의 인장 파단응력은 전처럼 보지 않는다."""
    def curve(**fields: float) -> tuple[list[float], list[float]]:
        d = _nofail(_d("bending", "front"))
        own = d["material"]["materials"][0]
        own["fields"] = {k: v for k, v in own["fields"].items() if k not in ("sigy", "etan")} | fields
        return _ft(d)
    e = _d("bending", "front")["material"]["materials"][0]["fields"]["e"]
    broken = curve(sigp1=1e-3 * e)
    assert broken[1][-1] == 0.0 < max(broken[1]) and broken == curve(mxeps=1e-3)
    assert curve(sigp1=1e-3 * e, sigy=1e9) == curve(sigy=1e9)
