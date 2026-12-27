"""전단 케이스로 묻는 에이전트 도구와 가상검증의 답(계약 stage30-tape-shear §7): 검증 역할 케이스와 정적 시험 없는 고속 값에도 [초기값 추정]
창과 같은 답이 나오는가, PKG를 견주는 가상검증은 시편 케이스를 처음부터 막는가. 템플릿의 가상 데이터를 쓴다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application.dupont_fit import dupont_fit_for
from ap_pkg_matfit.application.speed_plan import NEED_SPEEDS
from ap_pkg_matfit.domain.digest import sig4
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR, TEST_KINDS
from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant
from tests.fixtures.agent_project import agent_world

STATIC_KEYS, RATE_KEYS = "tape.coh_s0, tape.coh_g2c", "tape.coh_s1, tape.coh_g2c_inf"


def _world(tmp_path, monkeypatch, template: str):  # noqa: ANN001, ANN202
    parent = tmp_path / "projects"
    parent.mkdir()
    w = agent_world(tmp_path, monkeypatch, project=False, policy={"v": 1, "project_dirs": [str(parent)], "input_dirs": []})
    w.ok("project_create", {"parent_dir": str(parent), "project_id": "demo", "template_id": template, "profile_id": "local_dyna"})
    return w


@pytest.fixture()
def shear(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    return _world(tmp_path, monkeypatch, "tape_fast_shear")


def _advise(w, keys: str, cases: str, test: str = TAPE_SHEAR.test_id) -> dict:  # noqa: ANN001
    return w.ok("fit_advise", {"stage_id": "x", "test": test, "keys": keys, "case_ids": cases})


def test_a_check_case_gets_a_plain_answer(shear):
    alone = _advise(shear, STATIC_KEYS, "shear_1")
    assert "start_values" not in alone and any("shear_1: 검증용 케이스라" in n and "역할을 피팅으로" in n for n in alone["notes"])
    mixed, only = _advise(shear, STATIC_KEYS, "shear_1, shear_2"), _advise(shear, STATIC_KEYS, "shear_2")
    assert mixed["start_values"] == only["start_values"] and any("shear_1: 검증용" in n for n in mixed["notes"])


@pytest.mark.parametrize(("case", "keys", "test"), [("frame_1", "tape.coh_t0, tape.coh_g1c", TAPE_IMPACT.test_id)])
def test_the_normal_test_answers_the_same_way(tmp_path, monkeypatch, case, keys, test):
    got = _advise(_world(tmp_path, monkeypatch, "tape_static_fast"), keys, case, test)
    assert "start_values" not in got and any(f"{case}: 검증용 케이스라" in n for n in got["notes"])


def test_the_rates_without_enf_match_the_window(shear):
    """창의 속도 항까지와 같은 값이고, 4번 탭이 넣지 않는 속도에 따른 강도는 추천하지 않는다."""
    fit = dupont_fit_for(shear.app, TAPE_SHEAR.test_id)
    cases = fit.fit_cases(("shear_2", "shear_3"))
    choices, _first = fit.speed_choices(cases)
    window = fit.estimate_for(choices[-1], cases)
    got = _advise(shear, RATE_KEYS, "shear_2, shear_3")
    assert [(r["key"], r["value"], r["suggested"]) for r in got["start_values"]] == [
        (v.key, sig4(v.value), v.suggested) for v in window.values]
    actions = {k["key"]: k["action"] for k in got["keys"]}
    assert actions == {"tape.coh_s1": "either", "tape.coh_g2c_inf": "fit"}
    assert f"tape.coh_s1: {TEST_KINDS.require(TAPE_SHEAR.test_id).slow_base_reason}" in got["notes"]


def test_the_rates_of_one_speed_say_what_is_missing(shear):
    got = _advise(shear, RATE_KEYS, "shear_3")
    assert not {"tape.coh_s1", "tape.coh_g2c_inf"} & {r["key"] for r in got["start_values"]}
    assert any(NEED_SPEEDS in n for n in got["notes"])


def test_a_virtual_check_refuses_specimen_cases_at_once(shear):
    verify = shear.app.verify
    study = VerifyStudy((VerifyVariant("a", "기본", "shear_demo"),), ("shear_1", "shear_2"))
    (told,) = [i for i in verify.check(study) if i.path == "case_ids"]
    assert told.code == ErrorCode.INVALID_INPUT and "shear_1, shear_2" in told.message and "PKG 설계안" in told.message
    with pytest.raises(MatfitError, match="테이프·압축 시편의 케이스"):
        verify.submit(study)
