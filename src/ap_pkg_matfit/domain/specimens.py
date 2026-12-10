"""시편·케이스·관측 세트."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .curves import CurveBand, CurveSeries, InstrumentQC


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
