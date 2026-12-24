"""사용자별 설정(최근 프로젝트 등) JSON 저장소. `UserSettings` 포트 구현."""
from __future__ import annotations

import json
import os
from pathlib import Path

from ap_pkg_matfit.application.project_service import PROJECT_FILE

from .replacing import attempts

SETTINGS_ENV = "AP_PKG_MATFIT_SETTINGS"
RECENT_KEY = "recent_projects"
PINNED_KEY = "pinned_projects"      # 고정 프로젝트(최근 10개 제한과 무관)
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
    """비교용 키(저장 값은 그대로). 대소문자처럼 '\\'도 Windows 규칙으로 구분자로 본다: POSIX normpath는
    'c:\\KEEP'와 'C:/keep'을 다르게 남겨 같은 프로젝트가 두 번 들어갔다(Windows에서는 normpath가 바꿔 준다)."""
    return os.path.normcase(os.path.normpath(path.replace("\\", "/"))).lower()


def _recent_of(data: dict) -> tuple[str, ...]:
    items = data.get(RECENT_KEY, [])
    return tuple(str(x) for x in items if isinstance(x, str))[:MAX_RECENT] if isinstance(items, list) else ()


def _pinned_of(data: dict) -> tuple[str, ...]:
    items = data.get(PINNED_KEY, [])
    return tuple(str(x) for x in items if isinstance(x, str)) if isinstance(items, list) else ()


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
                for attempt in attempts():
                    with attempt:
                        os.replace(p, p.with_name(p.name + ".bad"))
            except OSError:
                pass
            return {}

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        for attempt in attempts():
            with attempt:
                os.replace(tmp, self._path)

    # ---- UserSettings
    def recent_projects(self) -> tuple[str, ...]:
        return _recent_of(self._read())

    def add_recent_project(self, path: str) -> tuple[str, ...]:
        data = self._read()
        key = _norm(path)
        rest = [p for p in self.recent_projects() if _norm(p) != key]
        data[RECENT_KEY] = ([path] + rest)[:MAX_RECENT]
        self._write(data)
        return tuple(data[RECENT_KEY])

    def pinned_projects(self) -> tuple[str, ...]:
        return _pinned_of(self._read())

    def set_project_pinned(self, path: str, pinned: bool) -> tuple[str, ...]:
        """고정(맨 뒤에 추가, 이미 있으면 그대로) 또는 고정 해제. 갱신된 고정 목록을 돌려준다."""
        key = _norm(path)
        cur = list(self.pinned_projects())
        has = any(_norm(p) == key for p in cur)
        if pinned and not has:
            cur.append(path)
        elif not pinned:
            cur = [p for p in cur if _norm(p) != key]
        data = self._read()
        data[PINNED_KEY] = cur
        self._write(data)
        return tuple(cur)

    def remove_recent_project(self, path: str) -> None:
        """최근·고정 목록 모두에서 뺀다."""
        key = _norm(path)
        recent = [p for p in self.recent_projects() if _norm(p) != key]
        pinned = [p for p in self.pinned_projects() if _norm(p) != key]
        data = self._read()
        data[RECENT_KEY] = recent
        data[PINNED_KEY] = pinned
        self._write(data)

    def prune_missing_projects(self) -> tuple[str, ...]:
        """project.json이 없는 경로를 최근·고정 모두에서 지우고, 지운 경로를 돌려준다."""
        recent, pinned = self.recent_projects(), self.pinned_projects()
        gone: list[str] = []
        for p in (*pinned, *recent):
            if not (Path(p) / PROJECT_FILE).is_file() and all(_norm(g) != _norm(p) for g in gone):
                gone.append(p)
        if gone:
            keys = {_norm(g) for g in gone}
            data = self._read()
            data[RECENT_KEY] = [p for p in recent if _norm(p) not in keys]
            data[PINNED_KEY] = [p for p in pinned if _norm(p) not in keys]
            self._write(data)
        return tuple(gone)

    def get(self, key: str, default: object = None) -> object:
        return self._read().get(key, default)

    def set(self, key: str, value: object) -> None:
        data = self._read()
        data[key] = value
        self._write(data)


class ReadOnlyUserSettings:
    """최근·고정 프로젝트 목록을 읽기만 하는 사용자 설정(에이전트 프로그램 호스트·`matfit agent connect`, 단계 20
    §10.5). 파일을 못 읽으면(JSON 아님·객체 아님·UTF-8 아님·OS 오류) 빈 목록으로 보고 `problem()`에 사유를 남긴다.
    GUI용 `JsonUserSettings._read`와 달리 깨진 파일을 `.bad`로 바꾸지 않고 아무것도 쓰지 않는다(GUI가 다음에 열 때 그
    규칙대로 복구한다)."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> tuple[dict, str | None]:
        p = self._path
        try:
            if not p.is_file():
                return {}, None
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:  # JSONDecodeError·UnicodeDecodeError는 ValueError 하위
            return {}, f"{type(e).__name__}: {e}"
        if not isinstance(data, dict):
            return {}, "최상위가 JSON 객체가 아니다"
        return data, None

    def recent_projects(self) -> tuple[str, ...]:
        return _recent_of(self._load()[0])

    def pinned_projects(self) -> tuple[str, ...]:
        return _pinned_of(self._load()[0])

    def problem(self) -> str | None:
        """지금 파일을 못 읽으면 사유(경로 포함), 읽히거나 파일이 없으면 None."""
        why = self._load()[1]
        if why is None:
            return None
        return (f"사용자 설정 파일을 읽지 못해 최근 프로젝트 목록을 빈 것으로 보았다(파일은 그대로 둠): "
                f"{self._path} — {why}"[:400])

    def get(self, key: str, default: object = None) -> object:
        """설정 값 하나(읽기만, 단계 22 K1: 팀 카탈로그 폴더 `knowledge_dirs`). 못 읽으면 `default`."""
        return self._load()[0].get(key, default)
