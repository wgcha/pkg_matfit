"""시험 레시피 연결(RecipeLink) 공통화: 시험 전용 가짜 연결 어댑터와 가짜 시험 하나만 등록하면 3번 레시피 상태 열,
4번 고르기 창의 ⚠ 재확정 경고, 컴파일러의 연결 검사, 프로젝트 서비스의 연결이 그 화면·서비스 파일을 고치지 않고
따라온다. 어댑터는 케이스 저장 칸 대신 메모리 표에 연결을 둔다(저장 스키마 없이 어댑터만으로 붙는지 본다)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, RecipeLink, link_for
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind, end_time_by_displacement
from ap_pkg_matfit.ui.pages.stage_page import C_TEST

PROBE = TestKind(
    test_id="probe.link@1", label="탐침 시험", model_tab="probe", model_tab_label="탐침",
    jig_kind="probe_jig", default_jig="jig.probe@1", x_axis="displacement", rate="static",
    load_defaults=(("end_time", 0.01), ("velocity", 10.0)), end_time=end_time_by_displacement,
    curve_label="탐침 F–δ", fit_keys=(("static_e",), ()), objective="bending_stiffness_v1",
    gate_profile="bending_qualification_v1", role_metric="max_load", recipe_link="probe",
)
HASH = "c" * 64


class ProbeLink(RecipeLink):
    kind = "probe"
    label = "탐침 레시피"
    case_label = "탐침 케이스"

    def __init__(self) -> None:
        self.links: dict[str, tuple[str | None, str | None]] = {}
        self.changed: set[str] = set()          # 확정 뒤 조건이 바뀐 케이스(시험이 정한다)

    def fields(self, case):  # noqa: ANN001, ANN201
        return self.links.get(case.case_id, (None, None))

    def with_link(self, case, recipe_id, recipe_hash):  # noqa: ANN001, ANN201
        self.links[case.case_id] = (recipe_id, recipe_hash)
        return case

    def latest_hash(self, files, recipe_id):  # noqa: ANN001, ANN201
        return HASH if recipe_id == "probe_std" else None

    def load(self, files, recipe_id, recipe_hash):  # noqa: ANN001, ANN201
        return SimpleNamespace(recipe_id=recipe_id, recipe_hash=recipe_hash)

    def stale(self, env):  # noqa: ANN001, ANN201
        return {c.case_id: "탐침 조건이 확정 때와 다르다" for c in env.project.cases
                if self.handles(c) and self.linked(c) and c.case_id in self.changed}

    def check_compile(self, scope, case, path):  # noqa: ANN001, ANN201
        pair = self.linked(case)
        if pair is None:
            scope.warn("probe.unlinked", f"케이스 {case.case_id}: 탐침 레시피 미연결")
        elif case.case_id in self.changed:
            scope.bad(f"cases.{case.case_id}.probe_recipe", f"케이스 {case.case_id}: 탐침 레시피 {pair[0]} 다시 확정 필요")
        return None


class ProbeTest:
    """가짜 시험 플러그인(검증만): 컴파일러 시험 목록·솔버 지원 검사를 지나게 한다."""
    test_ref = PROBE.test_id
    kind = PROBE

    def validate(self, case):  # noqa: ANN001, ANN201
        return ()


@pytest.fixture
def probe():
    link = ProbeLink()
    TEST_KINDS.register(PROBE)
    RECIPE_LINKS.register(link)
    try:
        yield link
    finally:
        RECIPE_LINKS.unregister(link.kind)
        TEST_KINDS.unregister(PROBE.test_id)


def _probe_app(project):  # noqa: ANN001, ANN202
    app = project.app()
    app.registry.register("test", PROBE.test_id, ProbeTest())
    app.project_service.add_case(CaseSpec("probe_a", "spec_a", PROBE.test_id, PROBE.default_jig, "front",  # type: ignore[arg-type]
                                          None, "fit", PROBE.load_defaults), join_stages=False)
    return app


def _status_cell(win, case_id: str) -> str:  # noqa: ANN001
    page = win.pages["data"]
    page.refresh_cases()
    t = page.case_table
    row = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == case_id)
    return t.item(row, 5).text()


def test_builtin_links_follow_test_kinds():
    assert RECIPE_LINKS.kinds() == ("bend", "rig", "tape", "tape_impact", "tape_shear", "compression")
    assert {k.test_id: getattr(link_for(k.test_id), "kind", None) for k in TEST_KINDS.all()} == {
        "bending.3point@1": "bend", "bending.4point@1": "bend", "impact.compact@1": None, "impact.chit@1": "rig",
        "tape.static@1": "tape", "tape.impact@1": "tape_impact", "tape.shear@1": "tape_shear",
        "compression.static@1": "compression", "compression.impact@1": "compression"}       # 압축 둘은 한 연결(C3)
    assert [lk.kind for lk in RECIPE_LINKS.all() if lk.builds_model] == ["rig", "tape", "tape_impact", "tape_shear", "compression"]
    other = type("OtherBend", (ProbeLink,), {"kind": "bend"})
    with pytest.raises(MatfitError) as e:
        RECIPE_LINKS.register(other())
    assert e.value.code == ErrorCode.REGISTRY_CONFLICT


def test_new_link_is_linked_by_project_service(probe, project):
    app = _probe_app(project)
    ps = app.project_service
    ps.link_recipe("probe", ["probe_a"], "probe_std")
    assert probe.links["probe_a"] == ("probe_std", HASH)
    with pytest.raises(MatfitError, match="탐침 케이스가 아니어서 탐침 레시피를 연결할 수 없다"):
        ps.link_recipe("probe", ["bend_a_front"], "probe_std")
    with pytest.raises(MatfitError, match="확정된 탐침 레시피 없음: nope"):
        ps.link_recipe("probe", ["probe_a"], "nope")
    probe.changed.add("probe_a")
    assert app.recipe_links.stale() == {"probe_a": "탐침 조건이 확정 때와 다르다"}


def test_step3_status_and_step4_warning_pick_up_new_link(probe, project, make_window):
    app = _probe_app(project)
    win = make_window(app)
    assert _status_cell(win, "probe_a") == "반영 안 됨"
    app.project_service.link_recipe("probe", ["probe_a"], "probe_std")
    assert _status_cell(win, "probe_a") == "✓ probe_std"
    probe.changed.add("probe_a")
    assert _status_cell(win, "probe_a") == "⚠ 다시 확정 필요 probe_std"
    assert _status_cell(win, "bend_a_front") == "반영 안 됨"          # 기본 연결은 그대로
    # 4번: 탐침 시험 Stage의 케이스 고르기 창에 재확정 경고
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    combo = page.table.cellWidget(0, C_TEST)
    combo.setCurrentIndex(combo.findData(PROBE.test_id))
    dlg = page.picker_dialog(0)
    texts = {dlg.case_list.item(i).data(0x0100): dlg.case_list.item(i).text() for i in range(dlg.case_list.count())}
    dlg.close()
    assert "시험 레시피 ⚠ 다시 확정 필요 probe_std" in texts["probe_a"]


def test_compiler_runs_new_link_check(probe, project):
    app = _probe_app(project)
    req = RunRequest("model_only", project.recipe_path, case_ids=("probe_a",))
    plan = app.run_service._compile(req)[3]                     # noqa: SLF001 - 연결 없음: 경고만
    assert [st.test_id for st in plan.stages] == [PROBE.test_id]
    assert any(w.path == "probe.unlinked" for w in app.run_service.last_warnings)
    app.project_service.link_recipe("probe", ["probe_a"], "probe_std")
    app.run_service._compile(req)                               # noqa: SLF001 - 연결됨: 통과
    probe.changed.add("probe_a")
    with pytest.raises(MatfitError) as e:
        app.run_service._compile(req)                           # noqa: SLF001
    assert [(i.path, i.message) for i in e.value.issues] == [
        ("cases.probe_a.probe_recipe", "케이스 probe_a: 탐침 레시피 probe_std 다시 확정 필요")]
