"""시험기·지그 전역 라이브러리와 프로젝트 쪽 참조(2단계 재구성 PR 1).

전역 라이브러리(프로그램 단위, 프로젝트 밖) 배치 — 루트는 `AP_PKG_MATFIT_LIBRARY` 또는 사용자 설정 폴더/library:
- `builtin/rigs/<id>/…` — 프로그램 내장 시험기(대역 CHIT 표준). 프로그램이 갱신, 사용자 삭제 불가.
- `rigs/<id>/…`, `jigs/<id>/…` — 사용자가 등록한 시험기·지그(.k). 같은 ID 덮어쓰기 금지, 삭제는 목록에서만 뺀다.
각 폴더 구조는 `RigService`와 같다(rig.k 원본 바이트 불변 + rig.json).

프로젝트는 라이브러리를 참조만 한다:
- 라이브러리 항목의 역할·인터페이스를 바꾸면 `inputs/rig_refs/<id>.json`(설정 덮어쓰기)에만 저장한다.
- 예전 프로젝트의 `inputs/fixtures/<id>`(프로젝트 복사본)는 그대로 우선 사용한다(레시피 해시 불변).
  `migrate_to_library()`는 그 복사본을 라이브러리에 복사만 한다(원본 유지).
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.rig import PartRole, RigConfig, RigInterface, RigScene

from ._codec import decode
from .ports import ProjectFiles, RigKeywordIO
from .rig_service import RigRecord, RigService, apply_interface, apply_roles

LIBRARY_ENV = "AP_PKG_MATFIT_LIBRARY"
REFS_DIR = "inputs/rig_refs"

Origin = Literal["project", "builtin", "library"]
Kind = Literal["rig", "jig"]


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


class ProjectRigs:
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
            raise MatfitError(ErrorCode.NOT_FOUND, f"rig 없음: {rig_id}")
        return found[0]

    def exists(self, rig_id: str) -> bool:
        return self.project.exists(rig_id) or self.library.find_rig(rig_id) is not None

    def _lib(self, rig_id: str) -> RigService:
        found = self.library.find_rig(rig_id)
        if found is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"rig 없음: {rig_id}")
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
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이미 있는 rig ID: {rig_id}", detail=(("path", "rig_id"),))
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

    # ---------------------------------------------------------------- 이관

    def migrate_to_library(self) -> tuple[MigrationItem, ...]:
        """프로젝트 복사본을 라이브러리에 복사(원본·프로젝트 동작 불변). 같은 ID·다른 원본이면 `<id>-<sha6>`."""
        out = []
        for rec in self.project.list():
            rid, sha = rec.model.rig_id, rec.model.sha256
            found = self.library.find_rig(rid)
            if found is not None and found[1].get(rid).model.sha256 == sha:
                out.append(MigrationItem(rid, rid, "same"))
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
        return replace(rec, config=config)

    def _save_overlay(self, rec: RigRecord, config: RigConfig) -> RigRecord:
        self._files.write_json_atomic(self._ref_path(rec.model.rig_id),
                                      {"rig_sha256": rec.model.sha256, "config": config}, kind="rig_ref")
        return RigRecord(rec.model, config, rec.rig_ref)
