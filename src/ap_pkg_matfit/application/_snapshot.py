"""실행 스냅샷 기록·재해석 (내부). 제출 시 기록한 스냅샷에서 같은 RunPlan을 다시 만든다."""
from __future__ import annotations

from typing import Literal, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable

from ._codec import decode
from .ports import ExecutionProfile, ProfileCatalog, ProjectFiles, RecipeSpec
from .project_service import ProjectManifest
from .recipe_compiler import RecipeCompiler, RunPlan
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
    base = f"{run_dir(run_id)}/snapshot"
    manifest = files.read_json(f"{run_dir(run_id)}/manifest.json")
    rr = files.read_json(f"{base}/recipe_resolved.json")
    recipe: RecipeSpec = decode(RecipeSpec, rr["recipe"])  # type: ignore[index]
    profile: ExecutionProfile = decode(ExecutionProfile, files.read_json(f"{base}/execution_profile.json"))
    project: ProjectManifest = decode(ProjectManifest, files.read_json(f"{base}/inputs.json")["project"])  # type: ignore[index]
    mode: Literal["recipe", "model_only"] = manifest["mode"]  # type: ignore[index]
    plan = RecipeCompiler(registry, project, catalog, files).compile(
        recipe, profile, recipe_sha256=rr["recipe_sha256"], mode=mode,  # type: ignore[index]
        case_ids=tuple(manifest["case_ids"]))  # type: ignore[index]
    if plan.plan_hash() != expect_plan_hash:
        raise MatfitError(ErrorCode.HASH_MISMATCH, "스냅샷에서 다시 만든 계획의 해시가 제출 때와 다르다")
    return plan
