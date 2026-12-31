"""굽힘 시험의 첫 파손 하중에서 구한 층별 최대 인장응력(단계 38 §7, 계약 docs/contracts/stage38-bend-goals.md).

파손을 해석하지 않는다. 시험의 하중 F와 찾은 탄성계수로 완전히 붙은 복합보의 단면 계산을 한다.

  M = F·(L − L_p)/4 (3점이면 L_p = 0),  σ_i = M·E_i·(z_n − z_i)/D

z는 굽힘 좌표(위 +)다. 누르개가 위에서 누르고 받침이 아래를 받치므로 아랫면이 인장이다. 배치 방향(rear)은 `build_geometry`가 층을 뒤집어
반영한다. 단면은 누르개가 닿는 선(폭 방향 전체)이 지나는 블록들이고, 오버몰드는 다이 자리를 뺀 n자 단면이다(가상 솔버의 강성 계산과 같다).

순수 계산: 파일을 읽지 않고, 같은 입력이면 같은 출력이다. 하중은 받는다(`application/bend_strength.py`가 반복 시험에서 구한다).
"""
from __future__ import annotations

import csv
import io
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from .geometry import BlockGeom, Geometry
from .knowledge.identify import soft_interlayers
from .knowledge.stack import StackLayer

SPAN_RATIO_MIN = 8.0          # 스팬/두께가 이보다 작으면 전단·눌림의 몫이 커서 보 계산이 어긋난다
BEND_RATIO_MIN = 0.9          # 파손 앞 구간의 기울기가 처음의 0.9배보다 작으면 탄성 계산이 실제보다 크게 나온다
DEFLECTION_MAX = 0.1          # 첫 파손 변위가 스팬의 10 %를 넘으면 작은 처짐 가정이 깨진다
_SIDE_EPS = 1e-6              # 블록 모서리에서는 x ± ε 두 단면을 본다
_TOL = 1e-9

STRENGTH, AT_LEAST, AT_PEAK = "strength", "at_least", "at_peak"      # CSV의 meaning
COMPRESSION, REFERENCE = "compression", "reference"                  # 표에만: 값 없는 층, 평균 곡선에서 구한 참고값
MEANING_KO = {STRENGTH: "강도", AT_LEAST: "이 응력까지 견딤", AT_PEAK: "최대 하중 때의 응력", COMPRESSION: "압축",
              REFERENCE: "참고(평균 곡선)"}
CSV_HEADER = ("stage_id", "case_id", "replicate", "force_n", "layer", "material", "stress_mpa", "meaning")

UNKNOWN_STACK = "가져온 PKG라 층의 두께와 순서를 몰라 계산하지 않았습니다."
NOT_BENDING = "3점·4점굽힘이 아니어서 계산하지 않았습니다."
UNBONDED = "아래층과 붙지 않은 층({names})이 있어 계산하지 않았습니다. 층이 따로 굽으면 이 계산이 맞지 않습니다."
SOFT_LAYER = ("층 사이에 연질층({names})이 있어 계산하지 않았습니다. 연질층이 미끄러져 위아래 층이 따로 굽으므로 이 계산이 맞지 "
              "않습니다.")
NO_MODULUS = "탄성계수를 모르는 재료({names})가 있어 계산하지 않았습니다."
ON_EDGE = "누르개가 블록 모서리 위에 있어 단면을 정할 수 없습니다. 그래서 계산하지 않았습니다."
NO_SECTION = "누르개 자리에 층이 없어 계산하지 않았습니다."

SHORT_SPAN = "스팬이 두께의 {ratio:.1f}배로 짧습니다({limit:g}배 미만). 전단과 눌림의 영향이 커서 오차가 큽니다."
CURVE_BENDS = "{names}: 첫 파손 전에 곡선이 휘었습니다(기울기가 처음의 {ratio:.0f} %). 값이 실제보다 크게 나옵니다."
LARGE_DEFLECTION = "{names}: 첫 파손 변위가 스팬의 {ratio:.0f} %입니다({limit:.0f} % 초과). 처짐이 작다고 본 계산이라 오차가 큽니다."
NO_DROP = "{names}: 하중이 급락하지 않았습니다. 강도는 이 값 이상입니다."
GATE_MISSED = "이 단계가 합격 기준에 못 미쳤습니다. 탄성계수가 맞지 않으면 층별 값도 맞지 않습니다."
EDGE_HIGHER = ("{names}: 블록 모서리(누르개에서 {distance:.2g} mm)의 계산 응력이 표의 값보다 큽니다(최대 {ratio:.1f}배). 거기서 깨졌으면 "
               "표의 값은 강도가 아닙니다.")
OUT_OF_RANGE = ("고른 층의 값이 참고값표 범위({lo:g} ~ {hi:g} MPa) 밖입니다. 파손한 층을 잘못 골랐거나 층이 떨어진(박리) 것일 수 "
                "있습니다.")
SURFACE_NOTE = ("층 표면의 응력을 단면 계산으로 구한 값입니다. 해석은 요소 안쪽의 응력을 보므로, 이 값을 해석의 파손값(인장 파단응력)에 "
                "그대로 넣지 마세요.")


@dataclass(frozen=True, slots=True)
class LayerFactor:
    """누르개 자리 단면의 층 하나. `per_newton` = 하중 1 N당 최대 인장응력[MPa], 인장이 없으면 None."""
    layer: int                       # `PackageSpec.layers`의 순서(0부터, 배치 방향과 무관)
    name: str
    material: str
    per_newton: float | None


@dataclass(frozen=True, slots=True)
class BeamStress:
    """하중 1 N당 층별 최대 인장응력. `reason`이 있으면 계산하지 않은 것이고 `layers`는 비어 있다."""
    layers: tuple[LayerFactor, ...] = ()        # 받침 쪽(인장면) → 누르개 쪽
    reason: str = ""
    span_mm: float = 0.0
    thickness_mm: float = 0.0                   # 누르개 자리의 두께
    edge_note: str = ""                         # 블록 모서리의 응력이 더 큰 층이 있으면 알림 글


@dataclass(frozen=True, slots=True)
class BreakLoad:
    """반복 시험 하나의 첫 파손. `dropped`가 거짓이면 하중이 급락하지 않은 것이다(강도의 하한)."""
    replicate: str
    force_n: float
    displacement_mm: float
    dropped: bool = True
    bend_ratio: float | None = None             # 파손 앞 구간의 기울기 ÷ 처음 구간의 기울기


@dataclass(frozen=True, slots=True)
class LayerStrength:
    layer: int
    name: str
    material: str
    stresses: tuple[float, ...]                 # 반복마다 [MPa], `CaseStrength.loads`와 같은 순서. 압축인 층은 비어 있다
    meaning: str
    reference: tuple[float, float] | None = None      # 참고값표의 인장강도 범위 [MPa]

    @property
    def mean(self) -> float | None:
        return float(np.mean(self.stresses)) if self.stresses else None

    @property
    def std(self) -> float | None:
        """표본 표준편차. 반복이 2개 이상일 때만."""
        return float(np.std(self.stresses, ddof=1)) if len(self.stresses) > 1 else None

    @property
    def title(self) -> str:
        """PKG 층 표와 같은 번호(1 = PKG 맨 아래)와 이름."""
        return f"{self.layer + 1} {self.name}".strip()


@dataclass(frozen=True, slots=True)
class CaseStrength:
    """케이스 하나. 값을 내지 않았으면 `layers`가 비고 `reason`에 까닭이 있다."""
    case_id: str
    loads: tuple[BreakLoad, ...] = ()
    layers: tuple[LayerStrength, ...] = ()      # 받침 쪽(인장면) → 누르개 쪽
    chosen: int | None = None                   # 사람이 고른 파손한 층(`LayerStrength.layer`)
    reason: str = ""
    notes: tuple[str, ...] = ()
    averaged: bool = False                      # 반복 시험의 원래 곡선이 없어 평균 곡선으로 구한 참고값

    def layer(self, index: int | None) -> LayerStrength | None:
        return next((x for x in self.layers if x.layer == index), None)

    def choices(self) -> tuple[LayerStrength, ...]:
        """파손한 층으로 고를 수 있는 층(인장이 있는 층). 평균 곡선의 참고값에서는 고르지 않는다."""
        return () if self.averaged else tuple(x for x in self.layers if x.stresses)


@dataclass(frozen=True, slots=True)
class StageStrength:
    stage_id: str
    cases: tuple[CaseStrength, ...] = ()


# ---------------------------------------------------------------- 단면

@dataclass(frozen=True, slots=True)
class _Piece:
    """단면의 사각형 하나. 몰딩 층은 다이가 있는 높이에서 폭이 줄어 여러 조각이 된다."""
    layer: int
    name: str
    material: str
    z0: float
    z1: float
    width: float


@dataclass(frozen=True, slots=True)
class _Section:
    pieces: tuple[_Piece, ...]
    loose: tuple[str, ...]           # 같은 블록의 아래층과 붙지 않은 층 이름


def _cut_block(b: BlockGeom, crossing: Sequence[BlockGeom]) -> list[_Piece]:
    width = b.y1 - b.y0
    holes = [c for c in crossing if c.mold == b.index]
    out = []
    for i, la in enumerate(b.layers):
        lo, hi = float(b.layer_z[i]), float(b.layer_z[i + 1])
        cuts = sorted({lo, hi, *(z for c in holes for z in (float(c.layer_z[0]), float(c.layer_z[-1])) if lo < z < hi)})
        for z0, z1 in zip(cuts, cuts[1:]):
            mid = 0.5 * (z0 + z1)
            w = width - sum(c.y1 - c.y0 for c in holes if c.layer_z[0] < mid < c.layer_z[-1])
            if w > _TOL and z1 - z0 > _TOL:
                out.append(_Piece(b.part_ids[i] - 1, la.name, la.material, z0, z1, w))
    return out


def _section(geom: Geometry, x: float) -> _Section:
    """굽힘선과 나란한 x 단면(아래 → 위). 블록이 없으면 어디서나 같다."""
    if not geom.blocks:
        n = len(geom.layers)
        order = range(n) if geom.orientation != "rear" else range(n - 1, -1, -1)
        pieces = [_Piece(i, la.name, la.material, float(z0), float(z1), geom.width_mm)
                  for i, la, z0, z1 in zip(order, geom.layers, geom.layer_z, geom.layer_z[1:])]
        groups: Sequence[Sequence] = (geom.layers,)
    else:
        crossing = [b for b in geom.blocks if b.x0 < x < b.x1 and b.balls is None]     # 볼 배열은 굽힘을 받지 않는다
        pieces = sorted((p for b in crossing for p in _cut_block(b, crossing)), key=lambda p: (p.z0, p.layer))
        groups = [b.layers for b in crossing]
    # 블록 사이는 언제나 붙어 있고, 블록의 맨 아래층에는 아래층이 없다
    return _Section(tuple(pieces), tuple(la.name for layers in groups for la in layers[1:] if not la.bonded_to_below))


def _names(items: Sequence[str]) -> str:
    return ", ".join(dict.fromkeys(items))


def _refusal(section: _Section, moduli: Mapping[str, float]) -> str:
    """이 단면에 식을 쓸 수 없는 까닭. 쓸 수 있으면 ""."""
    if not section.pieces:
        return NO_SECTION
    if section.loose:
        return UNBONDED.format(names=_names(section.loose))
    unknown = [p.material for p in section.pieces if not _positive(moduli.get(p.material))]
    if unknown:
        return NO_MODULUS.format(names=_names(unknown))
    stack = [StackLayer(p.material, p.z1 - p.z0, p.z0, p.width, 0.0) for p in section.pieces]
    if soft := soft_interlayers(stack, moduli):
        return SOFT_LAYER.format(names=_names(soft))
    return ""


def _positive(v: float | None) -> bool:
    return v is not None and math.isfinite(float(v)) and float(v) > 0


def _per_moment(section: _Section, moduli: Mapping[str, float]) -> dict[int, float]:
    """층 → 굽힘 모멘트 1 N·mm당 그 층 아랫면의 응력[MPa](인장 +)."""
    e = {p.material: float(moduli[p.material]) for p in section.pieces}
    parts = [(p, e[p.material] * p.width * (p.z1 - p.z0)) for p in section.pieces]
    zn = sum(ea * 0.5 * (p.z0 + p.z1) for p, ea in parts) / sum(ea for _p, ea in parts)
    d = sum(ea * ((p.z1 - p.z0) ** 2 / 12.0 + (0.5 * (p.z0 + p.z1) - zn) ** 2) for p, ea in parts)
    out: dict[int, float] = {}
    for p in section.pieces:
        s = e[p.material] * (zn - p.z0) / d
        out[p.layer] = max(s, out.get(p.layer, s))
    return out


def beam_stress(geom: Geometry, moduli: Mapping[str, float]) -> BeamStress:
    """3점·4점굽힘 형상과 재료별 탄성계수[MPa] → 하중 1 N당 층별 최대 인장응력. 식을 쓸 수 없으면 까닭만 담는다."""
    if geom.jig.kind not in ("three_point", "four_point") or geom.flexure is None:
        return BeamStress(reason=NOT_BENDING)
    span = float(geom.flexure.span_mm)
    arm = span - float(geom.flexure.load_span_mm or 0.0)
    center = float(geom.span_offset_mm)
    left, right = _section(geom, center - _SIDE_EPS), _section(geom, center + _SIDE_EPS)
    if left != right:
        return BeamStress(reason=ON_EDGE)
    if reason := _refusal(left, moduli):
        return BeamStress(reason=reason)
    at_punch = {k: s * arm / 4.0 for k, s in _per_moment(left, moduli).items()}
    seen: dict[int, _Piece] = {}
    for p in left.pieces:
        seen.setdefault(p.layer, p)
    layers = tuple(LayerFactor(k, p.name, p.material, at_punch[k] if at_punch[k] > _TOL * abs(max(at_punch.values())) else None)
                   for k, p in seen.items())
    height = max(p.z1 for p in left.pieces) - min(p.z0 for p in left.pieces)
    return BeamStress(layers, "", span, height, _edge_note(geom, moduli, layers, span, arm, center))


def _edge_note(geom: Geometry, moduli: Mapping[str, float], layers: Sequence[LayerFactor], span: float, arm: float,
               center: float) -> str:
    """받침 사이 블록 모서리에서 응력이 누르개 자리보다 큰 층을 알리는 글. 모서리의 응력 집중은 넣지 않은 값이다."""
    known = {la.layer: la for la in layers if la.per_newton is not None}
    higher: list[tuple[float, float, str]] = []          # (표의 값의 몇 배, 누르개에서 거리, 층 이름)
    for x in sorted({e for b in geom.blocks for e in (b.x0, b.x1) if abs(e - center) < span / 2.0}):
        moment = min(arm / 4.0, (span / 2.0 - abs(x - center)) / 2.0)          # 하중 1 N당 [mm]
        for side in (x - _SIDE_EPS, x + _SIDE_EPS):
            section = _section(geom, side)
            if _refusal(section, moduli):
                continue
            for k, s in _per_moment(section, moduli).items():
                la = known.get(k)
                if la is not None and s * moment > la.per_newton * (1.0 + 1e-6):  # type: ignore[operator]
                    higher.append((s * moment / la.per_newton, abs(x - center), la.name))  # type: ignore[operator]
    if not higher:
        return ""
    ratio, distance, _name = max(higher)
    return EDGE_HIGHER.format(names=_names([name for *_x, name in higher]), distance=distance, ratio=ratio)


# ---------------------------------------------------------------- 하중을 넣은 값

def _meaning(chosen: int | None, layer: int, dropped: bool) -> str:
    if chosen is None:
        return AT_PEAK
    return STRENGTH if layer == chosen and dropped else AT_LEAST


def case_strength(case_id: str, beam: BeamStress, loads: Sequence[BreakLoad], *, chosen: int | None = None,
                  references: Mapping[str, tuple[float, float]] | None = None, gate_passed: bool = True,
                  averaged: bool = False, notes: Sequence[str] = ()) -> CaseStrength:
    """반복마다 첫 파손 하중을 넣은 층별 인장응력과 알림. `references` = 재료 → 참고값표의 인장강도 범위[MPa].
    `averaged` = `loads`가 평균 곡선에서 구한 하나(참고값)."""
    if beam.reason:
        return CaseStrength(case_id, tuple(loads), reason=beam.reason)
    tension = {la.layer for la in beam.layers if la.per_newton is not None}
    chosen = chosen if chosen in tension and not averaged else None
    dropped = any(ld.dropped for ld in loads)
    layers = []
    for la in beam.layers:
        k = la.per_newton
        values = () if k is None else tuple(ld.force_n * k for ld in loads)
        meaning = COMPRESSION if k is None else REFERENCE if averaged else _meaning(chosen, la.layer, dropped)
        layers.append(LayerStrength(la.layer, la.name, la.material, values, meaning, (references or {}).get(la.material)))
    out = CaseStrength(case_id, tuple(loads), tuple(layers), chosen, averaged=averaged)
    return CaseStrength(case_id, out.loads, out.layers, chosen, "", (*notes, *_notes(beam, out, gate_passed)), averaged)


def _notes(beam: BeamStress, case: CaseStrength, gate_passed: bool) -> list[str]:
    def of(loads: Sequence[BreakLoad]) -> str:
        return "모든 반복" if len(loads) == len(case.loads) > 1 else _names([ld.replicate for ld in loads])

    out = []
    if not gate_passed:
        out.append(GATE_MISSED)
    ratio = beam.span_mm / beam.thickness_mm
    if ratio < SPAN_RATIO_MIN:
        out.append(SHORT_SPAN.format(ratio=ratio, limit=SPAN_RATIO_MIN))
    if bent := [ld for ld in case.loads if ld.bend_ratio is not None and ld.bend_ratio < BEND_RATIO_MIN]:
        out.append(CURVE_BENDS.format(names=of(bent), ratio=100.0 * min(ld.bend_ratio for ld in bent)))  # type: ignore[type-var]
    if far := [ld for ld in case.loads if ld.displacement_mm > DEFLECTION_MAX * beam.span_mm]:
        out.append(LARGE_DEFLECTION.format(names=of(far), ratio=100.0 * max(ld.displacement_mm for ld in far) / beam.span_mm,
                                           limit=100.0 * DEFLECTION_MAX))
    if whole := [ld for ld in case.loads if not ld.dropped]:
        out.append(NO_DROP.format(names=of(whole)))
    if beam.edge_note:
        out.append(beam.edge_note)
    picked = case.layer(case.chosen)
    if picked is not None and picked.reference is not None and picked.mean is not None:
        lo, hi = picked.reference
        if not lo <= picked.mean <= hi:
            out.append(OUT_OF_RANGE.format(lo=lo, hi=hi))
    return out


def spread_text(mean: float, std: float | None) -> str:
    """평균 ± 표준편차(반복이 하나면 평균만). 평균을 세 자리까지 적고 표준편차는 같은 소수 자리로 맞춘다."""
    digits = max(0, 2 - math.floor(math.log10(mean))) if mean > 0 else 0
    return f"{mean:.{digits}f}" if std is None else f"{mean:.{digits}f} ± {std:.{digits}f}"


def stress_text(layer: LayerStrength) -> str:
    """표의 인장응력 칸. 압축인 층은 "-"."""
    return "-" if layer.mean is None else spread_text(layer.mean, layer.std)


def load_text(case: CaseStrength) -> str:
    """응력을 구한 하중: 반복 몇 개의 첫 파손 하중인지."""
    forces = [ld.force_n for ld in case.loads]
    if not forces:
        return ""
    text = f"{spread_text(float(np.mean(forces)), float(np.std(forces, ddof=1)) if len(forces) > 1 else None)} N"
    return f"평균 곡선의 최대 하중 {text}" if case.averaged else f"반복 시험 {len(forces)}개의 첫 파손 하중 {text}"


def bend_strength_csv(stages: Sequence[StageStrength]) -> str:
    """반복·층마다 한 줄. 층 번호는 PKG 층 표와 같다(1 = 맨 아래). 압축인 층과 평균 곡선의 참고값은 넣지 않는다."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_HEADER)
    for st in stages:
        for c in st.cases:
            for i, ld in enumerate(() if c.averaged else c.loads):
                for la in c.layers:
                    if la.stresses:
                        w.writerow((st.stage_id, c.case_id, ld.replicate, format(ld.force_n, ".9g"), la.layer + 1, la.material,
                                    format(la.stresses[i], ".9g"), _meaning(c.chosen, la.layer, ld.dropped)))
    return buf.getvalue()


def has_values(stages: Sequence[StageStrength]) -> bool:
    """CSV에 적을 값이 있는가."""
    return any(la.stresses for st in stages for c in st.cases if not c.averaged for la in c.layers)


__all__ = [
    "AT_LEAST", "AT_PEAK", "BEND_RATIO_MIN", "COMPRESSION", "CSV_HEADER", "DEFLECTION_MAX", "MEANING_KO", "REFERENCE",
    "SPAN_RATIO_MIN", "STRENGTH", "SURFACE_NOTE", "BeamStress", "BreakLoad", "CaseStrength", "LayerFactor", "LayerStrength",
    "StageStrength", "beam_stress", "bend_strength_csv", "case_strength", "has_values", "load_text", "spread_text", "stress_text",
]
