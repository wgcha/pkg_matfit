"""설치 파일 실기 시험(Windows 전용, GitHub Actions가 부른다): 설치 → 실행 → 업데이트 → 되돌리기 → 제거.

    python packaging/installer_test.py --old Setup_0.3.0.exe --new Setup_99.0.0.exe --new-version 99.0.0 --shots DIR

`--old-version`: 앞서 나눠 준 설치 파일에서 올려 볼 때 그 버전(기본은 이 소스의 버전).

프로젝트는 이 저장소의 시험 픽스처로 만들고, 조작은 모두 **설치된 exe**로 한다. 실제 사용자 폴더(%APPDATA%·%LOCALAPPDATA%)를
쓰므로 개인 PC에서 돌리지 않는다(CI가 아니면 멈춘다).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
import tomllib
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

APP = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "AP_PKG_MatFit"
SETTINGS = Path(os.environ.get("APPDATA", "")) / "ap_pkg_matfit"
STOP_FILE = Path(os.environ.get("LOCALAPPDATA", "")) / "ap_pkg_matfit" / "stop_idle_workers"
GUI, CLI = APP / "AP_PKG_MatFit.exe", APP / "matfit.exe"
MENU = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "AP_PKG_MatFit"
BAT, BAT_DEFAULT = APP / "dyna" / "run_lsdyna_mpp.bat", APP / "dyna" / "run_lsdyna_mpp.default.bat"
CLIENT_BATS = [f"{verb}_{c}.bat" for c in ("gemini", "codex", "claude") for verb in ("connect", "disconnect")]
PROBE = '''import ctypes, json, os, sys, time
buf = ctypes.create_unicode_buffer(1024)
ctypes.windll.kernel32.GetDllDirectoryW(1024, buf)
json.dump({"dll_dir": buf.value, "env": dict(os.environ), "argv": sys.argv}, open(sys.argv[1], "w"))
time.sleep(float(sys.argv[2]))
sys.exit(3)
'''
PROBE_MANY = '''import os, sys, time
open(os.path.join(sys.argv[1], f"{os.getpid()}.txt"), "w", encoding="utf-8").write(os.getcwd())
time.sleep(float(sys.argv[2]))
sys.exit(3)
'''


def step(text: str) -> None:
    print(f"\n== {text}", flush=True)


def ok(cond: object, text: str) -> None:
    print(f"   {'ok ' if cond else 'FAIL'} {text}", flush=True)
    if not cond:
        raise SystemExit(f"실패: {text}")


def wait_for(cond, timeout_s: float, every_s: float = 0.5):  # noqa: ANN001, ANN201
    end = time.monotonic() + timeout_s
    while True:
        value = cond()
        if value or time.monotonic() > end:
            return value
        time.sleep(every_s)


def setup(exe: Path, log: str) -> int:
    logfile = SHOTS / f"{log}.log"
    return subprocess.run([str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/LOG={logfile}"],
                          timeout=300).returncode


def cli(*args: str, project: Path | None = None, expect: int | None = 0, env: dict | None = None) -> str:
    cmd = [str(CLI), *(["--project", str(project)] if project else []), *args]
    p = subprocess.run(cmd, capture_output=True, timeout=180, env=env)
    out, err = (b.decode("utf-8", "replace") if b"\xef" in b or _utf8(b) else b.decode("cp949", "replace")
                for b in (p.stdout, p.stderr))
    if expect is not None:
        ok(p.returncode == expect, f"matfit {' '.join(args[:4])} → 종료 코드 {p.returncode}" +
           ("" if p.returncode == expect else f"\n{out[-1500:]}\n{err[-1500:]}"))
    return out + err


def _utf8(b: bytes) -> bool:
    try:
        b.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def installed_version() -> str:
    import winreg

    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{6E0C5F1A-3B7D-4E8A-9A52-0A9B6C7D8E11}_is1"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
        return str(winreg.QueryValueEx(k, "DisplayVersion")[0])


def subsystem(exe: Path) -> int:
    """PE 하위 시스템: 2 = 창, 3 = 콘솔."""
    data = exe.read_bytes()[:4096]
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    return struct.unpack_from("<H", data, pe + 24 + 68)[0]


def windows() -> list[tuple[int, int, str]]:
    """보이는 창 (핸들, PID, 제목)."""
    u32, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):  # noqa: ANN001, ANN202
        if u32.IsWindowVisible(hwnd):
            buf, pid = ctypes.create_unicode_buffer(512), wintypes.DWORD()
            u32.GetWindowTextW(hwnd, buf, 512)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append((hwnd, pid.value, buf.value))
        return True

    u32.EnumWindows(each, 0)
    return found


def shot(name: str) -> None:
    try:
        from PIL import ImageGrab

        ImageGrab.grab().save(SHOTS / f"{name}.png")
    except Exception as e:  # noqa: BLE001 - 그림은 보조
        print(f"   (화면 저장 실패: {e})")


def open_gui(project: Path, title: str, name: str) -> tuple[subprocess.Popen, int]:
    p = subprocess.Popen([str(GUI)], cwd=str(project))
    hit = wait_for(lambda: [w for w in windows() if w[1] == p.pid and title in w[2]], 90)
    time.sleep(3)
    shot(name)
    log = SETTINGS / "gui.log"
    ok(hit, f"GUI 창 제목에 '{title}'" + ("" if hit else f": {windows()}\n" +
       (log.read_text(encoding="utf-8", errors="replace")[-3000:] if log.is_file() else "gui.log 없음")))
    return p, hit[0][0]


def close_gui(p: subprocess.Popen, hwnd: int) -> None:
    ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        p.kill()
        raise SystemExit("실패: 창을 닫아도 GUI가 끝나지 않는다") from None


def worker_row(project: Path) -> tuple[int, int, str]:
    con = sqlite3.connect(project / ".runtime" / "worker.sqlite3")
    try:
        return con.execute("SELECT generation, pid, state FROM worker").fetchone()
    finally:
        con.close()


def alive(pid: int) -> bool:
    from ap_pkg_matfit.infrastructure.execution.local_worker import pid_alive

    return pid_alive(pid)


def submit(project: Path, recipe: str, profile: str, *extra: str) -> str:
    out = cli("--json", "--profile", profile, "run", "submit", recipe, "--start-worker", *extra, project=project)
    return re.search(r'"run_id":\s*"([^"]+)"', out).group(1)


def status(project: Path, run_id: str) -> str | None:
    m = re.search(r'"status":\s*"([^"]+)"', cli("--json", "run", "status", run_id, project=project, expect=None))
    return m.group(1) if m else None


def finish(project: Path, run_id: str, *want: str, timeout_s: float = 120) -> None:
    def state() -> str | None:
        got = status(project, run_id)
        return None if got in ("queued", "running") else got

    got = wait_for(state, timeout_s, 1.0)
    log = project / ".runtime" / "worker.log"
    ok(got in want, f"실행 {got}" + ("" if got in want else f"(기대 {want})\n{log.read_text(errors='replace')[-3000:]}"))


def import_data(project: Path, value: int, expect: int = 0) -> str:
    """설치된 exe로 project.json을 고친다(데이터 등록)."""
    m, f = project.parent / "mapping.json", project.parent / f"curve{value}.csv"
    m.write_text(json.dumps({"x_column": "d", "y_column": "f", "x_unit": "mm", "y_unit": "N",
                             "x_kind": "displacement"}), encoding="utf-8")
    f.write_text("d,f\n" + "".join(f"{i / 20},{i * value}\n" for i in range(21)), encoding="utf-8")
    return cli("data", "import", "--case", "bend_a_front", "--mapping", str(m), str(f), project=project, expect=expect)


def main() -> int:
    from ap_pkg_matfit import __version__
    from ap_pkg_matfit.infrastructure.files.version_guard import PROJECT_STAMP
    from tests.fixtures.make_project import make_project

    a = ARGS
    OLD = a.old_version or __version__
    work = Path(os.environ["RUNNER_TEMP"]) / "시험 폴더"           # 한글·빈칸이 있는 경로
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    step(f"1. 새 PC에 설치({OLD})")
    ok(setup(a.old, "1_install") == 0, "설치 종료 코드 0")
    for p in (GUI, CLI, BAT, BAT_DEFAULT, *(APP / b for b in CLIENT_BATS)):
        ok(p.is_file(), f"{p.relative_to(APP)} 있음")
    ok(any((APP / "_internal").rglob("_ssl*.pyd")) and any((APP / "_internal").rglob("libssl*.dll")),
       "HTTPS에 쓰는 SSL 파일 있음(원격 HPC·MatNexus 연결)")
    ok(installed_version() == OLD, f"제어판 버전 {OLD}")
    ok((subsystem(GUI), subsystem(CLI)) == (2, 3), "AP_PKG_MatFit.exe는 창 전용, matfit.exe는 콘솔")
    names = sorted(p.stem for p in MENU.glob("*.lnk"))
    ok(names == sorted(["AP_PKG_MatFit", "Gemini CLI 연결", "Gemini CLI 연결 해제", "Codex CLI 연결", "Codex CLI 연결 해제",
                        "Claude Code 연결", "Claude Code 연결 해제", "AP_PKG_MatFit 제거"]), f"시작 메뉴 {names}")
    cli("--help")

    step("2. mock 실행(설치된 worker)")
    fx = make_project(work / "proj", budgets=(8, 6))
    proj = Path(fx.root)
    # 픽스처는 이 소스의 버전을 적는다. 이전 버전에서 만든 프로젝트로 맞춘다(아니면 첫 저장부터 버전이 바뀐 것으로 보고 백업한다)
    (proj / PROJECT_STAMP).write_text(json.dumps({"last": OLD, "newest": OLD}), encoding="utf-8")
    finish(proj, submit(proj, fx.recipe_path, "mock_test"), "succeeded")
    gen, pid, _ = worker_row(proj)
    finish(proj, submit(proj, fx.recipe_path, "mock_test"), "succeeded")
    ok(worker_row(proj)[:2] == (gen, pid), "두 번째 실행도 같은 worker(코드 지문이 같다)")

    step("3. GUI")
    gui, hwnd = open_gui(proj, f"AP PKG MatFit {OLD}", "3_gui_old")
    ok(alive(pid), "쉬는 worker가 남아 있음")
    ok(setup(a.old, "3_gui_open") != 0, "창이 열려 있으면 설치를 거절")
    ok(alive(pid), "거절할 때 worker를 건드리지 않음")
    close_gui(gui, hwnd)

    step("4. 쉬는 worker만 있으면 설치가 알아서 끝낸다")
    ok(setup(a.old, "4_idle_worker") == 0, "같은 버전 다시 설치 종료 코드 0")
    ok(not alive(pid), "쉬던 worker가 끝남")
    ok(not STOP_FILE.exists(), "신호 파일을 지움")

    step("5. 계산 중이면 설치를 거절하고 계산은 그대로 둔다")
    probe, seen = work / "probe.py", work / "probe.json"
    probe.write_text(PROBE, encoding="utf-8")
    profile = SETTINGS / "machine_profile.json"
    profile.parent.mkdir(parents=True, exist_ok=True)
    slow = {"solver_ref": "lsdyna@1", "executor": "local_process",
            "solver_command": [sys.executable, str(probe), str(seen), "45"], "poll_interval_s": 0.5, "job_timeout_s": 120.0,
            "license_wait_s": 10.0, "backoff_s": 1.0, "lease_s": 60.0, "max_parallel_jobs": 1, "synthetic_allowed": True}
    probe_many, seen_many = work / "probe_many.py", work / "probe_many"
    probe_many.write_text(PROBE_MANY, encoding="utf-8")
    seen_many.mkdir()
    many = {**slow, "solver_command": [sys.executable, str(probe_many), str(seen_many), "110"], "max_parallel_jobs": 2}
    profile.write_text(json.dumps({"execution": {"slow_probe": slow, "many_probe": many}}), encoding="utf-8")
    saved_profile = profile.read_bytes()
    rid = submit(proj, fx.recipe_path, "slow_probe")
    ok(wait_for(seen.is_file, 60), "솔버(시험용 스크립트)가 떴음")
    busy = worker_row(proj)[1]
    ok(setup(a.old, "5_busy") != 0, "계산 중이면 설치를 거절")
    ok(alive(busy) and not STOP_FILE.exists(), "계산 중인 worker가 살아 있고 신호 파일은 없음")
    time.sleep(1)
    child = json.loads(seen.read_text())
    ok(child["dll_dir"] == "", f"솔버의 DLL 폴더가 비어 있음({child['dll_dir']!r})")
    path = next(v for k, v in child["env"].items() if k.upper() == "PATH")
    ok("_internal" not in path and "QT_PLUGIN_PATH" not in child["env"], "솔버 PATH에 설치 폴더 _internal이 없음")
    cli("run", "cancel", rid, project=proj)

    step("6. Gemini CLI 연결")
    out = cli("agent", "connect", "--client", "gemini", "--workspace", str(APP), "--check", "--json")
    data = json.loads(out[out.index("{"):out.rindex("}") + 1])["data"]
    ok(data["check"]["tools"] > 40, f"설치된 exe로 MCP 서버 시작, 도구 {data['check']['tools']}개")
    server = json.loads((APP / ".gemini" / "settings.json").read_text(encoding="utf-8"))["mcpServers"]["matfit"]
    ok(Path(server["command"]) == CLI and server["args"][0] == "mcp", f"연결 명령 {server['command']} {server['args']}")
    fake = work / "bin"
    fake.mkdir()
    (fake / "gemini.cmd").write_bytes(b"@echo fake gemini in %CD%\r\n@exit /b 0\r\n")
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run(["cmd", "/c", str(APP / "connect_gemini.bat")], capture_output=True, env=env,
                       stdin=subprocess.DEVNULL, timeout=120)
    ok(r.returncode == 0 and b"fake gemini in" in r.stdout, f"connect_gemini.bat이 gemini를 연다: {r.stdout[-200:]!r}")

    step("6b. Codex CLI·Claude Code 연결")
    for client, rel in (("codex", ".codex/config.toml"), ("claude", ".mcp.json")):
        out = cli("agent", "connect", "--client", client, "--workspace", str(APP), "--check", "--json")
        data = json.loads(out[out.index("{"):out.rindex("}") + 1])["data"]
        ok(data["check"]["tools"] > 40, f"{client}: 설치된 exe로 MCP 서버 시작, 도구 {data['check']['tools']}개")
        raw = (APP / rel).read_bytes()
        server = (tomllib.loads(raw.decode("utf-8"))["mcp_servers"] if client == "codex"
                  else json.loads(raw)["mcpServers"])["matfit"]
        ok(Path(server["command"]) == CLI and server["args"][0] == "mcp", f"{client} 연결 명령 {server['command']} {server['args']}")
        (fake / f"{client}.cmd").write_bytes(f"@echo fake {client} in %CD%\r\n@exit /b 0\r\n".encode("ascii"))
        r = subprocess.run(["cmd", "/c", str(APP / f"connect_{client}.bat")], capture_output=True, env=env,
                           stdin=subprocess.DEVNULL, timeout=120)
        ok(r.returncode == 0 and f"fake {client} in".encode() in r.stdout,
           f"connect_{client}.bat이 {client}를 연다: {r.stdout[-200:]!r}")
    ok((APP / ".claude" / "settings.local.json").is_file(), "Claude Code 개인 설정(.claude/settings.local.json)")

    step(f"7. 업데이트({OLD} → {a.new_version})")
    import_data(proj, 3)
    ok(not (proj / "backups").exists(), "같은 버전에서 저장할 때는 백업 없음")
    wait_for(lambda: not alive(busy) or worker_row(proj)[2] != "running", 1)
    BAT.write_bytes(BAT.read_bytes() + b"rem edited by user\r\n")
    edited = BAT.read_bytes()
    (APP / "_internal" / "left_over.txt").write_text("x")
    before = (proj / "project.json").read_bytes()
    code = wait_for(lambda: setup(a.new, "7_update") == 0, 120, 5)
    ok(code, "새 버전 설치 종료 코드 0")
    ok(installed_version() == a.new_version, f"제어판 버전 {a.new_version}")
    ok(not (APP / "_internal" / "left_over.txt").exists(), "이전 버전 파일이 남지 않음")
    ok(BAT.read_bytes() == edited and BAT_DEFAULT.read_bytes() != edited, "고친 dyna 배치를 그대로 둠")
    ok((APP / ".gemini" / "settings.json").is_file(), "Gemini 연결 설정을 그대로 둠")
    ok(all((APP / rel).is_file() for rel in (".codex/config.toml", ".mcp.json", ".claude/settings.local.json")),
       "Codex·Claude 연결 설정을 그대로 둠")
    ok(profile.read_bytes() == saved_profile, "솔버 등록을 그대로 둠")
    gui, hwnd = open_gui(proj, f"AP PKG MatFit {a.new_version}", "7_gui_new")
    close_gui(gui, hwnd)
    kept = [p.name for p in (SETTINGS / "backups").iterdir()]
    ok(any(n.startswith(f"v{OLD}_before_v{a.new_version}_") for n in kept), f"사용자 설정 백업 {kept}")
    import_data(proj, 4)
    (backup,) = (proj / "backups").iterdir()
    ok(backup.name.startswith(f"v{OLD}_before_v{a.new_version}_") and (backup / "project.json").read_bytes() == before,
       f"저장 직전 프로젝트 백업 {backup.name}")
    # 위에서 임의 곡선으로 바꿨으므로 맞춤 판정(gate)은 막힐 수 있다. 보는 것은 새 버전 worker가 끝까지 도는가이다
    finish(proj, submit(proj, fx.recipe_path, "mock_test"), "succeeded", "gate_blocked")

    step("7-1. 동시 해석 자리를 나눠 실행 둘이 함께 돈다(설치된 exe가 보조 실행 프로세스를 띄운다)")
    first, second = (submit(proj, fx.recipe_path, "many_probe") for _ in range(2))

    def solvers(rid: str) -> list[int]:
        return [int(f.stem) for f in seen_many.iterdir() if rid in f.read_text(encoding="utf-8")]

    helper_log = proj / ".runtime" / "worker-helper.log"
    together = wait_for(lambda: status(proj, second) == "running" and len(solvers(first)) == 2, 90)
    ok(together and status(proj, first) == "running", "앞 실행이 도는 중에 뒤 실행도 시작함" +
       ("" if together or not helper_log.is_file() else f"\n{helper_log.read_text(errors='replace')[-3000:]}"))
    ok(setup(a.new, "7-1_busy") != 0 and all(map(alive, solvers(first))), "설치를 거절하고 도는 계산은 그대로")
    ok(not solvers(second), "자리 2개가 다 찼으면 뒤 실행은 솔버를 띄우지 않음")
    cli("run", "cancel", first, project=proj)
    finish(proj, first, "cancelled")
    ok(wait_for(lambda: len(solvers(second)) == 2, 60) and not any(map(alive, solvers(first))),
       "앞 실행을 취소하면 솔버가 끝나고 그 자리를 뒤 실행이 씀")
    cli("run", "cancel", second, project=proj)
    finish(proj, second, "cancelled")
    ok(wait_for(lambda: not any(map(alive, solvers(second))), 30), "뒤 실행도 취소하면 솔버가 끝남")

    step(f"8. 되돌리기({a.new_version} → {OLD})")
    raw = json.loads((proj / "project.json").read_text(encoding="utf-8"))
    (proj / "project.json").write_text(json.dumps({**raw, "future_setting": 1}), encoding="utf-8")   # 새 버전이 더한 값
    newer = (proj / "project.json").read_bytes()
    ok(setup(a.old, "8_rollback") == 0, "이전 버전 설치 종료 코드 0")
    ok(installed_version() == OLD and BAT.read_bytes() == edited, "버전이 돌아가고 고친 배치는 그대로")
    out = import_data(proj, 5, expect=5)
    ok(a.new_version in out and (proj / "project.json").read_bytes() == newer, "값이 사라질 저장을 막음")
    p = subprocess.Popen([str(GUI)], cwd=str(proj))
    asked = wait_for(lambda: [w for w in windows() if w[1] == p.pid and "더 새 버전" in w[2]], 90)
    time.sleep(1)
    shot("8_newer_project")
    ok(asked, "더 새 버전 프로젝트라고 묻는 창")
    p.kill()
    p.wait(30)

    step("9. 제거")
    r = subprocess.run([str(APP / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=180)
    ok(r.returncode == 0 and wait_for(lambda: not GUI.exists() and not CLI.exists(), 60), "제거 완료")
    ok(BAT.read_bytes() == edited, "고친 배치는 남음")
    ok(profile.read_bytes() == saved_profile and (proj / "project.json").read_bytes() == newer, "설정·프로젝트는 남음")
    print("\n모두 통과")
    return 0


if __name__ == "__main__":
    if os.name != "nt" or os.environ.get("CI") != "true":
        raise SystemExit("CI의 Windows에서만 돌린다(실제 사용자 폴더에 설치·제거한다)")
    parser = argparse.ArgumentParser()
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--old-version", default="")
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--new-version", required=True)
    parser.add_argument("--shots", type=Path, required=True)
    ARGS = parser.parse_args()
    SHOTS = ARGS.shots.resolve()
    SHOTS.mkdir(parents=True, exist_ok=True)
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
