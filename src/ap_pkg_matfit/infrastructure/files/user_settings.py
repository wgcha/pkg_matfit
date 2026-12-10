"""사용자별 설정(최근 프로젝트 등) JSON 저장소. `UserSettings` 포트 구현."""
from __future__ import annotations

import json
import os
from pathlib import Path

SETTINGS_ENV = "AP_PKG_MATFIT_SETTINGS"
RECENT_KEY = "recent_projects"
MAX_RECENT = 10


def default_settings_path() -> Path:
    """`AP_PKG_MATFIT_SETTINGS` → `%APPDATA%\\ap_pkg_matfit\\settings.json` → `~/.ap_pkg_matfit/settings.json`."""
    env = os.environ.get(SETTINGS_ENV)
    if env:
        return Path(env)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "ap_pkg_matfit" / "settings.json"
    return Path.home() / ".ap_pkg_matfit" / "settings.json"


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)).lower()


class JsonUserSettings:  # UserSettings
    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    # ---- 저장소
    def _read(self) -> dict:
        p = self._path
        if not p.is_file():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("객체가 아니다")
            return data
        except (OSError, ValueError):       # JSONDecodeError·UnicodeDecodeError는 ValueError 하위
            try:
                os.replace(p, p.with_name(p.name + ".bad"))
            except OSError:
                pass
            return {}

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self._path)

    # ---- UserSettings
    def recent_projects(self) -> tuple[str, ...]:
        items = self._read().get(RECENT_KEY, [])
        return tuple(str(x) for x in items if isinstance(x, str))[:MAX_RECENT] if isinstance(items, list) else ()

    def add_recent_project(self, path: str) -> tuple[str, ...]:
        data = self._read()
        key = _norm(path)
        rest = [p for p in self.recent_projects() if _norm(p) != key]
        data[RECENT_KEY] = ([path] + rest)[:MAX_RECENT]
        self._write(data)
        return tuple(data[RECENT_KEY])

    def get(self, key: str, default: object = None) -> object:
        return self._read().get(key, default)

    def set(self, key: str, value: object) -> None:
        data = self._read()
        data[key] = value
        self._write(data)
