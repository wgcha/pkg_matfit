"""최근·고정 프로젝트 목록 표시용 도우미(환경 탭 카드·헤더 메뉴·시작 시 자동 열기가 함께 쓴다)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from ap_pkg_matfit.application.project_service import PROJECT_FILE


@dataclass(frozen=True, slots=True)
class RecentEntry:
    path: str
    name: str
    exists: bool       # project.json이 있는가(없으면 열 수 없음)
    pinned: bool


def is_project_dir(path: str | Path) -> bool:
    try:
        return (Path(path) / PROJECT_FILE).is_file()
    except OSError:
        return False


def project_name(path: str | Path) -> str:
    """project.json의 이름(없으면 ID) — 읽기 실패 시 폴더명."""
    p = Path(path)
    folder = p.name or str(p)
    try:
        data = json.loads((p / PROJECT_FILE).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k in ("name", "project_id"):
                v = data.get(k)
                if isinstance(v, str) and v.strip():
                    return v.strip()
    except (OSError, ValueError):
        pass
    return folder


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
        return RecentEntry(p, project_name(p) if ok else (Path(p).name or p), ok, pin)
    return [entry(p, True) for p in pinned], [entry(p, False) for p in recent if _norm(p) not in keys]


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
