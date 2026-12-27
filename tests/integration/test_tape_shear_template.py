"""테이프 고속 전단 템플릿 `tape_fast_shear`(계약 stage30-tape-shear §8): 만들자마자 실행할 수 있는가, 한 속도 카드와 속도 항까지가 예시
값을 되찾는가, 라이브러리와 에이전트 도구만으로 끝까지 가는가. 치수·재료 값은 일반 예시값, 솔버는 Mock이다."""
from __future__ import annotations

import json
import math
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import yaml

from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.dupont_fit import dupont_fit_for
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.recipe_library import LoadPick
from ap_pkg_matfit.application.speed_plan import RATES, choice_note, choose_speed, current_choice, speed_choices
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain.dupont_shear_case import SHEAR_READING
from ap_pkg_matfit.domain.test_kinds import TAPE_SHEAR
from tests.fixtures.agent_project import agent_world
from tests.fixtures.make_project import FakeClock, Sleeper, submit_and_run

RECIPE = "recipes/tape_fast_shear.yaml"
TEST = TAPE_SHEAR.test_id
TRUTH = pt.SHEAR_EXAMPLE_VALUES
STATIC_KEYS = S0, G2C = "tape.coh_s0", "tape.coh_g2c"
RATE_KEYS = S1, G2C_INF = "tape.coh_s1", "tape.coh_g2c_inf"
WHY = "속도에 따른 전단 강도는 고속 전단 곡선끼리 견주어서는 찾기 어렵습니다. 필요하면 ENF 정적 시험을 더하세요"


def _open(root: Path) -> App:
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> Path:  # noqa: ANN001
    base = tmp_path_factory.mktemp("tape_shear_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        app = _open(base / "p")
        pt.create_project(app.project_service, "tape_fast_shear", "demo", "Demo", "local_dyna", links=app.recipe_links)
    return base / "p"


@pytest.fixture()
def root(made, tmp_path) -> Path:  # noqa: ANN001
    return Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime")))


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _run(app: App) -> tuple[dict[str, float], dict[str, float]]:
    """실행하고 (재료 표, 찾은 값). 합격해야 한다."""
    rid = submit_and_run(app, RECIPE)
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    run = app.project_root / "runs" / rid
    plan, found = _read(run / "snapshot" / "plan.json")["plan"], {}
    for st in plan["stages"]:
        if st["kind"] == "fit":
            found.update(_read(run / st["result_dir"] / "stage_result.json")["best_parameters"]["values"])
    return dict(plan["baseline"]["values"]), found


def _strength(rate: float) -> float:
    """예시 곡선을 만든 법칙의 전단 강도."""
    return TRUTH["coh_s0"] + TRUTH["coh_s1"] * math.log(rate / TRUTH["coh_edot_s"])


def _to_rates(app: App) -> list[PB.StageRow]:
    """4번 탭의 속도 고르기를 "속도 항까지"로 바꾼다."""
    path, m = app.project_root / RECIPE, app.project_service.load()

    def new_row(test: str, cases: tuple[str, ...], role: str) -> PB.StageRow:
        objective, gate = PB.stage_defaults(test)
        return PB.StageRow("slow_fit", test, cases, STATIC_KEYS if role == "static" else RATE_KEYS, 20, PB.ADAPTIVE_OPTIMIZER, objective,
                           gate_profile=gate)
    model = PB.StageModel.from_recipe(yaml.safe_load(path.read_text(encoding="utf-8")))
    rates = next(c for c in speed_choices(m, TEST) if c.key == RATES)
    model.rows = list(choose_speed(model.rows, rates, m, TEST, new_row)[0])
    path.write_text(PB.recipe_yaml(model.to_recipe()), encoding="utf-8")
    return model.rows


# ---------------------------------------------------------------- 만든 상태와 실행

def test_everything_is_in_place(root):
    app = _open(root)
    m = app.project_service.load()
    assert [(p.package_id, p.frame.panel_shift_b_mm) for p in m.packages] == [("shear_demo", 5.0)]
    assert {c.case_id: (c.test_recipe_id, c.role) for c in m.cases} == {
        c: ("shear_std--shear_demo", "validation" if c == "shear_1" else "fit") for c in ("shear_1", "shear_2", "shear_3")}
    assert [s.state for s in app.recipe_links.combo_table("tape_shear")] == ["확정"]
    assert app.project_service.project_tests() == ("tape_shear",)                    # 다른 시험의 탭은 [+ 시험 추가]로만 켠다
    assert app.project_service.refresh_auto_end_times([c.case_id for c in m.cases]) == ()
    plan, _profile, warnings = app.run_service.compile_plan(RECIPE)
    assert [(w.severity, w.path) for w in warnings] == [("warning", "cases.shear_1.load.mass")]    # 1 m/s는 떨어지지 않는다
    assert [c.case_id for c in plan.stages[0].cases] == ["shear_2"]


def test_one_speed_card_finds_the_example_values(root):
    app = _open(root)
    _base, found = _run(app)
    rate = dupont_fit_for(app, TEST).judge(["shear_2"], rated=False)[0].rate
    assert found[S0] == pytest.approx(_strength(rate), rel=0.05) and found[G2C] == pytest.approx(TRUTH["coh_g2c_inf"], rel=0.03)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_start_values_do_not_depend_on_the_random_seed(root, seed):
    """시작값이 [초기값 추정]의 값과 비슷해 어느 난수에서나 강도와 확인 케이스가 맞고, 어림값과 다르다는 알림이 없다(계약 §8)."""
    app, path = _open(root), root / RECIPE
    text = path.read_text(encoding="utf-8")
    recipe = yaml.safe_load(text) | {"seed": seed}
    path.write_text(yaml.safe_dump(recipe, allow_unicode=True, sort_keys=False), encoding="utf-8")
    fit = dupont_fit_for(app, TEST)
    guess = {v.key: v.value for v in fit.estimate_speed(fit.fit_cases(["shear_2"])).values}
    values = app.project_service.load().baseline.as_dict()
    assert {k: values[k] for k in STATIC_KEYS} == pytest.approx(guess, rel=0.05)
    rid = submit_and_run(app, RECIPE)
    run = app.project_root / "runs" / rid
    found = dict(_read(run / "results/stage1/stage_result.json")["best_parameters"]["values"])
    assert found[S0] == pytest.approx(_strength(fit.judge(["shear_2"], rated=False)[0].rate), rel=0.05)
    assert _read(run / "results/stage1/estimate_check.json")["notes"] == []
    # 맞추지 않은 확인 케이스(1 m/s)의 거른 최대 충격력
    m = app.project_service.load()
    app.project_service.save(replace(m, cases=tuple(replace(c, role="fit") if c.case_id == "shear_1" else c for c in m.cases)))
    (check,) = fit.fit_cases(["shear_1"])
    t, force = (np.frombuffer(b) for b in check.curve)
    curve = SHEAR_READING.simulate(check.impact, replace(check.law, strength=found[S0], energy=found[G2C]), rated=False)
    want, got = (float(SHEAR_READING.seen(t, y).max()) for y in (force, np.interp(t, curve.time, curve.force)))
    assert got == pytest.approx(want, rel=0.10)


def test_the_rates_leave_the_strength_rate_to_enf(root):
    """느린 전단 곡선을 바탕으로 하면 속도에 따른 강도는 변수로 넣지 않고 까닭을 알린다. 나머지는 합격한다."""
    app = _open(root)
    slow, fast = _to_rates(app)
    assert (slow.cases, slow.material_keys) == (("shear_2",), STATIC_KEYS)
    assert (fast.cases, fast.material_keys) == (("shear_3",), (G2C_INF,)) and fast.lock_from
    m = app.project_service.load()
    assert choice_note(current_choice([slow, fast], m, TEST), TEST, [slow, fast]).endswith(WHY)
    assert not [w for w in app.run_service.compile_plan(RECIPE)[2] if WHY in w.message]
    base, found = _run(app)
    assert base["tape.coh_edot_s"] == base["tape.coh_edot_g2"] > 1000.0
    assert found[S0] == pytest.approx(_strength(base["tape.coh_edot_s"]), rel=0.05)
    assert found[G2C_INF] == pytest.approx(TRUTH["coh_g2c_inf"], rel=0.05)


def test_choosing_the_strength_rate_by_hand_tells_why(root):
    app, path = _open(root), root / RECIPE
    _to_rates(app)
    text = path.read_text(encoding="utf-8")
    assert text.count(G2C_INF) == 1
    path.write_text(text.replace(G2C_INF, S1), encoding="utf-8")
    app.project_service.update_baseline({S1: 0.5})
    (told,) = [w.message for w in app.run_service.compile_plan(RECIPE)[2] if WHY in w.message]
    assert "[초기값 추정]" not in told


# ---------------------------------------------------------------- 라이브러리

def test_the_recipe_goes_to_another_project_through_the_library(root, tmp_path):
    """고쳐서 등록 → 다른 프로젝트에서 불러와 확정. 확정 지문이 같고, 시편 치수와 대상은 본문에 실리지 않는다."""
    kind, frame, mine = "tape_shear", "shear_demo", _open(root)
    svc, lib = mine.recipe_links.service(kind), mine.recipe_library
    assert [r.entry.recipe_id for r in lib.recipes(kind)] == ["tape_shear_std"] and lib.uses_rigs(kind) and lib.packages(kind) == (frame,)
    method = svc.method("shear_std")
    mine.recipe_links.save_method(kind, replace(method, spec=replace(method.spec, contacts=replace(method.spec.contacts, friction=0.15))))
    (own,) = mine.recipe_links.confirm_combos(kind, "shear_std", (frame,))
    assert own.error is None
    plan = lib.plan_register(kind, "shear_std", "shear_mine", True)
    assert plan.error == "" and lib.register(kind, "shear_std", "shear_mine", True, plan.base_rev, "예시").rev == 1

    other = _open(tmp_path / "other")
    pt.create_project(other.project_service, "bending_3point", "other", "Other", links=other.recipe_links)
    other.project_service.update_package(mine.project_service.load().package(frame))
    (done,) = other.recipe_library.load(kind, [LoadPick("shear_mine")], (frame,))
    assert done.error == "" and other.recipe_links.service(kind).method("shear_mine").applies_to == (frame,)
    (theirs,) = other.recipe_links.confirm_combos(kind, "shear_mine", (frame,))
    assert theirs.error is None and theirs.snapshot.recipe_hash == own.snapshot.recipe_hash


# ---------------------------------------------------------------- 에이전트 도구만으로 끝까지

def test_agent_goes_from_the_specimen_to_the_run(tmp_path, monkeypatch):
    parent, inputs = tmp_path / "projects", tmp_path / "inputs"
    parent.mkdir(), inputs.mkdir()
    w = agent_world(tmp_path, monkeypatch, project=False,
                    policy={"v": 1, "project_dirs": [str(parent)], "input_dirs": [str(inputs)]})
    made = w.ok("project_create", {"parent_dir": str(parent), "project_id": "shear_demo", "template_id": "tape_fast_shear",
                                   "profile_id": "local_dyna"})
    assert (made["profile_id"], made["recipe_path"], made["cases_n"]) == ("mock_test", RECIPE, 3)
    h, method = made["manifest_hash"], {"kind": "tape_shear", "method_id": "shear_std"}

    def write(name: str, **args) -> dict:  # noqa: ANN003
        nonlocal h
        out = w.ok(name, {**args, "expected_manifest_hash": h})
        h = out["manifest_hash"]
        return out

    # 시편: 창판이 벗어난 거리는 0과 음수도 읽히고, 고치면 다시 확정해야 한다
    assert w.ok("package_get", {"package_id": "shear_demo"})["frame"]["panel_shift_b_mm"] == 5.0
    done = write("package_patch", package_id="shear_demo", frame={"panel_shift_b_mm": 4.5})
    assert done["changed"] == ["frame.panel_shift_b_mm"] and [c["state"] for c in done["stale_combos"]] == ["reconfirm"]

    # 지그: 전단 화면에 없는 칸은 보이지 않고, 고치려 하면 까닭을 알린다
    got = w.ok("method_get", method)
    rows = {v["path"]: v for v in got["values"]}
    assert rows["spec.supports.length_mm"]["label"] == "받침 깊이" and "spec.contacts.board" not in rows
    refused = w.call("method_patch", {**method, "base_hash": got["base_hash"], "expected_manifest_hash": h, "reconfirm": True,
                                      "changes": [{"path": "spec.contacts.board", "value": "tied"}]})
    assert "받침 앞면에 붙입니다" in json.dumps(refused["error"], ensure_ascii=False)
    write("method_patch", **method, base_hash=got["base_hash"], reconfirm=True,
          changes=[{"path": "spec.contacts.friction", "value": "0.15"}])
    conf = write("combo_confirm", **method, package_ids=["shear_demo"])
    assert conf["results"][0]["ok"] and set(conf["results"][0]["linked_case_ids"]) == {"shear_1", "shear_2", "shear_3"}
    assert w.ok("model_preview", {**method, "package_id": "shear_demo"})["models"][0]["nodes_n"] > 0

    # 케이스와 데이터: 2.5 m/s를 더하고, 고친 시편을 계산기로 만든 곡선을 넣는다
    case = write("case_add", kind="tape_shear", condition_id="shear_std", package_id="shear_demo", velocity_mm_s=2500.0, mass_g=200.0)
    assert (case["case_id"], case["test_id"], case["linked"], case["combo_state"]) == ("shear_demo", TEST, True, "confirmed")
    m = w.app.project_service.load()
    spec = m.case(case["case_id"])
    files = []
    for i, c in enumerate(pt._impact_curves(m.package("shear_demo").frame, spec, 6.0e-4, pt._SHEAR_BASELINE | {      # noqa: SLF001
            f"tape.{k}": v for k, v in TRUTH.items()})):
        files.append(inputs / f"r{i + 1}.csv")
        files[-1].write_text("Time (s),Force (N)\n" + "".join(f"{x:.9g},{y:.9g}\n" for x, y in zip(c.x, c.y)), encoding="utf-8")
    write("data_import", case_id=case["case_id"], paths=[str(f) for f in files])

    # 계획과 실행: 한 속도 카드. 시작값은 [초기값 추정]과 같은 계산이다
    advice = w.ok("fit_advise", {"stage_id": "card", "test": TEST, "keys": ", ".join(STATIC_KEYS), "case_ids": case["case_id"]})
    assert {r["key"] for r in advice["start_values"] if r["suggested"]} == set(STATIC_KEYS)
    draft = write("plan_draft", recipe_id="shear", stages=[{"stage_id": "card", "test": TEST, "material_keys": ", ".join(STATIC_KEYS),
                                                           "cases": case["case_id"], "max_evaluations": 60}])
    assert draft["valid"], draft["issues"]
    rid = w.ok("run_submit", {"recipe_path": draft["recipe_path"], "expected_manifest_hash": h})["run_id"]
    assert w.run_once() == rid
    assert w.ok("run_wait", {"run_id": rid, "timeout_s": 0})["status"] == "succeeded"
    best = {p["key"]: p["value"] for p in w.ok("result_stage_digest", {"run_id": rid, "stage_id": "card"})["best"]["params"]}
    assert best[G2C] == pytest.approx(TRUTH["coh_g2c_inf"], rel=0.05)
