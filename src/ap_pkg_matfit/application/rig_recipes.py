"""CHIT 시험 레시피(방법)·PKG 조합: 형상/메쉬 미리보기·조합 확정(불변 스냅샷)·로드 (단계 8 Q5·단계 18, 계약
stage8-chit.md §Q5·stage18-recipe-combos.md).

저장 배치(프로젝트 루트 기준, 계약 stage18d3 §1.2):
- `test_recipes/index.json` — `{"recipes": [조합 ID…], "methods": [방법 ID…]}`(정렬)
- `test_recipes/<m>/method.json` — 시험 레시피(방법) `RigMethod`
- `test_recipes/<m>--<p>/confirmed.json` — `{"confirmed": [{"recipe_hash", "recipe_sha256"}…]}`(확정 순서, 끝 = 최신)
- `test_recipes/<m>--<p>/<hash[:12]>/` — `rig_fixed.k`, `rig_fixed.json`, `model.k`, `mesh_summary.json`,
  `recipe.json`(마지막에 쓴다 = 커밋 표지, method_id 있음). 쓰기 1회, 같은 해시 재확정은 쓰지 않는다.
`RigRecipeDraft`(package_id 포함)는 조합 초안(방법 × PKG)으로만 쓴다. method_id 없는 확정본(v1)은 읽지 않는다
(INVALID_STATE, v1 확정본은 변환 복사본의 변환 기록 폴더에만).
"""
from __future__ import annotations

import copy
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.chit_geometry import (
    FRICTION_PATH, NEW_DRAFT_MESH, build_assembly, chit_geometry, chit_warnings, default_spec, friction_issues_of,
    normalized_friction, rig_board_candidate, validate_chit,
)
from ap_pkg_matfit.domain.chit_mesh import mesh_chit
from ap_pkg_matfit.domain.chit_spec import (
    ChitAssembly, IdPlan, LoadType, RigMethod, RigRecipe, RigRecipeDraft, Side, package_geometry_hash, recipe_hash,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, is_imported
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.mesh import CheckResult, MeshResult
from ap_pkg_matfit.domain.rig import RigConfig, RigPart, RigScene, rig_config_issues
from ap_pkg_matfit.domain.rig_surface import boundary_scene
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.tests import MetricProfile, TestSetup
from ap_pkg_matfit.domain.labels import internal_error

from .evaluations import BuiltModel, ModelBuilder, _mid_card_context, mesh_invalid
from .ports import CardContext, ProjectFiles, RigKeywordIO, _cached_mesh_fingerprint
from .legacy_record import MigrationCache, reconfirm_reason
from .method_store import MethodStore, RecipeFolder, check_recipe_id, check_recipe_target, invalid
from .recipe_combos import (
    check_applies_to, check_method_id, combo_id, condition_key, method_changed_reason, pkg_changed_reason,
)
from .recipe_links import CompileScope, LinkEnv, RecipeLink, side_name
from .rig_service import RigRecord, RigService, rig_json_path

if TYPE_CHECKING:   # project_service가 이 모듈을 실행 시 쓰지 않게(연결은 recipe_links 경유)
    from .project_service import ProjectService

RECIPES_DIR = "test_recipes"
RIG_FOLDER = RecipeFolder(RECIPES_DIR, index_kind="rig_recipe_index", method_kind="rig_method", recipe_kind="rig_recipe",
                          method_label="CHIT 시험 레시피(방법)")
MODEL_SOLVER_REF = "lsdyna@1"           # 확정 model.k의 MID 기준 컨텍스트(재료 키 정렬 → MID)
LSDYNA_SOLVER_REF = "lsdyna@1"          # 시험기 메쉬가 없으면 이 솔버로는 실행할 수 없다

# 저장 배치의 짧은 이름(다른 모듈·시험이 쓴다)
snapshot_dir = RIG_FOLDER.snapshot_dir
method_path = RIG_FOLDER.method_path
confirmed_index_path = RIG_FOLDER.confirmed_index_path
confirmed_hashes = RIG_FOLDER.confirmed_hashes
latest_hash = RIG_FOLDER.latest_hash


@dataclass(frozen=True, eq=False, slots=True)
class ChitPreview:
    draft: RigRecipeDraft
    assembly: ChitAssembly
    mesh: MeshResult
    ids: IdPlan
    checks: tuple[CheckResult, ...]
    rig_scene: RigScene
    ok: bool
    rig_parts: tuple[RigPart, ...] = ()      # 검사에 쓴 fixed 시험기 파트(실패 진단용)
    warnings: tuple[Issue, ...] = ()         # 검사 실패가 아닌 형상 경고(`chit_warnings`: 블록 모서리 먼저 닿음)


# ---------------------------------------------------------------- 모듈 함수 (컴파일러·프로젝트 서비스 공용)

def load_recipe(files: ProjectFiles, recipe_id: str, recipe_hash_: str, *, check_files: bool = True) -> RigRecipe:
    """조합 확정본 판독 + §1.3-5 검사. 없음 → NOT_FOUND, method_id 없음(v1 확정본) → INVALID_STATE, 재해시·파일 sha·
    조합 ID 불일치 → HASH_MISMATCH.
    check_files=False면 recipe.json(확정 목록 sha·재해시)만 보고 rig_fixed.k·model.k sha는 건너뛴다(조합 상태 표시용)."""
    r = RIG_FOLDER.read_recipe(files, recipe_id, recipe_hash_, RigRecipe)
    again = recipe_hash(r.rig, r.rig_fixed_sha256, r.package_geometry_hash, r.chit, r.ids)
    if again != recipe_hash_ or r.recipe_hash != recipe_hash_ or r.recipe_id != recipe_id:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {recipe_id}가 확정 당시와 다릅니다. 바깥에서 고쳤다면 [시험 레시피 확정]을 다시 하세요")
    check_recipe_target(r, recipe_id)
    if not check_files:
        return r
    base = snapshot_dir(recipe_id, recipe_hash_)
    files.read_bytes(f"{base}/rig_fixed.k", r.rig_fixed_sha256)       # 불일치 → HASH_MISMATCH
    if r.model_sha256:
        files.read_bytes(f"{base}/model.k", r.model_sha256)
    return r


def rig_config_change(cur: "RigConfig | None", old: "RigConfig") -> str | None:
    """지금 시험기 설정(하중 채널·충격 축·장착 파트·파트 역할)이 확정 스냅샷(`old`)과 다르면 사유, 같거나
    비교할 수 없으면 None. rig 원본(.k)이 바뀐 경우는 컴파일러가 따로 경고하므로 여기서는 보지 않는다."""
    if cur is None or cur.rig_sha256 != old.rig_sha256:
        return None
    diffs = []
    if cur.interface.force != old.interface.force:
        diffs.append("하중 채널")
    if cur.interface.impact_axis != old.interface.impact_axis:
        diffs.append("충격 축")
    if cur.interface.mount_pid != old.interface.mount_pid or \
            tuple(cur.interface.mount_center) != tuple(old.interface.mount_center):
        diffs.append("장착 파트")
    if tuple(cur.roles) != tuple(old.roles):
        diffs.append("파트 역할")
    return f"시험기 설정({'·'.join(diffs)})이 확정 때와 다르다" if diffs else None


def rig_refresh_reason(cur: "RigConfig", stored: "RigConfig") -> str:
    """방법의 시험기 설정 사본(`stored`)을 지금 설정(`cur`)으로 갱신한 사유: `rig_config_change`, 그것이 보지 않는
    차이(rig 원본 sha만 바뀜 등)면 기본 글. 방법 검사 경고와 재확정 실패 오류가 같은 글을 쓴다."""
    return rig_config_change(cur, stored) or f"시험기 {cur.rig_id} 설정이 시험 레시피 저장 때와 다르다"


def card_context_for(base: CardContext, recipe: RigRecipe | None) -> CardContext:
    """None → base. chit → 층 재료 MID = recipe.ids.mid + j(재료 키 정렬), mid_range = (mid, mid+99)."""
    if recipe is None:
        return base
    mid = int(recipe.ids.mid)
    keys = sorted(k for k, _ in base.mid_map)
    return replace(base, mid_map=tuple((k, mid + j) for j, k in enumerate(keys)), mid_range=(mid, mid + 99))


def base_card_context(solver_ref: str, package: PackageSpec) -> CardContext:
    return _mid_card_context(solver_ref, package)


# ---------------------------------------------------------------- 연결 어댑터

class RigRecipeLink(RecipeLink):
    """시험기(CHIT) 시험 레시피 연결(TestKind.recipe_link == "rig"). 케이스 칸 `test_recipe_id`·`test_recipe_hash`.
    모델(시험기 fixed 파트 + 팁 + 패키지)을 확정 스냅샷에서 만든다: 플랜 `rig_recipes`에 싣고 평가·발행·S9가 쓴다."""

    kind = "rig"
    label = "시험 레시피"
    case_label = "impact.chit@1 케이스"
    id_field = "test_recipe_id"
    hash_field = "test_recipe_hash"
    builds_model = True
    plan_field = "rig_recipes"
    recompute_end_time = True           # 팁 초기 간극이 레시피마다 다르다

    def link_case(self, case: CaseSpec, snapshot: Any | None) -> CaseSpec:
        """연결하면 케이스 방향(orientation)을 레시피 side로 맞춘다(방향이 다르면 컴파일에서 막히므로)."""
        out = super().link_case(case, snapshot)
        return replace(out, orientation=snapshot.chit.side) if snapshot is not None else out

    def latest_hash(self, files: ProjectFiles, recipe_id: str) -> str | None:
        return RIG_FOLDER.latest_hash(files, recipe_id)

    def load(self, files: ProjectFiles, recipe_id: str, recipe_hash: str) -> RigRecipe:
        return load_recipe(files, recipe_id, recipe_hash)

    def package_of(self, snapshot: Any) -> str | None:
        return snapshot.package.package_id if snapshot is not None else None

    @staticmethod
    def rig_config(env: LinkEnv, rig_id: str) -> RigConfig | None:
        """지금 시험기 설정(확정 서비스 `current_rig_config`). 서비스가 없으면 None(비교 생략)."""
        fn = getattr(env.service(RigRecipeLink.kind), "current_rig_config", None)
        return fn(rig_id) if fn is not None else None

    def stale(self, env: LinkEnv, recipe_id: str | None = None) -> dict[str, str]:
        """PKG 형상이나 시험기 설정(하중 채널·충격 축·장착 파트·역할)이 확정 때와 달라진 레시피에 연결된 케이스 → 사유
        (recipe_id를 주면 그 레시피만)."""
        m = env.project
        out: dict[str, str] = {}
        for c in m.cases:
            pair = self.linked(c)
            if not self.handles(c) or pair is None:
                continue
            if recipe_id is not None and pair[0] != recipe_id:
                continue
            try:
                r = load_recipe(env.files, *pair)
            except MatfitError:
                continue                    # 없음·변조는 컴파일 검사가 따로 알린다
            pkg = m.package(r.package.package_id)
            if pkg is not None and package_geometry_hash(pkg) != r.package_geometry_hash:
                out[c.case_id] = f"패키지 {pkg.package_id} 형상이 확정 때와 다르다"
                continue
            why = rig_config_change(self.rig_config(env, r.rig.rig_id), r.rig)
            if why is not None:
                out[c.case_id] = why
        return out

    def check_compile(self, scope: CompileScope, case: CaseSpec, path: str) -> RigRecipe | None:
        """확정 시험 레시피 검사(계약 stage8 §Q5-3). 오류 경로 `cases.<id>.test_recipe`."""
        c, package, profile, bad, warn = case, scope.package, scope.profile, scope.bad, scope.warn
        files = scope.env.files
        rpath = f"cases.{c.case_id}.test_recipe"
        pair = self.linked(c)
        if pair is None:
            return None             # 누락·형식은 시험 정의 validate가 보고한다
        try:
            r = load_recipe(files, *pair)
        except MatfitError as e:
            code = ErrorCode.NOT_FOUND if e.code == ErrorCode.NOT_FOUND else e.code
            bad(rpath, f"케이스 {c.case_id}: 확정 시험 레시피를 쓸 수 없다: {e.message}", code)
            return None
        if package is not None and package_geometry_hash(package) != r.package_geometry_hash:
            if r.package.package_id != package.package_id:
                pass        # 다른 PKG를 가리킨다(이슈 76): 조합 검사(check_combo_compile)가 한 번만 알린다(단계 18)
            else:
                bad(rpath, f"케이스 {c.case_id}: 패키지 {package.package_id} 형상이 시험 레시피 {r.recipe_id} "
                           f"확정 때와 다르다(시험 레시피를 다시 확정하세요)")
        why = rig_config_change(self.rig_config(scope.env, r.rig.rig_id), r.rig)   # 서비스 없으면 None
        if why is not None:
            bad(rpath, f"케이스 {c.case_id}: {why} — 시험 레시피 {r.recipe_id} 다시 확정 필요")
        if c.orientation != r.chit.side:
            bad(rpath, f"케이스 {c.case_id}: 방향(orientation) {side_name(c.orientation)} ≠ 시험 레시피 "
                       f"{r.recipe_id} 방향(side) {side_name(r.chit.side)}")
        for i in chit_warnings(r.chit, r.package):      # 블록 PKG 전면: 팁이 블록 모서리에 먼저 닿음(단계 16 PR B)
            warn(f"{rpath}.{i.path}", f"케이스 {c.case_id}: {i.message}")
        rel = rig_json_path(r.rig.rig_id)
        cur = None
        if files.exists(rel):
            data = files.read_json(rel)
            cur = data.get("model", {}).get("sha256") if isinstance(data, dict) else None
        # 전역 라이브러리 참조 rig는 프로젝트 rig.json이 없다(라이브러리 항목은 덮어쓰지 않으므로 비교 생략)
        if files.exists(rel) and cur != r.rig.rig_sha256:
            warn("chit.rig_changed", f"케이스 {c.case_id}: 시험 레시피 {r.recipe_id}의 시험기 원본이 현재 "
                                     f"{r.rig.rig_id} rig.json과 다르다(확정 당시 사본으로 진행)")
        if not r.rig_has_mesh:
            if profile.solver_ref == LSDYNA_SOLVER_REF:
                bad(rpath, f"케이스 {c.case_id}: 시험기 메쉬 없음 — LS-DYNA 실행 불가(시험기 {r.rig.rig_id})")
            else:
                warn("chit.rig_mesh_missing", f"케이스 {c.case_id}: 시험기 메쉬 없음 — {profile.solver_ref}로만 "
                                              f"진행(LS-DYNA 실행 불가)")
        return r

    def build_model(self, builder: ModelBuilder, case: CaseSpec, setup: TestSetup,
                    profile: MetricProfile) -> BuiltModel:
        """확정 레시피(플랜 스냅샷)로 형상·메쉬를 만든다. 메쉬 지문이 확정 값과 다르면 HASH_MISMATCH."""
        recipe = builder.snapshot_for(case)
        assert recipe is not None
        package = builder.package
        if package_geometry_hash(package) != recipe.package_geometry_hash:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"케이스 {case.case_id}: 패키지 형상이 시험 레시피 확정 때와 다르다(다시 확정하세요)")
        if case.orientation != recipe.chit.side:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"케이스 {case.case_id}: 방향(orientation) {side_name(case.orientation)} ≠ 시험 "
                              f"레시피 방향(side) {side_name(recipe.chit.side)}")
        # 모델은 레시피만 의존(v0·질량·종료 시간 무관) → 같은 레시피 케이스는 같은 model_id
        key = content_hash({"chit_recipe": recipe.recipe_hash, "test_id": setup.test_id, "jig": setup.jig,
                            "package": package})

        def make() -> tuple:
            eff = replace(recipe, package=package)    # 층 재료 모드는 현재 패키지 값
            geo = chit_geometry(eff, setup)
            assert geo.chit is not None
            imported_mesh = None
            if is_imported(package):
                if builder.package_mesh is None:
                    raise MatfitError(ErrorCode.INVALID_INPUT, internal_error("가져온 패키지 메쉬 로더가 연결되지 않음"))
                imported_mesh = builder.package_mesh(package)
            mesh, _ = mesh_chit(geo.chit, recipe.chit.mesh, recipe.ids, recipe.rig_id_use, recipe.rig_parts,
                                package=package, chit=recipe.chit, imported_mesh=imported_mesh)
            if not mesh.ok:
                raise mesh_invalid(mesh)
            if _cached_mesh_fingerprint(mesh) != recipe.mesh_fingerprint:
                raise MatfitError(ErrorCode.HASH_MISMATCH,
                                  f"시험 레시피 {recipe.recipe_id} 메쉬가 확정 당시와 다릅니다. 바깥에서 고쳤다면 [시험 레시피 확정]을 다시 하세요")
            return geo, mesh, content_hash({"key": key, "mesh": recipe.mesh_fingerprint})

        geo, mesh, fp = builder.cached(key, make)
        return BuiltModel("m-" + fp[:12], case, setup, geo, mesh, profile, fp)

    def card_context(self, base: CardContext, snapshot: Any | None) -> CardContext:
        return card_context_for(base, snapshot)

    def preview_scene(self, snapshot: Any) -> RigScene | None:
        """확정 레시피의 시험기 fixed 파트 외곽(모델 미리보기)."""
        return boundary_scene(None, [p.pid for p in snapshot.rig_parts], parts=snapshot.rig_parts)

    def initial_gap(self, files: ProjectFiles, case: CaseSpec) -> float | None:
        """시험 레시피 팁 초기 간극. 연결이 없으면 INVALID_INPUT."""
        pair = self.linked(case)
        if pair is None:
            raise invalid(f"케이스 {case.case_id}에 시험 레시피가 반영되지 않았다", "test_recipe")
        return float(load_recipe(files, *pair).chit.tip.initial_gap_mm)

    def for_package(self, service: object, case: CaseSpec, package_id: str) -> tuple[CaseSpec, RigRecipe]:
        """S9: 연결 조합 확정본(r0)과 같은 rig·CHIT 사양과 방법의 요청 ID 기저(방법이 없으면 IdPlan() = 자동)로 그 PKG
        조합을 확정해 연결한다(`confirm_combo(m, pkg, source=…)`, 단계 18). r0가 이미 그 PKG(형상 그대로)면 그대로."""
        svc: RigRecipeService = service  # type: ignore[assignment]
        r0 = svc.confirmed(case.test_recipe_id, case.test_recipe_hash)  # type: ignore[arg-type]
        if r0.package.package_id == package_id and not svc.package_changed(r0):
            r = r0
        else:
            m = svc._method_or_none(r0.method_id)  # noqa: SLF001 - 같은 모듈
            src = RigMethod(r0.method_id, r0.rig, r0.chit, m.ids if m is not None else IdPlan())
            r = svc.confirm_combo(r0.method_id, package_id, source=src)
        return self.with_link(case, r.recipe_id, r.recipe_hash), r


RIG_LINK = RigRecipeLink()


# ---------------------------------------------------------------- 서비스

class RigRecipeService(MethodStore[RigMethod, RigRecipe]):
    kind = "rig"
    link = RIG_LINK
    folder = RIG_FOLDER
    method_type = RigMethod

    def __init__(self, files: ProjectFiles, rigs: RigService, io: RigKeywordIO, projects: "ProjectService") -> None:
        super().__init__(files, projects)
        self._rigs = rigs
        self._io = io
        self._migration = MigrationCache(files)     # v1 변환 기록(단계 18 D3, 한 번 읽기)

    def with_rigs(self, rigs: RigService) -> "RigRecipeService":
        """같은 프로젝트를 다른 시험기 목록으로 보는 서비스(쓰기 없는 계획용: `ProjectRigs.trial()`). 방법 초안·검사·조합
        상태가 그 목록의 시험기 설정을 읽는다."""
        out = copy.copy(self)
        out._rigs = rigs
        return out

    # -------------------------------------------------------------- 미리보기·확정

    def generate(self, draft: RigRecipeDraft) -> ChitPreview:
        """형상·메쉬·검사 미리보기(쓰기 없음). 사양·역할 오류 → INVALID_INPUT."""
        rec, pkg = self._check(draft)
        fixed = _fixed_parts(rec, draft)
        asm = build_assembly(draft.rig, fixed, draft.chit, pkg)
        if is_imported(pkg):          # 단계 9: 가져온 패키지 원본 메쉬
            from .package_import import load_package_mesh
            mesh, ids = mesh_chit(asm, draft.chit.mesh, draft.ids, rec.model.id_use, fixed, package=pkg,
                                  chit=draft.chit, imported_mesh=load_package_mesh(self._files, pkg))
        else:
            mesh, ids = mesh_chit(asm, draft.chit.mesh, draft.ids, rec.model.id_use, fixed, package=pkg)
        scene = self._rigs.scene(rec.model.rig_id)
        return ChitPreview(draft, asm, mesh, ids, mesh.checks, scene, bool(mesh.ok), tuple(fixed),
                           chit_warnings(draft.chit, pkg))

    def _confirm(self, draft: RigRecipeDraft, method_id: str, *, latest: bool = True) -> RigRecipe:
        """조합 초안 → 불변 스냅샷 `test_recipes/<draft.recipe_id>/<h12>/`. method_id = 조합의 방법 ID(비면
        INVALID_STATE — 방법 없는 확정본은 만들지 않는다, 계약 stage18d3 §5.1). 같은 해시 폴더가 있으면 새로 쓰지 않고
        그것을 반환하며 확정 목록만 맞춘다(`RecipeFolder.relist`, `latest` = 최신으로 옮길지). 동적 μd = 정적 μs는
        비움(None)으로 확정한다(저장 경로와 같은 정규화, 단계 18 D2)."""
        if not method_id:
            msg = f"시험 레시피(방법) 없이 확정할 수 없다: {draft.recipe_id} — 시험 레시피(방법)와 PKG를 정해 확정한다(confirm_combo)"
            raise MatfitError(ErrorCode.INVALID_STATE, msg, issues=(Issue(ErrorCode.INVALID_STATE, "method_id", msg),))
        draft = replace(draft, chit=normalized_friction(draft.chit))
        recipe_id = draft.recipe_id
        rec, pkg = self._check(draft)
        data, inc = self._rigs.source(rec.model.rig_id)
        fixed_bytes, report = self._io.write_fixed(data, inc, draft.rig)
        preview = self.generate(draft)
        if not preview.ok:
            bad = tuple(Issue(ErrorCode.MESH_INVALID, c.name, f"{c.detail} (한도 {c.limit})")
                        for c in preview.checks if not c.passed)
            raise MatfitError(ErrorCode.MESH_INVALID,
                              f"메쉬 검사 실패: {', '.join(i.path for i in bad) or '-'}", issues=bad)
        fixed_sha = sha256_bytes(fixed_bytes)
        pgh = package_geometry_hash(pkg)
        h = recipe_hash(draft.rig, fixed_sha, pgh, draft.chit, preview.ids)
        base = snapshot_dir(recipe_id, h)
        if self._files.exists(f"{base}/recipe.json"):
            old = load_recipe(self._files, recipe_id, h)
            self.folder.relist(self._files, old, latest=latest)
            return old
        fixed = _fixed_parts(rec, draft)
        recipe = RigRecipe(
            recipe_id=recipe_id, recipe_hash=h, rig=draft.rig, rig_fixed_sha256=fixed_sha,
            rig_has_mesh=bool(rec.model.has_mesh), rig_standin=bool(rec.model.standin),
            rig_parts=tuple(fixed), rig_id_use=tuple(rec.model.id_use), package=pkg, package_geometry_hash=pgh,
            chit=draft.chit, ids=preview.ids, mesh_fingerprint=preview.mesh.fingerprint(),
            mesh_checks=tuple(preview.checks), model_sha256="", method_id=method_id,
        )
        mid_map = card_context_for(base_card_context(MODEL_SOLVER_REF, pkg), recipe).mid_map
        try:
            if is_imported(pkg):
                from .package_import import load_package_source
                model_bytes: bytes | None = self._io.write_model(
                    recipe, preview.mesh, mid_map, package_source=load_package_source(self._files, pkg))  # type: ignore[call-arg]
            else:
                model_bytes = self._io.write_model(recipe, preview.mesh, mid_map)
        except NotImplementedError:
            model_bytes = None          # LS-DYNA model.k 작성기(Q4) 없음: Mock 경로는 model.k 없이 동작
        if model_bytes is not None:
            recipe = replace(recipe, model_sha256=sha256_bytes(model_bytes))
        self._files.write_bytes_atomic(f"{base}/rig_fixed.k", fixed_bytes, kind="rig_fixed")
        self._files.write_json_atomic(f"{base}/rig_fixed.json", report, kind="rig_fixed_report")
        if model_bytes is not None:
            self._files.write_bytes_atomic(f"{base}/model.k", model_bytes, kind="chit_model")
        m = preview.mesh
        self._files.write_json_atomic(f"{base}/mesh_summary.json", {
            "fingerprint": recipe.mesh_fingerprint, "quality": m.quality, "checks": m.checks, "parts": m.parts,
            "ids": preview.ids, "model_written": model_bytes is not None,
        }, kind="chit_mesh_summary")
        self.folder.write_recipe(self._files, recipe)
        return recipe

    def current_rig_config(self, rig_id: str) -> RigConfig | None:
        """지금 시험기 설정(프로젝트 복사본 또는 라이브러리 + 프로젝트 덮어쓰기). 없으면 None."""
        try:
            return self._rigs.get(rig_id).config
        except (MatfitError, AttributeError):
            return None

    # -------------------------------------------------------------- 시험 레시피(방법)·조합(단계 18 D1, 공용은 MethodStore)

    def _load(self, recipe_id: str, recipe_hash: str, *, check_files: bool = True) -> RigRecipe:
        return load_recipe(self._files, recipe_id, recipe_hash, check_files=check_files)

    def _cleaned(self, method: RigMethod) -> RigMethod:
        """동적 μd가 정적 μs와 같으면 비움(None)으로 저장한다(단계 18 D2)."""
        return replace(method, chit=normalized_friction(method.chit))

    def _method_errors(self, method: RigMethod) -> Sequence[Issue]:
        return self._issues(method.rig, None, method.chit, method.ids)[2]

    def _unconfirmed_reason(self, recipe_id: str) -> str | None:
        """v1 변환 직후(단계 18 D3 §4.7): 확정본 없음 → 재확정 필요(종류마다 따로)."""
        record = self._migration.get()
        found, v1_ref = record.combo_ref(self.kind, recipe_id) if record is not None else (False, None)
        return reconfirm_reason(v1_ref) if found else None

    def _matcher(self, method: RigMethod, package: PackageSpec) -> Callable[[RigRecipe], str | None]:
        """PKG 형상 같음 ∧ CHIT 사양·시험기 설정 같음 ∧ 방법 ID 기저의 0이 아닌 칸 = 확정본 ID ∧ 지금 시험기 설정
        변경 없음(`rig_config_change`)."""
        pgh = package_geometry_hash(package)
        cur = self.current_rig_config(method.rig.rig_id)
        return lambda rec: _combo_mismatch(method, package.package_id, pgh, rec, cur)

    def new_method(self, method_id: str, rig_id: str, load_type: LoadType, side: Side,
                   applies_to: Sequence[str] = ()) -> RigMethod:
        """rig의 현재 역할·인터페이스와 replace 파트 bbox에서 새 방법(쓰기 없음, 저장은 save_method).
        같은 ID의 예전 레시피·방법이 있으면 INVALID_INPUT(목록에 없는 method.json만 남았어도 그 폴더를 밝혀 거절)."""
        check_method_id(method_id)
        self._check_free_id(method_id)
        draft = self.draft_method(method_id, rig_id, load_type, side)
        return replace(draft, applies_to=check_applies_to(RIG_LINK, self._projects.load(), method_id, (), applies_to))

    def draft_method(self, method_id: str, rig_id: str, load_type: LoadType, side: Side) -> RigMethod:
        """`new_method`의 계산만: ID 중복 검사·적용 PKG 없이 rig의 현재 역할·인터페이스와 replace 파트 bbox에서 만든
        초안(쓰기 없음). 저장된 방법과 견주거나 저장하기 전에 미리 볼 때 쓴다."""
        check_method_id(method_id)
        if load_type not in ("compression", "bending"):
            raise invalid(f"하중 종류(load_type) 오류: {load_type!r}", "load_type")
        if side not in ("front", "rear"):
            raise invalid(f"방향(side) 오류: {side!r}", "side")
        rec = self._rigs.get(rig_id)
        chit = default_spec(rec.model.parts, rec.config, load_type, side, rec.model.materials)
        chit = replace(chit, mesh=NEW_DRAFT_MESH)       # 새 방법: 팁 곡면 매끄러운 메쉬 기본값
        return RigMethod(method_id, rec.config, chit)

    def method_issues(self, method_id: str) -> tuple[Issue, ...]:
        """방법 검사(쓰기 없음): rig·역할·ID 기저 + 적용 PKG마다 CHIT 사양 검사(validate_chit 오류·경고). 저장 뒤
        시험기 설정이 바뀌었으면 경고(확정하면 지금 설정으로 갱신한다)를 달고, 검사는 확정할 때처럼 지금 설정으로 한다."""
        stored = self.method(method_id)
        try:
            m = self._current(stored)
            _rec, _pkg, issues = self._issues(m.rig, None, m.chit, m.ids)
        except MatfitError as e:
            return (Issue(e.code, "rig", e.message),)
        out = list(issues)
        out += [i for i in friction_issues_of(m.chit) if i.severity == "warning"]    # 마찰 경고는 방법에 한 번(D2)
        if m != stored:
            why = rig_refresh_reason(m.rig, stored.rig)
            out.append(Issue(ErrorCode.INVALID_STATE, "rig", f"{why} — 확정하면 시험 레시피 {method_id}의 시험기 설정을 "
                                                             "지금 설정으로 갱신한다", "warning"))
        return (*out, *self._target_issues(m))

    def package_issues(self, method: RigMethod, package: PackageSpec) -> tuple[Issue, ...]:
        """저장하지 않은 방법 × PKG 치수 검사(메쉬 없이, 쓰기 없음): `validate_chit` 오류·경고, path applies_to.<p>.….
        마찰은 PKG와 무관한 방법 값이라 여기서 보지 않는다(방법 검사가 한 번 본다, D2)."""
        p = package.package_id
        return tuple(replace(i, path=f"applies_to.{p}.{i.path}", message=f"PKG {p}: {i.message}")
                     for i in validate_chit(method.chit, package) if i.path != FRICTION_PATH)

    def confirm_combo(self, method_id: str, package_id: str, source: RigMethod | RigRecipe | None = None) -> RigRecipe:
        """조합 확정 = `_confirm(RigRecipeDraft(combo_id, src.rig, p, src.chit, src.ids), m)`. src = source(예: S9) 또는
        방법. 방법으로 확정할 때는 2단계 CHIT 초안(`current_draft`)처럼 방법의 시험기 설정 사본을 지금 시험기 설정으로
        갱신해 확정하고, 바뀌었으면 확정 뒤 방법을 저장한다(시험기·지그 변수를 고친 뒤 재확정 = 새 확정본). 갱신할 수
        없으면(시험기 없음 등) 그 오류(사유 포함). 검사 실패 → INVALID_INPUT / MESH_INVALID. 같은 해시면 확정본을 새로
        쓰지 않는다. 최신은 방법으로 마지막에 확정한 것이다(source로 확정하면 이미 있던 순서는 그대로)."""
        rid = combo_id(method_id, package_id)
        if source is not None:
            return self._confirm(RigRecipeDraft(rid, source.rig, package_id, source.chit, source.ids), method_id,
                                 latest=False)
        stored = self.method(method_id)
        src: RigMethod | None = None
        try:
            src = self._current(stored)
            recipe = self._confirm(RigRecipeDraft(rid, src.rig, package_id, src.chit, src.ids), method_id)
        except MatfitError as e:
            if src is None or src.rig == stored.rig:    # 갱신 못 함(그 오류에 사유가 있다)·갱신 없음: 그대로
                raise
            msg = (f"{rig_refresh_reason(src.rig, stored.rig)} — 지금 시험기 설정으로 PKG별 시험 모델 {rid}를 확정할 수 없다: "
                   f"{e.message}")
            raise MatfitError(e.code, msg, issues=e.issues or (Issue(e.code, "rig", msg),)) from e
        if src != stored:
            self._write_method(src)
        return recipe

    def generate_combo(self, method_id: str, package_id: str) -> ChitPreview:
        """조합 미리보기(쓰기 없음): 확정과 같은 조합 초안(지금 시험기 설정으로 갱신한 방법)으로 `generate`."""
        m = self._current(self.method(method_id))
        return self.generate(RigRecipeDraft(combo_id(method_id, package_id), m.rig, package_id, m.chit, m.ids))

    def case_for_condition(self, condition_id: str, case_id: str, specimen_id: str) -> CaseSpec:
        """방법(조건 1개 = 방법 1개)의 새 CHIT 케이스(저장 안 함): 방향 = 방법 side, 시험 종류 기본 지그·하중, 미연결."""
        if condition_key(condition_id) is not None:
            raise invalid(f"CHIT 조건 ID는 시험 레시피 ID 그대로다: {condition_id!r}", "condition_id")
        m = self.method(condition_id)
        kind = next((k for k in TEST_KINDS.all() if k.recipe_link == RIG_LINK.kind and not k.legacy), None)
        if kind is None:
            raise MatfitError(ErrorCode.NOT_FOUND, "시험기(CHIT) 시험 종류가 등록되지 않았다")
        side = m.chit.side
        return CaseSpec(case_id, specimen_id, kind.test_id, kind.default_jig, side, None, "fit",
                        tuple(kind.load_defaults), condition_id=m.method_id)

    def _current(self, method: RigMethod) -> RigMethod:
        """방법의 시험기 설정 사본을 지금 시험기 설정으로 갱신한 방법(쓰기 없음). 2단계 CHIT 초안(`current_draft`)과
        같은 규칙: rig = 지금 설정, 시험기 PCB 사용 여부(`rig_board_pid`)도 역할을 따라간다. 같으면 그대로.
        시험기를 읽을 수 없으면 MatfitError(사유에 시험기·방법 ID)."""
        try:
            rec = self._rigs.get(method.rig.rig_id)
        except MatfitError as e:
            msg = (f"시험기 {method.rig.rig_id}를 읽을 수 없어 시험 레시피 {method.method_id}의 시험기 설정을 지금 설정으로 "
                   f"갱신할 수 없다: {e.message}")
            raise MatfitError(e.code, msg, issues=(Issue(e.code, "rig", msg),)) from e
        if rec.config == method.rig:
            return method
        out = replace(method, rig=rec.config)
        board = rig_board_candidate(rec.model.parts, rec.config.roles)
        if board != method.chit.rig_board_pid:
            out = replace(out, chit=replace(method.chit, rig_board_pid=board))
        return out

    # -------------------------------------------------------------- 내부

    def _package(self, package_id: str) -> PackageSpec:
        pkg = self._projects.load().package(package_id)
        if pkg is None:
            raise invalid(f"알 수 없는 패키지: {package_id}", "package_id")
        return pkg

    def _check(self, draft: RigRecipeDraft) -> tuple[RigRecord, PackageSpec]:
        """초안 검사(validate_chit + 역할·rig·패키지). 오류 → INVALID_INPUT(issues)."""
        check_recipe_id(draft.recipe_id)
        rec, pkg, issues = self._issues(draft.rig, draft.package_id, draft.chit, draft.ids)
        if issues:
            raise invalid(f"시험 레시피 초안 {draft.recipe_id} 검사 실패 ({len(issues)}건): {issues[0].message}",
                           issues=issues)
        assert pkg is not None
        return rec, pkg

    def _issues(self, cfg: RigConfig, package_id: str | None, chit: Any,
                ids: IdPlan) -> tuple[RigRecord, PackageSpec | None, list[Issue]]:
        """초안·방법 검사 오류(역할·rig → 패키지·validate_chit → ID 기저 순). package_id None = PKG 검사 생략(방법).
        rig가 없으면 NOT_FOUND."""
        rec = self._rigs.get(cfg.rig_id)
        issues = [replace(i, path=f"rig.{i.path}") for i in rig_config_issues(rec.model, cfg)]

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

        pkg = None
        if package_id is not None:
            pkg = self._projects.load().package(package_id)
            if pkg is None:
                bad("package_id", f"알 수 없는 패키지: {package_id}")
            else:
                issues += [i for i in validate_chit(chit, pkg) if i.severity == "error"]
        else:       # 방법(PKG 없음): 마찰 값 오류는 PKG와 무관하게 본다(단계 18 D2)
            issues += [i for i in friction_issues_of(chit) if i.severity == "error"]
        for k in ("node", "element", "part", "mid", "secid", "set", "contact"):
            v = getattr(ids, k)
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                bad(f"ids.{k}", f"ID 기저는 0(자동) 이상 정수: {v!r}")
        return rec, pkg, issues


def _combo_mismatch(method: RigMethod, package_id: str, pgh: str, rec: RigRecipe,
                    cur_rig: RigConfig | None) -> str | None:
    """조합 확정본이 지금 방법·PKG·시험기와 맞지 않는 사유(맞으면 None): PKG 형상 → CHIT 사양·시험기 설정 → 방법 ID
    기저의 0이 아닌 칸 → 지금 시험기 설정 변경 순."""
    if rec.package_geometry_hash != pgh:
        return pkg_changed_reason(package_id)
    if method.chit != rec.chit:
        return method_changed_reason(method.method_id)
    if method.rig != rec.rig:     # 다른 조합 재확정이 방법의 시험기 설정을 갱신했으면 사유는 시험기 설정 변경
        return rig_config_change(cur_rig, rec.rig) or method_changed_reason(method.method_id)
    for k in ("node", "element", "part", "mid", "secid", "set", "contact"):
        v = getattr(method.ids, k)
        if v != 0 and v != getattr(rec.ids, k):
            return method_changed_reason(method.method_id)
    return rig_config_change(cur_rig, rec.rig)


def _fixed_parts(rec: RigRecord, draft: RigRecipeDraft) -> list[RigPart]:
    roles = dict(draft.rig.roles)
    return [p for p in sorted(rec.model.parts, key=lambda q: q.pid) if roles.get(p.pid) == "fixed"]
