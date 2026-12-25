"""시험 종류 설명서(TestKind)와 화면: 리팩터 전과 같은 목록·이름이 보이고, 설명서 하나만 등록한 새 시험이
3번 시험 목록·4번 시험 콤보·[+ 시험] 메뉴·솔버 지원 목록에 그 화면 파일들을 고치지 않고 나타난다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind, end_time_by_displacement
from ap_pkg_matfit.domain.tests import auto_end_time_s
from ap_pkg_matfit.ui.pages.recipe_steps import recipe_status
from ap_pkg_matfit.ui.pages.stage_page import C_TEST

# 리팩터 전 하드코딩 값(스냅샷)
OLD_TESTS = ("bending.3point@1", "bending.4point@1", "impact.compact@1", "impact.chit@1")
NEW_TESTS = ("tape.static@1", "tape.impact@1",                     # 리팩터 뒤에 더한 내장 시험(단계 27c·28·29) — 목록 끝에만 붙는다
             "compression.static@1", "compression.impact@1")
OLD_TEST_SHORT = {"bending.3point@1": "3점 굽힘", "bending.4point@1": "4점 굽힘",
                  "impact.compact@1": "소형 충격", "impact.chit@1": "CHIT 충격"}
OLD_GROUP_TITLES = ["3점 굽힘 지그", "4점 굽힘 지그", "소형 충격 지그·충격체"]

# 시험 전용 가짜 새 시험: 설명서만 있고 플러그인·전용 패널·덱 작성기는 없다
TENSION = TestKind(
    test_id="tension.uniaxial@1", label="단축 인장", model_tab="tension", model_tab_label="인장",
    jig_kind="uniaxial_tension", default_jig="jig.tension.std@1", x_axis="displacement", rate="static",
    load_defaults=(("end_time", 0.01), ("velocity", 10.0)), end_time=end_time_by_displacement,
    curve_label="인장 F–δ", fit_keys=(("static_e",), ()), objective="bending_stiffness_v1",
    gate_profile="bending_qualification_v1", role_metric="max_load",
)


@pytest.fixture
def tension():
    TEST_KINDS.register(TENSION)
    try:
        yield TENSION
    finally:
        TEST_KINDS.unregister(TENSION.test_id)


def _items(cb) -> list[tuple[str, str]]:  # noqa: ANN001
    return [(cb.itemText(i), cb.itemData(i)) for i in range(cb.count())]


def _stage_tests(win) -> list[str]:  # noqa: ANN001
    stage = win.pages["stage"]
    stage.add_stage()
    cb = stage.table.cellWidget(len(stage.model.rows) - 1, C_TEST)
    return [cb.itemData(i) for i in range(cb.count())]


def test_screens_show_same_lists_as_before(make_window):
    win = make_window()
    model = win.pages["model"]
    # 새 케이스 시험 = 탭의 시험(예전 시험 제외): 3점굽힘 탭은 시험 레시피(방법)의 시험 콤보 = 3점·4점(케이스는 조건으로
    # 만든다), 소형충격 = CHIT(콤보 숨김)
    assert [d for _t, d in _items(model.bend.method_editor.test_combo)] == ["bending.3point@1", "bending.4point@1"]
    assert [d for _t, d in _items(model.bend.loads.new_test)] == ["bending.3point@1", "bending.4point@1"]
    assert [d for _t, d in _items(model.chit.loads.new_test)] == ["impact.chit@1"]
    assert _stage_tests(win) == [*OLD_TESTS, *NEW_TESTS]
    model = win.pages["model"]
    assert [model.sub_tabs.tabText(i) for i in range(model.sub_tabs.count())] == ["시편 설계", "3점굽힘", "소형충격",
                                                                                          "테이프 정적", "테이프 고속", "테이프 고속 전단", "압축"]
    assert (model.bend_tab_index, model.impact_tab_index) == (1, 2)
    # 묶음 제목 = 예전 제목 + 단위(칸마다 [mm] 대신 묶음 제목에 한 번, 2단계 공통 칸 모양)
    # (굽힘 = 시험 레시피 편집기, 예전 소형충격 = 케이스 단위 지그 편집기)
    groups = [*model.bend.method_editor.groups.values(), *model.bend.jig_editor.groups.values()]
    assert [b.title() for b in groups] == [t + " [mm]" for t in OLD_GROUP_TITLES]
    # 하중 표: 공용 편집기 = CHIT 외 전부, 소형충격(CHIT) 패널 = CHIT만(예전 "chit" in/not in 필터)
    cases = [CaseSpec(f"c{i}", "s", t, "j", "front", None, "fit", (("velocity", 1.0),))  # type: ignore[arg-type]
             for i, t in enumerate(OLD_TESTS)]
    assert [c.test_id for c in cases if model.bend.loads._keep(c)] == [t for t in OLD_TESTS if "chit" not in t]
    assert [c.test_id for c in cases if model.chit.loads._keep(c)] == ["impact.chit@1"]


def test_recipe_status_same_as_before():
    h = "a" * 64

    def old(case):  # noqa: ANN001 - 리팩터 전 분기
        if case.test_id == "impact.chit@1":
            rid, hh = case.test_recipe_id, case.test_recipe_hash
        elif case.test_id.startswith("bending."):
            rid, hh = case.bend_recipe_id, case.bend_recipe_hash
        else:
            return "-"
        return f"✓ {rid}@{hh[:8]}" if rid and hh else "미연결"

    for t in OLD_TESTS + ("bending.other@1", "impact.other@1", "foo@1"):
        for linked in (False, True):
            kw = dict(test_recipe_id="r", test_recipe_hash=h, bend_recipe_id="b", bend_recipe_hash=h) if linked else {}
            c = CaseSpec("c", "s", t, "j", "front", None, "fit", (), **kw)  # type: ignore[arg-type]
            assert recipe_status(c) == old(c), (t, linked)


def test_new_kind_appears_without_touching_screens(tension, make_window, project):
    app = project.app()
    win = make_window(app)
    # 4번 시험 콤보
    assert _stage_tests(win) == [*OLD_TESTS, *NEW_TESTS, "tension.uniaxial@1"]
    # 2번 모델 하위 탭(input_panel "jig" → 공용 지그 패널, 공통 틀) — 프로젝트에 없으니 숨김, [+ 시험] 메뉴에 나온다
    model = win.pages["model"]
    i = model.test_tabs._index["tension"]
    assert model.sub_tabs.tabText(i) == "인장" and not model.sub_tabs.isTabVisible(i)
    acts = {a.text(): a for a in model.test_tabs.menu.actions()}
    assert "인장" in acts
    acts["인장"].trigger()
    assert model.sub_tabs.isTabVisible(i) and "tension" in app.project_service.load().enabled_tests
    assert "tension.uniaxial@1" not in model.bend.jig_editor.groups  # 3점굽힘 편집기에는 없다(자기 탭이 가진다)
    # 케이스(하중) 추가는 그 시험 탭의 케이스별 하중에서(공용 지그 패널)
    loads = model.test_panels["tension"].jig_editor.loads
    assert [loads.new_test.itemData(i) for i in range(loads.new_test.count())] == ["tension.uniaxial@1"]
    # 솔버 지원 목록·종료 시간 공식
    for ref in ("mock@1", "lsdyna@1"):
        assert "tension.uniaxial@1" in app.registry.get("solver", ref).capabilities().tests
    assert auto_end_time_s("uniaxial_tension", 0.0, 2.0, 10.0, 0.01) == 0.2


def test_new_kind_registration_is_removed_after_test():
    assert "tension.uniaxial@1" not in TEST_KINDS.ids()
