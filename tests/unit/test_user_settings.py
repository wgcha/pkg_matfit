from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.infrastructure.files.user_settings import (
    JsonUserSettings, ReadOnlyUserSettings, default_settings_path,
)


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


def _proj(root, name):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "project.json").write_text("{}", encoding="utf-8")
    return str(d)


def test_pinned_survive_recent_limit_and_toggle(tmp_path):
    s = JsonUserSettings(tmp_path / "s.json")
    s.add_recent_project("C:/keep")
    assert s.set_project_pinned("C:/keep", True) == ("C:/keep",)
    assert s.set_project_pinned("c:\\KEEP", True) == ("C:/keep",)       # 정규화 경로로 중복 없음
    s.set_project_pinned("C:/b", True)
    for i in range(12):
        s.add_recent_project(f"C:/p{i}")
    assert all(not r.lower().endswith("keep") for r in s.recent_projects())   # 최근에서는 밀려남
    assert s.pinned_projects() == ("C:/keep", "C:/b")                        # 고정은 유지
    assert len(s.recent_projects()) == 10
    assert s.set_project_pinned("C:/KEEP", False) == ("C:/b",)
    assert JsonUserSettings(tmp_path / "s.json").pinned_projects() == ("C:/b",)


def test_remove_and_prune_missing(tmp_path):
    s = JsonUserSettings(tmp_path / "s.json")
    a, b = _proj(tmp_path, "a"), _proj(tmp_path, "b")
    gone1, gone2 = str(tmp_path / "gone1"), str(tmp_path / "gone2")
    for p in (gone1, a, b, gone2):
        s.add_recent_project(p)
    s.set_project_pinned(gone1, True)
    s.set_project_pinned(a, True)
    s.remove_recent_project(b.upper())
    assert all(p != b for p in s.recent_projects())
    s.remove_recent_project(a)                                  # 최근·고정 모두에서
    assert a not in s.recent_projects() and a not in s.pinned_projects()
    s.add_recent_project(a)
    removed = s.prune_missing_projects()
    assert set(removed) == {gone1, gone2}
    assert s.recent_projects() == (a,) and s.pinned_projects() == ()
    assert s.prune_missing_projects() == ()


def test_old_settings_file_without_pinned_key(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"recent_projects": ["C:/a", "C:/b"], "optimizer.adaptive": true}', encoding="utf-8")
    s = JsonUserSettings(p)
    assert s.pinned_projects() == () and s.recent_projects() == ("C:/a", "C:/b")
    s.set_project_pinned("C:/b", True)
    assert s.get("optimizer.adaptive") is True and s.recent_projects() == ("C:/a", "C:/b")
    p.write_text('{"pinned_projects": "oops"}', encoding="utf-8")   # 형식이 틀린 값은 무시
    assert s.pinned_projects() == ()


@pytest.mark.parametrize("raw", [b"{not json", b"[1, 2]", b"\xff\xfe", b'"text"'])
def test_read_only_reader_never_renames_or_writes(tmp_path, raw):
    """에이전트·agent connect용 읽기 전용 목록(단계 20 §10.5): 못 읽는 파일은 빈 목록 + 사유, 이름을 바꾸거나 쓰지 않는다.
    GUI용 JsonUserSettings의 `.bad` 복구는 그대로(test_broken_file_recovered)."""
    p = tmp_path / "settings.json"
    r = ReadOnlyUserSettings(p)
    assert r.recent_projects() == () and r.pinned_projects() == () and r.problem() is None   # 파일 없음
    assert not tmp_path.joinpath("settings.json").exists()
    p.write_bytes(raw)
    assert r.recent_projects() == () and r.pinned_projects() == ()
    assert str(p) in r.problem() and "그대로" in r.problem()
    assert [x.name for x in tmp_path.iterdir()] == ["settings.json"] and p.read_bytes() == raw
    p.write_text(json.dumps({"recent_projects": ["C:/a", 3, "C:/b"], "pinned_projects": ["C:/b"]}), encoding="utf-8")
    assert r.recent_projects() == ("C:/a", "C:/b") == JsonUserSettings(p).recent_projects()
    assert r.pinned_projects() == ("C:/b",) and r.problem() is None and r.path == p
