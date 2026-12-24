"""단계 22 §3.10 추정 항목을 에이전트·서비스가 쓰는 길: `material_knowledge` 상세에 `estimate`·`limit` null, 물리 타당성
판정과 탐색 절대 한계 기본값에는 쓰지 않음, 추정 항목이 없는 family 상세는 그대로(칸 없음)."""
from __future__ import annotations

from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.domain.knowledge.catalog import ESTIMATE_NOTE
from tests.fixtures.agent_project import agent_world

TAPE = "polymer.carrier_tape"


def test_agent_detail_marks_estimates_and_hides_their_limits(tmp_path, monkeypatch):
    w = agent_world(tmp_path, monkeypatch, project=False)
    lst = w.ok("material_knowledge", {}, mode=Mode.READ_ONLY)
    row = next(f for f in lst["families"] if f["family_id"] == TAPE)
    assert row["label_ko"] == "기재 양면테이프(PET·PU, 점착 요소)" and row["params_n"] == 6
    d = w.ok("material_knowledge", {"family_id": TAPE, "include_sources": True}, mode=Mode.READ_ONLY)
    by = {p["param"]: p for p in d["params"]}
    assert set(by) == {"coh_t0", "coh_g1c", "coh_t1", "coh_edot_t", "coh_g1c_inf", "coh_edot_g1"}
    assert all(p["estimate"] is True and p["limit"] is None for p in by.values())
    assert (by["coh_t1"]["unit"], by["coh_g1c_inf"]["unit"], by["coh_edot_t"]["unit"]) == ("MPa", "N/mm", "1/s")
    assert by["coh_g1c_inf"]["typical"] == 0.25 and by["coh_g1c_inf"]["range"] == [0.05, 1.4]
    assert d["models"] == [{"mode": "cohesive", "hardening": "none", "tests": ["tape.static@1"]}]
    assert all(n["note"].startswith(ESTIMATE_NOTE) for n in d["untrusted"]["notes"])
    assert d["untrusted"]["truncated"] is False and d["sources_more"] == 0
    # 추정 항목이 없는 family 상세에는 estimate 칸이 없고 limit은 그대로
    psa = w.ok("material_knowledge", {"family_id": "polymer.psa"}, mode=Mode.READ_ONLY)
    assert all("estimate" not in p and p["limit"] for p in psa["params"])


def test_estimates_are_not_judged_and_give_no_default_limits(tmp_path, monkeypatch):
    w = agent_world(tmp_path, monkeypatch, n_cases=1, budgets=(4, 3))
    ps = w.app.project_service
    ps.set_material_families({"emc": TAPE})
    ps.update_baseline({"emc.coh_t1": 40.0, "emc.coh_g1c_inf": 20.0})        # 추정 범위 밖, 모델 범위 안
    d = w.ok("plausibility_check", mode=Mode.READ_ONLY)
    assert not [f for f in d["findings"] if f["key"].startswith("emc.coh_")]
    assert d["worst"] in ("ok", "unclassified")
    assert not [k for k in w.app.knowledge.default_limits({"emc": TAPE})]      # 추정 항목 → 기본 한계 없음
    assert "emc.coh_t0" in w.app.knowledge.default_limits({"emc": "polymer.psa"})
