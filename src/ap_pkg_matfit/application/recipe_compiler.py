"""레시피 → 불변 실행 계획(RunPlan). 모드 차이는 StagePlan 행으로 표현한다(README §6.2)."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from typing import Literal, Sequence

from ap_pkg_matfit import __version__ as APP_BUILD
from ap_pkg_matfit.domain.chit_geometry import chit_warnings
from ap_pkg_matfit.domain.chit_spec import RigRecipe, package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import (
    BLOCK_BEND_TESTS_MSG, IMPORTED_TESTS, IMPORTED_UNSUPPORTED_MSG, PackageSpec, material_modes, setup_warnings,
    validate_setup,
)
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, content_hash, derive_seed, sha256_bytes
from ap_pkg_matfit.domain.materials import (
    LockedMaterialSet, MaterialModel, ParameterSet, check_key_overlap, verify_lock,
)
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.objectives import ComparisonSet, GatePolicy, ObjectiveSpec, RankEntry
from ap_pkg_matfit.domain.optimization import SearchSpace
from ap_pkg_matfit.domain.search_bounds import check_bounds
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from .ports import ExecutionProfile, ProfileCatalog, ProjectFiles, PublishSpec, RecipeSpec, StageSpec
from .project_service import EROSION_PARAMS, ProjectManifest, dataset_meta_path, fit_key_conflicts
from .registry import Registry
from .bend_recipes import BEND_TESTS, load_bend_recipe
from .bend_recipes import mismatch as bend_mismatch
from .rig_recipes import CHIT_TEST_ID, load_recipe, rig_config_change
from .rig_service import rig_json_path

LSDYNA_SOLVER_REF = "lsdyna@1"

VALIDATION_STAGE_ID = "validation"
# 다단 블록 PKG(블록 2개 이상) 굽힘 케이스 경고(단계 16 §6)
BLOCK_BEND_WARNING = "블록 적층 PKG: 보 이론 굽힘 응력(3FL/2bh²)은 근사 — 하중-변위로 비교 권장"
# 레시피에 validation이 없을 때 케이스 역할(role=validation)로 만드는 비교 세트 ID 접두(`role.<test_id>`)
ROLE_SET_PREFIX = "role."
# 역할 기반 검증의 비교 지표는 시험 종류별(TestKind.role_metric: 굽힘 최대 하중, 충격 최대 힘). 높을수록 우세, 동률 허용 3 %.


def in_comparison_set(case: CaseSpec, set_id: str) -> bool:
    """케이스가 비교 세트에 드는가: `role.<test_id>` 세트는 그 시험의 검증 역할 케이스, 그 밖은 comparison_group."""
    if set_id.startswith(ROLE_SET_PREFIX):
        return case.role == "validation" and case.test_id == set_id[len(ROLE_SET_PREFIX):]
    return case.comparison_group == set_id


def rank_label(case: CaseSpec, set_id: str) -> str:
    """순위 비교 항목 이름(`RankEntry.specimen_id`): `role.<test_id>` 세트는 케이스 ID(3단계가 케이스를 한 시편에
    모아 두면 시편 ID로는 'spec_a vs spec_a'가 된다), 그 밖(comparison_group 세트)은 시편 ID."""
    return case.case_id if set_id.startswith(ROLE_SET_PREFIX) else case.specimen_id


def stage_waves(stages: Sequence[StageSpec]) -> tuple[int, ...]:
    """Stage별 Wave 번호(순수): 첫 Stage 0, `parallel`이면 앞 Stage와 같은 Wave, 아니면 +1.

    직렬·병렬 차이는 이 표 하나로만 표현한다(UI Wave 미리보기와 컴파일러가 같이 쓴다)."""
    out: list[int] = []
    for i, st in enumerate(stages):
        out.append(0 if i == 0 else (out[-1] if st.parallel else out[-1] + 1))
    return tuple(out)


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
    wave: int = 0
    lock_confirmation: Literal["auto", "manual"] = "auto"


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
    material_modes: tuple[tuple[str, str], ...] = ()
    rig_recipes: tuple[RigRecipe, ...] = ()            # impact.chit@1 케이스의 확정 시험 레시피(recipe_hash 정렬)
    # GPU 프로필 최적화의 확정 카드 LS-DYNA 검증 프로필(없으면 검증 안 함). 기본값이면 해시에서 빠진다.
    verify_profile: ExecutionProfile | None = field(default=None, metadata={OMIT_DEFAULT: True})

    def plan_hash(self) -> str:
        return content_hash(self)

    def rig_recipe_map(self) -> dict[str, RigRecipe]:
        return {r.recipe_hash: r for r in self.rig_recipes}


def _single_code(issues: Sequence[Issue]) -> ErrorCode:
    codes = {i.code for i in issues if i.severity == "error"}
    return next(iter(codes)) if len(codes) == 1 else ErrorCode.INVALID_INPUT


class RecipeCompiler:
    def __init__(self, registry: Registry, project: ProjectManifest, catalog: ProfileCatalog,
                 files: ProjectFiles, rig_config=None) -> None:  # noqa: ANN001
        # rig_config: rig_id → 지금 시험기 설정(RigConfig | None). 있으면 확정 뒤 시험기 설정 변경을 오류로 본다.
        self._rig_config = rig_config
        self._reg = registry
        self._project = project
        self._catalog = catalog
        self._files = files
        self.warnings: tuple[Issue, ...] = ()       # 마지막 compile의 경고(오류 아님)

    def _chit_recipe(self, c: CaseSpec, package: PackageSpec | None, profile: ExecutionProfile,
                     bad, warn) -> RigRecipe | None:  # noqa: ANN001
        """impact.chit@1 케이스의 확정 시험 레시피 검사(계약 §Q5-3). 오류 경로 `cases.<id>.test_recipe`."""
        path = f"cases.{c.case_id}.test_recipe"
        if not c.test_recipe_id or not c.test_recipe_hash:
            return None             # 누락·형식은 시험 정의 validate가 보고한다
        try:
            r = load_recipe(self._files, c.test_recipe_id, c.test_recipe_hash)
        except MatfitError as e:
            code = ErrorCode.NOT_FOUND if e.code == ErrorCode.NOT_FOUND else e.code
            bad(path, f"케이스 {c.case_id}: 확정 시험 레시피를 쓸 수 없다: {e.message}", code)
            return None
        if package is not None and package_geometry_hash(package) != r.package_geometry_hash:
            bad(path, f"케이스 {c.case_id}: 패키지 {package.package_id} 형상이 시험 레시피 {r.recipe_id} "
                      f"확정 때와 다르다(레시피 재확정 필요)")
        why = rig_config_change(self._rig_config(r.rig.rig_id), r.rig) if self._rig_config else None
        if why is not None:
            bad(path, f"케이스 {c.case_id}: {why} — 시험 레시피 {r.recipe_id} 재확정 필요")
        if c.orientation != r.chit.side:
            bad(path, f"케이스 {c.case_id}: orientation {c.orientation} ≠ 시험 레시피 side {r.chit.side}")
        for i in chit_warnings(r.chit, r.package):      # 블록 PKG 전면: 팁이 블록 모서리에 먼저 닿음(단계 16 PR B)
            warn(f"{path}.{i.path}", f"케이스 {c.case_id}: {i.message}")
        rel = rig_json_path(r.rig.rig_id)
        cur = None
        if self._files.exists(rel):
            data = self._files.read_json(rel)
            cur = data.get("model", {}).get("sha256") if isinstance(data, dict) else None
        # 전역 라이브러리 참조 rig는 프로젝트 rig.json이 없다(라이브러리 항목은 덮어쓰지 않으므로 비교 생략)
        if self._files.exists(rel) and cur != r.rig.rig_sha256:
            warn("chit.rig_changed", f"케이스 {c.case_id}: 시험 레시피 {r.recipe_id}의 rig 원본 해시가 현재 "
                                     f"{r.rig.rig_id} rig.json과 다르다(스냅샷으로 진행)")
        if not r.rig_has_mesh:
            if profile.solver_ref == LSDYNA_SOLVER_REF:
                bad(path, f"케이스 {c.case_id}: 시험기 메쉬 없음 — LS-DYNA 실행 불가(rig {r.rig.rig_id})")
            else:
                warn("chit.rig_mesh_missing", f"케이스 {c.case_id}: 시험기 메쉬 없음 — {profile.solver_ref}로만 "
                                              f"진행(LS-DYNA 실행 불가)")
        return r

    def _bend_recipe(self, c: CaseSpec, package: PackageSpec | None, mesh, mode: str,  # noqa: ANN001
                     bad, warn) -> None:  # noqa: ANN001
        """bending.* 케이스의 확정 굽힘 시험 레시피 검사(단계 13). 연결이 없으면 최적화(recipe)에서 경고만 낸다."""
        path = f"cases.{c.case_id}.bend_recipe"
        if not c.bend_recipe_id or not c.bend_recipe_hash:
            if mode == "recipe":
                warn("bend.recipe_unlinked", f"케이스 {c.case_id}: 확정 시험 레시피에 연결되지 않았다"
                                             f"(3점굽힘 탭에서 [시험 레시피 확정] 후 연결 권장)")
            return
        try:
            r = load_bend_recipe(self._files, c.bend_recipe_id, c.bend_recipe_hash)
        except MatfitError as e:
            bad(path, f"케이스 {c.case_id}: 확정 굽힘 시험 레시피를 쓸 수 없다: {e.message}", e.code)
            return
        why = bend_mismatch(self._reg, r, c, package, mesh)
        if why is not None:
            msg = f"케이스 {c.case_id}: {why} — 시험 레시피 {r.recipe_id}@{r.recipe_hash[:8]} 다시 확정 필요"
            if mode == "recipe":
                bad(path, msg)
            else:                   # [모델 생성]은 조건을 고친 뒤 다시 확정하기 전 단계라 막지 않는다
                warn("bend.recipe_changed", msg)

    def compile(self, recipe: RecipeSpec, profile: ExecutionProfile, *, recipe_sha256: str,
                mode: Literal["recipe", "model_only"] = "recipe",
                case_ids: Sequence[str] = ()) -> RunPlan:
        issues: list[Issue] = []
        warnings: list[Issue] = []
        rig_recipes: dict[str, RigRecipe] = {}
        chit_checked: set[str] = set()
        bend_checked: set[str] = set()

        def bad(path: str, msg: str, code: ErrorCode = ErrorCode.INVALID_INPUT) -> None:
            issues.append(Issue(code, path, msg))

        def warn(path: str, msg: str) -> None:
            w = Issue(ErrorCode.INVALID_INPUT, path, msg, "warning")
            if w not in warnings:
                warnings.append(w)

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
        modes: tuple[tuple[str, str], ...] = ()
        if package is not None:
            try:
                modes = tuple(material_modes(package))
            except MatfitError as e:
                for i in e.issues or (Issue(e.code, "package", e.message),):
                    bad(i.path, i.message, i.code)
        mode_of = dict(modes)
        base_keys = set(self._project.baseline.as_dict())
        for mat, md in modes:
            if (md in ("plastic", "plastic_erosion") and f"{mat}.sigma_y" not in base_keys
                    and f"{mat}.swift_k" not in base_keys):
                bad(f"baseline.{mat}.sigma_y",
                    f"재료 모드 {md}에는 baseline {mat}.sigma_y 또는 경화식 계수(swift_k 등)가 필요하다")
            if md == "plastic_erosion" and not any(f"{mat}.{n}" in base_keys for n in EROSION_PARAMS):
                bad(f"baseline.{mat}", f"재료 모드 plastic_erosion에는 baseline 침식 키가 하나 이상 필요하다: "
                                       f"{', '.join(EROSION_PARAMS)}")
        if model is not None:
            try:
                model.resolve(self._project.baseline, modes)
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
            # 시편 패키지 ≠ 레시피 패키지: 경고만 한다. 3단계는 새 케이스 시편을 첫 PKG로 자동 지정하고 설계안별
            # PKG 레시피가 같은 케이스를 다른 PKG로 돌리므로 오류로 막으면 정상 흐름이 막힌다. chit 케이스는 시험
            # 레시피의 PKG 형상 검사(_chit_recipe)가 따로 막는다.
            spec_pkg = next((s.package_id for s in self._project.specimens if s.specimen_id == c.specimen_id), None)
            if package is not None and spec_pkg is not None and spec_pkg != package.package_id \
                    and c.test_id != CHIT_TEST_ID:
                warn(path, f"케이스 {c.case_id}의 시편 {c.specimen_id}는 패키지 {spec_pkg} — 레시피 패키지 "
                           f"{package.package_id}로 해석한다(그 PKG 시험이 맞는지 확인하세요)")
            if package is not None and package.kind != "layered" and c.test_id not in IMPORTED_TESTS:
                bad("package.kind", f"케이스 {c.case_id}({c.test_id}): {IMPORTED_UNSUPPORTED_MSG}")
            if package is not None and package.blocks and c.test_id not in BEND_TESTS and c.test_id != CHIT_TEST_ID:
                bad("package.blocks", f"케이스 {c.case_id}({c.test_id}): {BLOCK_BEND_TESTS_MSG}")
            for i in reg.get("test", c.test_id).validate(c):  # type: ignore[attr-defined]
                bad(f"{path}.{i.path}", i.message, i.code)
            if model is not None and profile.solver_ref in reg.refs("solver"):
                for i in reg.check_combination(profile.solver_ref, c.test_id, pi.material_model):
                    bad(f"{path}.{i.path}", i.message, i.code)
            if c.test_id in BEND_TESTS and c.case_id not in bend_checked:
                bend_checked.add(c.case_id)
                if package is not None:     # 형상(지그·span·스팬 이동)이 PKG에 맞는지: 실행 전에 막는다
                    try:
                        setup = reg.get("test", c.test_id).setup(c)  # type: ignore[attr-defined]
                    except MatfitError:
                        setup = None        # 시험 정의 validate가 이미 보고했다
                    if setup is not None:
                        for i in validate_setup(package, setup):
                            bad(f"{path}.geometry.{i.path}", f"케이스 {c.case_id}: {i.message}", i.code)
                        for i in setup_warnings(package, setup):
                            warn(f"{path}.geometry.{i.path}", f"케이스 {c.case_id}: {i.message}")
                    if len(package.blocks) >= 2:
                        warn("package.blocks", BLOCK_BEND_WARNING)
                self._bend_recipe(c, package, mesh, mode, bad, warn)
            if c.test_id == CHIT_TEST_ID and c.case_id not in chit_checked:
                chit_checked.add(c.case_id)
                r = self._chit_recipe(c, package, profile, bad, warn)
                if r is not None:
                    rig_recipes[r.recipe_hash] = r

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
        waves = stage_waves(recipe.stages)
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
                if c.role == "validation" and mode == "recipe":
                    warn(f"{path}.cases[{ci}]", f"케이스 {cid}는 검증 역할인데 피팅 Stage {st.id}에 들어 있어 피팅에 "
                                                f"쓰인다(3단계에서 역할을 피팅으로 바꾸거나 Stage에서 빼세요)")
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
                                lock_issues = verify_lock(lock, model, dict(units))
                                for i in lock_issues:
                                    bad(f"{path}.lock_from.{i.path}", i.message, i.code)
                                if not lock_issues:
                                    try:
                                        model.resolve(self._project.baseline.merged(lock.values), modes)
                                    except MatfitError as e:
                                        for i in e.issues or (Issue(e.code, "lock", e.message),):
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
            hard_lo: list[float] = []
            hard_hi: list[float] = []
            kunits: list[str] = []
            initial: list[float] = []
            logs: list[bool] = []
            sources: list[str] = []
            kinds: list[str] = []
            if not st.material_keys:
                bad(f"{path}.material_keys", "탐색 키가 없다")
            for k in st.material_keys:
                mat, _, name = k.partition(".")
                if mode_of.get(mat) == "elastic":
                    bad(f"{path}.material_keys", f"elastic 모드 재료의 키는 탐색할 수 없다: {k}")
                spec = specs.get(name)
                if model is not None and (spec is None or mat not in materials):
                    bad(f"{path}.material_keys", f"모델 파라미터가 아니다: {k}")
                    continue
                if spec is None:
                    continue
                if k not in lock_keys and spec.role != want_role:
                    bad(f"{path}.material_keys", f"{k} role {spec.role} != 단계 role {want_role}")
                kb = self._project.key_bounds(k, spec)
                for msg in check_bounds(k, spec, kb):
                    bad(f"{path}.material_keys", msg)
                lo, hi = kb.lower, kb.upper
                lower.append(float(lo))
                upper.append(float(hi))
                x0 = kb.initial if kb.initial is not None else (
                    math.sqrt(lo * hi) if kb.log and lo > 0 else (lo + hi) / 2)
                initial.append(float(min(max(x0, lo), hi)))
                logs.append(kb.log)
                sources.append(kb.source)
                kinds.append(spec.scale_kind)
                hard_lo.append(float(spec.lower))
                hard_hi.append(float(spec.upper))
                kunits.append(spec.unit)
            if model is not None and len(lower) == len(st.material_keys):
                base_d = self._project.baseline.as_dict()
                probe = {k: base_d.get(k, (lo_ + hi_) / 2.0)
                         for k, lo_, hi_ in zip(st.material_keys, lower, upper)}
                for k, why in fit_key_conflicts(model, self._project.baseline, mode_of, st.material_keys,
                                                probe).items():
                    bad(f"{path}.material_keys", f"{k}: {why} — 이 키를 탐색하면 실행에서 실패하거나 효과가 없다")
            search = SearchSpace(tuple(st.material_keys), tuple(lower), tuple(upper), tuple(kunits),
                                 tuple(hard_lo), tuple(hard_hi), tuple(initial), tuple(logs), tuple(sources),
                                 tuple(kinds) if any(kinds) else ()) \
                if len(lower) == len(st.material_keys) else None
            objective = lookup(lambda: self._catalog.objective(st.objective), f"{path}.objective")
            gate = lookup(lambda: self._catalog.gate(st.gate.profile, st.gate.policy), f"{path}.gate")
            if gate is not None:
                gate = replace(gate, policy=st.gate.policy)
            lock_output = dict(st.outputs).get("lock")
            if st.lock_confirmation not in ("auto", "manual"):
                bad(f"{path}.lock_confirmation", f"알 수 없는 Lock 확정 방식: {st.lock_confirmation!r}")
            elif st.lock_confirmation == "manual" and lock_output is None:
                bad(f"{path}.lock_confirmation", "manual Lock 확정에는 outputs.lock이 필요하다")
            if lock_output is not None:
                lock_outputs[f"{st.id}.{lock_output}"] = (si, tuple(st.material_keys))
            batch = st.optimizer.batch_size or profile.max_parallel_jobs
            stages.append(StagePlan(
                stage_id=st.id, index=si, kind="fit", test_id=st.test, cases=tuple(cases),
                observations=tuple(obs), search=search, optimizer_ref=st.optimizer.id,
                max_evaluations=st.optimizer.max_evaluations, batch_size=max(1, int(batch)),
                seed=derive_seed(recipe.seed, st.id), objective=objective, gate=gate,
                lock_output=lock_output, lock_source=lock_source, result_dir=f"results/stage{si + 1}",
                wave=waves[si], lock_confirmation=st.lock_confirmation,
            ))
        # Wave 검사: 같은 Wave 안 Lock 참조·탐색 키 겹침 금지
        for si, st in enumerate(recipe.stages):
            path = f"stages[{si}]"
            if si == 0 and st.parallel:
                bad(f"{path}.parallel", "첫 Stage는 parallel일 수 없다")
            if st.lock_from is not None and not st.lock_from.startswith("project:"):
                src_id = st.lock_from.partition(".")[0]
                src_i = seen.get(src_id)
                if src_i is not None and src_i < si and waves[src_i] == waves[si]:
                    bad(f"{path}.lock_from", f"같은 Wave의 Stage Lock은 참조할 수 없다: {st.lock_from}")
            for sj in range(si):
                if waves[sj] != waves[si]:
                    continue
                common = sorted(set(recipe.stages[sj].material_keys) & set(st.material_keys))
                if common:
                    bad(f"{path}.material_keys",
                        f"같은 Wave의 Stage {recipe.stages[sj].id}와 탐색 키 겹침: {', '.join(common)}")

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
                    lock_output=None, lock_source=None, result_dir="results/validation",
                    wave=(waves[-1] + 1) if waves else 0))

        elif mode == "recipe":
            # 레시피에 validation이 없으면 케이스 역할로 검증 단계를 만든다: 피팅 Stage 시험의 검증 역할 케이스(피팅
            # Stage에 들지 않은 것)를 최종(최적·Lock) 파라미터로 한 번씩 풀어 시험 종류별 지표로 순위를 비교한다.
            fit_tests = list(dict.fromkeys(st.test for st in recipe.stages))
            vcases = []
            vobs = []
            for c in self._project.cases:
                if c.role != "validation" or c.test_id not in fit_tests or c.case_id in fit_case_ids:
                    continue
                vpath = f"validation.{c.case_id}"
                before = len(issues)
                check_case(c, vpath, None)
                ref = observation_ref(c, vpath)
                if len(issues) > before:          # 검증 케이스 문제는 피팅 실행을 막지 않는다: 경고로 돌리고 뺀다
                    why = "; ".join(i.message for i in issues[before:])
                    del issues[before:]
                    warn(vpath, f"검증 케이스 {c.case_id}는 검증 단계에서 뺐다: {why}")
                    continue
                vcases.append(c)
                vobs.append(ref)
            for test in fit_tests:
                members = [c for c in vcases if c.test_id == test]
                if not members:
                    continue
                comparison_sets.append(ComparisonSet(
                    set_id=f"{ROLE_SET_PREFIX}{test}", condition_id=test, metric=TEST_KINDS.resolve(test).role_metric,
                    better="higher",
                    entries=tuple(RankEntry(c.case_id, None, None) for c in members), tie_tolerance=0.03))
            if vcases:
                stages.append(StagePlan(
                    stage_id=VALIDATION_STAGE_ID, index=len(stages), kind="validate",
                    test_id=vcases[0].test_id, cases=tuple(vcases), observations=tuple(vobs),
                    search=None, optimizer_ref=None, max_evaluations=1, batch_size=1,
                    seed=derive_seed(recipe.seed, VALIDATION_STAGE_ID), objective=None, gate=None,
                    lock_output=None, lock_source=None, result_dir="results/validation",
                    wave=(waves[-1] + 1) if waves else 0))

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
                    lock_output=None, lock_source=None, result_dir="models", wave=ci))
            stages = model_rows

        self.warnings = tuple(warnings)
        if issues:
            raise MatfitError(_single_code(issues), f"레시피 {recipe.id} 컴파일 실패 ({len(issues)}건)",
                              issues=tuple(issues))
        used = {c.test_recipe_hash for st in stages for c in st.cases if c.test_id == CHIT_TEST_ID}
        return RunPlan(
            mode=mode, recipe_id=recipe.id, recipe_revision=recipe.revision, recipe_sha256=recipe_sha256,
            seed=recipe.seed, profile=profile, package=package, mesh=mesh,  # type: ignore[arg-type]
            material_model_ref=pi.material_model, baseline=self._project.baseline, units=units,
            stages=tuple(stages), comparison_sets=tuple(comparison_sets),
            validation_required=validation_required, publish=recipe.publish,
            plugin_refs=tuple(sorted(plugin_refs)), app_build=APP_BUILD, material_modes=modes,
            rig_recipes=tuple(rig_recipes[h] for h in sorted(rig_recipes) if h in used),
        )
