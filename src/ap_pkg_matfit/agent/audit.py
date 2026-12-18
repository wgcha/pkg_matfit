"""감사 로그(단계 20 §3): 호출마다 한 줄(R1 이상은 시작·끝 두 줄). 쓰는 곳(`sink`)은 호출 시작 때 열린 프로젝트의 App
(`<project>/agent/audit.jsonl`, `App.line_appender`)이고, 열린 프로젝트가 없으면 작업 공간 호스트(사용자 설정 폴더
`agent/audit.jsonl`, §10.4). 형식은 같다.

A2(§9.10, `AUDIT_VERSION` 1 유지 — 키 추가만): 모든 줄 `project_root`(호출 시작 때 열린 프로젝트, 없으면 null), R1 이상
시작 줄 `manifest_hash`, 끝 줄 `manifest_hash_after`·`project_root_after`·`approval_id`·`cost`·`charge_id`·`created`·
`policy`, R0 한 줄은 `created`가 있을 때만(`request_human_action`). 줄을 만드는 곳은 레지스트리(`registry.py`)다."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Mapping

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, to_jsonable

AUDIT_REL = "agent/audit.jsonl"
AUDIT_VERSION = 1
MAX_ARG_TEXT = 200


def args_sha256(args: object) -> str:
    """인자 정규 JSON(정렬 키) SHA-256. JSON으로 바꿀 수 없는 값이면 repr의 해시."""
    try:
        data = canonical_json(args)
    except (MatfitError, TypeError, ValueError):
        data = repr(args).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def truncate_args(value: object) -> object:
    """감사 기록용 사본: 문자열 값은 200자를 넘는 부분을 `…(+N)`으로 자른다(목록·객체 안까지)."""
    if isinstance(value, str):
        return value if len(value) <= MAX_ARG_TEXT else f"{value[:MAX_ARG_TEXT]}…(+{len(value) - MAX_ARG_TEXT})"
    if isinstance(value, Mapping):
        return {str(k): truncate_args(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [truncate_args(v) for v in value]
    try:
        return to_jsonable(value)
    except (MatfitError, TypeError, ValueError):
        return repr(value)[:MAX_ARG_TEXT]


def now_utc(sink: object) -> str:
    """기록할 곳(App·호스트)의 시계(`clock`) 시각. 없으면 시스템 UTC."""
    clock = getattr(sink, "clock", None)
    if clock is not None:
        return str(clock.now_utc())
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def audit_line(record: Mapping[str, Any]) -> str:
    return json.dumps(to_jsonable(dict(record)), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def write_audit(sink: object, record: Mapping[str, Any]) -> None:
    """한 줄 기록(`sink.line_appender`). 기록기가 없거나 실패하면 예외(호출자가 warnings에 남긴다)."""
    appender = getattr(sink, "line_appender", None)
    if appender is None:
        raise RuntimeError("감사 기록기(line_appender)가 없다")
    appender.append_line(AUDIT_REL, audit_line(record))
