"""프로그램 단위 에이전트(단계 20 §10.4): 열린 프로젝트 없이 시작한 서버의 도구 목록·server_info, 프로젝트 도구의
INVALID_STATE + hint(project_recent·project_open), project_recent(GUI 최근 목록과 같은 출처·순서, 없는 경로·프로젝트
아님·고정 표시), project_open(성공·전환·같은 경로 다시 열기·실패 코드, 실패해도 열린 프로젝트 유지), 감사 로그 위치
(열기 전 사용자 설정 폴더, 연 뒤 프로젝트 — 호출 시작 기준), registry_list 프로젝트 없이, `tools call`·`mcp` CLI,
사용자 설정(GUI 최근 목록)은 바꾸지 않음."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import anyio
import pytest

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.spec import AgentSession, Mode, ToolContext
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.agent.workspace import NO_PROJECT_HINT, AgentWorkspace
from ap_pkg_matfit.bootstrap import AgentProgram, AppOverrides
from ap_pkg_matfit.cli import main
from tests.fixtures.make_project import FakeClock, make_project

REG = build_toolset()
# 열린 프로젝트 없이 되는 도구(A2: project_create·request_human_action도)
NO_PROJECT_OK = {"server_info", "project_recent", "project_open", "registry_list", "project_create",
                 "request_human_action",
                 "material_knowledge"}          # 단계 22 K5: 카탈로그·이력은 프로그램 단위(호스트 knowledge())
# 필수 인자만으로는 프로젝트를 보기 전에 입력 오류인 도구의 최소 인자(bounds_set: 바꿀 것이 하나는 있어야 함, 레시피
# 경로: recipes/<이름>.yaml 형식)
EXTRA_ARGS = {"bounds_set": {"clear_bounds": ["die.static_e"]}, "run_submit": {"recipe_path": "recipes/x.yaml"},
              "plan_validate": {"recipe_path": "recipes/x.yaml"}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """프로젝트 둘(a·b, 실행 없음), 사용자 설정 파일(최근 [a, 없는 경로, 프로젝트 아닌 폴더, b], 고정 [b, c]), 호스트."""
    a = make_project(tmp_path / "a").root
    b = make_project(tmp_path / "b 프로젝트").root
    c = make_project(tmp_path / "c").root
    plain = tmp_path / "그냥 폴더"
    plain.mkdir()
    gone = tmp_path / "지워진 프로젝트"
    settings = tmp_path / "user" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"recent_projects": [str(a), str(gone), str(plain), str(b)],
                                    "pinned_projects": [str(b), str(c)]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(settings))
    host = AgentProgram("mock_test", AppOverrides(clock=FakeClock(), launch_worker=False))
    return {"a": a, "b": b, "c": c, "plain": plain, "gone": gone, "settings": settings, "user_dir": settings.parent,
            "host": host, "tmp": tmp_path}


def _ctx(env, mode: Mode = Mode.OPERATE) -> ToolContext:
    return ToolContext(AgentWorkspace(env["host"]), AgentSession("ses-20261217T000000-abcdef", mode, "pytest"))


def _call(ctx, name, args=None) -> dict:
    return REG.call(ctx, name, {} if args is None else args)


def _ok(ctx, name, args=None) -> dict:
    env = _call(ctx, name, args)
    assert env["ok"], env.get("error")
    return env["data"]


def _audit(folder: Path) -> list[dict]:
    p = folder / AUDIT_REL
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def _value(prop: dict):
    if "enum" in prop:
        return prop["enum"][0]
    t = prop["type"]
    if t == "array":
        return [_value(prop["items"])]
    if t == "object":
        return {k: _value(prop["properties"][k]) for k in prop.get("required", [])}
    return {"string": "run-x", "integer": max(1, int(prop.get("minimum", 1))), "number": 1.0,
            "boolean": False}[t]


def _min_args(spec) -> dict:
    """필수 인자만 채운 인자(형식만 맞음, 배열은 한 항목)."""
    out = {name: _value(spec.input_schema["properties"][name]) for name in spec.input_schema.get("required", [])}
    return {**out, **EXTRA_ARGS.get(spec.name, {})}


def test_server_without_project_lists_same_tools_and_reports_no_project(env):
    """MCP 서버(같은 프로세스 클라이언트): 프로젝트 없이 tools/list = 전체 도구, server_info.project_root null, 프로젝트
    도구는 INVALID_STATE + hint. project_open 뒤에도 도구 목록은 같다."""
    from mcp import Client

    from ap_pkg_matfit.agent.mcp_server import build_server

    ctx = _ctx(env, Mode.READ_ONLY)
    server = build_server(REG, ctx)

    async def run():
        async with Client(server) as client:
            before = sorted(t.name for t in (await client.list_tools()).tools)
            info = json.loads((await client.call_tool("server_info", {})).content[0].text)
            denied = await client.call_tool("project_overview", {})
            opened = json.loads((await client.call_tool("project_open", {"path": str(env["a"])})).content[0].text)
            after = sorted(t.name for t in (await client.list_tools()).tools)
            info2 = json.loads((await client.call_tool("server_info", {})).content[0].text)
            return before, info, denied, opened, after, info2

    before, info, denied, opened, after, info2 = anyio.run(run)
    assert before == after == sorted(s.name for s in REG.specs()) and len(before) == 51
    assert info["data"]["project_root"] is None and info["data"]["project_folder"] is None
    assert info["data"]["tools"] == 51 and info["toolset_version"] == TOOLSET_VERSION == "0.12.0"
    env_denied = json.loads(denied.content[0].text)
    assert denied.is_error and env_denied["error"]["code"] == "INVALID_STATE"
    assert env_denied["error"]["hint"] == list(NO_PROJECT_HINT) == ["project_recent", "project_open"]
    assert env_denied["error"]["issues"][0]["path"] == "project"
    assert opened["ok"] and opened["data"]["project_root"] == str(env["a"])
    assert info2["data"]["project_root"] == str(env["a"]) and info2["data"]["project_folder"] == env["a"].name


def test_project_tools_need_open_project_with_hints(env):
    ctx = _ctx(env)
    for spec in REG.specs():
        if spec.name in NO_PROJECT_OK:
            continue
        e = _call(ctx, spec.name, _min_args(spec))
        assert not e["ok"] and e["error"]["code"] == "INVALID_STATE", spec.name
        assert e["error"]["hint"] == ["project_recent", "project_open"], spec.name
    assert _ok(ctx, "registry_list", {"kind": "optimizer"})["ids"]              # 프로그램 레지스트리
    assert "lhs_search@1" in _ok(ctx, "registry_list", {"kind": "optimizer"})["ids"]
    info = _ok(ctx, "server_info")
    assert (info["project_root"], info["mode"], info["max_tier"]) == (None, "operate", "R2")


def test_project_recent_lists_gui_recent_projects_in_order(env):
    before = env["settings"].read_bytes()
    ctx = _ctx(env)
    d = _ok(ctx, "project_recent")
    rows = d["projects"]
    assert [r["path"] for r in rows] == [str(env[k]) for k in ("a", "gone", "plain", "b", "c")]
    assert d["current"] is None and d["projects_more"] == 0
    by = {r["path"]: r for r in rows}
    a, gone, plain, b, c = (by[str(env[k])] for k in ("a", "gone", "plain", "b", "c"))
    assert (a["exists"], a["is_project"], a["pinned"], a["name"], a["project_id"]) == (
        True, True, False, "Demo project", "demo")
    assert (gone["exists"], gone["is_project"], gone["name"], gone["project_id"]) == (False, False, None, None)
    assert (plain["exists"], plain["is_project"], plain["name"]) == (True, False, None)
    assert b["pinned"] and c["pinned"] and not plain["pinned"]
    assert set(a) == {"path", "name", "project_id", "exists", "is_project", "pinned"}
    two = _ok(ctx, "project_recent", {"limit": 2})
    assert [r["path"] for r in two["projects"]] == [str(env["a"]), str(env["gone"])] and two["projects_more"] == 3
    bad = _call(ctx, "project_recent", {"limit": 21})
    assert bad["error"]["code"] == "INVALID_INPUT"
    _ok(ctx, "project_open", {"path": str(env["b"])})
    assert _ok(ctx, "project_recent")["current"] == str(env["b"])
    assert env["settings"].read_bytes() == before                             # 사용자 설정(GUI 최근 목록) 그대로


def test_project_recent_long_names_are_clipped(env):
    pj = env["a"] / "project.json"
    data = json.loads(pj.read_text(encoding="utf-8"))
    pj.write_text(json.dumps({**data, "name": "이름" * 200}, ensure_ascii=False), encoding="utf-8")
    row = _ok(_ctx(env), "project_recent", {"limit": 1})["projects"][0]
    assert len(row["name"]) == 80 and row["name"].endswith("…")


def test_project_open_success_switch_reopen_and_failures(env, tmp_path):
    before = env["settings"].read_bytes()
    ctx = _ctx(env)
    d = _ok(ctx, "project_open", {"path": str(env["a"])})
    app_a = ctx.workspace.current
    assert d == {"project_root": str(env["a"]), "project_id": "demo", "name": "Demo project",
                 "manifest_hash": app_a.project_service.manifest_hash(), "previous": None}
    ov = _ok(ctx, "project_overview")
    assert ov["project_id"] == "demo" and ov["manifest_hash"] == d["manifest_hash"]
    d = _ok(ctx, "project_open", {"path": str(env["b"])})
    assert d["project_root"] == str(env["b"]) and d["previous"] == str(env["a"])
    app_b = ctx.workspace.current
    assert app_b is not app_a and app_b.project_root == env["b"]
    again = _ok(ctx, "project_open", {"path": str(env["b"]) + "/."})           # 같은 폴더: 그대로 성공
    assert again["previous"] == str(env["b"]) and ctx.workspace.current is app_b
    v1 = tmp_path / "v1 프로젝트"
    v1.mkdir()
    (v1 / "project.json").write_text(json.dumps({"schema_version": 1, "project_id": "old"}), encoding="utf-8")
    for path, code, hint in ((str(env["gone"]), "NOT_FOUND", ["project_recent"]),
                             (str(env["plain"]), "NOT_FOUND", ["project_recent"]),
                             ("relative/folder", "INVALID_INPUT", ["project_recent"]),
                             ("", "INVALID_INPUT", ["project_recent"]),
                             (str(v1), "MIGRATION_REQUIRED", [])):
        e = _call(ctx, "project_open", {"path": path})
        assert not e["ok"] and e["error"]["code"] == code and e["error"]["hint"] == hint, (path, e["error"])
        assert ctx.workspace.current is app_b                                    # 실패해도 열린 프로젝트 그대로
    assert not (v1 / ".runtime").exists() and not (env["plain"] / ".runtime").exists()
    assert _call(ctx, "project_open", {})["error"]["code"] == "INVALID_INPUT"
    assert env["settings"].read_bytes() == before


@pytest.mark.parametrize("raw", ["{깨진", "[1, 2]", b"\xff\xfe\x00"])
def test_project_recent_with_corrupt_user_settings_is_read_only(env, raw):
    """D3: R0 project_recent는 깨진 사용자 설정을 `.bad`로 바꾸거나 쓰지 않는다 — 빈 목록 + settings_note(경로)."""
    settings = env["settings"]
    good = settings.read_bytes()
    settings.write_bytes(raw.encode("utf-8") if isinstance(raw, str) else raw)
    before = settings.read_bytes()
    ctx = _ctx(env)
    d = _ok(ctx, "project_recent")
    assert d["projects"] == [] and d["projects_more"] == 0 and str(settings) in d["settings_note"]
    assert settings.read_bytes() == before and not settings.with_name("settings.json.bad").exists()
    assert sorted(x.name for x in env["user_dir"].iterdir()) == ["agent", "settings.json"]   # 감사 로그 말고는 없음
    settings.write_bytes(good)
    d = _ok(ctx, "project_recent")
    assert d["settings_note"] is None and d["projects"][0]["path"] == str(env["a"])


def test_project_open_rejects_nul_and_unusable_paths(env):
    """D4: NUL 문자·OS가 받지 않는 경로는 INVALID_INPUT(hint project_recent, issue path `path`), INTERNAL이 아니다.
    열려 있던 프로젝트는 그대로."""
    ctx = _ctx(env)
    _ok(ctx, "project_open", {"path": str(env["a"])})
    app_a = ctx.workspace.current
    bad = [str(env["a"]) + "\x00", str(env["tmp"]) + "\x00/b", "\x00"]
    if sys.platform != "win32":
        bad.append(str(env["tmp"] / ("긴이름" * 200)))                    # 이름이 너무 김(ENAMETOOLONG)
    for path in bad:
        e = _call(ctx, "project_open", {"path": path})
        assert not e["ok"] and e["error"]["code"] == "INVALID_INPUT", (path, e["error"])
        assert e["error"]["hint"] == ["project_recent"] and e["error"]["issues"][0]["path"] == "path"
        assert ctx.workspace.current is app_a
    assert _call(ctx, "project_open", {"path": str(env["gone"])})["error"]["code"] == "NOT_FOUND"   # 없는 경로는 그대로


def test_audit_log_location_follows_project_open_at_call_start(env):
    ctx = _ctx(env)
    user, a, b = env["user_dir"], env["a"], env["b"]
    _ok(ctx, "server_info")
    _ok(ctx, "project_recent")
    _ok(ctx, "project_open", {"path": str(a)})          # 시작할 때 열린 프로젝트 없음 → 사용자 설정 폴더
    assert [r["tool"] for r in _audit(user)] == ["server_info", "project_recent", "project_open"]
    assert _audit(a) == []
    _ok(ctx, "project_overview")
    _ok(ctx, "project_open", {"path": str(b)})          # 시작할 때 a가 열려 있음 → a의 감사 로그
    _ok(ctx, "run_list")
    assert [r["tool"] for r in _audit(a)] == ["project_overview", "project_open"]
    assert [r["tool"] for r in _audit(b)] == ["run_list"]
    assert len(_audit(user)) == 3
    rec = _audit(user)[2]
    assert rec["args"] == {"path": str(a)} and rec["ok"] is True and rec["client"] == "pytest"
    assert rec["time_utc"] == env["host"].clock.now_utc() and rec["seq"] == 3
    assert [r["seq"] for r in _audit(a) + _audit(b)] == [4, 5, 6]            # 세션 순번은 이어진다


def test_journal_note_without_project_is_refused_before_writing(env):
    """R1 도구도 열린 프로젝트가 없으면 INVALID_STATE(감사 시작·끝 줄은 사용자 설정 폴더), 일지 파일은 쓰지 않는다."""
    ctx = _ctx(env, Mode.ASSIST)
    e = _call(ctx, "journal_note", {"text": "메모"})
    assert e["error"]["code"] == "INVALID_STATE" and e["error"]["hint"] == ["project_recent", "project_open"]
    assert [r.get("phase") for r in _audit(env["user_dir"])] == ["start", "end"]
    assert not list(env["tmp"].rglob("journal.jsonl"))


def test_old_tool_context_form_keeps_working(env):
    """`ToolContext(app, session)`(A1~A3 형태)는 그 App이 열린 작업 공간이다."""
    app = AgentProgram("mock_test", AppOverrides(clock=FakeClock(), launch_worker=False)).open_project(env["a"])
    ctx = ToolContext(app, AgentSession("ses-x", Mode.READ_ONLY, "t"))
    assert ctx.app is app and ctx.workspace.root == env["a"]
    assert _ok(ctx, "server_info")["project_root"] == str(env["a"])
    assert _call(ctx, "project_recent")["ok"] and _ok(ctx, "project_recent")["projects"] == []   # 호스트 없음
    assert _call(ctx, "project_open", {"path": str(env["b"])})["error"]["code"] == "INVALID_STATE"
    with pytest.raises(TypeError):
        ToolContext(app, AgentSession("s", Mode.READ_ONLY, "t"), workspace=AgentWorkspace())


def _envelope(capsys) -> dict:
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    return json.loads(lines[0])


def test_tools_call_cli_without_project(env, capsys, monkeypatch):
    """`tools call`: --project 없이 현재 폴더가 프로젝트가 아니면 열린 프로젝트 없이(서버와 같음), 프로젝트면 그 폴더를
    연다, --project는 예전 그대로."""
    monkeypatch.chdir(env["plain"])
    capsys.readouterr()
    assert main(["tools", "call", "project_recent"]) == 0
    d = _envelope(capsys)["data"]
    assert d["current"] is None and d["projects"][0]["path"] == str(env["a"])
    assert main(["tools", "call", "project_overview"]) == 5
    assert _envelope(capsys)["error"]["hint"] == ["project_recent", "project_open"]
    assert not (env["plain"] / ".runtime").exists() and not (env["plain"] / "agent").exists()
    assert [r["tool"] for r in _audit(env["user_dir"])] == ["project_recent", "project_overview"]
    monkeypatch.chdir(env["a"])
    assert main(["tools", "call", "server_info"]) == 0
    assert _envelope(capsys)["data"]["project_root"] == str(env["a"])
    assert main(["--project", str(env["b"]), "tools", "call", "project_overview"]) == 0
    assert _envelope(capsys)["data"]["name"] == "Demo project"


def test_mcp_cli_with_missing_project_fails_before_serving(env, capsys):
    """`mcp --project`는 시작할 때 연다(하위 호환): 프로젝트가 아니면 NOT_FOUND(4)로 서버를 띄우지 않는다."""
    pytest.importorskip("mcp")
    assert main(["mcp", "--project", str(env["plain"])]) == 4
    assert "NOT_FOUND" in capsys.readouterr().err


# ---------------------------------------------------------------- A2 §9.6.5: epoch·발급 기록

@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="대소문자를 구별하는 파일 시스템")
def test_project_open_case_differs_is_another_project_on_posix(env, tmp_path):
    """검증 뒤 수정(2026-12-18): `/x/Proj`를 연 채 `/x/proj`를 열면 다른 프로젝트다(전환, epoch + 1)."""
    upper = make_project(tmp_path / "Proj").root
    lower = make_project(tmp_path / "proj").root
    ws = AgentWorkspace(env["host"])
    app_upper = ws.open(upper)
    assert ws.epoch == 1
    app_lower = ws.open(lower)
    assert ws.epoch == 2 and app_lower is not app_upper and ws.root == lower.resolve()


def test_project_open_case_differs_is_same_project_under_windows_normcase(env, monkeypatch):
    from ap_pkg_matfit.application import agent_policy

    monkeypatch.setattr(agent_policy, "_normcase", str.lower)          # Windows normcase의 대소문자 접기
    ws = AgentWorkspace(env["host"])
    app = ws.open(env["a"])
    assert ws.open(env["a"].parent / env["a"].name.upper()) is app and ws.epoch == 1


def test_epoch_and_issued_hashes(env):
    ws = AgentWorkspace(env["host"])
    assert ws.epoch == 0
    ws.issue("h-none")
    ws.open(env["a"])
    assert ws.epoch == 1 and not ws.is_issued("h-none")        # 없음 → 프로젝트도 전환
    ws.issue("h-a")
    ws.open(env["a"])
    assert ws.epoch == 1 and ws.is_issued("h-a")               # 같은 폴더 다시 열기
    with pytest.raises(Exception):
        ws.open(env["gone"])
    assert ws.epoch == 1 and ws.is_issued("h-a") and ws.root == env["a"].resolve()   # 실패: 그대로
    ws.open(env["b"])
    assert ws.epoch == 2 and not ws.is_issued("h-a")
    started = AgentWorkspace(env["host"], env["host"].open_project(env["a"]))   # 시작 때 연 프로젝트
    assert started.epoch == 0
