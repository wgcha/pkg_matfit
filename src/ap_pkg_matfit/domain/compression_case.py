"""압축 케이스의 순수 변환(계약 stage29-compression §6.1·§6.3·§7·§16.4): 재료 필드·케이스 하중 → 시편 재료 법칙·하중 계획,
컴파일 검사, Mock이 쓰는 해석식. 덱 작성기·Mock·연결 어댑터가 같은 함수를 쓴다.

재료 필드는 `plastic_erosion@1` 결과(`MaterialState.materials`)의 이름이다: e·pr·ro·sigy·etan과 경화식이면 hr_*.
해석식은 피팅 흐름 시험용이다(실제 해석과 값을 비교하지 않는다): 탄성 컴플라이언스 + 부피 일정 + 마찰 보정(Siebel).
가져온 상세 모델(C4)은 같은 부피·높이의 원기둥으로 보고(`compression_spec.equivalent_specimen`), 탄성계수는 파트 부피 가중 평균,
항복 응력·접선계수·경화식·밀도·푸아송비는 소성 값이 있는 연결 재료 중 부피가 가장 큰 재료(소성 대표 재료)의 값이다(`imported_law`,
계약 §7 끝). 실제 덱은 연결 재료마다 카드를 써서 대표 재료가 필요 없다.
하중 계획은 두 방식이다: 처방 속도(준정적, 위 평판이 같은 속도로 계속 내려옴)와 처음 속도(충격, 질량 m·닿는 속도 v₀의 위 평판이
시편을 누르며 느려지다 되튐 — Mock은 1자유도 m·ü = −F(δ)를 적분한다). 재료에 속도 항(필드 c·p, Cowper–Symonds, §17)이 있으면
충격 적분만 흐름 하중에 배율 β(ε̇)를 건다(준정적 곡선은 정적 값, 실제 준정적 덱도 static으로 풀어 C·P가 없다).
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from .compression_spec import (
    MAX_REDUCTION, CompressionAssembly, ImportedModel, elastic_length, equivalent_specimen, min_edge_mm, volume,
)
from .errors import ErrorCode, Issue, MatfitError
from .hardening import RATE_FIELDS, HardeningLaw, law_from_fields, rate_factor
from .hashing import OMIT_DEFAULT

LoadKind = Literal["prescribed_velocity", "initial_velocity"]     # = `tests.LoadSpec.kind`
PRESCRIBED, INITIAL = "prescribed_velocity", "initial_velocity"

GPU_NOTE = "GPU로 푼 압축 결과는 아직 LS-DYNA와 맞춰 보지 않았습니다(확인 전)"
LARGE_REDUCTION = 0.5          # 이보다 많이 누르면 옆면이 평판에 접혀 닿기 시작한다
QUASI_STATIC_PERIODS = 50.0    # 누르는 시간 ≥ 시편 첫 떨림 주기 × 이 값
TSSFAC = 0.9                   # *CONTROL_TIMESTEP TSSFAC(덱과 같은 값)
MAX_STEPS = 5e6                # 어림 계산 단계 수 경고 한도
SAMPLES = 101                  # Mock 곡선 점 수(준정적 F–δ)
IMPACT_SAMPLES = 1001          # Mock 곡선 점 수(충격 F–t, 종료 시간까지 등간격)


@dataclass(frozen=True, slots=True)
class CompressionLaw:
    """시편 재료(탄소성). `hardening`이 있으면 흐름 응력은 경화식, 없으면 이선형(σy + E·Et/(E − Et)·εp).
    `rate_c`·`rate_p`: Cowper–Symonds 속도 항 C 1/s·p(0 = 속도 항 없음, `rated`). payload에 싣지 않는다(Mock은 재료 필드에서
    다시 읽는다)."""
    e_mpa: float
    nu: float
    rho: float
    sigma_y: float
    etan: float = 0.0
    hardening: HardeningLaw | None = None
    rate_c: float = 0.0
    rate_p: float = 0.0

    @property
    def rated(self) -> bool:
        return self.rate_c > 0.0 and self.rate_p > 0.0

    def flow_stress(self, eps_p: np.ndarray) -> np.ndarray:
        e = np.maximum(np.asarray(eps_p, dtype=float), 0.0)
        if self.hardening is not None:
            return self.hardening.stress(e)
        return self.sigma_y + self.e_mpa * self.etan / (self.e_mpa - self.etan) * e


@dataclass(frozen=True, slots=True)
class CompressionLoad:
    """케이스 하중: 위 평판 속도 mm/s(−z로 내려온다), 종료 시간 s, 위 평판 질량 t(None = 강 밀도), DT2MS s(None = 쓰지 않음),
    방식 `kind`(처방 속도 = 준정적, 처음 속도 = 충격: 속도는 닿는 순간의 값이고 질량이 반드시 있다). 기본 방식이면 저장·해시에서
    빠져 준정적 payload·덱 메타가 C1 그대로다."""
    velocity_mm_s: float
    end_time_s: float
    mass_t: float | None = None
    dt2ms_s: float | None = None
    kind: LoadKind = field(default="prescribed_velocity", metadata={OMIT_DEFAULT: True})

    @property
    def end_mm(self) -> float:
        """끝 변위(처방 속도가 처음부터 끝까지 같다). 처음 속도 방식에서는 뜻이 없어 쓰지 않는다(위 평판이 느려진다)."""
        return self.velocity_mm_s * self.end_time_s


def law_of(fields: Mapping[str, float]) -> CompressionLaw:
    """시편 재료 필드 → 법칙. 탄성 값·항복 응력(경화식이 없을 때)이 없으면 INVALID_INPUT(시편 설계 탭에서 넣으라는 글).
    경화식(hr_*)이 있으면 항복 응력은 경화식의 εp = 0 값이다(덱 카드와 같은 규칙). 속도 항 필드 c·p는 충격(dynamic)으로 푼
    재료에만 있다(`plastic_erosion.resolve`)."""
    try:
        hardening = law_from_fields(fields)
    except ValueError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"압축 시편 재료의 경화식 값을 읽을 수 없습니다: {e}") from e
    need = (("e", "탄성계수"), ("pr", "푸아송비"), ("ro", "밀도"), *((("sigy", "항복 응력"),) if hardening is None else ()))
    missing = [what for name, what in need if name not in fields]
    if missing:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"압축 시편 재료의 {'·'.join(missing)} 값이 없습니다 — 시편 설계 탭에서 넣으세요")
    sigma_y = hardening.initial_yield() if hardening is not None else float(fields["sigy"])
    c, p = (float(fields.get(field, 0.0)) for _param, field in RATE_FIELDS)
    return CompressionLaw(float(fields["e"]), float(fields["pr"]), float(fields["ro"]), sigma_y,
                          float(fields.get("etan", 0.0)), hardening, c, p)


NO_LINK_MSG = "가져온 모델에 연결한 재료가 없습니다 — PKG 쪽에서 맞출 재료를 연결하세요"
NO_PLASTIC_MSG = ("가져온 모델에 연결한 재료 가운데 항복 응력 값이 있는 재료가 없습니다 — 시험용 가상 솔버는 소성 재료가 하나 "
                  "이상 있어야 곡선을 만듭니다. 시편 설계 탭에서 맞출 재료에 항복 응력을 넣으세요")


def is_plastic(fields: Mapping[str, float]) -> bool:
    """재료 필드에 소성 값(항복 응력 sigy 또는 경화식 hr_*)이 있는가. 없으면 덱은 탄성 카드를 쓴다."""
    return "sigy" in fields or any(k.startswith("hr_") for k in fields)


def laws_of(asm: CompressionAssembly, materials: Mapping[str, Mapping[str, float]], *,
            elastic_ok: bool = False) -> CompressionLaw:
    """{재료 이름: 필드}에서 이 시편의 재료. 가져온 모델은 등가 재료(`imported_law`, `elastic_ok`도 거기로)."""
    if asm.imported is not None:
        return imported_law(asm.imported, materials, elastic_ok=elastic_ok)
    if asm.specimen is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "압축 시편 정보가 없습니다")
    return law_of(materials.get(asm.specimen.material, {}))


def imported_law(model: ImportedModel, materials: Mapping[str, Mapping[str, float]], *,
                 elastic_ok: bool = False) -> CompressionLaw:
    """가져온 모델의 등가 재료(계약 §7 끝, Mock·하중 검사용): 탄성계수 = 파트 부피 가중 평균(연결 파트는 그 재료의 e, 원본 카드를
    그대로 쓰는 파트는 원본 탄성계수 `keep_e`), 나머지(항복 응력·접선계수·경화식·밀도·푸아송비)는 소성 값(`is_plastic`)이 있는
    연결 재료 중 부피가 가장 큰 재료(소성 대표 재료)의 값. 부피가 더 큰 연결 재료가 탄성뿐이어도(기판 탄성 + 솔더 소성) 소성 재료를
    고른다. 연결 재료가 없으면 `NO_LINK_MSG`, 연결 재료의 탄성계수가 없으면 INVALID_INPUT. 소성 연결 재료가 하나도 없으면
    `NO_PLASTIC_MSG`(Mock은 흐름 응력이 있어야 곡선을 만든다) — `elastic_ok`이면 대신 탄성만의 등가 재료(항복 응력 무한대, 밀도·
    푸아송비는 부피가 가장 큰 연결 재료)를 돌려준다. LS-DYNA 컴파일의 하중 계획 검사가 쓴다(덱은 연결 재료마다 카드를 써서 대표
    재료가 필요 없다)."""
    linked = sorted({p.material for p in model.parts if p.material})
    if not linked:
        raise MatfitError(ErrorCode.INVALID_INPUT, NO_LINK_MSG)
    plastic = [name for name in linked if is_plastic(materials.get(name, {}))]
    if not plastic and not elastic_ok:
        raise MatfitError(ErrorCode.INVALID_INPUT, NO_PLASTIC_MSG)
    main = model.dominant_material(plastic or None)
    fields = materials.get(main, {})
    try:
        base = law_of(fields if plastic else {**fields, "sigy": math.inf})
    except MatfitError as e:
        raise MatfitError(e.code, f"가져온 모델의 재료 {main}: {e.message}") from e
    num = vol = 0.0
    for p in model.parts:
        v = abs(float(p.volume_mm3))
        if p.material:
            fields = materials.get(p.material, {})
            if "e" not in fields:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"가져온 모델의 재료 {p.material}에 탄성계수 값이 없습니다 — "
                                                           "시편 설계 탭에서 넣으세요")
            e = float(fields["e"])
        else:
            e = float(p.keep_e)
        num += v * e
        vol += v
    return dataclasses.replace(base, e_mpa=num / vol)


def check_laws(asm: CompressionAssembly, materials: Mapping[str, Mapping[str, float]]) -> None:
    """덱·Mock이 파일을 쓰기 전에 재료 값이 성립하는지 본다(NUMERICAL_FAILURE, `require_valid`). 압축 시편은 그 재료, 가져온 모델은
    연결 재료 가운데 소성 값(`is_plastic`)이 있는 재료마다 — 실제 덱은 재료마다 카드를 쓰기 때문이다."""
    if asm.imported is None:
        require_valid(laws_of(asm, materials))
        return
    for name in sorted({p.material for p in asm.imported.parts if p.material}):
        fields = materials.get(name, {})
        if is_plastic(fields):
            require_valid(law_of(fields))


def require_valid(law: CompressionLaw) -> None:
    """이 재료 값으로 곡선을 풀 수 없으면 NUMERICAL_FAILURE(탐색이 나쁜 후보로 처리한다): 접선계수 ≥ 탄성계수."""
    if law.hardening is None and not law.etan < law.e_mpa:
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, f"접선계수 Etan({law.etan:g} MPa)이 탄성계수({law.e_mpa:g} MPa)보다 "
                                                       "작아야 합니다")


MASS_REQUIRED_MSG = "충격 압축에는 위 평판 질량이 필요합니다 — 케이스별 하중의 질량 [g]에 넣으세요"
MASS_KEY = "mass"   # 케이스 하중의 위 평판 질량 t(D15). 준정적은 비우면 강 밀도, 충격은 필수(두 시험 플러그인이 나눠 쓴다)


def platen_mass(load: Mapping[str, float]) -> float | None:
    """케이스 하중의 위 평판 질량 t(없으면 None)."""
    v = load.get(MASS_KEY)
    return None if v is None else float(v)


def load_of(velocity: float, end_time: float, mass: float | None = None, dt2ms: float | None = None,
            kind: LoadKind = "prescribed_velocity") -> CompressionLoad:
    """케이스에 저장한 속도 mm/s·종료 시간 s·위 평판 질량 t → 하중 계획. 처음 속도 방식은 질량이 없으면 INVALID_INPUT."""
    if kind not in (PRESCRIBED, INITIAL):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"하중 방식은 처방 속도·처음 속도 중 하나여야 합니다(넣은 값 {kind!r})")
    if kind == INITIAL and mass is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, MASS_REQUIRED_MSG)
    for what, value, unit in (("속도는", velocity, "mm/s"), ("종료 시간은", end_time, "s"),
                              *((("위 평판 질량은", mass, "t"),) if mass is not None else ())):
        if not (math.isfinite(value) and value > 0):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{what} 0보다 커야 합니다(넣은 값 {value:g} {unit})")
    return CompressionLoad(float(velocity), float(end_time), None if mass is None else float(mass),
                           None if dt2ms is None else float(dt2ms), kind)


def platen_density(asm: CompressionAssembly, mass_t: float | None, steel: float) -> float:
    """위 평판 *MAT_RIGID 밀도 t/mm³ = 질량 / 위 평판 부피. 질량이 없으면 `steel`(강 밀도)."""
    return float(steel) if mass_t is None else float(mass_t) / asm.platen_volume_mm3


# ---------------------------------------------------------------- 컴파일 검사

FOLD_MSG = "옆면이 평판에 접혀 닿기 시작합니다 — 결과는 확인 전입니다"


def _issue(path: str, msg: str, severity: str = "error") -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg, severity)  # type: ignore[arg-type]


def wave_time(asm: CompressionAssembly, law: CompressionLaw) -> float:
    """시편 첫 떨림 주기 T1 = 4H·√(ρ/E) [s]."""
    return 4.0 * float(asm.height_mm) * math.sqrt(law.rho / law.e_mpa)


def element_time(asm: CompressionAssembly, law: CompressionLaw) -> float:
    """시편 요소 시간 간격 어림 [s] = 가장 짧은 변 · √(ρ/E). 가장 짧은 변은 `min_edge_mm`(원기둥·원뿔대는 O-그리드 중심 칸이라
    요소 크기의 약 0.45배, 직육면체는 세 변 L/ceil(L/크기) 중 작은 것)."""
    size = float(asm.jig.mesh.size_mm)
    if asm.specimen is not None:
        edge = min_edge_mm(asm.specimen, size)
    else:                                   # 가져온 모델: 원본 메쉬의 가장 짧은 변(모르면 평판 요소 크기)
        edge = (asm.imported.min_edge_mm if asm.imported is not None else 0.0) or size
    return edge * math.sqrt(law.rho / law.e_mpa)


def estimate_steps(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad) -> float:
    """어림 계산 단계 수 = t_end / Δt, Δt = TSSFAC·max(시편 요소 시간 간격(`element_time`), |DT2MS|)."""
    dt = element_time(asm, law)
    if load.dt2ms_s:
        dt = max(dt, abs(load.dt2ms_s))
    return load.end_time_s / (TSSFAC * dt)


def _steps_issue(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad) -> list[Issue]:
    steps = estimate_steps(asm, law, load)
    if steps <= MAX_STEPS:
        return []
    return [_issue("load.dt2ms", f"계산 단계가 너무 많습니다(어림 {steps:,.0f}회) — 속도를 높이거나 시간 간격 늘리기"
                                 "(DT2MS)를 쓰세요", "warning")]


def load_issues(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad) -> tuple[Issue, ...]:
    """하중 계획의 오류·경고. 처음 속도(충격)는 `impact_issues`(계약 §16.4). 처방 속도(준정적, §6.3): 끝 변위 > 0.7 H 오류,
    > 0.5 H 경고, 준정적이 아님 경고, 계산 단계가 너무 많음 경고."""
    if load.kind == INITIAL:
        return impact_issues(asm, law, load)
    out: list[Issue] = []
    h, end = float(asm.height_mm), load.end_mm
    if end > MAX_REDUCTION * h:
        out.append(_issue("load.end_time", f"끝 변위가 시편 높이의 {MAX_REDUCTION:.0%}를 넘습니다(끝 변위 {end:.4g} mm, 높이 "
                                           f"{h:g} mm) — 데이터 끝을 줄이거나 높은 시편을 쓰세요"))
    elif end > LARGE_REDUCTION * h:
        out.append(_issue("load.end_time", FOLD_MSG, "warning"))
    if load.end_time_s < QUASI_STATIC_PERIODS * wave_time(asm, law):
        out.append(_issue("load.velocity", f"누르는 시간이 시편이 떨리는 주기의 {QUASI_STATIC_PERIODS:g}배보다 짧아 관성 하중이 "
                                           "섞입니다 — 속도를 낮추세요", "warning"))
    out += _steps_issue(asm, law, load)
    return tuple(out)


def impact_issues(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad) -> tuple[Issue, ...]:
    """충격 하중 계획의 오류·경고(계약 §16.4, `impact_estimate`로 어림): 많이 눌림 > 0.7 H 오류·> 0.5 H 경고(`load.mass`),
    종료 시간이 하중이 끝나는 어림 시간보다 짧음 경고(`load.end_time`), 계산 단계 수 경고, 시편에 질량을 더함(DT2MS < 0이고
    |DT2MS| > 시편 요소 시간 간격) 경고(`load.dt2ms`). 준정적 검사(누르는 시간 ≥ 떨림 주기 × 50)는 걸지 않는다."""
    out: list[Issue] = []
    h = float(asm.height_mm)
    d_max, t_sep = impact_estimate(asm, law, load)
    if d_max > MAX_REDUCTION * h:          # 이때 떨어지는 시각은 뜻이 없어 펄스 잘림은 보지 않는다
        out.append(_issue("load.mass", f"충격 에너지가 커서 시편이 높이의 {MAX_REDUCTION:.0%}보다 많이 눌립니다(어림 {d_max:.4g} mm, "
                                       f"높이 {h:g} mm) — 질량이나 속도를 줄이세요"))
    else:
        if d_max > LARGE_REDUCTION * h:
            out.append(_issue("load.mass", FOLD_MSG, "warning"))
        if math.isfinite(t_sep) and load.end_time_s < t_sep:
            out.append(_issue("load.end_time", f"종료 시간이 하중이 끝나는 어림 시간({t_sep:.3g} s)보다 짧아 펄스가 잘립니다 — "
                                               "종료 시간을 늘리세요", "warning"))
    out += _steps_issue(asm, law, load)
    if load.dt2ms_s is not None and load.dt2ms_s < 0 and abs(load.dt2ms_s) > element_time(asm, law):
        out.append(_issue("load.dt2ms", "충격 시험에서 시편에 질량을 더하면(mass scaling) 하중이 바뀝니다 — Time step을 비우거나 "
                                        "줄이세요", "warning"))
    return tuple(out)


# ---------------------------------------------------------------- Mock 해석식

def _specimen(asm: CompressionAssembly):  # noqa: ANN202 - CompressionSpecimen
    """해석식의 시편: 압축 시편 그대로, 가져온 모델은 같은 부피·높이의 원기둥(`equivalent_specimen`)."""
    return equivalent_specimen(asm)


def resistance(asm: CompressionAssembly, law: CompressionLaw, delta: np.ndarray) -> np.ndarray:
    """위 평판이 δ mm 내려왔을 때 아래 평판 하중 F N(누르는 동안). F = min(k·δ, σf(εp)·A·f):
    k = E / ∫dz/A(z), 참변형률 ε = ln(H / (H − δ)), εp = max(0, ε − σy/E), 현재 단면 A = V / (H − δ),
    마찰 보정 f = 1 + μ·d / (3(H − δ)), d = √(4A/π), μ = 정지 마찰. 모양 차이는 V·A(z)로만 들어간다.
    준정적 곡선(`curve_of`)과 충격 적분(`impact_history`)이 같이 쓴다."""
    delta = np.asarray(delta, dtype=float)
    return np.minimum(law.e_mpa / elastic_length(_specimen(asm)) * delta, flow_load(asm, law, delta))


def flow_load(asm: CompressionAssembly, law: CompressionLaw, delta: np.ndarray) -> np.ndarray:
    """`resistance`의 소성 갈래 σf(εp)·A·f N(정적 값, 속도 항 배율 없음)."""
    spec = _specimen(asm)
    h = float(asm.height_mm)
    delta = np.asarray(delta, dtype=float)
    left = h - delta
    eps_p = np.maximum(np.log(h / left) - law.sigma_y / law.e_mpa, 0.0)
    area = volume(spec) / left
    friction = 1.0 + float(asm.jig.friction_static) * np.sqrt(4.0 * area / math.pi) / (3.0 * left)
    return law.flow_stress(eps_p) * area * friction


def curve_of(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad,
             samples: int = SAMPLES) -> tuple[np.ndarray, np.ndarray]:
    """준정적(처방 속도) 곡선 (위 평판 변위 δ mm, 아래 평판 하중 F N) = (δ, `resistance`(δ)).
    δ는 0 ~ 끝 변위를 제곱 간격으로 나눈다(탄성 구간이 끝 변위의 몇 %뿐이라 같은 간격이면 처음 기울기를 잴 수 없다).
    속도 항(`law.rated`)은 쓰지 않는다(준정적 = 정적 값)."""
    _specimen(asm)
    if load.kind != PRESCRIBED:
        raise MatfitError(ErrorCode.INVALID_INPUT, "처음 속도(충격) 하중의 곡선은 impact_history로 구합니다")
    require_valid(law)
    h, end = float(asm.height_mm), load.end_mm
    if not 0.0 < end < h:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"끝 변위 {end:.4g} mm는 0보다 크고 시편 높이 {h:g} mm보다 작아야 합니다")
    delta = end * np.linspace(0.0, 1.0, int(samples)) ** 2     # 앞쪽에 촘촘히: 짧은 탄성 구간에도 처음 기울기를 읽을 점이 있게
    return delta, resistance(asm, law, delta)


# ---------------------------------------------------------------- 충격(1자유도, 계약 §16.4)

IMPACT_STEPS = 4000            # 적분 간격 ≤ 적분 시간 / 이 값
YIELD_STEPS = 20               # 적분 간격 ≤ 탄성 올라감 시간(처음 항복까지) / 이 값
MAX_IMPACT_STEPS = 200_000     # 적분 걸음 상한(아주 빠르고 단단한 값에서도 한 번이 수십 ms 안에)
TABLE_POINTS = 8192            # 누름 저항 표의 점 수(0 ~ ESTIMATE_REACH·H)
ESTIMATE_REACH = 0.95          # 어림 적분이 보는 가장 큰 압하(높이의 몫). 그보다 더 눌리면 거기서 멈춘다
TOO_DEEP_MSG = (f"시편이 높이의 {MAX_REDUCTION:.0%}보다 많이 눌렸습니다 — 이 재료 값으로는 충격 에너지를 다 받지 못합니다")


@dataclass(frozen=True, eq=False, slots=True)
class ImpactHistory:
    """충격 적분 결과: 시각 s, 아래 평판 하중 N, 위 평판이 내려온 거리 δ mm(되튀면 줄어든다). `separated_s` = 위 평판이 시편에서
    떨어진 시각(적분 시간 안에 떨어지지 않았으면 None = 펄스가 잘림)."""
    time: np.ndarray
    force: np.ndarray
    delta: np.ndarray
    separated_s: float | None

    @property
    def pulse_incomplete(self) -> bool:
        return self.separated_s is None

    @property
    def delta_max(self) -> float:
        return float(self.delta.max())

    def loading(self) -> tuple[np.ndarray, np.ndarray]:
        """누르는 구간(δ가 가장 클 때까지)의 (δ, F)."""
        last = int(np.argmax(self.delta)) + 1
        return self.delta[:last], self.force[:last]


def _impact_values(asm: CompressionAssembly, law: CompressionLaw,
                   load: CompressionLoad) -> tuple[float, float, float, float]:
    """(질량 t, 처음 속도 mm/s, 탄성 강성 N/mm, 처음 항복 하중 N). 처음 속도 하중이 아니면 INVALID_INPUT."""
    spec = _specimen(asm)
    if load.kind != INITIAL or load.mass_t is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, MASS_REQUIRED_MSG if load.kind == INITIAL else
                          "처방 속도(준정적) 하중은 curve_of로 구합니다")
    require_valid(law)
    h = float(asm.height_mm)
    area = volume(spec) / h                                    # `resistance`의 소성 갈래 δ → 0
    f_y = float(law.flow_stress(np.zeros(1))[0]) * area * (
        1.0 + float(asm.jig.friction_static) * math.sqrt(4.0 * area / math.pi) / (3.0 * h))
    return float(load.mass_t), float(load.velocity_mm_s), law.e_mpa / elastic_length(spec), f_y


def _integrate(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad, t_stop: float,
               until_separation: bool) -> tuple[ImpactHistory, bool]:
    """m·ü = −F, 처음 u = 0·u̇ = v₀. 속도를 먼저 고치는 반암시 오일러, 고정 간격 Δt = min(t_y / 20, t_stop / 4000),
    t_y = F_y / (k·v₀). 누름(u̇ > 0) F = `resistance`(표를 선형 보간), 되돌기(u̇가 처음 0 이하가 된 뒤)
    F = max(0, F_max − k_u·(δ_max − δ)), k_u = k·(H / (H − δ_max))²(원기둥·직육면체는 눌려 짧고 굵어진 시편의 E·A_now/(H − δ_max)),
    F가 0이 되면 떨어짐(그 뒤 0, 다시 닿지 않음 — 중력 없음). 반환 (결과, δ가 ESTIMATE_REACH·H를 넘어 멈췄는가).
    속도 항(`law.rated`)이 있으면 누름 F = min(k·u, β(ε̇)·`flow_load`(u)), ε̇ = u̇ / (H − u)(위 평판 속도로 본 시편의
    참변형률 속도), β = `rate_factor`. 없으면 위의 표 그대로(C1b와 같은 연산)."""
    m, v0, k, f_y = _impact_values(asm, law, load)
    h = float(asm.height_mm)
    dt = min(f_y / (k * v0) / YIELD_STEPS, t_stop / IMPACT_STEPS)
    steps = min(math.ceil(t_stop / dt - 1e-9), MAX_IMPACT_STEPS)
    dt = t_stop / steps
    reach = ESTIMATE_REACH * h
    cell = reach / (TABLE_POINTS - 1)
    grid = np.linspace(0.0, reach, TABLE_POINTS)
    rated = law.rated
    table = (flow_load(asm, law, grid) if rated else resistance(asm, law, grid)).tolist()
    c, p = law.rate_c, law.rate_p
    times, forces, moved = [0.0], [0.0], [0.0]
    u, v, f = 0.0, v0, 0.0
    back, separated, deep = False, None, False
    d_max = f_max = k_u = 0.0
    for i in range(1, steps + 1):
        v -= f / m * dt
        u_prev, u = u, u + v * dt
        if not back and v <= 0.0:
            back, d_max, f_max = True, u_prev, f
            k_u = k * (h / (h - d_max)) ** 2
        if separated is not None:
            f = 0.0
        elif back:
            f = max(0.0, f_max - k_u * (d_max - u))
            if f == 0.0:
                separated = i * dt
        elif u >= reach:
            deep = True
        else:
            x = u / cell
            j = min(int(x), TABLE_POINTS - 2)
            f = table[j] + (table[j + 1] - table[j]) * (x - j)
            if rated:                                   # 표 = 정적 흐름 하중: 속도 배율을 건 뒤 탄성 선과 견준다
                f = min(k * u, rate_factor(v / (h - u), c, p) * f)
        times.append(i * dt)
        forces.append(f)
        moved.append(u)
        if deep or (until_separation and separated is not None):
            break
    hist = ImpactHistory(np.array(times), np.array(forces), np.array(moved), separated)
    return hist, deep


def impact_history(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad,
                   t_stop: float) -> ImpactHistory:
    """0 ~ `t_stop` s의 충격 적분(Mock이 쓴다). 시편이 높이의 70 %보다 많이 눌리면 NUMERICAL_FAILURE(탐색 중 무른 후보를 나쁜
    후보로 돌린다, `require_valid`와 같은 길)."""
    if not (math.isfinite(t_stop) and t_stop > 0):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"종료 시간은 0보다 커야 합니다(넣은 값 {t_stop!r} s)")
    hist, deep = _integrate(asm, law, load, float(t_stop), until_separation=False)
    if deep or hist.delta_max > MAX_REDUCTION * float(asm.height_mm):
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, TOO_DEEP_MSG)
    return hist


def impact_estimate(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad) -> tuple[float, float]:
    """(가장 많이 눌린 δ_max mm, 위 평판이 떨어지는 시각 s): 떨어질 때까지 적분한다(상한 2·m·v₀/F_y + π·√(m/k)).
    높이의 95 %를 넘게 눌리면 거기서 멈추고 (그 δ, inf)."""
    m, v0, k, f_y = _impact_values(asm, law, load)
    hist, deep = _integrate(asm, law, load, 2.0 * m * v0 / f_y + math.pi * math.sqrt(m / k), until_separation=True)
    t_sep = math.inf if deep or hist.separated_s is None else hist.separated_s
    return hist.delta_max, t_sep


__all__ = ["FOLD_MSG", "GPU_NOTE", "IMPACT_SAMPLES", "INITIAL", "LARGE_REDUCTION", "MASS_KEY", "MASS_REQUIRED_MSG", "MAX_STEPS",
           "NO_LINK_MSG", "NO_PLASTIC_MSG", "PRESCRIBED", "QUASI_STATIC_PERIODS", "SAMPLES", "TOO_DEEP_MSG",
           "CompressionLaw", "CompressionLoad", "ImpactHistory", "LoadKind", "check_laws", "curve_of", "element_time",
           "estimate_steps", "flow_load", "impact_estimate", "impact_history", "impact_issues", "imported_law", "is_plastic",
           "law_of", "laws_of", "load_issues", "load_of", "platen_density", "platen_mass", "require_valid", "resistance",
           "wave_time"]
