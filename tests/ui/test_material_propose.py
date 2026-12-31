"""단계 22 K2 재료 제안 창(§6.7): 기본 체크(높음·보통 켬, 낮음 끔·분류 빈 칸이면 체크 불가, 지정됨 끔), "이 이름
기억"(적용할 수 있는 규칙 행에서만 켜고 끔 — 기본 켬은 높음 + 정확 별칭 일치만, 낮음은 고른 뒤, 에이전트 행엔 없음, 가져온
PKG 재료 키는 잠금), 상세 표(지금
→ 제안 값·탐색 범위), [재료 추천]이 PKG 표의 유일한 새 버튼, [적용] → 표 편집 상태 → [PKG 저장] 때만 분류·범위 출처·별칭
기억. 검증 수정: 저장 전 절대 한계·저장된 한계로 값·범위를 맞춰 저장이 통과, 범위 끝 초기값은 자동 규칙, 별칭 쓰기 실패도
시험 패널에 알림, 두 번째 적용에서 끈 기억은 지움. 참고값표(창 단위 시험)·이름·값은 합성."""
from __future__ import annotations

import yaml
from PySide6.QtWidgets import QPushButton

from ap_pkg_matfit.bootstrap import user_settings_dir
from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.catalog import MaterialFamily
from ap_pkg_matfit.domain.knowledge.matching import classify
from ap_pkg_matfit.ui.pages.material_propose import C_CONF, C_COUNT, C_EVIDENCE, C_REMEMBER, MaterialProposeDialog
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
    assert dlg.cell_text("l1_emc", C_EVIDENCE) == "다른 이름 emc · 값 2/2 · 위치 맞음"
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
    assert dlg.has_remember("l1_emc") and dlg.remember_checked("l1_emc") and dlg.can_remember("l1_emc")
    # 보통(짧은 별칭 da)은 켜고 끌 수 있지만 기본 끔(K2 재검증: 기본 켬은 높음 + 정확 별칭 일치만)
    assert dlg.can_remember("da1") and not dlg.remember_checked("da1")
    assert "기본으로 끕니다" in dlg.table.item(dlg.row_of("da1"), C_REMEMBER).toolTip()
    # 낮음은 계열을 고르기 전엔 끈 채 비활성(사람이 확정하지 않은 행), 고르면 켤 수 있지만 기본 끔, 비우면 다시 비활성
    assert dlg.has_remember("x1") and not dlg.can_remember("x1") and not dlg.remember_checked("x1")
    assert dlg.cell_text("x1", C_REMEMBER) == "기억"
    assert "재료 종류를 고르면" in dlg.table.item(dlg.row_of("x1"), C_REMEMBER).toolTip()
    dlg.set_checked("x1", True)
    dlg.set_remember("x1", True)                                  # 강제로 켜도 고르기 전엔 기억하지 않는다
    assert "x1" not in dlg.remember()
    dlg.pick("x1", "semiconductor.syn_die")
    assert dlg.can_remember("x1") and not dlg.remember_checked("x1")
    dlg.set_remember("x1", True)                                  # 사람이 켬
    dlg.pick("x1", "polymer.syn_da")                              # 다른 계열로 바꿔도 사람이 켠 상태는 지킨다
    assert dlg.can_remember("x1") and dlg.remember_checked("x1")
    dlg.pick("x1", "")
    assert dlg.has_remember("x1") and not dlg.can_remember("x1") and not dlg.remember_checked("x1")
    assert not dlg.has_remember("ag1")                           # 에이전트 제안 행에는 칸이 없다
    dlg.set_checked("ag1", True)
    dlg.set_remember("da1", True)
    assert dlg.remember() == {"l1_emc", "da1"}                    # 체크한 규칙 행만
    dlg.set_remember("da1", False)
    assert dlg.remember() == {"l1_emc"}


def test_remember_default_on_only_for_high_exact_alias_rows(qapp):
    """K2 재검증 1(c): "이 이름 기억" 기본 켬 = 높음이면서 정확 별칭(또는 기억한 이름) 일치로 나온 1위 계열. 앞부분·비슷한
    이름 행은 기본 끔. 사람이 칸을 건드리지 않았으면 계열을 바꿀 때 새 기본값을 따른다."""
    rows = {"mold_cap": ("mold_cap",), "molds": ("molds",), "substrat": ("substrat",), "dei_attach": ("dei_attach",),
            "x_7": ("x_7",)}
    inputs = {m: P.MaterialInput(m, names, names, (), None, "plastic") for m, names in rows.items()}
    props = {m: P.propose(i, CAT, SPECS, {"x_7": "polymer.syn_emc"}) for m, i in inputs.items()}
    kinds = {m: (p.confidence, p.candidate().name_kind) for m, p in props.items()}
    assert kinds == {"mold_cap": ("high", "exact"), "molds": ("medium", "prefix"), "substrat": ("medium", "similar"),
                     "dei_attach": ("medium", "similar"), "x_7": ("high", "remembered")}
    assert {m: p.remember_default for m, p in props.items()} == {
        "mold_cap": True, "molds": False, "substrat": False, "dei_attach": False, "x_7": True}

    def again(mat: str, fid: str) -> P.MaterialProposal:
        i = inputs[mat]
        cls = classify(i.names, i.value_map(), i.roles, CAT, {"x_7": "polymer.syn_emc"})
        return P.propose_for(i, fid, CAT, SPECS, classification=cls, chosen=bool(fid))

    dlg = MaterialProposeDialog(list(props.values()), OPTIONS, {}, again)
    assert {m: dlg.remember_checked(m) for m in rows} == {
        "mold_cap": True, "molds": False, "substrat": False, "dei_attach": False, "x_7": True}
    assert all(dlg.can_remember(m) for m in rows) and all(dlg.is_checked(m) for m in rows)
    assert dlg.remember() == {"mold_cap", "x_7"}
    # 높음·정확 행에서 1위가 아닌 계열을 고르면(건드리지 않았으니) 기본 끔, 다시 1위를 고르면 기본 켬
    dlg.pick("mold_cap", "laminate.syn_sub")
    assert not dlg.remember_checked("mold_cap")
    dlg.pick("mold_cap", "polymer.syn_emc")
    assert dlg.remember_checked("mold_cap")
    # 사람이 끈 뒤에는 계열을 바꿔도 그대로
    dlg.set_remember("mold_cap", False)
    dlg.pick("mold_cap", "laminate.syn_sub")
    dlg.pick("mold_cap", "polymer.syn_emc")
    assert not dlg.remember_checked("mold_cap")


def test_remember_is_locked_off_for_imported_package_keys(qapp):
    part = "MOLD_CAP_TOP_P01"                                    # 가져온 .k 부품 이름(합성) → 기본 재료 키
    i = P.MaterialInput("mold_cap_top_p01", ("mold_cap_top_p01", part), (), (), None, "auto", imported=True)
    p = P.propose(i, CAT, SPECS)
    assert (p.family_id, p.confidence) == ("polymer.syn_emc", "high") and not p.rememberable
    dlg = MaterialProposeDialog([p], OPTIONS, {})
    m = "mold_cap_top_p01"
    assert dlg.is_checked(m) and dlg.has_remember(m) and not dlg.can_remember(m) and not dlg.remember_checked(m)
    assert dlg.cell_text(m, C_REMEMBER) == "기억 안 함"
    dlg.set_remember(m, True)                                    # 강제로 켜도 기억하지 않는다
    assert dlg.remember() == set()
    assert P.apply_plan(dlg.selected(), {m}).remember == ()


def test_detail_rows_show_current_proposed_origin_and_range(qapp):
    dlg = _dialog()
    dlg.select("l1_emc")
    rows = dlg.detail_texts()
    assert "E [MPa] | 20000 | 20000 | 기본 | - | 15000 ~ 25000 (참고값표)" in rows
    assert "ρ [g/cm³] | 2.05 | 2 | 기본 | - | -" in rows          # 표와 같은 표시 단위, 고정 물성은 범위 없음
    assert any(r.startswith("Etan [MPa] | - | 500 | 기본") for r in rows)
    dlg.select("x1")
    assert dlg.detail_texts() == [] and "직접 골라야" in dlg.notes.text()


def test_detail_shows_current_range_and_warns_when_user_range_is_replaced(qapp):
    inputs = _inputs()
    props = [P.propose(i, CAT, SPECS) for i in inputs.values()]
    now = {"l1_emc.static_e": (1.2e4, 2.8e4, "manual"), "da1.static_e": (1.5e3, 6.0e3, "auto")}
    dlg = MaterialProposeDialog(props, OPTIONS, {}, None, current_bounds=now)
    dlg.select("l1_emc")
    assert "E [MPa] | - | 20000 | 기본 | 12000 ~ 28000 (사용자 지정) | 15000 ~ 25000 (참고값표)" in dlg.detail_texts()
    assert "적용하면 지금 사용자 지정 탐색 범위를 바꿉니다: E [MPa]" in dlg.notes.text()
    dlg.select("da1")
    assert "E [MPa] | - | 3000 | 기본 | 1500 ~ 6000 (자동) | 1000 ~ 6000 (참고값표)" in dlg.detail_texts()
    assert "사용자 지정 탐색 범위를 바꿉니다" not in dlg.notes.text()


def test_held_param_shows_limit_conflict_row_and_note(qapp):
    """K2 재검증 2: 유효 한계가 뒤집힌 파라미터는 "(제안 안 함)"·"한계 충돌" 행과 원인 메모, 바꿀 값 수에 세지 않는다."""
    i = _inputs()["l1_emc"]
    p = P.propose_for(i, "polymer.syn_emc", CAT, SPECS, limits={"static_e": (None, 3000.0)})
    now = {"l1_emc.static_e": (1.0e4, 3.0e3, "manual")}
    dlg = MaterialProposeDialog([p], OPTIONS, {"l1_emc.static_e": 2.0e4}, None, current_bounds=now)
    dlg.select("l1_emc")
    rows = dlg.detail_texts()
    assert "E [MPa] | 20000 | (제안 안 함) | 탐색 범위가 한계와 맞지 않음 | 10000 ~ 3000 (사용자 지정) | -" in rows
    assert "사용자 상한 3000이 참고값표 하한 5000(" in dlg.notes.text() and "지금 값을 둡니다" in dlg.notes.text()
    assert "탐색 범위가 한계와 맞지 않음 1" in dlg.cell_text("l1_emc", C_COUNT)
    assert not any(r.startswith("E [MPa]") and "참고값표)" in r for r in rows)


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
    """표 칸 위젯(재료카드 칸 단추)·에이전트 제안 띠(단계 22 K5 §9.4 — 띠의 [보기]는 띠의 일부)를 뺀 재료 표의 단추."""
    return [b for b in mt.findChildren(QPushButton)
            if not mt.table.isAncestorOf(b) and not mt.bounds.isAncestorOf(b) and not mt.agent_band.isAncestorOf(b)]


def test_propose_button_is_the_only_button_shown_on_a_plain_pkg_table(make_window, project):
    win = make_window(project.app())
    mt = win.pages["model"].material_table
    shown = lambda: [b.text() for b in _outside_buttons(mt) if b.isVisibleTo(mt)]  # noqa: E731
    assert shown() == ["재료 추천"]
    assert [b.text() for b in _outside_buttons(mt)] == ["재료 추천", "볼 치수로 계산"]        # 볼층 등가 재료가 있을 때만 보인다
    mt.set_knowledge(())                                          # 참고값표가 없으면 숨김
    assert shown() == []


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
    pump(lambda: any("사용자 지정(참고값표)" in t for t in mt.bound_row_texts()))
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



# ---------------------------------------------------------------- 검증 수정(K2): 한계·끝 규칙·별칭 실패·기억 끄기

def test_unsaved_absolute_limit_is_used_and_save_passes(make_window, project, pump):
    """D1: 표에 입력만 한(저장 전) 절대 상한 28000 → 제안 범위가 그 안으로 잘리고 [PKG 저장]이 통과한다."""
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    mt.set_limit("emc.static_e", "", "28000")
    pump(lambda: mt.search_limits()[0].get("emc.static_e") == (None, 28000.0))
    assert app.project_service.load().limits().get("emc.static_e") is None            # 저장 안 됨
    got: list[P.MaterialProposal] = []

    def run(dlg: MaterialProposeDialog) -> None:
        got.append(dlg.proposal("emc"))
        dlg.apply()

    page.run_propose = run
    mt.propose_btn.click()
    b = {x.param: x for x in got[0].bounds}["static_e"]
    assert (b.lower, b.upper, b.origin) == (11000.0, 28000.0, "catalog")
    assert mt.manual_bounds() == ({**mt.manual_bounds()[0], "emc.static_e": (11000.0, 28000.0)}, [])
    assert page.save_package(), page.pkg_message.text()
    m = app.project_service.load()
    assert m.manual_bounds()["emc.static_e"] == (11000.0, 28000.0) and m.limits()["emc.static_e"] == (None, 28000.0)


def test_saved_limit_below_typical_clips_value_and_save_passes(make_window, project, pump):
    """D2: 저장된 절대 상한 18000, 기준값 15000 → 제안 E = 18000(한계 끝, 맞춘 이유 메모), 범위가 그 값을 품고 저장 통과."""
    app = project.app()
    ps = app.project_service
    ps.update_baseline({"emc.static_e": 15000.0}, [])
    ps.set_search_bounds([(k, lo, hi) for k, (lo, hi) in sorted(ps.load().manual_bounds().items())
                          if k not in ("emc.static_e", "emc.dynamic_e")])          # 고정 범위 없이(자동) 깨끗한 시작
    ps.set_search_limits([("emc.static_e", None, 18000.0)])
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    seen: dict[str, object] = {}

    def run(dlg: MaterialProposeDialog) -> None:
        dlg.select("emc")
        seen["rows"], seen["notes"], seen["p"] = dlg.detail_texts(), dlg.notes.text(), dlg.proposal("emc")
        dlg.apply()

    page.run_propose = run
    mt.propose_btn.click()
    p = seen["p"]
    assert {v.param: v.value for v in p.values}["static_e"] == 18000.0
    assert "static_e: 제안 값 20000이 사용자 절대 한계 밖이라 한계 끝 18000로 맞췄습니다" in seen["notes"]
    assert "한 점" not in seen["notes"]
    assert any(r.startswith("E [MPa] | 15000 | 18000 | 기본 | ") for r in seen["rows"])
    kb = mt.key_bounds()["emc.static_e"][1]
    assert kb.initial == 18000.0 and kb.lower <= 18000.0 <= kb.upper <= 18000.0
    assert mt.manual_bounds()[1] == [] and mt.search_limits()[1] == []
    assert page.save_package(), page.pkg_message.text()
    assert ps.load().baseline.as_dict()["emc.static_e"] == 18000.0


def test_si_die_initial_on_catalog_range_edge_gets_auto_range(make_window, project, pump):
    """기본 참고값표 Si 다이 typical = range 상한 → 제안 범위는 자동 규칙(×0.5~×2, 참고값표 한계로 자름), 초기값이 끝이 아님."""
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    assert mt.key_bounds()["die.static_e"][1].source == "manual"                     # 고정 범위 1e5~1.6e5
    seen: dict[str, object] = {}

    def run(dlg: MaterialProposeDialog) -> None:
        dlg.select("die")
        seen["rows"], seen["notes"] = dlg.detail_texts(), dlg.notes.text()
        dlg.apply()

    page.run_propose = run
    mt.propose_btn.click()
    e = app.knowledge.family("semiconductor.si_die").param("static_e")
    assert any(r == f"E [MPa] | 130000 | {e.typical:g} | 기본 | 100000 ~ 160000 (사용자 지정) | "
               f"{e.limit[0]:g} ~ {e.limit[1]:g} (자동 규칙)" for r in seen["rows"]), seen["rows"]
    assert "제안 값이 참고값표 범위 끝(1% 안)이라" in seen["notes"] and "바꿉니다: E [MPa]" in seen["notes"]
    kb = mt.key_bounds()["die.static_e"][1]
    assert kb.source == "auto" and (kb.lower, kb.upper) == e.limit and kb.initial == e.typical
    from ap_pkg_matfit.domain.knowledge.plausibility import position
    assert 0.01 < position(kb.initial, kb.lower, kb.upper, kb.log) < 0.99
    assert page.save_package(), page.pkg_message.text()
    assert "die.static_e" not in app.project_service.load().manual_bounds()


def test_user_upper_below_catalog_lower_holds_e_and_keeps_table_value(make_window, project, pump):
    """K2 재검증 2: EMC 분류 + 표에 사용자 상한 3000만 → 쪽별 병합 유효 한계 [참고값표 하한 ~ 3000]이 뒤집힘. 제안 창은
    E 값·범위를 제안하지 않고(한계 충돌 메모), 적용해도 표의 E 값·범위는 그대로다(예전엔 범위 [1500, 6000])."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([(k, lo, hi) for k, (lo, hi) in sorted(ps.load().manual_bounds().items())
                          if k not in ("emc.static_e", "emc.dynamic_e")])
    ps.update_baseline({"emc.static_e": 2500.0}, [])
    ps.set_material_families({"emc": "polymer.emc"})
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    mt.set_limit("emc.static_e", "", "3000")
    pump(lambda: mt.search_limits()[0].get("emc.static_e") == (None, 3000.0))
    before = (mt.values()[0].get("emc.static_e"), dict(mt.manual_bounds()[0]).get("emc.static_e"))
    seen: dict[str, object] = {}

    def run(dlg: MaterialProposeDialog) -> None:
        dlg.select("emc")
        seen["p"], seen["rows"], seen["notes"] = dlg.proposal("emc"), dlg.detail_texts(), dlg.notes.text()
        dlg.set_checked("emc", True)                                                   # 지정됨 행을 일부러 적용
        dlg.apply()

    page.run_propose = run
    mt.propose_btn.click()
    p = seen["p"]
    lo = app.knowledge.family("polymer.emc").param("static_e").limit[0]
    assert p.confidence == "assigned" and p.held == ("static_e",)
    assert all(v.param != "static_e" for v in p.values) and all(b.param != "static_e" for b in p.bounds)
    assert any(r.startswith("E [MPa] | 2500 | (제안 안 함) | 탐색 범위가 한계와 맞지 않음") for r in seen["rows"]), seen["rows"]
    assert f"[{lo:g} ~ 3000]가 뒤집혔습니다" in seen["notes"] and f"사용자 상한 3000이 참고값표 하한 {lo:g}(" in seen["notes"]
    assert "반대쪽 한계도 직접 넣거나, 내 참고값표의 한계를 근거와 함께 바꾸세요" in seen["notes"]   # 표 오류와 같은 K1 문구
    assert (mt.values()[0].get("emc.static_e"), dict(mt.manual_bounds()[0]).get("emc.static_e")) == before
    assert "emc.static_e" not in mt.pending_origins()


def test_alias_write_failure_warns_keeps_file_and_still_notifies_panels(make_window, project, pump):
    """D3·D6: 사용자 별칭 파일에 맞는 항목 + 틀린 항목 → 저장은 되고 경고, 파일은 그대로, 시험 패널에도 알린다: 모든 패널이
    프로젝트를 다시 읽고, 재확정 확인(`package_saved`)은 PKG를 쓰는 시험만 한다(테이프 정적은 [시편 저장] 때)."""
    app = project.app()
    f = _alias_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    text = "schema: 1\naliases:\n  - {name: keep_me, family: polymer.emc}\n  - {name: broken}\n"
    f.write_text(text, encoding="utf-8")
    win = make_window(app)
    page = win.pages["model"]
    called: dict[str, list[str]] = {"reload_project": [], "package_saved": []}
    for key, panel in page.test_panels.items():
        for name, keys in called.items():
            setattr(panel, name, lambda o=getattr(panel, name), k=key, keys=keys: (keys.append(k), o())[1])
    page.run_propose = lambda dlg: dlg.apply()
    page.material_table.propose_btn.click()
    assert page.material_table.remember_pairs()
    assert page.save_package()
    assert sorted(called["reload_project"]) == sorted(page.test_panels) == [
        "bending", "compression", "impact", "tape", "tape_impact", "tape_shear"]         # 모두 다시 읽는다
    assert sorted(called["package_saved"]) == ["bending", "impact"]                    # PKG를 쓰는 시험에 늘 알린다
    msg = page.pkg_message.text()
    assert msg.startswith("PKG 저장됨") and "이름 기억(다른 이름 파일 쓰기) 실패" in msg and "그대로 둡니다" in msg
    assert f.read_text(encoding="utf-8") == text                                       # 못 읽은 파일은 덮지 않는다
    assert MaterialFamily("emc", "polymer.emc", "user") in app.project_service.load().material_families
    # 기억할 이름은 남아 있다: 파일을 고친 뒤 [PKG 저장]을 다시 누르면 쓰고, 맞던 항목은 그대로
    pairs = page.material_table.remember_pairs()
    assert pairs and not page.unsaved_package()
    f.write_text("schema: 1\naliases:\n  - {name: keep_me, family: polymer.emc}\n", encoding="utf-8")
    assert page.save_package() and "실패" not in page.pkg_message.text()
    names = {x["name"]: x["family"] for x in yaml.safe_load(f.read_text(encoding="utf-8"))["aliases"]}
    assert names == {"keep_me": "polymer.emc", **dict(pairs)} and page.material_table.remember_pairs() == []


def test_second_apply_with_remember_off_undoes_first(make_window, project, pump):
    """D7: 첫 적용(기억 켬) 뒤 두 번째 적용에서 끄면 기억할 별칭에서 빠진다(재료마다 마지막 적용)."""
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    page.run_propose = lambda dlg: dlg.apply()
    mt.propose_btn.click()
    assert mt.remember_pairs() == [("die", "semiconductor.si_die"), ("emc", "polymer.emc")]

    def run2(dlg: MaterialProposeDialog) -> None:
        dlg.set_checked("emc", True)
        dlg.set_remember("emc", False)
        dlg.set_checked("die", False)                                                  # 적용 안 한 행은 그대로
        dlg.apply()

    page.run_propose = run2
    mt.propose_btn.click()
    assert mt.remember_pairs() == [("die", "semiconductor.si_die")]
    assert page.save_package(), page.pkg_message.text()
    names = {x["name"]: x["family"] for x in yaml.safe_load(_alias_file().read_text(encoding="utf-8"))["aliases"]}
    assert names == {"die": "semiconductor.si_die"}


# ---------------------------------------------------------------- K2 최종 검증: 표 "제안" = 창 분류, 이름 확인 필요 메모

def _k_package(app) -> None:
    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    app.project_service.update_package(PackageSpec("pkg_k", 14.0, 2.0, (
        Layer("base", 0.3, "sub"), Layer("mid", 0.02, "die_attachment"), Layer("chip", 0.2, "die_a"),
        Layer("top", 0.4, "sic_die"))))


def test_table_suggestion_is_the_window_classification(make_window, project, pump):
    """재료 표 분류 칸의 "제안: … — 확인 필요"는 [재료 추천] 창과 같은 입력·같은 분류다(예전: 정확 별칭 규칙이라
    die_attachment를 실리콘 다이로 보였다). 표 값을 고치면 같이 바뀐다."""
    app = project.app()
    _k_package(app)
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    page.reload_project()
    page.select_package("pkg_k")
    pump(lambda: mt.materials() == ["sub", "die_attachment", "die_a", "sic_die"])
    seen: dict[str, tuple[str, str]] = {}

    def run(dlg: MaterialProposeDialog) -> None:
        seen.update({p.material: (p.family_id, p.confidence) for p in dlg.proposals()})
        dlg.reject()
    page.run_propose = run
    mt.propose_btn.click()
    labels = {f.family_id: f.label_ko for f in app.knowledge.catalog().families}
    assert seen["die_attachment"] == ("polymer.die_attach", "medium")
    assert seen["die_a"] == ("semiconductor.si_die", "high") and seen["sic_die"] == ("semiconductor.si_die", "medium")
    for mat, (fid, conf) in seen.items():
        want = f"제안: {labels[fid]} — 확인 필요" if conf in ("high", "medium") else "미지정"
        assert mt.family_text(mat) == want, (mat, mt.family_text(mat))
    # die_a에 다이 접착 E를 입력하면 창도 표도 다이가 아니다(근거 충돌 → low, 표 제안 없음)
    mt.set_value("die_a", "static_e", "5256")
    pump(lambda: mt.family_text("die_a") == "미지정")
    page.run_propose = run
    mt.propose_btn.click()
    assert seen["die_a"][1] == "low"


def test_material_token_note_in_window(make_window, project, pump, tmp_path):
    """SiC_die: 실리콘 다이로 두되 확신도 보통·기억 끔, 상세 메모 "재료 토큰이 … 다름"(K2 최종 검증)."""
    import os
    app = project.app()
    _k_package(app)
    win = make_window(app)
    page = win.pages["model"]
    page.reload_project()
    page.select_package("pkg_k")
    mt = page.material_table
    pump(lambda: "sic_die" in mt.materials())
    seen: dict[str, object] = {}

    def run(dlg: MaterialProposeDialog) -> None:
        dlg.resize(1180, 640)
        dlg.show()
        dlg.select("sic_die")
        pump(lambda: bool(dlg.notes.text()))
        seen["notes"], seen["conf"] = dlg.notes.text(), dlg.cell_text("sic_die", C_CONF)
        seen["remember"], seen["ev"] = dlg.remember_checked("sic_die"), dlg.cell_text("sic_die", C_EVIDENCE)
        shot = os.environ.get("K2_SHOT")
        if shot:
            dlg.grab().save(shot)
        dlg.reject()
    page.run_propose = run
    mt.propose_btn.click()
    assert seen["conf"] == "보통" and seen["remember"] is False
    assert seen["ev"].startswith("다른 이름 die · 재료 토큰 다름")
    assert str(seen["notes"]).startswith("재료 토큰이 '실리콘 다이' 재료 종류와 다름: 이름에 이 재료 종류로 보지 않는 재료 이름(si_c)")


# ---------------------------------------------------------------- K2 최종 검증 잔여: 층 표 편집 → 표 제안 다시 만듦

def test_layer_name_thickness_and_order_edits_refresh_table_suggestion(make_window, project, pump, monkeypatch):
    """층 표의 이름(1열)·두께(2열)·순서를 고치면 표의 "제안"을 다시 만든다(예전: 재료 키(3열)만 — 층 이름을 die_attach로
    바꿔도 표는 미분류, 창은 다이 접착 제안). 다시 만든 제안은 창과 같다."""
    from ap_pkg_matfit.application.material_advisor import MaterialAdvisor
    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    app = project.app()
    app.project_service.update_package(PackageSpec("pkg_n", 14.0, 2.0, (
        Layer("base", 0.3, "sub"), Layer("mid", 0.02, "mat_a"), Layer("top", 0.4, "emc"))))
    calls: list[tuple[float, ...]] = []
    orig = MaterialAdvisor.suggestions

    def spy(self, package_id, **kw):
        pkg = kw.get("package")
        calls.append(tuple(la.thickness_mm for la in pkg.layers) if pkg is not None else ())
        return orig(self, package_id, **kw)
    monkeypatch.setattr(MaterialAdvisor, "suggestions", spy)
    win = make_window(app)
    page = win.pages["model"]
    mt, pe = page.material_table, page.package_editor
    page.reload_project()
    page.select_package("pkg_n")
    assert pump(lambda: mt.materials() == ["sub", "mat_a", "emc"])
    assert mt.family_text("mat_a") == "미지정"
    # 층 이름(1열): mid → Die_Attach → 표 제안 = 다이 접착(창과 같음)
    pe.table.item(1, 1).setText("Die_Attach")
    assert pump(lambda: mt.family_text("mat_a") == "제안: 다이 접착재(DAF·페이스트) — 확인 필요", 3.0)
    seen: dict[str, tuple[str, str]] = {}

    def run(dlg: MaterialProposeDialog) -> None:
        seen.update({p.material: (p.family_id, p.confidence) for p in dlg.proposals()})
        dlg.reject()
    page.run_propose = run
    mt.propose_btn.click()
    assert seen["mat_a"] == ("polymer.die_attach", "high")
    # 두께(2열): 다시 만든 제안 입력에 새 두께가 들어간다
    n = len(calls)
    pe.table.item(1, 2).setText("0.05")
    assert pump(lambda: len(calls) > n and calls[-1][1] == 0.05, 3.0)
    # 이름을 되돌리면 제안이 사라진다(근거 없음)
    pe.table.item(1, 1).setText("mid")
    assert pump(lambda: mt.family_text("mat_a") == "미지정", 3.0)
    # 순서(▲·▼): 층을 옮겨도 다시 만든다
    n = len(calls)
    assert pe.move_layer(1, +1)
    assert pump(lambda: len(calls) > n, 3.0)
    assert mt.family_text("emc") == "제안: 몰드 수지(EMC) — 확인 필요"
