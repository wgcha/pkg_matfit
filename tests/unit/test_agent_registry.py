"""에이전트 도구 레지스트리(단계 20 §2·§3): 이름 규칙, 모드·등급 정책, 인자 스키마 검사, 기본값, 오류 봉투,
결과 상한, 직렬화 결정성, hint, 감사 로그, 추가 전용 한 줄 기록기."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.registry import MAX_RESULT_BYTES, ToolRegistry, dumps
from ap_pkg_matfit.agent.spec import AgentSession, Mode, Tier, ToolContext, ToolSpec
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.infrastructure.files.line_append import MAX_LINE_BYTES, LocalLineAppender

NOW = "2026-12-08T09:00:00.000000Z"


class _Clock:
    def now_utc(self) -> str:
        return NOW


class _Lines:
    def __init__(self, fail: bool = False) -> None:
        self.lines: list[tuple[str, str]] = []
        self.fail = fail

    def append_line(self, rel: str, line: str) -> None:
        if self.fail:
            raise MatfitError(ErrorCode.INVALID_INPUT, "디스크 가득")
        self.lines.append((rel, line))


def _app(fail: bool = False):
    return SimpleNamespace(clock=_Clock(), line_appender=_Lines(fail), project_root=Path("/x/proj"))


def _ctx(mode: Mode = Mode.READ_ONLY, app=None, sid: str = "ses-20261208T090000-abcdef") -> ToolContext:
    return ToolContext(app or _app(), AgentSession(sid, mode, "test"))


def _obj(props=None, required=()):
    return {"type": "object", "properties": dict(props or {}), "required": list(required),
            "additionalProperties": False}


def _spec(name="echo_tool", tier=Tier.R0, handler=None, schema=None, hints=None) -> ToolSpec:
    return ToolSpec(name, "시험 도구", "시험용", schema or _obj(), tier, "0.1.0",
                    handler or (lambda ctx, args: {"args": dict(args)}),
                    MappingProxyType(dict(hints or {})))


# ---------------------------------------------------------------- 등록

@pytest.mark.parametrize("name", ["ab", "Abc", "1abc", "a-bc", "a" * 49, "abc!", ""])
def test_register_rejects_bad_names(name):
    with pytest.raises(MatfitError) as e:
        ToolRegistry().register(_spec(name))
    assert e.value.code == ErrorCode.REGISTRY_CONFLICT


def test_register_rejects_duplicates_and_lists_by_name():
    reg = ToolRegistry()
    reg.register(_spec("zeta_tool"))
    reg.register(_spec("alpha_tool"))
    with pytest.raises(MatfitError) as e:
        reg.register(_spec("zeta_tool"))
    assert e.value.code == ErrorCode.REGISTRY_CONFLICT
    assert [s.name for s in reg.specs()] == ["alpha_tool", "zeta_tool"] and len(reg) == 2
    assert reg.get("alpha_tool").name == "alpha_tool"
    with pytest.raises(MatfitError) as e:
        reg.get("nope_tool")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_register_rejects_schema_outside_subset_and_long_description():
    with pytest.raises(MatfitError) as e:
        ToolRegistry().register(_spec(schema={"type": "object", "properties": {}}))
    assert e.value.code == ErrorCode.INVALID_INPUT
    long = ToolSpec("long_tool", "t", "가" * 1201, _obj(), Tier.R0, "0.1.0", lambda c, a: {})
    with pytest.raises(MatfitError):
        ToolRegistry().register(long)


# ---------------------------------------------------------------- 정책

ALLOWED = {Mode.READ_ONLY: {Tier.R0}, Mode.ASSIST: {Tier.R0, Tier.R1},
           Mode.OPERATE: {Tier.R0, Tier.R1, Tier.R2}}


@pytest.mark.parametrize("mode", list(Mode))
@pytest.mark.parametrize("tier", list(Tier))
def test_mode_tier_policy(mode, tier):
    reg = ToolRegistry()
    calls = []
    reg.register(_spec("tiered_tool", tier, lambda ctx, args: calls.append(1) or {"done": True}))
    env = reg.call(_ctx(mode), "tiered_tool", {})
    if tier in ALLOWED[mode]:
        assert env["ok"] and env["data"] == {"done": True} and calls == [1]
    else:
        assert not env["ok"] and env["error"]["code"] == "POLICY_DENIED" and calls == []
        (issue,) = env["error"]["issues"]
        assert issue["path"] == "tool" and str(mode) in issue["message"] and tier.name in issue["message"]
        # A2 §9.4 1단계: 모드·등급 거부는 detail.reason MODE_TIER, 사람 전용(R3)은 HUMAN_ONLY
        assert env["error"]["detail"] == {"reason": "HUMAN_ONLY" if tier == Tier.R3 else "MODE_TIER",
                                          "mode": str(mode), "tier": tier.name}


def test_unknown_tool_is_not_found():
    env = ToolRegistry().call(_ctx(), "missing_tool", {})
    assert not env["ok"] and env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == []
    assert env["error"]["issues"][0]["path"] == "tool"


# ---------------------------------------------------------------- 인자 검사·기본값

NESTED = _obj({"run_id": {"type": "string", "maxLength": 10},
               "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
               "kind": {"type": "string", "enum": ["a", "b"], "default": "a"},
               "opts": _obj({"n": {"type": "integer", "minimum": 1, "default": 3},
                             "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 2}})},
              ["run_id"])


def test_schema_violations_are_invalid_input_with_dotted_paths():
    reg = ToolRegistry()
    reg.register(_spec(schema=NESTED))
    env = reg.call(_ctx(), "echo_tool", {"limit": 0, "kind": "z", "opts": {"n": 0, "tags": ["x", 1]}, "zz": 1})
    assert not env["ok"] and env["error"]["code"] == "INVALID_INPUT"
    paths = [i["path"] for i in env["error"]["issues"]]
    assert paths == sorted(paths)
    assert {"run_id", "limit", "kind", "opts.n", "opts.tags.1", "zz"} <= set(paths)
    env = reg.call(_ctx(), "echo_tool", ["not", "an", "object"])
    assert env["error"]["code"] == "INVALID_INPUT" and env["error"]["issues"][0]["path"] == "args"


def test_defaults_are_filled_before_handler():
    reg = ToolRegistry()
    reg.register(_spec(schema=NESTED))
    env = reg.call(_ctx(), "echo_tool", {"run_id": "r1", "opts": {}})
    assert env["ok"] and env["data"]["args"] == {"run_id": "r1", "limit": 10, "kind": "a", "opts": {"n": 3}}
    env = reg.call(_ctx(), "echo_tool", {"run_id": "r1", "limit": 5})
    assert env["data"]["args"] == {"run_id": "r1", "limit": 5, "kind": "a"}


# ---------------------------------------------------------------- 오류 봉투

def test_matfit_error_keeps_code_issues_retryable_and_hint():
    def boom(ctx, args):
        raise MatfitError(ErrorCode.LICENSE_UNAVAILABLE, "라이선스 없음",
                          issues=(Issue(ErrorCode.LICENSE_UNAVAILABLE, "run_id", "대기", "warning"),))

    def missing(ctx, args):
        raise MatfitError(ErrorCode.NOT_FOUND, "실행 없음")

    reg = ToolRegistry()
    reg.register(_spec("busy_tool", handler=boom, hints={"LICENSE_UNAVAILABLE": ("run_status",)}))
    reg.register(_spec("gone_tool", handler=missing, hints={"NOT_FOUND": ("run_list",)}))
    env = reg.call(_ctx(), "busy_tool", {})
    err = env["error"]
    assert err == {"code": "LICENSE_UNAVAILABLE", "message": "라이선스 없음", "retryable": True,
                   "issues": [{"path": "run_id", "message": "대기", "severity": "warning"}], "hint": ["run_status"]}
    env = reg.call(_ctx(), "gone_tool", {})
    assert env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == ["run_list"]
    assert env["error"]["retryable"] is False and env["error"]["issues"] == []
    reg2 = ToolRegistry()
    reg2.register(_spec("gone_tool", handler=missing, hints={"INVALID_STATE": ("run_status",)}))
    assert reg2.call(_ctx(), "gone_tool", {})["error"]["hint"] == []


def test_other_exception_is_internal():
    def bad(ctx, args):
        raise ValueError("x" * 500)

    reg = ToolRegistry()
    reg.register(_spec("bad_tool", handler=bad))
    err = reg.call(_ctx(), "bad_tool", {})["error"]
    assert err["code"] == "INTERNAL" and err["message"].startswith("ValueError: x") and len(err["message"]) <= 300


def test_result_over_limit_is_internal():
    reg = ToolRegistry()
    reg.register(_spec("big_tool", handler=lambda c, a: {"blob": "가" * (MAX_RESULT_BYTES // 3 + 10)}))
    reg.register(_spec("odd_tool", handler=lambda c, a: {"x": object()}))
    reg.register(_spec("fit_tool", handler=lambda c, a: {"blob": "a" * (MAX_RESULT_BYTES - 20)}))
    err = reg.call(_ctx(), "big_tool", {})["error"]
    assert err["code"] == "INTERNAL" and "결과 상한 초과" in err["message"]
    assert reg.call(_ctx(), "odd_tool", {})["error"]["code"] == "INTERNAL"
    assert reg.call(_ctx(), "fit_tool", {})["ok"]


# ---------------------------------------------------------------- 봉투 결정성

def test_envelope_serialization_is_deterministic():
    data = {"b": [3, 2.5, None], "a": {"y": float("nan"), "x": "가"}, "t": (1, 2)}
    reg = ToolRegistry()
    reg.register(_spec("data_tool", handler=lambda c, a: data))
    e1 = reg.call(_ctx(sid="ses-1"), "data_tool", {})
    e2 = reg.call(_ctx(sid="ses-1"), "data_tool", {})
    assert dumps(e1) == dumps(e2)
    assert e1["data"] == {"a": {"x": "가", "y": None}, "b": [3, 2.5, None], "t": [1, 2]}
    assert set(e1) == {"ok", "tool", "data", "session_id", "seq", "toolset_version", "warnings"}
    assert e1["toolset_version"] == TOOLSET_VERSION and e1["seq"] == 1
    text = dumps(e1)
    assert text == json.dumps(json.loads(text), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    ctx = _ctx()
    assert [reg.call(ctx, "data_tool", {})["seq"] for _ in range(3)] == [1, 2, 3]


def test_session_id_format_and_client_clip():
    s = AgentSession.start("assist", "  my   client  " + "x" * 60, NOW)
    assert re.fullmatch(r"ses-20261208T090000-[0-9a-f]{6}", s.session_id)
    assert s.mode == Mode.ASSIST and len(s.client) <= 40 and s.client.startswith("my client")
    with pytest.raises(ValueError):
        AgentSession.start("root", "c", NOW)


# ---------------------------------------------------------------- 감사 로그

def test_audit_line_per_call_with_fields():
    app = _app()
    reg = ToolRegistry()
    reg.register(_spec(schema=NESTED))
    ctx = ToolContext(app, AgentSession("ses-a", Mode.ASSIST, "cli"))
    args = {"run_id": "r1", "opts": {"tags": ["t" * 250]}}
    reg.call(ctx, "echo_tool", args)
    reg.call(ctx, "echo_tool", {"limit": 0})
    reg.call(ctx, "nope_tool", {"run_id": 5})
    lines = app.line_appender.lines
    assert len(lines) == 3 and all(rel == AUDIT_REL for rel, _ in lines)
    recs = [json.loads(line) for _, line in lines]
    assert set(recs[0]) == {"v", "time_utc", "session_id", "seq", "client", "mode", "tool", "tier", "args_sha256",
                            "args", "ok", "code", "run_id", "duration_ms", "toolset_version", "project_root"}
    assert all(r["project_root"] == str(Path("/x/proj")) for r in recs)      # A2 §9.10: 모든 줄
    r0 = recs[0]
    assert (r0["v"], r0["time_utc"], r0["session_id"], r0["seq"], r0["client"], r0["mode"], r0["tool"], r0["tier"],
            r0["ok"], r0["code"], r0["run_id"], r0["toolset_version"]) == (
        1, NOW, "ses-a", 1, "cli", "assist", "echo_tool", "R0", True, None, "r1", TOOLSET_VERSION)
    assert r0["args_sha256"] == hashlib.sha256(canonical_json(args)).hexdigest()
    assert r0["args"]["opts"]["tags"][0] == "t" * 200 + "…(+50)"
    assert isinstance(r0["duration_ms"], int) and r0["duration_ms"] >= 0
    assert (recs[1]["ok"], recs[1]["code"], recs[1]["seq"], recs[1]["run_id"]) == (False, "INVALID_INPUT", 2, None)
    assert (recs[2]["tool"], recs[2]["tier"], recs[2]["code"], recs[2]["run_id"]) == ("nope_tool", None,
                                                                                       "NOT_FOUND", None)
    assert all("\n" not in line for _, line in lines)


def test_audit_failure_keeps_r0_result_with_warning():
    reg = ToolRegistry()
    reg.register(_spec())
    env = reg.call(_ctx(app=_app(fail=True)), "echo_tool", {})
    assert env["ok"] and env["warnings"] == ["audit_write_failed: 디스크 가득"]
    no_writer = SimpleNamespace(clock=None, line_appender=None)
    env = reg.call(_ctx(app=no_writer), "echo_tool", {})
    assert env["ok"] and env["warnings"][0].startswith("audit_write_failed: ")


def test_reject_builds_audited_error_envelope():
    app = _app()
    reg = ToolRegistry()
    reg.register(_spec())
    reg.register(_spec("write_tool", Tier.R1))
    ctx = _ctx(app=app)
    env = reg.reject(ctx, "echo_tool", MatfitError(ErrorCode.INVALID_INPUT, "--args JSON 형식 오류"), "{bad")
    assert env["error"]["code"] == "INVALID_INPUT" and env["seq"] == 1
    assert reg.reject(ctx, "nope_tool", MatfitError(ErrorCode.INVALID_INPUT, "x"))["error"]["code"] == "NOT_FOUND"
    assert reg.reject(ctx, "write_tool", MatfitError(ErrorCode.INVALID_INPUT, "x"))["error"]["code"] == \
        "POLICY_DENIED"
    assert len(app.line_appender.lines) == 3 and json.loads(app.line_appender.lines[0][1])["args"] == "{bad"


# ---------------------------------------------------------------- 추가 전용 한 줄 기록기

def test_local_line_appender(tmp_path):
    ap = LocalLineAppender(tmp_path)
    ap.append_line("agent/audit.jsonl", '{"a":1}')
    ap.append_line("agent/audit.jsonl", '{"가":2}')
    assert (tmp_path / "agent" / "audit.jsonl").read_bytes() == '{"a":1}\n{"가":2}\n'.encode("utf-8")
    for rel in ("../x.jsonl", "/abs.jsonl", "a\\b.jsonl", "C:x.jsonl", "", "a//b.jsonl", "./a.jsonl"):
        with pytest.raises(MatfitError) as e:
            ap.append_line(rel, "x")
        assert e.value.code == ErrorCode.INVALID_INPUT
    for line in ("two\nlines", "x" * (MAX_LINE_BYTES + 1)):
        with pytest.raises(MatfitError):
            ap.append_line("agent/audit.jsonl", line)
    ap.append_line("agent/audit.jsonl", "x" * MAX_LINE_BYTES)
    assert len((tmp_path / "agent" / "audit.jsonl").read_text(encoding="utf-8").splitlines()) == 3


# ---------------------------------------------------------------- A2 추가(§9.3.5·§9.6.5·§9.10)

class _PS:
    def __init__(self, h: str) -> None:
        self.h = h

    def manifest_hash(self) -> str:
        return self.h


def _proj_app(h: str = "1" * 64):
    return SimpleNamespace(clock=_Clock(), line_appender=_Lines(), project_root=Path("/x/proj"),
                           project_service=_PS(h))


def test_error_detail_only_when_present():
    reg = ToolRegistry()

    def boom(ctx, args):
        if args.get("detail"):
            raise MatfitError(ErrorCode.CONFLICT, "충돌", detail=(("reason", "hash_mismatch"), ("runs", [{"a": 1}])))
        raise MatfitError(ErrorCode.CONFLICT, "충돌")

    reg.register(_spec(handler=boom, schema=_obj({"detail": {"type": "boolean"}})))
    env = reg.call(_ctx(), "echo_tool", {"detail": True})
    assert env["error"]["detail"] == {"reason": "hash_mismatch", "runs": [{"a": 1}]}
    assert "detail" not in reg.call(_ctx(), "echo_tool", {})["error"]


def test_call_info_goes_to_end_line_and_ctx_copy_shares_session():
    app = _proj_app()
    reg = ToolRegistry()
    seen = []

    def write(ctx, args):
        seen.append(ctx)
        info = ctx.call_info
        info.approval_id, info.charge_id, info.run_id = "apr-1", "chg-1", "run-new"
        info.cost, info.policy = {"jobs": 3, "est_wall_s": None}, {"verdict": "allowed", "reasons": []}
        info.add_created("run", "run-new")
        info.warnings.append("ledger_bind_failed: x")
        ctx.app.project_service.h = "2" * 64
        return {"manifest_hash": "2" * 64}

    reg.register(_spec("write_tool", Tier.R1, handler=write))
    ctx = _ctx(Mode.OPERATE, app)
    env = reg.call(ctx, "write_tool", {})
    assert env["ok"] and env["warnings"] == ["ledger_bind_failed: x"]
    assert seen[0] is not ctx and seen[0].session is ctx.session and seen[0].workspace is ctx.workspace
    assert ctx.call_info is None and ctx.session.seq == 1
    start, end = (json.loads(line) for _, line in app.line_appender.lines)
    assert start["phase"] == "start" and start["manifest_hash"] == "1" * 64 and start["run_id"] is None
    assert {k: end[k] for k in ("manifest_hash_after", "project_root_after", "approval_id", "cost", "charge_id",
                                "created", "policy", "run_id")} == {
        "manifest_hash_after": "2" * 64, "project_root_after": str(Path("/x/proj")), "approval_id": "apr-1",
        "cost": {"jobs": 3, "est_wall_s": None}, "charge_id": "chg-1", "created": [{"kind": "run", "ref": "run-new"}],
        "policy": {"verdict": "allowed", "reasons": []}, "run_id": "run-new"}
    assert ctx.workspace.is_issued("2" * 64)


def test_project_root_null_without_project_and_issue_only_success():
    reg = ToolRegistry()
    reg.register(_spec(handler=lambda ctx, args: {"manifest_hash": args.get("h", "")},
                       schema=_obj({"h": {"type": "string"}})))
    reg.register(_spec("fail_tool", handler=lambda ctx, args: (_ for _ in ()).throw(
        MatfitError(ErrorCode.CONFLICT, "x"))))
    app = _app()
    ctx = _ctx(app=app)
    reg.call(ctx, "echo_tool", {"h": "3" * 64})
    reg.call(ctx, "echo_tool", {"h": "not-a-hash"})
    reg.call(ctx, "fail_tool", {})
    ws = ctx.workspace
    assert ws.is_issued("3" * 64) and not ws.is_issued("not-a-hash")
    from ap_pkg_matfit.agent.workspace import AgentWorkspace
    lines = _Lines()
    host = SimpleNamespace(clock=_Clock(), line_appender=lines, registry=None)
    bare = ToolContext(session=AgentSession("ses-b", Mode.READ_ONLY, "t"), workspace=AgentWorkspace(host))
    reg.call(bare, "echo_tool", {})
    assert json.loads(lines.lines[0][1])["project_root"] is None
