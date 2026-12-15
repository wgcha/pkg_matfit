"""CHIT 시험 레시피: 초안 편집·형상/메쉬 미리보기·확정(불변 스냅샷)·로드 (단계 8 Q5, 계약 stage8-chit.md §Q5).

저장 배치(프로젝트 루트 기준):
- `test_recipes/index.json` — `{"recipes": [recipe_id…]}`(정렬). `ProjectFiles`에 목록 조회가 없어 `list()`용.
- `test_recipes/<id>/draft.json` — `RigRecipeDraft`(편집 가능)
- `test_recipes/<id>/confirmed.json` — `{"confirmed": [{"recipe_hash", "recipe_sha256"}…]}`(확정 순서, 끝 = 최신)
- `test_recipes/<id>/<hash[:12]>/` — `rig_fixed.k`, `rig_fixed.json`, `model.k`, `mesh_summary.json`,
  `recipe.json`(마지막에 쓴다 = 커밋 표지). 쓰기 1회, 같은 해시 재확정은 쓰지 않는다.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.chit_geometry import (
    NEW_DRAFT_MESH, build_assembly, chit_geometry, chit_warnings, default_spec, validate_chit,
)
from ap_pkg_matfit.domain.chit_mesh import mesh_chit
from ap_pkg_matfit.domain.chit_spec import (
    ChitAssembly, IdPlan, LoadType, RigRecipe, RigRecipeDraft, Side, package_geometry_hash, recipe_hash,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.mesh import CheckResult, MeshResult
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.rig import PART_ROLES, RigConfig, RigPart, RigScene
from ap_pkg_matfit.domain.rig_surface import boundary_scene
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.tests import MetricProfile, TestSetup

from ._codec import decode
from .evaluations import BuiltModel, ModelBuilder, _mid_card_context, mesh_invalid
from .ports import CardContext, ProjectFiles, RigKeywordIO, _cached_mesh_fingerprint
from .recipe_links import (
    CompileScope, LinkEnv, LinkTarget, RecipeLink, link_targets, plan_package_message, side_name,
)
from .rig_service import RigRecord, RigService, rig_json_path

if TYPE_CHECKING:   # project_service가 이 모듈을 실행 시 쓰지 않게(연결은 recipe_links 경유)
    from .project_service import ProjectService

RECIPES_DIR = "test_recipes"
LOAD_NAMES = {"compression": "압축", "bending": "굽힘"}     # 하중 조건 표시 이름(확정 목록 '조건' 칸)
INDEX_FILE = f"{RECIPES_DIR}/index.json"
MODEL_SOLVER_REF = "lsdyna@1"           # 확정 model.k의 MID 기준 컨텍스트(재료 키 정렬 → MID)
LSDYNA_SOLVER_REF = "lsdyna@1"          # 시험기 메쉬가 없으면 이 솔버로는 실행할 수 없다
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def recipe_dir(recipe_id: str) -> str:
    return f"{RECIPES_DIR}/{recipe_id}"


def draft_path(recipe_id: str) -> str:
    return f"{recipe_dir(recipe_id)}/draft.json"


def confirmed_index_path(recipe_id: str) -> str:
    return f"{recipe_dir(recipe_id)}/confirmed.json"


def snapshot_dir(recipe_id: str, recipe_hash_: str) -> str:
    return f"{recipe_dir(recipe_id)}/{recipe_hash_[:12]}"


def _invalid(msg: str, path: str = "recipe", issues: Sequence[Issue] = ()) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg,
                       issues=tuple(issues) or (Issue(ErrorCode.INVALID_INPUT, path, msg),))


def _check_id(recipe_id: str) -> None:
    if not isinstance(recipe_id, str) or not recipe_id.strip():
        raise _invalid("시험 레시피 ID를 입력하세요(예: comp_front_01)", "recipe_id")
    if not _ID_RE.fullmatch(recipe_id):
        raise _invalid(f"시험 레시피 ID 형식 오류: {recipe_id!r} — 영문 소문자·숫자·_·-만 쓰고, 첫 글자는 소문자나 "
                       "숫자, 64자 이내(예: comp_front_01)", "recipe_id")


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


@dataclass(frozen=True, slots=True)
class RecipeSummary:
    recipe_id: str
    confirmed: tuple[str, ...]          # 확정 해시(확정 순서, 끝 = 최신)
    latest_hash: str | None
    has_draft: bool


# ---------------------------------------------------------------- 모듈 함수 (컴파일러·프로젝트 서비스 공용)

def _confirmed_entries(files: ProjectFiles, recipe_id: str) -> list[dict]:
    rel = confirmed_index_path(recipe_id)
    if not files.exists(rel):
        return []
    data = files.read_json(rel)
    rows = data.get("confirmed", []) if isinstance(data, Mapping) else []
    return [dict(r) for r in rows if isinstance(r, Mapping) and isinstance(r.get("recipe_hash"), str)]


def confirmed_hashes(files: ProjectFiles, recipe_id: str) -> tuple[str, ...]:
    """확정 해시(확정 순서). 없으면 ()."""
    return tuple(r["recipe_hash"] for r in _confirmed_entries(files, recipe_id))


def latest_hash(files: ProjectFiles, recipe_id: str) -> str | None:
    hs = confirmed_hashes(files, recipe_id)
    return hs[-1] if hs else None


def load_recipe(files: ProjectFiles, recipe_id: str, recipe_hash_: str) -> RigRecipe:
    """확정 스냅샷 판독 + §1.3-5 검사. 없음 → NOT_FOUND, 재해시·파일 sha 불일치 → HASH_MISMATCH."""
    _check_id(recipe_id)
    if not isinstance(recipe_hash_, str) or not _HASH_RE.fullmatch(recipe_hash_):
        raise _invalid(f"시험 레시피 해시 형식 오류: {recipe_hash_!r}", "recipe_hash")
    base = snapshot_dir(recipe_id, recipe_hash_)
    rel = f"{base}/recipe.json"
    if not files.exists(rel):
        raise MatfitError(ErrorCode.NOT_FOUND, f"확정 시험 레시피 없음: {recipe_id}@{recipe_hash_[:12]}",
                          detail=(("path", rel),))
    entry = next((e for e in _confirmed_entries(files, recipe_id) if e["recipe_hash"] == recipe_hash_), None)
    raw = files.read_bytes(rel, entry.get("recipe_sha256") if entry else None)
    try:
        r: RigRecipe = decode(RigRecipe, json.loads(raw))
    except (MatfitError, ValueError) as e:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"recipe.json 판독 실패(변조?): {e}") from e
    again = recipe_hash(r.rig, r.rig_fixed_sha256, r.package_geometry_hash, r.chit, r.ids)
    if again != recipe_hash_ or r.recipe_hash != recipe_hash_ or r.recipe_id != recipe_id:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 해시 불일치: {recipe_id}@{recipe_hash_[:12]}")
    if package_geometry_hash(r.package) != r.package_geometry_hash:
        raise MatfitError(ErrorCode.HASH_MISMATCH, "시험 레시피 패키지 형상 해시 불일치")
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
        return latest_hash(files, recipe_id)

    def load(self, files: ProjectFiles, recipe_id: str, recipe_hash: str) -> RigRecipe:
        return load_recipe(files, recipe_id, recipe_hash)

    def package_of(self, snapshot: Any) -> str | None:
        return snapshot.package.package_id if snapshot is not None else None

    def snapshot_file(self, recipe_id: str, recipe_hash: str) -> str:
        return f"{snapshot_dir(recipe_id, recipe_hash)}/recipe.json"

    def summary(self, files: ProjectFiles, recipe_id: str, recipe_hash: str, service: object | None = None) -> str:
        """하중 조건과 방향(예: "압축 · 후면"). 표지 파일(recipe.json)만 읽는다(해시 검사는 연결·컴파일이 한다)."""
        try:
            data = files.read_json(self.snapshot_file(recipe_id, recipe_hash))
        except MatfitError:
            return "-"
        chit = data.get("chit") if isinstance(data, Mapping) else None
        if not isinstance(chit, Mapping):
            return "-"
        load = chit.get("load_type")
        return f"{LOAD_NAMES.get(str(load), str(load))} · {side_name(chit.get('side'))}"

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
            if r.package.package_id != package.package_id:     # 다른 PKG를 가리킨다(이슈 76): 재확정이 아니다
                bad(rpath, plan_package_message(c.case_id, r.recipe_id, r.package.package_id, package.package_id))
            else:
                bad(rpath, f"케이스 {c.case_id}: 패키지 {package.package_id} 형상이 시험 레시피 {r.recipe_id} "
                           f"확정 때와 다르다(레시피 재확정 필요)")
        why = rig_config_change(self.rig_config(scope.env, r.rig.rig_id), r.rig)   # 서비스 없으면 None
        if why is not None:
            bad(rpath, f"케이스 {c.case_id}: {why} — 시험 레시피 {r.recipe_id} 재확정 필요")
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
            warn("chit.rig_changed", f"케이스 {c.case_id}: 시험 레시피 {r.recipe_id}의 rig 원본 해시가 현재 "
                                     f"{r.rig.rig_id} rig.json과 다르다(스냅샷으로 진행)")
        if not r.rig_has_mesh:
            if profile.solver_ref == LSDYNA_SOLVER_REF:
                bad(rpath, f"케이스 {c.case_id}: 시험기 메쉬 없음 — LS-DYNA 실행 불가(rig {r.rig.rig_id})")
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
                              f"케이스 {case.case_id}: 패키지 형상이 시험 레시피 확정 때와 다르다(재확정 필요)")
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
            if package.kind == "imported":
                if builder.package_mesh is None:
                    raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 패키지 메쉬 로더가 없다(내부 배선 오류)")
                imported_mesh = builder.package_mesh(package)
            mesh, _ = mesh_chit(geo.chit, recipe.chit.mesh, recipe.ids, recipe.rig_id_use, recipe.rig_parts,
                                package=package, chit=recipe.chit, imported_mesh=imported_mesh)
            if not mesh.ok:
                raise mesh_invalid(mesh)
            if _cached_mesh_fingerprint(mesh) != recipe.mesh_fingerprint:
                raise MatfitError(ErrorCode.HASH_MISMATCH,
                                  f"시험 레시피 {recipe.recipe_id} 메쉬 지문이 확정 값과 다르다")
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
            raise _invalid(f"케이스 {case.case_id}에 시험 레시피가 연결되지 않았다", "test_recipe")
        return float(load_recipe(files, *pair).chit.tip.initial_gap_mm)

    def for_package(self, service: object, case: CaseSpec, package_id: str) -> tuple[CaseSpec, RigRecipe]:
        """S9: 연결 레시피와 같은 rig·CHIT 사양으로 그 패키지 레시피를 파생·확정(`derive_for_package`)해 연결한다."""
        svc: RigRecipeService = service  # type: ignore[assignment]
        r0 = svc.confirmed(case.test_recipe_id, case.test_recipe_hash)  # type: ignore[arg-type]
        r = svc.derive_for_package(r0, package_id)
        return self.with_link(case, r.recipe_id, r.recipe_hash), r

    def new_case_orientation(self, env: LinkEnv) -> str | None:
        """확정 레시피 방향이 하나로 정해지면 그 방향, 아니면 rear."""
        svc = env.service(self.kind)
        try:
            sides = svc.confirmed_sides() if svc is not None else set()  # type: ignore[attr-defined]
        except (MatfitError, OSError):
            sides = set()
        return next(iter(sides)) if len(sides) == 1 else "rear"

    def autolink_new_case(self, env: LinkEnv, projects: Any, case_id: str) -> str:
        """확정 레시피가 하나뿐이면 새 케이스를 그 최신 확정본에 연결한다(여럿이면 안내만)."""
        svc = env.service(self.kind)
        done = [r for r in (svc.list() if svc is not None else ()) if r.latest_hash]  # type: ignore[attr-defined]
        if len(done) != 1:
            case = env.project.case(case_id)
            kind = TEST_KINDS.get(case.test_id) if case is not None else None
            tab = kind.model_tab_label if kind is not None else "2. 모델"
            return f" {tab} 탭에서 {self.label}를 연결하세요."
        projects.link_recipe(self.kind, [case_id], done[0].recipe_id, done[0].latest_hash)
        return f" {self.label} {done[0].recipe_id}에 연결했습니다."


RIG_LINK = RigRecipeLink()


# ---------------------------------------------------------------- 서비스

class RigRecipeService:
    def __init__(self, files: ProjectFiles, rigs: RigService, io: RigKeywordIO, projects: "ProjectService") -> None:
        self._files = files
        self._rigs = rigs
        self._io = io
        self._projects = projects
        self.last_unmatched: tuple[str, ...] = ()   # 마지막 연결(link_confirmed): 그 방향 확정 레시피가 없어 남은 미연결 케이스
        self._run_usage: Callable[[str], Sequence[str]] | None = None

    def attach_run_usage(self, runs_using: Callable[[str], Sequence[str]]) -> None:
        """레시피 id → 그 확정 스냅샷을 쓰는 끝나지 않은(이어서 실행할 수 있는) 실행 id(삭제 거절에 쓴다)."""
        self._run_usage = runs_using

    # -------------------------------------------------------------- 조회

    def list(self) -> tuple[RecipeSummary, ...]:
        out = []
        for rid in self._index():
            hs = confirmed_hashes(self._files, rid)
            has_draft = self._files.exists(draft_path(rid))
            if hs or has_draft:
                out.append(RecipeSummary(rid, hs, hs[-1] if hs else None, has_draft))
        return tuple(out)

    def draft(self, recipe_id: str) -> RigRecipeDraft:
        _check_id(recipe_id)
        rel = draft_path(recipe_id)
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험 레시피 초안 없음: {recipe_id}")
        return decode(RigRecipeDraft, self._files.read_json(rel))  # type: ignore[no-any-return]

    def confirmed(self, recipe_id: str, recipe_hash: str | None = None) -> RigRecipe:  # noqa: A002
        _check_id(recipe_id)
        h = recipe_hash if recipe_hash is not None else latest_hash(self._files, recipe_id)
        if h is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"확정된 시험 레시피 없음: {recipe_id}")
        return load_recipe(self._files, recipe_id, h)

    def linked_cases(self, recipe_id: str) -> tuple[str, ...]:
        """이 시험 레시피(어느 확정본이든)에 연결된 케이스(매니페스트 순서)."""
        return tuple(c.case_id for c in self._projects.load().cases
                     if RIG_LINK.handles(c) and RIG_LINK.fields(c)[0] == recipe_id)

    # -------------------------------------------------------------- 삭제

    def delete(self, recipe_id: str) -> RecipeSummary:
        """시험 레시피(CHIT 조건 하나) 삭제: 그 레시피 폴더(`test_recipes/<id>/`: 초안·확정 목록·스냅샷)만 지우고
        목록에서 뺀다. 미확정 초안은 바로 지우고, 확정본이 있어도 연결된 케이스가 없으면 지운다. 연결된 케이스가
        있으면(어느 확정본이든) 지우지 않고 INVALID_INPUT(사유에 케이스 목록). 끝나지 않은(이어서 실행할 수 있는)
        실행의 동결 계획이 이 레시피의 확정 스냅샷을 쓰면 지우지 않고 INVALID_INPUT(사유에 실행 목록) — worker가
        실행 중에 스냅샷 파일(recipe.json·rig_fixed.k)을 읽는다. 지울 폴더의 실제 경로가 프로젝트 `test_recipes/`
        폴더 안인지 확인한 뒤 지운다(밖·링크면 INVALID_INPUT, 아무것도 지우지 않음). 없으면 NOT_FOUND.
        반환 = 지우기 전 요약(확정본 수·초안 여부)."""
        _check_id(recipe_id)
        summary = next((s for s in self.list() if s.recipe_id == recipe_id), None)
        if summary is None and recipe_id not in self._index():
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험 레시피 없음: {recipe_id}")
        linked = self.linked_cases(recipe_id)
        if linked:
            raise _invalid(f"시험 레시피 {recipe_id}에 연결된 케이스가 있어 삭제할 수 없다: {', '.join(linked)} — "
                           "'3. 시험 케이스·데이터'에서 그 케이스를 다른 시험 레시피에 연결한 뒤 지운다", "recipe_id")
        runs = tuple(self._run_usage(recipe_id)) if self._run_usage is not None else ()
        if runs:
            raise _invalid(f"시험 레시피 {recipe_id}를 쓰는 끝나지 않은 실행이 있어 삭제할 수 없다: {', '.join(runs)} — "
                           "'5. 실행·진행 상황'에서 그 실행이 끝나거나 취소된 뒤 지운다(실패했어도 이어서 실행할 수 있는 "
                           "실행은 이 레시피가 필요하다)", "recipe_id")
        try:
            self._files.remove_dir(recipe_dir(recipe_id), RECIPES_DIR)
        except MatfitError as e:    # 사유에 내부 저장 경로 대신 레시피 ID(@최신 해시)
            if e.code != ErrorCode.INVALID_INPUT:
                raise
            label = f"{recipe_id}@{summary.latest_hash[:8]}" if summary and summary.latest_hash else recipe_id
            raise _invalid(f"시험 레시피 {label}의 폴더가 링크(바로 가기·연결 지점)이거나 프로젝트의 시험 레시피 폴더 "
                           "밖을 가리켜 지우지 않았다(아무것도 지우지 않음)", "recipe_id") from e
        ids = set(self._index())
        if recipe_id in ids:
            ids.discard(recipe_id)
            self._files.write_json_atomic(INDEX_FILE, {"recipes": sorted(ids)}, kind="rig_recipe_index")
        return summary or RecipeSummary(recipe_id, (), None, False)

    # -------------------------------------------------------------- 초안

    def new_draft(self, recipe_id: str, rig_id: str, package_id: str, load_type: LoadType,
                  side: Side) -> RigRecipeDraft:
        """rig의 현재 역할·인터페이스와 replace 파트 bbox에서 초기 초안(쓰기 없음, 저장은 save_draft)."""
        _check_id(recipe_id)
        if load_type not in ("compression", "bending"):
            raise _invalid(f"하중 종류(load_type) 오류: {load_type!r}", "load_type")
        if side not in ("front", "rear"):
            raise _invalid(f"방향(side) 오류: {side!r}", "side")
        rec = self._rigs.get(rig_id)
        self._package(package_id)
        chit = default_spec(rec.model.parts, rec.config, load_type, side, rec.model.materials)
        chit = replace(chit, mesh=NEW_DRAFT_MESH)       # 새 초안: 팁 곡면 매끄러운 메쉬 기본값
        return RigRecipeDraft(recipe_id, rec.config, package_id, chit)

    def save_draft(self, draft: RigRecipeDraft) -> ArtifactRef:
        self._check(draft)
        ref = self._files.write_json_atomic(draft_path(draft.recipe_id), draft, kind="rig_recipe_draft")
        self._add_index(draft.recipe_id)
        return ref

    # -------------------------------------------------------------- 미리보기·확정

    def generate(self, draft: RigRecipeDraft) -> ChitPreview:
        """형상·메쉬·검사 미리보기(쓰기 없음). 사양·역할 오류 → INVALID_INPUT."""
        rec, pkg = self._check(draft)
        fixed = _fixed_parts(rec, draft)
        asm = build_assembly(draft.rig, fixed, draft.chit, pkg)
        if pkg.kind == "imported":          # 단계 9: 가져온 패키지 원본 메쉬
            from .package_import import load_package_mesh
            mesh, ids = mesh_chit(asm, draft.chit.mesh, draft.ids, rec.model.id_use, fixed, package=pkg,
                                  chit=draft.chit, imported_mesh=load_package_mesh(self._files, pkg))
        else:
            mesh, ids = mesh_chit(asm, draft.chit.mesh, draft.ids, rec.model.id_use, fixed, package=pkg)
        scene = self._rigs.scene(rec.model.rig_id)
        return ChitPreview(draft, asm, mesh, ids, mesh.checks, scene, bool(mesh.ok), tuple(fixed),
                           chit_warnings(draft.chit, pkg))

    def confirm(self, recipe_id: str) -> RigRecipe:
        """초안 → 불변 스냅샷. 검사 실패 → MESH_INVALID(issues). 같은 해시 폴더가 있으면 쓰지 않고 그것을 반환."""
        draft = self.draft(recipe_id)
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
            return load_recipe(self._files, recipe_id, h)
        fixed = _fixed_parts(rec, draft)
        recipe = RigRecipe(
            recipe_id=recipe_id, recipe_hash=h, rig=draft.rig, rig_fixed_sha256=fixed_sha,
            rig_has_mesh=bool(rec.model.has_mesh), rig_standin=bool(rec.model.standin),
            rig_parts=tuple(fixed), rig_id_use=tuple(rec.model.id_use), package=pkg, package_geometry_hash=pgh,
            chit=draft.chit, ids=preview.ids, mesh_fingerprint=preview.mesh.fingerprint(),
            mesh_checks=tuple(preview.checks), model_sha256="",
        )
        mid_map = card_context_for(base_card_context(MODEL_SOLVER_REF, pkg), recipe).mid_map
        try:
            if pkg.kind == "imported":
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
        ref = self._files.write_json_atomic(f"{base}/recipe.json", recipe, kind="rig_recipe")
        rows = [e for e in _confirmed_entries(self._files, recipe_id) if e["recipe_hash"] != h]
        rows.append({"recipe_hash": h, "recipe_sha256": ref.sha256})
        self._files.write_json_atomic(confirmed_index_path(recipe_id), {"confirmed": rows}, kind="rig_recipe_index")
        self._add_index(recipe_id)
        return recipe

    def package_changed(self, recipe: RigRecipe) -> bool:
        """확정 레시피의 패키지 형상이 지금 프로젝트 PKG와 다른가(패키지가 없어졌어도 True)."""
        pkg = self._projects.load().package(recipe.package.package_id)
        return pkg is None or package_geometry_hash(pkg) != recipe.package_geometry_hash

    def current_rig_config(self, rig_id: str) -> RigConfig | None:
        """지금 시험기 설정(프로젝트 복사본 또는 라이브러리 + 프로젝트 덮어쓰기). 없으면 None."""
        try:
            return self._rigs.get(rig_id).config
        except (MatfitError, AttributeError):
            return None

    def rig_change(self, recipe: RigRecipe) -> str | None:
        """확정 뒤 시험기 설정이 바뀌었으면 사유(`rig_config_change`)."""
        return rig_config_change(self.current_rig_config(recipe.rig.rig_id), recipe.rig)

    def stale(self, recipe_id: str | None = None) -> dict[str, str]:
        """PKG 형상이나 시험기 설정(하중 채널·충격 축·장착 파트·역할)이 확정 때와 달라진 시험 레시피에 연결된 chit
        케이스 → 사유(recipe_id를 주면 그 레시피만, `RigRecipeLink.stale`)."""
        env = LinkEnv(self._files, None, self._projects.load(), {RIG_LINK.kind: self})
        return RIG_LINK.stale(env, recipe_id)

    def stale_cases(self, recipe_id: str | None = None) -> tuple[str, ...]:
        return tuple(self.stale(recipe_id))

    def confirmed_sides(self) -> set[str]:
        """확정본이 있는 시험 레시피들의 방향(side) 집합(최신 확정본 기준)."""
        out: set[str] = set()
        for s in self.list():
            if s.latest_hash:
                try:
                    out.add(load_recipe(self._files, s.recipe_id, s.latest_hash).chit.side)
                except MatfitError:
                    continue
        return out

    def link_candidates(self, side: str) -> tuple[str, ...]:
        """이 방향(side) 시험 레시피를 연결할 수 있는 chit 케이스: 같은 방향(orientation) 케이스(매니페스트 순서).
        방향이 다른 케이스는 넣지 않는다(연결하면서 방향을 몰래 바꾸지 않는다)."""
        return tuple(c.case_id for c in self._projects.load().cases if RIG_LINK.handles(c) and c.orientation == side)

    def link_targets(self, recipe_id: str, side: str) -> tuple[LinkTarget, ...]:
        """이번 확정으로 연결될 케이스 후보와 기본 체크(공통 규칙 `recipe_links.link_targets`, 후보 = 같은 방향)."""
        return link_targets(RIG_LINK, self._projects.load().cases, recipe_id, self.link_candidates(side))

    def link_confirmed(self, recipe: RigRecipe, case_ids: Sequence[str]) -> tuple[str, ...]:
        """확정한 레시피를 고른 케이스에만 연결한다(2단계 확정 목록 탭에서 체크한 케이스). 이미 그 확정본에 연결된
        케이스는 건너뛰고, 실제로 연결한 케이스를 돌려준다. 방향이 다른 케이스는 연결하지 않는다(INVALID_INPUT —
        방향을 몰래 바꾸지 않는다). 직접 정한 종료 시간은 연결 서비스가 지킨다(`last_end_time_kept`).
        끝나면 `last_unmatched` = 그 방향 확정 레시피가 없어 미연결로 남은 케이스(화면 안내: 그 방향 레시피를 확정하거나
        3단계에서 연결). 새 확정본이 지금 PKG와 다르면 아무것도 하지 않는다. 옛 스냅샷은 그대로(불변)."""
        self.last_unmatched = ()
        if self.package_changed(recipe):
            return ()
        cases = {c.case_id: c for c in self._projects.load().cases if RIG_LINK.handles(c)}
        other = [cid for cid in case_ids if cid in cases and cases[cid].orientation != recipe.chit.side]
        if other:
            raise _invalid(f"방향(orientation)이 시험 레시피 {recipe.recipe_id}({side_name(recipe.chit.side)})와 다른 "
                           f"케이스는 연결하지 않는다: {', '.join(other)}", "case_ids")
        ids = [cid for cid in dict.fromkeys(case_ids)
               if cid not in cases or RIG_LINK.linked(cases[cid]) != (recipe.recipe_id, recipe.recipe_hash)]
        if ids:
            self._projects.link_rig_recipe(ids, recipe.recipe_id, recipe.recipe_hash)
        sides = self.confirmed_sides()
        self.last_unmatched = tuple(c.case_id for c in self._projects.load().cases
                                    if RIG_LINK.handles(c) and RIG_LINK.linked(c) is None and c.orientation not in sides)
        return tuple(ids)

    def autolink(self, recipe: RigRecipe) -> tuple[str, ...]:
        """공통 규칙의 기본 체크 그대로 연결한다(화면에서 체크를 바꾸지 않은 경우와 같다): 같은 방향 케이스 중
        미연결이거나 같은 레시피 ID의 확정본에 연결된 케이스. 다른 레시피 연결은 건드리지 않는다(`link_confirmed`)."""
        if self.package_changed(recipe):
            self.last_unmatched = ()
            return ()
        targets = self.link_targets(recipe.recipe_id, recipe.chit.side)
        return self.link_confirmed(recipe, [t.case_id for t in targets if t.default])

    def derive_for_package(self, base: RigRecipe, package_id: str) -> RigRecipe:
        """S9 설계안별 패키지(단계 9 계약 §7): 같은 rig·CHIT 사양으로 다른 패키지 레시피를 확정한다.
        ID = `<원 레시피 ID[:40]>--<패키지 ID[:20]>`, ID 기저는 자동. 같은 해시면 기존 스냅샷을 돌려준다."""
        if base.package.package_id == package_id and \
                package_geometry_hash(self._package(package_id)) == base.package_geometry_hash:
            return base
        rid = f"{base.recipe_id[:40]}--{package_id[:20]}"
        draft = RigRecipeDraft(rid, base.rig, package_id, base.chit,
                               note=f"S9 파생: {base.recipe_id}@{base.recipe_hash[:12]} → {package_id}")
        self.save_draft(draft)
        return self.confirm(rid)

    # -------------------------------------------------------------- 내부

    def _package(self, package_id: str) -> PackageSpec:
        pkg = self._projects.load().package(package_id)
        if pkg is None:
            raise _invalid(f"알 수 없는 패키지: {package_id}", "package_id")
        return pkg

    def _check(self, draft: RigRecipeDraft) -> tuple[RigRecord, PackageSpec]:
        """초안 검사(validate_chit + 역할·rig·패키지). 오류 → INVALID_INPUT(issues)."""
        _check_id(draft.recipe_id)
        rec = self._rigs.get(draft.rig.rig_id)
        issues: list[Issue] = []

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

        cfg = draft.rig
        if cfg.rig_sha256 != rec.model.sha256:
            bad("rig.rig_sha256", "초안의 rig 해시가 가져온 rig 원본과 다르다")
        pids = sorted(p.pid for p in rec.model.parts)
        role_pids = [pid for pid, _ in cfg.roles]
        if sorted(role_pids) != pids or len(set(role_pids)) != len(role_pids):
            bad("rig.roles", "역할은 rig의 모든 PID를 정확히 한 번씩 가져야 한다")
        roles = dict(cfg.roles)
        for pid, role in cfg.roles:
            if role not in PART_ROLES:
                bad(f"rig.roles.{pid}", f"알 수 없는 역할: {role!r}")
        mount = cfg.interface.mount_pid
        if roles.get(mount) != "fixed":
            bad("rig.interface.mount_pid", f"장착 파트 {mount}는 rig의 fixed 파트여야 한다")
        f = cfg.interface.force
        if f.contact == "rig" and f.entity_id not in {c.cid for c in rec.model.contacts}:
            bad("rig.interface.force.entity_id", f"rig에 없는 접촉 cid: {f.entity_id}")
        if f.contact == "section" and roles.get(f.entity_id) != "fixed":
            bad("rig.interface.force.entity_id", f"단면 센서 파트 {f.entity_id}는 rig의 fixed 파트여야 한다")
        pkg = self._projects.load().package(draft.package_id)
        if pkg is None:
            bad("package_id", f"알 수 없는 패키지: {draft.package_id}")
        else:
            issues += [i for i in validate_chit(draft.chit, pkg) if i.severity == "error"]
        for k in ("node", "element", "part", "mid", "secid", "set", "contact"):
            v = getattr(draft.ids, k)
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                bad(f"ids.{k}", f"ID 기저는 0(자동) 이상 정수: {v!r}")
        if issues:
            raise _invalid(f"시험 레시피 초안 {draft.recipe_id} 검사 실패 ({len(issues)}건): {issues[0].message}",
                           issues=issues)
        assert pkg is not None
        return rec, pkg

    def _index(self) -> list[str]:
        if not self._files.exists(INDEX_FILE):
            return []
        data = self._files.read_json(INDEX_FILE)
        ids = data.get("recipes", []) if isinstance(data, Mapping) else []
        return sorted(str(r) for r in ids if isinstance(r, str) and _ID_RE.fullmatch(r))

    def _add_index(self, recipe_id: str) -> None:
        ids = set(self._index())
        if recipe_id not in ids:
            ids.add(recipe_id)
            self._files.write_json_atomic(INDEX_FILE, {"recipes": sorted(ids)}, kind="rig_recipe_index")


def _fixed_parts(rec: RigRecord, draft: RigRecipeDraft) -> list[RigPart]:
    roles = dict(draft.rig.roles)
    return [p for p in sorted(rec.model.parts, key=lambda q: q.pid) if roles.get(p.pid) == "fixed"]
