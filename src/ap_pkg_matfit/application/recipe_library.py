"""시험 레시피 라이브러리 서비스(단계 25 §7): 목록·불러오기·상태·새 버전으로 바꾸기·등록.

- 저장소(`recipe_library_store`)는 뜻 없는 JSON만, 종류별 어댑터(`recipe_library_kinds`)는 방법 DTO만 안다. 이 서비스는 둘을
  잇고 시험 종류로 갈라지지 않는다. 방법의 공통 칸(ID·적용 대상·라이브러리 참조·메모)만 직접 다룬다.
- 라이브러리에 쓰는 것은 `register`·`set_hidden`뿐이다. 프로젝트에는 방법(`RecipeLinkService.save_method`)과 시험기 설정
  (`ProjectRigs`)만 쓰고, 케이스를 만들지 않는다.
- 계획(`plan_*`)은 쓰지 않는다. 불러오기·바꾸기는 같은 계획 코드를 지금 상태로 다시 돌린 뒤 그 결과를 쓴다(계획 = 결과):
  시험기 설정은 `ProjectRigs.trial()` 사본에서 먼저 맞춰 보고, 방법은 확정 서비스의 `check_method`로 저장 검사까지 한다.
- 폴더 문제(OSError)는 `MatfitError`(INVALID_STATE)로 바꿔 낸다. 글에는 절대 경로를 넣지 않고 원래 오류는 로그에 남긴다.

계약: docs/contracts/stage25-recipe-library.md §6·§7.
"""
from __future__ import annotations

import logging
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.labels import internal_error
from ap_pkg_matfit.domain.recipe_library import LibraryRef, ValueChange, diff_values, format_ref, parse_ref

from .recipe_combos import METHOD_ID_MAX, check_method_id, combo_id
from .recipe_library_kinds import (
    RECIPE_LIBRARY_KINDS, RecipeLibraryKind, RecipeLibraryKinds, missing_rig_error, unfit_rig_error,
)
from .recipe_library_store import (
    LibraryEntry, LibraryVersion, RecipeLibraryStore, check_recipe_id, safe_error_text,
)
from .rig_library import ProjectRigs, RigMatch, TrialRigs

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.rig import RigConfig

    from .project_service import ProjectManifest, ProjectService
    from .recipe_links import RecipeLinkService

_log = logging.getLogger(__name__)

RigChoice = Literal["add", "replace"]
StatusState = Literal["none", "same", "changed", "unknown"]
CONFIRMED = "확정"                                   # recipe_combos.COMBO_STATES의 확정 상태

NOT_LOADED = "라이브러리에서 불러온 시험 레시피가 아닙니다"
NOT_CONFIRMED = "{subject}별 확정이 없습니다. 먼저 [시험 레시피 확정]으로 확정하세요"
NOT_ALL_CONFIRMED = ("확정하지 않은 {subject}이 있습니다: {targets}. {subject}마다 쓰는 값이 달라 대상 {subject}을 모두 확정해야 "
                     "등록할 수 있습니다")
# 원본이 바뀌어도 조합은 확정 상태라 [시험 레시피 확정]이 꺼져 있고 [복사]는 저장 검사에 걸린다. 값을 고쳐 저장하면 지금
# 원본의 설정으로 저장되어 재확정 필요가 된다(시험기를 쓰는 패널의 저장 규칙)
SOURCE_CHANGED = ("시험기 {rig}의 원본이 확정 뒤 바뀌었습니다. 시험기 설정을 확인하고, 값을 하나 바꿔 [미리보기]를 누른 다음 "
                  "원래 값으로 되돌려 [시험 레시피 확정]으로 다시 확정한 뒤 등록하세요")
OTHER_KIND = "other_kind"                           # 같은 ID의 다른 시험 레시피(오류 detail의 reason)


# ---------------------------------------------------------------- DTO

@dataclass(frozen=True, slots=True)
class RecipeRow:
    """불러오기 목록 한 줄. test·side = "시험"·"방향" 글, rig_id = 저장된 시험기(기본 레시피처럼 불러올 때 고르거나 시험기를
    쓰지 않으면 ""), loaded = 이 프로젝트에서 이 레시피를 참조하는 방법 ID, error = 고를 수 없는 사유(정상이면 "")."""
    entry: LibraryEntry
    test: str
    side: str
    rig_id: str
    loaded: tuple[str, ...]
    error: str


@dataclass(frozen=True, slots=True)
class LoadPick:
    """불러올 레시피 하나. rev None = 최신 버전, method_id None = 레시피 ID(이미 있으면 `<id>_2`, `_3` …),
    rig_choice = 시험기 설정이 다르고 다른 시험 레시피가 그 시험기를 쓸 때(`RigMatch.action == "conflict"`)만 쓴다."""
    recipe_id: str
    rev: int | None = None
    method_id: str | None = None
    rig_choice: RigChoice = "add"


@dataclass(frozen=True, slots=True)
class PackageCheck:
    """적용할 PKG 하나의 치수 검사 글. 오류가 있어도 불러오기는 한다(불러온 뒤 고친다)."""
    package_id: str
    errors: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LoadPlan:
    """불러오기 계획 하나(쓰기 없음). rig = 시험기 판정(시험기를 쓰지 않거나 판정 전에 실패하면 None), affected = 고른
    `rig_choice`대로 하면 재확정이 필요해지는 확정 조합 ID("add"면 없다), checks = 실제로 적용할 PKG만, error = 불러올 수
    없는 사유, shared = 시험기 설정을 바꾸면 그 설정이 함께 바뀌는 다른 시험 레시피(방법 ID, 확정하지 않은 것과 함께 고른
    앞 레시피도 — "add"면 없다), rig_id_used = 고른 시험기(`rig_id`)로 이 레시피를 채웠다(값이 저장된 레시피와 시험기를
    쓰지 않는 종류는 False)."""
    pick: LoadPick
    rev: int
    method_id: str
    rig: RigMatch | None
    affected: tuple[str, ...]
    checks: tuple[PackageCheck, ...]
    warnings: tuple[str, ...]
    error: str
    shared: tuple[str, ...] = ()
    rig_id_used: bool = False


@dataclass(frozen=True, slots=True)
class LoadResult:
    """불러오기·바꾸기 결과. error가 있으면 그 레시피는 저장되지 않았다. added_rig = 함께 추가한 새 시험기 ID(없으면
    "". 실패했는데 되돌리지도 못했으면 남은 시험기)."""
    recipe_id: str
    rev: int
    method_id: str
    error: str
    added_rig: str = ""


@dataclass(frozen=True, slots=True)
class LibraryStatus:
    """방법과 라이브러리의 관계. changes = 참조 버전 → 저장된 방법의 바뀐 값, latest_rev = 라이브러리 최신 버전(모르면 0),
    newer = 새 버전이 있다, why = 등록할 수 없는 사유, error = 라이브러리(그 버전)를 읽지 못한 사유(state는 "unknown". 이
    PC에 그 레시피·버전이 없을 뿐이면 "")."""
    ref: LibraryRef | None
    state: StatusState
    changes: tuple[ValueChange, ...]
    latest_rev: int
    newer: bool
    can_register: bool
    why: str
    error: str = ""


@dataclass(frozen=True, slots=True)
class UpdatePlan:
    """바꾸기 계획(쓰기 없음). changes = 지금 값 → 그 버전의 값, affected = 재확정이 필요해지는 확정 조합 ID(이 방법의
    조합 먼저, 시험기 설정을 바꾸면 그 시험기를 쓰는 다른 방법의 조합도), warnings·shared = `LoadPlan`과 같다."""
    recipe_id: str
    rev: int
    changes: tuple[ValueChange, ...]
    rig: RigMatch | None
    affected: tuple[str, ...]
    error: str
    warnings: tuple[str, ...] = ()
    shared: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RegisterPlan:
    """등록 계획(쓰기 없음). changes = 라이브러리 최신 버전 → 지금 값, same = 최신 버전과 같다(새 버전을 만들지 않고
    연결만 한다), base_rev = `register`에 그대로 넘길 기준 버전(새 레시피는 None)."""
    recipe_id: str
    is_new: bool
    base_rev: int | None
    next_rev: int
    changes: tuple[ValueChange, ...]
    same: bool
    notes: tuple[str, ...]
    error: str


@dataclass(slots=True)
class _State:
    """계획이 앞 레시피의 결과를 반영해 이어 가는 프로젝트 모습(메모리에만)."""
    rigs: TrialRigs
    taken: set[str]                      # 이 종류의 방법 ID
    users: dict[str, list[str]]          # 시험기 ID → 그 시험기를 쓰는 시험 레시피(방법) ID
    unread: tuple[str, ...]              # 읽을 수 없어 어느 시험기를 쓰는지 모르는 시험 레시피(방법) ID


# ---------------------------------------------------------------- 서비스

class RecipeLibraryService:
    """시험 레시피 라이브러리 ↔ 이 프로젝트의 시험 레시피(방법). `kind` = `TestKind.recipe_link` 값."""

    def __init__(self, store: RecipeLibraryStore, links: "RecipeLinkService", rigs: ProjectRigs,
                 projects: "ProjectService", kinds: RecipeLibraryKinds = RECIPE_LIBRARY_KINDS) -> None:
        self._store = store
        self._links = links
        self._rigs = rigs
        self._projects = projects
        self._kinds = kinds

    # -------------------------------------------------------------- 목록

    def recipes(self, kind: str, include_hidden: bool = False) -> tuple[RecipeRow, ...]:
        """이 종류의 라이브러리 목록(기본 레시피 먼저). 최신 버전 파일까지 읽어 손상된 레시피에 error를 단다."""
        k, svc = self._kind(kind)
        loaded: dict[str, list[str]] = {}
        for mid, m in _methods(svc):
            ref = parse_ref(m.library_ref)
            if ref is not None:
                loaded.setdefault(ref.recipe_id, []).append(mid)
        with self._library_io():
            entries = self._store.entries(kind, include_hidden)
        return tuple(self._row(k, e, tuple(loaded.get(e.recipe_id, ()))) for e in entries)

    def _row(self, k: RecipeLibraryKind, entry: LibraryEntry, loaded: tuple[str, ...]) -> RecipeRow:
        if entry.error:
            return RecipeRow(entry, "", "", "", loaded, entry.error)
        try:
            _e, _v, content = self._version(k, entry.recipe_id, None)
            if "template" in content:
                return RecipeRow(entry, *k.template_summary(content["template"]), "", loaded, "")
            method = k.method(content["body"], entry.recipe_id)
            rig = k.rig(method)
            return RecipeRow(entry, *k.summary(method), rig.rig_id if rig is not None else "", loaded, "")
        except Exception as e:  # noqa: BLE001 - 내용이 이상한 레시피 하나가 목록 전체를 막지 않게
            return RecipeRow(entry, "", "", "", loaded, _text(e))

    def versions(self, recipe_id: str) -> tuple[LibraryVersion, ...]:
        """버전 목록(오름차순). 없으면 NOT_FOUND, 손상됐으면 INVALID_STATE."""
        with self._library_io():
            return self._store.entry(recipe_id).versions

    def set_hidden(self, recipe_id: str, hidden: bool) -> None:
        with self._library_io():
            self._store.set_hidden(recipe_id, hidden)

    def packages(self, kind: str) -> tuple[str, ...]:
        """이 종류의 시험을 적용할 수 있는 프로젝트 PKG ID(매니페스트 순서)."""
        k, _svc = self._kind(kind)
        return tuple(p.package_id for p in self._projects.load().packages if k.supports(p))

    def kinds(self) -> tuple[str, ...]:
        """라이브러리를 쓰는 시험 종류(어댑터와 확정 서비스가 모두 있는 것, 등록 순서)."""
        return tuple(k.kind for k in self._kinds.all() if self._links.service(k.kind) is not None)

    def uses_rigs(self, kind: str) -> bool:
        """시험기를 쓰는 종류인가."""
        return _uses_rigs(self._kind(kind)[0])

    def rig_ids(self, kind: str) -> tuple[str, ...]:
        """이 종류를 불러올 때 고를 수 있는 시험기 ID. 시험기를 쓰지 않는 종류는 읽지 않고 빈 목록."""
        if not self.uses_rigs(kind):
            return ()
        try:
            return tuple(r.model.rig_id for r in self._rigs.list())
        except OSError as e:
            raise _error(ErrorCode.INVALID_STATE, f"시험기 목록을 읽을 수 없습니다: {_text(e)}") from e

    def method_rig_id(self, kind: str, method_id: str) -> str | None:
        """저장된 방법이 쓰는 시험기 ID(시험기를 쓰지 않는 종류는 None)."""
        k, svc = self._kind(kind)
        rig = k.rig(svc.method(method_id))
        return rig.rig_id if rig is not None else None

    def method_statuses(self, kind: str) -> tuple[tuple[str, LibraryStatus], ...]:
        """라이브러리를 참조하는 방법마다 (방법 ID, `status`). 숨겼거나 이 PC에 없는 레시피를 참조해도 나온다. 상태를 볼 수
        없는 방법(시험기 파일을 못 읽음 등)은 그 줄만 unknown에 error(사유)를 단다."""
        _k, svc = self._kind(kind)
        out = []
        for mid, m in _methods(svc):
            ref = parse_ref(m.library_ref)
            if ref is None:
                continue
            try:
                st = self.status(kind, mid)
            except Exception as e:  # noqa: BLE001 - 방법 하나가 목록 전체를 막지 않게
                why = _text(e)
                st = LibraryStatus(ref, "unknown", (), 0, False, False, why, why)
            out.append((mid, st))
        return tuple(out)

    # -------------------------------------------------------------- 불러오기

    def plan_load(self, kind: str, picks: Sequence[LoadPick], package_ids: Sequence[str],
                  rig_id: str | None = None) -> tuple[LoadPlan, ...]:
        """불러오기 계획(쓰기 없음). 뒤 레시피는 앞 레시피가 바꿀 시험기 설정·새 시험기·새 ID를 반영해 계산한다(실패할
        레시피는 아무것도 바꾸지 않는 것으로 본다). `rig_id` = 기본 레시피를 채울 시험기(None = 대역 시험기)."""
        k, svc = self._kind(kind)
        project = self._projects.load()
        state = self._state(k, svc)
        return tuple(self._plan_one(k, svc, state, project, p, package_ids, rig_id)[0] for p in picks)

    def load(self, kind: str, picks: Sequence[LoadPick], package_ids: Sequence[str],
             rig_id: str | None = None) -> tuple[LoadResult, ...]:
        """고른 레시피를 차례로 새 방법으로 저장한다(기존 방법을 덮어쓰지 않는다). 하나가 실패해도 나머지는 계속하고,
        실패한 레시피가 바꾼 시험기 설정·추가한 시험기는 되돌린다."""
        k, svc = self._kind(kind)
        project = self._projects.load()
        out = []
        for p in picks:
            plan, method = self._plan_one(k, svc, self._state(k, svc), project, p, package_ids, rig_id)
            error, added = (plan.error, "") if plan.error else self._save(k, svc, plan.rig, p.rig_choice, method, None)
            out.append(LoadResult(p.recipe_id, plan.rev, plan.method_id, error, added))
        return tuple(out)

    def _state(self, k: RecipeLibraryKind, svc: Any) -> _State:
        users, unread = self._rig_users() if _uses_rigs(k) else ({}, ())
        return _State(self._rigs.trial(), set(svc.methods()), users, unread)

    def _plan_one(self, k: RecipeLibraryKind, svc: Any, state: _State, project: "ProjectManifest", pick: LoadPick,
                  package_ids: Sequence[str], rig_id: str | None) -> tuple[LoadPlan, Any]:
        """레시피 하나의 계획과 저장할 방법(실패면 None). 성공하면 `state`를 불러온 뒤 모습으로 바꾼다."""
        rev, mid, error = pick.rev or 0, pick.method_id or "", ""
        method: Any = None
        match: RigMatch | None = None
        affected: tuple[str, ...] = ()
        shared: tuple[str, ...] = ()
        checks: tuple[PackageCheck, ...] = ()
        warnings: list[str] = []
        used = False
        rigs = state.rigs.trial()
        view = k.with_rigs(svc, rigs)                   # 시험기 설정을 맞춰 보는 사본을 보는 확정 서비스
        try:
            _entry, version, content = self._version(k, pick.recipe_id, pick.rev)
            rev = version.rev
            mid = _free_id(svc, pick, state.taken)
            applies = _targets(k, project, mid, package_ids, warnings)
            new = replace(_build(k, view, content, mid, rig_id), method_id=mid, applies_to=applies, note="",
                          library_ref=format_ref(pick.recipe_id, rev, version.sha256))
            want = k.rig(new)
            if want is not None:
                used = rig_id is not None and "template" in content
                match = rigs.match_config(want, _in_use(rigs, state.users, state.unread))
                new = k.with_rig(new, _fit(rigs, want, match, pick.rig_choice))
                warnings += [*_source_note(want, match), *_unread_note(match, state.unread)]
                affected = tuple(self._rig_affected(state.rigs, rigs, match, pick.rig_choice))
                shared = _shared(match, pick.rig_choice, state.users)
            new = view.check_method(new)
            checks = tuple(_check(k, view, new, project.package(p)) for p in applies)
            warnings += k.context_warnings(view, new, content.get("context", {}))
            method = new
        except (MatfitError, OSError, ValueError) as e:
            error, affected, shared = _text(e), (), ()
        if method is not None:
            state.rigs = rigs
            state.taken.add(mid)
            rig = k.rig(method)
            if rig is not None:
                state.users.setdefault(rig.rig_id, []).append(mid)
        return LoadPlan(pick, rev, mid, match, affected, checks, tuple(warnings), error, shared, used), method

    # -------------------------------------------------------------- 상태

    def status(self, kind: str, method_id: str) -> LibraryStatus:
        """저장된 방법의 라이브러리 상태. 만드는 법만 적힌 기본 레시피는 이 방법의 시험기(지금 설정)로 채워 비교한다 —
        그런 레시피에는 시험기 설정이 없으므로 설정 차이는 바뀐 값으로 치지 않는다. 라이브러리를 읽을 수 없으면 unknown에
        error(사유)를 단다 — 그 레시피·버전이 이 PC에 없는 것(error 없음)과 구분한다."""
        k, svc = self._kind(kind)
        method = svc.method(method_id)
        block = self._register_block(k, svc, method)
        why = block.message if block is not None else ""
        ref = parse_ref(method.library_ref)
        if ref is None:
            return LibraryStatus(None, "none", (), 0, False, block is None, why)
        state: StatusState = "unknown"
        changes: tuple[ValueChange, ...] = ()
        latest, newer, error = 0, False, ""
        try:
            entry, last, _content = self._version(k, ref.recipe_id, None, content=False)
            latest = last.rev
            mine = entry.version(ref.rev)
            same_file = mine is not None and mine.sha256.startswith(ref.sha12)
            newer = latest > ref.rev or (mine is not None and mine.builtin and not same_file)
            if same_file:
                _e, _v, content = self._version(k, ref.recipe_id, ref.rev)
                changes = diff_values(k.values(self._like(k, svc, content, method)), k.values(method))
                state = "changed" if changes else "same"
        except MatfitError as e:
            _log.info("시험 레시피 %s의 라이브러리 상태를 알 수 없다: %s", method_id, e.message)
            if e.code != ErrorCode.NOT_FOUND and dict(e.detail).get("reason") != OTHER_KIND:
                error = e.message
        return LibraryStatus(ref, state, changes, latest, newer, block is None, why, error)

    @staticmethod
    def _like(k: RecipeLibraryKind, svc: Any, content: Mapping, method: Any) -> Any:
        """버전 내용 → `method`와 견줄 방법(만드는 법만 있으면 `method`의 시험기와 그 설정으로 채운다)."""
        rig = k.rig(method)
        out = _build(k, svc, content, method.method_id, rig.rig_id if rig is not None else None)
        return k.with_rig(out, rig) if rig is not None and "template" in content else out

    # -------------------------------------------------------------- 새 버전으로 바꾸기

    def plan_update(self, kind: str, method_id: str, rev: int | None = None,
                    rig_choice: RigChoice = "add") -> UpdatePlan:
        """방법 값을 참조한 레시피의 `rev`(None = 최신)로 바꾸는 계획(쓰기 없음)."""
        k, svc = self._kind(kind)
        return self._plan_update(k, svc, svc.method(method_id), rev, rig_choice)[0]

    def update(self, kind: str, method_id: str, rev: int | None = None, rig_choice: RigChoice = "add") -> LoadResult:
        """방법 값을 그 버전으로 바꾼다(ID·적용 PKG·메모는 유지). 실패하면 방법과 시험기 설정을 되돌린다."""
        k, svc = self._kind(kind)
        old = svc.method(method_id)
        plan, new = self._plan_update(k, svc, old, rev, rig_choice)
        error, added = (plan.error, "") if plan.error else self._save(k, svc, plan.rig, rig_choice, new, old)
        return LoadResult(plan.recipe_id, plan.rev, method_id, error, added)

    def _plan_update(self, k: RecipeLibraryKind, svc: Any, old: Any, rev: int | None,
                     rig_choice: RigChoice) -> tuple[UpdatePlan, Any]:
        ref = parse_ref(old.library_ref)
        if ref is None:
            return UpdatePlan("", rev or 0, (), None, (), NOT_LOADED), None
        mid, to, error = old.method_id, rev or 0, ""
        method: Any = None
        match: RigMatch | None = None
        affected: list[str] = []
        shared: tuple[str, ...] = ()
        warnings: list[str] = []
        changes: tuple[ValueChange, ...] = ()
        now, rigs = self._rigs.trial(), self._rigs.trial()
        view = k.with_rigs(svc, rigs)
        try:
            _entry, version, content = self._version(k, ref.recipe_id, rev)
            to = version.rev
            own = k.rig(old)
            new = replace(_build(k, view, content, mid, own.rig_id if own is not None else None), method_id=mid,
                          applies_to=old.applies_to, note=old.note,
                          library_ref=format_ref(ref.recipe_id, to, version.sha256))
            want = k.rig(new)
            if want is not None:
                if own is not None and own.rig_sha256 == want.rig_sha256:
                    want = replace(want, rig_id=own.rig_id)         # 같은 원본이면 지금 쓰는 시험기를 먼저 본다
                users, unread = self._rig_users(skip=(k.kind, mid))
                match = rigs.match_config(want, _in_use(rigs, users, unread))
                new = k.with_rig(new, _fit(rigs, want, match, rig_choice))
                warnings += [*_source_note(want, match), *_unread_note(match, unread)]
                shared = _shared(match, rig_choice, users)
            changes = diff_values(k.values(old), k.values(new))
            affected = [c for p in old.applies_to if (c := _lost(svc, view, mid, p, old, new))]
            if match is not None:
                affected += self._rig_affected(now, rigs, match, rig_choice, skip=(k.kind, mid))
            method = view.check_method(new)
            warnings += k.context_warnings(view, method, content.get("context", {}))
        except (MatfitError, OSError, ValueError) as e:
            error, affected, shared = _text(e), [], ()
        return UpdatePlan(ref.recipe_id, to, changes, match, tuple(affected), error, tuple(warnings), shared), method

    # -------------------------------------------------------------- 등록

    def register_targets(self, kind: str, method_id: str) -> tuple[str, ...]:
        """갱신할 수 있는 같은 종류 레시피 ID: 이 방법이 참조하는 것(숨겼어도) 먼저, 이어 목록 순서. 손상된 것은 뺀다."""
        k, svc = self._kind(kind)
        ref = parse_ref(svc.method(method_id).library_ref)
        with self._library_io():
            rows = [e for e in self._store.entries(kind, include_hidden=True) if e.kind == k.kind and not e.error]
        first = ref.recipe_id if ref is not None else None
        return (*(e.recipe_id for e in rows if e.recipe_id == first),
                *(e.recipe_id for e in rows if e.recipe_id != first and not e.hidden))

    def plan_register(self, kind: str, method_id: str, recipe_id: str, new: bool) -> RegisterPlan:
        """등록 계획(쓰기 없음): `new`면 새 레시피 `recipe_id`, 아니면 그 레시피의 다음 버전. 비교는 늘 최신 버전 대비다."""
        k, svc = self._kind(kind)
        method = svc.method(method_id)
        base_rev, next_rev = None, 1
        changes: tuple[ValueChange, ...] = ()
        same, notes, error = False, [], ""
        try:
            if new:
                self._check_new_id(recipe_id)
            else:
                _entry, last, content = self._version(k, recipe_id, None)
                base_rev, next_rev = last.rev, last.rev + 1
                changes = self._register_changes(k, svc, content, method)
                same = not changes
                notes = _older_note(parse_ref(method.library_ref), recipe_id, last.rev)
            block = self._register_block(k, svc, method)
            error = block.message if block is not None else ""
        except MatfitError as e:
            error = e.message
        return RegisterPlan(recipe_id, new, base_rev, next_rev, changes, same, tuple(notes), error)

    def register(self, kind: str, method_id: str, recipe_id: str, new: bool, base_rev: int | None,
                 note: str = "") -> LibraryVersion:
        """확정한 방법을 라이브러리에 등록하고 방법의 참조를 그 버전으로 쓴다. 최신 버전과 값이 같으면 새 버전을 만들지
        않고 참조만 바꾼다(그 버전을 돌려준다). PKG별 확정이 없으면 INVALID_STATE, `base_rev`가 최신이 아니면 CONFLICT.
        방법은 한 번 읽은 저장본으로 확정 상태 확인과 내용 만들기를 함께 한다(그 사이 바뀐 값이 섞이지 않게)."""
        k, svc = self._kind(kind)
        method = svc.method(method_id)
        block = self._register_block(k, svc, method)
        if block is not None:
            raise block
        version: LibraryVersion | None = None
        if not new:
            if base_rev is None:
                raise _error(ErrorCode.INVALID_INPUT, "갱신할 때는 기준 버전이 필요합니다")
            _entry, last, content = self._version(k, recipe_id, None)
            version = last if not self._register_changes(k, svc, content, method) else None
        added = version is None
        if version is None:
            body, context = k.body(self._with_global_rig(k, method)), k.context(svc, method)
            with self._library_io():
                version = self._store.add_version(recipe_id, k.kind, body, context, note, None if new else base_rev)
        self._link(k, svc, method_id, recipe_id, version, added)
        return version

    def _link(self, k: RecipeLibraryKind, svc: Any, method_id: str, recipe_id: str, version: LibraryVersion,
              added: bool) -> None:
        """방법의 라이브러리 참조 쓰기. 다시 읽은 저장본에 참조만 바꿔 적는다(그 사이 고친 값을 되돌리지 않게)."""
        ref = format_ref(recipe_id, version.rev, version.sha256)
        try:
            cur = svc.method(method_id)
            if cur.library_ref != ref:
                self._links.save_method(k.kind, replace(cur, library_ref=ref))
        except (MatfitError, OSError, ValueError) as e:
            done = f"라이브러리에는 {recipe_id} v{version.rev}로 등록했지만, " if added else ""
            raise _error(ErrorCode.INVALID_STATE,
                         f"{done}시험 레시피 {method_id}에 {recipe_id} v{version.rev} 연결을 저장하지 못했습니다: {_text(e)}. "
                         f"{recipe_id} 갱신으로 다시 등록하면 새 버전 없이 연결만 합니다",
                         (("reason", "ref_not_saved"), ("rev", str(version.rev)))) from e

    def _register_block(self, k: RecipeLibraryKind, svc: Any, method: Any) -> MatfitError | None:
        """이 저장본을 등록할 수 없는 사유(등록할 수 있으면 None). 확정 뒤 값·시험기 설정·PKG가 바뀌었으면 조합이 확정이
        아니므로 따로 보지 않는다. 시험기 원본(.k)이 바뀐 것은 조합 상태에 나오지 않아 `_with_global_rig`가 본다."""
        left = [p for p in method.applies_to if not _is_confirmed(svc, method, p)]
        if len(left) == len(method.applies_to):
            return _error(ErrorCode.INVALID_STATE, NOT_CONFIRMED.format(subject=k.subject))
        if left and k.confirm_all:
            return _error(ErrorCode.INVALID_STATE, NOT_ALL_CONFIRMED.format(subject=k.subject, targets=", ".join(left)))
        try:
            self._with_global_rig(k, method)
        except MatfitError as e:
            return e
        return None

    def _with_global_rig(self, k: RecipeLibraryKind, method: Any) -> Any:
        """시험기 이름을 전역 라이브러리의 것으로 바꿔 적은 방법(프로젝트에만 있는 이름은 다른 PC가 모른다). 시험기를 이 방법의
        원본(`rig_sha256`)으로 찾는다: 그 원본의 시험기가 없으면 아무도 불러올 수 없는 버전이 되므로 거절한다. 지금
        시험기의 원본이 이 방법과 다르면 방법을 저장할 수도 없다(라이브러리 참조를 적지 못한다)."""
        rig = k.rig(method)
        if rig is None:
            return method
        if not self._rigs.exists(rig.rig_id):
            raise missing_rig_error(rig.rig_id)
        if self._rigs.get(rig.rig_id).model.sha256 != rig.rig_sha256:
            raise _error(ErrorCode.INVALID_STATE, SOURCE_CHANGED.format(rig=rig.rig_id))
        gid = self._rigs.global_rig_id(rig.rig_id)
        if gid is None:
            raise _error(ErrorCode.INVALID_INPUT, f"시험기 {rig.rig_id}가 라이브러리에 없습니다. 시험기를 먼저 "
                                                  "라이브러리에 등록하세요")
        return k.with_rig(method, replace(rig, rig_id=gid))

    def _register_changes(self, k: RecipeLibraryKind, svc: Any, content: Mapping,
                          method: Any) -> tuple[ValueChange, ...]:
        """버전 내용 → 지금 방법의 바뀐 값. 만드는 법만 있는 기본 레시피는 시험기의 전역 설정으로 채워 견준다: 이
        프로젝트에서 바꾼 시험기 설정은 그 버전으로 다시 불러와도 따라오지 않으므로 바뀐 값이다."""
        rig = k.rig(method)
        if rig is not None and "template" in content:
            rigs = self._rigs.trial()
            fresh = self._rigs.global_config(rig.rig_id) if self._rigs.exists(rig.rig_id) else None
            if fresh is not None:
                rigs.restore_config(fresh)
            svc = k.with_rigs(svc, rigs)
        base = _build(k, svc, content, method.method_id, rig.rig_id if rig is not None else None)
        return diff_values(k.values(base), k.values(method))

    def _check_new_id(self, recipe_id: str) -> None:
        check_recipe_id(recipe_id)
        try:
            with self._library_io():
                entry = self._store.entry(recipe_id)
        except MatfitError as e:
            if e.code == ErrorCode.NOT_FOUND:
                return
            raise
        raise _error(ErrorCode.INVALID_INPUT, f"라이브러리에 이미 있는 시험 레시피 ID입니다: {recipe_id}"
                                              f"{'(숨긴 레시피)' if entry.hidden else ''}")

    # -------------------------------------------------------------- 공용

    @contextmanager
    def _library_io(self) -> Iterator[None]:
        """라이브러리 폴더 문제(권한·끊긴 드라이브 등)를 화면이 다루는 오류로 바꾼다."""
        try:
            yield
        except OSError as e:
            _log.warning("시험 레시피 라이브러리 폴더 오류: %s", e)
            raise _error(ErrorCode.INVALID_STATE, "시험 레시피 라이브러리 폴더를 쓸 수 없습니다: "
                                                  f"{safe_error_text(e, self._store.root)}") from e

    def _kind(self, kind: str) -> tuple[RecipeLibraryKind, Any]:
        k = self._kinds.require(kind)
        svc = self._links.service(kind)
        if svc is None:
            raise MatfitError(ErrorCode.NOT_FOUND, internal_error(f"시험 레시피 확정 서비스가 없는 종류: {kind!r}"))
        return k, svc

    def _version(self, k: RecipeLibraryKind, recipe_id: str, rev: int | None,
                 content: bool = True) -> tuple[LibraryEntry, LibraryVersion, Mapping]:
        """이 종류 레시피의 항목·버전(None = 최신)·내용. 없으면 NOT_FOUND, 종류가 다르면 INVALID_INPUT, 손상은 저장소
        오류 그대로."""
        with self._library_io():
            entry = self._store.entry(recipe_id)
            if entry.kind != k.kind:
                raise _error(ErrorCode.INVALID_INPUT, f"다른 시험의 레시피입니다: {recipe_id}",
                             (("reason", OTHER_KIND),))
            version = entry.latest if rev is None else entry.version(rev)
            if version is None:
                raise _error(ErrorCode.NOT_FOUND, f"라이브러리의 시험 레시피 {recipe_id}에 없는 버전입니다: v{rev}")
            return entry, version, self._store.content(recipe_id, version.rev) if content else {}

    def _rig_users(self, skip: tuple[str, str] | None = None) -> tuple[dict[str, list[str]], tuple[str, ...]]:
        """이 프로젝트의 시험 레시피(시험기를 쓰는 모든 종류)가 쓰는 시험기 ID → 그 방법 ID들, 그리고 읽을 수 없어 어느
        시험기를 쓰는지 모르는 방법 ID들. `skip` = 뺄 (종류, 방법 ID)."""
        out: dict[str, list[str]] = {}
        unread: list[str] = []
        for _k, _svc, mid, _m, rig in self._rig_methods(skip, unread):
            out.setdefault(rig.rig_id, []).append(mid)
        return out, tuple(unread)

    def _rig_methods(self, skip: tuple[str, str] | None, unread: list[str] | None = None,
                     ) -> Iterator[tuple[RecipeLibraryKind, Any, str, Any, "RigConfig"]]:
        for k in filter(_uses_rigs, self._kinds.all()):
            svc = self._links.service(k.kind)
            for mid, m in _methods(svc, unread) if svc is not None else ():
                rig = k.rig(m)
                if rig is not None and (k.kind, mid) != skip:
                    yield k, svc, mid, m, rig

    def _rig_affected(self, before: TrialRigs, after: TrialRigs, match: RigMatch, choice: RigChoice,
                      skip: tuple[str, str] | None = None) -> list[str]:
        """시험기 설정을 바꾸면(`before` → `after`) 확정이 풀리는 다른 방법의 조합 ID."""
        if match.action == "same" or _adds(match, choice):
            return []
        return [c for k, svc, mid, m, rig in self._rig_methods(skip) if rig.rig_id == match.rig_id
                for p in m.applies_to if (c := _lost(k.with_rigs(svc, before), k.with_rigs(svc, after), mid, p, m, m))]

    def _save(self, k: RecipeLibraryKind, svc: Any, match: RigMatch | None, choice: RigChoice, method: Any,
              old: Any | None) -> tuple[str, str]:
        """계획대로 시험기 설정을 맞추고 방법을 저장한다. 실패하면 방법(`old`, None = 새 방법이라 지움)과 시험기 설정을
        되돌린다. (실패 사유, 프로젝트에 추가된 새 시험기 ID)를 돌려준다(없으면 각각 "")."""
        want = k.rig(method)
        undo_rig, added = None, ""
        try:
            if want is not None and match is not None and match.action != "same":
                if _adds(match, choice):
                    config = _fit(self._rigs, want, match, choice)
                    added = config.rig_id
                    undo_rig = lambda: self._rigs.drop_variant(added)              # noqa: E731
                else:
                    before = self._rigs.get(match.rig_id).config
                    undo_rig = lambda: self._rigs.restore_config(before)           # noqa: E731
                    config = _fit(self._rigs, want, match, choice)
                method = k.with_rig(method, config)
            self._links.save_method(k.kind, method)
            return "", added
        except Exception as e:  # noqa: BLE001 - 한 레시피의 예외가 다른 레시피로 번지지 않게, 그리고 늘 되돌린다
            if not isinstance(e, MatfitError):
                _log.exception("시험 레시피 %s 저장 중 예기치 않은 오류", method.method_id)
            error = safe_error_text(e)
        try:
            self._restore_method(k, svc, method.method_id, old)
            if undo_rig is not None:            # 방법을 못 되돌렸으면 시험기 설정도 두어야 둘이 맞는다
                undo_rig()
        except (MatfitError, OSError, ValueError) as e:
            _log.warning("시험 레시피 %s 되돌리기 실패: %s", method.method_id, e)
            return f"{error} (되돌리지 못했습니다: {safe_error_text(e)})", added
        return error, ""

    def _restore_method(self, k: RecipeLibraryKind, svc: Any, method_id: str, old: Any | None) -> None:
        if old is None:
            if _exists(svc, method_id):
                svc.delete_method(method_id)
        elif svc.method(method_id) != old:
            try:
                self._links.save_method(k.kind, old)
            except (MatfitError, OSError):
                if svc.method(method_id) != old:        # 방법은 돌아왔고 케이스 사본만 못 쓴 것이면 넘어간다
                    raise


# ---------------------------------------------------------------- 모듈 함수

def _error(code: ErrorCode, msg: str, detail: tuple[tuple[str, str], ...] = ()) -> MatfitError:
    return MatfitError(code, msg, detail=detail, issues=(Issue(code, "recipe_id", msg),))


def _text(e: Exception) -> str:
    """실패 사유 글(절대 경로 없이). 원래 오류는 로그에만 남긴다."""
    if not isinstance(e, MatfitError):
        _log.warning("시험 레시피 라이브러리 작업 실패: %s: %s", type(e).__name__, e)
    return safe_error_text(e)


def _uses_rigs(k: RecipeLibraryKind) -> bool:
    """시험기를 쓰는 종류인가(어댑터가 `rig`를 정했다)."""
    return type(k).rig is not RecipeLibraryKind.rig


def _methods(svc: Any, unread: list[str] | None = None) -> Iterator[tuple[str, Any]]:
    """읽을 수 있는 방법들. 읽을 수 없는 것은 조합 표가 따로 알린다(`unread`를 주면 그 ID를 거기에 더한다)."""
    for mid in svc.methods():
        try:
            m = svc.method(mid)
        except (MatfitError, OSError, ValueError):
            if unread is not None:
                unread.append(mid)
            continue
        yield mid, m


def _exists(svc: Any, method_id: str) -> bool:
    """방법 파일이 있는가(목록에 없거나 읽을 수 없는 것도 — 덮어쓰면 안 된다)."""
    try:
        svc.method(method_id)
    except MatfitError as e:
        return e.code != ErrorCode.NOT_FOUND
    except (OSError, ValueError):
        return True
    return True


def _free_id(svc: Any, pick: LoadPick, taken: Collection[str]) -> str:
    """새 방법 ID: 고른 ID(이미 있으면 INVALID_INPUT), 없으면 레시피 ID → `<id>_2`, `_3` …(40자 안)."""
    def used(mid: str) -> bool:
        return mid in taken or _exists(svc, mid)

    if pick.method_id is not None:
        check_method_id(pick.method_id)
        if used(pick.method_id):
            raise _error(ErrorCode.INVALID_INPUT, f"프로젝트에 이미 있는 시험 레시피 ID입니다: {pick.method_id}")
        return pick.method_id
    mid, n = pick.recipe_id, 1
    while used(mid):
        n += 1
        tail = f"_{n}"
        mid = pick.recipe_id[:METHOD_ID_MAX - len(tail)] + tail
    return mid


def _targets(k: RecipeLibraryKind, project: "ProjectManifest", method_id: str, package_ids: Sequence[str],
             warnings: list[str]) -> tuple[str, ...]:
    """고른 PKG 중 적용할 것(순서 유지). 뺀 것은 사유를 `warnings`에 더한다."""
    out = []
    for p in dict.fromkeys(package_ids):
        pkg = project.package(p)
        try:
            if pkg is None:
                raise _error(ErrorCode.NOT_FOUND, "프로젝트에 없습니다")
            if not k.supports(pkg):
                raise _error(ErrorCode.INVALID_INPUT, "이 시험을 할 수 없는 종류입니다")
            combo_id(method_id, p)
        except MatfitError as e:
            warnings.append(f"{k.subject} {p}에는 적용하지 않습니다: {e.message}")
            continue
        out.append(p)
    return tuple(out)


def _build(k: RecipeLibraryKind, svc: Any, content: Mapping, method_id: str, rig_id: str | None) -> Any:
    """버전 내용 → 방법. 만드는 법만 있으면 시험기 `rig_id`로 채우고, 값이 있으면 `rig_id`는 쓰지 않는다."""
    if "template" in content:
        return k.draft(svc, content["template"], rig_id)
    return k.method(content["body"], method_id)


def _adds(match: RigMatch, choice: RigChoice) -> bool:
    return match.action == "conflict" and choice == "add"


def _fit(rigs: "ProjectRigs | TrialRigs", want: "RigConfig", match: RigMatch, choice: RigChoice) -> "RigConfig":
    """판정대로 시험기 설정을 맞추고 방법에 적을 설정을 돌려준다(실제 목록과 해 보는 사본이 같은 코드를 쓴다)."""
    if choice not in ("add", "replace"):
        raise _error(ErrorCode.INVALID_INPUT, internal_error(f"시험기 설정 고르기 값 오류: {choice!r}"))
    if match.action == "unfit":
        raise unfit_rig_error(want.rig_id)
    if match.action == "missing" or match.current is None:
        raise missing_rig_error(want.rig_id)
    if match.action == "same":
        return match.current
    if match.source_changed:                        # 지금 원본에 맞는 것을 확인한 설정(`match_config`)
        want = replace(want, rig_sha256=match.current.rig_sha256)
    if _adds(match, choice):
        return rigs.add_variant(want, match.rig_id).config
    return rigs.apply_config(want, match.rig_id).config


def _shared(match: RigMatch, choice: RigChoice, users: Mapping[str, Sequence[str]]) -> tuple[str, ...]:
    """고른 대로 하면 시험기 설정이 함께 바뀌는 다른 시험 레시피(방법 ID)."""
    return () if match.action == "same" or _adds(match, choice) else tuple(users.get(match.rig_id, ()))


def _in_use(rigs: TrialRigs, users: Collection[str], unread: Sequence[str]) -> Collection[str]:
    """설정을 말없이 바꾸면 안 되는 시험기 ID. 읽을 수 없는 시험 레시피가 있으면 어느 시험기를 쓰는지 모르므로 전부다."""
    return {r.model.rig_id for r in rigs.list()} if unread else users


def _unread_note(match: RigMatch, unread: Sequence[str]) -> list[str]:
    """읽을 수 없는 시험 레시피는 `shared`("함께 바뀝니다")에 넣지 않고 모른다고 따로 알린다."""
    if match.action != "conflict" or not unread:
        return []
    more = f" 외 {len(unread) - 3}개" if len(unread) > 3 else ""
    return [f"파일을 읽을 수 없는 시험 레시피가 있어({', '.join(unread[:3])}{more}) 시험기 {match.rig_id}의 설정을 다른 "
            "레시피도 쓰는 것으로 봅니다"]


def _source_note(want: "RigConfig", match: RigMatch) -> list[str]:
    if not match.source_changed:
        return []
    return [f"시험기 {want.rig_id}의 원본이 등록 때와 달라졌습니다. 지금 원본으로 불러옵니다 — [미리보기]로 확인하세요"]


def _check(k: RecipeLibraryKind, svc: Any, method: Any, package: Any) -> PackageCheck:
    issues = k.package_issues(svc, method, package)
    return PackageCheck(package.package_id, tuple(i.message for i in issues if i.severity == "error"),
                        tuple(i.message for i in issues if i.severity != "error"))


def _is_confirmed(svc: Any, method: Any, package_id: str) -> bool:
    try:
        return bool(svc.combo_status(method.method_id, package_id, method).state == CONFIRMED)
    except MatfitError:
        return False


def _lost(before: Any, after: Any, method_id: str, package_id: str, old: Any, new: Any) -> str:
    """지금 확정인데 바꾼 뒤에는 확정이 아닌 조합 ID(아니면 "")."""
    if not _is_confirmed(before, old, package_id) or _is_confirmed(after, new, package_id):
        return ""
    return combo_id(method_id, package_id)


def _older_note(ref: LibraryRef | None, recipe_id: str, latest: int) -> list[str]:
    if ref is None or ref.recipe_id != recipe_id or ref.rev >= latest:
        return []
    since = f"v{ref.rev + 1}" if latest == ref.rev + 1 else f"v{ref.rev + 1}~v{latest}"
    return [f"지금 레시피는 v{ref.rev}에서 시작했습니다. {since}에서 바뀐 값도 지금 값으로 바뀝니다"]


__all__ = ["RecipeLibraryService", "RecipeRow", "LoadPick", "PackageCheck", "LoadPlan", "LoadResult", "LibraryStatus",
           "UpdatePlan", "RegisterPlan", "RigChoice", "StatusState"]
