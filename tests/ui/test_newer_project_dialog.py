"""더 새 버전에서 저장한 프로젝트를 열 때의 확인 창과 GUI 시작 때의 설정 백업(계약 deploy-version-guard)."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from ap_pkg_matfit import __version__
from ap_pkg_matfit.ui import __main__ as gui


@pytest.fixture
def newer(project):
    """99.0.0이 저장했고 이 버전이 모르는 값이 하나 있는 프로젝트."""
    root = project.root
    (root / "config" / "app_version.json").write_text('{"last": "99.0.0", "newest": "99.0.0"}', encoding="utf-8")
    p = root / "project.json"
    p.write_text(json.dumps({**json.loads(p.read_text(encoding="utf-8")), "future_setting": 1}), encoding="utf-8")
    return root


@pytest.fixture
def opener(qapp, tmp_path):
    op = gui.ProjectOpener(profile="mock_test", no_worker=True, library_root=tmp_path / "lib")
    yield op
    if op.window is not None:
        op.window.close()


def test_declining_keeps_the_project_closed_and_unchanged(opener, newer):
    before = (newer / "project.json").read_bytes()
    asked = []
    opener.ask_newer = lambda parent, info: asked.append(info) or False
    assert opener.open_project(str(newer)) is False
    assert opener.window is None and [i.lost for i in asked] == [("future_setting",)]
    assert (newer / "project.json").read_bytes() == before and not (newer / "backups").exists()


def test_accepting_opens_and_backs_up_on_first_save(opener, newer):
    before = (newer / "project.json").read_bytes()
    opener.ask_newer = lambda parent, info: True
    assert opener.open_project(str(newer)) is True
    assert __version__ in opener.window.windowTitle()
    s = opener.window.app.project_service
    s.save(dataclasses.replace(s.load(), name="accepted"))
    (b,) = (newer / "backups").iterdir()
    assert (b / "project.json").read_bytes() == before


def test_same_version_project_does_not_ask(opener, project):
    opener.ask_newer = lambda parent, info: pytest.fail("묻지 않아야 한다")
    assert opener.open_project(str(project.root)) is True


@pytest.mark.parametrize("label, want", [("백업하고 열기", True), ("열지 않기", False)])
def test_question_buttons(qapp, monkeypatch, label, want):
    seen = {}

    def fake_exec(box):
        seen.update(text=box.text(), default=box.defaultButton().text(), escape=box.escapeButton().text())
        next(b for b in box.buttons() if b.text() == label).click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    info = type("N", (), {"saved_with": "99.0.0", "lost": ("a", "b")})()
    assert gui.ask_open_newer(None, info) is want
    assert "99.0.0" in seen["text"] and __version__ in seen["text"] and "2개" in seen["text"]
    assert seen["default"] == seen["escape"] == "열지 않기"


def test_settings_backup_uses_the_settings_folder(qapp):
    d = Path(os.environ["AP_PKG_MATFIT_SETTINGS"]).parent
    d.mkdir(parents=True, exist_ok=True)
    (d / "machine_profile.json").write_text("{}", encoding="utf-8")
    made = gui.backup_settings_on_update()
    assert made is not None and made.parent == d / "backups" and (made / "machine_profile.json").is_file()
    assert gui.backup_settings_on_update() is None
