"""테이프 고속 시험(듀폰 지그)의 시험 조건·조립 형상·시험 레시피 DTO와 확정 해시(계약 stage28-tape-impact §2·§3). IO 없음.

받침·팁·접촉·ID 계획은 소형충격과 같은 DTO(`chit_spec`)를 쓴다. 치수는 정준 좌표 (n, a, b) 기준이고 스테이지 윗면이 n = 0이다.
위치의 기준은 조립 순서를 따른다: 받침 = 스테이지 중심, 지그 판 = 받침 중심, 구멍·시편 = 지그 판 중심, 팁 = 시편 중심.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

from .chit_spec import ChitMeshSpec, ContactOptions, ElasticSpec, IdPlan, SupportSpec, TipPart, TipSpec
from .friction import normalize_friction
from .geometry import PackageSpec
from .hashing import OMIT_DEFAULT, content_hash
from .mesh import CheckResult
from .opening import Opening, normalized
from .rig import IdUse, ImpactAxis, RigConfig, RigPart, Vec3
from .specimens import ImpactorSpec
from .tape_frame import TapeFrame

STEEL = ElasticSpec(2.1e5, 0.3, 7.85e-9)     # 받침·지그 판의 처음 재질
Box = tuple[Vec3, Vec3]                      # 정준 (lo, hi)


@dataclass(frozen=True, slots=True)
class JigPlateSpec:
    """받침 위에 놓는 듀폰 지그 판. 아랫면에 테이프를 붙이고 팁이 구멍을 지난다."""
    size_a_mm: float
    size_b_mm: float
    thickness_mm: float
    opening: Opening
    material: ElasticSpec
    offset_a_mm: float = 0.0             # 받침 중심에서
    offset_b_mm: float = 0.0


@dataclass(frozen=True, slots=True)
class DupontMeshSpec:
    metal_size_mm: float = 1.5           # 지그 판·창판의 면 방향 요소 크기
    plate_layers: int = 3                # 두께 방향 요소 수
    panel_layers: int = 3
    tape_width_elements: int = 4
    support_size_mm: float = 2.0
    # 팁: `ChitMeshSpec`와 같은 이름, 처음 값은 소형충격 새 방법(`chit_geometry.NEW_DRAFT_MESH`)과 같다
    tip_quadrant_divisions: int = 4
    tip_radial_divisions: int = 3
    tip_axial_size_mm: float = 2.0
    tip_core_fraction: float = 0.5
    tip_cap_size_mm: float = 1.0
    tip_cap_angle_deg: float = 3.0
    tip_front_size_mm: float = 0.25
    max_aspect_ratio: float = 20.0
    min_scaled_jacobian: float = 0.2

    def tip_spec(self) -> ChitMeshSpec:
        """팁 메쉬 조각(`rig_blocks._tip_block`·`tip_mesh_plan`)에 넘기는 사양."""
        return ChitMeshSpec(**{f.name: getattr(self, f.name) for f in dataclasses.fields(self)
                               if f.name.startswith("tip_")})


@dataclass(frozen=True, slots=True)
class DupontSpec:
    """시험 조건(시편을 바꿔도 그대로 쓰는 값). `contacts.board` = 받침 ↔ 지그 판(tied = 붙임, automatic = 얹기)."""
    supports: SupportSpec
    jig_plate: JigPlateSpec
    tip: TipSpec                         # 위치는 시편 중심에서
    specimen_offset_a_mm: float = 0.0    # 시편(테이프·창판)을 붙이는 위치, 지그 판 중심에서
    specimen_offset_b_mm: float = 0.0
    contacts: ContactOptions = ContactOptions()
    mesh: DupontMeshSpec = DupontMeshSpec()


@dataclass(frozen=True, slots=True)
class DupontAssembly:
    """검사를 통과한 시편 + 시험 조건의 배치(정준 좌표). `Geometry.dupont`에 싣는다."""
    axis: ImpactAxis
    origin: Vec3
    frame: TapeFrame
    spec: DupontSpec
    supports: tuple[Box, Box]            # 왼쪽(−a), 오른쪽(+a)
    plate: Box
    hole_center: tuple[float, float]     # (a, b)
    tape_outer: Box
    tape_inner: Box
    panel: Box
    tip: TipPart


@dataclass(frozen=True, slots=True)
class TapeImpactMethod:
    """테이프 고속 시험 레시피(방법): 시험기 설정·시험 조건·ID 기저. `applies_to` 시편마다 확정한다."""
    method_id: str
    rig: RigConfig
    spec: DupontSpec
    ids: IdPlan = IdPlan()
    applies_to: tuple[str, ...] = ()
    note: str = ""
    # 시험 레시피 라이브러리 버전 참조(단계 25). 확정 해시에 들어가지 않는다
    library_ref: str = field(default="", metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class TapeImpactRecipe:
    """시편 하나의 확정본. `RigRecipe`와 같은 칸에서 `chit` 대신 `spec`을 갖는다."""
    recipe_id: str
    recipe_hash: str
    rig: RigConfig
    rig_fixed_sha256: str
    rig_has_mesh: bool
    rig_standin: bool
    rig_parts: tuple[RigPart, ...]       # 고정 파트만
    rig_id_use: tuple[IdUse, ...]
    package: PackageSpec
    package_geometry_hash: str
    spec: DupontSpec
    ids: IdPlan                          # 확정 값, 모든 필드 > 0
    mesh_fingerprint: str
    mesh_checks: tuple[CheckResult, ...]
    model_sha256: str
    method_id: str = field(default="", metadata={OMIT_DEFAULT: True})     # recipe_id = "<method_id>--<시편 ID>"


def default_spec() -> DupontSpec:
    """일반 예시 치수의 시험 조건: 강철 받침 15×10×60(중심 간격 50), 강철 지그 판 60×60×5에 지름 25 구멍, 평평한 강체 팁 20×20."""
    return DupontSpec(
        supports=SupportSpec(15.0, 10.0, 60.0, 50.0, STEEL),
        jig_plate=JigPlateSpec(60.0, 60.0, 5.0, Opening("circle", 25.0), STEEL),
        tip=TipSpec(20.0, 20.0, None, ImpactorSpec("rigid")))


def cleaned_spec(spec: DupontSpec) -> DupontSpec:
    """저장·해시용 정규화: 고른 모양이 쓰지 않는 구멍 치수를 비우고, 정지 마찰과 같은 운동 마찰을 비운다."""
    c = spec.contacts
    _fs, fd, _dc = normalize_friction(c.friction, c.friction_dynamic, c.friction_decay)
    return dataclasses.replace(
        spec, jig_plate=dataclasses.replace(spec.jig_plate, opening=normalized(spec.jig_plate.opening)),
        contacts=dataclasses.replace(c, friction_dynamic=fd))


def tape_impact_hash(rig: RigConfig, rig_fixed_sha256: str, package_hash: str, spec: DupontSpec, ids: IdPlan) -> str:
    """확정 해시(`chit_spec.recipe_hash`와 같은 항목). `spec`은 정규화해서 넣고, 재료 표의 값·메쉬 지문·검사는 넣지 않는다."""
    return content_hash({"rig": rig, "rig_fixed_sha256": rig_fixed_sha256, "package_geometry_hash": package_hash,
                         "spec": cleaned_spec(spec), "ids": ids})


__all__ = ["STEEL", "Box", "DupontAssembly", "DupontMeshSpec", "DupontSpec", "JigPlateSpec", "TapeImpactMethod",
           "TapeImpactRecipe", "cleaned_spec", "default_spec", "tape_impact_hash"]
