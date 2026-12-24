"""압축 케이스의 순수 변환(계약 stage29-compression §6.1·§6.3·§7): 재료 필드·케이스 하중 → 시편 재료 법칙·하중 계획, 컴파일 검사,
Mock이 쓰는 하중–변위 해석식. 덱 작성기·Mock·연결 어댑터가 같은 함수를 쓴다.

재료 필드는 `plastic_erosion@1` 결과(`MaterialState.materials`)의 이름이다: e·pr·ro·sigy·etan과 경화식이면 hr_*.
해석식은 피팅 흐름 시험용이다(실제 해석과 값을 비교하지 않는다): 탄성 컴플라이언스 + 부피 일정 + 마찰 보정(Siebel).
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from .compression_spec import MAX_REDUCTION, CompressionAssembly, elastic_length, min_edge_mm, volume
from .errors import ErrorCode, Issue, MatfitError
from .hardening import HardeningLaw, law_from_fields

GPU_NOTE = "GPU로 푼 압축 결과는 아직 LS-DYNA와 맞춰 보지 않았습니다(확인 전)"
LARGE_REDUCTION = 0.5          # 이보다 많이 누르면 옆면이 평판에 접혀 닿기 시작한다
QUASI_STATIC_PERIODS = 50.0    # 누르는 시간 ≥ 시편 첫 떨림 주기 × 이 값
TSSFAC = 0.9                   # *CONTROL_TIMESTEP TSSFAC(덱과 같은 값)
MAX_STEPS = 5e6                # 어림 계산 단계 수 경고 한도
SAMPLES = 101                  # Mock 곡선 점 수


@dataclass(frozen=True, slots=True)
class CompressionLaw:
    """시편 재료(탄소성). `hardening`이 있으면 흐름 응력은 경화식, 없으면 이선형(σy + E·Et/(E − Et)·εp)."""
    e_mpa: float
    nu: float
    rho: float
    sigma_y: float
    etan: float = 0.0
    hardening: HardeningLaw | None = None

    def flow_stress(self, eps_p: np.ndarray) -> np.ndarray:
        e = np.maximum(np.asarray(eps_p, dtype=float), 0.0)
        if self.hardening is not None:
            return self.hardening.stress(e)
        return self.sigma_y + self.e_mpa * self.etan / (self.e_mpa - self.etan) * e


@dataclass(frozen=True, slots=True)
class CompressionLoad:
    """케이스 하중: 위 평판 속도 mm/s(−z로 내려온다), 종료 시간 s, 위 평판 질량 t(None = 강 밀도), DT2MS s(None = 쓰지 않음)."""
    velocity_mm_s: float
    end_time_s: float
    mass_t: float | None = None
    dt2ms_s: float | None = None

    @property
    def end_mm(self) -> float:
        """끝 변위(처방 속도가 처음부터 끝까지 같다)."""
        return self.velocity_mm_s * self.end_time_s


def law_of(fields: Mapping[str, float]) -> CompressionLaw:
    """시편 재료 필드 → 법칙. 탄성 값·항복 응력(경화식이 없을 때)이 없으면 INVALID_INPUT(시편 설계 탭에서 넣으라는 글).
    경화식(hr_*)이 있으면 항복 응력은 경화식의 εp = 0 값이다(덱 카드와 같은 규칙)."""
    try:
        hardening = law_from_fields(fields)
    except ValueError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"압축 시편 재료의 경화식 값을 읽을 수 없습니다: {e}") from e
    need = (("e", "탄성계수"), ("pr", "푸아송비"), ("ro", "밀도"), *((("sigy", "항복 응력"),) if hardening is None else ()))
    missing = [what for name, what in need if name not in fields]
    if missing:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"압축 시편 재료의 {'·'.join(missing)} 값이 없습니다 — 시편 설계 탭에서 넣으세요")
    sigma_y = hardening.initial_yield() if hardening is not None else float(fields["sigy"])
    return CompressionLaw(float(fields["e"]), float(fields["pr"]), float(fields["ro"]), sigma_y,
                          float(fields.get("etan", 0.0)), hardening)


def laws_of(asm: CompressionAssembly, materials: Mapping[str, Mapping[str, float]]) -> CompressionLaw:
    """{재료 이름: 필드}에서 이 시편의 재료."""
    if asm.specimen is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 모델의 압축 재료는 아직 읽을 수 없습니다")
    return law_of(materials.get(asm.specimen.material, {}))


def require_valid(law: CompressionLaw) -> None:
    """이 재료 값으로 곡선을 풀 수 없으면 NUMERICAL_FAILURE(탐색이 나쁜 후보로 처리한다): 접선계수 ≥ 탄성계수."""
    if law.hardening is None and not law.etan < law.e_mpa:
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, f"접선계수 Etan({law.etan:g} MPa)이 탄성계수({law.e_mpa:g} MPa)보다 "
                                                       "작아야 합니다")


def load_of(velocity: float, end_time: float, mass: float | None = None, dt2ms: float | None = None) -> CompressionLoad:
    """케이스에 저장한 속도 mm/s·종료 시간 s·위 평판 질량 t → 하중 계획."""
    for what, value, unit in (("속도는", velocity, "mm/s"), ("종료 시간은", end_time, "s"),
                              *((("위 평판 질량은", mass, "t"),) if mass is not None else ())):
        if not (math.isfinite(value) and value > 0):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{what} 0보다 커야 합니다(넣은 값 {value:g} {unit})")
    return CompressionLoad(float(velocity), float(end_time), None if mass is None else float(mass),
                           None if dt2ms is None else float(dt2ms))


def platen_density(asm: CompressionAssembly, mass_t: float | None, steel: float) -> float:
    """위 평판 *MAT_RIGID 밀도 t/mm³ = 질량 / 위 평판 부피. 질량이 없으면 `steel`(강 밀도)."""
    return float(steel) if mass_t is None else float(mass_t) / asm.platen_volume_mm3


# ---------------------------------------------------------------- 컴파일 검사

def _issue(path: str, msg: str, severity: str = "error") -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg, severity)  # type: ignore[arg-type]


def wave_time(asm: CompressionAssembly, law: CompressionLaw) -> float:
    """시편 첫 떨림 주기 T1 = 4H·√(ρ/E) [s]."""
    return 4.0 * float(asm.height_mm) * math.sqrt(law.rho / law.e_mpa)


def estimate_steps(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad) -> float:
    """어림 계산 단계 수 = t_end / Δt, Δt = TSSFAC·max(가장 짧은 변·√(ρ/E), |DT2MS|). 가장 짧은 변은 `min_edge_mm`
    (원기둥·원뿔대는 O-그리드 중심 칸이라 요소 크기의 약 0.45배, 직육면체는 요소 크기)."""
    size = float(asm.jig.mesh.size_mm)
    edge = size if asm.specimen is None else min_edge_mm(asm.specimen, size)
    dt = edge * math.sqrt(law.rho / law.e_mpa)
    if load.dt2ms_s:
        dt = max(dt, abs(load.dt2ms_s))
    return load.end_time_s / (TSSFAC * dt)


def load_issues(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad) -> tuple[Issue, ...]:
    """하중 계획의 오류·경고(계약 §6.3): 끝 변위 > 0.7 H 오류, > 0.5 H 경고, 준정적이 아님 경고, 계산 단계가 너무 많음 경고."""
    out: list[Issue] = []
    h, end = float(asm.height_mm), load.end_mm
    if end > MAX_REDUCTION * h:
        out.append(_issue("load.end_time", f"끝 변위가 시편 높이의 {MAX_REDUCTION:.0%}를 넘습니다(끝 변위 {end:.4g} mm, 높이 "
                                           f"{h:g} mm) — 데이터 끝을 줄이거나 높은 시편을 쓰세요"))
    elif end > LARGE_REDUCTION * h:
        out.append(_issue("load.end_time", "옆면이 평판에 접혀 닿기 시작합니다 — 결과는 확인 전입니다", "warning"))
    if load.end_time_s < QUASI_STATIC_PERIODS * wave_time(asm, law):
        out.append(_issue("load.velocity", f"누르는 시간이 시편이 떨리는 주기의 {QUASI_STATIC_PERIODS:g}배보다 짧아 관성 하중이 "
                                           "섞입니다 — 속도를 낮추세요", "warning"))
    steps = estimate_steps(asm, law, load)
    if steps > MAX_STEPS:
        out.append(_issue("load.dt2ms", f"계산 단계가 너무 많습니다(어림 {steps:,.0f}회) — 속도를 높이거나 시간 간격 늘리기"
                                        "(DT2MS)를 쓰세요", "warning"))
    return tuple(out)


# ---------------------------------------------------------------- Mock 해석식

def curve_of(asm: CompressionAssembly, law: CompressionLaw, load: CompressionLoad,
             samples: int = SAMPLES) -> tuple[np.ndarray, np.ndarray]:
    """(위 평판 변위 δ mm, 아래 평판 하중 F N). F = min(k·δ, σf(εp)·A·f):
    k = E / ∫dz/A(z), 참변형률 ε = ln(H / (H − δ)), εp = max(0, ε − σy/E), 현재 단면 A = V / (H − δ),
    마찰 보정 f = 1 + μ·d / (3(H − δ)), d = √(4A/π), μ = 정지 마찰. 모양 차이는 V·A(z)로만 들어간다.
    δ는 0 ~ 끝 변위를 제곱 간격으로 나눈다(탄성 구간이 끝 변위의 몇 %뿐이라 같은 간격이면 처음 기울기를 잴 수 없다)."""
    spec = asm.specimen
    if spec is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 모델의 압축 곡선은 아직 계산할 수 없습니다")
    require_valid(law)
    h, end = float(asm.height_mm), load.end_mm
    if not 0.0 < end < h:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"끝 변위 {end:.4g} mm는 0보다 크고 시편 높이 {h:g} mm보다 작아야 합니다")
    delta = end * np.linspace(0.0, 1.0, int(samples)) ** 2     # 앞쪽에 촘촘히: 짧은 탄성 구간에도 처음 기울기를 읽을 점이 있게
    left = h - delta
    k = law.e_mpa / elastic_length(spec)
    eps_p = np.maximum(np.log(h / left) - law.sigma_y / law.e_mpa, 0.0)
    area = volume(spec) / left
    friction = 1.0 + float(asm.jig.friction_static) * np.sqrt(4.0 * area / math.pi) / (3.0 * left)
    force = np.minimum(k * delta, law.flow_stress(eps_p) * area * friction)
    return delta, force


__all__ = ["GPU_NOTE", "LARGE_REDUCTION", "MAX_STEPS", "QUASI_STATIC_PERIODS", "SAMPLES", "CompressionLaw",
           "CompressionLoad", "curve_of", "estimate_steps", "law_of", "laws_of", "load_issues", "load_of",
           "platen_density", "require_valid", "wave_time"]
