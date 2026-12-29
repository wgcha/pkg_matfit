"""시험기 칸 `RigBox`(단계 28 B1): 소형충격 패널 없이 가져오기 → 역할 → 장착·측정 설정이 저장되고 탭에 알린다. 같은 시험기를
두 탭이 고쳐도 신호 → `reload`로 서로 맞는다. 값은 모두 예시 값이다."""
from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.ui.mesh_view import MeshViewer
from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
from ap_pkg_matfit.ui.pages.rig_box import RigBox
from tests.fixtures.chit_project import FULL_RIG, FULL_RIG_ID, make_chit_project
from tests.fixtures.combo_project import CHIT_METHOD_ID, make_combo_project


def _host(app, snapshots=()):  # noqa: ANN001, ANN202
    """시험 탭 대신: 칸이 부른 것을 적어 두고 배경 작업은 바로 돌린다."""
    h = SimpleNamespace(said=[], titles=[], tasks=[], events=[], viewer=MeshViewer())

    def run_task(what, fn, done):  # noqa: ANN001, ANN202
        h.tasks.append(what)
        done(fn())
        return True

    def viewer(title):  # noqa: ANN001, ANN202
        h.titles.append(title)
        return h.viewer
    h.box = RigBox(app, say=lambda text, tone: h.said.append((text, tone)), run_task=run_task, viewer=viewer,
                   snapshots=lambda: snapshots)
    h.box.selected.connect(lambda rec: h.events.append(f"selected {rec.model.rig_id}"))
    h.box.saved.connect(lambda: h.events.append("saved"))
    h.box.imported.connect(lambda: h.events.append("imported"))
    return h


def _pick_role(box, pid: int, role: str) -> None:  # noqa: ANN001
    cb = box.role_combo(pid)
    cb.setCurrentIndex(cb.findData(role))


def test_import_role_and_mount_are_saved_without_a_panel(qapp, tmp_path, pump):
    app = make_chit_project(tmp_path, datasets=False).app()
    h = _host(app)
    box = h.box
    box.reload()
    assert box.rig_combo.currentData() == STANDIN_RIG_ID and h.events == [f"selected {STANDIN_RIG_ID}"]
    assert not h.titles                                             # show를 켜지 않으면 3D는 건드리지 않는다

    # 가져오기: 배경 작업은 탭이 돌린다. 목록을 다시 읽고 알린 뒤 새 시험기를 고르고 3D에 보인다
    h.events.clear()
    assert box.import_rig(str(FULL_RIG), FULL_RIG_ID) and h.tasks == ["시험기 가져오기"]
    assert h.events == [f"selected {STANDIN_RIG_ID}", "imported", f"selected {FULL_RIG_ID}"]
    rec = app.rigs.get(FULL_RIG_ID)
    assert box.current_rig() == rec and box.part_table.rowCount() == len(rec.model.parts)
    assert h.said[-1][1] == "success" and "가져옴" in h.said[-1][0]
    assert FULL_RIG_ID in h.titles[-1] and len(h.viewer.canvas.faces)

    # 역할: 콤보를 바꾸면 바로 저장
    h.events.clear()
    pid = next(p for p, r in rec.config.roles if r == "fixed" and p != rec.config.interface.mount_pid)
    _pick_role(box, pid, "drop")
    assert pump(lambda: "saved" in h.events, 5)
    assert dict(app.rigs.get(FULL_RIG_ID).config.roles)[pid] == "drop"

    # 장착 파트·중심·축: 연달아 바꿔도 잠시 뒤 한 번만 저장
    h.events.clear()
    other = next(i for i in range(box.mount_combo.count()) if i != box.mount_combo.currentIndex())
    box.mount_combo.setCurrentIndex(other)
    box.center_spins[1].setValue(box.center_spins[1].value() + 2.5)
    want = (box.mount_combo.currentData(), box.center_spins[1].value())
    assert box.interface_pending and not h.events
    assert pump(lambda: not box.interface_pending, 5) and h.events == ["saved"]
    itf = app.rigs.get(FULL_RIG_ID).config.interface
    assert (itf.mount_pid, itf.mount_center[1]) == (want[0], pytest.approx(want[1]))

    # 저장하지 못하면 이유만 알리고 표를 되돌린다
    h.events.clear()
    assert not box.set_role(pid, "nope")
    assert h.said[-1][1] == "danger" and "saved" not in h.events and box.role_combo(pid).currentData() == "drop"


def test_untouched_mount_center_keeps_its_digits(qapp, tmp_path, pump):
    """칸은 소수 셋째 자리까지만 보이지만, 고치지 않은 칸은 보인 값으로 바꾸지 않는다."""
    app = make_chit_project(tmp_path, datasets=False).app()
    itf = app.rigs.get(STANDIN_RIG_ID).config.interface
    exact = (1.23456, -0.98765, itf.mount_center[2])
    app.rigs.set_interface(STANDIN_RIG_ID, replace(itf, mount_center=exact))
    box = _host(app).box
    box.reload()
    box.center_spins[1].setValue(2.5)
    assert box.flush_interface()
    assert app.rigs.get(STANDIN_RIG_ID).config.interface.mount_center == (exact[0], 2.5, exact[2])


def test_bottom_fix_row_says_what_is_constrained(qapp, tmp_path, pump):
    """'밑면 고정(SPC)' 줄: 해석에 들어가는 시험기 구속. 뺀 파트는 빠지고, 장착·측정 설정을 저장해도 그대로다."""
    app = make_chit_project(tmp_path, datasets=False).app()
    box = _host(app).box
    box.reload()
    both = "STAGE 밑면: 충격 방향 병진만 자유, 나머지 고정\nSUPPORT 밑면: 모든 자유도 고정"
    assert box.base_fix_label.text() == both
    fix = app.rigs.get(STANDIN_RIG_ID).config.interface.base_fix
    box.center_spins[1].setValue(box.center_spins[1].value() + 1.0)
    assert box.flush_interface() and app.rigs.get(STANDIN_RIG_ID).config.interface.base_fix == fix
    for pid, _how in fix:
        assert box.set_role(pid, "drop")
    assert "프로그램이 넣는 구속 없음" in box.base_fix_label.text()


def test_drop_report_comes_from_the_tabs_snapshots(qapp, tmp_path):
    app = make_chit_project(tmp_path, datasets=False).app()
    for name, rig in (("m--a", "other"), ("m--b", STANDIN_RIG_ID)):
        d = app.project_root / "snap" / name
        d.mkdir(parents=True)
        (d / "recipe.json").write_text(json.dumps({"rig": {"rig_id": rig}}), encoding="utf-8")
        (d / "rig_fixed.json").write_text(json.dumps({"kept_parts": [1, 2], "dropped": [["contact", 3, name]]}),
                                          encoding="utf-8")
    h = _host(app, snapshots=[("m--a", "snap/m--a"), ("m--b", "snap/m--b")])
    h.box.reload()
    assert h.box.drop_table.rowCount() == 1 and h.box.drop_table.item(0, 2).text() == "m--b"
    assert "m--b" in h.box.drop_label.text()


def test_two_tabs_on_the_same_rig_follow_each_other(qapp, tmp_path, pump):
    """한 탭의 `saved` → 다른 탭의 `reload`: 칸과 상태가 맞고, 다시 채우는 것이 저장을 또 부르지 않는다."""
    app = make_combo_project(tmp_path, cases=False, chit=True).app()
    assert all(r.error is None for r in app.recipe_links.confirm_combos("rig", CHIT_METHOD_ID, ["pkg_a", "pkg_b"]))
    chit, h = ChitPanel(app), _host(app)
    chit.show()
    h.box.reload()
    h.box.saved.connect(lambda: (chit.rig_box.reload(), chit.packages_changed()))
    chit.rig_box.saved.connect(h.box.reload)
    try:
        assert chit.tabs.widget(chit.tab_index("rig")) is chit.rig_box and chit.state_badge.state == "combo_done"
        rec = app.rigs.get(STANDIN_RIG_ID)
        a, b = [p for p, r in rec.config.roles if r == "fixed" and p != rec.config.interface.mount_pid][:2]
        assert h.box.set_role(a, "drop")
        assert chit.role_combo(a).currentData() == "drop" and chit.state_badge.state != "combo_done"
        chit.center_spins[0].setValue(chit.center_spins[0].value() + 1.0)
        assert pump(lambda: not chit.interface_pending, 5)
        assert h.box.center_spins[0].value() == chit.center_spins[0].value()
        assert chit.set_role(b, "drop") and h.box.role_combo(b).currentData() == "drop"
        assert h.events.count("saved") == 1 and not h.box.interface_pending and not chit.interface_pending
    finally:
        chit.close()
