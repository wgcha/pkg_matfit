"""PKG 탭 재료 물성 표: 기본값 표시 → 사용자 수정 → [PKG 저장]이 기준값으로 저장, 모델별 필수 칸."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.ui.pages.material_table import PARAMS, MaterialTable, applicable, default_props


def test_table_defaults_edit_and_save(make_window, project):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    ed, mt = page.package_editor, page.material_table
    mats = [m for m, _md in ed.material_rows()]
    assert "die" in mats and "emc" in mats
    # 기준값이 있는 칸은 그 값, 탄소성으로 바꾸면 σy가 기본값(기울임)으로 채워진다
    base = app.project_service.load().baseline.as_dict()
    assert float(mt.cell_text("die", "static_e")) == pytest.approx(base["die.static_e"])
    row = next(i for i, la in enumerate(ed.layers()) if la.material == "die")
    ed.set_mode(row, "plastic")
    assert mt.is_default("die", "sigma_y")
    assert float(mt.cell_text("die", "sigma_y")) == default_props("die")["sigma_y"]
    mt.set_value("die", "sigma_y", "850")
    assert not mt.is_default("die", "sigma_y")
    assert page.save_package(), page.pkg_message.text()
    b = app.project_service.load().baseline.as_dict()
    assert b["die.sigma_y"] == 850.0 and "die.etan" in b
    m = app.project_service.load()
    assert next(la for la in m.packages[0].layers if la.material == "die").material_model == "plastic"


def test_required_cell_blocks_save(make_window, project):
    win = make_window(project.app())
    page = win.pages["model"]
    ed, mt = page.package_editor, page.material_table
    row = next(i for i, la in enumerate(ed.layers()) if la.material == "die")
    ed.set_mode(row, "plastic")
    mt.set_value("die", "sigma_y", "")
    assert not page.save_package()
    assert "σy" in page.pkg_message.text()


def test_mode_columns():
    assert not applicable("elastic", "sigma_y") and applicable("plastic", "etan")
    assert not applicable("plastic", "tens_strain") and applicable("plastic_erosion", "tens_strain")
    t = MaterialTable()
    t.set_rows([("emc", "plastic_erosion")], {})
    vals, clear, errs = t.values()
    assert not errs and vals["emc.tens_strain"] == default_props("emc")["tens_strain"]
    assert vals["emc.rho"] == pytest.approx(2.0e-9)


def test_bounds_follow_initial_manual_and_save(make_window, project, pump):
    """초기값을 고치면 자동 범위가 따라 바뀌고, 하한·상한을 고치면 사용자 지정으로 저장된다(stage14)."""
    app = project.app()
    ps = app.project_service
    ps.save(__import__("dataclasses").replace(ps.load(), bounds_auto=False))   # 예전 프로젝트(템플릿 고정 범위)
    win = make_window(app)
    page = win.pages["model"]
    page.refresh_materials()
    mt = page.material_table
    kb = mt.key_bounds()
    assert "emc.rho" not in kb and "emc.nu" not in kb                 # 고정 물성은 탐색 범위 표에 없다
    assert kb["emc.dynamic_e"][1].initial == float(mt.cell_text("emc", "static_e"))   # 빈 동적 E ← 정적 E
    e0 = float(mt.cell_text("emc", "static_e"))
    assert (kb["emc.static_e"][1].lower, kb["emc.static_e"][1].upper) == pytest.approx((e0 / 2, e0 * 2))
    mt.set_value("emc", "static_e", "30000")
    pump(lambda: mt.key_bounds()["emc.static_e"][1].upper == 60000.0)
    mt.set_bound("die.static_e", "100000", "160000")
    pump(lambda: mt.key_bounds()["die.static_e"][1].source == "manual")
    assert page.save_package(), page.pkg_message.text()
    m = ps.load()
    assert m.bounds_auto and m.manual_bounds() == {"die.static_e": (1.0e5, 1.6e5)}
    # 두 칸을 비우면 자동으로
    page.refresh_materials()
    mt.set_bound("die.static_e", "", "")
    pump(lambda: mt.key_bounds()["die.static_e"][1].source == "auto")
    assert page.save_package() and ps.load().manual_bounds() == {}


def test_clearing_bound_cells_one_by_one_returns_to_auto(make_window, project, pump):
    """한 칸을 비우면 표가 바로 다시 채워진다: 그 칸은 자동 값, 남은 칸도 비우면 자동으로 돌아간다(사용자 지정으로 굳지 않음)."""
    from ap_pkg_matfit.ui.pages.material_table import B_HI, B_LO, B_SRC

    w = make_window()
    mt = w.pages["model"].material_table
    key = "die.static_e"
    r = mt._bound_keys.index(key)

    def cells() -> tuple[str, str, bool]:
        pump(lambda: not mt._bounds_timer.isActive())
        return mt.bounds.item(r, B_LO).text(), mt.bounds.item(r, B_HI).text(), mt.bounds.item(r, B_SRC).text().startswith("자동")

    for first, second in ((B_LO, B_HI), (B_HI, B_LO)):
        mt.set_bound(key, "100000", "160000")
        assert cells() == ("100000", "160000", False)
        mt.bounds.item(r, first).setText("")
        assert cells() == (("65000", "160000", False) if first == B_LO else ("100000", "260000", False))
        mt.bounds.item(r, second).setText("")
        assert cells() == ("65000", "260000", True)
        assert key not in mt.manual_bounds()[0]
    mt.set_bound(key, "100000", "160000")
    assert cells()[2] is False
    mt.bounds.item(r, B_LO).setText("글자")                 # 숫자가 아니면 고치기 전 범위 그대로
    assert cells() == ("100000", "160000", False)


def test_bounds_initial_outside_manual_blocks_save(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    mt.set_bound("emc.static_e", "1000", "5000")
    pump(lambda: mt.key_bounds()["emc.static_e"][1].source == "manual")
    assert not page.save_package()
    assert "탐색 범위" in page.pkg_message.text() and "초기값" in page.pkg_message.text()


def test_unsaved_bounds_edit_marks_pkg_dirty_and_survives_reload(make_window, project, pump):
    """탐색 범위를 고치면 PKG 미저장(단계 ① '미저장')이고, [PKG 저장] 전 다시 읽기(3단계 데이터 변경 등)에도
    화면 값을 지킨다. 자동으로 되돌린 편집(두 칸 비움)도 같다. 저장하면 그대로 남고 미저장이 풀린다."""
    from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO

    app = project.app()
    ps = app.project_service
    win = make_window(app)
    mp = win.pages["model"]
    mt = mp.material_table
    pkg_step = mp._pkg_step                    # noqa: SLF001 - PKG 탭 단계 상태(방법 화면 ①은 시험 조건)
    saved = ps.load().manual_bounds()
    key = "die.static_e"
    assert saved.get(key) != (1.1e5, 1.5e5)
    assert not mp.unsaved and not mt.dirty and pkg_step()[0] == DONE
    mt.set_bound(key, "110000", "150000")
    pump(lambda: mt.key_bounds()[key][1].lower == 1.1e5)
    assert mt.dirty and mp.unsaved
    assert pkg_step()[:2] == (REDO, "미저장")
    win.pages["data"].project_changed.emit()                    # 다시 읽기(3단계 데이터 변경)
    mp.reload_project()
    b = mt.key_bounds()[key][1]
    assert (b.source, b.lower, b.upper) == ("manual", 1.1e5, 1.5e5)
    assert "PKG 편집이 아직 저장되지 않았습니다" in mp.pkg_message.text()
    assert ps.load().manual_bounds() == saved and pkg_step()[0] == REDO
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().manual_bounds() == {**saved, key: (1.1e5, 1.5e5)}
    assert not mp.unsaved and not mt.dirty and pkg_step()[0] == DONE
    # 저장된 사용자 지정 범위를 자동으로 되돌린 편집도 다시 읽기에 지켜진다
    mt.set_bound(key, "", "")
    pump(lambda: mt.key_bounds()[key][1].source == "auto")
    mp.reload_project()
    assert mt.key_bounds()[key][1].source == "auto" and mp.unsaved
    assert ps.load().manual_bounds()[key] == (1.1e5, 1.5e5)
    assert mp.save_package() and key not in ps.load().manual_bounds() and not mt.dirty


def test_deleted_table_is_released_before_deferred_bounds_refresh(qapp, project):
    """범위 칸을 고친 뒤 미룬 범위 표 갱신(다음 이벤트 루프)이 돌기 전에 표가 지워져도 표의 파이썬 객체가 남지 않는다
    (표의 자식 타이머로 미룬다). QTimer.singleShot(0, self, 함수)는 그 전에 self가 지워지면 PySide가 함수를 놓지 않아
    표(와 그것을 가진 창의 객체)가 끝까지 남았다 — UI 시험 동안 쌓여 전체 GC가 1초를 넘게 길어졌다."""
    import gc
    import weakref

    from PySide6.QtCore import QCoreApplication, QEvent

    t = MaterialTable()
    t.set_bounds_context(project.app().project_service.material_specs(), {})
    t.set_rows([("emc", "plastic")], {})
    key = next(iter(t.key_bounds()))
    t.set_bound(key, "1000", "5000")                    # 미룬 갱신이 걸린다
    ref = weakref.ref(t)
    t.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    del t
    qapp.processEvents()
    gc.collect()
    assert ref() is None


def test_limits_edit_save_reload_and_clear(make_window, project, pump):
    """절대 하한·상한 칸(stage17): 한쪽만 넣어도 되고, 자동 범위가 한계로 잘리며, [PKG 저장]·다시 읽기에 남고, 비우면 지운다."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])                                    # 자동 범위(초기값 ×0.5~×2)
    win = make_window(app)
    mp = win.pages["model"]
    mt = mp.material_table
    key = "emc.static_e"
    e0 = float(mt.cell_text("emc", "static_e"))
    cap = e0 * 1.5
    mt.set_limit(key, "", f"{cap:g}")
    pump(lambda: mt.key_bounds()[key][1].limited)
    b = mt.key_bounds()[key][1]
    assert b.limit == (None, cap) and b.upper == pytest.approx(cap) and b.source == "auto"
    assert mt.dirty and mp.unsaved
    mp.reload_project()                                         # 저장 전 다시 읽어도 편집을 지킨다
    assert mt.key_bounds()[key][1].limit == (None, cap)
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().limits() == {key: (None, cap)} and not mt.dirty
    mp.reload_project()
    assert mt.key_bounds()[key][1].limit == (None, cap)
    mt.set_limit(key, "", "")
    pump(lambda: not mt.key_bounds()[key][1].limited)
    assert mp.save_package() and ps.load().limits() == {}


def test_initial_outside_limit_blocks_save(make_window, project, pump):
    app = project.app()
    app.project_service.set_search_bounds([])
    win = make_window(app)
    mp = win.pages["model"]
    mt = mp.material_table
    key = "emc.static_e"
    e0 = float(mt.cell_text("emc", "static_e"))
    mt.set_limit(key, "", f"{e0 * 0.8:g}")
    pump(lambda: mt.key_bounds()[key][1].limited)
    assert not mp.save_package()
    assert "절대 한계" in mp.pkg_message.text() and "초기값" in mp.pkg_message.text()
    assert app.project_service.load().limits() == {}


def test_manual_range_outside_limit_blocks_save(make_window, project, pump):
    """사용자 지정 범위가 절대 한계를 벗어나면 저장하지 않는다."""
    app = project.app()
    win = make_window(app)
    mp = win.pages["model"]
    mt = mp.material_table
    key = "emc.static_e"
    lo, hi = app.project_service.load().manual_bounds()[key]
    mt.set_limit(key, "", f"{(lo + hi) / 2:g}")
    pump(lambda: mt.key_bounds()[key][1].limited)
    assert not mp.save_package()
    assert "절대 한계" in mp.pkg_message.text() and "벗어납니다" in mp.pkg_message.text()


# ---------------------------------------------------------------- 단계 22 K1: 재료 분류·물리 타당성·카탈로그 한계

def _model_page(make_window, app):
    win = make_window(app)
    mp = win.pages["model"]
    return mp, mp.material_table


def test_family_column_suggestion_status_line_and_save(make_window, project):
    app = project.app()
    mp, mt = _model_page(make_window, app)
    hh = mt.table.horizontalHeader()
    assert mt.table.horizontalHeaderItem(hh.logicalIndex(1)).text() == "재료 분류"
    # 정확 별칭 제안: 기울임·호박색, 확정 아님(저장하지 않음)
    assert mt.family_text("emc") == "제안: 몰드 수지(EMC) — 확인 필요" and mt.family_of("emc") == ""
    from ap_pkg_matfit.ui.pages.material_table import C_FAM
    it = mt.table.item(mt.materials().index("emc"), C_FAM)
    assert it.font().italic()
    line = mt.knowledge_line.text()
    assert mt.knowledge_line.isVisibleTo(mt)
    assert line.startswith("카탈로그 값은 상온 기준입니다 · 카탈로그: 기본")
    assert line.endswith("분류 안 된 재료 2개: 물리 타당성 검사를 하지 않습니다(Lock은 막지 않음)")
    mt.set_family("emc", "polymer.emc")
    assert mt.family_text("emc") == "몰드 수지(EMC)"
    assert not mt.table.item(mt.materials().index("emc"), C_FAM).font().italic()
    assert mt.dirty and mp.unsaved and "분류 안 된 재료 1개" in mt.knowledge_line.text()
    assert mp.save_package(), mp.pkg_message.text()
    fams = app.project_service.load().material_families
    assert [(f.material, f.family_id, f.by) for f in fams] == [("emc", "polymer.emc", "user")]
    mp.reload_project()
    assert mt.family_text("emc") == "몰드 수지(EMC)" and not mt.dirty
    mt.set_family("emc", "")                                   # 미분류로 되돌리면 필드가 빠진다
    # 미분류로 풀면 표도 [재료 추천] 창과 같은 제안을 보인다(K2 최종 검증 잔여 — 예전엔 "미분류"로 숨기고 창만 제안)
    assert mt.family_of("emc") == "" and mt.family_text("emc") == "제안: 몰드 수지(EMC) — 확인 필요"
    seen = {}

    def run(dlg):
        seen.update({p.material: (p.family_id, p.confidence) for p in dlg.proposals()})
        dlg.reject()
    mp.run_propose = run
    mt.propose_btn.click()
    assert seen["emc"] == ("polymer.emc", "high")
    assert mp.save_package() and app.project_service.load().material_families == ()
    raw = (project.root / "project.json").read_text(encoding="utf-8")
    assert "material_families" not in raw


def test_family_combo_editor_lists_groups(make_window, project):
    from ap_pkg_matfit.ui.pages.material_table import C_FAM
    app = project.app()
    _mp, mt = _model_page(make_window, app)
    deleg = mt.table.itemDelegateForColumn(C_FAM)
    idx = mt.table.model().index(mt.materials().index("die"), C_FAM)
    box = deleg.createEditor(mt.table.viewport(), None, idx)
    texts = [box.itemText(i) for i in range(box.count())]
    assert texts[0] == "미분류" and "— 반도체 —" in texts and "  실리콘 다이" in texts
    head = texts.index("— 반도체 —")
    assert not box.model().item(head).isEnabled()
    box.setCurrentIndex(texts.index("  실리콘 다이"))
    deleg.setModelData(box, mt.table.model(), idx)
    assert mt.family_of("die") == "semiconductor.si_die" and mt.family_text("die") == "실리콘 다이"
    box.deleteLater()


def test_baseline_cell_grade_colors_and_tooltip(make_window, project):
    app = project.app()
    _mp, mt = _model_page(make_window, app)
    mt.set_family("emc", "polymer.emc")
    assert mt.grade_of("emc", "static_e") == ""                # 2.0e4: 범위 안
    mt.set_value("emc", "static_e", "50000")                    # 범위 밖·한계 안 = 주의
    assert mt.grade_of("emc", "static_e") == "caution"
    tip = mt.table.item(mt.materials().index("emc"), 2 + PARAMS.index("static_e")).toolTip()
    assert "범위 11000~30000 MPa" in tip and "한계 5500~60000 MPa (기본 카탈로그:" in tip and "상온" in tip
    assert "rule_half_double) · 규칙 한계" in tip                 # 규칙(범위 ÷2·×2)으로 정한 한계 표시
    mt.set_value("emc", "static_e", "100000")                   # 한계 밖 = 비물리
    assert mt.grade_of("emc", "static_e") == "unphysical"
    mt.set_value("emc", "static_e", "20000")
    assert mt.grade_of("emc", "static_e") == ""
    assert mt.grade_of("die", "static_e") == ""                 # 미분류 재료는 색 없음


def test_catalog_limit_grey_then_user_limit_wins_per_side(make_window, project, pump):
    from ap_pkg_matfit.ui.pages.material_table import B_LIM_HI, B_LIM_LO
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])                                    # 자동 범위
    mp, mt = _model_page(make_window, app)
    key = "emc.static_e"
    mt.set_family(key.partition(".")[0], "polymer.emc")
    pump(lambda: mt.key_bounds()[key][1].limit == (5500.0, 60000.0))
    b = mt.key_bounds()[key][1]
    assert b.limit_origin == ("catalog", "catalog")
    r = mt._bound_keys.index(key)
    lo_cell, hi_cell = mt.bounds.item(r, B_LIM_LO), mt.bounds.item(r, B_LIM_HI)
    assert (lo_cell.text(), hi_cell.text()) == ("5500", "60000")
    assert lo_cell.font().italic() and not lo_cell.font().bold()
    assert lo_cell.toolTip().startswith("카탈로그 한계(몰드 수지(EMC), 기본 카탈로그) · 규칙 한계.")
    mt.set_limit(key, "", "100000")                             # 상한만 사용자 한계
    pump(lambda: mt.key_bounds()[key][1].limit_origin == ("catalog", "user"))
    assert mt.key_bounds()[key][1].limit == (5500.0, 100000.0)
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().limits() == {key: (None, 100000.0)}        # 카탈로그 쪽은 저장하지 않는다
    mt.set_limit(key, "", "")                                   # 지우면 카탈로그로 돌아감
    pump(lambda: mt.key_bounds()[key][1].limit_origin == ("catalog", "catalog"))
    assert mp.save_package() and ps.load().limits() == {}


def test_flipped_user_and_catalog_limit_names_cause_and_auto_range_stays_inside(make_window, project, pump):
    """단계 22 K1 재검증 메모3: 분류된 재료에 사용자 상한만 카탈로그 하한보다 낮게 넣으면 쪽별 병합(사용자 쪽이 이김)은
    [카탈로그 하한 ~ 사용자 상한]으로 뒤집힌다. 병합 규칙은 그대로, 표·저장 오류는 원인을 말하고(사용자가 넣지 않은
    숫자만 보이는 "하한 < 상한" 대신), 자동 범위는 사용자 상한을 넘지 않는다. 합성 사용자 카탈로그."""
    import yaml

    from ap_pkg_matfit.bootstrap import user_settings_dir
    from ap_pkg_matfit.domain.search_bounds import LIMIT_CONFLICT_GUIDE
    from ap_pkg_matfit.ui.pages.material_table import B_LIM_HI
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    (d / "catalog.local.yaml").write_text(yaml.safe_dump({
        "schema": 1, "units": "ton-mm-s",
        "sources": {"syn_src_flip": {"kind": "internal_test", "note": "합성 시험 출처"}},
        "families": {"polymer.local_syn_flip": {
            "label_ko": "합성 몰드(뒤집힘)", "aliases": ["syn_flip_x"],
            "params": {"static_e": {"typical": 7.0e3, "range": [6.0e3, 9.0e3], "limit": [4.8e3, 8.0e4],
                                    "limit_basis": "source", "src": ["syn_src_flip"]}}}}}, allow_unicode=True),
        encoding="utf-8")
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([(k, lo, hi) for k, (lo, hi) in sorted(ps.load().manual_bounds().items())
                          if k not in ("emc.static_e", "emc.dynamic_e")])
    ps.update_baseline({"emc.static_e": 2500.0}, [])
    ps.set_material_families({"emc": "polymer.local_syn_flip"})
    mp, mt = _model_page(make_window, app)
    key = "emc.static_e"
    assert pump(lambda: key in mt.key_bounds() and mt.key_bounds()[key][1].limit == (4800.0, 8.0e4))
    mt.set_limit(key, "", "3000")
    assert pump(lambda: mt.search_limits()[0].get(key) == (None, 3000.0))
    b = mt.key_bounds()[key][1]
    assert b.limit == (4800.0, 3000.0) and b.limit_origin == ("catalog", "user")       # 병합 규칙 그대로
    assert b.source == "auto" and (b.lower, b.upper) == (1250.0, 3000.0)                 # 자동 범위 ≤ 사용자 상한
    cause = f"{key}: 사용자 상한 3000이 카탈로그 하한 4800(syn_src_flip)보다 낮음 → {LIMIT_CONFLICT_GUIDE}"
    assert mt.search_limits()[1] == [cause]
    row = next(t for t in mt.bound_row_texts() if t.startswith("emc E"))
    assert row.split(" | ")[2:6] == ["1250", "3000", "4800", "3000"]
    r = mt._bound_keys.index(key)
    assert cause in mt.bounds.item(r, B_LIM_HI).toolTip()
    assert not mp.save_package()
    msg = mp.pkg_message.text()
    assert "사용자 상한 3000이 카탈로그 하한 4800(syn_src_flip)보다 낮음" in msg and "하한 < 상한" not in msg
    mt.set_limit(key, "1000", "3000")                          # 반대쪽 한계도 직접 넣으면 저장된다
    assert pump(lambda: mt.search_limits()[0].get(key) == (1000.0, 3000.0))
    assert mt.search_limits()[1] == [] and mp.save_package(), mp.pkg_message.text()


def test_range_source_shows_catalog_origin(make_window, project):
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds(ps.load().search_bounds, origins={"emc.static_e": "catalog"})
    _mp, mt = _model_page(make_window, app)
    row = next(t for t in mt.bound_row_texts() if t.startswith("emc E"))
    assert row.endswith("사용자 지정(카탈로그)")


def test_broken_user_catalog_keeps_family_column_and_reports_layer(make_window, project):
    """검증 재현(K1 수정): 사용자 catalog.local.yaml에 `note: 2026-02-30`(yaml 값 오류) → 분류 칸은 기본 카탈로그로
    그대로, 표 아래 줄에 "(사용자 카탈로그 오류 — 무시됨)"."""
    from ap_pkg_matfit.bootstrap import user_settings_dir
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    (d / "catalog.local.yaml").write_text("schema: 1\nunits: ton-mm-s\nnote: 2026-02-30\n", encoding="utf-8")
    from ap_pkg_matfit.ui.pages.material_table import C_FAM
    _mp, mt = _model_page(make_window, project.app())
    assert not mt.table.isColumnHidden(C_FAM) and mt.family_options()
    line = mt.knowledge_line.text()
    assert "(사용자 카탈로그 오류 — 무시됨)" in line and "yaml 값 오류" in mt.knowledge_line.toolTip()


def test_catalog_failure_is_shown_not_silently_dropped(make_window, project):
    from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
    from ap_pkg_matfit.ui.pages.material_table import C_FAM
    app = project.app()

    def boom():
        raise MatfitError(ErrorCode.INTERNAL, "합성 카탈로그 오류")

    app.knowledge.catalog = boom
    mp, mt = _model_page(make_window, app)
    assert mt.table.isColumnHidden(C_FAM)
    assert mt.knowledge_line.isVisibleTo(mt)
    assert mt.knowledge_line.text().startswith("재료 카탈로그를 읽지 못했습니다 — 재료 분류·물리 타당성 표시 없음")
    assert "합성 카탈로그 오류" in mt.knowledge_line.text() and "합성 카탈로그 오류" in mp.pkg_message.text()


def test_cohesive_cells_belong_to_the_cohesive_mode_only():
    """점착 요소 값은 다른 모델의 칸이 아니고, 점착 요소는 경화·침식 칸을 쓰지 않는다(표에 열은 더하지 않았다)."""
    assert not any(applicable(m, "coh_t0") for m in ("auto", "elastic", "plastic", "plastic_erosion"))
    assert applicable("cohesive", "coh_t0") and applicable("cohesive", "static_e")
    assert not applicable("cohesive", "sigma_y") and not applicable("cohesive", "tens_stress")
    assert not [p for p in PARAMS if p.startswith("coh_")]


def test_tape_layer_takes_mpa_modulus_and_flags_unit_mistake(make_window, project, pump):
    """테이프·점접착제: 분류하면 100 MPa 아래 E와 범위가 오류 없이 저장되고, ν가 낮으면(단단한 재료를 GPa로 넣은 실수)
    빨간 오류로 막는다."""
    from ap_pkg_matfit.ui.pages.material_table import C_FAM
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])                                    # 자동 범위
    mp, mt = _model_page(make_window, app)
    key = "emc.static_e"
    box = mt.table.itemDelegateForColumn(C_FAM).createEditor(
        mt.table.viewport(), None, mt.table.model().index(mt.materials().index("emc"), C_FAM))
    texts = [box.itemText(i) for i in range(box.count())]
    assert "  점접착제·양면테이프(PSA)" in texts and "  전기박리 테이프(EDT)" in texts
    box.deleteLater()
    mt.set_family("emc", "polymer.edt")
    mt.set_value("emc", "nu", "0.49")
    mt.set_value("emc", "static_e", "0.45")
    assert pump(lambda: mt.key_bounds()[key][1].initial == 0.45)
    b = mt.key_bounds()[key][1]
    assert (b.lower, b.upper) == (pytest.approx(0.225), pytest.approx(0.9)) and b.hard_lower == 0.003
    assert mt.grade_of("emc", "static_e") == "" and mt._bound_errors(key, *mt.key_bounds()[key]) == []
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().baseline.as_dict()[key] == 0.45
    mt.set_family("emc", "")
    mt.set_value("emc", "nu", "0.3")
    mt.set_value("emc", "static_e", "22")
    assert pump(lambda: mt.key_bounds()[key][1].initial == 22.0)
    (msg,) = mt._bound_errors(key, *mt.key_bounds()[key])
    assert "단위(MPa)를 확인하세요" in msg
