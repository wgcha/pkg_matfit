"""에이전트 프로그램 설정 파일(단계 20 A2 §9.8·§9.9): 사용자 설정 폴더의 정책 파일 `agent_policy.json`
(`AgentPolicySource`)과 승인 서명 키 `agent_approval.key`(`ApprovalKeyStore`, 읽기만), 그리고 다른 프로젝트 실행 색인의
읽기 전용 상태 판독(동시 실행·연속 실패 셈, §9.8.4 `host.run_states`).

형식 검사는 application(`agent_policy.load_policy`)이 하고, 여기서는 바이트만 읽는다. 키는 GUI가 첫 승인 때 만든다(A4) —
서버는 만들지 않는다."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

POLICY_FILE = "agent_policy.json"
KEY_FILE = "agent_approval.key"
RUN_INDEX_REL = (".runtime", "runs.sqlite3")
KEY_BYTES = 32


class FileAgentPolicySource:  # AgentPolicySource
    def __init__(self, settings_dir: Path) -> None:
        self.file = Path(settings_dir) / POLICY_FILE
        self.path = str(self.file)

    def read(self) -> bytes | None:
        """파일 내용. 없으면 None(기본 정책). 그 밖의 읽기 실패는 OSError 그대로(호출자가 POLICY_INVALID)."""
        try:
            return self.file.read_bytes()
        except FileNotFoundError:
            return None


class FileApprovalKeyStore:  # ApprovalKeyStore
    """`agent_approval.key` = 32 바이트 난수의 hex 64자 + 줄바꿈(§9.9.2). 읽기만 한다."""

    def __init__(self, settings_dir: Path) -> None:
        self.file = Path(settings_dir) / KEY_FILE
        self.path = str(self.file)

    def read(self) -> bytes | None:
        try:
            text = self.file.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            return None
        if len(text) != 2 * KEY_BYTES:
            return None
        try:
            return bytes.fromhex(text)
        except ValueError:
            return None


def read_run_statuses(project_root: str | Path, run_ids: Iterable[str]) -> dict[str, str | None]:
    """프로젝트 실행 색인(`.runtime/runs.sqlite3`)을 **읽기 전용**(SQLite `mode=ro`, 파일을 만들지 않음)으로 열어 실행
    상태만 읽는다. 색인이 없거나 못 열거나(옮김·지움·잠김) 그 실행이 없으면 None."""
    ids = list(dict.fromkeys(str(r) for r in run_ids))
    out: dict[str, str | None] = {r: None for r in ids}
    if not ids:
        return out
    db = Path(project_root).joinpath(*RUN_INDEX_REL)
    try:
        if not db.is_file():
            return out
        uri = db.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=2.0)
    except (OSError, sqlite3.Error, ValueError):
        return out
    try:
        marks = ",".join("?" * len(ids))
        for run_id, status in con.execute(f"SELECT run_id, status FROM runs WHERE run_id IN ({marks})", ids):
            out[str(run_id)] = str(status)
    except sqlite3.Error:
        return {r: None for r in ids}
    finally:
        con.close()
    return out
