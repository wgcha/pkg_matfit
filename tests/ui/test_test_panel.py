"""2단계 공통 패널 틀(`TestPanelFrame`): 3점굽힘·소형충격이 같은 틀(단계 표시줄·하위 탭 순서·버튼·상태 배지·
3D 미리보기·메쉬 검사)을 쓰고, 설명서(TestKind, input_panel "jig")와 연결 어댑터(RecipeLink)만 등록한 새 시험
(시험 전용 가짜 인장)도 model_page를 고치지 않고 같은 틀로 나타난다. 그런 시험은 시험 레시피 조합 API가 없어
지그·하중 편집과 [미리보기]만 되고 확정 칸은 꺼진다(계약 stage18d3 §5.3, 실제 키 입력)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, RecipeLink
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind, end_time_by_displacement
from ap_pkg_matfit.ui.pages.jig_panel import CONFIRM_OFF, NO_CONFIRM_STEP, JigTestPanel
from ap_pkg_matfit.ui.pages.model_editors import JIG_ZERO_HINT
from ap_pkg_matfit.ui.pages.recipe_steps import COMBO_TITLES, TITLES
from ap_pkg_matfit.ui.pages.test_panel import TAB_ORDER, StatusBadge, TestPanelFrame

# 시험 전용 가짜 새 시험: 설명서 + 메모리 연결 어댑터만 있다(전용 패널·덱 작성기·조합 확정 서비스 없음)
TENSION = TestKind(
    test_id="tension.uniaxial@1", label="단축 인장", model_tab="tension", model_tab_label="인장",
    jig_kind="uniaxial_tension", default_jig="jig.tension.std@1", x_axis="displacement", rate="static",
    load_defaults=(("end_time", 0.01), ("velocity", 10.0)), end_time=end_time_by_displacement,
    curve_label="인장 F–δ", fit_keys=(("static_e",), ()), objective="bending_stiffness_v1",
    gate_profile="bending_qualification_v1", role_metric="max_load",
    jig_title="인장 그립", jig_fields=(("jig_length_mm", "그립 간 거리 [mm]"),), recipe_link="tension",
)


class TensionLink(RecipeLink):
    kind = "tension"
    label = "인장 레시피"
    case_label = "인장 케이스"

    def __init__(self) -> None:
        self.links: dict[str, tuple[str | None, str | None]] = {}
        self.hashes: dict[str, str] = {}

    def fields(self, case):
        return self.links.get(case.case_id, (None, None))

    def with_link(self, case, recipe_id, recipe_hash):
        self.links[case.case_id] = (recipe_id, recipe_hash)
        return case

    def latest_hash(self, files, recipe_id):
        return self.hashes.get(recipe_id)

    def load(self, files, recipe_id, recipe_hash):
        return SimpleNamespace(recipe_id=recipe_id, recipe_hash=recipe_hash)


@pytest.fixture
def tension():
    link = TensionLink()
    TEST_KINDS.register(TENSION)
    RECIPE_LINKS.register(link)
    try:
        yield link
    finally:
        RECIPE_LINKS.unregister(link.kind)
        TEST_KINDS.unregister(TENSION.test_id)


def _loads(panel: TestPanelFrame) -> list[str]:
    t = (getattr(panel, "loads", None) or panel.jig_editor.loads).table       # 방법 화면·CHIT = loads
    return [t.item(r, 0).text() for r in range(t.rowCount())]


def _tabs(panel: TestPanelFrame) -> list[str]:
    return [panel.tabs.tabText(i).split(" (")[0] for i in range(panel.tabs.count())]


def _primary(panel: TestPanelFrame) -> list[str]:
    return [b.text() for b in (panel.generate_btn, panel.confirm_btn) if b.property("role") == "primary"]


def _frame_parts(panel: TestPanelFrame) -> tuple:
    return (isinstance(panel, TestPanelFrame), [s.text().split(":")[0][2:] for s in panel.steps.steps],
            panel.generate_btn.text(), panel.confirm_btn.text(), type(panel.state_badge),
            panel.view_tabs.tabText(0), panel.check_table.columnCount(), panel.split.widget(0).minimumWidth())


def test_bend_and_impact_share_one_frame(make_window):
    model = make_window().pages["model"]
    bend, chit = model.bend, model.chit
    assert _frame_parts(bend) == _frame_parts(chit)                  # 두 방법 화면: 단계 이름까지 같은 틀
    assert _frame_parts(bend)[:5] == (True, list(COMBO_TITLES), "미리보기", "시험 레시피 확정", StatusBadge)
    # 하위 탭: 같은 이름·같은 순서(채운 칸만), 하중 표·[하중 저장]도 같은 모양. 방법 화면은 확정 목록 대신
    # 적용 PKG·조합 현황
    for p in (bend, chit):
        assert list(p.tab_keys()) == [k for k in TAB_ORDER if k in p.tab_keys()]
        assert p.tab_index("loads") >= 0 and p.tab_index("confirmed") < 0
    assert _tabs(bend) == ["위치 조건", "지그·치수", "케이스별 하중", "대상 PKG", "PKG별 확정 현황"]
    assert _tabs(chit) == ["시험기", "위치 조건", "지그·치수", "케이스별 하중", "대상 PKG", "PKG별 확정 현황"]
    assert bend.load_save_btn.text() == chit.load_save_btn.text() == "하중 저장"
    assert bend.conditions.add_btn.text() == chit.point_new_btn.text() == "조건 추가"
    assert bend.conditions.delete_btn.text() == "조건 삭제"
    assert not hasattr(chit, "point_del_btn") and not hasattr(chit, "confirm_list")   # CHIT 조건 = 방법([삭제])
    # 설명·지그 안내: 굽힘 = 위치 조건 + 3점 프로필 기본값
    assert "위치 조건" in bend.description.text()
    assert "지지 스팬 10 mm" in bend.method_editor.hint.text()
    # 강조 버튼 = 단계 표시줄의 다음 단계(꺼진 버튼은 강조하지 않는다)
    for p in (bend, chit):
        st = p.steps.states
        want = "미리보기" if st[1] != "done" else "시험 레시피 확정" if st[2] != "done" else None
        btn = {"미리보기": p.generate_btn, "시험 레시피 확정": p.confirm_btn}.get(want)
        assert _primary(p) == ([want] if btn is not None and btn.isEnabled() else [])


def _press(btn) -> None:  # noqa: ANN001
    """버튼에 초점 → Space(누름)."""
    assert btn.isEnabled() and btn.isVisibleTo(btn.window()), btn.text()
    btn.setFocus()
    QTest.keyClick(btn, Qt.Key_Space)


def _spin(spin, text: str) -> None:  # noqa: ANN001
    spin.setFocus()
    le = spin.lineEdit()
    QTest.keyClick(le, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClicks(le, text)
    QTest.keyClick(le, Qt.Key_Return)


def test_jig_kind_without_combo_api_edits_and_previews_but_cannot_confirm(tension, project, make_window,
                                                                         monkeypatch):
    """조합 API가 없는 지그 시험(§5.3): 같은 틀, 탭 = 지그·치수 + 케이스별 하중, 확정 칸은 꺼지고 툴팁으로 이유.
    지그 칸을 키로 고친 뒤 [미리보기](Space) → 지그 저장 + model_only 제출."""
    app = project.app()
    app.project_service.add_case(CaseSpec("ten_a", "spec_a", TENSION.test_id, TENSION.default_jig, "front",  # type: ignore[arg-type]
                                          None, "fit", TENSION.load_defaults), join_stages=False)
    win = make_window(app)
    win.resize(1280, 720)
    model = win.pages["model"]
    i = model.tab_index["tension"]
    panel = model.test_panels["tension"]
    win.tabs.setCurrentWidget(model)
    model.sub_tabs.setCurrentIndex(i)
    assert model.sub_tabs.tabText(i) == "인장" and model.sub_tabs.widget(i) is panel
    # 같은 틀: 단계 표시줄·버튼·배지·3D·검사 표 = 굽힘과 같다
    assert type(panel) is JigTestPanel and _frame_parts(panel)[:2] == (True, list(TITLES))
    assert _frame_parts(panel)[2:] == _frame_parts(model.bend)[2:]     # 방법 화면과 단계 이름만 다르다
    assert panel.title_label.text() == "인장"
    # 칸: 위치 조건 없음(placement 아님)·확정 목록 없음 → 지그·치수, 케이스별 하중
    assert _tabs(panel) == ["지그·치수", "케이스별 하중"] and panel.tab_index("confirmed") < 0
    assert not hasattr(panel, "recipe")                                 # 예전 확정 목록 위젯 없음
    assert panel.diagram is None and panel.diagram_box is None    # 굽힘 지그가 아니면 변수 도식 칸도 없다
    assert [b.title() for b in panel.jig_editor.groups.values()] == ["인장 그립 [mm]"]
    # 설명·지그 안내에 굽힘 문구·값이 없다(위치 조건 없음, 프로필 값을 모르면 일반 문구), 확정 없음을 적는다
    text = panel.description.text()
    assert "위치 조건" not in text and text.startswith("지그·하중") and "확정 없음" in text
    assert panel.jig_editor.hint.text() == JIG_ZERO_HINT and "스팬" not in panel.jig_editor.hint.text()
    assert _loads(panel) == ["ten_a"] and "ten_a" not in _loads(model.bend)
    # 확정 칸: 꺼짐 + 이유 툴팁, 단계 ③ = 확정 없음
    off = CONFIRM_OFF.format(label="인장")
    for w in (panel.confirm_btn, panel.recipe_combo, panel.new_id_edit, panel.new_btn):
        assert not w.isEnabled() and w.toolTip() == off
    assert "PKG별 시험 모델" in off and "[미리보기]" in off
    assert NO_CONFIRM_STEP in panel.steps.steps[2].text() and panel.steps.states[2] != "done"
    assert panel.state_badge.state != "confirmed" and _primary(panel) == ["미리보기"]
    # 지그 칸을 키로 고친다 → 미저장, [미리보기](Space) → 지그 저장 + model_only 제출(가짜 시험이라 해석 플러그인이
    # 없어 컴파일에서 멈춘다 — 제출 요청과 저장까지 본다)
    _spin(panel.jig_editor.spins[TENSION.test_id]["jig_length_mm"], "12")
    assert panel.unsaved
    sent = []
    real = app.run_service.submit
    monkeypatch.setattr(app.run_service, "submit", lambda req: (sent.append(req), real(req))[1])
    _press(panel.generate_btn)
    assert [(r.mode, r.case_ids) for r in sent] == [("model_only", ("ten_a",))]
    assert not panel.unsaved
    case = app.project_service.load().case("ten_a")
    assert case is not None and case.jig_overrides == (("jig_length_mm", 12.0),)
    assert "등록되지 않은 시험" in panel.message.text()
    assert not panel.confirm_btn.isEnabled() and panel.confirm_btn.toolTip() == off   # 미리보기 뒤에도 확정 없음
