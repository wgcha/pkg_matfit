"""테이프 고속 전단 시험 레시피(계약 stage30-tape-shear §3·§4). 저장·미리보기·확정·컴파일 검사·모델은 노멀(`tape_impact_recipes`)과 같고
지그의 방향만 다르다(`dupont_layout.SHEAR`). 폴더는 `tape_shear_recipes/`다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from functools import lru_cache

import numpy as np

from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.dupont_identify import STATIC, estimate
from ap_pkg_matfit.domain.dupont_shear_calc import ShearCase
from ap_pkg_matfit.domain.dupont_shear_case import SHEAR_READING, case_of
from ap_pkg_matfit.domain.dupont_shear_spec import TapeShearMethod
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import CaseSpec

from .dupont_layout import SHEAR
from .plan_builder import DEFAULT_MATERIAL_MODEL
from .project_service import dataset_meta_path, load_observation
from .recipe_links import LinkEnv
from .speed_plan import same_speed
from .tape_impact_recipes import TapeImpactRecipeLink, TapeImpactRecipeService, _frame

TAPE_SHEAR_FOLDER = SHEAR.folder
_LOADS = ("velocity", "mass", "end_time")


class TapeShearRecipeLink(TapeImpactRecipeLink):
    """테이프 고속 전단 시험 레시피 연결(TestKind.recipe_link == "tape_shear")."""

    layout = SHEAR
    kind = "tape_shear"
    label = "테이프 고속 전단 시험 레시피"
    case_label = "테이프 고속 전단 케이스"
    plan_field = "tape_shear_recipes"

    def base_rates(self, env: LinkEnv, cases: Sequence[CaseSpec]) -> Mapping[str, float]:
        """가장 느린 속도의 곡선에서 어림한 테이프의 미끄럼 속도(기하 평균, 두 자리). 데이터가 없거나 어림할 수 없으면 빈 것."""
        found: list[tuple[str, ShearCase, ModeLaw, tuple[bytes, bytes]]] = []
        for c in cases:
            try:
                if one := self._measured(env, c):
                    found.append(one)
            except MatfitError:
                continue
        slowest = min((case.velocity_mm_s for _tape, case, _law, _curve in found), default=0.0)
        rates = [r for _tape, case, law, curve in found if same_speed(case.velocity_mm_s, slowest)
                 and (r := _slide_rate(case, law, curve)) is not None]
        if not rates:
            return {}
        rate = float(f"{math.exp(sum(map(math.log, rates)) / len(rates)):.2g}")
        return {f"{found[0][0]}.{name}": rate for name in ("coh_edot_s", "coh_edot_g2")}

    def _measured(self, env: LinkEnv, case: CaseSpec) -> tuple[str, ShearCase, ModeLaw, tuple[bytes, bytes]] | None:
        """(테이프 재료, 계산기 입력, 강도와 파괴 에너지를 비운 전단 법칙, 측정한 하중–시간). 확정본·데이터·하중이 없으면 None."""
        pair, load = self.linked(case), dict(case.load)
        if pair is None or case.dataset_id is None or env.registry is None or not all(load.get(k, 0.0) > 0 for k in _LOADS):
            return None
        target = load_observation(env.files, dataset_meta_path(case.dataset_id)).target
        if target.x_kind != AxisKind.TIME:
            return None
        recipe = self.load(env.files, *pair, check_files=False)
        frame = _frame(recipe)
        # 속도 항을 끄고 푸니 속도 값은 뺀다: 기준 속도가 아직 비어 있어도 어림할 수 있게
        given = ParameterSet(tuple((k, v) for k, v in env.project.baseline.values if k.partition(".")[2] not in SHEAR.test.rate_params))
        state = env.registry.get("material", DEFAULT_MATERIAL_MODEL).resolve(                  # type: ignore[attr-defined]
            given, ((frame.panel_material, "elastic"), (frame.tape_material, "cohesive")), "static")
        fields = {m.material: dict(m.fields) for m in state.materials}
        fields[frame.tape_material] |= {"s0": 1.0, "g2c_0": 1.0}         # 찾을 값의 자리: 재료 표의 시작값에 흔들리지 않게
        panel, law = laws_of(frame, fields)
        x, y = (np.asarray(v, dtype=np.float64).tobytes() for v in (target.x, target.y))
        return (frame.tape_material,
                case_of(frame, recipe.spec, panel, law.mode1, load["velocity"], load["mass"], load["end_time"]), law.mode2, (x, y))


@lru_cache(maxsize=64)
def _slide_rate(case: ShearCase, law: ModeLaw, curve: tuple[bytes, bytes]) -> float | None:
    """곡선에 맞춘 정적 두 값에서의 테이프 속도(약 1 s 걸려 기억해 둔다). 맞출 수 없으면 None."""
    try:
        return estimate(case, law, *map(np.frombuffer, curve), STATIC, SHEAR_READING).judgement.curve.rate
    except MatfitError:
        return None


TAPE_SHEAR_LINK = TapeShearRecipeLink()


class TapeShearRecipeService(TapeImpactRecipeService):
    """테이프 고속 전단 시험 레시피의 저장·미리보기·확정."""

    layout = SHEAR
    kind = "tape_shear"
    link = TAPE_SHEAR_LINK
    folder = TAPE_SHEAR_FOLDER
    method_type = TapeShearMethod


__all__ = ["TAPE_SHEAR_FOLDER", "TAPE_SHEAR_LINK", "TapeShearRecipeLink", "TapeShearRecipeService"]
