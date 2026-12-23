"""WorkerLauncher(LocalWorkerLauncher): 분리된 실제 worker 프로세스, 세대·heartbeat로 하나만 유지 (stage6 개정)."""
from __future__ import annotations

import os
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.execution import local_worker as lw
from ap_pkg_matfit.infrastructure.execution import win_console as wc
from ap_pkg_matfit.infrastructure.execution.local_worker import (LocalWorkerLauncher, WorkerRegistry, pid_alive,
                                                                  worker_command)

TERMINAL_OK = ("succeeded", "completed_with_warnings")
PROBE = str(Path(__file__).resolve().parents[1] / "fixtures" / "console_probe.py")


def kill_worker(root) -> None:
    rec = WorkerRegistry(root).current()
    if rec is not None and rec.pid and pid_alive(rec.pid):
        try:
            os.kill(rec.pid, signal.SIGTERM)
        except OSError:
            pass


def wait(cond, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.2)
    return cond()


@pytest.fixture
def launched(project):
    launcher = LocalWorkerLauncher(project.root, "mock_test", poll_interval_s=0.2, max_idle_s=60.0)
    app = build_app(project.root, "mock_test", AppOverrides(worker_launcher=launcher))
    yield app, launcher
    kill_worker(project.root)


def test_ensure_worker_runs_mock_recipe_in_one_detached_process(launched, project):
    app, launcher = launched
    assert app.run_service.has_worker_launcher
    rid = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    app.run_service.ensure_worker()
    app.run_service.ensure_worker()                       # 두 번 불러도 프로세스 하나
    rec = launcher.wait_until_registered(60.0)
    assert rec is not None and rec.generation == 1 and pid_alive(rec.pid), (project.root / ".runtime" / "worker.log")
    assert rec.pid != os.getpid()
    app.run_service.ensure_worker()
    assert WorkerRegistry(project.root).current().generation == 1
    assert wait(lambda: str(app.run_service.status(rid).status) in TERMINAL_OK + ("failed", "gate_blocked"), 180.0)
    log = (project.root / ".runtime" / "worker.log")
    assert str(app.run_service.status(rid).status) in TERMINAL_OK, log.read_text(encoding="utf-8", errors="replace")
    # 이 시험 프로세스는 worker.run_once를 부르지 않았다: 실행은 분리된 worker 프로세스가 처리했다
    # 같은 worker가 다음 제출도 처리한다(재실행 없이 세대 유지)
    rid2 = app.run_service.submit(RunRequest("model_only", project.recipe_path, case_ids=("bend_a_front",)))
    app.run_service.ensure_worker()
    assert wait(lambda: str(app.run_service.status(rid2).status) in TERMINAL_OK, 120.0)
    cur = WorkerRegistry(project.root).current()
    assert cur.generation == 1 and cur.pid == rec.pid and pid_alive(rec.pid)


def test_launcher_off_means_no_process(project):
    app = project.app()                                    # 시험 기본: launch_worker=False
    assert not app.run_service.has_worker_launcher
    app.run_service.ensure_worker()
    assert WorkerRegistry(project.root).current() is None


# ---- 등록부 규칙(세대·heartbeat)

def _age(reg: WorkerRegistry, seconds: float) -> None:
    old = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    with reg._tx() as con:
        con.execute("UPDATE worker SET heartbeat_utc=?", (old,))


def test_registry_reserve_is_exclusive_until_stale(tmp_path):
    # 코드 지문은 고정한다: 기본값(디스크 패키지 파일의 크기·수정 시각)을 쓰면 시험 도중 소스 파일이 저장·체크아웃되기만
    # 해도 "업데이트된 코드"로 보여 reserve()가 새 세대를, beat()가 False를 돌려준다(이 시험의 주제가 아니다 —
    # 코드 교체는 아래 이슈 63 시험들이 지문을 주입해 따로 본다).
    reg = WorkerRegistry(tmp_path, stale_s=5.0, code_id="v1", disk_code_id=lambda: "v1")
    g1 = reg.reserve()
    assert g1 == 1 and reg.reserve() is None              # 시작 중 예약도 살아 있는 것으로 본다
    assert reg.register(g1) == g1 and reg.live().pid == os.getpid()
    assert reg.reserve() is None and reg.register(None) is None
    assert reg.beat(g1)
    _age(reg, 60.0)                                       # heartbeat 만료 → 새 세대 예약 가능
    g2 = reg.reserve()
    assert g2 == 2
    assert not reg.beat(g1)                               # 옛 세대는 대체됨을 안다
    assert reg.register(g1) is None                       # 늦게 뜬 옛 세대 worker는 등록 불가 → 종료


def test_registry_dead_pid_is_not_alive(tmp_path):
    reg = WorkerRegistry(tmp_path)
    g = reg.reserve()
    reg.set_pid(g, 2 ** 22 + 12345)                       # 존재하지 않을 PID
    assert reg.live() is None and reg.reserve() == g + 1


def test_registry_release_allows_new_worker(tmp_path):
    reg = WorkerRegistry(tmp_path)
    g = reg.register(None)
    assert g == 1 and reg.live() is not None
    reg.release(g)
    assert reg.live() is None and reg.reserve() == 2


def test_worker_serve_superseded_generation_exits_without_running(project):
    app = build_app(project.root, "mock_test", AppOverrides(launch_worker=False))
    reg = WorkerRegistry(project.root)
    reg.reserve()
    with reg._tx() as con:
        con.execute("UPDATE worker SET generation=5")
    rid = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    assert app.worker.serve(0.01, 0.0, generation=1) is False
    assert str(app.run_service.status(rid).status) == "queued"


def test_worker_serve_registers_beats_and_releases(project):
    app = build_app(project.root, "mock_test", AppOverrides(launch_worker=False))
    seen = []
    assert app.worker.serve(0.01, 0.0, stop=lambda: bool(seen.append(WorkerRegistry(project.root).live()))) is True
    assert seen and seen[0] is not None and seen[0].pid == os.getpid()
    cur = WorkerRegistry(project.root).current()
    assert cur.state == "stopped"


# ---- 명령줄·분리 실행 플래그

def test_worker_command_dev_and_frozen(monkeypatch, tmp_path):
    cmd = worker_command(str(tmp_path), 3, "mock_test", 0.5, 10.0)
    assert cmd[:4] == [sys.executable, "-m", "ap_pkg_matfit", "worker"]
    assert cmd[cmd.index("--generation") + 1] == "3" and "--project" in cmd and "--profile" in cmd
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "AP_PKG_MatFit.exe"))
    cmd = worker_command(str(tmp_path), 4)
    assert cmd[:2] == [sys.executable, "worker"] and "-m" not in cmd
    assert lw._child_env()["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_spawn_flags(monkeypatch, tmp_path):
    calls = []

    class FakePopen:
        def __init__(self, cmd, **kw):
            calls.append(kw)
            self.pid = os.getpid()                        # 살아 있는 PID(이 시험 프로세스)

    monkeypatch.setattr(lw.subprocess, "Popen", FakePopen)
    launcher = LocalWorkerLauncher(tmp_path)
    launcher.launch(str(tmp_path))
    launcher.launch(str(tmp_path))                        # 시작 중 worker가 살아 있으므로 재실행 없음
    assert len(calls) == 1
    kw = calls[0]
    assert kw["stdin"] is lw.subprocess.DEVNULL and kw["close_fds"]
    if os.name == "nt":
        _assert_hidden_worker_flags(kw["creationflags"])
    else:
        assert kw["start_new_session"]
    assert WorkerRegistry(tmp_path).current().pid == os.getpid()


def _assert_hidden_worker_flags(flags: int) -> None:
    assert flags & wc.CREATE_NO_WINDOW and flags & wc.CREATE_NEW_PROCESS_GROUP
    assert not flags & wc.DETACHED_PROCESS            # DETACHED면 venv 런처가 띄운 진짜 worker에 콘솔 창이 뜬다


def test_spawn_on_windows_hides_console_and_falls_back_without_breakaway(monkeypatch, tmp_path):
    """Windows 분기(어느 OS에서나 검사): 창 없는 콘솔 + 새 그룹 + Job 이탈, 이탈이 거부되면 이탈만 빼고 다시."""
    calls = []

    class FakePopen:
        def __init__(self, cmd, **kw):
            calls.append(kw)
            if kw["creationflags"] & wc.CREATE_BREAKAWAY_FROM_JOB:
                raise OSError("access denied")            # 이탈이 막힌 Job 안의 부모
            self.pid = 4321

    monkeypatch.setattr(lw, "_IS_WINDOWS", True)
    monkeypatch.setattr(lw.subprocess, "Popen", FakePopen)
    assert lw._spawn(["worker"], tmp_path, tmp_path / "w.log") == 4321
    assert len(calls) == 2
    assert calls[0]["creationflags"] & wc.CREATE_BREAKAWAY_FROM_JOB
    assert not calls[1]["creationflags"] & wc.CREATE_BREAKAWAY_FROM_JOB
    for kw in calls:
        _assert_hidden_worker_flags(kw["creationflags"])
        assert "start_new_session" not in kw


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 콘솔 창 확인")
def test_spawned_worker_and_its_children_have_no_visible_console(tmp_path):
    """실제 Windows: venv python.exe(런처)로 띄운 자식과 그 손자에게 보이는 콘솔 창이 없다(검은 창 회귀 방지)."""
    out = tmp_path / "probe.txt"
    lw._spawn([sys.executable, PROBE, str(out)], tmp_path, tmp_path / "w.log")
    deadline = time.monotonic() + 60
    while not out.is_file() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert out.read_text(encoding="utf-8") == "0,0"


def test_spawn_failure_is_reported_and_reservation_released(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise OSError("no exe")

    monkeypatch.setattr(lw.subprocess, "Popen", boom)
    with pytest.raises(MatfitError) as ei:
        LocalWorkerLauncher(tmp_path).launch(str(tmp_path))
    assert ei.value.code == ErrorCode.INTERNAL
    assert WorkerRegistry(tmp_path).live() is None


# ---- 코드 버전(이슈 63): 업데이트 전 worker가 새 레시피를 가져가지 않게

def test_registry_replaces_live_worker_with_other_code(tmp_path):
    disk = {"id": "new"}
    old = WorkerRegistry(tmp_path, code_id="old", disk_code_id=lambda: disk["id"])   # 업데이트 전 worker
    g1 = old.register(None)
    assert g1 == 1 and old.live().code_id == "old"
    assert not old.beat(g1)                               # 디스크 코드가 바뀜 → 물러남(새 실행 안 가져감)
    ui = WorkerRegistry(tmp_path, code_id="new", disk_code_id=lambda: disk["id"])
    g2 = ui.reserve()                                     # 살아 있어도 코드가 다르면 새 세대 예약
    assert g2 == 2 and not old.beat(g1)
    new = WorkerRegistry(tmp_path, code_id="new", disk_code_id=lambda: disk["id"])
    assert new.register(g2) == g2 and new.beat(g2)
    assert ui.reserve() is None                           # 같은 코드 worker는 그대로 둔다


def test_registry_old_ui_does_not_churn_new_worker(tmp_path):
    """UI는 옛 코드로 떠 있어도(재시작 전) 디스크 코드 기준으로 비교하므로 새 worker를 계속 교체하지 않는다."""
    w = WorkerRegistry(tmp_path, code_id="new", disk_code_id=lambda: "new")
    g = w.register(None)
    ui_old = WorkerRegistry(tmp_path, code_id="old", disk_code_id=lambda: "new")
    assert ui_old.reserve() is None and w.beat(g)


def test_registry_migrates_table_without_code_id(tmp_path):
    import sqlite3
    db = tmp_path / ".runtime" / "worker.sqlite3"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE worker(id INTEGER PRIMARY KEY CHECK (id = 1), generation INTEGER NOT NULL, pid INTEGER, "
                "state TEXT NOT NULL, heartbeat_utc TEXT NOT NULL, started_utc TEXT NOT NULL)")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    con.execute("INSERT INTO worker VALUES (1, 4, ?, 'running', ?, ?)", (os.getpid(), now, now))
    con.commit()
    con.close()
    reg = WorkerRegistry(tmp_path, code_id="x", disk_code_id=lambda: "x")
    assert reg.current().code_id is None
    assert reg.reserve() == 5                             # 지문 없는 옛 worker는 교체 대상


def test_worker_serve_stops_claiming_when_code_changes(project):
    """serve 중 디스크 코드가 바뀌면 heartbeat가 대체를 알려 대기 실행을 가져가지 않고 끝난다."""
    app = build_app(project.root, "mock_test", AppOverrides(launch_worker=False))
    disk = {"id": app.worker.presence.code_id}
    reg = WorkerRegistry(project.root, disk_code_id=lambda: disk["id"])
    app.worker.presence = reg
    app.worker._beat_interval_s = 0.01
    disk["id"] = "updated"
    rid = None

    def stop() -> bool:
        nonlocal rid
        if rid is None:
            time.sleep(0.1)                               # heartbeat가 코드 변경을 알릴 시간
            rid = app.run_service.submit(RunRequest("recipe", project.recipe_path))
        return False

    assert app.worker.serve(0.01, 1.0, stop=stop) is True
    assert str(app.run_service.status(rid).status) == "queued"


def test_current_code_id_tracks_package_files(monkeypatch):
    a = lw.current_code_id()
    assert a == lw.current_code_id() and a != "unknown"
    monkeypatch.setattr(lw.sys, "frozen", True, raising=False)
    assert lw.current_code_id() != a
