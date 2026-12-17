"""GUI 진입점: `python -m ap_pkg_matfit.ui` 또는 `matfit gui`. bootstrap을 import하는 UI의 유일한 모듈."""
from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path
from typing import Sequence

from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.infrastructure.files.gui_log import redirect_missing_stdio
from ap_pkg_matfit.infrastructure.files.user_settings import JsonUserSettings, default_settings_path
from ap_pkg_matfit.ui.recent_projects import is_project_dir, startup_project


class _InProcessWorker:
    """폴백: WorkerLauncher가 연결되지 않은 조립에서만 GUI 프로세스 안의 스레드가 대기 실행을 처리한다.

    기본 조립(build_app)은 LocalWorkerLauncher를 연결하므로 이 경로는 쓰지 않는다(별도 worker 프로세스).
    """

    def __init__(self, app: App) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=lambda: app.worker.loop(0.5, None, self._stop.is_set),
                                        name="matfit-inproc-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3.0)


_PENDING = ("queued", "running", "waiting_license")


def _needs_inprocess_worker(app: App) -> bool:
    return not app.run_service.has_worker_launcher


def _ensure_worker_for_pending(app: App) -> None:
    """프로젝트를 열 때 처리할 실행이 남아 있으면 worker 프로세스를 확보한다(이미 살아 있으면 그대로)."""
    try:
        if any(str(s.status) in _PENDING for s in app.run_service.list_runs()):
            app.run_service.ensure_worker()
    except Exception as e:  # noqa: BLE001 - 창은 열고 상태 표시줄로 알린다
        print(f"worker 시작 확인 실패: {e}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    redirect_missing_stdio()   # pythonw(바로가기 실행): 오류를 gui.log로
    parser = argparse.ArgumentParser(prog="matfit-gui", description="AP PKG MatFit GUI")
    parser.add_argument("--project", default=None,
                        help="열 프로젝트 폴더. 생략하면 현재 폴더가 프로젝트일 때 현재 폴더, "
                             "아니면 최근 목록에서 project.json이 있는 가장 최근 프로젝트")
    parser.add_argument("--profile", default=None)
    parser.add_argument("--no-worker", action="store_true",
                        help="worker를 자동으로 띄우지 않는다(`matfit worker --project P`를 따로 실행)")
    args = parser.parse_args(list(argv) if argv is not None else None)

    from PySide6.QtWidgets import QApplication

    from ap_pkg_matfit.ui.main_window import MainWindow, wait_deferred_windows

    from ap_pkg_matfit.ui.theme import apply_theme
    from ap_pkg_matfit.ui.app_icon import app_icon, set_windows_app_id

    set_windows_app_id()   # QApplication 전에: 작업 표시줄이 python 대신 앱 아이콘으로 묶이게
    qapp = QApplication.instance() or QApplication(sys.argv[:1])
    qapp.setWindowIcon(app_icon())
    apply_theme(qapp)
    state: dict[str, object] = {}

    def open_project(path: str) -> None:
        old = state.get("window")
        new_app = build_app(Path(path), args.profile, AppOverrides(launch_worker=not args.no_worker))
        if state.get("worker"):
            state["worker"].stop()  # type: ignore[attr-defined]
            state["worker"] = None
        if not args.no_worker and _needs_inprocess_worker(new_app):
            w = _InProcessWorker(new_app)
            w.start()
            state["worker"] = w
        elif not args.no_worker:
            _ensure_worker_for_pending(new_app)
        if new_app.user_settings is not None and is_project_dir(new_app.project_root):   # 프로젝트 폴더만 기록
            try:
                new_app.user_settings.add_recent_project(str(new_app.project_root))
            except Exception as e:  # noqa: BLE001 - 최근 목록은 보조 정보
                print(f"최근 프로젝트 기록 실패: {e}", file=sys.stderr)

        def factory(root: Path) -> App:
            """템플릿 새 프로젝트용(worker 없이 프로젝트 파일만 만든다)."""
            return build_app(Path(root), args.profile, AppOverrides(launch_worker=False))

        win = MainWindow(new_app, app_factory=factory)
        win.project_open_requested.connect(open_project)
        win.show()
        state["window"] = win
        if old is not None:
            old.close()  # type: ignore[attr-defined]

    open_project(startup_project(args.project, JsonUserSettings(default_settings_path()), Path.cwd()))
    code = qapp.exec()
    # 마지막 창을 닫아 루프가 끝났어도 닫은 창의 배경 작업(시험 레시피 확정 등)을 기다려 결과 처리(케이스 연결)까지 마친다
    wait_deferred_windows()
    if state.get("worker"):
        state["worker"].stop()  # type: ignore[attr-defined]
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
