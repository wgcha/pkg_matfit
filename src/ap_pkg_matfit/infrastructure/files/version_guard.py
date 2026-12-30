"""프로그램 버전이 바뀔 때 파일을 지키는 안전장치(계약 docs/contracts/deploy-version-guard.md).

- 프로젝트: `config/app_version.json`에 마지막으로 저장한 버전(`last`)과 저장한 적 있는 가장 높은 버전(`newest`)을 적는다.
  다른 버전이 처음 저장하기 직전에 설정 파일(project.json·레시피 등)을 `backups/`에 복사한다.
- 더 새 버전에서 저장한 프로젝트를 이전 버전에서 저장하면 이전 버전이 모르는 칸이 사라진다. 사라질 칸이 있으면
  `project.json` 쓰기를 막고, 사람이 확인한 창(`accept_newer`)에서만 쓴다.
- 사용자 설정 폴더: 다른 버전으로 처음 켤 때 설정 파일을 그 폴더의 `backups/`에 복사한다.
복사만 하고 지우지 않는다. 비밀 값(게이트웨이 토큰·승인 키)은 복사하지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable

from ap_pkg_matfit import __version__
from ap_pkg_matfit.application._codec import unknown_keys
from ap_pkg_matfit.application.project_service import PROJECT_FILE, PROJECT_SCHEMA, ProjectManifest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.refs import ArtifactRef

from .project_files import LocalProjectFiles
from .replacing import attempts, read_bytes

PROJECT_STAMP = "config/app_version.json"
SETTINGS_STAMP = "app_version.json"
BACKUP_DIR = "backups"
MAX_FILE_BYTES = 2 * 1024 * 1024                    # 설정 파일만: 이보다 큰 것은 데이터로 보고 복사하지 않는다
_SUFFIXES = (".json", ".yaml", ".yml")
_PROJECT_SKIP = ("runs", ".runtime", BACKUP_DIR, "publish", "agent")   # 실행 결과·기록(설정이 아님)
_SETTINGS_SKIP = ("agent", BACKUP_DIR)              # 에이전트 감사 기록·승인 키
_SECRET_FILES = ("gateway_tokens.json", "matnexus.json")
_VERSION_RE = re.compile(r"\d+(\.\d+)*")


def parse_version(text: object) -> tuple[int, ...] | None:
    """`0.10.1` → (0, 10, 1). 숫자와 점만 받는다(아니면 None: 모르는 버전)."""
    if not isinstance(text, str) or not _VERSION_RE.fullmatch(text):
        return None
    parts = [int(x) for x in text.split(".")]
    while len(parts) > 1 and parts[-1] == 0:        # 0.2 == 0.2.0
        parts.pop()
    return tuple(parts)


def is_newer(a: object, b: object) -> bool:
    """버전 `a`가 `b`보다 높은가(둘 중 하나라도 모르면 거짓)."""
    x, y = parse_version(a), parse_version(b)
    return x is not None and y is not None and x > y


@dataclass(frozen=True, slots=True)
class NewerProject:
    """이 버전에서 저장하면 값이 사라지는 프로젝트."""
    saved_with: str
    lost: tuple[str, ...]                           # 사라질 칸 경로(project.json 안)


def _read_object(path: Path) -> dict:
    """JSON 객체(없거나 깨졌으면 빈 객체: 버전 기록이 깨져도 프로젝트를 못 열게 하지 않는다)."""
    try:
        data = json.loads(read_bytes(path).decode("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _stamp_text(now: datetime) -> str:
    return now.strftime("%Y%m%dT%H%M%SZ")


def _copy_tree(root: Path, rels: Iterable[Path], name: str, required: str | None = None) -> Path | None:
    """`root/backups/<name>`에 상대 경로를 지켜 복사한다. 임시 폴더에 다 복사한 뒤 이름을 바꾼다(반쪽 백업 방지).
    못 읽는 파일은 건너뛰되 `required`(상대 경로)를 못 복사하면 OSError. 복사할 것이 없으면 None."""
    files = list(rels)
    if not files:
        return None
    base = root / BACKUP_DIR
    dest, n = base / name, 1
    while dest.exists():
        n += 1
        dest = base / f"{name}-{n}"
    tmp = base / f".tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        for rel in files:
            target = tmp / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(root / rel, target)
            except OSError:
                if rel.as_posix() == required:
                    raise
        for attempt in attempts():
            with attempt:
                os.replace(tmp, dest)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return dest


def _setting_files(root: Path, skip_top: tuple[str, ...], skip_names: tuple[str, ...] = ()) -> list[Path]:
    """`root` 아래 설정 파일(json·yaml, 2 MiB 이하)의 상대 경로. 맨 위 폴더 `skip_top`은 들어가지 않는다."""
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        if here == root:
            dirnames[:] = [d for d in dirnames if d not in skip_top]
        dirnames[:] = sorted(d for d in dirnames if not os.path.islink(here / d))
        for name in sorted(filenames):
            p = here / name
            if not name.lower().endswith(_SUFFIXES) or name in skip_names:
                continue
            try:
                if p.stat().st_size <= MAX_FILE_BYTES:
                    out.append(p.relative_to(root))
            except OSError:
                continue
    return out


class ProjectVersionGuard:
    """프로젝트 하나의 버전 기록·백업·저장 막기. 만들 때는 아무것도 쓰지 않는다."""

    def __init__(self, root: Path, version: str = __version__, now: Callable[[], datetime] | None = None) -> None:
        self.root = Path(root)
        self.version = version
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._accepted = False
        self._lock = threading.RLock()
        self._ready = False                         # 이 프로세스에서 백업·기록을 이미 맞췄다

    def newer_project(self) -> NewerProject | None:
        """더 새 버전이 저장했고 이 버전이 모르는 칸이 있으면 그 내용, 아니면 None. 읽기만 한다."""
        newest = _read_object(self.root / PROJECT_STAMP).get("newest")
        if not is_newer(newest, self.version):
            return None
        raw = _read_object(self.root / PROJECT_FILE)
        if raw.get("schema_version") != PROJECT_SCHEMA:
            return None                             # 여는 문(check_schema)이 따로 막는다
        lost = unknown_keys(ProjectManifest, raw)
        return NewerProject(str(newest), lost) if lost else None

    def accept_newer(self) -> None:
        """사람이 "백업하고 열기"를 골랐다: 이 창에서는 `project.json` 저장을 허용한다."""
        self._accepted = True

    def before_write(self, rel: str) -> None:
        """설정 파일을 쓰기 직전에 부른다. 저장하면 값이 사라질 `project.json`이면 INVALID_STATE."""
        if PurePosixPath(rel).parts[0] in _PROJECT_SKIP:
            return
        with self._lock:
            if rel == PROJECT_FILE and not self._accepted:
                newer = self.newer_project()
                if newer is not None:
                    raise MatfitError(
                        ErrorCode.INVALID_STATE,
                        f"더 새 버전({newer.saved_with})에서 저장한 프로젝트라 저장하지 않는다. 지금 버전({self.version})이 "
                        f"모르는 값 {len(newer.lost)}개가 사라진다 — 새 버전으로 업데이트해서 여세요",
                        detail=(("reason", "newer_project"), ("saved_with", newer.saved_with),
                                ("app_version", self.version), ("lost", ", ".join(newer.lost[:20]))))
            if not self._ready:
                self._sync()
                self._ready = True

    def _sync(self) -> None:
        stamp = _read_object(self.root / PROJECT_STAMP)
        last, newest = stamp.get("last"), stamp.get("newest")
        if last == self.version:
            return
        now = self._now()
        if (self.root / PROJECT_FILE).is_file():    # 새 프로젝트는 백업할 것이 없다
            old = f"v{last}" if parse_version(last) else "older"
            try:
                _copy_tree(self.root, _setting_files(self.root, _PROJECT_SKIP),
                           f"{old}_before_v{self.version}_{_stamp_text(now)}", required=PROJECT_FILE)
            except OSError as e:
                raise MatfitError(ErrorCode.INVALID_STATE,
                                  f"업데이트 전 백업을 {BACKUP_DIR} 폴더에 만들지 못해 저장하지 않는다: {e}",
                                  detail=(("reason", "backup_failed"),)) from e
        top = newest if is_newer(newest, self.version) else self.version
        LocalProjectFiles(self.root).write_bytes_atomic(
            PROJECT_STAMP, canonical_json({"last": self.version, "newest": top}) + b"\n", kind="app_version")


class GuardedProjectFiles(LocalProjectFiles):
    """쓰기 전에 `ProjectVersionGuard`를 거치는 프로젝트 파일."""

    def __init__(self, root: Path, guard: ProjectVersionGuard) -> None:
        super().__init__(root)
        self.guard = guard

    def write_bytes_atomic(self, rel: str, data: bytes, kind: str, format_version: int = 1) -> ArtifactRef:
        self._abs(rel)                              # 경로 규칙 위반은 백업보다 먼저 거른다
        self.guard.before_write(rel)
        return super().write_bytes_atomic(rel, data, kind, format_version)

    def remove_dir(self, rel_dir: str, within: str) -> bool:
        self._abs(rel_dir)
        self.guard.before_write(rel_dir)
        return super().remove_dir(rel_dir, within)


def backup_user_settings(settings_dir: Path, version: str = __version__, now: datetime | None = None) -> Path | None:
    """다른 버전으로 처음 켰으면 사용자 설정(json·yaml)을 `backups/`에 복사하고 버전을 적는다. 만든 백업 폴더(없으면 None).
    시험기 형상(.k) 같은 큰 데이터는 프로그램이 덮어쓰지 않으므로 복사하지 않는다."""
    root = Path(settings_dir)
    last = _read_object(root / SETTINGS_STAMP).get("last")
    if last == version:
        return None
    old = f"v{last}" if parse_version(last) else "older"
    made = None
    if root.is_dir():
        files = _setting_files(root, _SETTINGS_SKIP, (*_SECRET_FILES, SETTINGS_STAMP))
        made = _copy_tree(root, files, f"{old}_before_v{version}_{_stamp_text(now or datetime.now(timezone.utc))}")
    LocalProjectFiles(root).write_bytes_atomic(SETTINGS_STAMP, canonical_json({"last": version}) + b"\n",
                                               kind="app_version")
    return made
