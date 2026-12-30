"""PC 전체의 동시 해석 자리(JobSlots 구현, 단계 37).

같은 PC의 여러 실행(한 프로젝트의 최적화·가상검증, 다른 프로젝트의 실행)이 솔버 실행 설정마다 '최대 동시 작업 수'를
나눠 쓰게 한다. 자리 기록은 이 PC의 로컬 데이터 폴더(`%LOCALAPPDATA%\\ap_pkg_matfit`, 지워도 되는 상태)의
`job_slots.sqlite3` 한 표(`slots`)이고 행 하나 = 도는 잡 하나다.

- 잡기: `BEGIN IMMEDIATE`로 직렬화해 만료된 행과 이 PC에서 죽은 프로세스의 행을 지운 뒤, 그 키의 행 수가 한도보다 작으면
  넣는다. 프로세스가 강제 종료돼도 자리는 만료(`ttl_s`) 또는 PID 확인으로 풀린다.
- 기록을 열 수 없으면(권한·디스크 등) 자리를 막지 않고 허락한다(`broken`에 까닭). 계산을 멈추는 것보다 실행마다의
  동시 작업 수만 지키는 예전 동작으로 돌아가는 편이 낫다.
"""
from __future__ import annotations

import os
import socket
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, Sequence

from .local_worker import pid_alive

SLOTS_DB_NAME = "job_slots.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS slots(
  holder TEXT PRIMARY KEY, key TEXT NOT NULL, host TEXT NOT NULL, pid INTEGER NOT NULL, expires REAL NOT NULL);
CREATE INDEX IF NOT EXISTS slots_key ON slots(key);
"""


class SqliteJobSlots:  # JobSlots
    def __init__(self, db_path: Path, now: Callable[[], float] = time.time,
                 alive: Callable[[int], bool] = pid_alive) -> None:
        self.db_path = Path(db_path)
        self._now = now
        self._alive = alive
        self._host = socket.gethostname()
        self.broken = ""             # 기록을 쓰지 못한 마지막 까닭(비면 정상)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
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

    def _sweep(self, con: sqlite3.Connection) -> None:
        """만료된 자리와, 이 PC에서 이미 끝난 프로세스가 쥔 자리를 지운다."""
        con.execute("DELETE FROM slots WHERE expires < ?", (self._now(),))
        me = os.getpid()
        dead = [h for h, pid in con.execute("SELECT holder, pid FROM slots WHERE host=?", (self._host,))
                if pid != me and not self._alive(pid)]
        con.executemany("DELETE FROM slots WHERE holder=?", [(h,) for h in dead])

    def acquire(self, key: str, limit: int, holder: str, ttl_s: float, force: bool = False) -> bool:
        try:
            with self._tx() as con:
                self._sweep(con)
                until = self._now() + float(ttl_s)
                if con.execute("UPDATE slots SET expires=?, pid=?, host=? WHERE holder=?",
                               (until, os.getpid(), self._host, holder)).rowcount:
                    return True
                used = con.execute("SELECT COUNT(*) FROM slots WHERE key=?", (key,)).fetchone()[0]
                if used >= max(1, int(limit)) and not force:
                    return False
                con.execute("INSERT INTO slots(holder, key, host, pid, expires) VALUES(?,?,?,?,?)",
                            (holder, key, self._host, os.getpid(), until))
                return True
        except (sqlite3.Error, OSError) as e:
            self.broken = f"{type(e).__name__}: {e}"
            return True

    def renew(self, key: str, holders: Sequence[str], ttl_s: float) -> None:
        if not holders:
            return
        try:
            with self._tx() as con:
                until = self._now() + float(ttl_s)
                for h in holders:   # 만료로 지워진 자리(쥔 쪽이 오래 막혀 있던 경우)는 다시 넣는다: 잡은 아직 돈다
                    con.execute("INSERT INTO slots(holder, key, host, pid, expires) VALUES(?,?,?,?,?) "
                                "ON CONFLICT(holder) DO UPDATE SET expires=excluded.expires",
                                (h, key, self._host, os.getpid(), until))
        except (sqlite3.Error, OSError) as e:
            self.broken = f"{type(e).__name__}: {e}"

    def release(self, holder: str) -> None:
        try:
            with self._tx() as con:
                con.execute("DELETE FROM slots WHERE holder=?", (holder,))
        except (sqlite3.Error, OSError) as e:
            self.broken = f"{type(e).__name__}: {e}"

    def in_use(self, key: str) -> list[str]:
        """(진단·시험용) 그 키의 자리를 쥔 잡 id, 만료·죽은 프로세스 자리는 지운 뒤."""
        with self._tx() as con:
            self._sweep(con)
            return [h for (h,) in con.execute("SELECT holder FROM slots WHERE key=? ORDER BY holder", (key,))]
