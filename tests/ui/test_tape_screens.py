"""단계 27 T2-2: 테이프 프로젝트에서 가상검증·3번 탭·6번 탭이 보이는 모습. PKG 화면은 그대로다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant
from ap_pkg_matfit.ui import run_data as rd
from ap_pkg_matfit.ui.pages.verify_plan import NO_CASES, TAPE_CASES_ONLY
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.tape_static import CASES, add_measured_dataset, make_tape_project, write_tape_recipe


@pytest.fixture
def tape(tmp_path):
    _fx, app = make_tape_project(tmp_path)
    return app


def _pkg_case(app) -> str:
    app.project_service.add_case(CaseSpec("bend_1", "spec_a", "bending.3point@1", "jig_demo", "front", None, "fit",
                                          (("end_time", 0.02), ("velocity", 100.0))), join_stages=False)
    return "bend_1"


# ---------------------------------------------------------------- 가상검증

def test_the_virtual_test_leaves_coupons_and_their_cases_out(tape, make_window):
    study = tape.verify.load_study()
    assert [v.package_id for v in study.variants] == ["pkg_a"] and study.case_ids == ()
    vp = make_window(tape).pages["verify_plan"]
    vp.reload()
    assert vp.case_table.rowCount() == 0 and vp.case_table.placeholder == TAPE_CASES_ONLY
    _pkg_case(tape)
    vp.project_changed()
    assert [c.case_id for c in vp._cases] == ["bend_1"] and vp.case_table.placeholder == NO_CASES


def test_the_default_design_is_the_first_package_not_a_coupon(tape):
    """시편이 목록 앞에 있어도 기본 설계안은 PKG다."""
    m = tape.project_service.load()
    tape.project_service.save(replace(m, packages=(*m.packages[1:], m.packages[0])))
    assert [v.package_id for v in tape.verify.load_study().variants] == ["pkg_a"]


def test_saved_tape_cases_leave_with_the_right_words(tape, make_window):
    case = _pkg_case(tape)
    tape.verify.save_study(VerifyStudy((VerifyVariant("base", "기본", "pkg_a"),), (case, *CASES)))
    vp = make_window(tape).pages["verify_plan"]
    vp.reload()
    assert vp.study().case_ids == (case,)
    assert "테이프 시편의 케이스는 가상검증에 쓰지 않아 설정에서 뺐습니다: dcb_1, enf_1" in vp.message.text()
    assert "지운 케이스" not in vp.message.text()


# ---------------------------------------------------------------- 3. 시험 케이스·데이터

def test_the_data_tab_tells_what_to_enter_for_a_coupon(tape, make_window):
    _pkg_case(tape)
    page = make_window(tape).pages["data"]
    page.select_case("dcb_1")
    note = page.note_label
    assert note.isVisibleTo(page) and "하중은 시편 전체 폭 값" in note.text() and "장비가 휜 양이 섞이면" in note.text()
    tips = {page.case_table.item(r, 0).text(): page.case_table.item(r, 0).toolTip() for r in range(3)}
    assert tips == {"dcb_1": "dcb_1\n시편 dcb (DCB)", "enf_1": "enf_1\n시편 enf (ENF)", "bend_1": "bend_1"}
    assert "시편별 확정 현황" in page.jump_btn.toolTip() and "PKG" not in page.jump_btn.toolTip()
    page.select_case("bend_1")                                         # PKG 케이스에는 안내가 없다
    assert not note.isVisibleTo(page) and "PKG별 확정 현황" in page.jump_btn.toolTip()


def test_an_unconfirmed_coupon_case_points_to_the_coupon_table(tmp_path, make_window):
    _fx, app = make_tape_project(tmp_path, confirm=False)
    page = make_window(app).pages["data"]
    page.select_case("enf_1")
    assert "2. 모델 › 시편별 확정 현황에서" in page.status_label.text() and "PKG" not in page.status_label.text()


# ---------------------------------------------------------------- 6. 결과·리포트

@pytest.fixture
def done(tmp_path):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    for cid, (kind, end) in CASES.items():
        add_measured_dataset(app, cid, end, kind)
    rid = submit_and_run(app, write_tape_recipe(app.project_root, evaluations=8))
    for record in (app.project_root / "runs" / rid).rglob("estimate_check.json"):      # 8번만 풀어 어림값과 다르다는 알림은 여기서 보지 않는다
        record.unlink()
    return app, rid


def _cards(cards):
    return {c.metric_key: c for c in cards}


def test_the_results_show_the_absorbed_energy(done, make_window):
    app, rid = done
    page = make_window(app).pages["report"]
    page.set_run(rid)
    shown = [c.name.text() for c in (*page.kpi_cards, *page.tape_cards) if c.isVisibleTo(page)]
    assert shown == ["강성", "최대 하중", "흡수 에너지"]
    energy = _cards(page.tape_cards)["absorbed_energy"]
    # 값·시험·오차가 같은 케이스 하나의 것이다(DCB와 ENF의 평균이 아니다)
    stage = page._plan["stages"][0]
    best = rd.best_of(rd.stage_candidates(app.project_root, rid, stage))
    rows = {e["case_id"]: m for e in best.evaluations for m in e["metrics"] if m["name"] == "absorbed_energy"}
    worst = max(rows, key=lambda c: abs(rows[c]["rel_error_pct"]))
    assert energy.value.text() == f"{rows[worst]['simulated']:.4g} mJ"
    assert energy.sub.text() == f"시험 {rows[worst]['observed']:.4g} mJ · {worst}"
    assert all(c in energy.toolTip() for c in CASES)
    labels = [t.get_text() for t in page.figure.axes[0].get_yticklabels()]
    assert len(labels) == 6 and any("흡수 에너지" in t for t in labels) and not any("failure" in t for t in labels)
    assert not page.tape_warning.isVisibleTo(page)


def test_a_fast_loading_is_warned_once_for_both_cases(done, make_window):
    app, rid = done
    page = make_window(app).pages["report"]
    path = app.project_root / "runs" / rid / "results" / "stage1" / "evaluations.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    for c in rows:
        for e in c["evaluations"]:
            e["notes"] = ["kinetic_energy_high"]
    path.write_text(json.dumps(rows), encoding="utf-8")
    page.set_run(rid)
    assert page.tape_warning.isVisibleTo(page)
    assert page.tape_warning.text() == "⚠ dcb_1, enf_1: 하중을 너무 빠르게 주어 정적 결과로 보기 어렵습니다 — 속도를 낮추거나 종료 시간을 늘리세요"


def test_a_package_run_keeps_the_five_cards(make_window, project):
    app = project.app()
    rid = submit_and_run(app, project.recipe_path)
    page = make_window(app).pages["report"]
    page.set_run(rid)
    assert [c.metric_key for c in (*page.kpi_cards, *page.tape_cards) if c.isVisibleTo(page)] == list(rd.FIVE_METRICS)
    assert not page.tape_warning.isVisibleTo(page) and not any(c.toolTip() for c in page.kpi_cards)
    assert " · " not in _cards(page.kpi_cards)["max_load"].sub.text()
