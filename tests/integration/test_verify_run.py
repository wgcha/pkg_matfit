"""단계 19 V1 §7-2~13: 가상검증 미리보기·제출·실행(worker.run_once)·동결·원본 카드·카드 문제·시험 데이터·실패 격리·
재개·취소·조회·RunService 호환·바이트 불변. Mock 솔버·합성 카드만(실제 LS-DYNA 없음).

프로젝트: `tests/fixtures/verify_project.py`(화면 시험과 공용) — 모듈에서 한 번 만들고 시험마다 복사한다.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application import pipeline
from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application._snapshot import (
    _legacy_defaults,
    load_plan,
    load_verify_plan,
    run_dir,
    write_snapshot,
)
from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition
from ap_pkg_matfit.application.evaluations import (
    ModelBuilder,
    _mid_card_context,
    material_rate,
    simulation_case,
)
from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.material_card_library import (
    copy_project_card,
    read_project_card,
)
from ap_pkg_matfit.application.package_import import package_mesh_loader
from ap_pkg_matfit.application.ports import JobState, JobStatus, SimulationCase
from ap_pkg_matfit.application.recipe_compiler import RunPlan
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.application.verify_plan import SYNTHETIC_NOTE
from ap_pkg_matfit.application.verify_run import build_cells, run_result
from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.material_cards import raw_curve_id
from ap_pkg_matfit.domain.materials import with_raw_cards
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen
from ap_pkg_matfit.domain.verify import CardOverride, VerifyStudy, VerifyVariant
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers import mock as mock_solver
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import (
    Mat024ErosionEncoder,
)
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from tests.fixtures.chit_project import make_chit_project, register_truth
from tests.fixtures.make_project import make_project, submissions
from tests.fixtures.verify_project import (
    A,
    B,
    BEND,
    CASES,
    CHIT_LOAD,
    PKG_B,
    Env,
    VerifyTemplate,
    copy_env,
    study_of,
    verify_template,
)


# ---------------------------------------------------------------- 프로젝트(모듈에서 한 번)

@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VerifyTemplate:
    return verify_template(tmp_path_factory.mktemp("verify_tpl"))


@pytest.fixture()
def env(template, tmp_path, monkeypatch) -> Env:
    return copy_env(template, tmp_path, monkeypatch)


def _study(env: Env, cases=CASES, *variants: VerifyVariant) -> VerifyStudy:  # noqa: ANN001
    return study_of(env, cases, *variants)


def _tree(*roots: Path) -> dict[str, tuple[str, int]]:
    out = {}
    for r in roots:
        for p in sorted(r.rglob("*")):
            if p.is_file() and ".runtime" not in p.parts:
                out[str(p)] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
    return out


def _result_bytes(env: Env, rid: str) -> bytes:
    return (env.root / "runs" / rid / "verify" / "result.json").read_bytes()


def _cell(result, v: str, c: str):  # noqa: ANN001
    return next(x for x in result.cells if x.variant_id == v and x.case_id == c)


def _codes(app, rid: str) -> list[MessageCode]:  # noqa: ANN001
    return [e.message_code for e in app.run_service.events(rid, 0)]


# ---------------------------------------------------------------- 2. 미리보기

def test_preview_grid_exclusions_read_only(env):
    app = env.app()
    vs = app.verify
    default = vs.load_study()
    assert default.variants == (VerifyVariant("base", "기본", A),)
    assert default.case_ids == ("chit_25", "chit_32", *CASES)          # 시험 레시피 연결 종류가 있는 케이스 전부
    before = _tree(env.root, env.root.parent / "global_library")
    pv = vs.preview(_study(env, ("chit_25", *CASES)))
    assert _tree(env.root, env.root.parent / "global_library") == before      # 쓰기 없음(덮어쓰기 카드 사본도 없음)
    assert not (env.root / "inputs" / "material_cards" / env.cards["eroding"]).exists()
    assert pv.issues == () and pv.profile_id == "mock_test"
    cells = {(c.variant_id, c.case_id): c for c in pv.cells}
    assert len(cells) == 12 and pv.runnable == 10 and pv.excluded == 2
    x = cells[("pkg_b", "c_new")]
    assert (x.runnable, x.code, x.combo, x.combo_state) == (False, "combo", "chit_m--pkg_pop2", "미확정")
    assert x.reason == "PKG별 시험 모델 chit_m--pkg_pop2 미확정: 2. 모델에서 시험 레시피 chit_m의 적용 PKG에 pkg_pop2를 넣고 확정"
    # 템플릿 방법 조건 케이스: 그 방법 × 설계안 PKG 조합(적용 PKG 밖이면 미확정으로 제외)
    assert cells[("base", "chit_25")].runnable and cells[("base", "chit_25")].combo_state == "확정"
    lg = cells[("pkg_b", "chit_25")]
    assert (lg.runnable, lg.code, lg.combo, lg.combo_state) == (False, "combo", f"{pt.CHIT_METHOD_ID}--{B}", "미확정")
    ok = cells[("pkg_b", "b_front")]
    assert ok.runnable and ok.combo.startswith("bend_m--pkg_pop2@") and ok.combo_state == "확정"
    assert cells[("base", "b_front")].combo != ok.combo
    rows = {v.variant_id: {m.material: m for m in v.materials} for v in pv.variants}
    emc = rows["emc_c"]["emc"]
    assert (emc.source, emc.card_id, emc.name, emc.kind) == ("override", env.cards["eroding"], "eroding_c", "value")
    assert rows["base"]["emc"].source == "input"
    assert [c.case_id for c in pv.cases] == ["chit_25", *CASES]
    assert next(c for c in pv.cases if c.case_id == "b_front").has_data
    # 같은 표를 variant_materials로도 본다(쓰기 없음)
    assert vs.variant_materials(A, (CardOverride("emc", env.cards["eroding"]),)) == pv.variants[1].materials
    # 조건 없는 케이스: 조합에 연결돼 있으면 그 방법을 따르고, 연결도 없으면 no_condition(D3 뒤 예전 연결 분기 없음)
    ps = app.project_service
    c32 = ps.load().case("chit_32")
    ps.update_case(replace(c32, condition_id=None))
    one = {c.variant_id: c for c in vs.preview(_study(env, ("chit_32",))).cells}
    assert one["base"].runnable and one["base"].combo.startswith(f"{pt.CHIT_COMBO_ID}@")
    assert (one["pkg_b"].code, one["pkg_b"].combo) == ("combo", f"{pt.CHIT_METHOD_ID}--{B}")
    ps.update_case(replace(c32, condition_id=None, test_recipe_id=None, test_recipe_hash=None))
    one = {c.variant_id: c for c in vs.preview(_study(env, ("chit_32",))).cells}
    assert {(c.runnable, c.code) for c in one.values()} == {(False, "no_condition")}
    assert "조건 없음" in one["base"].reason
    # 구조 오류: issues만
    bad = vs.preview(VerifyStudy((VerifyVariant("x", "x", "nope"),), ("b_front", "zz")))
    assert {i.path for i in bad.issues} == {"variants.x.package_id", "case_ids"}
    assert bad.cells == () and bad.runnable == 0
    with pytest.raises(MatfitError) as e:
        vs.submit(VerifyStudy((VerifyVariant("x", "x", "nope"),), ("b_front",)))
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert not (env.root / "verify" / "study.json").exists() and not (env.root / "runs").exists()


# ---------------------------------------------------------------- 3·7·11·12. 제출·실행·조회

def test_submit_run_results_and_queries(env):
    app = env.app()
    vs = app.verify
    project_bytes = (env.root / "project.json").read_bytes()
    study = _study(env)
    rid = vs.submit(study)
    assert (env.root / "verify" / "study.json").read_bytes() == canonical_json(study) + b"\n"
    card = env.cards["eroding"]
    assert (env.root / "inputs" / "material_cards" / card / "card.k").read_bytes() == \
        app.material_cards.card_files(card)[1]
    # 실행 중 격자(제출 직후): 대기
    g0 = vs.grid(rid)
    assert {c.state for c in g0.cells} == {"pending", "excluded"} and g0.done == 0 and g0.planned == 8
    assert app.worker.run_once() == rid
    st = app.run_service.status(rid)
    assert st.status == RunStatus.SUCCEEDED and st.approval_state == "none"
    assert (env.root / "project.json").read_bytes() == project_bytes
    rd = env.root / "runs" / rid
    assert not (rd / "publish").exists() and not (rd / "results").exists()
    res = vs.result(rid)
    assert res.counts.planned == 8 and res.counts.ok == 8 and res.counts.excluded == 1 and res.demo
    assert [(x.variant_id, x.case_id, x.code) for x in res.excluded] == [("pkg_b", "c_new", "combo")]
    emc = {m.material: m for m in next(v for v in res.variants if v.variant_id == "emc_c").materials}["emc"]
    entry = app.material_cards.get(card)
    assert (emc.source, emc.card_id, emc.sha256, emc.name) == ("override", card, entry.sha256, "eroding_c")
    pv = vs.preview(study)
    combos = {(c.variant_id, c.case_id): c.combo for c in pv.cells if c.runnable}
    assert {(c.variant_id, c.case_id): c.combo for c in res.cells} == combos
    # 덮어쓰기 설계안 지표 ≠ 기본(Mock은 E에 반응)
    base, over = dict(_cell(res, "base", "b_front").metrics), dict(_cell(res, "emc_c", "b_front").metrics)
    assert base["max_load"] and over["max_load"] and base["max_load"] != over["max_load"]
    # 시험 데이터: 굽힘 b_front만 비교, CHIT c_new는 빈 값
    bf = _cell(res, "base", "b_front")
    assert [m for m, _ in bf.observed] == ["max_load", "stiffness", "failure_displacement"]
    assert dict(bf.diff_pct)["max_load"] is not None and bf.dataset_id is not None
    cn = _cell(res, "base", "c_new")
    assert cn.observed == () and cn.diff_pct == () and [m for m, _ in cn.metrics] == ["peak_force", "impulse"]
    assert cn.curve_file == "verify/curves/base.c_new.csv" and (rd / cn.curve_file).is_file()
    csv_head = (rd / "verify" / "metrics.csv").read_text(encoding="utf-8").splitlines()
    assert csv_head[0] == "variant_id,label,case_id,test_id,status,metric,unit,value,observed,diff_pct"
    assert len(csv_head) == 1 + 6 * 3 + 2 * 2
    assert rid not in (rd / "verify" / "result.json").read_text(encoding="utf-8")
    # 조회
    other = app.run_service.submit(RunRequest("model_only", env.fx.recipe_path))
    assert [r.run_id for r in vs.runs()] == [rid] and app.run_service.run_mode(other) == "model_only"
    row = vs.runs()[0]
    assert (row.done, row.planned, row.n_variants, row.n_cases, row.excluded, row.profile_id) == \
        (8, 8, 3, 3, 1, "mock_test")
    assert app.run_service.run_mode(rid) == "verify"
    g = vs.grid(rid)
    assert g.done == 8 and {c.state for c in g.cells} == {"ok", "excluded"}
    gc = {(c.variant_id, c.case_id): c for c in g.cells}
    assert gc[("base", "b_front")].headline == ("max_load", base["max_load"]) and gc[("base", "b_front")].attempt == 1
    assert gc[("pkg_b", "c_new")].error_code == "combo"
    curves = vs.cell_curves(rid, "b_front")
    assert [(c.variant_id, c.source) for c in curves] == [("base", "sim"), ("emc_c", "sim"), ("pkg_b", "sim"),
                                                          ("", "observed")]
    assert curves[0].label == "기본" and curves[0].x_kind == AxisKind.DISPLACEMENT and curves[0].x.size > 3
    assert [c.source for c in vs.cell_curves(rid, "c_new")] == ["sim", "sim"]
    ev = vs.cell_events(rid, "emc_c", "b_front")
    assert ev[0].message_code == MessageCode.STAGE_STARTED and "eroding_c" in ev[0].detail
    assert {e.message_code for e in ev[1:]} == {MessageCode.JOB_STARTED, MessageCode.JOB_FINISHED}
    assert vs.card_usage() == {card: ("EMC C",)}
    # RunService 호환: 최적화 전용 경로는 거절
    assert app.run_service.stage_table(rid) == ()
    for call in (lambda: app.publish_service.publish(rid), lambda: app.approval_service.evaluate_preauthorization(rid),
                 lambda: app.run_service.continue_stages(rid), lambda: app.run_service.model_preview(rid, "m-x")):
        with pytest.raises(MatfitError) as e:
            call()
        assert e.value.code == ErrorCode.INVALID_STATE
    with pytest.raises(MatfitError) as e:          # SUCCEEDED 재개 → 다시 풀 칸이 없다
        app.run_service.resume(rid)
    assert e.value.code == ErrorCode.INVALID_STATE and "다시 풀 칸" in e.value.message


# ---------------------------------------------------------------- 4·9. 동결 + 중단·재개 = 대조 실행 바이트

def test_frozen_plan_and_resume_same_result_bytes(env):
    app = env.app()
    ps = app.project_service
    ps.apply_material_card("die", env.cards["elastic"])            # PKG 기본 카드(die)
    study = _study(env)
    ref = app.verify.submit(study)
    app.worker.run_once()
    assert app.run_service.status(ref).status == RunStatus.SUCCEEDED
    rid = app.verify.submit(study)
    # 제출 뒤 편집: PKG 층 두께·기본 카드·기준값·라이브러리 숨김 → 동결 계획이 막는다
    old = ps.load().package(A)
    ps.update_package(replace(old, layers=(old.layers[0], replace(old.layers[1], thickness_mm=0.9))))
    ps.clear_material_card("die")
    ps.update_baseline({"die.static_e": 9.0e4, "emc.static_e": 9.0e3})
    app.material_cards.hide(env.cards["eroding"])
    crash = env.app(MockOptions(crash_after_jobs=3))
    with pytest.raises(InjectedCrash):
        crash.worker.run_once()
    assert crash.run_service.status(rid).status == RunStatus.INTERRUPTED
    finished = [j for j in crash.worker.store.load(rid).jobs if j.state.value == "finished"]
    assert finished
    crash.run_service.resume(rid)
    app2 = env.app()
    assert app2.worker.run_once() == rid
    assert app2.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert _codes(app2, rid).count(MessageCode.JOB_REUSED) == len(finished)
    subs = submissions(env.root, rid)
    assert not {j.job_id for j in finished} & set(subs[len(finished) + 1:])   # 끝난 칸은 다시 제출하지 않음
    assert _result_bytes(env, rid) == _result_bytes(env, ref)
    assert (env.root / "runs" / rid / "verify" / "metrics.csv").read_bytes() == \
        (env.root / "runs" / ref / "verify" / "metrics.csv").read_bytes()


# ---------------------------------------------------------------- 5. 원본 카드 덮어쓰기

def test_raw_card_override_deck_and_mock(env):
    app = env.app()
    study = _study(env, ("b_front",), VerifyVariant("raw_e", "곡선 카드", A, (CardOverride("emc", env.cards["curve"]),)),
                   VerifyVariant("raw_g", "hint 없는 카드", A, (CardOverride("emc", env.cards["soil"]),)))
    rid = app.verify.submit(study)
    files = LocalProjectFiles(env.root)
    plan = load_verify_plan(files, rid, app.worker.store.load(rid).plan_hash)
    assert [v.raw_cards[0].card_id for v in plan.variants] == [env.cards["curve"], env.cards["soil"]]
    reqs, _built, failed = build_cells(plan, app.registry, files, rid, lambda *a: None)
    assert failed == []
    req = next(r for r in reqs if ".raw_e." in r.job_id)
    LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(simulation_case(req), req.model.setup.output_request,
                                                           WorkspaceRef("deck_raw_e"))
    text = (env.root / "deck_raw_e" / "material.k").read_text(encoding="utf-8")
    lines = text.splitlines()
    i = next(i for i, ln in enumerate(lines) if ln.startswith(f"$# matfit raw card {env.cards['curve']}"))
    new = raw_curve_id(2, 1)
    assert lines[i + 1] == "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE" and lines[i + 3].startswith(f"{2:>10}")
    assert f"{new:>10}" in lines[i + 4] and "      2001" not in text
    shutil.rmtree(env.root / "deck_raw_e")
    app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.COMPLETED_WITH_WARNINGS
    res = app.verify.result(rid)
    assert _cell(res, "raw_e", "b_front").status == "ok"
    g = _cell(res, "raw_g", "b_front")                              # hint.e 없는 원본 카드 → 그 칸만 실패
    assert g.status == "failed" and g.error_code == str(ErrorCode.INVALID_INPUT)


# ---------------------------------------------------------------- 6. 카드 문제

def test_card_problems(env):
    app = env.app()
    vs = app.verify
    card = env.cards["eroding"]
    app.material_cards.hide(card)
    files = LocalProjectFiles(env.root)
    copy_project_card(files, app.material_cards, card)               # 손상 사본: 제출 때 라이브러리에서 고친다
    (env.root / "inputs" / "material_cards" / card / "card.k").write_bytes(b"*KEYWORD\n$ broken\n")
    study = _study(env, ("b_front",), VerifyVariant("base", "기본", A),
                   VerifyVariant("hid", "숨긴 카드", A, (CardOverride("emc", card),)),
                   VerifyVariant("miss", "없는 카드", A, (CardOverride("emc", "mc-000000000000"),)))
    pv = vs.preview(study)
    cells = {c.variant_id: c for c in pv.cells}
    assert cells["hid"].runnable and "숨긴 카드 eroding_c" in cells["hid"].warnings
    assert (cells["miss"].runnable, cells["miss"].code) == (False, "card") and "mc-000000000000" in cells["miss"].reason
    assert next(v for v in pv.variants if v.variant_id == "miss").error
    rid = vs.submit(study)
    assert (env.root / "inputs" / "material_cards" / card / "card.k").read_bytes() == \
        app.material_cards.card_files(card)[1]
    assert not (env.root / "inputs" / "material_cards" / "mc-000000000000").exists()
    app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    res = vs.result(rid)
    assert [(c.variant_id, c.status) for c in res.cells] == [("base", "ok"), ("hid", "ok")]
    assert [(x.variant_id, x.code) for x in res.excluded] == [("miss", "card")]
    # 모든 칸 제외 → 제출 거절(풀 칸 없음)
    with pytest.raises(MatfitError) as e:
        vs.submit(_study(env, ("b_front",), VerifyVariant("miss", "없는 카드", A,
                                                          (CardOverride("emc", "mc-000000000000"),))))
    assert e.value.code == ErrorCode.INVALID_INPUT and "풀 칸이 없다" in e.value.message
    assert e.value.issues[0].path == "cells.miss.b_front"


def test_submit_keeps_optimization_plans_after_card_rename(env):
    """제출은 최적화 계획·덱이 해시하는 것을 바꾸지 않는다: PKG 기본(die) 원본 카드를 라이브러리에서 이름 바꾼 뒤 같은 카드로
    덮어쓰는 설계안을 제출해도 프로젝트 사본(card.json의 이름)은 그대로다. 이름 변경은 2. 모델에서 다시 적용할 때 들어간다."""
    app = env.app()
    register_truth(app)                                  # recipe 컴파일에 CHIT 데이터셋이 필요하다
    ps = app.project_service
    raw = env.cards["curve"]
    ps.apply_material_card("die", raw)
    copy_dir = env.root / "inputs" / "material_cards" / raw
    runs = app.run_service

    def hashes() -> tuple[str, str]:
        mo = runs._compile(RunRequest("model_only", env.fx.recipe_path, case_ids=("b_front", "c_new")))[3]  # noqa: SLF001
        rc = runs._compile(RunRequest("recipe", env.fx.recipe_path))[3]                                    # noqa: SLF001
        assert [c.name for c in mo.raw_cards] == [c.name for c in rc.raw_cards]
        return mo.plan_hash(), rc.plan_hash()

    before = hashes()
    copy_before = {p.name: p.read_bytes() for p in copy_dir.iterdir()}
    app.material_cards.rename(raw, "renamed_raw")
    study = _study(env, ("b_front",), VerifyVariant("v", "같은 카드", A, (CardOverride("die", raw),)))
    pv = app.verify.preview(study)
    rid = app.verify.submit(study)
    assert hashes() == before
    assert {p.name: p.read_bytes() for p in copy_dir.iterdir()} == copy_before
    plan = load_verify_plan(LocalProjectFiles(env.root), rid, app.worker.store.load(rid).plan_hash)
    (v,) = plan.variants
    die = {m.material: m for m in v.materials}["die"]
    assert (die.source, die.card_id, die.name, die.default_card_id) == ("override", raw, "curve_e", raw)
    assert [c.name for c in v.raw_cards] == ["curve_e"]
    assert {m.material: m for m in pv.variants[0].materials}["die"] == die      # 미리보기 이름 = 제출(사본) 이름
    # 2. 모델 › PKG에서 다시 적용(사용자 명시 동작)하면 사본 card.json이 라이브러리 이름으로 바뀐다
    ps.apply_material_card("die", raw)
    lk = ps.load().card_link("die")
    assert read_project_card(LocalProjectFiles(env.root), raw, lk.sha256)[0].name == "renamed_raw"
    assert hashes()[0] != before[0]


def test_copy_project_card_repairs_only_damage(env):
    app = env.app()
    files = LocalProjectFiles(env.root)
    lib = app.material_cards
    card = env.cards["eroding"]
    d = env.root / "inputs" / "material_cards" / card
    assert copy_project_card(files, lib, card).name == "eroding_c"          # 사본 없음 → 만든다
    k, j = (d / "card.k").read_bytes(), (d / "card.json").read_bytes()
    lib.rename(card, "new_name")
    stamps = {p.name: p.stat().st_mtime_ns for p in d.iterdir()}
    assert copy_project_card(files, lib, card).name == "eroding_c"          # 온전한 사본 → 쓰기 없음
    assert {p.name: p.stat().st_mtime_ns for p in d.iterdir()} == stamps
    (d / "card.k").write_bytes(b"*KEYWORD\n$ broken\n")                     # card.k 손상 → card.k만 고친다
    assert copy_project_card(files, lib, card).name == "eroding_c"
    assert (d / "card.k").read_bytes() == k and (d / "card.json").read_bytes() == j
    (d / "card.json").write_text("{", encoding="utf-8")                     # card.json 손상 → 라이브러리 바이트
    assert copy_project_card(files, lib, card).name == "new_name"
    assert (d / "card.json").read_bytes() == lib.card_files(card)[2] and (d / "card.k").read_bytes() == k


# ---------------------------------------------------------------- 7. 합성 데이터 + 비합성 프로필

def test_synthetic_data_on_strict_profile_is_compared_with_a_note(env):
    app = env.app()
    rid = app.verify.submit(_study(env, ("b_front",), VerifyVariant("base", "기본", A)), profile_id="mock_strict")
    app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    c = app.verify.result(rid).cells[0]
    assert c.note == SYNTHETIC_NOTE and c.observed and c.diff_pct and dict(c.metrics)["max_load"]
    assert {x.source for x in app.verify.cell_curves(rid, "b_front")} > {"sim"} and app.verify.result(rid).demo


def test_demo_counts_only_compared_data(env):
    """demo(Mock 아님): 실제로 비교한 칸(ok·시험 데이터 지표)의 합성 데이터만 본다. 실패 칸의 합성 데이터는 demo가 아니다."""
    app = env.app()
    files = LocalProjectFiles(env.root)
    rid = app.verify.submit(_study(env, ("b_front", "c_new"), VerifyVariant("base", "기본", A)))
    app.worker.run_once()
    res = app.verify.result(rid)
    ph = app.worker.store.load(rid).plan_hash
    plan = load_verify_plan(files, rid, ph)
    real = replace(plan, profile=replace(plan.profile, solver_ref="lsdyna@1"))
    assert _cell(res, "base", "b_front").observed and run_result(files, real, ph, res.cells).demo
    failed = tuple(replace(c, status="failed", observed=(), diff_pct=()) if c.case_id == "b_front" else c
                   for c in res.cells)
    assert not run_result(files, real, ph, failed).demo
    assert run_result(files, plan, ph, failed).demo                 # Mock 솔버는 늘 demo


# ---------------------------------------------------------------- 8·9. 실패 격리·재개

def test_failure_isolation_and_resume_failed_cells_only(env):
    app = env.app(MockOptions(fail_jobs=((".emc_c.b_front", ErrorCode.NUMERICAL_FAILURE),)))
    rid = app.verify.submit(_study(env))
    app.worker.run_once()                                   # after_run(승인·발행)이 예외 없이 지나간다
    st = app.run_service.status(rid)
    assert st.status == RunStatus.COMPLETED_WITH_WARNINGS and st.approval_state == "none"
    rd = env.root / "runs" / rid
    assert not (rd / "publish").exists() and not (rd / "approvals").exists()
    res = app.verify.result(rid)
    bad = _cell(res, "emc_c", "b_front")
    assert bad.status == "failed" and bad.error_code == str(ErrorCode.NUMERICAL_FAILURE)
    assert res.counts.ok == 7 and res.counts.failed == 1
    assert {(c.variant_id, c.case_id): c.state for c in app.verify.grid(rid).cells}[("emc_c", "b_front")] == "failed"
    before = submissions(env.root, rid)
    app.run_service.resume(rid)
    app2 = env.app()
    app2.worker.run_once()
    assert app2.run_service.status(rid).status == RunStatus.SUCCEEDED
    again = submissions(env.root, rid)[len(before):]
    assert again == [f"{rid}.emc_c.b_front"]
    assert _codes(app2, rid).count(MessageCode.JOB_REUSED) == 7
    assert _cell(app2.verify.result(rid), "emc_c", "b_front").status == "ok"
    with pytest.raises(MatfitError) as e:
        app2.run_service.resume(rid)
    assert e.value.code == ErrorCode.INVALID_STATE
    # 모든 칸 실패 → FAILED(첫 실패 코드)
    app3 = env.app(MockOptions(fail_jobs=((".base.b_", ErrorCode.NUMERICAL_FAILURE),)))
    rid3 = app3.verify.submit(_study(env, ("b_front", "b_rear"), VerifyVariant("base", "기본", A)))
    app3.worker.run_once()
    st3 = app3.run_service.status(rid3)
    assert st3.status == RunStatus.FAILED and st3.error_code == str(ErrorCode.NUMERICAL_FAILURE)
    assert app3.verify.result(rid3).counts.failed == 2
    # 최적화 실행 재개 규칙은 그대로(취소 실행은 재개 불가)
    opt = app3.run_service.submit(RunRequest("model_only", env.fx.recipe_path))
    app3.run_service.cancel(opt)
    with pytest.raises(MatfitError) as e:
        app3.run_service.resume(opt)
    assert e.value.code == ErrorCode.INVALID_STATE


# ---------------------------------------------------------------- 10·11. 취소(실행 중 격자)·라이선스

def test_cancel_midway_grid_and_resume(env):
    seen: dict = {"n": 0}

    def hook(job_id: str) -> None:
        seen["n"] += 1
        if seen["n"] == 3:
            seen["grid"] = seen["app"].verify.grid(seen["rid"])
            seen["app"].run_service.cancel(seen["rid"])

    app = env.app(MockOptions(on_submit=hook))
    seen["app"] = app
    seen["rid"] = rid = app.verify.submit(_study(env))
    app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.CANCELLED
    mid = {(c.variant_id, c.case_id): c.state for c in seen["grid"].cells}
    assert sorted(mid.values()).count("ok") == 2 and "running" in mid.values() and "pending" in mid.values()
    assert seen["grid"].status == "running" and seen["grid"].done == 2
    g = app.verify.grid(rid)
    states = [c.state for c in g.cells]
    assert states.count("ok") >= 2 and states.count("excluded") == 1 and "not_run" in states
    assert set(states) <= {"ok", "excluded", "not_run", "cancelled"}
    res = app.verify.result(rid)
    assert res.counts.ok == states.count("ok") and res.counts.cancelled + res.counts.not_run == 8 - res.counts.ok
    assert res.counts.not_run == states.count("not_run")
    cell_files = {p.name: json.loads(p.read_text(encoding="utf-8"))["status"]
                  for p in (env.root / "runs" / rid / "verify" / "cells").iterdir()}
    assert set(cell_files.values()) == {"ok"} and len(cell_files) == res.counts.ok   # 칸 파일은 ok·failed만
    ok_files = sorted(p.name for p in (env.root / "runs" / rid / "verify" / "curves").iterdir())
    app.run_service.resume(rid)
    app2 = env.app()
    app2.worker.run_once()
    assert app2.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert set(ok_files) <= {p.name for p in (env.root / "runs" / rid / "verify" / "curves").iterdir()}
    assert {c.state for c in app2.verify.grid(rid).cells} == {"ok", "excluded"}


def test_resumed_cell_cancelled_while_running_grid(env, monkeypatch):
    """실패 칸을 재개했다가 실행 중에 취소: 칸 파일은 쓰지 않고(이전 시도의 failed 파일이 남음) 격자는 취소 잡 행을 먼저
    본다(cancelled). 다시 재개하면 ok."""
    app = env.app(MockOptions(fail_jobs=((".base.b_front", ErrorCode.NUMERICAL_FAILURE),)))
    rid = app.verify.submit(_study(env, ("b_front", "b_rear"), VerifyVariant("base", "기본", A)))
    app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.COMPLETED_WITH_WARNINGS
    cell = env.root / "runs" / rid / "verify" / "cells" / "base.b_front.json"
    failed_bytes = cell.read_bytes()
    assert json.loads(failed_bytes)["status"] == "failed"
    poll = mock_solver.MockExecutor.poll

    def running(self, handle):  # noqa: ANN001, ANN202 - 이 칸은 끝나지 않는다(취소 전까지)
        st = poll(self, handle)
        return JobStatus(JobState.RUNNING) if handle.job_id.endswith(".base.b_front") and \
            st.state == JobState.FINISHED else st
    monkeypatch.setattr(mock_solver.MockExecutor, "poll", running)
    seen: dict = {}
    app2 = env.app(MockOptions(on_submit=lambda jid: seen["app"].run_service.cancel(rid)))
    seen["app"] = app2
    app2.run_service.resume(rid)
    app2.worker.run_once()
    monkeypatch.undo()
    assert app2.run_service.status(rid).status == RunStatus.CANCELLED
    assert _cell(app2.verify.result(rid), "base", "b_front").status == "cancelled"
    assert cell.read_bytes() == failed_bytes                     # 취소 칸은 칸 파일을 쓰지 않는다
    g = {(c.variant_id, c.case_id): c for c in app2.verify.grid(rid).cells}
    assert g[("base", "b_front")].state == "cancelled" and g[("base", "b_rear")].state == "ok"
    app2.run_service.resume(rid)
    app3 = env.app()
    app3.worker.run_once()
    assert app3.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert json.loads(cell.read_bytes())["status"] == "ok"
    assert {c.state for c in app3.verify.grid(rid).cells} == {"ok"}


def test_license_exhausted_then_resume(env):
    app = env.app(MockOptions(license_busy_polls=100))
    rid = app.verify.submit(_study(env, ("b_front",), VerifyVariant("base", "기본", A)))
    app.worker.run_once()
    st = app.run_service.status(rid)
    assert st.status == RunStatus.FAILED and st.error_code == str(ErrorCode.LICENSE_UNAVAILABLE)
    app.run_service.resume(rid)
    app2 = env.app()
    app2.worker.run_once()
    assert app2.run_service.status(rid).status == RunStatus.SUCCEEDED


# ---------------------------------------------------------------- 19b §6 G1·G2: 끝난 실행의 격자 = result.json

def _grid_states(app, rid: str) -> dict[tuple[str, str], str]:  # noqa: ANN001
    return {(c.variant_id, c.case_id): c.state for c in app.verify.grid(rid).cells}


def _agent_grid_states(app, rid: str) -> dict[tuple[str, str], str]:  # noqa: ANN001
    """에이전트 `verify_grid`(run_id)의 칸 상태(처리 함수를 직접 부른다: 같은 `VerifyService.grid`)."""
    from types import SimpleNamespace

    from ap_pkg_matfit.agent.tools.run import VERIFY_GRID

    out = VERIFY_GRID.handler(SimpleNamespace(app=app), {"run_id": rid})
    return {(c["variant_id"], c["case_id"]): c["state"] for c in out["cells"]}


def test_grid_cancel_while_waiting_license_follows_result(env):
    """G1: 한 칸이 라이선스 대기일 때(대기 sleep 중) 취소 → CANCELLED. 그 칸 격자 state는 result.json 칸
    status(cancelled·not_run)이고 waiting_license로 남지 않는다. 에이전트 verify_grid도 같다."""
    seen: dict = {}

    def sleep(_s: float) -> None:
        if "mid" in seen:
            return
        g = _grid_states(seen["app"], seen["rid"])
        if "waiting_license" in g.values():
            seen["mid"] = g
            seen["app"].run_service.cancel(seen["rid"])

    app = replace(env.fx, sleeper=sleep).app(MockOptions(license_busy_polls=1))
    seen["app"] = app
    seen["rid"] = rid = app.verify.submit(_study(env, ("b_front", "b_rear"), VerifyVariant("base", "기본", A)))
    app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.CANCELLED
    (key,) = [k for k, v in seen["mid"].items() if v == "waiting_license"]     # 시나리오: 그 칸이 라이선스 대기였다
    res = {(c.variant_id, c.case_id): c.status for c in app.verify.result(rid).cells}
    states = _grid_states(app, rid)
    assert states[key] == res[key] and states[key] in ("cancelled", "not_run")
    assert states == res and "waiting_license" not in states.values() and "running" not in states.values()
    assert _agent_grid_states(app, rid) == states


def test_grid_resume_cancelled_before_resubmit_follows_result(env):
    """G2: 두 칸 실패(COMPLETED_WITH_WARNINGS) → 동시 작업 1로 재개하고 첫 제출에서 취소. 다시 제출되지 않은 둘째 칸은
    예전 failed 칸 파일이 남아 있어도 result.json의 cancelled = 격자 cancelled다."""
    app = env.app(MockOptions(fail_jobs=((".base.b_", ErrorCode.NUMERICAL_FAILURE),)))
    rid = app.verify.submit(_study(env, ("b_front", "b_rear", "c_new"), VerifyVariant("base", "기본", A)))
    app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.COMPLETED_WITH_WARNINGS
    cells = env.root / "runs" / rid / "verify" / "cells"
    assert {json.loads((cells / f"base.{c}.json").read_bytes())["status"] for c in ("b_front", "b_rear")} == {"failed"}
    app.project_service.save_execution_overrides("mock_test", max_parallel_jobs=1)
    seen: dict = {"jobs": []}

    def hook(jid: str) -> None:
        seen["jobs"].append(jid)
        if len(seen["jobs"]) == 1:
            seen["app"].run_service.cancel(rid)

    app2 = env.app(MockOptions(on_submit=hook))
    seen["app"] = app2
    app2.run_service.resume(rid)
    app2.worker.run_once()
    assert app2.run_service.status(rid).status == RunStatus.CANCELLED
    assert len(seen["jobs"]) == 1
    second = next(c for c in ("b_front", "b_rear") if not seen["jobs"][0].endswith(f".base.{c}"))
    assert json.loads((cells / f"base.{second}.json").read_bytes())["status"] == "failed"   # 예전 칸 파일 그대로
    res = {(c.variant_id, c.case_id): c.status for c in app2.verify.result(rid).cells}
    states = _grid_states(app2, rid)
    assert res[("base", second)] == "cancelled" and states[("base", second)] == "cancelled"
    assert states == res and states[("base", "c_new")] == "ok"
    assert _agent_grid_states(app2, rid) == states


# ---------------------------------------------------------------- 예전 worker(PR 64): 계획 판독 실패 → 재개

def test_old_worker_fails_cleanly_and_resumes(env, monkeypatch):
    app = env.app()
    rid = app.verify.submit(_study(env, ("b_front",), VerifyVariant("base", "기본", A)))
    files = LocalProjectFiles(env.root)
    raw = json.loads((env.root / run_dir(rid) / "snapshot" / "plan.json").read_text(encoding="utf-8"))["plan"]
    with pytest.raises(MatfitError) as e:                 # V1 이전 코드: RunPlan으로 읽기
        decode(RunPlan, _legacy_defaults(raw))
    assert e.value.code == ErrorCode.INVALID_INPUT

    def old_loader(f, run_id: str, expect: str):  # noqa: ANN001
        return decode(RunPlan, _legacy_defaults(json.loads(f.read_bytes(f"{run_dir(run_id)}/snapshot/plan.json"))
                                                ["plan"]))
    monkeypatch.setattr(pipeline, "load_any_plan", old_loader)
    app.worker.run_once()
    st = app.run_service.status(rid)
    assert st.status == RunStatus.FAILED and st.error_code == str(ErrorCode.INVALID_INPUT)
    monkeypatch.undo()
    app.run_service.resume(rid)
    app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert files.exists(f"{run_dir(rid)}/verify/result.json")


# ---------------------------------------------------------------- 12. RunService 호환·컴파일 모드

def test_snapshot_delete_refused_and_condition_mismatch(env):
    app = env.app()
    rid = app.verify.submit(_study(env, ("c_new",), VerifyVariant("base", "기본", A)))
    assert app.run_service.runs_using_snapshot("rig_recipes", f"chit_m--{A}") == (rid,)
    assert app.run_service.runs_using_snapshot("rig_recipes", "chit_rear_comp") == ()
    app.project_service.delete_case("c_new")             # 케이스가 없어도 동결 계획이 확정본을 쓴다
    with pytest.raises(MatfitError) as e:
        app.rig_recipes.delete_method("chit_m")
    assert rid in e.value.message
    app.worker.run_once()
    assert app.run_service.runs_using_snapshot("rig_recipes", f"chit_m--{A}") == ()
    # 조건이 확정본과 다른 굽힘 케이스: verify는 오류(제외), model_only는 경고
    ps = app.project_service
    ps.add_case(CaseSpec("b_odd", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND,
                         span_offset_mm=0.5, condition_id="bend_m:front"), join_stages=False)
    linked = app.bend_recipes.confirmed(f"bend_m--{A}")
    ps.save(replace(ps.load(), cases=tuple(replace(c, bend_recipe_id=linked.recipe_id,
                                                   bend_recipe_hash=linked.recipe_hash) if c.case_id == "b_odd" else c
                                           for c in ps.load().cases)))
    pv = app.verify.preview(_study(env, ("b_odd",), VerifyVariant("base", "기본", A)))
    (cell,) = pv.cells
    assert (cell.runnable, cell.code) == (False, "compile") and "조건이 확정 때와 다르다" in cell.reason
    plan = app.run_service.compile_models(env.fx.recipe_path, ("b_odd",))
    assert plan.mode == "model_only"
    assert any("조건이 확정 때와 다르다" in i.message and i.severity == "warning"
               for i in app.run_service.last_warnings)


def test_packages_with_the_same_shape_share_a_study(env):
    """형상이 같고 ID만 다른 PKG 둘을 견주면 소형충격 확정본의 해시가 같다. 두 칸 모두 자기 확정본으로 풀린다."""
    app = env.app()
    ps = app.project_service
    twin = "pkg_twin"
    ps.update_package(replace(ps.load().package(A), package_id=twin))
    app.rig_recipes.set_applies_to("chit_m", (A, B, twin))
    assert app.recipe_links.confirm_combos("rig", "chit_m", [twin])[0].error is None
    rid = app.verify.submit(_study(env, ("c_new",), VerifyVariant("base", "기본", A), VerifyVariant("twin", "같은 형상", twin)))
    assert app.worker.run_once() == rid
    res = app.verify.result(rid)
    assert (res.counts.planned, res.counts.ok) == (2, 2), res.cells
    combos = {c.variant_id: c.combo.split("@") for c in res.cells}
    assert [combos["base"][0], combos["twin"][0]] == [f"chit_m--{A}", f"chit_m--{twin}"]
    assert combos["base"][1] == combos["twin"][1]
    assert dict(_cell(res, "base", "c_new").metrics) == dict(_cell(res, "twin", "c_new").metrics)


def test_run_service_rejects_verify_mode(env):
    """RunService는 recipe·model_only만 받는다(가상검증은 VerifyService): 아무것도 쓰지 않고 INVALID_INPUT."""
    app = env.app()
    for mode in ("verify", "other"):
        with pytest.raises(MatfitError) as e:
            app.run_service.submit(RunRequest(mode, env.fx.recipe_path))  # type: ignore[arg-type]
        assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues[0].path == "mode"
    assert not (env.root / "runs").exists() and list(app.run_service.list_runs()) == []
    assert app.verify.runs() == ()


def test_unreadable_verify_snapshot_skips_publish(env):
    """고치기 전 `RunService.submit(mode="verify")`가 남긴 실행(verify 모드 RunPlan): worker는 FAILED로 끝내고 after_run
    (사전 승인·발행)은 예외 없이 건너뛴다(`--once`가 traceback 없이 끝난다). 최적화 계획 판독은 INVALID_STATE."""
    app = env.app()
    runs = app.run_service
    files = LocalProjectFiles(env.root)
    req = RunRequest("model_only", env.fx.recipe_path, case_ids=("b_front",))
    recipe, sha, profile, plan = runs._compile(req)                       # noqa: SLF001
    plan = replace(plan, mode="verify")
    rid = "run-20261215T000000Z-abc123"
    write_snapshot(files, rid, recipe=recipe, recipe_sha256=sha, recipe_path=req.recipe_path, profile=profile,
                   project=app.project_service.load(), plan=plan, mode="verify", case_ids=req.case_ids,
                   parent_run_id=None, created_utc="2026-12-15T00:00:00Z")
    app.worker.store.create_run(rid, plan.plan_hash(), "fp", None)
    assert app.worker.run_once() == rid
    st = runs.status(rid)
    assert st.status == RunStatus.FAILED and st.error_code == str(ErrorCode.INVALID_INPUT)
    for call in (lambda: load_plan(files, app.registry, None, rid, plan.plan_hash()),
                 lambda: app.publish_service.publish(rid),
                 lambda: app.approval_service.evaluate_preauthorization(rid)):
        with pytest.raises(MatfitError) as e:
            call()
        assert e.value.code == ErrorCode.INVALID_STATE
    assert not (env.root / "runs" / rid / "publish").exists()
    # 정상 verify 실행도 계획 파일이 없으면 발행만 건너뛴다(manifest mode)
    ok = app.verify.submit(_study(env, ("b_front",), VerifyVariant("base", "기본", A)))
    app.worker.run_once()
    (env.root / "runs" / ok / "snapshot" / "plan.json").unlink()
    with pytest.raises(MatfitError) as e:
        app.publish_service.publish(ok)
    assert e.value.code == ErrorCode.INVALID_STATE


# ---------------------------------------------------------------- 13. 바이트 불변

# main 3c9d7c9에서 계산한 동결 계획 해시(이 PR 전후 같아야 한다). CHIT 3개는 이슈 88(충격 자동 종료 시간 1.5배 창,
# CHIT 템플릿 목적함수 impact_curve_damage_v2)로 다시 쟀다: 창 배율 1.0·v1로 되돌리면 main 값과 같다.
# 단계 18 D3b: 옛 레시피 API가 없어 v1 템플릿 모양을 만들 수 없다 — chit_recipe·chit_model_only는 v2 템플릿(조합
# chit_rear_comp--pkg_pop, 조건 케이스)으로 D3b 전 커밋(c036b2e)에서 쟀다. v1 모양과 v2 템플릿의 덱 같음은
# test_v1_migration_decks가 본다. std·combo 값은 그대로.
# 2026-12-21: CHIT PCB 기본 물성 Al → PCB 대표값(DEFAULT_PCB_ELASTIC)으로 chit_recipe·chit_model_only·combo 값을 다시 쟀다.
# 2026-12-29: 시험기 밑면 구속(`RigInterface.base_fix`, rig_fixed.k의 *BOUNDARY_SPC_NODE)으로 같은 세 값을 다시 쟀다. 구속을 빼면 앞의 값이 나온다.
# 같은 날 밑면 절점을 세트로 묶으면서(*BOUNDARY_SPC_SET, `RigInterface.base_sets`) 같은 세 값을 한 번 더 쟀다.
# 2026-12-30: 동시 해석 칸 바로 채우기(단계 36, `StagePlan.fill_slots` — 계획에 batch_size가 없는 피팅 단계 = True)로
# std_recipe·chit_recipe를 다시 쟀다(model_only는 피팅 단계가 없어 그대로). fill_slots를 False로 두면 앞의 값
# (std 963f68a4…, chit 9e350254…)이 나온다.
MAIN_PLAN_HASHES = {
    "std_recipe": "a3350490db17076256c22b251e76e539680a2cd76f0c9745dbc0da924204f407",
    "std_model_only": "c9797ddf4964c64446171fc19fd81de210b234c63687e16b85ffb89d889105d0",
    "chit_recipe": "c8398c3ae479e7bab2992072468905c15e32a92977c5ae8e995eb54fbcd5003e",
    "chit_model_only": "9a3c32fe693e472e111e899c0181c734d0c94fea56131c4b6ea7393752118a7e",
    "combo_model_only": "74036bd5244392a86059fa61dd06d5721d449332a420ee4311c0a4c776ac9a33",
}


# 동결 해시에는 시험용 합성 데이터(Mock 충격 곡선, sin·exp)의 내용 해시인 dataset_id가 들어간다. 그 곡선의 끝자리가
# Windows numpy에서는 달라(12-24 CI에서 계획 구성요소를 비교해 dataset_id만 다름을 확인) Windows에서는 같은 해시가 나올 수 없다.
# 코드 변경을 잡는 시험이므로 Linux CI에서 돈다.
@pytest.mark.skipif(sys.platform == "win32", reason="합성 충격 곡선의 부동소수 끝자리가 Windows numpy에서 달라 dataset_id가 다름")
def test_optimization_plan_hashes_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr("ap_pkg_matfit.application.recipe_compiler.APP_BUILD", "0.1.0")   # 해시를 잰 때의 버전
    out = {}
    fx = make_project(tmp_path / "a", n_cases=2, budgets=(4, 3))
    runs = fx.app().run_service
    out["std_recipe"] = runs._compile(RunRequest("recipe", fx.recipe_path))[3].plan_hash()          # noqa: SLF001
    out["std_model_only"] = runs._compile(RunRequest("model_only", fx.recipe_path))[3].plan_hash()  # noqa: SLF001
    cx = make_chit_project(tmp_path / "c", datasets=True)            # 동결 해시는 v2 템플릿 기준(D3b)
    app = cx.app()
    runs = app.run_service
    out["chit_recipe"] = runs._compile(RunRequest("recipe", cx.recipe_path))[3].plan_hash()          # noqa: SLF001
    out["chit_model_only"] = runs._compile(RunRequest("model_only", cx.recipe_path))[3].plan_hash()  # noqa: SLF001
    ps = app.project_service
    ps.update_package(PKG_B)
    m = ps.load()
    ps.save(replace(m, specimens=m.specimens + (Specimen("spec_b", B),)))
    app.bend_recipes.save_method(BendMethod("bend_m", "bending.3point@1", "jig.3pt.std@1", (), "aligned_hexa_v1",
                                            (BendMethodCondition("front", "front"),
                                             BendMethodCondition("rear", "rear")), (A, B)))
    app.rig_recipes.save_method(app.rig_recipes.new_method("chit_m", "chit_standin", "compression", "rear",
                                                           applies_to=(A, B)))
    ps.add_case(CaseSpec("b_front", "spec_pop", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", BEND,
                         condition_id="bend_m:front"), join_stages=False)
    ps.add_case(CaseSpec("c_new", "spec_pop", "impact.chit@1", "jig.chit@1", "rear", None, "fit", CHIT_LOAD,
                         condition_id="chit_m"), join_stages=False)
    app.recipe_links.confirm_combos("bend", "bend_m", [A])
    app.recipe_links.confirm_combos("rig", "chit_m", [A])
    out["combo_model_only"] = runs._compile(RunRequest("model_only", cx.recipe_path,                # noqa: SLF001
                                                       case_ids=("b_front", "c_new")))[3].plan_hash()
    assert out == MAIN_PLAN_HASHES


def _deck_files(root: Path, rel: str) -> dict[str, bytes]:
    d = root / rel
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def test_base_variant_decks_equal_model_only_decks(env):
    """"기본" 설계안의 굽힘·CHIT 칸 덱(LS-DYNA 덱 빌더, main + includes) = 같은 PKG·케이스 model_only 덱."""
    app = env.app()
    files = LocalProjectFiles(env.root)
    rid = app.verify.submit(_study(env, ("b_front", "c_new"), VerifyVariant("base", "기본", A)))
    vplan = load_verify_plan(files, rid, app.worker.store.load(rid).plan_hash)
    reqs, _built, failed = build_cells(vplan, app.registry, files, rid, lambda *a: None)
    assert failed == [] and len(reqs) == 2
    mplan = app.run_service.compile_models(env.fx.recipe_path, ("b_front", "c_new"))
    builder = ModelBuilder(app.registry, mplan.package, mplan.mesh, mplan.link_snapshots(),
                           package_mesh=package_mesh_loader(files))
    model = app.registry.get("material", mplan.material_model_ref)
    cctx = _mid_card_context(mplan.profile.solver_ref, mplan.package)
    dyna = LsDynaDeckBuilder(files, Mat024ErosionEncoder())
    for st, req in zip(mplan.stages, reqs):
        b = builder.build(st.cases[0])
        assert b.model_id == req.model.model_id and b.fingerprint == req.model.fingerprint
        mat = with_raw_cards(model.resolve(mplan.baseline, mplan.material_modes, material_rate(b.case.test_id)),
                             mplan.raw_cards)
        sc_m = SimulationCase(b.model_id, b.case, b.setup, b.geometry, b.mesh, mat, builder.card_context(cctx, b.case))
        sc_v = replace(simulation_case(req), job_id=b.model_id)
        assert sc_v.input_fingerprint() == sc_m.input_fingerprint()
        dyna.build(sc_m, b.setup.output_request, WorkspaceRef(f"cmp/m_{b.case.case_id}"))
        dyna.build(sc_v, req.model.setup.output_request, WorkspaceRef(f"cmp/v_{b.case.case_id}"))
        got_m, got_v = _deck_files(env.root, f"cmp/m_{b.case.case_id}"), _deck_files(env.root, f"cmp/v_{b.case.case_id}")
        assert got_m and got_m == got_v, b.case.case_id
