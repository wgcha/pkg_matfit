from __future__ import annotations

from ap_pkg_matfit.infrastructure.files.user_settings import JsonUserSettings, default_settings_path


def test_recent_projects_limit_order_and_dedup(tmp_path):
    s = JsonUserSettings(tmp_path / "cfg" / "settings.json")
    assert s.recent_projects() == ()
    for i in range(11):
        s.add_recent_project(str(tmp_path / f"p{i}"))
    r = s.recent_projects()
    assert len(r) == 10 and r[0].endswith("p10") and r[-1].endswith("p1")
    again = s.add_recent_project(str(tmp_path / "P5").upper().replace("P5", "p5"))
    assert again[0].endswith("p5") and len(again) == 10
    s.add_recent_project(str(tmp_path / "P3"))      # 대소문자 무시 중복(p3)
    assert sum(1 for x in s.recent_projects() if x.lower().endswith("p3")) == 1
    assert JsonUserSettings(tmp_path / "cfg" / "settings.json").recent_projects() == s.recent_projects()


def test_get_set(tmp_path):
    s = JsonUserSettings(tmp_path / "s.json")
    assert s.get("theme", "x") == "x"
    s.set("theme", "dark")
    assert s.get("theme") == "dark"
    s.add_recent_project("C:/a")
    assert s.get("theme") == "dark"


def test_broken_file_recovered(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{not json", encoding="utf-8")
    s = JsonUserSettings(p)
    assert s.recent_projects() == ()
    assert (tmp_path / "settings.json.bad").read_text(encoding="utf-8") == "{not json"
    s.add_recent_project("C:/a")
    assert s.recent_projects() == ("C:/a",)


def test_default_path_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "x.json"))
    assert default_settings_path() == tmp_path / "x.json"
    monkeypatch.delenv("AP_PKG_MATFIT_SETTINGS")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert default_settings_path() == tmp_path / "ap_pkg_matfit" / "settings.json"
