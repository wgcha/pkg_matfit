"""테이프 고속 전단 시험 레시피(계약 stage30-tape-shear §3·§4). 저장·미리보기·확정·컴파일 검사·모델은 노멀(`tape_impact_recipes`)과 같고
지그의 방향만 다르다(`dupont_layout.SHEAR`). 폴더는 `tape_shear_recipes/`다.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from ap_pkg_matfit.domain.dupont_shear_spec import TapeShearMethod
from ap_pkg_matfit.domain.specimens import CaseSpec

from .dupont_layout import SHEAR
from .recipe_links import LinkEnv
from .tape_impact_recipes import TapeImpactRecipeLink, TapeImpactRecipeService

TAPE_SHEAR_FOLDER = SHEAR.folder


class TapeShearRecipeLink(TapeImpactRecipeLink):
    """테이프 고속 전단 시험 레시피 연결(TestKind.recipe_link == "tape_shear")."""

    layout = SHEAR
    kind = "tape_shear"
    label = "테이프 고속 전단 시험 레시피"
    case_label = "테이프 고속 전단 케이스"
    plan_field = "tape_shear_recipes"

    def base_rates(self, env: LinkEnv, cases: Sequence[CaseSpec]) -> Mapping[str, float]:
        """가장 느린 속도의 곡선에서 어림한 테이프의 미끄럼 속도(기하 평균, 두 자리). 데이터가 없거나 어림할 수 없으면 빈 것."""
        from .dupont_fit import SHEAR as SIDE, base_rates                  # 그 모듈이 이 모듈을 쓴다

        return base_rates(env, cases, SIDE)


TAPE_SHEAR_LINK = TapeShearRecipeLink()


class TapeShearRecipeService(TapeImpactRecipeService):
    """테이프 고속 전단 시험 레시피의 저장·미리보기·확정."""

    layout = SHEAR
    kind = "tape_shear"
    link = TAPE_SHEAR_LINK
    folder = TAPE_SHEAR_FOLDER
    method_type = TapeShearMethod


__all__ = ["TAPE_SHEAR_FOLDER", "TAPE_SHEAR_LINK", "TapeShearRecipeLink", "TapeShearRecipeService"]
