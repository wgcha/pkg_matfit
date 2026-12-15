"""가상검증(단계 19 V1) 칸 계획: 설계안 재료 정하기(§2) + 설계안 × 케이스 칸 계획(§3) → 동결 계획 `VerifyPlan`.

칸 하나 = 설계안 v(PKG P) × 스터디 케이스 c. 칸마다 확정 조합(`<방법>--<P>`)을 확인하고 최적화 컴파일러(`RecipeCompiler`,
mode "verify", 고정 파라미터 모델 1회)로 컴파일한다. 판정에 걸린 칸은 실행을 막지 않고 제외 사유(`CellExclusion`)로
보고한다. `pipeline`·`virtual_test_service`와 서로 import하지 않는다(README §6.3).
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal

from ap_pkg_matfit import __version__ as APP_BUILD
from ap_pkg_matfit.domain.chit_spec import RigRecipe
from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.material_cards import (
    CARD_MODE,
    MaterialCardLink,
    effective_material_modes,
    link_of,
)
from ap_pkg_matfit.domain.materials import ParameterSet, RawMaterialCard
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.verify import (
    VerifyStudy,
    VerifyVariant,
    default_metrics,
    study_hash,
)

from .material_card_library import (
    CardEntry,
    MaterialCardLibrary,
    apply_card_values,
    card_link,
    library_card,
    project_card,
    read_project_card,
)
from .ports import (
    ExecutionProfile,
    ProfileCatalog,
    ProjectFiles,
    ProjectInputs,
    RecipeSpec,
)
from .project_service import ProjectManifest, dataset_meta_path
from .recipe_combos import combo_id, condition_method, linked_combo
from .recipe_compiler import RecipeCompiler
from .recipe_links import RECIPE_LINKS, link_for
from .registry import Registry

LEGACY_STATE = "예전 연결"          # 조건 없는 예전(조합 아닌) 연결 칸의 조합 상태 글(§3.2)
SYNTHETIC_NOTE = "합성 데이터: 이 프로필에서 비교 안 함"
QC_FAIL_NOTE = "장비 QC 실패 데이터"

# card_id → (card.json 항목, card.k 텍스트). 덮어쓰기 카드를 읽는다(§2.2).
CardSource = Callable[[str], tuple[CardEntry, str]]


# ---------------------------------------------------------------- 동결 계획 DTO(§1.3)

@dataclass(frozen=True, slots=True)
class VariantMaterial:
    """설계안 재료 키 하나에 무엇을 썼는가. source: input = 직접 입력(기준값), default = PKG 기본 카드(값 카드를 고쳤으면
    edited), override = 이 설계안 카드(가려진 PKG 기본 카드 = default_card_id). mode = 유효 재료 모드("" = 자동)."""
    material: str
    source: Literal["input", "default", "override"]
    card_id: str = ""
    sha256: str = ""
    name: str = ""
    kind: str = ""
    mode: str = ""
    edited: bool = False
    default_card_id: str = ""


@dataclass(frozen=True, eq=False, slots=True)
class VerifyVariantPlan:
    """설계안 컴파일 결과. error ≠ ""면 이 설계안의 칸은 없다(모두 제외)."""
    variant_id: str
    label: str
    package: PackageSpec
    baseline: ParameterSet
    material_modes: tuple[tuple[str, str], ...]
    materials: tuple[VariantMaterial, ...]
    raw_cards: tuple[RawMaterialCard, ...] = ()
    error: str = ""


@dataclass(frozen=True, eq=False, slots=True)
class VerifyCellPlan:
    """실행 칸: case = 칸 컴파일이 쓴 케이스(조합에 다시 연결한 사본), combo = 쓴 확정본 "<recipe_id>@<recipe_hash>"."""
    variant_id: str
    case: CaseSpec
    mesh: MeshSpec
    combo: str
    metrics: tuple[str, ...]
    failure_rule: FailureRule
    stiffness_fraction: float
    observation: ArtifactRef | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class CellExclusion:
    """제외 칸(실행을 막지 않음): code ∈ card·material·no_link·no_condition·legacy_package·combo·compile."""
    variant_id: str
    case_id: str
    code: str
    reason: str
    combo: str = ""


@dataclass(frozen=True, eq=False, slots=True)
class VerifyPlan:
    """가상검증 동결 계획(`runs/<id>/snapshot/plan.json`). 첫 칸 mode = "verify"로 원본 dict만 보고 종류를 가른다.
    cells·excluded = 설계안 순 × 케이스 순, cases = 3단계 원본 사본(스터디 순), rig_recipes = 칸이 쓴 CHIT 확정 스냅샷."""
    mode: Literal["verify"]
    study_hash: str
    profile: ExecutionProfile
    material_model_ref: str
    variants: tuple[VerifyVariantPlan, ...]
    cases: tuple[CaseSpec, ...]
    cells: tuple[VerifyCellPlan, ...]
    excluded: tuple[CellExclusion, ...]
    plugin_refs: tuple[str, ...]
    app_build: str
    rig_recipes: tuple[RigRecipe, ...] = ()

    def plan_hash(self) -> str:
        return content_hash(self)

    def link_snapshots(self) -> dict[str, Any]:
        """`RunPlan.link_snapshots`와 같은 규칙: 모델을 스냅샷에서 만드는 연결의 확정 스냅샷, 키 recipe_hash."""
        out: dict[str, Any] = {}
        for link in RECIPE_LINKS.all():
            if link.plan_field:
                out.update((r.recipe_hash, r) for r in getattr(self, link.plan_field, ()))
        return out

    def variant(self, variant_id: str) -> VerifyVariantPlan:
        return next(v for v in self.variants if v.variant_id == variant_id)

    def case(self, case_id: str) -> CaseSpec | None:
        return next((c for c in self.cases if c.case_id == case_id), None)


@dataclass(frozen=True, slots=True)
class CellInfo:
    """미리보기 표시용(계획에 싣지 않음): 칸의 조합 상태 글과 경고."""
    combo_state: str = ""
    warnings: tuple[str, ...] = ()


# ---------------------------------------------------------------- 카드 원천(§2.2)

def card_source(files: ProjectFiles, library: MaterialCardLibrary | None) -> CardSource:
    """덮어쓰기 카드 원천: 라이브러리에 있으면 `card_files`(sha·다시 판독·단위계), 없거나 연결되지 않았으면 프로젝트 사본,
    둘 다 없으면 NOT_FOUND(라이브러리가 없으면 INVALID_STATE). 같은 sha의 온전한 사본이 있으면 이름은 사본 이름이다:
    제출은 온전한 사본을 다시 쓰지 않으므로(`copy_project_card`) 결과에 남는 이름과 같게 보인다(PKG 기본 행과 같은 규칙)."""
    def read(card_id: str) -> tuple[CardEntry, str]:
        got = library_card(library, card_id)
        if got is not None:
            entry = got[0]
            try:
                copy = read_project_card(files, card_id, entry.sha256)[0]
            except MatfitError:
                copy = None
            if copy is not None and copy.name != entry.name:
                entry = replace(entry, name=copy.name)
            return entry, got[1].decode("utf-8")
        return project_card(files, card_id, library is not None)
    return read


def copy_source(files: ProjectFiles, errors: Mapping[str, MatfitError] | None = None) -> CardSource:
    """제출용 원천: 사본만 읽는다(§2.3 복사 뒤). 복사가 실패한 카드는 그 오류를 그대로 낸다(설계안 제외 사유)."""
    errs = dict(errors or {})

    def read(card_id: str) -> tuple[CardEntry, str]:
        if card_id in errs:
            raise errs[card_id]
        return project_card(files, card_id)
    return read


def package_materials(pkg: PackageSpec) -> tuple[str, ...]:
    """PKG 재료 키(층 + 가져온 모델 연결), 정렬."""
    out = {la.material for la in pkg.layers if la.material}
    imp = getattr(pkg, "imported", None)
    if imp is not None:
        out |= {lk.material for lk in imp.links if getattr(lk, "material", None)}
    return tuple(sorted(out))


def _one_line(e: MatfitError, n: int = 2) -> str:
    msgs = [i.message for i in e.issues if i.severity == "error"] or [e.message]
    head = " · ".join(msgs[:n])
    return head + (f" 외 {len(msgs) - n}건" if len(msgs) > n else "")


def _project_card_name(files: ProjectFiles, lk: MaterialCardLink) -> str:
    try:
        return read_project_card(files, lk.card_id, lk.sha256)[0].name
    except MatfitError:
        return lk.card_id


def variant_rows(files: ProjectFiles, project: ProjectManifest, pkg: PackageSpec,
                 overrides: Mapping[str, CardEntry | str]) -> tuple[VariantMaterial, ...]:
    """설계안 재료 표(재료 키 순): 덮어쓰기(`overrides`: 재료 키 → 카드 항목, 못 읽은 카드는 card_id) > PKG 기본 카드 >
    직접 입력. 유효 mode는 덮어쓴 연결로 계산한다(층 모드 오류면 "")."""
    links = list(project.material_cards)
    for m, e in overrides.items():
        if isinstance(e, CardEntry):
            links = [lk for lk in links if lk.material != m] + [card_link(m, e)]
    try:
        modes = dict(effective_material_modes(pkg, links))
    except MatfitError:
        modes = {}
    rows: list[VariantMaterial] = []
    for m in package_materials(pkg):
        dflt = link_of(project.material_cards, m)
        mode = modes.get(m, "")
        if m in overrides:
            e = overrides[m]
            if isinstance(e, CardEntry):
                rows.append(VariantMaterial(m, "override", e.card_id, e.sha256, e.name, e.kind,
                                            CARD_MODE if e.kind == "raw" else str(e.mode or ""), False,
                                            dflt.card_id if dflt else ""))
            else:
                rows.append(VariantMaterial(m, "override", str(e), "", str(e), "", mode, False,
                                            dflt.card_id if dflt else ""))
        elif dflt is not None:
            rows.append(VariantMaterial(m, "default", dflt.card_id, dflt.sha256, _project_card_name(files, dflt),
                                        dflt.kind, CARD_MODE if dflt.kind == "raw" else dflt.mode, dflt.edited))
        else:
            rows.append(VariantMaterial(m, "input", mode=mode))
    return tuple(rows)


# ---------------------------------------------------------------- 컴파일(§3.3)

class VerifyCompiler:
    """스터디 → VerifyPlan. `links` = RecipeLinkService(`combo_status`·`service`·`services`). `preview=True`면 컴파일러의
    카드 판독기가 같은 sha의 프로젝트 사본이 없을 때 덮어쓰기 카드를 원천(`cards`)에서 읽는다(쓰기 없음). 제출은 §2.3
    복사 뒤 사본만 읽는다. `warnings`·`cell_info`는 마지막 compile의 표시용 값이다."""

    def __init__(self, registry: Registry, project: ProjectManifest, catalog: ProfileCatalog, files: ProjectFiles,
                 links: Any, cards: CardSource, *, preview: bool = False) -> None:
        self._reg = registry
        self._project = project
        self._catalog = catalog
        self._files = files
        self._links = links
        self._cards = cards
        self._preview = preview
        self._read_cache: dict[tuple[str, str], tuple[CardEntry, str]] = {}
        self._src_cache: dict[str, tuple[CardEntry, str] | MatfitError] = {}
        self._combo_cache: dict[tuple[str, str, str], Any] = {}
        self.cell_info: dict[tuple[str, str], CellInfo] = {}

    # -------------------------------------------------------------- 카드

    def _source(self, card_id: str) -> tuple[CardEntry, str]:
        if card_id not in self._src_cache:
            try:
                self._src_cache[card_id] = self._cards(card_id)
            except MatfitError as e:
                self._src_cache[card_id] = e
        got = self._src_cache[card_id]
        if isinstance(got, MatfitError):
            raise got
        return got

    def _card_reader(self, override_ids: frozenset[str]) -> Callable[[str, str], tuple[CardEntry, str]]:
        """RecipeCompiler 카드 판독기: 프로젝트 사본(sha 확인). 미리보기에서 덮어쓰기 카드의 같은 sha 사본이 없으면 원천."""
        def read(card_id: str, sha: str) -> tuple[CardEntry, str]:
            key = (card_id, sha)
            if key not in self._read_cache:
                try:
                    got = read_project_card(self._files, card_id, sha)
                except MatfitError:
                    if not (self._preview and card_id in override_ids):
                        raise
                    got = self._source(card_id)
                    if got[0].sha256 != sha:
                        raise MatfitError(ErrorCode.INVALID_STATE, f"재료카드 {card_id} 내용이 바뀌었다") from None
                self._read_cache[key] = got
            return self._read_cache[key]
        return read

    # -------------------------------------------------------------- 설계안(§2)

    def _variant(self, v: VerifyVariant, study: VerifyStudy, profile: ExecutionProfile
                 ) -> tuple[VerifyVariantPlan, ProjectManifest | None, str, tuple[str, ...]]:
        """(설계안 계획, 설계안 매니페스트 | None(오류), 오류 code, 경고)."""
        project = self._project
        pkg = project.package(v.package_id)
        if pkg is None:                          # check가 막는다(방어)
            empty = PackageSpec(v.package_id, 0.0, 0.0, ())
            return (VerifyVariantPlan(v.variant_id, v.label, empty, project.baseline, (), (),
                                      error=f"알 수 없는 패키지: {v.package_id}"), None, "material", ())
        mats = set(package_materials(pkg))
        baseline = project.baseline
        links = list(project.material_cards)
        entries: dict[str, CardEntry | str] = {}
        warnings: list[str] = []
        error = ""
        for o in v.overrides:
            if o.material not in mats:
                error = f"재료 키 {o.material}가 PKG {pkg.package_id}에 없다"
                entries[o.material] = o.card_id
                continue
            try:
                entry, _text = self._source(o.card_id)
            except MatfitError as e:
                error = error or f"{o.material}: 재료카드 {o.card_id} — {_one_line(e)}"
                entries[o.material] = o.card_id
                continue
            entries[o.material] = entry
            if entry.hidden:
                warnings.append(f"숨긴 카드 {entry.name}")
            baseline = apply_card_values(baseline, o.material, entry)
            links = [lk for lk in links if lk.material != o.material] + [card_link(o.material, entry)]
        links.sort(key=lambda lk: lk.material)
        rows = variant_rows(self._files, project, pkg, entries)
        manifest = replace(project, baseline=baseline, material_cards=tuple(links),
                           specimens=tuple(replace(s, package_id=pkg.package_id) for s in project.specimens))
        if error:
            return (VerifyVariantPlan(v.variant_id, v.label, pkg, baseline, (), rows, error=error), None, "card",
                    tuple(warnings))
        compiler = RecipeCompiler(self._reg, manifest, self._catalog, self._files, self._services(),
                                  card_reader=self._card_reader(frozenset(o.card_id for o in v.overrides)))
        try:
            plan = compiler.compile(self._recipe(pkg.package_id, study, profile, study.mesh_id), profile,
                                    recipe_sha256="", mode="verify", case_ids=())
        except MatfitError as e:
            code = "card" if any(i.path.startswith("material_cards.") for i in e.issues) else "material"
            return (VerifyVariantPlan(v.variant_id, v.label, pkg, baseline, (), rows, error=_one_line(e)), None, code,
                    tuple(warnings))
        vp = VerifyVariantPlan(v.variant_id, v.label, plan.package, plan.baseline, plan.material_modes, rows,
                               plan.raw_cards)
        return vp, manifest, "", tuple(warnings)

    def _services(self) -> Mapping[str, object]:
        return getattr(self._links, "services", None) or {}

    @staticmethod
    def _recipe(package_id: str, study: VerifyStudy, profile: ExecutionProfile, mesh_id: str) -> RecipeSpec:
        return RecipeSpec(1, "verify", 1, profile.profile_id, ProjectInputs(package_id, study.material_model, mesh_id),
                          stages=())

    # -------------------------------------------------------------- 칸(§3)

    def _combo_status(self, kind: str, m: str, p: str) -> Any:
        key = (kind, m, p)
        if key not in self._combo_cache:
            try:
                self._combo_cache[key] = self._links.combo_status(kind, m, p)
            except MatfitError as e:
                self._combo_cache[key] = e
        got = self._combo_cache[key]
        if isinstance(got, MatfitError):
            raise got
        return got

    def _metric_rules(self, test_id: str) -> tuple[FailureRule, float]:
        kind = TEST_KINDS.match(test_id)
        try:
            if kind is None:
                raise MatfitError(ErrorCode.NOT_FOUND, test_id)
            obj = self._catalog.objective(kind.objective)
        except MatfitError:
            return FailureRule(), 0.2
        return obj.failure_rule, float(obj.stiffness_fraction)

    def _observation(self, c: CaseSpec, profile: ExecutionProfile) -> tuple[ArtifactRef | None, str]:
        if not c.dataset_id:
            return None, ""
        rel = dataset_meta_path(c.dataset_id)
        if not self._files.exists(rel):
            return None, ""
        data = self._files.read_bytes(rel)
        try:
            meta = json.loads(data)
        except ValueError:
            return None, ""
        if not isinstance(meta, dict):
            return None, ""
        if meta.get("synthetic") and not profile.synthetic_allowed:
            return None, SYNTHETIC_NOTE
        qc = meta.get("qc")
        note = QC_FAIL_NOTE if isinstance(qc, dict) and qc.get("verdict") == "fail" else ""
        return ArtifactRef(c.dataset_id, rel, "dataset_meta", 1, sha256_bytes(data)), note

    def _cell(self, vp: VerifyVariantPlan, manifest: ProjectManifest, c: CaseSpec, study: VerifyStudy,
              profile: ExecutionProfile, warnings: tuple[str, ...]
              ) -> tuple[VerifyCellPlan | CellExclusion, CellInfo, Any]:
        """(칸 계획 | 제외, 표시 정보, 칸 컴파일 계획 | None)."""
        v, p = vp.variant_id, vp.package.package_id
        link = link_for(c)
        if link is None:
            kind = TEST_KINDS.get(c.test_id)
            label = kind.label if kind is not None else c.test_id
            return CellExclusion(v, c.case_id, "no_link", f"{label}: 시험 레시피 조합이 없는 시험"), CellInfo(), None
        method: str | None = condition_method(c.condition_id) if c.condition_id else None
        if method is None:
            combo = linked_combo(self._files, link, c)
            method = combo[1] if combo is not None else None
        case = c
        mesh_id = study.mesh_id
        if method is None:
            pair = link.linked(c)
            if pair is None:
                return (CellExclusion(v, c.case_id, "no_condition",
                                      "시험 레시피 조건 없음 — 3단계에서 조건을 고르거나 2단계에서 확정"), CellInfo(), None)
            combo_s, state = f"{pair[0]}@{pair[1]}", LEGACY_STATE
            try:
                owner = link.package_of(link.load(self._files, *pair))
            except MatfitError as e:
                return (CellExclusion(v, c.case_id, "compile", f"확정 시험 레시피를 쓸 수 없다: {e.message}", combo_s),
                        CellInfo(state), None)
            if owner != p:
                return (CellExclusion(v, c.case_id, "legacy_package",
                                      f"조건 없는 예전 연결: 확정 PKG {owner or '-'}에서만", combo_s),
                        CellInfo(state), None)
        else:
            try:
                rid = combo_id(method, p)
                st = self._combo_status(link.kind, method, p)
            except MatfitError as e:
                return (CellExclusion(v, c.case_id, "combo", f"조합 {method}--{p}: {e.message}"),
                        CellInfo("미확정"), None)
            state = st.state
            if st.state != "확정" or not st.recipe_hash:
                why = st.reason or f"2. 모델에서 시험 레시피 {method}의 적용 PKG에 {p}를 넣고 확정"
                return (CellExclusion(v, c.case_id, "combo", f"조합 {rid} {st.state}: {why}", rid),
                        CellInfo(state), None)
            combo_s = f"{rid}@{st.recipe_hash}"
            case = link.with_link(c, rid, st.recipe_hash)
            try:
                mesh_id = getattr(self._method(link.kind, method), "mesh_id", None) or study.mesh_id
            except MatfitError:
                mesh_id = study.mesh_id
        cell_manifest = replace(manifest, cases=tuple(case if x.case_id == c.case_id else x for x in manifest.cases))
        compiler = RecipeCompiler(self._reg, cell_manifest, self._catalog, self._files, self._services(),
                                  card_reader=self._card_reader(frozenset(o.card_id for o in self._overrides(v, study))))
        try:
            plan = compiler.compile(self._recipe(p, study, profile, mesh_id), profile, recipe_sha256="", mode="verify",
                                    case_ids=(c.case_id,))
        except MatfitError as e:
            return (CellExclusion(v, c.case_id, "compile", _one_line(e), combo_s),
                    CellInfo(state, tuple(i.message for i in compiler.warnings)), None)
        info = CellInfo(state, tuple(warnings) + tuple(i.message for i in compiler.warnings))
        compiled = plan.stages[0].cases[0]
        rule, frac = self._metric_rules(c.test_id)
        obs, note = self._observation(c, profile)
        return (VerifyCellPlan(v, compiled, plan.mesh, combo_s, default_metrics(c.test_id), rule, frac, obs, note),
                info, plan)

    def _method(self, kind: str, method_id: str) -> Any:
        svc = self._links.service(kind) if self._links is not None else None
        fn = getattr(svc, "method", None)
        if fn is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험 레시피 서비스 없음: {kind}")
        return fn(method_id)

    @staticmethod
    def _overrides(variant_id: str, study: VerifyStudy) -> tuple[Any, ...]:
        return next((v.overrides for v in study.variants if v.variant_id == variant_id), ())

    # -------------------------------------------------------------- 공개

    def compile(self, study: VerifyStudy, profile: ExecutionProfile) -> VerifyPlan:
        """구조·프로젝트 대조는 호출자(`VerifyService.check`)가 먼저 한다. 칸 판정에 걸린 칸은 제외로 보고한다."""
        self.cell_info = {}
        cases = tuple(c for c in (self._project.case(cid) for cid in study.case_ids) if c is not None)
        variants: list[VerifyVariantPlan] = []
        cells: list[VerifyCellPlan] = []
        excluded: list[CellExclusion] = []
        plugin_refs: set[str] = {profile.solver_ref, study.material_model}
        snaps: dict[str, RigRecipe] = {}
        for v in study.variants:
            vp, manifest, code, warnings = self._variant(v, study, profile)
            variants.append(vp)
            for c in cases:
                if manifest is None:
                    excluded.append(CellExclusion(v.variant_id, c.case_id, code, vp.error))
                    self.cell_info[(v.variant_id, c.case_id)] = CellInfo()
                    continue
                got, info, plan = self._cell(vp, manifest, c, study, profile, warnings)
                self.cell_info[(v.variant_id, c.case_id)] = info
                if isinstance(got, CellExclusion):
                    excluded.append(got)
                    continue
                cells.append(got)
                plugin_refs.update(plan.plugin_refs)
                snaps.update((r.recipe_hash, r) for r in plan.rig_recipes)
        return VerifyPlan(
            mode="verify", study_hash=study_hash(study), profile=profile, material_model_ref=study.material_model,
            variants=tuple(variants), cases=cases, cells=tuple(cells), excluded=tuple(excluded),
            plugin_refs=tuple(sorted(plugin_refs)), app_build=APP_BUILD,
            rig_recipes=tuple(snaps[h] for h in sorted(snaps)))


def runnable_issues(plan: VerifyPlan) -> tuple[Issue, ...]:
    """실행 칸이 0일 때 제출 오류의 issues(제외 사유, path `cells.<v>.<c>`)."""
    return tuple(Issue(ErrorCode.INVALID_INPUT, f"cells.{x.variant_id}.{x.case_id}", f"[{x.code}] {x.reason}")
                 for x in plan.excluded)


__all__ = [
    "LEGACY_STATE",
    "QC_FAIL_NOTE",
    "SYNTHETIC_NOTE",
    "CardSource",
    "CellExclusion",
    "CellInfo",
    "VariantMaterial",
    "VerifyCellPlan",
    "VerifyCompiler",
    "VerifyPlan",
    "VerifyVariantPlan",
    "card_source",
    "copy_source",
    "package_materials",
    "runnable_issues",
    "variant_rows",
]
