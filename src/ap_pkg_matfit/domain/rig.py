"""CHIT 시험기(rig) 판독 요약·역할·인터페이스 DTO와 정준 좌표 변환 (단계 8, Q0). IO 없음.

정준 프레임 (e_n, e_a, e_b): e_n = −(충격 방향), 모두 오른손계(행렬식 +1). 계약 stage8-chit.md §4.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import count as counter, islice
from typing import Literal

import numpy as np

from .errors import ErrorCode, Issue, MatfitError
from .hashing import OMIT_DEFAULT

Vec3 = tuple[float, float, float]

PartRole = Literal["fixed", "replace", "drop"]
ImpactAxis = Literal["-x", "+x", "-y", "+y", "-z", "+z"]
ElementKind = Literal["hex8", "penta6", "tet4", "tet10"]
BaseFix = Literal["all", "slide"]           # 밑면 구속: 모든 자유도 고정 / 충격 방향 병진만 자유

PART_ROLES: tuple[str, ...] = ("fixed", "replace", "drop")
IMPACT_AXES: tuple[str, ...] = ("-x", "+x", "-y", "+y", "-z", "+z")
# RigMesh.kinds(int8) 코드 = 이 튜플의 인덱스
ELEMENT_KINDS: tuple[str, ...] = ("hex8", "penta6", "tet4", "tet10")

REPLACE_PATTERNS: tuple[str, ...] = (r"^JIG_SUPPORT", r"^BENDING_JIG", r"^PCB", r"^TIP")   # IGNORECASE, 이름 strip 후
STANDIN_RIG_ID = "chit_standin"             # 프로그램 내장 대역 시험기의 ID(내장 원본 resources/rigs/<ID>/rig.k)
OWNED_KEYWORD_PREFIXES: tuple[str, ...] = ("*CONTROL_TERMINATION", "*DATABASE_", "*TITLE", "*KEYWORD", "*END")

# 시편 패키지 파트(프로그램이 새로 만든다): 치수 유도에 쓰지 않도록 replace가 아니라 drop(이슈 #15)
DROP_PATTERNS: tuple[str, ...] = (r"^PKG", r"^PACKAGE", r"^DIE", r"^EMC", r"^MOLD", r"^SUBSTRATE", r"^SOLDER",
                                  r"^UNDERFILL", r"^CHIP")

# 밑면(전역 z 최소면)을 `*BOUNDARY_SPC`로 고정하는 시험기 파트 이름(대소문자·앞뒤 공백 무시, 이름 전체가 같아야 한다)
BASE_FIX_NAMES: dict[str, BaseFix] = {"SUPPORT": "all", "STAGE": "slide"}

_REPLACE_RE = tuple(re.compile(p, re.IGNORECASE) for p in REPLACE_PATTERNS)
_DROP_RE = tuple(re.compile(p, re.IGNORECASE) for p in DROP_PATTERNS)


@dataclass(frozen=True, slots=True)
class Bbox:
    lo: tuple[float, float, float]
    hi: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class RigPart:
    pid: int
    name: str
    secid: int
    mid: int
    n_elements: int
    n_nodes: int
    element_kinds: tuple[ElementKind, ...]
    bbox: Bbox | None
    bbox_source: Literal["mesh", "header", "none"]


@dataclass(frozen=True, slots=True)
class RigMaterial:
    mid: int
    keyword: str
    title: str
    ro: float | None
    e: float | None
    pr: float | None


@dataclass(frozen=True, slots=True)
class RigSet:
    sid: int
    kind: Literal["part", "node", "segment"]
    name: str
    size: int
    members: tuple[int, ...]            # part 세트만 PID, 그 외 ()


@dataclass(frozen=True, slots=True)
class RigContact:
    cid: int
    keyword: str
    title: str
    surfa: int
    surfb: int
    surfa_type: int
    surfb_type: int


@dataclass(frozen=True, slots=True)
class RigCrossSection:
    """rig 원본의 `*DATABASE_CROSS_SECTION_PLANE(_ID)`(정보용: rig_fixed.k에서는 `*DATABASE_`가 빠진다).
    plane = (xct, yct, zct, xch, ych, zch, xhev, yhev, zhev). psid 0 = 모든 파트."""
    csid: int
    title: str
    psid: int
    plane: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class IdUse:
    kind: Literal["node", "element", "part", "mid", "secid", "set", "contact"]
    lo: int
    hi: int
    count: int
    ids: tuple[int, ...] = ()           # node·element는 범위만(ids 비움)


@dataclass(frozen=True, slots=True)
class RigModel:
    rig_id: str
    source_name: str
    sha256: str
    size_bytes: int
    has_mesh: bool
    standin: bool
    parts: tuple[RigPart, ...]
    materials: tuple[RigMaterial, ...]
    sets: tuple[RigSet, ...]
    contacts: tuple[RigContact, ...]
    controls: tuple[str, ...]
    end_time_s: float | None
    id_use: tuple[IdUse, ...]
    includes: tuple[tuple[str, str], ...]
    issues: tuple[Issue, ...]
    cross_sections: tuple[RigCrossSection, ...] = field(default=(), metadata={OMIT_DEFAULT: True})


def _ro(a: object, dtype: type, shape: tuple[int, ...] | None = None) -> np.ndarray:
    arr = np.array(a, dtype=dtype, copy=True)
    if shape is not None:
        arr = arr.reshape(shape)
    arr.flags.writeable = False
    return arr


@dataclass(frozen=True, eq=False, slots=True)
class RigMesh:
    """rig 메쉬(읽기 전용 배열). conn(M,10)은 절점 ID, 빈칸 −1. kinds(M,)는 ELEMENT_KINDS 인덱스."""
    node_ids: np.ndarray
    nodes: np.ndarray
    element_ids: np.ndarray
    element_part_ids: np.ndarray
    conn: np.ndarray
    kinds: np.ndarray

    def __post_init__(self) -> None:
        object.__setattr__(self, "node_ids", _ro(np.asarray(self.node_ids).reshape(-1), np.int64))
        object.__setattr__(self, "nodes", _ro(self.nodes, np.float64, (-1, 3)))
        object.__setattr__(self, "element_ids", _ro(np.asarray(self.element_ids).reshape(-1), np.int64))
        object.__setattr__(self, "element_part_ids",
                           _ro(np.asarray(self.element_part_ids).reshape(-1), np.int64))
        object.__setattr__(self, "conn", _ro(self.conn, np.int64, (-1, 10)))
        object.__setattr__(self, "kinds", _ro(np.asarray(self.kinds).reshape(-1), np.int8))


@dataclass(frozen=True, eq=False, slots=True)
class RigScene:
    """미리보기 면. quads(F,4)는 nodes 행 인덱스(0부터), 삼각형은 n4 = n3."""
    nodes: np.ndarray
    quads: np.ndarray
    face_part_ids: np.ndarray
    boxes: tuple[tuple[int, str, Bbox], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "nodes", _ro(self.nodes, np.float64, (-1, 3)))
        object.__setattr__(self, "quads", _ro(self.quads, np.int64, (-1, 4)))
        object.__setattr__(self, "face_part_ids",
                           _ro(np.asarray(self.face_part_ids).reshape(-1), np.int64))


@dataclass(frozen=True, slots=True)
class ForceChannelSpec:
    """하중 채널. rig = rig 접촉 cid의 rcforc, tip = 생성 팁 접촉 rcforc,
    section = 센서 파트 1개(entity_id = PID)만 담은 단면의 secforc(model.k가 단면·파트 세트를 만든다).
    section_plane = (xct, yct, zct, xch, ych, zch, xhev, yhev, zhev)(rig 원본 단면에서 가져옴),
    비면 센서 bbox 중심을 지나고 법선이 충격 축인 평면."""
    contact: Literal["rig", "tip", "section"] = "rig"
    entity_id: int = 0                  # rig이면 rig 접촉 cid, section이면 센서 PID
    component: Literal["x", "y", "z"] = "x"
    sign: float = 1.0
    section_plane: tuple[float, ...] = field(default=(), metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class RigInterface:
    impact_axis: ImpactAxis = "-x"
    mount_pid: int = 0
    mount_center: tuple[float, float, float] = (0.0, 0.0, 0.0)   # 전역, n 성분 무시
    force: ForceChannelSpec = ForceChannelSpec()
    # 밑면을 고정하는 파트 (PID, 방식), PID 정렬. 시험기 원본에서 정해지는 값이라(`rig_service`가 채운다) 직접 고치지 않는다.
    # 빈 값 = 넣는 구속 없음, 저장·해시에서 빠진다(구속을 넣기 전에 확정한 레시피의 해시 유지)
    base_fix: tuple[tuple[int, BaseFix], ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    base_sets: tuple[int, ...] = field(default=(), metadata={OMIT_DEFAULT: True})    # 그 밑면 절점 세트의 번호(`base_fix` 순서)


@dataclass(frozen=True, slots=True)
class RigConfig:
    rig_id: str
    rig_sha256: str
    roles: tuple[tuple[int, PartRole], ...]       # PID 정렬, rig의 모든 PID 정확히 1번
    interface: RigInterface


# ---------------------------------------------------------------- 역할

def suggest_roles(parts: Sequence[RigPart]) -> tuple[tuple[int, PartRole], ...]:
    """이름(strip)이 REPLACE_PATTERNS와 맞으면 replace, DROP_PATTERNS(패키지)와 맞으면 drop, 나머지 fixed. PID 정렬."""
    out: list[tuple[int, PartRole]] = []
    for p in sorted(parts, key=lambda q: q.pid):
        name = p.name.strip()
        role: PartRole = ("replace" if any(r.match(name) for r in _REPLACE_RE)
                          else "drop" if any(r.match(name) for r in _DROP_RE) else "fixed")
        out.append((int(p.pid), role))
    return tuple(out)


def default_base_fix(model: RigModel) -> tuple[tuple[int, BaseFix], ...]:
    """이름이 `BASE_FIX_NAMES`인 파트의 밑면 구속. 역할은 보지 않는다(빼거나 새로 만드는 파트는 rig_fixed.k를 쓸 때 건너뛴다).
    강체 재료 파트는 절점 구속이 듣지 않으므로(강체 구속은 재료 카드가 정한다) 뺀다."""
    rigid = {m.mid for m in model.materials if m.keyword.strip().upper().startswith(("*MAT_RIGID", "*MAT_020"))}
    return tuple((p.pid, BASE_FIX_NAMES[p.name.strip().upper()]) for p in sorted(model.parts, key=lambda q: q.pid)
                 if p.name.strip().upper() in BASE_FIX_NAMES and p.mid not in rigid)


def free_set_ids(used: Iterable[int], count: int) -> tuple[int, ...]:
    """시험기에 더하는 세트의 번호: 시험기 세트의 최대 번호 다음부터. 8자리를 넘으면 1부터 빈 번호."""
    taken = set(used)
    top = max(taken, default=0)
    return tuple(islice((i for i in counter(top + 1 if top + count <= 99_999_999 else 1) if i not in taken), count))


def used_ids(model: RigModel, config: RigConfig) -> tuple[IdUse, ...]:
    """새로 만드는 파트가 피해야 할 번호: 시험기 원본의 번호 + 밑면 구속이 더하는 세트 번호."""
    added = config.interface.base_sets
    if not added:
        return tuple(model.id_use)
    ids = sorted({*added, *(i for u in model.id_use if u.kind == "set" for i in u.ids)})
    return (*(u for u in model.id_use if u.kind != "set"), IdUse("set", ids[0], ids[-1], len(ids), tuple(ids)))


def base_fix_dof(fix: BaseFix, axis: ImpactAxis) -> tuple[int, int, int, int, int, int]:
    """`*BOUNDARY_SPC`의 (dofx, dofy, dofz, dofrx, dofry, dofrz), 1 = 고정. slide는 충격 축 병진만 0."""
    free = "xyz".index(axis[1]) if fix == "slide" else -1
    x, y, z = (int(i != free) for i in range(3))
    return x, y, z, 1, 1, 1


def rig_config_issues(model: RigModel, config: RigConfig) -> tuple[Issue, ...]:
    """시험기 설정이 이 시험기 원본에 맞는지 검사(역할 = 모든 PID 한 번씩, 장착 파트·단면 센서 = fixed, 접촉 = 있는 cid).
    path는 `RigConfig` 기준. 시험 레시피 검사와 시험기 설정 맞춤(다른 원본에서 온 설정)이 같이 쓴다."""
    issues: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    if config.rig_sha256 != model.sha256:
        bad("rig_sha256", "초안의 시험기가 가져온 시험기 원본과 다르다")
    pids = sorted(p.pid for p in model.parts)
    role_pids = [pid for pid, _ in config.roles]
    if sorted(role_pids) != pids or len(set(role_pids)) != len(role_pids):
        bad("roles", "역할은 시험기의 모든 PID를 정확히 한 번씩 가져야 한다")
    roles = dict(config.roles)
    for pid, role in config.roles:
        if role not in PART_ROLES:
            bad(f"roles.{pid}", f"알 수 없는 역할: {role!r}")
    mount = config.interface.mount_pid
    if roles.get(mount) != "fixed":
        bad("interface.mount_pid", f"장착 파트 {mount}는 시험기의 고정(fixed) 파트여야 한다")
    f = config.interface.force
    if f.contact == "rig" and f.entity_id not in {c.cid for c in model.contacts}:
        bad("interface.force.entity_id", f"시험기에 없는 접촉 ID(cid): {f.entity_id}")
    if f.contact == "section" and roles.get(f.entity_id) != "fixed":
        bad("interface.force.entity_id", f"단면 센서 파트 {f.entity_id}는 시험기의 고정(fixed) 파트여야 한다")
    return tuple(issues)


# ---------------------------------------------------------------- 정준 좌표

_FRAMES: dict[str, tuple[Vec3, Vec3, Vec3]] = {
    "-x": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "+x": ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, -1.0)),
    "-y": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
    "+y": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0)),
    "-z": ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "+z": ((0.0, 0.0, -1.0), (1.0, 0.0, 0.0), (0.0, -1.0, 0.0)),
}


def frame(axis: ImpactAxis) -> tuple[Vec3, Vec3, Vec3]:
    """(e_n, e_a, e_b). 알 수 없는 축 → INVALID_INPUT."""
    try:
        return _FRAMES[axis]
    except (KeyError, TypeError):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 충격 축: {axis!r}") from None


def _rot(axis: ImpactAxis) -> np.ndarray:
    return np.array(frame(axis), dtype=np.float64)       # 행 = e_n, e_a, e_b


def to_global(axis: ImpactAxis, origin: Vec3, nab: np.ndarray) -> np.ndarray:
    """정준 (n, a, b) → 전역 xyz. 입력 (..., 3)."""
    arr = np.asarray(nab, dtype=np.float64)
    return np.asarray(origin, dtype=np.float64) + arr @ _rot(axis)


def to_canonical(axis: ImpactAxis, origin: Vec3, xyz: np.ndarray) -> np.ndarray:
    """전역 xyz → 정준 (n, a, b). 입력 (..., 3)."""
    arr = np.asarray(xyz, dtype=np.float64)
    return (arr - np.asarray(origin, dtype=np.float64)) @ _rot(axis).T


def mount_face(part: RigPart, axis: ImpactAxis) -> float:
    """파트 bbox의 n(전역 원점 기준) 최댓값 = 장착 기준면 n0. bbox 없음 → INVALID_INPUT."""
    if part.bbox is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"파트 {part.pid} bbox 없음: 장착면을 정할 수 없다")
    e_n = np.array(frame(axis)[0], dtype=np.float64)
    lo = np.asarray(part.bbox.lo, dtype=np.float64)
    hi = np.asarray(part.bbox.hi, dtype=np.float64)
    return float(max(float(lo @ e_n), float(hi @ e_n)))
