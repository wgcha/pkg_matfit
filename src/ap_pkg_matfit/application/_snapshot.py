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


def run_dir(run_id: str) -> str:
    return f"runs/{run_id}"


def write_snapshot(files: ProjectFiles, run_id: str, *, recipe: RecipeSpec, recipe_sha256: str,
                   recipe_path: str, profile: ExecutionProfile, project: ProjectManifest, plan: RunPlan,
                   mode: str, case_ids: Sequence[str], parent_run_id: str | None, created_utc: str) -> None:
    base = f"{run_dir(run_id)}/snapshot"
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
