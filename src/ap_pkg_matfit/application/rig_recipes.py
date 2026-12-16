"""CHIT 시험 레시피: 초안 편집·형상/메쉬 미리보기·확정(불변 스냅샷)·로드 (단계 8 Q5, 계약 stage8-chit.md §Q5).

저장 배치(프로젝트 루트 기준):
- `test_recipes/index.json` — `{"recipes": [recipe_id…]}`(정렬). `ProjectFiles`에 목록 조회가 없어 `list()`용.
- `test_recipes/<id>/draft.json` — `RigRecipeDraft`(편집 가능)
- `test_recipes/<id>/confirmed.json` — `{"confirmed": [{"recipe_hash", "recipe_sha256"}…]}`(확정 순서, 끝 = 최신)
- `test_recipes/<id>/<hash[:12]>/` — `rig_fixed.k`, `rig_fixed.json`, `model.k`, `mesh_summary.json`,
  `recipe.json`(마지막에 쓴다 = 커밋 표지). 쓰기 1회, 같은 해시 재확정은 쓰지 않는다.

단계 18 D1(계약 stage18-recipe-combos.md): 시험 레시피(방법) `test_recipes/<m>/method.json` = `RigMethod`(목록
`index.json`의 `methods`)와 PKG의 N:M 조합 확정본 `test_recipes/<m>--<p>/`(구조·해시 식은 위와 같고 `method_id`만 더함).
`RigRecipeDraft`(package_id 포함)는 조합 초안으로 남는다.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping, Sequence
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
from .legacy_record import MigrationCache, reconfirm_reason
from .recipe_combos import (
    ComboStatus, check_applies_to, check_method_id, combo_cases, combo_folder_error, combo_id, condition_key,
    index_methods, index_payload, method_cases, method_changed_reason, method_folder_error, orphan_adopted_message,
    orphan_method_error, pkg_changed_reason, snapshot_method_ids, split_combo, sync_targets, write_index_methods,
)
from .recipe_links import (
    CompileScope, LinkEnv, LinkTarget, RecipeLink, link_targets, plan_package_message, side_name,
)
from .rig_service import RigRecord, RigService, rig_json_path

if TYPE_CHECKING:   # project_service가 이 모듈을 실행 시 쓰지 않게(연결은 recipe_links 경유)
    from .project_service import ProjectService

_log = logging.getLogger(__name__)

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


def method_path(method_id: str) -> str:
    return f"{recipe_dir(method_id)}/method.json"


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


def load_recipe(files: ProjectFiles, recipe_id: str, recipe_hash_: str, *, check_files: bool = True) -> RigRecipe:
    """확정 스냅샷 판독 + §1.3-5 검사. 없음 → NOT_FOUND, 재해시·파일 sha 불일치 → HASH_MISMATCH.
    check_files=False면 recipe.json(확정 목록 sha·재해시)만 보고 rig_fixed.k·model.k sha는 건너뛴다(조합 상태 표시용)."""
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
    if r.method_id and _combo_of(r.method_id, r.package.package_id) != recipe_id:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 조합 ID 불일치: {recipe_id} ≠ "
                                                   f"{r.method_id}--{r.package.package_id}")
    if not check_files:
        return r
    files.read_bytes(f"{base}/rig_fixed.k", r.rig_fixed_sha256)       # 불일치 → HASH_MISMATCH
    if r.model_sha256:
        files.read_bytes(f"{base}/model.k", r.model_sha256)
    return r


def _combo_of(method_id: str, package_id: str) -> str | None:
    try:
        return combo_id(method_id, package_id)
    except MatfitError:
        return None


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
                if not r.method_id:     # 조합 확정본은 조합 검사(check_combo_compile)가 한 번만 알린다(단계 18)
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
        """S9: 연결 레시피와 같은 rig·CHIT 사양으로 그 패키지 레시피를 확정해 연결한다. 연결이 조합 확정본(method_id
        있음)이면 그 rig·CHIT 사양(r0)과 방법의 요청 ID 기저(방법이 없으면 IdPlan() = 자동)로 그 PKG 조합을 확정
        (`confirm_combo(m, pkg, source=…)`, 단계 18), 아니면 예전처럼 파생·확정(`derive_for_package`, ID 기저 자동).
        r0의 확정 ID(겹침으로 옮겨진 기저일 수 있다)를 요청으로 넘기지 않으므로 방법 ID 기저가 자동이면 둘의 해시는 같다."""
        svc: RigRecipeService = service  # type: ignore[assignment]
        r0 = svc.confirmed(case.test_recipe_id, case.test_recipe_hash)  # type: ignore[arg-type]
        if r0.method_id:
            if r0.package.package_id == package_id and not svc.package_changed(r0):
                r = r0
            else:
                m = svc._method_or_none(r0.method_id)  # noqa: SLF001 - 같은 모듈
                src = RigMethod(r0.method_id, r0.rig, r0.chit, m.ids if m is not None else IdPlan())
                r = svc.confirm_combo(r0.method_id, package_id, source=src)
        else:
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
    kind = "rig"            # 연결 종류(조합 표·ComboStatus.kind)

    def __init__(self, files: ProjectFiles, rigs: RigService, io: RigKeywordIO, projects: "ProjectService") -> None:
        self._files = files
        self._rigs = rigs
        self._io = io
        self._projects = projects
        self.last_unmatched: tuple[str, ...] = ()   # 마지막 연결(link_confirmed): 그 방향 확정 레시피가 없어 남은 미연결 케이스
        self._run_usage: Callable[[str], Sequence[str]] | None = None
        self._migration = MigrationCache(files)     # v1 변환 기록(단계 18 D3, 한 번 읽기)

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
        시험 레시피(방법) 폴더(method.json)나 조합 확정본(method_id 있음) 폴더면 INVALID_STATE(지우지 않음,
        방법은 `delete_method`, 조합은 적용 PKG에서 뺀다).
        반환 = 지우기 전 요약(확정본 수·초안 여부)."""
        _check_id(recipe_id)
        self._check_legacy_target(recipe_id, "삭제")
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
            self._files.write_json_atomic(INDEX_FILE, index_payload(self._files, INDEX_FILE, sorted(ids)),
                                          kind="rig_recipe_index")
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
        """예전 레시피 초안 저장. 시험 레시피(방법) 폴더(method.json)나 조합 확정본 폴더면 INVALID_STATE.
        동적 μd가 정적 μs와 같으면 비움(None)으로 저장한다(`normalized_friction`, 단계 18 D2)."""
        self._check_legacy_target(draft.recipe_id, "초안 저장")
        draft = replace(draft, chit=normalized_friction(draft.chit))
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
        """초안 → 불변 스냅샷. 검사 실패 → MESH_INVALID(issues). 같은 해시 폴더가 있으면 쓰지 않고 그것을 반환.
        시험 레시피(방법) 폴더(method.json)나 조합 확정본 폴더면 INVALID_STATE."""
        _check_id(recipe_id)
        self._check_legacy_target(recipe_id, "확정")
        return self._confirm(self.draft(recipe_id), "")

    def _confirm(self, draft: RigRecipeDraft, method_id: str) -> RigRecipe:
        """초안(예전 레시피 또는 조합 초안) → 불변 스냅샷 `test_recipes/<draft.recipe_id>/<h12>/`. method_id = 조합의
        방법 ID(예전 레시피는 "" — 저장에서 빠져 바이트 그대로). 같은 해시 폴더가 있으면 쓰지 않고 그것을 반환.
        동적 μd = 정적 μs는 비움(None)으로 확정한다(저장 경로와 같은 정규화, 단계 18 D2)."""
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
            return load_recipe(self._files, recipe_id, h)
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

    # -------------------------------------------------------------- 시험 레시피(방법)·조합(단계 18 D1)

    def methods(self) -> tuple[str, ...]:
        """CHIT 시험 레시피(방법) ID(정렬)."""
        return tuple(index_methods(self._files, INDEX_FILE))

    def method(self, method_id: str) -> RigMethod:
        """방법 판독. 없으면 NOT_FOUND, 형식 오류·폴더와 다른 ID → INVALID_INPUT."""
        check_method_id(method_id)
        rel = method_path(method_id)
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"CHIT 시험 레시피(방법) 없음: {method_id}")
        m: RigMethod = decode(RigMethod, self._files.read_json(rel))
        if m.method_id != method_id:
            raise _invalid(f"시험 레시피 파일의 ID {m.method_id!r}가 폴더 {method_id}와 다르다", "method_id")
        return m

    def new_method(self, method_id: str, rig_id: str, load_type: LoadType, side: Side,
                   applies_to: Sequence[str] = ()) -> RigMethod:
        """rig의 현재 역할·인터페이스와 replace 파트 bbox에서 새 방법(쓰기 없음, 저장은 save_method).
        같은 ID의 예전 레시피·방법이 있으면 INVALID_INPUT(목록에 없는 method.json만 남았어도 그 폴더를 밝혀 거절)."""
        check_method_id(method_id)
        self._check_free_id(method_id)
        if load_type not in ("compression", "bending"):
            raise _invalid(f"하중 종류(load_type) 오류: {load_type!r}", "load_type")
        if side not in ("front", "rear"):
            raise _invalid(f"방향(side) 오류: {side!r}", "side")
        rec = self._rigs.get(rig_id)
        applies = check_applies_to(RIG_LINK, self._projects.load(), method_id, (), applies_to)
        chit = default_spec(rec.model.parts, rec.config, load_type, side, rec.model.materials)
        chit = replace(chit, mesh=NEW_DRAFT_MESH)       # 새 방법: 팁 곡면 매끄러운 메쉬 기본값
        return RigMethod(method_id, rec.config, chit, applies_to=applies)

    def save_method(self, method: RigMethod) -> ArtifactRef:
        """방법 저장(확정본·해시는 그대로). rig·역할·ID 기저 오류 → INVALID_INPUT(issues), 같은 ID의 예전 레시피가 있으면
        거절. 적용 PKG는 `set_applies_to`와 같은 규칙(빼는 PKG에 케이스가 있으면 거절, 조합 폴더에 예전 레시피가 있으면
        INVALID_STATE). 목록에 없는 method.json(고아)이 있으면 그 적용 PKG를 기준으로 검사하고 목록에 넣는다(경고 로그).
        동적 μd가 정적 μs와 같으면 비움(None)으로 저장한다(단계 18 D2)."""
        mid = method.method_id
        check_method_id(mid)
        method = replace(method, chit=normalized_friction(method.chit))
        if self._legacy_exists(mid):
            raise _invalid(f"같은 ID의 예전 시험 레시피가 있다: {mid} — 다른 ID를 쓰세요", "method_id")
        _rec, _pkg, issues = self._issues(method.rig, None, method.chit, method.ids)
        if issues:
            raise _invalid(f"시험 레시피 {mid} 검사 실패 ({len(issues)}건): {issues[0].message}", issues=issues)
        orphan = self._orphan(mid)
        old = self._orphan_or_none(mid) if orphan else self._method_or_none(mid)
        applies = check_applies_to(RIG_LINK, self._projects.load(), mid,
                                   old.applies_to if old is not None else (), method.applies_to)
        for p in applies:
            self._check_combo_folder(combo_id(mid, p), f"applies_to.{p}")
        ref = self._files.write_json_atomic(method_path(mid), replace(method, applies_to=applies), kind="rig_method")
        if mid not in self.methods():
            write_index_methods(self._files, INDEX_FILE, (*self.methods(), mid), "rig_recipe_index")
            if orphan:
                _log.warning(orphan_adopted_message(recipe_dir(mid), mid))
        return ref

    def copy_method(self, method_id: str, new_id: str | None = None) -> RigMethod:
        """방법 복사본 저장(조건 추가): ID 기본 `<m>_tN`(N = 2부터 비어 있는 번호). 40자를 넘으면 INVALID_INPUT,
        이미 있는 ID도 INVALID_INPUT."""
        src = self.method(method_id)
        if new_id is None:
            n = 2
            while self._id_taken(f"{method_id}_t{n}"):
                n += 1
            new_id = f"{method_id}_t{n}"
        check_method_id(new_id)
        self._check_free_id(new_id)
        copy = replace(src, method_id=new_id)
        self.save_method(copy)
        return self.method(new_id)

    def delete_method(self, method_id: str) -> RigMethod:
        """방법 삭제(방법 폴더와 목록의 그 ID만, 조합 확정본은 그대로). 그 조합에 연결됐거나 그 조건을 쓰는 케이스가
        있으면 INVALID_INPUT(케이스 목록), 그 조합 확정본을 쓰는 끝나지 않은 실행이 있으면 INVALID_INPUT(실행 목록)."""
        m = self.method(method_id)
        cases = method_cases(RIG_LINK, self._projects.load(), method_id)
        if cases:
            raise _invalid(f"시험 레시피 {method_id}에 연결됐거나 그 조건을 쓰는 케이스가 있어 삭제할 수 없다: "
                           f"{', '.join(cases)} — '3. 시험 케이스·데이터'에서 그 케이스를 정리한 뒤 지운다", "method_id")
        combos = [rid for rid in self._index() if (split_combo(rid) or ("",))[0] == method_id]
        runs = tuple(dict.fromkeys(r for rid in combos for r in (self._run_usage(rid) if self._run_usage else ())))
        if runs:
            raise _invalid(f"시험 레시피 {method_id}의 조합을 쓰는 끝나지 않은 실행이 있어 삭제할 수 없다: "
                           f"{', '.join(runs)} — '5. 실행·진행 상황'에서 그 실행이 끝나거나 취소된 뒤 지운다", "method_id")
        if self._legacy_exists(method_id):
            raise _invalid(f"시험 레시피 {method_id} 폴더에 같은 ID의 예전 레시피가 있어 지우지 않았다", "method_id")
        self._files.remove_dir(recipe_dir(method_id), RECIPES_DIR)
        write_index_methods(self._files, INDEX_FILE, [x for x in self.methods() if x != method_id], "rig_recipe_index")
        return m

    def applies_to(self, method_id: str) -> tuple[str, ...]:
        return self.method(method_id).applies_to

    def set_applies_to(self, method_id: str, package_ids: Sequence[str]) -> tuple[str, ...]:
        """적용 PKG 바꾸기(`check_applies_to`: PKG 존재·조합 ID, 중복 제거·순서 유지, 빼는 PKG의 케이스 거절).
        해시·확정본은 그대로."""
        m = self.method(method_id)
        clean = check_applies_to(RIG_LINK, self._projects.load(), method_id, m.applies_to, package_ids)
        for p in clean:
            self._check_combo_folder(combo_id(method_id, p), f"applies_to.{p}")
        if clean != m.applies_to:
            self._files.write_json_atomic(method_path(method_id), replace(m, applies_to=clean), kind="rig_method")
        return clean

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
        project = self._projects.load()
        for p in m.applies_to:
            pkg = project.package(p)
            if pkg is None:
                out.append(Issue(ErrorCode.INVALID_INPUT, f"applies_to.{p}", f"알 수 없는 패키지: {p}"))
                continue
            try:
                combo_id(method_id, p)
            except MatfitError as e:
                out.append(Issue(e.code, f"applies_to.{p}", e.message))
            out += [replace(i, path=f"applies_to.{p}.{i.path}", message=f"PKG {p}: {i.message}")
                    for i in validate_chit(m.chit, pkg) if i.path != FRICTION_PATH]   # 마찰은 위에서 한 번
        return tuple(out)

    def combo_status(self, method_id: str, package_id: str) -> ComboStatus:
        """조합 상태: 최신 확정본부터, PKG 형상 같음 ∧ CHIT 사양·시험기 설정 같음 ∧ 방법 ID 기저의 0이 아닌 칸 = 확정본
        ID ∧ 지금 시험기 설정 변경 없음(`rig_config_change`)을 모두 만족하는 확정본이 있으면 확정. 없으면 최신 확정본에
        같은 순서로 사유를 단다(재확정 필요). 확정본이 없으면 미확정."""
        m = self.method(method_id)
        rid = combo_id(method_id, package_id)
        hs = confirmed_hashes(self._files, rid)
        project = self._projects.load()
        cases = combo_cases(RIG_LINK, project, method_id, package_id)

        def status(state: str, reason: str, h: str | None) -> ComboStatus:
            return ComboStatus(self.kind, method_id, package_id, rid, state, reason, h, cases)  # type: ignore[arg-type]

        conflict = self._combo_conflict(rid)
        if conflict is not None:            # 예전 레시피 폴더와 겹침: 그 확정본은 조합이 아니다
            return status("미확정", conflict.message, None)
        record = self._migration.get() if not hs else None
        if record is not None and rid in record.combos:     # v1 변환 직후(단계 18 D3 §4.7): 확정본 없음 → 재확정 필요
            return status("재확정 필요", reconfirm_reason(record.combos[rid]), None)
        pkg = project.package(package_id)
        if pkg is None:
            return status("재확정 필요" if hs else "미확정", f"알 수 없는 패키지: {package_id}", hs[-1] if hs else None)
        if not hs:
            return status("미확정", "", None)
        pgh = package_geometry_hash(pkg)
        cur = self.current_rig_config(m.rig.rig_id)
        first: str | None = None
        for h in reversed(hs):
            try:
                rec = load_recipe(self._files, rid, h, check_files=False)   # 표시용: recipe.json만(파일 sha는 컴파일 검사)
            except MatfitError as e:
                first = first or f"확정본 {h[:8]}을 읽을 수 없다: {e.message}"
                continue
            why = _combo_mismatch(m, package_id, pgh, rec, cur)
            if why is None:
                return status("확정", "", h)
            first = first or why
        return status("재확정 필요", first or method_changed_reason(method_id), hs[-1])

    def confirm_combo(self, method_id: str, package_id: str, source: RigMethod | RigRecipe | None = None) -> RigRecipe:
        """조합 확정 = `_confirm(RigRecipeDraft(combo_id, src.rig, p, src.chit, src.ids), m)`. src = source(예: S9) 또는
        방법. 방법으로 확정할 때는 2단계 CHIT 초안(`current_draft`)처럼 방법의 시험기 설정 사본을 지금 시험기 설정으로
        갱신해 확정하고, 바뀌었으면 확정 뒤 방법을 저장한다(시험기·지그 변수를 고친 뒤 재확정 = 새 확정본). 갱신할 수
        없으면(시험기 없음 등) 그 오류(사유 포함). 조합 폴더에 예전 레시피가 있으면 INVALID_STATE. 검사 실패 →
        INVALID_INPUT / MESH_INVALID. 같은 해시면 쓰지 않는다."""
        rid = combo_id(method_id, package_id)
        if source is not None:
            self._check_combo_folder(rid, f"combos.{rid}")
            return self._confirm(RigRecipeDraft(rid, source.rig, package_id, source.chit, source.ids), method_id)
        stored = self.method(method_id)
        self._check_combo_folder(rid, f"combos.{rid}")
        src: RigMethod | None = None
        try:
            src = self._current(stored)
            recipe = self._confirm(RigRecipeDraft(rid, src.rig, package_id, src.chit, src.ids), method_id)
        except MatfitError as e:
            if src is None or src.rig == stored.rig:    # 갱신 못 함(그 오류에 사유가 있다)·갱신 없음: 그대로
                raise
            msg = (f"{rig_refresh_reason(src.rig, stored.rig)} — 지금 시험기 설정으로 조합 {rid}를 확정할 수 없다: "
                   f"{e.message}")
            raise MatfitError(e.code, msg, issues=e.issues or (Issue(e.code, "rig", msg),)) from e
        if src != stored:
            self._files.write_json_atomic(method_path(method_id), src, kind="rig_method")
        return recipe

    def generate_combo(self, method_id: str, package_id: str) -> ChitPreview:
        """조합 미리보기(쓰기 없음): 확정과 같은 조합 초안(지금 시험기 설정으로 갱신한 방법)으로 `generate`."""
        m = self._current(self.method(method_id))
        return self.generate(RigRecipeDraft(combo_id(method_id, package_id), m.rig, package_id, m.chit, m.ids))

    def sync_cases(self, method_id: str, package_id: str) -> tuple[str, ...]:
        """CHIT 케이스에는 조건 사본 칸이 없다(방향은 연결 때 확정본 side로 맞춘다): 쓰는 것 없음."""
        self.method(method_id)
        combo_id(method_id, package_id)
        return ()

    def autolink_combo(self, snapshot: RigRecipe) -> tuple[str, ...]:
        """조합 확정본에 자동 연결: 조건 = m이고 시편 PKG가 p이며 미연결이거나 같은 조합에 연결된 CHIT 케이스를
        `link_recipe`로 연결한다(방향은 확정본 side, 이미 그 확정본이면 건너뜀). 다른 조합·레시피에 연결된 케이스는
        건드리지 않는다. 확정본 PKG 형상이 지금과 다르면 아무것도 하지 않는다."""
        if snapshot is None or not snapshot.method_id:
            return ()
        method_id, package_id = snapshot.method_id, snapshot.package.package_id
        if split_combo(snapshot.recipe_id) != (method_id, package_id) or self.package_changed(snapshot):
            return ()
        project = self._projects.load()
        ids = [c.case_id for c in sync_targets(RIG_LINK, project, method_id, package_id)
               if c.condition_id == method_id and RIG_LINK.linked(c) != (snapshot.recipe_id, snapshot.recipe_hash)]
        if ids:
            self._projects.link_recipe(RIG_LINK.kind, ids, snapshot.recipe_id, snapshot.recipe_hash)
        return tuple(ids)

    def case_for_condition(self, condition_id: str, case_id: str, specimen_id: str) -> CaseSpec:
        """방법(조건 1개 = 방법 1개)의 새 CHIT 케이스(저장 안 함): 방향 = 방법 side, 시험 종류 기본 지그·하중, 미연결."""
        if condition_key(condition_id) is not None:
            raise _invalid(f"CHIT 조건 ID는 시험 레시피 ID 그대로다: {condition_id!r}", "condition_id")
        m = self.method(condition_id)
        kind = next((k for k in TEST_KINDS.all() if k.recipe_link == RIG_LINK.kind and not k.legacy), None)
        if kind is None:
            raise MatfitError(ErrorCode.NOT_FOUND, "시험기(CHIT) 시험 종류가 등록되지 않았다")
        side = m.chit.side
        return CaseSpec(case_id, specimen_id, kind.test_id, kind.default_jig, side, None, "fit",
                        tuple(kind.load_defaults), condition_id=m.method_id)

    def _method_or_none(self, method_id: str) -> RigMethod | None:
        try:
            return self.method(method_id)
        except MatfitError as e:
            if e.code == ErrorCode.NOT_FOUND:
                return None
            raise

    def _orphan(self, method_id: str) -> bool:
        """목록(index.json `methods`)에 없는 method.json이 있는가(method.json을 쓴 뒤 목록을 쓰기 전에 멈춘 경우)."""
        return self._files.exists(method_path(method_id)) and method_id not in self.methods()

    def _orphan_or_none(self, method_id: str) -> RigMethod | None:
        """고아 method.json 판독(읽을 수 없거나 폴더와 ID가 다르면 None — 저장이 덮어쓴다)."""
        try:
            return self.method(method_id)
        except (MatfitError, ValueError, OSError):
            return None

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

    def _combo_records(self, rid: str) -> tuple[bool, bool]:
        """조합 폴더 확정본 중 (method_id가 있는 것이 있나, 없는 것(예전 레시피)이 있나)."""
        return snapshot_method_ids(self._files, (f"{snapshot_dir(rid, h)}/recipe.json"
                                                 for h in confirmed_hashes(self._files, rid)))

    def _combo_conflict(self, rid: str, path: str = "method_id") -> MatfitError | None:
        """조합 폴더 `test_recipes/<m>--<p>/`에 예전 레시피(S9 파생 `x--p`, 40자로 잘린 옛 ID)의 초안이나 method_id 없는
        확정본이 있으면 INVALID_STATE 오류, 없으면 None."""
        if self._files.exists(draft_path(rid)):
            return combo_folder_error(recipe_dir(rid), rid, "초안(draft.json)", path)
        if self._combo_records(rid)[1]:
            return combo_folder_error(recipe_dir(rid), rid, "확정본(method_id 없음)", path)
        return None

    def _check_combo_folder(self, rid: str, path: str = "method_id") -> None:
        err = self._combo_conflict(rid, path)
        if err is not None:
            raise err

    def _check_legacy_target(self, recipe_id: str, action: str) -> None:
        """예전 레시피 API(초안 저장·확정·삭제)가 방법 폴더(method.json)나 조합 확정본 폴더를 쓰거나 지우려 하면
        INVALID_STATE."""
        if self._files.exists(method_path(recipe_id)):
            raise method_folder_error(recipe_dir(recipe_id), recipe_id, action)
        if split_combo(recipe_id) is not None and self._combo_records(recipe_id)[0]:
            raise method_folder_error(recipe_dir(recipe_id), recipe_id, action, combo=True)

    def _legacy_exists(self, recipe_id: str) -> bool:
        """같은 ID의 예전(v1) 시험 레시피(초안·확정본·목록)가 있는가."""
        return (self._files.exists(draft_path(recipe_id)) or self._files.exists(confirmed_index_path(recipe_id))
                or recipe_id in self._index())

    def _id_taken(self, recipe_id: str) -> bool:
        return self._legacy_exists(recipe_id) or self._files.exists(method_path(recipe_id))

    def _check_free_id(self, method_id: str) -> None:
        if self._orphan(method_id) and not self._legacy_exists(method_id):
            raise orphan_method_error(recipe_dir(method_id), method_id)
        if self._id_taken(method_id):
            raise _invalid(f"이미 있는 시험 레시피 ID: {method_id}", "method_id")

    # -------------------------------------------------------------- 내부

    def _package(self, package_id: str) -> PackageSpec:
        pkg = self._projects.load().package(package_id)
        if pkg is None:
            raise _invalid(f"알 수 없는 패키지: {package_id}", "package_id")
        return pkg

    def _check(self, draft: RigRecipeDraft) -> tuple[RigRecord, PackageSpec]:
        """초안 검사(validate_chit + 역할·rig·패키지). 오류 → INVALID_INPUT(issues)."""
        _check_id(draft.recipe_id)
        rec, pkg, issues = self._issues(draft.rig, draft.package_id, draft.chit, draft.ids)
        if issues:
            raise _invalid(f"시험 레시피 초안 {draft.recipe_id} 검사 실패 ({len(issues)}건): {issues[0].message}",
                           issues=issues)
        assert pkg is not None
        return rec, pkg

    def _issues(self, cfg: RigConfig, package_id: str | None, chit: Any,
                ids: IdPlan) -> tuple[RigRecord, PackageSpec | None, list[Issue]]:
        """초안·방법 검사 오류(역할·rig → 패키지·validate_chit → ID 기저 순). package_id None = PKG 검사 생략(방법).
        rig가 없으면 NOT_FOUND."""
        rec = self._rigs.get(cfg.rig_id)
        issues: list[Issue] = []

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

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
            self._files.write_json_atomic(INDEX_FILE, index_payload(self._files, INDEX_FILE, sorted(ids)),
                                          kind="rig_recipe_index")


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
