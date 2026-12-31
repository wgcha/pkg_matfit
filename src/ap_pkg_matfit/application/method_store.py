"""시험 레시피(방법)와 조합 확정본의 공용 저장소(계약 stage27c-tape-tab §3.2). 모델을 확정본에서 만드는 종류(소형충격·
테이프 정적)가 같이 쓴다. 굽힘은 조건 사본과 연결 순서가 달라 따로 둔다(`bend_recipes`).

저장 배치(`<root>` = 종류마다 다른 폴더, 프로젝트 루트 기준):
- `<root>/index.json` — `{"recipes": [조합 ID…], "methods": [방법 ID…]}`(정렬)
- `<root>/<m>/method.json` — 시험 레시피(방법)
- `<root>/<m>--<p>/confirmed.json` — `{"confirmed": [{"recipe_hash", "recipe_sha256"}…]}`(확정 순서, 끝 = 마지막에 확정한 것)
- `<root>/<m>--<p>/<hash[:12]>/recipe.json` — 확정본. 그 폴더에서 마지막에 쓴다(= 커밋 표지)

`RecipeFolder`는 파일만 알고, `MethodStore`는 방법 저장·복사·삭제, 대상 켜기·끄기, 확정 상태, 자동 연결을 맡는다.
종류마다 다른 것(검사, 확정본 만들기, 확정본과 지금 방법의 비교)은 이어 받은 서비스가 정한다.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.refs import ArtifactRef

from ._codec import decode
from .ports import ProjectFiles
from .recipe_combos import (
    ComboStatus, carry_order, check_applies_to, check_method_id, combo_cases, combo_id, index_methods, index_payload,
    method_cases, method_changed_reason, not_combo_error, orphan_adopted_message, orphan_method_error, split_combo, swapped_targets,
    sync_targets, unknown_package, write_index_methods,
)

if TYPE_CHECKING:
    from .project_service import ProjectService
    from .recipe_links import RecipeLink

_log = logging.getLogger(__name__)
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")

M = TypeVar("M")        # 방법 DTO: method_id, applies_to, note, library_ref
R = TypeVar("R")        # 확정본 DTO: recipe_id, recipe_hash, method_id, package, package_geometry_hash


def invalid(msg: str, path: str = "recipe", issues: Sequence[Issue] = ()) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg,
                       issues=tuple(issues) or (Issue(ErrorCode.INVALID_INPUT, path, msg),))


def check_recipe_id(recipe_id: str) -> None:
    if not isinstance(recipe_id, str) or not recipe_id.strip():
        raise invalid("시험 레시피 ID를 입력하세요(예: comp_front_01)", "recipe_id")
    if not _ID_RE.fullmatch(recipe_id):
        raise invalid(f"시험 레시피 ID 형식 오류: {recipe_id!r} — 영문 소문자·숫자·_·-만 쓰고, 첫 글자는 소문자나 "
                      "숫자, 64자 이내(예: comp_front_01)", "recipe_id")


@dataclass(frozen=True, slots=True)
class RecipeFolder:
    """한 종류의 저장 폴더: 경로, 방법·확정 목록·확정본 읽기, 확정본 커밋. `*_kind` = 쓸 때 남기는 파일 종류 이름,
    `method_label` = 방법이 없을 때 글에 쓰는 이름."""
    root: str
    index_kind: str
    method_kind: str
    recipe_kind: str
    method_label: str

    @property
    def index_file(self) -> str:
        return f"{self.root}/index.json"

    def recipe_dir(self, recipe_id: str) -> str:
        return f"{self.root}/{recipe_id}"

    def confirmed_index_path(self, recipe_id: str) -> str:
        return f"{self.recipe_dir(recipe_id)}/confirmed.json"

    def snapshot_dir(self, recipe_id: str, recipe_hash: str) -> str:
        return f"{self.recipe_dir(recipe_id)}/{recipe_hash[:12]}"

    def method_path(self, method_id: str) -> str:
        return f"{self.recipe_dir(method_id)}/method.json"

    def read_method(self, files: ProjectFiles, method_id: str, cls: type[M]) -> M:
        """방법 판독. 없으면 NOT_FOUND, 형식 오류·폴더와 다른 ID → INVALID_INPUT."""
        check_method_id(method_id)
        rel = self.method_path(method_id)
        if not files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"{self.method_label} 없음: {method_id}")
        m = decode(cls, files.read_json(rel))
        if m.method_id != method_id:
            raise invalid(f"시험 레시피 파일의 ID {m.method_id!r}가 폴더 {method_id}와 다르다", "method_id")
        return m

    # -------------------------------------------------------------- 확정 목록·확정본

    def _entries(self, files: ProjectFiles, recipe_id: str) -> list[dict]:
        rel = self.confirmed_index_path(recipe_id)
        if not files.exists(rel):
            return []
        data = files.read_json(rel)
        rows = data.get("confirmed", []) if isinstance(data, Mapping) else []
        return [dict(r) for r in rows if isinstance(r, Mapping) and isinstance(r.get("recipe_hash"), str)]

    def confirmed_hashes(self, files: ProjectFiles, recipe_id: str) -> tuple[str, ...]:
        """확정 해시(확정 순서). 없으면 ()."""
        return tuple(r["recipe_hash"] for r in self._entries(files, recipe_id))

    def latest_hash(self, files: ProjectFiles, recipe_id: str) -> str | None:
        hs = self.confirmed_hashes(files, recipe_id)
        return hs[-1] if hs else None

    def read_recipe(self, files: ProjectFiles, recipe_id: str, recipe_hash: str, cls: type[R]) -> R:
        """확정본 `recipe.json` 판독(확정 목록 sha까지). 없음 → NOT_FOUND, method_id 없음(v1 확정본) → INVALID_STATE,
        sha·형식 불일치 → HASH_MISMATCH. 내용의 재해시는 종류별 로더가 본다."""
        check_recipe_id(recipe_id)
        if not isinstance(recipe_hash, str) or not _HASH_RE.fullmatch(recipe_hash):
            raise invalid(f"시험 레시피 식별값 형식 오류: {recipe_hash!r}", "recipe_hash")
        rel = f"{self.snapshot_dir(recipe_id, recipe_hash)}/recipe.json"
        if not files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"확정 시험 레시피 없음: {recipe_id}@{recipe_hash[:12]}",
                              detail=(("path", rel),))
        entry = next((e for e in self._entries(files, recipe_id) if e["recipe_hash"] == recipe_hash), None)
        raw = files.read_bytes(rel, entry.get("recipe_sha256") if entry else None)
        try:
            r = decode(cls, json.loads(raw))
        except (MatfitError, ValueError) as e:
            raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 파일을 읽지 못했습니다(손상되었거나 바깥에서 고쳐졌을 수 있음): {e}") from e
        if not r.method_id:
            raise not_combo_error(rel)
        return r

    def write_recipe(self, files: ProjectFiles, recipe: Any) -> None:
        """확정본 커밋: `recipe.json` → 확정 목록 끝에 추가 → 목록 파일의 조합 ID."""
        rid, h = recipe.recipe_id, recipe.recipe_hash
        ref = files.write_json_atomic(f"{self.snapshot_dir(rid, h)}/recipe.json", recipe, kind=self.recipe_kind)
        self._append_entry(files, rid, h, ref.sha256)
        self.add_index(files, rid)

    def relist(self, files: ProjectFiles, recipe: Any, *, latest: bool = True) -> None:
        """이미 있는 확정본(부르는 쪽이 읽어 검사했다)을 다시 확정했을 때의 목록 정리: 목록에 없으면(목록을 잃었거나
        `recipe.json`만 쓰고 끊김) 넣고, `latest`면 끝(= 최신)으로 옮기고, 목록 파일에 조합 ID가 없으면 넣는다.
        바뀔 것이 없으면 쓰지 않는다."""
        rid, h = recipe.recipe_id, recipe.recipe_hash
        listed = self.confirmed_hashes(files, rid)
        if h not in listed or (latest and listed[-1] != h):
            sha = sha256_bytes(files.read_bytes(f"{self.snapshot_dir(rid, h)}/recipe.json"))
            self._append_entry(files, rid, h, sha)
        self.add_index(files, rid)

    def _append_entry(self, files: ProjectFiles, recipe_id: str, recipe_hash: str, sha256: str) -> None:
        rows = [e for e in self._entries(files, recipe_id) if e["recipe_hash"] != recipe_hash]
        rows.append({"recipe_hash": recipe_hash, "recipe_sha256": sha256})
        files.write_json_atomic(self.confirmed_index_path(recipe_id), {"confirmed": rows}, kind=self.index_kind)

    def add_index(self, files: ProjectFiles, recipe_id: str) -> None:
        """목록 파일에 조합 ID를 넣는다(이미 있으면 쓰지 않는다)."""
        ids = self.recipe_ids(files)
        if recipe_id not in ids:
            files.write_json_atomic(self.index_file, index_payload(files, self.index_file, sorted((*ids, recipe_id))),
                                    kind=self.index_kind)

    def recipe_ids(self, files: ProjectFiles) -> list[str]:
        """목록 파일의 조합 ID(정렬, 형식이 맞는 것만)."""
        if not files.exists(self.index_file):
            return []
        data = files.read_json(self.index_file)
        ids = data.get("recipes", []) if isinstance(data, Mapping) else []
        return sorted(str(r) for r in ids if isinstance(r, str) and _ID_RE.fullmatch(r))


def check_recipe_target(recipe: Any, recipe_id: str) -> None:
    """확정본의 PKG 형상 해시와 조합 ID가 내용과 맞는가. 아니면 HASH_MISMATCH."""
    if package_geometry_hash(recipe.package) != recipe.package_geometry_hash:
        raise MatfitError(ErrorCode.HASH_MISMATCH, "시험 레시피의 패키지 형상이 확정 당시와 다릅니다. [시험 레시피 확정]을 다시 하세요")
    try:
        same = combo_id(recipe.method_id, recipe.package.package_id) == recipe_id
    except MatfitError:
        same = False
    if not same:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 모델 이름 불일치: {recipe_id} ≠ "
                                                   f"{recipe.method_id}--{recipe.package.package_id}")


class MethodStore(Generic[M, R]):
    """방법 × 대상 확정 서비스의 공용 부분(`recipe_combos.ComboSource`). 이어 받는 쪽이 클래스 값과 `_load`·
    `_method_errors`·`package_issues`·`_matcher`·`confirm_combo`를 정한다."""

    kind: str                       # 연결 종류(조합 표·ComboStatus.kind)
    link: "RecipeLink"
    folder: RecipeFolder
    method_type: type[M]

    def __init__(self, files: ProjectFiles, projects: "ProjectService") -> None:
        self._files = files
        self._projects = projects
        self._run_usage: Callable[[str], Sequence[str]] | None = None

    def attach_run_usage(self, runs_using: Callable[[str], Sequence[str]]) -> None:
        """조합 ID → 그 확정 스냅샷을 쓰는 끝나지 않은(이어서 실행할 수 있는) 실행 id(방법 삭제 거절에 쓴다)."""
        self._run_usage = runs_using

    # -------------------------------------------------------------- 종류마다 정하는 것

    def _load(self, recipe_id: str, recipe_hash: str, *, check_files: bool = True) -> R:
        """확정본 판독과 검사. check_files=False면 `recipe.json`만 본다(조합 상태 표시용)."""
        raise NotImplementedError

    def _cleaned(self, method: M) -> M:
        """저장할 값으로 정리한 방법(기본은 그대로)."""
        return method

    def _method_errors(self, method: M) -> Sequence[Issue]:
        """대상과 무관한 방법 값의 오류(저장을 막는다)."""
        raise NotImplementedError

    def package_issues(self, method: M, package: PackageSpec) -> tuple[Issue, ...]:
        """저장하지 않은 방법 × 대상 치수 검사(메쉬 없이, 쓰기 없음). path applies_to.<p>.…"""
        raise NotImplementedError

    def _matcher(self, method: M, package: PackageSpec) -> Callable[[R], str | None]:
        """확정본이 지금 방법·대상과 맞지 않는 사유(맞으면 None)를 답하는 함수."""
        raise NotImplementedError

    def _unconfirmed_reason(self, recipe_id: str) -> str | None:
        """확정본이 하나도 없는데 다시 확정해야 하는 사유(예: v1 변환 직후). 없으면 None = 미확정."""
        return None

    # -------------------------------------------------------------- 조회

    def confirmed(self, recipe_id: str, recipe_hash: str | None = None) -> R:
        check_recipe_id(recipe_id)
        h = recipe_hash if recipe_hash is not None else self.folder.latest_hash(self._files, recipe_id)
        if h is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"확정된 시험 레시피 없음: {recipe_id}")
        return self._load(recipe_id, h)

    def package_changed(self, recipe: Any) -> bool:
        """확정 레시피의 패키지 형상이 지금 프로젝트 PKG와 다른가(패키지가 없어졌어도 True)."""
        pkg = self._projects.load().package(recipe.package.package_id)
        return pkg is None or package_geometry_hash(pkg) != recipe.package_geometry_hash

    def methods(self) -> tuple[str, ...]:
        """시험 레시피(방법) ID(정렬)."""
        return tuple(index_methods(self._files, self.folder.index_file))

    def method(self, method_id: str) -> M:
        """방법 판독(`RecipeFolder.read_method`)."""
        return self.folder.read_method(self._files, method_id, self.method_type)

    # -------------------------------------------------------------- 방법 저장·복사·삭제

    def save_method(self, method: M) -> ArtifactRef:
        """방법 저장(확정본·해시는 그대로). 값 오류 → INVALID_INPUT(issues). 적용 PKG는 `set_applies_to`와 같은 규칙(빼는
        PKG에 케이스가 있으면 거절). 목록에 없는 method.json(고아)이 있으면 그 적용 PKG를 기준으로 검사하고 목록에
        넣는다(경고 로그)."""
        clean: Any = self.check_method(method)
        mid = clean.method_id
        orphan = self._orphan(mid)
        ref = self._write_method(clean)
        if mid not in self.methods():
            write_index_methods(self._files, self.folder.index_file, (*self.methods(), mid), self.folder.index_kind)
            if orphan:
                _log.warning(orphan_adopted_message(self.folder.recipe_dir(mid), mid))
        return ref

    def check_method(self, method: M) -> M:
        """`save_method`가 쓸 방법(쓰기 없음): 저장 검사를 모두 하고 값과 적용 PKG를 정리한 것. 어기면 INVALID_INPUT."""
        mid = method.method_id                                      # type: ignore[attr-defined]
        check_method_id(mid)
        clean: Any = self._cleaned(method)
        issues = self._method_errors(clean)
        if issues:
            raise invalid(f"시험 레시피 {mid} 검사 실패 ({len(issues)}건): {issues[0].message}", issues=issues)
        old: Any = self._orphan_or_none(mid) if self._orphan(mid) else self._method_or_none(mid)
        applies = check_applies_to(self.link, self._projects.load(), mid,
                                   old.applies_to if old is not None else (), clean.applies_to)
        return replace(clean, applies_to=applies)

    def copy_method(self, method_id: str, new_id: str | None = None) -> M:
        """방법 복사본 저장(조건 추가): ID 기본 `<m>_tN`(N = 2부터 비어 있는 번호). 40자를 넘으면 INVALID_INPUT,
        이미 있는 ID도 INVALID_INPUT."""
        src: Any = self.method(method_id)
        if new_id is None:
            n = 2
            while self._id_taken(f"{method_id}_t{n}"):
                n += 1
            new_id = f"{method_id}_t{n}"
        check_method_id(new_id)
        self._check_free_id(new_id)
        self.save_method(replace(src, method_id=new_id))
        return self.method(new_id)

    def delete_method(self, method_id: str) -> M:
        """방법 삭제(방법 폴더와 목록의 그 ID만, 조합 확정본은 그대로). 그 조합에 연결됐거나 그 조건을 쓰는 케이스가
        있으면 INVALID_INPUT(케이스 목록), 그 조합 확정본을 쓰는 끝나지 않은 실행이 있으면 INVALID_INPUT(실행 목록)."""
        m = self.method(method_id)
        cases = method_cases(self.link, self._projects.load(), method_id)
        if cases:
            raise invalid(f"시험 레시피 {method_id}에 반영됐거나 그 조건을 쓰는 케이스가 있어 삭제할 수 없다: "
                          f"{', '.join(cases)} — '3. 시험 케이스·데이터'에서 그 케이스를 정리한 뒤 지운다", "method_id")
        combos = [rid for rid in self.folder.recipe_ids(self._files) if (split_combo(rid) or ("",))[0] == method_id]
        runs = tuple(dict.fromkeys(r for rid in combos for r in (self._run_usage(rid) if self._run_usage else ())))
        if runs:
            raise invalid(f"시험 레시피 {method_id}의 {self.link.noun}별 시험 모델을 쓰는 끝나지 않은 실행이 있어 삭제할 수 없다: "
                          f"{', '.join(runs)} — '5. 실행·진행 상황'에서 그 실행이 끝나거나 취소된 뒤 지운다", "method_id")
        self._files.remove_dir(self.folder.recipe_dir(method_id), self.folder.root)
        write_index_methods(self._files, self.folder.index_file, [x for x in self.methods() if x != method_id],
                            self.folder.index_kind)
        return m

    # -------------------------------------------------------------- 대상(적용 PKG)

    def applies_to(self, method_id: str) -> tuple[str, ...]:
        return self.method(method_id).applies_to                    # type: ignore[attr-defined]

    def set_applies_to(self, method_id: str, package_ids: Sequence[str]) -> tuple[str, ...]:
        """적용 PKG 바꾸기(`check_applies_to`: PKG 존재·조합 ID, 중복 제거·순서 유지, 빼는 PKG의 케이스 거절).
        해시·확정본은 그대로."""
        m: Any = self.method(method_id)
        clean = check_applies_to(self.link, self._projects.load(), method_id, m.applies_to, package_ids)
        if clean != m.applies_to:
            self._write_method(replace(m, applies_to=clean))
        return clean

    def _target_issues(self, method: Any) -> list[Issue]:
        """적용 PKG마다: 프로젝트에 있는가, 조합 ID 규칙, `package_issues`(방법 검사 `method_issues`의 대상 부분)."""
        out: list[Issue] = []
        project = self._projects.load()
        for p in method.applies_to:
            pkg = project.package(p)
            if pkg is None:
                out.append(Issue(ErrorCode.INVALID_INPUT, f"applies_to.{p}", f"{unknown_package(self.link)}: {p}"))
                continue
            try:
                combo_id(method.method_id, p)
            except MatfitError as e:
                out.append(Issue(e.code, f"applies_to.{p}", e.message))
            out += self.package_issues(method, pkg)
        return out

    def replace_target(self, method_id: str, old: str, new: str | None) -> bool:
        """대상 ID `old`를 같은 자리에서 `new`로 바꾸거나(대상 ID 바꾸기) 뺀다(None, 대상 삭제). 대상이 아니면 False(쓰기 없음)."""
        m: Any = self.method(method_id)
        if old not in m.applies_to:
            return False
        self._write_method(replace(m, applies_to=swapped_targets(m.applies_to, old, new)))
        return True

    def carry_combo(self, method_id: str, old: str, new: str, hashes: Collection[str]) -> tuple[str, ...]:
        """대상 ID를 `old` → `new`로 바꿀 때 확정본 `hashes`를 새 ID의 조합 폴더로 이어 옮긴다(확정 순서대로). 치수가 같아 확정 해시는
        그대로이고, 읽을 수 없는 확정본은 건너뛴다. 옛 폴더는 남긴다(지난 실행이 읽는다). 반환 = 옮긴 해시."""
        src, dst = combo_id(method_id, old), combo_id(method_id, new)
        out = []
        for h in carry_order(self.folder.confirmed_hashes(self._files, src), hashes):
            try:
                self.folder.relist(self._files, self._load(dst, h))      # 예전에 이 ID로 쓰던 것과 내용이 같다
                out.append(h)
                continue
            except MatfitError:
                pass
            try:
                rec: Any = self._load(src, h)
            except MatfitError:
                continue
            here, there = self.folder.snapshot_dir(src, h), self.folder.snapshot_dir(dst, h)
            for rel in self._files.list_names(here, ""):                  # type: ignore[attr-defined]
                name = rel.rsplit("/", 1)[-1]
                if name != "recipe.json":
                    self._files.write_bytes_atomic(f"{there}/{name}", self._files.read_bytes(rel), kind=self.folder.recipe_kind)
            self.folder.write_recipe(self._files, replace(rec, recipe_id=dst, package=replace(rec.package, package_id=new)))
            out.append(h)
        return tuple(out)

    # -------------------------------------------------------------- 확정 상태·케이스 연결

    def combo_status(self, method_id: str, package_id: str, method: M | None = None) -> ComboStatus:
        """조합 상태: 최신 확정본부터, 지금 방법·PKG와 맞는(`_matcher`) 확정본이 있으면 확정. 없으면 최신 확정본의 사유로
        재확정 필요. 확정본이 없으면 미확정. `method`를 주면 저장본 대신 그 값으로 본다(이미 읽은 저장본, 저장할 값)."""
        m = method if method is not None else self.method(method_id)
        rid = combo_id(method_id, package_id)
        hs = self.folder.confirmed_hashes(self._files, rid)
        project = self._projects.load()
        cases = combo_cases(self.link, project, method_id, package_id)

        def status(state: str, reason: str, h: str | None) -> ComboStatus:
            return ComboStatus(self.kind, method_id, package_id, rid, state, reason, h, cases)  # type: ignore[arg-type]

        why = self._unconfirmed_reason(rid) if not hs else None
        if why is not None:
            return status("재확정 필요", why, None)
        pkg = project.package(package_id)
        if pkg is None:
            return status("재확정 필요" if hs else "미확정", f"{unknown_package(self.link)}: {package_id}",
                          hs[-1] if hs else None)
        if not hs:
            return status("미확정", "", None)
        mismatch = self._matcher(m, pkg)
        first: str | None = None
        for h in reversed(hs):
            try:
                rec = self._load(rid, h, check_files=False)   # 표시용: recipe.json만(파일 sha는 컴파일 검사)
            except MatfitError as e:
                first = first or f"확정 모델 {h[:8]}을 읽을 수 없다: {e.message}"
                continue
            why = mismatch(rec)
            if why is None:
                return status("확정", "", h)
            first = first or why
        return status("재확정 필요", first or method_changed_reason(method_id), hs[-1])

    def sync_cases(self, method_id: str, package_id: str) -> tuple[str, ...]:
        """이 종류의 케이스에는 조건 사본 칸이 없다: 쓰는 것 없음."""
        self.method(method_id)
        combo_id(method_id, package_id)
        return ()

    def autolink_combo(self, snapshot: Any) -> tuple[str, ...]:
        """조합 확정본에 자동 연결: 조건 = m이고 시편 PKG가 p이며 미연결이거나 같은 조합에 연결된 케이스를 `link_recipe`로
        연결한다(이미 그 확정본이면 건너뜀). 다른 조합·레시피에 연결된 케이스는 건드리지 않는다. 확정본 PKG 형상이 지금과
        다르면 아무것도 하지 않는다."""
        if snapshot is None or not snapshot.method_id:
            return ()
        method_id, package_id = snapshot.method_id, snapshot.package.package_id
        if split_combo(snapshot.recipe_id) != (method_id, package_id) or self.package_changed(snapshot):
            return ()
        project = self._projects.load()
        ids = [c.case_id for c in sync_targets(self.link, project, method_id, package_id)
               if c.condition_id == method_id and self.link.linked(c) != (snapshot.recipe_id, snapshot.recipe_hash)]
        if ids:
            self._projects.link_recipe(self.link.kind, ids, snapshot.recipe_id, snapshot.recipe_hash)
        return tuple(ids)

    # -------------------------------------------------------------- 내부

    def _write_method(self, method: Any) -> ArtifactRef:
        return self._files.write_json_atomic(self.folder.method_path(method.method_id), method,
                                             kind=self.folder.method_kind)

    def _method_or_none(self, method_id: str) -> M | None:
        try:
            return self.method(method_id)
        except MatfitError as e:
            if e.code == ErrorCode.NOT_FOUND:
                return None
            raise

    def _orphan(self, method_id: str) -> bool:
        """목록(index.json `methods`)에 없는 method.json이 있는가(method.json을 쓴 뒤 목록을 쓰기 전에 멈춘 경우)."""
        return self._files.exists(self.folder.method_path(method_id)) and method_id not in self.methods()

    def _orphan_or_none(self, method_id: str) -> M | None:
        """고아 method.json 판독(읽을 수 없거나 폴더와 ID가 다르면 None — 저장이 덮어쓴다)."""
        try:
            return self.method(method_id)
        except (MatfitError, ValueError, OSError):
            return None

    def _id_taken(self, recipe_id: str) -> bool:
        return self._files.exists(self.folder.method_path(recipe_id)) or recipe_id in self.methods()

    def _check_free_id(self, method_id: str) -> None:
        if self._orphan(method_id):
            raise orphan_method_error(self.folder.recipe_dir(method_id), method_id)
        if self._id_taken(method_id):
            raise invalid(f"이미 있는 시험 레시피 ID: {method_id}", "method_id")


__all__ = ["MethodStore", "RecipeFolder", "check_recipe_id", "check_recipe_target", "invalid"]
