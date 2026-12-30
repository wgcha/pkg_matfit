"""SQLite RunStore (`.runtime/runs.sqlite3`): 실행·잡·이벤트·체크포인트 포인터, 세대 번호 펜싱.

DTO는 Application이 직접 쓰므로 `application.ports`에 정의하고 여기서 다시 내보낸다.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Sequence

from ap_pkg_matfit.application.events import MessageCode, NewEvent, RunEvent, RunStatus, TERMINAL
from ap_pkg_matfit.application.ports import (
    CheckpointPointer, Claim, Clock, JobRecord, JobState, RunState, RunSummary, RunUpdate,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.labels import internal_error

__all__ = ["SqliteRunStore", "JobRecord", "CheckpointPointer", "RunUpdate", "RunState", "RunSummary", "Claim"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  run_id TEXT PRIMARY KEY, plan_hash TEXT NOT NULL, input_fingerprint TEXT NOT NULL, parent_run_id TEXT,
  status TEXT NOT NULL, approval_state TEXT NOT NULL DEFAULT 'none', generation INTEGER NOT NULL DEFAULT 0,
  owner TEXT, heartbeat_utc TEXT, lease_expires_utc TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
  last_checkpoint_seq INTEGER, error_code TEXT, created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL,
  created_order INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
  run_id TEXT NOT NULL, job_id TEXT NOT NULL, stage_id TEXT NOT NULL, candidate_id TEXT, case_id TEXT NOT NULL,
  state TEXT NOT NULL, attempt INTEGER NOT NULL, input_fingerprint TEXT NOT NULL, pid INTEGER,
  started_utc TEXT, finished_utc TEXT, result_path TEXT, result_sha256 TEXT, error_code TEXT,
  PRIMARY KEY(run_id, job_id));
CREATE TABLE IF NOT EXISTS events(
  run_id TEXT NOT NULL, seq INTEGER NOT NULL, time_utc TEXT NOT NULL, stage_id TEXT, job_id TEXT,
  state TEXT NOT NULL, done_count INTEGER NOT NULL, planned_count INTEGER, message_code TEXT NOT NULL,
  detail TEXT NOT NULL, PRIMARY KEY(run_id, seq));
CREATE TABLE IF NOT EXISTS checkpoints(
  run_id TEXT NOT NULL, seq INTEGER NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL, created_utc TEXT NOT NULL,
  PRIMARY KEY(run_id, seq));
"""
_ACTIVE = (RunStatus.RUNNING.value, RunStatus.WAITING_LICENSE.value)
# 소유 작업자 없이 머무는 상태: 커밋 때 owner·lease를 비운다(awaiting_lock은 claim_next가 집지 않는다)
_UNOWNED = TERMINAL | {RunStatus.AWAITING_LOCK}


def _parse(ts: str) -> datetime:
    s = ts[:-1] if ts.endswith("Z") else ts
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class SqliteRunStore:  # RunStore
    def __init__(self, db_path: Path, clock: Clock, lease_s: float = 60.0) -> None:
        self._path = Path(db_path)
        self._clock = clock
        self._lease_s = float(lease_s)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._connect().executescript(_SCHEMA)

    # -------------------------------------------------------------- 내부

    def _connect(self) -> sqlite3.Connection:
        """스레드별 연결 하나를 재사용한다(UI 폴링 스레드와 작업자 스레드가 연결을 공유하지 않게)."""
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(self._path, timeout=30.0, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=FULL")
            self._local.con = con
        return con

    def close(self) -> None:
        con = getattr(self._local, "con", None)
        if con is not None:
            con.close()
            self._local.con = None

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        con = self._connect()
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")

    def _now(self) -> str:
        return _iso(_parse(self._clock.now_utc()))

    def _lease(self, now: str) -> str:
        return _iso(_parse(now) + timedelta(seconds=self._lease_s))

    @staticmethod
    def _row(con: sqlite3.Connection, run_id: str) -> sqlite3.Row:
        row = con.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"실행 없음: {run_id}")
        return row

    @staticmethod
    def _add_events(con: sqlite3.Connection, run_id: str, now: str, events: Sequence[NewEvent]) -> None:
        if not events:
            return
        seq = con.execute("SELECT COALESCE(MAX(seq), 0) FROM events WHERE run_id=?", (run_id,)).fetchone()[0]
        for ev in events:
            seq += 1
            con.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (run_id, seq, now, ev.stage_id, ev.job_id, ev.state, int(ev.done_count),
                         ev.planned_count, str(ev.message_code), ev.detail))

    # -------------------------------------------------------------- RunStore

    def create_run(self, run_id: str, plan_hash: str, input_fingerprint: str, parent_run_id: str | None) -> None:
        now = self._now()
        with self._tx() as con:
            if con.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone():
                raise MatfitError(ErrorCode.INVALID_STATE, f"이미 있는 실행: {run_id}")
            order = con.execute("SELECT COALESCE(MAX(created_order), 0) + 1 FROM runs").fetchone()[0]
            con.execute(
                "INSERT INTO runs(run_id, plan_hash, input_fingerprint, parent_run_id, status, created_utc, "
                "updated_utc, created_order) VALUES(?,?,?,?,?,?,?,?)",
                (run_id, plan_hash, input_fingerprint, parent_run_id, RunStatus.QUEUED.value, now, now, order))
            self._add_events(con, run_id, now, (NewEvent(None, None, "queued", 0, None, MessageCode.RUN_QUEUED),))

    def claim_next(self, worker_id: str) -> Claim | None:
        now = self._now()
        with self._tx() as con:
            rows = con.execute(
                "SELECT run_id, status, generation, lease_expires_utc FROM runs "
                "WHERE status=? OR (status IN (?,?) AND (lease_expires_utc IS NULL OR lease_expires_utc < ?)) "
                "ORDER BY created_order LIMIT 1",
                (RunStatus.QUEUED.value, *_ACTIVE, now)).fetchall()
            if not rows:
                return None
            row = rows[0]
            run_id = row["run_id"]
            if row["status"] in _ACTIVE:
                self._add_events(con, run_id, now, (NewEvent(
                    None, None, RunStatus.INTERRUPTED.value, 0, None, MessageCode.RUN_INTERRUPTED,
                    "lease expired"),))
            gen = int(row["generation"]) + 1
            con.execute("UPDATE runs SET status=?, generation=?, owner=?, heartbeat_utc=?, lease_expires_utc=?, "
                        "updated_utc=? WHERE run_id=?",
                        (RunStatus.RUNNING.value, gen, worker_id, now, self._lease(now), now, run_id))
            return Claim(run_id, gen)

    def queue_state(self) -> tuple[str | None, tuple[str, ...]]:
        """(다음에 claim될 대기 실행 ID 또는 None, lease가 살아 있는 실행 중 실행 ID들) — 보조 실행 프로세스를 띄울지
        판단용(단계 37). 쓰기 없이 읽기만 한다."""
        now = self._now()
        con = self._connect()
        head = con.execute("SELECT run_id FROM runs WHERE status=? ORDER BY created_order LIMIT 1",
                           (RunStatus.QUEUED.value,)).fetchone()
        active = con.execute("SELECT run_id FROM runs WHERE status IN (?,?) AND lease_expires_utc >= ? "
                             "ORDER BY created_order", (*_ACTIVE, now)).fetchall()
        return (head["run_id"] if head else None), tuple(r["run_id"] for r in active)

    def heartbeat(self, claim: Claim) -> None:
        now = self._now()
        with self._tx() as con:
            row = self._row(con, claim.run_id)
            if int(row["generation"]) != claim.generation:
                raise MatfitError(ErrorCode.STALE_WORKER, internal_error(f"세대 불일치: {claim.generation} != {row['generation']}"))
            con.execute("UPDATE runs SET heartbeat_utc=?, lease_expires_utc=? WHERE run_id=?",
                        (now, self._lease(now), claim.run_id))

    def commit(self, run_id: str, update: RunUpdate) -> None:
        now = self._now()
        with self._tx() as con:
            row = self._row(con, run_id)
            if int(row["generation"]) != update.expected_generation:
                raise MatfitError(ErrorCode.STALE_WORKER,
                                  internal_error(f"세대 불일치: {update.expected_generation} != {row['generation']}"))
            for j in update.jobs:
                started = now if j.state == JobState.STARTING else None
                finished = now if j.state in (JobState.FINISHED, JobState.FAILED, JobState.CANCELLED) else None
                con.execute(
                    "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id, job_id) DO UPDATE SET "
                    "stage_id=excluded.stage_id, candidate_id=excluded.candidate_id, case_id=excluded.case_id, "
                    "state=excluded.state, attempt=excluded.attempt, input_fingerprint=excluded.input_fingerprint, "
                    "pid=excluded.pid, started_utc=COALESCE(excluded.started_utc, jobs.started_utc), "
                    "finished_utc=excluded.finished_utc, result_path=excluded.result_path, "
                    "result_sha256=excluded.result_sha256, error_code=excluded.error_code",
                    (run_id, j.job_id, j.stage_id, j.candidate_id, j.case_id, str(j.state), j.attempt,
                     j.input_fingerprint, j.pid, started, finished, j.result_path, j.result_sha256, j.error_code))
            if update.checkpoint is not None:
                cp = update.checkpoint
                con.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?)", (run_id, cp.seq, cp.path, cp.sha256, now))
                con.execute("UPDATE runs SET last_checkpoint_seq=? WHERE run_id=?", (cp.seq, run_id))
            self._add_events(con, run_id, now, update.events)
            sets, args = ["updated_utc=?"], [now]
            if update.status is not None:
                sets.append("status=?")
                args.append(update.status.value)
            final = update.status or RunStatus(row["status"])
            if final in _UNOWNED:
                sets += ["owner=NULL", "lease_expires_utc=NULL"]
            elif row["owner"] is not None:  # 소유 작업자의 커밋은 heartbeat를 겸한다
                sets += ["heartbeat_utc=?", "lease_expires_utc=?"]
                args += [now, self._lease(now)]
            if update.error_code is not None:
                sets.append("error_code=?")
                args.append(update.error_code)
            if update.approval_state is not None:
                sets.append("approval_state=?")
                args.append(update.approval_state)
            con.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id=?", (*args, run_id))

    def load(self, run_id: str) -> RunState:
        con = self._connect()
        row = self._row(con, run_id)
        jobs = tuple(JobRecord(
            r["job_id"], r["stage_id"], r["candidate_id"], r["case_id"], JobState(r["state"]), r["attempt"],
            r["input_fingerprint"], r["pid"], r["result_path"], r["result_sha256"], r["error_code"])
            for r in con.execute("SELECT * FROM jobs WHERE run_id=? ORDER BY job_id", (run_id,)))
        cp = None
        if row["last_checkpoint_seq"] is not None:
            c = con.execute("SELECT * FROM checkpoints WHERE run_id=? AND seq=?",
                            (run_id, row["last_checkpoint_seq"])).fetchone()
            cp = CheckpointPointer(c["seq"], c["path"], c["sha256"])
        return RunState(run_id, RunStatus(row["status"]), row["plan_hash"], int(row["generation"]),
                        row["owner"], row["heartbeat_utc"], bool(row["cancel_requested"]), cp, jobs,
                        row["approval_state"], row["error_code"])

    def _summary(self, con: sqlite3.Connection, row: sqlite3.Row) -> RunSummary:
        ev = con.execute("SELECT * FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1", (row["run_id"],)).fetchone()
        stage = con.execute("SELECT stage_id FROM events WHERE run_id=? AND stage_id IS NOT NULL "
                            "ORDER BY seq DESC LIMIT 1", (row["run_id"],)).fetchone()
        return RunSummary(
            run_id=row["run_id"], status=RunStatus(row["status"]), approval_state=row["approval_state"],
            stage_id=stage["stage_id"] if stage else None, done_count=ev["done_count"] if ev else 0,
            planned_count=ev["planned_count"] if ev else None, last_seq=ev["seq"] if ev else 0,
            error_code=row["error_code"], updated_utc=row["updated_utc"])

    def summary(self, run_id: str) -> RunSummary:
        con = self._connect()
        return self._summary(con, self._row(con, run_id))

    def list_runs(self) -> Sequence[RunSummary]:
        con = self._connect()
        return [self._summary(con, r) for r in con.execute("SELECT * FROM runs ORDER BY created_order")]

    def events(self, run_id: str, after_seq: int, limit: int = 1000) -> list[RunEvent]:
        con = self._connect()
        self._row(con, run_id)
        return [RunEvent(r["run_id"], r["seq"], r["time_utc"], r["stage_id"], r["job_id"], r["state"],
                         r["done_count"], r["planned_count"], MessageCode(r["message_code"]), r["detail"])
                for r in con.execute("SELECT * FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                                     (run_id, int(after_seq), int(limit)))]

    def request_cancel(self, run_id: str) -> RunStatus:
        now = self._now()
        with self._tx() as con:
            row = self._row(con, run_id)
            status = RunStatus(row["status"])
            if status in (RunStatus.QUEUED, RunStatus.INTERRUPTED, RunStatus.AWAITING_LOCK):
                con.execute("UPDATE runs SET status=?, cancel_requested=1, error_code=?, owner=NULL, "
                            "lease_expires_utc=NULL, updated_utc=? WHERE run_id=?",
                            (RunStatus.CANCELLED.value, str(ErrorCode.CANCELLED), now, run_id))
                self._add_events(con, run_id, now, (NewEvent(None, None, "cancelled", 0, None,
                                                             MessageCode.RUN_CANCELLED),))
                return RunStatus.CANCELLED
            if status in TERMINAL:
                return status
            con.execute("UPDATE runs SET cancel_requested=1, updated_utc=? WHERE run_id=?", (now, run_id))
            return status

    def cancel_for_migration(self, run_id: str, detail: str) -> bool:
        """v1 변환 사본에서만 쓴다(단계 18 D3 §2.3): 종료 상태가 아닌 실행(queued·interrupted·awaiting_lock·running·
        waiting_license, 리스와 무관)을 CANCELLED로 바꾸고 RUN_CANCELLED 이벤트(detail)를 남긴다. `request_cancel`은
        RUNNING을 끝내지 못해(소유 작업자가 끝낸다) 따로 둔다. 바꿨으면 True, 이미 끝난 실행이면 False."""
        now = self._now()
        with self._tx() as con:
            row = self._row(con, run_id)
            if RunStatus(row["status"]) in TERMINAL:
                return False
            con.execute("UPDATE runs SET status=?, cancel_requested=1, error_code=?, owner=NULL, "
                        "lease_expires_utc=NULL, updated_utc=? WHERE run_id=?",
                        (RunStatus.CANCELLED.value, str(ErrorCode.CANCELLED), now, run_id))
            self._add_events(con, run_id, now, (NewEvent(None, None, "cancelled", 0, None,
                                                         MessageCode.RUN_CANCELLED, detail),))
            return True

    def requeue(self, run_id: str) -> None:
        now = self._now()
        with self._tx() as con:
            row = self._row(con, run_id)
            con.execute("UPDATE runs SET status=?, generation=?, owner=NULL, lease_expires_utc=NULL, error_code=NULL, "
                        "cancel_requested=0, updated_utc=? WHERE run_id=?",
                        (RunStatus.QUEUED.value, int(row["generation"]) + 1, now, run_id))
            self._add_events(con, run_id, now, (NewEvent(None, None, "queued", 0, None, MessageCode.RUN_QUEUED,
                                                         "resume"),))
