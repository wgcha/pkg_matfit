"""시편 라이브러리 서비스(단계 40): 목록·불러오기·상태·새 버전으로 바꾸기·등록.

- 저장소는 시험 레시피 라이브러리의 것을 폴더만 바꿔 쓴다(`SPECIMEN_SPACE`). 여기서는 버전 내용(`LibrarySpecimen`)과 이 프로젝트의
  PKG·시편을 잇는다.
- 라이브러리에 쓰는 것은 `register`·`set_hidden`뿐이고, 프로젝트에는 `ProjectService.put_library_package`(불러오기·바꾸기)와
  `set_library_link`(등록)로만 쓴다.
- 계획(`plan_*`)은 쓰지 않는다. 실행은 프로젝트 잠금 안에서 같은 계획 코드를 지금 상태로 다시 돌린 뒤 그 결과를 쓴다(계획 = 결과).

계약: docs/contracts/stage40-specimen-library.md.
"""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.cohesive import COHESIVE
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, tape_material_of
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.recipe_library import LibraryRef, ValueChange, format_ref, parse_ref
from ap_pkg_matfit.domain.specimen_library import (CardRef, LibrarySpecimen, SpecimenLink, SpecimenMaterial, back_names,
                                                   changed_values, material_names, material_values, rename_materials,
                                                   shape_values, specimen_kind)

from ._codec import decode, unknown_keys
from .first_specimens import free_id
from .project_folder import folder_name_problem
from .project_service import (MAX_NEW_PACKAGE_ID, MaterialWrite, ProjectManifest, ProjectService, check_package,
                              coupon_card_issue, material_modes_in_use, with_library_package)
from .recipe_library_store import LibraryEntry, LibrarySpace, LibraryVersion, RecipeLibraryStore, safe_error_text

if TYPE_CHECKING:
    from .material_card_library import CardEntry, MaterialCardLibrary
    from .package_import import PackageImportService
    from .recipe_links import RecipeLinkService

_log = logging.getLogger(__name__)
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
CONFIRMED = "확정"                                   # recipe_combos.COMBO_STATES의 확정 상태
NOT_LOADED = "라이브러리에서 불러오거나 등록한 시편이 아닙니다"

StatusState = Literal["none", "same", "changed", "unknown"]
MaterialAction = Literal["new", "same", "keep", "rename"]


def check_specimen_id(specimen_id: str) -> None:
    """라이브러리 시편 이름: 프로젝트의 새 PKG ID로 그대로 쓸 수 있고 폴더 이름으로도 쓸 수 있어야 한다. 어기면 INVALID_INPUT."""
    if not isinstance(specimen_id, str) or not specimen_id.strip():
        raise _error(ErrorCode.INVALID_INPUT, "시편 이름을 입력하세요(예: pkg_std)")
    if not _ID_RE.fullmatch(specimen_id) or specimen_id.endswith("-"):
        raise _error(ErrorCode.INVALID_INPUT, f"시편 이름 형식 오류: {specimen_id!r} — 영문 소문자·숫자·_·-만 쓰고, 첫 글자는 "
                     "소문자나 숫자이며 '-'로 끝나지 않아야 합니다(예: pkg_std)")
    if len(specimen_id) > MAX_NEW_PACKAGE_ID:
        raise _error(ErrorCode.INVALID_INPUT, f"시편 이름은 {MAX_NEW_PACKAGE_ID}자 이내로 정하세요: {specimen_id!r}"
                     f"({len(specimen_id)}자)")
    why = folder_name_problem(specimen_id)
    if why is not None:
        raise _error(ErrorCode.INVALID_INPUT, f"라이브러리 시편 이름으로 쓸 수 없습니다({why}). 다른 이름을 쓰세요")


SPECIMEN_SPACE = LibrarySpace("specimens", "specimen.json", "specimens", "specimen_id", "specimen", "시편", "시편",
                              check_specimen_id)


# ---------------------------------------------------------------- DTO

@dataclass(frozen=True, slots=True)
class SpecimenRow:
    """불러오기 목록 한 줄. specimen = 최신 버전의 내용(읽을 수 없으면 None), loaded = 이 항목을 참조하는 이 프로젝트의 PKG·시편 ID,
    error = 고를 수 없는 사유."""
    entry: LibraryEntry
    specimen: LibrarySpecimen | None
    loaded: tuple[str, ...]
    error: str


@dataclass(frozen=True, slots=True)
class SpecimenPick:
    """불러올 시편 하나. rev None = 최신 버전, rename_materials = 이 프로젝트와 값이 다른 재료를 새 이름으로 넣는다(아니면 이
    프로젝트의 값을 그대로 쓴다)."""
    recipe_id: str
    rev: int | None = None
    rename_materials: bool = False


@dataclass(frozen=True, slots=True)
class MaterialPlan:
    """재료 하나를 어떻게 넣는가. name = 라이브러리 이름, use = 이 프로젝트에서 쓸 이름. action: new(값을 넣는다) · same(그대로 함께
    쓴다) · keep(값이 다르지만 이 프로젝트 값을 쓴다) · rename(새 이름 `use`로 넣는다). changes = 이 프로젝트 값 → 라이브러리 값,
    reason = 이름을 함께 쓸 수 없는 사유(그래서 rename), has_values = 라이브러리에 이 재료의 초기값이나 원본 카드가 있다."""
    name: str
    use: str
    action: MaterialAction
    changes: tuple[ValueChange, ...] = ()
    reason: str = ""
    has_values: bool = True


@dataclass(frozen=True, slots=True)
class LoadPlan:
    """불러오기 계획 하나(쓰기 없음). package_id = 만들 PKG·시편 ID, error = 불러올 수 없는 사유."""
    pick: SpecimenPick
    rev: int
    package_id: str
    materials: tuple[MaterialPlan, ...]
    warnings: tuple[str, ...]
    error: str


@dataclass(frozen=True, slots=True)
class LoadResult:
    """불러오기·바꾸기 결과. error가 있으면 프로젝트는 그대로다. package = 저장한 PKG·시편."""
    recipe_id: str
    rev: int
    package_id: str
    error: str
    package: PackageSpec | None = None


@dataclass(frozen=True, slots=True)
class SpecimenStatus:
    """PKG·시편과 라이브러리의 관계. changes = 참조 버전 → 저장된 시편의 바뀐 형상·재료 이름, material_changes = 그 재료의 초기값
    차이(바뀐 값으로 세지 않는다), latest_rev = 최신 버전(모르면 0), why = 등록할 수 없는 사유, error = 라이브러리를 읽지 못한 사유
    (이 PC에 그 시편·버전이 없을 뿐이면 "")."""
    ref: LibraryRef | None
    state: StatusState
    changes: tuple[ValueChange, ...] = ()
    material_changes: tuple[ValueChange, ...] = ()
    latest_rev: int = 0
    newer: bool = False
    can_register: bool = True
    why: str = ""
    error: str = ""


@dataclass(frozen=True, slots=True)
class UpdatePlan:
    """바꾸기 계획(쓰기 없음). changes = 지금 형상 → 그 버전의 형상, material_changes = 지금 재료 초기값 → 그 버전의 값(`with_values`
    일 때만 바꾼다. 재료 종류·재료카드 포함), affected = 다시 확정해야 하는 조합 ID, shared = 초기값을 바꾸면 함께 바뀌는 다른 PKG·시편 ID."""
    recipe_id: str
    rev: int
    changes: tuple[ValueChange, ...]
    material_changes: tuple[ValueChange, ...]
    affected: tuple[str, ...]
    shared: tuple[str, ...]
    warnings: tuple[str, ...]
    error: str


@dataclass(frozen=True, slots=True)
class RegisterPlan:
    """등록 계획(쓰기 없음). changes = 라이브러리 최신 버전 → 지금 값(형상 다음 재료), same = 최신 버전과 같다(연결만 한다)."""
    recipe_id: str
    is_new: bool
    base_rev: int | None
    next_rev: int
    changes: tuple[ValueChange, ...]
    same: bool
    notes: tuple[str, ...]
    error: str


@dataclass(frozen=True, slots=True)
class _Ready:
    """계획이 정한 저장 내용: PKG·시편, 라이브러리 참조, 함께 넣을 재료, 보관할 원본(가져온 PKG)."""
    package: PackageSpec
    link: SpecimenLink
    writes: tuple[MaterialWrite, ...]
    source: tuple[bytes, Any] | None = None


# ---------------------------------------------------------------- 서비스

class SpecimenLibraryService:
    """시편 라이브러리 ↔ 이 프로젝트의 PKG·시편."""

    def __init__(self, store: RecipeLibraryStore, projects: ProjectService, packages: "PackageImportService",
                 cards: "MaterialCardLibrary | None" = None, links: "RecipeLinkService | None" = None) -> None:
        self._store = store
        self._projects = projects
        self._packages = packages
        self._cards = cards
        self._links = links

    # -------------------------------------------------------------- 목록

    def specimens(self, kinds: Collection[str] | None = None, include_hidden: bool = False) -> tuple[SpecimenRow, ...]:
        """라이브러리 목록(기본 시편 먼저). kinds = 볼 종류(None = 모두). 최신 버전까지 읽어 손상된 항목에 error를 단다."""
        loaded: dict[str, list[str]] = {}
        for k in self._projects.load().library_specimens:
            ref = parse_ref(k.ref)
            if ref is not None:
                loaded.setdefault(ref.recipe_id, []).append(k.package_id)
        with self._library_io():
            entries = self._store.entries(None, include_hidden)
        return tuple(self._row(e, tuple(loaded.get(e.recipe_id, ()))) for e in entries
                     if kinds is None or e.kind in ("", *kinds))

    def _row(self, entry: LibraryEntry, loaded: tuple[str, ...]) -> SpecimenRow:
        if entry.error:
            return SpecimenRow(entry, None, loaded, entry.error)
        try:
            return SpecimenRow(entry, self._version(entry.recipe_id, None)[2], loaded, "")
        except Exception as e:  # noqa: BLE001 - 내용이 이상한 항목 하나가 목록 전체를 막지 않게
            return SpecimenRow(entry, None, loaded, _text(e))

    def specimen(self, recipe_id: str, rev: int | None = None) -> LibrarySpecimen:
        """버전 하나의 내용(None = 최신)."""
        return self._version(recipe_id, rev)[2]

    def set_hidden(self, recipe_id: str, hidden: bool) -> None:
        with self._library_io():
            self._store.set_hidden(recipe_id, hidden)

    # -------------------------------------------------------------- 불러오기

    def plan_load(self, picks: Sequence[SpecimenPick]) -> tuple[LoadPlan, ...]:
        """불러오기 계획(쓰기 없음). 뒤의 시편은 앞의 시편이 넣을 이름과 재료를 반영해 계산한다."""
        m, out = self._projects.load(), []
        for p in picks:
            plan, ready = self._plan_load(m, p)
            if ready is not None:
                m = with_library_package(m, ready.package, ready.link, ready.writes)
            out.append(plan)
        return tuple(out)

    def load(self, picks: Sequence[SpecimenPick]) -> tuple[LoadResult, ...]:
        """고른 시편을 차례로 새 PKG·시편으로 저장한다(있는 것은 바꾸지 않는다). 하나가 실패해도 나머지는 계속한다."""
        out = []
        for p in picks:
            try:
                with self._projects.hold_lock():
                    plan, ready = self._plan_load(self._projects.load(), p)
                    error = plan.error if ready is None else self._save(ready)
            except (MatfitError, OSError) as e:
                out.append(LoadResult(p.recipe_id, p.rev or 0, "", _text(e)))
                continue
            out.append(LoadResult(p.recipe_id, plan.rev, plan.package_id, error, ready.package if ready and not error else None))
        return tuple(out)

    def _plan_load(self, m: ProjectManifest, pick: SpecimenPick) -> tuple[LoadPlan, _Ready | None]:
        rev, pid = pick.rev or 0, ""
        materials: tuple[MaterialPlan, ...] = ()
        warnings: list[str] = []
        try:
            _entry, version, spec = self._version(pick.recipe_id, pick.rev)
            rev = version.rev
            pid = _free_package_id(pick.recipe_id, {p.package_id for p in m.packages})
            materials, writes = self._plan_materials(m, spec, {}, warnings, rename=pick.rename_materials)
            ready = self._ready(pid, pick.recipe_id, version, spec, materials, writes, warnings)
            with_library_package(m, ready.package, ready.link, writes)              # 저장 검사
            return LoadPlan(pick, rev, pid, materials, tuple(warnings), ""), ready
        except (MatfitError, OSError, ValueError) as e:
            return LoadPlan(pick, rev, pid, materials, tuple(warnings), _text(e)), None

    def _ready(self, package_id: str, recipe_id: str, version: LibraryVersion, spec: LibrarySpecimen,
               materials: Sequence[MaterialPlan], writes: Sequence[MaterialWrite], warnings: list[str]) -> _Ready:
        """버전 내용 + 재료 계획 → 저장할 것. 가져온 PKG는 원본을 다시 읽어 만든다."""
        names = {p.name: p.use for p in materials if p.name != p.use}
        package = rename_materials(replace(spec.package, package_id=package_id), names)
        source = None
        if package.imported is not None:
            data = self._blob(recipe_id, package.imported.source_sha256)
            package, preview = self._packages.rebuild(package, data)
            source = (data, preview)
        link = SpecimenLink(package_id, format_ref(recipe_id, version.rev, version.sha256), tuple(sorted(names.items())))
        return _Ready(package, link, tuple(writes), source)

    def _save(self, ready: _Ready) -> str:
        """계획대로 저장하고 실패 사유를 돌려준다("" = 저장함). 프로젝트 저장은 한 번이라 실패하면 프로젝트는 그대로다."""
        try:
            if ready.source is not None:
                self._packages.store(ready.package, *ready.source)
            self._projects.put_library_package(ready.package, ready.link, ready.writes)
            return ""
        except (MatfitError, OSError, ValueError) as e:
            return _text(e)

    # -------------------------------------------------------------- 재료

    def _plan_materials(self, m: ProjectManifest, spec: LibrarySpecimen, names: Mapping[str, str], warnings: list[str], *,
                        package_id: str = "", rename: bool = False, overwrite: bool = False,
                        ) -> tuple[tuple[MaterialPlan, ...], tuple[MaterialWrite, ...]]:
        """버전의 재료마다 이 프로젝트에 어떻게 넣을지(계약 §4·§5). package_id = 바꿔 넣을 시편("" = 새 시편), names = 그 시편이 이미
        쓰는 재료(라이브러리 → 프로젝트), rename = 값이 다른 재료를 새 이름으로, overwrite = 값이 다른 재료를 라이브러리 값으로 바꾼다."""
        others = tuple(p for p in m.packages if p.package_id != package_id)
        used, given = _materials_in(m), set(names.values())
        modes = material_modes_in_use(replace(m, packages=others))
        base = m.baseline.as_dict()
        taken = {*used, *given, *(x.name for x in spec.materials)}
        plans, writes = [], []
        for lib in spec.materials:
            kept, use = lib.name in names, names.get(lib.name, lib.name)
            own, entry = m.card_link(use), self._card(lib)
            now = {k.partition(".")[2]: v for k, v in base.items() if k.partition(".")[0] == use}
            values = dict(self._known_values(lib, warnings))
            mine, theirs = dict[str, object](now), dict[str, object](values)
            if own is not None and own.kind == "raw":              # 원본 카드 재료는 값이 없어 카드로 견준다
                mine["card"] = self._projects.card_name(own)
            if lib.card is not None and lib.card.kind == "raw":
                theirs["card"] = lib.card.name or lib.card.card_id
            has = bool(now) or own is not None
            changes = changed_values(*({f"materials.{lib.name}.{k}": v for k, v in x.items()} for x in (mine, theirs))) \
                if theirs and (has or kept) else ()
            if not kept and use in given:                          # 새 이름으로 넣었던 다른 재료가 이 이름을 쓴다
                reason = "이 시편의 다른 재료가 이 이름을 쓰고 있습니다"
            else:
                reason = _clash(m, spec.package, lib.name, use, modes)
                if not reason and entry is not None and not has and not kept:
                    reason = _card_block(others, use, entry.kind)
            action: MaterialAction = "same"
            if reason or (changes and rename):
                use = free_id(lib.name, taken)
                taken.add(use)
                action = "rename"
            elif use not in used or (not kept and not has and (theirs or lib.card is not None or lib.family)):
                action = "new"
            elif changes:
                action = "keep"
            plans.append(MaterialPlan(lib.name, use, action, changes, reason, bool(theirs)))
            if action == "keep" and not overwrite or action == "same":
                continue
            lost = ""                                              # 재료카드를 연결하지 못하는 사유
            if lib.card is not None and entry is None:
                lost = f"재료카드 {lib.card.name or lib.card.card_id}이(가) 이 PC에 없어"
            elif entry is not None and action == "keep" and (why := _card_block(others, use, entry.kind)):
                entry, lost = None, f"{why}. 그래서"
            if action == "keep" and entry is None:
                if not values:
                    warnings.append(f"재료 {use}: {lost or '라이브러리에 넣을 값이 없어'} 지금 값을 그대로 둡니다")
                    continue
                values = {**now, **values}                         # 라이브러리에 없는 값은 지우지 않는다
            if lost:
                warnings.append(f"재료 {lib.name}: {lost} {'값만 넣습니다' if values else '값을 직접 넣으세요'}")
            sharing = [p.package_id for p in others if use in material_names(p)]
            if action == "new" and sharing and (values or entry is not None):
                warnings.append(f"재료 {use}: 이 프로젝트에 값이 없어 라이브러리 값을 넣습니다. 같은 재료를 쓰는 {', '.join(sharing)}에도 쓰입니다")
            writes.append(MaterialWrite(use, tuple(sorted(values.items())), self._family(
                lib, "" if action == "keep" else m.family_of(use) or "", warnings), entry))
        return tuple(plans), tuple(writes)

    def _known_values(self, lib: SpecimenMaterial, warnings: list[str]) -> Iterator[tuple[str, float]]:
        """이 프로그램이 아는 유한한 초기값만(더 새 버전이 등록한 값은 알리고 뺀다)."""
        specs, skipped = self._projects.material_specs(), []
        for k, v in lib.values:
            if k in specs and math.isfinite(v):
                yield k, float(v)
            else:
                skipped.append(k)
        if skipped:
            warnings.append(f"재료 {lib.name}: 이 버전에서 쓸 수 없는 값은 넣지 않습니다({', '.join(skipped)})")

    def _family(self, lib: SpecimenMaterial, mine: str, warnings: list[str]) -> str:
        """함께 넣을 재료 종류("" = 이 프로젝트에서 정한 것(`mine`)을 두거나 넣을 것이 없다)."""
        if mine or not lib.family or self._projects.knows_family(lib.family):
            return "" if mine else lib.family
        warnings.append(f"재료 {lib.name}: 이 버전의 참고값표에 없는 재료 종류는 넣지 않습니다({lib.family})")
        return ""

    def _card(self, lib: SpecimenMaterial) -> "CardEntry | None":
        """등록할 때의 재료카드가 이 PC의 재료카드 라이브러리에 같은 내용으로 있으면 그 항목."""
        ref = lib.card
        if ref is None or self._cards is None:
            return None
        try:
            entry = self._cards.card_files(ref.card_id)[0]
        except (MatfitError, OSError) as e:
            _log.info("시편 라이브러리: 재료카드 %s를 쓸 수 없음: %s", ref.card_id, e)
            return None
        return entry if entry.sha256 == ref.sha256 else None

    # -------------------------------------------------------------- 상태

    def status(self, package_id: str) -> SpecimenStatus:
        """저장된 PKG·시편의 라이브러리 상태. 없는 PKG·시편이면 NOT_FOUND."""
        m = self._projects.load()
        pkg = _package(m, package_id)
        why = _register_block(pkg)
        link = m.library_link(package_id)
        ref = parse_ref(link.ref) if link is not None else None
        if link is None or ref is None:
            return SpecimenStatus(None, "none", can_register=not why, why=why)
        latest, newer, error = 0, False, ""
        state: StatusState = "unknown"
        changes: tuple[ValueChange, ...] = ()
        values: tuple[ValueChange, ...] = ()
        try:
            with self._library_io():
                entry = self._store.entry(ref.recipe_id)
            last = entry.latest
            latest = last.rev if last is not None else 0
            mine = entry.version(ref.rev)
            same_file = mine is not None and mine.sha256.startswith(ref.sha12)
            newer = latest > ref.rev or (mine is not None and mine.builtin and not same_file)
            if same_file:
                was, now = self._version(ref.recipe_id, ref.rev)[2], self._content(m, pkg, link)
                changes = changed_values(shape_values(was.package), shape_values(now.package))
                values = _value_changes(was, now)
                state = "changed" if changes else "same"
        except MatfitError as e:
            _log.info("시편 %s의 라이브러리 상태를 알 수 없다: %s", package_id, e.message)
            if e.code != ErrorCode.NOT_FOUND:
                error = e.message
        return SpecimenStatus(ref, state, changes, values, latest, newer, not why, why, error)

    # -------------------------------------------------------------- 새 버전으로 바꾸기

    def plan_update(self, package_id: str, rev: int | None = None, with_values: bool = False) -> UpdatePlan:
        """PKG·시편을 참조한 라이브러리 시편의 `rev`(None = 최신)로 바꾸는 계획(쓰기 없음)."""
        return self._plan_update(self._projects.load(), package_id, rev, with_values)[0]

    def update(self, package_id: str, rev: int | None = None, with_values: bool = False) -> LoadResult:
        """형상을 그 버전으로 바꾼다(ID 유지). `with_values`면 재료 초기값도 바꾼다."""
        with self._projects.hold_lock():
            plan, ready = self._plan_update(self._projects.load(), package_id, rev, with_values)
            error = plan.error if ready is None else self._save(ready)
        return LoadResult(plan.recipe_id, plan.rev, package_id, error, ready.package if ready and not error else None)

    def _plan_update(self, m: ProjectManifest, package_id: str, rev: int | None, with_values: bool,
                     ) -> tuple[UpdatePlan, _Ready | None]:
        old, link = _package(m, package_id), m.library_link(package_id)
        ref = parse_ref(link.ref) if link is not None else None
        if link is None or ref is None:
            return UpdatePlan("", rev or 0, (), (), (), (), (), NOT_LOADED), None
        to, warnings = rev or 0, []
        try:
            _entry, version, spec = self._version(ref.recipe_id, rev)
            to = version.rev
            mine = set(material_names(old))
            given = dict(link.materials)
            names = {x.name: given[x.name] for x in spec.materials if given.get(x.name) in mine}
            names |= {x.name: x.name for x in spec.materials if x.name in mine - set(names.values()) and x.name not in names}
            plans, writes = self._plan_materials(m, spec, names, warnings, package_id=package_id, overwrite=with_values)
            ready = self._ready(package_id, ref.recipe_id, version, spec, plans, writes, warnings)
            after = with_library_package(m, ready.package, ready.link, writes)
            warnings += [f"재료 {p.name}은(는) {p.use}(으)로 넣습니다: {p.reason}" for p in plans if p.reason]
            full = writes if with_values else self._plan_materials(m, spec, names, [], package_id=package_id, overwrite=True)[1]
            keep = {p.use for p in plans if p.action == "keep"}
            over = [w for w in full if w.material in keep]                          # 켜면 실제로 바뀌는 재료
            values = tuple(c for w in over for c in self._write_changes(m, w))
            shared = {w.material for w in over}
            return UpdatePlan(
                ref.recipe_id, to, changed_values(shape_values(old), shape_values(ready.package)), values,
                self._lost(old, _package(after, package_id)),
                tuple(p.package_id for p in m.packages if p.package_id != package_id and shared & set(material_names(p))),
                tuple(warnings), ""), ready
        except (MatfitError, OSError, ValueError) as e:
            return UpdatePlan(ref.recipe_id, to, (), (), (), (), tuple(warnings), _text(e)), None

    def _write_changes(self, m: ProjectManifest, w: MaterialWrite) -> tuple[ValueChange, ...]:
        """재료 하나를 라이브러리 것으로 바꿀 때 바뀌는 값·재료 종류·재료카드."""
        now = self._material(m, w.material)
        card = CardRef(w.card.card_id, w.card.name, w.card.sha256, w.card.kind) if w.card is not None else None
        return changed_values(material_values([now]), material_values(
            [SpecimenMaterial(w.material, w.values, w.family or now.family, card)]))

    def _lost(self, old: PackageSpec, new: PackageSpec) -> tuple[str, ...]:
        """형상을 바꾸면 확정이 풀리는 조합 ID."""
        if self._links is None or package_geometry_hash(old) == package_geometry_hash(new):
            return ()
        return tuple(s.combo_id for s in self._links.combo_table() if s.package_id == old.package_id and s.state == CONFIRMED)

    # -------------------------------------------------------------- 등록

    def register_targets(self, package_id: str) -> tuple[str, ...]:
        """갱신할 수 있는 같은 종류의 라이브러리 시편: 이 시편이 참조하는 것(숨겼어도) 먼저, 이어 목록 순서. 손상된 것은 뺀다."""
        m = self._projects.load()
        kind, link = specimen_kind(_package(m, package_id)), m.library_link(package_id)
        ref = parse_ref(link.ref) if link is not None else None
        with self._library_io():
            rows = [e for e in self._store.entries(kind, include_hidden=True) if e.kind == kind and not e.error]
        first = ref.recipe_id if ref is not None else None
        return (*(e.recipe_id for e in rows if e.recipe_id == first),
                *(e.recipe_id for e in rows if e.recipe_id != first and not e.hidden))

    def plan_register(self, package_id: str, recipe_id: str, new: bool) -> RegisterPlan:
        """등록 계획(쓰기 없음): `new`면 새 시편 `recipe_id`, 아니면 그 시편의 다음 버전. 비교는 늘 최신 버전 대비다."""
        m = self._projects.load()
        pkg, link = _package(m, package_id), m.library_link(package_id)
        base_rev, next_rev, notes, error = None, 1, [], ""
        changes: tuple[ValueChange, ...] = ()
        try:
            if new:
                self._check_new_id(recipe_id)
            else:
                last, was = self._target(recipe_id, pkg)
                base_rev, next_rev = last.rev, last.rev + 1
                changes = _all_changes(was, self._content(m, pkg, link, recipe_id))
                ref = parse_ref(link.ref) if link is not None else None
                if ref is not None and ref.recipe_id == recipe_id:
                    if ref.rev < last.rev:
                        since = f"v{ref.rev + 1}" if last.rev == ref.rev + 1 else f"v{ref.rev + 1}~v{last.rev}"
                        notes.append(f"지금 시편은 v{ref.rev}에서 시작했습니다. {since}에서 바뀐 값도 지금 값으로 바뀝니다")
                    notes += [f"재료 {mine}은(는) 라이브러리 이름 {lib}(으)로 넣습니다"
                              for mine, lib in back_names(pkg, link.materials).items()]  # type: ignore[union-attr]
            error = _register_block(pkg)
        except MatfitError as e:
            error = e.message
        return RegisterPlan(recipe_id, new, base_rev, next_rev, changes, not new and not error and not changes, tuple(notes), error)

    def register(self, package_id: str, recipe_id: str, new: bool, base_rev: int | None, note: str = "") -> LibraryVersion:
        """저장된 PKG·시편을 라이브러리에 등록하고 참조를 그 버전으로 쓴다. 최신 버전과 같으면 새 버전을 만들지 않고 참조만 쓴다.
        `base_rev`가 최신이 아니면 CONFLICT."""
        m = self._projects.load()
        pkg, link = _package(m, package_id), m.library_link(package_id)
        why = _register_block(pkg)
        if why:
            raise _error(ErrorCode.INVALID_STATE, why)
        content = self._content(m, pkg, link, "" if new else recipe_id)
        version: LibraryVersion | None = None
        if not new:
            if base_rev is None:
                raise _error(ErrorCode.INVALID_INPUT, "갱신할 때는 기준 버전이 필요합니다")
            last, was = self._target(recipe_id, pkg)
            version = last if not _all_changes(was, content) else None
        added = version is None
        if version is None:
            imp = pkg.imported
            blobs = {_blob_name(imp.source_sha256): self._packages.source(pkg)} if imp is not None else {}
            with self._library_io():
                version = self._store.add_version(recipe_id, specimen_kind(pkg), to_jsonable(content), {},  # type: ignore[arg-type]
                                                  note, None if new else base_rev, blobs)
        names = tuple(sorted((lib, mine) for mine, lib in self._names(pkg, link, "" if new else recipe_id).items()))
        try:
            self._projects.set_library_link(SpecimenLink(package_id, format_ref(recipe_id, version.rev, version.sha256), names))
        except (MatfitError, OSError, ValueError) as e:
            done = f"라이브러리에는 {recipe_id} v{version.rev}로 등록했지만, " if added else ""
            raise _error(ErrorCode.INVALID_STATE, f"{done}{package_id}에 {recipe_id} v{version.rev} 연결을 저장하지 못했습니다: "
                         f"{_text(e)}. {recipe_id} 갱신으로 다시 등록하면 새 버전 없이 연결만 합니다") from e
        return version

    def _target(self, recipe_id: str, pkg: PackageSpec) -> tuple[LibraryVersion, LibrarySpecimen]:
        entry, last, was = self._version(recipe_id, None)
        if entry.kind != specimen_kind(pkg):
            raise _error(ErrorCode.INVALID_INPUT, f"종류가 다른 시편입니다: {recipe_id}. 새 시편으로 등록하세요")
        return last, was

    def _check_new_id(self, recipe_id: str) -> None:
        check_specimen_id(recipe_id)
        try:
            with self._library_io():
                entry = self._store.entry(recipe_id)
        except MatfitError as e:
            if e.code == ErrorCode.NOT_FOUND:
                return
            raise
        raise _error(ErrorCode.INVALID_INPUT, f"라이브러리에 이미 있는 시편 이름입니다: {recipe_id}{'(숨긴 시편)' if entry.hidden else ''}")

    def _names(self, pkg: PackageSpec, link: SpecimenLink | None, recipe_id: str) -> dict[str, str]:
        """새 이름으로 넣은 재료를 라이브러리 이름으로 되돌리는 표. 참조하는 시편(`recipe_id`)과 견주거나 그 시편을 갱신할 때만 쓴다."""
        ref = parse_ref(link.ref) if link is not None else None
        return back_names(pkg, link.materials) if link is not None and ref is not None and ref.recipe_id == recipe_id else {}

    def _content(self, m: ProjectManifest, pkg: PackageSpec, link: SpecimenLink | None, recipe_id: str | None = None,
                 ) -> LibrarySpecimen:
        """지금 PKG·시편 → 라이브러리 형식. recipe_id = 견주거나 갱신할 시편(None = 참조하는 시편, "" = 새 시편)."""
        ref = parse_ref(link.ref) if link is not None else None
        names = self._names(pkg, link, ref.recipe_id if recipe_id is None and ref is not None else recipe_id or "")
        out = [replace(self._material(m, mat), name=names.get(mat, mat)) for mat in material_names(pkg)]
        return LibrarySpecimen(rename_materials(replace(pkg, package_id=""), names), tuple(sorted(out, key=lambda x: x.name)))

    def _material(self, m: ProjectManifest, name: str) -> SpecimenMaterial:
        """이 프로젝트의 재료 하나(초기값·재료 종류·재료카드)."""
        lk = m.card_link(name)
        card = None if lk is None else CardRef(lk.card_id, self._projects.card_name(lk), lk.sha256, lk.kind)
        values = tuple(sorted((k.partition(".")[2], float(v)) for k, v in m.baseline.as_dict().items() if k.partition(".")[0] == name))
        return SpecimenMaterial(name, values, m.family_of(name) or "", card)

    # -------------------------------------------------------------- 공용

    @contextmanager
    def _library_io(self) -> Iterator[None]:
        """라이브러리 폴더 문제(권한·끊긴 드라이브 등)를 화면이 다루는 오류로 바꾼다."""
        try:
            yield
        except OSError as e:
            _log.warning("시편 라이브러리 폴더 오류: %s", e)
            raise _error(ErrorCode.INVALID_STATE, "시편 라이브러리 폴더를 쓸 수 없습니다: "
                                                  f"{safe_error_text(e, self._store.root)}") from e

    def _blob(self, recipe_id: str, sha256: str) -> bytes:
        with self._library_io():
            return self._store.blob(recipe_id, _blob_name(sha256))

    def _version(self, recipe_id: str, rev: int | None) -> tuple[LibraryEntry, LibraryVersion, LibrarySpecimen]:
        """항목·버전(None = 최신)·내용. 없으면 NOT_FOUND, 내용이 형식과 다르면 INVALID_STATE."""
        with self._library_io():
            entry = self._store.entry(recipe_id)
            version = entry.latest if rev is None else entry.version(rev)
            if version is None:
                raise _error(ErrorCode.NOT_FOUND, f"라이브러리의 시편 {recipe_id}에 없는 버전입니다: v{rev}")
            body = self._store.content(recipe_id, version.rev)["body"]
        try:
            spec = decode(LibrarySpecimen, body)
            if lost := unknown_keys(LibrarySpecimen, body):             # 버리고 읽으면 다시 등록할 때 그 값이 사라진다
                raise ValueError(f"모르는 칸 {', '.join(lost)}")
            check_package(replace(spec.package, package_id=recipe_id))
            if specimen_kind(spec.package) != entry.kind:
                raise ValueError(f"종류 {specimen_kind(spec.package)}")
        except (MatfitError, ValueError) as e:
            _log.warning("시편 라이브러리 %s v%s 내용을 쓸 수 없음: %s", recipe_id, version.rev, e)
            raise _error(ErrorCode.INVALID_STATE, f"라이브러리의 시편 {recipe_id} v{version.rev} 내용을 읽을 수 없습니다(더 새 버전의 "
                                                  "프로그램이 등록했거나 파일이 손상됐습니다)") from e
        return entry, version, spec


# ---------------------------------------------------------------- 모듈 함수

def _error(code: ErrorCode, msg: str, detail: tuple[tuple[str, str], ...] = ()) -> MatfitError:
    return MatfitError(code, msg, detail=detail, issues=(Issue(code, "specimen_id", msg),))


def _text(e: Exception) -> str:
    """실패 사유 글(절대 경로 없이). 원래 오류는 로그에만 남긴다."""
    if not isinstance(e, MatfitError):
        _log.warning("시편 라이브러리 작업 실패: %s: %s", type(e).__name__, e)
    return safe_error_text(e)


def _blob_name(sha256: str) -> str:
    return f"{sha256}.k"


def _package(m: ProjectManifest, package_id: str) -> PackageSpec:
    pkg = m.package(package_id)
    if pkg is None:
        raise _error(ErrorCode.NOT_FOUND, f"프로젝트에 없는 PKG·시편입니다: {package_id}")
    return pkg


def _register_block(pkg: PackageSpec) -> str:
    """이 저장본을 등록할 수 없는 사유(등록할 수 있으면 "")."""
    if not pkg.package_id:
        return "이 PKG는 ID가 없습니다. ID를 정해 저장한 뒤 등록하세요."
    try:
        check_package(pkg)
    except MatfitError as e:
        return e.message
    return ""


def _materials_in(m: ProjectManifest) -> set[str]:
    """프로젝트에서 이미 쓰는 재료 이름(시편·기준값·카드 연결·재료 종류)."""
    return {*(n for p in m.packages for n in material_names(p)), *(k.partition(".")[0] for k in m.baseline.as_dict()),
            *(lk.material for lk in m.material_cards), *(f.material for f in m.material_families)}


def _free_package_id(base: str, taken: Collection[str]) -> str:
    """겹치지 않는 PKG·시편 ID: base, `base_2`, `base_3` …(새 ID 한도 안)."""
    out, n = base, 1
    while out in taken:
        n += 1
        tail = f"_{n}"
        out = base[:MAX_NEW_PACKAGE_ID - len(tail)] + tail
    return out


def _value_changes(was: LibrarySpecimen, now: LibrarySpecimen) -> tuple[ValueChange, ...]:
    """재료 초기값·종류·카드의 차이. 두 쪽에 다 있는 재료만 본다(재료 이름이 바뀐 것은 형상 쪽에 나온다)."""
    both = {x.name for x in was.materials} & {x.name for x in now.materials}
    return changed_values(*(material_values(x for x in s.materials if x.name in both) for s in (was, now)))


def _all_changes(was: LibrarySpecimen, now: LibrarySpecimen) -> tuple[ValueChange, ...]:
    return (*changed_values(shape_values(was.package), shape_values(now.package)),
            *changed_values(material_values(was.materials), material_values(now.materials)))


def _clash(m: ProjectManifest, package: PackageSpec, name: str, use: str, modes: Mapping[str, set[str]]) -> str:
    """라이브러리 시편 `package`의 재료 `name`이 프로젝트의 재료 이름 `use`를 함께 쓸 수 없는 사유(쓸 수 있으면 "")."""
    here = modes.get(use, set())
    if here and (COHESIVE in here) != (tape_material_of(package) == name):
        return "점착 요소(테이프) 재료와 다른 재료는 이름을 함께 쓸 수 없습니다"
    link = m.card_link(use)
    return "이 프로젝트의 같은 이름 재료에 재료카드가 연결돼 있습니다" if link is not None and \
        coupon_card_issue(package, name, link.kind) else ""


def _card_block(packages: Sequence[PackageSpec], material: str, card_kind: str) -> str:
    """이 재료 이름을 함께 쓰는 시편 때문에 재료카드를 연결할 수 없는 사유(연결할 수 있으면 "")."""
    who = [p.package_id for p in packages if coupon_card_issue(p, material, card_kind)]
    return f"같은 재료를 쓰는 {', '.join(who)}에는 {'원본 카드' if card_kind == 'raw' else '재료카드'}를 쓸 수 없습니다" if who else ""


__all__ = ["LoadPlan", "LoadResult", "MaterialPlan", "RegisterPlan", "SPECIMEN_SPACE", "SpecimenLibraryService", "SpecimenPick",
           "SpecimenRow", "SpecimenStatus", "UpdatePlan", "check_specimen_id"]
