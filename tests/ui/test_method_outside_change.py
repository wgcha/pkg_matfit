"""시험 레시피를 화면에 연 채 도구나 다른 창이 그 파일을 바꿨을 때(3점굽힘·소형충격): 저장은 사람이 고친 칸만 지금 파일에 얹고,
안 고친 화면은 [미리보기]·[시험 레시피 확정] 전에 지금 값으로 맞추고, 바깥 변경 알림은 방법 파일도 본다. 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application import method_fields as mf
from ap_pkg_matfit.ui.chit_model import apply_values
from ap_pkg_matfit.ui.pages.combo_tabs import A_ON, A_PKG
from tests.fixtures.combo_project import CHIT_METHOD_ID, make_combo_project

KINDS = ("bend", "rig")
METHODS = {"bend": "bend_std", "rig": CHIT_METHOD_ID}
# 밖에서 바꾸는 칸(폼에 있는 것과 없는 것)과 화면에서 고치는 칸
OUTSIDE = {"bend": {"jig_overrides.support_span_mm": 9.0, "friction_static": 0.3, "conditions.rear.span_offset_mm": 0.5},
           "rig": {"chit.tip.diameter_mm": 18.0, "chit.contacts.friction": 0.4, "chit.mesh.pcb_min_layers": 4}}
MINE = {"bend": "jig_overrides.punch_radius_mm", "rig": "chit.tip.initial_gap_mm"}
CLASH = "다른 곳에서도 바꾼 값은 화면 값으로 저장했습니다"


class _Screen:
    """그 종류의 시험 레시피 화면을 연 창과, 같은 프로젝트를 연 다른 프로그램(`other`)."""

    def __init__(self, make_window, tmp_path, kind: str, pump) -> None:  # noqa: ANN001
        fx = make_combo_project(tmp_path, chit=kind == "rig", rig=kind == "rig", cases=kind == "bend")
        self.kind, self.mid, self.pump = kind, METHODS[kind], pump
        self.app, self.other = fx.app(), fx.app()
        self.win = make_window(self.app)
        self.win._external_timer.stop()
        page = self.win.pages["model"]
        self.panel = page.bend if kind == "bend" else page.chit
        self.win.tabs.setCurrentWidget(page)
        page.sub_tabs.setCurrentIndex(page.bend_tab_index if kind == "bend" else page.impact_tab_index)
        self.win.check_external_change()

    def outside(self, changes: dict[str, object] | None = None) -> None:
        svc = self.other.recipe_links.service(self.kind)
        texts = [(p, str(v)) for p, v in (changes or OUTSIDE[self.kind]).items()]
        self.other.recipe_links.save_method(self.kind, mf.apply_changes(self.kind, svc.method(self.mid), texts))

    def drop_cases(self) -> None:
        for c in self.other.project_service.load().cases:
            self.other.project_service.delete_case(c.case_id)

    def file(self, *paths: str) -> dict[str, object]:
        method = self.other.recipe_links.service(self.kind).method(self.mid)
        rows = {f.path: f.value for f in mf.method_fields(self.kind, method)}
        return {p: rows[p] for p in paths}

    def screen(self, *paths: str) -> dict[str, object]:
        """화면 칸에 보이는 값(폼에 없는 칸은 화면이 기억하는 저장본)."""
        p = self.panel
        if self.kind == "bend":
            method = replace(p.method_editor.method(), conditions=tuple(
                replace(c, **p.conditions.row_values(r)) for r, c in enumerate(p.conditions.method.conditions)))
        else:
            method = apply_values(p.method(), p.values())
        rows = {f.path: f.value for f in mf.method_fields(self.kind, method)}
        return {x: rows[x] for x in paths}

    def type(self, path: str, value: float) -> None:
        name = path.partition(".")[2]
        spins = self.panel.method_editor.spins["bending.3point@1"] if self.kind == "bend" else self.panel.spins
        spins[name].setValue(value)

    def run(self, action: str) -> None:
        p = self.panel
        if action == "preview":
            p.generate_btn.click()
        elif action == "confirm":
            p.confirm_btn.click()
        elif action == "package":
            p.packages_changed()
        elif action == "new":
            p.new_method()
        else:
            self.win.reload_external()
        assert self.pump(lambda: not p.task_busy(), 120), p.message.text()


@pytest.fixture
def screen(make_window, tmp_path, pump):
    return lambda kind: _Screen(make_window, tmp_path, kind, pump)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action", ["preview", "confirm", "new", "reload"])
def test_saving_one_value_keeps_what_others_changed(screen, kind, action):
    s = screen(kind)
    s.outside()
    s.type(MINE[kind], 1.7)
    s.run(action)
    assert s.file(*OUTSIDE[kind]) == OUTSIDE[kind]
    assert s.file(MINE[kind]) == {MINE[kind]: 1.7}
    assert CLASH not in s.panel.message.text()
    if action != "new":                                      # 새 방법이 아니면 화면도 합친 값을 보인다
        assert s.screen(*OUTSIDE[kind], MINE[kind]) == {**OUTSIDE[kind], MINE[kind]: 1.7}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action", ["preview", "confirm", "package"])
def test_untouched_screen_shows_the_file_before_it_is_confirmed(screen, kind, action):
    """옛 값을 보인 채 새 값으로 확정하지 않는다. 시편 설계 탭의 저장이 방법을 다시 읽을 때도 화면이 따라온다."""
    s = screen(kind)
    s.outside()
    assert s.screen(*OUTSIDE[kind]) != OUTSIDE[kind]
    s.run(action)
    assert s.screen(*OUTSIDE[kind]) == s.file(*OUTSIDE[kind]) == OUTSIDE[kind]
    if action == "confirm":
        status = s.app.recipe_links.service(kind).combo_status(s.mid, "pkg_a")
        assert status.state == "확정", s.panel.message.text()


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action", ["preview", "confirm", "reload"])
def test_same_value_changed_on_both_sides_is_told(screen, kind, action):
    """같은 칸은 화면 값으로 저장하고, 끝난 뒤 상태 글에 한 번 알린다."""
    s = screen(kind)
    path = {"bend": "jig_overrides.support_span_mm", "rig": "chit.tip.diameter_mm"}[kind]
    value = {"bend": 8.0, "rig": 19.0}[kind]
    s.outside()
    s.type(path, value)
    s.run(action)
    rest = {p: v for p, v in OUTSIDE[kind].items() if p != path}
    assert s.file(*OUTSIDE[kind]) == {**rest, path: value}
    text = s.panel.message.text()
    assert text.count(CLASH) == 1 and {"bend": "지지 스팬", "rig": "팁 지름"}[kind] in text
    s.run("preview")
    assert CLASH not in s.panel.message.text()               # 다음 작업에는 남지 않는다


def test_editing_one_condition_keeps_the_others(screen):
    """위치 조건 표는 바꾸면 바로 저장한다: 그 칸만 쓰고, 밖에서 바꾼 다른 칸·다른 조건은 지킨다."""
    s = screen("bend")
    s.outside({"conditions.front.span_offset_mm": 0.25, "conditions.rear.span_offset_mm": 0.5, "friction_static": 0.3})
    table = s.panel.conditions
    cb = table.table.cellWidget(table.row_of("front"), 2)
    want = next(cb.itemData(i) for i in range(cb.count()) if cb.itemData(i) != cb.currentData())
    cb.setCurrentIndex(cb.findData(want))
    cb.activated.emit(cb.currentIndex())
    want = {"conditions.front.bend_line": want, "conditions.front.span_offset_mm": 0.25,
            "conditions.rear.span_offset_mm": 0.5, "friction_static": 0.3}
    assert s.file(*want) == want and s.screen(*want) == want
    assert table.table.cellWidget(table.row_of("rear"), 3).value() == 0.5


def test_adding_a_condition_does_not_replace_one_added_elsewhere(screen):
    s = screen("bend")
    links = s.other.recipe_links
    m = links.service("bend").method(s.mid)
    links.save_method("bend", replace(m, conditions=(*m.conditions, replace(m.conditions[0], key="front_2",
                                                                            span_offset_mm=0.4))))
    table = s.panel.conditions
    table.table.setCurrentCell(table.row_of("front"), 0)
    key = table.add_condition()
    saved = {c.key: c.span_offset_mm for c in links.service("bend").method(s.mid).conditions}
    assert key not in (None, "front_2") and saved == {"front": 0.0, "rear": 0.0, "front_2": 0.4, key: 0.0}


@pytest.mark.parametrize("kind", KINDS)
def test_target_checks_save_only_the_changed_target(screen, kind):
    """대상 표에서 pkg_b를 빼는 동안 밖에서 pkg_a를 뺐으면 둘 다 빠진다(되살아나지 않는다)."""
    s = screen(kind)
    if kind == "bend":
        s.drop_cases()
        s.panel.reload_project()
    s.other.recipe_links.set_applies_to(kind, s.mid, ("pkg_b",))
    s.outside({k: v for k, v in OUTSIDE[kind].items() if not k.startswith("conditions")})
    table = s.panel.applies.table
    row = next(r for r in range(table.rowCount()) if table.item(r, A_PKG).text() == "pkg_b")
    table.item(row, A_ON).setCheckState(table.item(row, A_ON).checkState().__class__.Unchecked)
    assert s.other.recipe_links.service(kind).method(s.mid).applies_to == ()
    keep = {k: v for k, v in OUTSIDE[kind].items() if not k.startswith("conditions")}
    assert s.file(*keep) == keep


@pytest.mark.parametrize("kind", KINDS)
def test_stored_values_outside_the_screen_range_stay(screen, kind):
    """손으로 고친 파일의 칸 범위 밖 값은 화면이 줄여 보이지만, 다른 칸을 고쳐 저장해도 그대로 남는다."""
    s = screen(kind)
    svc = s.other.recipe_links.service(kind)
    m = svc.method(s.mid)
    wide = (replace(m, jig_overrides=(("jig_length_mm", 1500.0),)) if kind == "bend" else
            replace(m, chit=replace(m.chit, mesh=replace(m.chit.mesh, pcb_size_mm=120.0))))
    s.other.recipe_links.save_method(kind, wide)
    s.win.reload_external()
    assert not s.panel.unsaved
    s.type(MINE[kind], 1.7)
    assert s.panel.flush("시험")
    path = {"bend": "jig_overrides.jig_length_mm", "rig": "chit.mesh.pcb_size_mm"}[kind]
    assert s.file(path, MINE[kind]) == {path: {"bend": 1500.0, "rig": 120.0}[kind], MINE[kind]: 1.7}


@pytest.mark.parametrize("kind", KINDS)
def test_a_method_deleted_elsewhere_is_not_brought_back(screen, kind):
    s = screen(kind)
    if kind == "bend":
        s.drop_cases()
    s.type(MINE[kind], 1.7)
    s.other.recipe_links.service(kind).delete_method(s.mid)
    s.panel.generate_btn.click()
    assert s.mid not in s.other.recipe_links.service(kind).methods() and s.mid in s.panel.message.text()


@pytest.mark.parametrize("kind", KINDS)
def test_outside_change_of_a_method_file_is_told(screen, kind):
    """케이스가 없어 project.json이 그대로여도 알린다. 이 창이 저장·확정·추가·삭제한 것은 알리지 않는다."""
    s = screen(kind)
    s.drop_cases()
    s.win.reload_external()
    changes = OUTSIDE[kind]
    before = s.other.project_service.manifest_hash()
    s.outside(changes)
    assert s.other.project_service.manifest_hash() == before
    assert s.win.check_external_change() and s.win.reload_button.isVisible()
    assert not s.win.check_external_change()                 # 같은 변경은 한 번만 알린다
    s.win.reload_button.click()
    assert s.screen(*changes) == changes and not s.win.reload_button.isVisible()
    s.type(MINE[kind], 1.7)
    s.run("confirm")
    assert not s.win.check_external_change(), "이 창의 저장·확정"
    new = s.panel.new_method()
    assert new and not s.win.check_external_change(), "이 창의 새 방법"
    s.panel.confirm_delete = lambda _text: True
    s.panel.delete_method()
    assert new not in s.app.recipe_links.service(kind).methods()
    assert not s.win.check_external_change(), "이 창의 삭제"
