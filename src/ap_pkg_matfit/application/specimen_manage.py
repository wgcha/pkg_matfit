"""PKG·시편의 ID 바꾸기·복사·삭제와 케이스 이름 바꾸기(단계 41, 계약 docs/contracts/stage41-specimen-manage.md). PKG(적층), 가져온 `.k`
PKG, 테이프 시편, 압축 시편에 같은 규칙을 쓴다.

ID는 여러 파일이 가리킨다: 시편 연결·케이스·라이브러리 연결(`project.json`), 시험 레시피의 대상(`method.json`), 확정본 폴더
(`<방법>--<PKG>`), 가져온 원본 폴더, 계획 파일의 대상, 가상검증 설계안. ID를 바꾸면 모두 새 ID를 따라가고, 그 ID가 든 케이스 이름
(`front_pkg_a`)도 따라간다. 확정 해시에는 ID가 들어가지 않아 확정은 그대로다. 옛 ID의 확정본·원본 폴더는 남긴다(지난 실행이 읽는다). 도중에 실패하면 고친 파일을 모두 처음 내용으로 되돌린다.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, is_imported, is_specimen
from ap_pkg_matfit.domain.package_import import (
    PACKAGE_MESH_FILE, PACKAGE_MODEL_FILE, PACKAGE_SOURCE_FILE, package_store_dir,
)
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.verify import VerifyStudy

from ._codec import decode
from .case_names import case_id_problem, followed_names
from .method_fields import rules_for
from .project_folder import folder_name_problem
from .project_service import MAX_NEW_PACKAGE_ID, check_package, without_package
from .recipe_combos import combo_id, split_combo
from .recipe_links import link_for
from .verify_service import STUDY_FILE

if TYPE_CHECKING:
    from .ports import ProjectFiles
    from .project_service import ProjectManifest, ProjectService
    from .recipe_links import RecipeLinkService

_log = logging.getLogger(__name__)
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_STORED = ((PACKAGE_SOURCE_FILE, "package_source"), (PACKAGE_MESH_FILE, "package_mesh"), (PACKAGE_MODEL_FILE, "package_model"))


def noun_of(package: PackageSpec) -> str:
    """글에 쓰는 이름: 테이프·압축은 "시편", 나머지는 "PKG"."""
    return "시편" if is_specimen(package) else "PKG"


def new_id_problem(package_id: str, taken: Collection[str], what: str = "PKG") -> str:
    """새 ID 검사: 형식·길이·중복·Windows에서 폴더로 못 쓰는 이름. 문제가 없으면 "", 있으면 안내 글."""
    if not package_id:
        return f"새 {what} ID를 입력하세요(예: pkg_b)."
    if not _ID_RE.fullmatch(package_id):
        return (f"{what} ID 형식 오류: {package_id!r} — 영문 소문자·숫자·_·-, 첫 글자는 소문자나 숫자, "
                f"{MAX_NEW_PACKAGE_ID}자 이내")
    if len(package_id) > MAX_NEW_PACKAGE_ID:
        return f"{what} ID는 {MAX_NEW_PACKAGE_ID}자 이내여야 합니다({len(package_id)}자)."
    if package_id in taken:
        return f"이미 있는 {what} ID입니다: {package_id}"
    if (why := folder_name_problem(package_id)) is not None:
        return f"{what} ID로 쓸 수 없습니다 — {why}"
    return ""


@dataclass(frozen=True, slots=True)
class SpecimenUsage:
    """PKG·시편을 쓰는 것. `cases` = 이 시편의 케이스, `data_cases` = 그중 시험 데이터가 붙은 것, `methods` = 대상으로 켠
    (모델 탭 이름, 시험 레시피 ID), `plans` = 대상이 이 시편인 계획 파일 이름, `variants` = 가상검증 설계안 이름."""
    package_id: str
    noun: str
    cases: tuple[str, ...] = ()
    data_cases: tuple[str, ...] = ()
    methods: tuple[tuple[str, str], ...] = ()
    plans: tuple[str, ...] = ()
    variants: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RenameResult:
    """`cases` = 이름이 따라 바뀐 케이스 (옛 이름, 새 이름), `unlinked` = 확정본을 읽을 수 없어 연결을 푼 케이스(새 이름, 다시 확정해야
    한다)."""
    package_id: str
    cases: tuple[tuple[str, str], ...] = ()
    unlinked: tuple[str, ...] = ()


class SpecimenManager:
    """`plan_refs(files, id)` = 그 대상의 계획 파일 경로, `rename_plans(files, {옛 PKG ID: 새 ID}, {옛 케이스: 새 케이스})` = 계획
    파일의 대상과 단계 케이스 바꾸기."""

    def __init__(self, files: "ProjectFiles", projects: "ProjectService", links: "RecipeLinkService",
                 plan_refs: Callable[["ProjectFiles", str], Sequence[str]],
                 rename_plans: Callable[["ProjectFiles", Mapping[str, str], Mapping[str, str]], Sequence[str]]) -> None:
        self._files = files
        self._projects = projects
        self._links = links
        self._plan_refs = plan_refs
        self._rename_plans = rename_plans

    # -------------------------------------------------------------- 쓰는 것

    def usage(self, package_id: str) -> SpecimenUsage:
        """PKG·시편을 쓰는 것(읽기만). 없는 ID면 NOT_FOUND."""
        m = self._projects.load()
        pkg = _require(m, package_id)
        cases = _cases_of(m, package_id)
        study = self._study()
        return SpecimenUsage(
            package_id, noun_of(pkg), tuple(c.case_id for c in cases), tuple(c.case_id for c in cases if c.dataset_id),
            tuple(self._links.aimed(pkg)), tuple(r.rsplit("/", 1)[-1] for r in self._plan_refs(self._files, package_id)),
            tuple(v.label for v in study.variants if v.package_id == package_id) if study is not None else ())

    # -------------------------------------------------------------- ID 바꾸기

    def check_rename(self, old: str, new: str) -> None:
        """`change_id`가 받지 않을 ID면 같은 오류를 지금 낸다(아무것도 쓰지 않는다)."""
        self._renamed_package(self._projects.load(), old, new)

    def case_names(self, package_id: str, new: str) -> dict[str, str]:
        """ID를 `new`로 바꾸면 이름이 따라 바뀌는 케이스 {옛 이름: 새 이름}(읽기만)."""
        return _case_names(self._projects.load(), package_id, new)

    def change_id(self, old: str, new: str) -> RenameResult:
        """PKG·시편 ID를 `old` → `new`로 바꾸고 그 ID를 쓰는 것을 모두 따라가게 한다. 치수·재료·확정·시험 데이터는 그대로다."""
        with self._projects.hold_lock():
            m = self._projects.load()
            package = self._renamed_package(m, old, new)
            names = _case_names(m, old, new)
            with self._undoing(m) as keep:
                self._copy_source(m.package(old), new)
                now, unlinked = _relinked(m, old, new, self._carry(m, old, new))
                self._projects.save(replace(
                    now, packages=tuple(package if p.package_id == old else p for p in now.packages),
                    specimens=tuple(replace(s, package_id=new) if s.package_id == old else s for s in now.specimens),
                    cases=_renamed_cases(now.cases, names),
                    library_specimens=tuple(sorted((replace(k, package_id=new) if k.package_id == old else k
                                                    for k in now.library_specimens), key=lambda k: k.package_id))))
                self._replace_target(old, new, keep)
                self._follow({old: new}, names, keep)
        return RenameResult(new, tuple(names.items()), tuple(names.get(c, c) for c in unlinked))

    def rename_case(self, old: str, new: str) -> None:
        """케이스 이름을 바꾸고 계획 파일의 단계와 가상검증 설정도 따라가게 한다. 시험 데이터·확정본 연결은 그대로다. 없는 케이스는
        NOT_FOUND, 받을 수 없는 이름은 INVALID_INPUT."""
        with self._projects.hold_lock():
            m = self._projects.load()
            if m.case(old) is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {old}")
            if old == new:
                return
            if problem := case_id_problem(new, {c.case_id for c in m.cases}):
                raise _invalid(problem, "case_id")
            with self._undoing(m) as keep:
                self._projects.save(replace(m, cases=_renamed_cases(m.cases, {old: new})))
                self._follow({}, {old: new}, keep)

    def _follow(self, packages: Mapping[str, str], cases: Mapping[str, str], keep: Callable[[str], None]) -> None:
        """계획 파일과 가상검증 설정의 옛 이름을 새 이름으로."""
        for rel in self._plan_files():
            keep(rel)
        self._rename_plans(self._files, packages, cases)
        study = self._study()
        if study is not None and (now := renamed_study(study, packages, cases)) != study:
            keep(STUDY_FILE)
            self._files.write_json_atomic(STUDY_FILE, now, kind="verify_study")

    def _renamed_package(self, m: "ProjectManifest", old: str, new: str) -> PackageSpec:
        pkg = _require(m, old)
        if problem := new_id_problem(new, {p.package_id for p in m.packages}, noun_of(pkg)):
            raise _invalid(problem)
        out = replace(pkg, package_id=new)
        check_package(out)
        return out

    def _carry(self, m: "ProjectManifest", old: str, new: str) -> dict[tuple[str, str], tuple[str, ...]]:
        """시험 레시피마다 지금 쓰는 확정본과 케이스에 연결된 확정본을 새 ID로 이어 옮긴다. 반환 = (연결 종류, 방법) → 옮긴 해시."""
        wanted: dict[tuple[str, str], set[str]] = {}
        for c in m.cases:
            link, pair = _linked(c)
            parts = split_combo(pair[0]) if pair else None
            if link is not None and pair and parts and parts[1] == old:
                wanted.setdefault((link.kind, parts[0]), set()).add(pair[1])
        for kind, svc, method in self._methods():
            try:
                h = svc.combo_status(method, old).recipe_hash
            except MatfitError:
                continue
            if h:
                wanted.setdefault((kind, method), set()).add(h)
        return {(kind, method): self._links.services[kind].carry_combo(method, old, new, hashes)      # type: ignore[attr-defined]
                for (kind, method), hashes in wanted.items() if kind in self._links.services}

    # -------------------------------------------------------------- 복사

    def copy(self, source: str, new: str) -> PackageSpec:
        """치수·재료가 같은 새 PKG·시편을 만든다(가져온 PKG는 원본도 복사). 케이스·시험 레시피의 대상·라이브러리 연결은 옮기지 않는다."""
        with self._projects.hold_lock():
            m = self._projects.load()
            package = self._renamed_package(m, source, new)
            self._copy_source(m.package(source), new)
            self._projects.update_package(package)
        return package

    def _copy_source(self, package: PackageSpec | None, new: str) -> None:
        """가져온 PKG의 원본·메쉬·판독 요약을 새 ID의 보관 폴더로."""
        if package is None or not is_imported(package) or package.imported is None:
            return
        sha = package.imported.source_sha256
        here, there = package_store_dir(package.package_id, sha), package_store_dir(new, sha)
        for name, kind in _STORED:
            if self._files.exists(f"{here}/{name}"):
                self._files.write_bytes_atomic(f"{there}/{name}", self._files.read_bytes(f"{here}/{name}"), kind=kind)

    # -------------------------------------------------------------- 삭제

    def delete(self, package_id: str, *, with_cases: bool = False) -> SpecimenUsage:
        """PKG·시편을 지우고 시험 레시피의 대상에서 뺀다. 케이스가 쓰면 `with_cases`일 때만 그 케이스(와 계획 단계의 그 케이스)까지
        지우고, 아니면 INVALID_INPUT. 시험 데이터 파일·재료 값·확정본·지난 실행은 남는다. 반환 = 지우기 전에 쓰던 것."""
        with self._projects.hold_lock():
            m = self._projects.load()
            used = self.usage(package_id)
            left = without_package(m, package_id, used.cases if with_cases else ())
            with self._undoing(m) as keep:
                self._projects.save(_unlinked(left, package_id))
                for rel in self._plan_files():
                    keep(rel)
                self._projects.prune_recipe_refs(used.cases)
                self._replace_target(package_id, None, keep)
        return used

    # -------------------------------------------------------------- 내부

    def _methods(self) -> Iterator[tuple[str, Any, str]]:
        for kind, svc in self._links.services.items():
            try:
                ids = tuple(svc.methods())                                # type: ignore[attr-defined]
            except (MatfitError, OSError, ValueError):
                continue
            yield from ((kind, svc, method) for method in ids)

    def _replace_target(self, old: str, new: str | None, keep: Callable[[str], None]) -> None:
        for kind, svc, method in self._methods():
            path = rules_for(kind).method_path
            if path is not None:
                keep(path(method))
            try:
                svc.replace_target(method, old, new)
            except MatfitError as e:
                if e.code not in (ErrorCode.NOT_FOUND, ErrorCode.INVALID_INPUT):
                    raise
                _log.warning("시험 레시피 %s를 읽지 못해 대상을 고치지 않았습니다: %s", method, e.message)

    def _plan_files(self) -> list[str]:
        lister = getattr(self._files, "list_names", None)
        return list(lister("recipes", "")) if lister is not None else []

    def _study(self) -> VerifyStudy | None:
        try:
            return decode(VerifyStudy, self._files.read_json(STUDY_FILE)) if self._files.exists(STUDY_FILE) else None
        except (MatfitError, ValueError):
            return None

    @contextmanager
    def _undoing(self, m: "ProjectManifest") -> Iterator[Callable[[str], None]]:
        """안에서 실패하면 `keep(경로)`로 맡긴 파일과 `project.json`을 처음 내용으로 되돌리고 그 오류를 다시 낸다."""
        before: dict[str, bytes] = {}

        def keep(rel: str) -> None:
            if rel not in before and self._files.exists(rel):
                before[rel] = self._files.read_bytes(rel)
        try:
            yield keep
        except BaseException:
            for rel, data in before.items():
                if self._files.read_bytes(rel) != data:
                    self._files.write_bytes_atomic(rel, data, kind="restore")
            if self._projects.load() != m:
                self._projects.save(m)
            raise


def renamed_study(study: VerifyStudy, packages: Mapping[str, str], cases: Mapping[str, str]) -> VerifyStudy:
    """가상검증 설정의 PKG ID와 케이스 이름을 바꾼 것(순수). 화면이 아직 저장하지 않은 설정에도 쓴다."""
    return replace(study, case_ids=tuple(cases.get(c, c) for c in study.case_ids),
                   variants=tuple(replace(v, package_id=packages.get(v.package_id, v.package_id)) for v in study.variants))


def _invalid(msg: str, path: str = "package_id") -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, path, msg),))


def _require(m: "ProjectManifest", package_id: str) -> PackageSpec:
    pkg = m.package(package_id)
    if pkg is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"시편을 찾을 수 없습니다: {package_id}")
    return pkg


def _cases_of(m: "ProjectManifest", package_id: str) -> list[CaseSpec]:
    mine = {s.specimen_id for s in m.specimens if s.package_id == package_id}
    return [c for c in m.cases if c.specimen_id in mine]


def _case_names(m: "ProjectManifest", package_id: str, new: str) -> dict[str, str]:
    return followed_names([c.case_id for c in _cases_of(m, package_id)], package_id, new, [c.case_id for c in m.cases])


def _renamed_cases(cases: Sequence[CaseSpec], names: Mapping[str, str]) -> tuple[CaseSpec, ...]:
    return tuple(replace(c, case_id=names[c.case_id]) if c.case_id in names else c for c in cases)


def _linked(case: CaseSpec) -> tuple[Any, tuple[str, str] | None]:
    link = link_for(case)
    return link, link.linked(case) if link is not None else None


def _relinked(m: "ProjectManifest", old: str, new: str, carried: dict[tuple[str, str], tuple[str, ...]]
              ) -> tuple["ProjectManifest", tuple[str, ...]]:
    """케이스의 확정본 연결을 새 ID의 확정본으로. 옮기지 못한 확정본에 연결된 케이스는 연결을 푼다(반환 둘째)."""
    cases, lost = [], []
    for c in m.cases:
        link, pair = _linked(c)
        parts = split_combo(pair[0]) if pair else None
        if link is not None and pair and parts and parts[1] == old:
            if pair[1] in carried.get((link.kind, parts[0]), ()):
                c = link.with_link(c, combo_id(parts[0], new), pair[1])
            else:
                c = link.with_link(c, None, None)
                lost.append(c.case_id)
        cases.append(c)
    return replace(m, cases=tuple(cases)), tuple(lost)


def _unlinked(m: "ProjectManifest", package_id: str) -> "ProjectManifest":
    """다른 시편의 케이스인데 지운 PKG·시편의 확정본에 연결돼 있던 것은 연결만 푼다."""
    return _relinked(m, package_id, package_id, {})[0]


__all__ = ["RenameResult", "SpecimenManager", "SpecimenUsage", "new_id_problem", "noun_of", "renamed_study"]
