"""재료 파라미터·모델 Protocol·Lock."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Iterable, Literal, Mapping, Protocol, Self, Sequence

from . import units as U
from .errors import ErrorCode, Issue, MatfitError
from .hashing import OMIT_DEFAULT, content_hash

if TYPE_CHECKING:
    from .objectives import GateDecision
    from .results import StageResult


# 연질 재료(점접착제·테이프): `ParameterSpec.lower` 아래 값(`soft_lower`까지)은 거의 비압축(ν ≥ SOFT_NU_MIN)일 때만 받는다.
# GPa로 잘못 넣은 단단한 재료 값(E 22, ν 0.3)은 계속 막는다.
SOFT_NU_MIN = 0.45

# plastic_erosion@1 파라미터 이름 → 단위. 솔버 덱(LS-DYNA·Mock)이 Lock 정적 필드 지문을 다시 계산할 때 쓴다
# (솔버 어댑터는 재료 모델을 import하지 못한다). 재료 모델의 단위와 같아야 한다(시험으로 고정).
PARAM_UNITS: Mapping[str, str] = MappingProxyType({
    "rho": U.DENSITY, "nu": U.DIMENSIONLESS, "static_e": U.STRESS, "sigma_y": U.STRESS, "etan": U.STRESS,
    "dynamic_e": U.STRESS, "tens_stress": U.STRESS, "tens_strain": U.DIMENSIONLESS,
    "comp_pressure": U.STRESS, "comp_strain": U.DIMENSIONLESS,
    "swift_k": U.STRESS, "swift_e0": U.DIMENSIONLESS, "swift_n": U.DIMENSIONLESS,
    "hs_sat": U.STRESS, "hs_m": U.DIMENSIONLESS, "hs_p": U.DIMENSIONLESS, "hs_weight": U.DIMENSIONLESS,
    "curve_eps_max": U.DIMENSIONLESS,
    "coh_e": U.STRESS, "coh_g": U.STRESS, "coh_t0": U.STRESS, "coh_s0": U.STRESS,
    "coh_g1c": U.FRACTURE_ENERGY, "coh_g2c": U.FRACTURE_ENERGY,
    "coh_fg1": U.DIMENSIONLESS, "coh_fg2": U.DIMENSIONLESS, "coh_t1": U.STRESS, "coh_s1": U.STRESS,
    "coh_edot_t": U.STRAIN_RATE, "coh_edot_s": U.STRAIN_RATE,
    "coh_g1c_inf": U.FRACTURE_ENERGY, "coh_g2c_inf": U.FRACTURE_ENERGY,
    "coh_edot_g1": U.STRAIN_RATE, "coh_edot_g2": U.STRAIN_RATE,
    "cs_c": U.STRAIN_RATE, "cs_p": U.DIMENSIONLESS,
    "ball_fill": U.DIMENSIONLESS, "ball_eta": U.DIMENSIONLESS,
})


@dataclass(frozen=True, slots=True)
class ParameterSpec:
    name: str
    unit: str
    lower: float
    upper: float
    default: float | None
    role: Literal["fixed", "static", "dynamic"]
    optional: bool = False
    description: str = ""
    bound_rule: Literal["ratio", "fraction"] = "ratio"   # 초기값 기준 자동 탐색 범위 규칙(domain.search_bounds)
    initial_from: str = ""   # 값이 없을 때 모델이 대신 쓰는 같은 재료의 파라미터(예: dynamic_e ← static_e) = 초기값
    scale_kind: str = ""     # 물리 스케일 재중심(domain.prescale)의 변수 종류: modulus|strength|failure_strain, 빈 값 = 안 옮김
    soft_lower: float | None = None   # 연질 재료(점접착제·테이프)만 lower 아래로 여기까지 허용(search_bounds.model_lower)

    @property
    def floor(self) -> float:
        """이 파라미터가 받을 수 있는 가장 작은 값(연질 하한이 있으면 그것)."""
        return self.lower if self.soft_lower is None else self.soft_lower

    def soft_issue(self, value: float, nu: float | None) -> str:
        """`lower` 아래 값인데 연질 재료(ν ≥ SOFT_NU_MIN)가 아니면 그 이유, 아니면 ""."""
        if value >= self.lower or value < self.floor or (nu is not None and nu >= SOFT_NU_MIN):
            return ""
        return (f"{value:g}은 {self.lower:g} {self.unit}보다 작습니다 — 단위({self.unit})를 확인하세요. 점접착제·테이프 같은 "
                f"연질 재료면 nu를 {SOFT_NU_MIN:g} 이상으로 두어야 합니다")


@dataclass(frozen=True, slots=True)
class ParameterSet:
    values: tuple[tuple[str, float], ...]

    @classmethod
    def of(cls, mapping: Mapping[str, float]) -> "ParameterSet":
        return cls(tuple(sorted((str(k), float(v)) for k, v in mapping.items())))

    @classmethod
    def from_json(cls, data: object) -> Self:
        items = data.items() if isinstance(data, Mapping) else data  # type: ignore[union-attr]
        return cls.of({k: v for k, v in items})  # type: ignore[misc]

    def get(self, key: str) -> float | None:
        for k, v in self.values:
            if k == key:
                return v
        return None

    def as_dict(self) -> dict[str, float]:
        return dict(self.values)

    def subset(self, keys: Iterable[str]) -> "ParameterSet":
        wanted = set(keys)
        return ParameterSet(tuple((k, v) for k, v in self.values if k in wanted))

    def merged(self, other: "ParameterSet") -> "ParameterSet":
        d = self.as_dict()
        d.update(other.as_dict())
        return ParameterSet.of(d)


@dataclass(frozen=True, slots=True)
class MaterialProps:
    material: str
    fields: tuple[tuple[str, float], ...]


@dataclass(frozen=True, slots=True)
class RawMaterialCard:
    """원본 재료카드(단계 18): 파라미터로 못 바꾸지만 덱에 그대로 넣는 카드. 덱에 넣을 때 MID와 곡선·표 ID만 바꾼다.
    `text` = 프로젝트 사본 `card.k`(정규화 묶음 텍스트), `curves` = 원본 곡선·표 ID(원래 순서, j = 1..),
    `hint` = (이름, 값) 정렬 쌍(ro·e·pr, 모르면 빈 값; 표시·Mock용), `name` = 적용 때의 카드 이름(덱 주석·안내)."""
    material: str
    card_id: str
    sha256: str
    base_keyword: str
    text: str
    curves: tuple[int, ...]
    hint: tuple[tuple[str, float], ...]
    name: str = ""

    def hint_value(self, key: str) -> float | None:
        return dict(self.hint).get(key)


@dataclass(frozen=True, slots=True)
class MaterialState:
    model_id: str
    schema_version: int
    unit_system: str
    materials: tuple[MaterialProps, ...]
    parameters: ParameterSet
    # 원본 카드 재료(단계 18). 비어 있으면 JSON·해시에서 빠진다(예전 상태·덱 바이트 불변).
    raw_cards: tuple[RawMaterialCard, ...] = field(default=(), metadata={OMIT_DEFAULT: True})


def with_raw_cards(state: MaterialState, cards: Sequence[RawMaterialCard]) -> MaterialState:
    """재료 상태에 원본 카드를 붙인다(재료 키 정렬). 해석·미리보기(model_only)·검증 Stage가 같이 쓴다.
    카드가 없으면 상태를 그대로 돌려준다(해시·덱 바이트 불변). 파라미터 재료와 같은 키면 INVALID_INPUT."""
    if not cards:
        return state
    dup = sorted({c.material for c in cards} & {m.material for m in state.materials})
    if dup:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"원본 카드 재료가 파라미터 재료와 겹친다: {dup}")
    return replace(state, raw_cards=tuple(sorted(cards, key=lambda c: c.material)))


EROSION_FIELDS = ("sigp1", "mxeps", "mxpres", "mneps")       # 파손(침식) 조건이 되는 재료 필드


def without_failure(state: MaterialState) -> MaterialState:
    """파손(침식) 조건을 뺀 재료 상태. 시험이 파손하기 전까지만 견주는 단계의 해석 입력에만 쓴다: 파라미터(확정값·내보내는 카드가 읽는
    값)는 그대로다. 원본 카드에 적힌 파손 조건은 뺄 수 없다. 뺄 것이 없으면 받은 상태를 그대로 돌려준다."""
    if not any(name in EROSION_FIELDS for m in state.materials for name, _ in m.fields):
        return state
    return replace(state, materials=tuple(
        replace(m, fields=tuple((name, v) for name, v in m.fields if name not in EROSION_FIELDS)) for m in state.materials))


class MaterialModel(Protocol):
    model_ref: str
    schema_version: int

    def parameters(self) -> Sequence[ParameterSpec]: ...

    def resolve(self, values: ParameterSet, modes: tuple[tuple[str, str], ...] = (),
                rate: str = "dynamic") -> MaterialState:
        """modes: 재료 키 → 모드("elastic"|"brittle"|"plastic"|"plastic_erosion"|"ball_layer"|"cohesive") 정렬 쌍. 빠진 재료는 auto.
        rate: 시험 속도 구분("static" 준정적 | "dynamic" 충격). 속도별 물성(예: 탄성계수)을 고른다."""
        ...


@dataclass(frozen=True, slots=True)
class LockedMaterialSet:
    lock_id: str
    stage_id: str
    output_name: str
    source_result_hash: str
    gate_outcome: str
    model_id: str
    schema_version: int
    unit_system: str
    units: tuple[tuple[str, str], ...]
    keys: tuple[str, ...]
    values: ParameterSet
    static_hash: str
    warnings: tuple[str, ...] = ()

    @classmethod
    def from_json(cls, data: Mapping[str, object]) -> Self:
        return cls(
            lock_id=str(data["lock_id"]), stage_id=str(data["stage_id"]),
            output_name=str(data["output_name"]),
            source_result_hash=str(data["source_result_hash"]),
            gate_outcome=str(data["gate_outcome"]), model_id=str(data["model_id"]),
            schema_version=int(data["schema_version"]),  # type: ignore[call-overload]
            unit_system=str(data["unit_system"]),
            units=tuple((str(k), str(v)) for k, v in data["units"]),  # type: ignore[attr-defined]
            keys=tuple(str(k) for k in data["keys"]),  # type: ignore[attr-defined]
            values=ParameterSet.from_json(data["values"]["values"]),  # type: ignore[index]
            static_hash=str(data["static_hash"]),
            warnings=tuple(str(w) for w in data.get("warnings", ())),  # type: ignore[attr-defined]
        )


def static_field_hash(
    values: ParameterSet, keys: Sequence[str], model_id: str,
    schema_version: int, units: Mapping[str, str],
) -> str:
    ks = sorted(set(keys))
    d = values.as_dict()
    missing = [k for k in ks if k not in d]
    if missing:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"정적 변수 값 누락: {missing}")
    missing_u = [k for k in ks if k not in units]
    if missing_u:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"정적 변수 단위 누락: {missing_u}")
    return content_hash({
        "model_id": model_id,
        "schema_version": schema_version,
        "unit_system": U.REQUIRED_UNIT_SYSTEM,
        "units": {k: units[k] for k in ks},
        "values": {k: d[k] for k in ks},
    })


def make_lock(
    result: "StageResult", decision: "GateDecision", output_name: str,
    keys: Sequence[str], model: MaterialModel, units: Mapping[str, str],
) -> LockedMaterialSet:
    if not decision.lock_allowed:
        raise MatfitError(ErrorCode.GATE_FAILED, f"합격 판정이 '{decision.outcome}'라 확정값을 만들 수 없다")
    if decision.stage_id != result.stage_id or decision.result_hash != content_hash(result):
        raise MatfitError(ErrorCode.LOCK_MISMATCH, "합격 판정이 이 단계 결과의 것이 아니다")
    if result.best_parameters is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "최적 파라미터가 없다")
    ks = tuple(sorted(set(keys)))
    absent = [k for k in ks if result.best_parameters.get(k) is None]
    if absent:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"best_parameters에 변수 누락: {absent}",
                          issues=tuple(Issue(ErrorCode.INVALID_INPUT, k, "변수 누락") for k in absent))
    values = result.best_parameters.subset(ks)
    sh = static_field_hash(values, ks, model.model_ref, model.schema_version, units)
    warnings = tuple(f"{r.code}:{r.case_id}" for r in decision.reasons) \
        if decision.outcome == "continue_with_warning" else ()
    return LockedMaterialSet(
        lock_id="lock-" + sh[:16], stage_id=result.stage_id, output_name=output_name,
        source_result_hash=content_hash(result), gate_outcome=decision.outcome,
        model_id=model.model_ref, schema_version=model.schema_version,
        unit_system=U.REQUIRED_UNIT_SYSTEM,
        units=tuple((k, units[k]) for k in ks), keys=ks, values=values,
        static_hash=sh, warnings=warnings,
    )


def verify_lock(
    lock: LockedMaterialSet, model: MaterialModel, units: Mapping[str, str],
) -> tuple[Issue, ...]:
    def bad(path: str, msg: str) -> Issue:
        return Issue(ErrorCode.LOCK_MISMATCH, path, msg)

    issues: list[Issue] = []
    if lock.model_id != model.model_ref:
        issues.append(bad("model_id", f"{lock.model_id} != {model.model_ref}"))
    if lock.schema_version != model.schema_version:
        issues.append(bad("schema_version", f"{lock.schema_version} != {model.schema_version}"))
    if lock.unit_system != U.REQUIRED_UNIT_SYSTEM:
        issues.append(bad("unit_system", f"{lock.unit_system} != {U.REQUIRED_UNIT_SYSTEM}"))
    for k, u in lock.units:
        if units.get(k) != u:
            issues.append(bad(f"units.{k}", f"{u} != {units.get(k)}"))
    extra = _extra_value_keys(lock)
    if extra:
        issues.append(bad("values", f"keys 밖의 값(확정 검사 대상 아님): {extra}"))
    try:
        recomputed = static_field_hash(lock.values, lock.keys, lock.model_id,
                                       lock.schema_version, dict(lock.units))
    except MatfitError as e:
        issues.append(bad("static_hash", e.message))
    else:
        if recomputed != lock.static_hash:
            issues.append(bad("static_hash", "정적 값이 확정 당시와 다릅니다"))
    return tuple(issues)


def _extra_value_keys(lock: LockedMaterialSet) -> list[str]:
    """정적 해시는 `keys`의 값만 덮으므로, `values`에 그 밖의 키가 있으면 변조로 본다."""
    keys = set(lock.keys)
    return sorted(k for k, _ in lock.values.values if k not in keys)


def check_key_overlap(lock: LockedMaterialSet, dynamic_keys: Sequence[str]) -> tuple[Issue, ...]:
    return tuple(
        Issue(ErrorCode.KEY_OVERLAP, k, f"{k}: 앞 단계에서 이미 확정한 값이라 다시 찾을 수 없습니다 — 이 단계에서 찾을 변수에서 빼세요(값을 바꾸려면 "
                                        "확정한 단계를 다시 돌리세요)")
        for k in sorted(set(lock.keys) & set(dynamic_keys))
    )


def merge_with_lock(
    baseline: ParameterSet, lock: LockedMaterialSet, candidate: ParameterSet,
) -> ParameterSet:
    issues = check_key_overlap(lock, [k for k, _ in candidate.values])
    if issues:
        raise MatfitError(ErrorCode.KEY_OVERLAP, "후보(candidate)가 확정값 변수를 포함", issues=issues)
    extra = _extra_value_keys(lock)
    if extra:
        raise MatfitError(ErrorCode.LOCK_MISMATCH, f"확정값 values에 keys 밖의 값: {extra}")
    merged = baseline.merged(lock.values).merged(candidate)
    if static_field_hash(merged, lock.keys, lock.model_id, lock.schema_version,
                         dict(lock.units)) != lock.static_hash:
        raise MatfitError(ErrorCode.LOCK_MISMATCH, "병합 결과의 정적 값이 확정값과 다르다")
    return merged
