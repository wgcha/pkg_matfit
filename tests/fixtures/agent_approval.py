"""에이전트 승인 시험 도우미(단계 20 A2 §9.9): 승인 키 만들기(GUI A4가 할 일의 대역)와 승인·거절 결정 파일 쓰기.

서버(A2)는 키를 만들지 않고 결정 파일도 쓰지 않는다 — 시험만 이 도우미로 "사람이 GUI에서 승인한 것"을 흉내 낸다.
서명은 서버와 같은 `application.agent_approvals.sign`을 쓴다(용도 `/2`: 판정·승인자·결정 시각·메모·계획 해시
`scope_sha256`·승인한 사유 코드 `reasons`까지 서명 — 검증 뒤 수정 2026-12-18)."""
from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

from ap_pkg_matfit.application.agent_approvals import APPROVALS_DIR, FORMAT_VERSION, sign
from ap_pkg_matfit.infrastructure.files.agent_settings import KEY_FILE


def make_key(settings_dir: Path, key: bytes | None = None) -> bytes:
    """`<settings_dir>/agent_approval.key` = 32 바이트 hex 64자 + 줄바꿈(이미 있으면 덮어씀 — 시험 전용)."""
    key = key if key is not None else secrets.token_bytes(32)
    path = Path(settings_dir) / KEY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(key.hex() + "\n", encoding="ascii")
    return key


def approval_path(settings_dir: Path, approval_id: str, suffix: str = "") -> Path:
    return Path(settings_dir).joinpath(*APPROVALS_DIR.split("/"), f"{approval_id}{suffix}.json")


def read_request(settings_dir: Path, approval_id: str) -> dict[str, Any]:
    return json.loads(approval_path(settings_dir, approval_id).read_text(encoding="utf-8"))


def decide(settings_dir: Path, approval_id: str, key: bytes, *, verdict: str = "approved",
           decided_utc: str = "2026-12-08T09:00:00.000000Z", expires_utc: str | None = None,
           approver: str = "tester", note: str = "", tamper: dict[str, Any] | None = None) -> dict[str, Any]:
    """요청 파일을 읽어 결정 파일을 쓴다(서명 포함). `expires_utc` 기본 = 요청의 `expires_utc`, `scope_sha256`·`reasons`
    (사유 코드)는 요청에서 그대로(GUI가 보인 계획·사유). `tamper`는 서명 **뒤에** 덮어쓰는 칸(변조 시험)."""
    req = read_request(settings_dir, approval_id)
    dec: dict[str, Any] = {
        "v": FORMAT_VERSION, "approval_id": approval_id, "verdict": verdict, "approver": approver,
        "decided_utc": decided_utc, "expires_utc": expires_utc if expires_utc is not None else req["expires_utc"],
        "tool": req["tool"], "args_sha256": req["args_sha256"], "project_key": req["project_key"],
        "manifest_hash": req["manifest_hash"], "scope_sha256": req.get("scope_sha256"),
        "reasons": sorted({r["code"] for r in req.get("reasons") or []}), "note": note}
    dec["sig"] = sign(key, dec)
    dec.update(tamper or {})
    approval_path(settings_dir, approval_id, ".decision").write_text(json.dumps(dec, ensure_ascii=False),
                                                                    encoding="utf-8")
    return dec
