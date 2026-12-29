"""시험기(rig) 가져오기·역할·인터페이스·미리보기 (단계 8 Q1, 계약 stage8-chit.md §Q1).

저장 배치(프로젝트 루트 기준):
- `inputs/fixtures/<rig_id>/rig.k`, `inputs/fixtures/<rig_id>/includes/<이름>` — 원본 바이트(불변)
- `inputs/fixtures/<rig_id>/rig.json` — `{"model": RigModel, "config": RigConfig}`(역할·인터페이스 변경 시 원자 저장)
- `inputs/fixtures/index.json` — `{"rigs": [rig_id…]}`(정렬). `ProjectFiles`에 목록 조회가 없어 `list()`용으로 둔다.
"""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.rig import (
    IMPACT_AXES, PART_ROLES, ForceChannelSpec, PartRole, RigConfig, RigInterface, RigMesh, RigModel, RigPart,
    RigScene, default_base_fix, free_set_ids, mount_face, suggest_roles,
)
from ap_pkg_matfit.domain.rig_surface import boundary_scene

from ._codec import decode
from .ports import ProjectFiles, RigKeywordIO

_log = logging.getLogger(__name__)

FIXTURES_DIR = "inputs/fixtures"
INDEX_FILE = f"{FIXTURES_DIR}/index.json"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_INCLUDE_NAME_RE = re.compile(r"^[^/\\:*?\"<>|]+$")
_SPC_RE = re.compile(rb"^\*BOUNDARY_SPC", re.IGNORECASE | re.MULTILINE)


def rig_source_path(rig_id: str) -> str:
    return f"{FIXTURES_DIR}/{rig_id}/rig.k"


def rig_json_path(rig_id: str) -> str:
    return f"{FIXTURES_DIR}/{rig_id}/rig.json"


def rig_include_path(rig_id: str, name: str) -> str:
    return f"{FIXTURES_DIR}/{rig_id}/includes/{name}"


def _invalid(msg: str, path: str = "") -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, detail=(("path", path),) if path else ())


def _check_id(rig_id: str) -> None:
    if not isinstance(rig_id, str) or not _ID_RE.fullmatch(rig_id):
        raise _invalid(f"시험기 ID 형식 오류: {rig_id!r}", "rig_id")


@dataclass(frozen=True, slots=True)
class RigRecord:
    model: RigModel
    config: RigConfig
    rig_ref: ArtifactRef


def _center(part: RigPart) -> tuple[float, float, float] | None:
    if part.bbox is None:
        return None
    lo, hi = part.bbox.lo, part.bbox.hi
    return (0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]), 0.5 * (lo[2] + hi[2]))


def pick_mount(model: RigModel, roles: Mapping[int, PartRole], axis: str = "-x",
               exclude_names: tuple[str, ...] = ()) -> RigPart | None:
    """fixed 파트 중 장착 파트 후보: POP_BODY → (이름 접두 exclude_names 제외) 충격 쪽 맨 앞 → 아무 fixed."""
    parts = sorted(model.parts, key=lambda p: p.pid)
    fixed = [p for p in parts if roles.get(p.pid) == "fixed"]
    mount = next((p for p in fixed if p.name.strip().upper() == "POP_BODY"), None)
    if mount is None:
        cands = [p for p in fixed if p.bbox is not None]
        pref = [p for p in cands if not p.name.strip().upper().startswith(exclude_names)] if exclude_names else []
        cands = pref or cands
        if cands:
            mount = max(cands, key=lambda p: (mount_face(p, axis), -p.pid))   # type: ignore[arg-type]
    return mount


_NOT_SENSOR = ("STEEL", "SCREW", "BOLT")


def sensor_part(model: RigModel, roles: Mapping[int, PartRole]) -> RigPart | None:
    """하중 센서 파트: fixed 중 이름이 SENSOR인 것, 없으면 SENSOR를 포함하고 STEEL·SCREW·BOLT가 없는 첫 PID."""
    fixed = [p for p in sorted(model.parts, key=lambda q: q.pid) if roles.get(p.pid) == "fixed"]
    exact = [p for p in fixed if p.name.strip().upper() == "SENSOR"]
    if exact:
        return exact[0]
    return next((p for p in fixed if "SENSOR" in p.name.upper()
                 and not any(w in p.name.upper() for w in _NOT_SENSOR)), None)


def section_force(model: RigModel, pid: int, component: str, sign: float = 1.0) -> ForceChannelSpec:
    """센서 파트 pid 단면력 채널. 평면은 그 파트를 담는 rig 원본 단면(csid 최소)에서, 없으면 비워 둔다
    (덱이 센서 bbox 중심·충격 축 법선으로 정한다). 단면 파트 세트는 덱이 센서 파트 하나로 새로 만든다."""
    psets = {s.sid: s.members for s in model.sets if s.kind == "part"}
    plane: tuple[float, ...] = ()
    for cs in sorted(model.cross_sections, key=lambda c: c.csid):
        if (cs.psid == 0 or pid in psets.get(cs.psid, ())) and len(cs.plane) == 9:
            plane = tuple(float(v) for v in cs.plane)
            break
    return ForceChannelSpec("section", int(pid), component, float(sign), plane)  # type: ignore[arg-type]


def default_interface(model: RigModel, roles: Sequence[tuple[int, PartRole]]) -> RigInterface:
    """기본 인터페이스(계약 §Q1 import_rig 주석)."""
    axis = "-x"
    role = dict(roles)
    parts = sorted(model.parts, key=lambda p: p.pid)
    mount = pick_mount(model, role, axis)
    pcb = next((p for p in parts if role.get(p.pid) == "replace" and p.name.strip().upper().startswith("PCB")
                and p.bbox is not None), None)
    center = (_center(pcb) if pcb is not None else None) or (_center(mount) if mount is not None else None)
    comp = axis[1]
    sensor = sensor_part(model, role)
    sensors = sorted(c.cid for c in model.contacts if "SENSOR" in c.title.upper() and "TIED" in c.keyword.upper())
    if sensor is not None:          # 센서 파트만 자른 단면력(secforc): 앞뒤 구조물 TIED 접촉력이 섞이지 않는다
        force = section_force(model, sensor.pid, comp)  # type: ignore[arg-type]
    elif sensors:
        force = ForceChannelSpec("rig", sensors[0], comp, 1.0)  # type: ignore[arg-type]
    else:
        force = ForceChannelSpec("tip", 0, comp, 1.0)  # type: ignore[arg-type]
    return RigInterface(axis, mount.pid if mount is not None else 0, center or (0.0, 0.0, 0.0), force)


def with_base_fix(config: RigConfig, model: RigModel, sources: Iterable[bytes]) -> RigConfig:
    """밑면 구속(`RigInterface.base_fix`)과 그 절점 세트 번호를 채운 설정. 원본(`sources` = rig.k와 include)에 `*BOUNDARY_SPC`가 있으면 원본의 구속을
    쓰므로 더하지 않는다."""
    fix = default_base_fix(model)
    if not fix or any(_SPC_RE.search(b) for b in sources):
        return config
    sets = free_set_ids((i for u in model.id_use if u.kind == "set" for i in u.ids), len(fix))
    return replace(config, interface=replace(config.interface, base_fix=fix, base_sets=sets))


class RigService:
    """`base_dir` 아래에 rig를 둔다. 프로젝트는 기본값 `inputs/fixtures`, 전역 라이브러리는 `rigs`·`jigs`."""

    def __init__(self, files: ProjectFiles, io: RigKeywordIO, base_dir: str = FIXTURES_DIR) -> None:
        self._files = files
        self._io = io
        self._base = base_dir.rstrip("/")
        self._mesh_cache: dict[str, RigMesh | None] = {}
        self._scene_cache: dict[tuple[str, tuple[int, ...]], RigScene] = {}
        self._spc_cache: dict[str, bool] = {}           # 원본 sha256 → 원본에 *BOUNDARY_SPC가 있는가

    # -------------------------------------------------------------- 경로

    def _src(self, rig_id: str) -> str:
        return f"{self._base}/{rig_id}/rig.k"

    def _json(self, rig_id: str) -> str:
        return f"{self._base}/{rig_id}/rig.json"

    def _inc(self, rig_id: str, name: str) -> str:
        return f"{self._base}/{rig_id}/includes/{name}"

    @property
    def _index_file(self) -> str:
        return f"{self._base}/index.json"

    def exists(self, rig_id: str) -> bool:
        return bool(isinstance(rig_id, str) and _ID_RE.fullmatch(rig_id) and self._files.exists(self._json(rig_id)))

    # -------------------------------------------------------------- 가져오기·조회

    def import_rig(self, source: Path, rig_id: str, includes: Sequence[Path] = (), *,
                   overwrite: bool = False) -> RigRecord:
        """`overwrite`는 프로그램 내장 항목 갱신 전용(사용자 등록은 같은 ID 덮어쓰기 금지)."""
        _check_id(rig_id)
        if not overwrite and (self._files.exists(self._json(rig_id)) or self._files.exists(self._src(rig_id))):
            raise _invalid(f"이미 있는 시험기 ID: {rig_id}", "rig_id")
        data = _read_file(Path(source))
        inc: dict[str, bytes] = {}
        for p in includes:
            name = Path(p).name
            if not _INCLUDE_NAME_RE.match(name) or name in (".", ".."):
                raise _invalid(f"include 파일 이름 오류: {name!r}", "includes")
            if name in inc:
                raise _invalid(f"include 파일 이름 중복: {name}", "includes")
            inc[name] = _read_file(Path(p))
        result = self._io.read(data, Path(source).name, inc)
        model = replace(result.model, rig_id=rig_id)
        roles = suggest_roles(model.parts)
        config = with_base_fix(RigConfig(rig_id, model.sha256, roles, default_interface(model, roles)), model,
                               (data, *inc.values()))
        ref = self._files.write_bytes_atomic(self._src(rig_id), data, kind="rig_source")
        for name, blob in sorted(inc.items()):
            self._files.write_bytes_atomic(self._inc(rig_id, name), blob, kind="rig_include")
        self._save(model, config)
        self._add_index(rig_id)
        self._mesh_cache[model.sha256] = result.mesh
        return RigRecord(model, config, ref)

    def list(self) -> tuple[RigRecord, ...]:
        out = []
        for rig_id in self._index():
            if self._files.exists(self._json(rig_id)):
                out.append(self.get(rig_id))
        return tuple(out)

    def get(self, rig_id: str) -> RigRecord:
        _check_id(rig_id)
        rel = self._json(rig_id)
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험기 없음: {rig_id}")
        data = self._files.read_json(rel)
        if not isinstance(data, Mapping) or "model" not in data or "config" not in data:
            raise _invalid(f"시험기 파일(rig.json) 형식 오류: {rig_id}", rel)
        model: RigModel = decode(RigModel, data["model"])
        config: RigConfig = decode(RigConfig, data["config"])
        sha = model.sha256
        ref = ArtifactRef(f"rig_source-{sha[:12]}", self._src(rig_id), "rig_source", 1, sha)
        return RigRecord(model, self._filled(config, model), ref)

    def _filled(self, config: RigConfig, model: RigModel) -> RigConfig:
        """밑면 구속이나 그 세트 번호가 생기기 전에 저장한 설정(예전 프로젝트의 시험기 사본·라이브러리)도 지금 규칙으로 채운다
        (쓰기 없음)."""
        if config.interface.base_sets or not default_base_fix(model):
            return config
        if model.sha256 not in self._spc_cache:
            try:
                data, inc = self._read_source(model)
            except MatfitError:                     # 원본을 읽을 수 없다: 확정이 `source`의 오류로 막힌다
                return with_base_fix(config, model, ())
            self._spc_cache[model.sha256] = any(_SPC_RE.search(b) for b in (data, *inc.values()))
        return config if self._spc_cache[model.sha256] else with_base_fix(config, model, ())

    def source(self, rig_id: str) -> tuple[bytes, dict[str, bytes]]:
        """원본 rig.k 바이트(sha 검증)와 include {이름: 바이트}. `RigKeywordIO.write_fixed` 입력용."""
        return self._read_source(self.get(rig_id).model)

    def _read_source(self, model: RigModel) -> tuple[bytes, dict[str, bytes]]:
        rig_id = model.rig_id
        try:
            data = self._files.read_bytes(self._src(rig_id), expect_sha256=model.sha256)
            inc = {name: self._files.read_bytes(self._inc(rig_id, name), expect_sha256=sha)
                   for name, sha in model.includes}
        except MatfitError as e:
            if e.code != ErrorCode.HASH_MISMATCH:
                raise
            raise MatfitError(e.code, f"시험기 {rig_id}의 모델 파일이 등록한 뒤 바깥에서 바뀌었습니다({self._base}/{rig_id}). 고친 모델을 "
                                      "쓰려면 그 파일을 새 시험기 ID로 등록하고, 아니면 원래 파일로 되돌리세요",
                              detail=e.detail) from e
        return data, inc

    # -------------------------------------------------------------- 역할·인터페이스

    def set_roles(self, rig_id: str, roles: Mapping[int, PartRole]) -> RigRecord:
        rec = self.get(rig_id)
        config = apply_roles(rec, roles)
        self._save(rec.model, config)
        return RigRecord(rec.model, config, rec.rig_ref)

    def set_interface(self, rig_id: str, interface: RigInterface) -> RigRecord:
        rec = self.get(rig_id)
        config = apply_interface(rec, interface)
        self._save(rec.model, config)
        return RigRecord(rec.model, config, rec.rig_ref)

    # -------------------------------------------------------------- 미리보기

    def scene(self, rig_id: str, roles: tuple[PartRole, ...] = ("fixed",)) -> RigScene:
        return self.scene_for(self.get(rig_id), roles)

    def scene_for(self, rec: RigRecord, roles: tuple[PartRole, ...] = ("fixed",)) -> RigScene:
        """`rec.config.roles` 기준 경계면(프로젝트 덮어쓰기 역할도 그대로 쓴다)."""
        bad = [r for r in roles if r not in PART_ROLES]
        if bad:
            raise _invalid(f"알 수 없는 역할: {bad}", "roles")
        pids = tuple(sorted(pid for pid, r in rec.config.roles if r in roles))
        key = (rec.model.sha256, pids)
        if key not in self._scene_cache:     # 경계면 계산은 큰 시험기에서 수 초: 같은 파트 집합이면 재사용
            if len(self._scene_cache) >= 8:
                self._scene_cache.pop(next(iter(self._scene_cache)))
            self._scene_cache[key] = boundary_scene(self._mesh(rec), pids, parts=rec.model.parts)
        return self._scene_cache[key]

    # -------------------------------------------------------------- 복사·삭제(전역 라이브러리용)

    def copy_from(self, other: "RigService", src_id: str, rig_id: str) -> RigRecord:
        """다른 저장소의 rig를 원본 바이트·모델·설정 그대로 복사(rig_id만 바꾼다). 있는 ID면 오류. 쓰다가 실패하면 쓴 것을
        치우고 그 오류를 그대로 낸다."""
        _check_id(rig_id)
        if self._files.exists(self._json(rig_id)) or self._files.exists(self._src(rig_id)):
            raise _invalid(f"이미 있는 시험기 ID: {rig_id}", "rig_id")
        rec = other.get(src_id)
        data, inc = other.source(src_id)
        model = replace(rec.model, rig_id=rig_id)
        config = replace(rec.config, rig_id=rig_id)
        try:
            ref = self._files.write_bytes_atomic(self._src(rig_id), data, kind="rig_source")
            for name, blob in sorted(inc.items()):
                self._files.write_bytes_atomic(self._inc(rig_id, name), blob, kind="rig_include")
            self._save(model, config)
            self._add_index(rig_id)
        except (MatfitError, OSError):
            self.discard(rig_id)
            raise
        return RigRecord(model, config, ref)

    def discard(self, rig_id: str) -> None:
        """추가하다 실패한 rig 치우기(되돌리기 전용): 어디까지 썼든 목록에서 빼고 폴더를 지운다. 치우지 못하면 기록만
        남긴다 — 부르는 쪽이 처음 실패한 사유를 알려야 한다."""
        steps = (lambda: self.remove(rig_id) if rig_id in self._index() else None,
                 lambda: self._files.remove_dir(f"{self._base}/{rig_id}", self._base))
        for step in steps:
            try:
                step()
            except (MatfitError, OSError) as e:
                _log.warning("추가하다 만 시험기 %s를 치우지 못했다: %s", rig_id, e)

    def remove(self, rig_id: str) -> None:
        """목록에서만 뺀다(파일은 남긴다: 같은 ID로 다시 등록하면 오류 → 덮어쓰기 없음)."""
        _check_id(rig_id)
        ids = set(self._index())
        if rig_id not in ids:
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험기 없음: {rig_id}")
        ids.discard(rig_id)
        self._files.write_json_atomic(self._index_file, {"rigs": sorted(ids)}, kind="rig_index")

    # -------------------------------------------------------------- 내부

    def _mesh(self, rec: RigRecord) -> RigMesh | None:
        sha = rec.model.sha256
        if sha not in self._mesh_cache:
            if not any(p.bbox_source == "mesh" for p in rec.model.parts):
                self._mesh_cache[sha] = None
            else:
                data, inc = self.source(rec.model.rig_id)
                self._mesh_cache[sha] = self._io.read(data, rec.model.source_name, inc).mesh
        return self._mesh_cache[sha]

    def _save(self, model: RigModel, config: RigConfig) -> ArtifactRef:
        return self._files.write_json_atomic(self._json(model.rig_id), {"model": model, "config": config},
                                             kind="rig")

    def _add_index(self, rig_id: str) -> None:
        ids = set(self._index())
        ids.add(rig_id)
        self._files.write_json_atomic(self._index_file, {"rigs": sorted(ids)}, kind="rig_index")

    def _index(self) -> list[str]:
        if not self._files.exists(self._index_file):
            return []
        data = self._files.read_json(self._index_file)
        rigs = data.get("rigs", []) if isinstance(data, Mapping) else []
        return sorted(str(r) for r in rigs if isinstance(r, str) and _ID_RE.fullmatch(r))


def apply_roles(rec: RigRecord, roles: Mapping[int, PartRole]) -> RigConfig:
    """역할 변경을 검증해 새 설정을 만든다(쓰기 없음). 장착 파트가 fixed가 아니게 되면 다시 고른다."""
    cur = dict(rec.config.roles)
    for pid, role in roles.items():
        if not isinstance(pid, int) or pid not in cur:
            raise _invalid(f"시험기에 없는 PID: {pid}", f"roles.{pid}")
        if role not in PART_ROLES:
            raise _invalid(f"알 수 없는 역할: {role!r}", f"roles.{pid}")
        cur[pid] = role
    ifc = rec.config.interface
    if ifc.mount_pid and cur.get(ifc.mount_pid) != "fixed":
        # 장착 파트를 대체·제외로 바꾸면 남은 fixed 파트에서 장착 파트를 다시 고른다(PCB는 뒤로)
        new = pick_mount(rec.model, cur, ifc.impact_axis, exclude_names=("PCB",))
        ifc = replace(ifc, mount_pid=new.pid if new is not None else 0)
    f = ifc.force
    if f.contact == "section" and cur.get(f.entity_id) != "fixed":
        # 단면 센서 파트를 대체·제외로 바꾸면 남은 fixed에서 센서를 다시 고르고, 없으면 팁 접촉력으로
        sensor = sensor_part(rec.model, cur)
        ifc = replace(ifc, force=(section_force(rec.model, sensor.pid, f.component, f.sign) if sensor is not None
                                  else ForceChannelSpec("tip", 0, f.component, f.sign)))
    return replace(rec.config, roles=tuple(sorted(cur.items())), interface=ifc)


def apply_interface(rec: RigRecord, interface: RigInterface) -> RigConfig:
    """인터페이스 변경을 검증해 새 설정을 만든다(쓰기 없음)."""
    roles = dict(rec.config.roles)
    if interface.impact_axis not in IMPACT_AXES:
        raise _invalid(f"알 수 없는 충격 축: {interface.impact_axis!r}", "interface.impact_axis")
    if interface.mount_pid not in roles:
        raise _invalid(f"장착 파트가 시험기에 없다: {interface.mount_pid}", "interface.mount_pid")
    if roles[interface.mount_pid] != "fixed":
        raise _invalid(f"장착 파트 {interface.mount_pid}는 fixed여야 한다", "interface.mount_pid")
    c = interface.mount_center
    if len(c) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in c):
        raise _invalid("mount_center는 유한한 3성분", "interface.mount_center")
    f = interface.force
    if f.contact not in ("rig", "tip", "section"):
        raise _invalid(f"힘 채널 접촉 종류 오류: {f.contact!r}", "interface.force.contact")
    if f.contact == "rig" and f.entity_id not in {k.cid for k in rec.model.contacts}:
        raise _invalid(f"시험기에 없는 접촉 ID(cid): {f.entity_id}", "interface.force.entity_id")
    if f.contact == "section" and roles.get(f.entity_id) != "fixed":
        raise _invalid(f"단면 센서 파트 {f.entity_id}는 시험기의 고정(fixed) 파트여야 한다", "interface.force.entity_id")
    if f.section_plane and (len(f.section_plane) != 9 or not all(math.isfinite(float(v)) for v in f.section_plane)):
        raise _invalid("단면 평면은 유한한 9성분", "interface.force.section_plane")
    if f.component not in ("x", "y", "z"):
        raise _invalid(f"힘 성분 오류: {f.component!r}", "interface.force.component")
    if not (math.isfinite(f.sign) and f.sign != 0.0):
        raise _invalid("힘 부호는 0이 아닌 유한값", "interface.force.sign")
    interface = replace(interface, mount_center=(float(c[0]), float(c[1]), float(c[2])),
                        base_fix=rec.config.interface.base_fix,         # 시험기 원본에서 정해진 값(설정으로 바꾸지 않는다)
                        base_sets=rec.config.interface.base_sets)
    return replace(rec.config, interface=interface)


def _read_file(p: Path) -> bytes:
    try:
        return p.read_bytes()
    except FileNotFoundError:
        raise MatfitError(ErrorCode.NOT_FOUND, f"파일 없음: {p}") from None
    except OSError as e:
        raise _invalid(f"파일 읽기 실패: {p}: {e}") from e
