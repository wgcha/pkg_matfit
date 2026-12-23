"""시험 레시피 라이브러리 화면(단계 25 계약 §8·§9): 상태 줄 글과 버튼 켜짐, 불러오기·등록·새 버전으로 바꾸기 창, 작업 중 잠금.
3점굽힘(bend)·소형충격(rig) 두 패널에서 같은 시험을 돈다. 서비스는 실제 `App.recipe_library`(라이브러리는 시험마다 임시 폴더),
창은 exec 없이 만들어 다룬다. 값은 모두 예시 값이다."""
from __future__ import annotations

import threading
from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QWidget

from ap_pkg_matfit.application.recipe_library import LoadPick, LoadResult
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui.pages import recipe_library_dialogs as rd
from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
from ap_pkg_matfit.ui.pages.method_panel import MethodTestPanel
from ap_pkg_matfit.ui.pages.test_panel import LEFT_MIN_WIDTH, PanelContext
from tests.fixtures.combo_project import make_combo_project

RIG = "chit_standin"
METHOD = {"bend": "bend_std", "rig": "chit_rear"}
RECIPE = {"bend": "bend3_std", "rig": "comp_rear"}          # 그 방법과 같은 시험·방향의 기본 레시피
CONFIRM_FIRST = "먼저 [시험 레시피 확정]으로 확정하세요"


class Ui:
    """시험 하나의 프로젝트·패널과 짧은 도우미. 저장된 값은 서비스로 바꾸고, 화면 편집은 마찰 칸으로 한다."""

    def __init__(self, tmp_path, kind: str) -> None:
        self.kind, self.mid, self.recipe = kind, METHOD[kind], RECIPE[kind]
        self.app = make_combo_project(tmp_path, cases=False, chit=kind == "rig").app()
        self.lib = self.app.recipe_library
        self.svc = self.app.bend_recipes if kind == "bend" else self.app.rig_recipes
        self.panel = None

    def open(self):  # noqa: ANN201
        if self.kind == "rig":
            self.panel = ChitPanel(self.app)
        else:
            self.panel = MethodTestPanel(PanelContext(self.app, kinds=(TEST_KINDS.require("bending.3point@1"),)))
        self.panel.resize(1280, 720)
        self.panel.show()
        return self.panel

    @property
    def bar(self):  # noqa: ANN201
        return self.panel.library_bar

    @property
    def fs_spin(self):  # noqa: ANN201
        return (self.panel.method_editor.friction if self.kind == "bend" else self.panel.friction).fs_spin

    def method(self, mid: str = ""):  # noqa: ANN201
        return self.svc.method(mid or self.mid)

    def friction(self, mid: str = "") -> float:
        m = self.method(mid)
        return m.friction_static if self.kind == "bend" else m.chit.contacts.friction

    def set_friction(self, value: float, mid: str = "") -> None:
        """저장된 방법의 마찰을 바꾼다(확정은 풀린다)."""
        m = self.method(mid)
        new = (replace(m, friction_static=value) if self.kind == "bend" else
               replace(m, chit=replace(m.chit, contacts=replace(m.chit.contacts, friction=value))))
        self.app.recipe_links.save_method(self.kind, new)

    def confirm(self, mid: str = "", pkgs=("pkg_a",)) -> None:  # noqa: ANN001
        res = self.app.recipe_links.confirm_combos(self.kind, mid or self.mid, list(pkgs))
        assert [r.error for r in res] == [None] * len(pkgs)

    def load(self, *recipes: str) -> None:
        res = self.lib.load(self.kind, [LoadPick(r) for r in recipes or (self.recipe,)], ("pkg_a", "pkg_b"), rig_id=RIG)
        assert not any(r.error for r in res), res

    def publish(self, value: float = 0.2) -> int:
        """다른 시험 레시피(METHOD)를 고쳐 확정하고 기본 레시피의 새 버전으로 등록한다(다른 사람이 갱신한 것과 같다)."""
        self.set_friction(value)
        self.confirm()
        base = self.lib.versions(self.recipe)[-1].rev
        return self.lib.register(self.kind, self.mid, self.recipe, False, base).rev

    def move_mount(self, y: float) -> None:
        """시험기 장착 중심을 옮긴다(설정 충돌을 만든다)."""
        rec = self.app.rigs.get(RIG)
        c = rec.config.interface.mount_center
        self.app.rigs.set_interface(RIG, replace(rec.config.interface, mount_center=(c[0], y, c[2])))


@pytest.fixture(params=["bend", "rig"])
def ui(request, qapp, tmp_path):
    u = Ui(tmp_path, request.param)
    yield u
    if u.panel is not None:
        u.panel.close()


@pytest.fixture
def rig_ui(qapp, tmp_path):
    u = Ui(tmp_path, "rig")
    yield u
    if u.panel is not None:
        u.panel.close()


def _load_dialog(u: Ui, rig: str = RIG) -> rd.RecipeLoadDialog:
    rigs = [(RIG, RIG)] if u.kind == "rig" else []
    return rd.RecipeLoadDialog(u.lib, u.kind, rigs, rig if rigs else "")


def _spy(monkeypatch, obj, name: str) -> list:
    """서비스 메서드 부른 횟수(인자)를 적는다."""
    calls, real = [], getattr(type(obj), name)

    def wrapped(self, *a, **kw):  # noqa: ANN001, ANN202
        calls.append((a, kw))
        return real(self, *a, **kw)
    monkeypatch.setattr(type(obj), name, wrapped)
    return calls


# ---------------------------------------------------------------- 상태 줄

def test_bar_states_and_register_button(ui):
    """상태 줄 글 6가지(방법 없음·none·same·changed·newer·unknown)와 [라이브러리에 등록] 켜짐 조건."""
    p = ui.open()
    bar = ui.bar
    assert bar.isVisible() and bar.text == rm.NO_REF_TEXT and bar.tone == ""
    assert [b.text() for b in bar.buttons() if b.isVisible()] == ["불러오기", "라이브러리에 등록"]
    assert bar.load_btn.isEnabled() and not bar.register_btn.isEnabled()
    assert CONFIRM_FIRST in bar.register_btn.toolTip()

    ui.confirm()
    p.reload_project()
    assert bar.register_btn.isEnabled() and bar.register_btn.toolTip() == rm.REGISTER_TIP

    ui.load()                                                   # 기본 레시피 v1
    p.show_library_method(ui.recipe)
    assert p.method_id == ui.recipe and bar.text == f"라이브러리 {ui.recipe} v1"
    ui.set_friction(0.1, ui.recipe)
    p.reload_project()
    assert bar.text == f"라이브러리 {ui.recipe} v1 · 바뀐 값 1개" and bar.tone == "info"
    assert "정적 마찰 μs: 0 → 0.1" in bar.label.toolTip()

    rev = ui.publish()
    p.reload_project()
    assert rev == 2 and bar.text == f"라이브러리 {ui.recipe} v1 · 바뀐 값 1개 · 새 버전 v2 있음"
    assert bar.tone == "warning" and bar.update_btn.isVisible() and bar.update_btn.text() == "v2로 바꾸기"

    m = ui.method()                                             # 이 PC 라이브러리에 없는 버전을 가리키는 프로젝트
    ui.app.recipe_links.save_method(ui.kind, replace(m, library_ref=f"{ui.recipe}@9:0123456789ab"))
    p.show_library_method(ui.mid)
    assert bar.text == f"라이브러리 {ui.recipe} v9에서 불러옴 (이 PC 라이브러리에 같은 버전 없음)"
    assert not bar.update_btn.isVisible()


def test_bar_without_method(ui):
    for mid in list(ui.svc.methods()):
        ui.svc.delete_method(mid)
    ui.open()
    assert ui.panel.method_id is None and ui.bar.text == rm.NO_METHOD_TEXT
    assert ui.bar.load_btn.isEnabled() and not ui.bar.register_btn.isEnabled()


def test_typing_turns_register_off_without_reading_the_library(ui, monkeypatch):
    """저장 안 된 편집이 있으면 등록을 끈다. 상태는 입력할 때 다시 계산하지 않는다(다시 읽을 때 한 번)."""
    ui.confirm(pkgs=("pkg_a", "pkg_b"))
    p = ui.open()
    p.show_tab("jig")
    assert ui.bar.register_btn.isEnabled()
    calls = _spy(monkeypatch, ui.lib, "status")
    ui.fs_spin.setFocus()
    for v in (0.1, 0.2, 0.3):
        ui.fs_spin.setValue(v)
    assert p.unsaved and not ui.bar.register_btn.isEnabled() and ui.bar.register_btn.toolTip() == rm.UNSAVED_WHY
    assert calls == []
    p.reload_project()                                                  # 편집을 저장하고 다시 읽는다
    assert len(calls) == 1 and not ui.bar.register_btn.isEnabled()
    assert CONFIRM_FIRST in ui.bar.register_btn.toolTip()


def test_only_one_blue_button(ui):
    """파란 버튼은 화면에 하나: 확정할 것이 남으면 [시험 레시피 확정], 다 끝나고 라이브러리와 값이 다르면 [라이브러리에 등록]."""
    ui.load()
    ui.set_friction(0.1, ui.recipe)
    ui.panel = ui.open()
    ui.panel.show_library_method(ui.recipe)
    blue = lambda: [b.text() for b in ui.panel.findChildren(QPushButton)  # noqa: E731
                    if b.property("role") == "primary" and b.isVisible()]
    assert "라이브러리에 등록" not in blue() and len(blue()) == 1
    ui.confirm(ui.recipe, ("pkg_a", "pkg_b"))
    ui.panel.reload_project()
    assert blue() == ["라이브러리에 등록"]


def test_buttons_locked_while_a_task_runs(ui, pump):
    ui.load()
    ui.publish()
    p = ui.open()
    p.show_library_method(ui.recipe)
    ui.confirm(ui.recipe)
    p.reload_project()
    buttons = ui.bar.buttons()
    assert all(b.isVisible() and b.isEnabled() for b in buttons)
    gate = threading.Event()
    opened = []
    p.run_library_dialog = opened.append
    try:
        assert p.run_task("예시 작업", lambda: gate.wait(30), lambda _r: None)
        assert not any(b.isEnabled() for b in buttons)
        p.refresh_steps()                                       # 작업 중 다시 맞춰도 꺼진 채
        assert not any(b.isEnabled() for b in buttons)
        assert not p.load_from_library() and not p.update_from_library() and not p.register_to_library()
        assert opened == []
    finally:
        gate.set()
    assert pump(lambda: not p.task_busy(), 30)
    pump(lambda: False, 0.05)
    assert all(b.isEnabled() for b in buttons)


def test_panel_opens_without_service_or_with_broken_library(ui, monkeypatch):
    def broken(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise OSError("폴더를 열 수 없음")
    with monkeypatch.context() as m:
        m.setattr(type(ui.lib), "status", broken)
        p = ui.open()
        assert p.method_id == ui.mid and ui.bar.isVisible()
        assert ui.bar.text.startswith("라이브러리를 읽지 못했습니다 — ") and "폴더를 열 수 없음" in ui.bar.text
        assert not ui.bar.register_btn.isEnabled()
        p.close()
    ui.app = replace(ui.app, recipe_library=None)
    p = ui.open()
    assert p.method_id == ui.mid and not ui.bar.isVisible()


def test_bar_fits_the_narrowest_left_card(ui, pump):
    """왼쪽 카드 최소 폭에서 가장 긴 글·버튼 셋이 잘리지 않는다(글은 줄바꿈)."""
    ui.open()
    bar = ui.bar
    bar.setParent(None)
    long = "bend_three_point_standard_recipe_long_name"
    t = rm.bar_text(type("S", (), dict(ref=type("R", (), dict(recipe_id=long, rev=12))(), state="changed",
                                       changes=(), latest_rev=13, newer=True))(), True, ui.kind)
    bar.show_text(t.plain, t.rich, t.tone, t.tip)
    bar.update_btn.setText("v13로 바꾸기")
    bar.update_btn.setVisible(True)
    try:
        bar.show()
        assert bar.minimumSizeHint().width() <= LEFT_MIN_WIDTH - 40
        width = LEFT_MIN_WIDTH - 40
        bar.resize(width, bar.heightForWidth(width))
        pump(lambda: False, 0.05)
        for b in bar.buttons():
            assert b.width() >= b.sizeHint().width() and b.geometry().right() <= bar.width()
        lab = bar.label
        assert lab.height() >= lab.heightForWidth(lab.width())
        assert lab.geometry().right() < bar.update_btn.geometry().left()
    finally:
        bar.close()
        bar.deleteLater()


# ---------------------------------------------------------------- 불러오기

def test_load_dialog_lists_picks_and_loads_several(ui):
    """목록 → 여러 개 고르기 → 치수 검사 → [불러오기 (n)] → 새 시험 레시피(있던 것은 그대로)."""
    ids = {"bend": ["bend3_std"], "rig": ["comp_front", "comp_rear", "bend_front", "bend_rear"]}[ui.kind]
    d = _load_dialog(ui)
    d.show()
    assert d.recipe_ids() == ids and d.rig_box.isVisible() == (ui.kind == "rig")
    assert d.load_btn.text() == "불러오기 (0)" and not d.load_btn.isEnabled() and d.check_table.rowCount() == 0
    row = d.table.row_of(ui.recipe)
    assert d.table.item(row, rd.L_ORIGIN).text() == "기본" and d.table.item(row, rd.L_REV).text() == "v1"
    assert d.version_combo(ui.recipe) is None                   # 버전이 하나면 콤보 대신 글
    picks = ids[:2]
    for rid in picks:
        d.set_picked(rid)
    assert d.picked() == picks and d.load_btn.text() == f"불러오기 ({len(picks)})" and d.load_btn.isEnabled()
    assert [t[0] for t in d.check_table.texts()] == [f"{r} × pkg_a, pkg_b" for r in picks]
    d.set_package("pkg_b", False)
    assert d.packages() == ("pkg_a",) and d.check_table.texts()[0][0] == f"{picks[0]} × pkg_a"
    before = ui.method()
    assert d.submit() and d.result() == 1 and [r.method_id for r in d.results] == picks
    assert ui.method() == before and all(ui.method(r).applies_to == ("pkg_a",) for r in picks)
    again = _load_dialog(ui)
    assert again.table.item(again.table.row_of(ui.recipe), rd.L_LOADED).text() == ui.recipe
    again.set_picked(ui.recipe)
    assert f"{ui.recipe}_2" in again.notes.text() and not again.notes.isHidden()      # 같은 이름이 있으면 새 이름


def test_load_dialog_mouse_and_space_pick(ui, pump):
    d = _load_dialog(ui)
    d.show()
    pump(lambda: False, 0.05)
    r = d.table.row_of(ui.recipe)
    at = lambda col: d.table.visualItemRect(d.table.item(r, col)).center()  # noqa: E731
    QTest.mouseClick(d.table.viewport(), Qt.LeftButton, Qt.NoModifier, at(rd.L_ID))
    assert d.picked() == [ui.recipe]
    QTest.mouseClick(d.table.viewport(), Qt.LeftButton, Qt.NoModifier, at(rd.L_ID))
    assert d.picked() == []
    box = d.table.visualItemRect(d.table.item(r, rd.L_ON))
    QTest.mouseClick(d.table.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(box.left() + 14, box.center().y()))
    assert d.picked() == [ui.recipe]                            # 체크 네모는 표가 한 번만 바꾼다
    d.set_picked(ui.recipe, False)
    d.select_recipe(ui.recipe)
    QTest.keyClick(d.table, Qt.Key_Space)
    assert d.picked() == [ui.recipe]


def test_plans_are_recomputed_only_when_the_pick_changes(ui, monkeypatch):
    calls = _spy(monkeypatch, ui.lib, "plan_load")
    d = _load_dialog(ui)
    d.show()
    assert calls == []
    d.set_picked(ui.recipe)
    n = len(calls)
    assert n == 1
    d.select_recipe(ui.recipe)
    d.resize(1000, 700)
    d.set_picked(ui.recipe)                                     # 이미 고른 것
    assert len(calls) == n
    d.set_package("pkg_b", False)
    assert len(calls) == n + 1


def test_load_dialog_versions_and_origin(ui):
    """갱신한 레시피는 최신 버전이 기본이고 예전 버전도 고를 수 있다."""
    ui.publish(0.2)
    d = _load_dialog(ui)
    row = d.table.row_of(ui.recipe)
    combo = d.version_combo(ui.recipe)
    assert d.table.item(row, rd.L_ORIGIN).text() == "내가 갱신함"
    assert [combo.itemData(i) for i in range(combo.count())] == [2, 1] and combo.currentData() == 2
    d.set_picked(ui.recipe)
    assert d.plans[ui.recipe].rev == 2 and d.submit()
    assert ui.friction(ui.recipe) == 0.2
    d = _load_dialog(ui)
    d.set_picked(ui.recipe)
    d.set_rev(ui.recipe, 1)
    assert d.plans[ui.recipe].rev == 1 and d.submit()
    assert ui.friction(d.results[0].method_id) == 0.0


def test_load_dialog_hide_and_show_again(ui):
    d = _load_dialog(ui)
    d.show()
    assert not d.hide_btn.isEnabled()                           # 고른 줄이 없다
    d.select_recipe(ui.recipe)
    assert d.hide_btn.text() == "숨기기" and d.hide_btn.isEnabled()
    d.hide_btn.click()
    assert ui.recipe not in d.recipe_ids()
    d.hidden_check.setChecked(True)
    assert ui.recipe in d.recipe_ids()
    assert d.table.item(d.table.row_of(ui.recipe), rd.L_ORIGIN).text() == "기본 · 숨김"
    d.select_recipe(ui.recipe)
    assert d.hide_btn.text() == "다시 보이기"
    d.hide_btn.click()
    d.hidden_check.setChecked(False)
    assert ui.recipe in d.recipe_ids()
    assert not [b.text() for b in d.findChildren(QPushButton) if "삭제" in b.text()]


def test_load_dialog_shows_size_problems_but_still_loads(rig_ui):
    """PKG가 받침판에 맞지 않으면 사유를 보이고, 불러오기는 된다(불러온 뒤 수정)."""
    ps = rig_ui.app.project_service
    ps.update_package(replace(ps.load().package("pkg_b"), length_mm=90.0, width_mm=90.0))
    d = _load_dialog(rig_ui)
    d.set_picked("comp_rear")
    rows = dict(d.check_table.texts())
    assert rows["comp_rear × pkg_a"] == "맞음" and rows["comp_rear × pkg_b"].endswith("→ 불러온 뒤 수정")
    assert d.load_btn.isEnabled() and d.submit()


def test_load_dialog_unreadable_entry_cannot_be_picked(ui, monkeypatch):
    rows = ui.lib.recipes(ui.kind)
    monkeypatch.setattr(type(ui.lib), "recipes",
                        lambda _s, _k, include_hidden=False: tuple(replace(r, error="파일이 손상됨") for r in rows))
    d = _load_dialog(ui)
    d.set_picked(ui.recipe)
    assert d.picked() == [] and d.table.item(0, rd.L_ORIGIN).text() == rm.DAMAGED
    assert d.table.item(0, rd.L_ID).toolTip() == "파일이 손상됨"


def test_load_failure_keeps_the_dialog_open(ui, monkeypatch):
    d = _load_dialog(ui)
    d.show()
    d.set_picked(ui.recipe)

    def fail(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise MatfitError(ErrorCode.INVALID_STATE, "다른 작업이 저장 중입니다")
    monkeypatch.setattr(type(ui.lib), "load", fail)
    assert not d.submit() and d.isVisible() and "다른 작업이 저장 중입니다" in d.message.text() and d.results == ()


def test_load_from_panel_selects_the_first_and_opens_loads(ui):
    """[불러오기] → 창 확인 → 첫 레시피가 골라지고 '케이스별 하중' 탭·안내. 취소면 그대로."""
    p = ui.open()
    seen = []

    def drive(d):  # noqa: ANN001, ANN202
        seen.append(d)
        d.set_picked(ui.recipe)
        d.submit()
    p.run_library_dialog = lambda d: d.reject()
    ui.bar.load_btn.click()
    assert p.method_id == ui.mid
    p.run_library_dialog = drive
    ui.bar.load_btn.click()
    assert isinstance(seen[0], rd.RecipeLoadDialog) and p.method_id == ui.recipe
    assert p.tabs.currentIndex() == p.tab_index("loads")
    assert "하중을 정하고 [시험 레시피 확정]" in p.message.text()
    assert ui.bar.text == f"라이브러리 {ui.recipe} v1"


def test_load_from_panel_saves_the_edit_first(ui):
    p = ui.open()
    p.show_tab("jig")
    ui.fs_spin.setValue(0.25)
    assert p.unsaved
    p.run_library_dialog = lambda d: d.reject()
    ui.bar.load_btn.click()
    assert ui.friction() == 0.25 and not p.unsaved


def test_rig_combo_defaults_to_the_rig_tab(rig_ui):
    p = rig_ui.open()
    seen = []
    p.run_library_dialog = lambda d: seen.append((d.rig_id(), d.rig_combo.count(), d.rig_combo.isEnabled()))
    rig_ui.bar.load_btn.click()
    assert seen == [(p.rig_combo.currentData(), p.rig_combo.count(), True)]


def _clash(u: Ui) -> rd.RecipeLoadDialog:
    """등록한 레시피 my_rear의 시험기 설정과 다르게 이 프로젝트 시험기를 옮기고 확정까지 한 뒤 불러오기 창."""
    u.confirm()
    u.lib.register("rig", u.mid, "my_rear", True, None)
    u.move_mount(41.0)
    m = u.method()
    u.app.recipe_links.save_method("rig", replace(m, rig=u.app.rigs.get(RIG).config))
    u.confirm()
    d = _load_dialog(u)
    d.set_picked("my_rear")
    return d


def test_load_rig_conflict_adds_a_new_rig_by_default(rig_ui):
    d = _clash(rig_ui)
    w = d.rig_choice("my_rear")
    assert w is not None and w.choice() == "add"
    assert "장착 중심" in w.reason.text() and w.add_radio.text() == rm.ADD_RIG
    assert w.replace_radio.text() == "지금 시험기 설정 바꾸기 — 조합 1개 재확정 필요"
    assert not d.rig_combo.isEnabled()                          # 저장된 시험기를 쓰는 레시피라 고를 것이 없다
    d.confirm = lambda _t: pytest.fail("추가는 묻지 않는다")
    assert d.submit()
    assert rig_ui.method("my_rear").rig.rig_id != RIG
    assert rig_ui.lib.status("rig", rig_ui.mid).can_register    # 지금 확정은 그대로
    assert d.rig_choice("comp_rear") is None


def test_load_rig_conflict_replace_asks_with_the_combos(rig_ui):
    d = _clash(rig_ui)
    d.set_rig_choice("my_rear", "replace")
    assert "다시 확정해야 하는 조합 1개: chit_rear × pkg_a" in d.rig_choice("my_rear").reason.text()
    asked = []
    d.confirm = lambda text: bool(asked.append(text))
    assert not d.submit() and "chit_rear × pkg_a" in asked[0] and rig_ui.lib.status("rig", rig_ui.mid).can_register
    d.confirm = lambda _t: True
    assert d.submit() and rig_ui.method("my_rear").rig.rig_id == RIG
    assert not rig_ui.lib.status("rig", rig_ui.mid).can_register
    d = _load_dialog(rig_ui)                                    # 고르기를 풀면 고르기 줄도 사라진다
    d.set_picked("my_rear")
    n = d.table.rowCount()
    d.set_picked("my_rear", False)
    assert d.rig_choice("my_rear") is None and d.table.rowCount() <= n


# ---------------------------------------------------------------- 등록

def test_register_new_recipe_from_panel(ui):
    """참조가 없으면 새 레시피가 기본. 등록하면 상태 줄이 그 버전으로 바뀐다."""
    ui.confirm()
    p = ui.open()
    seen = []

    def drive(d):  # noqa: ANN001, ANN202
        seen.append((d.is_new, d.id_edit.text(), d.register_btn.isEnabled()))
        d.set_new("my_recipe")
        d.submit()
    p.run_library_dialog = drive
    ui.bar.register_btn.click()
    assert seen == [(True, ui.mid, True)]
    assert ui.bar.text == "라이브러리 my_recipe v1" and "my_recipe v1" in p.message.text()
    assert ui.lib.versions("my_recipe")[-1].rev == 1


def test_register_update_shows_changes_and_adds_a_version(ui):
    """참조가 있으면 갱신이 기본: 바뀐 값 표(최신 버전 · 지금), 다음 버전 번호, 메모."""
    ui.load()
    ui.set_friction(0.15, ui.recipe)
    ui.confirm(ui.recipe)
    p = ui.open()
    p.show_library_method(ui.recipe)
    seen = []

    def drive(d):  # noqa: ANN001, ANN202
        d.show()
        seen.append(d)
        assert not d.is_new and d.target() == ui.recipe
        assert "v1 → v2" in d.update_note.text()
        assert d.table.texts() == [("정적 마찰 μs", "0", "0.15")]
        assert [d.table.horizontalHeaderItem(i).text() for i in range(3)] == ["바뀐 값", "v1", "지금"]
        d.note_edit.setText("마찰을 넣음")
        assert d.submit()
    p.run_library_dialog = drive
    assert p.register_to_library()                              # 창 안 단언이 시험에 보이게 직접 부른다(버튼은 앞 시험)
    last = ui.lib.versions(ui.recipe)[-1]
    assert seen and (last.rev, last.note, last.builtin) == (2, "마찰을 넣음", False)
    assert ui.bar.text == f"라이브러리 {ui.recipe} v2" and f"{ui.recipe} v2" in p.message.text()


def test_register_same_values_only_links(ui):
    ui.publish(0.2)
    d = rd.RecipeRegisterDialog(ui.lib, ui.kind, ui.mid, ui.recipe)
    assert d.register_btn.text() == "이 버전에 연결" and d.table.rowCount() == 0
    assert d.submit() and d.linked and d.registered.rev == 2 and len(ui.lib.versions(ui.recipe)) == 2


def test_register_id_rules_and_targets(ui):
    ui.confirm()
    d = rd.RecipeRegisterDialog(ui.lib, ui.kind, ui.mid)
    d.show()
    for bad in ("Bad Name", ui.recipe):                         # 쓸 수 없는 글자, 이미 있는 이름
        d.set_new(bad)
        assert not d.register_btn.isEnabled() and d.message.text(), bad
    d.set_new("")
    assert not d.register_btn.isEnabled() and not d.submit()
    d.set_update(ui.recipe)
    assert d.target() == ui.recipe and d.register_btn.isEnabled()
    assert d.target_combo.isVisible() == (d.target_combo.count() > 1) == (ui.kind == "rig")


def test_register_conflict_recomputes_and_stays_open(ui):
    """그 사이 다른 곳에서 새 버전이 등록되면 창을 닫지 않고 새 최신 버전과 다시 비교해 보인다."""
    ui.load()
    ui.set_friction(0.15, ui.recipe)
    ui.confirm(ui.recipe)
    d = rd.RecipeRegisterDialog(ui.lib, ui.kind, ui.recipe, ui.recipe)
    d.show()
    assert "v1 → v2" in d.update_note.text()
    ui.publish(0.3)                                             # v2가 먼저 생겼다
    assert not d.submit() and d.isVisible() and d.registered is None
    assert "다시 비교했습니다" in d.message.text() and "v2 → v3" in d.update_note.text()
    assert ("정적 마찰 μs", "0.3", "0.15") in d.table.texts()
    assert d.submit() and d.registered.rev == 3


# ---------------------------------------------------------------- 새 버전으로 바꾸기

def test_update_to_the_new_version_from_panel(ui):
    ui.load()
    ui.confirm(ui.recipe)
    ui.publish(0.2)
    p = ui.open()
    p.show_library_method(ui.recipe)
    assert ui.bar.update_btn.text() == "v2로 바꾸기"
    seen = []
    p.run_library_dialog = lambda d: (seen.append(d), d.reject())
    ui.bar.update_btn.click()
    assert isinstance(seen.pop(), rd.RecipeUpdateDialog) and ui.friction(ui.recipe) == 0.0     # 취소

    def drive(d):  # noqa: ANN001, ANN202
        d.show()
        seen.append(d)
        assert ("정적 마찰 μs", "0", "0.2") in d.table.texts()
        assert d.update_btn.text() == "v2로 바꾸기" and d.cancel_btn.isDefault()
        assert d.affected_label.isVisible() and f"{ui.recipe} × pkg_a" in d.affected_label.text()
        assert not d.rig_choice.isVisible()
        assert d.submit()
    p.run_library_dialog = drive
    assert p.update_from_library()                              # 창 안 단언이 시험에 보이게 직접 부른다
    assert seen and ui.friction(ui.recipe) == 0.2 and ui.method(ui.recipe).applies_to == ("pkg_a", "pkg_b")
    assert ui.bar.text == f"라이브러리 {ui.recipe} v2" and not ui.bar.update_btn.isVisible()
    assert "[시험 레시피 확정]" in p.message.text() and ui.fs_spin.value() == pytest.approx(0.2)


def test_update_refusal_keeps_the_dialog_open(ui, monkeypatch):
    ui.load()
    ui.publish(0.2)
    d = rd.RecipeUpdateDialog(ui.lib, ui.kind, ui.recipe)
    d.show()
    refused = LoadResult(ui.recipe, 2, ui.recipe, "케이스 c1이 쓰는 조건이 없어집니다")
    monkeypatch.setattr(type(ui.lib), "update", lambda *_a, **_k: refused)
    assert not d.submit() and d.isVisible() and d.updated is None
    assert "케이스 c1이 쓰는 조건이 없어집니다" in d.message.text()


def test_update_rig_conflict_choice(rig_ui):
    """새 버전의 시험기 설정이 다르고 다른 확정 시험 레시피가 그 시험기를 쓰면 고르게 한다."""
    u = rig_ui
    u.confirm()
    u.lib.register("rig", u.mid, "my_rear", True, None)
    u.load("my_rear")
    u.move_mount(41.0)
    m = u.method()
    u.app.recipe_links.save_method("rig", replace(m, rig=u.app.rigs.get(RIG).config))
    u.confirm()
    u.lib.register("rig", u.mid, "my_rear", False, 1)           # v2 = 옮긴 설정
    u.move_mount(42.0)
    u.app.recipe_links.save_method("rig", replace(u.method(), rig=u.app.rigs.get(RIG).config))
    u.confirm()
    d = rd.RecipeUpdateDialog(u.lib, "rig", "my_rear")
    d.show()
    assert d.rig_choice.isVisible() and d.rig_choice.choice() == "add"
    assert "조합 1개 재확정 필요" in d.rig_choice.replace_radio.text()
    d.set_rig_choice("replace")
    assert "chit_rear × pkg_a" in d.affected_label.text()
    assert d.submit() and u.method("my_rear").rig.rig_id == RIG
    assert not u.lib.status("rig", u.mid).can_register


# ---------------------------------------------------------------- 창 크기

def _overlaps(dialog) -> list[str]:  # noqa: ANN001
    """창 안에서 서로 겹치거나 창 밖으로 나간 칸(창의 직계 자식끼리)."""
    kids = [w for w in dialog.children() if isinstance(w, QWidget) and w.isVisible() and not w.isWindow()]
    out = [f"{type(a).__name__}/{type(b).__name__}" for i, a in enumerate(kids) for b in kids[i + 1:]
           if a.geometry().intersects(b.geometry())]
    return out + [type(w).__name__ for w in kids if not dialog.rect().contains(w.geometry())]


def test_dialogs_do_not_overlap_at_the_smallest_size(rig_ui, pump):
    """창을 가장 작게 줄여도(시험기 고르기·안내가 다 보일 때) 칸이 겹치거나 잘리지 않는다."""
    d = _clash(rig_ui)
    rig_ui.load("comp_rear")
    d.set_picked("comp_rear")
    d.set_rig_choice("my_rear", "replace")
    assert d.notes.text()
    ref = rd.RecipeRegisterDialog(rig_ui.lib, "rig", rig_ui.mid, "my_rear")
    upd = rd.RecipeUpdateDialog(rig_ui.lib, "rig", "comp_rear")
    for dlg in (d, ref, upd):
        dlg.show()
        dlg.resize(dlg.minimumWidth(), 100)
        pump(lambda: False, 0.1)
        assert _overlaps(dlg) == [], type(dlg).__name__


def test_new_rig_choice_row_is_scrolled_into_view(rig_ui, pump):
    _clash(rig_ui)
    d = _load_dialog(rig_ui)
    d.show()
    d.resize(d.minimumWidth(), 100)
    pump(lambda: False, 0.1)
    d.set_picked("my_rear")
    pump(lambda: False, 0.1)
    w = d.rig_choice("my_rear")
    top = w.mapTo(d.table.viewport(), QPoint(0, 0)).y()
    assert 0 <= top and top + w.height() <= d.table.viewport().height()
