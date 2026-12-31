"""6탭 GUI(offscreen): 탭 제목·순서, 시험 데이터 트리밍·등록, 층 수 변경 모델 생성, 병렬 Stage 저장·검증,
수동 Lock 확정 버튼, 최근 프로젝트·템플릿, 단위 표기, 폰트 경고 없음."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt

from ap_pkg_matfit.domain.units import UNIT_SYSTEM_LABEL
from ap_pkg_matfit.ui.pages.monitor_page import CONFIRM_TEXT
from ap_pkg_matfit.ui.pages.stage_page import C_EVALS, C_KEYS
from tests.fixtures.combo_project import confirm_bend_method
from tests.fixtures.make_project import make_project
from tests.ui.conftest import BUDGETS
from tests.ui.test_ui_smoke import run_worker_thread, submit_auto

TITLES = ("1. 환경", "2. 모델(PKG·시험)", "3. 시험 케이스·데이터", "4. 해석 계획", "5. 실행·진행 상황", "6. 결과·리포트")
OK = ("succeeded", "completed_with_warnings")


def _no_findfont(recwarn) -> None:
    assert not [w for w in recwarn if "findfont" in str(w.message)]


def _reversal_csv(path, n_up: int = 180, n_back: int = 12) -> int:
    """CP949 헤더, 변위가 n_up-1에서 꺾여 줄어드는(파손 후 역전) 합성 굽힘 곡선. 추천 끝점을 돌려준다."""
    x_up = np.linspace(0.0, 0.45, n_up)
    y_up = 60.0 * x_up / 0.45 * np.exp(-((x_up - 0.40) / 0.25) ** 2 * 0.3)
    y_up[-8:] = y_up[-9] * np.linspace(0.9, 0.3, 8)               # 피크 뒤 급강하(파손)
    x_back = 0.45 - np.linspace(0.002, 0.03, n_back)
    y_back = np.linspace(y_up[-1] * 0.8, 0.5, n_back)
    lines = ["변위(mm),하중(N)"] + [f"{a:.6f},{b:.6f}" for a, b in zip(np.r_[x_up, x_back], np.r_[y_up, y_back])]
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("cp949"))
    return n_up - 1


def test_six_tabs_titles_order_and_unit_label(make_window, recwarn):
    win = make_window()
    assert win.tabs.count() == 6
    assert tuple(win.tabs.tabText(i) for i in range(6)) == TITLES
    for i, key in enumerate(win.tab_keys):
        win.tabs.setCurrentIndex(i)
        assert win.tabs.currentWidget() is win.pages[key]
    assert win.unit_label.text().endswith(UNIT_SYSTEM_LABEL) and UNIT_SYSTEM_LABEL == "ton-mm-s-N-MPa-mJ"
    assert "fit" not in win.pages and win.pages["monitor"].auto is win.pages["auto"]
    for key, sub in (("stage", "verify_plan"), ("monitor", "verify_runs"), ("report", "verify_result")):
        assert win.pages[key].verify is win.pages[sub]
    _no_findfont(recwarn)


def test_button_names_follow_results(make_window):
    """버튼 이름은 결과가 보이게, 연달아 누르던 버튼은 하나로, 누를 필요 없던 버튼은 없앤다."""
    win = make_window()
    p = win.pages
    assert p["env"].create_btn.text() == "새 프로젝트 만들기" and p["env"].save_btn.text() == "설정 저장"
    assert not hasattr(p["env"], "save_overrides_btn") and not hasattr(p["env"], "recipe_save_btn")
    assert p["model"].bend.generate_btn.text() == "미리보기" and not hasattr(p["model"], "submit_btn")
    for ch in (p["model"].bend, p["model"].chit):                  # 두 시험 같은 버튼(공통 틀)
        assert (ch.generate_btn.text(), ch.confirm_btn.text()) == ("미리보기", "시험 레시피 확정")
    for m in (p["model"].bend, p["model"].chit):                   # 방법 화면: [새로 만들기] [복사] [삭제]
        assert (m.new_btn.text(), m.copy_btn.text(), m.delete_btn.text()) == ("새로 만들기", "복사", "삭제")
    ch = p["model"].chit
    assert not hasattr(ch, "iface_btn") and not hasattr(p["model"].import_panel, "apply_btn")
    assert not hasattr(p["data"], "preview_btn") and not hasattr(p["data"], "recommend_btn")
    assert p["data"].import_btn.text() == "데이터 등록"
    assert (p["stage"].save_btn.text(), p["stage"].run_btn.text()) == ("저장", "이 계획으로 실행")
    auto = p["auto"]
    assert not any(hasattr(auto, n) for n in ("picker", "load_btn", "validate_btn", "submit_btn"))
    assert auto.panel.resume_btn.text() == "이어서 실행"
    rep = p["report"]
    assert not hasattr(rep, "refresh_btn") and rep.publish_btn.text() == "물성 카드 내보내기"
    assert not hasattr(rep, "library") and not hasattr(rep, "study")          # 옛 6번 하위 탭(19b §5.3)
    assert p["stage"].run_stage_btn.text() == "선택 단계만 실행"
    assert (p["verify_plan"].run_btn.text(), p["verify_runs"].cancel_btn.text(), p["verify_runs"].resume_btn.text()) \
        == ("가상검증 실행", "취소", "이어서 실행")


def test_data_tab_cp949_trim_preview_and_import(make_window, project, tmp_path, recwarn):
    app = project.app()
    win = make_window(app)
    page = win.pages["data"]
    win.tabs.setCurrentWidget(page)
    src = tmp_path / "bend_cp949.csv"
    rec = _reversal_csv(src)
    page.select_case("bend_a_front")
    before = app.project_service.load().case("bend_a_front").dataset_id
    assert not hasattr(page, "preview_btn") and page.import_btn.text() == "데이터 등록"
    assert page.set_source(str(src)), page.message.text()     # 파일을 고르면 미리보기 자동 표시
    assert "CP949" in page.sniff_label.text() and "쉼표" in page.sniff_label.text()
    assert page.x_col.currentText() == "변위(mm)" and page.y_col.currentText() == "하중(N)"
    assert page.end_spin.value() == rec == page.preview.trim.recommended_end_index
    assert page.end_spin.maximum() == rec
    ax = page.figure.axes[0]
    n_reg = len(app.project_service.dataset_curves("bend_a_front"))
    styles = sorted(ln.get_linestyle() for ln in ax.lines)      # 등록 곡선 회색 실선 + 미리보기 파선·점선
    assert styles == sorted(["-"] * n_reg + ["--", ":"])
    assert "미리보기 · 미등록" in page.view_badge.text() and page.import_btn.text() == "이 케이스에 추가"
    valid = next(ln for ln in ax.lines if ln.get_linestyle() == "--")
    assert len(valid.get_xdata()) == rec + 1
    page.end_spin.setValue(rec - 20)                           # 끝점을 당기면 유효(파선)가 줄고 잘린 구간이 는다
    valid = next(ln for ln in page.figure.axes[0].lines if ln.get_linestyle() == "--")
    assert len(valid.get_xdata()) == rec - 19
    page.set_end(10 ** 6)                                      # 범위 밖 → 추천 끝점(최대)
    assert page.end_spin.value() == rec
    page._confirm_replace = lambda *_a: True                   # noqa: SLF001 - 교체 확인 창 대신
    page.replace_btn.click()
    case = app.project_service.load().case("bend_a_front")
    assert case.dataset_id and case.dataset_id != before, page.message.text()
    obs = app.project_service.observation("bend_a_front")
    assert abs(obs.target.x[-1] - 0.45) < 1e-9 and obs.failure_observed is True   # 역전 전 마지막 점까지
    assert abs(dict(case.load)["end_time"] - obs.target.x[-1] / dict(case.load)["velocity"]) < 1e-12
    _no_findfont(recwarn)


def test_fast_sampled_file_is_registered_to_the_end(make_window, project, tmp_path):
    """앞의 몇 행이 0이고 같은 변위가 이어지는 파일(UTF-8 아님): 끝까지 쓰고, 뒤로 간 구간은 원본을 함께 그리고 알린다."""
    app = project.app()
    win = make_window(app)
    page = win.pages["data"]
    win.tabs.setCurrentWidget(page)
    page.select_case("bend_a_front")
    t = [i / 4000 for i in range(4001)]
    src = tmp_path / "fast.csv"
    src.write_bytes(("Prüfer;Müller\nWeg;Kraft\nmm;N\n" + "".join(f"{0.45 * u:.3f};{30 * u:.4f}\n" for u in t)
                     ).replace(".", ",").encode("cp1252"))
    assert page.set_source(str(src)), page.message.text()
    assert "세미콜론" in page.sniff_label.text() and page.x_col.currentText() == "Weg [mm]" and page.y_col.currentText() == "Kraft [N]"
    assert page.end_spin.value() == page.end_spin.maximum() == 4000 and page.end_spin.minimum() >= 2
    assert "원본 4001점" in page.trim_label.text() and "CP1252" in page.message.text()
    page.import_selected(append=False)
    curve = app.project_service.dataset_curves("bend_a_front")[0]
    assert abs(curve.x[-1] - 0.45) < 1e-9 and abs(curve.y[-1] - 30.0) < 1e-9 and curve.x.size > 3900

    loop = [0.01 * i for i in range(31)] + [0.01 * i for i in range(29, 19, -1)] + [0.01 * i for i in range(20, 46)]
    src2 = tmp_path / "reload.csv"
    src2.write_text("Stroke(mm),Load(N)\n" + "".join(f"{x:.2f},{60 * x:.3f}\n" for x in loop), encoding="utf-8")
    assert page.set_source(str(src2)) and "뒤로 간" in page.message.text()
    lines = {ln.get_linestyle(): ln for ln in page.figure.axes[0].lines}
    assert len(lines[":"].get_xdata()) == len(loop) and list(lines["--"].get_xdata()) == sorted(set(lines["--"].get_xdata()))


def test_data_register_respects_user_end_point(make_window, project, tmp_path):
    """[데이터 등록]: 기본은 추천 끝점, 사용자가 그래프 클릭·칸으로 바꾼 끝점이 있으면 그 값으로 등록."""
    from types import SimpleNamespace

    app = project.app()
    win = make_window(app)
    page = win.pages["data"]
    win.tabs.setCurrentWidget(page)
    src = tmp_path / "bend_user_end.csv"
    rec = _reversal_csv(src)
    page.select_case("bend_a_front")
    page.path_edit.setText(str(src))
    page.path_edit.editingFinished.emit()                      # 경로 입력 → 자동 미리보기
    assert page.preview is not None and page.end_spin.value() == rec
    x_pick = float(page.preview.x[rec - 40])
    page._canvas_clicked(SimpleNamespace(inaxes=page.figure.axes[0], xdata=x_pick))   # noqa: SLF001 - 그래프 클릭
    assert page.end_spin.value() == rec - 40
    page._confirm_replace = lambda *_a: True                   # noqa: SLF001 - 교체 확인 창 대신
    page.replace_btn.click()
    obs = app.project_service.observation("bend_a_front")
    assert abs(obs.target.x[-1] - x_pick) < 1e-9, page.message.text()
    assert "끝점 " + str(rec - 40) in page.message.text()


def test_model_tab_layer_count_apply_and_generate(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    page = mp.bend
    ed = mp.package_editor
    assert ed.layers_spin.value() == 2
    assert page.new_method() == "bend_std"
    # 층 수 1: 표가 1행이 되고 [미리보기]가 1층 패키지를 자동 저장한 뒤 조건마다 메쉬·검사
    ed.layers_spin.setValue(1)
    assert ed.table.rowCount() == 1
    assert page.apply_and_generate(), page.message.text()
    assert [la.name for la in app.project_service.load().packages[0].layers] == ["die"]
    assert pump(lambda: not page.task_busy(), 60), page.message.text()
    assert "미리보기 완료" in page.message.text() and page.model_combo.count() >= 1
    # 층 수 3(새 층은 마지막 층 재료를 이어받음) + 층별 재료 모델 + 지그 스팬 → 미리보기 성공
    ed.set_layer_count(3)
    assert [la.material for la in ed.layers()] == ["die", "die", "die"]
    ed.set_cell(1, 1, "emc")
    ed.set_cell(1, 3, "emc")
    ed.set_cell(2, 1, "emc_top")
    ed.set_cell(2, 3, "emc")
    ed.set_mode(0, "elastic")
    page.method_editor.spins["bending.3point@1"]["support_span_mm"].setValue(12.0)
    assert page.apply_and_generate(), page.message.text()
    m = app.project_service.load()
    assert [la.material_model for la in m.packages[0].layers] == ["elastic", "auto", "auto"]
    assert dict(app.recipe_links.service("bend").method("bend_std").jig_overrides) == {"support_span_mm": 12.0}
    assert pump(lambda: not page.task_busy(), 60), page.message.text()
    assert "통과" in page.message.text(), page.message.text()
    assert pump(lambda: page.model_combo.count() >= 1 and page.viewer.canvas.faces.shape[0] > 0, 15.0)


def test_model_tab_rejects_eleven_layers_and_bad_mode_mix(make_window, project):
    win = make_window(project.app())
    ed = win.pages["model"].package_editor
    ed.set_layer_count(10)
    assert ed.table.rowCount() == 10 and ed.layers_spin.maximum() == 10
    ed.set_layer_count(11)
    assert ed.table.rowCount() == 10
    ed.set_layer_count(3)
    ed.set_mode(1, "plastic")                                  # 3층(emc)과 같은 재료 키에 다른 모드
    ed.set_mode(2, "elastic")
    assert not win.pages["model"].bend.apply_and_generate()
    assert "INVALID_INPUT" in win.pages["model"].bend.message.text()


def test_stage_tab_parallel_save_validates(make_window, project):
    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)                    # 고르면 바로 불러와 검증
    assert page.table.rowCount() == 2 and page.wave_label.text().endswith("실행 차례 2개")
    assert page.verdict.text() == "검사 통과" and not hasattr(page, "load_btn") and page.save_btn.text() == "저장"
    page.table.item(0, C_KEYS).setText("die.static_e")
    page.table.item(1, C_KEYS).setText("emc.static_e")
    assert page.set_lock_from(1, "")
    page.set_parallel(1, True)
    assert page.model.waves() == (0, 0) and page.wave_label.text().endswith("실행 차례 1개")
    assert [n.column for n in page.wave_chart.nodes][:2] == [0, 0]
    page.set_parallel(0, True)                                 # 첫 행 병렬은 콤보에서 막힘
    assert page.model.rows[0].parallel is False
    page.save_path.setText("recipes/parallel_ui.yaml")
    assert page.verdict.text() == "저장 안 된 변경"
    page.save_btn.click()                                      # 저장 = 저장 + 자동 검증(옆 배지)
    assert page.verdict.text() == "검사 통과", page.result_label.text()
    text = (project.root / "recipes" / "parallel_ui.yaml").read_text(encoding="utf-8")
    assert "parallel: true" in text and "lock_from" not in text
    assert not app.run_service.validate_recipe("recipes/parallel_ui.yaml", None) or all(
        i.severity != "error" for i in app.run_service.validate_recipe("recipes/parallel_ui.yaml", None))
    page.adaptive_check.setChecked(True)
    assert {r.optimizer for r in page.model.rows} == {"adaptive_lhs@3"}
    assert page.save_and_validate(), page.result_label.text()


def test_monitor_manual_lock_confirm_then_completes(make_window, tmp_path, pump, recwarn):
    proj = make_project(tmp_path / "manual", budgets=BUDGETS, lock_confirmation="manual")
    app = proj.app()
    win = make_window(app)
    mon = win.pages["monitor"]
    win.tabs.setCurrentWidget(mon)
    rid = submit_auto(win, proj.recipe_path)
    assert mon.run_id == rid and list(mon.confirm_buttons) == ["static_fit"]
    btn = mon.confirm_buttons["static_fit"]
    assert btn.text() == CONFIRM_TEXT and not btn.isEnabled() and mon.lock_card.isVisibleTo(mon)
    run_worker_thread(app).join(60)
    assert str(app.run_service.status(rid).status) == "awaiting_lock"
    assert pump(lambda: btn.isEnabled(), 15.0)
    assert mon.panel.tracker.node("lock:static_fit").state == "awaiting"
    mon.reviewer_edit.setText("eng.kim")
    btn.click()
    assert not btn.isEnabled() and "확정" in mon.message.text(), mon.message.text()
    assert str(app.run_service.status(rid).status) == "queued"
    run_worker_thread(app).join(120)
    assert pump(lambda: str(app.run_service.status(rid).status) in OK, 30.0)
    assert pump(lambda: mon.panel.tracker.node("approve").state in ("running", "done"), 15.0)
    assert mon.panel.tracker.node("lock:static_fit").state == "done" and not btn.isEnabled()
    _no_findfont(recwarn)


def test_parallel_wave_flowchart_columns(make_window, tmp_path, pump):
    proj = make_project(tmp_path / "par", budgets=BUDGETS, parallel_impact=True)
    app = proj.app()
    win = make_window(app)
    win.pages["stage"].adaptive_check.setChecked(False)   # 흐름도 열 검사: 고정 예산 LHS(적응형 조기 종료 배제)
    rid = submit_auto(win, proj.recipe_path)
    panel = win.pages["monitor"].panel
    cols = panel.flow.columns()
    assert [n.key for n in cols[2]] == ["static_fit", "impact_fit"]
    assert panel.flow.minimumHeight() > 70
    run_worker_thread(app).join(120)
    assert pump(lambda: str(app.run_service.status(rid).status) in OK, 30.0), str(app.run_service.status(rid))
    assert pump(lambda: all(n.state == "done" for n in panel.tracker.nodes[:-1]), 15.0)
    rows = app.run_service.stage_table(rid)
    assert [r.wave for r in rows if r.kind == "fit"] == [0, 0]


def test_env_tab_recent_projects_template_and_advanced(make_window, project, tmp_path, monkeypatch):
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.ui.main_window import MainWindow

    app = project.app()
    for i in range(11):
        app.user_settings.add_recent_project(str(tmp_path / f"p{i:02d}"))
    app.user_settings.add_recent_project(str(project.root))
    win = make_window(app)
    env = win.pages["env"]
    items = [env.recent_list.item(i).data(Qt.UserRole) for i in range(env.recent_list.count())]
    assert len(items) == 10 and items[0] == str(project.root) and items[1].endswith("p10")
    opened = []
    win.project_open_requested.connect(opened.append)
    env.recent_list.setCurrentRow(0)
    env.recent_open_btn.click()
    assert opened == [items[0]]
    # 고급: [설정 저장] 하나로 실행 설정(+ 레시피를 골랐으면 최적화기)까지 저장
    env.sub_tabs.setCurrentIndex(env.advanced_tab_index)
    env.profile_combo.setCurrentText("mock_test")
    env.jobs_spin.setValue(2)
    env.save_btn.click()                                       # 레시피 미선택: 실행 설정만
    assert app.project_service.execution_overrides("mock_test")["max_parallel_jobs"] == 2, \
        env.advanced_message.text()
    assert "adaptive_lhs@3" not in (project.root / project.recipe_path).read_text(encoding="utf-8")
    env.jobs_spin.setValue(3)
    assert env.adaptive_check.isChecked() and win.pages["stage"].adaptive_check.isChecked()   # 기본 켬
    env.adaptive_check.setChecked(False)
    assert app.user_settings.get("optimizer.adaptive") is False and not win.pages["stage"].adaptive_check.isChecked()
    env.adaptive_check.setChecked(True)
    assert app.user_settings.get("optimizer.adaptive") is True and win.pages["stage"].adaptive_check.isChecked()
    env.recipe_picker.set_path(project.recipe_path)
    env.save_btn.click()
    assert app.project_service.execution_overrides("mock_test")["max_parallel_jobs"] == 3, \
        env.advanced_message.text()
    assert "adaptive_lhs@3" in (project.root / project.recipe_path).read_text(encoding="utf-8")
    assert "실행 설정" in env.advanced_message.text() and "탐색 방법" in env.advanced_message.text()
    # 새 프로젝트(app_factory가 있는 창에서만)
    win2 = MainWindow(app, poll_interval_ms=50,
                      app_factory=lambda p: build_app(p, "mock_test", AppOverrides(launch_worker=False)))
    try:
        e2 = win2.pages["env"]
        got = []
        win2.project_open_requested.connect(got.append)
        assert e2.new_location.text() == str(Path(app.project_root).parent)   # 기본 위치: 지금 프로젝트의 상위 폴더
        where = tmp_path / "work" / "2026"                                   # 없는 위치: 상위 폴더까지 만든다
        target = where / "tpl_demo"
        e2.new_location.setText(str(where))
        e2.new_id.setText("tpl_demo")
        assert e2.new_target.text() == str(target)                          # 만들 폴더 미리보기(위치\\ID)
        assert e2.example_combo.currentText() == "빈 프로젝트"                 # 이름과 위치만으로 만든다
        assert e2.create_project() == str(target), e2.new_message.text()
        assert got == [str(target)] and (target / "project.json").is_file()
        made = json.loads((target / "project.json").read_text(encoding="utf-8"))
        assert made["packages"] == made["cases"] == [] and made["default_profile"] == e2.profile_id()
        assert not list((target / "recipes").glob("*.yaml"))
        assert sorted(p.name for p in where.iterdir()) == ["tpl_demo"]       # 위치에는 새 폴더 하나만
        assert e2.create_project() is None and "이미 프로젝트" in e2.new_message.text()
        same = tmp_path / "pkg_same"                                         # 미리 만든 같은 이름 빈 폴더 → 겹치지 않음
        same.mkdir()
        e2.new_location.setText(str(same))
        e2.new_id.setText("pkg_same")
        assert e2.new_target.text() == str(same)
        assert e2.create_project() == str(same), e2.new_message.text()
        assert (same / "project.json").is_file() and not (same / "pkg_same").exists()
        busy = tmp_path / "busy"                                             # 비어 있지 않은 폴더는 그대로 둔다
        (busy / "keep").mkdir(parents=True)
        e2.new_location.setText(str(tmp_path))
        e2.new_id.setText("busy")
        assert e2.create_project() is None and "비어 있지 않습니다" in e2.new_message.text()
        assert [p.name for p in busy.iterdir()] == ["keep"]
        e2.new_location.setText(str(target))                                 # 프로젝트 안 위치 → 거절
        e2.new_id.setText("inner")
        assert e2.create_project() is None and "프로젝트 폴더 안" in e2.new_message.text()
        assert not (target / "inner").exists()
    finally:
        win2.close()
    assert env.create_project() is None and "만들 수 없습니다" in env.new_message.text()


def test_mpl_font_family_has_only_installed_fonts():
    from matplotlib import font_manager, rcParams

    from ap_pkg_matfit.ui import theme

    theme.configure_matplotlib()
    have = {f.name for f in font_manager.fontManager.ttflist}
    fams = theme.mpl_font_families()
    assert fams and all(f in have for f in fams) and "NanumGothic" not in fams
    assert list(rcParams["font.family"]) == fams
    assert Qt is not None


def test_stage_evaluations_follow_variable_count(make_window, project):
    """평가 수를 손대지 않았으면 변수 수 × 10(최소 12)로 따라가고, 직접 바꾼 값은 유지한다."""
    from ap_pkg_matfit.ui.stage_model import suggested_evaluations
    assert [suggested_evaluations(n) for n in (0, 1, 2, 3, 5)] == [12, 12, 20, 30, 50]
    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    spin = page.table.cellWidget(0, C_EVALS)
    page.table.item(0, C_KEYS).setText("")
    spin.setValue(12)
    page.sync_from_table()
    page.table.item(0, C_KEYS).setText("die.static_e, emc.static_e, pcb.static_e")
    assert page.model.rows[0].max_evaluations == 30 and spin.value() == 30
    spin.setValue(45)                                          # 직접 바꾼 값
    page.table.item(0, C_KEYS).setText("die.static_e")
    assert page.model.rows[0].max_evaluations == 45


def test_model_tab_split_into_pkg_bend_impact(make_window, project):
    """2. 모델 = 시편 설계 / 3점굽힘 / 소형충격 / 테이프 정적·고속·압축(PKG 프로젝트에서는 숨김). [PKG 저장]은 PKG만 저장하고, 오류면 저장하지 않는다."""
    app = project.app()
    page = make_window(app).pages["model"]
    tabs = [page.sub_tabs.tabText(i) for i in range(page.sub_tabs.count())]
    assert tabs == ["시편 설계", "3점굽힘", "소형충격", "테이프 정적", "테이프 고속", "테이프 고속 전단", "압축"]
    assert not page.sub_tabs.isTabVisible(3)
    assert page.sub_tabs.widget(page.impact_tab_index) is page.chit
    page.kind_combo.setCurrentIndex(page.kind_combo.findData("imported"))
    assert page.pkg_stack.currentWidget() is page.import_panel
    page.kind_combo.setCurrentIndex(page.kind_combo.findData("layered"))
    ed = page.package_editor
    ed.set_layer_count(1)
    assert page.save_package(), page.pkg_message.text()
    assert [la.name for la in app.project_service.load().packages[0].layers] == ["die"]
    ed.set_layer_count(3)
    ed.set_mode(1, "plastic")
    ed.set_mode(2, "elastic")
    assert not page.save_package()
    assert len(app.project_service.load().packages[0].layers) == 1


def test_bend_conditions_add_edit_and_delete(make_window, project):
    """3점굽힘 > 위치 조건(시험 레시피 조건): 조건 추가(고른 행 복사, 키 자동) → 전면/후면·굽힘선·스팬 이동 바로 저장 →
    삭제(확인창). 피팅 기준(역할)은 3단계에서 정한다."""
    app = project.app()
    page = make_window(app).pages["model"].bend
    t = page.conditions
    assert (t.add_btn.text(), t.delete_btn.text()) == ("조건 추가", "조건 삭제")
    assert not t.add_btn.isEnabled()                                 # 시험 레시피가 없으면 조건도 없다
    assert page.new_method() == "bend_std"
    svc = app.recipe_links.service("bend")
    t.table.selectRow(0)
    key = t.add_condition()
    assert key == "front_2" and [c.key for c in svc.method("bend_std").conditions] == ["front", "front_2"]
    r = t.row_of(key)
    side, line, off = (t.table.cellWidget(r, c) for c in (1, 2, 3))
    side.setCurrentIndex(side.findData("rear"))
    off.setValue(1.0)
    t.table.cellWidget(r, 2).setCurrentIndex(line.findData("along_length"))
    c = svc.method("bend_std").conditions[1]
    assert (c.orientation, c.span_offset_mm, c.bend_line) == ("rear", 1.0, "along_length")
    # 지그 폼 저장이 위치 조건을 되돌리지 않는다
    page.method_editor.spins["bending.3point@1"]["support_span_mm"].setValue(11.0)
    assert page.flush("시험")
    assert svc.method("bend_std").conditions[1].bend_line == "along_length"
    t.table.selectRow(t.row_of(key))
    t.confirm = lambda _t: True
    assert t.delete_selected()
    assert [c.key for c in svc.method("bend_std").conditions] == ["front"]


def test_data_tab_shows_registered_then_append_or_replace(make_window, project, tmp_path):
    """케이스 클릭 = 등록 곡선 표시(등록됨 배지). 새 파일은 겹쳐 미리보기(미등록), 기본 등록은 추가, 교체는 확인."""
    app = project.app()
    win = make_window(app)
    page = win.pages["data"]
    win.tabs.setCurrentWidget(page)
    bend = win.pages["model"].bend                              # 케이스(하중)는 2단계 케이스별 하중에서 만든다
    assert bend.new_method() == "bend_std"
    loads = bend.loads
    loads.new_id.setText("bend_new")
    assert loads.add_load_case() == "bend_new"
    page.select_case("bend_new")
    assert page.view_mode == "empty" and page.view_badge.text().startswith("미등록")

    page.select_case("bend_a_front")                           # 등록된 케이스 클릭 → 곡선이 그려진다
    n0 = len(app.project_service.dataset_curves("bend_a_front"))
    assert page.view_mode == "registered" and n0 >= 1
    assert page.view_badge.text().startswith("등록됨") and f"곡선 {n0}개" in page.view_badge.text()
    assert len(page.figure.axes[0].lines) >= 1 and not page.import_btn.isEnabled()

    src = tmp_path / "more.csv"
    _reversal_csv(src)
    assert page.set_source(str(src)), page.message.text()
    assert page.view_mode == "preview" and not page.replace_btn.isHidden()
    assert page.import_btn.text() == "이 케이스에 추가"
    page.import_btn.click()                                    # 기본 = 추가
    assert len(app.project_service.dataset_curves("bend_a_front")) == n0 + 1, page.message.text()
    assert page.view_mode == "registered" and page.path_edit.text() == "" and "추가" in page.message.text()

    page.set_source(str(src))
    page._confirm_replace = lambda *_a: False                  # noqa: SLF001 - 취소하면 그대로
    page.replace_btn.click()
    assert len(app.project_service.dataset_curves("bend_a_front")) == n0 + 1
    page._confirm_replace = lambda *_a: True                   # noqa: SLF001
    page.replace_btn.click()
    assert len(app.project_service.dataset_curves("bend_a_front")) == 1, page.message.text()

    page.select_case("bend_new")                               # 다른 케이스로 가도 등록한 파일이 겹쳐 남지 않는다
    assert page.view_mode == "empty" and page.preview is None


def test_stage_marks_keys_missing_from_pkg(make_window, project):
    """PKG 재료 키를 바꾸면 4번 탭이 남은 탐색 키를 빨갛게 표시하고 경고한다(계획 파일은 그대로)."""
    from dataclasses import replace

    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    assert page.keys_warn.isHidden()
    page.table.item(0, C_KEYS).setText("die.static_e")
    assert page.keys_warn.isHidden()
    page.table.item(0, C_KEYS).setText("mold.static_e")       # PKG에 없는 재료 키
    assert not page.keys_warn.isHidden() and "mold.static_e" in page.keys_warn.text()
    assert "PKG" in page.table.item(0, C_KEYS).toolTip()
    ps = app.project_service
    pkg = ps.load().packages[0]
    mats = {la.material for la in pkg.layers}
    assert "die" in mats
    ps.update_package(replace(pkg, layers=tuple(replace(la, material="mold") if la.material == "die" else la
                                                for la in pkg.layers)))
    page.table.item(0, C_KEYS).setText("die.static_e")         # 이번엔 die가 PKG에 없음
    assert not page.keys_warn.isHidden() and "die.static_e" in page.keys_warn.text()


def test_stage_pick_dialog_lists_all_model_keys_and_cases(make_window, project):
    """케이스·피팅 키 체크 창: 시험의 케이스(데이터·레시피 상태), PKG 재료 × 재료 모델 전체 키, 시험 맞춤 제안·경고."""
    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    dlg = page.picker_dialog(0)
    r = page.model.rows[0]
    assert set(dlg.case_ids()) >= set(r.cases)
    keys = dlg.keys()
    assert {"emc.static_e", "emc.sigma_y", "emc.dynamic_e", "die.static_e"} <= set(keys)
    assert set(dlg.checked_keys()) == set(r.material_keys)            # 이미 고른 키 유지
    assert dlg.warn.isHidden()
    assert dlg.set_checked("keys", "emc.sigma_y", True)
    assert not dlg.warn.isHidden() and "emc.sigma_y" in dlg.warn.text()
    dlg.apply_suggestion()
    assert "emc.static_e" in dlg.checked_keys() and "emc.dynamic_e" not in dlg.checked_keys()
    assert page.apply_pick(0, dlg.checked_cases(), dlg.checked_keys())
    assert set(page.model.rows[0].material_keys) == set(dlg.checked_keys())
    assert page.verdict.text() == "저장 안 된 변경"
    dlg.close()


def test_stage_test_change_fills_cases(make_window, project):
    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    combo = page.table.cellWidget(0, 1)
    combo.setCurrentIndex(combo.findData("impact.compact@1"))
    # 자동 채움은 피팅 역할 케이스만(검증 역할 drop_a·drop_b는 직접 골라야 들어간다)
    want = {c.case_id for c in app.project_service.load().cases
            if c.test_id == "impact.compact@1" and c.role == "fit"}
    assert set(page.model.rows[0].cases) == want and want


def test_data_page_shows_recipe_status(make_window, project):
    app = project.app()
    confirm_bend_method(app, case_ids=("bend_a_front",))             # bend_a_rear는 조건 없이 미연결
    win = make_window(app)
    page = win.pages["data"]
    page.refresh_cases()
    t = page.case_table
    col = {t.item(i, 0).text(): t.item(i, 5).text() for i in range(t.rowCount())}
    assert col["bend_a_front"].startswith("✓ bend_std--pkg_a") and col["bend_a_rear"] == "반영 안 됨"
    assert not hasattr(page, "chit_links")                            # CHIT 연결 표는 없다(조건·PKG로 자동 연결)
