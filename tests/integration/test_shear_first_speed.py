"""전단의 처음 속도와 알림(계약 stage30-tape-shear §6.3·§7): 추정 창·4번 탭·에이전트 초안이 모두 두 값을 주의 없이 정하는 가장 빠른 속도를 처음
고르는가, 사용자가 고른 속도는 그대로인가, 느린 단계를 바탕으로 한 계획이 재료 표의 S1을 말없이 카드에 남기지 않는가, 에이전트가 없는
시험·케이스와 데이터 없는 케이스를 알리는가. 템플릿의 가상 데이터를 쓴다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import speed_plan as SP
from ap_pkg_matfit.application.dupont_fit import clear_curves, dupont_fit_for
from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR
from tests.fixtures.tape_impact import tape_impact_registered, write_impact_recipe
from tests.fixtures.tape_shear import SHEAR_KEYS, SHEAR_RATES, make_shear_project, stage, tape_shear_registered
from tests.integration.test_shear_agent_answers import _world

SHEAR, KEYS = TAPE_SHEAR.test_id, "tape.coh_s0, tape.coh_g2c"
RECIPE = "recipes/tape_fast_shear.yaml"


@pytest.fixture()
def shear(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    return _world(tmp_path, monkeypatch, "tape_fast_shear")


def _to_fit(app, *cases: str) -> None:  # noqa: ANN001
    ps = app.project_service
    ps.save(replace(m := ps.load(), cases=tuple(replace(c, role="fit") if c.case_id in cases else c for c in m.cases)))


def test_every_screen_starts_from_the_same_speed(shear):
    """1·2·3 m/s의 예시 곡선: 1 m/s는 떨어지지 않고 3 m/s는 강도가 거른 곡선에 거의 나타나지 않아 2 m/s다."""
    app, path = shear.app, shear.app.project_root / RECIPE
    _to_fit(app, "shear_1")
    saved = path.read_text(encoding="utf-8")
    path.unlink()
    ps, fit = app.project_service, dupont_fit_for(app, SHEAR)
    cases = fit.fit_cases(("shear_1", "shear_2", "shear_3"))
    _choices, first = fit.speed_choices(cases)
    assert first.group.case_ids == ("shear_2",)
    assert all(v.suggested and not v.caution for v in fit.estimate_for(first, cases).values)
    assert PB.fit_cases(ps.load(), SHEAR, clear=clear_curves(ps)) == ("shear_2",)                       # 4번 탭의 새 단계
    draft = shear.ok("plan_draft", {"recipe_id": "a", "expected_manifest_hash": shear.ok("project_overview", {})["manifest_hash"],
                                    "stages": [{"stage_id": "s", "test": SHEAR, "material_keys": KEYS}]})
    assert draft["stages"][0]["cases"] == ["shear_2"]
    got = shear.ok("fit_advise", {"stage_id": "s", "test": SHEAR, "keys": KEYS, "case_ids": "shear_1, shear_2, shear_3"})
    assert all("주의" not in r["note"] for r in got["start_values"])
    # 저장된 계획에서 고른 속도는 바꾸지 않는다
    path.write_text(saved.replace("cases: [shear_2]", "cases: [shear_3]"), encoding="utf-8")
    assert "shear_3" in path.read_text(encoding="utf-8")
    (app.project_root / "recipes/agent_a.yaml").unlink()
    assert fit.speed_choices(cases)[1].group.case_ids == ("shear_3",)


def test_without_a_clear_curve_the_fastest_one_stays(shear):
    app = shear.app
    m, groups = app.project_service.load(), None
    m = replace(m, cases=tuple(c for c in m.cases if c.case_id != "shear_2"))
    groups = SP.speed_groups(m.cases, SHEAR)
    assert SP.default_speed(groups, clear_curves(app.project_service)) == SP.default_speed(groups) == groups[-1]
    normal = replace(m, cases=tuple(replace(c, test_id=TAPE_IMPACT.test_id, role="fit") for c in m.cases))
    app.project_service.save(normal)                                       # 노멀은 곡선을 보지 않고 가장 빠른 것이다
    assert PB.fit_cases(normal, TAPE_IMPACT.test_id, clear=clear_curves(app.project_service)) == ("shear_3",)


# ---------------------------------------------------------------- 에이전트 추천

def test_the_advice_refuses_names_that_do_not_exist(shear):
    told = shear.call("fit_advise", {"stage_id": "x", "test": "tape.shaer@1", "keys": KEYS})["error"]
    assert told["code"] == "INVALID_INPUT" and "등록되지 않은 시험입니다: 'tape.shaer@1'" in told["message"]
    told = shear.call("fit_advise", {"stage_id": "x", "test": SHEAR, "keys": KEYS, "case_ids": "shear_2, shear_9"})["error"]
    assert told["code"] == "INVALID_INPUT" and "프로젝트에 없는 케이스입니다: 'shear_9'" in told["message"]


def test_the_advice_says_why_a_start_value_is_missing(shear):
    ps = shear.app.project_service
    ps.save(replace(m := ps.load(), cases=tuple(replace(c, dataset_id=None) if c.case_id == "shear_3" else c for c in m.cases)))
    ask = {"stage_id": "x", "test": SHEAR, "keys": KEYS}
    alone, both = (shear.ok("fit_advise", {**ask, "case_ids": c}) for c in ("shear_3", "shear_2, shear_3"))
    for got in (alone, both):
        assert any("shear_3: 시험 데이터가 없어 시작값을 추정하지 않습니다" in n for n in got["notes"])
    assert "start_values" not in alone and len(both["start_values"]) == 2


# ---------------------------------------------------------------- 재료 표에 남은 S1

def test_an_unsearched_strength_rate_in_the_table_is_told(tmp_path):
    with tape_impact_registered(), tape_shear_registered():
        fx, app = make_shear_project(tmp_path)
        ps, s1 = app.project_service, "tape.coh_s1"
        assert ps.load().baseline.as_dict()[s1] > 0

        def told(keys, *, table: bool = True) -> list[str]:  # noqa: ANN001
            m = ps.load()
            if not table:
                ps.save(replace(m, baseline=type(m.baseline)(tuple((k, v) for k, v in m.baseline.values if k != s1))))
            text = write_impact_recipe(fx.root, [stage(TAPE_SHEAR, "low", ["shear_2"], SHEAR_KEYS, lock="v"),
                                                 stage(TAPE_SHEAR, "high", ["shear_3"], keys, lock_from="low.v")], package="shear_a")
            return [w.message for w in app.run_service.compile_plan(text)[2] if w.message.startswith(f"{s1}는 찾지 않고")]
        (text,) = told(SHEAR_RATES[1:])
        assert "재료 표의 값" in text and "고정" in text and "ENF" in text and "지우세요" in text
        assert told(SHEAR_RATES) == [] == told(SHEAR_RATES[1:], table=False)
        assert not [w for w in app.run_service.compile_plan(write_impact_recipe(
            fx.root, [stage(TAPE_SHEAR, "card", ["shear_2"], SHEAR_KEYS)], package="shear_a"))[2] if "찾지 않고 재료 표의" in w.message]


# ---------------------------------------------------------------- 짧은 기록

def test_a_record_shorter_than_the_filter_is_told_when_it_is_read(shear, tmp_path):
    ps = shear.app.project_service
    curve = ps.observation("shear_2").target
    assert curve.x_kind == AxisKind.TIME
    path = tmp_path / "short.csv"

    def messages(until: float, case_id: str) -> list[str]:
        rows = [(x, y) for x, y in zip(curve.x.tolist(), curve.y.tolist()) if x <= curve.x[0] + until]
        path.write_text("Time (s),Force (N)\n" + "".join(f"{x!r},{y!r}\n" for x, y in rows), encoding="utf-8")
        return [i.message for i in ps.preview_table(path, None, case_id).issues]
    assert any("5 kHz로 거른 뒤 견주는 이 시험에는 너무 짧습니다" in m for m in messages(3.0e-5, "shear_2"))
    assert not any("너무 짧습니다" in m for m in messages(5.0e-4, "shear_2"))
