"""테이프 고속 시험 레시피(계약 stage28-tape-impact §3): 저장·미리보기·확정·다시 확정 사유, 시험기 설정 갱신, 컴파일 검사, 확정본으로
만든 모델. 치수·재료 값은 일반 예시값이다."""
from __future__ import annotations

import shutil
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application import tape_impact_recipes as tir
from ap_pkg_matfit.application.evaluations import ModelBuilder
from ap_pkg_matfit.application.ports import CardContext
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import frame_package
from ap_pkg_matfit.domain.labels import MESH_CHECK_KO
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from tests.fixtures.chit_project import SUMMARY_RIG
from tests.fixtures.tape_impact import (
    BASELINE, CASES, FRAME_A, FRAME_B, METHOD, RATE_KEYS, STATIC_KEYS, ImpactProject, add_measured_dataset, make_impact_project,
    measured, stage_text, tape_impact_registered, write_impact_recipe,
)

RA, RB = f"{METHOD}--{FRAME_A}", f"{METHOD}--{FRAME_B}"
OK = ("확정", "")
SPEC_CHANGED = f"시험 레시피 {METHOD}의 받침·지그 판·팁·메쉬 값이 확정 때와 다릅니다"


@pytest.fixture(scope="module", autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered():
        yield


@pytest.fixture(scope="module")
def template(registered, tmp_path_factory):  # noqa: ANN001, ANN201
    base = tmp_path_factory.mktemp("impact_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, _app = make_impact_project(base)
    return fx.root


@pytest.fixture()
def env(template, tmp_path):  # noqa: ANN001, ANN201
    root = tmp_path / "impact"
    shutil.copytree(template, root, ignore=shutil.ignore_patterns(".runtime"))
    app = ImpactProject(root).app()
    return SimpleNamespace(root=root, app=app, ps=app.project_service, links=app.recipe_links,
                           svc=app.recipe_links.service(TAPE_IMPACT_LINK.kind))


def rejected(fn, *args, **kw) -> MatfitError:  # noqa: ANN001, ANN002, ANN003
    with pytest.raises(MatfitError) as e:
        fn(*args, **kw)
    return e.value


def confirm(env, *packages: str) -> list:  # noqa: ANN001
    return [r.error for r in env.links.confirm_combos(TAPE_IMPACT_LINK.kind, METHOD, packages or (FRAME_A, FRAME_B))]


def states(env) -> dict[str, tuple[str, str]]:  # noqa: ANN001
    return {s.package_id: (s.state, s.reason) for s in env.links.combo_table(TAPE_IMPACT_LINK.kind)}


def tree(env) -> dict[str, bytes]:  # noqa: ANN001
    base = env.root / tir.RECIPES_DIR
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def linked(env, case_id: str):  # noqa: ANN001, ANN201
    return TAPE_IMPACT_LINK.linked(env.ps.load().case(case_id))


def edit_spec(env, **changes) -> None:  # noqa: ANN001, ANN003
    m = env.svc.method(METHOD)
    env.svc.save_method(replace(m, spec=replace(m.spec, **changes)))


def edit_plate(env, **changes) -> None:  # noqa: ANN001, ANN003
    edit_spec(env, jig_plate=replace(env.svc.method(METHOD).spec.jig_plate, **changes))


def edit_frame(env, package_id: str, **changes) -> None:  # noqa: ANN001, ANN003
    env.ps.update_package(frame_package(package_id, replace(env.ps.load().package(package_id).frame, **changes)))


def edit_load(env, case_id: str, **load: float) -> None:  # noqa: ANN001
    c = env.ps.load().case(case_id)
    env.ps.update_case(replace(c, load=tuple(sorted({**dict(c.load), **load}.items()))))


def edit_baseline(env, **values: float | None) -> None:  # noqa: ANN001
    now = {**BASELINE, **{k.replace("__", "."): v for k, v in values.items()}}
    env.ps.save(replace(env.ps.load(), baseline=ParameterSet.of({k: v for k, v in now.items() if v is not None})))


def compiled(env, *stages: str, profile: str | None = None):  # noqa: ANN001, ANN201
    """(계획, 경고 (경로, 글)). 단계를 주지 않으면 확정값 없는 단계 하나. 속도 값 알림(경로 "baseline")은 test_tape_one_speed가 본다."""
    path = write_impact_recipe(env.root, stages or [stage_text("low", tuple(CASES), STATIC_KEYS)])
    plan, _profile, warnings = env.app.run_service.compile_plan(path, profile)
    return plan, [(i.path, i.message) for i in warnings if i.path != "baseline"]


# ---------------------------------------------------------------- 저장과 확정

def test_the_files_have_the_same_layout_as_the_impact_recipes(env):
    files = {f"{rid}/{linked(env, cid)[1][:12]}/{name}" for rid, cid in ((RA, "imp_a"), (RB, "imp_b"))
             for name in ("rig_fixed.k", "rig_fixed.json", "model.k", "mesh_summary.json", "recipe.json")}
    assert set(tree(env)) == {"index.json", f"{METHOD}/method.json", f"{RA}/confirmed.json", f"{RB}/confirmed.json"} | files
    assert not (env.root / "test_recipes").exists()
    assert states(env) == {FRAME_A: OK, FRAME_B: OK} and env.links.stale() == {}
    before = tree(env)
    assert confirm(env) == [None, None] and tree(env) == before                     # 같은 값으로 다시 확정해도 그대로다
    env.svc.save_method(replace(env.svc.method(METHOD), note="메모"))
    assert states(env) == {FRAME_A: OK, FRAME_B: OK}


def test_the_preview_is_what_gets_confirmed(env):
    before = tree(env)
    p, r = env.svc.generate_combo(METHOD, FRAME_B), env.svc.confirmed(RB)
    assert p.ok and tree(env) == before and p.warnings == ()
    assert (p.mesh.fingerprint(), p.checks, p.ids, p.rig_parts) == (r.mesh_fingerprint, r.mesh_checks, r.ids, r.rig_parts)
    assert p.assembly.spec == r.spec and p.package == r.package and p.rig_scene is not None
    assert min(getattr(r.ids, k) for k in r.ids.__slots__) > 0


def test_bad_values_are_not_saved_and_equal_values_are_stored_alike(env):
    before, m = tree(env), env.svc.method(METHOD)
    bad = replace(m, spec=replace(m.spec, jig_plate=replace(m.spec.jig_plate, thickness_mm=-1.0)), ids=IdPlan(node=-1))
    assert [i.path for i in rejected(env.svc.save_method, bad).issues] == ["spec.jig_plate.thickness_mm", "ids.node"]
    assert rejected(env.svc.save_method, replace(m, applies_to=("pkg_x",))).message == "알 수 없는 시편: 'pkg_x'"
    assert "이미 있는 시험 레시피 ID" in rejected(env.svc.new_method, METHOD, STANDIN_RIG_ID).message
    edit_plate(env, size_a_mm=60, opening=Opening("circle", 25, 30.0))        # 정수로 넣은 값, 원형 구멍이 쓰지 않는 세로 치수
    assert tree(env) == before


def test_supports_must_stand_on_the_stage(env):
    """대역 시험기의 스테이지는 메쉬가 있다: 받침이 벗어나면 저장부터 막고, 일부만 걸치면 알리기만 한다."""
    m = env.svc.method(METHOD)

    def placed(offset: float):  # noqa: ANN202
        return replace(m, spec=replace(m.spec, supports=replace(m.spec.supports, offset_a_mm=offset)))

    (issue,) = rejected(env.svc.save_method, placed(99.0)).issues
    assert issue.path == "spec.supports.offset_a_mm" and "스테이지 윗면" in issue.message
    env.svc.save_method(placed(12.0))
    (warning,) = env.svc.method_issues(METHOD)
    assert (warning.path, warning.severity) == ("spec.supports.offset_a_mm", "warning") and "%만 걸칩니다" in warning.message
    assert env.svc.generate_combo(METHOD, FRAME_A).warnings == (warning,)
    assert confirm(env) == [None, None]
    assert [p for p, _m in compiled(env, stage_text("low", ["imp_a"], STATIC_KEYS))[1]] == [
        "cases.imp_a.test_recipe.spec.supports.offset_a_mm"]


def test_a_failed_mesh_check_is_named_in_plain_words(env, monkeypatch):
    p = env.svc.generate_combo(METHOD, FRAME_A)
    assert {c.name for c in p.checks} <= set(MESH_CHECK_KO)
    build = tir.mesh_dupont

    def crossed(*args):  # noqa: ANN002, ANN202
        mesh, ids = build(*args)
        return replace(mesh, checks=tuple(replace(c, passed=c.name != "rig_clearance") for c in mesh.checks)), ids

    monkeypatch.setattr(tir, "mesh_dupont", crossed)
    e = rejected(env.svc.confirm_combo, METHOD, FRAME_A)
    assert (e.code, e.message) == (ErrorCode.MESH_INVALID, "메쉬 검사 실패: 시험기와 겹침")
    assert [i.path for i in e.issues] == ["rig_clearance"]


def test_a_package_is_not_a_target(env):
    env.svc.set_applies_to(METHOD, (FRAME_A, FRAME_B, "pkg_a"))
    (issue,) = env.svc.method_issues(METHOD)
    assert issue.path == "applies_to.pkg_a" and "듀폰 프레임 시편을 고르세요" in issue.message
    done = confirm(env, "pkg_a", FRAME_A)
    assert done[0].message == issue.message and done[1] is None


def test_sizes_are_checked_against_each_target(env):
    """시편과 맞지 않는 시험 조건은 저장은 되고, 그 시편의 확정만 막는다."""
    edit_frame(env, FRAME_B, tape_a_mm=20.0, tape_b_mm=20.0)                  # 지름 25 구멍이 테이프보다 크다
    issues = [i for i in env.svc.method_issues(METHOD) if i.severity == "error"]
    assert issues and all(i.path.startswith(f"applies_to.{FRAME_B}.") and i.message.startswith(f"시편 {FRAME_B}: ")
                          for i in issues)
    done = confirm(env)
    assert done[0] is None and done[1].code is ErrorCode.INVALID_INPUT


# ---------------------------------------------------------------- 다시 확정해야 하는 때

def test_the_jig_undoes_every_specimen_and_a_specimen_only_itself(env):
    edit_plate(env, thickness_mm=6.0)
    assert states(env) == dict.fromkeys((FRAME_A, FRAME_B), ("재확정 필요", SPEC_CHANGED))
    assert env.links.stale() == dict.fromkeys(CASES, SPEC_CHANGED)
    edit_plate(env, thickness_mm=5.0)                                         # 되돌리면 예전 확정이 다시 맞는다
    assert states(env) == {FRAME_A: OK, FRAME_B: OK}
    for change in ({"tape_width_mm": 2.5}, {"tape_width_mm": 3.0, "tape_material": "psa"}):
        edit_frame(env, FRAME_B, **change)
        why = f"시편 {FRAME_B}의 치수나 재료 이름이 확정 때와 다릅니다"
        assert states(env) == {FRAME_A: OK, FRAME_B: ("재확정 필요", why)} and env.links.stale() == {"imp_b": why}
    edit_frame(env, FRAME_B, tape_width_mm=2.5, tape_material="tape")
    e = rejected(compiled, env)
    assert [(i.path, i.message) for i in e.issues] == [
        ("cases.imp_b.test_recipe", f"케이스 imp_b: {why} — 테이프 고속 탭에서 [시험 레시피 확정]을 다시 하세요")]
    old = linked(env, "imp_b")
    assert confirm(env, FRAME_B) == [None] and linked(env, "imp_b") != old and env.links.stale() == {}
    compiled(env)


def test_material_values_and_loads_do_not_matter(env):
    edit_baseline(env, tape__coh_g1c=0.2, panel__static_e=2.0e5)
    edit_load(env, "imp_a", velocity=1800.0)
    assert states(env) == {FRAME_A: OK, FRAME_B: OK} and env.links.stale() == {}


def test_a_changed_rig_is_picked_up_when_confirming(env):
    """시험기 설정을 고치면 다시 확정해야 하고, 확정하면 방법의 시험기 설정 사본도 지금 설정으로 바뀐다."""
    rec = env.app.rigs.get(STANDIN_RIG_ID)
    x, y, z = rec.config.interface.mount_center
    env.app.rigs.set_interface(STANDIN_RIG_ID, replace(rec.config.interface, mount_center=(x, y + 1.0, z)))
    now = env.app.rigs.get(STANDIN_RIG_ID).config
    assert env.svc.method(METHOD).rig != now
    assert {s for s, _why in states(env).values()} == {"재확정 필요"} and set(env.links.stale()) == set(CASES)
    assert [(i.path, i.severity) for i in env.svc.method_issues(METHOD)] == [("rig", "warning")]
    assert confirm(env) == [None, None]
    assert env.svc.method(METHOD).rig == now == env.svc.confirmed(RA).rig
    assert states(env) == {FRAME_A: OK, FRAME_B: OK} and env.links.stale() == {} and env.svc.method_issues(METHOD) == ()


def test_a_new_mesher_needs_a_new_confirmation(env, monkeypatch):
    pair, build = linked(env, "imp_a"), tir.mesh_dupont

    def moved(*args):  # noqa: ANN002, ANN202
        mesh, ids = build(*args)
        nodes = mesh.nodes.copy()
        nodes[0, 0] -= 1e-3
        return replace(mesh, nodes=nodes), ids

    monkeypatch.setattr(tir, "mesh_dupont", moved)
    tir._mesh_fingerprint.cache_clear()  # noqa: SLF001 - 새 프로그램을 연 것과 같게
    try:
        assert states(env)[FRAME_A] == ("재확정 필요", "이 프로그램이 만드는 메쉬가 확정 때와 다릅니다")
        assert rejected(builder(env).build, env.ps.load().case("imp_a")).code is ErrorCode.HASH_MISMATCH
        assert confirm(env) == [None, None] and linked(env, "imp_a") == pair and env.links.stale() == {}
        builder(env).build(env.ps.load().case("imp_a"))
    finally:
        tir._mesh_fingerprint.cache_clear()  # noqa: SLF001


@pytest.mark.parametrize("name", ["recipe.json", "model.k", "rig_fixed.k"])
def test_a_tampered_file_is_refused_and_can_be_confirmed_again(env, name):
    rid, h = linked(env, "imp_a")
    path = env.root / tir.RECIPES_DIR / rid / h[:12] / name
    good = path.read_bytes()
    path.write_bytes(good + b"\n")
    assert rejected(env.svc.confirmed, rid).code is ErrorCode.HASH_MISMATCH
    (issue,) = rejected(compiled, env).issues
    assert issue.path == "cases.imp_a.test_recipe" and "확정한 시험 레시피를 쓸 수 없습니다" in issue.message
    assert confirm(env, FRAME_A) == [None] and path.read_bytes() == good and states(env)[FRAME_A] == OK


# ---------------------------------------------------------------- 케이스와 모델

def test_a_new_case_starts_from_the_kind_and_links_itself(env):
    case = env.links.case_for_condition(TAPE_IMPACT_LINK.kind, METHOD, "imp_n", f"spec_{FRAME_A}")
    assert (case.test_id, case.condition_id, case.load) == (TAPE_IMPACT.test_id, METHOD, TAPE_IMPACT.load_defaults)
    assert dict(case.load) == {"velocity": 2000.0, "mass": 5.0e-5, "end_time": 1.0e-3}
    env.ps.add_case(case, join_stages=False)
    env.links.autolink_new_case("imp_n")
    assert linked(env, "imp_n") == linked(env, "imp_a")
    env.svc.attach_run_usage(lambda rid: ("run-0001",) if rid == RB else ())
    assert "imp_a" in rejected(env.svc.delete_method, METHOD).message
    for cid in (*CASES, "imp_n"):
        env.ps.delete_case(cid)
    assert "run-0001" in rejected(env.svc.delete_method, METHOD).message


def builder(env, plan: str = FRAME_A) -> ModelBuilder:  # noqa: ANN001
    m = env.ps.load()
    snaps = {h: env.svc.confirmed(rid, h) for rid, h in (TAPE_IMPACT_LINK.linked(m.case(c)) for c in CASES)}
    return ModelBuilder(env.app.registry, m.package(plan), FileProfileCatalog(env.root).mesh("aligned_hexa_v1"), snaps)


def test_the_model_comes_from_the_confirmed_specimen(env):
    m, ids = env.ps.load(), set()
    for cid, (pid, _velocity) in CASES.items():
        one, two = (builder(env, plan).build(m.case(cid)) for plan in (FRAME_A, FRAME_B))
        recipe = env.svc.confirmed(f"{METHOD}--{pid}")
        assert one.model_id == two.model_id and one.mesh.fingerprint() == recipe.mesh_fingerprint
        assert one.geometry.package_id == pid and one.geometry.dupont.frame == m.package(pid).frame
        assert one.geometry.initial_gap_mm == recipe.spec.tip.initial_gap_mm
        ids.add(one.model_id)
    assert len(ids) == 2
    fast = replace(m.case("imp_a"), load=(("end_time", 1.0e-4), ("mass", 1.0e-4), ("velocity", 3000.0)))
    assert builder(env).build(fast).model_id in ids                            # 하중은 모델을 바꾸지 않는다


def test_material_ids_start_with_the_specimens_own_materials(env):
    """계획에 다른 재료가 더 있어도 이 시편의 재료 번호는 확정할 때 쓴 `model.k`와 같다."""
    recipe = env.svc.confirmed(RA)
    base = CardContext("lsdyna@1", "mm-t-s", mid_map=(("aaa", 1), ("panel", 2), ("tape", 3)), mid_range=(1, 99))
    out, mid = TAPE_IMPACT_LINK.card_context(base, recipe), recipe.ids.mid
    assert dict(out.mid_map) == {"panel": mid, "tape": mid + 1, "aaa": mid + 2} and out.mid_range == (mid, mid + 99)


def test_the_same_jig_on_another_specimen(env):
    """설계안: 저장한 방법이 그 뒤 바뀌어도 케이스의 확정본과 같은 시험 조건으로 다른 시편을 확정한다."""
    spec = env.svc.confirmed(RA).spec
    edit_plate(env, thickness_mm=6.0)
    case = env.ps.load().case("imp_a")
    new, recipe = TAPE_IMPACT_LINK.for_package(env.svc, case, FRAME_B)
    assert recipe.spec == spec and recipe.package.package_id == FRAME_B
    assert TAPE_IMPACT_LINK.linked(new) == (RB, recipe.recipe_hash)
    assert TAPE_IMPACT_LINK.for_package(env.svc, case, FRAME_A)[0] == case


# ---------------------------------------------------------------- 컴파일

def test_the_plan_carries_the_confirmed_recipes(env):
    plan, warnings = compiled(env)
    assert [p for p, _m in warnings] == ["stages[0].cases"]                         # 2·3 m/s를 속도 항 없이 함께 맞춘다는 알림
    assert {r.recipe_id for r in plan.tape_impact_recipes} == {RA, RB}
    assert plan.rig_recipes == () and plan.tape_recipes == ()


def test_empty_material_values_are_named(env):
    edit_baseline(env, tape__coh_t0=None, panel__rho=None)
    got = {i.path: i.message for i in rejected(compiled, env, stage_text("low", ["imp_a"], ["tape.coh_g1c"])).issues}
    assert got == {"baseline.tape.coh_t0": "테이프 재료의 수직 강도가 비어 있습니다 — 시편 설계 탭에서 넣으세요",
                   "baseline.panel.rho": "창판 재료의 밀도가 비어 있습니다 — 시편 설계 탭에서 넣으세요"}


def test_a_rate_value_needs_its_reference_rate(env):
    """기준값에 속도 계수가 없고 탐색만 하는 때: 저속 곡선에서도 기준 변형률 속도를 얻지 못하면 후보마다 실패하므로 실행 전에 막는다."""
    edit_baseline(env, tape__coh_t1=None, tape__coh_edot_t=None, tape__coh_g1c_inf=None, tape__coh_edot_g1=None)
    curve = measured(FRAME_A, 2000.0)
    add_measured_dataset(env.app, "imp_a", replace(curve, force=curve.force * 0.0))          # 떨어진 때를 알 수 없는 곡선
    stages = [stage_text("low", ["imp_a"], STATIC_KEYS, lock="low"),
              stage_text("high", ["imp_b"], RATE_KEYS, lock_from="low.low")]
    got = [i.message for i in rejected(compiled, env, *stages).issues]
    assert len(got) == 2 and all("기준 변형률 속도 tape.coh_edot_" in m and i in m for m, i in zip(got, RATE_KEYS))


def test_shear_values_cannot_be_searched(env):
    """두께 방향으로만 당기므로 전단 값은 어떤 케이스로도 찾을 수 없다. 정적 단계와 속도 단계 모두 막는다."""
    edit_baseline(env, tape__coh_s1=0.6, tape__coh_edot_s=2.0, tape__coh_g2c_inf=0.8, tape__coh_edot_g2=2.0)
    low = stage_text("low", ["imp_a"], [*STATIC_KEYS, "tape.coh_s0", "tape.coh_g2c"], lock="low")
    high = stage_text("high", ["imp_b"], [*RATE_KEYS, "tape.coh_s1", "tape.coh_g2c_inf"], lock_from="low.low")
    got = [(i.path, i.message) for i in rejected(compiled, env, low, high).issues]
    assert [(p, m.partition(":")[0]) for p, m in got] == [
        ("stages[0].material_keys", "tape.coh_s0"), ("stages[0].material_keys", "tape.coh_g2c"),
        ("stages[1].material_keys", "tape.coh_s1"), ("stages[1].material_keys", "tape.coh_g2c_inf")]
    assert all("전단 값은 찾을 수 없습니다 — 후보에서 빼세요(정적 전단 값은 테이프 정적 시험의 ENF로" in m for _p, m in got)


def test_fracture_energy_may_fall_with_speed(env):
    """고속 파괴에너지가 정적 값의 절반인 재료: 막히지 않고, 탐색 범위가 그 값을 담고, 필요한 에너지도 그 속도의 값으로 본다."""
    edit_baseline(env, tape__coh_g1c=0.3, tape__coh_g1c_inf=0.15)
    stages = [stage_text("low", ["imp_a"], STATIC_KEYS, lock="low"),
              stage_text("high", ["imp_a", "imp_b"], RATE_KEYS, lock_from="low.low")]
    plan, warnings = compiled(env, *stages)
    space = plan.stages[1].search
    at = space.keys.index("tape.coh_g1c_inf")
    assert space.lower[at] <= 0.075 and space.upper[at] >= 0.3
    # 2 m/s·50 g(100 mJ)은 정적 단계의 G1C 0.3에는 모자라고(111.6 mJ) 속도 단계의 G1C_INF 0.15에는 충분하다
    ((path, text),) = [w for w in warnings if w[0] != "stages[1].cases"]       # imp_a는 바탕과 같은 속도라 따로 알린다(단계 28 §9.1)
    assert path == "cases.imp_a.load.mass" and "고속" not in text


def test_the_load_is_checked_with_the_rate_of_the_stage(env):
    """필요한 에너지는 속도 항을 켜는 단계에서만 고속 파괴에너지로 본다."""
    area = env.ps.load().package(FRAME_A).frame.area_mm2
    middle = 1.5 * 0.2 * area                                                  # G1C 0.15로는 충분하고 G1C_INF 0.25로는 모자란 에너지
    edit_load(env, "imp_a", velocity=2000.0, mass=2.0 * middle / 2000.0 ** 2)
    edit_load(env, "imp_b", velocity=1000.0, mass=4.0 * middle / 1000.0 ** 2)  # 바탕은 더 느리고 에너지는 넉넉하다(단계 28 §9.1)
    low = stage_text("low", ["imp_b"], STATIC_KEYS, lock="low")
    assert compiled(env, stage_text("low", ["imp_a"], STATIC_KEYS))[1] == []
    ((path, text),) = compiled(env, low, stage_text("high", ["imp_a"], RATE_KEYS, lock_from="low.low"))[1]
    assert path == "cases.imp_a.load.mass" and text.startswith("케이스 imp_a: 충격 에너지") and "고속 파괴에너지" in text


def test_a_coarse_time_step_and_the_gpu_are_reported(env):
    edit_load(env, "imp_a", dt2ms=-1.0e-6)
    assert [p for p, _m in compiled(env, stage_text("low", ["imp_a"], STATIC_KEYS))[1]] == ["cases.imp_a.load.dt2ms"]
    e = rejected(compiled, env, stage_text("low", ["imp_a"], STATIC_KEYS), profile="local_dyna_gpu")
    assert any(i.path == "execution_profile.solver_mode" and "GPU Dyna가 지원하지 않습니다" in i.message for i in e.issues)


def test_a_rig_without_a_mesh_only_runs_on_the_mock(env):
    env.app.rigs.import_rig(SUMMARY_RIG, "rig_box")
    env.svc.save_method(env.svc.new_method("boxed", "rig_box", (FRAME_A,)))
    assert env.links.confirm_combos(TAPE_IMPACT_LINK.kind, "boxed", (FRAME_A,))[0].error is None
    env.links.assign_case("imp_a", "boxed", FRAME_A)
    stage = stage_text("low", ["imp_a"], STATIC_KEYS)
    ((path, text),) = compiled(env, stage)[1]
    assert path == "cases.imp_a.test_recipe" and "시험기 rig_box에 메쉬가 없어" in text
    e = rejected(compiled, env, stage, profile="local_dyna")
    assert (path, text) in [(i.path, i.message) for i in e.issues]
