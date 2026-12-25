"""노멀과 전단을 한 프로젝트에서 이어 추정하는 순서(단계 30 B, 계약 stage30-tape-shear §6): 어느 쪽을 먼저 추정·저장해도 다음 추정이 되고
값이 같으며, 그 값으로 만든 계획이 끝까지 합격하는가. 재료·치수는 일반 예시값이고 측정 데이터는 빠른 계산기로 만든 가상 데이터다."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application.dupont_fit import dupont_fit_for
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.speed_plan import RATES
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.shear_flow import apply, make_flow_project
from tests.fixtures.tape_impact import tape_impact_registered, write_impact_recipe
from tests.fixtures.tape_shear import NORMAL_KEYS, SHEAR_KEYS, SHEAR_RATES, stage, tape_shear_registered

NORMAL, SHEAR = (TAPE_IMPACT, ("imp_2", "imp_3")), (TAPE_SHEAR, ("shear_1", "shear_2", "shear_3"))
EMPTY = ("tape.coh_edot_t", "tape.coh_edot_g1", "tape.coh_t1", "tape.coh_g1c_inf")


@pytest.fixture(scope="module", autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered(), tape_shear_registered():
        yield


@pytest.fixture()
def flow(tmp_path):  # noqa: ANN001, ANN201
    fx, app = make_flow_project(tmp_path, slow=True)
    app.project_service.update_baseline({}, EMPTY)
    return fx, app


def _estimate(app, side, rates: bool):  # noqa: ANN001, ANN202
    """[초기값 추정] 창에서 속도 항까지 또는 가장 빠른 한 속도 카드를 고르고 처음 체크된 값을 저장한다."""
    kind, cases = side
    fit = dupont_fit_for(app, kind.test_id)
    choices, _first = fit.speed_choices(found := fit.fit_cases(cases))
    pick = choices[-1] if rates else [c for c in choices if c.group is not None][-1]
    assert (pick.key == RATES) == rates and pick.enabled
    got = fit.estimate_for(pick, found)
    assert got.values and not got.failed
    return dict(apply(app, got))


@pytest.mark.parametrize("rates", [False, True])
def test_either_order_gives_the_same_start_values(flow, rates):
    """앞에서 저장한 기준 속도(저속 케이스의 테이프 속도, 수천 /s)가 뒤의 추정을 막거나 바꾸지 않는다."""
    _fx, app = flow
    ps, first = app.project_service, {}
    start = ps.load()
    for order in ((NORMAL, SHEAR), (SHEAR, NORMAL)):
        ps.save(start)
        for side in (*order, order[0]):                                       # 앞의 것을 다시 눌러도 된다
            got = _estimate(app, side, rates)
            assert got == pytest.approx(first.setdefault(side[0].test_id, got), rel=0.02)     # 계산에 쓰는 다른 방향의 재료 값만 다르다
    if rates:
        values = ps.load().baseline.as_dict()
        assert min(values["tape.coh_edot_s"], values["tape.coh_edot_t"]) > 100                  # 2번 탭의 처음 값(2 /s)이 아니다


@pytest.mark.parametrize("order", [(NORMAL, SHEAR), (SHEAR, NORMAL)], ids=["normal_first", "shear_first"])
def test_the_saved_values_run_to_the_end(flow, order):
    fx, app = flow
    for side in order:
        _estimate(app, side, rates=side is NORMAL)
    stages = {TAPE_IMPACT.test_id: [stage(TAPE_IMPACT, "low", ["imp_2"], NORMAL_KEYS, evaluations=8, lock="v"),
                                    stage(TAPE_IMPACT, "high", ["imp_3"], ["tape.coh_g1c_inf"], evaluations=8, lock_from="low.v")],
              TAPE_SHEAR.test_id: [stage(TAPE_SHEAR, "shear", ["shear_3"], SHEAR_KEYS, evaluations=8)]}
    rid = submit_and_run(app, write_impact_recipe(fx.root, [s for kind, _c in order for s in stages[kind.test_id]], package="shear_a"))
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    for n in (1, 2, 3):
        folder = fx.root / "runs" / rid / "results" / f"stage{n}"
        rec = json.loads((folder / "estimate_check.json").read_text(encoding="utf-8"))
        told = [note for note in rec["notes"] if note.startswith("단계 shear: 이 속도의 곡선으로는 전단 강도를 확인하지 못했습니다")]
        assert rec["values"] and rec["notes"] == told and bool(told) == ("tape.coh_s0" in {v["key"] for v in rec["values"]})   # 3 m/s 한 속도


@pytest.mark.parametrize("table_rate", [20.0, 100.0, 5000.0])
def test_a_high_reference_rate_in_the_table_does_not_stop_the_estimate(flow, table_rate):
    _fx, app = flow
    ps, fit = app.project_service, dupont_fit_for(app, TAPE_SHEAR.test_id)
    ps.update_baseline({"tape.coh_edot_s": 2.0})
    want = fit.estimate_speed(fit.fit_cases(["shear_1"]))
    ps.update_baseline({"tape.coh_edot_s": table_rate})
    got = fit.estimate_speed(fit.fit_cases(["shear_1"]))
    assert not got.failed and [v.value for v in got.values] == [v.value for v in want.values]
    assert SHEAR_RATES[0] not in {v.key for v in got.values}
