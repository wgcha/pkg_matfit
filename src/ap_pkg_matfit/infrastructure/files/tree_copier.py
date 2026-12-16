"""v1 변환의 파일 트리 작업(`TreeCopier` 구현, 단계 18 D3 §2.3·§3.2–§3.5).

원칙: 원본(`files(root, read_only=True)`로 연 루트)에는 아무것도 쓰지 않는다. 원본 sqlite도 sqlite로 열지 않고 바이트만
읽는다(WAL이 `-shm`을 만들고 BEGIN IMMEDIATE가 쓰기 때문). 쓰기 경로마다 실제 경로가 원본 아래가 아닌지 확인한다(어기면
INTERNAL). Windows에서는 모든 OS 호출에 `\\\\?\\`를 붙여 긴 경로를 다룬다(`_long`).
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import secrets
import shutil
import socket
import sqlite3
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal, Sequence

from ap_pkg_matfit.application.ports import RuntimeProbe, StaleTmp, TreeFile, TreeScan
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import ArtifactRef

from .project_files import LocalProjectFiles, _is_link

MARKER = ".matfit-migrating"
CHUNK = 8 * 1024 * 1024
TMP_INFIX = ".tmp-"
_LIVE_WORKER = ("starting", "running")
_TERMINAL_RUNS = frozenset({"succeeded", "completed_with_warnings", "gate_blocked", "failed", "cancelled"})
_WORKER_STALE_S = 15.0
_NO_MARKER_FRESH_S = 60.0          # 표지 파일이 아직 없는 tmp(막 만드는 중)는 이 시간 안이면 살아 있다고 본다
_RENAME_BUDGET_S = 15.0
_LOCK_WAITS = (0.2, 0.5, 1.0)       # 공유 위반(winerror 32·33) 재시도
_RM_WAITS = (0.1, 0.2, 0.4)         # 정리 재시도
_SQLITE_TRIES = 3
_SQLITE_WAIT_S = 0.5

# 하드링크 실패 → 그 파일만 복사(EMLINK·1142·EPERM) / 그 뒤로 링크를 그만 시도(지원하지 않는 종류)
_LINK_UNSUPPORTED_ERRNO = {errno.EXDEV, getattr(errno, "ENOTSUP", 95), getattr(errno, "EOPNOTSUPP", 95)}
_LINK_UNSUPPORTED_WINERROR = {17, 1, 50}
_LINK_FALLBACK_ERRNO = {errno.EPERM, errno.EMLINK}
_LINK_FALLBACK_WINERROR = {1142}
_LOCKED_WINERROR = {32, 33}
_RENAME_RETRY_WINERROR = {5, 32}


def _long(path: str, *, windows: bool | None = None) -> str:
    r"""Windows 긴 경로 접두사(`\\?\`, UNC는 `\\?\UNC\`)를 붙인 경로. 이미 붙어 있으면 그대로, Windows가 아니면 그대로.
    순수 함수(절대 경로를 받는다)."""
    win = (os.name == "nt") if windows is None else windows
    if not win:
        return path
    p = path.replace("/", "\\")
    if p.startswith("\\\\?\\") or p.startswith("\\\\.\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def _winerror(e: BaseException) -> int | None:
    return getattr(e, "winerror", None)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _real(path: str) -> Path:
    return Path(os.path.realpath(os.path.abspath(path)))


def _existing(path: str) -> str:
    """경로 또는 가장 가까운 있는 상위 폴더."""
    p = Path(os.path.abspath(path))
    while not p.exists() and p.parent != p:
        p = p.parent
    return str(p)


def _readonly(st: os.stat_result) -> bool:
    """읽기 전용 속성(Windows 읽기 전용 속성은 stat 모드의 쓰기 비트로 보인다)."""
    return not (st.st_mode & stat.S_IWUSR)


def _busy(e: OSError) -> bool:
    """다른 프로그램(백신·탐색기·색인기)이 잠깐 잡고 있어 이름 바꾸기·옮기기가 실패한 경우(다시 해 볼 만함)."""
    return isinstance(e, PermissionError) or _winerror(e) in _RENAME_RETRY_WINERROR


class _Backoff:
    """이름 바꾸기·옮기기 재시도 간격: 0.1 s부터 2배씩, 합계 `_RENAME_BUDGET_S`까지. `next()`는 기다렸으면 참."""

    def __init__(self, sleep: Callable[[float], None]) -> None:
        self._sleep = sleep
        self._wait = 0.1
        self._spent = 0.0

    def next(self) -> bool:
        if self._spent + self._wait > _RENAME_BUDGET_S:
            return False
        self._sleep(self._wait)
        self._spent += self._wait
        self._wait *= 2
        return True


def _inner_rel(src: str, dst: str) -> str:
    """오류 글용: 옮기는 항목의 (src·dst 공통 상위 기준) 상대 경로."""
    a, b = os.path.abspath(src), os.path.abspath(dst)
    try:
        return os.path.relpath(a, os.path.commonpath([a, b])).replace(os.sep, "/")
    except ValueError:      # 다른 드라이브(Windows)
        return os.path.basename(a)


class _SystemClock:
    def now_utc(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class _ReadOnlyFiles:
    """원본 읽기 전용 ProjectFiles: 읽기는 LocalProjectFiles, 쓰기는 모두 INTERNAL "원본 쓰기 금지"."""

    def __init__(self, root: Path) -> None:
        self._inner = LocalProjectFiles(root)
        self.root = self._inner.root

    def _deny(self, rel: str) -> MatfitError:
        return MatfitError(ErrorCode.INTERNAL, f"원본 쓰기 금지: {rel}")

    def write_bytes_atomic(self, rel: str, data: bytes, kind: str, format_version: int = 1) -> ArtifactRef:
        raise self._deny(rel)

    def write_json_atomic(self, rel: str, obj: object, kind: str) -> ArtifactRef:
        raise self._deny(rel)

    def remove_dir(self, rel_dir: str, within: str) -> bool:
        raise self._deny(rel_dir)

    def append_line(self, rel: str, line: str) -> None:
        raise self._deny(rel)

    def read_bytes(self, rel: str, expect_sha256: str | None = None) -> bytes:
        return self._inner.read_bytes(rel, expect_sha256)

    def read_json(self, rel: str) -> object:
        return self._inner.read_json(rel)

    def exists(self, rel: str) -> bool:
        return self._inner.exists(rel)

    def list_names(self, rel_dir: str, prefix: str) -> list[str]:
        return self._inner.list_names(rel_dir, prefix)


class _GuardedFiles(LocalProjectFiles):
    """쓰기 전에 원본 아래가 아닌지 확인하는 LocalProjectFiles(변환 tmp용)."""

    def __init__(self, root: Path, guard: Callable[[str], None]) -> None:
        super().__init__(root)
        self._guard = guard

    def write_bytes_atomic(self, rel: str, data: bytes, kind: str, format_version: int = 1) -> ArtifactRef:
        self._guard(str(self._abs(rel)))
        return super().write_bytes_atomic(rel, data, kind, format_version)

    def remove_dir(self, rel_dir: str, within: str) -> bool:
        self._guard(str(self._abs(rel_dir)))
        return super().remove_dir(rel_dir, within)

    def append_line(self, rel: str, line: str) -> None:
        self._guard(str(self._abs(rel)))
        super().append_line(rel, line)


class LocalTreeCopier:  # TreeCopier
    """로컬 파일 시스템 구현. `sleep`·`pid_alive`·`hostname`은 시험용으로 바꿀 수 있다."""

    def __init__(self, *, sleep: Callable[[float], None] = time.sleep,
                 pid_alive: Callable[[int | None], bool] | None = None, hostname: str | None = None) -> None:
        from ap_pkg_matfit.infrastructure.execution.local_worker import pid_alive as _pid_alive

        self._sleep = sleep
        self._pid_alive = pid_alive or _pid_alive
        self._host = hostname or socket.gethostname()
        self._protected: list[Path] = []
        self._link_ok = True
        self._warnings: list[str] = []

    # -------------------------------------------------------------- 보호·경고

    def protect(self, root: str) -> None:
        """이 루트 아래 쓰기를 막는다(원본)."""
        r = _real(root)
        if r not in self._protected:
            self._protected.append(r)

    def _guard(self, path: str) -> None:
        p = _real(path)
        for root in self._protected:
            if p == root or root in p.parents:
                raise MatfitError(ErrorCode.INTERNAL, f"원본 쓰기 금지: {path}")

    def _rel(self, path: str) -> str:
        p = _real(path)
        for root in self._protected:
            if root in p.parents:
                return p.relative_to(root).as_posix()
        return os.path.basename(path)

    def take_warnings(self) -> tuple[str, ...]:
        """쌓인 경고(하드링크를 그만 시도함 등)를 돌려주고 비운다."""
        out, self._warnings = tuple(self._warnings), []
        return out

    # -------------------------------------------------------------- 조회

    def exists(self, path: str) -> bool:
        return os.path.lexists(_long(os.path.abspath(path)))

    def scan(self, root: str) -> TreeScan:
        base = os.path.abspath(root)
        files: list[TreeFile] = []
        dirs: list[str] = []
        links: list[str] = []

        def walk(abs_dir: str, rel_dir: str) -> None:
            with os.scandir(_long(abs_dir)) as it:
                entries = sorted(it, key=lambda e: e.name)
            for e in entries:
                rel = f"{rel_dir}/{e.name}" if rel_dir else e.name
                full = os.path.join(abs_dir, e.name)
                if e.is_symlink() or _is_link(Path(_long(full))):
                    links.append(rel)
                elif e.is_dir(follow_symlinks=False):
                    dirs.append(rel)
                    walk(full, rel)
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    files.append(TreeFile(rel, int(st.st_size), int(st.st_mtime_ns), _readonly(st), int(st.st_nlink)))

        walk(base, "")
        return TreeScan(base, tuple(files), tuple(dirs), tuple(links))

    def files(self, root: str, *, read_only: bool):  # -> ProjectFiles
        if read_only:
            self.protect(root)
            return _ReadOnlyFiles(Path(root))
        return _GuardedFiles(Path(root), self._guard)

    def probe_runtime(self, root: str) -> RuntimeProbe:
        """원본 `.runtime`의 sqlite(+wal) 바이트를 시스템 임시 폴더에 복사해 열고 지운다(원본은 열지 않음)."""
        rt = Path(root) / ".runtime"
        tmp = Path(tempfile.mkdtemp(prefix="matfit-probe-"))
        try:
            def copy(name: str) -> Path | None:
                src = rt / name
                if not src.is_file():
                    return None
                for suffix in ("", "-wal"):
                    s = Path(str(src) + suffix)
                    if s.is_file():
                        (tmp / (name + suffix)).write_bytes(self._read_locked(str(s)))
                return tmp / name

            runs: list[str] = []
            unfinished: list[str] = []
            db = copy("runs.sqlite3")
            if db is not None:
                rows = self._query(db, "SELECT run_id, status FROM runs ORDER BY created_order")
                runs = [str(r[0]) for r in rows]
                unfinished = [str(r[0]) for r in rows if str(r[1]) not in _TERMINAL_RUNS]
            live: list[str] = []
            wdb = copy("worker.sqlite3")
            if wdb is not None:
                for gen, pid, state, beat in self._query(
                        wdb, "SELECT generation, pid, state, heartbeat_utc FROM worker"):
                    if state not in _LIVE_WORKER or not beat:
                        continue
                    try:
                        age = (datetime.now(timezone.utc) - datetime.fromisoformat(
                            str(beat).rstrip("Z")).replace(tzinfo=timezone.utc)).total_seconds()
                    except ValueError:
                        continue
                    if age <= _WORKER_STALE_S and (self._pid_alive(pid) if pid is not None else state == "starting"):
                        live.append(f"worker-{gen}(pid {pid})")
            return RuntimeProbe(tuple(live), tuple(unfinished), tuple(runs))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @staticmethod
    def _query(db: Path, sql: str) -> list[tuple]:
        try:
            con = sqlite3.connect(db, isolation_level=None)
            try:
                return [tuple(r) for r in con.execute(sql).fetchall()]
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            raise MatfitError(ErrorCode.INVALID_STATE, f"원본 실행 기록을 읽지 못함({db.name}): {e}") from e

    def stale_tmps(self, parent: str, name: str) -> tuple[StaleTmp, ...]:
        p = Path(parent)
        if not p.is_dir():
            return ()
        fold = (lambda s: s.lower()) if os.name == "nt" else (lambda s: s)
        prefix = fold(name + TMP_INFIX)
        out = []
        for e in sorted(os.scandir(_long(str(p))), key=lambda x: x.name):
            rest = fold(e.name)
            if not rest.startswith(prefix) or not e.is_dir(follow_symlinks=False):
                continue
            tail = rest[len(prefix):]
            if len(tail) != 6 or any(c not in "0123456789abcdef" for c in tail):
                continue
            path = str(p / e.name)
            pid, host = None, ""
            marker = Path(path) / MARKER
            try:
                data = json.loads(marker.read_text(encoding="utf-8"))
                pid = int(data.get("pid")) if data.get("pid") is not None else None
                host = str(data.get("host", ""))
            except (OSError, ValueError, TypeError, AttributeError):
                data = None
            if data is None:
                try:
                    fresh = time.time() - os.stat(path).st_mtime < _NO_MARKER_FRESH_S
                except OSError:
                    fresh = False
                out.append(StaleTmp(path, None, "", True, fresh))
                continue
            same = host == self._host
            out.append(StaleTmp(path, pid, host, same, self._pid_alive(pid) if same else True))
        return tuple(out)

    def free_bytes(self, path: str) -> int:
        return int(shutil.disk_usage(_existing(path)).free)

    def same_volume(self, a: str, b: str) -> bool:
        try:
            return os.stat(_existing(a)).st_dev == os.stat(_existing(b)).st_dev
        except OSError:
            return False

    # -------------------------------------------------------------- 쓰기(tmp 안)

    def make_tmp(self, parent: str, name: str) -> str:
        """`<parent>/<name>.tmp-<6hex>` 폴더 + 표지 파일(pid·host). 새 변환의 시작이라 하드링크 시도 상태도 되돌린다."""
        self._link_ok = True
        self._warnings = []
        for _ in range(20):
            tmp = os.path.join(os.path.abspath(parent), f"{name}{TMP_INFIX}{secrets.token_hex(3)}")
            self._guard(tmp)
            try:
                os.mkdir(_long(tmp))
            except FileExistsError:
                continue
            with open(_long(os.path.join(tmp, MARKER)), "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "host": self._host}, f)
            return tmp
        raise MatfitError(ErrorCode.INTERNAL, f"임시 폴더 이름을 정하지 못함: {parent}")

    def remove_marker(self, tmp: str) -> None:
        m = os.path.join(tmp, MARKER)
        self._guard(m)
        try:
            os.unlink(_long(m))
        except FileNotFoundError:
            pass

    def _read_locked(self, path: str) -> bytes:
        """잠긴 파일(winerror 32·33)이면 0.2·0.5·1 s로 다시 읽고, 그래도 안 되면 INVALID_STATE."""
        for wait in (*_LOCK_WAITS, None):
            try:
                with open(_long(os.path.abspath(path)), "rb") as f:
                    return f.read()
            except OSError as e:
                if _winerror(e) not in _LOCKED_WINERROR:
                    raise
                if wait is None:
                    raise MatfitError(ErrorCode.INVALID_STATE,
                                      f"다른 프로그램이 파일을 열고 있어 읽지 못함: {self._rel(path)}") from e
                self._sleep(wait)
        raise AssertionError("unreachable")

    def _open_locked(self, path: str):  # noqa: ANN202
        for wait in (*_LOCK_WAITS, None):
            try:
                return open(_long(os.path.abspath(path)), "rb")  # noqa: SIM115
            except OSError as e:
                if _winerror(e) not in _LOCKED_WINERROR:
                    raise
                if wait is None:
                    raise MatfitError(ErrorCode.INVALID_STATE,
                                      f"다른 프로그램이 파일을 열고 있어 읽지 못함: {self._rel(path)}") from e
                self._sleep(wait)
        raise AssertionError("unreachable")

    def file_sha(self, path: str) -> str:
        """파일 sha256(8 MiB 단위로 읽음). 긴 경로(`_long`)·잠긴 파일 재시도는 복사와 같다. 읽지 못하면 OSError 또는
        INVALID_STATE(잠김) — v2 검사는 이것을 검사 실패로 본다(건너뛰지 않음)."""
        h = hashlib.sha256()
        with self._open_locked(path) as f:
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()

    def copy_file(self, src: str, dst: str, *, link: bool, cancel: Callable[[], bool] | None = None,
                  on_bytes: Callable[[int], None] | None = None) -> Literal["linked", "copied"]:
        """한 파일 복사. link면 하드링크를 먼저 시도하고, 안 되면(EXDEV·EPERM·ENOTSUP·EMLINK, winerror 17·1·50·1142) 복사.
        지원하지 않는 종류면 그 뒤로 링크를 그만 시도하고 경고 한 번. 복사는 8 MiB 단위, 단위마다 `cancel`을 본다
        (참이면 CANCELLED). mtime·속성은 copystat으로 유지한다."""
        self._guard(dst)
        os.makedirs(_long(os.path.dirname(os.path.abspath(dst))), exist_ok=True)
        if link and self._link_ok:
            try:
                os.link(_long(os.path.abspath(src)), _long(os.path.abspath(dst)))
                if on_bytes is not None:
                    on_bytes(os.stat(_long(os.path.abspath(src))).st_size)
                return "linked"
            except OSError as e:
                w, n = _winerror(e), e.errno
                if w in _LINK_UNSUPPORTED_WINERROR or (w is None and n in _LINK_UNSUPPORTED_ERRNO):
                    self._link_ok = False
                    self._warnings.append(f"하드링크를 쓸 수 없는 위치라 runs/ 파일을 복사한다({e.strerror or e})")
                elif not (w in _LINK_FALLBACK_WINERROR or n in _LINK_FALLBACK_ERRNO):
                    raise
        with self._open_locked(src) as fin, open(_long(os.path.abspath(dst)), "wb") as fout:
            while True:
                if cancel is not None and cancel():
                    raise MatfitError(ErrorCode.CANCELLED, "변환을 취소했다(원본은 그대로)")
                chunk = fin.read(CHUNK)
                if not chunk:
                    break
                fout.write(chunk)
                if on_bytes is not None:
                    on_bytes(len(chunk))
        shutil.copystat(_long(os.path.abspath(src)), _long(os.path.abspath(dst)))
        return "copied"

    def copy_sqlite(self, src_db: str, dst_db: str) -> None:
        """db + `-wal` 바이트를 앞뒤 sha가 같을 때까지 최대 3회(0.5 s 간격) 읽어 사본에 쓰고, 사본에서
        `wal_checkpoint(TRUNCATE)` → `integrity_check`. `-shm`은 건너뛴다."""
        self._guard(dst_db)
        wal = src_db + "-wal"

        def read() -> tuple[bytes, bytes | None]:
            db = self._read_locked(src_db)
            w = self._read_locked(wal) if os.path.isfile(_long(os.path.abspath(wal))) else None
            return db, w

        got: tuple[bytes, bytes | None] | None = None
        for i in range(_SQLITE_TRIES):
            a = read()
            b = read()
            if _sha(a[0]) == _sha(b[0]) and (a[1] is None) == (b[1] is None) and \
                    (a[1] is None or _sha(a[1]) == _sha(b[1] or b"")):
                got = b
                break
            if i + 1 < _SQLITE_TRIES:
                self._sleep(_SQLITE_WAIT_S)
        if got is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "원본 실행 기록을 다른 프로그램이 쓰는 중 — 이전 버전을 닫고 다시")
        os.makedirs(_long(os.path.dirname(os.path.abspath(dst_db))), exist_ok=True)
        with open(_long(os.path.abspath(dst_db)), "wb") as f:
            f.write(got[0])
        if got[1] is not None:
            self._guard(dst_db + "-wal")
            with open(_long(os.path.abspath(dst_db + "-wal")), "wb") as f:
                f.write(got[1])
        try:
            con = sqlite3.connect(dst_db, isolation_level=None)
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                row = con.execute("PRAGMA integrity_check").fetchone()
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            raise MatfitError(ErrorCode.INVALID_STATE, f"실행 기록 사본이 깨졌다: {e}") from e
        if row is None or str(row[0]).lower() != "ok":
            raise MatfitError(ErrorCode.INVALID_STATE, f"실행 기록 사본이 깨졌다: {row[0] if row else '-'}")

    def cancel_runs(self, dst_db: str, run_ids: Sequence[str], detail: str) -> tuple[str, ...]:
        """사본 실행 기록에서 끝나지 않은 실행을 CANCELLED로(`SqliteRunStore.cancel_for_migration`). 바꾼 ID."""
        from ap_pkg_matfit.infrastructure.storage.sqlite_runs import SqliteRunStore

        self._guard(dst_db)
        if not run_ids or not os.path.isfile(dst_db):
            return ()
        store = SqliteRunStore(Path(dst_db), _SystemClock())
        out = []
        try:
            for rid in run_ids:
                try:
                    if store.cancel_for_migration(rid, detail):
                        out.append(rid)
                except MatfitError as e:
                    if e.code != ErrorCode.NOT_FOUND:
                        raise
            store._connect().execute("PRAGMA wal_checkpoint(TRUNCATE)")   # noqa: SLF001 - 사본만
        finally:
            store.close()
        return tuple(out)

    def move(self, src: str, dst: str) -> None:
        """tmp 안에서 옮기기(v1 항목 → 기록 폴더). 막 복사한 파일을 백신·색인기가 잡고 있으면(PermissionError·winerror
        5/32) `rename_dir`과 같은 백오프(0.1 s부터 2배씩, 합계 15 s)로 재시도하고, 그래도 안 되면 INVALID_STATE."""
        self._guard(src)
        self._guard(dst)
        os.makedirs(_long(os.path.dirname(os.path.abspath(dst))), exist_ok=True)
        backoff = _Backoff(self._sleep)
        while True:
            try:
                os.replace(_long(os.path.abspath(src)), _long(os.path.abspath(dst)))
                return
            except OSError as e:
                if not _busy(e):
                    raise
                if not backoff.next():
                    raise MatfitError(ErrorCode.INVALID_STATE, "복사본 안 항목을 옮기지 못함(백신·탐색기가 잡고 있을 수 "
                                                               f"있음): {_inner_rel(src, dst)}") from e

    def rename_dir(self, src: str, dst: str) -> None:
        """tmp → 대상. 대상이 있으면 INVALID_STATE(detail exists). PermissionError·winerror 5/32는 0.1 s부터 2배씩
        합계 15 s까지 재시도하고, 그래도 안 되면 INVALID_STATE."""
        self._guard(src)
        self._guard(dst)
        backoff = _Backoff(self._sleep)
        while True:
            if self.exists(dst):
                raise MatfitError(ErrorCode.INVALID_STATE, f"대상 폴더가 이미 있다: {dst}", detail=(("exists", dst),))
            try:
                os.rename(_long(os.path.abspath(src)), _long(os.path.abspath(dst)))
                return
            except OSError as e:
                if isinstance(e, (FileExistsError, IsADirectoryError)) or e.errno in (errno.ENOTEMPTY, errno.EEXIST):
                    raise MatfitError(ErrorCode.INVALID_STATE, f"대상 폴더가 이미 있다: {dst}",
                                      detail=(("exists", dst),)) from e
                if not _busy(e):
                    raise
                if not backoff.next():
                    raise MatfitError(ErrorCode.INVALID_STATE,
                                      "복사본 폴더 이름을 바꾸지 못함(백신·탐색기가 잡고 있을 수 있음)") from e

    def remove_tree(self, root: str) -> None:
        """폴더 트리 지우기: 읽기 전용을 풀고 0.1·0.2·0.4 s로 재시도. 그래도 안 되면 마지막 OSError."""
        self._guard(root)
        target = _long(os.path.abspath(root))
        if not os.path.lexists(target):
            return

        def onexc(fn, path, _exc):  # noqa: ANN001, ANN202
            try:
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
                parent = os.path.dirname(path)
                if parent:
                    os.chmod(parent, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            except OSError:
                pass
            fn(path)

        last: OSError | None = None
        for wait in (*_RM_WAITS, None):
            try:
                if sys.version_info >= (3, 12):
                    shutil.rmtree(target, onexc=onexc)
                else:  # pragma: no cover - 3.11
                    shutil.rmtree(target, onerror=onexc)  # noqa: B026
                return
            except FileNotFoundError:
                if not os.path.lexists(target):
                    return
            except OSError as e:
                last = e
            if wait is None:
                break
            self._sleep(wait)
        if last is not None:
            raise last


__all__ = ["LocalTreeCopier", "MARKER", "CHUNK", "_long"]
