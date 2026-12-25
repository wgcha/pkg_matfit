"""압축 시험을 앱으로 끝까지 써 본 QA에서 나온 4·5·6번 탭 결함의 회귀 시험.

- 6번 결과: 지표 카드는 고른 단계의 시험 설명서가 정한다(준정적 압축 = 강성·최대 하중·흡수 에너지, 충격 압축 = 최대 충격력·충격량·
  접촉 시간). 지표 오차 그래프의 축은 한국어 지표 이름이다.
- 4번 검사: 압축 시편 케이스와 가져온 모델 케이스를 한 단계에 넣으면 검사 오류(빨강)이고 실행하지 않는다.

치수·재료 값은 교과서 예시값(tests/fixtures/compression.py)이고 측정 데이터는 Mock 식으로 만든 가상 데이터다. 솔버는 Mock."""
from __future__ import annotations

import shutil

import pytest

from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC, TEST_KINDS
from ap_pkg_matfit.ui import run_data as rd
from tests.fixtures.compression import (
    CASES, TRUTH, add_impact_dataset, add_measured_dataset, compression_registered, make_compression_project,
)
from tests.fixtures.make_project import submit_and_run
from tests.integration.test_compression_impact_run import FLOW_A, HIT, IMPACT, _isolated, _open, add_method_case, write_recipe
from tests.integration.test_compression_mixed_plan import MIXED, RECIPE, build_mixed

STATIC_CARDS = ["강성", "최대 하중", "흡수 에너지"]
IMPACT_CARDS = ["최대 충격력", "충격량", "접촉 시간"]


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


@pytest.fixture(scope="module")
def ran(tmp_path_factory):  # noqa: ANN001, ANN201
    """준정적 압축(세 시편) → 결과 확정 → 충격 압축(dynamic_e) 계획을 Mock으로 끝까지 돌린 프로젝트와 실행 ID."""
    base = tmp_path_factory.mktemp("compression_results")
    with pytest.MonkeyPatch.context() as mp:
        _isolated(mp, base)
        fx, app = make_compression_project(base, datasets=False)
        e = _open(fx.root)
        e.ps.update_baseline({**{k: 1.1 * v for k, v in TRUTH.items()}, "al.dynamic_e": 7.7e4})
        e.ps.set_search_bounds([*((k, 0.9 * v, 1.1 * v) for k, v in TRUTH.items()), ("al.dynamic_e", 6.3e4, 7.7e4)])
        for cid, (package_id, end_mm) in CASES.items():
            add_measured_dataset(app, cid, end_mm, package_id)
        add_method_case(e, HIT)
        e.ps.set_case_test(HIT, IMPACT)
        add_impact_dataset(app, HIT)
        rid = submit_and_run(e.app, write_recipe(fx.root, FLOW_A))
    return fx.root, rid


@pytest.fixture
def report(ran, tmp_path, make_window, monkeypatch):  # noqa: ANN001, ANN201
    root = shutil.copytree(ran[0], tmp_path / "p")
    _isolated(monkeypatch, tmp_path)
    page = make_window(_open(root).app).pages["report"]
    page.set_run(ran[1])
    return page


def _shown(page) -> list[str]:  # noqa: ANN001
    return [c.name.text() for c in page.findChildren(type(page.kpi_cards[0])) if c.isVisibleTo(page)]


def _pick(page, stage_id: str) -> None:  # noqa: ANN001
    i = page.stage_combo.findData(stage_id)
    assert i >= 0, stage_id
    page.stage_combo.setCurrentIndex(i)
    page.stage_combo.activated.emit(i)


def test_cards_follow_the_picked_stage(report):
    """준정적 단계는 흡수 에너지까지 세 카드(파괴 지표 '데이터 없음' 카드가 없다), 충격 단계를 고르면 하중–시간 카드로 바뀐다."""
    _pick(report, "compression_fit")
    assert _shown(report) == STATIC_CARDS
    static = [c.value.text() for c in report.findChildren(type(report.kpi_cards[0])) if c.isVisibleTo(report)]
    assert all(v != "-" for v in static), static
    _pick(report, "impact_fit")
    assert _shown(report) == IMPACT_CARDS
    cards = [c for c in report.findChildren(type(report.kpi_cards[0])) if c.isVisibleTo(report)]
    assert all(c.value.text() != "-" for c in cards) and all(HIT in c.sub.text() for c in cards)
    _pick(report, "compression_fit")
    assert _shown(report) == STATIC_CARDS


def test_error_chart_names_metrics_in_korean(report):
    labels = [t.get_text() for t in report.figure.axes[0].get_yticklabels()]
    assert labels and any("흡수 에너지" in t for t in labels) and any("최대 충격력" in t for t in labels)
    assert not any(name in t for t in labels for name in ("absorbed_energy", "loading_slope", "peak_force", "stiffness"))


def test_card_groups_come_from_the_test_kinds(tmp_path):
    """카드 묶음은 시험 설명서가 정하고, 그 지표는 시험 플러그인이 재는 지표 안에 있다(새 시험도 같은 규칙)."""
    assert rd.card_metrics(COMPRESSION_STATIC.test_id) == rd.TAPE_METRICS
    assert rd.card_metrics(COMPRESSION_IMPACT.test_id) == rd.FAST_METRICS
    assert rd.card_metrics("bending.3point@1") == rd.FIVE_METRICS
    from ap_pkg_matfit.bootstrap import build_registry
    from ap_pkg_matfit.domain.specimens import CaseSpec
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from tests.fixtures.make_project import FakeClock

    reg = build_registry(LocalProjectFiles(tmp_path), None, FakeClock())
    for kind in TEST_KINDS.all():
        plugin = reg.get("test", kind.test_id)
        case = CaseSpec("c", "s", kind.test_id, kind.default_jig, "front", None, "fit", kind.load_defaults)
        assert set(rd.card_metrics(kind.test_id)) <= set(plugin.profile(case).metrics), kind.test_id


# ---------------------------------------------------------------- 4번: 한 계획에 넣을 수 없는 대상

def test_mixed_targets_are_a_red_check_error_and_do_not_run(tmp_path, make_window, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    fx = build_mixed(tmp_path)
    app = fx.app()
    st = make_window(app).pages["stage"]
    st.picker.choose(RECIPE)
    assert (st.verdict.text(), st.verdict.property("badge")) == ("오류 1건", "danger")
    assert [st.issue_table.item(r, 1).text() for r in range(st.issue_table.rowCount())] == [MIXED]
    assert st.message.text().startswith(f"{RECIPE}: 단계 1개를 불러왔습니다. ⚠") and st.message.property("tone") == "danger"
    assert st.run_plan() is None and not app.run_service.list_runs()
    assert st.verdict.property("badge") == "danger"
