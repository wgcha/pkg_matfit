"""Mock 솔버의 테이프 고속 응답 = 듀폰 지그의 빠른 계산기(계약 stage28-tape-impact §8). 값은 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application.ports import RawResultRef
from ap_pkg_matfit.domain.dupont_calc import simulate
from ap_pkg_matfit.domain.dupont_case import case_of, laws_of
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.mock import (
    MockDeckBuilder, MockMaterialEncoder, MockResultReader, mock_response,
)
from tests.fixtures.dupont_cases import FRAME, SPECS, confirmed


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    return confirmed(tmp_path_factory.mktemp("dupont"), "rect")


@pytest.mark.parametrize(("velocity", "rated", "breaks"), [(4000.0, True, True), (4000.0, False, True), (1000.0, True, False)])
def test_response_is_the_calculator(made, velocity, rated, breaks):
    case = made.case(velocity, rated=rated)
    panel, law = laws_of(FRAME, {m.material: dict(m.fields) for m in case.material.materials})
    want = simulate(case_of(FRAME, SPECS["rect"], panel, velocity, 5.0e-5, 6.0e-4), law.mode1, rated=rated)
    curves = {name: (np.array(x), np.array(y)) for name, _kind, x, y in mock_response(case).curves}
    t, force = curves["force_time"]
    assert (want.break_time is not None) == breaks and t[-1] == 6.0e-4
    assert np.allclose(force, np.interp(t, want.time, want.force), atol=1e-9 * want.force.max())
    x, y = curves["force_displacement"]
    assert (np.diff(x) > 0).all() and x[-1] == pytest.approx(want.tip_x.max(), rel=1e-3) and (y == force[:len(y)]).all()
    assert (len(y) == len(force)) == breaks                       # 떨어지지 않으면 팁이 튀어나온다


def test_deck_and_reader(made, tmp_path):
    """덱에는 재료·시편·시험 조건이 들어가고, 판독기는 소형충격과 같은 채널로 읽는다."""
    files, case = LocalProjectFiles(tmp_path), made.case()
    deck = MockDeckBuilder(files, MockMaterialEncoder()).build(case, case.setup.output_request, WorkspaceRef("job"))
    payload = mock_response(case)
    files.write_json_atomic("job/result.json", {"case_id": payload.case_id, "curves": {
        name: {"x_kind": kind, "x": x, "y": y} for name, kind, x, y in payload.curves}}, kind="mock_result")
    result = MockResultReader(files).read(RawResultRef(case.job_id, WorkspaceRef("job"), ()), deck.output_mapping)
    assert [c.channel for c in deck.output_mapping.channels] == ["contact_force", "impactor_displacement"]
    assert dict(result.curves)["force_time"].y.tolist() == list(dict((c[0], c[3]) for c in payload.curves)["force_time"])
    other = replace(case, material=made.case(coh_t1=0.4).material)
    assert MockDeckBuilder(files, MockMaterialEncoder()).build(other, case.setup.output_request, WorkspaceRef("j2")).fingerprint \
        != deck.fingerprint


def test_a_law_that_cannot_hold_is_refused_before_the_deck(made, tmp_path):
    case = made.case(coh_g1c=0.001)
    with pytest.raises(MatfitError) as e:
        MockDeckBuilder(LocalProjectFiles(tmp_path), MockMaterialEncoder()).build(case, case.setup.output_request, WorkspaceRef("job"))
    assert e.value.code is ErrorCode.NUMERICAL_FAILURE and not (tmp_path / "job").exists()
