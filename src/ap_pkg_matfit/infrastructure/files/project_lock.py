"""프로젝트 잠금(`ProjectLock` 구현, 단계 20 A2 §9.6.1): `<root>/.runtime/project.lock`(또는 `rel`)을 OS 잠금으로 잡는다.

- POSIX `fcntl.flock(fd, LOCK_EX | LOCK_NB)`, Windows `msvcrt.locking(fd, LK_NBLCK, 1)`(바이트 0). 못 잡으면 50 ms마다
  다시 시도하고 `timeout_s`를 넘으면 `CONFLICT`(retryable, detail reason=lock_timeout).
- 같은 프로세스 안에서는 잠금 파일 경로마다 `threading.RLock` 하나와 깊이 계수를 공유한다: 같은 스레드의 중첩 hold는
  재진입(바깥 한 번만 OS 잠금), 다른 스레드는 RLock에서 기다린다(같은 시간 제한). 같은 프로젝트의 App이 둘이어도 같다.
- 잡은 뒤 `<잠금 파일>.json` = `{pid, label, since_utc}`를 원자적으로 쓴다(보고용 — 판정에는 쓰지 않는다). 잠금 파일은
  지우지 않는다. 프로세스가 죽으면 OS가 푼다.
- 사용자 설정 폴더의 예산 잠금(`agent/budget.lock`, §9.8.5)도 같은 클래스(`rel`만 다름).
"""
from __future__ import annotations

import errno
import json
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Iterator

from ap_pkg_matfit.application.ports import PROJECT_LOCK_REL
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from .replacing import attempts

RETRY_S = 0.05                   # OS 잠금 재시도 간격

if os.name == "nt":              # pragma: no cover - Windows 전용
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:     # BlockingIOError(EWOULDBLOCK·EAGAIN), 일부 플랫폼은 EACCES
            if isinstance(e, BlockingIOError) or e.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class _Shared:
    """한 잠금 파일의 프로세스 안 상태: 스레드 잠금, 중첩 깊이, OS 잠금을 잡은 fd."""

    def __init__(self) -> None:
        self.rlock = threading.RLock()
        self.depth = 0
        self.fd: int | None = None


_SHARED: dict[str, _Shared] = {}
_SHARED_GUARD = threading.Lock()


def _shared(path: Path) -> _Shared:
    key = os.path.normcase(os.path.abspath(path))
    with _SHARED_GUARD:
        st = _SHARED.get(key)
        if st is None:
            st = _SHARED[key] = _Shared()
        return st


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class OsProjectLock:  # ProjectLock
    def __init__(self, root: Path, label: str = "cli", rel: str = PROJECT_LOCK_REL) -> None:
        p = PurePosixPath(rel)
        if not rel or "\\" in rel or ":" in rel or p.is_absolute() or ".." in p.parts:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"잠금 파일은 루트 상대 POSIX 경로여야 한다: {rel!r}")
        self.root = Path(root)
        self.label = " ".join(str(label or "").split())[:40] or "unknown"
        self.path = str(p)
        self.file = self.root.joinpath(*p.parts)
        self.holder_file = self.file.with_name(self.file.name + ".json")
        self._st = _shared(self.file)

    # -------------------------------------------------------------- 보고

    def holder(self) -> str:
        """잡고 있는 곳 `label pid since_utc`(holder 파일, 못 읽으면 "")."""
        try:
            data = json.loads(self.holder_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        if not isinstance(data, dict):
            return ""
        return " ".join(str(data.get(k, "")) for k in ("label", "pid", "since_utc")).strip()

    def _write_holder(self) -> None:
        tmp = self.holder_file.with_name(f"{self.holder_file.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps({"pid": os.getpid(), "label": self.label, "since_utc": _now_utc()},
                                      ensure_ascii=False), encoding="utf-8")
            for attempt in attempts():
                with attempt:
                    os.replace(tmp, self.holder_file)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass

    def _timeout(self, waited: float) -> MatfitError:
        holder = self.holder()
        who = f" — 잡은 곳: {holder}" if holder else ""
        return MatfitError(ErrorCode.CONFLICT, f"잠금 대기 {waited:.1f} s 초과: {self.path}{who}", retryable=True,
                           detail=(("reason", "lock_timeout"), ("waited_s", f"{waited:.1f}"),
                                   ("lock_path", self.path), ("holder", holder)))

    # -------------------------------------------------------------- 잠금

    def _acquire_os(self, deadline: float, start: float) -> int:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.file, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            while not _try_lock(fd):
                if time.monotonic() >= deadline:
                    raise self._timeout(time.monotonic() - start)
                time.sleep(RETRY_S)
        except BaseException:
            os.close(fd)
            raise
        return fd

    @contextmanager
    def hold(self, timeout_s: float) -> Iterator[None]:
        start = time.monotonic()
        timeout = max(float(timeout_s), 0.0)
        deadline = start + timeout
        st = self._st
        if not st.rlock.acquire(timeout=timeout):       # 같은 프로세스의 다른 스레드가 잡고 있다
            raise self._timeout(time.monotonic() - start)
        try:
            if st.depth == 0:
                st.fd = self._acquire_os(deadline, start)
                self._write_holder()
            st.depth += 1
            try:
                yield
            finally:
                st.depth -= 1
                if st.depth == 0 and st.fd is not None:
                    fd, st.fd = st.fd, None
                    try:
                        _unlock(fd)
                    except OSError:
                        pass             # 닫으면 OS가 푼다
                    finally:
                        os.close(fd)
        finally:
            st.rlock.release()

    @property
    def held(self) -> bool:
        """이 프로세스가 지금 OS 잠금을 잡고 있는가(시험·진단용)."""
        return self._st.depth > 0
