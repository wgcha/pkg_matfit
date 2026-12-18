"""단계 22 K2 재료 제안 창(§6.7): 기본 체크(높음·보통 켬, 낮음 끔·분류 빈 칸이면 체크 불가, 지정됨 끔), "이 이름
기억" 기본 켬·에이전트 행엔 없음, 상세 표, [재료 추천]이 PKG 표의 유일한 새 버튼, [적용] → 표 편집 상태 → [PKG 저장]
때만 분류·범위 출처·별칭 기억. 카탈로그(창 단위 시험)·이름·값은 합성."""
from __future__ import annotations

import yaml
from PySide6.QtWidgets import QPushButton

from ap_pkg_matfit.bootstrap import user_settings_dir
from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.catalog import MaterialFamily
from ap_pkg_matfit.domain.knowledge.matching import classify
from ap_pkg_matfit.ui.pages.material_propose import C_CONF, C_COUNT, C_EVIDENCE, MaterialProposeDialog
from tests.unit.test_name_matching import CAT, EMC_VALUES, SPECS

OPTIONS = [(f.family_id, f.label_ko, f.group) for f in CAT.families]


def _inputs() -> dict[str, P.MaterialInput]:
    rows = [
        ("l1_emc", ("L1_EMC_A1",), EMC_VALUES, {"top_cover"}, ""),          # high
        ("da1", ("DA1",), {"static_e": 3.0e3}, {"interlayer_thin"}, ""),     # medium(짧은 별칭)
        ("x1", ("X1",), {}, {"interlayer_thick"}, ""),                       # low
        ("sub", ("sub",), {"static_e": 2.6e4}, {"bottom"}, "laminate.syn_sub"),   # 지정됨
    ]
    return {m: P.MaterialInput(m, (m, *names), names, tuple(sorted(v.items())), frozenset(r), "plastic",
                               current_family=fam) for m, names, v, r, fam in rows}


def _dialog(extra: list[P.MaterialProposal] = ()) -> MaterialProposeDialog:
    inputs = _inputs()
    props = [P.propose(i, CAT, SPECS) for i in inputs.values()] + list(extra)

    def again(mat: str, fid: str) -> P.MaterialProposal:
        i = inputs[mat]
        cls = classify(i.names, i.value_map(), i.roles, CAT)
        return P.propose_for(i, fid, CAT, SPECS, classification=cls, chosen=bool(fid))

    current = {f"{m}.{k}": x for m, i in inputs.items() for k, x in i.values}
    return MaterialProposeDialog(props, OPTIONS, current, again)


def test_default_checks_low_needs_pick_assigned_off(qapp):
    dlg = _dialog()
    assert [dlg.proposal(m).confidence for m in dlg.materials()] == ["high", "medium", "low", "assigned"]
    assert dlg.is_checked("l1_emc") and dlg.is_checked("da1")
    assert not dlg.is_checked("x1") and not dlg.can_check("x1") and dlg.family_choice("x1") == ""
    dlg.set_checked("x1", True)                                   # 계열을 고르기 전엔 체크되지 않는다
    assert not dlg.is_checked("x1")
    assert not dlg.is_checked("sub") and dlg.can_check("sub") and dlg.cell_text("sub", C_CONF) == "지정됨"
    assert dlg.cell_text("l1_emc", C_EVIDENCE) == "별칭 emc · 값 2/2 · 위치 맞음"
    assert [p.material for p in dlg.selected()] == ["l1_emc", "da1"]
    # 낮음: 계열을 직접 고르면 체크할 수 있고(골랐으니 켜짐), 비우면 다시 꺼진다
    dlg.pick("x1", "semiconductor.syn_die")
    p = dlg.proposal("x1")
    assert p.chosen and p.family_id == "semiconductor.syn_die" and p.values
    assert dlg.can_check("x1") and dlg.is_checked("x1") and dlg.cell_text("x1", C_CONF) == "낮음 · 직접 고름"
    assert dlg.cell_text("x1", C_COUNT).startswith("2")
    dlg.pick("x1", "")
    assert not dlg.can_check("x1") and not dlg.is_checked("x1") and not dlg.proposal("x1").applicable


def test_remember_default_on_rules_rows_only(qapp):
    agent = P.propose_for(_inputs()["x1"], "semiconductor.syn_die", CAT, SPECS, confidence="medium", source="agent")
    agent = P.MaterialProposal(**{**{f: getattr(agent, f) for f in agent.__dataclass_fields__}, "material": "ag1"})
    dlg = _dialog([agent])
    assert dlg.has_remember("l1_emc") and dlg.remember_checked("l1_emc")
    assert dlg.has_remember("x1") and dlg.remember_checked("x1")
    assert not dlg.has_remember("ag1")                           # 에이전트 제안 행에는 칸이 없다
    dlg.set_checked("ag1", True)
    assert dlg.remember() == {"l1_emc", "da1"}                    # 체크한 규칙 행만
    dlg.set_remember("da1", False)
    assert dlg.remember() == {"l1_emc"}


def test_detail_rows_show_current_proposed_origin_and_range(qapp):
    dlg = _dialog()
    dlg.select("l1_emc")
    rows = dlg.detail_texts()
    assert "E [MPa] | 20000 | 20000 | 기본 | 15000 ~ 25000 (카탈로그)" in rows
    assert "ρ [g/cm³] | 2.05 | 2 | 기본 | -" in rows              # 표와 같은 표시 단위, 고정 물성은 범위 없음
    assert any(r.startswith("Etan [MPa] | - | 500 | 기본") for r in rows)
    dlg.select("x1")
    assert dlg.detail_texts() == [] and "직접 골라야" in dlg.notes.text()


def test_apply_button_counts_and_closes(qapp):
    dlg = _dialog()
    assert dlg.apply_btn.text() == "적용(2)" and dlg.apply_btn.isDefault()
    dlg.set_checked("l1_emc", False)
    dlg.set_checked("da1", False)
    assert not dlg.apply_btn.isEnabled()
    dlg.set_checked("sub", True)
    dlg.apply()
    assert dlg.applied and [p.material for p in dlg.selected()] == ["sub"]


# ---------------------------------------------------------------- PKG 표 → 창 → 표 → [PKG 저장]

def _alias_file():
    return user_settings_dir() / "knowledge" / "aliases.local.yaml"


def _outside_buttons(mt) -> list[QPushButton]:
    """표 칸 위젯(재료카드 칸 단추)을 뺀 재료 표의 단추."""
    return [b for b in mt.findChildren(QPushButton)
            if not mt.table.isAncestorOf(b) and not mt.bounds.isAncestorOf(b)]


def test_propose_button_is_the_only_new_button_on_pkg_table(make_window, project):
    win = make_window(project.app())
    mt = win.pages["model"].material_table
    assert [b.text() for b in _outside_buttons(mt)] == ["재료 추천"]
    assert mt.propose_btn.isVisibleTo(mt)
    mt.set_knowledge(())                                          # 카탈로그가 없으면 숨김
    assert not mt.propose_btn.isVisibleTo(mt)


def test_apply_goes_to_table_and_save_writes_families_origins_and_aliases(make_window, project, pump):
    app = project.app()
    ps = app.project_service
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    seen: list[MaterialProposeDialog] = []

    def run(dlg: MaterialProposeDialog) -> None:
        seen.append(dlg)
        assert {p.material: p.confidence for p in dlg.proposals()} == {"die": "high", "emc": "high"}
        dlg.set_remember("die", False)
        dlg.apply()

    page.run_propose = run
    mt.propose_btn.click()
    assert seen and seen[0].applied
    # 표 편집 상태(저장 전): 분류·값·범위 출처, 별칭은 아직 없음
    assert mt.families() == {"die": "semiconductor.si_die", "emc": "polymer.emc"}
    e = app.knowledge.family("polymer.emc").param("static_e")
    assert float(mt.cell_text("emc", "static_e")) == e.typical
    assert mt.key_bounds()["emc.static_e"][1].source == "manual"
    assert mt.pending_origins()["emc.static_e"] == "catalog"
    pump(lambda: any("사용자 지정(카탈로그)" in t for t in mt.bound_row_texts()))
    assert mt.dirty and page.unsaved and "재료 추천 2개 적용" in page.pkg_message.text()
    assert mt.remember_pairs() == [("emc", "polymer.emc")]
    assert not _alias_file().exists() and ps.load().material_families == ()
    # 다시 읽어도(저장 전, 몇 번이든) 편집이 남는다
    for _ in range(2):
        page.reload_project()
        assert mt.families()["emc"] == "polymer.emc" and float(mt.cell_text("emc", "static_e")) == e.typical
        assert mt.values()[0]["emc.static_e"] == e.typical and mt.pending_origins()["emc.static_e"] == "catalog"
    assert page.save_package(), page.pkg_message.text()
    m = ps.load()
    assert MaterialFamily("emc", "polymer.emc", "user") in m.material_families
    assert m.origins().get("emc.static_e") == "catalog" and m.baseline.as_dict()["emc.static_e"] == e.typical
    names = {x["name"]: x["family"] for x in yaml.safe_load(_alias_file().read_text(encoding="utf-8"))["aliases"]}
    assert names == {"emc": "polymer.emc"}                       # 끈 행(die)은 기억하지 않음
    assert not mt.dirty and mt.pending_origins() == {} and mt.remember_pairs() == []


def test_closing_without_apply_changes_nothing(make_window, project):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    page.run_propose = lambda dlg: dlg.reject()
    mt.propose_btn.click()
    assert mt.families() == {} and not mt.dirty and not _alias_file().exists()


def test_manual_bound_edit_drops_catalog_origin(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    page.run_propose = lambda dlg: dlg.apply()
    mt.propose_btn.click()
    assert mt.pending_origins().get("emc.static_e") == "catalog"
    mt.set_bound("emc.static_e", "16000", "24000")
    pump(lambda: mt.key_bounds()["emc.static_e"][1].lower == 16000.0)
    assert "emc.static_e" not in mt.pending_origins()
    assert page.save_package(), page.pkg_message.text()
    assert "emc.static_e" not in app.project_service.load().origins()

