"""단계 30 B: 4번 탭의 케이스·피팅 변수 창이 전단 단계에서도 시작값을 [초기값 추정]으로 맞추라고 알리는가."""
from __future__ import annotations

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.ui.pages.stage_pick import START_VALUE_HINT
from tests.fixtures.make_project import FakeClock, Sleeper


def test_the_shear_step_tells_where_the_start_values_come_from(tmp_path, make_window, pump):
    app = build_app(tmp_path / "p", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    pt.create_project(app.project_service, "tape_fast_shear", "demo", "Demo", "local_dyna", links=app.recipe_links)
    page = make_window(app).pages["stage"]
    page.picker.choose("recipes/tape_fast_shear.yaml")
    dlg = page.picker_dialog(0)
    assert pump(lambda: not dlg._judging)
    assert START_VALUE_HINT in dlg.key_hint.text()
    assert set(dlg.checked_keys()) == {"tape.coh_s0", "tape.coh_g2c"}
