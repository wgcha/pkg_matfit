"""레시피 → 불변 실행 계획(RunPlan). 모드 차이는 StagePlan 행으로 표현한다(README §6.2)."""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Literal, Sequence

from ap_pkg_matfit import __version__ as APP_BUILD
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec
from ap_pkg_matfit.domain.hashing import content_hash, derive_seed, sha256_bytes
from ap_pkg_matfit.domain.materials import (
    LockedMaterialSet, MaterialModel, ParameterSet, check_key_overlap, verify_lock,
)
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.objectives import ComparisonSet, GatePolicy, ObjectiveSpec, RankEntry
from ap_pkg_matfit.domain.optimization import SearchSpace
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.specimens import CaseSpec

from .ports import ExecutionProfile, ProfileCatalog, ProjectFiles, PublishSpec, RecipeSpec
from .project_service import ProjectManifest, dataset_meta_path
from .registry import Registry

VALIDATION_STAGE_ID = "validation"


@dataclass(frozen=True, slots=True)
class LockSource:
    kind: Literal["internal", "project"]
    ref: str
    sha256: str | None


@dataclass(frozen=True, slots=True)
class ReusePolicy:
    models: bool = True
    jobs: bool = True


@dataclass(frozen=True, eq=False, slots=True)
class StagePlan:
    stage_id: str
    index: int
    kind: Literal["model", "fit", "validate", "compare"]
    test_id: str
    cases: tuple[CaseSpec, ...]
    observations: tuple[ArtifactRef, ...]
    search: SearchSpace | None
    optimizer_ref: str | None
    max_evaluations: int
    batch_size: int
    seed: int
    objective: ObjectiveSpec | None
    gate: GatePolicy | None
    lock_output: str | None
    lock_source: LockSource | None
    result_dir: str
    reuse: ReusePolicy = ReusePolicy()


@dataclass(frozen=True, eq=False, slots=True)
class RunPlan:
    mode: Literal["recipe", "model_only"]
    recipe_id: str
    recipe_revision: int
    recipe_sha256: str
    seed: int
    profile: ExecutionProfile
    package: PackageSpec
    mesh: MeshSpec
    material_model_ref: str
    baseline: ParameterSet
    units: tuple[tuple[str, str], ...]
    stages: tuple[StagePlan, ...]
    comparison_sets: tuple[ComparisonSet, ...]
    validation_required: bool
    publish: PublishSpec
    plugin_refs: tuple[str, ...]
    app_build: str

    def plan_hash(self) -> str:
        return content_hash(self)


def _single_code(issues: Sequence[Issue]) -> ErrorCode:
    codes = {i.code for i in issues if i.severity == "error"}
    return next(iter(codes)) if len(codes) == 1 else ErrorCode.INVALID_INPUT


class RecipeCompiler:
    def __init__(self, registry: Registry, project: ProjectManifest, catalog: ProfileCatalog,
                 files: ProjectFiles) -> None:
        self._reg = registry
        self._project = project
        self._catalog = catalog
        self._files = files

    def compile(self, recipe: RecipeSpec, profile: ExecutionProfile, *, recipe_sha256: str,
                mode: Literal["recipe", "model_only"] = "recipe",
                case_ids: Sequence[str] = ()) -> RunPlan:
        issues: list[Issue] = []

        def bad(path: str, msg: str, code: ErrorCode = ErrorCode.INVALID_INPUT) -> None:
            issues.append(Issue(code, path, msg))

        def lookup(fn, path: str):  # 카탈로그 조회 오류를 Issue로 모은다
            try:
                return fn()
            except MatfitError as e:
                bad(path, e.message, e.code)
                return None

        reg = self._reg
        pi = recipe.project_inputs
        plugin_refs: set[str] = {profile.solver_ref, pi.material_model}
        if profile.solver_ref not in reg.refs("solver"):
            bad("execution_profile.solver_ref", f"등록되지 않은 솔버: {profile.solver_ref}", ErrorCode.NOT_FOUND)
        model: MaterialModel | None = None
        if pi.material_model in reg.refs("material"):
            model = reg.get("material", pi.material_model)  # type: ignore[assignment]
        else:
            bad("project_inputs.material_model", f"등록되지 않은 재료 모델: {pi.material_model}",
                ErrorCode.NOT_FOUND)
        package = self._project.package(pi.package)
        if package is None:
            bad("project_inputs.package", f"알 수 없는 패키지: {pi.package}")
        mesh = lookup(lambda: self._catalog.mesh(pi.mesh), "project_inputs.mesh")
        materials = sorted({la.material for la in package.layers}) if package else []
        specs = {s.name: s for s in model.parameters()} if model else {}
        units = tuple(sorted((f"{m}.{n}", s.unit) for m in materials for n, s in specs.items()))
        bounds = {k: (lo, hi) for k, lo, hi in self._project.search_bounds}
        if model is not None:
            try:
                model.resolve(self._project.baseline)
            except MatfitError as e:
                for i in e.issues or (Issue(e.code, "baseline", e.message),):
                    bad(f"baseline.{i.path}", i.message, i.code)

        def resolve_case(cid: str, path: str) -> CaseSpec | None:
            c = self._project.case(cid)
            if c is None:
                bad(path, f"알 수 없는 케이스: {cid}")
            return c

        def check_case(c: CaseSpec, path: str, test_ref: str | None) -> None:
            if test_ref is not None and c.test_id != test_ref:
                bad(path, f"케이스 시험 {c.test_id} != 단계 시험 {test_ref}")
            if c.test_id not in reg.refs("test"):
                bad(path, f"등록되지 않은 시험: {c.test_id}", ErrorCode.NOT_FOUND)
                return
            plugin_refs.add(c.test_id)
            for i in reg.get("test", c.test_id).validate(c):  # type: ignore[attr-defined]
                bad(f"{path}.{i.path}", i.message, i.code)
            if model is not None and profile.solver_ref in reg.refs("solver"):
                for i in reg.check_combination(profile.solver_ref, c.test_id, pi.material_model):
                    bad(f"{path}.{i.path}", i.message, i.code)

        def observation_ref(c: CaseSpec, path: str) -> ArtifactRef | None:
            if c.dataset_id is None or not self._files.exists(dataset_meta_path(c.dataset_id)):
                bad(path, f"케이스 {c.case_id}의 관측 데이터셋 없음")
                return None
            rel = dataset_meta_path(c.dataset_id)
            data = self._files.read_bytes(rel)
            meta = json.loads(data)
            if meta.get("synthetic") and not profile.synthetic_allowed:
                bad(path, f"합성 데이터셋 {c.dataset_id}는 프로필 {profile.profile_id}에서 쓸 수 없다")
            qc = meta.get("qc")
            if qc is not None and qc.get("verdict") == "fail":
                bad(path, f"데이터셋 {c.dataset_id} 장비 QC 실패: {qc.get('reason', '')}")
            return ArtifactRef(c.dataset_id, rel, "dataset_meta", 1, sha256_bytes(data))

        stages: list[StagePlan] = []
        seen: dict[str, int] = {}
        lock_outputs: dict[str, tuple[int, tuple[str, ...]]] = {}  # "stage.output" → (index, keys)
        fit_case_ids: set[str] = set()
        all_stage_cases: list[str] = []
        for si, st in enumerate(recipe.stages):
            path = f"stages[{si}]"
            if st.id in seen:
                bad(f"{path}.id", f"단계 ID 중복: {st.id}")
            seen[st.id] = si
            if st.test not in reg.refs("test"):
                bad(f"{path}.test", f"등록되지 않은 시험: {st.test}", ErrorCode.NOT_FOUND)
            if st.optimizer.id not in reg.refs("optimizer"):
                bad(f"{path}.optimizer.id", f"등록되지 않은 최적화기: {st.optimizer.id}", ErrorCode.NOT_FOUND)
            plugin_refs.update({st.test, st.optimizer.id})
            if not st.cases:
                bad(f"{path}.cases", "케이스가 없다")
            cases: list[CaseSpec] = []
            obs: list[ArtifactRef] = []
            for ci, cid in enumerate(st.cases):
                c = resolve_case(cid, f"{path}.cases[{ci}]")
                if c is None:
                    continue
                cases.append(c)
                all_stage_cases.append(cid)
                fit_case_ids.add(cid)
                check_case(c, f"{path}.cases[{ci}]", st.test)
                if mode == "recipe":
                    ref = observation_ref(c, f"{path}.cases[{ci}]")
                    if ref is not None:
                        obs.append(ref)
            # Lock 원천
            lock_source: LockSource | None = None
            lock_keys: tuple[str, ...] = ()
            if st.lock_from is not None:
                if st.lock_from.startswith("project:"):
                    body = st.lock_from[len("project:"):]
                    rel, _, sha = body.partition("#sha256=")
                    lock_source = LockSource("project", rel, sha)
                    if not self._files.exists(rel):
                        bad(f"{path}.lock_from", f"Lock 파일 없음: {rel}", ErrorCode.NOT_FOUND)
                    else:
                        try:
                            raw = self._files.read_bytes(rel, sha)
                            lock = LockedMaterialSet.from_json(json.loads(raw))
                            lock_keys = lock.keys
                            if model is not None:
                                for i in verify_lock(lock, model, dict(units)):
                                    bad(f"{path}.lock_from.{i.path}", i.message, i.code)
                        except MatfitError as e:
                            bad(f"{path}.lock_from", e.message, e.code)
                else:
                    src = lock_outputs.get(st.lock_from)
                    if src is None:
                        bad(f"{path}.lock_from", f"선행 단계의 outputs.lock이 아니다: {st.lock_from}")
                    else:
                        lock_keys = src[1]
                    lock_source = LockSource("internal", st.lock_from, None)
                for i in check_key_overlap(
                        LockedMaterialSet("", "", "", "", "", "", 0, "", (), lock_keys, ParameterSet(()), ""),
                        st.material_keys):
                    bad(f"{path}.material_keys.{i.path}", i.message, i.code)
            # 탐색 키
            want_role = "dynamic" if st.lock_from is not None else "static"
            lower: list[float] = []
            upper: list[float] = []
            kunits: list[str] = []
            if not st.material_keys:
                bad(f"{path}.material_keys", "탐색 키가 없다")
            for k in st.material_keys:
                mat, _, name = k.partition(".")
                spec = specs.get(name)
                if model is not None and (spec is None or mat not in materials):
                    bad(f"{path}.material_keys", f"모델 파라미터가 아니다: {k}")
                    continue
                if spec is None:
                    continue
                if k not in lock_keys and spec.role != want_role:
                    bad(f"{path}.material_keys", f"{k} role {spec.role} != 단계 role {want_role}")
                lo, hi = bounds.get(k, (spec.lower, spec.upper))
                lower.append(float(lo))
                upper.append(float(hi))
                kunits.append(spec.unit)
            search = SearchSpace(tuple(st.material_keys), tuple(lower), tuple(upper), tuple(kunits)) \
                if len(lower) == len(st.material_keys) else None
            objective = lookup(lambda: self._catalog.objective(st.objective), f"{path}.objective")
            gate = lookup(lambda: self._catalog.gate(st.gate.profile, st.gate.policy), f"{path}.gate")
            if gate is not None:
                gate = replace(gate, policy=st.gate.policy)
            lock_output = dict(st.outputs).get("lock")
            if lock_output is not None:
                lock_outputs[f"{st.id}.{lock_output}"] = (si, tuple(st.material_keys))
            batch = st.optimizer.batch_size or profile.max_parallel_jobs
            stages.append(StagePlan(
                stage_id=st.id, index=si, kind="fit", test_id=st.test, cases=tuple(cases),
                observations=tuple(obs), search=search, optimizer_ref=st.optimizer.id,
                max_evaluations=st.optimizer.max_evaluations, batch_size=max(1, int(batch)),
                seed=derive_seed(recipe.seed, st.id), objective=objective, gate=gate,
                lock_output=lock_output, lock_source=lock_source, result_dir=f"results/stage{si + 1}",
            ))

        # 독립 검증
        comparison_sets: list[ComparisonSet] = []
        validation_required = False
        if recipe.validation is not None and mode == "recipe":
            v = recipe.validation
            validation_required = v.required_for_release
            vp = lookup(lambda: self._catalog.validation(v.profile), "validation.profile")
            vcases: list[CaseSpec] = []
            vobs: list[ArtifactRef] = []
            for si, set_id in enumerate(v.comparison_sets):
                members = [c for c in self._project.cases if c.comparison_group == set_id]
                if not members:
                    bad(f"validation.comparison_sets[{si}]", f"비교 세트 케이스 없음: {set_id}")
                for c in members:
                    if c.case_id in fit_case_ids:
                        bad(f"validation.comparison_sets[{si}]", f"검증 케이스가 피팅 케이스와 겹침: {c.case_id}")
                    check_case(c, f"validation.{set_id}.{c.case_id}", None)
                    ref = observation_ref(c, f"validation.{set_id}.{c.case_id}")
                    if ref is not None and c not in vcases:
                        vcases.append(c)
                        vobs.append(ref)
                if vp is not None:
                    comparison_sets.append(ComparisonSet(
                        set_id=set_id, condition_id=set_id, metric=vp.metric, better=vp.better,
                        entries=tuple(RankEntry(c.specimen_id, None, None) for c in members),
                        tie_tolerance=vp.tie_tolerance))
            if vcases:
                stages.append(StagePlan(
                    stage_id=VALIDATION_STAGE_ID, index=len(stages), kind="validate",
                    test_id=vcases[0].test_id, cases=tuple(vcases), observations=tuple(vobs),
                    search=None, optimizer_ref=None, max_evaluations=1, batch_size=1,
                    seed=derive_seed(recipe.seed, VALIDATION_STAGE_ID), objective=None, gate=None,
                    lock_output=None, lock_source=None, result_dir="results/validation"))

        if mode == "model_only":
            wanted = list(case_ids) if case_ids else list(dict.fromkeys(all_stage_cases))
            model_rows: list[StagePlan] = []
            for ci, cid in enumerate(wanted):
                c = resolve_case(cid, f"case_ids[{ci}]")
                if c is None:
                    continue
                if case_ids:
                    check_case(c, f"case_ids[{ci}]", None)
                model_rows.append(StagePlan(
                    stage_id=f"model-{cid}", index=ci, kind="model", test_id=c.test_id, cases=(c,),
                    observations=(), search=None, optimizer_ref=None, max_evaluations=0, batch_size=1,
                    seed=derive_seed(recipe.seed, f"model-{cid}"), objective=None, gate=None,
                    lock_output=None, lock_source=None, result_dir="models"))
            stages = model_rows

        if issues:
            raise MatfitError(_single_code(issues), f"레시피 {recipe.id} 컴파일 실패 ({len(issues)}건)",
                              issues=tuple(issues))
        return RunPlan(
            mode=mode, recipe_id=recipe.id, recipe_revision=recipe.revision, recipe_sha256=recipe_sha256,
            seed=recipe.seed, profile=profile, package=package, mesh=mesh,  # type: ignore[arg-type]
            material_model_ref=pi.material_model, baseline=self._project.baseline, units=units,
            stages=tuple(stages), comparison_sets=tuple(comparison_sets),
            validation_required=validation_required, publish=recipe.publish,
            plugin_refs=tuple(sorted(plugin_refs)), app_build=APP_BUILD,
        )
