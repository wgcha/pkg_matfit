"""GUI 진입점: `python -m ap_pkg_matfit.ui` 또는 `matfit gui`. bootstrap을 import하는 UI의 유일한 모듈."""
from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Sequence

from ap_pkg_matfit import __version__
from ap_pkg_matfit.application.project_service import PROJECT_SCHEMA, V1_SCHEMA, check_schema
from ap_pkg_matfit.bootstrap import (App, AppOverrides, backup_settings_on_update, build_app, build_v1_migration,
                                     newer_project, project_schema)
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.infrastructure.files.gui_log import redirect_missing_stdio
from ap_pkg_matfit.infrastructure.files.user_settings import JsonUserSettings, default_settings_path
from ap_pkg_matfit.ui.recent_projects import is_project_dir, next_openable, startup_project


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
        print(f"백그라운드 실행기를 시작하지 못했습니다: {e}", file=sys.stderr)


OPEN_ERROR = "이 프로젝트를 열 수 없습니다: {message}"


def show_open_error(parent: Any, message: str) -> None:
    from PySide6.QtWidgets import QMessageBox

    QMessageBox.critical(parent, "프로젝트 열기", OPEN_ERROR.format(message=message))


NEWER_TITLE = "더 새 버전에서 만든 프로젝트"
NEWER_TEXT = ("이 프로젝트는 더 새 버전({saved_with})에서 저장했습니다. 지금 프로그램은 {version}입니다.\n\n"
              "여기서 저장하면 새 버전에서 넣은 값 {n}개가 사라집니다. 새 버전으로 업데이트해서 여는 것을 권합니다.\n"
              "그래도 열면, 처음 저장하기 전에 지금 파일을 프로젝트의 backups 폴더에 복사해 둡니다.")


def ask_open_newer(parent: Any, newer: Any) -> bool:
    """더 새 버전 프로젝트를 그래도 열까요? 기본은 [열지 않기](Enter·Esc·닫기 모두)."""
    from PySide6.QtWidgets import QMessageBox

    box = QMessageBox(QMessageBox.Warning, NEWER_TITLE,
                      NEWER_TEXT.format(saved_with=newer.saved_with, version=__version__, n=len(newer.lost)),
                      parent=parent)
    box.setDetailedText("사라지는 값(project.json 안의 위치):\n" + "\n".join(newer.lost))
    go = box.addButton("백업하고 열기", QMessageBox.AcceptRole)
    stay = box.addButton("열지 않기", QMessageBox.RejectRole)
    box.setDefaultButton(stay)
    box.setEscapeButton(stay)
    box.exec()
    return box.clickedButton() is go


def run_dialog(dialog: Any) -> bool:
    """모달로 띄운다. [복사본 열기]면 참(시험은 이것을 바꿔 창을 키 입력으로 조작한다)."""
    from PySide6.QtWidgets import QDialog

    return dialog.exec() == QDialog.Accepted


class ProjectOpener:
    """프로젝트 열기 흐름(단계 18 D3 §6.1): schema를 먼저 본다 — v1이면 변환 창, 모르는 schema·깨진 JSON이면 오류 창,
    2·None(새 폴더)이면 build_app으로 새 창. 열면 참, 아니면 거짓(지금 창은 그대로)."""

    def __init__(self, profile: str | None = None, no_worker: bool = False, library_root: Path | None = None,
                 overrides: Callable[[], AppOverrides] | None = None) -> None:
        self.profile = profile
        self.no_worker = no_worker
        self.library_root = library_root
        self._overrides = overrides or (lambda: AppOverrides(launch_worker=not self.no_worker, lock_label="gui"))
        self.window: Any = None
        self.worker: _InProcessWorker | None = None
        self.show_error: Callable[[Any, str], None] = show_open_error
        self.run_dialog: Callable[[Any], bool] = run_dialog
        self.ask_newer: Callable[[Any, Any], bool] = ask_open_newer

    def open_project(self, path: str) -> bool:
        try:
            schema = project_schema(Path(path))
            if schema not in (None, PROJECT_SCHEMA, V1_SCHEMA):
                check_schema(schema)
        except MatfitError as e:
            self.show_error(self.window, e.message)
            return False
        if schema == V1_SCHEMA:
            return self._convert(path)
        newer = newer_project(Path(path)) if schema == PROJECT_SCHEMA else None
        if newer is not None and not self.ask_newer(self.window, newer):
            return False
        self._open_v2(path, accept_newer=newer is not None)
        return True

    def _convert(self, path: str) -> bool:
        from ap_pkg_matfit.ui.v1_convert import V1ConvertDialog

        dlg = V1ConvertDialog(path, build_v1_migration(self.library_root), self.window)
        try:
            ok = self.run_dialog(dlg)
            dest = dlg.dest_path if ok else None
        finally:
            dlg.wait()
            dlg.deleteLater()
        return self.open_project(dest) if dest else False

    def _open_v2(self, path: str, accept_newer: bool = False) -> None:
        from ap_pkg_matfit.ui.main_window import MainWindow

        old = self.window
        new_app = build_app(Path(path), self.profile, self._overrides())
        if accept_newer and new_app.version_guard is not None:
            new_app.version_guard.accept_newer()
        if self.worker is not None:
            self.worker.stop()
            self.worker = None
        if not self.no_worker and _needs_inprocess_worker(new_app):
            w = _InProcessWorker(new_app)
            w.start()
            self.worker = w
        elif not self.no_worker:
            _ensure_worker_for_pending(new_app)
        if new_app.user_settings is not None and is_project_dir(new_app.project_root):   # 프로젝트 폴더만 기록
            try:
                new_app.user_settings.add_recent_project(str(new_app.project_root))
            except Exception as e:  # noqa: BLE001 - 최근 목록은 보조 정보
                print(f"최근 프로젝트 기록 실패: {e}", file=sys.stderr)
        profile = self.profile

        def factory(root: Path) -> App:
            """템플릿 새 프로젝트용(worker 없이 프로젝트 파일만 만든다)."""
            return build_app(Path(root), profile, AppOverrides(launch_worker=False, lock_label="gui"))

        win = MainWindow(new_app, app_factory=factory)
        win.project_open_requested.connect(self.open_project)
        win.show()
        self.window = win
        if old is not None:
            old.close()

    def start(self, arg: str | None, settings: Any, cwd: Path) -> bool:
        """시작 때: `--project`로 준 v1을 취소하면 창 없이 끝(거짓). 자동으로 고른 것(현재 폴더·최근)을 취소하면 최근
        목록의 다음 schema 2 프로젝트를 연다. 열 것이 없으면 거짓."""
        first = startup_project(arg, settings, cwd)
        if self.open_project(first):
            return True
        if arg is not None:
            return False
        nxt = next_openable(settings, first)
        return nxt is not None and self.open_project(nxt)

    def stop(self) -> None:
        if self.worker is not None:
            self.worker.stop()
            self.worker = None


def main(argv: Sequence[str] | None = None) -> int:
    redirect_missing_stdio()   # pythonw(바로가기 실행): 오류를 gui.log로
    try:
        backup_settings_on_update()
    except OSError as e:        # 백업은 보조: 실패해도 프로그램은 켠다(버전을 적지 않아 다음에 다시 시도)
        print(f"업데이트 전 설정 백업 실패: {e}", file=sys.stderr)
    parser = argparse.ArgumentParser(prog="matfit-gui", description="AP PKG MatFit GUI")
    parser.add_argument("--project", default=None,
                        help="열 프로젝트 폴더. 생략하면 현재 폴더가 프로젝트일 때 현재 폴더, "
                             "아니면 최근 목록에서 project.json이 있는 가장 최근 프로젝트")
    parser.add_argument("--profile", default=None)
    parser.add_argument("--no-worker", action="store_true",
                        help="백그라운드 실행기를 자동으로 띄우지 않는다(`matfit worker --project P`를 따로 실행)")
    args = parser.parse_args(list(argv) if argv is not None else None)

    from PySide6.QtWidgets import QApplication

    from ap_pkg_matfit.ui.main_window import wait_deferred_windows

    from ap_pkg_matfit.ui.theme import apply_theme
    from ap_pkg_matfit.ui.app_icon import app_icon, set_windows_app_id

    set_windows_app_id()   # QApplication 전에: 작업 표시줄이 python 대신 앱 아이콘으로 묶이게
    qapp = QApplication.instance() or QApplication(sys.argv[:1])
    qapp.setWindowIcon(app_icon())
    apply_theme(qapp)
    opener = ProjectOpener(args.profile, args.no_worker)
    if not opener.start(args.project, JsonUserSettings(default_settings_path()), Path.cwd()):
        opener.stop()
        return 0          # 열 것이 없음(v1 변환 취소 등): 창 없이 exec를 부르지 않는다
    code = qapp.exec()
    # 마지막 창을 닫아 루프가 끝났어도 닫은 창의 배경 작업(시험 레시피 확정 등)을 기다려 결과 처리(케이스 연결)까지 마친다
    wait_deferred_windows()
    opener.stop()
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
