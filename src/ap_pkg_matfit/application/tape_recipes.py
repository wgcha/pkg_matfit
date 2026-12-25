"""테이프 정적 시험 레시피(계약 stage27c-tape-tab §3): 방법 하나가 DCB·ENF 지그, 마찰, 메쉬를 갖고 대상 시편마다 확정한다.

저장 배치와 방법·대상·상태 처리는 `method_store`와 같고 폴더는 `tape_recipes/`다(`test_recipes/`는 다른 코드가 시험기
레시피로 읽는다). 케이스 칸은 소형충격과 같은 `test_recipe_id`·`test_recipe_hash`를 쓴다.
확정본은 시편 형상과 그 시편 종류가 쓰는 값만 굳힌다: ENF 스팬을 고쳐도 DCB 확정은 풀리지 않는다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.friction import normalize_friction
from ap_pkg_matfit.domain.geometry import Geometry, PackageSpec, package_test_issue
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, content_hash, to_jsonable
from ap_pkg_matfit.domain.mesh import CheckResult, MeshResult
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_case import GPU_MSG, laws_of, load_of
from ap_pkg_matfit.domain.tape_coupon import TapeCoupon
from ap_pkg_matfit.domain.tape_mesh import mesh_assembly
from ap_pkg_matfit.domain.tape_plan import ArmElastic, deck_issues, plan_load
from ap_pkg_matfit.domain.tape_static import (
    DcbJig, TapeAssembly, TapeStaticJig, build_assembly, jig_issues, validate_assembly,
)
from ap_pkg_matfit.domain.test_kinds import TAPE_STATIC
from ap_pkg_matfit.domain.tests import MetricProfile, TestSetup, load_dt2ms

from ._codec import decode
from .evaluations import BuiltModel, ModelBuilder, mesh_invalid
from .method_store import MethodStore, RecipeFolder, check_recipe_target, invalid
from .ports import ProjectFiles
from .recipe_combos import check_applies_to, check_method_id, combo_id
from .recipe_links import CompileScope, LinkEnv, RecipeLink, material_names

if TYPE_CHECKING:
    from .project_service import ProjectManifest

RECIPES_DIR = "tape_recipes"
TAPE_FOLDER = RecipeFolder(RECIPES_DIR, index_kind="tape_recipe_index", method_kind="tape_method",
                           recipe_kind="tape_recipe", method_label="테이프 시험 레시피")
method_path = TAPE_FOLDER.method_path
_KIND_LABELS = {"dcb": "DCB 지그·메쉬", "enf": "ENF 지그·마찰·메쉬"}      # 시편 종류 → 그 시험 모델이 쓰는 값


@dataclass(frozen=True, slots=True)
class TapeMethod:
    """테이프 정적 시험 레시피(방법). DCB·ENF 지그를 함께 갖고 시편 종류에 맞는 쪽만 쓴다. 위치 조건은 없다
    (케이스의 condition_id = method_id)."""
    method_id: str
    jig: TapeStaticJig = TapeStaticJig()
    applies_to: tuple[str, ...] = ()
    note: str = ""
    # 시험 레시피 라이브러리 버전 참조. 확정 해시·확정 상태에 들어가지 않는다
    library_ref: str = field(default="", metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class TapeRecipe:
    """시편 하나에 확정한 시험 모델. `jig`는 그 시편 종류가 쓰는 값만 담고 나머지 칸은 처음 값이다(`used_jig`)."""
    recipe_id: str
    method_id: str
    package: PackageSpec
    package_geometry_hash: str
    jig: TapeStaticJig
    mesh_fingerprint: str
    mesh_checks: tuple[CheckResult, ...]
    recipe_hash: str


@dataclass(frozen=True, eq=False, slots=True)
class TapePreview:
    package: PackageSpec
    assembly: TapeAssembly
    mesh: MeshResult
    checks: tuple[CheckResult, ...]
    warnings: tuple[Issue, ...]
    ok: bool


# ---------------------------------------------------------------- 확정이 굳히는 값

def _cleaned_jig(jig: TapeStaticJig) -> TapeStaticJig:
    """정수로 넣은 칸은 실수로, 정지 마찰과 같은 운동 마찰은 비움(None)으로: 같은 값이면 해시도 같게."""
    out: TapeStaticJig = decode(TapeStaticJig, to_jsonable(jig))
    fs, fd, dc = normalize_friction(out.friction_static, out.friction_dynamic, out.friction_decay)
    return replace(out, friction_static=fs, friction_dynamic=fd, friction_decay=dc)


def used_jig(kind: str, jig: TapeStaticJig) -> TapeStaticJig:
    """그 종류의 시편이 쓰는 값만 남긴 지그(안 쓰는 칸은 처음 값): DCB = DCB 지그·메쉬, ENF = ENF 지그·마찰·메쉬."""
    clean = _cleaned_jig(jig)
    return TapeStaticJig(dcb=clean.dcb, mesh=clean.mesh) if kind == "dcb" else replace(clean, dcb=DcbJig())


def tape_recipe_hash(package_hash: str, kind: str, jig: TapeStaticJig) -> str:
    """시편 형상 해시 + 그 종류가 쓰는 값. 안 쓰는 칸은 처음 값이라도 넣지 않는다(처음 값이 바뀌어도 해시가 그대로)."""
    j = used_jig(kind, jig)
    own: dict[str, object] = {"dcb": j.dcb} if kind == "dcb" else {
        "enf": j.enf, "friction": (j.friction_static, j.friction_dynamic, j.friction_decay, j.crack_friction)}
    return content_hash({"tape_recipe": package_hash, "mesh": j.mesh, **own})


@lru_cache(maxsize=64)
def _mesh_fingerprint(coupon: TapeCoupon, jig: TapeStaticJig) -> str:
    """지금 프로그램이 만드는 메쉬의 지문(한 번에 0.05 ~ 0.1 s라 기억해 둔다)."""
    return mesh_assembly(build_assembly(coupon, jig)).fingerprint()


def _coupon(recipe: TapeRecipe) -> TapeCoupon:
    coupon = recipe.package.tape
    if coupon is None:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe.recipe_id}에 테이프 시편 정보가 없습니다. "
                                                   "[시험 레시피 확정]을 다시 하세요")
    return coupon


def load_tape_recipe(files: ProjectFiles, recipe_id: str, recipe_hash: str) -> TapeRecipe:
    """확정본 판독과 검사. 없음 → NOT_FOUND, 내용·식별값 불일치 → HASH_MISMATCH."""
    r = TAPE_FOLDER.read_recipe(files, recipe_id, recipe_hash, TapeRecipe)
    again = tape_recipe_hash(r.package_geometry_hash, _coupon(r).kind, r.jig)
    if again != recipe_hash or r.recipe_hash != recipe_hash or r.recipe_id != recipe_id:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe_id}가 확정 당시와 다릅니다. 바깥에서 고쳤다면 "
                                                   "[시험 레시피 확정]을 다시 하세요")
    check_recipe_target(r, recipe_id)
    return r


def changed_reason(recipe: TapeRecipe, package: PackageSpec | None, jig: TapeStaticJig) -> str | None:
    """확정본이 지금 시편·지그 값과 맞지 않는 사유(맞으면 None): 시편 → 그 종류가 쓰는 지그 값 → 메쉬."""
    pid = recipe.package.package_id
    if package is None:
        return f"시편 {pid}가 프로젝트에 없습니다"
    now = package_geometry_hash(package)
    if now != recipe.package_geometry_hash:
        return f"시편 {pid}의 치수나 재료 이름이 확정 때와 다릅니다"
    coupon = _coupon(recipe)
    if tape_recipe_hash(now, coupon.kind, jig) != recipe.recipe_hash:
        return f"시험 레시피 {recipe.method_id}의 {_KIND_LABELS[coupon.kind]} 값이 확정 때와 다릅니다"
    if _mesh_fingerprint(coupon, recipe.jig) != recipe.mesh_fingerprint:
        return "이 프로그램이 만드는 메쉬가 확정 때와 다릅니다"
    return None


def _unfit_reason(package: PackageSpec) -> str | None:
    """이 시험에 쓸 수 없는 대상이면 이유."""
    issue = package_test_issue(package, TAPE_STATIC.test_id)
    if issue is not None:
        return issue.message
    return "테이프 시편의 치수와 재료가 없습니다" if package.tape is None else None


def tape_geometry(package: PackageSpec, asm: TapeAssembly, setup: TestSetup) -> Geometry:
    """조립 → `Geometry`(`tape` = 조립 형상, 지그도 여기에만 있다). 두 판이 갈라지는 시편에는 보의 굽힘 응력 식이 맞지 않아
    `flexure`는 비운다(지표 "파괴 응력"은 빈 값)."""
    z = [0.0]
    for la in package.layers:
        z.append(z[-1] + float(la.thickness_mm))
    return Geometry(
        package_id=package.package_id, test_id=setup.test_id, orientation="front", layers=package.layers,
        layer_z=tuple(z), length_mm=float(package.length_mm), width_mm=float(package.width_mm), jigs=(),
        initial_gap_mm=0.0, flexure=None, jig=setup.jig, tape=asm)


# ---------------------------------------------------------------- 연결 어댑터

class TapeRecipeLink(RecipeLink):
    """테이프 정적 시험 레시피 연결(TestKind.recipe_link == "tape"). 모델은 확정본의 시편과 지그로 만든다."""

    kind = "tape"
    label = "테이프 시험 레시피"
    case_label = "테이프 정적 케이스"
    noun = "시편"
    id_field = "test_recipe_id"
    hash_field = "test_recipe_hash"
    builds_model = True
    plan_field = "tape_recipes"
    recompute_end_time = True           # 하중 시간이 확정한 시편·지그의 진동 주기로 정해진다
    auto_velocity = True
    by_materials = True
    new_case_id = "condition_target"    # [하중 추가]: 고른 행과 조건·시편이 다르면 ID를 조건·시편에서 짓는다

    def latest_hash(self, files: ProjectFiles, recipe_id: str) -> str | None:
        return TAPE_FOLDER.latest_hash(files, recipe_id)

    def load(self, files: ProjectFiles, recipe_id: str, recipe_hash: str) -> TapeRecipe:
        return load_tape_recipe(files, recipe_id, recipe_hash)

    def package_of(self, snapshot: Any) -> str | None:
        return snapshot.package.package_id if snapshot is not None else None

    def rank_group(self, snapshot: Any) -> str:
        """DCB와 ENF의 최대 하중은 견줄 수 없다: 시편 종류로 나눈다."""
        return _coupon(snapshot).kind

    @staticmethod
    def _changed(env: LinkEnv, recipe: TapeRecipe) -> str | None:
        """`changed_reason`을 지금 프로젝트의 시편과 저장된 방법으로. 방법을 읽을 수 없으면 지그 값은 견주지 않는다."""
        try:
            jig = TAPE_FOLDER.read_method(env.files, recipe.method_id, TapeMethod).jig
        except MatfitError:
            jig = recipe.jig
        return changed_reason(recipe, env.project.package(recipe.package.package_id), jig)

    def stale(self, env: LinkEnv) -> dict[str, str]:
        out: dict[str, str] = {}
        for c in env.project.cases:
            pair = self.linked(c)
            if not self.handles(c) or pair is None:
                continue
            try:
                why = self._changed(env, self.load(env.files, *pair))
            except MatfitError:
                continue                    # 없음·변조는 컴파일 검사가 따로 알린다
            if why is not None:
                out[c.case_id] = why
        return out

    def check_compile(self, scope: CompileScope, case: CaseSpec, path: str) -> TapeRecipe | None:
        """확정본이 있고 지금 시편·지그·메쉬와 맞는가(오류 경로 `cases.<id>.test_recipe`), 이 솔버와 기준값·하중으로 덱을 풀 수
        있는가(`deck_issues`, 경로 `cases.<id>.deck` — 오류는 막고 경고는 4번 경고로)."""
        pair = self.linked(case)
        if pair is None:
            return None                     # 시험 정의 validate가 알린다
        rpath = f"cases.{case.case_id}.test_recipe"
        if scope.profile.solver_mode == "gpu":
            scope.bad("execution_profile.solver_mode", f"케이스 {case.case_id}: {GPU_MSG}")
        try:
            r = self.load(scope.env.files, *pair)
            why = self._changed(scope.env, r)
        except MatfitError as e:
            scope.bad(rpath, f"케이스 {case.case_id}: 확정한 시험 레시피를 쓸 수 없습니다: {e.message}", e.code)
            return None
        if why is not None:
            scope.bad(rpath, f"케이스 {case.case_id}: {why} — 테이프 정적 탭에서 [시험 레시피 확정]을 다시 하세요")
            return r
        for i in validate_assembly(_coupon(r), r.jig):
            if i.severity == "warning":
                scope.warn(f"{rpath}.{i.path}", f"케이스 {case.case_id}: {i.message}")
        self._check_deck(scope, case, r)
        return r

    @staticmethod
    def _check_deck(scope: CompileScope, case: CaseSpec, recipe: TapeRecipe) -> None:
        """기준값으로 만든 법칙과 케이스 하중으로 덱 점검을 한 번 한다. 빠진 재료 값·하중과 계획에 함께 쓸 수 없는 시편은 다른
        검사가 알리므로 넘어간다."""
        if scope.package is None or material_names(scope.package) != material_names(recipe.package):
            return
        fields = scope.material_fields(TAPE_STATIC.rate)
        load = dict(case.load)
        if fields is None or not all(load.get(k, 0.0) > 0 for k in ("velocity", "end_time")):
            return
        path = f"cases.{case.case_id}.deck"
        try:
            asm = build_assembly(_coupon(recipe), recipe.jig)
            arm, law = laws_of(asm, fields)
            found = deck_issues(asm, mesh_assembly(asm), arm, law, load_of(asm, arm, load["velocity"], load["end_time"]),
                                load_dt2ms(load))
        except MatfitError as e:
            scope.bad(path, f"케이스 {case.case_id}: {e.message}", e.code)
            return
        for i in found:
            tell = scope.warn if i.severity == "warning" else scope.bad
            tell(f"{path}.{i.path}", f"케이스 {case.case_id}: {i.message}")

    def build_model(self, builder: ModelBuilder, case: CaseSpec, setup: TestSetup,
                    profile: MetricProfile) -> BuiltModel:
        """확정본의 시편과 지그로 형상·메쉬를 만든다. 계획의 시편(`builder.package`)은 재료 번호와 카드만 정하므로 쓰지
        않는다. 메쉬가 확정 때와 다르면 HASH_MISMATCH."""
        recipe: TapeRecipe = builder.snapshot_for(case)             # type: ignore[assignment]
        # 모델은 확정본만 따른다(하중과 무관) → 같은 확정본의 케이스는 같은 model_id
        key = content_hash({"tape_recipe": recipe.recipe_hash, "test_id": setup.test_id, "jig": setup.jig,
                            "package": recipe.package})

        def make() -> tuple[Geometry, MeshResult, str]:
            asm = build_assembly(_coupon(recipe), recipe.jig)
            mesh = mesh_assembly(asm)
            if not mesh.ok:
                raise mesh_invalid(mesh)
            if mesh.fingerprint() != recipe.mesh_fingerprint:
                raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe.recipe_id}의 메쉬가 확정 때와 다릅니다. "
                                                           "[시험 레시피 확정]을 다시 하세요")
            return (tape_geometry(recipe.package, asm, setup), mesh,
                    content_hash({"key": key, "mesh": recipe.mesh_fingerprint}))

        geo, mesh, fp = builder.cached(key, make)
        return BuiltModel("m-" + fp[:12], case, setup, geo, mesh, profile, fp)

    def auto_load(self, files: ProjectFiles, project: "ProjectManifest", case: CaseSpec,
                  end_mm: float) -> Mapping[str, float]:
        """데이터의 끝 변위까지 정적으로 누르는 종료 시간과 속도(`tape_plan.plan_load`). 종료 시간을 직접 정한 케이스는
        그 시간에 맞는 속도만 구한다. 확정한 시험 레시피나 판 재료 값이 없으면 INVALID_INPUT."""
        pair = self.linked(case)
        if pair is None:
            raise invalid(f"케이스 {case.case_id}에 확정한 시험 레시피가 없어 하중을 계산할 수 없습니다 — 테이프 정적 탭에서 "
                          "[시험 레시피 확정]을 누르세요", "test_recipe")
        if not end_mm > 0:
            raise invalid(f"케이스 {case.case_id}: 데이터의 끝 변위는 0보다 커야 합니다(지금 {end_mm:g} mm)", "dataset")
        r = self.load(files, *pair)
        asm = build_assembly(_coupon(r), r.jig)
        manual = dict(case.load).get("end_time") if case.end_time_manual else None
        load = plan_load(asm, _arm(project.baseline.as_dict(), asm.coupon.arm_material), end_mm, manual)
        return {"end_time": load.time_s, "velocity": load.velocity_mm_s}

    def for_package(self, service: object, case: CaseSpec, package_id: str) -> tuple[CaseSpec, TapeRecipe]:
        """S9: 케이스의 확정본과 같은 지그로 그 시편을 확정해 연결한다(이미 그 시편이고 형상이 그대로면 그대로)."""
        svc: TapeRecipeService = service                            # type: ignore[assignment]
        r = svc.confirmed(case.test_recipe_id, case.test_recipe_hash)           # type: ignore[arg-type]
        if r.package.package_id != package_id or svc.package_changed(r):
            r = svc.confirm_combo(r.method_id, package_id, source=r.jig)
        return self.with_link(case, r.recipe_id, r.recipe_hash), r


_ARM_VALUES = (("static_e", "탄성계수"), ("nu", "푸아송비"), ("rho", "밀도"))


def missing_arm_text(values: Mapping[str, float], material: str) -> str:
    """판의 재료 값이 비어 하중을 계산하지 못하는 이유(다 있으면 빈 글)."""
    missing = [label for name, label in _ARM_VALUES if f"{material}.{name}" not in values]
    return "" if not missing else (f"판 재료 {material!r}의 {'·'.join(missing)} 값이 없어 하중을 계산할 수 없습니다 — "
                                   "시편 설계 탭에서 넣으세요")


def _arm(values: Mapping[str, float], material: str) -> ArmElastic:
    if why := missing_arm_text(values, material):
        raise invalid(why, f"baseline.{material}")
    e, nu, rho = (float(values[f"{material}.{name}"]) for name, _label in _ARM_VALUES)
    return ArmElastic(e, nu, rho)


TAPE_LINK = TapeRecipeLink()


# ---------------------------------------------------------------- 서비스

class TapeRecipeService(MethodStore[TapeMethod, TapeRecipe]):
    """테이프 시험 레시피의 저장·미리보기·확정(`MethodStore`에 테이프의 검사와 확정을 더한 것)."""

    kind = "tape"
    link = TAPE_LINK
    folder = TAPE_FOLDER
    method_type = TapeMethod

    def new_method(self, method_id: str, applies_to: Sequence[str] = ()) -> TapeMethod:
        """처음 값의 새 방법(쓰기 없음, 저장은 save_method). 이미 있는 ID는 INVALID_INPUT."""
        check_method_id(method_id)
        self._check_free_id(method_id)
        return TapeMethod(method_id, applies_to=check_applies_to(self.link, self._projects.load(), method_id, (),
                                                                 applies_to))

    def _load(self, recipe_id: str, recipe_hash: str, *, check_files: bool = True) -> TapeRecipe:
        return load_tape_recipe(self._files, recipe_id, recipe_hash)        # 확정본은 recipe.json 하나뿐이다

    def _cleaned(self, method: TapeMethod) -> TapeMethod:
        # 값이 틀렸으면 넣은 그대로 둔다: 바로 뒤의 `_method_errors`가 어느 칸인지 알린다
        return method if self._method_errors(method) else replace(method, jig=_cleaned_jig(method.jig))

    def _method_errors(self, method: TapeMethod) -> Sequence[Issue]:
        return [i for i in jig_issues(method.jig) if i.severity == "error"]

    def _matcher(self, method: TapeMethod, package: PackageSpec) -> Callable[[TapeRecipe], str | None]:
        return lambda recipe: changed_reason(recipe, package, method.jig)

    def method_issues(self, method_id: str) -> tuple[Issue, ...]:
        """방법 검사(쓰기 없음): 지그·마찰·메쉬 값, 그다음 대상 시편마다 치수 관계."""
        m = self.method(method_id)
        return (*jig_issues(m.jig), *self._target_issues(m))

    def package_issues(self, method: TapeMethod, package: PackageSpec) -> tuple[Issue, ...]:
        """시편 치수와 지그의 관계. 시편과 무관한 지그 값은 방법 검사(`method_issues`)가 한 번 알린다."""
        p = package.package_id
        unfit = _unfit_reason(package)
        if unfit is not None or package.tape is None:
            return (Issue(ErrorCode.INVALID_INPUT, f"applies_to.{p}", f"{p}: {unfit}"),)
        own = set(jig_issues(method.jig))
        return tuple(replace(i, path=f"applies_to.{p}.{i.path}", message=f"시편 {p}: {i.message}")
                     for i in validate_assembly(package.tape, method.jig) if i not in own)

    def generate(self, method: TapeMethod, package: PackageSpec) -> TapePreview:
        """저장하지 않은 방법 × 시편의 형상·메쉬·검사(쓰기 없음). 값이 틀렸거나 이 시험에 쓸 수 없는 대상이면 INVALID_INPUT,
        메쉬 검사 실패는 `ok=False`."""
        unfit = _unfit_reason(package)
        if unfit is not None or package.tape is None:
            raise invalid(f"{package.package_id}: {unfit}", "package_id")
        build_assembly(package.tape, method.jig)                    # 넣은 값 그대로 검사한 뒤 쓰는 값만 남긴다
        asm = build_assembly(package.tape, used_jig(package.tape.kind, method.jig))
        mesh = mesh_assembly(asm)
        warnings = tuple(i for i in validate_assembly(asm.coupon, asm.jig) if i.severity == "warning")
        return TapePreview(package, asm, mesh, mesh.checks, warnings, bool(mesh.ok))

    def generate_combo(self, method_id: str, package_id: str) -> TapePreview:
        """저장한 방법의 미리보기(쓰기 없음). 확정과 같은 값으로 만든다."""
        combo_id(method_id, package_id)
        return self.generate(self.method(method_id), self._package(package_id))

    def confirm_combo(self, method_id: str, package_id: str, source: TapeStaticJig | None = None) -> TapeRecipe:
        """시편 하나 확정: 메쉬까지 만들어 검사하고 확정본을 쓴다. 지그 = `source`(S9) 또는 저장한 방법. 값 오류 →
        INVALID_INPUT, 메쉬 검사 실패 → MESH_INVALID. 같은 값의 확정본이 있으면 새로 쓰지 않고 그것을 돌려주며, 확정 목록만
        맞춘다(`RecipeFolder.relist`: 목록에서 빠졌으면 넣고, 방법으로 확정했으면 최신으로). 그 파일이 손상됐거나 메쉬가
        그때와 다르면(프로그램이 바뀜) 새로 쓴다."""
        rid = combo_id(method_id, package_id)
        jig = source if source is not None else self.method(method_id).jig
        preview = self.generate(TapeMethod(method_id, jig), self._package(package_id))
        if not preview.ok:
            raise mesh_invalid(preview.mesh)
        used, pgh = preview.assembly.jig, package_geometry_hash(preview.package)
        recipe = TapeRecipe(rid, method_id, preview.package, pgh, used, preview.mesh.fingerprint(), preview.checks,
                            tape_recipe_hash(pgh, preview.assembly.coupon.kind, used))
        try:
            old = self._load(rid, recipe.recipe_hash)
        except MatfitError:
            old = None
        if old is not None and old.mesh_fingerprint == recipe.mesh_fingerprint:
            self.folder.relist(self._files, old, latest=source is None)
            return old
        self.folder.write_recipe(self._files, recipe)
        return recipe

    def case_for_condition(self, condition_id: str, case_id: str, specimen_id: str) -> CaseSpec:
        """방법(조건 1개 = 방법 1개)의 새 케이스(저장 안 함, 미연결). 하중은 데이터를 붙이면 다시 계산된다."""
        m = self.method(condition_id)
        return CaseSpec(case_id, specimen_id, TAPE_STATIC.test_id, TAPE_STATIC.default_jig, "front", None, "fit",
                        TAPE_STATIC.load_defaults, condition_id=m.method_id)

    def _package(self, package_id: str) -> PackageSpec:
        pkg = self._projects.load().package(package_id)
        if pkg is None:
            raise invalid(f"알 수 없는 시편: {package_id}", "package_id")
        return pkg


__all__ = ["TAPE_FOLDER", "TAPE_LINK", "TapeMethod", "TapePreview", "TapeRecipe", "TapeRecipeLink", "TapeRecipeService",
           "changed_reason", "load_tape_recipe", "method_path", "missing_arm_text", "tape_geometry", "tape_recipe_hash", "used_jig"]
