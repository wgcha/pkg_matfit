"""압축 시험 레시피(계약 stage29-compression §5.2·§16.7): 방법 하나가 평판 마찰과 요소 크기를 갖고 대상 시편마다 확정한다.

`tape_recipes`를 본뜬다. 저장 배치와 방법·대상·상태 처리는 `method_store`와 같고 폴더는 `compression_recipes/`다.
케이스 칸은 소형충격·테이프와 같은 `test_recipe_id`·`test_recipe_hash`를 쓴다. 평판 크기·두께는 시편에서 자동으로 정하므로
(G4) 방법에 칸이 없다. 위 평판 질량은 케이스 하중(`mass`)이라 확정에 들어가지 않는다.
확정본(시편 × 방법)은 준정적·충격 압축 두 시험이 함께 쓴다(확정 해시에 시험이 없다). 방식은 케이스의 시험·하중이 정하고
(`RecipeLink.per_case_test`), 시험에 따라 다른 것은 설명서(`x_axis`·`rate`)로 가른다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.compression_case import GPU_NOTE, INITIAL, PRESCRIBED, LoadKind, laws_of, load_issues, load_of
from ap_pkg_matfit.domain.compression_mesh import mesh_assembly
from ap_pkg_matfit.domain.compression_spec import (
    CompressionAssembly, CompressionJig, CompressionSpecimen, assembly_warnings, build_assembly, jig_errors, jig_issues,
    specimen_warnings,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.friction import normalize_friction
from ap_pkg_matfit.domain.geometry import Geometry, PackageSpec, package_test_issue
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, content_hash, to_jsonable
from ap_pkg_matfit.domain.mesh import CheckResult, MeshResult
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_STATIC, TEST_KINDS, TestKind
from ap_pkg_matfit.domain.tests import MetricProfile, TestSetup, load_dt2ms

from ._codec import decode
from .evaluations import BuiltModel, ModelBuilder, mesh_invalid
from .method_store import MethodStore, RecipeFolder, check_recipe_target, invalid
from .ports import ProjectFiles
from .recipe_combos import check_applies_to, check_method_id, combo_id
from .recipe_links import CompileScope, LinkEnv, RecipeLink, material_names

if TYPE_CHECKING:
    from .project_service import ProjectManifest

RECIPES_DIR = "compression_recipes"
COMPRESSION_FOLDER = RecipeFolder(RECIPES_DIR, index_kind="compression_recipe_index", method_kind="compression_method",
                                  recipe_kind="compression_recipe", method_label="압축 시험 레시피")
method_path = COMPRESSION_FOLDER.method_path
MASS_KEY = "mass"                       # 케이스 하중의 위 평판 질량 t(D15)


@dataclass(frozen=True, slots=True)
class CompressionMethod:
    """압축 시험 레시피(방법): 두 평판 ↔ 시편 마찰과 요소 크기. 위치 조건은 없다(케이스의 condition_id = method_id)."""
    method_id: str
    jig: CompressionJig = CompressionJig()
    applies_to: tuple[str, ...] = ()
    note: str = ""
    # 시험 레시피 라이브러리 버전 참조. 확정 해시·확정 상태에 들어가지 않는다
    library_ref: str = field(default="", metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class CompressionRecipe:
    """시편 하나에 확정한 시험 모델. `jig`는 정리한 값(마찰 정규화·정수 → 실수)이다(`cleaned_jig`)."""
    recipe_id: str
    method_id: str
    package: PackageSpec
    package_geometry_hash: str
    jig: CompressionJig
    mesh_fingerprint: str
    mesh_checks: tuple[CheckResult, ...]
    recipe_hash: str


@dataclass(frozen=True, eq=False, slots=True)
class CompressionPreview:
    package: PackageSpec
    assembly: CompressionAssembly
    mesh: MeshResult
    checks: tuple[CheckResult, ...]
    warnings: tuple[Issue, ...]
    ok: bool


# ---------------------------------------------------------------- 확정이 굳히는 값

def cleaned_jig(jig: CompressionJig) -> CompressionJig:
    """정수로 넣은 칸은 실수로, 정지 마찰과 같은 운동 마찰은 비움(None)으로: 같은 값이면 해시도 같게."""
    out: CompressionJig = decode(CompressionJig, to_jsonable(jig))
    fs, fd, dc = normalize_friction(out.friction_static, out.friction_dynamic, out.friction_decay)
    return replace(out, friction_static=fs, friction_dynamic=fd, friction_decay=dc)


def compression_recipe_hash(package_hash: str, jig: CompressionJig) -> str:
    """시편 형상 해시 + 요소 크기 + 마찰(μs, μd, DC)."""
    j = cleaned_jig(jig)
    return content_hash({"compression_recipe": package_hash, "mesh": j.mesh,
                         "friction": (j.friction_static, j.friction_dynamic, j.friction_decay)})


@lru_cache(maxsize=64)
def _mesh_fingerprint(spec: CompressionSpecimen, jig: CompressionJig) -> str:
    """지금 프로그램이 만드는 메쉬의 지문(한 번에 0.1 ~ 0.3 s라 기억해 둔다)."""
    return mesh_assembly(build_assembly(spec, jig)).fingerprint()


def _specimen(recipe: CompressionRecipe) -> CompressionSpecimen:
    spec = recipe.package.compression
    if spec is None:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe.recipe_id}에 압축 시편 정보가 없습니다. "
                                                   "[시험 레시피 확정]을 다시 하세요")
    return spec


def load_compression_recipe(files: ProjectFiles, recipe_id: str, recipe_hash: str) -> CompressionRecipe:
    """확정본 판독과 검사. 없음 → NOT_FOUND, 내용·식별값 불일치 → HASH_MISMATCH."""
    r = COMPRESSION_FOLDER.read_recipe(files, recipe_id, recipe_hash, CompressionRecipe)
    _specimen(r)
    again = compression_recipe_hash(r.package_geometry_hash, r.jig)
    if again != recipe_hash or r.recipe_hash != recipe_hash or r.recipe_id != recipe_id:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe_id}가 확정 당시와 다릅니다. 바깥에서 고쳤다면 "
                                                   "[시험 레시피 확정]을 다시 하세요")
    check_recipe_target(r, recipe_id)
    return r


def changed_reason(recipe: CompressionRecipe, package: PackageSpec | None, jig: CompressionJig) -> str | None:
    """확정본이 지금 시편·지그 값과 맞지 않는 사유(맞으면 None): 시편 → 마찰·요소 크기 → 메쉬."""
    pid = recipe.package.package_id
    if package is None:
        return f"시편 {pid}가 프로젝트에 없습니다"
    now = package_geometry_hash(package)
    if now != recipe.package_geometry_hash:
        return f"시편 {pid}의 모양·치수나 재료 이름이 확정 때와 다릅니다"
    try:
        same = compression_recipe_hash(now, jig) == recipe.recipe_hash
    except (MatfitError, TypeError, ValueError):
        same = False
    if not same:
        return f"시험 레시피 {recipe.method_id}의 평판 마찰·요소 크기 값이 확정 때와 다릅니다"
    if _mesh_fingerprint(_specimen(recipe), recipe.jig) != recipe.mesh_fingerprint:
        return "이 프로그램이 만드는 메쉬가 확정 때와 다릅니다"
    return None


def _unfit_reason(package: PackageSpec) -> str | None:
    """이 시험에 쓸 수 없는 대상이면 이유(짝은 `package_test_issue`만 정한다)."""
    issue = package_test_issue(package, COMPRESSION_STATIC.test_id)
    if issue is not None:
        return issue.message
    return "압축 시편의 모양·치수와 재료가 없습니다" if package.compression is None else None


def compression_geometry(package: PackageSpec, asm: CompressionAssembly, setup: TestSetup) -> Geometry:
    """조립 → `Geometry`(`compression` = 조립 형상, 평판도 여기에만 있다). 보의 굽힘 응력 식이 맞지 않아 `flexure`는 비운다."""
    return Geometry(
        package_id=package.package_id, test_id=setup.test_id, orientation="front", layers=package.layers,
        layer_z=(0.0, float(asm.height_mm)), length_mm=float(package.length_mm), width_mm=float(package.width_mm),
        jigs=(), initial_gap_mm=0.0, flexure=None, jig=setup.jig, compression=asm)


def load_kind(kind: TestKind) -> LoadKind:
    """시험 설명서 → 하중 계획 종류: 가로축이 시간이면 처음 속도(충격), 아니면 처방 속도(준정적). 플러그인 `setup`의
    `LoadSpec.kind`와 같다(어댑터의 컴파일 검사에는 setup이 없어 설명서를 읽는다)."""
    return INITIAL if kind.x_axis == "time" else PRESCRIBED


def case_load(case: CaseSpec, kind: LoadKind = PRESCRIBED):  # noqa: ANN201 - CompressionLoad
    """케이스 하중 → 하중 계획(속도·종료 시간·위 평판 질량·Time step, 방식). 값이 틀리면 INVALID_INPUT."""
    load = dict(case.load)
    mass = load.get(MASS_KEY)
    return load_of(float(load["velocity"]), float(load["end_time"]), None if mass is None else float(mass),
                   load_dt2ms(load), kind)


# ---------------------------------------------------------------- 연결 어댑터

class CompressionRecipeLink(RecipeLink):
    """압축 시험 레시피 연결(TestKind.recipe_link == "compression"). 모델은 확정본의 시편과 지그로 만든다."""

    kind = "compression"
    label = "압축 시험 레시피"
    case_label = "압축 케이스"
    noun = "시편"
    id_field = "test_recipe_id"
    hash_field = "test_recipe_hash"
    builds_model = True
    plan_field = "compression_recipes"
    recompute_end_time = True           # 종료 시간 = 데이터 끝 변위 / 속도(충격: 1.5 × 데이터 길이)
    auto_velocity = False
    by_materials = True
    per_case_test = True                # 케이스마다 준정적·충격 압축 중 고른다(확정본은 같다)
    new_case_id = "condition_target"    # [하중 추가]: 고른 행과 조건·시편이 다르면 ID를 조건·시편에서 짓는다

    def latest_hash(self, files: ProjectFiles, recipe_id: str) -> str | None:
        return COMPRESSION_FOLDER.latest_hash(files, recipe_id)

    def load(self, files: ProjectFiles, recipe_id: str, recipe_hash: str) -> CompressionRecipe:
        return load_compression_recipe(files, recipe_id, recipe_hash)

    def package_of(self, snapshot: Any) -> str | None:
        return snapshot.package.package_id if snapshot is not None else None

    @staticmethod
    def _changed(env: LinkEnv, recipe: CompressionRecipe) -> str | None:
        """`changed_reason`을 지금 프로젝트의 시편과 저장된 방법으로. 방법을 읽을 수 없으면 지그 값은 견주지 않는다."""
        try:
            jig = COMPRESSION_FOLDER.read_method(env.files, recipe.method_id, CompressionMethod).jig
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

    def check_compile(self, scope: CompileScope, case: CaseSpec, path: str) -> CompressionRecipe | None:
        """확정본이 있고 지금 시편·지그·메쉬와 맞는가(오류 경로 `cases.<id>.test_recipe`), 시편·조립 경고, 기준값·하중의
        하중 계획 검사(`load_issues`, 경로 `cases.<id>.load` — 오류는 막고 경고는 4번 경고로). GPU는 막지 않고 알린다."""
        pair = self.linked(case)
        if pair is None:
            return None                     # 시험 정의 validate가 알린다
        rpath = f"cases.{case.case_id}.test_recipe"
        if scope.profile.solver_mode == "gpu":
            scope.warn("execution_profile.solver_mode", f"케이스 {case.case_id}: {GPU_NOTE}")
        try:
            r = self.load(scope.env.files, *pair)
            why = self._changed(scope.env, r)
            asm = build_assembly(_specimen(r), r.jig) if why is None else None
        except MatfitError as e:
            scope.bad(rpath, f"케이스 {case.case_id}: 확정한 시험 레시피를 쓸 수 없습니다: {e.message}", e.code)
            return None
        if why is not None or asm is None:
            scope.bad(rpath, f"케이스 {case.case_id}: {why} — 압축 탭에서 [시험 레시피 확정]을 다시 하세요")
            return r
        for i in (*specimen_warnings(_specimen(r), "package.compression"), *assembly_warnings(asm)):
            if i.severity == "warning":
                scope.warn(f"{rpath}.{i.path}", f"케이스 {case.case_id}: {i.message}")
        self._check_load(scope, case, r, asm)
        return r

    @staticmethod
    def _check_load(scope: CompileScope, case: CaseSpec, recipe: CompressionRecipe, asm: CompressionAssembly) -> None:
        """기준값으로 만든 재료와 케이스 하중으로 하중 계획 검사를 한 번 한다(재료 속도 구분·하중 방식은 케이스 시험의 설명서).
        빠진 재료 값·하중(충격의 질량 포함)과 계획에 함께 쓸 수 없는 시편은 다른 검사가 알리므로 넘어간다."""
        if scope.package is None or material_names(scope.package) != material_names(recipe.package):
            return
        kind = TEST_KINDS.require(case.test_id)
        fields = scope.material_fields(kind.rate)
        load, plan = dict(case.load), load_kind(kind)
        if fields is None or not all(load.get(k, 0.0) > 0 for k in ("velocity", "end_time")):
            return
        if plan == INITIAL and MASS_KEY not in load:
            return                              # 시험 정의 validate가 "질량이 필요합니다"를 알린다
        path = f"cases.{case.case_id}.load"
        try:
            found = load_issues(asm, laws_of(asm, fields), case_load(case, plan))
        except MatfitError as e:
            scope.bad(path, f"케이스 {case.case_id}: {e.message}", e.code)
            return
        for i in found:
            tell = scope.warn if i.severity == "warning" else scope.bad
            tell(f"cases.{case.case_id}.{i.path}", f"케이스 {case.case_id}: {i.message}")

    def build_model(self, builder: ModelBuilder, case: CaseSpec, setup: TestSetup,
                    profile: MetricProfile) -> BuiltModel:
        """확정본의 시편과 지그로 형상·메쉬를 만든다. 계획의 시편(`builder.package`)은 재료 번호와 카드만 정하므로 쓰지
        않는다. 메쉬가 확정 때와 다르면 HASH_MISMATCH."""
        recipe: CompressionRecipe = builder.snapshot_for(case)      # type: ignore[assignment]
        # 모델은 확정본만 따른다(하중·질량과 무관) → 같은 확정본의 케이스는 같은 model_id
        key = content_hash({"compression_recipe": recipe.recipe_hash, "test_id": setup.test_id, "jig": setup.jig,
                            "package": recipe.package})

        def make() -> tuple[Geometry, MeshResult, str]:
            asm = build_assembly(_specimen(recipe), recipe.jig)
            mesh = mesh_assembly(asm)
            if not mesh.ok:
                raise mesh_invalid(mesh)
            if mesh.fingerprint() != recipe.mesh_fingerprint:
                raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe.recipe_id}의 메쉬가 확정 때와 다릅니다. "
                                                           "[시험 레시피 확정]을 다시 하세요")
            return (compression_geometry(recipe.package, asm, setup), mesh,
                    content_hash({"key": key, "mesh": recipe.mesh_fingerprint}))

        geo, mesh, fp = builder.cached(key, make)
        return BuiltModel("m-" + fp[:12], case, setup, geo, mesh, profile, fp)

    def initial_gap(self, files: ProjectFiles, case: CaseSpec) -> float | None:
        """위 평판이 시편에 닿은 채 시작한다(간극 0). 충격 압축의 종료 시간 식(1.5 × 데이터 길이 + 간극 / 속도)이 쓴다."""
        return 0.0

    def auto_load(self, files: ProjectFiles, project: "ProjectManifest", case: CaseSpec,
                  end_mm: float) -> Mapping[str, float] | None:
        """데이터의 끝 변위까지 지금 속도로 누르는 종료 시간(= 끝 변위 / 속도). 속도는 그대로 둔다. 가로축이 시간인 시험(충격
        압축)은 None: 공용 식(설명서 `end_time` = 1.5 × 데이터 길이, 간극은 `initial_gap`)이 데이터 처음·끝 시각으로 정한다."""
        described = TEST_KINDS.get(case.test_id)
        if described is not None and described.x_axis == "time":
            return None
        if not end_mm > 0:
            raise invalid(f"케이스 {case.case_id}: 데이터의 끝 변위는 0보다 커야 합니다(지금 {end_mm:g} mm)", "dataset")
        v = dict(case.load).get("velocity")
        if v is None or not float(v) > 0:
            raise invalid(f"케이스 {case.case_id}: 속도가 없어 종료 시간을 계산할 수 없습니다", "load.velocity")
        return {"end_time": COMPRESSION_STATIC.end_time(0.0, float(end_mm), float(v), 0.0)}

    def for_package(self, service: object, case: CaseSpec, package_id: str) -> tuple[CaseSpec, CompressionRecipe]:
        """S9: 케이스의 확정본과 같은 지그로 그 시편을 확정해 연결한다(이미 그 시편이고 형상이 그대로면 그대로)."""
        svc: CompressionRecipeService = service                     # type: ignore[assignment]
        r = svc.confirmed(case.test_recipe_id, case.test_recipe_hash)           # type: ignore[arg-type]
        if r.package.package_id != package_id or svc.package_changed(r):
            r = svc.confirm_combo(r.method_id, package_id, source=r.jig)
        return self.with_link(case, r.recipe_id, r.recipe_hash), r


COMPRESSION_LINK = CompressionRecipeLink()


# ---------------------------------------------------------------- 서비스

class CompressionRecipeService(MethodStore[CompressionMethod, CompressionRecipe]):
    """압축 시험 레시피의 저장·미리보기·확정(`MethodStore`에 압축의 검사와 확정을 더한 것)."""

    kind = "compression"
    link = COMPRESSION_LINK
    folder = COMPRESSION_FOLDER
    method_type = CompressionMethod

    def new_method(self, method_id: str, applies_to: Sequence[str] = ()) -> CompressionMethod:
        """처음 값의 새 방법(쓰기 없음, 저장은 save_method). 이미 있는 ID는 INVALID_INPUT."""
        check_method_id(method_id)
        self._check_free_id(method_id)
        return CompressionMethod(method_id, applies_to=check_applies_to(self.link, self._projects.load(), method_id, (),
                                                                        applies_to))

    def _load(self, recipe_id: str, recipe_hash: str, *, check_files: bool = True) -> CompressionRecipe:
        return load_compression_recipe(self._files, recipe_id, recipe_hash)    # 확정본은 recipe.json 하나뿐이다

    def _cleaned(self, method: CompressionMethod) -> CompressionMethod:
        # 값이 틀렸으면 넣은 그대로 둔다: 바로 뒤의 `_method_errors`가 어느 칸인지 알린다
        return method if self._method_errors(method) else replace(method, jig=cleaned_jig(method.jig))

    def _method_errors(self, method: CompressionMethod) -> Sequence[Issue]:
        return jig_errors(method.jig)

    def _matcher(self, method: CompressionMethod, package: PackageSpec) -> Callable[[CompressionRecipe], str | None]:
        return lambda recipe: changed_reason(recipe, package, method.jig)

    def method_issues(self, method_id: str) -> tuple[Issue, ...]:
        """방법 검사(쓰기 없음): 마찰·요소 크기 값, 그다음 대상 시편마다 치수와 요소 크기의 관계."""
        m = self.method(method_id)
        return (*jig_issues(m.jig), *self._target_issues(m))

    def package_issues(self, method: CompressionMethod, package: PackageSpec) -> tuple[Issue, ...]:
        """시편 치수와 지그의 관계(요소 수 한도 오류, 시편·조립 경고). 시편과 무관한 지그 값은 방법 검사가 한 번 알린다."""
        p = package.package_id
        unfit = _unfit_reason(package)
        if unfit is not None or package.compression is None:
            return (Issue(ErrorCode.INVALID_INPUT, f"applies_to.{p}", f"{p}: {unfit}"),)
        own = set(jig_issues(method.jig))
        if any(i.severity == "error" for i in own):
            return ()
        spec = package.compression
        try:
            found: Sequence[Issue] = (*specimen_warnings(spec, "package.compression"),
                                      *assembly_warnings(build_assembly(spec, cleaned_jig(method.jig))))
        except MatfitError as e:
            found = e.issues
        return tuple(replace(i, path=f"applies_to.{p}.{i.path}", message=f"시편 {p}: {i.message}")
                     for i in found if i not in own)

    def generate(self, method: CompressionMethod, package: PackageSpec) -> CompressionPreview:
        """저장하지 않은 방법 × 시편의 형상·메쉬·검사(쓰기 없음). 값이 틀렸거나 이 시험에 쓸 수 없는 대상이면 INVALID_INPUT,
        메쉬 검사 실패는 `ok=False`."""
        unfit = _unfit_reason(package)
        if unfit is not None or package.compression is None:
            raise invalid(f"{package.package_id}: {unfit}", "package_id")
        build_assembly(package.compression, method.jig)             # 넣은 값 그대로 검사한 뒤 정리한 값으로 만든다
        asm = build_assembly(package.compression, cleaned_jig(method.jig))
        mesh = mesh_assembly(asm)
        warnings = tuple(i for i in (*specimen_warnings(package.compression, "package.compression"),
                                     *assembly_warnings(asm)) if i.severity == "warning")
        return CompressionPreview(package, asm, mesh, mesh.checks, warnings, bool(mesh.ok))

    def generate_combo(self, method_id: str, package_id: str) -> CompressionPreview:
        """저장한 방법의 미리보기(쓰기 없음). 확정과 같은 값으로 만든다."""
        combo_id(method_id, package_id)
        return self.generate(self.method(method_id), self._package(package_id))

    def confirm_combo(self, method_id: str, package_id: str, source: CompressionJig | None = None) -> CompressionRecipe:
        """시편 하나 확정: 메쉬까지 만들어 검사하고 확정본을 쓴다. 지그 = `source`(S9) 또는 저장한 방법. 값 오류 →
        INVALID_INPUT, 메쉬 검사 실패 → MESH_INVALID. 같은 값의 확정본이 있으면 새로 쓰지 않고 그것을 돌려주며 확정 목록만
        맞춘다(`RecipeFolder.relist`). 그 파일이 손상됐거나 메쉬가 그때와 다르면(프로그램이 바뀜) 새로 쓴다."""
        rid = combo_id(method_id, package_id)
        jig = source if source is not None else self.method(method_id).jig
        preview = self.generate(CompressionMethod(method_id, jig), self._package(package_id))
        if not preview.ok:
            raise mesh_invalid(preview.mesh)
        used, pgh = preview.assembly.jig, package_geometry_hash(preview.package)
        recipe = CompressionRecipe(rid, method_id, preview.package, pgh, used, preview.mesh.fingerprint(), preview.checks,
                                   compression_recipe_hash(pgh, used))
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
        """방법(조건 1개 = 방법 1개)의 새 케이스(저장 안 함, 미연결). 종료 시간은 데이터를 붙이면 다시 계산된다."""
        m = self.method(condition_id)
        return CaseSpec(case_id, specimen_id, COMPRESSION_STATIC.test_id, COMPRESSION_STATIC.default_jig, "front", None,
                        "fit", COMPRESSION_STATIC.load_defaults, condition_id=m.method_id)

    def _package(self, package_id: str) -> PackageSpec:
        pkg = self._projects.load().package(package_id)
        if pkg is None:
            raise invalid(f"알 수 없는 시편: {package_id}", "package_id")
        return pkg


__all__ = ["COMPRESSION_FOLDER", "COMPRESSION_LINK", "CompressionMethod", "CompressionPreview", "CompressionRecipe",
           "CompressionRecipeLink", "CompressionRecipeService", "case_load", "changed_reason", "cleaned_jig",
           "compression_geometry", "compression_recipe_hash", "load_compression_recipe", "load_kind", "method_path"]
