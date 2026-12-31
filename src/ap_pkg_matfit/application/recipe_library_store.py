"""시험 레시피 전역 라이브러리의 저장소(단계 25, 계약 stage25-recipe-library.md §2·§5). 시편 라이브러리(단계 39)도 폴더와 부르는
말(`LibrarySpace`)만 바꿔 같이 쓴다. 아래 글은 시험 레시피의 이름으로 적었다.

배치(시험기·지그·재료카드 라이브러리와 같은 루트 `rig_library.default_library_root`):
- `test_recipes/index.json` — `{"schema": 1, "recipes": [ID…]}`(정렬).
- `test_recipes/<id>/recipe.json` — 종류·base·숨김·버전 목록(rev 오름차순, 버전 파일 sha256).
- `test_recipes/<id>/v0002.json` — 버전 하나의 내용. **한 번만 쓴다**: 쓰기 직전에 있는지 보고, 있으면 다음 번호를 쓴다.
- `test_recipes/.lock` — 쓰기 잠금(조립할 때 `OsProjectLock(라이브러리 루트, label, LOCK_REL)`).

쓰기 순서는 버전 파일 → `recipe.json` → `index.json`이다. 도중에 끊기면
- 목록에 없는 버전 파일이 남는다 → 그 번호를 건너뛴다.
- `recipe.json`만 있고 색인에 없다 → 목록에 나오지 않고, 같은 ID를 다음에 등록할 때 이어 쓰면서 색인에 넣는다.
- 색인 파일이 없거나 깨졌다 → 폴더를 훑어 목록을 만들고(`recipe.json`이 있는 ID 모두) 다음 쓰기 때 색인을 다시 쓴다.
쓰기(`add_version`·`set_hidden`)만 잠금 안에서 `recipe.json`을 다시 읽고 한다. 읽기는 잠그지 않는다(파일마다 원자적 교체).

기본 레시피는 프로그램 리소스에서 받은 값(`builtins`)으로만 있고 늘 v1이다(이 폴더로 복사하지 않는다). 사용자가 갱신하면
같은 ID 폴더에 `base: "builtin"`으로 v2부터 쓴다. 같은 ID를 사용자가 먼저 만들었으면(`base: "user"`) 사용자 것이 이긴다.
삭제는 없다(숨기기만).

버전 내용에 담을 수 없는 원본 파일(가져온 PKG의 .k)은 `<id>/files/<sha256>.<확장자>`에 버전 파일보다 먼저 쓴다. 이름이 곧
내용이라 여러 버전이 같은 원본을 함께 쓴다.

이 모듈은 시험 종류도 `body`의 뜻도 모른다(뜻 없는 JSON). 방법 DTO로 바꾸는 일은 종류별 어댑터가 한다.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.labels import internal_error
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes, to_jsonable

from .ports import Clock, ProjectFiles, ProjectLock
from .project_folder import folder_name_problem
from .recipe_combos import check_method_id

RECIPES_DIR = "test_recipes"                 # 전역 라이브러리 루트 기준
INDEX_FILE = f"{RECIPES_DIR}/index.json"
META_FILE = "recipe.json"
LOCK_REL = f"{RECIPES_DIR}/.lock"
LOCK_TIMEOUT_S = 5.0                         # 쓰기 잠금 대기 상한(프로젝트 잠금과 같은 값)
SCHEMA = 1
BUILTIN_REV = 1                              # 기본 레시피의 버전(사용자 갱신본은 그다음 번호부터)
NOTE_MAX = 2000

_log = logging.getLogger(__name__)

Base = Literal["builtin", "user"]
_KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_BLOB_RE = re.compile(r"^([0-9a-f]{64})\.[a-z0-9]{1,8}$")
_ABS_PATH_RE = re.compile(r"(?<![\w.])(?:/(?=\S)|[A-Za-z]:[\\/]|\\\\)")      # 글 속의 절대 경로(/a, C:\a, \\서버)


def check_recipe_id(recipe_id: str) -> None:
    """라이브러리 레시피 ID = 시험 레시피 ID 규칙(`check_method_id`) + 폴더 이름으로 쓸 수 없는 이름(Windows 예약 이름 con·
    nul·com1 …) 금지. 라이브러리 폴더는 다른 OS와 같이 쓸 수 있어 모든 OS에서 막는다. 어기면 INVALID_INPUT."""
    check_method_id(recipe_id)
    why = folder_name_problem(recipe_id)
    if why is not None:
        raise _error(ErrorCode.INVALID_INPUT, f"라이브러리 시험 레시피 ID로 쓸 수 없습니다({why}). 다른 이름을 쓰세요")


@dataclass(frozen=True, slots=True)
class LibrarySpace:
    """전역 라이브러리 하나의 폴더·파일 이름과 부르는 말."""
    folder: str                              # 라이브러리 루트 아래 폴더
    meta_file: str
    list_key: str                            # 색인의 목록 칸 이름
    id_key: str                              # 항목·버전 파일의 ID 칸 이름
    file_kind: str                           # 파일 쓰기 기록에 남는 종류 이름의 앞부분
    what: str                                # 오류 글에서 부르는 말
    short: str
    require_id: Callable[[str], None]        # 쓸 수 없는 ID면 INVALID_INPUT

    @property
    def index_file(self) -> str:
        return f"{self.folder}/index.json"

    @property
    def lock_rel(self) -> str:
        return f"{self.folder}/.lock"

    def meta_rel(self, recipe_id: str) -> str:
        return f"{self.folder}/{recipe_id}/{self.meta_file}"

    def version_rel(self, recipe_id: str, rev: int) -> str:
        return f"{self.folder}/{recipe_id}/v{rev:04d}.json"

    def blob_rel(self, recipe_id: str, name: str) -> str:
        return f"{self.folder}/{recipe_id}/files/{name}"

    def is_id(self, recipe_id: object) -> bool:
        try:
            self.require_id(recipe_id)  # type: ignore[arg-type]
        except MatfitError:
            return False
        return True


RECIPE_SPACE = LibrarySpace(RECIPES_DIR, META_FILE, "recipes", "recipe_id", "test_recipe", "시험 레시피", "레시피",
                            check_recipe_id)
meta_rel, version_rel = RECIPE_SPACE.meta_rel, RECIPE_SPACE.version_rel


@dataclass(frozen=True, slots=True)
class LibraryVersion:
    """버전 하나. sha256 = 버전 파일 바이트의 해시(기본 레시피는 그 항목의 `content_hash`, 등록 시각은 "")."""
    rev: int
    sha256: str
    registered_utc: str
    note: str
    builtin: bool


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    """목록 한 줄. versions는 rev 오름차순. error가 있으면 손상된 항목이다: versions는 비고, 종류를 알 수 없으면 kind는
    ""(종류로 거른 목록에도 나온다)."""
    recipe_id: str
    kind: str
    base: Base
    hidden: bool
    versions: tuple[LibraryVersion, ...]
    error: str = ""

    @property
    def latest(self) -> LibraryVersion | None:
        """최신 버전(손상된 항목은 None)."""
        return self.versions[-1] if self.versions else None

    def version(self, rev: int) -> LibraryVersion | None:
        return next((v for v in self.versions if v.rev == rev), None)


@dataclass(frozen=True, slots=True)
class _Builtin:
    """프로그램 기본 레시피 하나. content = {"template": …} | {"body": …, "context": {}}(JSON 값)."""
    recipe_id: str
    kind: str
    content: Mapping
    version: LibraryVersion

    @classmethod
    def of(cls, row: Mapping, space: LibrarySpace) -> "_Builtin":
        rid, kind = row.get("recipe_id"), row.get("kind")
        shape = next((n for n in ("template", "body") if n in row), "")
        if not space.is_id(rid) or not _is_kind(kind) or set(row) != {"recipe_id", "kind", shape} \
                or not isinstance(row[shape], Mapping):
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"기본 {space.what} 형식 오류: {rid!r} — recipe_id·kind와 "
                              "template·body 중 하나(객체)만 쓴다"))
        value = to_jsonable(dict(row[shape]))
        sha = content_hash({"kind": kind, shape: value})
        return cls(str(rid), str(kind), {shape: value} if shape == "template" else {shape: value, "context": {}},
                   LibraryVersion(BUILTIN_REV, sha, "", "", True))


@dataclass(frozen=True, slots=True)
class _Meta:
    """`recipe.json` 한 개. versions는 이 폴더에 버전 파일이 있는 것만(기본 v1은 넣지 않는다)."""
    recipe_id: str
    kind: str
    base: Base
    hidden: bool
    versions: tuple[LibraryVersion, ...]

    def as_json(self, space: LibrarySpace) -> dict[str, object]:
        return {"schema": SCHEMA, space.id_key: self.recipe_id, "kind": self.kind, "base": self.base,
                "hidden": self.hidden,
                "versions": [{"rev": v.rev, "sha256": v.sha256, "registered_utc": v.registered_utc, "note": v.note}
                             for v in self.versions]}

    @classmethod
    def from_json(cls, data: object, recipe_id: str, space: LibrarySpace) -> "_Meta":
        """형식이 틀리면 ValueError(부르는 쪽이 손상 오류로 바꾼다)."""
        if not isinstance(data, Mapping):
            raise ValueError("내용 형식이 다릅니다")
        if data.get("schema") != SCHEMA:
            raise ValueError(f"파일 형식 버전 {data.get('schema')!r}(이 프로그램은 {SCHEMA}만 읽습니다)")
        if data.get(space.id_key) != recipe_id:
            raise ValueError(f"{space.what} ID {data.get(space.id_key)!r}가 폴더 이름과 다릅니다")
        kind, base, hidden, rows = (data.get(k) for k in ("kind", "base", "hidden", "versions"))
        if not _is_kind(kind):
            raise ValueError(f"시험 종류 값 오류: {kind!r}")
        if base not in ("builtin", "user"):
            raise ValueError(f"기본·등록 구분 값 오류: {base!r}")
        if not isinstance(hidden, bool):
            raise ValueError(f"숨김 표시 값 오류: {hidden!r}")
        if not isinstance(rows, list) or (base == "user" and not rows):
            raise ValueError("버전 목록이 비었거나 형식이 다릅니다")
        versions = tuple(_version(r) for r in rows)
        first = BUILTIN_REV + 1 if base == "builtin" else 1
        revs = [first - 1, *(v.rev for v in versions)]
        if any(b <= a for a, b in zip(revs, revs[1:])):
            raise ValueError(f"버전 번호가 v{first}부터 오름차순이 아닙니다: {revs[1:]}")
        return cls(recipe_id, str(kind), base, hidden, versions)


def _is_kind(kind: object) -> bool:
    return isinstance(kind, str) and _KIND_RE.fullmatch(kind) is not None


def _version(row: object) -> LibraryVersion:
    if not isinstance(row, Mapping):
        raise ValueError("버전 항목 형식이 다릅니다")
    rev, sha, utc, note = (row.get(k) for k in ("rev", "sha256", "registered_utc", "note"))
    if isinstance(rev, bool) or not isinstance(rev, int):
        raise ValueError(f"버전 번호 {rev!r}")
    if not isinstance(sha, str) or not _SHA_RE.fullmatch(sha):
        raise ValueError(f"v{rev} 파일 식별값 오류: {sha!r}")
    if not isinstance(utc, str) or not isinstance(note, str):
        raise ValueError(f"v{rev} 등록 시각·메모 형식이 다릅니다")
    return LibraryVersion(rev, sha, utc, note, False)


def _error(code: ErrorCode, msg: str, detail: tuple[tuple[str, str], ...] = ()) -> MatfitError:
    return MatfitError(code, msg, detail=detail, issues=(Issue(code, "recipe_id", msg),))


def safe_error_text(e: BaseException, root: Path | None = None) -> str:
    """오류 → 화면·에이전트에 보일 글. 사용자 PC의 절대 경로를 넣지 않는다: 오류 종류와 사유만 쓰고, `root` 안의 파일이면
    그 안의 상대 경로를 붙인다. 원래 글(`str(e)`)은 부르는 쪽이 로그에 남긴다."""
    if isinstance(e, MatfitError):
        return e.message
    why = (e.strerror if isinstance(e, OSError) else None) or str(e)
    text = type(e).__name__ + (f": {why}" if why and not _ABS_PATH_RE.search(why) else "")
    name = e.filename if isinstance(e, OSError) else None
    if root is None or not isinstance(name, (str, Path)):
        return text
    try:
        rel = Path(name).relative_to(root).as_posix()
    except ValueError:
        return text
    return f"{text}({rel})" if rel != "." else text


class RecipeLibraryStore:
    """시험 레시피 라이브러리 폴더 읽기·쓰기. `files`는 라이브러리 루트 기준 ProjectFiles, `lock`은 `space.lock_rel` 잠금."""

    def __init__(self, files: ProjectFiles, lock: ProjectLock, clock: Clock, builtins: Sequence[Mapping],
                 space: LibrarySpace = RECIPE_SPACE) -> None:
        self._space = space
        self._files = files
        self._lock = lock
        self._clock = clock
        rows = [_Builtin.of(b, space) for b in builtins]
        self._builtins = {b.recipe_id: b for b in rows}      # 리소스 순서
        if len(self._builtins) != len(rows):
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"기본 {space.what}의 recipe_id가 겹침"))

    @property
    def root(self) -> Path | None:
        """라이브러리 루트 폴더(폴더가 아닌 저장소면 None)."""
        root = getattr(self._files, "root", None)
        return Path(root) if root is not None else None

    # -------------------------------------------------------------- 조회

    def entries(self, kind: str | None = None, include_hidden: bool = False) -> tuple[LibraryEntry, ...]:
        """기본 레시피(리소스 순서), 이어 사용자 레시피(ID 순). `recipe.json`만 읽는다 — 버전 파일의 해시는 `content`가
        본다. 손상된 항목은 error를 채운 줄로 나오고 나머지는 그대로 나온다."""
        rows: list[LibraryEntry] = []
        for rid in (*self._builtins, *sorted(self._index_ids() - set(self._builtins))):
            try:
                e = self._entry(rid, self._meta(rid), listed=True)
            except MatfitError as err:
                b = self._builtins.get(rid)
                e = LibraryEntry(rid, b.kind if b else "", "builtin" if b else "user", False, (), err.message)
            if e is None or (e.hidden and not include_hidden) or (kind is not None and e.kind not in ("", kind)):
                continue
            rows.append(e)
        # 기본 레시피는 이미 리소스 순서다(안정 정렬). 같은 ID를 사용자가 만들었거나 사라진 기본은 사용자 쪽에 넣는다
        rows.sort(key=lambda e: (0, "") if e.base == "builtin" and e.recipe_id in self._builtins else (1, e.recipe_id))
        return tuple(rows)

    def entry(self, recipe_id: str) -> LibraryEntry:
        """목록에 있는 항목 하나(숨긴 것 포함). 없으면 NOT_FOUND, 손상됐으면 INVALID_STATE."""
        return self._load(recipe_id)[1]

    def content(self, recipe_id: str, rev: int) -> Mapping:
        """버전 내용(고쳐도 되는 사본): 기본 template은 `{"template": …}`, 그 밖은 `{"body": …, "context": …}`.
        없으면 NOT_FOUND, 버전 파일의 sha256이 `recipe.json` 기록과 다르면 HASH_MISMATCH."""
        v = self._load(recipe_id)[1].version(rev)
        if v is None:
            raise _error(ErrorCode.NOT_FOUND, f"라이브러리의 {self._space.what} {recipe_id}에 없는 버전입니다: v{rev}")
        if v.builtin:
            return to_jsonable(self._builtins[recipe_id].content)  # type: ignore[return-value]
        rel = self._space.version_rel(recipe_id, rev)
        if not self._files.exists(rel):
            raise _error(ErrorCode.NOT_FOUND, f"라이브러리의 {self._space.what} {recipe_id} v{rev} 파일이 없습니다: {rel}")
        data = self._files.read_bytes(rel)
        if sha256_bytes(data) != v.sha256:
            raise _error(ErrorCode.HASH_MISMATCH, f"라이브러리의 {self._space.what} {recipe_id} v{rev} 파일이 등록 때와 "
                         "다릅니다", (("path", rel), ("expected", v.sha256)))
        try:
            obj = json.loads(data)
            body, context = obj["body"], obj["context"]
        except (ValueError, KeyError, TypeError) as e:
            raise self._damaged(recipe_id, f"v{rev} 형식 오류: {e!r}") from e
        if not isinstance(body, Mapping) or not isinstance(context, Mapping):
            raise self._damaged(recipe_id, f"v{rev} 형식 오류: body·context가 객체가 아니다")
        return {"body": body, "context": context}

    def blob(self, recipe_id: str, name: str) -> bytes:
        """함께 둔 원본 파일. 없으면 NOT_FOUND, 내용이 이름과 다르면 HASH_MISMATCH."""
        m, rel = _BLOB_RE.fullmatch(name), self._space.blob_rel(recipe_id, name)
        if m is None or not self._space.is_id(recipe_id) or not self._files.exists(rel):
            raise _error(ErrorCode.NOT_FOUND, f"라이브러리의 {self._space.what} {recipe_id}의 원본 파일이 없습니다: {rel}")
        data = self._files.read_bytes(rel)
        if sha256_bytes(data) != m[1]:
            raise _error(ErrorCode.HASH_MISMATCH, f"라이브러리의 {self._space.what} {recipe_id}의 원본 파일이 등록 때와 다릅니다",
                         (("path", rel), ("expected", m[1])))
        return data

    # -------------------------------------------------------------- 쓰기

    def add_version(self, recipe_id: str, kind: str, body: Mapping, context: Mapping[str, str], note: str,
                    base_rev: int | None, blobs: Mapping[str, bytes] | None = None) -> LibraryVersion:
        """새 버전을 등록한다. `base_rev` None = 새 레시피(목록에 이미 있는 ID면 숨긴 것이어도 INVALID_INPUT), 정수 = 그
        버전을 보고 갱신(없는 ID면 NOT_FOUND, 최신 버전이 그것이 아니면 CONFLICT). 종류가 다르면 INVALID_INPUT.
        갱신하면 숨김을 푼다. 손상된 항목에는 쓰지 않는다(INVALID_STATE). `blobs` = 함께 둘 원본 파일
        (`<sha256>.<확장자>` → 바이트)."""
        sp = self._space
        sp.require_id(recipe_id)
        if not _is_kind(kind):
            raise _error(ErrorCode.INVALID_INPUT, internal_error(f"{sp.what} 종류 형식 오류: {kind!r}"))
        if not isinstance(body, Mapping) or not isinstance(context, Mapping):
            raise _error(ErrorCode.INVALID_INPUT, internal_error(f"{sp.what} 내용(body·context)이 객체가 아님"))
        if not isinstance(note, str) or len(note) > NOTE_MAX:
            raise _error(ErrorCode.INVALID_INPUT, f"메모는 {NOTE_MAX}자 이하여야 합니다")
        with self._lock.hold(LOCK_TIMEOUT_S):
            meta = self._meta(recipe_id)
            cur = self._entry(recipe_id, meta)
            if base_rev is None:
                # 색인에 없는 recipe.json(끊긴 등록)은 목록에 없던 것이라 새 레시피로 받아 이어 쓴다
                if cur is not None and (recipe_id in self._builtins or recipe_id in self._index_ids()):
                    raise _error(ErrorCode.INVALID_INPUT, f"라이브러리에 이미 있는 {sp.what} ID입니다: {recipe_id}"
                                 f"{f'(숨긴 {sp.short})' if cur.hidden else ''}")
            elif cur is None:
                raise self._not_found(recipe_id)
            if cur is not None and cur.kind != kind:
                raise _error(ErrorCode.INVALID_INPUT,
                             f"시험 종류가 다릅니다: 라이브러리의 {recipe_id}는 {cur.kind}, 등록하려는 것은 {kind}")
            last = cur.versions[-1].rev if cur is not None else 0
            if base_rev is not None and last != base_rev:
                raise _error(ErrorCode.CONFLICT, f"그 사이 v{last}{_ga(last)} 등록됐습니다" if last > base_rev else
                             f"라이브러리의 {recipe_id} 최신 버전은 v{last}입니다(기준 v{base_rev})",
                             (("reason", "newer_version"), ("latest_rev", str(last)), ("base_rev", str(base_rev))))
            rev = last + 1
            while self._files.exists(sp.version_rel(recipe_id, rev)):      # 끊긴 등록이 남긴 파일: 덮지 않고 건너뛴다
                rev += 1
            for name, data in (blobs or {}).items():
                self._put_blob(recipe_id, name, data)
            ref = self._files.write_json_atomic(
                sp.version_rel(recipe_id, rev), {"schema": SCHEMA, sp.id_key: recipe_id, "kind": kind, "rev": rev,
                                                 "body": body, "context": context}, kind=f"{sp.file_kind}_version")
            added = LibraryVersion(rev, ref.sha256, self._clock.now_utc(), note, False)
            old = meta.versions if meta is not None and cur is not None else ()
            self._save(_Meta(recipe_id, kind, cur.base if cur is not None else "user", False, (*old, added)))
            return added

    def set_hidden(self, recipe_id: str, hidden: bool) -> LibraryEntry:
        """목록에서 숨기거나 다시 보인다(파일은 그대로). 기본 레시피도 `recipe.json`(버전 목록은 비어 있음)에 적는다."""
        with self._lock.hold(LOCK_TIMEOUT_S):
            meta, e = self._load(recipe_id)
            if e.hidden == bool(hidden):
                return e
            self._save(_Meta(recipe_id, e.kind, e.base, bool(hidden), meta.versions if meta is not None else ()))
            return replace(e, hidden=bool(hidden))

    # -------------------------------------------------------------- 내부

    def _damaged(self, recipe_id: str, why: str) -> MatfitError:
        return _error(ErrorCode.INVALID_STATE, f"라이브러리의 {self._space.what} {recipe_id} 파일이 손상됐습니다: {why}")

    def _not_found(self, recipe_id: object) -> MatfitError:
        return _error(ErrorCode.NOT_FOUND, f"라이브러리에 없는 {self._space.what}입니다: {recipe_id}")

    def _put_blob(self, recipe_id: str, name: str, data: bytes) -> None:
        """원본 파일 쓰기(잠금 안). 같은 내용이 이미 있으면 그대로 두고, 깨진 것은 다시 쓴다."""
        m, rel = _BLOB_RE.fullmatch(name), self._space.blob_rel(recipe_id, name)
        if m is None or sha256_bytes(data) != m[1]:
            raise _error(ErrorCode.INVALID_INPUT, internal_error(f"원본 파일 이름이 내용의 sha256과 다름: {name!r}"))
        if not (self._files.exists(rel) and sha256_bytes(self._files.read_bytes(rel)) == m[1]):
            self._files.write_bytes_atomic(rel, data, kind=f"{self._space.file_kind}_file")

    def _meta(self, recipe_id: str) -> _Meta | None:
        """`recipe.json`(없으면 None). 읽을 수 없거나 형식이 틀리면 INVALID_STATE."""
        rel = self._space.meta_rel(recipe_id)
        try:
            if not self._files.exists(rel):
                return None
            meta = _Meta.from_json(json.loads(self._files.read_bytes(rel)), recipe_id, self._space)
        except OSError as e:
            _log.warning("라이브러리의 %s %s 읽기 실패: %s", self._space.what, recipe_id, e)
            raise self._damaged(recipe_id, f"{self._space.meta_file} {safe_error_text(e)}") from e
        except (MatfitError, ValueError) as e:      # JSONDecodeError·UnicodeDecodeError는 ValueError
            raise self._damaged(recipe_id, f"{self._space.meta_file} {e.message if isinstance(e, MatfitError) else e}") from e
        b = self._builtins.get(recipe_id)
        if b is not None and meta.base == "builtin" and b.kind != meta.kind:
            raise self._damaged(recipe_id, f"{self._space.meta_file} 종류 {meta.kind}가 기본 {self._space.short}({b.kind})와 다르다")
        return meta

    def _entry(self, recipe_id: str, meta: _Meta | None, listed: bool = False) -> LibraryEntry | None:
        """기본 레시피와 `recipe.json`을 합친 항목(없으면 None). `listed` = 색인에 있는 ID라 파일이 있어야 한다."""
        b = self._builtins.get(recipe_id)
        if meta is None:
            if b is not None:
                return LibraryEntry(recipe_id, b.kind, "builtin", False, (b.version,))
            if listed:
                raise self._damaged(recipe_id, f"목록에 있는데 {self._space.meta_file}이 없다")
            return None
        v1 = (b.version,) if b is not None and meta.base == "builtin" else ()
        if not v1 and not meta.versions:      # 프로그램에서 사라진 기본 레시피를 숨긴 기록만 남았다
            return None
        return LibraryEntry(recipe_id, meta.kind, meta.base, meta.hidden, (*v1, *meta.versions))

    def _load(self, recipe_id: str) -> tuple[_Meta | None, LibraryEntry]:
        """목록에 있는 항목과 그 `recipe.json`. 없으면 NOT_FOUND, 손상됐으면 INVALID_STATE."""
        if not self._space.is_id(recipe_id) or not (recipe_id in self._builtins or recipe_id in self._index_ids()):
            raise self._not_found(recipe_id)
        meta = self._meta(recipe_id)
        e = self._entry(recipe_id, meta, listed=True)
        if e is None:
            raise self._not_found(recipe_id)
        return meta, e

    def _save(self, meta: _Meta) -> None:
        """`recipe.json` → 색인(그 ID가 없거나 색인이 없거나 깨졌을 때만 다시 쓴다). 잠금 안에서만 부른다."""
        self._files.write_json_atomic(self._space.meta_rel(meta.recipe_id), meta.as_json(self._space), kind=self._space.file_kind)
        ids = self._read_index()
        if ids is None or meta.recipe_id not in ids:
            ids = self._scan_ids() if ids is None else ids
            self._files.write_json_atomic(self._space.index_file, {"schema": SCHEMA, self._space.list_key: sorted({*ids, meta.recipe_id})},
                                          kind=f"{self._space.file_kind}_index")

    def _index_ids(self) -> set[str]:
        """목록에 있는 ID. 색인이 없거나 깨졌으면 폴더를 훑어 만든다 — 사용자 레시피가 목록에서 사라지거나, 다음 등록이
        색인을 하나만 남기고 덮어쓰지 않게(처음 쓰는 라이브러리는 폴더가 없어 빈 목록이다)."""
        ids = self._read_index()
        return self._scan_ids() if ids is None else ids

    def _read_index(self) -> set[str] | None:
        """색인의 ID(형식이 맞는 것만). 파일이 없거나 깨졌으면 None."""
        if not self._files.exists(self._space.index_file):
            return None
        try:
            data = json.loads(self._files.read_bytes(self._space.index_file))
        except (MatfitError, OSError, ValueError):
            data = None
        rows = data.get(self._space.list_key) if isinstance(data, Mapping) else None
        return {r for r in rows if self._space.is_id(r)} if isinstance(rows, list) else None

    def _scan_ids(self) -> set[str]:
        base = self.root / self._space.folder if self.root is not None else None
        if base is None or not base.is_dir():
            return set()
        return {d.name for d in base.iterdir() if self._space.is_id(d.name) and (d / self._space.meta_file).is_file()}


def _ga(n: int) -> str:
    """숫자 뒤 조사(이/가): 일·삼·육·칠·팔·영(십·백…)은 받침이 있다."""
    return "가" if n % 10 in (2, 4, 5, 9) else "이"


__all__ = ["RECIPE_SPACE", "LibrarySpace", "RECIPES_DIR", "INDEX_FILE", "META_FILE", "LOCK_REL", "LOCK_TIMEOUT_S",
           "BUILTIN_REV", "Base", "LibraryVersion", "LibraryEntry", "RecipeLibraryStore", "check_recipe_id", "meta_rel",
           "safe_error_text", "version_rel"]
