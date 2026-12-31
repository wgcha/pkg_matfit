"""시편·케이스·관측 세트."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .curves import CurveBand, CurveSeries, InstrumentQC
from .hashing import OMIT_DEFAULT
from .pkg_mesh import DEFAULT_PKG_ELEMENT, DEFAULT_PKG_MESH, PkgElement, PkgMesh

# 3점굽힘 안착 조건. 굽힘선(지지·가압 롤러 축)이 PKG 폭(W) 방향과 평행(기본, span은 길이 방향)인지
# 길이(L) 방향과 평행(span은 폭 방향)인지.
BendLine = Literal["along_width", "along_length"]
BEND_LINES: tuple[str, ...] = ("along_width", "along_length")
_OMIT = {OMIT_DEFAULT: True}
# 굽힘 지그(받침 롤러·가압 압자) 재질. rigid = *MAT_RIGID(예전 기본), steel·aluminum = 탄성체
JigMaterial = Literal["rigid", "steel", "aluminum"]
JIG_MATERIALS: tuple[str, ...] = ("rigid", "steel", "aluminum")


@dataclass(frozen=True, slots=True)
class Specimen:
    specimen_id: str
    package_id: str
    lot: str = ""


ImpactorMaterial = Literal["rigid", "steel", "aluminum", "urethane", "custom"]


@dataclass(frozen=True, slots=True)
class ImpactorSpec:
    """충격체 재질(impact.compact@1 전용). 값 검사는 시험 플러그인이 한다."""
    material: ImpactorMaterial = "rigid"
    e_mpa: float | None = None       # custom 필수, 그 외 None이면 프리셋(tests.IMPACTOR_PRESETS)
    nu: float | None = None
    hourglass: bool | None = None    # None → urethane만 True


@dataclass(frozen=True, slots=True)
class CaseSpec:
    case_id: str
    specimen_id: str
    test_id: str
    jig_profile_id: str
    orientation: Literal["front", "rear"]
    dataset_id: str | None
    role: Literal["fit", "validation"]
    load: tuple[tuple[str, float], ...]
    comparison_group: str = ""
    jig_overrides: tuple[tuple[str, float], ...] = ()   # 키 정렬, tests.JIG_OVERRIDABLE만
    impactor: ImpactorSpec | None = None                # impact.compact@1 전용
    test_recipe_id: str | None = None                   # impact.chit@1 전용(시험 레시피 고정)
    test_recipe_hash: str | None = None
    # bending.3point@1 안착 조건(기본값이면 저장·해시에서 빠진다: 예전 프로젝트 불변)
    bend_line: BendLine = field(default="along_width", metadata=_OMIT)
    span_offset_mm: float = field(default=0.0, metadata=_OMIT)     # 지그(스팬 중심)를 PKG 중심에서 span 방향으로
    support_material: JigMaterial = field(default="rigid", metadata=_OMIT)
    punch_material: JigMaterial = field(default="rigid", metadata=_OMIT)
    # 굽힘(3점·4점) 확정 시험 레시피 고정(단계 13). 기본 None이면 저장·해시에서 빠진다(예전 프로젝트 불변)
    bend_recipe_id: str | None = field(default=None, metadata=_OMIT)
    bend_recipe_hash: str | None = field(default=None, metadata=_OMIT)
    # 종료 시간(load.end_time)을 사용자가 직접 정했다: 데이터 등록·하중 저장·레시피 연결 때 자동 재계산하지 않는다.
    # 기본 False면 저장·해시에서 빠진다(예전 프로젝트 불변)
    end_time_manual: bool = field(default=False, metadata=_OMIT)
    # 시험 레시피(방법) 조건 참조(단계 18): 굽힘 "<방법>:<조건 키>", CHIT "<방법>". 케이스의 조합 = (조건의 방법, 시편 PKG).
    # 기본 None이면 저장·해시에서 빠진다(예전 프로젝트 불변)
    condition_id: str | None = field(default=None, metadata=_OMIT)
    # 지그↔시편 마찰(단계 18 D2, 굽힘 3점·4점만): 정적 μs, 동적 μd(None = μs), 감쇠 DC [s/mm]. 시험 플러그인이 setup으로
    # 옮기고 덱 AUTOMATIC 접촉 "fs fd dc" 칸이 된다. 기본값이면 저장·해시에서 빠진다(예전 프로젝트 불변)
    friction_static: float = field(default=0.0, metadata=_OMIT)
    friction_dynamic: float | None = field(default=None, metadata=_OMIT)
    friction_decay: float = field(default=0.0, metadata=_OMIT)
    # 패키지 메쉬 크기(굽힘 3점·4점만): 시험 레시피 값의 사본. 계획의 메쉬 설정에 얹는다. 비면 저장·해시에서 빠진다
    pkg_mesh: PkgMesh = field(default=DEFAULT_PKG_MESH, metadata=_OMIT)
    # 패키지 요소 계산 방식(굽힘 3점·4점만): 시험 레시피 값의 사본. 기본값이면 저장·해시에서 빠진다
    pkg_element: PkgElement = field(default=DEFAULT_PKG_ELEMENT, metadata=_OMIT)


@dataclass(frozen=True, slots=True)
class ObservationSet:
    dataset_id: str
    case_id: str
    role: Literal["fit", "validation"]
    target: CurveSeries
    band: CurveBand | None
    replicates: tuple[str, ...]
    failure_observed: bool | None
    qc: InstrumentQC | None
    target_choice: Literal["mean", "upper", "lower"]
