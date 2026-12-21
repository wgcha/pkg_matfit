"""최근·고정 프로젝트 목록 표시용 도우미(환경 탭 카드·시작 시 자동 열기가 함께 쓴다)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from ap_pkg_matfit.application.project_service import PROJECT_FILE, PROJECT_SCHEMA, V1_SCHEMA


@dataclass(frozen=True, slots=True)
class RecentEntry:
    path: str
    name: str
    exists: bool       # project.json이 있는가(없으면 열 수 없음)
    pinned: bool
    schema: int | None = None   # project.json의 schema_version(없거나 못 읽으면 None)

    @property
    def suffix(self) -> str:
        """목록 꼬리표(단계 18 D3 §6.3): v1은 열면 변환, 모르는 schema·깨진 파일은 열 수 없음."""
        if not self.exists:
            return "(없음)"
        if self.schema == V1_SCHEMA:
            return "(예전 버전 — 열면 변환)"
        if self.schema != PROJECT_SCHEMA:
            return "(열 수 없음)"
        return ""


def is_project_dir(path: str | Path) -> bool:
    try:
        return (Path(path) / PROJECT_FILE).is_file()
    except OSError:
        return False


def _read_project(path: str | Path) -> dict | None:
    try:
        data = json.loads((Path(path) / PROJECT_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _name_of(path: str | Path, data: dict | None) -> str:
    p = Path(path)
    for k in ("name", "project_id"):
        v = (data or {}).get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return p.name or str(p)


def _schema_of(data: dict | None) -> int | None:
    v = (data or {}).get("schema_version")
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def project_name(path: str | Path) -> str:
    """project.json의 이름(없으면 ID) — 읽기 실패 시 폴더명."""
    return _name_of(path, _read_project(path))


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)).lower()


def _safe(fn, default):  # noqa: ANN001, ANN202
    try:
        return tuple(fn())
    except Exception:  # noqa: BLE001 - 설정 파일은 보조 정보
        return default


def list_entries(settings: object | None) -> tuple[list[RecentEntry], list[RecentEntry]]:
    """(고정, 최근) — 최근에서는 고정 항목을 뺀다."""
    if settings is None:
        return [], []
    pinned = _safe(getattr(settings, "pinned_projects", tuple), ())
    recent = _safe(settings.recent_projects, ())
    keys = {_norm(p) for p in pinned}

    def entry(p: str, pin: bool) -> RecentEntry:
        ok = is_project_dir(p)
        data = _read_project(p) if ok else None
        return RecentEntry(p, _name_of(p, data) if ok else (Path(p).name or p), ok, pin, _schema_of(data))
    return [entry(p, True) for p in pinned], [entry(p, False) for p in recent if _norm(p) not in keys]


def project_schema_quiet(path: str | Path) -> int | None:
    """목록용 schema(못 읽으면 None)."""
    return _schema_of(_read_project(path))


def next_openable(settings: object | None, skip: str | Path) -> str | None:
    """최근 목록에서 skip이 아닌 첫 schema 2 프로젝트(v1 변환을 취소했을 때 시작용, 단계 18 D3 §6.1)."""
    if settings is None:
        return None
    for p in _safe(settings.recent_projects, ()):
        if _norm(str(p)) != _norm(str(skip)) and is_project_dir(p) and project_schema_quiet(p) == PROJECT_SCHEMA:
            return p
    return None


def startup_project(arg: str | None, settings: object | None, cwd: str | Path = ".") -> str:
    """`--project`가 있으면 그것, 현재 폴더가 프로젝트면 현재 폴더, 아니면 최근 목록의 첫 프로젝트, 없으면 현재 폴더."""
    if arg is not None:
        return arg
    if is_project_dir(cwd):
        return str(cwd)
    if settings is not None:
        for p in _safe(settings.recent_projects, ()):
            if is_project_dir(p):
                return p
    return str(cwd)
