"""v1(schema 1) 프로젝트 → v2 복사본 한 번 변환(단계 18 D3, 계약 docs/contracts/stage18d3-v1-migration.md §2–§4).

v1을 읽는 유일한 모듈이다. 원본 폴더에는 아무것도 쓰지 않는다: 파일 트리 작업은 `TreeCopier` 포트로만 하고, 원본은
`copier.files(src, read_only=True)`로 읽는다. 변환은 대상의 형제 tmp 폴더에서 한다 → v2 검사 → 원본 불변 재확인 → rename.

매핑(§4) 요약:
- 굽힘: 연결된 케이스를 (예전 시험 레시피, 시험)으로 묶어 예전 시험 레시피 1개 = 방법 1개. 방법 값은 기준 케이스(매니페스트 순서 첫
  케이스), 케이스 서명(방향·굽힘선·스팬 이동·지그·재질·마찰)마다 조건 하나. 연결 안 된 케이스는 `bend3pt_v1`/`bend4pt_v1`.
- CHIT: 초안에서 PKG를 뗀 방법 `<R>`. 연결 스냅샷이 초안과 다르면 그 스냅샷으로 `R_<h6>`. S9 파생본은 같은 사양이면 기준
  방법 applies_to에 PKG를 더한다. 연결 안 된 케이스는 (방향, PKG)가 맞는 방법이 정확히 하나일 때만 배정한다.
- 옛 레시피 폴더·index.json은 `legacy_v1/`로 옮기고, 조합은 모두 "재확정 필요"(`legacy_v1/migration.json`).
"""
from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, Protocol

from ap_pkg_matfit import __version__ as APP_BUILD
from ap_pkg_matfit.domain.chit_spec import RigMethod, RigRecipe, RigRecipeDraft
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.friction import normalize_friction
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from ._codec import decode
from .bend_recipes import (BEND_LINK, BEND_RECIPES_DIR, BendMethod, BendMethodCondition, BendRecipe,
                           case_from_condition, mesh_spec_hash, setup_hash)
from .bend_recipes import method_path as bend_method_path
from .legacy_record import LEGACY_DIR, MIGRATION_FILE, MIGRATION_FORMAT
from .project_service import PROJECT_FILE, PROJECT_SCHEMA, V1_SCHEMA, ProjectManifest
from .recipe_combos import COMBO_SEP, CONDITION_SEP, combo_id, condition_method, is_method_id, split_combo
from .recipe_links import link_for
from .rig_recipes import RECIPES_DIR, RIG_LINK
from .rig_recipes import method_path as rig_method_path

if TYPE_CHECKING:
    from .ports import ProfileCatalog, ProjectFiles, RecipeReader, RuntimeProbe, TreeCopier, TreeFile, TreeScan
    from .registry import Registry

DEFAULT_MESH = "aligned_hexa_v1"
PROJECT_V1_FILE = f"{LEGACY_DIR}/project.v1.json"
RUN_CANCEL_DETAIL = "예전 버전 변환: 복사본에서 취소(원본은 그대로)"
CANCEL_MSG = "변환을 취소했다(원본은 그대로)"
SOURCE_CHANGED_MSG = "변환 중 원본이 바뀌었다(다른 프로그램이 쓰는 중) — 닫고 다시"
ALREADY_V2_MSG = "이미 v2 프로젝트다 — 변환할 필요가 없다"
LONG_PATH_WARNING = "경로가 길어 다른 프로그램(탐색기·LS-DYNA)이 못 열 수 있음 — 짧은 위치를 고르세요"
MESH_DEFAULT_NOTE = "메쉬 설정을 찾지 못해 기본 — 확정 뒤 덱이 다를 수 있음"
JIG_PER_CONDITION_NOTE = "조건마다 지그 다름"
LONG_PATH_LIMIT = 240
SHA_LIMIT = 16 * 1024 * 1024
SPACE_MARGIN = 64 * 1024 * 1024
_PROGRESS_S = 0.1
_MAX_PKG = 61
_KINDS = (("bend", BEND_RECIPES_DIR), ("rig", RECIPES_DIR))
_S9_NOTE = re.compile(r"^S9 파생: (?P<base>[a-z0-9][a-z0-9_-]{0,63})@(?P<h>[0-9a-f]{12}) → "
                      r"(?P<pkg>[a-z0-9][a-z0-9_-]{0,63})$")
_BAD_NAME_CHARS = set('<>:"/\\|?*')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_ID_BAD = re.compile(r"[^a-z0-9_-]")


# ---------------------------------------------------------------- DTO(§2.2)

@dataclass(frozen=True, slots=True)
class MethodPlan:
    kind: Literal["bend", "rig"]
    method_id: str
    source: Literal["bend_recipe", "bend_unlinked", "rig_draft", "rig_snapshot", "s9_merge", "kept"]
    test_id: str
    conditions: tuple[str, ...]
    applies_to: tuple[str, ...]
    cases: tuple[str, ...]
    v1_ref: str | None
    renamed_from: str | None
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CaseMapping:
    case_id: str
    condition_id: str | None
    old_link: str | None
    note: str


@dataclass(frozen=True, slots=True)
class MigrationPlan:
    src: str
    dest: str
    dest_exists: bool
    suggestion: str | None
    schema: int | None
    counts: tuple[tuple[str, int], ...]
    methods: tuple[MethodPlan, ...]
    cases: tuple[CaseMapping, ...]
    legacy: tuple[str, ...]
    unfinished_runs: tuple[str, ...]
    files: int
    bytes_total: int
    bytes_linkable: int
    free_bytes: int
    same_volume: bool
    longest_path: int
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.blockers and not self.dest_exists


@dataclass(frozen=True, slots=True)
class MigrationProgress:
    phase: Literal["scan", "copy", "convert", "verify", "finish"]
    done: int
    total: int
    bytes_done: int
    bytes_total: int


@dataclass(frozen=True, slots=True)
class MigrationResult:
    dest: str
    linked_files: int
    copied_files: int
    combos_to_reconfirm: tuple[str, ...]
    unassigned_cases: tuple[str, ...]
    renamed_methods: tuple[tuple[str, str], ...]
    cancelled_runs: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class V2Check:
    """v2 load 검사용 서비스 묶음(bootstrap `build_v2_check`): SqliteRunStore·라이브러리 쓰기 없음."""
    projects: Any
    links: Any
    bend: Any
    rig: Any


class MigrationEnv(Protocol):
    copier: "TreeCopier"

    def registry(self, root: str) -> "Registry": ...

    def catalog(self, root: str) -> "ProfileCatalog": ...

    def check(self, root: str) -> V2Check: ...

    def recipes(self, root: str) -> "RecipeReader":
        """레시피 판독기(읽기 전용): 굽힘 방법 mesh_id 후보(레시피 project_inputs.mesh)."""
        ...


# ---------------------------------------------------------------- 순수 함수

def read_schema(files: "ProjectFiles") -> int | None:
    """project.json의 `schema_version`만 읽는다. 파일이 없으면 None, 깨진 JSON·정수가 아니면 INVALID_INPUT."""
    if not files.exists(PROJECT_FILE):
        return None
    raw = files.read_json(PROJECT_FILE)
    s = raw.get("schema_version") if isinstance(raw, Mapping) else None
    if not isinstance(s, int) or isinstance(s, bool):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"project.json의 schema_version이 정수가 아니다: {s!r}")
    return s


def default_dest(src: str) -> str:
    """형제 `<이름>_v2`."""
    p = os.path.normpath(os.path.abspath(src))
    return os.path.join(os.path.dirname(p), os.path.basename(p) + "_v2")


def suggest_dest(dest: str, exists: Callable[[str], bool]) -> str:
    """`<dest>_2`, `_3`… 중 처음 없는 것(exists는 Windows에서 대소문자를 무시한다)."""
    n = 2
    while exists(f"{dest}_{n}"):
        n += 1
    return f"{dest}_{n}"


def check_dest_name(name: str) -> None:
    """복사본 폴더 이름 검사(Windows 규칙, 모든 OS). 어기면 INVALID_INPUT."""
    if not isinstance(name, str) or not name.strip() or name in (".", ".."):
        raise MatfitError(ErrorCode.INVALID_INPUT, "복사본 폴더 이름을 입력하세요")
    bad = sorted({c for c in name if c in _BAD_NAME_CHARS or ord(c) < 32})
    if bad:
        shown = " ".join(c if ord(c) >= 32 else f"\\x{ord(c):02x}" for c in bad)
        raise MatfitError(ErrorCode.INVALID_INPUT, f"폴더 이름에 쓸 수 없는 글자: {shown}")
    if name.endswith((".", " ")):
        raise MatfitError(ErrorCode.INVALID_INPUT, "폴더 이름은 점(.)이나 공백으로 끝날 수 없다")
    if name.split(".")[0].strip().upper() in _RESERVED:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"Windows 예약 이름이라 쓸 수 없다: {name}")


def condition_keys(orientations: Sequence[str]) -> list[str]:
    """방향 순서대로 조건 키: 첫 front = "front", 둘째 = "front_2" …(rear도 같다)."""
    seen: dict[str, int] = {}
    out = []
    for o in orientations:
        seen[o] = seen.get(o, 0) + 1
        out.append(o if seen[o] == 1 else f"{o}_{seen[o]}")
    return out


def _combo_ok(mid: str, pkg: str) -> bool:
    try:
        combo_id(mid, pkg)
    except MatfitError:
        return False
    return True


def v1_method_id(raw: str, taken: set[str] | frozenset[str], pkgs: Sequence[str]) -> tuple[str, str | None]:
    """예전 시험 레시피 ID → 방법 ID(§4.5). 그대로 쓸 수 있으면(방법 ID 규칙·겹치지 않음·모든 PKG 조합 ≤ 64자) (raw, None).
    아니면 `--` 정리·앞뒤 `-` 떼기·정규식 밖 글자 → `_`·길이 맞춰 자르기 + 접미사 `_v1`, `_v1_2`, `_v1_3`… 중 처음 빈 것.
    61자를 넘는 PKG는 계산에서 뺀다(호출자가 applies_to에서 뺀다). 만들 수 없으면 INVALID_INPUT."""
    ps = [p for p in dict.fromkeys(pkgs) if len(p) <= _MAX_PKG]

    def fits(mid: str) -> bool:
        return is_method_id(mid) and mid not in taken and all(_combo_ok(mid, p) for p in ps)

    if fits(raw):
        return raw, None
    s = str(raw)
    while COMBO_SEP in s:
        s = s.replace(COMBO_SEP, "-")
    s = _ID_BAD.sub("_", s.strip("-"))
    s = s.lstrip("_-") or "method"
    longest = max((len(p) for p in ps), default=0)
    for n in range(1, 100):
        suffix = "_v1" if n == 1 else f"_v1_{n}"
        limit = min(40 - len(suffix), 64 - 2 - longest - len(suffix))
        if limit < 1:
            break
        cand = s[:limit].rstrip("-") + suffix
        if fits(cand):
            return cand, raw
    raise MatfitError(ErrorCode.INVALID_INPUT, f"예전 시험 레시피 {raw}의 방법 ID를 만들 수 없다(PKG ID가 너무 김)")


def _h12(h: str) -> str:
    return h[:12]


def _ref(rid: str, h: str) -> str:
    return f"{rid}@{_h12(h)}"


def _pt(test_id: str) -> str:
    m = re.search(r"(\d+)point", test_id)
    return f"{m.group(1)}pt" if m else (_ID_BAD.sub("_", test_id.split("@")[0].lower()) or "test")


def _rig_test_id() -> str:
    kind = next((k for k in TEST_KINDS.all() if k.recipe_link == RIG_LINK.kind and not k.legacy), None)
    return kind.test_id if kind is not None else "impact.chit@1"


def _norm_overrides(ov: Sequence[tuple[str, float]]) -> tuple[tuple[str, float], ...]:
    return tuple(sorted((str(k), float(v) + 0.0) for k, v in ov))


def _friction(c: CaseSpec) -> tuple[float, float | None, float]:
    return normalize_friction(float(c.friction_static) + 0.0,
                              None if c.friction_dynamic is None else float(c.friction_dynamic) + 0.0,
                              float(c.friction_decay) + 0.0)


def _norm_case(c: CaseSpec) -> CaseSpec:
    """값 비교용: 연결·condition_id를 비우고 정규화(−0.0 = 0.0, μd = μs → None, 덮어쓰기 정렬)."""
    fs, fd, dc = _friction(c)
    link = link_for(c)
    if link is not None:
        c = link.with_link(c, None, None)
    return replace(c, condition_id=None, jig_overrides=_norm_overrides(c.jig_overrides),
                   span_offset_mm=float(c.span_offset_mm) + 0.0, friction_static=fs, friction_dynamic=fd,
                   friction_decay=dc)


# ---------------------------------------------------------------- 매핑(§4)

@dataclass
class _Folder:
    name: str
    method: bool                         # method.json(E 방법)
    draft: bool
    hashes: tuple[str, ...]              # confirmed.json 순서
    v1: dict[str, Any] = field(default_factory=dict)        # 해시 → v1 스냅샷(method_id 없음)
    combo: bool = False                  # method_id 있는 확정본만(E 조합 폴더)
    children: tuple[str, ...] = ()

    @property
    def is_v1(self) -> bool:
        return self.draft or bool(self.v1) or (bool(self.hashes) and not self.combo)


@dataclass
class _BendGroup:
    raw_id: str
    test_id: str
    cases: list[CaseSpec]
    source: str
    v1_ref: str | None
    snapshot: BendRecipe | None
    pseudo: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class _RigPlan:
    raw_id: str
    rig: Any
    chit: Any
    ids: Any
    note: str
    pkgs: list[str]
    source: str
    v1_ref: str | None
    cases: list[str] = field(default_factory=list)
    combo_refs: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


@dataclass
class _Mapping:
    manifest: ProjectManifest
    new_manifest: ProjectManifest
    bend_methods: list[tuple[BendMethod, MethodPlan]]
    rig_methods: list[tuple[RigMethod, MethodPlan]]
    kept_methods: dict[str, list[str]]
    kept_combos: dict[str, list[str]]
    index_kinds: list[str]
    moves: list[tuple[str, str]]
    legacy: list[str]
    combos: dict[tuple[str, str], str | None]      # (종류, 조합 ID) → 예전 확정 "R@h12"(굽힘·CHIT 같은 ID가 있다)
    case_maps: list[CaseMapping]
    unassigned: list[str]
    warnings: list[str]
    renamed: list[tuple[str, str]]
    bend_keys: dict[str, tuple[str, str]]       # 케이스 → (방법, 조건 키)

    def methods(self) -> tuple[MethodPlan, ...]:
        return tuple(p for _, p in self.bend_methods) + tuple(p for _, p in self.rig_methods)

    def moved(self, rel: str) -> str:
        for a, b in self.moves:
            if rel == a:
                return b
            if rel.startswith(a + "/"):
                return b + rel[len(a):]
        if rel == PROJECT_FILE:
            return PROJECT_V1_FILE
        return rel


class _Mapper:
    def __init__(self, files: "ProjectFiles", tree: "TreeScan", registry: "Registry",
                 catalog: "ProfileCatalog", recipes: "RecipeReader | None" = None) -> None:
        self.files = files
        self.recipes = recipes
        self.rels = {f.rel for f in tree.files}
        self.dirs = set(tree.dirs)
        self.registry = registry
        self.catalog = catalog
        self.warnings: list[str] = []
        self.unassigned: list[str] = []
        self.case_maps: dict[str, CaseMapping] = {}
        self.new_cases: dict[str, CaseSpec] = {}
        self.renamed: list[tuple[str, str]] = []
        self.combos: dict[tuple[str, str], str | None] = {}      # (종류, 조합 ID): 종류마다 따로 저장된다
        self.moves: list[tuple[str, str]] = []
        self.legacy: list[str] = []
        raw = files.read_json(PROJECT_FILE)
        self.m: ProjectManifest = decode(ProjectManifest, raw)
        self.spec_pkg = {s.specimen_id: s.package_id for s in self.m.specimens}
        self._yaml_meshes = self._read_yaml_meshes()

    # ---- 공통
    def warn(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)

    def pkg_of(self, c: CaseSpec) -> str | None:
        return self.spec_pkg.get(c.specimen_id)

    def _read_yaml_meshes(self) -> list[str]:
        """레시피(`recipes/*.yaml|yml|json`)의 project_inputs.mesh(경로 순서, 중복 제거). 읽을 수 없는 레시피는 건너뛴다."""
        out: list[str] = []
        for rel in sorted(self.rels):
            if not (rel.startswith("recipes/") and rel.count("/") == 1 and rel.endswith((".yaml", ".yml", ".json"))):
                continue
            try:
                mesh = self.recipes.read(rel)[0].project_inputs.mesh if self.recipes is not None else None
            except (MatfitError, OSError, ValueError, TypeError, KeyError, AttributeError):
                mesh = None
            if isinstance(mesh, str) and mesh and mesh not in out:
                out.append(mesh)
        return out

    def _mesh_ok(self, mesh_id: str) -> Any | None:
        try:
            return self.catalog.mesh(mesh_id)
        except (MatfitError, OSError, ValueError):
            return None

    def mesh_for(self, snapshot: BendRecipe | None) -> tuple[str, bool]:
        """(mesh_id, 기본 대체 여부): 스냅샷 메쉬 스펙 해시가 같은 카탈로그 메쉬 → 레시피 yaml mesh → 기본."""
        if snapshot is not None:
            for mid in [*self._yaml_meshes, DEFAULT_MESH]:
                mesh = self._mesh_ok(mid)
                if mesh is not None and mesh_spec_hash(mesh) == snapshot.mesh_spec_hash:
                    return mid, False
        for mid in self._yaml_meshes:
            if self._mesh_ok(mid) is not None:
                return mid, False
        return DEFAULT_MESH, True

    def _children(self, d: str) -> tuple[str, ...]:
        pre = d + "/"
        names = {r[len(pre):].split("/")[0] for r in (*self.rels, *self.dirs) if r.startswith(pre)}
        return tuple(sorted(names))

    def _json(self, rel: str) -> Any | None:
        try:
            return self.files.read_json(rel) if rel in self.rels else None
        except (MatfitError, ValueError, OSError):
            return None

    def _hashes(self, d: str) -> tuple[str, ...]:
        data = self._json(f"{d}/confirmed.json")
        rows = data.get("confirmed", []) if isinstance(data, Mapping) else []
        return tuple(r["recipe_hash"] for r in rows if isinstance(r, Mapping) and isinstance(r.get("recipe_hash"), str))

    def folders(self, base: str, snap_type: type) -> dict[str, _Folder]:
        out: dict[str, _Folder] = {}
        for name in self._children(base):
            d = f"{base}/{name}"
            if d not in self.dirs:
                continue
            f = _Folder(name, f"{d}/method.json" in self.rels, f"{d}/draft.json" in self.rels, self._hashes(d),
                        children=self._children(d))
            with_m = False
            for h in f.hashes:
                data = self._json(f"{d}/{_h12(h)}/recipe.json")
                if isinstance(data, Mapping) and data.get("method_id"):
                    with_m = True
                    continue
                try:
                    snap = decode(snap_type, data) if data is not None else None
                except (MatfitError, ValueError, TypeError, KeyError):
                    snap = None
                if snap is not None and snap.recipe_id == name and snap.recipe_hash == h:
                    f.v1[h] = snap
                else:
                    self.warn(f"예전 확정 모델을 읽지 못해 건너뜀: {base}/{name}@{h[:8]}")
            f.combo = with_m and not f.v1 and not f.draft
            out[name] = f
        return out

    def plan_moves(self, base: str, folders: Mapping[str, _Folder]) -> None:
        for name, f in folders.items():
            if not f.is_v1:
                continue
            d = f"{base}/{name}"
            self.legacy.append(d)
            if f.method:     # 혼합: method.json(E 방법)만 남기고 v1 항목을 옮긴다
                for child in f.children:
                    if child != "method.json":
                        self.moves.append((f"{d}/{child}", f"{LEGACY_DIR}/{d}/{child}"))
            else:
                self.moves.append((d, f"{LEGACY_DIR}/{d}"))
        idx = f"{base}/index.json"
        if idx in self.rels:
            self.legacy.append(idx)
            self.moves.append((idx, f"{LEGACY_DIR}/{idx}"))

    def kept(self, base: str, folders: Mapping[str, _Folder]) -> tuple[list[str], list[str], set[str]]:
        """(남길 E 방법, 남길 E 조합, 쓴 이름). 방법 = method.json이 읽히는 폴더, 조합 = method_id 확정본만 있는 폴더."""
        methods, combos, taken = [], [], set()
        for name, f in folders.items():
            if f.method:
                data = self._json(f"{base}/{name}/method.json")
                if isinstance(data, Mapping) and data.get("method_id") == name:
                    methods.append(name)
                taken.add(name)
            elif f.combo:
                combos.append(name)
                parts = split_combo(name)
                if parts is not None:
                    taken.add(parts[0])
            if not f.is_v1:
                taken.add(name)
        return sorted(methods), sorted(combos), taken

    def assign_ids(self, raw: str, pkgs: list[str], taken: set[str],
                   what: str) -> tuple[str, list[str], list[str]]:
        """(방법 ID, 남은 PKG, 뺀 PKG). 61자 넘는 PKG와 ID를 만들 수 없게 하는 PKG는 뺀다(경고)."""
        keep = list(dict.fromkeys(pkgs))
        dropped = [p for p in keep if len(p) > _MAX_PKG]
        keep = [p for p in keep if p not in dropped]
        while True:
            try:
                mid, old = v1_method_id(raw, taken, keep)
                break
            except MatfitError:
                if not keep:
                    raise
                longest = max(keep, key=len)
                keep.remove(longest)
                dropped.append(longest)
        for p in dropped:
            self.warn(f"{what} {raw}: PKG ID {p}가 길어 PKG별 시험 모델을 만들 수 없음 — 그 PKG 케이스는 미배정")
        if old is not None:
            self.renamed.append((old, mid))
        taken.add(mid)
        return mid, keep, dropped

    def unassign(self, c: CaseSpec, old_link: str | None, note: str) -> None:
        link = link_for(c)
        new = link.with_link(c, None, None) if link is not None else c
        self.new_cases[c.case_id] = replace(new, condition_id=None)
        self.case_maps[c.case_id] = CaseMapping(c.case_id, None, old_link, note)
        if c.case_id not in self.unassigned:
            self.unassigned.append(c.case_id)

    # ---- 굽힘(§4.2)
    def bend(self, taken: set[str], kept_combos: set[str], folders: Mapping[str, _Folder]
             ) -> tuple[list[tuple[BendMethod, MethodPlan]], dict[str, tuple[str, str]]]:
        groups: dict[tuple[str, str], _BendGroup] = {}
        order: list[tuple[str, str]] = []
        tests_of: dict[str, list[str]] = {}
        for c in self.m.cases:
            if link_for(c) is not BEND_LINK:
                continue
            pair = BEND_LINK.linked(c)
            if c.condition_id:              # E 케이스(혼합): 조건·조합 연결 그대로, v1 연결만 비움
                if pair is not None and pair[0] not in kept_combos:
                    self.new_cases[c.case_id] = BEND_LINK.with_link(c, None, None)
                continue
            if pair is not None and pair[0] in kept_combos:
                continue
            snap = None
            if pair is not None:
                f = folders.get(pair[0])
                snap = f.v1.get(pair[1]) if f is not None else None
                if snap is None:
                    self.warn(f"케이스 {c.case_id}: 예전 굽힘 시험 레시피 {pair[0]}@{pair[1][:8]} 확정 모델이 없어 반영 안 된 "
                              "케이스로 변환")
            key = (pair[0], c.test_id) if snap is not None else ("", c.test_id)
            if key not in groups:
                rid = key[0]
                if rid:
                    tests = tests_of.setdefault(rid, [])
                    tests.append(c.test_id)
                    raw = rid if len(tests) == 1 else f"{rid}_{_pt(c.test_id)}"
                    if len(tests) > 1:
                        self.warn(f"예전 굽힘 시험 레시피 {rid}에 시험이 둘 이상 — {raw}로 나눔")
                    groups[key] = _BendGroup(raw, c.test_id, [], "bend_recipe", _ref(rid, pair[1]), snap)
                else:
                    groups[key] = _BendGroup(f"bend{_pt(c.test_id)}_v1", c.test_id, [], "bend_unlinked", None, None)
                order.append(key)
            groups[key].cases.append(c)
        # 케이스 없는 예전 시험 레시피: 마지막 확정본 조건으로
        used = {k[0] for k in order if k[0]}
        for name in sorted(folders):
            f = folders[name]
            if name in used or not f.v1:
                continue
            h = next(h for h in reversed(f.hashes) if h in f.v1)
            snap = f.v1[h]
            by_test: dict[str, list[CaseSpec]] = {}
            for cond in snap.conditions:
                kind = TEST_KINDS.get(cond.test_id)
                load = tuple(kind.load_defaults) if kind is not None else tuple(cond.load)
                by_test.setdefault(cond.test_id, []).append(CaseSpec(
                    cond.case_id, "", cond.test_id, cond.jig_profile_id, cond.orientation, None, "fit", load,  # type: ignore[arg-type]
                    jig_overrides=tuple(cond.jig_overrides), bend_line=cond.bend_line,  # type: ignore[arg-type]
                    span_offset_mm=cond.span_offset_mm))
            for i, (test_id, cs) in enumerate(by_test.items()):
                raw = name if i == 0 else f"{name}_{_pt(test_id)}"
                g = _BendGroup(raw, test_id, cs, "bend_recipe", _ref(name, h), snap, pseudo=True)
                g.notes.append("반영된 케이스 없음 — 확정 모델 조건으로 만듦")
                self.warn(f"예전 굽힘 시험 레시피 {name}: 반영된 케이스 없음 — 확정 모델 조건으로 만듦")
                key = (f"\0{name}", test_id)
                groups[key] = g
                order.append(key)
        out: list[tuple[BendMethod, MethodPlan]] = []
        keys_of: dict[str, tuple[str, str]] = {}
        for key in order:
            out.append(self._bend_method(groups[key], taken, keys_of))
        return out, keys_of

    def _bend_method(self, g: _BendGroup, taken: set[str],
                     keys_of: dict[str, tuple[str, str]]) -> tuple[BendMethod, MethodPlan]:
        base = g.cases[0]
        fs, fd, dc = _friction(base)
        mov = _norm_overrides(base.jig_overrides)
        mesh_id, fallback = self.mesh_for(g.snapshot)
        notes = list(g.notes)
        if fallback:
            notes.append(MESH_DEFAULT_NOTE)
            self.warn(f"굽힘 {g.raw_id}: {MESH_DEFAULT_NOTE}")
        sigs: list[tuple] = []
        sig_of: dict[str, int] = {}
        for c in g.cases:
            sig = (c.orientation, c.bend_line, float(c.span_offset_mm) + 0.0, c.jig_profile_id,
                   _norm_overrides(c.jig_overrides), c.support_material, c.punch_material, _friction(c))
            if sig not in sigs:
                sigs.append(sig)
            sig_of[c.case_id] = sigs.index(sig)
        keys = condition_keys([s[0] for s in sigs])
        conds = []
        for key, (ori, line, span, jig, ov, sup, pun, fr) in zip(keys, sigs):
            own_fr = fr != (fs, fd, dc)
            conds.append(BendMethodCondition(
                key, ori, line, span, jig_profile_id=None if jig == base.jig_profile_id else jig,
                jig_overrides=None if ov == mov else ov,
                support_material=None if sup == base.support_material else sup,
                punch_material=None if pun == base.punch_material else pun,
                friction_static=fr[0] if own_fr else None,
                friction_dynamic=(fr[1] if fr[1] is not None else fr[0]) if own_fr else None,
                friction_decay=fr[2] if own_fr else None))
        if len(conds) > 1 and any((c.jig_profile_id, c.jig_overrides, c.support_material, c.punch_material)
                                  != (None, None, None, None) for c in conds):
            notes.append(JIG_PER_CONDITION_NOTE)
        snap_pkg = g.snapshot.package_id if g.snapshot is not None else None
        pkgs: list[str] = []
        if g.pseudo:
            pkgs = [snap_pkg] if snap_pkg else []
        for c in ([] if g.pseudo else g.cases):
            p = self.pkg_of(c)
            if p is None:
                continue
            if p not in pkgs:
                pkgs.append(p)
            if snap_pkg is not None and p != snap_pkg:
                self.warn(f"케이스 {c.case_id}의 PKG {p} ≠ 예전 확정 PKG {snap_pkg} — PKG별 시험 모델은 시편 PKG 기준")
        mid, applies, dropped = self.assign_ids(g.raw_id, pkgs, taken, "굽힘")
        method = BendMethod(mid, g.test_id, base.jig_profile_id, mov, mesh_id, tuple(conds), tuple(applies),
                            support_material=base.support_material, punch_material=base.punch_material,
                            friction_static=fs, friction_dynamic=fd, friction_decay=dc)
        assigned = []
        if not g.pseudo:
            for c in g.cases:
                old = BEND_LINK.linked(c)
                old_ref = _ref(*old) if old is not None else None
                p = self.pkg_of(c)
                if p is None or p in dropped:
                    self.unassign(c, old_ref, "PKG를 정할 수 없어 조건 없음")
                    continue
                key = keys[sig_of[c.case_id]]
                new = BEND_LINK.with_link(case_from_condition(method, key, c), None, None)
                self.new_cases[c.case_id] = new
                cid = f"{mid}{CONDITION_SEP}{key}"
                self.case_maps[c.case_id] = CaseMapping(c.case_id, cid, old_ref, f"굽힘 {cid}")
                keys_of[c.case_id] = (mid, key)
                assigned.append(c.case_id)
        for p in applies:
            ref = g.v1_ref if (g.v1_ref is not None and p == snap_pkg) else None
            self.combos[("bend", combo_id(mid, p))] = ref
        plan = MethodPlan("bend", mid, g.source, g.test_id, tuple(keys), tuple(applies), tuple(assigned),  # type: ignore[arg-type]
                          g.v1_ref, g.raw_id if mid != g.raw_id else None, tuple(notes))
        return method, plan

    # ---- CHIT(§4.3·§4.4)
    def rig(self, taken: set[str], kept_combos: set[str], folders: Mapping[str, _Folder]
            ) -> list[tuple[RigMethod, MethodPlan]]:
        drafts: dict[str, RigRecipeDraft | None] = {}
        for name, f in folders.items():
            d = None
            if f.draft:
                try:
                    d = decode(RigRecipeDraft, self._json(f"{RECIPES_DIR}/{name}/draft.json"))
                except (MatfitError, ValueError, TypeError, KeyError):
                    self.warn(f"예전 CHIT 초안을 읽지 못해 건너뜀: {name}")
            drafts[name] = d
        derived: dict[str, tuple[str, str, str]] = {}
        for name, d in drafts.items():
            mt = _S9_NOTE.match(d.note) if d is not None and d.note else None
            if mt is not None:
                derived[name] = (mt.group("base"), mt.group("h"), mt.group("pkg"))
        plans: dict[str, _RigPlan] = {}

        def spec_ref(name: str, rig: Any, chit: Any) -> str | None:
            f = folders[name]
            for h in reversed(f.hashes):
                s = f.v1.get(h)
                if s is not None and (s.rig, s.chit) == (rig, chit):
                    return _ref(name, h)
            return None

        def base_plan(name: str) -> _RigPlan | None:
            f = folders[name]
            d = drafts.get(name)
            if d is not None:
                ref = spec_ref(name, d.rig, d.chit)
                p = _RigPlan(name, d.rig, d.chit, d.ids, d.note, [d.package_id], "rig_draft", ref)
                if ref is not None:
                    p.combo_refs[d.package_id] = ref
                return p
            hs = [h for h in f.hashes if h in f.v1]
            if not hs:
                return None
            s: RigRecipe = f.v1[hs[-1]]
            self.warn(f"예전 CHIT 시험 레시피 {name}: 초안 없음 — 마지막 확정 모델로 만듦")
            p = _RigPlan(name, s.rig, s.chit, s.ids, "", [s.package.package_id], "rig_snapshot", _ref(name, hs[-1]))
            p.combo_refs[s.package.package_id] = _ref(name, hs[-1])
            p.notes.append("초안 없음 — 마지막 확정 모델로 만듦")
            return p

        for name in sorted(n for n, f in folders.items() if f.is_v1 and n not in derived):
            p = base_plan(name)
            if p is not None:
                plans[name] = p
        # S9 파생본: 같은 사양이면 기준 방법에 합침, 아니면 자기 방법
        merged: dict[str, str] = {}
        for name in sorted(derived):
            base, bh, pkg = derived[name]
            d = drafts[name]
            bp = plans.get(base)
            if bp is not None and (d.rig, d.chit) == (bp.rig, bp.chit):
                if pkg not in bp.pkgs:
                    bp.pkgs.append(pkg)
                ref = spec_ref(name, d.rig, d.chit)
                if ref is not None:
                    bp.combo_refs.setdefault(pkg, ref)
                bp.notes.append(f"S9 파생: {base}@{bh} → {pkg}")
                merged[name] = base
            else:
                p = base_plan(name)
                if p is not None:
                    p.notes.append(f"S9 파생: {base}@{bh} → {pkg}(사양 다름)")
                    plans[name] = p
        # 연결된 케이스
        pending: list[CaseSpec] = []
        for c in self.m.cases:
            if link_for(c) is not RIG_LINK:
                continue
            pair = RIG_LINK.linked(c)
            if c.condition_id:
                if pair is not None and pair[0] not in kept_combos:
                    self.new_cases[c.case_id] = RIG_LINK.with_link(c, None, None)
                continue
            if pair is None:
                pending.append(c)
                continue
            if pair[0] in kept_combos:
                continue
            rid, h = pair
            f = folders.get(rid)
            snap = f.v1.get(h) if f is not None else None
            if snap is None:
                self.warn(f"케이스 {c.case_id}: 예전 CHIT 시험 레시피 {rid}@{h[:8]} 확정 모델이 없어 조건 없음")
                self.unassign(c, _ref(rid, h), "예전 확정 모델 없음")
                continue
            target = merged.get(rid, rid)
            p = plans.get(target)
            if p is None or (snap.rig, snap.chit) != (p.rig, p.chit):
                key = f"{rid}_{h[:6]}"
                p = plans.get(key)
                if p is None:
                    p = _RigPlan(key, snap.rig, snap.chit, snap.ids, "", [snap.package.package_id], "rig_snapshot",
                                 _ref(rid, h))
                    p.combo_refs[snap.package.package_id] = _ref(rid, h)
                    p.notes.append(f"초안과 다른 확정 모델 {rid}@{h[:8]}에서 만듦")
                    plans[key] = p
            p.cases.append(c.case_id)
            pk = self.pkg_of(c)
            if pk is not None and pk not in p.pkgs:
                p.pkgs.append(pk)
        # 연결 안 된 CHIT 케이스: (방향, PKG)가 맞는 변환 방법이 정확히 하나면 배정
        for c in pending:
            pk = self.pkg_of(c)
            hits = [p for p in plans.values() if p.chit.side == c.orientation and pk is not None and pk in p.pkgs]
            if len(hits) == 1:
                hits[0].cases.append(c.case_id)
            else:
                self.unassign(c, None, f"조건 못 정함: 맞는 CHIT 방법 {len(hits)}개")
        cases = {c.case_id: c for c in self.m.cases}
        out: list[tuple[RigMethod, MethodPlan]] = []
        for key, p in plans.items():
            mid, applies, dropped = self.assign_ids(p.raw_id, p.pkgs, taken, "CHIT")
            method = RigMethod(mid, p.rig, p.chit, p.ids, p.note, tuple(applies))
            assigned = []
            for cid in p.cases:
                c = cases[cid]
                old = RIG_LINK.linked(c)
                old_ref = _ref(*old) if old is not None else None
                if self.pkg_of(c) is None or self.pkg_of(c) in dropped:
                    self.unassign(c, old_ref, "PKG를 정할 수 없어 조건 없음")
                    continue
                self.new_cases[cid] = replace(RIG_LINK.with_link(c, None, None), condition_id=mid)
                self.case_maps[cid] = CaseMapping(cid, mid, old_ref, f"CHIT {mid}")
                assigned.append(cid)
            for pk in applies:
                self.combos[("rig", combo_id(mid, pk))] = p.combo_refs.get(pk)
            plan = MethodPlan("rig", mid, p.source, _rig_test_id(), (), tuple(applies), tuple(assigned),  # type: ignore[arg-type]
                              p.v1_ref,
                              p.raw_id if mid != p.raw_id else None, tuple(p.notes))
            out.append((method, plan))
        return out


def _map(files: "ProjectFiles", tree: "TreeScan", env: "MigrationEnv", root: str) -> _Mapping:
    reader = getattr(env, "recipes", None)
    mp = _Mapper(files, tree, env.registry(root), env.catalog(root), reader(root) if callable(reader) else None)
    kept_m: dict[str, list[str]] = {}
    kept_c: dict[str, list[str]] = {}
    index_kinds: list[str] = []
    bend_out: list[tuple[BendMethod, MethodPlan]] = []
    rig_out: list[tuple[RigMethod, MethodPlan]] = []
    keys_of: dict[str, tuple[str, str]] = {}
    for kind, base in _KINDS:
        folders = mp.folders(base, BendRecipe if kind == "bend" else RigRecipe)
        methods, combos, taken = mp.kept(base, folders)
        kept_m[kind], kept_c[kind] = methods, combos
        mp.plan_moves(base, folders)
        v1 = {n: f for n, f in folders.items() if f.is_v1}
        if kind == "bend":
            bend_out, keys_of = mp.bend(taken, set(combos), v1)
            made = bend_out
        else:
            rig_out = mp.rig(taken, set(combos), v1)
            made = rig_out
        if made or methods or combos or f"{base}/index.json" in mp.rels:
            index_kinds.append(base)
    new_cases = tuple(mp.new_cases.get(c.case_id, c) for c in mp.m.cases)
    new_m = replace(mp.m, schema_version=PROJECT_SCHEMA, cases=new_cases)
    order = {c.case_id: i for i, c in enumerate(mp.m.cases)}
    cmaps = sorted(mp.case_maps.values(), key=lambda x: order.get(x.case_id, 0))
    unassigned = sorted(mp.unassigned, key=lambda x: order.get(x, 0))
    return _Mapping(mp.m, new_m, bend_out, rig_out, kept_m, kept_c, index_kinds, mp.moves, mp.legacy, mp.combos,
                    cmaps, unassigned, mp.warnings, mp.renamed, keys_of)


# ---------------------------------------------------------------- 계획(§3.1-1)

@dataclass(frozen=True)
class _CopyItem:
    file: "TreeFile"
    action: Literal["copy", "link", "sqlite"]


def _copy_items(scan: "TreeScan", unfinished: Sequence[str]) -> list[_CopyItem]:
    """복사 정책(§3.2): 버릴 파일을 빼고, runs/ 일반 파일은 링크 후보, `.runtime/runs.sqlite3`은 sqlite 사본."""
    live = {f"runs/{r}" for r in unfinished}
    out = []
    for f in scan.files:
        rel = f.rel
        parts = rel.split("/")
        name = parts[-1]
        if name.startswith(".tmp-") or "__pycache__" in parts:
            continue
        if parts[0] == ".runtime" and len(parts) == 2:
            if name.startswith("worker.") or name in ("runs.sqlite3-shm", "runs.sqlite3-wal"):
                continue
            if name == "runs.sqlite3":
                out.append(_CopyItem(f, "sqlite"))
                continue
        if parts[0] == "runs" and len(parts) > 2:
            linkable = not (name.endswith((".jsonl", ".log")) or f.readonly or "/".join(parts[:2]) in live)
            out.append(_CopyItem(f, "link" if linkable else "copy"))
            continue
        out.append(_CopyItem(f, "copy"))
    return out


def _inside(child: str, parent: str) -> bool:
    c = os.path.normcase(os.path.realpath(os.path.abspath(child)))
    p = os.path.normcase(os.path.realpath(os.path.abspath(parent)))
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def _counts(m: ProjectManifest, runs: int, files: int) -> tuple[tuple[str, int], ...]:
    bend = sum(1 for c in m.cases if link_for(c) is BEND_LINK)
    chit = sum(1 for c in m.cases if link_for(c) is RIG_LINK)
    return (("packages", len(m.packages)), ("specimens", len(m.specimens)), ("cases", len(m.cases)),
            ("cases_bend", bend), ("cases_chit", chit), ("cases_other", len(m.cases) - bend - chit),
            ("datasets", sum(1 for c in m.cases if c.dataset_id)), ("material_cards", len(m.material_cards)),
            ("runs", runs), ("files", files))


def _schema_gate(files: "ProjectFiles") -> int:
    schema = read_schema(files)
    if schema is None:
        raise MatfitError(ErrorCode.NOT_FOUND, "project.json 없음 — 프로젝트 폴더가 아니다")
    if schema == PROJECT_SCHEMA:
        raise MatfitError(ErrorCode.INVALID_STATE, ALREADY_V2_MSG)
    if schema != V1_SCHEMA:
        raise MatfitError(ErrorCode.INVALID_INPUT,
                          f"알 수 없는 프로젝트 파일 형식 버전: {schema}(이 버전은 {PROJECT_SCHEMA}까지 읽음)")
    return schema


def _run_ids(scan: "TreeScan", probe: "RuntimeProbe") -> tuple[str, ...]:
    dirs = {d.split("/")[1] for d in scan.dirs if d.startswith("runs/") and d.count("/") == 1}
    return tuple(sorted(set(probe.runs) | dirs))


def plan_v1(src: str, dest: str | None = None, *, env: MigrationEnv, hardlink: bool = True) -> MigrationPlan:
    """변환 계획(쓰기 없음). 원본이 v1이 아니면 오류(없음 NOT_FOUND·이미 v2 INVALID_STATE·모르는 스키마 INVALID_INPUT),
    대상 이름이 틀리면 INVALID_INPUT. 막는 것(blockers)·경고는 계획에 담는다."""
    copier = env.copier
    src = os.path.abspath(src)
    files = copier.files(src, read_only=True)
    schema = _schema_gate(files)
    dest = os.path.abspath(dest) if dest else default_dest(src)
    check_dest_name(os.path.basename(dest))
    blockers: list[str] = []
    warnings: list[str] = []
    scan = copier.scan(src)
    if scan.links:
        shown = ", ".join(scan.links[:5]) + (" …" if len(scan.links) > 5 else "")
        blockers.append(f"원본에 링크·연결 지점이 있다: {shown} — 실제 폴더로 바꾼 뒤 다시")
    try:
        probe = copier.probe_runtime(src)
    except MatfitError as e:
        blockers.append(e.message)
        from .ports import RuntimeProbe
        probe = RuntimeProbe((), (), ())
    if probe.live_workers:
        blockers.append("원본 프로젝트의 작업자가 돌고 있음 — 이전 버전을 닫고 다시")
    mapping = _map(files, scan, env, src)
    warnings += mapping.warnings
    items = _copy_items(scan, probe.unfinished_runs)
    total = sum(i.file.size for i in items)
    linkable = sum(i.file.size for i in items if i.action == "link")
    dc = _check_dest(src, dest, total, linkable, copier, hardlink)
    blockers += dc.problems
    longest = max((len(os.path.join(dest, *mapping.moved(i.file.rel).split("/"))) for i in items), default=len(dest))
    if longest > LONG_PATH_LIMIT:
        warnings.append(LONG_PATH_WARNING)
    runs = _run_ids(scan, probe)
    return MigrationPlan(
        src=src, dest=dest, dest_exists=dc.exists, suggestion=dc.suggestion,
        schema=schema, counts=_counts(mapping.manifest, len(runs), len(items)), methods=mapping.methods(),
        cases=tuple(mapping.case_maps), legacy=tuple(mapping.legacy), unfinished_runs=tuple(probe.unfinished_runs),
        files=len(items), bytes_total=total, bytes_linkable=linkable, free_bytes=dc.free_bytes,
        same_volume=dc.same_volume, longest_path=longest, blockers=tuple(blockers), warnings=tuple(warnings))


@dataclass(frozen=True, slots=True)
class DestCheck:
    """복사본 위치 검사(이름·위치·존재·공간·진행 중인 다른 변환). 변환 창이 칸을 고칠 때마다 다시 본다."""
    dest: str
    exists: bool
    suggestion: str | None
    problems: tuple[str, ...]
    same_volume: bool
    free_bytes: int

    @property
    def ok(self) -> bool:
        return not self.problems and not self.exists


def _need(total: int, linkable: int, link: bool) -> int:
    return int((total - (linkable if link else 0)) * 1.05) + SPACE_MARGIN


def _check_dest(src: str, dest: str, total: int, linkable: int, copier: "TreeCopier", hardlink: bool) -> DestCheck:
    problems: list[str] = []
    try:
        check_dest_name(os.path.basename(dest))
    except MatfitError as e:
        problems.append(e.message)
    if _inside(dest, src):
        problems.append("복사본 위치가 원본 폴더 안이다 — 원본 밖을 고르세요")
    parent = os.path.dirname(dest)
    same, free = False, 0
    if not os.path.isdir(parent):
        problems.append(f"복사본 위치의 상위 폴더가 없다: {parent}")
    else:
        same = copier.same_volume(src, parent)
        free = copier.free_bytes(parent)
        need = _need(total, linkable, same and hardlink)
        if free < need:
            problems.append(f"남은 공간이 모자람: 필요 {_gb(need)} · 남은 {_gb(free)}")
        problems += [f"다른 변환이 진행 중: {t.path}" for t in copier.stale_tmps(parent, os.path.basename(dest))
                     if t.alive]
    exists = copier.exists(dest)
    return DestCheck(dest, exists, suggest_dest(dest, copier.exists) if exists else None, tuple(problems), same, free)


def check_dest(plan: MigrationPlan, dest: str, copier: "TreeCopier", hardlink: bool = True) -> DestCheck:
    """계획의 원본·크기로 다른 복사본 위치를 다시 검사한다(쓰기 없음)."""
    return _check_dest(plan.src, os.path.abspath(dest), plan.bytes_total, plan.bytes_linkable, copier, hardlink)


_DEST_PROBLEMS = ("복사본 위치가 원본 폴더 안", "복사본 위치의 상위 폴더가 없다", "남은 공간이 모자람", "다른 변환이 진행 중")


def source_blockers(plan: MigrationPlan) -> tuple[str, ...]:
    """계획의 막는 것 중 복사본 위치와 무관한 것(원본 링크·작업자·실행 기록)."""
    return tuple(b for b in plan.blockers if not b.startswith(_DEST_PROBLEMS))


def _gb(n: int) -> str:
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f} MB"


# ---------------------------------------------------------------- 변환(§3.1)

class _Progress:
    def __init__(self, cb: Callable[[MigrationProgress], None] | None, clock: Callable[[], float]) -> None:
        self._cb = cb
        self._clock = clock
        self._last = -1e9
        self._phase = ""
        self.state = MigrationProgress("scan", 0, 0, 0, 0)

    def __call__(self, phase: str, done: int, total: int, bytes_done: int = 0, bytes_total: int = 0,
                 force: bool = False) -> None:
        self.state = MigrationProgress(phase, done, total, bytes_done, bytes_total)  # type: ignore[arg-type]
        if self._cb is None:
            return
        now = self._clock()
        if force or phase != self._phase or now - self._last >= _PROGRESS_S:
            self._phase = phase
            self._last = now
            self._cb(self.state)


def _abs(root: str, rel: str) -> str:
    return os.path.join(root, *rel.split("/"))


def _record_combos(combos: Mapping[tuple[str, str], str | None]) -> dict[str, Any]:
    """migration.json의 조합 칸. 한 종류에만 있는 조합 ID는 "combos"(ID → R@h12), 굽힘·CHIT 방법 ID가 같아 두 종류에
    같은 조합 ID가 있으면 그 ID만 "combos_by_kind"(종류 → ID → R@h12)에 둔다(겹침이 없으면 이 칸은 없다)."""
    count: dict[str, int] = {}
    for _, rid in combos:
        count[rid] = count.get(rid, 0) + 1
    flat = {rid: ref for (_, rid), ref in combos.items() if count[rid] == 1}
    out: dict[str, Any] = {"combos": dict(sorted(flat.items()))}
    shared: dict[str, dict[str, str | None]] = {}
    for (kind, rid), ref in sorted(combos.items()):
        if count[rid] > 1:
            shared.setdefault(kind, {})[rid] = ref
    if shared:
        out["combos_by_kind"] = shared
    return out


def _migration_payload(source_name: str, mp: _Mapping, runs_v1: Sequence[str],
                       cancelled: Sequence[str]) -> dict[str, Any]:
    return {
        "format": MIGRATION_FORMAT, "source_name": source_name, "source_schema": V1_SCHEMA,
        "converted_by": APP_BUILD,
        "methods": [{"kind": p.kind, "method_id": p.method_id, "source": p.source, "v1_ref": p.v1_ref,
                     "renamed_from": p.renamed_from, "conditions": list(p.conditions),
                     "applies_to": list(p.applies_to), "cases": list(p.cases), "notes": list(p.notes)}
                    for p in mp.methods()],
        **_record_combos(mp.combos),
        "cases": {c.case_id: {"condition_id": c.condition_id, "old_link": c.old_link} for c in mp.case_maps},
        "unassigned_cases": list(mp.unassigned), "runs_v1": sorted(runs_v1), "cancelled_runs": list(cancelled),
        "warnings": list(mp.warnings),
    }


def _write_v2(files: "ProjectFiles", copier: "TreeCopier", tmp: str, mp: _Mapping, source_name: str,
              runs_v1: Sequence[str], unfinished: Sequence[str]) -> tuple[str, ...]:
    """tmp 안에서 v2로 바꾼다(§3.1-4). 취소한 실행 ID를 돌려준다."""
    files.write_bytes_atomic(PROJECT_V1_FILE, files.read_bytes(PROJECT_FILE), kind="legacy_project")
    for a, b in mp.moves:
        copier.move(_abs(tmp, a), _abs(tmp, b))
    for m, _p in mp.bend_methods:
        files.write_json_atomic(bend_method_path(m.method_id), m, kind="bend_method")
    for r, _p in mp.rig_methods:
        files.write_json_atomic(rig_method_path(r.method_id), r, kind="rig_method")
    made = {BEND_RECIPES_DIR: [m.method_id for m, _ in mp.bend_methods],
            RECIPES_DIR: [r.method_id for r, _ in mp.rig_methods]}
    for kind, base in _KINDS:
        if base not in mp.index_kinds:
            continue
        methods = sorted({*mp.kept_methods[kind], *made[base]})
        data: dict[str, list[str]] = {"recipes": sorted(mp.kept_combos[kind])}
        if methods:
            data["methods"] = methods
        files.write_json_atomic(f"{base}/index.json", data, kind="bend_recipe_index" if kind == "bend"
                                else "rig_recipe_index")
    files.write_json_atomic(PROJECT_FILE, mp.new_manifest, kind="project")
    cancelled: tuple[str, ...] = ()
    db = _abs(tmp, ".runtime/runs.sqlite3")
    if unfinished and os.path.isfile(db):
        cancelled = copier.cancel_runs(db, list(unfinished), RUN_CANCEL_DETAIL)
    files.write_json_atomic(MIGRATION_FILE, _migration_payload(source_name, mp, runs_v1, cancelled),
                            kind="migration_record")
    return cancelled


def _file_sha(copier: "TreeCopier", path: str) -> tuple[str | None, str]:
    """(sha256, 읽지 못한 이유). 복사기로 읽는다(복사와 같은 Windows 긴 경로 접두사·잠김 재시도) — 읽지 못하면 sha None."""
    try:
        return copier.file_sha(path), ""
    except MatfitError as e:
        return None, e.message
    except OSError as e:
        return None, e.strerror or str(e)


def _verify(env: MigrationEnv, src: str, tmp: str, mp: _Mapping, tmp_files: "ProjectFiles",
            copied: Sequence["TreeFile"], linked: set[str], warnings: list[str]) -> list[str]:
    """v2 검사(§3.1-5). 사유 목록(비면 통과)."""
    bad: list[str] = []
    try:
        chk = env.check(tmp)
        m2: ProjectManifest = chk.projects.load()
    except MatfitError as e:
        return [f"v2 프로젝트를 열 수 없다: {e.message}"]
    registry = env.registry(tmp)
    made = {("bend", m.method_id) for m, _ in mp.bend_methods} | {("rig", r.method_id) for r, _ in mp.rig_methods}
    for kind, svc in (("bend", chk.bend), ("rig", chk.rig)):
        for mid in svc.methods():
            try:
                svc.method(mid)
            except MatfitError as e:
                bad.append(f"방법 {mid}을 읽을 수 없다: {e.message}")
                continue
            if (kind, mid) not in made:
                continue
            for i in svc.method_issues(mid):
                if i.severity != "error":
                    continue
                if kind == "rig" and i.path == "rig" and i.code == ErrorCode.NOT_FOUND:
                    msg = f"CHIT {mid}: {i.message}"
                    if msg not in warnings:
                        warnings.append(msg)
                    continue
                bad.append(f"방법 {mid}: {i.message}")
            for p in svc.applies_to(mid):
                try:
                    combo_id(mid, p)
                except MatfitError as e:
                    bad.append(e.message)
    # legacy_v1 밖에 v1 초안·확정본이 없다
    tree = env.copier.scan(tmp)
    rels = {f.rel for f in tree.files}
    for rel in sorted(rels):
        if rel.startswith(LEGACY_DIR + "/"):
            continue
        parts = rel.split("/")
        if parts[0] in (BEND_RECIPES_DIR, RECIPES_DIR) and parts[-1] == "draft.json":
            bad.append(f"legacy_v1 밖에 v1 초안이 남았다: {rel}")
        if parts[0] in (BEND_RECIPES_DIR, RECIPES_DIR) and len(parts) == 4 and parts[-1] == "recipe.json":
            try:
                data = tmp_files.read_json(rel)
            except MatfitError:
                data = None
            if not isinstance(data, Mapping) or not data.get("method_id"):
                bad.append(f"legacy_v1 밖에 method_id 없는 확정 모델이 남았다: {rel}")
    # 케이스: 굽힘 조건 사본·setup 같음, CHIT 방향 = 방법 방향, 값 같음
    old = {c.case_id: c for c in mp.manifest.cases}
    methods_r = {r.method_id: r for r, _ in mp.rig_methods}
    for c in m2.cases:
        o = old.get(c.case_id)
        if o is None:
            bad.append(f"케이스가 늘었다: {c.case_id}")
            continue
        if _norm_case(o) != _norm_case(c):
            bad.append(f"케이스 {c.case_id}의 값이 바뀌었다")
        if c.case_id in mp.bend_keys:
            mid, key = mp.bend_keys[c.case_id]
            try:
                if case_from_condition(chk.bend.method(mid), key, c) != c:
                    bad.append(f"케이스 {c.case_id}: 조건 {mid}:{key} 사본과 다르다")
                if setup_hash(registry, o) != setup_hash(registry, c):
                    bad.append(f"케이스 {c.case_id}: 시험 설정이 바뀌었다")
            except MatfitError as e:
                bad.append(f"케이스 {c.case_id}: {e.message}")
        elif c.condition_id and condition_method(c.condition_id) in methods_r and c.case_id in {
                cm.case_id for cm in mp.case_maps}:
            r = methods_r[condition_method(c.condition_id)]
            if c.orientation != r.chit.side:
                bad.append(f"케이스 {c.case_id}: 방향 {c.orientation} ≠ CHIT 방법 {r.method_id} 방향 {r.chit.side}")
    if len(m2.cases) != len(mp.manifest.cases):
        bad.append("케이스 수가 다르다")
    for what, a, b in (("PKG", mp.manifest.packages, m2.packages), ("시편", mp.manifest.specimens, m2.specimens),
                       ("재료카드", mp.manifest.material_cards, m2.material_cards)):
        if tuple(a) != tuple(b):
            bad.append(f"{what}가 바뀌었다")
    if replace(mp.manifest, schema_version=PROJECT_SCHEMA, cases=m2.cases) != m2:
        bad.append("프로젝트 칸(기준값·탐색 범위·솔버 실행 설정 등)이 바뀌었다")
    # 조합 상태: migration 조합 전부 "재확정 필요"
    table = {(s.kind, s.combo_id): s for k in ("bend", "rig") for s in chk.links.combo_table(k)}
    for kind, rid in mp.combos:
        s = table.get((kind, rid))
        if s is None:
            bad.append(f"PKG별 시험 모델 표에 없다: {rid}")
        elif s.state != "재확정 필요" or not s.reason.startswith("예전 버전 변환"):
            bad.append(f"PKG별 시험 모델 {rid} 상태가 '다시 확정 필요'가 아니다: {s.state} {s.reason}")
    # 파일: 크기 같음, 16 MiB 이하는 sha 같음(하드링크는 같은 inode라 건너뜀)
    sizes = {f.rel: f.size for f in tree.files}
    for f in copied:
        if f.rel in linked:
            continue
        rel2 = mp.moved(f.rel)
        if sizes.get(rel2) != f.size:
            bad.append(f"복사한 파일 크기가 다르다: {f.rel}")
            continue
        if f.size <= SHA_LIMIT:            # 읽지 못한 파일은 건너뛰지 않고 검사 실패로 본다
            (a, why_a), (b, why_b) = _file_sha(env.copier, _abs(src, f.rel)), _file_sha(env.copier, _abs(tmp, rel2))
            if a is None or b is None:
                side, why = ("원본", why_a) if a is None else ("복사본", why_b)
                bad.append(f"복사한 파일을 확인하려고 {side}에서 읽지 못했다: {f.rel} — {why}")
            elif a != b:
                bad.append(f"복사한 파일 내용이 다르다: {f.rel}")
    return bad


def convert_v1(src: str, copier: "TreeCopier", dest: str | None = None, *, env: MigrationEnv,
               hardlink: bool = True, progress: Callable[[MigrationProgress], None] | None = None,
               cancel: Callable[[], bool] | None = None,
               clock: Callable[[], float] = time.monotonic) -> MigrationResult:
    """v1 원본 → v2 복사본(§3.1). 원본에는 쓰지 않는다. 실패·취소하면 tmp를 지운다(못 지우면 message·detail에 tmp)."""
    if copier is not env.copier:
        env = _EnvWith(env, copier)
    pg = _Progress(progress, clock)
    pg("scan", 0, 0, force=True)
    plan = plan_v1(src, dest, env=env, hardlink=hardlink)
    if plan.blockers:
        raise MatfitError(ErrorCode.INVALID_STATE, f"변환할 수 없다: {plan.blockers[0]}",
                          issues=tuple(Issue(ErrorCode.INVALID_STATE, "plan", b) for b in plan.blockers))
    if plan.dest_exists:
        raise _dest_exists(plan.dest, copier)

    def check_cancel() -> None:
        if cancel is not None and cancel():
            raise MatfitError(ErrorCode.CANCELLED, CANCEL_MSG)

    check_cancel()
    src, dest = plan.src, plan.dest
    parent, name = os.path.dirname(dest), os.path.basename(dest)
    warnings: list[str] = [w for w in plan.warnings]
    for t in copier.stale_tmps(parent, name):
        if not t.alive and t.same_host:
            try:
                copier.remove_tree(t.path)
                warnings.append(f"남은 변환 임시 폴더를 지웠다: {t.path}")
            except OSError:
                warnings.append(f"남은 변환 임시 폴더를 지우지 못했다: {t.path}")
    tmp = copier.make_tmp(parent, name)
    try:
        result = _convert_in(src, dest, tmp, plan, env, copier, hardlink, pg, check_cancel, warnings)
    except MatfitError as e:
        raise _cleanup(copier, tmp, e) from e
    except OSError as e:
        err = MatfitError(ErrorCode.INVALID_STATE, f"파일을 쓰거나 읽지 못했다: {e.strerror or e}"
                                                   f"{': ' + str(e.filename) if e.filename else ''}")
        raise _cleanup(copier, tmp, err) from e
    except BaseException as e:
        if isinstance(e, Exception):
            raise _cleanup(copier, tmp, MatfitError(ErrorCode.INTERNAL, f"{type(e).__name__}: {e}")) from e
        _cleanup(copier, tmp, MatfitError(ErrorCode.CANCELLED, CANCEL_MSG))
        raise
    return result


class _EnvWith:
    """env의 복사기만 바꾼 env(convert_v1에 다른 복사기를 준 경우: 시험의 실패 주입 감싸기)."""

    def __init__(self, env: MigrationEnv, copier: "TreeCopier") -> None:
        self._env = env
        self.copier = copier

    def registry(self, root: str) -> "Registry":
        return self._env.registry(root)

    def catalog(self, root: str) -> "ProfileCatalog":
        return self._env.catalog(root)

    def check(self, root: str) -> V2Check:
        return self._env.check(root)

    def recipes(self, root: str) -> "RecipeReader":
        return self._env.recipes(root)


def _dest_exists(dest: str, copier: "TreeCopier") -> MatfitError:
    sug = suggest_dest(dest, copier.exists)
    return MatfitError(ErrorCode.INVALID_STATE, f"대상 폴더가 이미 있다: {dest} — 제안 {sug}",
                       detail=(("suggestion", sug),))


def _cleanup(copier: "TreeCopier", tmp: str, err: MatfitError) -> MatfitError:
    try:
        copier.remove_tree(tmp)
    except Exception:  # noqa: BLE001 - 정리 실패는 message·detail로 알린다
        return MatfitError(err.code, f"{err.message} — 임시 폴더를 지우지 못했다: {tmp} — 직접 지우세요",
                           detail=(*err.detail, ("tmp", tmp)), issues=err.issues)
    return err


def _convert_in(src: str, dest: str, tmp: str, plan: MigrationPlan, env: MigrationEnv, copier: "TreeCopier",
                hardlink: bool, pg: _Progress, check_cancel: Callable[[], None],
                warnings: list[str]) -> MigrationResult:
    copier.files(src, read_only=True)          # 원본을 쓰기 금지로 등록(protect)
    # 3. 복사
    scan = copier.scan(src)
    before = scan.signature()
    items = _copy_items(scan, plan.unfinished_runs)
    link_on = hardlink and plan.same_volume
    total_b = sum(i.file.size for i in items)
    done_b = 0
    linked: set[str] = set()
    copied: list["TreeFile"] = []
    n_link = n_copy = 0
    pg("copy", 0, len(items), 0, total_b, force=True)

    def on_bytes(n: int) -> None:
        nonlocal done_b
        done_b += n
        pg("copy", i_done, len(items), done_b, total_b)

    i_done = 0
    for item in items:
        check_cancel()
        f = item.file
        s, d = _abs(src, f.rel), _abs(tmp, f.rel)
        if item.action == "sqlite":
            copier.copy_sqlite(s, d)
            done_b += f.size
            n_copy += 1
        else:
            how = copier.copy_file(s, d, link=link_on and item.action == "link", cancel=cancel_fn(check_cancel),
                                   on_bytes=on_bytes)
            if how == "linked":
                linked.add(f.rel)
                n_link += 1
            else:
                n_copy += 1
            copied.append(f)
        i_done += 1
        pg("copy", i_done, len(items), done_b, total_b)
    take = getattr(copier, "take_warnings", None)
    if callable(take):
        warnings += [w for w in take() if w not in warnings]
    check_cancel()
    # 4. 변환(tmp 안, 매핑은 tmp 사본에서 다시)
    pg("convert", 0, 1, force=True)
    tmp_files = copier.files(tmp, read_only=False)
    mp = _map(tmp_files, copier.scan(tmp), env, tmp)
    runs_v1 = _run_ids(scan, copier.probe_runtime(src))
    cancelled = _write_v2(tmp_files, copier, tmp, mp, os.path.basename(src), runs_v1, plan.unfinished_runs)
    pg("convert", 1, 1, force=True)
    check_cancel()
    # 5. v2 검사
    pg("verify", 0, 1, force=True)
    bad = _verify(env, src, tmp, mp, tmp_files, copied, linked, warnings)
    if bad and copier.scan(src).signature() != before:   # 복사 중 원본이 바뀌어 사본이 다르면 원본 변경으로 알린다
        raise MatfitError(ErrorCode.INVALID_STATE, SOURCE_CHANGED_MSG)
    if bad:
        raise MatfitError(ErrorCode.INTERNAL, f"v2 검사 실패({len(bad)}건): {bad[0]}",
                          issues=tuple(Issue(ErrorCode.INTERNAL, "v2_check", b) for b in bad))
    pg("verify", 1, 1, force=True)
    check_cancel()
    # 6. 원본 불변 재확인
    if copier.scan(src).signature() != before:
        raise MatfitError(ErrorCode.INVALID_STATE, SOURCE_CHANGED_MSG)
    check_cancel()
    # 7. rename(마무리: 이제 취소를 받지 않는다)
    pg("finish", 0, 1, force=True)
    copier.remove_marker(tmp)
    try:
        copier.rename_dir(tmp, dest)
    except MatfitError as e:
        if dict(e.detail).get("exists"):
            raise _dest_exists(dest, copier) from e
        raise
    pg("finish", 1, 1, force=True)
    return MigrationResult(
        dest=dest, linked_files=n_link, copied_files=n_copy,
        combos_to_reconfirm=_reconfirm_ids(mp.combos), unassigned_cases=tuple(mp.unassigned),
        renamed_methods=tuple(mp.renamed), cancelled_runs=tuple(cancelled),
        warnings=tuple(dict.fromkeys(warnings)))


def _reconfirm_ids(combos: Mapping[tuple[str, str], str | None]) -> tuple[str, ...]:
    """다시 확정할 조합 ID(정렬). 굽힘·CHIT에 같은 조합 ID가 있으면 종류마다 한 번씩(두 번) 나온다."""
    return tuple(rid for rid, _ in sorted((rid, kind) for kind, rid in combos))


def cancel_fn(check_cancel: Callable[[], None]) -> Callable[[], bool]:
    """check_cancel(예외) → copy_file의 cancel(참 = 취소)."""
    def f() -> bool:
        try:
            check_cancel()
        except MatfitError:
            return True
        return False
    return f



# ---------------------------------------------------------------- 화면·CLI 글(§6.2·§6.4, 같은 줄을 쓴다)

_KIND_LABEL = {"bend": "굽힘", "rig": "CHIT"}
_PHASE_LABEL = {"scan": "원본 검사", "copy": "복사", "convert": "변환", "verify": "v2 검사", "finish": "마무리"}


def _size_pair(a: int, b: int) -> str:
    if b >= 1024 ** 3:
        return f"{a / 1024 ** 3:.1f}/{b / 1024 ** 3:.1f} GB"
    return f"{a / 1024 ** 2:.0f}/{b / 1024 ** 2:.0f} MB"


def progress_text(p: MigrationProgress) -> str:
    """단계 글(§3.6): 복사는 "복사 n/N 파일 · a/b GB"."""
    if p.phase == "copy":
        return f"복사 {p.done}/{p.total} 파일 · {_size_pair(p.bytes_done, p.bytes_total)}"
    return _PHASE_LABEL.get(p.phase, p.phase)


def method_line(p: MethodPlan) -> str:
    """방법 한 줄: "굽힘 bend_x — 조건 2 · PKG 1 · 케이스 4"(이름이 바뀌었으면 "(R에서 바뀜)", 메모는 뒤에)."""
    head = f"{_KIND_LABEL.get(p.kind, p.kind)} {p.method_id}"
    if p.renamed_from:
        head += f"({p.renamed_from}에서 바뀜)"
    parts = ([f"조건 {len(p.conditions)}"] if p.kind == "bend" else []) + \
        [f"PKG {len(p.applies_to)}", f"케이스 {len(p.cases)}", *p.notes]
    return f"{head} — {' · '.join(parts)}"


def combo_pairs(methods: Sequence[MethodPlan]) -> set[tuple[str, str]]:
    """(종류 "bend"·"rig", 조합 ID) 전부. 굽힘·CHIT 방법 ID가 같으면 같은 조합 ID가 두 종류에 따로 있다."""
    return {(p.kind, combo_id(p.method_id, pk)) for p in methods for pk in p.applies_to}


def size_line(plan: MigrationPlan, hardlink: bool, dest: DestCheck | None = None) -> str:
    same, free = (plan.same_volume, plan.free_bytes) if dest is None else (dest.same_volume, dest.free_bytes)
    shared = plan.bytes_linkable if (hardlink and same) else 0
    return (f"크기 {_gb(plan.bytes_total)} · 복사하지 않고 같은 파일을 함께 씀(하드링크) {_gb(shared)}"
            f" · 새로 복사 {_gb(plan.bytes_total - shared)} · 남은 공간 {_gb(free)}")


def plan_lines(plan: MigrationPlan, hardlink: bool = True, dest: DestCheck | None = None) -> list[str]:
    """계획 요약(§6.2 1쪽): 개수 줄·방법 줄·다시 확정할 조합·크기."""
    c = dict(plan.counts)
    k = len(plan.unfinished_runs)
    runs = f"실행 {c.get('runs', 0)}" + (f"(끝나지 않은 {k}개는 복사본에서 취소)" if k else "")
    lines = [f"PKG {c.get('packages', 0)} · 시편 {c.get('specimens', 0)} · 케이스 {c.get('cases', 0)}"
             f"(굽힘 {c.get('cases_bend', 0)} · CHIT {c.get('cases_chit', 0)} · 그 밖 {c.get('cases_other', 0)})"
             f" · 데이터 {c.get('datasets', 0)} · {runs}"]
    lines += [method_line(p) for p in plan.methods]
    lines.append(f"다시 확정할 PKG별 시험 모델 {len(combo_pairs(plan.methods))}개")
    lines.append(size_line(plan, hardlink, dest))
    return lines


def result_lines(result: MigrationResult, methods: Sequence[MethodPlan] = ()) -> list[str]:
    """결과(§6.2 3쪽). methods는 계획의 방법(조합 종류·방법 줄)."""
    pairs = combo_pairs(methods)
    todo = set(result.combos_to_reconfirm)
    n = len(result.combos_to_reconfirm)
    bend = sum(1 for k, c in pairs if k == "bend" and c in todo)
    rig = sum(1 for k, c in pairs if k == "rig" and c in todo)
    lines = [f"변환 완료: {result.dest}", f"다시 확정할 PKG별 시험 모델 {n}개(굽힘 {bend} · CHIT {rig})"]
    lines += [method_line(p) for p in methods]
    if result.unassigned_cases:
        lines.append(f"조건을 못 정한 CHIT 케이스 {len(result.unassigned_cases)}개: "
                     f"{', '.join(result.unassigned_cases)} — 2. 모델 > CHIT > 케이스별 하중에서 조건을 고르세요")
    if result.renamed_methods:
        lines.append("이름을 바꾼 방법: " + ", ".join(f"{a} → {b}" for a, b in result.renamed_methods))
    if result.cancelled_runs:
        lines.append("복사본에서 취소한 실행: " + ", ".join(result.cancelled_runs))
    lines.append(f"예전 확정 모델은 {LEGACY_DIR}/에 있습니다(보기만)")
    if result.linked_files:
        lines.append(f"runs/ 파일 {result.linked_files}개는 원본과 공유합니다")
    lines.append("원본은 그대로입니다 — 이전 버전에서 원본을 계속 고치면 복사본에 반영되지 않습니다")
    return lines


__all__ = ["MethodPlan", "CaseMapping", "MigrationPlan", "MigrationProgress", "MigrationResult", "V2Check",
           "MigrationEnv", "read_schema", "plan_v1", "convert_v1", "default_dest", "suggest_dest", "check_dest_name",
           "v1_method_id", "condition_keys", "DEFAULT_MESH", "RUN_CANCEL_DETAIL", "CANCEL_MSG", "SOURCE_CHANGED_MSG",
           "ALREADY_V2_MSG", "LONG_PATH_WARNING", "MESH_DEFAULT_NOTE", "JIG_PER_CONDITION_NOTE", "PROJECT_V1_FILE",
           "progress_text", "method_line", "combo_pairs", "size_line", "plan_lines", "result_lines", "DestCheck",
           "check_dest", "source_blockers"]
