"""프로그램 단위 도구(R0, 단계 20 §10.4, since 0.4.0): project_recent(GUI 최근 프로젝트 목록), project_open(이 세션의
작업 프로젝트 열기·바꾸기). 둘 다 열린 프로젝트 없이 부를 수 있고, 사용자 설정(GUI 최근 목록)은 바꾸지 않는다."""
from __future__ import annotations

import errno
import os
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from ap_pkg_matfit.domain.digest import clip_text
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from ..spec import Tier, ToolContext, ToolSpec
from ..workspace import path_key
from .common import fit_budget, object_schema, service

SINCE = "0.4.0"
MAX_RECENT = 20
MAX_NAME = 80                   # 이름·ID 표시 길이
MAX_PATH = 1024                 # project_open 경로 입력 최대 길이(서버 검증 보조)
_BAD_NAME_ERRNOS = frozenset({errno.ENAMETOOLONG, errno.EINVAL})
_BAD_NAME_WINERRORS = frozenset({123, 161, 206})   # ERROR_INVALID_NAME·ERROR_BAD_PATHNAME·ERROR_FILENAME_EXCED_RANGE


def _listed(fn: Any) -> tuple[str, ...]:
    """사용자 설정 목록(못 읽으면 빈 목록 — 설정 파일은 보조 정보)."""
    if fn is None:
        return ()
    try:
        return tuple(str(p) for p in fn() if isinstance(p, str) and p.strip())
    except Exception:  # noqa: BLE001
        return ()


def _settings_note(host: Any) -> str | None:
    """호스트가 사용자 설정을 못 읽었으면 그 사유(목록은 빈 것), 아니면 None."""
    fn = getattr(host, "settings_problem", None)
    if fn is None:
        return None
    try:
        note = fn()
    except Exception:  # noqa: BLE001 - 보조 정보
        return None
    return clip_text(note, 400) if isinstance(note, str) and note else None


def _clip(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return clip_text(value, MAX_NAME) or None


def _project_recent(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    ws = ctx.workspace
    host = ws.host
    recent = _listed(getattr(host, "recent_projects", None))
    pinned = _listed(getattr(host, "pinned_projects", None))
    pinned_keys = {path_key(p) for p in pinned}
    order: list[str] = []
    seen: set[str] = set()
    for p in (*recent, *pinned):            # GUI 최근 목록 순서 그대로, 최근 목록에 없는 고정 프로젝트는 뒤에
        k = path_key(p)
        if k not in seen:
            seen.add(k)
            order.append(p)
    limit = int(args["limit"])
    rows = []
    for p in order[:limit]:
        peek = host.peek_project(p)         # type: ignore[union-attr] - order가 있으면 host가 있다
        rows.append({"path": p, "name": _clip(peek.name), "project_id": _clip(peek.project_id),
                     "exists": bool(peek.exists), "is_project": bool(peek.is_project),
                     "pinned": path_key(p) in pinned_keys})
    root = ws.root
    data: dict[str, Any] = {"projects": rows, "projects_more": max(len(order) - limit, 0),
                            "current": None if root is None else str(root), "settings_note": _settings_note(host)}
    return fit_budget(data, ("projects",))


PROJECT_RECENT = ToolSpec(
    name="project_recent", title="최근 프로젝트", tier=Tier.R0, since=SINCE, handler=_project_recent, core=True,
    input_schema=object_schema({"limit": {"type": "integer", "minimum": 1, "maximum": MAX_RECENT, "default": 10,
                                          "description": f"최대 개수(1~{MAX_RECENT}, 기본 10)"}}),
    description=(
        "단계: 시작(프로그램). 이 PC 사용자의 최근 프로젝트 목록을 GUI(1. 환경 탭 '최근 프로젝트')와 같은 출처(사용자 설정)"
        "에서 순서 그대로 준다: 첫 항목이 GUI에서 가장 최근에 연 프로젝트이고, 최근 목록에 없는 고정 프로젝트는 뒤에 "
        "붙는다. 항목: path(절대 경로), name·project_id(project.json, 없으면 null), exists(폴더 있음), "
        "is_project(project.json 있음), pinned(고정). current = 이 세션에서 지금 열린 프로젝트 경로(없으면 null). "
        "settings_note = 사용자 설정 파일을 못 읽어 목록이 비었을 때 그 사유(아니면 null). "
        "사용자가 프로젝트를 말하면 이름·경로로 찾아 그 path를 project_open에 넣는다. 말하지 않았으면 첫 항목을 열지 "
        "사용자에게 확인한다. 목록을 바꾸지 않는다(읽기)."))


def _bad_path(raw: str) -> str | None:
    """열기 전에 거르는 쓸 수 없는 경로: NUL 문자, 인코딩할 수 없는 문자, OS가 이름으로 받지 않는 경로(너무 김·잘못된
    문자). 없는 경로는 여기서 거르지 않는다(열 때 NOT_FOUND)."""
    if "\x00" in raw:
        return "경로에 NUL 문자(\\x00)가 있다"
    try:
        os.stat(raw)
    except ValueError as e:             # 인코딩할 수 없는 문자 등
        return f"쓸 수 없는 경로: {e}"
    except OSError as e:
        if e.errno in _BAD_NAME_ERRNOS or getattr(e, "winerror", None) in _BAD_NAME_WINERRORS:
            return f"쓸 수 없는 경로: {e.strerror or e}"
    return None


def _invalid_path(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "path", msg),))


def _project_open(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    raw = str(args["path"])
    if not raw.strip() or not Path(raw).is_absolute():
        raise _invalid_path("path는 프로젝트 폴더의 절대 경로여야 한다(project_recent의 path를 그대로 넣는다)")
    bad = _bad_path(raw)
    if bad is not None:
        raise _invalid_path(f"{bad} (project_recent의 path를 그대로 넣는다)")
    ws = ctx.workspace
    previous = ws.root
    ws.open(Path(raw))
    ps = service(ctx, "project_service")
    m = ps.load()
    return {"project_root": str(ws.root), "project_id": m.project_id, "name": clip_text(m.name, MAX_NAME),
            "manifest_hash": ps.manifest_hash(), "previous": None if previous is None else str(previous)}


PROJECT_OPEN = ToolSpec(
    name="project_open", title="프로젝트 열기", tier=Tier.R0, since=SINCE, handler=_project_open, core=True,
    input_schema=object_schema({"path": {"type": "string", "maxLength": MAX_PATH,
                                         "description": "프로젝트 폴더 절대 경로(project_recent의 path)"}}, ["path"]),
    hints=MappingProxyType({"NOT_FOUND": ("project_recent",), "INVALID_INPUT": ("project_recent",)}),
    description=(
        "단계: 시작(프로그램). 프로젝트 폴더(절대 경로)를 이 세션의 작업 프로젝트로 연다. 그 뒤 project_overview·"
        "run_*·result_*·journal_* 도구가 이 프로젝트를 다룬다. data: project_root, project_id, name, manifest_hash, "
        "previous(전에 열려 있던 프로젝트 경로, 없으면 null). 같은 경로를 다시 열면 그대로 성공한다. 실패하면 열려 있던 "
        "프로젝트가 그대로 남는다: 절대 경로가 아니거나 쓸 수 없는 경로(NUL 문자 등)면 INVALID_INPUT, 폴더나 "
        "project.json이 없으면 NOT_FOUND(project_recent로 경로 확인), v1 프로젝트면 "
        "MIGRATION_REQUIRED(사람이 GUI에서 v2 복사본으로 변환). 프로젝트를 바꾸면 이전 프로젝트의 run_id·결과를 섞지 "
        "않는다. GUI 최근 목록은 바꾸지 않는다(읽기 등급)."))

PROJECT_TOOLS: tuple[ToolSpec, ...] = (PROJECT_RECENT, PROJECT_OPEN)
