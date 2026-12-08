"""사용 시나리오별 주요 화면 캡처 (Mock 솔버, offscreen).

실행: .venv\\Scripts\\python.exe tools\\capture_screenshots.py [출력 폴더]
기본 출력: docs/screenshots/. 데모 프로젝트는 work/scratch/screenshot_demo/ 에 만든다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.fixtures.cards import EMC, card_text, write_card_folder  # noqa: E402
from tests.fixtures.make_project import make_project  # noqa: E402

BROWSERS = (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe")


def pump(qapp: QApplication, cond, timeout: float = 60.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    qapp.processEvents()
    return cond()


def settle(qapp: QApplication, sec: float = 0.4) -> None:
    pump(qapp, lambda: False, sec)


def html_shot(html: Path, png: Path, width: int = 1280, height: int = 1500) -> bool:
    exe = next((b for b in BROWSERS if Path(b).is_file()), None)
    if exe is None or not html.is_file():
        return False
    subprocess.run([exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={width},{height}",
                    f"--screenshot={png}", html.resolve().as_uri()], check=False, timeout=120,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return png.is_file()


def main() -> int:
    out = (Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "screenshots").resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = ROOT / "work" / "scratch" / "screenshot_demo"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    qapp = QApplication.instance() or QApplication([])
    from ap_pkg_matfit.ui.theme import apply_theme

    apply_theme(qapp)
    from ap_pkg_matfit.ui.main_window import MainWindow

    project = make_project(work, budgets=(12, 8))
    app = project.app()
    win = MainWindow(app, poll_interval_ms=50)
    win.resize(1280, 820)
    win.show()
    shots: list[str] = []

    def snap(name: str) -> None:
        settle(qapp)
        win.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def run_worker() -> threading.Thread:
        t = threading.Thread(target=app.worker.run_once, daemon=True)
        t.start()
        return t

    # S1 환경 점검
    win.tabs.setCurrentWidget(win.pages["env"])
    env = win.pages["env"]
    env.profile_combo.setCurrentText("mock_test")
    env.check_btn.click()
    snap("S1_env_check")

    # S3 모델·덱 검증 (model_only)
    win.tabs.setCurrentWidget(win.pages["model"])
    mp = win.pages["model"]
    mp.picker.set_path(project.recipe_path)
    for i in range(mp.cases.count()):
        mp.cases.item(i).setCheckState(Qt.Checked)
    mp.submit_btn.click()
    run_worker().join(120)
    pump(qapp, lambda: mp.table.rowCount() >= 1, 30)
    pump(qapp, lambda: mp.model_combo.count() >= 1, 30)
    mp.view_tabs.setCurrentIndex(0)
    snap("S3_model_mesh_check")
    mp.view_tabs.setCurrentIndex(1)
    snap("S3_model_section")
    mp.view_tabs.setCurrentIndex(0)

    # S4 개별 피팅(Stage 1 단독)
    win.tabs.setCurrentWidget(win.pages["fit"])
    fp = win.pages["fit"]
    fp.picker.set_path(project.recipe_path)
    fp.load_btn.click()
    fp.stage_combo.setCurrentText("static_fit")
    fp.evals_spin.setValue(8)
    snap("S4_fit_stage1_setup")
    fp.submit_btn.click()
    run_worker().join(300)
    pump(qapp, lambda: "성공" in fp.panel.status_label.text() or "경고" in fp.panel.status_label.text()
         or "차단" in fp.panel.status_label.text(), 30)
    snap("S4_fit_stage1_done")

    # S6 원클릭 2단계 자동 실행
    win.tabs.setCurrentWidget(win.pages["auto"])
    ap = win.pages["auto"]
    ap.picker.set_path(project.recipe_path)
    ap.load_btn.click()
    ap.validate_btn.click()
    snap("S6_auto_recipe_validated")
    ap.submit_btn.click()
    rid = ap.panel.run_id
    # 실행 중간 화면을 잡기 위해 이 실행 동안만 상태 기록을 조금 늦춘다(Mock 솔버는 매우 빠르다).
    store = app.worker.store
    orig_commit = store.commit

    def slow_commit(*a, **k):
        time.sleep(0.08)
        return orig_commit(*a, **k)

    store.commit = slow_commit
    t = run_worker()

    def mid_run() -> bool:
        n = ap.panel.tracker.node("impact_fit")
        return n is not None and n.state == "running" and (n.done or 0) >= 4

    if pump(qapp, mid_run, 300):
        settle(qapp, 0.8)
        snap("S6_auto_running")
    t.join(600)
    store.commit = orig_commit
    pump(qapp, lambda: "성공" in ap.panel.status_label.text() or "경고" in ap.panel.status_label.text(), 60)
    snap("S5_S6_auto_two_stage_done")

    # S7 검토·승인·발행
    win.tabs.setCurrentWidget(win.pages["report"])
    rp = win.pages["report"]
    pump(qapp, lambda: rp.run_id == rid, 30)
    snap("S7_report_before_approval")
    rp.reviewer_edit.setText("eng.kim")
    rp.reason_edit.setPlainText("Stage 1·2 게이트 통과, 독립 순위 검증 확인")
    rp.approve_btn.click()
    rp.publish_btn.click()
    snap("S7_report_approved_published")
    run_dir = project.root / "runs" / str(rid) / "publish"
    if html_shot(run_dir / "report.html", out / "S7_report_html.png"):
        shots.append("S7_report_html")
    k = run_dir / "material.k"
    if k.is_file():
        shutil.copyfile(k, out / "S7_material.k")

    # S9 물성 라이브러리·설계안 비교
    rp.library.register_btn.click()
    for name, e in (("emc_soft", 1.6e4), ("emc_stiff", 2.6e4)):
        folder = write_card_folder(work / "dl" / name, card_text({**EMC, "emc.static_e": e}), name=name,
                                   materials={"emc": 1})
        rp.library.import_folder(str(folder))
    rp.tabs.setCurrentWidget(rp.library)
    rp.library.table.selectAll()          # 카드 여러 장 선택 → 파라미터 비교 패널
    snap("S9_library_cards")
    lib = rp.library.table
    card_ids = [lib.item(r, 0).text() for r in range(lib.rowCount())]
    variants = [{"variant_id": f"v{i + 1}", "card_ids": [c]} for i, c in enumerate(card_ids)]
    study = {"study_id": "design_compare", "test_id": "bending.3point@1", "case_ids": ["bend_a_front"],
             "package_id": "pkg_a", "mesh_id": "aligned_hexa_v1",
             "metrics": ["stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement"],
             "profile_id": "mock_test", "variants": variants}
    sp = work / "study.json"
    sp.write_text(json.dumps(study, ensure_ascii=False, indent=2), encoding="utf-8")
    rp.study.path_edit.setText(str(sp))
    rp.tabs.setCurrentWidget(rp.study)
    rp.study.run_btn.click()
    pump(qapp, lambda: rp.study.table.rowCount() == len(variants), 120)
    snap("S9_design_study")
    cmp_html = project.root / "design_studies" / "design_compare" / "comparison_report.html"
    if html_shot(cmp_html, out / "S9_comparison_report_html.png"):
        shots.append("S9_comparison_report_html")

    win.close()
    print("\n".join(shots))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
