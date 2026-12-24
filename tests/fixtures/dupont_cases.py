"""테이프 고속 시험(듀폰 지그)의 확정본과 케이스. 확인 도구(`tools/tape_impact_decks.py`)가 확정본을 쓰는 함수를 그대로 쓴다.
치수·재료는 모두 일반 예시값이고 시험기는 대역 모델이다."""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from ap_pkg_matfit.application.ports import DeckRef, SimulationCase
from ap_pkg_matfit.domain.chit_spec import ContactOptions
from ap_pkg_matfit.domain.dupont_spec import DupontAssembly, DupontSpec, TapeImpactRecipe, default_spec
from ap_pkg_matfit.domain.mesh import MeshResult
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "tape_impact_decks.py"
_SPEC = importlib.util.spec_from_file_location("tape_impact_decks_tool", SCRIPT)
TOOL = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = TOOL                 # dataclass가 모듈을 찾는다
_SPEC.loader.exec_module(TOOL)

FRAME = new_frame()


def _rect_spec() -> DupontSpec:
    base = default_spec()
    plate = replace(base.jig_plate, opening=Opening("rect", size_a_mm=24.0, size_b_mm=26.0, offset_a_mm=1.0, offset_b_mm=-0.5),
                    offset_a_mm=0.5)
    return replace(base, jig_plate=plate, specimen_offset_a_mm=1.0, specimen_offset_b_mm=1.0)


SPECS = {
    "tied": default_spec(),
    "placed": replace(default_spec(), contacts=ContactOptions("automatic", 0.2, 0.1, 0.5)),
    "rect": _rect_spec(),
}


@dataclass(frozen=True)
class Confirmed:
    files: LocalProjectFiles
    recipe: TapeImpactRecipe
    asm: DupontAssembly
    mesh: MeshResult

    def case(self, velocity: float = 3000.0, end_s: float = 6.0e-4, *, rated: bool = True, dt2ms: float | None = None,
             **tape: float) -> SimulationCase:
        """`tape` = 기본 예 테이프에서 바꿀 값."""
        return TOOL.simulation_case(self.recipe, self.asm, self.mesh, TOOL.material_state(FRAME, rated, **tape), velocity, end_s,
                                    dt2ms)

    def build(self, case: SimulationCase, folder: str = "deck", gpu: bool = False) -> DeckRef:
        return LsDynaDeckBuilder(self.files, Mat024ErosionEncoder(), gpu).build(case, case.setup.output_request,
                                                                                WorkspaceRef(folder))


def confirmed(root: Path, name: str = "tied") -> Confirmed:
    files = LocalProjectFiles(root)
    return Confirmed(files, *TOOL.confirm(files, TOOL.STANDIN.read_bytes(), FRAME, SPECS[name]))
