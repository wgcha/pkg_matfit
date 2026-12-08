"""WorkerLauncher·WorkerPresence 구현: 프로젝트 worker를 분리된 자식 프로세스로 띄우고 세대·heartbeat로 하나만 유지한다.

등록부는 `<project>/.runtime/worker.sqlite3`의 단일 행이다. 살아 있음 = 상태가 starting/running이고
heartbeat가 `stale_s` 안이며(PID를 알면) 그 프로세스가 실제로 살아 있음. 예약·등록은 `BEGIN IMMEDIATE`로 직렬화한다.
자식 명령: 개발 환경은 `python -m ap_pkg_matfit worker --project ROOT --generation N`,
PyInstaller exe(`sys.frozen`)는 `<exe> worker ...`(같은 exe의 하위명령). Windows에서는 DETACHED_PROCESS |
CREATE_NEW_PROCESS_GROUP(가능하면 CREATE_BREAKAWAY_FROM_JOB)로 띄워 UI 종료 뒤에도 남는다.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS worker(
  id INTEGER PRIMARY KEY CHECK (id = 1), generation INTEGER NOT NULL, pid INTEGER, state TEXT NOT NULL,
  heartbeat_utc TEXT NOT NULL, started_utc TEXT NOT NULL);
"""
_LIVE_STATES = ("starting", "running")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def pid_alive(pid: int | None) -> bool:
    """PID의 프로세스가 아직 실행 중인지(Windows: OpenProcess + GetExitCodeProcess)."""
    if pid is None or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5  # ACCESS_DENIED: 존재하지만 다른 사용자 소유
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@dataclass(frozen=True, slots=True)
class WorkerRecord:
    generation: int
    pid: int | None
    state: str
    heartbeat_utc: str
    started_utc: str


class WorkerRegistry:
    """프로젝트당 worker 하나를 보장하는 등록부(WorkerPresence 구현)."""

    def __init__(self, project_root: Path, stale_s: float = 15.0) -> None:
        self.db_path = Path(project_root) / ".runtime" / "worker.sqlite3"
        self.stale_s = float(stale_s)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA busy_timeout=30000")
            con.executescript(_SCHEMA)
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        finally:
            con.close()

    @staticmethod
    def _record(row: sqlite3.Row | None) -> WorkerRecord | None:
        if row is None:
            return None
        return WorkerRecord(row["generation"], row["pid"], row["state"], row["heartbeat_utc"], row["started_utc"])

    def _is_alive(self, rec: WorkerRecord | None, now: datetime) -> bool:
        if rec is None or rec.state not in _LIVE_STATES:
            return False
        if (now - _parse(rec.heartbeat_utc)).total_seconds() > self.stale_s:
            return False
        if rec.pid is None:
            return rec.state == "starting"  # 예약 직후 PID 기록 전
        return pid_alive(rec.pid)

    def _row(self, con: sqlite3.Connection) -> WorkerRecord | None:
        return self._record(con.execute("SELECT * FROM worker WHERE id=1").fetchone())

    def _take(self, con: sqlite3.Connection, prev: WorkerRecord | None, pid: int | None, state: str,
              now: datetime) -> int:
        gen = (prev.generation if prev else 0) + 1
        con.execute("INSERT OR REPLACE INTO worker(id, generation, pid, state, heartbeat_utc, started_utc) "
                    "VALUES (1, ?, ?, ?, ?, ?)", (gen, pid, state, _iso(now), _iso(now)))
        return gen

    # ---- 조회
    def current(self) -> WorkerRecord | None:
        with self._tx() as con:
            return self._row(con)

    def live(self) -> WorkerRecord | None:
        """살아 있는 worker의 기록(없으면 None)."""
        with self._tx() as con:
            rec = self._row(con)
            return rec if self._is_alive(rec, _now()) else None

    # ---- launcher 쪽
    def reserve(self) -> int | None:
        """살아 있는 worker가 없으면 새 세대를 `starting`으로 예약해 돌려준다(있으면 None)."""
        with self._tx() as con:
            rec = self._row(con)
            now = _now()
            if self._is_alive(rec, now):
                return None
            return self._take(con, rec, None, "starting", now)

    def set_pid(self, generation: int, pid: int) -> None:
        with self._tx() as con:
            con.execute("UPDATE worker SET pid=? WHERE id=1 AND generation=? AND pid IS NULL", (pid, generation))

    def abandon(self, generation: int) -> None:
        with self._tx() as con:
            con.execute("UPDATE worker SET state='failed' WHERE id=1 AND generation=?", (generation,))

    # ---- worker 쪽 (WorkerPresence)
    def register(self, generation: int | None) -> int | None:
        pid = os.getpid()
        with self._tx() as con:
            rec = self._row(con)
            now = _now()
            if generation is not None:
                if rec is None or rec.generation != generation or rec.state not in _LIVE_STATES:
                    return None
                con.execute("UPDATE worker SET pid=?, state='running', heartbeat_utc=? WHERE id=1", (pid, _iso(now)))
                return generation
            if self._is_alive(rec, now):
                return None
            return self._take(con, rec, pid, "running", now)

    def beat(self, generation: int) -> bool:
        with self._tx() as con:
            cur = con.execute("UPDATE worker SET heartbeat_utc=? WHERE id=1 AND generation=? AND pid=?",
                              (_iso(_now()), generation, os.getpid()))
            return cur.rowcount == 1

    def release(self, generation: int) -> None:
        with self._tx() as con:
            con.execute("UPDATE worker SET state='stopped', heartbeat_utc=? WHERE id=1 AND generation=? AND pid=?",
                        (_iso(_now()), generation, os.getpid()))


def worker_command(project_root: str, generation: int, profile: str | None = None,
                   poll_interval_s: float | None = None, max_idle_s: float | None = None) -> list[str]:
    """자식 worker 명령줄. 패키징 exe면 같은 exe의 `worker` 하위명령, 아니면 `python -m ap_pkg_matfit worker`."""
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "worker"]
    else:
        cmd = [sys.executable, "-m", "ap_pkg_matfit", "worker"]
    cmd += ["--project", str(project_root), "--generation", str(generation)]
    if profile:
        cmd += ["--profile", profile]
    if poll_interval_s is not None:
        cmd += ["--poll-interval", repr(float(poll_interval_s))]
    if max_idle_s is not None:
        cmd += ["--max-idle", repr(float(max_idle_s))]
    return cmd


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        # PyInstaller onefile: 자식이 부모의 임시 압축 해제 폴더를 공유하지 않고 독립 실행하게 한다.
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    else:
        src = str(Path(__file__).resolve().parents[3])  # .../src (설치 안 된 개발 트리에서도 -m 가능)
        env["PYTHONPATH"] = os.pathsep.join(p for p in (src, env.get("PYTHONPATH", "")) if p)
    return env


def _spawn(cmd: Sequence[str], cwd: Path, log_path: Path) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log:
        kwargs: dict = dict(cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True,
                            env=_child_env())
        if os.name == "nt":
            base = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            try:  # 부모가 Job Object 안에 있어도(터미널·IDE) UI 종료와 함께 죽지 않게
                p = subprocess.Popen(list(cmd), creationflags=base | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kwargs)
            except OSError:
                p = subprocess.Popen(list(cmd), creationflags=base, **kwargs)
        else:
            p = subprocess.Popen(list(cmd), start_new_session=True, **kwargs)
    return p.pid


class LocalWorkerLauncher:
    """WorkerLauncher 구현(로컬 머신의 분리된 자식 프로세스)."""

    def __init__(self, project_root: Path, profile: str | None = None, poll_interval_s: float | None = None,
                 max_idle_s: float | None = None, stale_s: float = 15.0) -> None:
        self.project_root = Path(project_root).resolve()
        self.profile = profile
        self.poll_interval_s = poll_interval_s
        self.max_idle_s = max_idle_s
        self.registry = WorkerRegistry(self.project_root, stale_s)

    def _registry_for(self, project_root: str) -> WorkerRegistry:
        root = Path(project_root).resolve() if project_root else self.project_root
        return self.registry if root == self.project_root else WorkerRegistry(root, self.registry.stale_s)

    def launch(self, project_root: str) -> None:
        root = Path(project_root).resolve() if project_root else self.project_root
        reg = self._registry_for(str(root))
        gen = reg.reserve()
        if gen is None:
            return  # 이미 살아 있는 worker(또는 시작 중인 예약)가 있다
        cmd = worker_command(str(root), gen, self.profile, self.poll_interval_s, self.max_idle_s)
        try:
            pid = _spawn(cmd, root, root / ".runtime" / "worker.log")
        except OSError as e:
            reg.abandon(gen)
            raise MatfitError(ErrorCode.INTERNAL, f"worker 프로세스 시작 실패: {e}") from e
        reg.set_pid(gen, pid)

    def wait_until_registered(self, timeout_s: float = 30.0) -> WorkerRecord | None:
        """(진단·시험용) 자식이 스스로 등록(state=running)할 때까지 기다린다."""
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            rec = self.registry.current()
            if rec is not None and rec.state == "running":
                return rec
            time.sleep(0.1)
        return None
