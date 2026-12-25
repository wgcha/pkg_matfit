"""테이프 고속 전단 시험(세운 듀폰 지그)의 확정본. 확정과 케이스는 노멀 fixture(`dupont_cases`)와 확인 도구의 것을 쓴다. 치수·재료는
모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ap_pkg_matfit.domain.chit_spec import ContactOptions
from ap_pkg_matfit.domain.dupont_shear_spec import default_shear_spec
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.dupont_cases import TOOL, Confirmed

FRAME = TOOL.SHEAR.frame
RATES = dict(TOOL.SHEAR_RATES)                 # 전단의 속도 항
BASE = default_shear_spec()
SPECS = {
    "default": BASE,
    # 지그 판·구멍·시편·팁이 가운데에서 벗어나고, 구멍은 사각, 팁 끝은 R 50, 마찰 있음
    "placed": replace(
        BASE, jig_plate=replace(BASE.jig_plate, opening=Opening("rect", size_a_mm=15.0, size_b_mm=12.0, offset_a_mm=0.5,
                                                                offset_b_mm=6.0), offset_a_mm=0.7, offset_b_mm=2.0),
        specimen_offset_a_mm=0.4, specimen_offset_b_mm=6.0, tip=replace(BASE.tip, cap_radius_mm=50.0, offset_a_mm=1.5),
        contacts=ContactOptions("tied", 0.2, 0.1, 0.5)),
}


def confirmed(root: Path, name: str = "default") -> Confirmed:
    files = LocalProjectFiles(root)
    return Confirmed(files, *TOOL.confirm(files, TOOL.STANDIN.read_bytes(), FRAME, SPECS[name], TOOL.SHEAR))
