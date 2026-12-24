"""테이프 정적 케이스의 순수 변환(계약 stage27c-tape-tab §4): 재료 필드·케이스 하중 → 판·테이프 법칙·하중 계획·계산 곡선.

덱 작성기·Mock·초기값 추정이 같은 함수를 쓴다. 재료 필드는 `plastic_erosion@1` 결과(`MaterialState.materials`)의 이름이다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

from .cohesive import CohesiveLaw, ModeLaw, law_from_fields
from .errors import ErrorCode, MatfitError
from .tape_beam import BeamCurve, beam_curve
from .tape_coupon import TapeCoupon
from .tape_plan import RAMP, ArmElastic, TapeLoad, _rated, arm_period, beam_case, law_issues
from .tape_static import TapeAssembly

GPU_MSG = "테이프 요소는 GPU Dyna가 지원하지 않습니다 — LS-DYNA 프로필을 고르세요"


_EMPTY_TAPE = {"coh_t0": "수직 강도가", "coh_s0": "전단 강도가", "coh_g1c": "파괴에너지 I이", "coh_g2c": "파괴에너지 II가"}
_EMPTY_BASE = {"static_e": "탄성계수가", "nu": "푸아송비가", "rho": "밀도가"}
_G2C_HINT = " DCB만 할 때는 결과에 거의 영향이 없으니 파괴에너지 I과 같은 값으로 시작해도 됩니다"


def empty_value_text(coupon: TapeCoupon, key: str) -> str | None:
    """시편 재료의 빈 기준값 `<재료>.<이름>`을 채우라는 글. 이 시편이 꼭 필요로 하는 값이 아니면 None."""
    material, _, name = key.partition(".")
    tape = material == coupon.tape_material
    what = _EMPTY_BASE.get(name) or (_EMPTY_TAPE.get(name) if tape else None)
    if what is None or not (tape or material == coupon.arm_material):
        return None
    return (f"{'테이프' if tape else '판'} 재료의 {what} 비어 있습니다 — 시편 설계 탭에서 넣으세요"
            + ("." + _G2C_HINT if name == "coh_g2c" else ""))


def arm_of(fields: Mapping[str, float]) -> ArmElastic:
    """판 재료 필드 → 탄성 값. 항복 응력은 있을 때만 넣는다."""
    missing = [what for name, what in (("e", "탄성계수"), ("pr", "푸아송비"), ("ro", "밀도")) if name not in fields]
    if missing:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"판 재료의 {'·'.join(missing)} 값이 없습니다 — 시편 설계 탭에서 넣으세요")
    return ArmElastic(fields["e"], fields["pr"], fields["ro"], fields.get("sigy"))


def tape_law(fields: Mapping[str, float]) -> CohesiveLaw:
    """테이프 재료 필드 → 두 방향의 법칙. 정적 시험은 속도 항을 끄고 풀므로 켜진 값이 오면 INTERNAL이다."""
    law = law_from_fields(fields)
    if law is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "테이프 재료의 최대 응력과 파괴 에너지가 없습니다 — 시편 설계 탭에서 넣으세요")
    if _rated(law.mode1) or _rated(law.mode2):
        raise MatfitError(ErrorCode.INTERNAL, "정적 시험인데 테이프 재료의 속도 항이 켜져 있습니다")
    return law


def laws_of(asm: TapeAssembly, materials: Mapping[str, Mapping[str, float]]) -> tuple[ArmElastic, CohesiveLaw]:
    """{재료 이름: 필드}에서 이 시편의 판과 테이프."""
    c = asm.coupon
    return arm_of(materials.get(c.arm_material, {})), tape_law(materials.get(c.tape_material, {}))


def require_valid(asm: TapeAssembly, law: CohesiveLaw) -> None:
    """이 시편의 테이프 두께에서 성립하지 않는 법칙(두 방향 가운데 하나라도)이면 NUMERICAL_FAILURE — 탐색이 나쁜 후보로 처리한다."""
    issues = law_issues(asm, law)
    if issues:
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE, issues[0].message, issues=issues)


def load_of(asm: TapeAssembly, arm: ArmElastic, velocity: float, end_time: float) -> TapeLoad:
    """케이스에 저장한 속도 mm/s와 종료 시간 s → 하중 계획. `plan_load`를 거꾸로 푼 것: 끝 변위 = 0.95·속도·시간."""
    for what, value, unit in (("속도는", velocity, "mm/s"), ("종료 시간은", end_time, "s")):
        if not (math.isfinite(value) and value > 0):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{what} 0보다 커야 합니다(넣은 값 {value:g} {unit})")
    return TapeLoad((1.0 - RAMP / 2.0) * velocity * end_time, end_time, velocity, arm_period(asm, arm))


def mode_of(asm: TapeAssembly, law: CohesiveLaw) -> ModeLaw:
    """이 시편이 보는 방향: DCB = 두께 방향(모드 I), ENF = 전단 방향(모드 II)."""
    return law.mode1 if asm.coupon.kind == "dcb" else law.mode2


def curve_of(asm: TapeAssembly, arm: ArmElastic, law: CohesiveLaw, load: TapeLoad) -> BeamCurve:
    """1차원 계산기의 하중–변위(하중은 시편 전체 폭 N, 변위는 DCB = 벌어짐 전체, ENF = 누름 mm)."""
    return beam_curve(beam_case(asm, arm), mode_of(asm, law), load.end_mm)


__all__ = ["GPU_MSG", "arm_of", "curve_of", "empty_value_text", "laws_of", "load_of", "mode_of", "require_valid", "tape_law"]
