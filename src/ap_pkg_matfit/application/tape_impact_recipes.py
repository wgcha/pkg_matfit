"""테이프 고속 시험 레시피(계약 stage28-tape-impact §3): 방법 하나가 시험기 설정, 받침·듀폰 지그 판·팁·메쉬, ID 기저를 갖고 대상
시편(듀폰 프레임)마다 확정한다.

저장 배치와 확정본의 파일은 소형충격과 같고(`rig_recipes`) 폴더는 `tape_impact_recipes/`다(`test_recipes/`는 다른 코드가 `RigRecipe`로
읽는다). 케이스 칸도 같은 `test_recipe_id`·`test_recipe_hash`를 쓴다. 방법 저장·대상·상태는 `method_store`, 시험기 설정 사본은
`rig_methods`가 맡는다. 재료 표의 값은 확정본에 굳히지 않는다: 테이프·창판의 값을 고쳐도 다시 확정하지 않는다.
지그 방향마다 다른 것(자료형·폴더·검사·조립·메쉬·해시·하중 경고)은 클래스 속성 `layout`(`dupont_layout`)이 정한다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.chit_spec import IdPlan, package_geometry_hash
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.dupont_plan import estimate_steps, step_issues
from ap_pkg_matfit.domain.dupont_spec import DupontAssembly, DupontSpec, TapeImpactMethod, TapeImpactRecipe, cleaned_spec
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import Geometry, PackageSpec, package_test_issue
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes, to_jsonable
from ap_pkg_matfit.domain.mesh import CheckResult, MeshResult
from ap_pkg_matfit.domain.rig import RigConfig, RigPart, RigScene, rig_config_issues, used_ids
from ap_pkg_matfit.domain.rig_surface import boundary_scene
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_case import GPU_MSG
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.domain.tests import MetricProfile, TestSetup, load_dt2ms

from ._codec import decode
from .dupont_layout import NORMAL, DupontLayout
from .evaluations import BuiltModel, ModelBuilder, mesh_invalid
from .method_store import check_recipe_target, invalid
from .ports import CardContext, ProjectFiles, RigKeywordIO, _cached_mesh_fingerprint
from .recipe_combos import check_applies_to, check_method_id, combo_id, condition_key
from .recipe_links import CompileScope, LinkEnv, RecipeLink
from .rig_methods import RigMethodStore, _combo_mismatch, _fixed_parts, _id_issues
from .rig_recipes import LSDYNA_SOLVER_REF, MODEL_SOLVER_REF, base_card_context
from .rig_service import RigService

if TYPE_CHECKING:
    from .project_service import ProjectService

TAPE_IMPACT_FOLDER = NORMAL.folder
RECIPES_DIR = TAPE_IMPACT_FOLDER.root
method_path = TAPE_IMPACT_FOLDER.method_path


@dataclass(frozen=True, eq=False, slots=True)
class TapeImpactPreview:
    package: PackageSpec
    assembly: DupontAssembly
    mesh: MeshResult
    ids: IdPlan                          # 모델이 쓸 번호(확정하면 이 값으로 굳는다)
    checks: tuple[CheckResult, ...]
    warnings: tuple[Issue, ...]          # 막지 않는 치수·마찰 경고
    rig_scene: RigScene
    rig_parts: tuple[RigPart, ...]       # 검사에 쓴 시험기 고정 파트
    ok: bool


# ---------------------------------------------------------------- 확정본

def _cleaned(spec: DupontSpec) -> DupontSpec:
    """정수로 넣은 칸은 실수로, 쓰지 않는 구멍 치수와 정지 마찰과 같은 운동 마찰은 비움으로: 같은 값이면 해시도 같게."""
    return cleaned_spec(decode(DupontSpec, to_jsonable(spec)))


def _frame(recipe: TapeImpactRecipe) -> TapeFrame:
    frame = recipe.package.frame
    if frame is None:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe.recipe_id}에 듀폰 프레임 시편 정보가 없습니다. "
                                                   "[시험 레시피 확정]을 다시 하세요")
    return frame


def mesh_dupont(layout: DupontLayout, *args: Any) -> tuple[MeshResult, IdPlan]:
    """그 방향의 메쉬. 미리보기·확정·다시 확정 검사가 모두 이 함수로 만든다."""
    return layout.mesh(*args)  # type: ignore[return-value]


def _built(layout: DupontLayout, recipe: TapeImpactRecipe) -> tuple[DupontAssembly, MeshResult]:
    """확정본의 값으로 다시 만든 배치와 메쉬."""
    asm = layout.build_assembly(recipe.rig, recipe.rig_parts, _frame(recipe), recipe.spec)
    return asm, mesh_dupont(layout, asm, recipe.ids, recipe.rig_id_use, recipe.rig_parts)[0]


@lru_cache(maxsize=64)
def _mesh_fingerprint(layout: DupontLayout, recipe: TapeImpactRecipe) -> str:
    """지금 프로그램이 확정본의 값으로 만드는 메쉬의 지문(한 번에 0.1 ~ 0.2 s라 기억해 둔다)."""
    return _built(layout, recipe)[1].fingerprint()


def load_tape_impact_recipe(files: ProjectFiles, recipe_id: str, recipe_hash: str, *, check_files: bool = True,
                            layout: DupontLayout = NORMAL) -> TapeImpactRecipe:
    """확정본 판독과 검사. 없음 → NOT_FOUND, 내용·파일·식별값 불일치 → HASH_MISMATCH. check_files=False면 `recipe.json`만 보고
    시험기·모델 파일의 지문은 건너뛴다(상태 표시용)."""
    r = layout.folder.read_recipe(files, recipe_id, recipe_hash, layout.recipe_type)
    again = layout.recipe_hash(r.rig, r.rig_fixed_sha256, r.package_geometry_hash, r.spec, r.ids)
    if again != recipe_hash or r.recipe_hash != recipe_hash or r.recipe_id != recipe_id:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe_id}가 확정 당시와 다릅니다. 바깥에서 고쳤다면 "
                                                   "[시험 레시피 확정]을 다시 하세요")
    check_recipe_target(r, recipe_id)
    if check_files:
        base = layout.folder.snapshot_dir(recipe_id, recipe_hash)
        files.read_bytes(f"{base}/rig_fixed.k", r.rig_fixed_sha256)         # 다르면 HASH_MISMATCH
        files.read_bytes(f"{base}/model.k", r.model_sha256)
    return r


def changed_reason(recipe: TapeImpactRecipe, package: PackageSpec | None, method: TapeImpactMethod | None,
                   rig: RigConfig | None, layout: DupontLayout = NORMAL) -> str | None:
    """확정본이 지금 값과 맞지 않는 사유(맞으면 None): 시편 → 방법의 지그·팁·메쉬 → 방법의 시험기 설정과 ID → 지금 시험기 설정
    (`rig`) → 메쉬. 방법을 읽을 수 없으면(None) 확정본의 값으로 본다."""
    pid = recipe.package.package_id
    if package is None:
        return f"시편 {pid}가 프로젝트에 없습니다"
    now = package_geometry_hash(package)
    if now != recipe.package_geometry_hash:
        return f"시편 {pid}의 치수나 재료 이름이 확정 때와 다릅니다"
    source: Any = recipe if method is None else method
    if cleaned_spec(source.spec) != recipe.spec:
        return f"시험 레시피 {recipe.method_id}의 받침·지그 판·팁·메쉬 값이 확정 때와 다릅니다"
    why = _combo_mismatch(source, pid, now, recipe, rig, same_spec=True)
    if why is None and _mesh_fingerprint(layout, recipe) != recipe.mesh_fingerprint:
        return "이 프로그램이 만드는 메쉬가 확정 때와 다릅니다"
    return why


def _unfit_reason(package: PackageSpec, layout: DupontLayout) -> str | None:
    """이 시험에 쓸 수 없는 대상이면 이유."""
    issue = package_test_issue(package, layout.test.test_id)
    return issue.message if issue is not None else None


def impact_geometry(package: PackageSpec, asm: DupontAssembly, setup: TestSetup, field: str = "dupont") -> Geometry:
    """조립 → `Geometry`(`field` = 조립 형상을 싣는 칸). 보의 굽힘 응력 식이 맞지 않아 `flexure`는 비운다."""
    z = [0.0]
    for la in package.layers:
        z.append(z[-1] + float(la.thickness_mm))
    return Geometry(
        package_id=package.package_id, test_id=setup.test_id, orientation="front", layers=package.layers,
        layer_z=tuple(z), length_mm=float(package.length_mm), width_mm=float(package.width_mm), jigs=(),
        initial_gap_mm=float(asm.spec.tip.initial_gap_mm), flexure=None, jig=setup.jig, **{field: asm})


# ---------------------------------------------------------------- 연결 어댑터

class TapeImpactRecipeLink(RecipeLink):
    """테이프 고속 시험 레시피 연결(TestKind.recipe_link == "tape_impact"). 모델은 확정본의 시험기·시편·시험 조건으로 만든다."""

    layout = NORMAL
    kind = "tape_impact"
    label = "테이프 고속 시험 레시피"
    case_label = "테이프 고속 케이스"
    noun = "시편"
    id_field = "test_recipe_id"
    hash_field = "test_recipe_hash"
    builds_model = True
    plan_field = "tape_impact_recipes"
    recompute_end_time = True           # 팁의 처음 틈이 시험 레시피마다 다르다
    by_materials = True
    new_case_id = "target"              # [하중 추가]: 조건 이름이 길어 ID는 시편 이름만(조건은 옆 칸에 있다)

    def latest_hash(self, files: ProjectFiles, recipe_id: str) -> str | None:
        return self.layout.folder.latest_hash(files, recipe_id)

    def load(self, files: ProjectFiles, recipe_id: str, recipe_hash: str, *, check_files: bool = True) -> TapeImpactRecipe:
        return load_tape_impact_recipe(files, recipe_id, recipe_hash, check_files=check_files, layout=self.layout)

    def package_of(self, snapshot: Any) -> str | None:
        return snapshot.package.package_id if snapshot is not None else None

    # -------------------------------------------------------------- 다시 확정·컴파일

    def _rig_config(self, env: LinkEnv, rig_id: str) -> RigConfig | None:
        """지금 시험기 설정. 확정 서비스가 없으면 None(비교 생략)."""
        svc: Any = env.service(self.kind)
        return None if svc is None else svc.current_rig_config(rig_id)

    def _changed(self, env: LinkEnv, recipe: TapeImpactRecipe) -> str | None:
        """`changed_reason`을 지금 프로젝트의 시편, 저장된 방법, 지금 시험기 설정으로."""
        try:
            method = self.layout.folder.read_method(env.files, recipe.method_id, self.layout.method_type)
        except MatfitError:
            method = None
        return changed_reason(recipe, env.project.package(recipe.package.package_id), method,
                              self._rig_config(env, recipe.rig.rig_id), self.layout)

    def stale(self, env: LinkEnv) -> dict[str, str]:
        out: dict[str, str] = {}
        for c in env.project.cases:
            pair = self.linked(c)
            if not self.handles(c) or pair is None:
                continue
            try:
                why = self._changed(env, self.load(env.files, *pair, check_files=False))
            except MatfitError:
                continue                    # 없음·변조는 컴파일 검사가 따로 알린다
            if why is not None:
                out[c.case_id] = why
        return out

    def check_compile(self, scope: CompileScope, case: CaseSpec, path: str) -> TapeImpactRecipe | None:
        """확정본이 있고 지금 시편·시험 조건·시험기와 맞는가(오류 경로 `cases.<id>.test_recipe`), 이 솔버로 풀 수 있는가, 기준값과
        하중으로 시험이 되는가(경고, `_check_load`)."""
        pair = self.linked(case)
        if pair is None:
            return None                     # 시험 정의 validate가 알린다
        cid, rpath = case.case_id, f"cases.{case.case_id}.test_recipe"
        if scope.profile.solver_mode == "gpu":
            scope.bad("execution_profile.solver_mode", f"케이스 {cid}: {GPU_MSG}")
        try:
            r = self.load(scope.env.files, *pair)
            why = self._changed(scope.env, r)
        except MatfitError as e:
            scope.bad(rpath, f"케이스 {cid}: 확정한 시험 레시피를 쓸 수 없습니다: {e.message}", e.code)
            return None
        if why is not None:
            scope.bad(rpath, f"케이스 {cid}: {why} — {self.layout.test.model_tab_label} 탭에서 [시험 레시피 확정]을 다시 하세요")
            return r
        rig_id = r.rig.rig_id
        if not r.rig_has_mesh:
            tell = scope.bad if scope.profile.solver_ref == LSDYNA_SOLVER_REF else scope.warn
            tell(rpath, f"케이스 {cid}: 시험기 {rig_id}에 메쉬가 없어 LS-DYNA로는 실행할 수 없습니다 — 메쉬가 든 시험기를 고르세요")
        cur = self._rig_config(scope.env, rig_id)
        if cur is not None and cur.rig_sha256 != r.rig.rig_sha256:
            scope.warn(f"{rpath}.rig", f"케이스 {cid}: 시험기 {rig_id}의 원본이 확정 뒤 바뀌었습니다(확정할 때의 사본으로 "
                                       "계산합니다) — 새 시험기로 하려면 [시험 레시피 확정]을 다시 하세요")
        for i in (*self.layout.check(_frame(r), r.spec), *self.layout.mount_issues(r.rig, r.rig_parts, r.spec, _frame(r))):
            if i.severity == "warning":
                scope.warn(f"{rpath}.{i.path}", f"케이스 {cid}: {i.message}")
        self._check_load(scope, case, r)
        return r

    def base_rates(self, env: LinkEnv, cases: Sequence[CaseSpec]) -> Mapping[str, float]:
        from .dupont_fit import base_rates                  # 그 모듈이 이 모듈을 쓴다

        return base_rates(env, cases)

    def _check_load(self, scope: CompileScope, case: CaseSpec, recipe: TapeImpactRecipe) -> None:
        """기준값으로 만든 법칙과 케이스 하중으로 하중·Time step 경고를 낸다. 빠진 재료 값·하중과 계획에 함께 쓸 수 없는 시편은
        다른 검사가 알리므로 넘어간다."""
        cid, frame, load = case.case_id, _frame(recipe), dict(case.load)
        fields = scope.material_fields(scope.rate) or {}
        if not {frame.tape_material, frame.panel_material} <= fields.keys() \
                or not all(load.get(k, 0.0) > 0 for k in ("velocity", "mass", "end_time")):
            return
        try:
            panel, law = laws_of(frame, fields)
        except MatfitError as e:
            scope.bad(f"cases.{cid}.deck", f"케이스 {cid}: {e.message}", e.code)
            return
        end, dt2ms = load["end_time"], load_dt2ms(load)
        found: list[Issue] = []
        asm = self.layout.build_assembly(recipe.rig, recipe.rig_parts, frame, recipe.spec)
        try:
            found += self.layout.load_issues(asm, panel, law, velocity=load["velocity"], mass_t=load["mass"], end_time_s=end,
                                             rated=scope.rate == "dynamic")
        except MatfitError as e:                # 빠른 계산만 못 하는 것이라 막지 않는다
            scope.warn(f"cases.{cid}.load", f"케이스 {cid}: 빠른 계산을 하지 못해 하중을 점검하지 않았습니다: {e.message}")
        if dt2ms:
            found += step_issues(estimate_steps(asm, _built(self.layout, recipe)[1], panel, law, end, dt2ms), dt2ms)
        for i in found:
            scope.warn(f"cases.{cid}.{i.path}", f"케이스 {cid}: {i.message}")

    # -------------------------------------------------------------- 모델·카드

    def build_model(self, builder: ModelBuilder, case: CaseSpec, setup: TestSetup,
                    profile: MetricProfile) -> BuiltModel:
        """확정본의 시편·시험 조건으로 형상·메쉬를 만든다. 계획의 시편(`builder.package`)은 재료 번호와 카드만 정하므로 쓰지
        않는다. 메쉬가 확정 때와 다르면 HASH_MISMATCH."""
        recipe: TapeImpactRecipe = builder.snapshot_for(case)       # type: ignore[assignment]
        # 모델은 확정본만 따른다(하중과 무관) → 같은 확정본의 케이스는 같은 model_id
        key = content_hash({f"{self.kind}_recipe": recipe.recipe_hash, "test_id": setup.test_id, "jig": setup.jig,
                            "package": recipe.package})

        def make() -> tuple[Geometry, MeshResult, str]:
            asm, mesh = _built(self.layout, recipe)
            if not mesh.ok:
                raise mesh_invalid(mesh)
            if _cached_mesh_fingerprint(mesh) != recipe.mesh_fingerprint:
                raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe.recipe_id}의 메쉬가 확정 때와 다릅니다. "
                                                           "[시험 레시피 확정]을 다시 하세요")
            return (impact_geometry(recipe.package, asm, setup, self.layout.geometry_field), mesh,
                    content_hash({"key": key, "mesh": recipe.mesh_fingerprint}))

        geo, mesh, fp = builder.cached(key, make)
        return BuiltModel("m-" + fp[:12], case, setup, geo, mesh, profile, fp)

    def card_context(self, base: CardContext, snapshot: Any | None) -> CardContext:
        """재료 번호 = 확정본의 기저부터 이름 순서로. 이 시편의 재료가 먼저라 계획에 다른 재료가 더 있어도 `model.k`와 맞는다."""
        if snapshot is None:
            return base
        mid = int(snapshot.ids.mid)
        own = {la.material for la in snapshot.package.layers}
        keys = sorted((k for k, _mid in base.mid_map), key=lambda k: (k not in own, k))
        return replace(base, mid_map=tuple((k, mid + j) for j, k in enumerate(keys)), mid_range=(mid, mid + 99))

    def preview_scene(self, snapshot: Any) -> RigScene | None:
        """확정본의 시험기 고정 파트 외곽(모델 미리보기)."""
        return boundary_scene(None, [p.pid for p in snapshot.rig_parts], parts=snapshot.rig_parts)

    def initial_gap(self, files: ProjectFiles, case: CaseSpec) -> float | None:
        """확정본의 팁 처음 틈. 연결이 없으면 INVALID_INPUT."""
        pair = self.linked(case)
        if pair is None:
            raise invalid(f"케이스 {case.case_id}에 확정한 시험 레시피가 없어 종료 시간을 계산할 수 없습니다 — "
                          f"{self.layout.test.model_tab_label} 탭에서 [시험 레시피 확정]을 누르세요", "test_recipe")
        return float(self.load(files, *pair, check_files=False).spec.tip.initial_gap_mm)

    def for_package(self, service: object, case: CaseSpec, package_id: str) -> tuple[CaseSpec, TapeImpactRecipe]:
        """S9: 케이스의 확정본과 같은 시험기·시험 조건으로 그 시편을 확정해 연결한다(이미 그 시편이고 형상이 그대로면 그대로).
        ID 기저는 방법이 요청한 것을 쓴다(확정본의 번호는 그 시편의 메쉬에 맞춘 값이다)."""
        svc: TapeImpactRecipeService = service                      # type: ignore[assignment]
        r = svc.confirmed(case.test_recipe_id, case.test_recipe_hash)           # type: ignore[arg-type]
        if r.package.package_id != package_id or svc.package_changed(r):
            method = svc._method_or_none(r.method_id)  # noqa: SLF001 - 같은 모듈
            ids = method.ids if method is not None else IdPlan()
            r = svc.confirm_combo(r.method_id, package_id,
                                  source=self.layout.method_type(r.method_id, r.rig, r.spec, ids))
        return self.with_link(case, r.recipe_id, r.recipe_hash), r


TAPE_IMPACT_LINK = TapeImpactRecipeLink()


# ---------------------------------------------------------------- 서비스

class TapeImpactRecipeService(RigMethodStore[TapeImpactMethod, TapeImpactRecipe]):
    """테이프 고속 시험 레시피의 저장·미리보기·확정(`RigMethodStore`에 듀폰 지그의 검사와 확정을 더한 것)."""

    layout = NORMAL
    kind = "tape_impact"
    link = TAPE_IMPACT_LINK
    folder = TAPE_IMPACT_FOLDER
    method_type = TapeImpactMethod

    def __init__(self, files: ProjectFiles, rigs: RigService, io: RigKeywordIO, projects: "ProjectService") -> None:
        super().__init__(files, projects, rigs)
        self._io = io

    def new_method(self, method_id: str, rig_id: str, applies_to: Sequence[str] = ()) -> TapeImpactMethod:
        """시험기의 지금 설정과 처음 값의 새 방법(쓰기 없음, 저장은 save_method). 이미 있는 ID는 INVALID_INPUT."""
        check_method_id(method_id)
        self._check_free_id(method_id)
        return self.layout.method_type(
            method_id, self._rigs.get(rig_id).config, self.layout.default_spec(),
            applies_to=check_applies_to(self.link, self._projects.load(), method_id, (), applies_to))

    def _load(self, recipe_id: str, recipe_hash: str, *, check_files: bool = True) -> TapeImpactRecipe:
        return self.link.load(self._files, recipe_id, recipe_hash, check_files=check_files)

    # -------------------------------------------------------------- 검사

    def _issues(self, method: TapeImpactMethod) -> list[Issue]:
        """시편과 무관한 방법 값의 오류·경고(시험기 → 시험 조건 → ID 기저). 시험기가 없으면 NOT_FOUND."""
        rec = self._rigs.get(method.rig.rig_id)
        out = [*(replace(i, path=f"rig.{i.path}") for i in rig_config_issues(rec.model, method.rig)),
               *self.layout.spec_issues(method.spec)]
        if not any(i.severity == "error" for i in out):
            out += self.layout.mount_issues(method.rig, _fixed_parts(rec, method.rig), method.spec, None)
        return [*out, *_id_issues(method.ids)]

    def _cleaned(self, method: TapeImpactMethod) -> TapeImpactMethod:
        # 값이 틀렸으면 넣은 그대로 둔다: 바로 뒤의 `_method_errors`가 어느 칸인지 알린다
        return method if self._method_errors(method) else replace(method, spec=_cleaned(method.spec))

    def _method_errors(self, method: TapeImpactMethod) -> Sequence[Issue]:
        return [i for i in self._issues(method) if i.severity == "error"]

    def _matcher(self, method: TapeImpactMethod, package: PackageSpec) -> Callable[[TapeImpactRecipe], str | None]:
        rig = self.current_rig_config(method.rig.rig_id)
        return lambda recipe: changed_reason(recipe, package, method, rig, self.layout)

    def method_issues(self, method_id: str) -> tuple[Issue, ...]:
        """방법 검사(쓰기 없음): 시험기·시험 조건·ID, 그다음 대상 시편마다 치수 관계. 저장한 뒤 시험기 설정이 바뀌었으면 경고를
        달고, 검사는 확정할 때처럼 지금 설정으로 한다."""
        stored = self.method(method_id)
        try:
            m: TapeImpactMethod = self._current(stored)
            issues = self._issues(m)
        except MatfitError as e:
            return (Issue(e.code, "rig", e.message),)
        return (*issues, *self._refresh_issues(stored, m), *self._target_issues(m))

    def package_issues(self, method: TapeImpactMethod, package: PackageSpec) -> tuple[Issue, ...]:
        """시편 치수와 시험 조건의 관계. 시편과 무관한 값은 방법 검사(`method_issues`)가 한 번 알린다."""
        p = package.package_id
        unfit = _unfit_reason(package, self.layout)
        if unfit is not None or package.frame is None:
            return (Issue(ErrorCode.INVALID_INPUT, f"applies_to.{p}", f"{p}: {unfit}"),)
        own = set(self.layout.spec_issues(method.spec))
        return tuple(replace(i, path=f"applies_to.{p}.{i.path}", message=f"시편 {p}: {i.message}")
                     for i in self.layout.check(package.frame, method.spec) if i not in own)

    # -------------------------------------------------------------- 미리보기·확정

    def generate(self, method: TapeImpactMethod, package: PackageSpec) -> TapeImpactPreview:
        """저장하지 않은 방법 × 시편의 형상·메쉬·검사(쓰기 없음). 값이 틀렸거나 이 시험에 쓸 수 없는 대상이면 INVALID_INPUT,
        메쉬 검사 실패는 `ok=False`."""
        unfit = _unfit_reason(package, self.layout)
        if unfit is not None or package.frame is None:
            raise invalid(f"{package.package_id}: {unfit}", "package_id")
        errors = self._method_errors(method)
        if errors:
            raise invalid(f"시험 레시피 {method.method_id}의 값을 고쳐야 합니다({len(errors)}건): {errors[0].message}",
                          issues=errors)
        model, spec = self._rigs.get(method.rig.rig_id).model, _cleaned(method.spec)
        fixed = tuple(_fixed_parts(self._rigs.get(method.rig.rig_id), method.rig))
        layout = self.layout
        asm = layout.build_assembly(method.rig, fixed, package.frame, spec)
        mesh, ids = mesh_dupont(layout, asm, method.ids, used_ids(model, method.rig), fixed)
        warnings = tuple(i for i in (*layout.check(package.frame, spec),
                                     *layout.mount_issues(method.rig, fixed, spec, package.frame))
                         if i.severity == "warning")
        return TapeImpactPreview(package, asm, mesh, ids, mesh.checks, warnings, self._rigs.scene(model.rig_id), fixed,
                                 bool(mesh.ok))

    def generate_combo(self, method_id: str, package_id: str) -> TapeImpactPreview:
        """저장한 방법의 미리보기(쓰기 없음). 확정과 같은 값(지금 시험기 설정)으로 만든다."""
        combo_id(method_id, package_id)
        return self.generate(self._current(self.method(method_id)), self._package(package_id))

    def confirm_combo(self, method_id: str, package_id: str,
                      source: TapeImpactMethod | None = None) -> TapeImpactRecipe:
        """시편 하나 확정: 메쉬까지 만들어 검사하고 확정본을 쓴다. 값 = `source`(S9) 또는 저장한 방법. 방법으로 확정할 때는 시험기
        설정 사본을 지금 설정으로 갱신하고, 바뀌었으면 확정 뒤 방법을 저장한다. 값 오류 → INVALID_INPUT, 메쉬 검사 실패 →
        MESH_INVALID."""
        rid = combo_id(method_id, package_id)
        if source is not None:
            return self._confirm(rid, package_id, source, latest=False)
        return self._confirm_current(method_id, rid, lambda m: self._confirm(rid, package_id, m))

    def _confirm(self, recipe_id: str, package_id: str, method: TapeImpactMethod, *,
                 latest: bool = True) -> TapeImpactRecipe:
        """같은 값의 확정본이 있으면 새로 쓰지 않고 확정 목록만 맞춘다(`RecipeFolder.relist`). 그 파일이 손상됐거나 메쉬가 그때와
        다르면(프로그램이 바뀜) 새로 쓴다."""
        preview = self.generate(method, self._package(package_id))
        if not preview.ok:
            raise mesh_invalid(preview.mesh)
        model = self._rigs.get(method.rig.rig_id).model
        data, includes = self._rigs.source(model.rig_id)
        fixed, report = self._io.write_fixed(data, includes, method.rig)
        fixed_sha, pgh = sha256_bytes(fixed), package_geometry_hash(preview.package)
        spec, ids, mesh = preview.assembly.spec, preview.ids, preview.mesh
        recipe = self.layout.recipe_type(
            recipe_id=recipe_id, recipe_hash=self.layout.recipe_hash(method.rig, fixed_sha, pgh, spec, ids), rig=method.rig,
            rig_fixed_sha256=fixed_sha, rig_has_mesh=bool(model.has_mesh), rig_standin=bool(model.standin),
            rig_parts=preview.rig_parts, rig_id_use=used_ids(model, method.rig), package=preview.package,
            package_geometry_hash=pgh, spec=spec, ids=ids, mesh_fingerprint=mesh.fingerprint(),
            mesh_checks=preview.checks, model_sha256="", method_id=method.method_id)
        try:
            old = self._load(recipe_id, recipe.recipe_hash)
        except MatfitError:
            old = None
        if old is not None and old.mesh_fingerprint == recipe.mesh_fingerprint:
            self.folder.relist(self._files, old, latest=latest)
            return old
        mid_map = self.link.card_context(base_card_context(MODEL_SOLVER_REF, preview.package), recipe).mid_map
        deck = self._io.write_dupont(recipe, mesh, mid_map)
        recipe = replace(recipe, model_sha256=sha256_bytes(deck))
        base = self.folder.snapshot_dir(recipe_id, recipe.recipe_hash)
        self._files.write_bytes_atomic(f"{base}/rig_fixed.k", fixed, kind="rig_fixed")
        self._files.write_json_atomic(f"{base}/rig_fixed.json", report, kind="rig_fixed_report")
        self._files.write_bytes_atomic(f"{base}/model.k", deck, kind=f"{self.kind}_model")
        self._files.write_json_atomic(f"{base}/mesh_summary.json", {
            "fingerprint": recipe.mesh_fingerprint, "quality": mesh.quality, "checks": mesh.checks, "parts": mesh.parts,
            "ids": ids}, kind=f"{self.kind}_mesh_summary")
        self.folder.write_recipe(self._files, recipe)
        return recipe

    def case_for_condition(self, condition_id: str, case_id: str, specimen_id: str) -> CaseSpec:
        """방법(조건 1개 = 방법 1개)의 새 케이스(저장 안 함, 미연결). 하중은 시험 종류의 처음 값이다."""
        test = self.layout.test
        if condition_key(condition_id) is not None:
            raise invalid(f"{test.model_tab_label}의 조건 ID는 시험 레시피 ID 그대로입니다: {condition_id!r}", "condition_id")
        m = self.method(condition_id)
        return CaseSpec(case_id, specimen_id, test.test_id, test.default_jig, "front", None, "fit",
                        test.load_defaults, condition_id=m.method_id)

    def _package(self, package_id: str) -> PackageSpec:
        pkg = self._projects.load().package(package_id)
        if pkg is None:
            raise invalid(f"알 수 없는 시편: {package_id}", "package_id")
        return pkg


__all__ = ["TAPE_IMPACT_FOLDER", "TAPE_IMPACT_LINK", "TapeImpactPreview", "TapeImpactRecipeLink", "TapeImpactRecipeService",
           "changed_reason", "impact_geometry", "load_tape_impact_recipe", "method_path"]
