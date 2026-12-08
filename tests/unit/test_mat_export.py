from __future__ import annotations

import pytest

from ap_pkg_matfit.application.approval_service import ApprovedMaterialSet
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.reporting.mat_export import LsDynaMatExporter
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.lsdyna_cases import BASE, card_ctx, small_case

PARAMS = {**BASE, "die.sigma_y": 900.0, "emc.dynamic_e": 2.6e4, "emc.tens_strain": 0.03,
          "emc.comp_pressure": 250.0}


def _approved(**kw) -> ApprovedMaterialSet:
    args = dict(run_id="run-x", decision_id="dec-1", model_ref="plastic_erosion@1",
                unit_system=U.REQUIRED_UNIT_SYSTEM, parameters=ParameterSet.of(PARAMS), units=(), lock_ids=(),
                result_hash="h", warnings=())
    args.update(kw)
    return ApprovedMaterialSet(**args)


def _exporter(files):
    enc = Mat024ErosionEncoder()
    return LsDynaMatExporter(files, lambda ref: PlasticErosion(), lambda ref: enc)


def test_published_card_equals_deck_material(tmp_path):
    files = LocalProjectFiles(tmp_path)
    case = small_case(params=PARAMS)
    deck = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request,
                                                                  WorkspaceRef("deck"))
    ref = _exporter(files).write(_approved(), card_ctx(), WorkspaceRef("runs/run-x/publish"))
    assert ref.path == "runs/run-x/publish/material.k"
    published = (tmp_path / ref.path).read_bytes()
    assert published == (tmp_path / deck.includes[1].path).read_bytes()
    text = published.decode("utf-8")
    assert "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE" in text and "*MAT_ADD_EROSION" in text


def test_unit_system_mismatch_is_card_invalid(tmp_path):
    with pytest.raises(MatfitError) as e:
        _exporter(LocalProjectFiles(tmp_path)).write(_approved(unit_system="kg-m-s"), card_ctx(), WorkspaceRef("p"))
    assert e.value.code == ErrorCode.CARD_INVALID
