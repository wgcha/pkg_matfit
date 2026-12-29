"""시험기·지그 전역 라이브러리와 프로젝트 쪽 참조(2단계 재구성 PR 1).

전역 라이브러리(프로그램 단위, 프로젝트 밖) 배치 — 루트는 `AP_PKG_MATFIT_LIBRARY` 또는 사용자 설정 폴더/library:
- `builtin/rigs/<id>/…` — 프로그램 내장 시험기(대역 CHIT 표준). 프로그램이 갱신, 사용자 삭제 불가.
- `rigs/<id>/…`, `jigs/<id>/…` — 사용자가 등록한 시험기·지그(.k). 같은 ID 덮어쓰기 금지, 삭제는 목록에서만 뺀다.
각 폴더 구조는 `RigService`와 같다(rig.k 원본 바이트 불변 + rig.json).

프로젝트는 라이브러리를 참조만 한다:
- 라이브러리 항목의 역할·인터페이스를 바꾸면 `inputs/rig_refs/<id>.json`(설정 덮어쓰기)에만 저장한다.
- 예전 프로젝트의 `inputs/fixtures/<id>`(프로젝트 복사본)는 그대로 우선 사용한다(레시피 해시 불변).
  `migrate_to_library()`는 그 복사본을 라이브러리에 복사만 한다(원본 유지, 같은 원본이 라이브러리에 있으면 복사 안 함).
- 원하는 설정(역할·인터페이스)에 맞추기(단계 25 §6): `match_config`로 판정하고 `apply_config`(지금 시험기 설정을 바꿈)나
  `add_variant`(같은 원본을 새 ID의 프로젝트 복사본으로 추가)로 맞춘다. `trial()`은 쓰지 않고 해 보는 사본이다(여러 개를
  차례로 맞출 계획). 시험 레시피는 모른다.
"""
from __future__ import annotations

import os
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.recipe_library import ValueChange, diff_values, flatten
from ap_pkg_matfit.domain.rig import PartRole, RigConfig, RigInterface, RigScene, rig_config_issues

from ._codec import decode
from .ports import ProjectFiles, RigKeywordIO
from .rig_service import FIXTURES_DIR, RigRecord, RigService, apply_interface, apply_roles, rig_source_path

LIBRARY_ENV = "AP_PKG_MATFIT_LIBRARY"
REFS_DIR = "inputs/rig_refs"
RIG_ID_MAX = 64                       # 시험기 ID 길이 한도(rig_service 형식과 같다)

Origin = Literal["project", "builtin", "library"]
Kind = Literal["rig", "jig"]
RigAction = Literal["same", "apply", "conflict", "missing", "unfit"]


def default_library_root(settings_path: Path) -> Path:
    """`AP_PKG_MATFIT_LIBRARY` → 사용자 설정 파일 폴더/library."""
    env = os.environ.get(LIBRARY_ENV)
    return Path(env) if env else Path(settings_path).parent / "library"


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    kind: Kind
    origin: Origin                    # builtin | library
    record: RigRecord


class FixtureLibrary:
    """전역 라이브러리: 내장 시험기 + 사용자 등록 시험기·지그."""

    def __init__(self, files: ProjectFiles, io: RigKeywordIO) -> None:
        self.files = files
        self.builtin = RigService(files, io, "builtin/rigs")
        self.rigs = RigService(files, io, "rigs")
        self.jigs = RigService(files, io, "jigs")

    # ---------------------------------------------------------------- 내장

    def ensure_builtin(self, rig_id: str, source: Path) -> RigRecord:
        """내장 시험기를 리소스와 맞춘다(원본 해시가 다르면 프로그램이 갱신)."""
        data = Path(source).read_bytes()
        if self.builtin.exists(rig_id):
            rec = self.builtin.get(rig_id)
            if rec.model.sha256 == sha256_bytes(data):
                return rec
            return self.builtin.import_rig(Path(source), rig_id, overwrite=True)
        return self.builtin.import_rig(Path(source), rig_id)

    # ---------------------------------------------------------------- 조회

    def _store(self, kind: Kind) -> RigService:
        return self.rigs if kind == "rig" else self.jigs

    def entries(self, kind: Kind) -> tuple[LibraryEntry, ...]:
        out: list[LibraryEntry] = []
        if kind == "rig":
            out += [LibraryEntry("rig", "builtin", r) for r in self.builtin.list()]
        out += [LibraryEntry(kind, "library", r) for r in self._store(kind).list()]
        return tuple(out)

    def find_rig(self, rig_id: str) -> tuple[Origin, RigService] | None:
        if self.builtin.exists(rig_id):
            return "builtin", self.builtin
        if self.rigs.exists(rig_id):
            return "library", self.rigs
        return None

    def rig_with_source(self, sha256: str, prefer_id: str = "") -> str | None:
        """원본 sha256이 같은 시험기 ID(내장·라이브러리 목록, `prefer_id`와 같은 ID 먼저 → 목록 순서). 없으면 None."""
        ids = [e.record.model.rig_id for e in self.entries("rig") if e.record.model.sha256 == sha256]
        return prefer_id if prefer_id in ids else next(iter(ids), None)

    def taken(self, kind: Kind, item_id: str) -> bool:
        """등록에 쓸 수 없는 ID(목록에서 뺀 항목의 폴더도 포함: 덮어쓰기 금지)."""
        store = self._store(kind)
        used = store.exists(item_id) or self.files.exists(f"{store._base}/{item_id}/rig.k")
        return bool(used or (kind == "rig" and self.builtin.exists(item_id)))

    # ---------------------------------------------------------------- 등록·삭제

    def register(self, kind: Kind, source: Path, item_id: str, includes: Sequence[Path] = ()) -> RigRecord:
        if self.taken(kind, item_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이미 쓰인 ID: {item_id}(덮어쓰기 금지 — 다른 ID로 등록)",
                              detail=(("path", "rig_id"),))
        return self._store(kind).import_rig(Path(source), item_id, includes)

    def remove(self, kind: Kind, item_id: str) -> None:
        if kind == "rig" and self.builtin.exists(item_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"내장 시험기는 삭제할 수 없다: {item_id}")
        self._store(kind).remove(item_id)


@dataclass(frozen=True, slots=True)
class MigrationItem:
    rig_id: str
    library_id: str
    status: Literal["copied", "same", "renamed"]


@dataclass(frozen=True, slots=True)
class RigMatch:
    """원하는 시험기 설정과 이 프로젝트 시험기의 비교(`ProjectRigs.match_config`).

    - same: 설정까지 같은 시험기 `rig_id`가 있다(그대로 쓴다)
    - apply: `rig_id` 설정을 원하는 값으로 바꾸면 된다(다른 곳에서 쓰지 않는다)
    - conflict: 다른 곳에서 쓰는 시험기 `rig_id`의 설정이 다르다(새 시험기로 추가하거나 설정을 바꾼다)
    - missing: 원본이 같은 시험기도, 같은 ID의 시험기도 없다(`rig_id` = 원하는 설정의 ID, current None)
    - unfit: 같은 ID 시험기의 원본이 바뀌었고, 원하는 설정이 지금 원본에 맞지 않는다(파트·접촉이 달라졌다)

    `changes` = 지금 설정 → 원하는 설정의 바뀐 값(`roles.<PID>`·`interface.….`, 시험기 ID는 뺀다).
    `source_changed` = 원하는 설정의 원본(.k)이 이 PC에 없고 같은 ID 시험기의 원본은 바뀌었다. same·apply·conflict면 지금
    원본에 맞는 설정이라 지금 원본으로 판정했다(적용할 때 원하는 설정의 sha256을 `current`의 것으로 바꿔 넘긴다)."""
    action: RigAction
    rig_id: str
    current: RigConfig | None
    changes: tuple[ValueChange, ...]
    source_changed: bool = False


class _ConfigMatching:
    """시험기 설정 맞춤(단계 25 §6). 판정·새 ID 규칙은 실제 목록(`ProjectRigs`)과 쓰기 없는 사본(`TrialRigs`)이 이 코드를
    같이 쓴다 — 계획과 실제 결과가 갈라지지 않게. 이어 받는 쪽이 조회(`list`·`get`)와 쓰기(`_add`·`_write_config`)를
    정한다."""

    def list(self) -> tuple[RigRecord, ...]:
        raise NotImplementedError

    def get(self, rig_id: str) -> RigRecord:
        raise NotImplementedError

    def _taken(self, rig_id: str) -> bool:
        """새 시험기 ID로 쓸 수 없는가."""
        raise NotImplementedError

    def _add(self, source_id: str, config: RigConfig) -> RigRecord:
        """`source_id`와 같은 원본을 새 ID(`config.rig_id`)·설정의 프로젝트 시험기로 추가한다."""
        raise NotImplementedError

    def _write_config(self, rec: RigRecord, config: RigConfig) -> RigRecord:
        raise NotImplementedError

    def match_config(self, want: RigConfig, in_use: Collection[str]) -> RigMatch:
        """원하는 설정에 맞는 시험기 판정(쓰기 없음). 후보 = 원본 sha256이 같은 시험기(같은 ID 먼저 → 목록 순서).
        같은 원본이 없고 같은 ID 시험기의 원본이 바뀌었으면(프로그램이 내장 시험기를 갱신한 경우 등) 원하는 설정이 지금
        원본에도 맞을 때만 지금 원본으로 판정한다(`source_changed`). `in_use` = 설정을 바꾸면 안 되는(다른 곳에서 쓰는)
        시험기 ID."""
        rows = self.list()
        changed = not any(r.model.sha256 == want.rig_sha256 for r in rows)
        if changed:
            now = next((r for r in rows if r.model.rig_id == want.rig_id), None)
            if now is None:
                return RigMatch("missing", want.rig_id, None, ())
            want = replace(want, rig_sha256=now.model.sha256)
            if rig_config_issues(now.model, want):
                return RigMatch("unfit", want.rig_id, now.config, (), True)
        cands = sorted((r for r in rows if r.model.sha256 == want.rig_sha256),
                       key=lambda r: r.model.rig_id != want.rig_id)         # 안정 정렬: 나머지는 목록 순서
        pairs = [(r, _config_changes(r.config, want)) for r in cands]
        action: RigAction = "same"
        hit = next((p for p in pairs if not p[1]), None)
        if hit is None:
            action, hit = "apply", next((p for p in pairs if p[0].model.rig_id not in in_use), None)
        if hit is None:
            action, hit = "conflict", pairs[0]
        rec, changes = hit
        return RigMatch(action, rec.model.rig_id, rec.config, changes, changed)

    def apply_config(self, want: RigConfig, rig_id: str) -> RigRecord:
        """시험기 `rig_id`의 역할·인터페이스를 원하는 값으로 바꾼다(한 번에 쓴다). 원본이 다르거나 값이 그 시험기에
        맞지 않으면 INVALID_INPUT(쓰지 않음). 되돌리려면 앞의 `get(rig_id).config`를 `restore_config`에 준다."""
        rec = self.get(rig_id)
        return self._write_config(rec, _wanted_config(rec, want))

    def restore_config(self, config: RigConfig) -> RigRecord:
        """`apply_config` 전에 읽어 둔 설정을 그대로 되쓴다(값 검사 없음: 바꾸기 전 설정은 늘 되돌릴 수 있어야 한다)."""
        rec = self.get(config.rig_id)
        if config.rig_sha256 != rec.model.sha256:
            raise _source_differs(config.rig_id)
        return self._write_config(rec, config)

    def add_variant(self, want: RigConfig, source_id: str) -> RigRecord:
        """시험기 `source_id`(프로젝트 복사본·내장·라이브러리)와 같은 원본을 새 ID `<source_id>_2`, `_3` …의 프로젝트
        복사본으로 추가하고 원하는 설정을 쓴다(두 설정을 함께 둔다). 원래 시험기는 그대로. 원본이 다르거나 값이 맞지
        않으면 INVALID_INPUT(아무것도 추가하지 않음)."""
        config = _wanted_config(self.get(source_id), want)
        return self._add(source_id, replace(config, rig_id=self._variant_id(source_id)))

    def _variant_id(self, rig_id: str) -> str:
        """비어 있는 `<rig_id>_N`(N = 2부터). 목록에서 뺀 시험기의 폴더·전역 시험기 ID도 쓴 것으로 본다."""
        n = 2
        while True:
            tail = f"_{n}"
            new = rig_id[:RIG_ID_MAX - len(tail)] + tail
            if not self._taken(new):
                return new
            n += 1


class ProjectRigs(_ConfigMatching):
    """프로젝트가 보는 시험기 목록. `RigService`와 같은 호출 모양(UI·레시피 서비스가 그대로 쓴다).

    우선순위: 프로젝트 복사본(예전 프로젝트) → 내장 → 라이브러리. 라이브러리 항목의 역할·인터페이스 변경은
    프로젝트 `inputs/rig_refs/<id>.json`에만 쓴다."""

    def __init__(self, files: ProjectFiles, io: RigKeywordIO, library: FixtureLibrary) -> None:
        self._files = files
        self.project = RigService(files, io)
        self.library = library

    # ---------------------------------------------------------------- 조회

    def origin(self, rig_id: str) -> Origin:
        if self.project.exists(rig_id):
            return "project"
        found = self.library.find_rig(rig_id)
        if found is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험기 없음: {rig_id}")
        return found[0]

    def exists(self, rig_id: str) -> bool:
        return self.project.exists(rig_id) or self.library.find_rig(rig_id) is not None

    def _lib(self, rig_id: str) -> RigService:
        found = self.library.find_rig(rig_id)
        if found is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험기 없음: {rig_id}")
        return found[1]

    def list(self) -> tuple[RigRecord, ...]:
        out = list(self.project.list())
        seen = {r.model.rig_id for r in out}
        for e in self.library.entries("rig"):
            if e.record.model.rig_id not in seen:
                seen.add(e.record.model.rig_id)
                out.append(self._overlay(e.record))
        return tuple(out)

    def get(self, rig_id: str) -> RigRecord:
        if self.project.exists(rig_id):
            return self.project.get(rig_id)
        return self._overlay(self._lib(rig_id).get(rig_id))

    def source(self, rig_id: str) -> tuple[bytes, dict[str, bytes]]:
        if self.project.exists(rig_id):
            return self.project.source(rig_id)
        return self._lib(rig_id).source(rig_id)

    # ---------------------------------------------------------------- 가져오기(= 라이브러리 등록)

    def import_rig(self, source: Path, rig_id: str, includes: Sequence[Path] = ()) -> RigRecord:
        """프로젝트에서 가져오기 = 전역 라이브러리 등록. 같은 ID·같은 원본이 이미 있으면 그것을 쓴다."""
        if self.exists(rig_id):
            rec = self.get(rig_id)
            try:
                same = sha256_bytes(Path(source).read_bytes()) == rec.model.sha256
            except OSError:
                same = False
            if same:
                return rec
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이미 있는 시험기 ID: {rig_id}", detail=(("path", "rig_id"),))
        return self.library.register("rig", Path(source), rig_id, includes)

    # ---------------------------------------------------------------- 역할·인터페이스

    def set_roles(self, rig_id: str, roles: Mapping[int, PartRole]) -> RigRecord:
        if self.project.exists(rig_id):
            return self.project.set_roles(rig_id, roles)
        rec = self.get(rig_id)
        return self._save_overlay(rec, apply_roles(rec, roles))

    def set_interface(self, rig_id: str, interface: RigInterface) -> RigRecord:
        if self.project.exists(rig_id):
            return self.project.set_interface(rig_id, interface)
        rec = self.get(rig_id)
        return self._save_overlay(rec, apply_interface(rec, interface))

    def scene(self, rig_id: str, roles: tuple[PartRole, ...] = ("fixed",)) -> RigScene:
        if self.project.exists(rig_id):
            return self.project.scene(rig_id, roles)
        return self._lib(rig_id).scene_for(self.get(rig_id), roles)

    # ---------------------------------------------------------------- 전역 시험기 찾기·해 보기(단계 25 §6)

    def global_rig_id(self, rig_id: str) -> str | None:
        """이 프로젝트 시험기 `rig_id`와 원본이 같은 전역(내장·라이브러리) 시험기 ID(같은 ID 먼저). 없으면 None."""
        return self.library.rig_with_source(self.get(rig_id).model.sha256, rig_id)

    def global_config(self, rig_id: str) -> RigConfig | None:
        """`global_rig_id` 시험기의 전역 설정(이 프로젝트의 덮어쓰기·복사본 설정이 아닌 처음 값, ID는 `rig_id`로 바꿔
        적는다). 없으면 None."""
        gid = self.global_rig_id(rig_id)
        found = self.library.find_rig(gid) if gid is not None else None
        return replace(found[1].get(gid).config, rig_id=rig_id) if gid is not None and found is not None else None

    def trial(self) -> "TrialRigs":
        """지금 시험기 목록에서 시작하는 쓰기 없는 사본(`TrialRigs`)."""
        return TrialRigs(self)

    def drop_variant(self, rig_id: str) -> None:
        """방금 `add_variant`로 추가한 프로젝트 시험기를 폴더까지 지운다(뒤따르는 저장이 실패했을 때 되돌리기 전용 —
        그 시험기를 쓰는 곳이 없어야 한다). 프로젝트 복사본이 아니면 INVALID_INPUT."""
        if not self.project.exists(rig_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"프로젝트에 추가한 시험기가 아니다: {rig_id}")
        self.project.remove(rig_id)
        self._files.remove_dir(f"{FIXTURES_DIR}/{rig_id}", FIXTURES_DIR)

    # ---------------------------------------------------------------- 이관

    def migrate_to_library(self) -> tuple[MigrationItem, ...]:
        """프로젝트 복사본을 라이브러리에 복사(원본·프로젝트 동작 불변). 원본이 같은 시험기가 라이브러리에 있으면(다른
        ID라도, `add_variant` 사본 등) 복사하지 않는다. 같은 ID·다른 원본이면 `<id>-<sha6>`."""
        out = []
        for rec in self.project.list():
            rid, sha = rec.model.rig_id, rec.model.sha256
            found = self.library.find_rig(rid)
            if found is not None and found[1].get(rid).model.sha256 == sha:
                out.append(MigrationItem(rid, rid, "same"))
                continue
            twin = self.library.rig_with_source(sha)
            if twin is not None:
                out.append(MigrationItem(rid, twin, "same"))
                continue
            if found is None and not self.library.taken("rig", rid):
                self.library.rigs.copy_from(self.project, rid, rid)
                out.append(MigrationItem(rid, rid, "copied"))
                continue
            alt = f"{rid[:56]}-{sha[:6]}"
            if self.library.rigs.exists(alt):
                out.append(MigrationItem(rid, alt, "same"))
            elif not self.library.taken("rig", alt):
                self.library.rigs.copy_from(self.project, rid, alt)
                out.append(MigrationItem(rid, alt, "renamed"))
        return tuple(out)

    # ---------------------------------------------------------------- 내부

    def _ref_path(self, rig_id: str) -> str:
        return f"{REFS_DIR}/{rig_id}.json"

    def _overlay(self, rec: RigRecord) -> RigRecord:
        rel = self._ref_path(rec.model.rig_id)
        if not self._files.exists(rel):
            return rec
        data = self._files.read_json(rel)
        if not isinstance(data, Mapping) or data.get("rig_sha256") != rec.model.sha256 or "config" not in data:
            return rec                      # 원본이 바뀐 참조는 무시(라이브러리 기본 설정)
        config: RigConfig = decode(RigConfig, data["config"])
        base = rec.config.interface                  # 밑면 구속은 시험기 원본에서 정해진 값: 그 전에 저장한 덮어쓰기에도 채운다
        return replace(rec, config=replace(config, interface=replace(config.interface, base_fix=base.base_fix,
                                                                     base_sets=base.base_sets)))

    def _write_config(self, rec: RigRecord, config: RigConfig) -> RigRecord:
        """검사를 마친 설정 쓰기: 프로젝트 복사본은 rig.json, 전역 시험기는 프로젝트 덮어쓰기. 같으면 쓰지 않는다."""
        if config == rec.config:
            return rec
        if self.project.exists(rec.model.rig_id):
            self.project._save(rec.model, config)      # noqa: SLF001 - 역할·인터페이스를 한 번에 쓴다
            return replace(rec, config=config)
        return self._save_overlay(rec, config)

    def _taken(self, rig_id: str) -> bool:
        return (self.project.exists(rig_id) or self._files.exists(rig_source_path(rig_id))
                or self.library.taken("rig", rig_id))

    def _add(self, source_id: str, config: RigConfig) -> RigRecord:
        store = self.project if self.project.exists(source_id) else self._lib(source_id)
        rec = self.project.copy_from(store, source_id, config.rig_id)       # 복사 도중 실패는 `copy_from`이 치운다
        try:
            return self._write_config(rec, config)
        except (MatfitError, OSError):          # 다른 설정의 사본을 남기지 않는다
            self.project.discard(config.rig_id)
            raise

    def _save_overlay(self, rec: RigRecord, config: RigConfig) -> RigRecord:
        self._files.write_json_atomic(self._ref_path(rec.model.rig_id),
                                      {"rig_sha256": rec.model.sha256, "config": config}, kind="rig_ref")
        return RigRecord(rec.model, config, rec.rig_ref)


class TrialRigs(_ConfigMatching):
    """쓰지 않고 해 보는 시험기 목록(`ProjectRigs.trial`): 설정 바꾸기·새 시험기 추가를 메모리에만 적는다. 여러 레시피를
    한 번에 불러오는 계획이 앞 레시피의 결과를 반영하는 데 쓴다. 조회와 설정 맞춤만 있고, 파일이 필요한 일(원본 판독·
    미리보기·확정)은 할 수 없다."""

    def __init__(self, base: "ProjectRigs | TrialRigs") -> None:
        self._base: ProjectRigs = base._base if isinstance(base, TrialRigs) else base
        self._made: dict[str, RigRecord] = dict(base._made) if isinstance(base, TrialRigs) else {}
        self._new: tuple[str, ...] = base._new if isinstance(base, TrialRigs) else ()

    def trial(self) -> "TrialRigs":
        """이 사본에서 갈라진 사본(하나를 해 보고 실패하면 버린다)."""
        return TrialRigs(self)

    def list(self) -> tuple[RigRecord, ...]:
        rows = [self._made.get(r.model.rig_id, r) for r in self._base.list()]
        n = len(self._base.project.list())                          # 새 시험기 = 프로젝트 복사본: ID 순서로 그 사이에
        own = sorted((*rows[:n], *(self._made[i] for i in self._new)), key=lambda r: r.model.rig_id)
        return (*own, *rows[n:])

    def get(self, rig_id: str) -> RigRecord:
        return self._made[rig_id] if rig_id in self._made else self._base.get(rig_id)

    def _taken(self, rig_id: str) -> bool:
        return rig_id in self._made or self._base._taken(rig_id)    # noqa: SLF001 - 같은 모듈

    def _add(self, source_id: str, config: RigConfig) -> RigRecord:
        rec = self.get(source_id)
        self._new += (config.rig_id,)
        return self._write_config(replace(rec, model=replace(rec.model, rig_id=config.rig_id)), config)

    def _write_config(self, rec: RigRecord, config: RigConfig) -> RigRecord:
        self._made[rec.model.rig_id] = replace(rec, config=config)
        return self._made[rec.model.rig_id]


# ---------------------------------------------------------------- 설정 비교·검사

def _source_differs(rig_id: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, f"시험기 {rig_id}의 원본(.k)이 설정이 가리키는 원본과 다르다",
                       detail=(("path", "rig_sha256"),))


def _config_changes(cur: RigConfig, want: RigConfig) -> tuple[ValueChange, ...]:
    """바뀐 값. 밑면 구속은 시험기 원본에서 정해지고 `apply_interface`가 바꾸지 않으므로 견주지 않는다."""
    skip = ("rig_id", "interface.base_fix", "interface.base_sets")
    return diff_values(flatten(cur, skip), flatten(want, skip))


def _wanted_config(rec: RigRecord, want: RigConfig) -> RigConfig:
    """`want`의 역할·인터페이스를 시험기 `rec`에 맞춰 검사한 설정(ID = 그 시험기, 쓰기 없음)."""
    if want.rig_sha256 != rec.model.sha256:
        raise _source_differs(rec.model.rig_id)
    issues = rig_config_issues(rec.model, want)
    if issues:
        raise MatfitError(issues[0].code, issues[0].message, detail=(("path", issues[0].path),))
    roles = apply_roles(rec, dict(want.roles))
    return apply_interface(replace(rec, config=roles), want.interface)
