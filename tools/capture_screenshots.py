"""6탭 GUI 핵심 장면 캡처 (Mock 솔버 데모 프로젝트, offscreen).

실행: .venv\\Scripts\\python.exe tools\\capture_screenshots.py [출력 폴더]
기본 출력: docs/screenshots/current/ (docs/screenshots의 다른 파일은 건드리지 않는다).
데모 프로젝트·사용자 설정은 work/scratch/screenshot_demo/ 에 만든다(매번 새로).

장면
  01a 환경: 최근 프로젝트·템플릿(새 프로젝트 만들기)·환경 점검     01b 환경 > 고급(ncpu·동시 작업·적응형 탐색·설정 저장)
  02a 모델: PKG 4층 + 층별 재료 모델     02b 3점굽힘 지그·치수 + xz 단면     02c 미리보기 3D(대상 PKG)\n  02d 예전 소형충격 지그·충격체 칸
  03  시험 데이터: CP949 CSV(파손 후 변위 역전) 파일을 고르면 자동 미리보기(실선/점선·추천 끝점·파손점)
  04  해석 계획 › 최적화: 앞 단계 다음·동시에 섞은 최적화 단계 표, 실행 순서 미리보기, [저장] 뒤 자동 검사 통과(버튼 옆 배지)
  05  실행·진행 상황: [이 계획으로 실행] 뒤 실행 목록·결과 확정 대기, [결과 확정 → 다음 단계] 활성
  06  실행·진행 상황: 확정 후 완료, 동시 실행 차례 플로차트·오버레이·수렴 그래프
  07  결과·리포트: 시험 vs 해석·KPI·확정 재료 승인·내보내기 (07b HTML 리포트: 브라우저가 있을 때)
  08  CHIT(템플릿 chit_impact, 대역 시험기): 08a 시험기 가져오기·파트 역할·rig_fixed 보고, 08a2 요약본(메쉬 없음),
      08b 굽힘·후면 방법 새로 만들기 + 미리보기(시험기 회색 + 생성 파트), 08c 생성 파트 확대·분해 보기 + 메쉬 검사,
      08d 지지 간격·두께 변경 후 재생성, 08e PKG별 확정(확정 현황), 08f 해석 계획 › 최적화(케이스는 조건·PKG로 자동 연결),
      08g 확정 모델로 물성 최적화 완료(F–t 오버레이·수렴)
  09  최근·고정 프로젝트: 09a 1번 탭 카드(고정 2·최근 3·없는 경로 1)
  10  솔버 실행 설정: 10a 목록(내장 3 + 등록 2), 10b 등록 대화상자(배치 선택 + 명령 미리보기)
  11  가져온 패키지(합성 .k, 가상 치수): 11a 파트·재료 연결 + 장착면, 11b CHIT 미리보기
      (설계안별 패키지는 47b 4 › 가상검증 설계안 표의 PKG 칸)
  31  다단 블록(복합재, 1280×720): 31a PKG 탭 블록 표·층 표·미리보기, 31b dx 허용 범위 밖, 31c 미리보기 3D 탭,
      31d 나란히 3블록, 31e 3점굽힘 블록 단면 + 검사, 31f CHIT 블록 미리보기, 31g 1블록 PKG 탭(왼쪽 폼 지금 그대로),
      31h 1블록 미리보기(블록 모드와 같은 미리보기·배치 검사 카드, 블록 사이 검사 = 해당 없음)
  32  지그↔시편 마찰(1280×720): 32a 굽힘 지그·치수 탭 마찰 묶음, 32b 소형충격 지그·치수 탭 마찰 묶음
  33  시험 레시피(방법)·PKG 분리(1280×720, 가로 스크롤 없음 단정): 33a 위치 조건(방법), 33b 지그·치수 + 마찰,
      33c 대상 PKG(통과 2·실패 1 + 3D), 33d PKG별 확정 현황(사유 줄), 33e CHIT 대상 PKG, 33f 케이스별 하중(조건·PKG),
      33g 3단계 상태 + [2단계에서 확정], 33h 4단계 PKG 거름(고르기 창), 33i PKG 고르기·복사(E0)
  47  가상검증 화면(단계 19 B V2a, 1280×720, 가로 스크롤 없음 단정, 합성 카드·Mock): 47a 4 › 최적화 행 선택 +
      [선택 Stage만 실행], 47b 4 › 가상검증(설계안 3: 기본 / emc 덮어쓰기 / PKG B; 720 높이라 위·아래 두 장,
      47b_plan_verify_cases = 케이스 ⚠ + 링크, 해석 n회),
      47c 가상검증 문맥 카드 고르기 창, 47d 5 › 가상검증 격자 실행 중 + 잡 로그, 47e 끝남, 47f 6 › 가상검증 표 + 곡선,
      47g 5 › 최적화 목록(가상검증 실행 없음), 47h 1. 환경 › 재료카드 라이브러리 '가상검증' 열·칩·쓰임,
      (V2b) 47k 6 › 가상검증 [리포트 열기] 뒤 한 줄, 47l 가상검증 HTML 리포트(브라우저가 있을 때),
      47i 6 › 최적화 승인·발행 뒤 [재료카드 라이브러리에 등록] 메시지(데모 프로젝트), 47j 1. 환경 › 재료카드 라이브러리에
      새로 등록한 카드(출처 = 최적화 승인 실행, 같은 전역 라이브러리)
  48  시편 설계 탭(단계 27 T2-1, 1280×720, 가로 스크롤 없음 단정, 예시 값): 48a PKG만 있는 프로젝트, 48b 두 종류가 있을 때
      PKG 쪽, 48c DCB, 48d ENF, 48e 균열 칸을 누름(그림 강조), 48f 균열 오류(저장 꺼짐), 48g 붙은 길이 경고,
      48h ENF 시편이 없음, 48i 듀폰 프레임이 없음, 48j 재료 표 강성·평탄 비율 열, 48k 3점굽힘 대상 PKG(시편 없음)
  49  테이프 정적 탭(단계 27 T2-2, 1280×720, 가로 스크롤 없음 단정, 템플릿 tape_static의 예시 값): 49a 지그·치수,
      49b 스팬 칸을 누름(도식 강조), 49c 힌지, 49d 케이스별 하중, 49e 대상 시편 + DCB 3D, 49f 확정 현황, 49g DCB 옆면,
      49h ENF 3D, 49i ENF 옆면, 49j 잘못된 값([고칠 칸으로]), 49k 시편이 없음, 49l 시편을 고친 뒤 저장 글,
      49m 판의 재료 값이 비어 하중을 맞추지 못한 이유
  50  테이프 단계의 초기값 추정·변수 고르기·결과(단계 27 T2-2, 1280×720, 가로 스크롤 없음 단정, 예시 값·합성 데이터·Mock):
      50a 4 › 피팅 변수 창(연한 점착제: 정하기 어려운 변수와 이유), 50b [초기값 추정] 창, 50b2 케이스가 둘이고 하나는 하중이
      절반인 데이터(케이스별 값과 메모), 50c 적용 뒤 재료 표(저장 전 값), 50d 3번 탭의 데이터 안내, 50e 6번 탭 결과(흡수 에너지),
      50e2 하중을 너무 빠르게 준 결과의 경고 줄
  51  테이프 고속(단계 28, 1280×720과 1600×900(_wide), 가로 스크롤 없음 단정, 템플릿 tape_static_fast의 예시 값·합성 데이터·Mock):
      51a 듀폰 프레임 시편, 51b 재료 표의 속도 열, 51c [초기값 추정] 창, 51d 시험기, 51e 지그·치수(원형 구멍 지름을 누름),
      51f 사각 구멍, 51g 케이스별 하중과 어림 줄, 51h 대상 시편 3D, 51i 확정 현황, 51j 3번 탭의 데이터, 51k 4 › 두 단계 계획,
      51l 피팅 변수 창, 51m 5번 탭(두 단계를 마친 실행), 51n 6번 탭 결과(고속 단계), 51o 시험 레시피 불러오기 창
  52  오버몰드(다이를 감싸는 몰딩, 1280×720, 예시 값·Mock): 52a 켜기 전(몰딩이 다이 위에 얹힌 3블록), 52b 켠 뒤 평면·단면,
      52c 3D(몰딩 앞쪽을 자름), 52d 몰딩이 다이보다 낮은 오류, 52e 3점굽힘 검사(52e2 단면 그림), 52f 소형충격 미리보기
환경 변수 MATFIT_CAPTURE_ONLY=chit 이면 08 장면만, =recent 이면 09 장면만, =solver 이면 10 장면만,
=pkgimport 이면 11 장면만, =blocks 이면 31 장면만, =friction 이면 32 장면만, =recipe-split 이면 33 장면만,
=verify 이면 47 장면만, =coupon 이면 48 장면만, =tape 이면 49 장면만, =tape-fit 이면 50 장면만,
=tape-impact 이면 51 장면만, =overmold 이면 52 장면만 만든다(11·31·32·33·47~52는 이 값일 때만 만든다). 31·32·33·47~52는
머리글 프로젝트 폴더를 예시 경로로 바꿔 찍는다.
머신 프로필은 APPDATA를 작업 폴더로 돌려 실제 사용자 파일을 건드리지 않는다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work" / "scratch" / "screenshot_demo"
sys.path.insert(0, str(ROOT))
os.environ["AP_PKG_MATFIT_SETTINGS"] = str(WORK / "user_settings.json")   # 실제 사용자 설정을 건드리지 않음
os.environ["APPDATA"] = str(WORK / "appdata")      # 머신 프로필 기본 위치도 작업 폴더로(실제 %APPDATA% 미사용)
os.environ.pop("AP_PKG_MATFIT_MACHINE_PROFILE", None)

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.fixtures.make_project import make_project  # noqa: E402

BROWSERS = (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "/usr/bin/google-chrome", "/opt/pw-browsers/chromium-1243/chrome-linux64/chrome")   # 리눅스 캡처 환경
SIZE = (1440, 960)

DEMO_RECIPE = """schema_version: 1
id: demo_wave
revision: 1
seed: 7
execution_profile: mock_test
project_inputs:
  package: pkg_a
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: static_fit
    test: bending.3point@1
    cases: [bend_a_front, bend_a_rear]
    material_keys: [die.static_e, emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 10
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
    outputs: {lock: static_properties}
  - id: impact_fit
    test: impact.compact@1
    cases: [impact_a_30, impact_a_44]
    lock_from: static_fit.static_properties
    material_keys: [emc.dynamic_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 8
    objective: impact_curve_damage_v1
    gate: {policy: stop, profile: impact_qualification_v1}
validation:
  profile: drop_rank_v1
  comparison_sets: [drop_holdout_a_b]
  required_for_release: true
publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""


def pump(qapp: QApplication, cond, timeout: float = 60.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    qapp.processEvents()
    return cond()


def settle(qapp: QApplication, sec: float = 0.5) -> None:
    pump(qapp, lambda: False, sec)
    # processEvents는 deleteLater(표 칸 위젯 교체)를 지우지 않는다: 앱 루프처럼 지워 옛 칸 위젯이 남아 보이지 않게
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()


def html_shot(html: Path, png: Path, width: int = 1280, height: int = 1500) -> bool:
    exe = next((b for b in BROWSERS if Path(b).is_file()), None)
    if exe is None or not html.is_file():
        return False
    sandbox = [] if os.name == "nt" else ["--no-sandbox"]            # 리눅스 컨테이너(root)에서는 샌드박스 없이
    subprocess.run([exe, "--headless=new", "--disable-gpu", *sandbox, "--hide-scrollbars",
                    f"--window-size={width},{height}", f"--screenshot={png}", html.resolve().as_uri()],
                   check=False, timeout=120,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return png.is_file()


def reversal_csv(path: Path) -> None:
    """CP949 헤더 시험 CSV: 하중 피크 뒤 급강하(파손), 이후 변위가 되돌아가는(역전) 꼬리 + 주석 줄."""
    n_up, n_back = 240, 30
    x_up = np.linspace(0.0, 0.32, n_up)
    y_up = 13.4 * (1 - np.exp(-x_up / 0.09)) * (1 + 0.15 * x_up / 0.32)
    k = n_up - 14
    y_up[k:] = y_up[k - 1] * np.linspace(0.95, 0.32, n_up - k)
    x_back = 0.32 - np.linspace(0.001, 0.05, n_back)
    y_back = np.linspace(y_up[-1] * 0.9, 0.2, n_back)
    rng = np.random.default_rng(3)
    y = np.r_[y_up, y_back] + rng.normal(0, 0.05, n_up + n_back)
    lines = ["$ 3점 굽힘 시험기 내보내기 (샘플 bend_a_front #3)", "변위(mm),하중(N)"]
    lines += [f"{a:.5f},{b:.4f}" for a, b in zip(np.r_[x_up, x_back], y)]
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("cp949"))


def main() -> int:
    out = (Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "screenshots" / "current").resolve()
    out.mkdir(parents=True, exist_ok=True)
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    qapp = QApplication.instance() or QApplication([])
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.ui.main_window import MainWindow
    from ap_pkg_matfit.ui.pages.stage_page import C_CONFIRM, C_EXEC, C_FROM, C_KEYS, C_LOCK
    from ap_pkg_matfit.ui.theme import apply_theme

    apply_theme(qapp)
    _korean_matplotlib()                                      # 리눅스 캡처 환경: ~/.fonts의 한글 폰트를 그래프에 씀
    shots: list[str] = []
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "chit":       # CHIT 장면만(개발 중 빠른 확인용)
        def make_chit_win(a) -> MainWindow:  # noqa: ANN001
            w = MainWindow(a, poll_interval_ms=50)
            w.resize(*SIZE)
            w.show()
            return w

        def run_chit_worker(a) -> threading.Thread:  # noqa: ANN001
            t = threading.Thread(target=a.worker.run_once, daemon=True)
            t.start()
            return t
        chit_scenes(qapp, out, shots, make_chit_win, run_chit_worker)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "recent":     # 최근·고정 프로젝트 장면만
        recent_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "pkgimport":  # 가져온 패키지(단계 9) 장면만
        pkgimport_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "solver":     # 솔버 실행 프로필 장면만
        solver_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "blocks":     # 다단 블록(단계 16 PR C) 장면만
        blocks_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "overmold":   # 오버몰드(단계 34) 장면만
        overmold_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "friction":   # 지그↔시편 마찰(단계 18 D2) 장면만
        friction_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "recipe-split":   # 시험 레시피(방법)·PKG 분리(단계 18 E) 장면만
        recipe_split_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "verify":         # 가상검증 화면(단계 19 B V2a) 장면만
        verify_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "coupon":         # 시편 설계 탭(단계 27 T2-1) 장면만
        coupon_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "tape-fit":       # 테이프 초기값 추정·변수·결과(단계 27 T2-2) 장면만
        tape_fit_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "tape":           # 테이프 정적 탭(단계 27 T2-2) 장면만
        tape_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "tape-impact":    # 테이프 고속(단계 28) 장면만
        tape_impact_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0
    if os.environ.get("MATFIT_CAPTURE_ONLY") == "v1-convert":     # v1 → v2 변환 창(단계 18 D3) 장면만
        v1_convert_scenes(qapp, out, shots)
        print("\n".join(shots))
        return 0

    project = make_project(WORK / "main", budgets=(12, 8))
    app = project.app()
    for p in (r"D:\projects\pkg_b_2026", r"D:\projects\pkg_c_qfn", str(WORK / "model_demo" / "proj"),
              r"\\fileserver\cae\matfit\pkg_a_lot3", str(project.root)):
        app.user_settings.add_recent_project(p)
    app.project_service.save_recipe("recipes/demo_wave.yaml", DEMO_RECIPE)

    def make_win(a) -> MainWindow:  # noqa: ANN001
        w = MainWindow(a, poll_interval_ms=50,
                       app_factory=lambda r: build_app(r, "mock_test", AppOverrides(launch_worker=False)))
        w.resize(*SIZE)
        w.show()
        return w

    def snap(w: MainWindow, name: str, sec: float = 0.6) -> None:
        settle(qapp, sec)
        w.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def run_worker(a) -> threading.Thread:  # noqa: ANN001
        t = threading.Thread(target=a.worker.run_once, daemon=True)
        t.start()
        return t

    # ------------------------------------------------------------ 02 모델(별도 데모 프로젝트: 4층·층별 재료 모델)
    mproj = make_project(WORK / "model_demo", budgets=(6, 4))
    mapp = mproj.app()
    mapp.project_service.set_baseline({"emc.sigma_y": 60.0})
    mapp.project_service.save_recipe("recipes/model_demo.yaml", DEMO_RECIPE.replace(
        "material_keys: [die.static_e, emc.static_e]", "material_keys: [emc.static_e]").replace(
        "id: demo_wave", "id: model_demo"))
    mwin = make_win(mapp)
    mwin.tabs.setCurrentWidget(mwin.pages["model"])
    mp = mwin.pages["model"]
    ed = mp.package_editor
    ed.set_layer_count(4)
    for row, (name, th, mat) in enumerate((("mold_top", "0.25", "emc"), ("die_upper", "0.12", "die"),
                                           ("die_lower", "0.08", "die"), ("mold_base", "0.15", "emc"))):
        ed.set_cell(row, 1, name)
        ed.set_cell(row, 2, th)
        ed.set_cell(row, 3, mat)
        ed.set_mode(row, "plastic_erosion" if mat == "emc" else "elastic")
    mwin_tabs = mp.sub_tabs
    mwin_tabs.setCurrentIndex(mp.pkg_tab_index)
    snap(mwin, "02a_model_layers", 1.0)
    # 3점굽힘: 시험 레시피(방법)를 만들고 지그 치수를 바꿔 [미리보기] → 3D·단면
    mwin_tabs.setCurrentIndex(mp.bend_tab_index)
    bend = mp.bend
    if bend.method_id is None:
        print("굽힘 방법:", bend.new_method(), bend.message.text())
    spins = bend.method_editor.spins["bending.3point@1"]
    spins["support_span_mm"].setValue(10.0)
    spins["punch_radius_mm"].setValue(1.5)
    if not bend.apply_and_generate():
        print("모델 적용 실패:", bend.message.text())
    pump(qapp, lambda: not bend.task_busy() and bend.viewer.canvas.faces.shape[0] > 0, 180)
    bend.show_tab("jig")
    bend.view_tabs.setCurrentIndex(1)
    snap(mwin, "02b_model_jig_section", 1.0)
    bend.view_tabs.setCurrentIndex(0)
    bend.show_tab("applies")
    snap(mwin, "02c_model_preview_3d", 1.0)
    # 소형 충격(예전 방식 시험): 충격체 반경·재질(Urethane 변형체) 칸
    je = bend.jig_editor
    impact = je.spins.get("impact.compact@1", {})
    if "punch_radius_mm" in impact:
        impact["punch_radius_mm"].setValue(1.2)
    je.impactor_combo.setCurrentIndex(max(0, je.impactor_combo.findData("urethane")))
    bend.show_tab("jig")
    _scroll_to(qapp, je)
    snap(mwin, "02d_model_legacy_impactor", 1.0)
    mwin.close()

    # ------------------------------------------------------------ 01 환경
    win = make_win(app)
    env = win.pages["env"]
    win.tabs.setCurrentWidget(env)
    env.profile_combo.setCurrentText("mock_test")
    env.check_btn.click()
    env.recent_list.setCurrentRow(0)
    env.new_location.setText(r"D:\projects")
    env.new_id.setText("pkg_d_2027")
    env.new_name.setText("PKG D 신규 패키지")
    snap(win, "01a_env_recent_templates")
    env.sub_tabs.setCurrentIndex(env.advanced_tab_index)
    env.ncpu_spin.setValue(2)
    env.jobs_spin.setValue(4)
    env.save_btn.click()                                      # [설정 저장](레시피 미선택: 실행 설정만)
    env.adaptive_check.setChecked(True)                       # 적응형 탐색: Stage 편집기에도 반영
    env.recipe_picker.set_path("recipes/demo_wave.yaml")      # 화면 표시용(저장은 위에서 끝남)
    snap(win, "01b_env_advanced")
    env.sub_tabs.setCurrentIndex(0)

    # ------------------------------------------------------------ 03 시험 데이터
    data = win.pages["data"]
    ps = app.project_service                                  # 새 케이스(데이터 없음): bend_a_front와 같은 하중
    src_case = ps.load().case("bend_a_front")
    ps.add_case(replace(src_case, case_id="bend_a_front_t3", dataset_id=None), join_stages=False)
    win.pages["model"].cases_changed.emit()
    win.tabs.setCurrentWidget(data)
    csv = WORK / "bend_a_front_t3_cp949.csv"
    reversal_csv(csv)
    data.select_case("bend_a_front_t3")
    assert data.case_id() == "bend_a_front_t3", data.case_id()
    data.set_source(str(csv))                                 # 파일을 고르면 자동 미리보기(끝점 = 추천 끝점)
    snap(win, "03_test_data_trim_preview", 0.8)
    data.import_selected(append=False)                        # 새 케이스에 시험 데이터 할당
    data.select_case("bend_a_front_t3")
    snap(win, "03b_test_data_registered", 0.8)

    # ------------------------------------------------------------ 04 해석 계획 › 최적화
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose("recipes/demo_wave.yaml")                # 고르면 바로 불러와 검증
    st.table.item(0, C_KEYS).setText("die.static_e")
    st.table.cellWidget(0, C_CONFIRM).setCurrentIndex(1)      # static_fit: Lock 수동 확정
    st.table.selectRow(0)
    st.add_btn.click()                                        # 새 3행 → static_fit과 병렬(같은 Wave)
    st.move_stage(-1)                                         # 2행으로
    st.table.item(1, 0).setText("impact_static")
    st.table.cellWidget(1, 1).setCurrentIndex(st.table.cellWidget(1, 1).findData("impact.compact@1"))
    from PySide6.QtWidgets import QTableWidgetItem
    st.table.setItem(1, 2, QTableWidgetItem("impact_a_30, impact_a_44"))
    st.table.item(1, C_KEYS).setText("emc.static_e")
    st.table.cellWidget(1, 4).setValue(8)
    st.set_parallel(1, True)
    st.table.item(1, C_LOCK).setText("")
    st.set_lock_from(1, "")                                    # 앞 단계 확정값 받기 = 없음(콤보 칸)
    st.save_path.setText("recipes/demo_wave.yaml")
    st.save_btn.click()                                       # [저장] = 저장 + 자동 검증
    print("Stage 검증:", st.verdict.text(), st.result_label.text())
    st.table.clearSelection()
    snap(win, "04_stage_serial_parallel", 0.8)
    assert st.table.cellWidget(1, C_EXEC).currentData() == "parallel"

    # ------------------------------------------------------------ 05 실행·진행 상황: 수동 Lock 대기
    mon = win.pages["monitor"]
    auto = win.pages["auto"]
    st.run_btn.click()                                        # [이 계획으로 실행] → 5번 탭으로 이동
    rid = auto.panel.run_id
    print("실행:", rid, st.message.text(), win.tabs.currentWidget() is mon)
    run_worker(app).join(600)
    pump(qapp, lambda: any(b.isEnabled() for b in mon.confirm_buttons.values()), 60)
    auto.panel.stage_combo.setCurrentText("static_fit")
    auto.panel.refresh_graphics()
    mon.reviewer_edit.setText("eng.kim")
    mon.note_edit.setText("굽힘 F–δ 기울기·피크 확인, die.static_e 경계 아님")
    mon.note_edit.setCursorPosition(0)
    snap(win, "05_monitor_awaiting_lock", 1.0)

    # ------------------------------------------------------------ 06 확정 후 완료
    btn = mon.confirm_buttons.get("static_fit")
    if btn is not None:
        btn.click()
    run_worker(app).join(600)
    pump(qapp, lambda: str(app.run_service.status(rid).status) in ("succeeded", "completed_with_warnings"), 120)
    pump(qapp, lambda: auto.panel.tracker.node("approve").state in ("running", "done"), 30)
    auto.panel.stage_combo.setCurrentText("impact_fit")
    auto.panel.refresh_graphics()
    snap(win, "06_monitor_parallel_wave_done", 1.2)

    # ------------------------------------------------------------ 07 결과·리포트
    rp = win.pages["report"]
    win.tabs.setCurrentWidget(rp)
    pump(qapp, lambda: rp.run_id == rid, 30)
    rp.reviewer_edit.setText("eng.kim")
    rp.reason_edit.setPlainText("1차 단계(검토 후 확정)·동시 실행·2차 단계 합격 판정 통과, 검증 케이스 순위 비교 확인")
    rp.approve_btn.click()
    rp.publish_btn.click()
    snap(win, "07_report_approved_published", 1.0)
    pub = project.root / "runs" / str(rid) / "publish"
    if html_shot(pub / "report.html", out / "07b_report_html.png"):
        shots.append("07b_report_html")

    win.close()
    chit_scenes(qapp, out, shots, make_win, run_worker)
    recent_scenes(qapp, out, shots)
    solver_scenes(qapp, out, shots)
    print("\n".join(shots))
    return 0


def solver_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """10 솔버 실행 프로필: 10a 목록(내장 3 + 등록 2), 10b 등록 대화상자(배치 선택 + 명령 미리보기)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QColor, QPainter

    from ap_pkg_matfit.ui.main_window import MainWindow

    fx = make_project(WORK / "solver_demo", budgets=(6, 4))
    app = fx.app()
    cat = app.profile_catalog
    bat = ROOT / "dyna" / "run_lsdyna_mpp.bat"
    cat.save_machine_execution("dyna_r16_mpp", {"solver_mode": "mpp", "ncpu": 8, "memory": "", "max_parallel_jobs": 2,
                                                "solver_command": ["cmd", "/c", str(bat), "i={input}"]})
    exe = r"C:\Program Files\ANSYS Inc\v252\ansys\bin\winx64\lsdyna_dp.exe"   # 이 PC에는 없음 → '파일 없음'
    cat.save_machine_execution("dyna_smp_8c", {"solver_mode": "smp", "ncpu": 8, "memory": "400m",
                                               "solver_command": [exe, "i={input}", "ncpu={ncpu}", "memory={memory}"]})
    win = MainWindow(app, poll_interval_ms=50)
    win.resize(*SIZE)
    win.show()
    env = win.pages["env"]
    win.tabs.setCurrentWidget(env)
    env.refresh()
    env.sub_tabs.setCurrentIndex(env.solver_tab_index)
    panel = env.solver_profiles
    panel.select("dyna_r16_mpp")
    panel.message.setText("dyna_r16_mpp: 등록했습니다.")
    settle(qapp, 0.6)
    win.grab().save(str(out / "10a_solver_profiles_list.png"))
    shots.append("10a_solver_profiles_list")

    # 10b 등록 대화상자: 대화상자는 창 grab에 안 잡히므로 따로 grab해 창 가운데에 합성한다
    dlg = panel.open_dialog()
    dlg.id_edit.setText("dyna_r16_mpp_4c")
    dlg.mode_combo.setCurrentIndex(dlg.mode_combo.findData("mpp"))
    dlg.solver_edit.setText(str(bat))
    dlg.ncpu_spin.setValue(4)
    dlg.jobs_spin.setValue(2)
    dlg.show()
    settle(qapp, 0.6)
    shot = win.grab()
    painter = QPainter(shot)
    painter.fillRect(shot.rect(), QColor(0, 0, 0, 70))       # 모달 대화상자처럼 뒤 창을 어둡게
    pix = dlg.grab()
    pos = QPoint(max(0, (shot.width() - pix.width()) // 2), max(0, (shot.height() - pix.height()) // 2))
    painter.drawPixmap(pos, pix)
    painter.end()
    shot.save(str(out / "10b_solver_profile_register_dialog.png"))
    shots.append("10b_solver_profile_register_dialog")
    dlg.reject()
    win.close()


def recent_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """09 최근·고정 프로젝트: 09a 1번 탭 카드(고정 2 + 최근 3 + 없는 경로 1)."""
    import json

    from ap_pkg_matfit.ui.main_window import MainWindow

    fx = make_project(WORK / "recent_demo", budgets=(6, 4))
    app = fx.app()
    s = app.user_settings
    s.set("recent_projects", [])
    s.set("pinned_projects", [])
    base = WORK / "recent_projects"

    def proj(folder: str, name: str, pid: str) -> str:
        d = base / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "project.json").write_text(json.dumps({"name": name, "project_id": pid}, ensure_ascii=False),
                                        encoding="utf-8")
        return str(d)

    pinned = [proj("pkg_a_main", "PKG A 양산 기준", "pkg_a_main"), proj("pkg_b_2026", "PKG B 2026 신규", "pkg_b_2026")]
    recent = [str(fx.root), r"D:\archive\pkg_old_2024",            # 오래된 것부터 기록(목록은 최근 순)
              proj("pkg_d_lot3", "PKG D Lot3 재검증", "pkg_d_lot3"), proj("pkg_c_qfn", "PKG C QFN 낙하", "pkg_c_qfn")]
    for p in (*pinned, *recent):
        s.add_recent_project(p)
    for p in pinned:
        s.set_project_pinned(p, True)

    win = MainWindow(app, poll_interval_ms=50)
    win.resize(*SIZE)
    win.show()
    env = win.pages["env"]
    win.tabs.setCurrentWidget(env)
    env.refresh_recent(select=pinned[0])
    settle(qapp, 0.6)
    win.grab().save(str(out / "09a_recent_projects_card.png"))
    shots.append("09a_recent_projects_card")
    win.close()


def pkgimport_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """11 가져온 패키지(단계 9): 합성 패키지 .k 2종(가상 치수·가상 물성 예시) — 실제 사내 파일이 아니다."""
    from ap_pkg_matfit.ui.main_window import MainWindow
    from tests.fixtures.chit_project import make_chit_project
    from tests.fixtures.package_models import synthetic_package_bytes

    def snap(w, name: str, sec: float = 0.8) -> None:  # noqa: ANN001
        settle(qapp, sec)
        w.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    fx = make_chit_project(WORK / "pkgimport_demo", budget=12, datasets=False)
    capp = fx.app()
    src = WORK / "pkgimport_src"
    src.mkdir(parents=True, exist_ok=True)
    for var in ("a", "b"):
        (src / f"synthetic_pkg_{var}.k").write_bytes(synthetic_package_bytes(var))
    win = MainWindow(capp, poll_interval_ms=50)
    win.resize(*SIZE)
    win.show()
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("imported"))
    ip = mp.import_panel
    ip.import_file(str(src / "synthetic_pkg_b.k"), "pkg_imp_b")
    ip.import_file(str(src / "synthetic_pkg_a.k"), "pkg_imp_a")
    ip.set_link(61, None)                   # heat block: 원본 카드 유지
    ip.apply()
    # 11a 파트·재료 연결 표 + 장착면(주황) 강조 3D
    snap(win, "11a_package_import_parts_materials", 1.2)

    # 11b CHIT 미리보기: 가져온 패키지가 PCB 위에(후면 압축)
    mp.sub_tabs.setCurrentIndex(mp.impact_tab_index)
    ch = mp.chit
    ch.select_rig("chit_standin")
    pump(qapp, lambda: not ch.busy, 120)
    ch.packages_changed()
    ch.show_tab("conditions")
    ch.set_load("compression", "rear")
    ch.new_id_edit.setText("imp_rear")
    print("11b 방법:", ch.new_method(), ch.message.text())        # 적용 PKG = 모든 PKG
    capp.recipe_links.set_applies_to("rig", "imp_rear", ["pkg_imp_a", "pkg_imp_b"])
    ch.packages_changed()
    ch.generate()
    pump(qapp, lambda: not ch.busy, 300)
    ch.show_tab("applies")
    ch.applies.select_package("pkg_imp_a")
    ch.viewer.rig_check.setChecked(False)
    ch.viewer.focus_check.setChecked(True)
    ch.viewer.back_button.click()           # 장착면 쪽: 받침판 창 너머 PCB에 TIED된 가져온 패키지
    snap(win, "11b_package_imported_in_chit", 1.4)
    win.close()


def chit_scenes(qapp: QApplication, out: Path, shots: list[str], make_win, run_worker) -> None:  # noqa: ANN001
    """08 CHIT: 템플릿 `chit_impact`(대역 시험기, mock_test) 데모 프로젝트. 방법(시험 레시피)·조합 화면(단계 18 E)."""
    from ap_pkg_matfit.application import project_templates as pt
    from tests.fixtures.chit_project import SUMMARY_RIG, make_chit_project, register_truth

    def snap(w, name: str, sec: float = 0.8) -> None:  # noqa: ANN001
        settle(qapp, sec)
        w.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    fx = make_chit_project(WORK / "chit_demo", budget=12, datasets=False)
    capp = fx.app()
    win = make_win(capp)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.impact_tab_index)
    ch = mp.chit

    def wait_task() -> None:
        pump(qapp, lambda: not ch.busy, 120)
        settle(qapp, 0.3)

    # 08a 시험기 가져오기·파트 역할 표(대역 시험기) + rig_fixed 제외·삭제 보고
    ch.show_tab("rig")
    ch.use_standin()
    wait_task()
    ch.rig_sub.setCurrentIndex(2)
    snap(win, "08a_chit_rig_import_roles", 1.0)
    # 08a2 요약본(메쉬 없음) 시험기: 배지 + bbox 상자 + 판독 경고
    ch.import_rig(str(SUMMARY_RIG), "chit_summary")
    wait_task()
    ch.rig_sub.setCurrentIndex(1)
    snap(win, "08a2_chit_rig_summary_nomesh", 1.0)
    ch.select_rig("chit_standin")
    ch.rig_sub.setCurrentIndex(0)

    # 08b 굽힘·후면 [새로 만들기](방법, 적용 PKG = 모든 PKG) → [미리보기](전체: 시험기 회색 + 생성 파트 색)
    ch.show_tab("conditions")
    ch.set_load("bending", "rear")
    ch.new_id_edit.setText("chit_rear_bend")
    print("08b 방법:", ch.new_method(), ch.message.text())
    ch.show_tab("jig")
    ch.generate()
    wait_task()
    snap(win, "08b_chit_params_3d_full", 1.2)
    # 08c 생성 파트만 확대 + 분해 보기(지지·PCB·패키지 층·구면 캡 팁의 육면체 메쉬) + 메쉬 검사
    ch.viewer.rig_check.setChecked(False)
    ch.viewer.focus_check.setChecked(True)
    ch.viewer.explode_check.setChecked(True)
    ch.viewer.back_button.click()           # 장착면 쪽: 후면 패키지 층·팁 구면 캡(반투명 PCB 너머)
    ch.viewer.canvas.zoom = 1.2             # 휠 확대와 같다
    snap(win, "08c_chit_generated_zoom_checks", 1.2)
    # 08d 지지 간격 40 → 30 mm, 두께 5 → 3 mm로 바꿔 다시 생성
    ch.set_value("supports.span_mm", 30.0)
    ch.set_value("supports.thickness_mm", 3.0)
    ch.generate()
    wait_task()
    ch.viewer.back_button.click()
    snap(win, "08d_chit_bending_span_thickness_regen", 1.2)
    # 08e 시험 레시피 확정(조합 현황)
    ch.confirm()
    wait_task()
    ch.viewer.explode_check.setChecked(False)
    ch.viewer.rig_check.setChecked(True)
    ch.viewer.focus_check.setChecked(False)
    ch.viewer.view_buttons["등각"].click()   # 기본 시점(충격 축이 보이는 등각): 시험기 앞 지그·팁
    ch.show_tab("matrix")
    snap(win, "08e_chit_recipe_confirmed", 1.2)

    # 08f 해석 계획 › 최적화: 케이스는 조건·PKG로 확정 조합에 자동 연결(예전 연결 표 없음) + 검증
    links = capp.recipe_links
    pkg = capp.project_service.load().packages[0].package_id
    for cid in pt.CHIT_CASE_IDS:
        print("08f 연결:", links.assign_case(cid, "chit_rear_bend", pkg))
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose("recipes/chit_impact.yaml")
    settle(qapp, 0.3)
    register_truth(capp)                    # 연결된 확정 조합으로 Mock 참값 F–t 데이터셋(데모)
    ok = st.save_and_validate()
    print("CHIT Stage 검증:", ok, st.result_label.text())
    st.table.clearSelection()
    snap(win, "08f_stage_chit_recipe_link", 1.0)

    # 08g 실행·진행 상황: 확정 레시피 위에서 물성 최적화 완료(F–t 오버레이·수렴)
    auto = win.pages["auto"]
    st.run_plan()                                             # [이 계획으로 실행] → 5번 탭
    rid = auto.panel.run_id
    print("CHIT 실행:", rid, st.message.text())
    run_worker(capp).join(600)
    pump(qapp, lambda: str(capp.run_service.status(rid).status) in ("succeeded", "completed_with_warnings", "failed",
                                                                      "gate_blocked"), 120)
    pump(qapp, lambda: auto.panel.tracker.node("approve").state in ("running", "done"), 30)
    print("CHIT 실행 상태:", capp.run_service.status(rid).status)
    auto.panel.stage_combo.setCurrentText("chit_fit")
    auto.panel.refresh_graphics()
    snap(win, "08g_monitor_chit_fit_done", 1.5)
    win.close()


def _korean_matplotlib() -> None:
    """Windows 밖(리눅스 캡처 환경): matplotlib 기본 dpi 100, 사용자 폰트 폴더의 한글 폰트를 그래프 폰트 앞에 둔다."""
    import matplotlib
    from matplotlib import font_manager

    from ap_pkg_matfit.ui import theme

    matplotlib.rcParams["figure.dpi"] = 100
    if sys.platform.startswith("win"):
        return
    names: list[str] = []
    system = [f for d in (Path("/usr/share/fonts"), Path("/usr/local/share/fonts")) if d.is_dir()
              for f in sorted(d.rglob("*.tt[fc]")) if any(k in f.name.lower() for k in ("wqy", "nanum", "cjk"))]
    for f in [*sorted((Path.home() / ".fonts").glob("*.[ot]tf")), *system]:
        try:
            font_manager.fontManager.addfont(str(f))
            name = font_manager.FontProperties(fname=str(f)).get_name()
        except Exception:  # noqa: BLE001 - 읽지 못하는 폰트 파일은 건너뛴다
            continue
        if name not in names and any(k in name for k in ("KR", "CJK", "Gothic", "Nanum", "WenQuanYi")):
            names.append(name)
    theme.MPL_FONT_CANDIDATES = tuple(names) + tuple(theme.MPL_FONT_CANDIDATES)


def _show_checks(qapp: QApplication, mp, panel, labels: tuple[str, ...], check_h: int = 250) -> None:  # noqa: ANN001
    """1280×720 한 화면에 미리보기 그림과 메쉬 검사(요약·경고 줄·블록 검사 행)가 함께 보이게: 오른쪽 위아래 나눔을
    검사 카드 `check_h`로 옮기고(사용자가 나눔 막대를 끄는 것과 같다), 검사 표를 블록 검사 행까지 내리고, 페이지를
    검사 카드 아래 끝까지 내린다."""
    from PySide6.QtWidgets import QAbstractItemView, QSplitter

    scroll = mp.parentWidget().parentWidget()
    t = panel.check_table
    card = t.parentWidget()
    right = card.parentWidget()
    if isinstance(right, QSplitter):
        total = sum(right.sizes())
        right.setSizes([total - check_h, check_h])
        settle(qapp, 0.3)
    rows = [r for r in range(t.rowCount()) if t.item(r, 0) is not None and t.item(r, 0).text() in labels]
    if rows:
        t.scrollToItem(t.item(rows[-1], 0), QAbstractItemView.PositionAtBottom)
    bottom = card.mapTo(mp, card.rect().bottomLeft()).y()
    scroll.verticalScrollBar().setValue(max(0, bottom + 12 - scroll.viewport().height()))
    settle(qapp, 0.3)


# 31 장면 PKG(예시 치수·물성): 블록 1 = 바닥 기준 20×20, 블록 2 = 그 윗면 10×10(dx 3, dy −2)
_SUB_DAF = {"sub.rho": 1.9e-9, "sub.nu": 0.28, "sub.static_e": 2.4e4,
            "daf.rho": 1.2e-9, "daf.nu": 0.35, "daf.static_e": 1.5e3}


def blocks_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """31 다단 블록(복합재): PKG 탭 블록 화면과 시험 패널 블록 표시(1280×720, Mock 데모 프로젝트)."""
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
    from ap_pkg_matfit.ui.main_window import MainWindow
    from ap_pkg_matfit.ui.pages.model_editors import C_DX
    from tests.fixtures.chit_project import make_chit_project
    from tests.fixtures.make_project import FakeClock, Sleeper

    size = (1280, 720)
    _korean_matplotlib()

    def window(a) -> MainWindow:  # noqa: ANN001
        w = MainWindow(a, poll_interval_ms=50)
        w.resize(*size)
        w.show()
        _example_header(w, r"D:\projects\demo")
        return w

    def snap(w, name: str, sec: float = 0.8) -> None:  # noqa: ANN001
        settle(qapp, sec)
        w.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def pkg_page(w):  # noqa: ANN001, ANN202
        mp = w.pages["model"]
        w.tabs.setCurrentWidget(mp)
        mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
        return mp

    # 31g 1블록(데모 프로젝트 그대로): 왼쪽 폼은 새 줄 "복합재(블록) 수 = 1"만 더해지고 나머지는 지금 화면
    app = make_project(WORK / "blocks_one", budgets=(6, 4)).app()
    win = window(app)
    mp = pkg_page(win)
    snap(win, "31g_pkg_single_block_unchanged", 1.0)
    win.close()

    # 31h 1블록 미리보기(2026-12-15 사용자 요청): 블록 수 1도 블록 모드와 같은 오른쪽 미리보기(평면·단면, 31a 블록 1과
    # 같은 예시 적층). 배치 검사 카드의 블록 사이 검사는 '해당 없음'
    app = make_project(WORK / "blocks_single", budgets=(6, 4)).app()
    ps = app.project_service
    ps.update_baseline(_SUB_DAF)
    ps.update_package(PackageSpec("pkg_a", 20.0, 20.0, (Layer("b1_sub", 0.3, "sub"), Layer("b1_mold", 0.2, "emc"))))
    win = window(app)
    mp = pkg_page(win)
    snap(win, "31h_single_block_preview", 1.2)
    win.close()

    # 31a 블록 2개(목업 30a 예시): 블록 표에서 블록 2를 고르면 아래 층 표가 블록 2의 층
    app = make_project(WORK / "blocks_two", budgets=(6, 4)).app()
    ps = app.project_service
    ps.update_baseline(_SUB_DAF)
    two = PackageSpec("pkg_a", 20.0, 20.0, (
        Layer("b1_sub", 0.3, "sub"), Layer("b1_mold", 0.2, "emc"),
        Layer("b2_daf", 0.05, "daf", block=1), Layer("b2_die", 0.15, "die", block=1),
        Layer("b2_mold", 0.3, "emc", block=1)),
        blocks=(Block("base", 20.0, 20.0), Block("top", 10.0, 10.0, 0, 3.0, -2.0)))
    ps.update_package(two)
    win = window(app)
    mp = pkg_page(win)
    ed = mp.package_editor
    ed.select_block(1)
    ed.block_table.setCurrentCell(1, 1)
    snap(win, "31a_pkg_blocks_tab", 1.2)
    # 31b dx 6.5: 허용 ±5 밖 → dx 칸 빨강·허용 범위 글·[PKG 저장] 꺼짐·배치 검사 칩 ✕·평면도 넘침 빗금
    ed.set_block_cell(1, "offset_x_mm", "6.5")
    ed.block_table.setCurrentCell(1, C_DX)
    snap(win, "31b_offset_out_of_range", 1.2)
    # 31c 미리보기 3D 탭(두께 과장)
    ed.set_block_cell(1, "offset_x_mm", "3")
    mp.pkg_preview.tabs.setCurrentIndex(1)
    snap(win, "31c_pkg_preview_3d", 1.2)
    mp.pkg_preview.tabs.setCurrentIndex(0)
    # 31d 나란히 3블록(목업 30d 나): 블록 2·3 모두 블록 1 윗면, 블록 3을 고름
    three = PackageSpec("pkg_a", 20.0, 20.0, (
        Layer("b1_sub", 0.3, "sub"), Layer("b1_mold", 0.2, "emc"),
        Layer("b2_daf", 0.05, "daf", block=1), Layer("b2_die", 0.15, "die", block=1),
        Layer("b2_mold", 0.3, "emc", block=1),
        Layer("b3_die", 0.15, "die", block=2), Layer("b3_mold", 0.25, "emc", block=2)),
        blocks=(Block("base", 20.0, 20.0), Block("chip_a", 8.0, 8.0, 0, -4.5, 4.5),
                Block("chip_b", 7.0, 7.0, 0, 5.0, -5.0)))
    print("31c 뒤 PKG 저장:", mp.save_package(), mp.pkg_message.text())
    ps.update_package(three)
    mp.reload_project()
    ed.select_block(2)
    ed.block_table.setCurrentCell(2, 1)
    snap(win, "31d_side_by_side_3blocks", 1.2)
    win.close()

    # 31e 3점굽힘 블록 PKG [미리보기]: 블록 단면(TIED 빨간 점선) + 검사 "블록 TIED 면"·"면내 최소 요소 폭" + 경고 줄
    bend_pkg = PackageSpec("pkg_a", 14.0, 4.0, (
        Layer("b1_sub", 0.2, "die"), Layer("b1_mold", 0.2, "emc"),
        Layer("b2_die", 0.1, "die", block=1), Layer("b2_mold", 0.2, "emc", block=1)),
        blocks=(Block("base", 14.0, 4.0), Block("top", 6.0, 2.0, 0, 0.5, 0.5)))
    bapp = build_app(WORK / "blocks_bend", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(),
                                                                     launch_worker=False))
    pt.create_project(bapp.project_service, "bending_3point", "demo", "Demo", profile="mock_test",
                      links=bapp.recipe_links)
    bapp.project_service.update_package(bend_pkg)
    win = window(bapp)
    mp = pkg_page(win)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    bend = mp.bend
    if bend.method_id is None:                                     # 템플릿은 방법이 없다: [새로 만들기]
        print("굽힘 방법:", bend.new_method(), bend.message.text())
    print("굽힘 미리보기:", bend.apply_and_generate(), bend.message.text())   # 메쉬·검사만(덱·worker 없음)
    pump(qapp, lambda: not bend.task_busy(), 300)
    settle(qapp, 0.5)
    bend.view_tabs.setCurrentIndex(1)                              # 단면 탭(블록 경로)
    settle(qapp, 0.5)
    _show_checks(qapp, mp, bend, ("블록 TIED 면", "면내 최소 요소 폭"))
    bend.view_tabs.grab().save(str(WORK / "31e_section_only.png"))
    snap(win, "31e_bend_block_section_checks", 1.4)
    win.close()

    # 31f CHIT 블록(전면 압축, 팁 축이 윗 블록 밖): 3D 미리보기 + 블록 검사 라벨 + 모서리 경고
    fx = make_chit_project(WORK / "blocks_chit", budget=6, datasets=False)
    capp = fx.app()
    capp.project_service.update_package(PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"),
        Layer("top_die", 0.1, "die", block=1), Layer("top_emc", 0.2, "emc", block=1)),
        blocks=(Block("base", 14.0, 14.0), Block("top", 6.0, 6.0, 0, 1.0, -0.5))))
    win = window(capp)
    mp = pkg_page(win)
    mp.sub_tabs.setCurrentIndex(mp.impact_tab_index)
    ch = mp.chit
    ch.show_tab("jig")
    ch.set_load("compression", "front")
    ch.new_id_edit.setText("blk_front")
    print("31f 방법:", ch.new_method(), ch.message.text())
    ch.set_value("tip.offset_a_mm", 5.0)
    ch.generate()
    pump(qapp, lambda: not ch.busy, 180)
    settle(qapp, 0.5)
    ch.viewer.rig_check.setChecked(False)                          # 생성 파트(PCB·블록 PKG·팁)만 확대 + 분해 보기
    ch.viewer.focus_check.setChecked(True)
    ch.viewer.explode_check.setChecked(True)
    settle(qapp, 0.5)
    _show_checks(qapp, mp, ch, ("블록 TIED 면", "면내 최소 요소 폭"))
    snap(win, "31f_chit_block_preview", 1.4)
    win.close()


def overmold_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """52 오버몰드(단계 34): 시편 설계 탭에서 켜기와 3점굽힘·소형충격 미리보기(1280×720, 예시 치수, Mock)."""
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
    from ap_pkg_matfit.ui.main_window import MainWindow
    from tests.fixtures.chit_project import make_chit_project
    from tests.fixtures.make_project import FakeClock, Sleeper

    def window(a) -> MainWindow:  # noqa: ANN001
        w = MainWindow(a, poll_interval_ms=50)
        w.resize(1280, 720)
        w.show()
        _example_header(w, r"D:\projects\demo")
        return w

    def snap(w, name: str, sec: float = 1.0) -> None:  # noqa: ANN001
        settle(qapp, sec)
        w.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def page(w, tab: str):  # noqa: ANN001, ANN202
        mp = w.pages["model"]
        w.tabs.setCurrentWidget(mp)
        mp.sub_tabs.setCurrentIndex(getattr(mp, tab))
        return mp

    # 52a~d 시편 설계: 기판 16×16, 다이 9×8, 몰딩은 다이 위에 얹힌 채로 시작해 체크박스를 누른다
    app = make_project(WORK / "overmold_pkg", budgets=(6, 4)).app()
    app.project_service.update_baseline(_SUB_DAF)
    app.project_service.update_package(PackageSpec("pkg_a", 16.0, 16.0, (
        Layer("substrate", 0.3, "sub"), Layer("die_attach", 0.05, "daf", block=1), Layer("die", 0.2, "die", block=1),
        Layer("mold", 0.3, "emc", block=2)),
        blocks=(Block("substrate", 16.0, 16.0), Block("die", 9.0, 8.0, 0, 1.0, -0.5), Block("mold", 6.0, 6.0, 1))))
    win = window(app)
    mp = page(win, "pkg_tab_index")
    ed = mp.package_editor
    ed.select_block(2)
    snap(win, "52a_before")
    ed.overmold_check.click()
    snap(win, "52b_overmold_on")
    mp.pkg_preview.tabs.setCurrentIndex(1)
    snap(win, "52c_overmold_3d")
    mp.pkg_preview.tabs.setCurrentIndex(0)
    ed.set_cell(0, 2, "0.2")
    snap(win, "52d_mold_too_thin")
    win.close()

    # 52e 3점굽힘 [미리보기] 단면(n자)과 검사
    bapp = build_app(WORK / "overmold_bend", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(),
                                                                       launch_worker=False))
    pt.create_project(bapp.project_service, "bending_3point", "demo", "Demo", profile="mock_test",
                      links=bapp.recipe_links)
    bapp.project_service.update_package(PackageSpec("pkg_a", 14.0, 4.0, (
        Layer("substrate", 0.3, "die"), Layer("die", 0.3, "die", block=1), Layer("mold", 0.7, "emc", block=2)),
        blocks=(Block("substrate", 14.0, 4.0), Block("die", 6.0, 2.0, 0, 0.5, 0.25),
                Block("mold", 14.0, 4.0, 0, overmold=True))))
    win = window(bapp)
    mp = page(win, "bend_tab_index")
    bend = mp.bend
    if bend.method_id is None:
        print("굽힘 방법:", bend.new_method(), bend.message.text())
    print("굽힘 미리보기:", bend.apply_and_generate(), bend.message.text())
    pump(qapp, lambda: not bend.task_busy(), 300)
    settle(qapp, 0.5)
    bend.view_tabs.setCurrentIndex(1)
    settle(qapp, 0.5)
    _show_checks(qapp, mp, bend, ("블록 TIED 면", "면내 최소 요소 폭"))
    snap(win, "52e_bend_checks")
    snap(bend.view_tabs, "52e2_bend_section", 0.2)
    win.close()

    # 52f 소형충격(전면 압축) 미리보기
    capp = make_chit_project(WORK / "overmold_chit", budget=6, datasets=False).app()
    capp.project_service.update_package(PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("substrate", 0.2, "die"), Layer("die", 0.2, "die", block=1), Layer("mold", 0.45, "emc", block=2)),
        blocks=(Block("substrate", 14.0, 14.0), Block("die", 7.0, 6.0, 0, 0.5, 0.0),
                Block("mold", 12.0, 12.0, 0, overmold=True))))
    win = window(capp)
    mp = page(win, "impact_tab_index")
    ch = mp.chit
    ch.show_tab("jig")
    ch.set_load("compression", "front")
    ch.new_id_edit.setText("mold_front")
    print("52f 방법:", ch.new_method(), ch.message.text())
    ch.generate()
    pump(qapp, lambda: not ch.busy, 180)
    settle(qapp, 0.5)
    ch.viewer.rig_check.setChecked(False)
    ch.viewer.focus_check.setChecked(True)
    ch.viewer.explode_check.setChecked(True)
    settle(qapp, 0.5)
    snap(ch.viewer, "52f_chit_preview")
    win.close()


def friction_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """32 지그↔시편 마찰(단계 18 D2): 두 시험의 지그·치수 탭 마찰 묶음(1280×720, Mock 데모 프로젝트). 마찰은 방법 값.
    예시 값 μs 0.2 · μd 0.15 · DC 0 → DC 칸이 켜지고 칸 아래 'DC = 0이라 μd를 쓰지 않는다' 경고."""
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.ui.main_window import MainWindow
    from tests.fixtures.chit_project import make_chit_project
    from tests.fixtures.make_project import FakeClock, Sleeper

    size = (1280, 720)
    _korean_matplotlib()

    def window(a) -> MainWindow:  # noqa: ANN001
        w = MainWindow(a, poll_interval_ms=50)
        w.resize(*size)
        w.show()
        _example_header(w, r"D:\projects\demo")
        return w

    def snap(w, name: str, sec: float = 0.8) -> None:  # noqa: ANN001
        settle(qapp, sec)
        w.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def pkg_page(w):  # noqa: ANN001, ANN202
        mp = w.pages["model"]
        w.tabs.setCurrentWidget(mp)
        mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
        return mp

    def example(box, above=None) -> None:  # noqa: ANN001 - FrictionBox, above = 위에 함께 보일 칸(왼쪽 끝 맞춤 확인)
        _friction_example(qapp, box, above)

    # 32a 3점굽힘 지그·치수 탭: 지그 치수 묶음 아래 마찰 묶음(μd ≠ μs·DC 0 경고) + 재확정 안내
    bapp = build_app(WORK / "friction_bend", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(),
                                                                       launch_worker=False))
    pt.create_project(bapp.project_service, "bending_3point", "demo", "Demo", profile="mock_test",
                      links=bapp.recipe_links)
    win = window(bapp)
    mp = pkg_page(win)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    bend = mp.bend
    if bend.method_id is None:                                     # 템플릿은 방법이 없다: [새로 만들기]
        print("굽힘 방법:", bend.new_method(), bend.message.text())
    bend.show_tab("jig")
    ed = bend.method_editor
    example(ed.friction, above=list(ed.spins["bending.3point@1"].values())[-1])
    snap(win, "32a_bend_friction", 1.0)
    win.close()

    # 32b 소형충격 지그·치수 탭: 세 열(지그·PCB·팁·메쉬) 아래 전체 폭 마찰 묶음(같은 예시 값)
    fx = make_chit_project(WORK / "friction_chit", budget=6, datasets=False)
    win = window(fx.app())
    mp = pkg_page(win)
    mp.sub_tabs.setCurrentIndex(mp.impact_tab_index)
    ch = mp.chit
    ch.show_tab("jig")
    ch.new_id_edit.setText("fric_demo")
    print("32b 방법:", ch.new_method(), ch.message.text())
    example(ch.friction)
    snap(win, "32b_chit_friction", 1.0)
    win.close()


def _no_hscroll(win, name: str, allow: tuple[str, ...] = ()) -> None:  # noqa: ANN001
    """화면에 보이는 스크롤 영역(페이지 스크롤 밖으로 나간 것은 뺌)에 가로 스크롤이 없어야 한다(1280×720, 계약 §7).
    allow = 가로 스크롤을 봐주는 영역(첫 머리글·첫 항목 글 또는 objectName)."""
    from PySide6.QtWidgets import QAbstractScrollArea

    def head(a) -> str:  # noqa: ANN001 - 표는 첫 머리글, 목록은 첫 항목 글(어느 영역인지 알아보기)
        m = getattr(a, "model", lambda: None)()
        if m is None or not m.rowCount() and not m.columnCount(m.index(-1, -1)):
            return ""
        return str(m.headerData(0, Qt.Horizontal) or m.index(0, 0).data() or "")

    bad = [(type(a).__name__, head(a), a.horizontalScrollBar().maximum()) for a in win.findChildren(QAbstractScrollArea)
           if a.isVisible() and not a.visibleRegion().isEmpty() and a.horizontalScrollBar().maximum() > 0
           and head(a) not in allow and a.objectName() not in allow]
    if bad:     # 진단: 표의 열 폭과 보이는 폭
        for a in win.findChildren(QAbstractScrollArea):
            if a.isVisible() and a.horizontalScrollBar().maximum() > 0 and hasattr(a, "horizontalHeader"):
                hh = a.horizontalHeader()
                print(name, head(a), "viewport", a.viewport().width(),
                      [hh.sectionSize(c) for c in range(hh.count())], file=sys.stderr)
    assert not bad, (name, bad)


def _friction_example(qapp: QApplication, box, above=None) -> None:  # noqa: ANN001
    """마찰 묶음에 예시 값 μs 0.2 · μd 0.15(DC 0) → 지그·치수 탭 스크롤을 묶음까지(above = 위에 함께 보일 칸)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QScrollArea

    box.fs_spin.setValue(0.2)
    box.fd_spin.setValue(0.15)
    settle(qapp, 0.3)
    sc = box.parentWidget()
    while sc is not None and not isinstance(sc, QScrollArea):
        sc = sc.parentWidget()
    if sc is not None:          # 묶음 제목부터 보이게(뷰보다 크면 위 맞춤). above가 있으면 묶음이 잘리지 않는 만큼 위로
        holder = sc.widget()
        top = box.mapTo(holder, QPoint(0, 0)).y() - 4
        if above is not None:
            bottom = box.mapTo(holder, QPoint(0, box.height())).y() + 4
            top = min(top, max(above.mapTo(holder, QPoint(0, 0)).y() - 6, bottom - sc.viewport().height()))
        sc.horizontalScrollBar().setValue(0)
        sc.verticalScrollBar().setValue(top)


def _example_header(win, path: str) -> None:  # noqa: ANN001
    """공개 캡처: 머리글의 프로젝트 폴더(작업 경로)를 예시 경로로 바꿔 보인다."""
    from PySide6.QtWidgets import QLabel

    root = str(win.app.project_root)
    for lab in win.findChildren(QLabel):
        if lab.objectName() == "appPath" and lab.text() == root:
            lab.setText(path)


def _overlay(base, pic, title: str, at=None):  # noqa: ANN001, ANN202
    """창 grab(base) 위에 대화상자·목록 grab(pic)을 겹친다(offscreen에서 따로 뜨는 창). title이 있으면 뒤를 흐리게 하고
    제목 띠를 단 대화상자 모양, 없으면 at 자리에 테두리만(콤보 목록)."""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QColor, QPainter

    from ap_pkg_matfit.ui import theme

    p = QPainter(base)
    whole, size = base.deviceIndependentSize().toSize(), pic.deviceIndependentSize().toSize()      # QT_SCALE_FACTOR 2도
    if title:
        p.fillRect(base.rect(), QColor(17, 24, 39, 90))
        bar = 30
        at = QPoint((whole.width() - size.width()) // 2, (whole.height() - size.height() + bar) // 2)
        head = QRect(at.x(), at.y() - bar, size.width(), bar)
        p.fillRect(head, QColor(theme.BG))
        p.setPen(QColor(theme.TEXT))
        p.drawText(head.adjusted(12, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, title)
        p.drawPixmap(at, pic)
        p.setPen(QColor(theme.BORDER_STRONG))
        p.drawRect(QRect(at.x(), at.y() - bar, size.width() - 1, size.height() + bar - 1))
    else:
        p.drawPixmap(at, pic)
        p.setPen(QColor(theme.BORDER_STRONG))
        p.drawRect(QRect(at, size).adjusted(0, 0, -1, -1))
    p.end()
    return base


def _scroll_to(qapp: QApplication, widget, margin: int = 10) -> None:  # noqa: ANN001
    """페이지 스크롤을 widget 아래 끝이 보이는 만큼만 내린다(이미 보이면 그대로)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QScrollArea

    sc = widget.parentWidget()
    while sc is not None and not isinstance(sc, QScrollArea):
        sc = sc.parentWidget()
    if sc is None:
        return
    bottom = widget.mapTo(sc.widget(), QPoint(0, widget.height())).y() + margin
    bar = sc.verticalScrollBar()
    bar.setValue(max(bar.value(), bottom - sc.viewport().height()))
    settle(qapp, 0.3)


def _scroll_top(qapp: QApplication, widget, margin: int = 10) -> None:  # noqa: ANN001
    """페이지 스크롤을 widget 위 끝이 맨 위(margin 아래)에 오게 내린다."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QScrollArea

    sc = widget.parentWidget()
    while sc is not None and not isinstance(sc, QScrollArea):
        sc = sc.parentWidget()
    if sc is None:
        return
    sc.verticalScrollBar().setValue(widget.mapTo(sc.widget(), QPoint(0, 0)).y() - margin)
    settle(qapp, 0.3)


def recipe_split_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """33 시험 레시피(방법)·PKG 분리(단계 18 E, 1280×720, 가로 스크롤 없음 단정): 방법 3점굽힘 `bend_std`(front·rear)·
    `bend_alt`(front) + CHIT `chit_rear` × PKG 3(pkg_a·pkg_b·짧은 pkg_s). 값은 모두 예시 값이다."""
    from PySide6.QtCore import QPoint

    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    from ap_pkg_matfit.ui.main_window import MainWindow
    from ap_pkg_matfit.ui.pages.combo_tabs import A_PKG
    from tests.fixtures.combo_project import BEND_METHOD, CHIT_METHOD_ID, RECIPE_PATH, make_combo_project, thicker

    size = (1280, 720)
    _korean_matplotlib()

    def snap(w, name: str, sec: float = 0.8) -> None:  # noqa: ANN001
        settle(qapp, sec)
        _no_hscroll(w, name)
        w.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def idle(panel) -> None:  # noqa: ANN001
        assert pump(qapp, lambda: not panel.task_busy(), 300), panel.message.text()
        settle(qapp, 0.3)

    def row_of(table, pkg: str) -> int:  # noqa: ANN001
        return [table.item(r, A_PKG).text() for r in range(table.rowCount())].index(pkg)

    fx = make_combo_project(WORK / "recipe_split", chit=True)
    app = fx.app()
    ps, links = app.project_service, app.recipe_links
    ps.update_package(PackageSpec("pkg_s", 6.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))))
    links.set_applies_to("bend", "bend_std", ["pkg_a", "pkg_b", "pkg_s"])
    links.save_method("bend", replace(BEND_METHOD, method_id="bend_alt", conditions=(BEND_METHOD.conditions[0],),
                                      applies_to=("pkg_a",)))
    win = MainWindow(app, poll_interval_ms=50)
    win.resize(*size)
    win.show()
    _example_header(win, r"D:\projects\combo_demo")
    assert win.minimumSizeHint().width() <= size[0] and win.minimumSizeHint().height() <= size[1]
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    bend = mp.bend
    bend.select_method("bend_std")

    # 33a 위치 조건(방법): 시험 레시피 줄 [방법 ▾] + 조건 표(키·전면/후면·굽힘선·스팬 이동·케이스 수)
    bend.show_tab("conditions")
    bend.conditions.table.selectRow(0)
    snap(win, "33a_method_conditions", 1.0)

    # 33b 지그·치수 + 마찰(방법 값, 저장 전 배지 "미저장")
    bend.show_tab("jig")
    ed = bend.method_editor
    _friction_example(qapp, ed.friction, above=list(ed.spins[BEND_METHOD.test_id].values())[-1])
    snap(win, "33b_method_jig_friction", 1.0)

    # 33c 적용 PKG: [미리보기] → 통과 2 · 실패 1(스팬보다 짧은 pkg_s), 통과 행(pkg_a)을 골라 3D
    bend.show_tab("applies")
    assert bend.apply_and_generate(), bend.message.text()
    idle(bend)
    t = bend.applies.table
    t.setFocus()
    t.setCurrentCell(row_of(t, "pkg_a"), A_PKG)
    settle(qapp, 0.5)
    snap(win, "33c_applies_preview_3d", 1.4)

    # 33d 조합 현황: 확정 → pkg_b 케이스 연결 → pkg_b 두께 변경 = 그 행만 재확정 필요, 고른 칸 사유 줄
    for kind, m, pkgs in (("bend", "bend_std", ["pkg_a", "pkg_b"]), ("bend", "bend_alt", ["pkg_a"]),
                          ("rig", CHIT_METHOD_ID, ["pkg_a", "pkg_b"])):
        res = links.confirm_combos(kind, m, pkgs)
        assert all(r.error is None for r in res), [r.error for r in res]
    for cid, cond in (("bend_b_front", "bend_std:front"), ("bend_b_rear", "bend_std:rear")):
        ps.add_case(links.case_for_condition("bend", cond, cid, ps.specimen_for("pkg_b")), join_stages=False)
        links.autolink_new_case(cid)
    thicker(app, "pkg_b")
    mp.reload_project()
    bend.select_method("bend_std")
    bend.show_tab("matrix")
    bend.matrix.select_cell("bend_std", "pkg_b")
    bend.matrix.table.setFocus()
    settle(qapp, 0.5)
    assert bend.matrix.reason.text(), "사유 줄이 비었다"
    _scroll_to(qapp, bend.matrix.confirm_all_btn)                  # 표 아래 사유 줄·[선택 조합 확정]까지 보이게
    snap(win, "33d_combo_matrix_reason", 1.0)
    win.pages["model"].parentWidget().parentWidget().verticalScrollBar().setValue(0)

    # 33e CHIT 적용 PKG: 방법 chit_rear × pkg_a·pkg_b [미리보기] → 통과 1/1, pkg_a 행 3D
    mp.test_tabs.enable("impact")                     # [+ 시험] → 소형충격(CHIT 케이스가 아직 없음)
    ch = mp.chit
    ch.select_method(CHIT_METHOD_ID)
    ch.show_tab("applies")
    assert ch.generate(), ch.message.text()
    assert pump(qapp, lambda: not ch.busy, 300), ch.message.text()
    settle(qapp, 0.5)
    t = ch.applies.table
    t.setFocus()
    t.setCurrentCell(row_of(t, "pkg_a"), A_PKG)
    snap(win, "33e_chit_applies_preview", 1.4)

    # 33f 케이스별 하중: 조건(m:key)·PKG 열 콤보, 4 케이스(pkg_a 2 · pkg_b 2)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    bend.show_tab("loads")
    bend.loads.table.selectRow(2)
    snap(win, "33f_case_loads_condition_pkg", 1.0)

    # 33g 3단계: 레시피 열 = 조합 상태, 역할 콤보, 재확정 필요 케이스 → 상태 줄 + [2단계에서 확정]
    data = win.pages["data"]
    win.tabs.setCurrentWidget(data)
    data.select_case("bend_b_front")
    assert data.jump_btn.isVisibleTo(data), data.status_label.text()
    snap(win, "33g_stage3_status_jump", 1.0)

    # 33h 4단계 고르기 창: [PKG ▾] pkg_b로 거름 → 골라 둔 pkg_a 케이스는 "⚠ 다른 PKG", 창을 창 위에 겹쳐 찍는다
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose(RECIPE_PATH)
    settle(qapp, 0.5)
    dlg = st.picker_dialog(0)
    dlg.show()
    dlg.pkg_filter.setCurrentIndex(dlg.pkg_filter.findData("pkg_b"))
    ids = list(dlg.case_ids())
    dlg.case_list.setCurrentRow(ids.index("bend_b_front"))
    settle(qapp, 0.8)
    _no_hscroll(dlg, "33h dialog")
    _no_hscroll(win, "33h")
    _overlay(win.grab(), dlg.grab(), dlg.windowTitle()).save(str(out / "33h_stage4_pkg_filter.png"))
    shots.append("33h_stage4_pkg_filter")
    dlg.close()

    # 33i E0 PKG 고르기·복사: [PKG ▾] pkg_b → 새 ID pkg_c → [PKG 복사] → 편집기가 pkg_c
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    assert mp.select_package("pkg_b"), mp.pkg_message.text()
    mp.pkg_new_id.setText("pkg_c")
    mp.pkg_copy_btn.click()
    assert mp.package_editor.package_id == "pkg_c", mp.pkg_message.text()
    print("33i:", mp.pkg_message.text())
    snap(win, "33i_pkg_select_copy", 1.2)
    # 같은 화면 + [PKG ▾] 목록(고르기): 목록 창을 콤보 아래에 겹쳐 다시 찍는다
    cb = mp.pkg_combo
    cb.showPopup()
    settle(qapp, 0.5)
    popup = cb.view().window()
    _overlay(win.grab(), popup.grab(), "", cb.mapTo(win, QPoint(0, cb.height() + 2))).save(
        str(out / "33i_pkg_select_copy.png"))
    cb.hidePopup()
    win.close()


def coupon_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """48 시편 설계 탭(단계 27 T2-1, 1280×720): PKG 쪽과 테이프 시편(DCB·ENF) 쪽. 값은 모두 예시 값이다."""
    from ap_pkg_matfit.ui.main_window import MainWindow

    size = (1280, 720)
    _korean_matplotlib()
    app = make_project(WORK / "coupon", budgets=(6, 4)).app()
    win = MainWindow(app, poll_interval_ms=50)
    win.resize(*size)
    win.show()
    _example_header(win, r"D:\projects\demo")
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    ce, mt = mp.coupon_editor, mp.material_table

    def snap(name: str) -> None:
        settle(qapp, 0.8)
        assert win.minimumSizeHint().width() <= size[0] and win.minimumSizeHint().height() <= size[1]
        _no_hscroll(win, name, ("재료 이름", "계수"))                  # 재료 표 안쪽은 열이 많아 봐준다
        win.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def top() -> None:
        _scroll_top(qapp, mp.card_title, 40)

    snap("48a_pkg_only")
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("tape"))      # 테이프 시편을 처음 만드는 길
    assert ce.new_coupon() == "dcb"
    mp.show_side("pkg")
    snap("48b_both_kinds_pkg_side")
    mp.show_side("tape")
    snap("48c_dcb")
    ce.select_kind("enf")
    snap("48h_enf_not_made")
    ce.select_kind("dupont")
    snap("48i_dupont_not_made")
    ce.select_kind("enf")
    assert ce.new_coupon() == "enf"
    snap("48d_enf")
    ce.select_kind("dcb")
    win.activateWindow()
    ce.crack_spin.setFocus()
    snap("48e_crack_focus")
    ce.crack_spin.setValue(ce.length_spin.value() + 10.0)
    snap("48f_crack_error")
    ce.crack_spin.setValue(ce.length_spin.value() - 15.0)
    assert mp.save_package(), mp.pkg_message.text()
    snap("48g_short_bond_saved")
    ce.crack_spin.setValue(50.0)
    assert mp.save_package(), mp.pkg_message.text()
    mt.extra_check.setChecked(True)
    _scroll_top(qapp, mt.propose_btn, 64)
    mt.table.horizontalScrollBar().setValue(mt.table.horizontalScrollBar().maximum())
    snap("48j_material_columns")
    top()
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    mp.bend.show_tab("applies")
    snap("48k_bend_target_pkg")
    win.close()


def tape_fit_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """50 테이프 단계(단계 27 T2-2, 1280×720): 템플릿 `tape_static`의 예시 값과 합성 데이터, 솔버는 Mock이다."""
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
    from ap_pkg_matfit.ui.main_window import MainWindow
    from ap_pkg_matfit.ui.pages.stage_page import C_KEYS
    from tests.fixtures.make_project import FakeClock, Sleeper, submit_and_run

    size = (1280, 720)
    recipe = "recipes/tape_static.yaml"

    def open_demo(name: str):  # noqa: ANN202
        root = WORK / name
        root.mkdir(parents=True)
        app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
        pt.create_project(app.project_service, "tape_static", "demo", "Demo", "mock_test", links=app.recipe_links)
        return app

    def window(app):  # noqa: ANN001, ANN202
        win = MainWindow(app, poll_interval_ms=50)
        win.resize(*size)
        win.show()
        _example_header(win, r"D:\projects\demo")
        return win

    def snap(win, name: str, dlg=None) -> None:  # noqa: ANN001
        settle(qapp, 0.8)
        assert win.minimumSizeHint().width() <= size[0] and win.minimumSizeHint().height() <= size[1]
        _no_hscroll(win, name, ("재료 이름", "계수"))                  # 재료 표 안쪽은 열이 많아 봐준다
        pic = win.grab()
        if dlg is not None:
            _no_hscroll(dlg, name)
            assert dlg.width() <= size[0] and dlg.height() + 30 <= size[1], (name, dlg.size())
            pic = _overlay(pic, dlg.grab(), dlg.windowTitle())
        pic.save(str(out / f"{name}.png"))
        shots.append(name)

    # 연한 점착제 수준의 예시 값: ENF 곡선은 테이프의 강도와 파괴 에너지에 거의 영향을 받지 않는다
    soft = open_demo("tape_soft")
    soft.project_service.update_baseline({"tape.static_e": 1.0, "tape.coh_e": 1.0, "tape.coh_g": 0.35, "tape.coh_t0": 0.5,
                                          "tape.coh_s0": 0.4, "tape.coh_g1c": 0.5, "tape.coh_g2c": 0.8})
    win = window(soft)
    page = win.pages["stage"]
    win.tabs.setCurrentWidget(page)
    page.picker.choose(recipe)
    page.table.item(0, C_KEYS).setText("")                          # 저장된 변수가 없는 새 단계처럼
    dlg = page.picker_dialog(0)
    dlg.show()
    assert pump(qapp, lambda: not dlg._judging)                     # noqa: SLF001 - 캡처 보조
    snap(win, "50a_pick_hard_to_fit", dlg)
    dlg.close()
    win.close()

    app = open_demo("tape_fit")
    win = window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    mp.show_side("tape")
    mp.coupon_editor.select_kind("dcb")
    mt = mp.material_table

    def estimate(name: str, apply: bool) -> None:
        def show(d) -> None:  # noqa: ANN001
            d.show()
            assert pump(qapp, lambda: not d.busy.isVisibleTo(d))
            snap(win, name, d)
            if apply:
                d.apply_btn.click()
            d.close()
        mt._estimator.run_dialog = show                             # noqa: SLF001 - 캡처 보조
        _scroll_top(qapp, mt.propose_btn, 64)
        assert mt.estimate_btn.isEnabled(), mt.estimate_btn.toolTip()
        mt.estimate_btn.click()

    estimate("50b_estimate", apply=True)
    snap(win, "50c_applied")
    assert mp.save_package(), mp.pkg_message.text()
    ps = app.project_service
    first = ps.load().case("dcb_1")
    ps.add_case(replace(first, case_id="dcb_2", dataset_id=None), join_stages=False)
    c = ps.dataset_curves("dcb_1")[0]
    half = CurveSeries(c.x, c.y / 2.0, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None, synthetic=True,
                       label="r01")
    ps._register_dataset("dcb_2", [half], BandSpec())               # noqa: SLF001 - 캡처 보조
    mt.refresh_estimate()
    estimate("50b2_estimate_two_cases", apply=False)

    data = win.pages["data"]
    win.tabs.setCurrentWidget(data)
    data.select_case("dcb_1")
    snap(win, "50d_data_note")
    win.close()

    done = open_demo("tape_done")
    rid = submit_and_run(done, recipe)
    win = window(done)
    report = win.pages["report"]
    win.tabs.setCurrentWidget(report)
    report.set_run(rid)
    example = rf"D:\projects\demo\runs\{rid}\publish\report.html"        # 공개 캡처: 작업 경로 대신 예시 경로
    report.path_label.setText(example)
    snap(win, "50e_results")
    # 운동 에너지 경고 줄: Mock 결과에는 에너지 기록이 없어 최적 후보에 표시를 넣어 찍는다
    evs = done.project_root / "runs" / rid / "results" / "stage1" / "evaluations.json"
    rows = json.loads(evs.read_text(encoding="utf-8"))
    for ev in (e for c in rows for e in c["evaluations"] if e["case_id"] == "dcb_1"):
        ev["notes"] = ["kinetic_energy_high"]
    evs.write_text(json.dumps(rows), encoding="utf-8")
    report.refresh()
    report.path_label.setText(example)
    snap(win, "50e2_results_warning")
    win.close()


def tape_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """49 테이프 정적 탭(단계 27 T2-2, 1280×720): 템플릿 tape_static의 예시 값. 마지막 세 장은 시편이 없는 PKG 프로젝트,
    시편을 고친 뒤, 판의 재료 값이 빈 때다."""
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.ui.main_window import MainWindow

    size = (1280, 720)
    _korean_matplotlib()
    root = WORK / "tape"
    if root.exists():
        shutil.rmtree(root)
    app = build_app(root, "mock_test", AppOverrides(launch_worker=False))
    pt.create_project(app.project_service, "tape_static", "demo", "Demo", "mock_test", links=app.recipe_links)

    def opened(a) -> tuple:  # noqa: ANN001 - (창, 모델 페이지, 테이프 패널)
        win = MainWindow(a, poll_interval_ms=50)
        win.resize(*size)
        win.show()
        _example_header(win, r"D:\projects\demo")
        mp = win.pages["model"]
        win.tabs.setCurrentWidget(mp)
        mp.sub_tabs.setTabVisible(mp.tab_index["tape"], True)
        mp.sub_tabs.setCurrentIndex(mp.tab_index["tape"])
        return win, mp, mp.test_panels["tape"]

    def snap(win, name: str) -> None:  # noqa: ANN001
        settle(qapp, 0.8)
        assert win.minimumSizeHint().width() <= size[0] and win.minimumSizeHint().height() <= size[1]
        _no_hscroll(win, name, ("재료 이름", "계수"))
        win.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def preview(tp) -> None:  # noqa: ANN001
        assert tp.apply_and_generate(), tp.message.text()
        assert pump(qapp, lambda: not tp.task_busy(), 60), tp.message.text()

    win, mp, tp = opened(app)
    ed = tp.method_editor
    snap(win, "49a_jig")
    win.activateWindow()
    ed.focus_key("enf.span_mm")
    _scroll_top(qapp, tp.tabs)                                         # 폼과 변수 도식이 함께 보이게
    snap(win, "49b_span_focus")
    ed.fields["dcb.load_mode"].setCurrentIndex(1)
    ed.focus_key("dcb.pin_height_mm")
    snap(win, "49c_hinge")
    ed.load(tp.method())                                               # 저장하지 않고 되돌린다
    tp.refresh_steps()
    preview(tp)
    tp.show_tab("loads")
    snap(win, "49d_loads")
    tp.show_tab("applies")
    _scroll_top(qapp, tp, 400)                                         # 오른쪽 보기가 다 보이게 맨 위로
    snap(win, "49e_target_dcb_3d")
    tp.show_tab("matrix")
    snap(win, "49f_matrix")
    tp.show_tab("applies")
    tp.view_tabs.setCurrentIndex(1)
    snap(win, "49g_dcb_side")
    tp.applies.select_package("enf_demo")
    tp.show_package("enf_demo")
    snap(win, "49i_enf_side")
    tp.view_tabs.setCurrentIndex(0)
    snap(win, "49h_enf_3d")
    tp.show_tab("jig")
    ed.fields["enf.span_mm"].setValue(200.0)                           # 시편보다 긴 스팬
    preview(tp)
    tp.goto_issue_field()
    _scroll_top(qapp, tp.tabs)
    snap(win, "49j_bad_span")
    ed.fields["enf.span_mm"].setValue(100.0)
    preview(tp)
    win.close()

    win, mp, tp = opened(make_project(WORK / "tape_empty", budgets=(6, 4)).app())
    assert tp.new_method(), tp.message.text()
    tp.show_tab("applies")
    snap(win, "49k_no_coupon")
    win.close()

    win, mp, tp = opened(app)
    mp._open_design("tape", tp)
    ce = mp.coupon_editor
    ce.length_spin.setValue(ce.length_spin.value() + 10.0)
    assert mp.save_package(), mp.pkg_message.text()
    settle(qapp, 0.4)
    _scroll_top(qapp, mp.pkg_save_btn, 400)
    snap(win, "49l_coupon_changed")
    win.close()

    app.project_service.update_baseline({}, clear=("arm.nu",))         # 판의 재료 값이 비면 하중을 맞추지 못한다
    win, mp, tp = opened(app)
    tp.show_tab("loads")
    _scroll_top(qapp, tp.tabs)
    snap(win, "49m_loads_waiting")
    win.close()


def tape_impact_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """51 테이프 고속(단계 28): 템플릿 `tape_static_fast`의 예시 값과 합성 데이터, 솔버는 Mock이다. 두 창 크기로 찍는다."""
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.ui.main_window import MainWindow
    from ap_pkg_matfit.ui.pages.recipe_library_dialogs import RecipeLoadDialog
    from tests.fixtures.make_project import FakeClock, Sleeper, submit_and_run

    recipe, key = "recipes/tape_static_fast.yaml", "tape_impact"
    _korean_matplotlib()
    root = WORK / "tape_impact"
    root.mkdir(parents=True)
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    pt.create_project(app.project_service, "tape_static_fast", "demo", "Demo", "mock_test", links=app.recipe_links)
    rid = submit_and_run(app, recipe)

    for size, tail in (((1280, 720), ""), ((1600, 900), "_wide")):
        win = MainWindow(app, poll_interval_ms=50)
        win.resize(*size)
        win.show()
        _example_header(win, r"D:\projects\demo")

        def snap(name: str, dlg=None) -> None:  # noqa: ANN001, B023
            settle(qapp, 0.8)
            assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720      # noqa: B023
            _no_hscroll(win, name, ("재료 이름", "계수", "항목", "시작 시각"))    # noqa: B023 - 열이 많은 표 안쪽
            pic = win.grab()                                           # noqa: B023
            if dlg is not None:
                _no_hscroll(dlg, name)
                pic = _overlay(pic, dlg.grab(), dlg.windowTitle())
            pic.save(str(out / f"{name}{tail}.png"))                   # noqa: B023
            shots.append(f"{name}{tail}")                              # noqa: B023

        mp = win.pages["model"]
        win.tabs.setCurrentWidget(mp)
        mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
        mp.show_side("tape")
        ce, mt = mp.coupon_editor, mp.material_table
        ce.select_kind("dupont")
        snap("51a_frame")
        _scroll_top(qapp, mt.propose_btn, 64)
        mt.table.horizontalScrollBar().setValue(mt.table.horizontalScrollBar().maximum())
        snap("51b_material_rate_columns")

        def show_estimate(d) -> None:  # noqa: ANN001
            d.show()
            assert pump(qapp, lambda: not d.busy.isVisibleTo(d))
            snap("51c_estimate", d)                                    # noqa: B023
            d.close()
        mt._estimator.run_dialog = show_estimate                       # noqa: SLF001 - 캡처 보조
        assert mt.estimate_btn.isEnabled(), mt.estimate_btn.toolTip()
        mt.estimate_btn.click()

        mp.sub_tabs.setCurrentIndex(mp.tab_index[key])
        tp = mp.test_panels[key]
        ed = tp.method_editor
        tp.show_tab("rig")
        _scroll_top(qapp, tp, 400)
        snap("51d_rig")
        tp.show_tab("jig")
        _scroll_top(qapp, tp.tabs)
        win.activateWindow()
        ed.focus_key("jig_plate.opening.diameter_mm")
        snap("51e_jig_circle")
        ed.opening.shape_buttons["rect"].click()
        ed.focus_key("jig_plate.opening.size_a_mm")
        snap("51f_jig_rect")
        ed.load(tp.method())                                           # 저장하지 않고 되돌린다
        tp.refresh_steps()
        assert tp.apply_and_generate(), tp.message.text()
        assert pump(qapp, lambda: not tp.task_busy(), 120), tp.message.text()     # noqa: B023
        tp.show_tab("loads")
        _scroll_top(qapp, tp.tabs)
        snap("51g_loads")
        tp.show_tab("applies")
        snap("51h_target_3d")
        tp.show_tab("matrix")
        snap("51i_matrix")

        data = win.pages["data"]
        win.tabs.setCurrentWidget(data)
        data.select_case("frame_2")
        snap("51j_data")

        page = win.pages["stage"]
        win.tabs.setCurrentWidget(page)
        page.picker.choose(recipe)
        snap("51k_plan")
        dlg = page.picker_dialog(1)
        dlg.show()
        assert pump(qapp, lambda: not dlg._judging)                    # noqa: SLF001, B023 - 캡처 보조
        snap("51l_fit_keys", dlg)
        dlg.close()

        win.tabs.setCurrentWidget(win.pages["monitor"])
        win.attach_run(rid, 0)
        snap("51m_monitor")
        report = win.pages["report"]
        win.tabs.setCurrentWidget(report)
        report.set_run(rid)
        report.path_label.setText(rf"D:\projects\demo\runs\{rid}\publish\report.html")        # 공개 캡처: 예시 경로
        report.stage_combo.setCurrentIndex(1)                          # 고속 단계의 지표와 곡선
        report.stage_combo.activated.emit(1)
        snap("51n_results")

        win.tabs.setCurrentWidget(mp)
        rigs, rig = tp.library_rigs()
        dlg = RecipeLoadDialog(app.recipe_library, key, rigs, rig, tp.library_subject, win)
        dlg.resize(940, 640)
        dlg.show()
        dlg.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        snap("51o_library", dlg)
        dlg.close()
        win.close()


def v1_convert_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """34 v1 → v2 변환(단계 18 D3 §6.2, 1280×720 안): 34a 계획 · 34b 진행 · 34c 결과 · 34d 복사본 조합 현황(재확정 필요).
    원본은 v1 빌더 시나리오(굽힘 + CHIT 템플릿, 끝나지 않은 실행 있음 — 값은 모두 예시 값)."""
    from PySide6.QtGui import QColor, QPixmap

    from ap_pkg_matfit.bootstrap import AppOverrides, build_app, build_v1_migration
    from ap_pkg_matfit.ui import theme
    from ap_pkg_matfit.ui.main_window import MainWindow
    from ap_pkg_matfit.ui.v1_convert import V1ConvertDialog
    from tests.fixtures.v1_projects import build_v1

    size = (1280, 720)
    root = WORK / "v1_convert"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    src = build_v1(root / "pkg_demo", "tpl_standard_2stage").root

    def on_screen(dlg, name: str, sec: float = 0.6) -> None:  # noqa: ANN001 - 1280×720 바탕 위 대화상자
        settle(qapp, sec)
        base = QPixmap(*size)
        base.fill(QColor(theme.BG))
        _overlay(base, dlg.grab(), dlg.windowTitle()).save(str(out / f"{name}.png"))
        shots.append(name)

    gate, entered = threading.Event(), threading.Event()

    class Paused:          # 진행 장면: 복사 중간에 잠깐 멈춘다
        def __init__(self, inner) -> None:  # noqa: ANN001
            self._inner = inner

        def __getattr__(self, name: str):  # noqa: ANN204
            return getattr(self._inner, name)

        def convert(self, src_, dest=None, *, hardlink=True, progress=None, cancel=None):  # noqa: ANN001, ANN201
            seen = {"n": 0}

            def held() -> bool:
                seen["n"] += 1
                time.sleep(0.02)                               # 진행 알림(0.1 s마다)이 화면에 닿게
                if seen["n"] == 40:
                    entered.set()
                    gate.wait(60)
                return bool(cancel and cancel())
            return self._inner.convert(src_, dest, hardlink=hardlink, progress=progress, cancel=held)

    dlg = V1ConvertDialog(src, Paused(build_v1_migration()))
    dlg.show()
    assert pump(qapp, lambda: dlg.plan is not None or dlg.error is not None, 120), "계획"
    dlg.warn_box.toggle_btn.setChecked(True)
    on_screen(dlg, "34a_v1_plan")
    dlg.convert_btn.click()
    assert pump(qapp, lambda: entered.is_set(), 120), "진행"
    settle(qapp, 0.4)
    on_screen(dlg, "34b_v1_progress", 0.2)
    gate.set()
    assert pump(qapp, lambda: dlg.outcome is not None or dlg.error is not None, 300), dlg.fail_text.text()
    on_screen(dlg, "34c_v1_result")
    dest = dlg.outcome.dest
    dlg.close()
    app = build_app(Path(dest), "mock_test", AppOverrides(launch_worker=False))
    win = MainWindow(app, poll_interval_ms=50)
    win.resize(*size)
    win.show()
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    settle(qapp, 0.8)
    bend = mp.bend
    bend.show_tab("matrix")
    mx = bend.matrix
    cells = [(m, p) for m in mx.methods for p in mx.packages if mx.cell(m, p) is not None]
    if cells:
        mx.select_cell(*cells[0])
        mx.table.setFocus()
    settle(qapp, 0.5)
    _scroll_to(qapp, mx.confirm_all_btn)                       # 사유 줄("v1 변환 — 다시 확정 …")까지 보이게
    settle(qapp, 0.8)
    _no_hscroll(win, "34d_v1_copy_combos")
    win.grab().save(str(out / "34d_v1_copy_combos.png"))
    shots.append("34d_v1_copy_combos")
    win.close()



def verify_scenes(qapp: QApplication, out: Path, shots: list[str]) -> None:
    """47 가상검증 화면(단계 19 B V2a, 1280×720, 가로 스크롤 없음 단정). 프로젝트는 시험 공용 자료
    `tests/fixtures/verify_project.py`(템플릿 chit_impact + PKG B, 굽힘 방법 A·B 확정, CHIT 방법 A만 확정, 합성 카드·합성
    데이터)이고 솔버는 Mock이다. 값·이름은 모두 예시다."""
    from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
    from ap_pkg_matfit.domain.errors import ErrorCode
    from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
    from ap_pkg_matfit.ui.main_window import MainWindow
    from ap_pkg_matfit.ui.pages.material_cards_page import CardPickDialog
    from tests.fixtures.chit_project import RECIPE_PATH, ChitProject, register_truth
    from tests.fixtures.make_project import FakeClock, Sleeper
    from tests.fixtures.verify_project import B, verify_template

    size = (1280, 720)
    _korean_matplotlib()

    def snap(w, name: str, sec: float = 0.8, allow: tuple[str, ...] = ()) -> None:  # noqa: ANN001
        settle(qapp, sec)
        _no_hscroll(w, name, allow)
        w.grab().save(str(out / f"{name}.png"))
        shots.append(name)

    def worker() -> threading.Thread:
        t = threading.Thread(target=app.worker.run_once, daemon=True)
        t.start()
        return t

    tpl = verify_template(WORK / "verify_demo")
    os.environ[LIBRARY_ENV] = str(tpl.base / "global_library")      # 이 데모의 전역 카드 라이브러리
    gate = threading.Event()
    hold = {"armed": False, "n": 0}

    def on_submit(_job_id: str) -> None:        # 47d: 넷째 칸 제출에서 잠시 멈춘다(격자 실행 중 장면)
        if hold["armed"]:
            hold["n"] += 1
            if hold["n"] == 4:
                gate.wait(120)

    fx = ChitProject(tpl.root, RECIPE_PATH, FakeClock(), Sleeper())
    app = fx.app(MockOptions(on_submit=on_submit, fail_jobs=((".v2.b_rear", ErrorCode.NUMERICAL_FAILURE),)))
    register_truth(app)                         # 4 › 최적화 Stage 실행용 CHIT 데이터(Mock 참값, 합성)
    win = MainWindow(app, poll_interval_ms=50)
    win.resize(*size)
    win.show()
    _example_header(win, r"D:\projects\verify_demo")

    # 47a 4 › 최적화: 행을 고르면 [선택 Stage만 실행]
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose(RECIPE_PATH)
    settle(qapp, 0.3)
    st.table.selectRow(0)
    snap(win, "47a_plan_optimize", 1.0)
    st.run_stage_btn.click()
    opt = win.pages["auto"].panel.run_id
    print("47a 실행:", opt, st.message.text())
    worker().join(600)
    pump(qapp, lambda: str(app.run_service.status(opt).status) in ("succeeded", "completed_with_warnings",
                                                                     "gate_blocked", "failed"), 120)

    # 47b 4 › 가상검증: 설계안 3(기본 / emc 덮어쓰기 / PKG B) × 케이스 3, CHIT 케이스 PKG B ⚠ + 링크
    win.tabs.setCurrentWidget(st)
    win.set_mode("verify")
    vp = win.pages["verify_plan"]
    vp.wait_preview()
    for cid in ("chit_25", "chit_32"):
        vp.set_case_checked(cid, False)
    v2 = vp.add_variant()
    vp.set_label(v2, "EMC 교체")
    vp.set_override("emc", tpl.cards["eroding"])
    v3 = vp.add_variant()
    vp.set_label(v3, "PKG B")
    vp.set_package(v3, B)
    vp.select_variant(v2)
    vp.wait_preview()
    vp._say("")                                                    # noqa: SLF001 - 편집 안내 글 지움(장면)
    print("47b:", vp.count_label.text(), "|", vp.combo_text("c_new"))
    _scroll_top(qapp, st.mode_tabs, 20)                             # 하위 탭 [최적화 | 가상검증] ~ 설계안 재료
    snap(win, "47b_plan_verify", 1.0)
    _scroll_to(qapp, vp.run_btn, 60)                                # 아래: 케이스 ⚠ + 링크, 해석 n회
    snap(win, "47b_plan_verify_cases", 0.8)

    # 47c 가상검증 문맥 카드 고르기 창(가져오기 없음, [기본과 같음])
    dlg = CardPickDialog(app.material_cards, "emc", tpl.cards["eroding"], vp, clear_text="기본과 같음",
                         context="verify")
    dlg.resize(760, 520)
    dlg.show()
    dlg.select(tpl.cards["eroding"])
    settle(qapp, 0.8)
    _no_hscroll(win, "47c_verify_card_pick")
    pic = dlg.grab()
    base = win.grab()
    _overlay(base, pic, dlg.windowTitle() or "재료카드 고르기 — emc").save(str(out / "47c_verify_card_pick.png"))
    shots.append("47c_verify_card_pick")
    dlg.close()

    # 47d 5 › 가상검증: 실행 중 격자 + 잡 로그
    hold["armed"] = True
    rid = vp.run_verify()
    print("47d 실행:", rid, vp.message.text())
    runs = win.pages["verify_runs"]
    t = worker()
    pump(qapp, lambda: hold["n"] >= 4, 120)
    settle(qapp, 1.5)
    runs.refresh_grid()
    g = app.verify.grid(rid)
    cell = next((c for c in g.cells if c.state == "running"), None) or next(c for c in g.cells if c.state == "ok")
    runs.select_cell(cell.variant_id, cell.case_id)
    snap(win, "47d_run_verify_running", 1.0)
    gate.set()
    t.join(600)
    pump(qapp, lambda: str(app.run_service.status(rid).status) in ("succeeded", "completed_with_warnings", "failed"),
         120)
    settle(qapp, 1.0)
    runs.refresh_runs()
    runs.refresh_grid()
    runs.select_cell(v2, "b_front")
    snap(win, "47e_run_verify_done", 1.0)

    # 47f 6 › 가상검증: 케이스 × 설계안 표 + 겹친 곡선(시험 = 회색 점선)
    win.tabs.setCurrentWidget(win.pages["report"])
    res = win.pages["verify_result"]
    res.set_run(rid)
    res.select_case("b_front")
    snap(win, "47f_result_verify", 1.2)

    # 47g 5 › 최적화: 가상검증 실행은 목록에 없다
    win.set_mode("optimize")
    win.tabs.setCurrentWidget(win.pages["monitor"])
    auto = win.pages["auto"]
    auto.refresh_runs()
    print("47g 목록:", auto.run_ids(), "가상검증:", rid in auto.run_ids())
    # 기존 RunPanel 최소 폭(약 930 px, 단계 19 B 전과 같음) 때문에 1280 폭에서는 왼쪽 실행 목록이 좁아 가로 스크롤된다.
    snap(win, "47g_run_optimize_list", 1.2, allow=("시작 시각",))

    # 47h 1. 환경 › 재료카드 라이브러리: '가상검증' 열·칩, 덮어쓰기에 쓴 카드의 쓰임
    env = win.pages["env"]
    win.tabs.setCurrentWidget(env)
    env.sub_tabs.setCurrentIndex(env.cards_tab_index)
    lib = env.material_cards
    lib.select(tpl.cards["eroding"])
    _scroll_to(qapp, lib.kinds_table, 20)                           # 아래 '종류' 표의 '가상검증' 열까지
    # 값 표(4열)는 1280 폭 오른쪽 칸(약 376 px)에서 기존처럼 1 px 가로 스크롤된다(단계 18 L2 그대로).
    snap(win, "47h_env_library_verify_column", 1.0, allow=("파라미터", "codeView"))   # 카드 원문은 줄바꿈 없음

    # (V2b) 47k 6 › 가상검증 [리포트 열기]: 배경 작업으로 HTML을 만든 뒤 브라우저로 연다(캡처는 브라우저를 띄우지 않고
    # 47l에서 headless로 그 HTML을 찍는다)
    from PySide6.QtGui import QDesktopServices

    opened: list[str] = []
    real_open = QDesktopServices.openUrl
    QDesktopServices.openUrl = lambda url: opened.append(url.toLocalFile()) or True   # type: ignore[method-assign]
    try:
        win.set_mode("verify")
        win.tabs.setCurrentWidget(win.pages["report"])
        res.set_run(rid)
        res.select_case("b_front")
        settle(qapp, 0.5)
        res.open_btn.click()
        res.wait_report(120000)
        print("47k 리포트:", opened, res.message.text())
        snap(win, "47k_result_verify_report", 1.0)
    finally:
        QDesktopServices.openUrl = real_open                                         # type: ignore[method-assign]
    if opened and html_shot(Path(opened[0]), out / "47l_verify_report_html.png", 1280, 2900):
        shots.append("47l_verify_report_html")
    win.close()
    verify_register_scenes(qapp, out, shots, size)


def verify_register_scenes(qapp: QApplication, out: Path, shots: list[str], size: tuple[int, int]) -> None:
    """47i·47j(V2b §8.1): 데모 프로젝트(Mock 최적화)에서 승인 → [물성 카드 내보내기] → [재료카드 라이브러리에 등록] 뒤
    6 › 최적화 메시지와 1. 환경 › 재료카드 라이브러리(같은 전역 라이브러리 — 가상검증 데모 카드와 함께 보인다)."""
    from ap_pkg_matfit.ui.main_window import MainWindow

    demo = make_project(WORK / "verify_register", budgets=(6, 4))
    app = demo.app()
    win = MainWindow(app, poll_interval_ms=50)
    win.resize(*size)
    win.show()
    _example_header(win, r"D:\projects\pkg_demo")
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose(demo.recipe_path)
    settle(qapp, 0.3)
    st.run_btn.click()
    rid = win.pages["auto"].panel.run_id
    t = threading.Thread(target=app.worker.run_once, daemon=True)
    t.start()
    t.join(600)
    pump(qapp, lambda: str(app.run_service.status(rid).status) in ("succeeded", "completed_with_warnings"), 120)
    rep = win.pages["report"]
    win.tabs.setCurrentWidget(rep)
    rep.set_run(rid)
    settle(qapp, 0.8)
    rep.reviewer_edit.setText("eng.kim")
    rep.reason_edit.setPlainText("게이트 통과 · 독립 순위 검증 일치")
    rep.approve_btn.click()
    rep.publish_btn.click()
    rep.register_cards()                    # 배경 작업(19b §15 보완) — 끝날 때까지 기다린다
    rep.wait_register(60000)
    entries = rep.registered
    print("47i 등록:", [(e.name, e.kind) for e in entries], "|", rep.message.text())
    settle(qapp, 0.5)
    _scroll_to(qapp, rep.message, 20)
    settle(qapp, 1.2)
    _no_hscroll(win, "47i_report_register")
    # 예시 경로(공개 캡처) — 폴링이 다시 채우므로 찍기 바로 앞에 바꾼다
    rep.path_label.setText(rf"D:\projects\pkg_demo\runs\{rid}\publish\report.html")
    win.grab().save(str(out / "47i_report_register.png"))
    shots.append("47i_report_register")
    win.open_card_library()
    lib = win.pages["env"].material_cards
    if entries:
        lib.select(entries[0].card_id)
    settle(qapp, 1.0)
    _no_hscroll(win, "47j_env_library_registered", ("파라미터", "codeView"))
    win.grab().save(str(out / "47j_env_library_registered.png"))
    shots.append("47j_env_library_registered")
    win.close()


if __name__ == "__main__":
    raise SystemExit(main())
