"""단계 20 A2 `project_create`(§9.3.7, P3 §9.12 `test_agent_project_create`). 통합 전이라 `PROJECT_WRITE_TOOLS`를
기존 도구 묶음에 더한 지역 레지스트리로 부른다.

확인: 템플릿 3종이 GUI 경로(`project_templates.create_project`)와 같은 파일을 만든다, 만든 프로젝트를 열고(previous·
epoch) 받은 manifest_hash로 바로 쓸 수 있다, `agent/created.json`(§9.11), GUI 최근 목록 맨 앞(설정을 못 읽으면 경고만,
파일 그대로), 허용 부모 = 정책 project_dirs ∪ 최근·고정 프로젝트의 부모(바로 그 폴더만), 프로젝트 안·하위 폴더·모르는
폴더 → POLICY_DENIED PROJECT_DIR, 비어 있지 않은 폴더·기존 프로젝트 → INVALID_INPUT folder_not_empty(덮어쓰지 않음),
모르는 템플릿·프로필 → NOT_FOUND(폴더 안 만듦), read_only → POLICY_DENIED, 감사 두 줄 위치, 만들기 실패 → create_failed."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.tools.project import PROJECT_WRITE_TOOLS
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from tests.fixtures.agent_host import SESSION_ID, make_host
from tests.fixtures.make_project import make_project
from tests.fixtures.v2_templates import FILES, TEMPLATES, make_template, shas


def _registry():
    reg = build_toolset()
    for spec in PROJECT_WRITE_TOOLS:
        reg.register(spec)
    return reg


REG = _registry()


def _call(ctx, args):
    return REG.call(ctx, "project_create", args)


def _ok(ctx, args):
    env = _call(ctx, args)
    assert env["ok"], env.get("error")
    return env


def _err(ctx, args):
    env = _call(ctx, args)
    assert not env["ok"], env.get("data")
    return env["error"]


def _audit(root: Path) -> list[dict]:
    p = Path(root).joinpath(*AUDIT_REL.split("/"))
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


def _files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                  if p.is_file() and ".runtime" not in p.parts and "agent" not in p.parts)


def _args(parent: Path, template: str = "bending_3point", **kw) -> dict:
    return {"parent_dir": str(parent), "project_id": "demo", "template_id": template, "name": "Demo",
            "profile_id": "mock_test", **kw}


@pytest.fixture
def env(tmp_path, monkeypatch):
    hf = make_host(tmp_path, monkeypatch)
    parent = tmp_path / "projects"
    parent.mkdir()
    hf.write_policy({"v": 1, "project_dirs": [str(parent)]})
    return hf, parent


@pytest.mark.parametrize("template", TEMPLATES)
def test_create_matches_gui_template(env, tmp_path, template):
    hf, parent = env
    ws = hf.workspace()
    ctx = hf.ctx(mode=Mode.ASSIST, workspace=ws)
    epoch = ws.epoch
    res = _ok(ctx, _args(parent, template))
    out = res["data"]
    root = (parent / "demo").resolve()
    assert out["project_root"] == str(root) and ws.root == root and ws.epoch == epoch + 1
    assert (out["project_id"], out["name"], out["template_id"], out["profile_id"]) == (
        "demo", "Demo", template, "mock_test")
    assert out["recipe_path"] == f"recipes/{template}.yaml" and (root / out["recipe_path"]).is_file()
    assert out["previous"] is None and out["recent_added"] is True and out["created_by"] == f"agent:{SESSION_ID}"
    app = ws.require()
    assert out["manifest_hash"] == app.project_service.manifest_hash()
    assert out["cases_n"] == len(app.project_service.load().cases)
    assert res["warnings"] == []
    # GUI 경로와 같은 파일·바이트(환경 무관 JSON + 레시피 yaml)
    gui = tmp_path / "gui" / template
    make_template(gui, template)
    assert _files(root) == _files(gui)
    assert shas(root) == shas(gui) and any(v is not None for v in shas(root, FILES).values())
    for rel in (out["recipe_path"], "config/project_defaults.json"):
        assert (root / rel).read_bytes() == (gui / rel).read_bytes(), rel
    # 출처(§9.11)
    made = json.loads((root / "agent" / "created.json").read_text(encoding="utf-8"))
    assert made["created_by"] == f"agent:{SESSION_ID}" and made["session_id"] == SESSION_ID
    assert (made["v"], made["client"], made["template_id"], made["profile_id"], made["toolset_version"]) == (
        1, "pytest", template, "mock_test", TOOLSET_VERSION)
    assert made["created_utc"]
    # GUI 최근 목록 맨 앞
    settings = json.loads((hf.settings_dir / "settings.json").read_text(encoding="utf-8"))
    assert settings["recent_projects"][0] == str(root)
    # 감사: 열린 프로젝트 없이 시작 → 사용자 설정 폴더에 두 줄, 끝 줄 project_root_after·created
    recs = [r for r in _audit(hf.settings_dir) if r["tool"] == "project_create"]
    assert [r["phase"] for r in recs] == ["start", "end"] and recs[0]["project_root"] is None
    assert recs[1]["project_root_after"] == str(root) and recs[1]["manifest_hash_after"] == out["manifest_hash"]
    assert recs[1]["created"] == [{"kind": "project", "ref": str(root)}]
    assert _audit(root) == []


def test_create_then_write_and_switch_from_open_project(env, tmp_path):
    hf, parent = env
    fx = make_project(tmp_path / "a")
    ws = hf.workspace()
    ctx = hf.ctx(mode=Mode.OPERATE, workspace=ws)
    old = REG.call(ctx, "project_open", {"path": str(fx.root)})["data"]["manifest_hash"]
    epoch = ws.epoch
    out = _ok(ctx, _args(parent, "bending_3point", folder_name="demo_dir", name="  Demo   two "))["data"]
    root = (parent / "demo_dir").resolve()
    assert out["previous"] == str(fx.root.resolve()) and out["project_root"] == str(root)
    assert out["name"] == "Demo two" and ws.epoch == epoch + 1
    # 받은 manifest_hash로 바로 쓰기, 이전 프로젝트 해시는 project_switched
    stale = REG.call(ctx, "project_overview", {})["data"]
    assert stale["manifest_hash"] == out["manifest_hash"]
    from ap_pkg_matfit.agent.tools.model import MODEL_TOOLS
    reg = _registry()
    for spec in MODEL_TOOLS:
        reg.register(spec)
    pkg = reg.call(ctx, "package_get", {})["data"]["packages"][0]["package_id"]
    bad = reg.call(ctx, "package_patch", {"package_id": pkg, "width_mm": 3.0, "expected_manifest_hash": old})
    assert bad["error"]["code"] == "CONFLICT" and bad["error"]["detail"]["reason"] == "project_switched"
    good = reg.call(ctx, "package_patch", {"package_id": pkg, "width_mm": 3.0,
                                           "expected_manifest_hash": out["manifest_hash"]})
    assert good["ok"] and good["data"]["project_root"] == str(root)
    # 감사: 시작 때 열린 프로젝트(a)에 두 줄
    recs = [r for r in _audit(fx.root) if r["tool"] == "project_create"]
    assert [r["phase"] for r in recs] == ["start", "end"]
    assert recs[0]["project_root"] == str(fx.root.resolve()) and recs[1]["project_root_after"] == str(root)
    assert not [r for r in _audit(hf.settings_dir) if r["tool"] == "project_create"]


def test_allowed_parents(tmp_path, monkeypatch):
    old = make_project(tmp_path / "work").root                # <tmp>/work/proj
    pin = make_project(tmp_path / "pins").root
    hf = make_host(tmp_path, monkeypatch, recent=[str(old)], pinned=[str(pin)])
    ctx = hf.ctx(mode=Mode.ASSIST)
    # 정책 project_dirs 없이도 최근·고정 프로젝트의 부모는 된다
    _ok(ctx, _args(tmp_path / "work", project_id="n1"))
    _ok(ctx, _args(tmp_path / "pins", project_id="n2"))
    # 하위 폴더·모르는 폴더·프로젝트 안은 PROJECT_DIR(아무것도 안 만듦)
    sub = tmp_path / "work" / "sub"
    sub.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    for parent in (sub, other, old, old / "inputs"):
        err = _err(ctx, _args(parent, project_id="n3"))
        assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "PROJECT_DIR", parent
        assert err["hint"] == ["request_human_action"] and err["issues"][0]["path"] == "parent_dir"
        assert str((tmp_path / "work").resolve()) in err["detail"]["allowed"]
        assert not (parent / "n3").exists()
    # 정책 project_dirs에 프로젝트 폴더를 적어도 그 안은 안 된다
    hf.write_policy({"v": 1, "project_dirs": [str(old)]})
    err = _err(ctx, _args(old, project_id="n4"))
    assert err["detail"]["reason"] == "PROJECT_DIR" and not (old / "n4").exists()
    # 정책을 못 읽으면 project_dirs는 빈 것(최근 부모만): 거절 사유는 POLICY_INVALID(사람이 정책 파일을 고친다)
    third = tmp_path / "third"
    third.mkdir()
    hf.write_policy({"v": 1, "project_dirs": [str(third)]})
    _ok(ctx, _args(third, project_id="n5"))                  # 이제 third는 최근 프로젝트 부모로도 허용
    hf.write_policy("{broken")
    _ok(ctx, _args(third, project_id="n8"))
    err = _err(ctx, _args(other, project_id="n7"))
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "POLICY_INVALID"
    assert set(err["detail"]["allowed"]) == {str((tmp_path / d).resolve()) for d in ("work", "pins", "third")}
    assert err["hint"] == ["request_human_action"] and not (other / "n7").exists()
    _ok(ctx, _args(tmp_path / "work", project_id="n6"))


def test_refusals_write_nothing(env, tmp_path):
    hf, parent = env
    ctx = hf.ctx(mode=Mode.ASSIST)
    # 비어 있지 않은 폴더·기존 프로젝트·같은 이름 파일 → folder_not_empty
    busy = parent / "busy"
    busy.mkdir()
    (busy / "note.txt").write_text("x", encoding="utf-8")
    proj = make_project(parent).root                          # <parent>/proj
    (parent / "afile").write_text("x", encoding="utf-8")
    before = (proj / "project.json").read_bytes()
    for folder in ("busy", "proj", "afile"):
        err = _err(ctx, _args(parent, folder_name=folder))
        assert err["code"] == "INVALID_INPUT" and err["detail"]["reason"] == "folder_not_empty", folder
        assert err["issues"][0]["path"] == "folder_name" and err["hint"] == ["project_recent", "project_open"]
    assert sorted(p.name for p in busy.iterdir()) == ["note.txt"]
    assert (proj / "project.json").read_bytes() == before and not (proj / "agent" / "created.json").exists()
    # 빈 폴더는 된다
    (parent / "empty").mkdir()
    _ok(ctx, _args(parent, folder_name="empty", project_id="e1"))
    # 입력 오류 → INVALID_INPUT, 모르는 템플릿·프로필·부모 → NOT_FOUND, 폴더 안 만듦
    for args, code, path in ((_args(parent, project_id="-bad"), "INVALID_INPUT", "project_id"),
                             (_args(parent, project_id="a b"), "INVALID_INPUT", "project_id"),
                             (_args(parent, folder_name="x/y"), "INVALID_INPUT", "folder_name"),
                             (_args(parent, folder_name=".."), "INVALID_INPUT", "folder_name"),
                             (_args(parent, folder_name="CON"), "INVALID_INPUT", "folder_name"),
                             ({**_args(parent), "parent_dir": "rel/dir"}, "INVALID_INPUT", "parent_dir"),
                             (_args(parent, template="nope"), "NOT_FOUND", "template_id"),
                             (_args(parent, profile_id="no_such_profile"), "NOT_FOUND", "profile_id")):
        err = _err(ctx, args)
        assert err["code"] == code and err["issues"][0]["path"] == path, args
    assert not (parent / "demo").exists()
    missing = parent / "gone"
    hf.write_policy({"v": 1, "project_dirs": [str(parent), str(missing)]})
    err = _err(ctx, _args(missing))
    assert err["code"] == "NOT_FOUND" and err["issues"][0]["path"] == "parent_dir" and not missing.exists()
    # read_only 모드 → POLICY_DENIED(등급)
    ro = hf.ctx(mode=Mode.READ_ONLY)
    assert _err(ro, _args(parent))["code"] == "POLICY_DENIED" and not (parent / "demo").exists()
    # 필수 인자 없음 → 스키마 INVALID_INPUT
    assert _err(ctx, {"parent_dir": str(parent), "project_id": "demo"})["code"] == "INVALID_INPUT"


def test_unreadable_settings_keeps_file(env):
    hf, parent = env
    path = hf.settings_dir / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    res = _ok(hf.ctx(mode=Mode.ASSIST), _args(parent))
    assert res["data"]["recent_added"] is False
    assert [w for w in res["warnings"] if w.startswith("recent_not_updated: ")]
    assert path.read_text(encoding="utf-8") == "{not json"
    assert (parent / "demo" / "project.json").is_file()


def test_create_failure_reports_path(env, monkeypatch):
    hf, parent = env
    ws = hf.workspace()
    ctx = hf.ctx(mode=Mode.ASSIST, workspace=ws)

    def broken(root, *a, **k):
        Path(root).mkdir()
        (Path(root) / "partial.txt").write_text("x", encoding="utf-8")
        raise MatfitError(ErrorCode.INVALID_STATE, "디스크 가득(시험)")
    monkeypatch.setattr(hf.host, "create_project", broken)
    err = _err(ctx, _args(parent))
    assert err["code"] == "INVALID_STATE" and err["detail"] == {"reason": "create_failed",
                                                           "path": str((parent / "demo").resolve())}
    assert err["hint"] == ["request_human_action"] and ws.root is None
    assert (parent / "demo" / "partial.txt").is_file()                  # 반쯤 만든 폴더는 지우지 않는다
    again = _err(ctx, _args(parent))
    assert again["detail"]["reason"] == "folder_not_empty"

    def crash(root, *a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(hf.host, "create_project", crash)
    err = _err(ctx, _args(parent, folder_name="demo2"))
    assert err["code"] == "INTERNAL" and err["detail"]["reason"] == "create_failed"
