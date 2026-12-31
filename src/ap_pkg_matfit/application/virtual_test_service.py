"""S9 설계안 가상 비교: 물성 카드별 같은 가상 시험을 공용 `ModelBuilder`·`EvaluationRunner`로 실행·비교한다.

`pipeline.py`와 서로 import하지 않는다(README §6.3). 둘은 `evaluations.py`만 공유한다.
"""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Any, Callable, Literal, Mapping

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveSeries, FailureRule, ImpactFeatures, MetricSummary, feature_value, impact_features,
    metric_summary,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, material_modes, package_test_issue
from ap_pkg_matfit.domain.rig import RigMesh
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.materials import MaterialModel, MaterialState, ParameterSet
from ap_pkg_matfit.domain.objectives import Evaluation, ObjectiveSpec, evaluate
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult

from .evaluations import (
    BuiltModel, EvalOutcome, EvalRequest, EvaluationRunner, ModelBuilder, _mid_card_context, material_rate,
)
from .ports import (
    Clock, ExecutionProfile, JobSlots, MaterialLibrary, ProfileCatalog, ProjectFiles, ReportRenderer,
    SolverComponents,
)
from .project_service import ProjectManifest, dataset_meta_path, load_observation
from .recipe_links import RECIPE_LINKS, RecipeLink, SnapshotKey, link_for, snapshot_key
from .registry import Registry

STUDY_DIR = "design_studies"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(frozen=True, slots=True)
class DesignVariant:
    variant_id: str
    card_ids: tuple[str, ...]
    label: str = ""
    package_id: str | None = None       # 단계 9: 설계안별 패키지(None = 스터디 package_id)


def study_spec_hash(spec: "DesignStudySpec") -> str:
    """스터디 사양 해시. 설계안 package_id가 None이면 키를 빼서 단계 9 이전 사양과 해시가 같다."""
    return content_hash(_spec_jsonable(spec))


def _spec_jsonable(spec: "DesignStudySpec") -> object:
    data = to_jsonable(spec)
    assert isinstance(data, dict)
    data["variants"] = [{k: v for k, v in row.items() if not (k == "package_id" and v is None)}
                        for row in data["variants"]]
    return data


@dataclass(frozen=True, slots=True)
class DesignStudySpec:
    study_id: str
    test_id: str
    case_ids: tuple[str, ...]
    package_id: str
    mesh_id: str
    variants: tuple[DesignVariant, ...]                 # 1개 이상, variant_id 유일
    metrics: tuple[str, ...]                            # 단계 1 지표 이름
    objective_id: str | None = None                     # 기준 관측이 있는 케이스에 evaluate
    profile_id: str | None = None


@dataclass(frozen=True, slots=True)
class VariantCaseResult:
    case_id: str
    status: Literal["ok", "failed", "not_evaluated"]
    error_code: str | None
    summary: MetricSummary | None
    impact: ImpactFeatures | None
    values: tuple[tuple[str, float | None], ...]        # metrics 순서
    evaluation: Evaluation | None
    curve: ArtifactRef | None


@dataclass(frozen=True, slots=True)
class VariantResult:
    variant_id: str
    status: Literal["ok", "partial", "failed"]
    error_codes: tuple[str, ...]
    card_ids: tuple[str, ...]
    cases: tuple[VariantCaseResult, ...]
    package_id: str | None = None       # 단계 9: 이 설계안이 쓴 패키지


@dataclass(frozen=True, slots=True)
class DesignStudyResult:
    study_id: str
    spec_hash: str
    variants: tuple[VariantResult, ...]
    artifacts: tuple[ArtifactRef, ...]
    demo: bool = False                  # Mock 솔버 프로필로 계산한 비교(리포트 상단 '데모 데이터' 띠)


@dataclass(frozen=True, eq=False, slots=True)
class _PackageModels:
    package_id: str
    models: tuple[BuiltModel, ...]
    contexts: tuple[object, ...]          # 케이스별 CardContext
    materials: set[str]
    modes: tuple[tuple[str, str], ...]
    error: ErrorCode | None               # 설계안 패키지 모델 실패(그 패키지 설계안 모두 실패)


class _VariantFailed(Exception):
    def __init__(self, code: ErrorCode, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _fmt(v: float) -> str:
    return repr(float(v))


def _curve_csv(result: SimulationResult) -> bytes:
    lines = ["curve,x,y,x_unit,y_unit"]
    for name, c in result.curves:
        lines += [f"{name},{_fmt(x)},{_fmt(y)},{c.x_unit},{c.y_unit}" for x, y in zip(c.x.tolist(), c.y.tolist())]
    return ("\n".join(lines) + "\n").encode("utf-8")


class VirtualTestService:
    def __init__(self, registry: Registry, project: ProjectManifest | Callable[[], ProjectManifest],
                 library: MaterialLibrary, catalog: ProfileCatalog, files: ProjectFiles, renderer: ReportRenderer,
                 clock: Clock, sleep: Callable[[float], None], links: object | None = None,
                 package_mesh: Callable[[PackageSpec], RigMesh] | None = None, slots: JobSlots | None = None) -> None:
        # links: RecipeLinkService. 모델을 시험 레시피 스냅샷에서 만드는 연결(예: CHIT)의 확정 서비스로
        # 설계안별 패키지 레시피를 파생한다(단계 9). 서비스가 없으면 그런 케이스는 S9 미지원.
        self._links = links
        self._package_mesh = package_mesh    # 단계 9: kind=imported 원본 메쉬 로더
        self._registry = registry
        self._project = project
        self._library = library
        self._catalog = catalog
        self._files = files
        self._renderer = renderer
        self._clock = clock
        self._sleep = sleep
        self._slots = slots                  # PC 전체의 동시 해석 자리(단계 37)

    def _link_service(self, link: RecipeLink) -> object | None:
        fn = getattr(self._links, "service", None)
        return fn(link.kind) if fn is not None else None

    def _manifest(self) -> ProjectManifest:
        p = self._project
        return p if isinstance(p, ProjectManifest) else p()

    # -------------------------------------------------------------- 1. 검증 (스터디 전체 차단)

    def _validate(self, spec: DesignStudySpec, profile: ExecutionProfile,
                  project: ProjectManifest) -> ObjectiveSpec | None:
        issues: list[Issue] = []

        def bad(path: str, msg: str, code: ErrorCode = ErrorCode.INVALID_INPUT) -> None:
            issues.append(Issue(code, path, msg))

        if not isinstance(spec.study_id, str) or not _ID_RE.fullmatch(spec.study_id):
            bad("study_id", f"ID 형식 오류: {spec.study_id!r}")
        if spec.test_id not in self._registry.refs("test"):
            bad("test_id", f"등록되지 않은 시험: {spec.test_id}", ErrorCode.NOT_FOUND)
        if not spec.case_ids:
            bad("case_ids", "케이스가 없다")
        if len(set(spec.case_ids)) != len(spec.case_ids):
            bad("case_ids", "케이스 중복")
        for cid in spec.case_ids:
            case = project.case(cid)
            if case is None:
                bad(f"case_ids.{cid}", f"알 수 없는 케이스: {cid}", ErrorCode.NOT_FOUND)
            elif case.test_id != spec.test_id:
                bad(f"case_ids.{cid}", f"케이스 시험 {case.test_id} ≠ 설계안 비교 시험 {spec.test_id}")
            elif any((lk.handles(case) or lk.fields(case)[0] is not None) and self._link_service(lk) is None
                     for lk in RECIPE_LINKS.all() if lk.builds_model):
                bad(f"case_ids.{cid}", f"{case.test_id} 케이스는 설계안 비교를 지원하지 않는다(시험 레시피 서비스 없음)")
            elif (own := link_for(case)) is not None and own.builds_model and own.linked(case) is None:
                bad(f"case_ids.{cid}", f"{case.test_id} 케이스에 확정 {own.label} 연결이 없다")
        spec_link = link_for(spec.test_id)
        if spec_link is not None and spec_link.builds_model and self._link_service(spec_link) is None:
            bad("test_id", f"{spec.test_id}은 설계안 비교를 지원하지 않는다(시험 레시피 서비스 없음)")
        pkg_paths = [("package_id", spec.package_id)] + [
            (f"variants.{v.variant_id}.package_id", v.package_id) for v in spec.variants if v.package_id is not None]
        for path, pid in pkg_paths:
            pkg = project.package(pid)
            if pkg is None:
                bad(path, f"알 수 없는 패키지: {pid}", ErrorCode.NOT_FOUND)
            elif (unfit := package_test_issue(pkg, spec.test_id)) is not None:
                bad(path, f"패키지 {pid}: {unfit.message}")
        try:
            self._catalog.mesh(spec.mesh_id)
        except MatfitError as e:
            bad("mesh_id", e.message, e.code)
        if not spec.metrics:
            bad("metrics", "지표가 없다")
        for m in spec.metrics:
            try:
                feature_value(m, None, None)
            except MatfitError:
                bad(f"metrics.{m}", f"알 수 없는 지표 이름: {m!r}")
        if not spec.variants:
            bad("variants", "설계안이 없다")
        seen: set[str] = set()
        for v in spec.variants:
            if not isinstance(v.variant_id, str) or not _ID_RE.fullmatch(v.variant_id):
                bad(f"variants.{v.variant_id}", f"ID 형식 오류: {v.variant_id!r}")
            if v.variant_id in seen:
                bad(f"variants.{v.variant_id}", f"variant_id 중복: {v.variant_id}")
            seen.add(v.variant_id)
        if spec.profile_id is not None and spec.profile_id != profile.profile_id:
            bad("profile_id", f"설계안 비교용 솔버 실행 설정 {spec.profile_id} ≠ 솔버 실행 설정 {profile.profile_id}")
        if profile.solver_ref not in self._registry.refs("solver"):
            bad("solver_ref", f"등록되지 않은 솔버: {profile.solver_ref}", ErrorCode.NOT_FOUND)
        elif spec.test_id in self._registry.refs("test"):
            caps = self._registry.get("solver", profile.solver_ref).capabilities()  # type: ignore[attr-defined]
            if spec.test_id not in caps.tests:
                bad("test_id", f"솔버 {profile.solver_ref}가 시험 {spec.test_id}를 지원하지 않는다")
        objective: ObjectiveSpec | None = None
        if spec.objective_id is not None:
            try:
                objective = self._catalog.objective(spec.objective_id)
            except MatfitError as e:
                bad("objective_id", e.message, e.code)
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"설계안 비교 검사 실패 {len(issues)}건: {issues[0].message}",
                              issues=tuple(issues))
        return objective

    # -------------------------------------------------------------- 3. 설계안 파라미터

    def _material(self, variant: DesignVariant, project: ProjectManifest, profile: ExecutionProfile,
                  test_id: str, package_materials: set[str],
                  modes: tuple[tuple[str, str], ...] = ()) -> MaterialState:
        if not variant.card_ids:
            raise _VariantFailed(ErrorCode.INVALID_INPUT, "설계안에 카드가 없다")
        records = []
        for cid in variant.card_ids:
            try:
                records.append(self._library.get(cid))
            except MatfitError as e:
                raise _VariantFailed(e.code, f"카드 {cid}: {e.message}") from e
        models = sorted({r.model_ref for r in records})
        if len(models) != 1:
            raise _VariantFailed(ErrorCode.INVALID_INPUT, f"설계안 카드의 재료 모델 불일치: {models}")
        model_ref = models[0]
        combo = self._registry.check_combination(profile.solver_ref, test_id, model_ref)
        if combo:
            raise _VariantFailed(ErrorCode.INVALID_INPUT,
                                 f"모델 호환성 불일치: {'; '.join(i.message for i in combo)}")
        params = project.baseline
        for r in records:
            if r.unit_system != U.REQUIRED_UNIT_SYSTEM:
                raise _VariantFailed(ErrorCode.INVALID_INPUT, f"카드 {r.card_id} 단위계 불일치: {r.unit_system}")
            if r.parameters is None:
                why = next((h for h in r.validation_history if h.startswith("decode_failed")), "값을 읽을 수 없음")
                raise _VariantFailed(ErrorCode.CARD_INVALID, f"카드 {r.card_id} 파라미터 없음: {why}")
            extra = sorted({k for k, _ in r.materials} - package_materials)
            if extra:
                raise _VariantFailed(ErrorCode.INVALID_INPUT,
                                     f"카드 {r.card_id} 재료가 패키지 층에 없다(호환 불가): {extra}")
            # 카드 재료의 기준값 `<material>.*`(동적 E·침식·경화식 포함)를 지우고 카드 값으로 바꾼다(병합하면 기준값
            # 동적 E가 남아 충격 설계안이 카드 E 대신 기준값을 쓰던 문제, 단계 18 §5).
            mats = {k for k, _ in r.materials} | {k.partition(".")[0] for k, _ in r.parameters.values}
            params = ParameterSet(tuple((k, v) for k, v in params.values if k.partition(".")[0] not in mats))
            params = params.merged(r.parameters)
        model: MaterialModel = self._registry.get("material", model_ref)  # type: ignore[assignment]
        try:
            return model.resolve(params, modes, material_rate(test_id))   # 굽힘 = static_e, 충격 = dynamic_e
        except MatfitError as e:
            raise _VariantFailed(e.code, f"재료 값 계산 실패: {e.message}") from e

    # -------------------------------------------------------------- 5. 지표

    def _case_result(self, spec: DesignStudySpec, variant_id: str, built: BuiltModel, out: EvalOutcome,
                     objective: ObjectiveSpec | None, project: ProjectManifest,
                     curves: dict[tuple[str, str], CurveSeries]) -> VariantCaseResult:
        cid = built.case.case_id
        none_values = tuple((m, None) for m in spec.metrics)
        if out.status != "finished" or out.result is None:
            st: Literal["failed", "not_evaluated"] = "not_evaluated" if out.status == "not_evaluated" else "failed"
            return VariantCaseResult(cid, st, str(out.error_code or ErrorCode.INTERNAL), None, None, none_values,
                                     None, None)
        result = out.result
        rule = objective.failure_rule if objective is not None else FailureRule()
        frac = objective.stiffness_fraction if objective is not None else 0.2
        summary: MetricSummary | None = None
        impact: ImpactFeatures | None = None
        for _, c in result.curves:
            try:
                if c.x_kind == AxisKind.DISPLACEMENT and summary is None:
                    summary = metric_summary(c, built.geometry.flexure, rule, frac)
                elif c.x_kind == AxisKind.TIME and impact is None:
                    impact = impact_features(c)
            except MatfitError:
                continue
        moved = next((c for _, c in result.curves if c.x_kind == AxisKind.DISPLACEMENT), None)
        values = tuple((m, feature_value(m, summary, impact, moved)) for m in spec.metrics)
        ev: Evaluation | None = None
        case = built.case
        if objective is not None and case.dataset_id is not None \
                and self._files.exists(dataset_meta_path(case.dataset_id)):
            obs = load_observation(self._files, dataset_meta_path(case.dataset_id), case_id=cid)
            ev = evaluate(obs, result, objective, built.geometry.flexure)
        primary = result.curve(built.profile.curve)
        ref = self._files.write_bytes_atomic(
            f"{STUDY_DIR}/{spec.study_id}/results/{variant_id}/{cid}/curve.csv", _curve_csv(result),
            kind="study_curve")
        if primary is not None:
            curves[(variant_id, cid)] = primary
        return VariantCaseResult(cid, "ok", None, summary, impact, values, ev, ref)

    # -------------------------------------------------------------- 공개

    def run_comparison(self, design_study: DesignStudySpec, profile: ExecutionProfile) -> DesignStudyResult:
        spec = design_study
        project = self._manifest()
        objective = self._validate(spec, profile, project)
        package = project.package(spec.package_id)
        assert package is not None
        material_modes(package)   # 층별 재료 모드(오류면 스터디 전체 INVALID_INPUT)
        base = f"{STUDY_DIR}/{spec.study_id}"
        spec_hash = study_spec_hash(spec)
        spec_ref = self._files.write_json_atomic(f"{base}/study_spec.json", {
            "spec": _spec_jsonable(spec), "spec_hash": spec_hash, "execution_profile": profile}, kind="study_spec")
        # 2. 패키지·케이스별 모델(같은 패키지 설계안끼리 공유). 스터디 패키지의 메쉬 실패는 스터디 전체
        #    MESH_INVALID, 설계안 패키지(단계 9)의 실패는 그 설계안만 실패.
        contexts: dict[str, _PackageModels] = {spec.package_id: self._package_models(spec, project, package, profile)}
        provider = self._registry.get("solver", profile.solver_ref)
        comps: SolverComponents = provider.components(profile)  # type: ignore[attr-defined]
        runner = EvaluationRunner(comps, profile, self._files, self._clock, self._sleep, ledger=None, slots=self._slots)
        curves: dict[tuple[str, str], CurveSeries] = {}
        variants: list[VariantResult] = []
        for v in spec.variants:
            pid = v.package_id or spec.package_id
            if pid not in contexts:
                try:
                    pkg = project.package(pid)
                    assert pkg is not None
                    material_modes(pkg)
                    contexts[pid] = self._package_models(spec, project, pkg, profile)
                except MatfitError as e:
                    contexts[pid] = _PackageModels(pid, (), (), set(), (), e.code)
                except Exception:  # noqa: BLE001 - 그 설계안만 실패
                    contexts[pid] = _PackageModels(pid, (), (), set(), (), ErrorCode.INTERNAL)
            ctx = contexts[pid]
            vr = self._run_variant(spec, v, project, profile, ctx, runner, objective, curves)
            variants.append(vr if v.package_id is None else dataclasses.replace(vr, package_id=pid))
        demo = str(profile.solver_ref).startswith("mock")
        partial = DesignStudyResult(spec.study_id, spec_hash, tuple(variants),
                                    (spec_ref, *(c.curve for vr in variants for c in vr.cases if c.curve)), demo)
        rendered = tuple(self._renderer.render_study(partial, curves, WorkspaceRef(base)))
        artifacts = (*partial.artifacts, *rendered)
        manifest = self._files.write_json_atomic(f"{base}/manifest.json", {
            "study_id": spec.study_id, "spec_hash": spec_hash, "created_utc": self._clock.now_utc(),
            "profile_id": profile.profile_id, "solver_ref": profile.solver_ref,
            "variants": [{"variant_id": vr.variant_id, "status": vr.status, "error_codes": vr.error_codes,
                          "card_ids": vr.card_ids, **({"package_id": vr.package_id} if vr.package_id else {})}
                         for vr in variants],
            "files": sorted(artifacts, key=lambda r: r.path),
        }, kind="study_manifest")
        return DesignStudyResult(spec.study_id, spec_hash, tuple(variants), (*artifacts, manifest), demo)

    def _package_models(self, spec: DesignStudySpec, project: ProjectManifest, package: PackageSpec,
                        profile: ExecutionProfile) -> "_PackageModels":
        """한 패키지의 케이스별 모델·카드 컨텍스트. 스냅샷 연결 케이스(예: CHIT)는 패키지마다 시험 레시피를
        파생·확정한다(`RecipeLink.for_package`)."""
        cases: list[CaseSpec] = [project.case(cid) for cid in spec.case_ids]  # type: ignore[misc]
        recipes: dict[SnapshotKey, Any] = {}
        ctxs = []
        base_ctx = _mid_card_context(profile.solver_ref, package)
        for i, c in enumerate(cases):
            link = link_for(c)
            svc = self._link_service(link) if link is not None and link.builds_model else None
            if link is not None and svc is not None:
                cases[i], r = link.for_package(svc, c, package.package_id)
                recipes[snapshot_key(r)] = r
                ctxs.append(link.card_context(base_ctx, r))
            else:
                ctxs.append(base_ctx)
        builder = ModelBuilder(self._registry, package, self._catalog.mesh(spec.mesh_id), recipes,
                               package_mesh=self._package_mesh)
        models = tuple(builder.build(c) for c in cases)
        return _PackageModels(package.package_id, models, tuple(ctxs), {la.material for la in package.layers},
                              tuple(material_modes(package)), None)

    def _run_variant(self, spec: DesignStudySpec, v: DesignVariant, project: ProjectManifest,
                     profile: ExecutionProfile, pm: "_PackageModels", runner: EvaluationRunner,
                     objective: ObjectiveSpec | None,
                     curves: dict[tuple[str, str], CurveSeries]) -> VariantResult:
        def failed(code: ErrorCode | str) -> VariantResult:
            cases = tuple(VariantCaseResult(cid, "failed", str(code), None, None,
                                            tuple((n, None) for n in spec.metrics), None, None)
                          for cid in spec.case_ids)
            return VariantResult(v.variant_id, "failed", (str(code),), v.card_ids, cases)

        if pm.error is not None:
            return failed(pm.error)
        models, package_materials, modes = pm.models, pm.materials, pm.modes
        try:
            material = self._material(v, project, profile, spec.test_id, package_materials, modes)
        except _VariantFailed as e:
            return failed(e.code)
        reqs = [EvalRequest(f"{spec.study_id}.{v.variant_id}.{m.case.case_id}", m, material, cctx,
                            WorkspaceRef(f"{STUDY_DIR}/{spec.study_id}/results/{v.variant_id}/{m.case.case_id}"))
                for m, cctx in zip(models, pm.contexts)]
        mine: dict[tuple[str, str], CurveSeries] = {}   # 설계안이 끝까지 성공해야 중첩 곡선에 넣는다
        try:   # 한 설계안의 예외가 다른 설계안으로 번지지 않게
            outcomes = runner.run(reqs)
            cases = tuple(self._case_result(spec, v.variant_id, m, o, objective, project, mine)
                          for m, o in zip(models, outcomes))
        except MatfitError as e:
            return failed(e.code)
        except Exception:  # noqa: BLE001 - 분류되지 않은 예외도 그 설계안만 실패
            return failed(ErrorCode.INTERNAL)
        curves.update(mine)
        ok = [c for c in cases if c.status == "ok"]
        status: Literal["ok", "partial", "failed"] = \
            "ok" if len(ok) == len(cases) else ("failed" if not ok else "partial")
        codes = tuple(sorted({c.error_code for c in cases if c.error_code}))
        return VariantResult(v.variant_id, status, codes, v.card_ids, cases)
