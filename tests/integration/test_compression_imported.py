"""가져온 상세 모델(.k)을 압축 시편으로(단계 29 C4, 계약 stage29-compression §8·§7 끝·§14): PKG 쪽 '상세 모델 가져오기'로 가져온
PKG를 압축 방법의 대상으로 골라 미리보기·확정하고, 준정적·충격 케이스를 Mock 가상 실행까지 한다. 덱(LS-DYNA)에는 장착면이 아래
평판에 닿은 원본 메쉬와 원본 카드(재료 keep·세트·안쪽 접촉 — 번호만 바뀜)가 들어가고, 연결 재료는 프로젝트 재료 카드를 쓴다.
요소 수 어림이 한도를 넘으면 원본 메쉬를 읽기 전에 막는다. 에이전트 도구는 그대로 가져온 PKG를 압축 대상으로 확정한다.

모델은 합성 예시(tests/fixtures/package_models.py "a", 가상 치수), 재료 값은 교과서 예시값(규소·에폭시 몰드)이다."""
from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.agent.registry import dumps
from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.application import package_import as app_import
from ap_pkg_matfit.application.evaluations import ModelBuilder
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.ports import ExecutionProfile, SimulationCase
from ap_pkg_matfit.application.compression_recipes import COMPRESSION_LINK
from ap_pkg_matfit.application.recipe_links import CompileScope, link_for
from ap_pkg_matfit.application.rig_recipes import base_card_context
from ap_pkg_matfit.domain.compression_case import NO_PLASTIC_MSG, is_plastic
from ap_pkg_matfit.domain.compression_mesh import IMPORTED_CHECK_NAMES, SEG_PLATEN_BOTTOM
from ap_pkg_matfit.domain.curves import BandSpec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import IMPORTED_TESTS, package_test_issue
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.package_import import PartLink
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.solvers.lsdyna.provider import LsDynaProvider
from ap_pkg_matfit.infrastructure.solvers.mock import mock_response, payload_curves
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.agent_host import make_host
from tests.fixtures.compression import CompressionProject, compression_registered, make_compression_project
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.package_models import synthetic_package_bytes

STATIC, IMPACT = COMPRESSION_STATIC.test_id, COMPRESSION_IMPACT.test_id
PKG, METHOD, KIND = "pkg_imp", "comp_imp", "compression"
COMBO = f"{METHOD}--{PKG}"
LINKS = {31: "die", 32: "emc"}                      # 나머지 파트는 원본 재료 카드 그대로(keep)
TRUTH = {"emc.sigma_y": 120.0, "emc.etan": 500.0}   # 가상 측정 데이터를 만든 값
BASE = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5, "emc.rho": 2.0e-9, "emc.nu": 0.3,
        "emc.static_e": 2.0e4}
MODES = (("die", "auto"), ("emc", "auto"))          # 항복 응력이 없는 die는 탄성, emc는 소성
CASES = {"imp_s": STATIC, "imp_i": IMPACT}
MASS_T = 2.0e-3                                     # 충격: 위 평판 쪽 질량 2 kg
END_MM = 0.05                                       # 준정적 끝 변위(속도 100 mm/s)


def _recipe(root: Path, name: str, test: str, case: str, objective: str, gate: str, lock: str) -> str:
    rel = f"recipes/{name}.yaml"
    (root / "recipes").mkdir(exist_ok=True)
    (root / rel).write_text(f"""schema_version: 1
id: {name}
revision: 1
seed: 3
execution_profile: mock_test
project_inputs:
  package: {PKG}
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: {name}_fit
    test: {test}
    cases: [{case}]
    material_keys: [emc.sigma_y, emc.etan]
    optimizer: {{id: lhs_search@1, max_evaluations: 4, batch_size: 2}}
    objective: {objective}
    gate: {{policy: stop, profile: {gate}}}
    outputs: {{lock: {lock}}}
    lock_confirmation: auto
publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
""", encoding="utf-8", newline="\n")
    return rel


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


def _open(root: Path) -> SimpleNamespace:
    fx = CompressionProject(root)
    app = fx.app()
    return SimpleNamespace(root=root, fx=fx, app=app, ps=app.project_service, svc=app.recipe_links.service(KIND))


def _built(e: SimpleNamespace, case_id: str):  # noqa: ANN202
    """실행과 같은 길(확정본 + 원본 메쉬 로더)로 만든 (케이스, 확정본, 모델)."""
    m = e.ps.load()
    case, pkg = m.case(case_id), m.package(PKG)
    recipe = link_for(case).load(e.app.project_files, case.test_recipe_id, case.test_recipe_hash)
    builder = ModelBuilder(e.app.registry, pkg, FileProfileCatalog(e.root).mesh("aligned_hexa_v1"),
                           {recipe.recipe_hash: recipe}, package_mesh=app_import.package_mesh_loader(e.app.project_files))
    return case, recipe, builder.build(case)


def _simulation(e: SimpleNamespace, case_id: str, values, solver: str = "mock@1") -> SimulationCase:  # noqa: ANN001
    case, _recipe, built = _built(e, case_id)
    model = e.app.registry.get("material", "plastic_erosion@1")
    rate = "dynamic" if case.test_id == IMPACT else "static"
    state = model.resolve(ParameterSet.of({**BASE, **values}), MODES, rate)
    return SimulationCase(f"truth.{case_id}", case, built.setup, built.geometry, built.mesh, state,
                          base_card_context(solver, e.ps.load().package(PKG)))


def _add_truth_dataset(e: SimpleNamespace, case_id: str) -> None:
    """참값으로 Mock이 푼 곡선을 반복 시험 2개(±1 %, 합성)로 등록한다(준정적 = 하중–변위, 충격 = 하중–시간)."""
    sc = _simulation(e, case_id, TRUTH)
    curves = payload_curves(mock_response(sc), synthetic=True)
    main = curves["force_time" if sc.case.test_id == IMPACT else "force_displacement"]
    reps = [dataclasses.replace(main, y=np.asarray(main.y) * s, label=f"r{k + 1:02d}") for k, s in enumerate((0.99, 1.01))]
    e.ps._register_dataset(case_id, reps, BandSpec())  # noqa: SLF001 - 시험 보조
    e.ps.apply_auto_end_time(case_id)


def _make_template(base: Path, links: dict[int, str]) -> Path:
    """가져온 PKG `pkg_imp`(합성 모델 a, `links` 연결), 방법 `comp_imp`(대상 pkg_imp, 확정), 준정적 케이스 `imp_s`·충격 케이스
    `imp_i`(질량 2 kg)에 참값 Mock 곡선을 붙인 프로젝트. 처음 값은 참값의 1.1배, 탐색 범위는 0.8 ~ 1.2배."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, app = make_compression_project(base, confirm=False, datasets=False, specimens=())
        pkg = app.packages.import_package(synthetic_package_bytes("a"), PKG, name="synthetic_a.k")
        app.packages.set_links(PKG, [PartLink(p.pid, "link", links[p.pid]) if p.pid in links else PartLink(p.pid, "keep", "")
                                     for p in pkg.imported.parts])
        e = _open(fx.root)
        e.ps.update_baseline({**BASE, **{k: 1.1 * v for k, v in TRUTH.items()}})
        e.ps.set_search_bounds([(k, 0.8 * v, 1.2 * v) for k, v in TRUTH.items()])
        e.svc.save_method(e.svc.new_method(METHOD, (PKG,)))
        for cid in CASES:                                    # 첫 케이스가 시편 `spec_imp`(pkg_imp)를 만든다
            e.ps.add_case(e.svc.case_for_condition(METHOD, cid, "spec_imp"), join_stages=False)
        assert {(s.specimen_id, s.package_id) for s in e.ps.load().specimens} >= {("spec_imp", PKG)}
        m = e.ps.load()                                      # 준정적 끝 변위 0.05 mm(모델 높이 1.35 mm)
        e.ps.save(dataclasses.replace(m, cases=tuple(
            dataclasses.replace(c, load=tuple(sorted({**dict(c.load), "end_time": END_MM / 100.0}.items())))
            if c.case_id == "imp_s" else c for c in m.cases)))
        e.ps.set_case_loads(["imp_i"], mass=MASS_T)
        e.ps.set_case_test("imp_i", IMPACT)
        results = e.app.recipe_links.confirm_combos(KIND, METHOD, (PKG,))
        assert [r.error for r in results] == [None] and set(results[0].linked) == set(CASES)
        for cid in CASES:
            _add_truth_dataset(e, cid)
    return fx.root


@pytest.fixture(scope="module")
def template(tmp_path_factory):  # noqa: ANN001, ANN201
    return _make_template(tmp_path_factory.mktemp("compression_imported_tpl"), LINKS)


@pytest.fixture
def env(template, tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setenv("APPDATA", str(tmp_path / "_appdata"))
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "_appdata" / "settings.json"))
    root = tmp_path / "p"
    shutil.copytree(template, root)
    return _open(root)


# ---------------------------------------------------------------- 대상·미리보기·확정

def test_imported_package_is_a_target_of_both_compression_modes(env):
    pkg = env.ps.load().package(PKG)
    assert (STATIC in IMPORTED_TESTS, IMPACT in IMPORTED_TESTS) == (True, True)
    assert package_test_issue(pkg, STATIC) is None and package_test_issue(pkg, IMPACT) is None
    assert env.svc.method(METHOD).applies_to == (PKG,)
    pv = env.svc.generate_combo(METHOD, PKG)
    assert pv.ok and [c.name for c in pv.checks] == list(IMPORTED_CHECK_NAMES) and all(c.passed for c in pv.checks)
    assert pv.assembly.specimen is None and pv.assembly.imported.package_id == PKG
    assert pv.assembly.imported.min_edge_mm > 0.0 and pv.assembly.footprint_mm == (pkg.length_mm, pkg.width_mm)
    m = env.ps.load()
    for cid, test in CASES.items():
        case = m.case(cid)
        assert (case.test_id, case.test_recipe_id) == (test, COMBO)


def test_deck_keeps_the_original_cards_and_mounts_on_the_bottom_platen(env):
    """LS-DYNA 덱: 원본 메쉬(장착면 z = 0) + 평판 둘, 연결 재료 = 프로젝트 재료 카드(MID 1·2), 원본 카드는 번호만 바꿔 그대로."""
    comps = LsDynaProvider(env.app.project_files, _Clock()).components(
        ExecutionProfile("p", "lsdyna@1", solver_command=("ls-dyna",), solver_mode="smp"))
    texts = {}
    for cid in CASES:
        sc = _simulation(env, cid, TRUTH, "lsdyna@1")
        mount = next(c for c in sc.mesh.checks if c.name == "mount_segments")
        assert mount.passed and "장착면 -z 세그먼트 9개" in mount.detail
        bottom = next(s.segments for s in sc.mesh.segment_sets if s.set_id == SEG_PLATEN_BOTTOM)
        assert np.all(sc.mesh.nodes[bottom - 1, 2] == 0.0)
        deck = comps.deck_builder.build(sc, sc.setup.output_request, WorkspaceRef(f"runs/r1/jobs/{cid}/attempt-0001"))
        texts[cid] = env.app.project_files.read_bytes(deck.includes[0].path).decode("utf-8")
    model = texts["imp_s"]
    assert all(len(line) <= 80 for line in model.splitlines())
    assert "$ imported package pkg_imp sha256 " in model and " mount -z" in model
    head, _sep, cards = model.partition("$ ---- imported package cards (renumbered from source) ----")
    assert cards, "원본 카드 묶음이 없다"
    for title in ("solder", "substrate", "rdl", "dram", "copper"):                # keep 재료 카드(원본 이름 그대로)
        assert f"*MAT_ELASTIC_TITLE\n{title}\n" in cards
    assert "*MAT_RIGID_TITLE\npassive_rigid\n" in cards and cards.count("*CONTACT_TIED_SURFACE_TO_SURFACE_ID") == 3
    assert "AP_DIE\n" in head and "EMC_MOLD\n" in head
    parts = _part_rows(head)
    assert parts["AP_DIE"][2] == 1 and parts["EMC_MOLD"][2] == 2                  # 연결 재료 = material.k의 MID
    assert all(parts[n][2] >= 1200 for n in ("SOLDER_BALL_BOT", "SUBSTRATE_BOT", "RDL_TOP", "DRAM", "HEAT_BLOCK"))
    assert parts["platen_bottom"][:2] == (2, 2) and parts["platen_top"][:2] == (3, 2)
    assert head.count("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID") == 2
    assert texts["imp_i"] != model                                                 # 충격: 위 평판 밀도 = 질량 ÷ 부피


def _part_rows(text: str) -> dict[str, tuple[int, int, int]]:
    """*PART 묶음의 이름 → (pid, secid, mid)."""
    lines = text.split("*PART\n", 1)[1].split("\n*", 1)[0].splitlines()
    out, name = {}, None
    for line in lines:
        if line.startswith("$"):
            continue
        if name is None:
            name = line.strip()
            continue
        pid, secid, mid = (int(line[i:i + 10]) for i in (0, 10, 20))
        out[name], name = (pid, secid, mid), None
    return out


class _Clock:
    def now_utc(self) -> str:
        return "2026-12-25T00:00:00Z"


# ---------------------------------------------------------------- Mock 가상 실행

@pytest.mark.parametrize("name, test, case, objective, gate", [
    ("imp_static", STATIC, "imp_s", "compression_curve_v1", "compression_qualification_v1"),
    ("imp_impact", IMPACT, "imp_i", "compression_impact_v1", "compression_impact_qualification_v1"),
])
def test_virtual_run_goes_through_with_the_mock(env, name, test, case, objective, gate):
    rel = _recipe(env.root, name, test, case, objective, gate, "compression" if test == STATIC else "impact")
    rid = submit_and_run(env.app, rel)
    status = env.app.run_service.status(rid).status
    assert status == RunStatus.SUCCEEDED, status                                   # 참값 곡선 → 합격 → 자동 결과 확정
    decks = sorted((env.root / "runs" / rid / "jobs").glob("*/attempt-*/deck.json"))
    assert len(decks) == 4
    body = json.loads(decks[0].read_text(encoding="utf-8"))
    imported = body["compression"]["assembly"]["imported"]
    assert imported["package_id"] == PKG and imported["mount"] == "-z"
    assert {p["material"] for p in imported["parts"]} == {"", "die", "emc"}
    results = sorted((env.root / "runs" / rid / "jobs").glob("*/attempt-*/result.json"))
    assert len(results) == len(decks)


# ---------------------------------------------------------------- 소성 대표 재료(계약 §7 끝)

SWAPPED = {31: "emc", 32: "die"}      # 부피가 가장 큰 몰드 파트에 탄성 재료(die), 작은 다이 파트에 맞출 소성 재료(emc)


def _fields(values) -> dict[str, dict[str, float]]:  # noqa: ANN001
    """기준값 + `values`로 푼 {재료: 카드 필드}(준정적). 컴파일러의 `material_fields`와 같은 모양."""
    state = PlasticErosion().resolve(ParameterSet.of({**BASE, **values}), MODES, "static")
    return {m.material: dict(m.fields) for m in state.materials}


def _load_check(e: SimpleNamespace, case_id: str, fields, solver: str) -> tuple[list, list]:  # noqa: ANN001
    """케이스 하나의 하중 계획 검사(`_check_load`)를 프로필 `solver`로 돌려 (오류, 경고)를 돌려준다."""
    case, recipe, built = _built(e, case_id)
    bad, warn = [], []
    scope = CompileScope(None, e.ps.load().package(PKG), None, ExecutionProfile("p", solver), "recipe",  # type: ignore[arg-type]
                         lambda path, msg, code=None: bad.append((path, msg)), lambda path, msg: warn.append((path, msg)),
                         lambda _rate: fields)
    COMPRESSION_LINK._check_load(scope, case, recipe, built.geometry.compression)  # noqa: SLF001 - 검사 하나만
    return bad, warn


def test_elastic_largest_link_material_compiles_runs_and_writes_the_deck(tmp_path_factory, tmp_path, monkeypatch):
    """부피가 가장 큰 연결 재료가 탄성뿐이어도(몰드 = die, σy 없음) 맞출 소성 재료(emc)가 대표 재료가 되어 컴파일·Mock 실행이
    끝까지 가고, LS-DYNA 덱은 연결 재료마다 카드를 쓴다(대표 재료와 무관). 이전에는 "항복 응력 값이 없습니다"로 컴파일이 막혔다."""
    root = _make_template(tmp_path_factory.mktemp("compression_imported_swapped"), SWAPPED)
    monkeypatch.setenv("APPDATA", str(tmp_path / "_appdata"))
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "_appdata" / "settings.json"))
    e = _open(root)
    model = e.svc.generate_combo(METHOD, PKG).assembly.imported
    assert model.dominant_material() == "die" and model.dominant_material(["emc"]) == "emc"
    assert _load_check(e, "imp_s", _fields(TRUTH), "mock@1")[0] == []
    rel = _recipe(e.root, "imp_swapped", STATIC, "imp_s", "compression_curve_v1", "compression_qualification_v1",
                  "compression")
    rid = submit_and_run(e.app, rel)
    assert e.app.run_service.status(rid).status == RunStatus.SUCCEEDED
    comps = LsDynaProvider(e.app.project_files, _Clock()).components(
        ExecutionProfile("p", "lsdyna@1", solver_command=("ls-dyna",), solver_mode="smp"))
    sc = _simulation(e, "imp_s", TRUTH, "lsdyna@1")
    deck = comps.deck_builder.build(sc, sc.setup.output_request, WorkspaceRef("runs/r1/jobs/imp_s/attempt-0001"))
    parts = _part_rows(e.app.project_files.read_bytes(deck.includes[0].path).decode("utf-8"))
    assert parts["EMC_MOLD"][2] == 1 and parts["AP_DIE"][2] == 2                  # 연결 재료 = material.k의 MID


def test_no_plastic_link_material_blocks_only_the_mock(env):
    """소성 값이 있는 연결 재료가 하나도 없으면 Mock 프로필의 컴파일은 쉬운 말로 막고(Mock 실행도 같은 글), LS-DYNA 프로필은
    막지 않는다(탄성만으로 하중 계획을 어림, 덱은 연결 재료마다 카드)."""
    elastic = _fields({})
    assert not any(is_plastic(f) for f in elastic.values())
    bad, _warn = _load_check(env, "imp_s", elastic, "mock@1")
    assert bad == [("cases.imp_s.load", f"케이스 imp_s: {NO_PLASTIC_MSG}")]
    for cid in CASES:
        assert _load_check(env, cid, elastic, "lsdyna@1")[0] == []
    with pytest.raises(MatfitError) as e:
        mock_response(_simulation(env, "imp_s", {}))
    assert (e.value.code, e.value.message) == (ErrorCode.INVALID_INPUT, NO_PLASTIC_MSG)
    comps = LsDynaProvider(env.app.project_files, _Clock()).components(
        ExecutionProfile("p", "lsdyna@1", solver_command=("ls-dyna",), solver_mode="smp"))
    sc = _simulation(env, "imp_s", {}, "lsdyna@1")
    comps.deck_builder.build(sc, sc.setup.output_request, WorkspaceRef("runs/r1/jobs/imp_s/attempt-0001"))


# ---------------------------------------------------------------- 요소 수 한도

def test_too_many_elements_is_refused_before_the_mesh_is_read(env, monkeypatch):
    """PKG에 적힌 요소 수 + 평판이 한도를 넘으면 원본 메쉬를 읽지 않고 쉬운 말로 막는다(미리보기·확정 둘 다)."""
    m = env.ps.load()
    pkg = m.package(PKG)
    huge = dataclasses.replace(pkg, imported=dataclasses.replace(pkg.imported, parts=tuple(
        dataclasses.replace(p, n_elements=500_000) for p in pkg.imported.parts)))
    env.ps.save(dataclasses.replace(m, packages=tuple(huge if p.package_id == PKG else p for p in m.packages)))

    def never(_files):  # noqa: ANN001, ANN202
        raise AssertionError("요소 수 한도를 넘으면 원본 메쉬를 읽지 않는다")

    monkeypatch.setattr(app_import, "package_mesh_loader", never)
    for call in (lambda: env.svc.generate_combo(METHOD, PKG), lambda: env.svc.confirm_combo(METHOD, PKG)):
        with pytest.raises(MatfitError) as e:
            call()
        assert e.value.code == ErrorCode.INVALID_INPUT
        assert [i.path for i in e.value.issues] == ["package.imported"]
        assert "가져온 모델의 요소가 약 400만 개로 200만 개를 넘습니다 — 요소가 더 적은 모델을 가져오세요" in e.value.message


# ---------------------------------------------------------------- 에이전트 도구(도구 모양 그대로)

def test_agent_confirms_the_imported_package_as_a_compression_target(env, tmp_path, monkeypatch):
    env.svc.save_method(env.svc.new_method("comp_new", ()))
    hf = make_host(tmp_path, monkeypatch)
    app = hf.host.open_project(env.root)
    ctx, reg = hf.ctx(app, Mode.OPERATE), build_toolset()         # 확정은 R2(실행까지 모드)

    def ok(name, args):  # noqa: ANN001, ANN202
        out = reg.call(ctx, name, {**args, "expected_manifest_hash": app.project_service.manifest_hash()})
        assert out["ok"], dumps(out)
        return out["data"]

    d = ok("combo_confirm", {"kind": KIND, "method_id": "comp_new", "package_ids": [PKG]})
    assert d["added_applies_to"] == [PKG] and d["results"][0]["ok"] is True
    assert app.recipe_links.service(KIND).method("comp_new").applies_to == (PKG,)
    spec_id = next(s.specimen_id for s in app.project_service.load().specimens if s.package_id == PKG)
    add = ok("case_add", {"kind": KIND, "condition_id": "comp_new", "package_id": PKG, "case_id": "imp_new",
                          "test": IMPACT, "velocity_mm_s": 3000.0, "mass_g": 2000.0})
    assert add["linked"] is True and add["test_id"] == IMPACT
    case = app.project_service.load().case("imp_new")
    assert case.specimen_id == spec_id and case.test_recipe_id == f"comp_new--{PKG}"
