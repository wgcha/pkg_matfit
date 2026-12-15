"""굽힘(3점·4점) 시험 레시피: [모델 생성]으로 검사한 조건을 불변 스냅샷으로 확정·로드 (단계 13, 계약 stage13-bend-recipe.md).

CHIT(단계 8)와 같은 흐름이지만 시험기 .k가 없어 훨씬 작다. 굽힘 모델은 manifest 조건으로 결정적으로 만들어지므로
확정은 "고정·검증" 역할만 한다(ModelBuilder 변경 없음).

저장 배치(프로젝트 루트 기준, CHIT `test_recipes/`와 분리):
- `bend_recipes/index.json` — `{"recipes": [recipe_id…]}`(정렬)
- `bend_recipes/<id>/confirmed.json` — `{"confirmed": [{"recipe_hash", "recipe_sha256"}…]}`(확정 순서, 끝 = 최신)
- `bend_recipes/<id>/<hash[:12]>/recipe.json` — `BendRecipe`. 쓰기 1회, 같은 해시 재확정은 쓰지 않는다.
"""
from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import setup_warnings, validate_setup
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.specimens import CaseSpec

from ._codec import decode
from .ports import ProjectFiles
from .recipe_links import CompileScope, LinkEnv, RecipeLink, plan_package_message, side_name
from .registry import Registry

# 다단 블록 PKG(블록 2개 이상) 굽힘 케이스 경고(단계 16 §6)
BLOCK_BEND_WARNING = "블록 적층 PKG: 보 이론 굽힘 응력(3FL/2bh²)은 근사 — 하중-변위로 비교 권장"

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.geometry import PackageSpec
    from ap_pkg_matfit.domain.mesh import MeshSpec

    from .project_service import ProjectService
    from .run_service import RunService

BEND_RECIPES_DIR = "bend_recipes"
INDEX_FILE = f"{BEND_RECIPES_DIR}/index.json"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class BendCondition:
    """확정 당시 케이스 조건(표시용) + 시험 설정 해시(case_id 제외 = 해시 입력)."""
    case_id: str
    test_id: str
    setup_hash: str
    jig_profile_id: str
    jig_overrides: tuple[tuple[str, float], ...]
    orientation: str
    bend_line: str
    span_offset_mm: float
    load: tuple[tuple[str, float], ...]
    mesh_fingerprint: str


@dataclass(frozen=True, slots=True)
class BendRecipe:
    recipe_id: str
    recipe_hash: str
    package_id: str
    package_geometry_hash: str
    mesh_spec_hash: str
    conditions: tuple[BendCondition, ...]       # case_id 정렬


def bend_recipe_hash(package_geometry_hash_: str, mesh_spec_hash: str, setup_hashes: Sequence[str]) -> str:
    """해시 입력 = 패키지 형상·메쉬 스펙·시험 설정(중복 제거·정렬). recipe_id·case_id·메쉬 지문은 넣지 않는다."""
    return content_hash({"package_geometry_hash": package_geometry_hash_, "mesh_spec_hash": mesh_spec_hash,
                         "setups": sorted(set(setup_hashes))})


def setup_hash(registry: Registry, case: CaseSpec) -> str:
    """케이스 → 시험 설정(TestSetup) 해시. 지그·안착 조건·재질이 같으면 같다.

    하중(속도·종료 시간)과 그에 따라 정해지는 출력 간격은 넣지 않는다: 케이스별 하중 조건이라 바꿔도 재확정이
    필요 없다(CHIT와 같은 규칙, 2. 모델 하중 탭 안내와 일치)."""
    from ap_pkg_matfit.domain.tests import ChannelRequest, LoadSpec, OutputRequest

    setup = registry.get("test", case.test_id).setup(case)  # type: ignore[attr-defined]
    neutral = dataclasses.replace(
        setup, case_id="", load=LoadSpec(setup.load.kind, 0.0, 0.0, None),
        output_request=OutputRequest(tuple(ChannelRequest(ch.name, 0.0) for ch in setup.output_request.channels)))
    return content_hash(neutral)


def legacy_setup_hash(registry: Registry, case: CaseSpec) -> str:
    """하중을 넣던 예전 설정 해시. 예전에 확정한 레시피를 하중만 바뀐 경우에도 유효로 보기 위한 호환 검사용."""
    setup = registry.get("test", case.test_id).setup(case)  # type: ignore[attr-defined]
    return content_hash(dataclasses.replace(setup, case_id=""))


def _setup_matches(registry: Registry, recipe: "BendRecipe", case: CaseSpec) -> bool:
    """케이스 설정이 확정 조건 중 하나와 같은가(하중 제외). 예전 해시(하중 포함)로 확정한 조건은
    그 조건의 하중을 케이스에 넣어 예전 방식으로 다시 계산해 비교한다."""
    stored = {c.setup_hash for c in recipe.conditions}
    if setup_hash(registry, case) in stored:
        return True
    for cond in recipe.conditions:
        if cond.test_id != case.test_id:
            continue
        try:
            if legacy_setup_hash(registry, dataclasses.replace(case, load=tuple(cond.load))) == cond.setup_hash:
                return True
        except MatfitError:
            continue
    return False


def mesh_spec_hash(mesh: "MeshSpec") -> str:
    return content_hash(mesh)


def recipe_dir(recipe_id: str) -> str:
    return f"{BEND_RECIPES_DIR}/{recipe_id}"


def confirmed_index_path(recipe_id: str) -> str:
    return f"{recipe_dir(recipe_id)}/confirmed.json"


def snapshot_path(recipe_id: str, recipe_hash: str) -> str:
    return f"{recipe_dir(recipe_id)}/{recipe_hash[:12]}/recipe.json"


def _invalid(msg: str, path: str = "bend_recipe") -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, path, msg),))


def check_id(recipe_id: str) -> None:
    if not isinstance(recipe_id, str) or not recipe_id.strip():
        raise _invalid("시험 레시피 ID를 입력하세요(예: bend_front_01)", "recipe_id")
    if not _ID_RE.fullmatch(recipe_id):
        raise _invalid(f"시험 레시피 ID 형식 오류: {recipe_id!r} — 영문 소문자·숫자·_·-만 쓰고, 첫 글자는 소문자나 "
                       "숫자, 64자 이내(예: bend_front_01)", "recipe_id")


def _entries(files: ProjectFiles, recipe_id: str) -> list[dict]:
    rel = confirmed_index_path(recipe_id)
    if not files.exists(rel):
        return []
    data = files.read_json(rel)
    rows = data.get("confirmed", []) if isinstance(data, Mapping) else []
    return [dict(r) for r in rows if isinstance(r, Mapping) and isinstance(r.get("recipe_hash"), str)]


def confirmed_hashes(files: ProjectFiles, recipe_id: str) -> tuple[str, ...]:
    return tuple(r["recipe_hash"] for r in _entries(files, recipe_id))


def latest_hash(files: ProjectFiles, recipe_id: str) -> str | None:
    hs = confirmed_hashes(files, recipe_id)
    return hs[-1] if hs else None


def load_bend_recipe(files: ProjectFiles, recipe_id: str, recipe_hash: str) -> BendRecipe:
    """확정 스냅샷 판독. 없음 → NOT_FOUND, 재해시·파일 sha 불일치 → HASH_MISMATCH."""
    check_id(recipe_id)
    if not isinstance(recipe_hash, str) or not _HASH_RE.fullmatch(recipe_hash):
        raise _invalid(f"시험 레시피 해시 형식 오류: {recipe_hash!r}", "recipe_hash")
    rel = snapshot_path(recipe_id, recipe_hash)
    if not files.exists(rel):
        raise MatfitError(ErrorCode.NOT_FOUND, f"확정 굽힘 시험 레시피 없음: {recipe_id}@{recipe_hash[:12]}",
                          detail=(("path", rel),))
    entry = next((e for e in _entries(files, recipe_id) if e["recipe_hash"] == recipe_hash), None)
    raw = files.read_bytes(rel, entry.get("recipe_sha256") if entry else None)
    try:
        r: BendRecipe = decode(BendRecipe, json.loads(raw))
    except (MatfitError, ValueError) as e:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"recipe.json 판독 실패(변조?): {e}") from e
    again = bend_recipe_hash(r.package_geometry_hash, r.mesh_spec_hash, [c.setup_hash for c in r.conditions])
    if again != recipe_hash or r.recipe_hash != recipe_hash or r.recipe_id != recipe_id:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"굽힘 시험 레시피 해시 불일치: {recipe_id}@{recipe_hash[:12]}")
    return r


def mismatch(registry: Registry, recipe: BendRecipe, case: CaseSpec, package: "PackageSpec | None",
             mesh: "MeshSpec | None") -> str | None:
    """케이스·패키지·메쉬 스펙이 확정 때와 다르면 사유(한국어 한 줄), 같으면 None."""
    if package is not None and package_geometry_hash(package) != recipe.package_geometry_hash:
        return f"패키지 {package.package_id} 형상이 확정 때와 다르다"
    if mesh is not None and mesh_spec_hash(mesh) != recipe.mesh_spec_hash:
        return "메쉬 설정이 확정 때와 다르다"
    try:
        same = _setup_matches(registry, recipe, case)
    except MatfitError as e:
        return e.message
    if not same:
        return "지그·위치 조건이 확정 때와 다르다"
    return None


class BendRecipeLink(RecipeLink):
    """굽힘 시험 레시피 연결(TestKind.recipe_link == "bend"). 케이스 칸 `bend_recipe_id`·`bend_recipe_hash`.
    모델은 manifest 조건으로 만들고 스냅샷은 고정·검증만 한다(`builds_model` 아님)."""

    kind = "bend"
    label = "굽힘 시험 레시피"
    case_label = "굽힘 케이스"
    id_field = "bend_recipe_id"
    hash_field = "bend_recipe_hash"

    def latest_hash(self, files: ProjectFiles, recipe_id: str) -> str | None:
        return latest_hash(files, recipe_id)

    def load(self, files: ProjectFiles, recipe_id: str, recipe_hash: str) -> BendRecipe:
        return load_bend_recipe(files, recipe_id, recipe_hash)

    def snapshot_file(self, recipe_id: str, recipe_hash: str) -> str:
        return snapshot_path(recipe_id, recipe_hash)

    def summary(self, files: ProjectFiles, recipe_id: str, recipe_hash: str, service: object | None = None) -> str:
        """조건 수와 방향(예: "2개(전면·후면)"). 읽지 못하면 "-"."""
        try:
            r = load_bend_recipe(files, recipe_id, recipe_hash)
        except MatfitError:
            return "-"
        sides = [side_name(s) for s in ("front", "rear") if any(c.orientation == s for c in r.conditions)]
        return f"{len(r.conditions)}개" + (f"({'·'.join(sides)})" if sides else "")

    def stale(self, env: LinkEnv) -> dict[str, str]:
        """확정 때와 PKG 형상이나 지그·위치 조건이 달라진 굽힘 케이스 → 사유(메쉬 설정은 컴파일 검사가 본다)."""
        assert env.registry is not None
        m = env.project
        out: dict[str, str] = {}
        for c in m.cases:
            pair = self.linked(c)
            if not self.handles(c) or pair is None:
                continue
            try:
                r = load_bend_recipe(env.files, *pair)
            except MatfitError:
                continue                    # 없음·변조는 컴파일 검사가 따로 알린다
            why = mismatch(env.registry, r, c, m.package(r.package_id), None)
            if why is not None:
                out[c.case_id] = why
        return out

    def check_compile(self, scope: CompileScope, case: CaseSpec, path: str) -> None:
        """형상(지그·span·스팬 이동)이 PKG에 맞는지 실행 전에 막고, 확정 굽힘 시험 레시피를 검사한다(단계 13).
        연결이 없으면 최적화(recipe)에서 경고만 낸다. 오류 경로 `cases.<id>.bend_recipe`."""
        reg = scope.env.registry
        assert reg is not None
        c, package, bad, warn = case, scope.package, scope.bad, scope.warn
        if package is not None:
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
        rpath = f"cases.{c.case_id}.bend_recipe"
        pair = self.linked(c)
        if pair is None:
            if scope.mode == "recipe":
                warn("bend.recipe_unlinked", f"케이스 {c.case_id}: 확정 시험 레시피에 연결되지 않았다"
                                             f"(3점굽힘 탭에서 [시험 레시피 확정] 후 연결 권장)")
            return None
        try:
            r = load_bend_recipe(scope.env.files, *pair)
        except MatfitError as e:
            bad(rpath, f"케이스 {c.case_id}: 확정 굽힘 시험 레시피를 쓸 수 없다: {e.message}", e.code)
            return None
        why = mismatch(reg, r, c, package, scope.mesh)
        if why is not None:
            msg = f"케이스 {c.case_id}: {why} — 시험 레시피 {r.recipe_id}@{r.recipe_hash[:8]} 다시 확정 필요"
            if package is not None and r.package_id != package.package_id \
                    and package_geometry_hash(package) != r.package_geometry_hash:
                msg = plan_package_message(c.case_id, r.recipe_id, r.package_id, package.package_id)   # 이슈 76
            if scope.mode == "recipe":
                bad(rpath, msg)
            else:                   # [모델 생성]은 조건을 고친 뒤 다시 확정하기 전 단계라 막지 않는다
                warn("bend.recipe_changed", msg)
        return None


BEND_LINK = BendRecipeLink()


@dataclass(frozen=True, slots=True)
class BendRecipeSummary:
    recipe_id: str
    confirmed: tuple[str, ...]
    latest_hash: str | None


class BendRecipeService:
    def __init__(self, files: ProjectFiles, registry: Registry, runs: "RunService",
                 projects: "ProjectService | None" = None) -> None:
        self._files = files
        self._registry = registry
        self._runs = runs
        self._projects = projects

    def stale(self) -> dict[str, str]:
        """확정 때와 PKG 형상이나 지그·위치 조건이 달라진 굽힘 케이스 → 사유(다시 확정 필요, `BendRecipeLink.stale`)."""
        if self._projects is None:
            return {}
        return BEND_LINK.stale(LinkEnv(self._files, self._registry, self._projects.load(), {BEND_LINK.kind: self}))

    def stale_cases(self) -> tuple[str, ...]:
        return tuple(self.stale())

    def list(self) -> tuple[BendRecipeSummary, ...]:
        out = []
        for rid in self._index():
            hs = confirmed_hashes(self._files, rid)
            if hs:
                out.append(BendRecipeSummary(rid, hs, hs[-1]))
        return tuple(out)

    def confirmed(self, recipe_id: str, recipe_hash: str | None = None) -> BendRecipe:
        h = recipe_hash if recipe_hash is not None else latest_hash(self._files, recipe_id)
        if h is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"확정된 굽힘 시험 레시피 없음: {recipe_id}")
        return load_bend_recipe(self._files, recipe_id, h)

    def confirm(self, recipe_id: str, recipe_path: str, case_ids: Sequence[str]) -> BendRecipe:
        """현재 manifest 조건으로 모델을 만들어 검사한 뒤 불변 스냅샷으로 확정한다.
        굽힘 아닌 케이스 → INVALID_INPUT, 메쉬 검사 실패 → MESH_INVALID. 같은 해시면 쓰지 않고 그것을 반환."""
        from .evaluations import ModelBuilder
        from .package_import import package_mesh_loader

        check_id(recipe_id)
        if not case_ids:
            raise _invalid("확정할 굽힘 케이스를 하나 이상 고르세요", "case_ids")
        plan = self._runs.compile_models(recipe_path, case_ids)
        cases = [c for st in plan.stages for c in st.cases]
        bad = sorted(c.case_id for c in cases if not BEND_LINK.handles(c))
        if bad:
            raise _invalid(f"굽힘 케이스가 아니어서 굽힘 시험 레시피로 확정할 수 없다: {bad}", "case_ids")
        builder = ModelBuilder(self._registry, plan.package, plan.mesh,
                               package_mesh=package_mesh_loader(self._files))
        conds = []
        for c in sorted(cases, key=lambda x: x.case_id):
            built = builder.build(c)                 # 메쉬 검사 실패 → MESH_INVALID
            conds.append(BendCondition(
                case_id=c.case_id, test_id=c.test_id, setup_hash=setup_hash(self._registry, c),
                jig_profile_id=c.jig_profile_id, jig_overrides=tuple(c.jig_overrides), orientation=c.orientation,
                bend_line=c.bend_line, span_offset_mm=float(c.span_offset_mm), load=tuple(c.load),
                mesh_fingerprint=built.fingerprint))
        pgh = package_geometry_hash(plan.package)
        msh = mesh_spec_hash(plan.mesh)
        h = bend_recipe_hash(pgh, msh, [c.setup_hash for c in conds])
        rel = snapshot_path(recipe_id, h)
        if self._files.exists(rel):
            return load_bend_recipe(self._files, recipe_id, h)
        recipe = BendRecipe(recipe_id=recipe_id, recipe_hash=h, package_id=plan.package.package_id,
                            package_geometry_hash=pgh, mesh_spec_hash=msh, conditions=tuple(conds))
        ref = self._files.write_json_atomic(rel, recipe, kind="bend_recipe")
        rows = [e for e in _entries(self._files, recipe_id) if e["recipe_hash"] != h]
        rows.append({"recipe_hash": h, "recipe_sha256": ref.sha256})
        self._files.write_json_atomic(confirmed_index_path(recipe_id), {"confirmed": rows}, kind="bend_recipe_index")
        ids = set(self._index())
        if recipe_id not in ids:
            self._files.write_json_atomic(INDEX_FILE, {"recipes": sorted(ids | {recipe_id})},
                                          kind="bend_recipe_index")
        return recipe

    def _index(self) -> list[str]:
        if not self._files.exists(INDEX_FILE):
            return []
        data = self._files.read_json(INDEX_FILE)
        rows = data.get("recipes", []) if isinstance(data, Mapping) else []
        return [r for r in rows if isinstance(r, str)]
