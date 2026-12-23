"""실행 스냅샷 기록·판독 (내부). 제출 때 동결한 RunPlan을 워커가 그대로 읽는다."""
from __future__ import annotations

from typing import Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable

from ._codec import decode
from .ports import ExecutionProfile, ProfileCatalog, ProjectFiles, RecipeSpec
from .project_service import ProjectManifest
from .recipe_compiler import RunPlan
from .registry import Registry
from .verify_plan import VerifyPlan


POLICY_DIR = "config/profiles/preauthorization"
POLICY_SNAPSHOT = "snapshot/preauthorization_policy.json"   # 실행 폴더 기준


def run_dir(run_id: str) -> str:
    return f"runs/{run_id}"


def _snapshot_policy(files: ProjectFiles, run_id: str, recipe: RecipeSpec) -> dict | None:
    """사전 승인 레시피면 제출 시점의 정책 파일을 실행 스냅샷에 바이트 그대로 복사하고 해시를 고정한다.

    승인 평가는 이 스냅샷만 쓴다(제출 뒤 프로젝트 정책 파일을 바꿔도 이 실행에는 영향 없음)."""
    pub = recipe.publish
    if pub.approval_mode != "preauthorized" or not pub.preauthorization_policy:
        return None
    src = f"{POLICY_DIR}/{pub.preauthorization_policy}.json"
    if not files.exists(src):
        return None
    ref = files.write_bytes_atomic(f"{run_dir(run_id)}/{POLICY_SNAPSHOT}", files.read_bytes(src),
                                   kind="preauthorization_policy")
    return {"policy_id": pub.preauthorization_policy, "path": ref.path, "sha256": ref.sha256}


def write_snapshot(files: ProjectFiles, run_id: str, *, recipe: RecipeSpec, recipe_sha256: str,
                   recipe_path: str, profile: ExecutionProfile, project: ProjectManifest, plan: RunPlan,
                   mode: str, case_ids: Sequence[str], parent_run_id: str | None, created_utc: str) -> None:
    base = f"{run_dir(run_id)}/snapshot"
    policy = _snapshot_policy(files, run_id, recipe)
    files.write_json_atomic(f"{base}/recipe_resolved.json",
                            {"recipe": recipe, "recipe_sha256": recipe_sha256, "recipe_path": recipe_path},
                            kind="recipe_resolved")
    files.write_json_atomic(f"{base}/plan.json", {"plan_hash": plan.plan_hash(), "plan": plan}, kind="plan")
    files.write_json_atomic(f"{base}/inputs.json", {
        "project": project,
        "observations": [ref for st in plan.stages for ref in st.observations],
    }, kind="inputs")
    files.write_json_atomic(f"{base}/execution_profile.json", profile, kind="execution_profile")
    files.write_json_atomic(f"{run_dir(run_id)}/manifest.json", {
        "run_id": run_id, "mode": mode, "case_ids": list(case_ids), "recipe_path": recipe_path,
        "recipe_id": recipe.id, "recipe_revision": recipe.revision, "recipe_sha256": recipe_sha256,
        "parent_run_id": parent_run_id, "created_utc": created_utc, "plan_hash": plan.plan_hash(),
        "app_build": plan.app_build, "plugin_refs": to_jsonable(plan.plugin_refs),
        "preauthorization_policy": policy,
    }, kind="run_manifest")


def load_plan(files: ProjectFiles, registry: Registry, catalog: ProfileCatalog, run_id: str,
              expect_plan_hash: str) -> RunPlan:
    """제출 때 동결한 `snapshot/plan.json`의 계획을 그대로 읽는다(재컴파일하지 않는다).

    원본 dict의 `content_hash`가 `expect_plan_hash`와 같아야 한다(다르면 스냅샷 변조 → HASH_MISMATCH).
    원본 dict로 해시를 재므로 필드가 늘어난 뒤에도 이전 버전에서 제출된 실행이 재개된다.
    `registry`·`catalog`는 호출 호환을 위해 받는다(계획 판독에는 쓰지 않는다).
    가상검증 실행(단계 19)이면 INVALID_STATE(최적화 계획이 없다: 발행·승인·추가 탐색·모델 미리보기 거절). 원본 dict의
    `mode`만 보고 판독 전에 거절하므로 읽을 수 없는 verify 계획(예: 고치기 전 `RunService.submit(mode="verify")`가 남긴
    RunPlan)도 INVALID_STATE다 — worker `after_run`(발행)이 예외 없이 건너뛴다."""
    del registry, catalog
    raw = _raw_plan(files, run_id, expect_plan_hash)
    if raw.get("mode") == "verify":
        raise MatfitError(ErrorCode.INVALID_STATE, "가상검증 실행에는 최적화 계획이 없다")
    return decode(RunPlan, _legacy_defaults(raw))  # type: ignore[no-any-return]


def _raw_plan(files: ProjectFiles, run_id: str, expect_plan_hash: str) -> dict:
    """`snapshot/plan.json`의 원본 계획 dict(해시 확인 뒤)."""
    data = files.read_json(f"{run_dir(run_id)}/snapshot/plan.json")
    raw = data.get("plan") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        raise MatfitError(ErrorCode.HASH_MISMATCH, "실행 시작 때 저장한 계획(snapshot/plan.json)의 형식이 올바르지 않다")
    if content_hash(raw) != expect_plan_hash:
        raise MatfitError(ErrorCode.HASH_MISMATCH, "실행 시작 때 저장한 계획이 실행 요청 때와 다릅니다")
    return raw


def load_any_plan(files: ProjectFiles, run_id: str, expect_plan_hash: str) -> RunPlan | VerifyPlan:
    """동결 계획(해시 확인 뒤): 원본 dict의 `mode`가 "verify"면 VerifyPlan, 아니면 RunPlan."""
    raw = _raw_plan(files, run_id, expect_plan_hash)
    if raw.get("mode") == "verify":
        return decode(VerifyPlan, raw)  # type: ignore[no-any-return]
    return decode(RunPlan, _legacy_defaults(raw))  # type: ignore[no-any-return]


def load_verify_plan(files: ProjectFiles, run_id: str, expect_plan_hash: str) -> VerifyPlan:
    """가상검증 동결 계획. 최적화·모델 생성 실행이면 INVALID_STATE."""
    plan = load_any_plan(files, run_id, expect_plan_hash)
    if not isinstance(plan, VerifyPlan):
        raise MatfitError(ErrorCode.INVALID_STATE, "가상검증 실행이 아니다")
    return plan


def write_verify_snapshot(files: ProjectFiles, run_id: str, *, study: object, study_hash: str, plan: VerifyPlan,
                          profile: ExecutionProfile, project: ProjectManifest, created_utc: str) -> None:
    """가상검증 실행 스냅샷(단계 19 §4.2): 설정·동결 계획·제출 때 프로젝트·관측 참조·실행 프로필·manifest."""
    base = f"{run_dir(run_id)}/snapshot"
    files.write_json_atomic(f"{base}/study.json", {"study": study, "study_hash": study_hash}, kind="verify_study")
    files.write_json_atomic(f"{base}/plan.json", {"plan_hash": plan.plan_hash(), "plan": plan}, kind="plan")
    observations = list({c.observation.path: c.observation for c in plan.cells if c.observation is not None}.values())
    files.write_json_atomic(f"{base}/inputs.json", {"project": project, "observations": observations}, kind="inputs")
    files.write_json_atomic(f"{base}/execution_profile.json", profile, kind="execution_profile")
    files.write_json_atomic(f"{run_dir(run_id)}/manifest.json", {
        "run_id": run_id, "mode": "verify", "study_hash": study_hash, "plan_hash": plan.plan_hash(),
        "created_utc": created_utc, "app_build": plan.app_build, "plugin_refs": to_jsonable(plan.plugin_refs),
        "profile_id": profile.profile_id, "parent_run_id": None, "recipe_id": "", "recipe_path": "",
        "variants": len(plan.variants), "cases": len(plan.cases), "cells": len(plan.cells),
        "excluded": len(plan.excluded),
    }, kind="run_manifest")


def run_mode(files: ProjectFiles, run_id: str) -> str:
    """실행 종류(`manifest.json`의 mode: recipe·model_only·verify). 못 읽으면 ""."""
    rel = f"{run_dir(run_id)}/manifest.json"
    try:
        data = files.read_json(rel) if files.exists(rel) else None
    except (MatfitError, ValueError, OSError):
        return ""
    mode = data.get("mode") if isinstance(data, dict) else None
    return mode if isinstance(mode, str) else ""


def _legacy_defaults(raw: dict) -> dict:
    """Wave 도입 전 계획(`wave` 없음)은 모두 직렬이었다: 빠진 `wave`를 index로 채운다(해시 확인 뒤 사본)."""
    stages = raw.get("stages")
    if not isinstance(stages, list) or all(isinstance(s, dict) and "wave" in s for s in stages):
        return raw
    out = dict(raw)
    out["stages"] = [dict(s, wave=s.get("index", 0)) if isinstance(s, dict) and "wave" not in s else s
                     for s in stages]
    return out
