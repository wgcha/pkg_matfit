"""단계 37: PC 전체의 동시 해석 자리(SqliteJobSlots) — 한도·놓기·연장·만료·죽은 프로세스·강제·기록 실패 시 허락."""
from __future__ import annotations

import os
import sqlite3
import socket

from ap_pkg_matfit.infrastructure.execution.job_slots import SLOTS_DB_NAME, SqliteJobSlots


class Now:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _slots(tmp_path, now=None, alive=lambda pid: True) -> SqliteJobSlots:
    return SqliteJobSlots(tmp_path / SLOTS_DB_NAME, now=now or Now(), alive=alive)


def test_limit_counts_per_key_and_release_frees(tmp_path):
    s = _slots(tmp_path)
    assert s.acquire("dyna", 2, "a", 60) and s.acquire("dyna", 2, "b", 60)
    assert not s.acquire("dyna", 2, "c", 60)                 # 한도 2를 다 씀
    assert s.acquire("hpc", 1, "x", 60)                      # 다른 솔버 실행 설정은 따로 센다
    assert s.acquire("dyna", 2, "a", 60)                     # 이미 쥔 자리: 연장만(새 자리 아님)
    assert s.in_use("dyna") == ["a", "b"]
    s.release("a")
    s.release("a")                                           # 없는 자리 놓기는 아무 일 없음
    assert s.acquire("dyna", 2, "c", 60) and s.in_use("dyna") == ["b", "c"]


def test_two_instances_share_one_file(tmp_path):
    """다른 실행·프로젝트(다른 프로세스)도 같은 파일을 연다 — 인스턴스가 달라도 한도를 함께 센다."""
    a, b = _slots(tmp_path), _slots(tmp_path)
    assert a.acquire("dyna", 2, "run1:j1", 60) and b.acquire("dyna", 2, "run2:j1", 60)
    assert not a.acquire("dyna", 2, "run1:j2", 60) and not b.acquire("dyna", 2, "run2:j2", 60)
    b.release("run2:j1")
    assert a.acquire("dyna", 2, "run1:j2", 60)


def test_force_exceeds_limit_for_adopted_jobs(tmp_path):
    s = _slots(tmp_path)
    assert s.acquire("dyna", 1, "a", 60)
    assert not s.acquire("dyna", 1, "b", 60)
    assert s.acquire("dyna", 1, "b", 60, force=True)        # 장애 전에 이미 제출한 잡 다시 붙잡기
    assert s.in_use("dyna") == ["a", "b"]


def test_expired_slot_is_freed_and_renew_keeps_or_restores(tmp_path):
    now = Now()
    s = _slots(tmp_path, now)
    assert s.acquire("dyna", 2, "a", 60) and s.acquire("dyna", 2, "b", 60)
    now.t += 50
    s.renew("dyna", ["a"], 60)                               # a만 연장
    now.t += 20                                              # b 만료(70 > 60), a는 살아 있음(20 < 60)
    assert s.in_use("dyna") == ["a"]
    now.t += 100                                             # a도 만료돼 지워졌다
    assert s.in_use("dyna") == []
    s.renew("dyna", ["a"], 60)                               # 오래 막혔던 쪽의 연장: 잡은 아직 돌므로 다시 넣는다
    assert s.in_use("dyna") == ["a"]


def test_dead_process_slot_on_this_pc_is_freed(tmp_path):
    s = _slots(tmp_path, alive=lambda pid: pid != 4242)
    assert s.acquire("dyna", 2, "mine", 60)
    with sqlite3.connect(tmp_path / SLOTS_DB_NAME) as con:  # 강제 종료된 다른 프로세스의 자리
        con.execute("INSERT INTO slots VALUES(?,?,?,?,?)", ("dead", "dyna", socket.gethostname(), 4242, 1e12))
        con.execute("INSERT INTO slots VALUES(?,?,?,?,?)", ("other_pc", "dyna", "elsewhere", 4242, 1e12))
    assert s.in_use("dyna") == ["mine", "other_pc"]          # 다른 PC의 PID는 판정하지 않는다(만료로만)
    assert os.getpid() != 4242


def test_unwritable_store_allows_instead_of_blocking(tmp_path):
    bad = tmp_path / "dir_not_file"
    bad.mkdir()
    s = SqliteJobSlots(bad)                                   # 폴더라 열 수 없다
    assert s.acquire("dyna", 1, "a", 60) and s.acquire("dyna", 1, "b", 60)
    s.renew("dyna", ["a"], 60)
    s.release("a")
    assert s.broken
