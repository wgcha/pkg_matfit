"""버전이 바뀔 때의 파일 안전장치: 백업·버전 기록·더 새 버전 프로젝트 저장 막기(계약 deploy-version-guard)."""
from __future__ import annotations

import dataclasses
import json
import shutil
from datetime import datetime, timezone

import pytest

from ap_pkg_matfit import __version__
from ap_pkg_matfit.application._codec import unknown_keys
from ap_pkg_matfit.application.project_service import ProjectManifest
from ap_pkg_matfit.bootstrap import AppOverrides, build_app, newer_project
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files import version_guard as vg
from tests.fixtures.make_project import make_project

NOW = datetime(2026, 12, 23, 1, 2, 3, tzinfo=timezone.utc)


def _json(p):
    return json.loads(p.read_text(encoding="utf-8"))


def _stamp(root, last, newest):
    p = root / vg.PROJECT_STAMP
    p.write_text(json.dumps({"last": last, "newest": newest}), encoding="utf-8")


def _add_future_keys(root):
    """더 새 버전이 더한 칸을 흉내 낸다(맨 위 하나, 케이스 안 하나)."""
    p = root / "project.json"
    d = _json(p)
    d["future_setting"] = {"a": 1}
    d["cases"][0]["future_field"] = 2
    p.write_text(json.dumps(d), encoding="utf-8")


def _backups(root):
    d = root / vg.BACKUP_DIR
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def _app(root):
    return build_app(root, "mock_test", AppOverrides(launch_worker=False))


def _rename(app, name):
    s = app.project_service
    s.save(dataclasses.replace(s.load(), name=name))


# ---------------------------------------------------------------- 버전·모르는 칸

@pytest.mark.parametrize("a, b, want", [
    ("0.3.0", "0.2.0", True), ("0.10.0", "0.9.9", True), ("1.0", "1.0.0", False), ("0.2.0", "0.2.0", False),
    ("0.1.9", "0.2.0", False), ("unknown", "0.2.0", False), (None, "0.2.0", False), ("0.3.0rc1", "0.2.0", False)])
def test_is_newer(a, b, want):
    assert vg.is_newer(a, b) is want


def test_app_version_is_comparable():
    assert vg.parse_version(__version__) is not None      # 못 읽는 버전이면 안전장치가 꺼진다


def test_unknown_keys_paths(project):
    raw = _json(project.root / "project.json")
    assert unknown_keys(ProjectManifest, raw) == ()
    _add_future_keys(project.root)
    assert unknown_keys(ProjectManifest, _json(project.root / "project.json")) == (
        "future_setting", "cases[0].future_field")


# ---------------------------------------------------------------- 프로젝트

def test_new_project_is_stamped_without_backup(project):
    assert _json(project.root / vg.PROJECT_STAMP) == {"last": __version__, "newest": __version__}
    _rename(_app(project.root), "again")
    assert _backups(project.root) == []


@pytest.mark.parametrize("last, prefix", [("0.0.9", "v0.0.9"), (None, "older")])
def test_first_save_after_update_backs_up_once(project, last, prefix):
    root = project.root
    if last is None:
        (root / vg.PROJECT_STAMP).unlink()                 # 버전을 적지 않던 예전 프로그램의 프로젝트
    else:
        _stamp(root, last, last)
    before = (root / "project.json").read_bytes()
    recipe = (root / project.recipe_path).read_bytes()
    app = _app(root)
    assert _backups(root) == []                            # 열기만 하면 쓰지 않는다
    _rename(app, "new name")
    _rename(app, "newer name")
    (name,) = _backups(root)
    assert name.startswith(f"{prefix}_before_v{__version__}_")
    b = root / vg.BACKUP_DIR / name
    assert (b / "project.json").read_bytes() == before and (b / project.recipe_path).read_bytes() == recipe
    assert not (b / "runs").exists() and not (b / ".runtime").exists()
    assert _json(root / vg.PROJECT_STAMP) == {"last": __version__, "newest": __version__}
    _rename(_app(root), "reopened")
    assert _backups(root) == [name]


def test_older_program_does_not_drop_newer_values(project):
    root = project.root
    _stamp(root, "99.0.0", "99.0.0")
    _add_future_keys(root)
    before = (root / "project.json").read_bytes()
    info = newer_project(root)
    assert info is not None and info.saved_with == "99.0.0"
    assert info.lost == ("future_setting", "cases[0].future_field")
    app = _app(root)
    assert app.project_service.load().project_id          # 보기는 된다
    with pytest.raises(MatfitError) as e:
        _rename(app, "x")
    assert e.value.code == ErrorCode.INVALID_STATE and dict(e.value.detail)["reason"] == "newer_project"
    assert (root / "project.json").read_bytes() == before and _backups(root) == []


def test_accepting_newer_project_backs_up_then_saves(project):
    root = project.root
    _stamp(root, "99.0.0", "99.0.0")
    _add_future_keys(root)
    before = (root / "project.json").read_bytes()
    app = _app(root)
    app.version_guard.accept_newer()
    _rename(app, "accepted")
    (name,) = _backups(root)
    assert name.startswith("v99.0.0_before_") and (root / vg.BACKUP_DIR / name / "project.json").read_bytes() == before
    assert _json(root / vg.PROJECT_STAMP) == {"last": __version__, "newest": "99.0.0"}
    assert newer_project(root) is None                     # 사라질 칸이 더 없으니 다시 묻지 않는다


def test_newer_project_without_unknown_values_is_saved(project):
    _stamp(project.root, "99.0.0", "99.0.0")
    assert newer_project(project.root) is None
    _rename(_app(project.root), "ok")
    assert len(_backups(project.root)) == 1


def test_saving_only_a_recipe_keeps_the_warning(project):
    root = project.root
    _stamp(root, "99.0.0", "99.0.0")
    _add_future_keys(root)
    _app(root).project_service.save_recipe("recipes/mine.yaml", "id: mine\n")
    assert len(_backups(root)) == 1
    assert newer_project(root) is not None                 # project.json에는 새 칸이 그대로 있다


def test_backup_failure_blocks_the_save(project, monkeypatch):
    root = project.root
    _stamp(root, "0.0.9", "0.0.9")
    before = (root / "project.json").read_bytes()

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(shutil, "copy2", broken)
    app = _app(root)
    with pytest.raises(MatfitError) as e:
        _rename(app, "x")
    assert dict(e.value.detail)["reason"] == "backup_failed"
    assert (root / "project.json").read_bytes() == before and _backups(root) == []
    monkeypatch.undo()
    _rename(app, "y")                                      # 원인이 사라지면 같은 창에서 이어서 된다
    assert len(_backups(root)) == 1


def test_run_outputs_do_not_trigger_backup(project):
    _stamp(project.root, "0.0.9", "0.0.9")
    app = _app(project.root)
    app.project_files.write_bytes_atomic("runs/r1/x.json", b"{}", kind="x")
    assert _backups(project.root) == [] and _json(project.root / vg.PROJECT_STAMP)["last"] == "0.0.9"


def test_broken_stamp_does_not_block(project):
    (project.root / vg.PROJECT_STAMP).write_text("{", encoding="utf-8")
    assert newer_project(project.root) is None
    _rename(_app(project.root), "ok")
    assert _json(project.root / vg.PROJECT_STAMP)["last"] == __version__


# ---------------------------------------------------------------- 사용자 설정

def _settings(tmp_path):
    d = tmp_path / "ap_pkg_matfit"
    for rel, text in {"settings.json": "{}", "machine_profile.json": '{"execution": {}}', "gateway_tokens.json": "{}",
                      "agent_approval.key": "k", "agent/audit.jsonl": "", "agent/x.json": "{}",
                      "library/rigs/r1/rig.json": "{}", "library/rigs/r1/rig.k": "*KEYWORD",
                      "knowledge/aliases.local.yaml": "a: 1"}.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return d


def test_settings_backup_once_per_version_without_secrets(tmp_path):
    d = _settings(tmp_path)
    made = vg.backup_user_settings(d, "0.2.0", NOW)
    assert made is not None and made.name == "older_before_v0.2.0_20261223T010203Z"
    assert sorted(p.relative_to(made).as_posix() for p in made.rglob("*") if p.is_file()) == [
        "knowledge/aliases.local.yaml", "library/rigs/r1/rig.json", "machine_profile.json", "settings.json"]
    assert vg.backup_user_settings(d, "0.2.0", NOW) is None
    again = vg.backup_user_settings(d, "0.3.0", NOW)
    assert again is not None and again.name.startswith("v0.2.0_before_v0.3.0_")
    assert not (again / vg.BACKUP_DIR).exists()            # 백업을 또 백업하지 않는다
    assert (d / "gateway_tokens.json").is_file()


def test_first_install_only_writes_the_stamp(tmp_path):
    d = tmp_path / "ap_pkg_matfit"
    assert vg.backup_user_settings(d, "0.2.0", NOW) is None
    assert [p.name for p in d.iterdir()] == [vg.SETTINGS_STAMP]
