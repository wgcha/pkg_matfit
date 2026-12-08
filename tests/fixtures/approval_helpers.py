"""승인·발행 시험 도우미: 수동 결정 생성, 사전 승인 레시피·정책 설정."""
from __future__ import annotations

import json

from ap_pkg_matfit.application.approval_service import ApprovalDecision, make_decision_id

POLICY_ID = "auto_release_v1"


def decision(app, run_id: str, verdict: str, clock, *, result_hash: str | None = None,
             reviewer: str = "eng.kim", reason: str = "검토 완료") -> ApprovalDecision:
    clock.advance(1.0)
    now = clock.now_utc()
    h = result_hash if result_hash is not None else app.approval_service.frozen_result_hash(run_id)
    did = make_decision_id(now, {"run_id": run_id, "verdict": verdict, "reviewer": reviewer})
    return ApprovalDecision(did, run_id, "manual", verdict, reviewer, now, reason, h)  # type: ignore[arg-type]


def make_preauthorized(fx, *, with_policy: bool = True, allow_warnings: bool = False) -> None:
    p = fx.root / fx.recipe_path
    text = p.read_text(encoding="utf-8").replace(
        "  approval_mode: manual\n", f"  approval_mode: preauthorized\n  preauthorization_policy: {POLICY_ID}\n")
    p.write_text(text, encoding="utf-8", newline="\n")
    if with_policy:
        pol = fx.root / "config" / "profiles" / "preauthorization" / f"{POLICY_ID}.json"
        pol.parent.mkdir(parents=True, exist_ok=True)
        pol.write_text(json.dumps({"policy_id": POLICY_ID, "version": 1, "approved_by": "qa.lead",
                                   "allow_warnings": allow_warnings}), encoding="utf-8")
