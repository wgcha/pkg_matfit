"""굽힘(3점·4점) 시험 레시피: [모델 생성]으로 검사한 조건을 불변 스냅샷으로 확정·로드 (단계 13, 계약 stage13-bend-recipe.md).

CHIT(단계 8)와 같은 흐름이지만 시험기 .k가 없어 훨씬 작다. 굽힘 모델은 manifest 조건으로 결정적으로 만들어지므로
확정은 "고정·검증" 역할만 한다(ModelBuilder 변경 없음).

저장 배치(프로젝트 루트 기준, CHIT `test_recipes/`와 분리):
- `bend_recipes/index.json` — `{"recipes": [recipe_id…]}`(정렬)
- `bend_recipes/<id>/confirmed.json` — `{"confirmed": [{"recipe_hash", "recipe_sha256"}…]}`(확정 순서, 끝 = 최신)
- `bend_recipes/<id>/<hash[:12]>/recipe.json` — `BendRecipe`. 쓰기 1회, 같은 해시 재확정은 쓰지 않는다.

단계 18 D1(계약 stage18-recipe-combos.md): 시험 레시피(방법) `bend_recipes/<m>/method.json` = `BendMethod`(목록
`index.json`의 `methods`)와 PKG의 N:M 조합 확정본 `bend_recipes/<m>--<p>/`(구조·해시 식은 위와 같고 `method_id`만 더함).
"""
from __future__ import annotations

import dataclasses
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.friction import friction_issues, normalize_friction
from ap_pkg_matfit.domain.geometry import (
    IMPORTED_TESTS, IMPORTED_UNSUPPORTED_MSG, setup_warnings, validate_setup,
)
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, content_hash
from ap_pkg_matfit.domain.specimens import BendLine, CaseSpec, JigMaterial
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from ._codec import decode
from .ports import ProjectFiles
from .legacy_record import MigrationCache, reconfirm_reason
from .recipe_combos import (
    CONDITION_SEP, ComboStatus, check_applies_to, check_condition_key, check_method_id, combo_cases,
    combo_folder_error, combo_id, condition_key, condition_method, index_methods, index_payload, method_cases,
    method_changed_reason, method_folder_error, orphan_adopted_message, pkg_changed_reason, snapshot_method_ids,
    split_combo, sync_targets, write_index_methods,
)
from .recipe_links import CompileScope, LinkEnv, RecipeLink, plan_package_message, side_name
from .registry import Registry

# 다단 블록 PKG(블록 2개 이상) 굽힘 케이스 경고(단계 16 §6)
BLOCK_BEND_WARNING = "블록 적층 PKG: 보 이론 굽힘 응력(3FL/2bh²)은 근사 — 하중-변위로 비교 권장"

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.geometry import PackageSpec
    from ap_pkg_matfit.domain.mesh import MeshSpec
    from ap_pkg_matfit.domain.refs import ArtifactRef

    from .evaluations import BuiltModel
    from .ports import ProfileCatalog
    from .project_service import ProjectManifest, ProjectService
    from .run_service import RunService

_log = logging.getLogger(__name__)

BEND_RECIPES_DIR = "bend_recipes"
INDEX_FILE = f"{BEND_RECIPES_DIR}/index.json"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_OMIT = {OMIT_DEFAULT: True}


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
    # 조합 확정본(단계 18)의 시험 레시피(방법) ID. recipe_id = "<method_id>--<package_id>". 해시 밖, 기본값이면 저장에서 빠진다
    method_id: str = field(default="", metadata=_OMIT)


@dataclass(frozen=True, slots=True)
class BendMethodCondition:
    """굽힘 시험 레시피(방법)의 위치 조건 하나(케이스 condition_id = "<방법>:<key>"). 조건 단위 지그 칸(지그 프로필·
    덮어쓰기·지그 재질)은 v1 변환에서만 쓰고, None이면 방법 값이다. 기본값 칸은 저장에서 빠진다."""
    key: str
    orientation: Literal["front", "rear"]
    bend_line: BendLine = field(default="along_width", metadata=_OMIT)
    span_offset_mm: float = field(default=0.0, metadata=_OMIT)
    jig_profile_id: str | None = field(default=None, metadata=_OMIT)
    jig_overrides: tuple[tuple[str, float], ...] | None = field(default=None, metadata=_OMIT)
    support_material: JigMaterial | None = field(default=None, metadata=_OMIT)
    punch_material: JigMaterial | None = field(default=None, metadata=_OMIT)
    # 마찰(단계 18 D2): None = 방법 값
    friction_static: float | None = field(default=None, metadata=_OMIT)
    friction_dynamic: float | None = field(default=None, metadata=_OMIT)
    friction_decay: float | None = field(default=None, metadata=_OMIT)


@dataclass(frozen=True, slots=True)
class BendMethod:
    """굽힘(3점·4점) 시험 레시피(방법, 단계 18): 시험·지그·메쉬 설정·위치 조건. PKG와 따로 저장하고 `applies_to` PKG마다
    조합(`<method_id>--<PKG ID>`)으로 확정한다. 마찰(D2): 정적 μs·동적 μd(None = μs)·감쇠 DC(모두 기본값 생략)."""
    method_id: str
    test_id: str
    jig_profile_id: str
    jig_overrides: tuple[tuple[str, float], ...]
    mesh_id: str
    conditions: tuple[BendMethodCondition, ...] = ()
    applies_to: tuple[str, ...] = ()
    support_material: JigMaterial = field(default="rigid", metadata=_OMIT)
    punch_material: JigMaterial = field(default="rigid", metadata=_OMIT)
    friction_static: float = field(default=0.0, metadata=_OMIT)
    friction_dynamic: float | None = field(default=None, metadata=_OMIT)
    friction_decay: float = field(default=0.0, metadata=_OMIT)
    note: str = field(default="", metadata=_OMIT)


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


def method_path(method_id: str) -> str:
    return f"{recipe_dir(method_id)}/method.json"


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
    if r.method_id and _combo_of(r.method_id, r.package_id) != recipe_id:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"굽힘 시험 레시피 조합 ID 불일치: {recipe_id} ≠ "
                                                   f"{r.method_id}--{r.package_id}")
    return r


def _combo_of(method_id: str, package_id: str) -> str | None:
    try:
        return combo_id(method_id, package_id)
    except MatfitError:
        return None


# ---------------------------------------------------------------- 굽힘 방법 → 케이스 조건(단계 18)

def method_condition(method: BendMethod, key: str) -> BendMethodCondition:
    """방법의 조건 하나. 없으면 NOT_FOUND."""
    cond = next((c for c in method.conditions if c.key == key), None)
    if cond is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"시험 레시피 {method.method_id}에 조건 {key} 없음")
    return cond


def condition_friction(method: BendMethod, cond: BendMethodCondition) -> tuple[float, float | None, float]:
    """조건의 마찰(μs, μd(None = μs), DC): 조건 칸이 None이면 방법 값(단계 18 D2). -0.0 → 0.0, μd = μs → None
    (케이스 사본도 저장 경로와 같은 정규화)."""
    fs = method.friction_static if cond.friction_static is None else cond.friction_static
    fd = method.friction_dynamic if cond.friction_dynamic is None else cond.friction_dynamic
    dc = method.friction_decay if cond.friction_decay is None else cond.friction_decay
    return normalize_friction(float(fs) + 0.0, (None if fd is None else float(fd) + 0.0), float(dc) + 0.0)


def follow_method_friction_message(method_id: str) -> str:
    """방법 조건을 따르는 케이스의 마찰을 방법에 쓰지 못했을 때 경고 글(`BendRecipeService.follow_case_friction`)."""
    return f"이 케이스는 시험 레시피(방법) {method_id}의 조건을 따릅니다 — 마찰은 방법 값으로 덮어써질 수 있습니다"


def _own_friction(cond: BendMethodCondition) -> bool:
    return (cond.friction_static, cond.friction_dynamic, cond.friction_decay) != (None, None, None)


def case_from_condition(method: BendMethod, key: str, base: CaseSpec) -> CaseSpec:
    """방법 조건의 사본 칸(시험·지그 프로필·덮어쓰기·방향·굽힘선·스팬 이동·지그 재질·마찰)과 condition_id를 쓴 케이스.
    나머지(케이스 ID·시편·데이터·역할·하중·연결·종료 시간)는 base 그대로. 덮어쓰기는 키 정렬·float, 스팬 이동 -0.0 → 0.0."""
    cond = method_condition(method, key)
    overrides = cond.jig_overrides if cond.jig_overrides is not None else method.jig_overrides
    fs, fd, dc = condition_friction(method, cond)
    return dataclasses.replace(
        base, test_id=method.test_id, jig_profile_id=cond.jig_profile_id or method.jig_profile_id,
        jig_overrides=tuple(sorted((str(k), float(v)) for k, v in overrides)), orientation=cond.orientation,
        bend_line=cond.bend_line, span_offset_mm=float(cond.span_offset_mm) + 0.0,
        support_material=cond.support_material or method.support_material,
        punch_material=cond.punch_material or method.punch_material,
        friction_static=fs, friction_dynamic=fd, friction_decay=dc,
        condition_id=f"{method.method_id}{CONDITION_SEP}{cond.key}")


def condition_case(method: BendMethod, key: str) -> CaseSpec:
    """조건의 가상 케이스(case_id = condition_id, 하중 = 시험 종류 기본 하중): 조건 setup_hash·확정 조건에 쓴다."""
    kind = TEST_KINDS.get(method.test_id)
    load = tuple(kind.load_defaults) if kind is not None else ()
    base = CaseSpec(f"{method.method_id}{CONDITION_SEP}{key}", "", method.test_id, method.jig_profile_id,
                    "front", None, "fit", load)
    return case_from_condition(method, key, base)


def method_setup_hashes(registry: Registry, method: BendMethod) -> tuple[str, ...]:
    """방법 조건마다 setup_hash(가상 케이스). 검사 실패 → INVALID_INPUT."""
    return tuple(setup_hash(registry, condition_case(method, c.key)) for c in method.conditions)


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
            if scope.mode != "model_only":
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
                if r.method_id:     # 조합 확정본: 계획 PKG ≠ 조합 PKG는 조합 검사(check_combo_compile)가 한 번만 알린다
                    return None
                msg = plan_package_message(c.case_id, r.recipe_id, r.package_id, package.package_id)   # 이슈 76
            if scope.mode != "model_only":      # 최적화(recipe)·가상검증(verify)은 막는다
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
    kind = "bend"           # 연결 종류(조합 표·ComboStatus.kind)

    def __init__(self, files: ProjectFiles, registry: Registry, runs: "RunService",
                 projects: "ProjectService | None" = None, catalog: "ProfileCatalog | None" = None) -> None:
        self._files = files
        self._registry = registry
        self._runs = runs
        self._projects = projects
        self._catalog = catalog         # 방법 메쉬 설정(mesh_id) 조회 — 조합 상태·확정(단계 18)
        self._migration = MigrationCache(files)     # v1 변환 기록(단계 18 D3, 한 번 읽기)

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
        굽힘 아닌 케이스 → INVALID_INPUT, 메쉬 검사 실패 → MESH_INVALID. 같은 해시면 쓰지 않고 그것을 반환.
        시험 레시피(방법) 폴더(method.json)나 조합 확정본 폴더면 INVALID_STATE."""
        check_id(recipe_id)
        if self._files.exists(method_path(recipe_id)):
            raise method_folder_error(recipe_dir(recipe_id), recipe_id, "확정")
        if split_combo(recipe_id) is not None and self._combo_records(recipe_id)[0]:
            raise method_folder_error(recipe_dir(recipe_id), recipe_id, "확정", combo=True)
        if not case_ids:
            raise _invalid("확정할 굽힘 케이스를 하나 이상 고르세요", "case_ids")
        plan = self._runs.compile_models(recipe_path, case_ids)
        cases = [c for st in plan.stages for c in st.cases]
        bad = sorted(c.case_id for c in cases if not BEND_LINK.handles(c))
        if bad:
            raise _invalid(f"굽힘 케이스가 아니어서 굽힘 시험 레시피로 확정할 수 없다: {bad}", "case_ids")
        conds = self._conditions(cases, plan.package, plan.mesh)
        pgh = package_geometry_hash(plan.package)
        msh = mesh_spec_hash(plan.mesh)
        h = bend_recipe_hash(pgh, msh, [c.setup_hash for c in conds])
        return self._write(recipe_id, BendRecipe(recipe_id=recipe_id, recipe_hash=h, package_id=plan.package.package_id,
                                                 package_geometry_hash=pgh, mesh_spec_hash=msh, conditions=conds))

    def _conditions(self, cases: Sequence[CaseSpec], package: "PackageSpec",
                    mesh: "MeshSpec") -> tuple[BendCondition, ...]:
        """케이스(case_id 정렬)마다 모델을 만들어 검사하고 확정 조건을 만든다. 메쉬 검사 실패 → MESH_INVALID."""
        from .evaluations import ModelBuilder
        from .package_import import package_mesh_loader

        builder = ModelBuilder(self._registry, package, mesh, package_mesh=package_mesh_loader(self._files))
        conds = []
        for c in sorted(cases, key=lambda x: x.case_id):
            built = builder.build(c)                 # 메쉬 검사 실패 → MESH_INVALID
            conds.append(BendCondition(
                case_id=c.case_id, test_id=c.test_id, setup_hash=setup_hash(self._registry, c),
                jig_profile_id=c.jig_profile_id, jig_overrides=tuple(c.jig_overrides), orientation=c.orientation,
                bend_line=c.bend_line, span_offset_mm=float(c.span_offset_mm), load=tuple(c.load),
                mesh_fingerprint=built.fingerprint))
        return tuple(conds)

    def _write(self, recipe_id: str, recipe: BendRecipe) -> BendRecipe:
        """확정 스냅샷 쓰기(쓰기 1회): 같은 해시가 있으면 쓰지 않고 그것을 읽어 돌려준다. 확정 목록·목록 파일 갱신."""
        h = recipe.recipe_hash
        rel = snapshot_path(recipe_id, h)
        if self._files.exists(rel):
            return load_bend_recipe(self._files, recipe_id, h)
        ref = self._files.write_json_atomic(rel, recipe, kind="bend_recipe")
        rows = [e for e in _entries(self._files, recipe_id) if e["recipe_hash"] != h]
        rows.append({"recipe_hash": h, "recipe_sha256": ref.sha256})
        self._files.write_json_atomic(confirmed_index_path(recipe_id), {"confirmed": rows}, kind="bend_recipe_index")
        ids = set(self._index())
        if recipe_id not in ids:
            self._files.write_json_atomic(INDEX_FILE, index_payload(self._files, INDEX_FILE, sorted(ids | {recipe_id})),
                                          kind="bend_recipe_index")
        return recipe

    def _index(self) -> list[str]:
        if not self._files.exists(INDEX_FILE):
            return []
        data = self._files.read_json(INDEX_FILE)
        rows = data.get("recipes", []) if isinstance(data, Mapping) else []
        return [r for r in rows if isinstance(r, str)]

    # -------------------------------------------------------------- 시험 레시피(방법)·조합(단계 18 D1)

    def methods(self) -> tuple[str, ...]:
        """굽힘 시험 레시피(방법) ID(정렬)."""
        return tuple(index_methods(self._files, INDEX_FILE))

    def method(self, method_id: str) -> BendMethod:
        """방법 판독. 없으면 NOT_FOUND, 형식 오류·폴더와 다른 ID → INVALID_INPUT."""
        check_method_id(method_id)
        rel = method_path(method_id)
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"굽힘 시험 레시피(방법) 없음: {method_id}")
        m: BendMethod = decode(BendMethod, self._files.read_json(rel))
        if m.method_id != method_id:
            raise _invalid(f"시험 레시피 파일의 ID {m.method_id!r}가 폴더 {method_id}와 다르다", "method_id")
        return m

    def save_method(self, method: BendMethod) -> "ArtifactRef":
        """방법 저장(확정본·해시는 그대로). 구조 오류(ID·시험·조건 키·조건 검증·메쉬 설정) → INVALID_INPUT(issues),
        적용 PKG는 `set_applies_to`와 같은 규칙(빼는 PKG에 케이스가 있으면 거절, 조합 폴더에 예전 레시피 확정본이 있으면
        INVALID_STATE). 같은 ID의 예전 레시피가 있으면 거절. 목록에 없는 method.json(고아)이 있으면 그 적용 PKG를 기준으로
        검사하고 목록에 넣는다(경고 로그). 동적 μd가 정적 μs와 같으면 비움(None)으로 저장한다(단계 18 D2)."""
        mid = method.method_id
        check_method_id(mid)
        if self._files.exists(confirmed_index_path(mid)) or mid in self._index():
            raise _invalid(f"같은 ID의 예전 굽힘 시험 레시피가 있다: {mid} — 다른 ID를 쓰세요", "method_id")
        bad = [i for i in self._structure_issues(method) if i.severity == "error"]
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"시험 레시피 {mid} 검사 실패 ({len(bad)}건): "
                                                       f"{bad[0].message}", issues=tuple(bad))
        orphan = self._files.exists(method_path(mid)) and mid not in self.methods()
        old = self._orphan_or_none(mid) if orphan else self._method_or_none(mid)
        if old is not None:             # 케이스가 쓰는 조건 키는 지울 수 없다(B6, 단계 18 E)
            self._check_removed_keys(old, method)
        applies = check_applies_to(BEND_LINK, self._project(), mid,
                                   old.applies_to if old is not None else (), method.applies_to)
        for p in applies:
            self._check_combo_folder(combo_id(mid, p), f"applies_to.{p}")
        _fs, fd, _dc = normalize_friction(method.friction_static, method.friction_dynamic, method.friction_decay)
        clean = dataclasses.replace(method, applies_to=applies, friction_dynamic=fd,     # μd = μs → 비움(D2)
                                    jig_overrides=tuple(sorted((str(k), float(v)) for k, v in method.jig_overrides)))
        ref = self._files.write_json_atomic(method_path(mid), clean, kind="bend_method")
        if mid not in self.methods():
            write_index_methods(self._files, INDEX_FILE, (*self.methods(), mid), "bend_recipe_index")
            if orphan:
                _log.warning(orphan_adopted_message(recipe_dir(mid), mid))
        return ref

    def delete_method(self, method_id: str) -> BendMethod:
        """방법 삭제(방법 폴더와 목록의 그 ID만, 조합 확정본은 그대로). 그 조합에 연결됐거나 그 조건을 쓰는 케이스가
        있으면 INVALID_INPUT(케이스 목록). 굽힘 확정본은 실행 계획에 실리지 않아(모델 = 케이스 조건) 실행 검사는 없다."""
        m = self.method(method_id)
        cases = method_cases(BEND_LINK, self._project(), method_id)
        if cases:
            raise _invalid(f"시험 레시피 {method_id}에 연결됐거나 그 조건을 쓰는 케이스가 있어 삭제할 수 없다: "
                           f"{', '.join(cases)} — '3. 시험 케이스·데이터'에서 그 케이스를 정리한 뒤 지운다", "method_id")
        if self._files.exists(confirmed_index_path(method_id)):
            raise _invalid(f"시험 레시피 {method_id} 폴더에 같은 ID의 예전 확정본이 있어 지우지 않았다", "method_id")
        self._files.remove_dir(recipe_dir(method_id), BEND_RECIPES_DIR)
        write_index_methods(self._files, INDEX_FILE, [x for x in self.methods() if x != method_id],
                            "bend_recipe_index")
        return m

    def applies_to(self, method_id: str) -> tuple[str, ...]:
        return self.method(method_id).applies_to

    def set_applies_to(self, method_id: str, package_ids: Sequence[str]) -> tuple[str, ...]:
        """적용 PKG 바꾸기(`check_applies_to`: PKG 존재·조합 ID, 중복 제거·순서 유지, 빼는 PKG의 케이스 거절).
        해시·확정본은 그대로."""
        m = self.method(method_id)
        clean = check_applies_to(BEND_LINK, self._project(), method_id, m.applies_to, package_ids)
        for p in clean:
            self._check_combo_folder(combo_id(method_id, p), f"applies_to.{p}")
        if clean != m.applies_to:
            self._files.write_json_atomic(method_path(method_id), dataclasses.replace(m, applies_to=clean),
                                          kind="bend_method")
        return clean

    def method_issues(self, method_id: str) -> tuple[Issue, ...]:
        """방법 검사(쓰기 없음): 구조(ID·시험·조건·메쉬 설정) + 적용 PKG마다 형상 검사(오류·경고). 조건이 없으면 오류."""
        m = self.method(method_id)
        issues = list(self._structure_issues(m))
        if not m.conditions:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "conditions", f"시험 레시피 {method_id}에 조건이 없다"))
        project = self._project()
        for p in m.applies_to:
            pkg = project.package(p)
            if pkg is None:
                issues.append(Issue(ErrorCode.INVALID_INPUT, f"applies_to.{p}", f"알 수 없는 패키지: {p}"))
                continue
            try:
                combo_id(method_id, p)
            except MatfitError as e:
                issues.append(Issue(e.code, f"applies_to.{p}", e.message))
            issues += self._geometry_issues(m, pkg)
        return tuple(issues)

    def combo_status(self, method_id: str, package_id: str) -> ComboStatus:
        """조합 상태(메쉬 없이): expected = bend_recipe_hash(지금 PKG 형상, 방법 메쉬 설정, 방법 조건 setup).
        expected ∈ 확정본 → 확정. 확정본은 있는데 expected가 없으면 재확정 필요(최신 확정본 PKG 형상이 다르면 PKG 사유,
        아니면 방법 조건 사유). 그 밖은 미확정. 계산할 수 없으면(조건 오류 등) 그 오류 글이 사유."""
        m = self.method(method_id)
        rid = combo_id(method_id, package_id)
        hs = confirmed_hashes(self._files, rid)
        project = self._project()
        cases = combo_cases(BEND_LINK, project, method_id, package_id)

        def status(state: str, reason: str, h: str | None) -> ComboStatus:
            return ComboStatus(self.kind, method_id, package_id, rid, state, reason, h, cases)  # type: ignore[arg-type]

        conflict = self._combo_conflict(rid)
        if conflict is not None:            # 예전 레시피 확정본과 겹침: 그 확정본은 조합이 아니다
            return status("미확정", conflict.message, None)
        record = self._migration.get() if not hs else None
        if record is not None and rid in record.combos:     # v1 변환 직후(단계 18 D3 §4.7): 확정본 없음 → 재확정 필요
            return status("재확정 필요", reconfirm_reason(record.combos[rid]), None)
        pkg = project.package(package_id)
        try:
            if pkg is None:
                raise _invalid(f"알 수 없는 패키지: {package_id}", "package_id")
            pgh = package_geometry_hash(pkg)
            expected = self._expected_hash(m, pkg)
        except MatfitError as e:
            return status("재확정 필요" if hs else "미확정", e.message, hs[-1] if hs else None)
        if expected in hs:
            return status("확정", "", expected)
        if not hs:
            return status("미확정", "", None)
        try:
            latest = load_bend_recipe(self._files, rid, hs[-1])
        except MatfitError as e:
            return status("재확정 필요", f"확정본을 읽을 수 없다: {e.message}", hs[-1])
        if latest.package_geometry_hash != pgh:
            return status("재확정 필요", pkg_changed_reason(package_id), hs[-1])
        return status("재확정 필요", method_changed_reason(method_id), hs[-1])

    def confirm_combo(self, method_id: str, package_id: str) -> BendRecipe:
        """조합 확정: 방법 조건(가상 케이스)으로 그 PKG 모델을 만들어 검사한 뒤 `<m>--<p>` 스냅샷으로 확정한다(계획을
        컴파일하지 않는다). 구조·형상 오류 → INVALID_INPUT, 메쉬 검사 실패 → MESH_INVALID. 같은 해시면 쓰지 않는다.
        조합 폴더에 예전 레시피 확정본(method_id 없음)이 있으면 INVALID_STATE."""
        m = self.method(method_id)
        rid = combo_id(method_id, package_id)
        self._check_combo_folder(rid, f"combos.{rid}")
        pkg = self._project().package(package_id)
        if pkg is None:
            raise _invalid(f"알 수 없는 패키지: {package_id}", "package_id")
        mesh = self._mesh(m.mesh_id)
        bad = [i for i in self._structure_issues(m) if i.severity == "error"]
        if not m.conditions:
            bad.append(Issue(ErrorCode.INVALID_INPUT, "conditions", f"시험 레시피 {method_id}에 조건이 없다"))
        bad += [i for i in self._geometry_issues(m, pkg) if i.severity == "error"]
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"조합 {rid} 확정 불가 ({len(bad)}건): {bad[0].message}",
                              issues=tuple(bad))
        conds = self._conditions([condition_case(m, c.key) for c in m.conditions], pkg, mesh)
        pgh = package_geometry_hash(pkg)
        msh = mesh_spec_hash(mesh)
        h = bend_recipe_hash(pgh, msh, [c.setup_hash for c in conds])
        return self._write(rid, BendRecipe(recipe_id=rid, recipe_hash=h, package_id=package_id,
                                           package_geometry_hash=pgh, mesh_spec_hash=msh, conditions=conds,
                                           method_id=method_id))

    def preview_combo(self, method_id: str, package_id: str,
                      keys: Sequence[str] | None = None) -> tuple["BuiltModel", ...]:
        """조합 미리보기(쓰기 없음): 방법 조건마다(`keys`를 주면 그 조건만, 방법 순서) 그 PKG 모델(가상 케이스).
        메쉬 검사 실패 → MESH_INVALID, 없는 조건 키 → NOT_FOUND(B5, 단계 18 E)."""
        from .evaluations import ModelBuilder
        from .package_import import package_mesh_loader

        m = self.method(method_id)
        combo_id(method_id, package_id)
        pkg = self._project().package(package_id)
        if pkg is None:
            raise _invalid(f"알 수 없는 패키지: {package_id}", "package_id")
        conds = m.conditions
        if keys is not None:
            for k in keys:
                method_condition(m, k)               # 없는 조건 → NOT_FOUND
            want = set(keys)
            conds = tuple(c for c in m.conditions if c.key in want)
        builder = ModelBuilder(self._registry, pkg, self._mesh(m.mesh_id),
                               package_mesh=package_mesh_loader(self._files))
        return tuple(builder.build(condition_case(m, c.key)) for c in conds)

    def apply_condition(self, condition_id: str, case: CaseSpec) -> CaseSpec:
        """케이스에 방법 조건 사본 칸과 condition_id를 쓴 케이스(저장 안 함, `case_from_condition`). 나머지 칸 그대로."""
        key = condition_key(condition_id)
        if key is None:
            raise _invalid(f"굽힘 조건 ID는 '<시험 레시피>:<조건>' 형식이다: {condition_id!r}", "condition_id")
        return case_from_condition(self.method(condition_method(condition_id)), key, case)

    def sync_cases(self, method_id: str, package_id: str) -> tuple[str, ...]:
        """조건 사본 쓰기: 조건의 방법이 m이고 시편 PKG가 p이며 미연결이거나 같은 조합에 연결된 굽힘 케이스에 방법
        조건(`case_from_condition`)을 쓴다. 바뀐 케이스를 돌려준다(방법에 없는 조건 키의 케이스는 건너뛴다)."""
        if self._projects is None:
            return ()
        m = self.method(method_id)
        keys = {c.key for c in m.conditions}
        changed = []
        for c in sync_targets(BEND_LINK, self._projects.load(), method_id, package_id):
            key = condition_key(c.condition_id or "")
            if key is None or key not in keys:
                continue
            new = case_from_condition(m, key, c)
            if new != c:
                self._projects.update_case(new)
                changed.append(c.case_id)
        return tuple(changed)

    def autolink_combo(self, snapshot: BendRecipe) -> tuple[str, ...]:
        """조합 확정본에 자동 연결: 조건의 방법이 m이고 시편 PKG가 p이며 미연결이거나 같은 조합에 연결된 굽힘 케이스 중
        setup_hash가 확정본 조건에 있는 것을 `link_recipe`로 연결한다(이미 그 확정본이면 건너뜀). 다른 조합·레시피에
        연결된 케이스는 건드리지 않는다. 확정본 PKG 형상이 지금과 다르면 아무것도 하지 않는다."""
        if self._projects is None or snapshot is None:
            return ()
        method_id = snapshot.method_id           # 조합 확정본만(판독 때 recipe_id = combo_id(method_id, package_id) 검사)
        if not method_id or split_combo(snapshot.recipe_id) != (method_id, snapshot.package_id):
            return ()
        project = self._projects.load()
        pkg = project.package(snapshot.package_id)
        if pkg is None or package_geometry_hash(pkg) != snapshot.package_geometry_hash:
            return ()
        stored = {c.setup_hash for c in snapshot.conditions}
        ids = []
        for c in sync_targets(BEND_LINK, project, method_id, snapshot.package_id):
            if BEND_LINK.linked(c) == (snapshot.recipe_id, snapshot.recipe_hash):
                continue
            try:
                ok = setup_hash(self._registry, c) in stored
            except MatfitError:
                continue
            if ok:
                ids.append(c.case_id)
        if ids:
            self._projects.link_recipe(BEND_LINK.kind, ids, snapshot.recipe_id, snapshot.recipe_hash)
        return tuple(ids)

    def follow_case_friction(self, cases: Sequence[CaseSpec], static: float, dynamic: float | None,
                             decay: float) -> tuple[tuple[str, ...], tuple[Issue, ...]]:
        """중간 굽힘 화면(케이스 지그 칸 저장, `ProjectService.set_friction`) → 방법(단계 18 D2, E에서 마찰 편집을 방법으로
        옮길 때까지): 방법 조건을 따르는 케이스(condition_id)에 적은 마찰을 그 방법에도 `save_method`로 쓴다. 조합 확정
        (`confirm_combos` → `sync_cases`)이 방법 값으로 케이스를 덮어써 사용자가 적은 값을 조용히 버리지 않게 한다.
        마찰은 방법 속성이라 그 방법의 모든 조건·적용 PKG 조합에 쓰인다(그 방법 열만 재확정 필요). 그 케이스 조건에 자기
        마찰 칸(v1 변환)이 있으면 비워 방법 값을 따르게 한다. 방법이 없거나 그 조건 키가 없으면(덮어쓸 일이 없다)·이미 같은
        값이면 쓰지 않는다. 방법을 읽거나 저장할 수 없으면 쓰지 않고 케이스마다 경고 Issue(케이스 값은 이미 저장됨).
        돌려줌: (저장한 방법 ID, 경고)."""
        fs, fd, dc = normalize_friction(float(static) + 0.0, None if dynamic is None else float(dynamic) + 0.0,
                                        float(decay) + 0.0)
        by_method: dict[str, list[CaseSpec]] = {}
        for c in cases:
            if c.condition_id and condition_key(c.condition_id) is not None:
                by_method.setdefault(condition_method(c.condition_id), []).append(c)
        saved: list[str] = []
        warns: list[Issue] = []

        def warn(mid: str, cs: Sequence[CaseSpec], why: str) -> None:
            msg = f"{follow_method_friction_message(mid)} ({why})"
            warns.extend(Issue(ErrorCode.INVALID_STATE, f"cases.{c.case_id}.friction", msg, "warning") for c in cs)

        for mid, cs in by_method.items():
            try:
                check_method_id(mid)
            except MatfitError:
                continue                # 방법 ID가 아니다: 그런 방법은 없다
            if not self._files.exists(method_path(mid)):
                continue                # 방법 없음: 조합 확정·조건 사본도 없다(덮어쓸 일이 없다)
            try:
                m = self.method(mid)
            except MatfitError as e:
                warn(mid, cs, e.message)
                continue
            keys = {condition_key(c.condition_id or "") for c in cs} & {k.key for k in m.conditions}
            if not keys:
                continue
            conds = tuple(dataclasses.replace(k, friction_static=None, friction_dynamic=None, friction_decay=None)
                          if k.key in keys and _own_friction(k) else k for k in m.conditions)
            new = dataclasses.replace(m, friction_static=fs, friction_dynamic=fd, friction_decay=dc, conditions=conds)
            if new == m:
                continue
            try:
                self.save_method(new)
            except MatfitError as e:
                warn(mid, cs, e.message)
                continue
            saved.append(mid)
        return tuple(saved), tuple(warns)

    def case_for_condition(self, condition_id: str, case_id: str, specimen_id: str) -> CaseSpec:
        """방법 조건의 새 케이스(저장 안 함): 조건 사본 칸 + 시험 종류 기본 하중, 미연결."""
        m = self.method(condition_method(condition_id))
        key = condition_key(condition_id)
        if key is None:
            raise _invalid(f"굽힘 조건 ID는 '<시험 레시피>:<조건>' 형식이다: {condition_id!r}", "condition_id")
        kind = TEST_KINDS.get(m.test_id)
        base = CaseSpec(case_id, specimen_id, m.test_id, m.jig_profile_id, method_condition(m, key).orientation, None,
                        "fit", tuple(kind.load_defaults) if kind is not None else ())
        return case_from_condition(m, key, base)

    # -------------------------------------------------------------- 내부(방법)

    def _project(self) -> "ProjectManifest":
        if self._projects is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "프로젝트 서비스가 연결되지 않았다(내부 배선 오류)")
        return self._projects.load()

    def _mesh(self, mesh_id: str) -> "MeshSpec":
        if self._catalog is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "프로필 카탈로그가 연결되지 않아 메쉬 설정을 읽을 수 없다(내부 배선 오류)")
        return self._catalog.mesh(mesh_id)

    def _method_or_none(self, method_id: str) -> BendMethod | None:
        try:
            return self.method(method_id)
        except MatfitError as e:
            if e.code == ErrorCode.NOT_FOUND:
                return None
            raise

    def _orphan_or_none(self, method_id: str) -> BendMethod | None:
        """목록에 없는 method.json(고아) 판독(읽을 수 없거나 폴더와 ID가 다르면 None — 저장이 덮어쓴다)."""
        try:
            return self.method(method_id)
        except (MatfitError, ValueError, OSError):
            return None

    def _combo_records(self, rid: str) -> tuple[bool, bool]:
        """조합 폴더 확정본 중 (method_id가 있는 것이 있나, 없는 것(예전 레시피)이 있나)."""
        return snapshot_method_ids(self._files, (snapshot_path(rid, h) for h in confirmed_hashes(self._files, rid)))

    def _combo_conflict(self, rid: str, path: str = "method_id") -> MatfitError | None:
        """조합 폴더 `bend_recipes/<m>--<p>/`에 예전 레시피(같은 ID로 확정한 옛 레시피)의 method_id 없는 확정본이 있으면
        INVALID_STATE 오류, 없으면 None."""
        if self._combo_records(rid)[1]:
            return combo_folder_error(recipe_dir(rid), rid, "확정본(method_id 없음)", path)
        return None

    def _check_combo_folder(self, rid: str, path: str = "method_id") -> None:
        err = self._combo_conflict(rid, path)
        if err is not None:
            raise err

    def _check_removed_keys(self, old: BendMethod, new: BendMethod) -> None:
        """저장할 방법에서 빠진 조건 키를 쓰는 케이스(condition_id = "<m>:<key>")가 있으면 INVALID_INPUT(케이스 목록, B6)."""
        gone = {c.key for c in old.conditions} - {c.key for c in new.conditions}
        if not gone or self._projects is None:
            return
        want = {f"{old.method_id}{CONDITION_SEP}{k}" for k in gone}
        used = [c.case_id for c in self._projects.load().cases if c.condition_id in want]
        if used:
            keys = ", ".join(sorted(gone))
            raise _invalid(f"조건 {keys}을(를) 쓰는 케이스가 있어 지울 수 없다: {', '.join(used)} — 케이스별 하중 탭에서 "
                           "그 케이스의 조건을 바꾸거나 케이스를 지운 뒤 다시", "conditions")

    def _expected_hash(self, m: BendMethod, pkg: "PackageSpec") -> str:
        return bend_recipe_hash(package_geometry_hash(pkg), mesh_spec_hash(self._mesh(m.mesh_id)),
                                method_setup_hashes(self._registry, m))

    def _structure_issues(self, m: BendMethod) -> list[Issue]:
        """PKG와 무관한 방법 검사: 시험(굽힘 연결·등록), 메쉬 설정, 조건 키(형식·중복), 조건 가상 케이스 검증."""
        issues: list[Issue] = []

        def bad(path: str, msg: str, code: ErrorCode = ErrorCode.INVALID_INPUT) -> None:
            issues.append(Issue(code, path, msg))

        kind = TEST_KINDS.get(m.test_id)
        if kind is None or kind.recipe_link != BEND_LINK.kind or m.test_id not in self._registry.refs("test"):
            bad("test_id", f"굽힘 시험(3점·4점)이 아니다: {m.test_id!r}")
            return issues
        if not isinstance(m.mesh_id, str) or not m.mesh_id:
            bad("mesh_id", "메쉬 설정(mesh_id)을 지정하세요")
        elif self._catalog is not None:
            try:
                self._catalog.mesh(m.mesh_id)
            except MatfitError as e:
                bad("mesh_id", e.message, e.code)
        # 마찰(단계 18 D2): 방법 값 한 번(오류·경고). 조건 칸이 있는 조건만 그 조건 경로로 다시 본다
        issues += friction_issues(m.friction_static, m.friction_dynamic, m.friction_decay, "friction")
        seen: set[str] = set()
        test = self._registry.get("test", m.test_id)
        for c in m.conditions:
            try:
                check_condition_key(c.key, f"conditions.{c.key}")
            except MatfitError as e:
                issues.extend(e.issues)
                continue
            if c.key in seen:
                bad(f"conditions.{c.key}", f"조건 키 중복: {c.key}")
                continue
            seen.add(c.key)
            for i in test.validate(condition_case(m, c.key)):  # type: ignore[attr-defined]
                if i.path == "friction":
                    continue            # 마찰 값 검사는 위(방법)·아래(조건 칸) — 같은 오류를 조건마다 되풀이하지 않는다
                bad(f"conditions.{c.key}.{i.path}", f"조건 {c.key}: {i.message}", i.code)
            if _own_friction(c):
                fpath = f"conditions.{c.key}.friction"
                issues += [dataclasses.replace(i, message=f"조건 {c.key}: {i.message}")
                           for i in friction_issues(*condition_friction(m, c), fpath)]
        return issues

    def _geometry_issues(self, m: BendMethod, pkg: "PackageSpec") -> list[Issue]:
        """조건마다 지그·span·스팬 이동이 그 PKG에 맞는지(메쉬 없이). 오류·경고, path applies_to.<p>.conditions.<key>."""
        out: list[Issue] = []
        p = pkg.package_id
        if pkg.kind != "layered" and m.test_id not in IMPORTED_TESTS:
            return [Issue(ErrorCode.INVALID_INPUT, f"applies_to.{p}", f"PKG {p}: {IMPORTED_UNSUPPORTED_MSG}")]
        test = self._registry.get("test", m.test_id)
        for key in dict.fromkeys(c.key for c in m.conditions):
            try:
                setup = test.setup(condition_case(m, key))  # type: ignore[attr-defined]
            except MatfitError:
                continue                    # 구조 검사가 이미 알린다
            path = f"applies_to.{p}.conditions.{key}.geometry"
            out += [Issue(i.code, f"{path}.{i.path}", f"PKG {p} 조건 {key}: {i.message}")
                    for i in validate_setup(pkg, setup)]
            out += [Issue(ErrorCode.INVALID_INPUT, f"{path}.{i.path}", f"PKG {p} 조건 {key}: {i.message}", "warning")
                    for i in setup_warnings(pkg, setup)]
        return out
