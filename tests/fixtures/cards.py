"""물성 카드 시험 도우미: LS-DYNA 카드 텍스트와 card.k + meta.json 폴더 만들기."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from ap_pkg_matfit.application.ports import CardContext
from ap_pkg_matfit.application.registry import Registry
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

EMC = {"emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4, "emc.tens_strain": 0.03}


def registry() -> Registry:
    reg = Registry()
    reg.register("material", PlasticErosion.model_ref, PlasticErosion())
    return reg


def card_text(params: Mapping[str, float], mids: Mapping[str, int] | None = None) -> str:
    ps = ParameterSet.of(params)
    mats = sorted({k.partition(".")[0] for k in params})
    mids = dict(mids) if mids is not None else {m: i + 1 for i, m in enumerate(mats)}
    ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, tuple(sorted(mids.items())))
    return Mat024ErosionEncoder().encode(PlasticErosion().resolve(ps), ctx).text


def write_card_folder(folder: Path, text: str, *, name: str, materials: Mapping[str, int],
                      unit_system: str = U.REQUIRED_UNIT_SYSTEM, source: str = "local",
                      model_ref: str = "plastic_erosion@1", source_ref: str = "") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "card.k").write_text(text, encoding="utf-8", newline="\n")
    (folder / "meta.json").write_text(json.dumps({
        "name": name, "model_ref": model_ref, "materials": dict(materials), "unit_system": unit_system,
        "source": source, "source_ref": source_ref, "notes": "test"}), encoding="utf-8")
    return folder
