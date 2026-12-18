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
    assert any(w.startswith("물리 타당성 주의:") for w in ok.warnings)
    m = app.publish_service.publish(rid)
    pub = _run_dir(fx, rid) / "publish"
    assert m.status_label == "approved" and (pub / "material.k").is_file()     # 주의는 발행을 막지 않는다
    html = (pub / "report.html").read_text(encoding="utf-8")
    assert "물리 타당성" in html and "plausibility:caution:emc.static_e" in html
    assert "미판정 1" in html                                                   # die는 분류 안 됨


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
    assert "· 규칙 한계): 비물리" in " ".join(verdict_lines(app.run_service.lock_verdict(rid, "static_fit")))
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
    assert "static_fit 실행 때: 비물리 → 지금: 주의(사용자 카탈로그 한계 변경)" in rep.changes
    html = (_run_dir(fx, rid) / "publish/report.html").read_text(encoding="utf-8")
    assert "(사용자 카탈로그: syn_src)</td>" in html                    # 사용자 한계(출처 기반): 표시 없음
    assert "(기본 카탈로그: chuang2022_strip_warpage, chuang2023_fowlp_emc, rule_half_double, " \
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
    assert "plausibility:unphysical:material.k를 만들지 않음" in html and "plausibility:unphysical:die.static_e" in html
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
