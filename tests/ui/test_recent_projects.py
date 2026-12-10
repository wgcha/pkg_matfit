"""최근·고정 프로젝트: 환경 탭 카드, 헤더 메뉴, 시작 시 자동 열기(설정은 conftest가 임시 파일로 돌린다)."""
from __future__ import annotations

import json
import os

from PySide6.QtCore import Qt

from ap_pkg_matfit.ui.pages.env_page import EXISTS_ROLE, PIN_ROLE
from ap_pkg_matfit.ui.recent_projects import project_name, startup_project


def _proj(root, name, title=None):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "project.json").write_text(json.dumps({"name": title} if title else {"project_id": name}), encoding="utf-8")
    return str(d)


def _rows(env):
    lst = env.recent_list
    return [(lst.item(i).data(Qt.UserRole), bool(lst.item(i).data(PIN_ROLE)), bool(lst.item(i).data(EXISTS_ROLE)),
             lst.item(i).text()) for i in range(lst.count())]


def _select(env, path):
    for i in range(env.recent_list.count()):
        if env.recent_list.item(i).data(Qt.UserRole) == path:
            env.recent_list.setCurrentRow(i)
            return
    raise AssertionError(path)


def test_settings_are_isolated_from_real_appdata(tmp_path):
    assert os.environ["AP_PKG_MATFIT_SETTINGS"].startswith(str(tmp_path))


def test_env_card_order_pin_remove_missing(make_window, project, tmp_path):
    app = project.app()
    s = app.user_settings
    a, b = _proj(tmp_path, "a", "패키지 A"), _proj(tmp_path, "b")
    gone = str(tmp_path / "gone")
    for p in (gone, a, b):
        s.add_recent_project(p)
    s.set_project_pinned(a, True)
    win = make_window(app)
    env = win.pages["env"]
    rows = _rows(env)
    assert [r[0] for r in rows] == [a, b, gone]                # 고정 → 최근(고정 항목은 최근에서 빠짐)
    assert rows[0][1] and rows[0][3].startswith("고정 · 패키지 A") and env.recent_list.item(0).font().bold()
    assert rows[1][3].split("\n") == ["b", b]                  # project.json의 project_id
    assert not rows[2][2] and "(없음)" in rows[2][3]
    opened = []
    win.project_open_requested.connect(opened.append)
    # 없는 경로: 열기 불가
    _select(env, gone)
    assert not env.recent_open_btn.isEnabled()
    env._open_recent()
    env.recent_list.itemDoubleClicked.emit(env.recent_list.currentItem())
    assert opened == []
    # 고정/해제 문구 전환
    _select(env, b)
    assert env.recent_pin_btn.text() == "고정" and env.recent_open_btn.isEnabled()
    env.recent_pin_btn.click()
    assert s.pinned_projects() == (a, b) and env.recent_pin_btn.text() == "고정 해제"
    assert [r[0] for r in _rows(env)][:2] == [a, b]
    env.recent_pin_btn.click()
    assert s.pinned_projects() == (a,) and env.recent_pin_btn.text() == "고정"
    # 더블클릭 열기
    env.recent_list.itemDoubleClicked.emit(env.recent_list.currentItem())
    assert opened == [b]
    # 제거·정리
    _select(env, a)
    env.recent_remove_btn.click()
    assert a not in s.pinned_projects() and a not in s.recent_projects()
    assert a not in [r[0] for r in _rows(env)]
    env.recent_prune_btn.click()
    assert [r[0] for r in _rows(env)] == [b] and "1개" in env.recent_message.text()


def test_header_menu_opens_project(make_window, project, tmp_path):
    app = project.app()
    win = make_window(app)
    win.rebuild_recent_menu()
    acts = win.recent_menu.actions()
    assert len(acts) == 1 and acts[0].text() == "(없음)" and not acts[0].isEnabled()
    s = app.user_settings
    a, b = _proj(tmp_path, "a"), _proj(tmp_path, "b")
    gone = str(tmp_path / "gone")
    for p in (gone, b, a):
        s.add_recent_project(p)
    s.set_project_pinned(b, True)
    win.rebuild_recent_menu()
    acts = win.recent_menu.actions()
    assert [x.isSeparator() for x in acts] == [False, True, False, False]
    assert [x.data() for x in acts if not x.isSeparator()] == [b, a, gone]
    assert acts[0].text().startswith("고정 · ") and not acts[3].isEnabled() and acts[2].isEnabled()
    opened = []
    win.project_open_requested.connect(opened.append)
    acts[2].trigger()
    assert opened == [a]
    win.recent_menu.aboutToShow.emit()                         # 누를 때마다 다시 만든다
    assert len(win.recent_menu.actions()) == 4
    assert win.recent_button.menu() is win.recent_menu


def test_startup_project_choice(project, tmp_path):
    s = project.app().user_settings
    cwd = tmp_path / "plain"
    cwd.mkdir()
    old, newer = _proj(tmp_path, "old"), _proj(tmp_path, "newer")
    assert startup_project(None, s, cwd) == str(cwd)            # 최근 목록이 비면 현재 폴더
    s.add_recent_project(old)
    s.add_recent_project(newer)
    s.add_recent_project(str(tmp_path / "gone"))                # 가장 최근이지만 project.json 없음
    assert startup_project(None, s, cwd) == newer
    assert startup_project("X:/explicit", s, cwd) == "X:/explicit"   # --project 명시가 항상 우선
    here = _proj(tmp_path, "here")
    assert startup_project(None, s, here) == here               # 현재 폴더가 프로젝트면 그대로
    assert startup_project(None, None, cwd) == str(cwd)


def test_project_name_fallback(tmp_path):
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "project.json").write_text("{broken", encoding="utf-8")
    assert project_name(tmp_path / "bad") == "bad"
    assert project_name(_proj(tmp_path, "n", "이름")) == "이름"
