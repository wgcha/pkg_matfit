"""듀폰 프레임 시편을 저장한 프로젝트(계약 stage28-tape-impact §3): 저장·다시 열기·거절, 재료카드 거절, 피팅 후보, 삭제 안내,
기존 시험이 받지 않음. 치수는 모두 일반 예시값이다. 프로젝트는 `tests/fixtures/verify_project.py`를 복사해 쓴다."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.publish_service import _given_tape_values
from ap_pkg_matfit.bootstrap import App
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import TAPE_UNSUPPORTED_MSG, frame_package, tape_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import new_frame
from tests.fixtures.verify_project import B, Env, VerifyTemplate, copy_env, verify_template

FRAME = new_frame()


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VerifyTemplate:
    return verify_template(tmp_path_factory.mktemp("frame_tpl"))


@pytest.fixture()
def env(template, tmp_path, monkeypatch) -> Env:
    return copy_env(template, tmp_path, monkeypatch)


@pytest.fixture()
def app(env) -> App:
    a = env.app()
    a.project_service.update_package(frame_package("frame_a", FRAME))
    return a


def rejected(fn, *args) -> tuple[str, str]:  # noqa: ANN001, ANN002
    """(경로, 글)."""
    with pytest.raises(MatfitError) as e:
        fn(*args)
    (issue,) = e.value.issues
    return issue.path, e.value.message


def test_saved_frames_come_back_and_packages_keep_their_bytes(env):
    path = env.root / "project.json"
    ps = env.app().project_service
    before = path.read_bytes()
    ps.update_package(frame_package("frame_a", FRAME))
    ps.update_package(tape_package("dcb", default_coupon("dcb")))
    assert b'"frame"' in path.read_bytes() and env.app().project_service.load().package("frame_a").frame == FRAME
    for pid in ("frame_a", "dcb"):
        ps.delete_package(pid)
    assert path.read_bytes() == before


def test_a_bad_frame_is_not_saved(env, app):
    before = (env.root / "project.json").read_bytes()
    where, text = rejected(app.project_service.update_package, frame_package("frame_a", replace(FRAME, tape_a_mm=36.0)))
    assert where == "package.frame.tape_a_mm" and text.startswith("시편 검사 실패: 테이프 바깥 가로 36 mm")
    assert (env.root / "project.json").read_bytes() == before


def test_material_cards_follow_the_rule_of_the_other_tape_specimens(env, app):
    ps = app.project_service
    assert "테이프 재료에는" in rejected(ps.apply_material_card, "tape", env.cards["elastic"])[1]
    assert "원본 카드를 쓸 수 없습니다" in rejected(ps.apply_material_card, "panel", env.cards["soil"])[1]
    ps.apply_material_card("panel", env.cards["elastic"])
    ps.update_package(frame_package("frame_a", replace(FRAME, panel_thickness_mm=2.0)))     # 값 카드 창판은 다시 저장된다
    swapped = replace(FRAME, tape_material="panel", panel_material="plate")
    assert rejected(ps.update_package, frame_package("frame_b", swapped))[0] == "package.frame.tape_material"
    raw = ps.load().package(B).layers[0].material
    ps.apply_material_card(raw, env.cards["soil"])
    where, _text = rejected(ps.update_package, frame_package("frame_b", replace(FRAME, panel_material=raw)))
    assert where == "package.frame.panel_material"


def test_fit_keys_of_a_frame(app):
    keys = {o.key: o for o in app.project_service.fit_key_options("dynamic", "frame_a")}
    assert {k.partition(".")[0] for k in keys} == {"tape", "panel"}
    assert keys["tape.coh_t1"].enabled and keys["tape.coh_g1c_inf"].enabled
    assert not keys["panel.static_e"].enabled and "탄성으로 계산해" in keys["panel.static_e"].reason


def test_the_other_tests_refuse_a_frame(app):
    pkg = app.project_service.load().package("frame_a")
    for svc, method in ((app.bend_recipes, "bend_m"), (app.rig_recipes, "chit_m")):
        assert any(TAPE_UNSUPPORTED_MSG in i.message for i in svc.package_issues(svc.method(method), pkg))


def test_deleting_a_target_frame_names_its_own_tab(app):
    ps = app.project_service
    for package in (frame_package("frame_a", FRAME), tape_package("dcb", default_coupon("dcb"))):
        ps.update_package(package)
    ps.attach_methods_for(lambda _pkg: ("std",))
    assert "테이프 고속 탭의 대상 시편에서 먼저 끄세요" in rejected(ps.delete_package, "frame_a")[1]
    assert "테이프 정적 탭의 대상 시편에서 먼저 끄세요" in rejected(ps.delete_package, "dcb")[1]


def test_the_report_lists_the_given_tape_values_of_a_frame(env, app):
    """피팅하지 않은 테이프 값은 확정본의 시편에서 테이프 이름을 읽어 고른다(창판의 값은 넣지 않는다)."""
    recipe = SimpleNamespace(package=app.project_service.load().package("frame_a"))
    plan = SimpleNamespace(link_snapshots=lambda: {("r", "h"): recipe}, stages=(),
                           baseline=ParameterSet.of({"panel.static_e": 7.0e4, "tape.coh_t1": 0.5, "tape.rho": 1.2e-9}))
    assert _given_tape_values(env.root, plan) == (("tape.coh_t1", 0.5),)
