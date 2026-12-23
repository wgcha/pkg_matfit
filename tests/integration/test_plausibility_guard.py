"""단계 22 K1 물리 타당성 가드(§5.5·§5.6): Mock 실행 + 합성 사용자 카탈로그.

- 1 Wave 자동 Lock Stage가 주의 → 멈춤(`StageRow.guard_lock`), 사람 확정 이유 필수, `agent:` 검토자 거부.
- 비물리 → 확정 거부, 사용자 카탈로그에서 한계를 이유·출처와 함께 넓히면 주의로 바뀌고 확정 가능.
- 마지막 Wave는 멈추지 않음, 승인 이유 필수, 비물리 승인 거부, 사전 승인 보류, 발행에 material.k 없음 + 경고.
- 판정 파일을 손으로 고쳐도 우회되지 않음, 분류를 지워도 계획 분류로 판정.
값은 모두 합성(사용자 층 family·한계는 시험용)."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
import yaml

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.knowledge_service import GUARD_NOTE_REQUIRED, PLAUSIBILITY_FILE, UNPHYSICAL_GUIDE
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import user_settings_dir
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.knowledge.plausibility import Grade, verdict_lines
from ap_pkg_matfit.domain.materials import ParameterSet
from tests.fixtures.approval_helpers import decision, make_preauthorized
from tests.fixtures.make_project import BASELINE, TRUE_PARAMS, make_project, submit_and_run

BUDGETS = (4, 3)
SRC = {"syn_src": {"kind": "internal_test", "note": "합성 시험 출처"}}
# emc.static_e 탐색 상자 [1.5e4, 2.5e4] → 이 family의 범위 밖·한계 안 = 주의
SYN_MOLD = {"polymer.local_syn_mold": {
    "label_ko": "합성 몰드", "aliases": ["syn_mold_x"],
    "params": {"static_e": {"typical": 4.0e4, "range": [3.5e4, 4.5e4], "limit": [1.0e4, 1.0e5],
                            "limit_basis": "source", "src": ["syn_src"]}}}}
# die.static_e 탐색 상자 [1.0e5, 1.6e5] → 이 family의 한계 밖 = 비물리
SYN_DIE = {"semiconductor.local_syn_die": {
    "label_ko": "합성 다이", "aliases": ["syn_die_x"],
    "params": {"static_e": {"typical": 2.1e5, "range": [2.0e5, 2.2e5], "limit": [1.9e5, 3.0e5],
                            "limit_basis": "source", "src": ["syn_src"]}}}}


def _user_catalog(families: dict | None = None, overrides: dict | None = None) -> Path:
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    data: dict = {"schema": 1, "units": "ton-mm-s", "sources": SRC}
    if families:
        data["families"] = families
    if overrides:
        data["overrides"] = overrides
    p = d / "catalog.local.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return p


def _run_dir(fx, rid: str) -> Path:
    return fx.root / "runs" / rid


def _record(fx, rid: str, stage: str) -> dict:
    sub = "stage1" if stage == "static_fit" else "stage2"
    return json.loads((_run_dir(fx, rid) / "results" / sub / PLAUSIBILITY_FILE).read_bytes())


def _await(fx, app):
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == rid
    return rid


def _err(fn) -> MatfitError:
    with pytest.raises(MatfitError) as e:
        fn()
    return e.value


# ---------------------------------------------------------------- 주의: 멈춤·사람 확정·마지막 Wave·승인·발행

def test_caution_auto_lock_pauses_for_human_note_then_last_wave_runs_through(tmp_path):
    fx = make_project(tmp_path / "c", n_cases=1, budgets=BUDGETS)
    _user_catalog(SYN_MOLD)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rid = _await(fx, app)
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    plan = json.loads((_run_dir(fx, rid) / "snapshot/plan.json").read_bytes())["plan"]
    assert plan["knowledge"]["families"] == [{"material": "emc", "family_id": "polymer.local_syn_mold"}]
    rec = _record(fx, rid, "static_fit")
    assert rec["basis"] == "plan" and rec["worst"] == "caution" and rec["lock_mode"] == "manual_by_guard"
    assert rec["plan_lock"] == "auto" and "die.static_e" not in json.dumps(rec["findings"])
    assert [f["key"] for f in rec["findings"]] == ["emc.static_e"]
    ev = [e.detail for e in app.run_service.events(rid, 0) if e.message_code == MessageCode.PLAUSIBILITY_CHECKED]
    assert ev == ["worst=caution findings=1 lock=manual_by_guard"]
    rows = {r.stage_id: r for r in app.run_service.stage_table(rid)}
    assert rows["static_fit"].guard_lock and not rows["impact_fit"].guard_lock
    assert rows["static_fit"].lock_confirmation == "auto"
    # 에이전트는 주의 이상을 확정할 수 없다, 사람은 이유가 필요하다
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_fit", "agent:bot", "이유"))
    assert e.code == ErrorCode.APPROVAL_DENIED and dict(e.detail)["reason"] == "PLAUSIBILITY_HUMAN_ONLY"
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_fit", "kim", "  "))
    assert e.code == ErrorCode.INVALID_INPUT and e.message == GUARD_NOTE_REQUIRED
    assert [i.path for i in e.issues] == ["note"]
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    # 분류를 지워도 계획 분류로 판정한다
    app.project_service.set_material_families({})
    assert app.run_service.lock_verdict(rid, "static_fit").worst == Grade.CAUTION
    summ = app.run_service.confirm_lock(rid, "static_fit", "kim", "합성 시험: 값 확인")
    assert summ.status == RunStatus.QUEUED
    conf = json.loads((_run_dir(fx, rid) / "locks/static_fit.confirmed.json").read_bytes())
    assert conf["plausibility"]["worst"] == "caution" and conf["plausibility"]["keys"] == ["caution:emc.static_e"]
    assert conf["plausibility"]["limit_layers"] == ["user"]
    # 마지막 Wave(Lock 없음)는 멈추지 않는다
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    rec2 = _record(fx, rid, "impact_fit")
    assert rec2["plan_lock"] == "none" and rec2["lock_mode"] == "auto" and rec2["worst"] == "caution"
    # 승인: 이유 필수, 결정에 판정 키
    e = _err(lambda: app.approval_service.record(rid, decision(app, rid, "approved", fx.clock, reason="")))
    assert e.code == ErrorCode.INVALID_INPUT and [i.path for i in e.issues] == ["reason"]
    e = _err(lambda: app.approval_service.record(
        rid, decision(app, rid, "approved", fx.clock, reviewer="agent:bot", reason="")))
    assert e.code == ErrorCode.INVALID_INPUT
    ok = app.approval_service.record(rid, decision(app, rid, "approved", fx.clock, reason="합성 검토"))
    assert ok.plausibility == ("caution:emc.static_e",)
    assert any(w.startswith("물리 타당성 주의") for w in ok.warnings)
    m = app.publish_service.publish(rid)
    pub = _run_dir(fx, rid) / "publish"
    assert m.status_label == "approved" and (pub / "material.k").is_file()     # 주의는 발행을 막지 않는다
    html = (pub / "report.html").read_text(encoding="utf-8")
    assert "물리 타당성" in html and "물리 타당성: 주의(문헌 범위 밖) · emc.static_e" in html
    assert "판정 못 함(종류 미지정) 1" in html                                                   # die는 분류 안 됨


def test_hand_edited_record_does_not_bypass_confirmation(tmp_path):
    fx = make_project(tmp_path / "h", n_cases=1, budgets=BUDGETS)
    _user_catalog(SYN_MOLD)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rid = _await(fx, app)
    p = _run_dir(fx, rid) / "results/stage1" / PLAUSIBILITY_FILE
    rec = json.loads(p.read_bytes())
    rec.update(worst="ok", lock_mode="auto", findings=[])
    p.write_text(json.dumps(rec), encoding="utf-8")
    # 실행 자료로 다시 판정하므로 확정 줄도 남는다(fail closed)
    assert {r.stage_id: r for r in app.run_service.stage_table(rid)}["static_fit"].guard_lock
    assert app.worker.run_once() is None                                     # 대기 상태는 그대로
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_fit", "kim", ""))
    assert e.code == ErrorCode.INVALID_INPUT and e.message == GUARD_NOTE_REQUIRED
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_fit", "agent:bot", "이유"))
    assert e.code == ErrorCode.APPROVAL_DENIED
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK


# ---------------------------------------------------------------- 비물리: 확정 거부 → 사용자 카탈로그로 넓힘

def _unphysical_project(tmp_path):
    """emc 정답·기준값 1.0e5(EMC 기본 카탈로그 한계 60000 밖), 사용자 절대 한계를 넓게 → 탐색은 되지만 판정은 비물리."""
    truth = dict(TRUE_PARAMS, **{"emc.static_e": 1.0e5, "emc.dynamic_e": 1.1e5})
    fx = make_project(tmp_path / "u", true_params=truth, n_cases=1, budgets=BUDGETS)
    ps = fx.app().project_service
    m = ps.load()
    wide = {"emc.static_e": (8.0e4, 1.25e5), "emc.dynamic_e": (8.0e4, 1.5e5)}
    ps.save(dataclasses.replace(
        m, baseline=ParameterSet.of(dict(BASELINE, **{"emc.static_e": 1.0e5})),
        search_bounds=tuple((k, *wide[k]) if k in wide else (k, lo, hi) for k, lo, hi in m.search_bounds)))
    ps.set_search_limits([("emc.static_e", 1.0e4, 3.0e5)])
    return fx


def test_unphysical_lock_denied_until_user_catalog_widens_limit(tmp_path):
    fx = _unphysical_project(tmp_path)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.emc"})
    rid = _await(fx, app)
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    plan = json.loads((_run_dir(fx, rid) / "snapshot/plan.json").read_bytes())["plan"]
    sp = next(s["search"] for s in plan["stages"] if s["stage_id"] == "static_fit")
    i = sp["keys"].index("emc.static_e")
    assert (sp["hard_lower"][i], sp["hard_upper"][i]) == (1.0e4, 3.0e5)          # 사용자 한계가 탐색을 넓힘
    rec = _record(fx, rid, "static_fit")
    assert rec["worst"] == "unphysical" and rec["lock_mode"] == "manual_by_guard"
    f = next(x for x in rec["findings"] if x["key"] == "emc.static_e")
    assert tuple(f["limit"]) == (5500.0, 60000.0) and f["limit_layer"] == "builtin"   # 판정은 카탈로그 한계
    assert f["limit_basis"] == ["rule", "rule"]                  # 규칙 한계(범위 ÷2·×2)라는 표시가 남는다
    assert "· 규칙 한계): 물리적으로 불가능" in " ".join(verdict_lines(app.run_service.lock_verdict(rid, "static_fit")))
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_fit", "kim", "값이 맞다"))
    assert e.code == ErrorCode.APPROVAL_DENIED and dict(e.detail)["reason"] == "PLAUSIBILITY"
    assert UNPHYSICAL_GUIDE in e.message
    # 이유·출처 없는 한계 변경은 층 전체가 무시된다
    _user_catalog(overrides={"polymer.emc": {"params": {"static_e": {"limit": [5500, 2.0e5]}}}})
    assert app.run_service.lock_verdict(rid, "static_fit").worst == Grade.UNPHYSICAL
    # 이유·출처와 함께 넓히면 주의(범위 밖·한계 안) → 이유를 적어 확정
    _user_catalog(overrides={"polymer.emc": {"params": {"static_e": {
        "limit": [5500, 2.0e5], "reason": "합성 시험: 한계 넓힘", "src": ["syn_src"]}}}})
    v = app.run_service.lock_verdict(rid, "static_fit")
    assert v.worst == Grade.CAUTION
    f = next(x for x in v.findings if x.key == "emc.static_e")
    assert f.limit_layer == "user" and f.limit_src == ("syn_src",) and f.limit_reason == "합성 시험: 한계 넓힘"
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_fit", "kim", ""))
    assert e.code == ErrorCode.INVALID_INPUT
    assert app.run_service.confirm_lock(rid, "static_fit", "kim", "합성 확인").status == RunStatus.QUEUED
    conf = json.loads((_run_dir(fx, rid) / "locks/static_fit.confirmed.json").read_bytes())
    assert conf["plausibility"]["limit_layers"] == ["builtin", "user"]      # emc 다른 키는 기본 한계
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    rep = app.knowledge.report(rid)
    assert rep.verdict.worst == Grade.CAUTION
    assert "static_fit 실행 때: 물리적으로 불가능 → 지금: 주의(문헌 범위 밖)(내 참고값표 한계 변경)" in rep.changes
    html = (_run_dir(fx, rid) / "publish/report.html").read_text(encoding="utf-8")
    assert "(내 참고값표: syn_src)</td>" in html                    # 사용자 한계(출처 기반): 표시 없음
    assert "(기본 참고값표: chuang2022_strip_warpage, chuang2023_fowlp_emc, rule_half_double, " \
           "rule_poisson_isotropic) · 규칙 한계</td>" in html            # emc.nu: 기본 규칙 한계


# ---------------------------------------------------------------- 마지막 Wave·실행 뒤 분류: 승인·발행 차단

def test_unphysical_after_run_blocks_approval_and_card(tmp_path):
    fx = make_project(tmp_path / "p", n_cases=1, budgets=BUDGETS)
    app = fx.app()
    rid = submit_and_run(app, fx.recipe_path)
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert not (_run_dir(fx, rid) / "results/stage1" / PLAUSIBILITY_FILE).exists()   # 계획 근거 없음 → 파일 없음
    pub = _run_dir(fx, rid) / "publish"
    assert "물리 타당성" not in (pub / "report.html").read_text(encoding="utf-8")
    app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    assert app.publish_service.publish(rid).status_label == "approved" and (pub / "material.k").is_file()
    # 승인 뒤 분류·카탈로그 → 지금 근거로 비물리: 카드 제거, 승인 물성은 그대로, 경고
    _user_catalog(SYN_DIE)
    app.project_service.set_material_families({"die": "semiconductor.local_syn_die"})
    m = app.publish_service.publish(rid)
    assert m.status_label == "review" and not (pub / "material.k").exists()
    assert (pub / "approved_material.json").is_file()
    html = (pub / "report.html").read_text(encoding="utf-8")
    assert "물리 타당성: material.k를 만들지 않음" in html and "물리 타당성: 물리적으로 불가능 · die.static_e" in html
    # 비물리 승인 거부, 보류·반려는 된다
    e = _err(lambda: app.approval_service.record(rid, decision(app, rid, "approved", fx.clock)))
    assert e.code == ErrorCode.APPROVAL_DENIED and dict(e.detail)["reason"] == "PLAUSIBILITY"
    held = app.approval_service.record(rid, decision(app, rid, "held", fx.clock, reason="합성 보류"))
    assert held.verdict == "held" and held.plausibility == ("unphysical:die.static_e",)


def test_preauthorized_caution_is_held(tmp_path):
    fx = make_project(tmp_path / "a", n_cases=1, budgets=BUDGETS, parallel_impact=True)
    make_preauthorized(fx)
    _user_catalog(SYN_MOLD)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rid = submit_and_run(app, fx.recipe_path)        # Wave 하나 → 마지막 Wave라 멈추지 않는다
    st = app.run_service.status(rid)
    assert st.status == RunStatus.SUCCEEDED and st.approval_state == "held"
    pub = _run_dir(fx, rid) / "publish"
    assert not (pub / "material.k").exists()
    last_id = json.loads((pub / "reviews/index.json").read_bytes())["decisions"][-1]
    last = json.loads((pub / "reviews" / f"{last_id}.json").read_bytes())
    assert last["verdict"] == "held" and last["mode"] == "preauthorized"
    assert "물리 타당성 주의 — 사람 승인 필요" in last["reason"]
    assert "물리 타당성 주의 — 사람 승인 필요" in last["warnings"]


def test_unclassified_project_has_no_guard_and_no_section(tmp_path):
    fx = make_project(tmp_path / "n", n_cases=1, budgets=BUDGETS, lock_confirmation="manual")
    app = fx.app()
    rid = _await(fx, app)
    assert app.run_service.lock_verdict(rid, "static_fit") is None
    assert not any(e.message_code == MessageCode.PLAUSIBILITY_CHECKED for e in app.run_service.events(rid, 0))
    assert app.run_service.confirm_lock(rid, "static_fit", "agent:bot", "").status == RunStatus.QUEUED
    assert app.worker.run_once() == rid
    assert app.knowledge.report(rid) is None and app.approval_service.plausibility(rid) is None


# ---------------------------------------------------------------- K1 수정: 같은 Wave의 다른 Lock Stage 확정이 guard를 건너뛰지 않음

# 첫 Wave에 Lock Stage 둘: static_die(plan manual, die 미분류) ∥ static_emc(auto, emc 주의 → manual_by_guard)
TWO_LOCK_RECIPE = """schema_version: 1
id: standard_2stage
revision: 1
seed: 7
execution_profile: mock_test
project_inputs:
  package: pkg_a
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: static_die
    test: bending.3point@1
    cases: [bend_a_front]
    material_keys: [die.static_e]
    optimizer: {id: lhs_search@1, max_evaluations: 4}
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
    outputs: {lock: die_props}
    lock_confirmation: manual
  - id: static_emc
    test: bending.3point@1
    cases: [bend_a_front]
    parallel: true
    material_keys: [emc.static_e]
    optimizer: {id: lhs_search@1, max_evaluations: 4}
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
    outputs: {lock: emc_props}
  - id: impact_fit
    test: impact.compact@1
    cases: [impact_a_30]
    lock_from: static_emc.emc_props
    material_keys: [emc.dynamic_e]
    optimizer: {id: lhs_search@1, max_evaluations: 3}
    objective: impact_curve_damage_v1
    gate: {policy: stop, profile: impact_qualification_v1}
publish:
  approval_mode: manual
  outputs: [html, csv]
  retention_profile: keep_best_and_failed
"""


@pytest.mark.parametrize("tamper", ["edited", "unreadable", "not_object", "missing"])
def test_broken_guard_record_does_not_let_other_lock_confirmation_requeue(tmp_path, tamper):
    from ap_pkg_matfit.application.pipeline import guard_lock_stages
    fx = make_project(tmp_path / "w", n_cases=1, budgets=BUDGETS)
    (fx.root / fx.recipe_path).write_text(TWO_LOCK_RECIPE, encoding="utf-8")
    _user_catalog(SYN_MOLD)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rid = _await(fx, app)
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    rows = {r.stage_id: r for r in app.run_service.stage_table(rid)}
    assert rows["static_die"].lock_confirmation == "manual" and rows["static_emc"].guard_lock
    p = _run_dir(fx, rid) / "results/stage2" / PLAUSIBILITY_FILE
    assert json.loads(p.read_bytes())["stage_id"] == "static_emc"
    if tamper == "edited":                      # 읽을 수 있고 앞뒤도 맞게 고침 → 실행 자료로 다시 판정해야 잡힌다
        rec = json.loads(p.read_bytes())
        rec.update(worst="ok", lock_mode="auto", findings=[])
        p.write_text(json.dumps(rec), encoding="utf-8")
    elif tamper == "unreadable":
        p.write_bytes(b"\x00{not json")
    elif tamper == "not_object":
        p.write_text("[]", encoding="utf-8")
    else:
        p.unlink()
    if tamper != "edited":                      # 판정 파일만 보는 파이프라인 대기 판단도 확정 필요로 본다
        plan = app.run_service._frozen_plan(rid)
        assert [s.stage_id for s in guard_lock_stages(app.run_service._files, rid, plan, 0)] == ["static_emc"]
    assert {r.stage_id: r for r in app.run_service.stage_table(rid)}["static_emc"].guard_lock
    # 다른 Lock Stage(manual)를 확정해도 다시 큐에 넣지 않는다 — guard Stage가 확정 없이 지나가지 않음
    assert app.run_service.confirm_lock(rid, "static_die", "kim", "").status == RunStatus.AWAITING_LOCK
    assert app.worker.run_once() is None
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_emc", "kim", ""))
    assert e.code == ErrorCode.INVALID_INPUT and e.message == GUARD_NOTE_REQUIRED
    assert app.run_service.confirm_lock(rid, "static_emc", "kim", "합성 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED


# ---------------------------------------------------------------- 재검증 D4: Stage 끝 체크포인트 뒤·대기 커밋 전에 죽은 실행

class _CrashBeforeAwait(RuntimeError):
    pass


@pytest.mark.parametrize("tamper", ["untouched", "edited", "missing"])
def test_crash_before_awaiting_lock_then_tampered_record_does_not_skip_confirmation(tmp_path, monkeypatch, tamper):
    """재현: stage_done 체크포인트 뒤 awaiting_lock 커밋 전에 죽어 INTERRUPTED → 판정 파일을 `worst: ok, lock_mode: auto,
    findings: []`로 고치고(또는 지우고) 재개 → 파이프라인은 판정 파일만 보지 않고 실행 자료로 다시 판정해 확정 기록 없이는
    awaiting_lock에 멈춘다. 사람 확정(이유) 뒤에는 그대로 끝까지 간다."""
    from ap_pkg_matfit.application.pipeline import RunExecutor
    fx = make_project(tmp_path / "k", n_cases=1, budgets=BUDGETS)
    _user_catalog(SYN_MOLD)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))

    def crash(self, *_a, **_k):
        raise _CrashBeforeAwait("awaiting_lock 커밋 전 중단(합성)")

    with monkeypatch.context() as m:
        m.setattr(RunExecutor, "_await_lock", crash)
        with pytest.raises(_CrashBeforeAwait):
            app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.INTERRUPTED
    p = _run_dir(fx, rid) / "results/stage1" / PLAUSIBILITY_FILE
    rec = json.loads(p.read_bytes())
    assert rec["worst"] == "caution" and rec["lock_mode"] == "manual_by_guard"
    if tamper == "edited":
        rec.update(worst="ok", lock_mode="auto", findings=[])
        p.write_text(json.dumps(rec), encoding="utf-8")
    elif tamper == "missing":
        p.unlink()
    app = fx.app()
    app.run_service.resume(rid)
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    conf = _run_dir(fx, rid) / "locks/static_fit.confirmed.json"
    assert not conf.exists() and not (_run_dir(fx, rid) / "results/frozen_result.json").exists()
    ev = [e for e in app.run_service.events(rid, 0) if e.message_code == MessageCode.LOCK_AWAITING]
    assert [e.stage_id for e in ev] == ["static_fit"]
    assert {r.stage_id: r for r in app.run_service.stage_table(rid)}["static_fit"].guard_lock
    assert app.worker.run_once() is None                                     # 대기 상태는 그대로
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_fit", "kim", ""))
    assert e.code == ErrorCode.INVALID_INPUT and e.message == GUARD_NOTE_REQUIRED
    assert app.run_service.confirm_lock(rid, "static_fit", "kim", "합성 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert conf.exists()


# emc.static_e 탐색 상자 [1.5e4, 2.5e4]를 범위 안에 넉넉히 담는 family → 정상 판정
SYN_MOLD_OK = {"polymer.local_syn_mold_ok": {
    "label_ko": "합성 몰드(정상)", "aliases": ["syn_mold_ok"],
    "params": {"static_e": {"typical": 2.0e4, "range": [1.0e4, 3.0e4], "limit": [5.0e3, 1.0e5],
                            "limit_basis": "source", "src": ["syn_src"]}}}}


def test_auto_lock_with_plausible_values_runs_through_without_confirmation(tmp_path):
    """정상 경로: 계획 근거가 있고 판정이 주의 미만이면 파이프라인의 다시 판정도 auto — 확정 없이 다음 Wave로 간다."""
    fx = make_project(tmp_path / "ok", n_cases=1, budgets=BUDGETS)
    _user_catalog(SYN_MOLD_OK)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold_ok"})
    rid = _await(fx, app)
    rec = _record(fx, rid, "static_fit")
    assert rec["plan_lock"] == "auto" and rec["lock_mode"] == "auto"
    assert rec["worst"] in ("ok", "unclassified")
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert not (_run_dir(fx, rid) / "locks/static_fit.confirmed.json").exists()
    assert not [e for e in app.run_service.events(rid, 0) if e.message_code == MessageCode.LOCK_AWAITING]


# ---------------------------------------------------------------- 재검증 2차: 프로젝트 Lock 읽기 일치·대기 안전망·확정 기록

# 첫 Wave: dyn_first(auto, 프로젝트 Lock을 받음) [∥ man_die(manual)], 다음 Wave: bend_after(Lock 없음)
PROJECT_LOCK_RECIPE = """schema_version: 1
id: r2
revision: 1
seed: 7
execution_profile: mock_test
project_inputs:
  package: pkg_a
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: dyn_first
    test: impact.compact@1
    cases: [impact_a_30]
    lock_from: project:locks/static.json#sha256={sha}
    material_keys: [emc.dynamic_e]
    optimizer: {{id: lhs_search@1, max_evaluations: 3}}
    objective: impact_curve_damage_v1
    gate: {{policy: stop, profile: impact_qualification_v1}}
    outputs: {{lock: dyn_props}}
{manual}  - id: bend_after
    test: bending.3point@1
    cases: [bend_a_front]
    material_keys: [die.static_e]
    optimizer: {{id: lhs_search@1, max_evaluations: 3}}
    objective: bending_stiffness_v1
    gate: {{policy: stop, profile: bending_qualification_v1}}
publish:
  approval_mode: manual
  outputs: [html, csv]
  retention_profile: keep_best_and_failed
"""
MANUAL_SAME_WAVE = """  - id: man_die
    test: bending.3point@1
    cases: [bend_a_front]
    parallel: true
    material_keys: [die.static_e]
    optimizer: {id: lhs_search@1, max_evaluations: 3}
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
    outputs: {lock: die_props}
    lock_confirmation: manual
"""
PROJECT_LOCK_PATH = "recipes/r2.yaml"


def project_lock_setup(fx, app, *, manual_wait: bool) -> Path:
    """c2·c3 재현 준비(합성): 정상 family로 첫 실행을 끝까지 → 그 Lock을 `locks/static.json`으로 → 그 Lock을
    `lock_from: project:…#sha256=`로 받는 레시피(`manual_wait`면 같은 Wave에 manual Stage). 반환 = Lock 파일 경로."""
    import hashlib
    import shutil
    _user_catalog(SYN_MOLD_OK)
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold_ok"})
    rid_a = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == rid_a and app.run_service.status(rid_a).status == RunStatus.SUCCEEDED
    lp = fx.root / "locks/static.json"
    lp.parent.mkdir(exist_ok=True)
    shutil.copy(_run_dir(fx, rid_a) / "results/stage1/locked_material.json", lp)
    sha = hashlib.sha256(lp.read_bytes()).hexdigest()
    (fx.root / PROJECT_LOCK_PATH).write_text(
        PROJECT_LOCK_RECIPE.format(sha=sha, manual=MANUAL_SAME_WAVE if manual_wait else ""), encoding="utf-8")
    return lp


def resave_lock(lp: Path) -> None:
    """같은 값, 다른 바이트(들여쓰기)로 다시 저장 → 계획의 sha와 달라짐."""
    lp.write_text(json.dumps(json.loads(lp.read_bytes()), indent=2, ensure_ascii=False), encoding="utf-8")


def _lock_rows(app, rid) -> list[str]:
    return sorted(r.stage_id for r in app.run_service.stage_table(rid)
                  if r.kind == "fit" and (r.lock_confirmation == "manual" or r.guard_lock))


def _awaited(app, rid) -> list[str]:
    return [e.stage_id for e in app.run_service.events(rid, 0) if e.message_code == MessageCode.LOCK_AWAITING]


def test_project_lock_resaved_while_waiting_on_manual_stage_does_not_loop(tmp_path):
    """재검증 D-1 c3: 같은 Wave의 manual Stage를 기다리는 동안 받은 프로젝트 Lock 파일을 같은 값·다른 바이트로 다시
    저장. 파이프라인 다시 판정은 sha 검사로 "못 읽음 → 확정 필요"; 서비스도 같은 읽기(`read_received_lock`)를 써서 그
    Stage를 확정 줄로 보이고, manual Stage만 확정해서는 다시 큐에 넣지 않는다(예전: 확정 → 큐 → 다시 대기 되풀이).
    판정할 수 없음은 사람 확정 + 이유 필수."""
    fx = make_project(tmp_path / "c3", n_cases=1, budgets=BUDGETS)
    app = fx.app()
    lp = project_lock_setup(fx, app, manual_wait=True)
    rid = app.run_service.submit(RunRequest("recipe", PROJECT_LOCK_PATH))
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    assert _lock_rows(app, rid) == ["man_die"] and _awaited(app, rid) == ["man_die"]
    resave_lock(lp)
    assert _lock_rows(app, rid) == ["dyn_first", "man_die"]
    assert app.run_service.confirm_lock(rid, "man_die", "kim", "").status == RunStatus.AWAITING_LOCK
    assert app.worker.run_once() is None
    why = app.run_service.lock_note_reason(rid, "dyn_first")
    assert why.startswith("물리 타당성을 판정할 수 없습니다") and "locks/static.json" in why
    e = _err(lambda: app.run_service.confirm_lock(rid, "dyn_first", "kim", " "))
    assert e.code == ErrorCode.INVALID_INPUT and [i.path for i in e.issues] == ["note"]
    e = _err(lambda: app.run_service.confirm_lock(rid, "dyn_first", "agent:bot", "이유"))
    assert e.code == ErrorCode.APPROVAL_DENIED and dict(e.detail)["reason"] == "PLAUSIBILITY_HUMAN_ONLY"
    assert app.run_service.confirm_lock(rid, "dyn_first", "kim", "합성: 같은 값 다시 저장").status == RunStatus.QUEUED
    conf = json.loads((_run_dir(fx, rid) / "locks/dyn_first.confirmed.json").read_bytes())
    assert conf["run_id"] == rid and conf["reviewer"] == "kim" and conf["note"]
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert _awaited(app, rid) == ["man_die"]                 # 다시 대기하지 않았다


def test_awaited_stage_stays_confirmable_even_if_service_judgement_diverges(tmp_path, monkeypatch):
    """재검증 D-1 c2 + 안전망: Wave 경계 전에 멈춘 실행의 프로젝트 Lock을 다시 저장 → 재개하면 파이프라인이 auto
    Stage를 기다린다. 서비스 다시 판정이 (합성으로) 어긋나도 LOCK_AWAITING Stage는 확정 줄·확정 대상이고, 이유를 받아
    확정하면 끝까지 간다."""
    from ap_pkg_matfit.application.knowledge_service import KnowledgeService
    from ap_pkg_matfit.application.pipeline import RunExecutor
    fx = make_project(tmp_path / "c2", n_cases=1, budgets=BUDGETS)
    app = fx.app()
    lp = project_lock_setup(fx, app, manual_wait=False)
    rid = app.run_service.submit(RunRequest("recipe", PROJECT_LOCK_PATH))

    def crash(self, *_a, **_k):
        raise _CrashBeforeAwait("Wave 경계에서 중단(합성)")

    with monkeypatch.context() as m:
        m.setattr(RunExecutor, "_unconfirmed_locks", crash)
        with pytest.raises(_CrashBeforeAwait):
            app.worker.run_once()
    assert app.run_service.status(rid).status == RunStatus.INTERRUPTED
    assert _record(fx, rid, "static_fit")["lock_mode"] == "auto"          # stage1 = dyn_first: 실행 때 정상
    resave_lock(lp)
    app = fx.app()
    app.run_service.resume(rid)
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK and _awaited(app, rid) == ["dyn_first"]
    assert _lock_rows(app, rid) == ["dyn_first"]
    monkeypatch.setattr(KnowledgeService, "plan_guard_required", lambda self, *_a, **_k: False)   # 어긋남(합성)
    assert _lock_rows(app, rid) == ["dyn_first"]                 # 파이프라인이 기다리는 Stage는 늘 확정 줄
    e = _err(lambda: app.run_service.confirm_lock(rid, "dyn_first", "kim", ""))
    assert e.code == ErrorCode.INVALID_INPUT and [i.path for i in e.issues] == ["note"]
    assert app.run_service.confirm_lock(rid, "dyn_first", "kim", "합성 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED


def _crash_before_await(app, monkeypatch) -> None:
    from ap_pkg_matfit.application.pipeline import RunExecutor

    def crash(self, *_a, **_k):
        raise _CrashBeforeAwait("awaiting_lock 커밋 전 중단(합성)")

    with monkeypatch.context() as m:
        m.setattr(RunExecutor, "_await_lock", crash)
        with pytest.raises(_CrashBeforeAwait):
            app.worker.run_once()


def _checkpoint_lock(fx, rid: str) -> tuple[str, str, str]:
    cp = sorted((_run_dir(fx, rid) / "checkpoints").glob("*.json"))[-1]
    (out, lid, sha), = json.loads(cp.read_bytes())["locks"]
    return out, lid, sha


@pytest.mark.parametrize("record", ["forged", "no_note", "other_run", "copied"])
def test_forged_or_copied_confirmation_does_not_pass_guard(tmp_path, monkeypatch, record):
    """재검증 D-2: guard Stage(주의)의 확정 기록은 이 실행 run_id·검토자·이유가 있어야 한다. lock_id·sha만 맞춘 위조,
    이유 없는 기록, 다른 run_id, 같은 Lock 내용을 가진 다른 실행의 확정 파일 복사는 재개해도 지나가지 않는다."""
    fx = make_project(tmp_path / "d2", n_cases=1, budgets=BUDGETS)
    _user_catalog(SYN_MOLD)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    other = None
    if record == "copied":
        rid_a = _await(fx, app)
        assert app.run_service.confirm_lock(rid_a, "static_fit", "kim", "A 확인").status == RunStatus.QUEUED
        assert app.worker.run_once() == rid_a and app.run_service.status(rid_a).status == RunStatus.SUCCEEDED
        other = (_run_dir(fx, rid_a) / "locks/static_fit.confirmed.json").read_bytes()
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    _crash_before_await(app, monkeypatch)
    assert app.run_service.status(rid).status == RunStatus.INTERRUPTED
    _out, lid, sha = _checkpoint_lock(fx, rid)
    conf = _run_dir(fx, rid) / "locks/static_fit.confirmed.json"
    conf.parent.mkdir(exist_ok=True)
    full = {"stage_id": "static_fit", "lock_id": lid, "sha256": sha, "reviewer": "kim", "note": "이유",
            "time_utc": "2026-01-01T00:00:00Z", "run_id": rid}
    if record == "forged":
        conf.write_text(json.dumps({"lock_id": lid, "sha256": sha}), encoding="utf-8")
    elif record == "no_note":
        conf.write_text(json.dumps(dict(full, note=" ")), encoding="utf-8")
    elif record == "other_run":
        conf.write_text(json.dumps(dict(full, run_id="run-20260101T000000Z-000000")), encoding="utf-8")
    else:
        assert other is not None
        a = json.loads(other)
        assert (a["lock_id"], a["sha256"]) == (lid, sha)            # 같은 Lock 내용 → 예전엔 복사만으로 지나감
        conf.write_bytes(other)
    app = fx.app()
    app.run_service.resume(rid)
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK and _awaited(app, rid) == ["static_fit"]
    assert app.run_service.confirm_lock(rid, "static_fit", "kim", "합성 확인").status == RunStatus.QUEUED
    assert json.loads(conf.read_bytes())["run_id"] == rid
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED


MANUAL_LOCK = ("    outputs: {lock: static_properties}\n",
               "    outputs: {lock: static_properties}\n    lock_confirmation: manual\n")


@pytest.mark.parametrize("record", ["main_format", "no_reviewer", "other_run"])
def test_old_manual_confirmation_without_run_id_still_passes(tmp_path, record):
    """재검증 D-2 예전 흐름: K1 전 코드가 쓴 manual Lock 확정 기록(run_id 칸 없음, stage_id·검토자는 늘 있음)은 그대로
    받는다 — 예전 코드가 확정·다시 큐에 넣은 실행을 새 worker가 이어 가도 끝까지 간다. 검토자가 없거나 다른 실행
    run_id면 받지 않는다(분류 없는 프로젝트)."""
    fx = make_project(tmp_path / "old", n_cases=1, budgets=BUDGETS)
    rp = fx.root / fx.recipe_path
    rp.write_text(rp.read_text(encoding="utf-8").replace(*MANUAL_LOCK), encoding="utf-8")
    app = fx.app()
    rid = _await(fx, app)
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    _out, lid, sha = _checkpoint_lock(fx, rid)
    body = {"stage_id": "static_fit", "lock_id": lid, "sha256": sha, "reviewer": "kim", "note": "",
            "time_utc": "2026-01-01T00:00:00Z"}
    if record == "no_reviewer":
        body["reviewer"] = ""
    elif record == "other_run":
        body["run_id"] = "run-20260101T000000Z-000000"
    conf = _run_dir(fx, rid) / "locks/static_fit.confirmed.json"
    conf.parent.mkdir(exist_ok=True)
    conf.write_text(json.dumps(body), encoding="utf-8")
    app.run_service._store.requeue(rid)                 # 예전 코드의 confirm_lock이 다시 큐에 넣은 상태
    assert app.worker.run_once() == rid
    want = RunStatus.SUCCEEDED if record == "main_format" else RunStatus.AWAITING_LOCK
    assert app.run_service.status(rid).status == want
    if want == RunStatus.AWAITING_LOCK:                 # 사람 확정(새 기록)으로는 끝까지 간다
        assert app.run_service.confirm_lock(rid, "static_fit", "kim").status == RunStatus.QUEUED
        assert app.worker.run_once() == rid
        assert app.run_service.status(rid).status == RunStatus.SUCCEEDED


def test_continuation_keeps_parent_manual_confirmation_of_carried_stage(tmp_path):
    """추가 탐색(stage17 B): 같은 Wave의 가져온 manual Stage 확정 기록은 부모 실행 run_id로 받는다(다시 묻지 않음)."""
    fx = make_project(tmp_path / "cont", n_cases=1, budgets=BUDGETS)
    (fx.root / fx.recipe_path).write_text(TWO_LOCK_RECIPE, encoding="utf-8")
    _user_catalog(SYN_MOLD_OK)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold_ok"})
    rid = _await(fx, app)
    assert _awaited(app, rid) == ["static_die"]
    assert app.run_service.confirm_lock(rid, "static_die", "kim", "").status == RunStatus.QUEUED
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    cid = app.run_service.continue_run(rid, "static_emc")
    assert app.worker.run_once() == cid
    assert app.run_service.status(cid).status == RunStatus.SUCCEEDED and not _awaited(app, cid)
    assert json.loads((_run_dir(fx, cid) / "locks/static_die.confirmed.json").read_bytes())["run_id"] == rid


# ---------------------------------------------------------------- 최종 검증 지적: 판정 불가 단일 상태·조상 사슬·가져온 guard Stage

def _deny_reason(e: MatfitError) -> str:
    return dict(e.detail).get("reason", "") if e.detail else ""


def _break_causes(fx, rid: str) -> bytes:
    """원인 모으기(`check_stage`)가 예외를 내게 실행 자료를 깨뜨린다(첫 후보 지표 항목이 객체가 아님). 반환 = 원본."""
    p = _run_dir(fx, rid) / "results/stage1/stage_result.json"
    raw = p.read_bytes()
    d = json.loads(raw)
    for c in d.get("candidates") or []:
        for ev in c.get("evaluations") or []:
            ev["metrics"] = [1]
    p.write_text(json.dumps(d), encoding="utf-8")
    return raw


@pytest.mark.parametrize("manual", [False, True], ids=["guard", "manual"])
def test_judge_error_requires_human_note_even_on_manual_stage(tmp_path, manual):
    """판정 오류(`check_stage` 예외)는 받은 Lock을 못 읽음과 같은 "판정 불가": 이유 필수 + 사람만(manual Stage도).
    예전: 판정을 None으로 두고 넘어가 `agent:` 검토자가 이유(manual은 이유도 없이)로 확정 → 다시 큐."""
    from ap_pkg_matfit.application.run_service import UNJUDGED_NOTE
    fx = make_project(tmp_path / "je", n_cases=1, budgets=BUDGETS)
    if manual:
        rp = fx.root / fx.recipe_path
        rp.write_text(rp.read_text(encoding="utf-8").replace(*MANUAL_LOCK), encoding="utf-8")
    _user_catalog(SYN_MOLD)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rid = _await(fx, app)
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    raw = _break_causes(fx, rid)
    with pytest.raises(AttributeError):                  # 판정 계산이 깨짐(원인 모으기)
        app.run_service.lock_verdict(rid, "static_fit")
    assert app.run_service.lock_note_reason(rid, "static_fit").startswith(UNJUDGED_NOTE)
    for note in ("", "에이전트 이유"):
        e = _err(lambda n=note: app.run_service.confirm_lock(rid, "static_fit", "agent:bot", n))
        assert e.code == ErrorCode.APPROVAL_DENIED and _deny_reason(e) == "PLAUSIBILITY_HUMAN_ONLY"
    e = _err(lambda: app.run_service.confirm_lock(rid, "static_fit", "kim", ""))
    assert e.code == ErrorCode.INVALID_INPUT and [i.path for i in e.issues] == ["note"]
    assert not (_run_dir(fx, rid) / "locks/static_fit.confirmed.json").exists()
    assert app.run_service.confirm_lock(rid, "static_fit", "kim", "합성 확인").status == RunStatus.QUEUED
    assert json.loads((_run_dir(fx, rid) / "locks/static_fit.confirmed.json").read_bytes())["reviewer"] == "kim"
    (_run_dir(fx, rid) / "results/stage1/stage_result.json").write_bytes(raw)
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED


def test_plan_guard_rejudge_error_is_unjudged_human_only(tmp_path, monkeypatch):
    """계획 근거 다시 판정(`plan_guard_mode`)이 예외 → 그 auto Lock Stage는 확정 대상 + 판정 불가(이유 필수 + 사람만).
    지금 근거 판정은 정상이어도 `agent:` 검토자로는 확정되지 않는다(예전: guard 이유만 요구 → 에이전트 확정 → 다시 큐)."""
    from ap_pkg_matfit.application import knowledge_service as ks
    from ap_pkg_matfit.application.run_service import UNJUDGED_NOTE
    fx = make_project(tmp_path / "pg", n_cases=1, budgets=BUDGETS)
    (fx.root / fx.recipe_path).write_text(TWO_LOCK_RECIPE, encoding="utf-8")
    _user_catalog(SYN_MOLD_OK)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold_ok"})
    rid = _await(fx, app)
    assert _awaited(app, rid) == ["static_die"]
    assert app.run_service.lock_verdict(rid, "static_emc").worst == Grade.OK

    def boom(*_a, **_k):
        raise ValueError("합성 계획 근거 판정 오류")

    with monkeypatch.context() as m:
        m.setattr(ks, "plan_guard_mode", boom)          # 서비스 다시 판정만(파이프라인은 자기 참조)
        assert app.run_service.lock_targets(rid) == ("static_die", "static_emc")
        assert app.run_service.lock_note_reason(rid, "static_emc").startswith(UNJUDGED_NOTE)
        e = _err(lambda: app.run_service.confirm_lock(rid, "static_emc", "agent:bot", "에이전트 이유"))
        assert e.code == ErrorCode.APPROVAL_DENIED and _deny_reason(e) == "PLAUSIBILITY_HUMAN_ONLY"
        assert not (_run_dir(fx, rid) / "locks/static_emc.confirmed.json").exists()
        assert app.run_service.confirm_lock(rid, "static_die", "kim", "").status == RunStatus.AWAITING_LOCK
        assert app.run_service.confirm_lock(rid, "static_emc", "kim", "합성 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED


def test_unclassified_manual_stage_is_not_unjudged(tmp_path, monkeypatch):
    """분류 없는 프로젝트는 판정 대상이 아니다: 판정 계산이 깨져도(합성) 판정 불가가 아니고 manual 확정은 예전대로
    이유 없이·검토자 그대로 된다(§5.8 Lock 흐름 그대로)."""
    from ap_pkg_matfit.application.knowledge_service import KnowledgeService
    fx = make_project(tmp_path / "un", n_cases=1, budgets=BUDGETS)
    rp = fx.root / fx.recipe_path
    rp.write_text(rp.read_text(encoding="utf-8").replace(*MANUAL_LOCK), encoding="utf-8")
    app = fx.app()
    rid = _await(fx, app)
    _break_causes(fx, rid)
    monkeypatch.setattr(KnowledgeService, "catalog", lambda self: (_ for _ in ()).throw(ValueError("합성")))
    assert app.run_service.lock_verdict(rid, "static_fit") is None
    assert app.run_service.lock_note_reason(rid, "static_fit") == ""
    assert app.run_service.confirm_lock(rid, "static_fit", "agent:bot", "").status == RunStatus.QUEUED


@pytest.mark.parametrize("families", ["none", "caution"])
def test_grandchild_continuation_keeps_ancestor_manual_confirmation(tmp_path, families):
    """추가 탐색의 추가 탐색(P → C1 → G): 가져온 manual Stage 확정 기록은 그대로 복사돼 손자에게는 조부모(P) run_id가
    들어 있다. 조상 사슬(동결 계획의 `continuation.parent_run_id`)의 실행이면 받는다 — 이미 확정한 manual Stage를 다시
    묻지 않는다. 가져오지 않은 Stage(추가 탐색 대상)는 이 실행 run_id만 받는다."""
    fx = make_project(tmp_path / "gc", n_cases=1, budgets=BUDGETS)
    (fx.root / fx.recipe_path).write_text(TWO_LOCK_RECIPE, encoding="utf-8")
    app = fx.app()
    if families == "caution":
        _user_catalog(SYN_MOLD)
        app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rs = app.run_service
    p = _await(fx, app)
    assert rs.confirm_lock(p, "static_die", "kim", "").status != RunStatus.AWAITING_LOCK or families == "caution"
    if families == "caution":
        assert rs.confirm_lock(p, "static_emc", "kim", "P 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == p and rs.status(p).status == RunStatus.SUCCEEDED
    runs = [p]
    for _ in range(2):                                   # C1(P의 추가 탐색), G(C1의 추가 탐색)
        c = rs.continue_run(runs[-1], "static_emc")
        assert app.worker.run_once() == c
        if families == "caution":                        # 대상(static_emc, 주의)만 기다린다
            assert rs.status(c).status == RunStatus.AWAITING_LOCK and _awaited(app, c) == ["static_emc"]
            assert rs.confirm_lock(c, "static_emc", "kim", "확인").status == RunStatus.QUEUED   # die 확정 없이
            assert app.worker.run_once() == c
        assert rs.status(c).status == RunStatus.SUCCEEDED and _awaited(app, c) in ([], ["static_emc"])
        runs.append(c)
    from ap_pkg_matfit.application.pipeline import confirmation_valid, run_ancestors
    _p, c1, g = runs
    die = json.loads((_run_dir(fx, g) / "locks/static_die.confirmed.json").read_bytes())
    assert die["run_id"] == p                            # 손자에게는 조부모 run_id
    assert run_ancestors(app.run_service._files, app.run_service._store, g) == (c1, p)
    assert run_ancestors(app.run_service._files, app.run_service._store, p) == ()
    c2 = rs.continue_run(p, "static_emc")                # 형제(같은 부모): 조상이 아니다
    assert c2 not in run_ancestors(app.run_service._files, app.run_service._store, g)
    kw = {"run_id": g, "stage_id": "static_die", "lock_id": die["lock_id"], "sha256": die["sha256"],
          "need_reason": False}
    assert confirmation_valid(die, ancestors=(c1, p), **kw)
    assert not confirmation_valid(die, **kw)                                         # 가져오지 않은 Stage
    assert not confirmation_valid(dict(die, run_id=c2), ancestors=(c1, p), **kw)     # 형제 실행 기록
    assert not confirmation_valid(dict(die, stage_id="static_emc"), ancestors=(c1, p), **kw)   # 다른 Stage


class _Files:
    def __init__(self, plans: dict) -> None:
        self.plans = plans

    def read_json(self, rel: str):
        rid = rel.split("/")[1]
        if rid not in self.plans:
            raise MatfitError(ErrorCode.NOT_FOUND, rel)
        return {"plan": self.plans[rid]}


class _Store:
    def __init__(self, plans: dict) -> None:
        self.plans = plans

    def load(self, rid: str):
        from ap_pkg_matfit.domain.hashing import content_hash
        if rid not in self.plans:
            raise MatfitError(ErrorCode.NOT_FOUND, rid)
        return dataclasses.make_dataclass("S", ["plan_hash"])(content_hash(self.plans[rid]))


def test_run_ancestors_stops_at_cycle_depth_and_tampered_plan():
    """조상 사슬: 순환이면 멈추고, 깊이 상한(`ANCESTOR_DEPTH_MAX`)에서 멈추고, 해시가 다른(고친) 계획에서 멈춘다."""
    from ap_pkg_matfit.application.pipeline import ANCESTOR_DEPTH_MAX, run_ancestors

    def node(parent):
        return {"mode": "recipe", "continuation": {"parent_run_id": parent}} if parent else {"mode": "recipe"}

    cyc = {"a": node("b"), "b": node("c"), "c": node("a")}
    assert run_ancestors(_Files(cyc), _Store(cyc), "a") == ("b", "c")
    deep = {f"r{i}": node(f"r{i + 1}") for i in range(ANCESTOR_DEPTH_MAX + 10)}
    got = run_ancestors(_Files(deep), _Store(deep), "r0")
    assert len(got) == ANCESTOR_DEPTH_MAX and got[0] == "r1"
    chain = {"g": node("c"), "c": node("p"), "p": node(None)}
    store = _Store(dict(chain))
    tampered = dict(chain, c=node("x"))                  # c의 계획을 고침 → 해시가 DB와 다름 → c에서 멈춤
    assert run_ancestors(_Files(tampered), store, "g") == ("c",)
    assert run_ancestors(_Files(chain), _Store(chain), "g") == ("c", "p")


def _gate_blocked_parent(fx, app, recipe: str = TWO_LOCK_RECIPE) -> str:
    """static_die 게이트를 통과할 수 없게(합성) 해 P를 gate_blocked로 끝낸다 — 같은 Wave의 static_emc(auto Lock)는
    Wave 경계까지 가지 않아 확정 기록이 없다. 그 뒤 게이트를 되돌린다."""
    from tests.fixtures.make_project import write_config_profile
    good = json.loads((Path(__file__).resolve().parents[2] / "src/ap_pkg_matfit/resources/profiles/gates"
                       / "bending_qualification_v1.json").read_text(encoding="utf-8"))
    blocked = recipe.replace(
        "    gate: {policy: stop, profile: bending_qualification_v1}\n    outputs: {lock: die_props}",
        "    gate: {policy: stop, profile: die_gate_v1}\n    outputs: {lock: die_props}")
    assert blocked != recipe
    (fx.root / fx.recipe_path).write_text(blocked, encoding="utf-8")
    write_config_profile(fx.root, "gates", "die_gate_v1", {"required_metrics": ["stiffness"], "max_rel_error_pct": -1.0})
    p = _await(fx, app)
    assert app.run_service.status(p).status == RunStatus.GATE_BLOCKED and not _awaited(app, p)
    assert not (_run_dir(fx, p) / "locks/static_emc.confirmed.json").exists()
    write_config_profile(fx.root, "gates", "die_gate_v1", good)
    return p


def _die_gate_blocked_parent(fx, app) -> str:
    """`_gate_blocked_parent` + 부모의 static_emc는 주의 auto Lock(`manual_by_guard`)."""
    p = _gate_blocked_parent(fx, app)
    rec = _record(fx, p, "static_emc")
    assert rec["worst"] == "caution" and rec["lock_mode"] == "manual_by_guard"
    return p


def test_continuation_carried_guard_stage_needs_confirmation_before_next_wave(tmp_path):
    """게이트로 막힌 부모 → 추가 탐색: 같은 Wave의 가져온 guard Stage(주의, 확정 기록 없음)는 다음 Wave가 그 Lock을
    받기 전에 사람 확정이 있어야 한다. 가져온 판정 파일은 사본일 뿐 판정 근거가 아니다(고쳐도 우회 안 됨) — 실행 자료로
    다시 판정. 모니터 확정 줄·확정 대상에 들어가고, 이유 필수·사람만(주의)."""
    fx = make_project(tmp_path / "cg", n_cases=1, budgets=BUDGETS)
    _user_catalog(SYN_MOLD)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rs = app.run_service
    p = _die_gate_blocked_parent(fx, app)
    src = _run_dir(fx, p) / "results/stage2" / PLAUSIBILITY_FILE   # 부모 판정 파일을 "정상"으로 고쳐도
    rec = json.loads(src.read_bytes())
    rec.update(worst="ok", lock_mode="auto", findings=[])
    src.write_text(json.dumps(rec), encoding="utf-8")
    c = rs.continue_run(p, "static_die")
    assert app.worker.run_once() == c
    assert rs.status(c).status == RunStatus.AWAITING_LOCK
    assert _awaited(app, c) == ["static_die", "static_emc"]
    assert json.loads((_run_dir(fx, c) / "results/stage2" / PLAUSIBILITY_FILE).read_bytes()) == rec   # 사본은 가져옴
    assert _lock_rows(app, c) == ["static_die", "static_emc"]
    assert {r.stage_id: r for r in rs.stage_table(c)}["static_emc"].guard_lock
    assert rs.lock_targets(c) == ("static_die", "static_emc")
    assert rs.confirm_lock(c, "static_die", "kim", "").status == RunStatus.AWAITING_LOCK   # die만 확정 → 큐에 안 들어감
    assert app.worker.run_once() is None
    e = _err(lambda: rs.confirm_lock(c, "static_emc", "agent:bot", "에이전트 이유"))
    assert e.code == ErrorCode.APPROVAL_DENIED and _deny_reason(e) == "PLAUSIBILITY_HUMAN_ONLY"
    e = _err(lambda: rs.confirm_lock(c, "static_emc", "kim", ""))
    assert e.code == ErrorCode.INVALID_INPUT and e.message == GUARD_NOTE_REQUIRED
    assert rs.confirm_lock(c, "static_emc", "kim", "합성 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == c
    assert rs.status(c).status == RunStatus.SUCCEEDED
    assert json.loads((_run_dir(fx, c) / "locks/static_emc.confirmed.json").read_bytes())["run_id"] == c


def test_continuation_rejudges_carried_earlier_wave_guard_stage_with_its_plan_basis(tmp_path):
    """앞 Wave에서 가져온 auto Lock Stage도 이 실행 계획 근거로 다시 판정한다: 부모 때는 정상(확정 없이 지나감)이었는데
    분류를 바꿔 추가 탐색 계획 근거로 주의면, 다음 Wave(추가 탐색 대상)가 그 Lock을 받기 전에 사람 확정을 받는다.
    부모가 확정한 manual Stage는 다시 묻지 않는다."""
    fx = make_project(tmp_path / "ew", n_cases=1, budgets=BUDGETS)
    (fx.root / fx.recipe_path).write_text(TWO_LOCK_RECIPE, encoding="utf-8")
    _user_catalog({**SYN_MOLD, **SYN_MOLD_OK})
    app = fx.app()
    rs = app.run_service
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold_ok"})
    p = _await(fx, app)
    assert _awaited(app, p) == ["static_die"]
    assert rs.confirm_lock(p, "static_die", "kim", "").status == RunStatus.QUEUED
    assert app.worker.run_once() == p and rs.status(p).status == RunStatus.SUCCEEDED
    assert not (_run_dir(fx, p) / "locks/static_emc.confirmed.json").exists()
    app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    c = rs.continue_run(p, "impact_fit")
    assert app.worker.run_once() == c
    assert rs.status(c).status == RunStatus.AWAITING_LOCK and _awaited(app, c) == ["static_emc"]
    assert not (_run_dir(fx, c) / "results/stage3/stage_result.json").exists()     # 대상 Stage는 아직 안 풂
    assert rs.lock_targets(c) == ("static_die", "static_emc")
    assert rs.confirm_lock(c, "static_emc", "kim", "합성 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == c
    assert rs.status(c).status == RunStatus.SUCCEEDED and _awaited(app, c) == ["static_emc"]


# ---------------------------------------------------------------- 최종 검증 잔여: 가져온 Stage 상자·조상 확정 기록의 사람·등급

# emc.static_e 범위가 넓은 family(값 자체는 정상) — 판정을 가르는 것은 탐색 상자(한계에 붙음)뿐
SYN_WIDE = {"polymer.local_syn_wide": {
    "label_ko": "합성 몰드(넓음)", "aliases": ["syn_wide"],
    "params": {"static_e": {"typical": 2.0e4, "range": [1.0e4, 3.0e4], "limit": [1.0e3, 1.0e6],
                            "limit_basis": "source", "src": ["syn_src"]}}}}
ADAPTIVE_EMC = ("    material_keys: [emc.static_e]\n    optimizer: {id: lhs_search@1, max_evaluations: 4}",
                "    material_keys: [emc.static_e]\n    optimizer: {id: adaptive_lhs@3, max_evaluations: 8}")


def _zoom_box(v: float) -> dict[str, tuple[float, float]]:
    """적응형 zoom 결과 모사: 최선값이 상자 상한에 붙은 마지막 상자(계획 상자 [1.5e4, 2.5e4] 안)."""
    return {"emc.static_e": (v - 0.3 * (v - 15000.0), v)}


def _emc_best(fx, rid: str) -> float:
    d = json.loads((_run_dir(fx, rid) / "results/stage2/stage_result.json").read_bytes())
    return float(dict((k, v) for k, v in d["best_parameters"]["values"])["emc.static_e"])


@pytest.mark.parametrize("where", ["record", "box"])
def test_continuation_carried_adaptive_stage_judged_with_origin_box(tmp_path, monkeypatch, where):
    """가져온 auto Lock Stage(적응형 탐색)를 계획 상자로 판정해, 부모의 줄어든 마지막 상자 상한에 붙은(한계에 붙음)
    Stage가 사람 확정 없이 다음 Wave로 넘어가던 것. 가져온 Stage는 그 결과를 만든 조상 실행의 마지막 체크포인트 상자로
    판정하고(`box`: 부모 판정 파일은 정상, 체크포인트 상자만 붙음 — 확정 창·승인도 같은 상자), 가져온 판정 파일의 주의
    이상·`manual_by_guard`는 확정 요구를 더한다(`record`: 부모 Stage 끝 판정만 붙음)."""
    from ap_pkg_matfit.application import pipeline as pl
    from ap_pkg_matfit.domain.run_view import box_of
    fx = make_project(tmp_path / where, n_cases=1, budgets=BUDGETS)
    _user_catalog(SYN_WIDE)
    app = fx.app()
    rs = app.run_service
    app.project_service.set_material_families({"emc": "polymer.local_syn_wide"})
    recipe = TWO_LOCK_RECIPE.replace(*ADAPTIVE_EMC)
    assert recipe != TWO_LOCK_RECIPE
    if where == "record":
        orig = pl.RunExecutor._write_plausibility

        def zoomed(self, ctx, plan, lv, best, rd):
            if lv.st.stage_id != "static_emc" or best is None:
                return orig(self, ctx, plan, lv, best, rd)
            with monkeypatch.context() as m:
                m.setattr(pl, "box_of", lambda _s: _zoom_box(dict(best.values)["emc.static_e"]))
                return orig(self, ctx, plan, lv, best, rd)

        monkeypatch.setattr(pl.RunExecutor, "_write_plausibility", zoomed)
    p = _gate_blocked_parent(fx, app, recipe)
    monkeypatch.undo()
    rec = _record(fx, p, "static_emc")
    v = _emc_best(fx, p)
    origin = None
    for cp in sorted((_run_dir(fx, p) / "checkpoints").glob("*.json")):
        d = json.loads(cp.read_bytes())
        for cur in d.get("cursors") or []:
            if cur.get("stage_id") == "static_emc" and cur.get("optimizer_state"):
                if where == "box":           # 부모 체크포인트의 적응형 상자 = 상한에 붙은 zoom 상자
                    pay = json.loads(cur["optimizer_state"]["payload_json"])
                    (lo, hi), = _zoom_box(v).values()
                    pay.update(box_lower=[lo], box_upper=[hi])
                    cur["optimizer_state"]["payload_json"] = json.dumps(pay, sort_keys=True, separators=(",", ":"))
                origin = box_of(cur["optimizer_state"])
        cp.write_text(json.dumps(d), encoding="utf-8")
    assert origin and origin != {"emc.static_e": (1.5e4, 2.5e4)}            # 적응형 마지막 상자(계획 상자 아님)
    if where == "record":
        assert (rec["worst"], rec["lock_mode"]) == ("at_limit", "manual_by_guard")
    else:
        assert (rec["worst"], rec["lock_mode"]) == ("ok", "auto")           # 부모 판정 파일은 정상
    c = rs.continue_run(p, "static_die")
    assert app.worker.run_once() == c
    assert rs.status(c).status == RunStatus.AWAITING_LOCK
    assert _awaited(app, c) == ["static_die", "static_emc"]
    assert rs.lock_targets(c) == ("static_die", "static_emc")
    assert pl.stage_origin_run(rs._files, rs._store, c, "static_emc") == p
    assert pl.carried_box(rs._files, rs._store, c, "static_emc") == origin
    if where == "box":                   # 확정 창(지금 근거)도 조상 상자로 판정
        assert rs.lock_verdict(c, "static_emc").worst == Grade.AT_LIMIT
    assert rs.confirm_lock(c, "static_die", "kim", "").status == RunStatus.AWAITING_LOCK
    assert app.worker.run_once() is None
    e = _err(lambda: rs.confirm_lock(c, "static_emc", "agent:bot", "에이전트 이유"))
    assert e.code == ErrorCode.APPROVAL_DENIED and _deny_reason(e) == "PLAUSIBILITY_HUMAN_ONLY"
    e = _err(lambda: rs.confirm_lock(c, "static_emc", "kim", " "))
    assert e.code == ErrorCode.INVALID_INPUT and [i.path for i in e.issues] == ["note"]
    assert rs.confirm_lock(c, "static_emc", "kim", "합성: 상자 끝 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == c
    assert rs.status(c).status == RunStatus.SUCCEEDED
    assert (_run_dir(fx, c) / "results/stage3/stage_result.json").exists()
    assert json.loads((_run_dir(fx, c) / "locks/static_emc.confirmed.json").read_bytes())["run_id"] == c
    if where == "box":                   # 승인 판정(check_run)도 같은 상자
        assert app.knowledge.check_run(c).worst == Grade.AT_LIMIT


@pytest.mark.parametrize("who,note,parent_family", [
    ("agent:bot", "에이전트 미리 확인", "ok"),       # 에이전트 기록(당시 정상)
    ("kim", "미리 확인", "ok"),                     # 사람·이유는 있지만 당시 정상(지금 요구 등급보다 낮음)
    ("kim", "주의 확인", "caution"),                # 대조: 당시 주의를 사람이 이유와 함께 확정 → 그대로 받음
])
def test_ancestor_confirmation_needs_human_and_grade_now_required(tmp_path, who, note, parent_family):
    """조상 확정 기록을 받을 때 guard가 지금 확정을 요구하는 Stage면 사람 검토자·이유, 그리고 기록 당시 판정 등급 ≥
    지금 요구 등급이어야 한다. 예전: 부모에서 `agent:`가 (정상이던) auto Stage를 미리 확정 → 분류를 주의로 바꾼 추가
    탐색이 대기 없이 succeeded."""
    fx = make_project(tmp_path / "anc", n_cases=1, budgets=BUDGETS)
    (fx.root / fx.recipe_path).write_text(TWO_LOCK_RECIPE, encoding="utf-8")
    _user_catalog({**SYN_MOLD, **SYN_MOLD_OK})
    app = fx.app()
    rs = app.run_service
    fam = {"ok": "polymer.local_syn_mold_ok", "caution": "polymer.local_syn_mold"}
    app.project_service.set_material_families({"emc": fam[parent_family]})
    p = _await(fx, app)
    assert _awaited(app, p) == (["static_die"] if parent_family == "ok" else ["static_die", "static_emc"])
    assert rs.confirm_lock(p, "static_emc", who, note).status == RunStatus.AWAITING_LOCK
    assert rs.confirm_lock(p, "static_die", "kim", "").status == RunStatus.QUEUED
    assert app.worker.run_once() == p and rs.status(p).status == RunStatus.SUCCEEDED
    prec = json.loads((_run_dir(fx, p) / "locks/static_emc.confirmed.json").read_bytes())
    assert (prec["run_id"], prec["reviewer"], prec["plausibility"]["worst"]) == (
        p, who, "ok" if parent_family == "ok" else "caution")
    app.project_service.set_material_families({"emc": fam["caution"]})
    c = rs.continue_run(p, "impact_fit")
    assert app.worker.run_once() == c
    if parent_family == "caution":       # 당시 주의를 사람이 이유와 함께 확정 → 다시 묻지 않음
        assert rs.status(c).status == RunStatus.SUCCEEDED and not _awaited(app, c)
        return
    assert rs.status(c).status == RunStatus.AWAITING_LOCK and _awaited(app, c) == ["static_emc"]
    assert not (_run_dir(fx, c) / "results/stage3/stage_result.json").exists()
    assert rs.lock_targets(c) == ("static_die", "static_emc")
    assert rs.confirm_lock(c, "static_emc", "kim", "합성 확인").status == RunStatus.QUEUED
    assert app.worker.run_once() == c
    assert rs.status(c).status == RunStatus.SUCCEEDED


def test_confirmation_valid_guard_rules():
    """`confirmation_valid` 규칙(guard Stage): 사람 검토자·이유 — 이 실행 기록이든 조상 기록이든. 조상 기록은 기록 당시
    등급 ≥ 지금 요구 등급(없으면 주의). 이 실행 기록은 등급을 다시 견주지 않는다. 예전 manual 기록은 그대로."""
    from ap_pkg_matfit.application.pipeline import confirmation_valid
    base = {"stage_id": "s", "lock_id": "L", "sha256": "h", "reviewer": "kim", "note": "이유", "run_id": "C",
            "plausibility": {"worst": "caution"}}
    kw = {"run_id": "C", "stage_id": "s", "lock_id": "L", "sha256": "h", "ancestors": ("P",)}
    guard = dict(kw, need_reason=True)
    assert confirmation_valid(base, **guard)
    assert not confirmation_valid(dict(base, reviewer="agent:bot"), **guard)
    assert not confirmation_valid(dict(base, reviewer=" agent:bot"), **guard)
    assert confirmation_valid(dict(base, plausibility={"worst": "ok"}), **guard)          # 이 실행: 등급 안 견줌
    anc = dict(base, run_id="P")
    assert confirmation_valid(anc, **guard)
    assert confirmation_valid(anc, need_grade="caution", **guard)
    assert not confirmation_valid(anc, need_grade="at_limit", **guard)
    assert confirmation_valid(dict(anc, plausibility={"worst": "at_limit"}), need_grade="at_limit", **guard)
    assert not confirmation_valid(dict(anc, reviewer="agent:bot"), **guard)
    assert not confirmation_valid(dict(anc, note=""), **guard)
    assert not confirmation_valid(dict(anc, plausibility={"worst": "ok"}), **guard)
    assert not confirmation_valid(dict(anc, plausibility={"worst": "bogus"}), **guard)
    assert not confirmation_valid({k: v for k, v in anc.items() if k != "plausibility"}, **guard)
    manual = dict(kw, need_reason=False)
    assert confirmation_valid(dict(anc, reviewer="agent:bot", note="", plausibility={"worst": "ok"}), **manual)
    old = {"stage_id": "s", "lock_id": "L", "sha256": "h", "reviewer": "kim", "note": ""}
    assert confirmation_valid(old, **manual) and not confirmation_valid(old, **guard)


def test_agent_tool_confirm_lock_on_guard_stage_is_human_only(tmp_path, monkeypatch):
    """A2 도구 경로(`run_confirm_lock`, 검토자 `agent:<세션>`)도 K1 규칙을 따른다: 에이전트가 제출한 실행이고 게이트가
    passed라 A2 검사는 통과해도, 물리 타당성 guard Stage(자동 Lock → 사람 확정)는 도구가 서비스보다 먼저 POLICY_DENIED
    `PLAUSIBILITY`로 거부한다(단계 22 K5 §9.3, hint `request_human_action`, 확정 파일·감사 `created` 없음, 대기 그대로).
    서비스 경로(같은 검토자)는 여전히 APPROVAL_DENIED `PLAUSIBILITY_HUMAN_ONLY`. 사람은 이유를 적어 확정한다."""
    from tests.fixtures.agent_project import agent_world

    w = agent_world(tmp_path, monkeypatch, n_cases=1, budgets=BUDGETS)      # 자동 Lock 레시피
    _user_catalog(SYN_MOLD)
    w.app.project_service.set_material_families({"emc": "polymer.local_syn_mold"})
    rid = w.ok("run_submit", {"recipe_path": w.fx.recipe_path, "expected_manifest_hash": w.hash()})["run_id"]
    assert w.agent_json(rid) is not None
    assert w.run_once() == rid and w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    row = {r.stage_id: r for r in w.app.run_service.stage_table(rid)}["static_fit"]
    assert row.guard_lock and row.lock_confirmation == "auto"
    gate = json.loads((_run_dir(w.fx, rid) / "results/stage1/gate.json").read_bytes())
    assert gate["outcome"] == "passed"                       # A2 게이트 조건은 만족 — 막는 것은 K1 물리 타당성
    err = w.err("run_confirm_lock", {"run_id": rid, "stage_id": "static_fit", "note": "에이전트 확인"})
    assert err["code"] == "POLICY_DENIED" and err["hint"] == ["request_human_action"]
    assert err["detail"]["reason"] == "PLAUSIBILITY" and err["detail"]["worst"] == "caution"
    assert "emc.static_e" in err["detail"]["keys"]
    e = _err(lambda: w.app.run_service.confirm_lock(rid, "static_fit", "agent:ses-x", "에이전트 확인"))
    assert e.code == ErrorCode.APPROVAL_DENIED and dict(e.detail)["reason"] == "PLAUSIBILITY_HUMAN_ONLY"
    assert not (_run_dir(w.fx, rid) / "locks/static_fit.confirmed.json").exists()
    assert not w.end_line("run_confirm_lock").get("created")
    assert w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    assert w.run_once() is None                               # 대기 그대로(다시 큐에 들어가지 않음)
    summ = w.app.run_service.confirm_lock(rid, "static_fit", "kim", "합성 시험: 값 확인")
    assert summ.status == RunStatus.QUEUED
