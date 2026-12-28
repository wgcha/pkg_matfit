"""[예제 하중 추가]·[예제 데이터 넣기]를 화면 없이(`ExampleLoadService`): 빈 프로젝트에 시험을 추가하고 확정한 뒤 예제를 만들어 해석 계획으로
정답을 되찾는 데까지. 치수·재료 값은 모두 예시 값이고 솔버는 시험용 가상 솔버(Mock)다."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import project_templates as T
from ap_pkg_matfit.application.curve_table import TableMapping
from ap_pkg_matfit.application.dupont_fit import clear_curves
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.example_loads import SCATTER, answer_guide
from ap_pkg_matfit.application.example_mark import CARD_NOTE
from ap_pkg_matfit.application.first_specimens import add_test
from ap_pkg_matfit.application.recipe_links import link_for
from ap_pkg_matfit.bootstrap import AppOverrides, build_app, user_settings_dir
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import package_test_issue
from ap_pkg_matfit.domain.labels import DEMO_TEXT
from ap_pkg_matfit.domain.package_import import PartLink
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from tests.fixtures.approval_helpers import decision
from tests.fixtures.fake_lsdyna_any import register_fake
from tests.fixtures.make_project import FakeClock, Sleeper, submit_and_run
from tests.fixtures.package_models import synthetic_package_bytes

# 시험 탭 → 예제 케이스 {ID: 역할}
CASES = {
    "bending": {"ex_bend": "fit"},
    "impact": {"ex_chit25": "fit", "ex_chit32": "fit"},
    "tape": {"ex_dcb": "fit", "ex_enf": "fit"},
    "tape_impact": {"ex_fast10": "validation", "ex_fast20": "fit", "ex_fast30": "fit"},
    "tape_shear": {"ex_shear10": "validation", "ex_shear20": "fit", "ex_shear30": "fit"},
    "compression": {"ex_comp": "fit", "ex_hit30": "fit", "ex_hit50": "fit"},
}
TABS = tuple(CASES)


def test_every_test_tab_is_covered():
    assert set(TABS) == {k.model_tab for k in TEST_KINDS.all(include_legacy=False)}


def _open(root: Path):  # noqa: ANN202
    clock = FakeClock()
    app = build_app(root, "mock_test", AppOverrides(clock=clock, sleep=Sleeper(), launch_worker=False,
                                                    library_root=root.parent / "library"))
    return SimpleNamespace(root=root, app=app, clock=clock, ps=app.project_service, links=app.recipe_links, ex=app.example_loads)


def _method(e, tab: str) -> tuple[str, str, tuple[str, ...]]:  # noqa: ANN001
    """시험 탭의 처음 시험 레시피를 저장한다 → (연결 종류, 조건 ID, 대상)."""
    kinds = [k for k in TEST_KINDS.all(include_legacy=False) if k.model_tab == tab]
    kind = kinds[0].recipe_link
    targets = tuple(p.package_id for p in e.ps.load().packages if any(package_test_issue(p, k.test_id) is None for k in kinds))
    svc = e.links.service(kind)
    if kind == "bend":
        method = T.bend_method(targets[0])
    elif kind == "rig":
        method = svc.new_method("chit_std", STANDIN_RIG_ID, "compression", "rear", targets)
    elif kind in ("tape", "compression"):
        method = svc.new_method(f"{kind}_std", targets)
    else:
        method = svc.new_method(f"{kind}_std", STANDIN_RIG_ID, targets)
    e.links.save_method(kind, method)
    return kind, f"{method.method_id}:front" if kind == "bend" else method.method_id, targets


def _ready(e, tab: str) -> tuple[str, str, tuple[str, ...]]:  # noqa: ANN001
    """[+ 시험] → 시험 레시피 → 확정."""
    add_test(e.ps, tab)
    kind, condition, targets = _method(e, tab)
    assert [r.error for r in e.links.confirm_combos(kind, condition.partition(":")[0], targets)] == [None] * len(targets)
    return kind, condition, targets


@pytest.fixture(scope="module")
def made(tmp_path_factory):  # noqa: ANN001, ANN201
    """시험 탭 → 예제를 만든 프로젝트 (폴더, 만든 결과). 처음 쓸 때 한 번만 만든다."""
    done: dict[str, tuple[Path, object, tuple]] = {}

    def make(tab: str):  # noqa: ANN202
        if tab not in done:
            root = tmp_path_factory.mktemp(f"ex_{tab}") / "p"
            e = _open(root)
            e.ps.init_project("p", "P")
            args = _ready(e, tab)
            done[tab] = root, e.ex.add(*args), args
        return done[tab]
    return make


@pytest.fixture
def project(made, tmp_path):  # noqa: ANN001, ANN201
    """시험 탭의 예제 프로젝트를 복사해 연다."""
    def open_copy(tab: str) -> SimpleNamespace:
        root, result, args = made(tab)
        e = _open(Path(shutil.copytree(root, tmp_path / "copy" / "p")))
        e.result, e.args = result, args
        return e
    return open_copy


@pytest.fixture
def blank(tmp_path):  # noqa: ANN001, ANN201
    e = _open(tmp_path / "blank" / "p")
    e.ps.init_project("p", "P")
    return e


# ---------------------------------------------------------------- 만든 것

@pytest.mark.parametrize("tab", TABS)
def test_the_button_makes_linked_cases_with_virtual_data(project, tab):
    e = project(tab)
    m = e.ps.load()
    assert {c.case_id: c.role for c in m.cases} == CASES[tab]
    assert set(e.result.added) == set(e.result.filled) == set(CASES[tab]) and not e.result.kept
    assert {k for k, _v in e.result.materials} <= set(m.baseline.as_dict())          # 빈 재료 표에 시작값이 들어갔다
    for c in m.cases:
        kind = TEST_KINDS.require(c.test_id)
        assert link_for(c).linked(c) is not None                                     # 확정본에 연결됐다
        curves = e.ps.dataset_curves(c.case_id)
        assert len(curves) == len(SCATTER) and all(x.synthetic and x.x_kind.value == kind.x_axis for x in curves)
        mean = np.mean([x.y for x in curves], axis=0)
        assert np.abs(mean).max() > 0
        assert e.ps.auto_end_time(c.case_id) is None or dict(c.load)["end_time"] > 0
        info = e.ex.info(c.case_id)
        assert info is not None and info.answer                                      # 곡선마다 찾을 값이 있다


@pytest.mark.parametrize("tab", TABS)
def test_pressing_again_changes_nothing(project, tab):
    e = project(tab)
    before = (e.root / "project.json").read_bytes()
    again = e.ex.add(*e.args)
    assert not again.added and not again.filled and not again.materials and set(again.kept) == set(CASES[tab])
    assert (e.root / "project.json").read_bytes() == before


def test_the_same_material_has_the_same_answer_in_every_test(project):
    """테이프 정적과 고속의 예제는 같은 테이프다: 정적 시험의 정답이 고속의 정답에도 그대로 있다."""
    e = project("tape")
    static = {**e.ex.info("ex_dcb").values, **e.ex.info("ex_enf").values}
    e.ps.update_baseline({"tape.coh_t0": 2.9})                    # 그사이 맞춘 값을 재료 표에 넣어도
    e.ex.add(*_ready(e, "tape_impact"))
    fast = e.ex.info("ex_fast30").values
    assert {k: fast[k] for k in static} == static


def test_deleted_example_comes_back(project):
    e = project("tape_impact")
    e.ps.delete_case("ex_fast20")
    assert e.ex.add(*e.args).added == ("ex_fast20",)


# ---------------------------------------------------------------- 먼저 할 일·건드리지 않는 것

@pytest.mark.parametrize("tab", ("bending", "tape"))
def test_unconfirmed_recipe_says_what_to_press_first(blank, tab):
    add_test(blank.ps, tab)
    args = _method(blank, tab)
    before = (blank.root / "project.json").read_bytes()
    with pytest.raises(MatfitError, match=r"먼저 \[시험 레시피 확정\]을 누르세요") as err:
        blank.ex.add(*args)
    assert err.value.code == ErrorCode.INVALID_STATE
    assert (blank.root / "project.json").read_bytes() == before


def test_specimens_without_a_confirmed_model_are_skipped(blank):
    add_test(blank.ps, "tape")
    kind, condition, targets = _method(blank, "tape")
    blank.links.confirm_combos(kind, condition, ("dcb",))
    got = blank.ex.add(kind, condition, targets)
    assert got.added == ("ex_dcb",) and got.waiting == ("enf",)


def test_values_already_in_the_material_table_stay(blank):
    kind, condition, targets = _ready(blank, "bending")
    blank.ps.update_baseline({"emc.static_e": 1.2e4, "emc.nu": 0.25, "emc.rho": 1.9e-9})
    got = blank.ex.add(kind, condition, targets)
    base = blank.ps.load().baseline.as_dict()
    assert base["emc.static_e"] == 1.2e4 and [k for k, _v in got.materials if k.startswith("emc.")] == ["emc.tens_strain"]
    assert dict(blank.ex.info("ex_bend").answer)["emc.static_e"] == pytest.approx(1.15 * 1.2e4)


# 시편 설계 탭이 시편을 저장할 때 넣는 처음 재료 값(파손 값은 비어 있다)
SCREEN_VALUES = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5, "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4}


def _csv(path: Path, scale: float = 1.0) -> Path:
    x = np.linspace(0.0, 1.0, 101)
    path.write_text("displacement (mm),force (N)\n" + "\n".join(f"{a:.6g},{300 * scale * a:.6g}" for a in x), encoding="utf-8")
    return path


MAPPING = TableMapping("displacement (mm)", "force (N)", "displacement", "mm", "N")


def test_a_real_file_takes_the_place_of_the_example_data(project, tmp_path):
    """실제 시험 곡선과 가상 곡선을 섞지 않는다."""
    e = project("bending")
    e.ps.import_table([_csv(tmp_path / "a.csv")], MAPPING, "ex_bend", append=True)
    (curve,) = e.ps.dataset_curves("ex_bend")
    assert not curve.synthetic and e.ex.info("ex_bend") is None
    e.ps.import_table([_csv(tmp_path / "b.csv", 1.02)], MAPPING, "ex_bend", append=True)      # 실제 데이터에는 덧붙는다
    assert len(e.ps.dataset_curves("ex_bend")) == 2


def test_real_data_is_never_overwritten(project, tmp_path):
    e = project("bending")
    e.ps.import_table([_csv(tmp_path / "a.csv")], MAPPING, "ex_bend")
    before = e.ps.load().case("ex_bend").dataset_id
    with pytest.raises(MatfitError, match="등록한 시험 데이터가 있어"):
        e.ex.fill("ex_bend")
    assert e.ex.add(*e.args).kept == ("ex_bend",)
    assert e.ps.load().case("ex_bend").dataset_id == before


# ---------------------------------------------------------------- 케이스 하나에 넣기

def test_filling_a_case_uses_its_own_load(project):
    e = project("impact")
    kind, condition, (pkg,) = e.args
    e.ps.add_case(e.links.case_for_condition(kind, condition, "mine", e.ps.specimen_for(pkg)))
    e.links.autolink_new_case("mine")
    e.ps.set_case_loads(["mine"], velocity=3200.0)
    assert e.ex.info("mine") is None
    assert e.ex.fill("mine").filled == ("mine",)
    assert dict(e.ps.load().case("mine").load)["velocity"] == 3200.0
    peak = {c: float(np.abs(e.ps.dataset_curves(c)[-1].y).max()) for c in ("mine", "ex_chit32", "ex_chit25")}
    assert peak["mine"] == pytest.approx(peak["ex_chit32"], rel=1e-6)


def test_filling_again_follows_the_changed_load(project):
    e = project("compression")
    slow = float(np.abs(e.ps.dataset_curves("ex_hit30")[-1].y).max())
    e.ps.set_case_loads(["ex_hit30"], velocity=5000.0)
    e.ex.fill("ex_hit30")
    assert float(np.abs(e.ps.dataset_curves("ex_hit30")[-1].y).max()) > 1.02 * slow


def test_filling_an_unlinked_case_says_what_to_press_first(blank):
    add_test(blank.ps, "bending")
    kind, condition, (pkg,) = _method(blank, "bending")
    blank.ps.add_case(blank.links.case_for_condition(kind, condition, "mine", blank.ps.specimen_for(pkg)))
    with pytest.raises(MatfitError, match=r"먼저 2\. 모델에서 \[시험 레시피 확정\]을 누르세요"):
        blank.ex.fill("mine")
    with pytest.raises(MatfitError, match="알 수 없는 케이스"):
        blank.ex.fill("nobody")


def test_soft_adhesive_whose_crack_does_not_grow(blank):
    """연한 점착제의 ENF에는 찾을 값이 없다: 엉뚱하게 큰 변위까지 누르지 않고 그렇다고 알린다."""
    args = _ready(blank, "tape")
    blank.ps.update_baseline({f"tape.{k}": v for k, v in {"rho": 1e-9, "nu": 0.49, "static_e": 0.5, "coh_t0": 0.5, "coh_s0": 0.55,
                                                         "coh_g1c": 1.0, "coh_g2c": 1.0}.items()})
    blank.ex.add(*args)
    assert blank.ps.dataset_curves("ex_enf")[0].x[-1] < 2.0 and not blank.ex.info("ex_enf").answer
    assert {k for k, _v in blank.ex.info("ex_dcb").answer} >= {"tape.coh_g1c"}


def test_imported_package(blank):
    """가져온 상세 모델: 연결한 재료 가운데 부피가 가장 큰 것의 값을 옮긴다."""
    pkg = blank.app.packages.import_package(synthetic_package_bytes("a"), "pkg_imp", name="synthetic_a.k")
    linked = {31: "die", 32: "emc"}
    blank.app.packages.set_links("pkg_imp", [PartLink(p.pid, "link", linked[p.pid]) if p.pid in linked
                                             else PartLink(p.pid, "keep", "") for p in pkg.imported.parts])
    got = blank.ex.add(*_ready(blank, "impact"))
    assert got.added == ("ex_chit25", "ex_chit32")
    assert {k.partition(".")[0] for k, _v in got.materials} == {"die", "emc"}


# ---------------------------------------------------------------- 해석 계획

def _template(tmp_path: Path, template_id: str) -> SimpleNamespace:
    e = _open(tmp_path / "t" / "p")
    T.create_project(e.ps, template_id, "p", "P", "mock_test", links=e.links)
    return e


def _stage_cases(e) -> list[str]:  # noqa: ANN001
    files = sorted((e.root / "recipes").glob("*.yaml"))
    return [c for f in files for s in yaml.safe_load(f.read_text(encoding="utf-8"))["stages"] for c in s["cases"]]


def test_the_first_examples_join_the_waiting_stage(tmp_path):
    """템플릿의 빈 피팅 단계에 들어간다."""
    e = _template(tmp_path, "chit_impact")
    before = _stage_cases(e)
    e.ex.add("rig", T.CHIT_METHOD_ID, (T.CHIT_PACKAGE.package_id,))
    assert set(_stage_cases(e)) - set(before) == {"ex_chit25", "ex_chit32"}


def test_a_stage_that_has_cases_is_left_alone(tmp_path):
    """이미 케이스를 넣어 둔 단계에 예제를 섞지 않는다. 그 케이스에는 [예제 데이터 넣기]로 데이터를 넣는다."""
    e = _template(tmp_path, "bending_3point")
    before = _stage_cases(e)
    pkg = e.ps.load().packages[0].package_id
    (method,) = e.links.service("bend").methods()
    e.links.confirm_combos("bend", method, (pkg,))
    assert e.ex.add("bend", f"{method}:front", (pkg,)).added == ("ex_bend",)
    assert _stage_cases(e) == before and before
    for case_id in before:
        e.ex.fill(case_id)
        assert e.ex.info(case_id) is not None


def _run(e, test_id: str, keys: tuple[str, ...], profile: str = "mock_test", **stage):  # noqa: ANN001, ANN003, ANN202
    """4번 탭의 새 단계와 같은 계획(자동으로 고른 케이스, 적응형 탐색, 권장 평가 수)을 돌린다 → 실행 ID."""
    m, clear = e.ps.load(), clear_curves(e.ps)
    cases = PB.fit_cases(m, test_id, clear=clear)
    recipe, issues = PB.draft_recipe(m, [PB.StageDraft("stage1", test_id, cases, keys, lock_output="found", **stage)], recipe_id="try",
                                     base=None, execution_profile=profile, package_id=PB.plan_target(m, (test_id,), cases),
                                     adaptive=True, created_by="test", clear=clear)
    assert not issues
    if profile != "mock_test":
        recipe["stages"][0]["gate"]["policy"] = "continue_with_warning"      # '기준 미달 시' = '경고만 하고 계속'
    path = e.root / "recipes" / f"{recipe['id']}.yaml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(PB.recipe_yaml(recipe), encoding="utf-8")
    return submit_and_run(e.app, f"recipes/{path.name}")


def _fit(e, test_id: str, keys: tuple[str, ...]):  # noqa: ANN001, ANN202
    """시험용 가상 솔버로 돌린다 → (상태, 찾은 값)."""
    run = _run(e, test_id, keys)
    lock = e.root / "runs" / run / "results" / "stage1" / "locked_material.json"
    assert lock.exists(), e.app.run_service.status(run)
    return e.app.run_service.status(run).status, dict(json.loads(lock.read_text(encoding="utf-8"))["values"]["values"])


@pytest.mark.parametrize("values", [{}, SCREEN_VALUES], ids=["blank", "screen"])
def test_a_plan_finds_the_answer(blank, values):
    args = _ready(blank, "bending")
    blank.ps.update_baseline(values)
    blank.ex.add(*args)
    status, found = _fit(blank, "bending.3point@1", ("emc.static_e",))
    assert status == RunStatus.SUCCEEDED
    assert found["emc.static_e"] == pytest.approx(dict(blank.ex.info("ex_bend").answer)["emc.static_e"], rel=0.06)


def _chit(e, name: str, side: str) -> None:  # noqa: ANN001
    """그 면을 받치는 CHIT 시험 레시피를 확정하고 예제를 만든다."""
    targets = (e.ps.load().packages[0].package_id,)
    svc = e.links.service("rig")
    e.links.save_method("rig", svc.new_method(name, STANDIN_RIG_ID, "compression", side, targets))
    e.links.confirm_combos("rig", name, targets)
    e.ex.add("rig", name, targets)


def test_an_impact_test_alone_is_fitted_with_the_static_modulus(blank):
    """굽힘 없이 충격만 있는 프로젝트: 안내대로 static_e를 찾으면 정답의 dynamic_e에 가깝게 나온다."""
    add_test(blank.ps, "impact")
    blank.ps.update_baseline(SCREEN_VALUES)
    _chit(blank, "front", "front")
    assert "emc.static_e를 찾으세요" in answer_guide(blank.ex.info("ex_chit25"), "impact.chit@1")
    status, found = _fit(blank, "impact.chit@1", ("emc.static_e",))
    assert status == RunStatus.SUCCEEDED
    assert found["emc.static_e"] == pytest.approx(dict(blank.ex.info("ex_chit25").answer)["emc.dynamic_e"], rel=0.12)


@pytest.mark.parametrize(("sides", "answers"), [
    (("front", "rear"), ({"emc.dynamic_e"}, set())), (("rear", "front"), ({"emc.tens_strain"}, {"emc.dynamic_e", "emc.tens_strain"}))])
def test_both_sides_of_an_impact_test_are_the_same_material(blank, sides, answers):
    """탄성계수가 나타나지 않는 조건은 깨지는 값을 정답으로 쓰되, 먼저 만든 조건의 예제와 어긋나는 재료를 만들지 않는다."""
    add_test(blank.ps, "impact")
    for side in sides:
        _chit(blank, side, side)
    first, second = (blank.ex.info(c) for c in ("ex_chit25", "ex_chit25_2"))
    assert tuple({k for k, _v in i.answer} for i in (first, second)) == answers
    assert all(second.values[k] == v for k, v in first.values.items())


USUAL_KEYS = [
    ("tape", "tape.static@1", ("tape.coh_t0", "tape.coh_g1c", "tape.coh_s0", "tape.coh_g2c")),
    ("tape_impact", "tape.impact@1", ("tape.coh_t0", "tape.coh_g1c")),
    ("tape_shear", "tape.shear@1", ("tape.coh_s0", "tape.coh_g2c")),
    ("compression", "compression.static@1", ("metal.sigma_y", "metal.etan")),
    ("compression", "compression.impact@1", ("metal.sigma_y", "metal.etan")),
]


@pytest.mark.parametrize(("tab", "test_id", "keys"), USUAL_KEYS)
def test_the_plan_of_every_test_passes_with_its_usual_keys(project, tab, test_id, keys):
    """4번 탭이 기본으로 고르는 케이스와 변수로 합격한다."""
    status, _found = _fit(project(tab), test_id, keys)
    assert status == RunStatus.SUCCEEDED


# ---------------------------------------------------------------- 실제 솔버로(가짜 LS-DYNA 명령)

@pytest.fixture
def dyna(tmp_path, monkeypatch) -> str:  # noqa: ANN001
    """이 PC에 등록한 실제 솔버 실행 설정. 명령은 덱을 읽고 결과 파일을 쓰는 가짜 LS-DYNA다."""
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(register_fake(tmp_path)))
    return "local_dyna"


@pytest.mark.parametrize(("tab", "test_id", "keys"), [("bending", "bending.3point@1", ("emc.static_e",)),
                                                      ("impact", "impact.chit@1", ("emc.static_e",)), *USUAL_KEYS])
def test_every_example_is_solved_by_a_real_solver(project, dyna, tab, test_id, keys):
    """등록한 실제 솔버 설정으로 덱을 쓰고 풀어 시험 곡선과 견준다(가상 데이터라는 까닭으로 멈추지 않는다)."""
    e = project(tab)
    run = _run(e, test_id, keys, dyna, max_evaluations=len(keys) + 1)
    states = [j.state for j in e.app.worker.store.load(run).jobs]
    assert states and set(states) == {"finished"}, states
    html = (e.root / "runs" / run / "publish" / "report.html").read_text(encoding="utf-8")
    assert DEMO_TEXT in html


def test_a_result_of_the_example_is_marked_up_to_the_card_library(project, dyna):
    """승인·내보내기·라이브러리 등록까지 막히지 않고, 결과가 남는 곳마다 예제 표시가 있다."""
    e = project("bending")
    run = _run(e, "bending.3point@1", ("emc.static_e",), dyna, max_evaluations=2)
    assert e.app.run_service.status(run).status == RunStatus.COMPLETED_WITH_WARNINGS
    svc = e.app.approval_service
    svc.record(run, decision(e.app, run, "approved", e.clock))
    e.app.publish_service.publish(run)
    pub = e.root / "runs" / run / "publish"
    assert f"$ {CARD_NOTE}" in (pub / "material.k").read_text(encoding="ascii").splitlines()[:4]
    assert DEMO_TEXT in json.loads((pub / "approved_material.json").read_text(encoding="utf-8"))["warnings"]
    card = svc.approved_card(run)
    entries = e.app.material_cards.register_approved(card.data, run, dict(card.fit_values), dict(card.notes), example=card.example)
    assert {x.name.split("_fit_")[0] for x in entries} == {"die_예제", "emc_예제"}
    assert all(DEMO_TEXT in x.notes for x in entries)


def test_values_found_from_virtual_data_stay_out_of_the_fit_history(project):
    """가상 데이터로 맞춘 값이 다른 과제의 시작값 제안에 섞이지 않는다."""
    e = project("bending")
    e.ps.set_material_families({"emc": "polymer.emc"})
    run = _run(e, "bending.3point@1", ("emc.static_e",))
    svc = e.app.approval_service
    assert svc.record(run, decision(e.app, run, "approved", e.clock)).verdict == "approved"
    assert not (user_settings_dir() / "knowledge" / "history.jsonl").exists()
