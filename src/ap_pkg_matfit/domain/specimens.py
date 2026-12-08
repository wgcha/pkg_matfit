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
