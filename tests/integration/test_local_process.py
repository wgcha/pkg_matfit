from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from ap_pkg_matfit.application.ports import ExecutionProfile, JobSpec, JobState
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.execution.local_process import LocalProcessExecutor
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from tests.fixtures.lsdyna_cases import small_case
from tests.fixtures.make_project import FakeClock

FAKE = str(Path(__file__).resolve().parents[1] / "fixtures" / "fake_lsdyna.py")


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x00100000 | 0x1000, False, pid)   # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            return k32.WaitForSingleObject(h, 0) == 0x102       # WAIT_TIMEOUT → 아직 실행 중
        finally:
            k32.CloseHandle(h)
    try:  # pragma: no cover
        os.kill(pid, 0)
    except OSError:
        return False
    # 죽었지만 아직 거둬지지 않은 좀비(Z)는 끝난 것으로 본다: 부모가 먼저 죽어 고아가 된 자식은 PID 1이 거두는데,
    # 컨테이너처럼 PID 1이 자식을 거두지 않는 곳에서는 좀비로 남아 os.kill(pid, 0)이 계속 성공한다.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return True
    return stat[stat.rfind(")") + 2:][:1] not in ("Z", "X")


def _setup(tmp_path, *flags: str, timeout: float = 60.0):
    files = LocalProjectFiles(tmp_path)
    case = small_case()
    wd = WorkspaceRef("runs/r1/jobs/s.c0001.c1/attempt-0001")
    deck = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request, wd)
    prof = ExecutionProfile("fake", "lsdyna@1", solver_command=(sys.executable, FAKE, "i={input}", *flags),
                            job_timeout_s=timeout)
    ex = LocalProcessExecutor(files, prof, FakeClock())
    spec = JobSpec("r1.s.c0001.c1", wd, deck, 1, "", timeout, "fp")
    return ex, spec, tmp_path.joinpath(*wd.path.split("/"))


def _wait(ex, handle, limit: float = 30.0):
    t0 = time.monotonic()
    while True:
        st = ex.poll(handle)
        if st.state != JobState.RUNNING or time.monotonic() - t0 > limit:
            return st
        time.sleep(0.05)


def test_normal_finish_writes_done(tmp_path):
    ex, spec, wd = _setup(tmp_path)
    h = ex.submit(spec)
    assert h.pid is not None
    st = _wait(ex, h)
    assert st.state == JobState.FINISHED and st.exit_code == 0
    done = json.loads((wd / "done.json").read_text(encoding="utf-8"))
    assert done["exit_code"] == 0 and done["pid"] == h.pid and done["state"] == "finished"
    assert (wd / "rcforc").is_file() and (wd / "rbdout").is_file()
    assert "fake ls-dyna" in (wd / "solver.stdout.log").read_text(encoding="utf-8")


def test_timeout_kills_tree(tmp_path):
    ex, spec, wd = _setup(tmp_path, "--child", "--sleep", "60", timeout=1.0)
    h = ex.submit(spec)
    deadline = time.monotonic() + 15
    while not (wd / "child.pid").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    child = int((wd / "child.pid").read_text(encoding="utf-8"))
    assert _alive(child)
    st = _wait(ex, h)
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.SOLVER_TIMEOUT
    time.sleep(0.5)
    assert not _alive(h.pid) and not _alive(child)
    assert json.loads((wd / "done.json").read_text(encoding="utf-8"))["error_code"] == "SOLVER_TIMEOUT"


def test_nonzero_exit_is_numerical_failure(tmp_path):
    ex, spec, _ = _setup(tmp_path, "--exit", "3")
    st = _wait(ex, ex.submit(spec))
    assert st.state == JobState.FAILED and st.exit_code == 3 and st.error_code == ErrorCode.NUMERICAL_FAILURE


def test_license_message_is_license_unavailable(tmp_path):
    ex, spec, _ = _setup(tmp_path, "--license-error")
    st = _wait(ex, ex.submit(spec))
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.LICENSE_UNAVAILABLE


def test_license_message_with_exit0_and_no_outputs_is_license_unavailable(tmp_path):
    """(단계 4 후속 3) 종료 코드 0이어도 필수 출력(rcforc·rbdout)이 없고 로그가 라이선스 패턴이면 재시도 가능."""
    ex, spec, wd = _setup(tmp_path, "--license-exit0")
    st = _wait(ex, ex.submit(spec))
    assert st.state == JobState.FAILED and st.exit_code == 0 and st.error_code == ErrorCode.LICENSE_UNAVAILABLE
    from ap_pkg_matfit.domain.errors import MatfitError
    assert MatfitError(st.error_code, "x").retryable
    assert json.loads((wd / "done.json").read_text(encoding="utf-8"))["error_code"] == "LICENSE_UNAVAILABLE"


def test_exit0_without_outputs_and_no_license_message_is_finished(tmp_path):
    """라이선스 문구가 없으면 종료 0은 그대로 finished(출력 누락은 리더가 OUTPUT_MISSING으로 판정)."""
    _, spec, wd = _setup(tmp_path)
    prof = ExecutionProfile("fake", "lsdyna@1", solver_command=(sys.executable, FAKE, "i={input}", "--license-exit0"),
                            license_patterns=())
    ex = LocalProcessExecutor(LocalProjectFiles(tmp_path), prof, FakeClock())
    st = _wait(ex, ex.submit(spec))
    assert st.state == JobState.FINISHED and not (wd / "rcforc").exists()


def test_cancel_kills_tree(tmp_path):
    ex, spec, wd = _setup(tmp_path, "--child", "--sleep", "60")
    h = ex.submit(spec)
    deadline = time.monotonic() + 15
    while not (wd / "child.pid").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    child = int((wd / "child.pid").read_text(encoding="utf-8"))
    ex.cancel(h)
    st = ex.poll(h)
    assert st.state == JobState.CANCELLED
    time.sleep(0.5)
    assert not _alive(h.pid) and not _alive(child)


def test_start_failure_is_failed(tmp_path):
    files = LocalProjectFiles(tmp_path)
    ex0, spec, _ = _setup(tmp_path)
    prof = ExecutionProfile("bad", "lsdyna@1", solver_command=(str(tmp_path / "no_such_solver.exe"),))
    ex = LocalProcessExecutor(files, prof, FakeClock())
    st = ex.poll(ex.submit(spec))
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.NOT_FOUND


def test_solver_env_has_ncpu_and_inherits(tmp_path, monkeypatch):
    """솔버 프로세스 환경에 AP_PKG_MATFIT_NCPU=<profile.ncpu>를 넣고 기존 환경은 상속한다."""
    monkeypatch.setenv("MATFIT_TEST_INHERIT", "kept")
    _, spec, wd = _setup(tmp_path)
    probe = tmp_path / "env_probe.py"
    probe.write_text("import os, sys\nopen('env_seen.txt', 'w').write(os.environ.get('AP_PKG_MATFIT_NCPU', '-') + '|'"
                     " + os.environ.get('MATFIT_TEST_INHERIT', '-') + '|' + ' '.join(sys.argv[1:]))\n",
                     encoding="utf-8")
    prof = ExecutionProfile("probe", "lsdyna@1", solver_command=(sys.executable, str(probe), "i={input}"), ncpu=6,
                            license_patterns=())
    ex = LocalProcessExecutor(LocalProjectFiles(tmp_path), prof, FakeClock())
    st = _wait(ex, ex.submit(spec))
    assert st.state == JobState.FINISHED, st
    assert (wd / "env_seen.txt").read_text() == "6|kept|i=main.k"


def test_batch_command_gets_ncpu_env(tmp_path):
    """`cmd /c <배치> i={input}` 형태(사내 MPP 배치와 같은 호출): 배치가 AP_PKG_MATFIT_NCPU와 인자를 받는다."""
    if sys.platform != "win32":  # pragma: no cover
        return
    _, spec, wd = _setup(tmp_path)
    bat_dir = tmp_path / "solver dir"
    bat_dir.mkdir()
    bat = bat_dir / "run fake.bat"
    bat.write_bytes(b"@echo off\r\necho ncpu=%AP_PKG_MATFIT_NCPU% args=%*> bat_seen.txt\r\nexit /b 0\r\n")
    prof = ExecutionProfile("bat", "lsdyna@1", solver_command=("cmd", "/c", str(bat), "i={input}"), ncpu=3,
                            license_patterns=())
    ex = LocalProcessExecutor(LocalProjectFiles(tmp_path), prof, FakeClock())
    st = _wait(ex, ex.submit(spec))
    assert st.state == JobState.FINISHED, st
    assert (wd / "bat_seen.txt").read_text().strip() == "ncpu=3 args=i=main.k"


def test_korean_and_space_in_job_path(tmp_path):
    root = tmp_path / "프로젝트 폴더 A"
    root.mkdir()
    ex, spec, wd = _setup(root)
    st = _wait(ex, ex.submit(spec))
    assert st.state == JobState.FINISHED, st
    assert (wd / "rcforc").is_file() and (wd / "done.json").is_file()
    assert b"input=main.k" in (wd / "solver.stdout.log").read_bytes()   # 콘솔 코드페이지 무관


# ---- Windows 콘솔 창 숨김: 작업 실행 때 검은 창이 뜨지 않게

def test_windows_solver_and_taskkill_run_without_console_window(tmp_path, monkeypatch):
    """Windows 분기(어느 OS에서나 검사): 솔버는 창 없는 콘솔 + 새 그룹, 트리 종료(taskkill)도 창 없이."""
    from ap_pkg_matfit.infrastructure.execution import local_process as lp
    from ap_pkg_matfit.infrastructure.execution import win_console as wc
    popens, runs = [], []

    class FakePopen:
        def __init__(self, cmd, **kw):
            popens.append(kw)
            self.pid = 4321
            self.returncode = None

        def poll(self):
            return None

        def wait(self, timeout=None):
            self.returncode = 1
            return 1

    monkeypatch.setattr(lp, "_IS_WINDOWS", True)
    monkeypatch.setattr(lp.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(lp.subprocess, "run", lambda cmd, **kw: runs.append((cmd, kw)))
    ex, spec, wd = _setup(tmp_path)
    h = ex.submit(spec)
    flags = popens[0]["creationflags"]
    assert flags & wc.CREATE_NO_WINDOW and flags & wc.CREATE_NEW_PROCESS_GROUP and not flags & wc.DETACHED_PROCESS
    assert "start_new_session" not in popens[0]
    assert popens[0]["stdout"].name.endswith("solver.stdout.log")    # 출력은 여전히 잡 폴더 로그로
    ex.cancel(h)
    assert ex.poll(h).state == JobState.CANCELLED
    (cmd, kw), = runs
    assert cmd[:3] == ["taskkill", "/PID", "4321"] and "/T" in cmd and kw["creationflags"] & wc.CREATE_NO_WINDOW


def test_solver_and_its_children_have_no_visible_console(tmp_path):
    """실제 Windows: 솔버 자식과 그 손자(배치 → 솔버, MPI 런처 → 랭크 흉내)에게 보이는 콘솔 창이 없다."""
    if sys.platform != "win32":  # pragma: no cover
        return
    _, spec, wd = _setup(tmp_path)
    probe = str(Path(__file__).resolve().parents[1] / "fixtures" / "console_probe.py")
    prof = ExecutionProfile("probe", "lsdyna@1", solver_command=(sys.executable, probe, "console.txt"),
                            license_patterns=())
    ex = LocalProcessExecutor(LocalProjectFiles(tmp_path), prof, FakeClock())
    st = _wait(ex, ex.submit(spec), limit=60)
    assert st.state == JobState.FINISHED, st
    assert (wd / "console.txt").read_text(encoding="utf-8") == "0,0"
