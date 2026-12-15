"""2단계 공통 패널 틀(`TestPanelFrame`): 3점굽힘·소형충격이 같은 틀(단계 표시줄·하위 탭 순서·버튼·상태 배지·
3D 미리보기·메쉬 검사)을 쓰고, 설명서(TestKind, input_panel "jig")와 연결 어댑터(RecipeLink)만 등록한 새 시험
(시험 전용 가짜 인장)도 model_page를 고치지 않고 같은 틀로 나타난다."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, RecipeLink
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind, end_time_by_displacement
from ap_pkg_matfit.ui.pages.jig_panel import JigTestPanel
from ap_pkg_matfit.ui.pages.model_editors import JIG_ZERO_HINT
from ap_pkg_matfit.ui.pages.recipe_confirm import CONFIRM_COLUMNS, TARGETS_TITLE, RecipeConfirmList
from ap_pkg_matfit.ui.pages.recipe_steps import COMBO_TITLES, TITLES
from ap_pkg_matfit.ui.pages.test_panel import TAB_ORDER, StatusBadge, TestPanelFrame

# 시험 전용 가짜 새 시험: 설명서 + 메모리 연결 어댑터 + 가짜 확정 서비스만 있다(전용 패널·덱 작성기 없음)
TENSION = TestKind(
    test_id="tension.uniaxial@1", label="단축 인장", model_tab="tension", model_tab_label="인장",
    jig_kind="uniaxial_tension", default_jig="jig.tension.std@1", x_axis="displacement", rate="static",
    load_defaults=(("end_time", 0.01), ("velocity", 10.0)), end_time=end_time_by_displacement,
    curve_label="인장 F–δ", fit_keys=(("static_e",), ()), objective="bending_stiffness_v1",
    gate_profile="bending_qualification_v1", role_metric="max_load",
    jig_title="인장 그립", jig_fields=(("jig_length_mm", "그립 간 거리 [mm]"),), recipe_link="tension",
)
HASH = "e" * 64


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


class TensionRecipes:
    """가짜 확정 서비스(공통 확정 패널이 부르는 list·confirmed·stale·confirm만)."""

    def __init__(self, link: TensionLink) -> None:
        self.link = link
        self.made: dict[str, list[tuple[str, tuple[str, ...]]]] = {}

    def list(self):
        return [SimpleNamespace(recipe_id=rid, confirmed=[h for h, _ in v], latest_hash=v[-1][0])
                for rid, v in self.made.items()]

    def confirmed(self, recipe_id, recipe_hash):
        ids = dict(self.made[recipe_id])[recipe_hash]
        return SimpleNamespace(conditions=[SimpleNamespace(case_id=c) for c in ids])

    def stale(self):
        return {}

    def confirm(self, recipe_id, recipe_path, case_ids):
        self.made.setdefault(recipe_id, []).append((HASH, tuple(case_ids)))
        self.link.hashes[recipe_id] = HASH
        return SimpleNamespace(recipe_id=recipe_id, recipe_hash=HASH,
                               conditions=[SimpleNamespace(case_id=c) for c in case_ids])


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
    assert _frame_parts(bend)[2:] == _frame_parts(chit)[2:]
    assert _frame_parts(bend)[:5] == (True, list(COMBO_TITLES), "미리보기", "시험 레시피 확정", StatusBadge)
    assert _frame_parts(chit)[:2] == (True, list(TITLES))            # CHIT 방법 화면은 E2(그때까지 예전 단계 이름)
    # 하위 탭: 같은 이름·같은 순서(채운 칸만), 하중 표·[하중 저장]도 같은 모양. 굽힘(방법 화면)은 확정 목록 대신
    # 적용 PKG·조합 현황
    for p in (bend, chit):
        assert list(p.tab_keys()) == [k for k in TAB_ORDER if k in p.tab_keys()]
        assert p.tab_index("loads") >= 0
    assert chit.tab_index("confirmed") == chit.tabs.count() - 1 and bend.tab_index("confirmed") < 0
    assert _tabs(bend) == ["위치 조건", "지그·치수", "케이스별 하중", "적용 PKG", "조합 현황"]
    assert _tabs(chit) == ["시험기", "위치 조건", "지그·치수", "케이스별 하중", "확정 목록"]
    assert bend.load_save_btn.text() == chit.load_save_btn.text() == "하중 저장"
    assert bend.conditions.add_btn.text() == chit.point_new_btn.text() == "조건 추가"
    assert bend.conditions.delete_btn.text() == chit.point_del_btn.text() == "조건 삭제"
    # 확정 목록(CHIT): 같은 열 + "이번 확정으로 연결될 케이스" 체크 목록(공통 위젯)
    lst = chit.confirm_list
    t = lst.table
    assert tuple(t.horizontalHeaderItem(c).text() for c in range(t.columnCount())) == CONFIRM_COLUMNS
    assert isinstance(lst, RecipeConfirmList) and lst.targets_title.text() == TARGETS_TITLE
    assert "test_recipes" not in lst.hint.text() and "/" not in lst.hint.text()
    # 설명·지그 안내: 굽힘 = 위치 조건 + 3점 프로필 기본값
    assert "위치 조건" in bend.description.text()
    assert "지지 스팬 10 mm" in bend.method_editor.hint.text()
    # 강조 버튼 = 단계 표시줄의 다음 단계(꺼진 버튼은 강조하지 않는다)
    for p in (bend, chit):
        st = p.steps.states
        want = "미리보기" if st[1] != "done" else "시험 레시피 확정" if st[2] != "done" else None
        btn = {"미리보기": p.generate_btn, "시험 레시피 확정": p.confirm_btn}.get(want)
        assert _primary(p) == ([want] if btn is not None and btn.isEnabled() else [])


def test_new_jig_kind_gets_full_frame_without_touching_model_page(tension, project, make_window):
    app = project.app()
    app.project_service.add_case(CaseSpec("ten_a", "spec_a", TENSION.test_id, TENSION.default_jig, "front",  # type: ignore[arg-type]
                                          None, "fit", TENSION.load_defaults), join_stages=False)
    svc = TensionRecipes(tension)
    app.recipe_links.attach("tension", svc)
    model = make_window(app).pages["model"]
    i = model.tab_index["tension"]
    panel = model.test_panels["tension"]
    assert model.sub_tabs.tabText(i) == "인장" and model.sub_tabs.widget(i) is panel
    # 같은 틀: 단계 표시줄·버튼·배지·3D·검사 표 = 굽힘과 같다
    assert type(panel) is JigTestPanel and _frame_parts(panel) == _frame_parts(model.chit)
    assert _frame_parts(panel)[2:] == _frame_parts(model.bend)[2:]     # 굽힘(방법 화면)과도 단계 이름만 다르다
    assert panel.title_label.text() == "인장"
    # 칸: 위치 조건 없음(placement 아님) → 지그·치수, 케이스별 하중, 확정 목록
    assert _tabs(panel) == ["지그·치수", "케이스별 하중", "확정 목록"]
    assert panel.diagram is None and panel.diagram_box is None    # 굽힘 지그가 아니면 변수 도식 칸도 없다
    assert [b.title() for b in panel.jig_editor.groups.values()] == ["인장 그립 [mm]"]
    # 설명·지그 안내에 굽힘 문구·값이 없다(위치 조건 없음, 프로필 값을 모르면 일반 문구)
    assert "위치 조건" not in panel.description.text() and panel.description.text().startswith("지그·하중")
    assert panel.jig_editor.hint.text() == JIG_ZERO_HINT and "스팬" not in panel.jig_editor.hint.text()
    assert _loads(panel) == ["ten_a"] and "ten_a" not in _loads(model.bend)
    # 확정 흐름(공통 확정 패널 + 어댑터): 초안 → 확정됨 · hash, 케이스 연결, 데이터 탭에 알림
    assert panel.recipe_combo.itemText(0) == "tension_std  (미확정)"
    assert panel.state_badge.state == "draft" and _primary(panel) == ["미리보기"]
    panel.cases.item(0).setCheckState(Qt.Checked)
    seen: list[tuple[str, str]] = []
    model.recipe_confirmed.connect(lambda rid, h: seen.append((rid, h)))
    panel.recipe.set_ready(True)
    assert panel.confirm_btn.isEnabled()
    assert panel.recipe.confirm()
    assert tension.links["ten_a"] == ("tension_std", HASH) and seen == [("tension_std", HASH)]
    assert panel.state_badge.text() == f"확정됨 · {HASH[:12]}"
    assert panel.steps.states[2] == "done" and _tabs(panel)[-1] == "확정 목록"
    assert panel.tabs.tabText(panel.tab_index("confirmed")) == "확정 목록 (1)"
