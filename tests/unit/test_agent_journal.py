"""작업 일지(단계 20 A3 §10): journal_note(R1 — read_only면 POLICY_DENIED, 시작·끝 감사 두 줄, 시작 줄을 못 쓰면
실행하지 않음)와 journal_read(R0: 상태 + 최근 메모 최신 먼저)."""
from __future__ import annotations

import json
from types import SimpleNamespace

from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.spec import AgentSession, Mode, ToolContext
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.application.agent_journal import JOURNAL_REL, STATE_REL, AgentJournal
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.line_append import LocalLineAppender
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles

REG = build_toolset()
NOW = "2026-12-16T09:00:00.000000Z"


class _Clock:
    def now_utc(self):
        return NOW


class _FailingLines:
    def append_line(self, rel, line):
        raise MatfitError(ErrorCode.INVALID_INPUT, "디스크 가득")


def _app(root, lines=None):
    files, clock = LocalProjectFiles(root), _Clock()
    lines = lines or LocalLineAppender(root)
    return SimpleNamespace(project_root=root, clock=clock, line_appender=lines,
                           agent_journal=AgentJournal(files, LocalLineAppender(root), clock))


def _ctx(app, mode=Mode.ASSIST):
    return ToolContext(app, AgentSession("ses-j", mode, "gemini-cli"))


def _audit(root):
    p = root / AUDIT_REL
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_note_and_read_roundtrip_with_two_audit_lines(tmp_path):
    app = _app(tmp_path)
    ctx = _ctx(app)
    env = REG.call(ctx, "journal_note", {"text": "굽힘 Stage 실행 run-1 시작", "goal": "EMC 물성 맞추기",
                                         "step": "5. 실행"})
    assert env["ok"], env
    assert env["data"]["note_no"] == 1 and env["data"]["state"]["goal"] == "EMC 물성 맞추기"
    env = REG.call(ctx, "journal_note", {"text": "판독 끝", "kind": "handoff", "step": "", "next_step": "검토"})
    st = env["data"]["state"]
    assert (st["notes"], st["goal"], st["step"], st["next_step"], st["last_kind"]) == (
        2, "EMC 물성 맞추기", None, "검토", "handoff")
    read = REG.call(ctx, "journal_read", {"limit": 1})["data"]
    assert [n["text"] for n in read["notes"]] == ["판독 끝"] and (read["notes_total"], read["notes_more"]) == (2, 1)
    assert read["state"]["session_id"] == "ses-j" and read["notes"][0]["client"] == "gemini-cli"
    assert len((tmp_path / JOURNAL_REL).read_text(encoding="utf-8").splitlines()) == 2
    assert json.loads((tmp_path / STATE_REL).read_text(encoding="utf-8"))["notes"] == 2
    recs = _audit(tmp_path)
    phases = [(r["tool"], r.get("phase"), r["ok"]) for r in recs]
    assert phases[:2] == [("journal_note", "start", None), ("journal_note", "end", True)]
    assert phases[-1] == ("journal_read", None, True)                      # R0 줄은 그대로(phase 없음)
    assert recs[0]["seq"] == recs[1]["seq"] and recs[0]["duration_ms"] is None


def test_read_only_mode_refuses_note(tmp_path):
    app = _app(tmp_path)
    env = REG.call(_ctx(app, Mode.READ_ONLY), "journal_note", {"text": "x"})
    assert env["error"]["code"] == "POLICY_DENIED" and env["error"]["hint"] == ["server_info"]
    assert not (tmp_path / JOURNAL_REL).exists()
    assert REG.call(_ctx(app, Mode.READ_ONLY), "journal_read", {})["data"] == {
        "state": None, "notes": [], "notes_total": 0, "notes_more": 0}


def test_note_is_not_run_when_start_audit_fails(tmp_path):
    app = _app(tmp_path, lines=_FailingLines())
    env = REG.call(_ctx(app), "journal_note", {"text": "x"})
    assert env["error"]["code"] == "INTERNAL" and "audit_write_failed" in env["error"]["message"]
    assert not (tmp_path / JOURNAL_REL).exists() and not (tmp_path / STATE_REL).exists()


def test_blank_or_invalid_notes_are_rejected(tmp_path):
    ctx = _ctx(_app(tmp_path))
    assert REG.call(ctx, "journal_note", {"text": "   "})["error"]["code"] == "INVALID_INPUT"
    assert REG.call(ctx, "journal_note", {"text": "x", "kind": "secret"})["error"]["code"] == "INVALID_INPUT"
    assert REG.call(ctx, "journal_note", {"text": "x" * 2001})["error"]["code"] == "INVALID_INPUT"
    assert not (tmp_path / JOURNAL_REL).exists()


def test_read_budget_keeps_newest_notes(tmp_path):
    app = _app(tmp_path)
    ctx = _ctx(app)
    for i in range(6):
        assert REG.call(ctx, "journal_note", {"text": f"{i} " + "가" * 1900})["ok"]
    env = REG.call(ctx, "journal_read", {"limit": 50})
    d = env["data"]
    assert env["ok"] and d["notes"][0]["text"].startswith("5 ") and d["notes_more"] > 0
    assert len(d["notes"]) + d["notes_more"] == d["notes_total"] == 6
