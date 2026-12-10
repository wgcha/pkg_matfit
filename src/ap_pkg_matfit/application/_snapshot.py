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
    `registry`·`catalog`는 호출 호환을 위해 받는다(계획 판독에는 쓰지 않는다)."""
    del registry, catalog
    data = files.read_json(f"{run_dir(run_id)}/snapshot/plan.json")
    raw = data.get("plan") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        raise MatfitError(ErrorCode.HASH_MISMATCH, "동결 계획(snapshot/plan.json)의 형식이 올바르지 않다")
    if content_hash(raw) != expect_plan_hash:
        raise MatfitError(ErrorCode.HASH_MISMATCH, "동결 계획의 해시가 제출 때와 다르다")
    return decode(RunPlan, _legacy_defaults(raw))  # type: ignore[no-any-return]


def _legacy_defaults(raw: dict) -> dict:
    """Wave 도입 전 계획(`wave` 없음)은 모두 직렬이었다: 빠진 `wave`를 index로 채운다(해시 확인 뒤 사본)."""
    stages = raw.get("stages")
    if not isinstance(stages, list) or all(isinstance(s, dict) and "wave" in s for s in stages):
        return raw
    out = dict(raw)
    out["stages"] = [dict(s, wave=s.get("index", 0)) if isinstance(s, dict) and "wave" not in s else s
                     for s in stages]
    return out
