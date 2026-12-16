"""v1 변환 창·여는 흐름(단계 18 D3 §6·§7.8): 실제 키 입력(QTest keyClick·keyClicks, Return·Space·Esc)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from ap_pkg_matfit.application.migrate_v1 import CANCEL_MSG
from ap_pkg_matfit.bootstrap import build_v1_migration
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.infrastructure.files.user_settings import JsonUserSettings
from ap_pkg_matfit.ui import __main__ as gui
from ap_pkg_matfit.ui.v1_convert import HARDLINK_TEXT, TITLE, V1ConvertDialog
from tests.fixtures import v1_projects as V
from tests.fixtures.v1_migration import tree_snapshot

_PLAN, _RUN, _DONE, _FAIL = range(4)


@pytest.fixture(scope="module")
def v1_src(tmp_path_factory):
    """읽기만 하는 v1 원본(굽힘 템플릿: 작고 빠름)."""
    return V.build_v1(tmp_path_factory.mktemp("v1") / "proj", "tpl_bending_3point").root


def _ready(dlg, pump) -> None:  # noqa: ANN001
    assert pump(lambda: dlg.plan is not None or dlg.error is not None, 60), "계획이 끝나지 않음"
    assert dlg.plan is not None, dlg.error
    pump(lambda: False, 0.05)


def _type_dest(dlg, text: str) -> None:  # noqa: ANN001
    dlg.dest_edit.setFocus()
    QTest.keyClick(dlg.dest_edit, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClicks(dlg.dest_edit, text)


def _space(btn) -> None:  # noqa: ANN001
    btn.setFocus()
    QTest.keyClick(btn, Qt.Key_Space)


def _dialog(src, pump, migration=None) -> V1ConvertDialog:  # noqa: ANN001
    dlg = V1ConvertDialog(src, migration or build_v1_migration())
    dlg.show()
    _ready(dlg, pump)
    return dlg


def test_plan_page_dest_exists_suggest_and_return_converts(qapp, v1_src, tmp_path, pump):
    before = tree_snapshot(v1_src)
    dlg = _dialog(v1_src, pump)
    assert dlg.windowTitle() == TITLE and dlg.width() <= 1280 and dlg.height() <= 720
    assert dlg.summary.text().startswith("PKG 1 · 시편 1 · 케이스 2(굽힘 2 · CHIT 0 · 그 밖 0)")
    assert "다시 확정할 조합 1개" in dlg.summary.text() and "남은 공간" in dlg.summary.text()
    assert dlg.dest() == f"{v1_src}_v2" and dlg.convert_btn.isEnabled() and dlg.hardlink_check.text() == HARDLINK_TEXT
    taken = tmp_path / "taken"
    taken.mkdir()
    _type_dest(dlg, str(taken))
    assert dlg.dest_msg.isVisibleTo(dlg) and dlg.dest_msg.text() == f"이미 있는 폴더 — {taken}_2"
    assert dlg.suggest_btn.isVisibleTo(dlg) and not dlg.convert_btn.isEnabled()
    _space(dlg.suggest_btn)
    assert dlg.dest() == f"{taken}_2" and dlg.convert_btn.isEnabled() and not dlg.dest_msg.isVisibleTo(dlg)
    QTest.keyClick(dlg.dest_edit, Qt.Key_Return)                   # Return = [복사본으로 변환]
    assert pump(lambda: dlg.outcome is not None or dlg.pages.currentIndex() == _FAIL, 120), dlg.phase_label.text()
    assert dlg.pages.currentIndex() == _DONE, dlg.fail_text.text()
    assert dlg.done_title.text() == f"변환 완료: {taken}_2"
    assert "다시 확정할 조합 1개(굽힘 1 · CHIT 0)" in dlg.done_text.text()
    assert "원본은 그대로입니다" in dlg.done_text.text()
    QTest.keyClick(dlg.open_btn, Qt.Key_Return)                     # [복사본 열기](기본)
    assert dlg.result() == QDialog.Accepted and dlg.dest_path == f"{taken}_2"
    assert json.loads((Path(dlg.dest_path) / "project.json").read_text(encoding="utf-8"))["schema_version"] == 2
    assert tree_snapshot(v1_src) == before


def test_blocker_disables_convert_and_bad_name(qapp, v1_src, pump):
    dlg = _dialog(v1_src, pump)
    _type_dest(dlg, str(v1_src / "inside_v2"))                     # 원본 안 → 막는 것
    assert not dlg.convert_btn.isEnabled() and "원본 폴더 안" in dlg.blockers.text() and dlg.blockers.isVisibleTo(dlg)
    QTest.keyClick(dlg.dest_edit, Qt.Key_Return)
    assert dlg.pages.currentIndex() == _PLAN                       # 꺼진 버튼은 Return으로도 안 눌린다
    _type_dest(dlg, str(v1_src.parent / "CON"))
    assert not dlg.convert_btn.isEnabled() and "예약 이름" in dlg.blockers.text()
    _type_dest(dlg, "relative")
    assert not dlg.convert_btn.isEnabled() and "전체 경로" in dlg.blockers.text()
    _type_dest(dlg, str(v1_src.parent / "fine_v2"))
    assert dlg.convert_btn.isEnabled() and not dlg.blockers.isVisibleTo(dlg)
    QTest.keyClick(dlg, Qt.Key_Escape)                              # Esc = 닫기(변환 없음)
    assert dlg.result() == QDialog.Rejected and not (v1_src.parent / "fine_v2").exists()


class _Slow:
    """변환을 느리게(취소 물음마다 잠깐 쉼) — 진행 쪽에서 [취소]를 누를 시간."""

    def __init__(self, inner) -> None:  # noqa: ANN001
        self._inner = inner

    def __getattr__(self, name: str):  # noqa: ANN204
        return getattr(self._inner, name)

    def convert(self, src, dest=None, *, hardlink=True, progress=None, cancel=None):  # noqa: ANN001, ANN201
        import time

        def slow() -> bool:
            time.sleep(0.1)
            return bool(cancel and cancel())
        return self._inner.convert(src, dest, hardlink=hardlink, progress=progress, cancel=slow)


def _press_yes_later() -> None:
    def go() -> None:
        box = QApplication.activeModalWidget()
        if isinstance(box, QMessageBox):
            _space(box.button(QMessageBox.Yes))
        else:
            QTimer.singleShot(20, go)
    QTimer.singleShot(20, go)


def test_cancel_during_progress_asks_and_cleans(qapp, v1_src, tmp_path, pump):
    before = tree_snapshot(v1_src)
    dlg = _dialog(v1_src, pump, _Slow(build_v1_migration()))
    _type_dest(dlg, str(tmp_path / "out_v2"))
    QTest.keyClick(dlg.dest_edit, Qt.Key_Return)
    assert pump(lambda: dlg.pages.currentIndex() == _RUN and dlg.phase_label.text().startswith("복사"), 30), (dlg.pages.currentIndex(), dlg.phase_label.text(), dlg.error, dlg.fail_text.text())
    _press_yes_later()
    _space(dlg.run_cancel_btn)                                     # [취소] → 확인 창 → 예
    assert pump(lambda: dlg.pages.currentIndex() == _FAIL, 60)
    assert dlg.error is not None and dlg.error.code == ErrorCode.CANCELLED and CANCEL_MSG in dlg.fail_text.text()
    assert "원본은 바뀌지 않았습니다." in dlg.fail_note.text()
    assert not (tmp_path / "out_v2").exists() and not [p for p in tmp_path.iterdir() if ".tmp-" in p.name]
    assert tree_snapshot(v1_src) == before
    _space(dlg.retry_btn)                                          # [다시 시도] → 1쪽(계획 다시)
    _ready(dlg, pump)
    assert dlg.pages.currentIndex() == _PLAN and dlg.convert_btn.isEnabled()
    dlg.reject()


# ---------------------------------------------------------------- 여는 흐름(ui/__main__)

def _drive(action: str, pump):  # noqa: ANN001, ANN202
    """`run_dialog` 대신: 창을 띄워 키로 조작한다. convert = Return(변환) → Return([복사본 열기]), cancel = Esc."""
    seen = []

    def run(dlg) -> bool:  # noqa: ANN001
        seen.append(dlg)
        dlg.show()
        _ready(dlg, pump)
        if action == "cancel":
            QTest.keyClick(dlg, Qt.Key_Escape)
        else:
            QTest.keyClick(dlg.dest_edit, Qt.Key_Return)
            assert pump(lambda: dlg.pages.currentIndex() in (_DONE, _FAIL), 120)
            assert dlg.pages.currentIndex() == _DONE, dlg.fail_text.text()
            QTest.keyClick(dlg.open_btn, Qt.Key_Return)
        return dlg.result() == QDialog.Accepted
    run.seen = seen   # type: ignore[attr-defined]
    return run


def _v2_project(root: Path) -> str:
    from tests.fixtures.make_project import make_project
    return str(make_project(root, budgets=(4, 3)).root)


def _opener(tmp_path, pump, action: str) -> gui.ProjectOpener:  # noqa: ANN001
    op = gui.ProjectOpener(profile="mock_test", no_worker=True, library_root=tmp_path / "lib")
    op.run_dialog = _drive(action, pump)
    op.errors = []                                                   # type: ignore[attr-defined]
    op.show_error = lambda parent, msg: op.errors.append(msg)       # type: ignore[attr-defined]
    return op


def test_open_v1_converts_opens_copy_and_records_recent(qapp, tmp_path, pump):
    src = V.build_v1(tmp_path / "proj", "tpl_bending_3point").root
    before = tree_snapshot(src)
    op = _opener(tmp_path, pump, "convert")
    assert op.open_project(str(src))
    dest = Path(f"{src}_v2")
    win = op.window
    assert Path(win.app.project_root) == dest.resolve()
    settings = JsonUserSettings(Path(os.environ["AP_PKG_MATFIT_SETTINGS"]))
    assert str(dest.resolve()) in settings.recent_projects() and str(src) not in settings.recent_projects()
    # 조합 현황 칸: 재확정 필요 + v1 사유, 해시 "-"
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    pump(lambda: False, 0.1)
    mx = mp.bend.matrix
    cells = [(m, p) for m in mx.methods for p in mx.packages if mx.cell(m, p) is not None]
    assert cells
    m, p = cells[0]
    item = mx.table.item(mx.packages.index(p), mx.methods.index(m) + 1)
    assert item.text() == "재확정 필요"
    assert "v1 변환 — 다시 확정 (v1에서 확정한 적 없음)" in item.toolTip() and "해시 -" in item.toolTip()
    assert tree_snapshot(src) == before and not (tmp_path / "lib").exists()
    op.stop()


def test_startup_cancel_opens_next_v2_recent_or_nothing(qapp, tmp_path, pump):
    src = V.build_v1(tmp_path / "proj", "tpl_bending_3point").root
    before = tree_snapshot(src)
    settings = JsonUserSettings(tmp_path / "s.json")
    # --project로 준 v1을 취소 → 창 없음
    op = _opener(tmp_path, pump, "cancel")
    assert op.start(str(src), settings, tmp_path) is False and op.window is None
    # 자동으로 고른 것(현재 폴더)을 취소, 최근에 v2가 없으면 → 창 없음
    assert op.start(None, settings, src) is False and op.window is None
    # 최근에 v2가 있으면 그것을 연다
    v2 = _v2_project(tmp_path / "v2proj")
    settings.add_recent_project(v2)
    settings.add_recent_project(str(src))
    op = _opener(tmp_path, pump, "cancel")
    assert op.start(None, settings, tmp_path / "elsewhere") is True
    assert Path(op.window.app.project_root) == Path(v2).resolve() and len(op.run_dialog.seen) == 1
    assert tree_snapshot(src) == before
    op.stop()


def test_env_page_v1_cancel_keeps_window_and_unknown_schema_errors(qapp, tmp_path, pump):
    src = V.build_v1(tmp_path / "proj", "tpl_bending_3point").root
    before = tree_snapshot(src)
    v2 = _v2_project(tmp_path / "v2proj")
    odd = tmp_path / "odd"
    odd.mkdir()
    (odd / "project.json").write_text(json.dumps({"project_id": "odd", "schema_version": 9}), encoding="utf-8")
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "project.json").write_text("{not json", encoding="utf-8")
    op = _opener(tmp_path, pump, "cancel")
    assert op.open_project(v2)
    win = op.window
    settings = win.app.user_settings
    for p in (str(odd), str(src)):
        settings.add_recent_project(p)
    env = win.pages["env"]
    env.refresh_recent()
    texts = {env.recent_list.item(i).data(Qt.UserRole): env.recent_list.item(i).text()
             for i in range(env.recent_list.count())}
    assert "(v1 — 열면 변환)" in texts[str(src)] and "(열 수 없음)" in texts[str(odd)]
    win.project_open_requested.emit(str(src))                    # [폴더 열기]·최근 목록과 같은 흐름 → 취소
    assert op.window is win and win.isVisible() and len(op.run_dialog.seen) == 1
    win.project_open_requested.emit(str(odd))
    win.project_open_requested.emit(str(broken))
    assert op.window is win and win.isVisible()
    assert len(op.errors) == 2 and "알 수 없는 프로젝트 스키마: 9" in op.errors[0]
    assert gui.OPEN_ERROR.format(message="x") == "이 프로젝트를 열 수 없습니다: x"
    assert tree_snapshot(src) == before
    op.stop()
