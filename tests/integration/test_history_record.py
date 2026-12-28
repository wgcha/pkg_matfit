"""단계 22 K4 피팅 이력 기록(§8.2·§8.5·§8.6): Mock 실행 + 합성 사용자 카탈로그(시험 곡선은 가상 표시 없이 —
가상 데이터로 맞춘 값은 이력에 넣지 않는다: test_example_loads.py).

- 사람 Lock 확정 → 재료마다 한 줄, 수동 승인 → 한 줄씩. 에이전트 확정·자동 Lock·사전 승인·보류·반려 → 안 씀.
- 줄에 검토자·이유·경로·프로젝트 이름 없음, 파일은 사용자 설정 폴더에만(프로젝트 안엔 없음, 시험은 임시 폴더).
- 지금 판정에서 비물리인 재료는 쓰지 않음, 쓰기 실패 → 결정은 성공 + 경고.
- 사전값 우선순위: 이력(n ≥ 3) > 사용자 > 팀 > 기본(K2 제안·K3 고정값 훅은 그 브랜치가 있을 때 함께 확인).
값은 모두 합성(사용자·팀 층 family·한계는 시험용)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from ap_pkg_matfit import __version__
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import user_settings_dir
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.knowledge.history import project_key
from ap_pkg_matfit.domain.knowledge.plausibility import Grade
from ap_pkg_matfit.infrastructure.files.user_settings import default_settings_path
from tests.fixtures.approval_helpers import decision, make_preauthorized
from tests.fixtures.make_project import make_project

BUDGETS = (4, 3)
SRC = {"syn_src": {"kind": "internal_test", "note": "합성 시험 출처"}}
# 탐색 상자(emc.static_e [1.5e4, 2.5e4], emc.dynamic_e [2e4, 4e4], die.static_e [1e5, 1.6e5])를 덮는 합성 family → 정상
SYN_EMC = {"label_ko": "합성 EMC", "aliases": ["syn_emc_x"], "params": {
    "static_e": {"typical": 2.0e4, "range": [1.0e4, 3.0e4], "limit": [5.0e3, 1.0e5], "limit_basis": "source",
                 "src": ["syn_src"]},
    "dynamic_e": {"typical": 3.0e4, "range": [1.5e4, 5.0e4], "limit": [1.0e4, 1.5e5], "limit_basis": "source",
                  "src": ["syn_src"]},
    "tens_stress": {"typical": 120.0, "range": [80.0, 160.0], "limit": [40.0, 300.0], "limit_basis": "source",
                    "fix": "always", "src": ["syn_src"]}}}
SYN_DIE = {"label_ko": "합성 다이", "aliases": ["syn_die_x"], "params": {
    "static_e": {"typical": 1.3e5, "range": [0.9e5, 2.0e5], "limit": [5.0e4, 3.0e5], "limit_basis": "source",
                 "src": ["syn_src"]}}}
FAMILIES = {"polymer.local_syn_emc": SYN_EMC, "semiconductor.local_syn_die": SYN_DIE}
ASSIGN = {"emc": "polymer.local_syn_emc", "die": "semiconductor.local_syn_die"}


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


def _history_file() -> Path:
    return user_settings_dir() / "knowledge" / "history.jsonl"


def _lines() -> list[dict]:
    p = _history_file()
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _run_dir(fx, rid: str) -> Path:
    return fx.root / "runs" / rid


def _project(tmp_path: Path, lock_confirmation: str = "manual", *, assign: dict | None = None,
             families: dict | None = None):
    fx = make_project(tmp_path / "p", n_cases=1, budgets=BUDGETS, measured=True, lock_confirmation=lock_confirmation)
    _user_catalog(FAMILIES if families is None else families)
    app = fx.app()
    app.project_service.set_material_families(ASSIGN if assign is None else assign)
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == rid
    return fx, app, rid


@pytest.fixture(autouse=True)
def _settings_in_tmp(tmp_path):
    """사용자 설정 폴더가 시험 임시 폴더 안인지(실제 폴더에 이력을 쓰지 않음) — conftest가 격리한다."""
    assert Path(user_settings_dir()).resolve().is_relative_to(Path(tmp_path).resolve())
    yield


# ---------------------------------------------------------------- Lock 확정

def test_human_lock_confirmation_writes_one_line_per_material(tmp_path):
    fx, app, rid = _project(tmp_path)
    assert app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    assert app.run_service.lock_verdict(rid, "static_fit").worst == Grade.OK
    h0 = app.project_service.manifest_hash()
    app.run_service.confirm_lock(rid, "static_fit", "eng.kim", "합성 확인 메모")
    assert app.knowledge.last_history_warnings == ()
    lines = _lines()
    assert [(d["kind"], d["material"]) for d in lines] == [("lock", "die"), ("lock", "emc")]
    lock = json.loads((_run_dir(fx, rid) / "results/stage1/locked_material.json").read_bytes())
    lock_values = dict(lock["values"]["values"])
    m = app.project_service.load()
    pkg_hash = None
    for d in lines:
        assert d["v"] == 1 and d["stage_id"] == "static_fit" and d["run_id"] == rid
        assert d["test_ids"] == ["bending.3point@1"]
        assert d["project_key"] == hashlib.sha256(f"matfit-project:{m.project_id}".encode()).hexdigest()[:16]
        assert d["project_key"] == project_key(m.project_id)
        assert d["family_id"] == ASSIGN[d["material"]] and d["family_by"] == "user"
        assert (d["mode"], d["hardening"], d["app_build"]) == ("auto", "none", __version__)
        assert d["params"] == {"static_e": lock_values[f"{d['material']}.static_e"]}
        assert d["grades"] == {"static_e": "ok"} and d["worst"] == "ok"
        assert len(d["event_id"]) == 16 and len(d["package_hash"]) == 16
        pkg_hash = pkg_hash or d["package_hash"]
        assert d["package_hash"] == pkg_hash
    # 검토자·이유·경로·프로젝트 이름·프로젝트 ID 원문은 줄에 없다
    raw = _history_file().read_text(encoding="utf-8")
    for secret in ("eng.kim", "합성 확인 메모", str(fx.root), str(tmp_path), m.name, f'"{m.project_id}"', "reviewer"):
        assert secret not in raw, secret
    # 이력은 사용자 설정 폴더에만: 프로젝트 안에 없고 프로젝트 파일도 그대로
    assert not list(fx.root.rglob("history.jsonl"))
    assert app.project_service.manifest_hash() == h0


def test_agent_lock_confirmation_writes_nothing(tmp_path):
    fx, app, rid = _project(tmp_path)
    assert app.run_service.confirm_lock(rid, "static_fit", "agent:bot", "").status == RunStatus.QUEUED
    assert not _history_file().exists()
    # 에이전트가 확정한 Lock을 사람 이름으로 다시 기록하려 해도(확정 파일의 검토자와 다름) 쓰지 않는다
    assert app.knowledge.record_decision("lock", rid, "static_fit", "eng.kim") == ()
    assert not _history_file().exists()


def test_lock_history_requires_valid_confirmation(tmp_path):
    """Lock 이력은 K1 `confirmation_valid`가 받는 확정만 쓴다(run_id·sha·이유 — 파이프라인 Wave 경계와 같은 검사):
    다른 실행의 확정 파일·sha가 다른 기록·이유 없는 auto(guard) Stage 확정은 검토자·Lock ID가 맞아도 쓰지 않는다."""
    fx, app, rid = _project(tmp_path)
    app.run_service.confirm_lock(rid, "static_fit", "eng.kim", "확인")
    assert len(_lines()) == 2
    conf_p = _run_dir(fx, rid) / "locks/static_fit.confirmed.json"
    good = json.loads(conf_p.read_bytes())
    assert good["run_id"] == rid

    def again(**change) -> int:
        body = {k: v for k, v in {**good, **change}.items() if v is not None}
        conf_p.write_text(json.dumps(body), encoding="utf-8")
        app.knowledge.record_decision("lock", rid, "static_fit", "eng.kim")
        return len(_lines())

    assert again(run_id="run-other") == 2                    # 다른(형제) 실행의 확정 파일 복사
    assert again(sha256="0" * 64) == 2                        # 실행이 기록한 Lock sha와 다름
    assert again(stage_id="dynamic_fit") == 2                 # 다른 Stage 기록
    assert again(run_id=None) == 4                            # run_id 없는 예전(K1 전) manual 기록은 받는다(K1과 같음)
    assert again() == 6

    # auto Lock Stage(guard·파이프라인 대기로만 사람 확정 대상): run_id·이유가 있어야 한다
    fx2, app2, rid2 = _project(tmp_path / "auto", lock_confirmation="auto")
    assert app2.run_service.status(rid2).status == RunStatus.SUCCEEDED
    n0 = len(_lines())
    lock = json.loads((_run_dir(fx2, rid2) / "results/stage1/locked_material.json").read_bytes())
    sha = hashlib.sha256((_run_dir(fx2, rid2) / "results/stage1/locked_material.json").read_bytes()).hexdigest()
    conf2 = _run_dir(fx2, rid2) / "locks/static_fit.confirmed.json"
    conf2.parent.mkdir(parents=True, exist_ok=True)
    base = {"stage_id": "static_fit", "lock_id": lock["lock_id"], "sha256": sha, "reviewer": "eng.kim",
            "time_utc": "2026-12-18T00:00:00Z", "run_id": rid2}
    for body in ({**base, "note": ""}, {k: v for k, v in base.items() if k != "run_id"} | {"note": "확인"}):
        conf2.write_text(json.dumps(body), encoding="utf-8")
        app2.knowledge.record_decision("lock", rid2, "static_fit", "eng.kim")
        assert len(_lines()) == n0, body
    conf2.write_text(json.dumps({**base, "note": "물리 타당성 주의 확인"}), encoding="utf-8")
    app2.knowledge.record_decision("lock", rid2, "static_fit", "eng.kim")
    assert len(_lines()) == n0 + 2 and app2.knowledge.last_history_warnings == ()


def test_lock_history_ancestor_record_needs_grade_now_required(tmp_path, monkeypatch):
    """추가 탐색에서 가져온 auto Lock Stage의 조상(부모) 확정 기록은 K1 `confirmation_valid`처럼 사람·이유, 그리고 기록
    당시 판정(`plausibility.worst`) ≥ 지금 요구 등급(`plan_guard_grade` — `confirm_lock` 다시 큐 조건과 같음, 없으면
    주의)일 때만 이력에 쓴다."""
    fx, app, p = _project(tmp_path, lock_confirmation="auto")
    assert app.run_service.status(p).status == RunStatus.SUCCEEDED
    c = app.run_service.continue_run(p, "impact_fit")
    assert app.worker.run_once() == c
    assert app.run_service.status(c).status == RunStatus.SUCCEEDED
    lp = _run_dir(fx, c) / "results/stage1/locked_material.json"
    conf = _run_dir(fx, c) / "locks/static_fit.confirmed.json"
    conf.parent.mkdir(parents=True, exist_ok=True)
    base = {"stage_id": "static_fit", "lock_id": json.loads(lp.read_bytes())["lock_id"],
            "sha256": hashlib.sha256(lp.read_bytes()).hexdigest(), "reviewer": "eng.kim", "note": "부모에서 확인",
            "time_utc": "2026-12-18T00:00:00Z", "run_id": p}

    def count(**change) -> int:
        conf.write_text(json.dumps({k: v for k, v in {**base, **change}.items() if v is not None}), encoding="utf-8")
        app.knowledge.record_decision("lock", c, "static_fit", "eng.kim")
        return len(_lines())

    assert app.knowledge.plan_guard_grade(c, "static_fit") is None           # 지금 요구 없음 → 주의로 봄
    assert count(plausibility={"worst": "ok"}) == 0                          # 정상일 때 미리 한 확정
    assert count() == 0                                                      # 판정 없이 한 확정
    assert count(plausibility={"worst": "caution"}, note="") == 0            # 이유 없음
    assert count(plausibility={"worst": "caution"}, run_id="run-other") == 0  # 조상이 아닌 실행
    assert count(plausibility={"worst": "caution"}) == 2
    monkeypatch.setattr(app.knowledge, "plan_guard_grade", lambda _r, _s: str(Grade.AT_LIMIT))
    assert count(plausibility={"worst": "caution"}) == 2                     # 지금 요구(한계에 붙음)보다 가벼움
    assert count(plausibility={"worst": "at_limit"}) == 4


def test_unphysical_material_is_never_written(tmp_path):
    fx, app, rid = _project(tmp_path)
    # 지금 판정이 비물리면 Lock 확정 자체가 거부된다(K1) → 이력 없음
    tight_die = {**SYN_DIE, "params": {"static_e": {"typical": 2.1e5, "range": [2.0e5, 2.2e5],
                                                    "limit": [1.9e5, 3.0e5], "limit_basis": "source",
                                                    "src": ["syn_src"]}}}
    _user_catalog({**FAMILIES, "semiconductor.local_syn_die": tight_die})
    assert app.run_service.lock_verdict(rid, "static_fit").keys_with(Grade.UNPHYSICAL) == ("die.static_e",)
    with pytest.raises(MatfitError) as e:
        app.run_service.confirm_lock(rid, "static_fit", "eng.kim", "값이 맞다")
    assert e.value.code == ErrorCode.APPROVAL_DENIED
    assert not _history_file().exists()
    # 확정 뒤 카탈로그가 바뀌어 지금 판정에서 비물리가 된 재료는 쓰지 않는다(다른 재료만)
    _user_catalog(FAMILIES)
    app.run_service.confirm_lock(rid, "static_fit", "eng.kim", "확인")
    assert [d["material"] for d in _lines()] == ["die", "emc"]
    _user_catalog({**FAMILIES, "semiconductor.local_syn_die": tight_die})
    app.knowledge.record_decision("lock", rid, "static_fit", "eng.kim")
    assert [d["material"] for d in _lines()] == ["die", "emc", "emc"]
    assert all(d["worst"] != "unphysical" and "unphysical" not in d["grades"].values() for d in _lines())


def test_unclassified_materials_are_not_written(tmp_path):
    fx, app, rid = _project(tmp_path, assign={"emc": "polymer.local_syn_emc"})
    app.run_service.confirm_lock(rid, "static_fit", "eng.kim", "확인")
    assert [d["material"] for d in _lines()] == ["emc"]


# ---------------------------------------------------------------- 승인

def test_auto_lock_held_rejected_agent_write_nothing_manual_approval_writes(tmp_path):
    fx, app, rid = _project(tmp_path, lock_confirmation="auto")
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED          # 자동 Lock → 멈추지 않음
    assert not _history_file().exists()
    for verdict, reviewer in (("held", "eng.kim"), ("rejected", "eng.kim"), ("approved", "agent:bot")):
        app.approval_service.record(rid, decision(app, rid, verdict, fx.clock, reviewer=reviewer))
        assert not _history_file().exists(), (verdict, reviewer)
    ok = app.approval_service.record(rid, decision(app, rid, "approved", fx.clock, reviewer="eng.kim"))
    lines = _lines()
    assert [(d["kind"], d["material"]) for d in lines] == [("approval", "die"), ("approval", "emc")]
    appr = json.loads((_run_dir(fx, rid) / "publish/approved_material.json").read_bytes())
    approved = dict(appr["parameters"]["values"])
    by = {d["material"]: d for d in lines}
    assert set(by["emc"]["params"]) == {"static_e", "dynamic_e"} and set(by["die"]["params"]) == {"static_e"}
    assert by["emc"]["params"]["dynamic_e"] == approved["emc.dynamic_e"]
    assert by["emc"]["test_ids"] == ["bending.3point@1", "impact.compact@1"]
    assert by["die"]["test_ids"] == ["bending.3point@1"]
    assert all("stage_id" not in d and d["time_utc"] == ok.time_utc for d in lines)
    assert "eng.kim" not in _history_file().read_text(encoding="utf-8")


def test_preauthorized_approval_writes_nothing(tmp_path):
    fx = make_project(tmp_path / "p", n_cases=1, budgets=BUDGETS, measured=True)
    make_preauthorized(fx, allow_warnings=True)
    _user_catalog(FAMILIES)
    app = fx.app()
    app.project_service.set_material_families(ASSIGN)
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == rid
    pub = _run_dir(fx, rid) / "publish"
    ids = json.loads((pub / "reviews/index.json").read_bytes())["decisions"]
    decs = [json.loads((pub / "reviews" / f"{i}.json").read_bytes()) for i in ids]
    assert decs and all(d["mode"] == "preauthorized" for d in decs)
    assert not _history_file().exists()
    # 사전 승인 결정을 사람 이름으로 기록하라고 해도 쓰지 않는다(결정 파일로 다시 확인)
    assert app.knowledge.record_decision("approval", rid, None, "eng.kim", decision_id=ids[-1]) == ()
    assert not _history_file().exists()


# ---------------------------------------------------------------- 쓰기 실패

def test_write_failure_keeps_decision_and_warns(tmp_path):
    fx, app, rid = _project(tmp_path)
    _history_file().mkdir(parents=True)                         # 이력 파일 자리에 폴더 → 쓰기 실패
    summ = app.run_service.confirm_lock(rid, "static_fit", "eng.kim", "확인")
    assert summ.status == RunStatus.QUEUED
    assert (_run_dir(fx, rid) / "locks/static_fit.confirmed.json").is_file()
    (w,) = app.knowledge.last_history_warnings
    assert w.startswith("피팅 이력을 쓰지 못했습니다") and "결정은 그대로 기록됐습니다" in w
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    ok = app.approval_service.record(rid, decision(app, rid, "approved", fx.clock, reviewer="eng.kim"))
    assert ok.verdict == "approved" and app.run_service.status(rid).approval_state == "approved"
    assert app.knowledge.last_history_warnings and app.knowledge.history_stats("polymer.local_syn_emc") == ()


# ---------------------------------------------------------------- 사전값·우선순위

def _synthetic_line(app, material: str, family_id: str, params: dict, pk: str) -> None:
    """다른 프로젝트에서 사람이 확정한 것처럼 합성한 이력 줄."""
    line = {"v": 1, "kind": "lock", "time_utc": "2026-01-01T00:00:00Z", "event_id": f"e{pk}{material}",
            "run_id": "run-syn", "stage_id": "s1", "project_key": pk, "package_hash": "h", "test_ids": [],
            "material": material, "family_id": family_id, "family_by": "user", "mode": "auto",
            "hardening": "none", "params": params, "grades": {p: "ok" for p in params}, "worst": "ok",
            "app_build": "0"}
    app.knowledge._source.append_history(json.dumps(line))


def test_decisions_feed_history_stats(tmp_path):
    fx, app, rid = _project(tmp_path)
    app.run_service.confirm_lock(rid, "static_fit", "eng.kim", "확인")
    fam = "polymer.local_syn_emc"
    assert app.knowledge.history_stats(fam) == ()                              # 1건 < 3
    mine = next(d for d in _lines() if d["material"] == "emc")["params"]["static_e"]
    _synthetic_line(app, "emc", fam, {"static_e": mine / 2.0}, "other1")
    _synthetic_line(app, "emc", fam, {"static_e": mine * 2.0}, "other2")
    (s,) = app.knowledge.history_stats(fam)
    assert (s.family_id, s.param, s.n) == (fam, "static_e", 3)
    assert s.median == pytest.approx(mine) and s.log
    assert s.p10 == pytest.approx(mine * 2 ** -0.8) and s.p90 == pytest.approx(mine * 2 ** 0.8)
    # 제안 범위는 카탈로그 limit [5e3, 1e5]으로 자른다(가드 range·limit은 그대로)
    assert s.lower == pytest.approx(max(5.0e3, mine * 2 ** (-0.8 * 2 * 1.17))) and s.upper == pytest.approx(
        min(1.0e5, mine * 2 ** (0.8 * 2 * 1.17)))
    assert app.knowledge.catalog().family(fam).param("static_e").range == (1.0e4, 3.0e4)
    # 같은 프로젝트·PKG·재료에서 다시 확정해도 한 표(최신 값)만
    app.knowledge.record_decision("lock", rid, "static_fit", "eng.kim")
    assert app.knowledge.history_stats(fam)[0].n == 3
    # 깨진 줄은 건너뛴다(고쳐 쓰지 않음)
    with open(_history_file(), "ab") as f:
        f.write(b'{"v":1,"kind":"lock",\n\xff\xfe\n')
    assert app.knowledge.history_stats(fam)[0].n == 3
    assert b'{"v":1,"kind":"lock",\n' in _history_file().read_bytes()


def test_overlong_or_deeply_nested_line_is_skipped_alone(tmp_path, monkeypatch):
    """깨진 줄 하나(깊게 중첩된 JSON — `json.loads`가 RecursionError, 또는 쓰기 상한보다 긴 줄)가 사전값 전체를
    없애지 않고 그 줄만 건너뛴다(§8.2·§8.7, 단계 22 K4 검증 D1)."""
    import ap_pkg_matfit.application.knowledge_service as ks

    fam = "polymer.local_syn_emc"
    fx = make_project(tmp_path / "p", n_cases=1, budgets=BUDGETS, measured=True)
    _user_catalog(FAMILIES)
    app = fx.app()
    for i, x in enumerate((1.7e4, 1.8e4, 1.9e4)):
        _synthetic_line(app, "emc", fam, {"static_e": x}, f"pk{i}")
    assert app.knowledge.history_stats(fam)[0].n == 3
    with open(_history_file(), "a", encoding="utf-8") as f:
        f.write("[" * 20000 + "\n")                            # 쓰기 상한(4 KiB)보다 긴 줄 — 읽으면 RecursionError
    (s,) = app.knowledge.history_stats(fam)
    assert (s.n, round(s.median)) == (3, 18000) and app.knowledge.last_history_warnings == ()
    with open(_history_file(), "a", encoding="utf-8") as f:
        f.write("[" * 3000 + "\n")                             # 상한 안이지만 깊게 중첩
    real = json.loads

    def shallow(text, *a, **k):                                # 파이썬·스택에 따라 상한 안 줄도 RecursionError
        if text.startswith("[["):
            raise RecursionError("maximum recursion depth exceeded while decoding a JSON array")
        return real(text, *a, **k)

    monkeypatch.setattr(ks.json, "loads", shallow)
    (s,) = app.knowledge.history_stats(fam)
    assert (s.n, round(s.median)) == (3, 18000) and app.knowledge.last_history_warnings == ()
    assert ("[" * 20000).encode() in _history_file().read_bytes()     # 고쳐 쓰지 않음


def _team_override(tmp_path: Path, typical: float) -> Path:
    team = tmp_path / "team_knowledge"
    team.mkdir(exist_ok=True)
    (team / "catalog.local.yaml").write_text(yaml.safe_dump({
        "schema": 1, "units": "ton-mm-s", "sources": {"team_src": {"kind": "internal_test", "note": "합성 팀 출처"}},
        "overrides": {"polymer.emc": {"params": {"static_e": {"typical": typical, "src": ["team_src"]}}}}},
        allow_unicode=True, sort_keys=False), encoding="utf-8")
    settings = default_settings_path()
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"knowledge_dirs": [str(team)]}), encoding="utf-8")
    return team


def _priority_setup(tmp_path):
    fx = make_project(tmp_path / "p", n_cases=1, budgets=BUDGETS, measured=True)
    _team_override(tmp_path, 15000.0)
    _user_catalog(overrides={"polymer.emc": {"params": {"static_e": {"typical": 25000.0, "src": ["syn_src"]}}}})
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.emc"})
    return fx, app


def test_prior_priority_history_over_user_over_team_over_builtin(tmp_path):
    fx, app = _priority_setup(tmp_path)
    k = app.knowledge
    e = k.catalog().family("polymer.emc").param("static_e")
    assert (e.typical, e.layer) == (25000.0, "user")
    for i, x in enumerate((17000.0, 18000.0, 19000.0)):
        _synthetic_line(app, "emc", "polymer.emc", {"static_e": x}, f"p{i}")
    (s,) = k.history_stats("polymer.emc")
    assert (s.n, s.median) == (3, pytest.approx(18000.0))                  # 이력 n ≥ 3이 먼저
    _history_file().rename(_history_file().with_name("history.old.jsonl"))
    assert k.history_stats("polymer.emc") == ()                            # 이력 없음 → 사용자 typical
    _user_catalog()
    e = k.catalog().family("polymer.emc").param("static_e")
    assert (e.typical, e.layer) == (15000.0, "team")                       # 사용자 층 없음 → 팀
    (tmp_path / "team_knowledge" / "catalog.local.yaml").unlink()
    e = fx.app().knowledge.catalog().family("polymer.emc").param("static_e")
    assert (e.typical, e.layer) == (20000.0, "builtin")                    # 팀 층 없음 → 기본


def test_k2_proposal_hook_uses_history_first(tmp_path):
    """K2 `MaterialAdvisor.propose`가 `history_stats`를 읽어 이력 > 사용자 > 팀 > 기본(K2가 병합된 뒤 실행)."""
    adv_mod = pytest.importorskip("ap_pkg_matfit.application.material_advisor")
    fx, app = _priority_setup(tmp_path)

    def proposed():
        adv = adv_mod.MaterialAdvisor(app.knowledge, app.project_service)
        prop = next(p for p in adv.propose("pkg_a") if p.material == "emc")
        return next(v for v in prop.values if v.param == "static_e")

    for i, x in enumerate((17000.0, 18000.0, 19000.0)):
        _synthetic_line(app, "emc", "polymer.emc", {"static_e": x}, f"p{i}")
    v = proposed()
    assert (v.origin, v.n_history) == ("history", 3) and v.value == pytest.approx(18000.0)
    _history_file().rename(_history_file().with_name("history.old.jsonl"))
    v = proposed()
    assert (v.origin, v.value) == ("user", 25000.0)
    _user_catalog()
    v = proposed()
    assert (v.origin, v.value) == ("team", 15000.0)
    (tmp_path / "team_knowledge" / "catalog.local.yaml").unlink()
    v = proposed()
    assert (v.origin, v.value) == ("builtin", 20000.0)


def test_k3_fixed_value_hook_uses_history(tmp_path):
    """K3 `FitAdvisor`의 고정값이 기준값 다음으로 이력 중앙값을 쓴다(K3가 병합된 뒤 실행)."""
    fit_mod = pytest.importorskip("ap_pkg_matfit.application.fit_advisor")
    fx = make_project(tmp_path / "p", n_cases=1, budgets=BUDGETS, measured=True)
    _user_catalog(FAMILIES)
    app = fx.app()
    app.project_service.set_material_families(ASSIGN)
    fam = "polymer.local_syn_emc"
    adv = fit_mod.FitAdvisor(app.knowledge, app.project_service, app.run_reader)

    def fixed():
        out = adv.advise_plan("static_fit", "bending.3point@1", ["bend_a_front"], ["emc.tens_stress"])
        return next(k for k in out.keys if k.key == "emc.tens_stress")

    k0 = fixed()
    assert k0.action == "fix" and (k0.fixed_value, k0.fixed_source) == (120.0, "catalog")
    for i, x in enumerate((100.0, 110.0, 121.0)):
        _synthetic_line(app, "emc", fam, {"tens_stress": x}, f"p{i}")
    k1 = fixed()
    assert k1.fixed_source == "history" and k1.fixed_value == pytest.approx(110.0)
