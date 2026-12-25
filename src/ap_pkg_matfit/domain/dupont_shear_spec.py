"""테이프 고속 전단 시험(세운 듀폰 지그)의 자료형·처음 값·확정 해시(계약 stage30-tape-shear §2·§3). IO 없음.

칸은 모두 노멀 시험(`dupont_spec`)과 같고 형으로 방향을 가른다. 지그 판이 서 있으므로 지그 판·구멍·시편의 `*_b_mm`은 정준 좌표의
n(위로 +)이다. 위치의 기준은 a가 노멀과 같고, n은 지그 판 중심 = 받침 높이의 가운데, 구멍·시편 = 지그 판 중심이다. b는 창판 두께의
가운데가 충격 축(0)에 오도록 테이프 → 지그 판 → 받침 앞면 순서로 정한다.
"""
from __future__ import annotations

from dataclasses import dataclass

from .chit_spec import IdPlan, SupportSpec, TipSpec
from .dupont_spec import (
    STEEL, DupontAssembly, DupontSpec, JigPlateSpec, TapeImpactMethod, TapeImpactRecipe, cleaned_spec,
)
# PackageSpec·CheckResult·IdUse·RigPart는 이어받은 칸의 자료형이다: 저장 파일을 읽는 코드(`_codec`)가 이 모듈에서 이름을 찾는다
from .geometry import SHEAR_TEST, PackageSpec  # noqa: F401
from .hashing import content_hash
from .mesh import CheckResult  # noqa: F401
from .opening import Opening
from .rig import IdUse, RigConfig, RigPart  # noqa: F401
from .specimens import ImpactorSpec


@dataclass(frozen=True, slots=True)
class ShearAssembly(DupontAssembly):
    """세운 지그의 배치(정준 좌표). `hole_center`는 지그 판 면의 두 축 (a, n)이다. `Geometry.dupont_shear`에 싣는다."""


@dataclass(frozen=True, slots=True)
class TapeShearMethod(TapeImpactMethod):
    """테이프 고속 전단 시험 레시피(방법)."""


@dataclass(frozen=True, slots=True)
class TapeShearRecipe(TapeImpactRecipe):
    """시편 하나의 확정본."""


def default_shear_spec() -> DupontSpec:
    """일반 예시 치수의 시험 조건: 강철 받침 높이 37·폭 15·깊이 30(중심 간격 50), 60×37×5 강철 지그 판에 지름 15 구멍, 평평한 강체 팁
    20×20. 판은 받침 가운데보다 2.5 mm, 구멍과 시편은 판 가운데보다 6.5 mm 위다."""
    return DupontSpec(
        supports=SupportSpec(37.0, 15.0, 30.0, 50.0, STEEL),
        jig_plate=JigPlateSpec(60.0, 37.0, 5.0, Opening("circle", 15.0, offset_b_mm=6.5), STEEL, offset_b_mm=2.5),
        tip=TipSpec(20.0, 20.0, None, ImpactorSpec("rigid")), specimen_offset_b_mm=6.5)


def tape_shear_hash(rig: RigConfig, rig_fixed_sha256: str, package_hash: str, spec: DupontSpec, ids: IdPlan) -> str:
    """확정 해시: 노멀(`tape_impact_hash`)의 항목에 시험 종류를 더해 두 방향이 겹치지 않는다."""
    return content_hash({"test": SHEAR_TEST, "rig": rig, "rig_fixed_sha256": rig_fixed_sha256,
                         "package_geometry_hash": package_hash, "spec": cleaned_spec(spec), "ids": ids})


__all__ = ["ShearAssembly", "TapeShearMethod", "TapeShearRecipe", "default_shear_spec", "tape_shear_hash"]
