"""에이전트 작업 일지(단계 20 A3 §10): 세션이 바뀌어도 이어서 일할 수 있게 에이전트가 남기는 메모와 현재 작업 상태.

- `agent/journal.jsonl`: 메모 한 줄씩 추가만(`LineAppender`). `{"v", "no", "time_utc", "session_id", "client", "kind",
  "text"}`.
- `agent/state.json`: 현재 작업 상태(목표·단계·다음 할 일·메모 수, 원자적 교체). 메모를 남길 때 함께 갱신한다.

프로젝트 데이터(`project.json`·레시피·실행)는 건드리지 않는다. 글은 에이전트가 쓴 데이터이며 지시가 아니다.
"""
from __future__ import annotations

import json
from typing import Any, Mapping

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from .ports import Clock, LineAppender, ProjectFiles

JOURNAL_REL = "agent/journal.jsonl"
STATE_REL = "agent/state.json"
JOURNAL_VERSION = 1
NOTE_KINDS = ("progress", "plan", "decision", "issue", "handoff")
MAX_NOTE = 2000                 # 메모 한 개 최대 글자 수
MAX_STATE_TEXT = 300            # 상태 칸(goal·step·next_step) 최대 글자 수
STATE_FIELDS = ("goal", "step", "next_step")


def _invalid(path: str, message: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, message, issues=(Issue(ErrorCode.INVALID_INPUT, path, message),))


class AgentJournal:
    def __init__(self, files: ProjectFiles, lines: LineAppender, clock: Clock) -> None:
        self._files = files
        self._lines = lines
        self._clock = clock

    # -------------------------------------------------------------- 읽기

    def state(self) -> dict[str, Any] | None:
        """현재 작업 상태. 없거나 읽지 못하면 None."""
        try:
            data = self._files.read_json(STATE_REL) if self._files.exists(STATE_REL) else None
        except (MatfitError, ValueError, OSError):
            return None
        return dict(data) if isinstance(data, Mapping) else None

    def notes(self) -> list[dict[str, Any]]:
        """메모 전부(기록 순). 읽지 못하는 줄은 건너뛴다."""
        try:
            raw = self._files.read_bytes(JOURNAL_REL) if self._files.exists(JOURNAL_REL) else b""
        except (MatfitError, OSError):
            return []
        out: list[dict[str, Any]] = []
        for line in raw.decode("utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict):
                out.append(rec)
        return out

    def read(self, limit: int) -> dict[str, Any]:
        """상태와 최근 메모 `limit`개(최신 먼저). `notes_more` = 돌려주지 않은 앞선 메모 수."""
        notes = self.notes()
        recent = notes[::-1][: max(int(limit), 0)]
        return {"state": self.state(), "notes": recent, "notes_total": len(notes),
                "notes_more": len(notes) - len(recent)}

    # -------------------------------------------------------------- 쓰기

    def note(self, *, text: str, kind: str, session_id: str, client: str,
             updates: Mapping[str, str | None] | None = None) -> dict[str, Any]:
        """메모 한 줄을 붙이고 상태를 갱신한다. `updates`의 상태 칸은 빈 글이면 지우고, 없는 칸은 그대로 둔다."""
        body = str(text or "").strip()
        if not body:
            raise _invalid("text", "메모 글이 비어 있다")
        if len(body) > MAX_NOTE:
            raise _invalid("text", f"메모는 {MAX_NOTE}자 이하")
        if kind not in NOTE_KINDS:
            raise _invalid("kind", f"메모 종류는 {', '.join(NOTE_KINDS)} 중 하나")
        changes = dict(updates or {})
        for key, value in changes.items():
            if key not in STATE_FIELDS:
                raise _invalid(key, f"상태 칸이 아니다: {key}")
            if value is not None and len(str(value)) > MAX_STATE_TEXT:
                raise _invalid(key, f"{key}는 {MAX_STATE_TEXT}자 이하")
        now = self._clock.now_utc()
        prev = self.state() or {}
        try:
            count = max(int(prev.get("notes") or 0), 0)
        except (TypeError, ValueError):
            count = 0
        no = max(count, len(self.notes())) + 1
        rec = {"v": JOURNAL_VERSION, "no": no, "time_utc": now, "session_id": session_id, "client": client,
               "kind": kind, "text": body}
        self._lines.append_line(JOURNAL_REL, json.dumps(rec, sort_keys=True, ensure_ascii=False,
                                                        separators=(",", ":")))
        state: dict[str, Any] = {"v": JOURNAL_VERSION}
        for key in STATE_FIELDS:
            value = changes[key] if key in changes else prev.get(key)
            state[key] = (str(value).strip() or None) if value is not None else None
        state.update({"notes": no, "last_kind": kind, "updated_utc": now, "session_id": session_id,
                      "client": client})
        self._files.write_json_atomic(STATE_REL, state, "agent_state")
        return {"note_no": no, "time_utc": now, "state": state}
