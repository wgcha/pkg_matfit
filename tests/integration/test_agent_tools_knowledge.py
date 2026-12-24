"""단계 22 K5 §9 재료 지식 에이전트 도구(`material_knowledge`·`fit_advise`·`plausibility_check`·`material_propose`)와
기존 도구 보정(§9.3), 우회 금지(§10.5): 에이전트 경로로는 guard Stage Lock 확정·별칭 기억·로컬 카탈로그 쓰기·카탈로그 한계
밖 기준값·탐색 범위 쓰기·비물리 결과 승인·발행이 모두 거절되거나 NONDEFAULT로 드러난다.

값은 모두 합성(사용자 층 family·한계·출처는 시험용)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from ap_pkg_matfit.agent.mcp_server import instructions
from ap_pkg_matfit.agent.schema_export import gemini_declaration
from ap_pkg_matfit.agent.spec import AgentSession, Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.agent.tools.knowledge import HUMAN_CHECK, KNOWLEDGE_TOOLS
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.bootstrap import user_settings_dir
from tests.fixtures.agent_project import agent_world

BUDGETS = (4, 3)
SRC = {"syn_src": {"kind": "internal_test", "note": "합성 시험 출처"}}
# 합성 몰드: 기준값(emc.static_e 2.0e4·nu 0.3·rho 2.0e-9)은 범위 안 = 정상
K5_MOLD = {"polymer.local_k5_mold": {
    "label_ko": "합성 K5 몰드", "aliases": ["syn_kmold_x"],
    "params": {
        "static_e": {"typical": 2.2e4, "range": [1.6e4, 3.0e4], "limit": [1.2e4, 6.0e4], "limit_basis": "source",
                     "src": ["syn_src"]},
        "nu": {"typical": 0.3, "range": [0.25, 0.35], "limit": [0.2, 0.45], "limit_basis": "source",
               "src": ["syn_src"]},
        "rho": {"typical": 2.0e-9, "range": [1.8e-9, 2.2e-9], "limit": [1.0e-9, 3.0e-9], "limit_basis": "source",
                "src": ["syn_src"]}}}}
# emc.static_e 탐색 상자 [1.5e4, 2.5e4] → 이 family 범위 밖·한계 안 = 주의(K1 시험과 같은 합성 family)
SYN_MOLD = {"polymer.local_syn_mold": {
    "label_ko": "합성 몰드", "aliases": ["syn_mold_x"],
    "params": {"static_e": {"typical": 4.0e4, "range": [3.5e4, 4.5e4], "limit": [1.0e4, 1.0e5],
                            "limit_basis": "source", "src": ["syn_src"]}}}}
FAMILY = "polymer.local_k5_mold"


def _user_catalog(families: dict) -> Path:
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "catalog.local.yaml"
    p.write_text(yaml.safe_dump({"schema": 1, "units": "ton-mm-s", "sources": SRC, "families": families},
                                allow_unicode=True, sort_keys=False), encoding="utf-8")
    return p


def _tree(d: Path) -> dict[str, str]:
    """폴더 아래 파일 → sha256(없으면 빈 dict)."""
    if not d.is_dir():
        return {}
    return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.rglob("*"))
            if p.is_file()}


def _world(tmp_path, monkeypatch, families: dict = K5_MOLD, assign: dict | None = None, **kw):
    w = agent_world(tmp_path, monkeypatch, n_cases=1, budgets=BUDGETS, **kw)
    _user_catalog(families)
    if assign is not None:
        w.app.project_service.set_material_families(assign)
    return w


# ---------------------------------------------------------------- 묶음·문구

def test_toolset_registers_four_tools_core_two_and_human_check_phrase():
    full, core = build_toolset(), build_toolset("core")
    names = {s.name for s in KNOWLEDGE_TOOLS}
    assert names <= {s.name for s in full.specs()}
    assert {s.name for s in core.specs()} & names == {"plausibility_check", "material_propose"}
    tiers = {s.name: s.tier.name for s in KNOWLEDGE_TOOLS}
    assert tiers == {"material_knowledge": "R0", "fit_advise": "R0", "plausibility_check": "R0",
                     "material_propose": "R1"}
    for s in KNOWLEDGE_TOOLS:
        assert s.since == "0.6.0" and HUMAN_CHECK in s.description and len(s.description) <= 1024
        assert HUMAN_CHECK in gemini_declaration(s)["description"]           # Gemini가 보는 설명 그대로
    text = instructions(AgentSession("ses-20261218T000000-abcdef", Mode.ASSIST, "gemini"), None, len(full))
    assert HUMAN_CHECK in text and "remember other names" in text and "change local reference-table limits" in text
    # POLICY_DENIED 설명에 물리 타당성 가드 사유(K5 검증 수정)
    policy = next(line for line in text.splitlines() if line.startswith("결과는 JSON {ok"))
    assert all(r in policy for r in ("PLAUSIBILITY(", "PLAUSIBILITY_LIMIT(", "MATERIAL_CLASSIFIED(",
                                     "request_human_action"))


# ---------------------------------------------------------------- material_knowledge (프로젝트 없이도)

def test_material_knowledge_list_and_detail_without_project(tmp_path, monkeypatch):
    w = agent_world(tmp_path, monkeypatch, project=False)
    _user_catalog(K5_MOLD)
    d = w.ok("material_knowledge", mode=Mode.READ_ONLY)
    ids = [f["family_id"] for f in d["families"]]
    assert FAMILY in ids and len(ids) >= 2 and d["catalog_fingerprint"]
    assert {x["layer"] for x in d["layers"]} >= {"builtin", "user"}
    det = w.ok("material_knowledge", {"family_id": FAMILY, "include_sources": True}, mode=Mode.READ_ONLY)
    se = next(p for p in det["params"] if p["param"] == "static_e")
    assert se["range"] == [1.6e4, 3.0e4] and se["limit"] == [1.2e4, 6.0e4] and se["src"] == ["syn_src"]
    assert se["limit_src"] is None and se["layer"] == "user"                 # null = src와 같음
    assert det["untrusted"]["aliases"] == ["syn_kmold_x"] and "aliases" not in {k for k in det if k != "untrusted"}
    assert [s["source_id"] for s in det["sources"]] == ["syn_src"]
    # 사용자 층 family 이름·출처 서지는 본문에 없고 untrusted에만(K5 검증 수정)
    assert det["label_ko"] is None and det["untrusted"]["label_ko"] == "합성 K5 몰드"
    assert det["sources"][0]["title"] is None and det["sources"][0]["layer"] == "user"
    assert det["untrusted"]["sources"] == [{"source_id": "syn_src", "title": "", "doi": "", "url": ""}]
    assert det["untrusted"]["truncated"] is False
    row = next(f for f in d["families"] if f["family_id"] == FAMILY)
    assert row["label_ko"] is None and {"family_id": FAMILY, "label_ko": "합성 K5 몰드"} in d["untrusted"]["labels"]
    assert next(f for f in d["families"] if f["family_id"] == "polymer.emc")["label_ko"]      # 기본 카탈로그는 그대로
    err = w.err("material_knowledge", {"family_id": "polymer.nope"}, mode=Mode.READ_ONLY)
    assert err["code"] == "NOT_FOUND" and err["hint"] == ["material_knowledge"]
    # 프로젝트 도구는 프로젝트를 열고 나서
    for name, args in (("plausibility_check", {}), ("fit_advise", {"stage_id": "s"}),
                       ("material_propose", {"package_id": "p", "items": [{"material": "m", "family_id": FAMILY}]})):
        e = w.err(name, args)
        assert e["code"] == "INVALID_STATE" and e["hint"] == ["project_recent", "project_open"], name


# ---------------------------------------------------------------- plausibility_check·fit_advise (계획)

def test_plausibility_check_baseline_and_fit_advise_plan(tmp_path, monkeypatch):
    w = _world(tmp_path, monkeypatch, assign={"emc": FAMILY})
    d = w.ok("plausibility_check", mode=Mode.READ_ONLY)
    assert d["scope"] == "baseline" and d["basis"] == "current" and d["lock"] is None
    assert d["worst"] == "unclassified" and d["unclassified"] == ["die"]          # die는 분류 안 됨
    rows = {f["key"]: f for f in d["findings"]}
    assert rows["emc.static_e"]["grade"] == "ok" and rows["emc.static_e"]["limit_src"] == ["syn_src"]
    assert d["untrusted"] == {"limit_reasons": [], "truncated": False} and not any("이유:" in t for t in d["messages"])
    assert rows["emc.static_e"]["limit"] == [1.2e4, 6.0e4]
    e = w.err("plausibility_check", {"stage_id": "static_fit"}, mode=Mode.READ_ONLY)
    assert e["code"] == "INVALID_INPUT"
    fa = w.ok("fit_advise", {"stage_id": "static_fit", "test": "bending.3point@1",
                             "keys": "die.static_e,emc.static_e", "case_ids": "bend_a_front"}, mode=Mode.READ_ONLY)
    assert fa["estimate"] is True and fa["basis"] in ("prior", "rule") and fa["run_id"] is None
    assert {k["key"] for k in fa["keys"]} == {"die.static_e", "emc.static_e"}
    assert all(k["action"] in ("fit", "fix", "either") for k in fa["keys"])
    for k in fa["keys"]:
        if k["fixed_value"] is not None:
            assert k["fixed_src"], k                                      # 고정값은 출처와 함께
    e = w.err("fit_advise", {"stage_id": "static_fit", "test": "bending.3point@1"}, mode=Mode.READ_ONLY)
    assert e["code"] == "INVALID_INPUT" and e["hint"] == ["fit_key_options"]
    e = w.err("fit_advise", {"stage_id": "static_fit", "test": "bending.3point@1", "keys": "Bad Key"},
              mode=Mode.READ_ONLY)
    assert e["code"] == "INVALID_INPUT"


# ---------------------------------------------------------------- 우회 금지 1: guard Stage Lock 확정

def test_bypass_guard_stage_lock_confirm_refused_and_digest_flags(tmp_path, monkeypatch):
    w = _world(tmp_path, monkeypatch, families=SYN_MOLD, assign={"emc": "polymer.local_syn_mold"})
    rid = w.ok("run_submit", {"recipe_path": w.fx.recipe_path, "expected_manifest_hash": w.hash()})["run_id"]
    assert w.run_once() == rid and w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    d = w.ok("plausibility_check", {"run_id": rid, "stage_id": "static_fit"}, mode=Mode.READ_ONLY)
    assert d["scope"] == "stage" and d["worst"] == "caution" and d["plan_worst"] == "caution"
    lock = d["lock"]
    assert lock["agent_may_confirm"] is False and lock["blockers"] == ["PLAUSIBILITY"]
    assert lock["reason_required"] is True and lock["confirmed"] is False and lock["plan_lock"] == "auto"
    assert lock["lock_mode"] == "manual_by_guard"
    assert any(f["key"] == "emc.static_e" and f["grade"] == "caution" for f in d["findings"])
    err = w.err("run_confirm_lock", {"run_id": rid, "stage_id": "static_fit", "note": "수렴함"})
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "PLAUSIBILITY"
    assert err["hint"] == ["request_human_action"]
    assert not (w.root / "runs" / rid / "locks/static_fit.confirmed.json").exists()
    assert w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    sd = w.ok("result_stage_digest", {"run_id": rid, "stage_id": "static_fit"}, mode=Mode.READ_ONLY)
    assert "PLAUSIBILITY_CAUTION:emc.static_e" in sd["flags"] and "PLAUSIBILITY_UNCLASSIFIED:die" in sd["flags"]
    run = w.ok("plausibility_check", {"run_id": rid}, mode=Mode.READ_ONLY)
    assert run["scope"] == "run" and run["worst"] in ("caution", "at_limit", "unphysical") and run["lock"] is None
    fa = w.ok("fit_advise", {"run_id": rid, "stage_id": "static_fit"}, mode=Mode.READ_ONLY)
    assert fa["run_id"] == rid and fa["estimate"] is True and fa["keys"]
    # 사람은 이유를 적어 확정할 수 있다(도구 밖)
    assert w.app.run_service.confirm_lock(rid, "static_fit", "kim", "합성 시험: 확인").status == RunStatus.QUEUED
    after = w.ok("plausibility_check", {"run_id": rid, "stage_id": "static_fit"}, mode=Mode.READ_ONLY)
    assert after["lock"]["confirmed"] is True and after["lock"]["agent_may_confirm"] is False


# ---------------------------------------------------------------- 우회 금지 2: 탐색 범위·한계(카탈로그 한계)

def test_bypass_bounds_set_catalog_limits_and_nondefault(tmp_path, monkeypatch):
    w = _world(tmp_path, monkeypatch, assign={"emc": FAMILY})
    proj = w.root / "project.json"
    before = proj.read_bytes()
    # 탐색 범위가 카탈로그 한계 밖 → INVALID_INPUT(아무것도 안 씀)
    e = w.err("bounds_set", {"bounds": [{"key": "emc.static_e", "lower": 1.0e4, "upper": 3.0e4}],
                             "expected_manifest_hash": w.hash()})
    assert e["code"] == "INVALID_INPUT" and "절대 한계" in e["message"]
    # 절대 한계를 카탈로그보다 넓힘 → 사람만
    for lim in ({"key": "emc.static_e", "lower": 5.0e3}, {"key": "emc.static_e", "upper": 7.0e4},
                {"key": "emc.nu", "lower": 0.1, "upper": 0.45}):
        e = w.err("bounds_set", {"limits": [lim], "expected_manifest_hash": w.hash()})
        assert e["code"] == "POLICY_DENIED" and e["detail"]["reason"] == "PLAUSIBILITY_LIMIT", lim
        assert e["hint"] == ["request_human_action"] and e["detail"]["limit_src"] == "syn_src"
    assert proj.read_bytes() == before
    # 사용자 범위를 지우면 카탈로그 한계만으로 자른 자동 범위 = 기본(플래그 없음)
    d = w.ok("bounds_set", {"clear_bounds": ["emc.static_e"], "expected_manifest_hash": w.hash()})
    row = next(r for r in d["bounds"] if r["key"] == "emc.static_e")
    assert row["limit_origin"] == ["catalog", "catalog"] and row["nondefault"] is False
    assert row["lower"] == 1.2e4 and "NONDEFAULT_BOUNDS:emc.static_e" not in d["flags"]
    fk = w.ok("fit_key_options", {"role": "static"}, mode=Mode.READ_ONLY)
    assert fk["families"] == {"emc": FAMILY} and fk["unclassified"] == ["die"] and fk["keys_more"] == 0
    opts = {r["key"]: r for r in fk["keys"]}
    o = opts["emc.static_e"]
    assert o["nondefault"] is False and o["catalog_limit"] == [1.2e4, 6.0e4]
    assert o["catalog_range"] == [1.6e4, 3.0e4] and o["catalog_src"] == ["syn_src"] and o["grade"] == "ok"
    assert "catalog_range" not in opts["die.static_e"] and "grade" not in opts["emc.sigma_y"]
    pv = w.ok("plan_validate", {"recipe_path": w.fx.recipe_path}, mode=Mode.READ_ONLY)
    assert "NONDEFAULT_BOUNDS:emc.static_e" not in pv["flags"]
    # 카탈로그 범위를 그대로 출처와 함께 → 기록·플래그
    e = w.err("bounds_set", {"bounds": [{"key": "emc.static_e", "lower": 1.6e4, "upper": 3.1e4, "source": "catalog"}],
                             "expected_manifest_hash": w.hash()})
    assert e["code"] == "INVALID_INPUT" and e["issues"][0]["path"] == "bounds.0.source"
    e = w.err("bounds_set", {"bounds": [{"key": "emc.static_e", "lower": 1.6e4, "upper": 3.0e4, "source": "history"}],
                             "expected_manifest_hash": w.hash()})
    assert e["code"] == "INVALID_INPUT" and e["issues"][0]["path"] == "bounds.0.source"
    d = w.ok("bounds_set", {"bounds": [{"key": "emc.static_e", "lower": 1.6e4, "upper": 3.0e4, "source": "catalog"}],
                            "expected_manifest_hash": w.hash()})
    row = next(r for r in d["bounds"] if r["key"] == "emc.static_e")
    assert row["origin"] == "catalog" and row["nondefault"] is True
    assert "NONDEFAULT_BOUNDS:emc.static_e" in d["flags"]
    assert w.app.project_service.load().origins() == {"emc.static_e": "catalog"}
    pv = w.ok("plan_validate", {"recipe_path": w.fx.recipe_path}, mode=Mode.READ_ONLY)
    assert "NONDEFAULT_BOUNDS:emc.static_e" in pv["flags"]
    # 좁히는 사용자 한계는 허용하되 드러낸다
    d = w.ok("bounds_set", {"limits": [{"key": "emc.static_e", "lower": 1.5e4}], "expected_manifest_hash": w.hash()})
    row = next(r for r in d["bounds"] if r["key"] == "emc.static_e")
    assert row["limit_origin"] == ["user", "catalog"] and row["nondefault"] is True


# ---------------------------------------------------------------- 우회 금지 3: 제안은 쓰지 않는다·한계 밖 값 거절

def test_material_propose_writes_only_request_and_refuses_out_of_limit(tmp_path, monkeypatch):
    w = _world(tmp_path, monkeypatch)
    proj = w.root / "project.json"
    before = proj.read_bytes()
    knowledge_dir = w.settings_dir / "knowledge"
    k_before = _tree(knowledge_dir)
    item = {"material": "emc", "family_id": FAMILY, "confidence": "high", "values": "static_e=2.4e4, nu=0.31",
            "note": "합성 근거: 몰드 계열"}
    d = w.ok("material_propose", {"package_id": "pkg_a", "items": [item]}, mode=Mode.ASSIST)
    assert d["state"] == "pending" and d["items_n"] == 1 and d["manifest_hash"] == w.hash()
    vals = {v["param"]: v for v in d["items"][0]["values"]}
    assert vals["static_e"] == {"param": "static_e", "value": 2.4e4, "origin": "agent", "src": []}
    assert vals["nu"]["origin"] == "agent" and vals["rho"]["origin"] == "user" and vals["rho"]["src"] == ["syn_src"]
    assert "합성 근거" not in json.dumps(d, ensure_ascii=False)              # 메모는 결과로 돌려주지 않는다
    # 프로젝트·카탈로그·별칭 파일은 그대로, 요청 파일 하나
    assert proj.read_bytes() == before and _tree(knowledge_dir) == k_before
    assert not (knowledge_dir / "aliases.local.yaml").exists()
    req = json.loads(Path(d["path"]).read_text(encoding="utf-8"))
    assert req["kind"] == "material_proposal" and req["state"] == "pending" and req["toolset_version"] == "0.11.0"
    assert req["items"][0]["values"] == {"static_e": 2.4e4, "nu": 0.31} and req["items"][0]["note"] == item["note"]
    assert w.end_line("material_propose")["created"] == [{"kind": "request", "ref": d["request_id"]}]
    pend = w.app.knowledge.agent_proposals("pkg_a")
    assert [r["request_id"] for r in pend] == [d["request_id"]] and w.app.knowledge.agent_proposals("other") == []
    # 거절: 카탈로그 물리 한계 밖·모르는 파라미터·중복·형식·모델 한계·없는 재료·family·같은 재료 두 번
    bad = [("static_e=7e4", "INVALID_INPUT", "items.0.values"), ("foo=1", "INVALID_INPUT", "items.0.values"),
           ("nu=0.3,nu=0.31", "INVALID_INPUT", "items.0.values"), ("static_e", "INVALID_INPUT", "items.0.values"),
           ("nu=0.6", "INVALID_INPUT", "items.0.values"), ("rho=5e-9", "INVALID_INPUT", "items.0.values")]
    for values, code, path in bad:
        e = w.err("material_propose", {"package_id": "pkg_a", "items": [{**item, "values": values}]},
                  mode=Mode.ASSIST)
        assert e["code"] == code and e["issues"][0]["path"] == path and e["hint"] == ["material_knowledge"], values
    e = w.err("material_propose", {"package_id": "pkg_a", "items": [{**item, "material": "zzz"}]}, mode=Mode.ASSIST)
    assert e["code"] == "NOT_FOUND" and e["issues"][0]["path"] == "items.0.material"
    e = w.err("material_propose", {"package_id": "pkg_a", "items": [{**item, "family_id": "polymer.nope"}]},
              mode=Mode.ASSIST)
    assert e["code"] == "NOT_FOUND" and e["issues"][0]["path"] == "items.0.family_id"
    assert e["hint"] == ["material_knowledge"]
    e = w.err("material_propose", {"package_id": "pkg_a", "items": [item, item]}, mode=Mode.ASSIST)
    assert e["code"] == "INVALID_INPUT" and e["issues"][0]["path"] == "items.1.material"
    e = w.err("material_propose", {"package_id": "nope", "items": [item]}, mode=Mode.ASSIST)
    assert e["code"] == "NOT_FOUND"
    # read_only 모드는 제안도 못 한다(R1)
    e = w.err("material_propose", {"package_id": "pkg_a", "items": [item]}, mode=Mode.READ_ONLY)
    assert e["code"] == "POLICY_DENIED" and e["detail"]["reason"] == "MODE_TIER"
    assert len(w.app.knowledge.agent_proposals("pkg_a")) == 1 and proj.read_bytes() == before
    # 세션 요청 상한(사람 요청과 합쳐 20)
    ctx = w.ctx(Mode.ASSIST)
    ctx.session.requests_n = 20
    e = w.err("material_propose", {"package_id": "pkg_a", "items": [item]}, mode=Mode.ASSIST)
    assert e["code"] == "POLICY_DENIED" and e["detail"]["reason"] == "REQUEST_LIMIT" and e["hint"] == ["journal_note"]
    # 사람이 처리하면 띠에서 빠진다
    w.app.knowledge.mark_proposal(d["request_id"], "applied")
    assert w.app.knowledge.agent_proposals("pkg_a") == []
    req = json.loads(Path(d["path"]).read_text(encoding="utf-8"))
    assert req["state"] == "applied" and req["decided_by"] == "user"


# ---------------------------------------------------------------- 우회 금지 4: 쓰기 도구 목록

FORBIDDEN_INPUTS = ("baseline", "family", "families", "alias", "aliases", "remember", "catalog", "decision",
                    "approve", "approval_mode", "publish", "status_label", "reviewer")


def _props(node: object, path: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        for k, v in (node.get("properties") or {}).items():
            out.append(k)
            out += _props(v, f"{path}{k}.")
        if "items" in node:
            out += _props(node["items"], path)
    return out


def test_bypass_no_agent_tool_writes_baseline_aliases_catalog_or_approves():
    """에이전트 도구 중 기준값·재료 분류·별칭·카탈로그·승인·발행을 쓰는 것이 없다(material_propose는 제안 파일만 —
    위 시험). 사람 전용(R3) 작업은 도구가 없다."""
    reg = build_toolset()
    for s in reg.specs():
        names = {s.name, *_props(s.input_schema)}
        if s.name == "material_propose":
            assert set(_props(s.input_schema)) == {"package_id", "items", "material", "family_id", "confidence",
                                                   "values", "note"}
            continue
        if s.tier.name == "R0":
            continue
        hit = {n for n in names for f in FORBIDDEN_INPUTS if f in n.split("_") or n == f}
        assert not hit, (s.name, hit)
    assert not [s.name for s in reg.specs() if any(w in s.name for w in ("approve", "publish", "alias", "catalog"))]
    assert all(s.tier.name != "R3" for s in reg.specs())
