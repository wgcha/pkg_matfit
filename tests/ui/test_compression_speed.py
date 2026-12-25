"""4. 해석 계획의 속도 고르기 칸 — 충격 압축(계약 stage29-compression §17, C3b): 테이프 고속과 같은 칸·같은 말. 기본은 한 속도
카드(가장 빠른 곡선, σy·Etan)이고, 속도가 다른 곡선이 2개 이상일 때만 "속도 항까지"를 고를 수 있다.

- 충격 곡선만 두 속도: 한 단계가 두 속도의 곡선으로 σy·Etan·C를 함께 찾고 p는 고정한다(가장 느린 충격 단계를 바탕으로 쓰지 않음).
- 충격 곡선만 세 속도: 같은 단계가 p까지 찾는다.
- 준정적 압축 곡선이 있으면: 준정적 단계가 바탕(σy·Etan)이고 충격 단계가 확정값을 받아 C·p를 찾는다.

치수·재료 값은 교과서 예시값(tests/fixtures/compression.py)이고 충격 데이터는 Mock 식으로 만든 가상 데이터다."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from ap_pkg_matfit.application.speed_plan import NEED_SPEEDS, RATES_NOTE
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC
from ap_pkg_matfit.ui.pages import stage_page as SP
from tests.fixtures.compression import (
    CYL, METHOD, add_impact_dataset, add_measured_dataset, compression_registered, make_compression_project,
)
from tests.fixtures.make_project import FakeClock, Sleeper

PLAN = "recipes/compression_impact.yaml"
HITS = {"hit_25": 2500.0, "hit_5": 5000.0, "hit_10": 10000.0}       # 충격 케이스 → 닿는 속도 mm/s
STATIC_KEYS = ("al.sigma_y", "al.etan")
ONE_SPEED_NOTE = "이 속도의 곡선만으로 항복 응력·경화 기울기(σy·Etan) 값을 정합니다(속도 항 없음)"


def _open(root: Path):
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


def _recipe(cases: str) -> str:
    return f"""schema_version: 1
id: compression_impact
revision: 1
seed: 3
execution_profile: mock_test
project_inputs:
  package: {CYL}
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: impact_fit
    test: {COMPRESSION_IMPACT.test_id}
    cases: [{cases}]
    material_keys: [{", ".join(STATIC_KEYS)}]
    optimizer: {{id: adaptive_lhs@3, max_evaluations: 20, batch_size: 4}}
    objective: compression_impact_v1
    gate: {{policy: stop, profile: compression_impact_qualification_v1}}
    outputs: {{lock: impact}}
publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""


def build_project(base: Path, hits: dict[str, float]) -> Path:
    """원기둥 압축 시편 하나(재료 al), 방법 comp_std(확정), 데이터 없는 준정적 케이스 cyl_1, 충격 케이스(속도마다 가상 데이터)와
    가장 빠른 충격 곡선 하나로 σy·Etan을 찾는 계획. 화면 시험과 화면 그림(tools 밖 임시 스크립트)이 같이 쓴다."""
    with compression_registered():
        fx, app = make_compression_project(base, datasets=False, specimens=(CYL,))
        ps, svc = app.project_service, app.recipe_links.service("compression")
        for cid, velocity in hits.items():
            ps.add_case(svc.case_for_condition(METHOD, cid, f"spec_{CYL}"), join_stages=False)
            ps.set_case_test(cid, COMPRESSION_IMPACT.test_id)
            ps.set_case_loads([cid], velocity=velocity)
            add_impact_dataset(app, cid, velocity=velocity)
        assert app.recipe_links.confirm_combos("compression", METHOD, (CYL,))[0].error is None
        fastest = max(hits, key=hits.__getitem__)
        (fx.root / PLAN).write_text(_recipe(fastest), encoding="utf-8", newline="\n")
    return fx.root


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    base = tmp_path_factory.mktemp("compression_speed")
    return {n: build_project(base / f"p{n}", dict(list(HITS.items())[:n] if n > 1 else [("hit_5", 5000.0)]))
            for n in (1, 2, 3)}


@pytest.fixture
def copy(made, tmp_path):
    def _copy(n: int) -> Path:
        return Path(shutil.copytree(made[n], tmp_path / f"p{n}"))
    return _copy


def _loaded(make_window, root: Path):
    app = _open(root)
    win = make_window(app)
    page = win.pages["stage"]
    win.tabs.setCurrentWidget(page)
    page.picker.choose(PLAN)
    return app, page


def _texts(page) -> list[tuple[str, bool]]:
    combo = page.speed_combo
    return [(combo.itemText(i), combo.model().item(i).isEnabled()) for i in range(combo.count())]


def _pick(page, text):
    i = page.speed_combo.findText(text, Qt.MatchStartsWith)
    assert i >= 0, _texts(page)
    page.speed_combo.setCurrentIndex(i)
    page.speed_combo.activated.emit(i)
    assert page.speed_combo.currentText().startswith(text)


def test_one_speed_shows_the_row_but_not_the_rate_choice(make_window, copy):
    _app, page = _loaded(make_window, copy(1))
    assert page.speed_row.isVisible() and page.speed_combo.currentText() == "한 속도 카드 · 5 m/s"
    assert _texts(page) == [("한 속도 카드 · 5 m/s", True), ("속도 항까지 · 5 m/s", False)]
    assert page.speed_combo.itemData(1, Qt.ToolTipRole) == NEED_SPEEDS and page.speed_note.text() == ONE_SPEED_NOTE


def test_two_impact_speeds_fit_together_and_come_back(make_window, copy, pump):
    """재료가 분류돼 있으면(참고값표 알루미늄 계열) 찾지 않는 p는 참고값표 추정값으로 고정된다(계약 §17.7). 분류도 재료 값도
    없으면 검사가 p가 없다고 알린다."""
    root = copy(2)
    _open(root).project_service.set_material_families({"al": ("metal.aluminum", "user")})
    app, page = _loaded(make_window, root)
    before = page.model.to_recipe()
    assert _texts(page) == [("한 속도 카드 · 2.5 m/s", True), ("한 속도 카드 · 5 m/s", True), ("속도 항까지 · 2.5, 5 m/s", True)]
    assert page.speed_combo.currentText() == "한 속도 카드 · 5 m/s" and page.verdict.text() == "검사 통과"
    _pick(page, "속도 항까지")
    (row,) = page.model.rows
    assert (row.stage_id, row.test, row.lock_from) == ("impact_fit", COMPRESSION_IMPACT.test_id, "")
    assert set(row.cases) == {"hit_25", "hit_5"} and row.material_keys == (*STATIC_KEYS, "al.cs_c")
    assert page.table.rowCount() == 1 and page.table.item(0, SP.C_KEYS).text() == "al.sigma_y, al.etan, al.cs_c"
    assert page.speed_note.text().startswith("속도가 다른 곡선을 한 단계에서 함께 맞춥니다") and "속도 항 p" in page.speed_note.text()
    assert "함께 맞추도록" in page.message.text() and page.verdict.text() == "저장 안 된 변경"
    assert page.key_problems() == {}                                          # 함께 맞춤 단계는 σy·Etan·C를 찾을 수 있다
    page.save_btn.click()
    assert page.verdict.text() == "검사 통과", [page.issue_table.item(r, 1).text() for r in range(page.issue_table.rowCount())]
    assert page.speed_combo.currentText() == "속도 항까지 · 2.5, 5 m/s"            # 저장한 뒤에도 표에서 다시 읽는다
    app.project_service.set_material_families({})
    page.save_btn.click()
    issues = [page.issue_table.item(r, 1).text() for r in range(page.issue_table.rowCount())]
    assert page.verdict.text() == "오류 1건" and "함께 있어야 합니다" in issues[0], issues
    _pick(page, "한 속도 카드 · 5 m/s")
    assert page.model.to_recipe() == before and page.speed_note.text() == ONE_SPEED_NOTE


def test_three_impact_speeds_find_p_too(make_window, copy):
    _app, page = _loaded(make_window, copy(3))
    assert page.speed_combo.currentText() == "한 속도 카드 · 10 m/s"
    _pick(page, "속도 항까지 · 2.5, 5, 10 m/s")
    (row,) = page.model.rows
    assert set(row.cases) == set(HITS) and row.material_keys == (*STATIC_KEYS, "al.cs_c", "al.cs_p")
    assert page.speed_note.text() == "속도가 다른 곡선을 한 단계에서 함께 맞춥니다(찾는 값: 항복 응력·경화 기울기(σy·Etan), 속도 항 C, 속도 항 p)"


def test_a_quasi_static_curve_becomes_the_base(make_window, copy):
    root = copy(2)
    with compression_registered():
        app = _open(root)
        add_measured_dataset(app, "cyl_1", 0.5, CYL)
    _app, page = _loaded(make_window, root)
    assert _texts(page)[-1] == ("속도 항까지 · 2.5, 5 m/s", True)             # 준정적 곡선은 바탕(속도 글에는 충격 속도만)
    _pick(page, "속도 항까지")
    base, hit = page.model.rows
    assert (base.test, base.cases, base.lock_from) == (COMPRESSION_STATIC.test_id, ("cyl_1",), "")
    assert set(STATIC_KEYS) <= set(base.material_keys) and not {"al.cs_c", "al.cs_p"} & set(base.material_keys)
    assert "al.static_e" not in base.material_keys            # 충격 압축이 정하지 않고 크로스헤드 변위로는 작게 나온다(재료 값을 씀)
    assert hit.test == COMPRESSION_IMPACT.test_id and hit.lock_from == f"{base.stage_id}.{base.lock_output}"
    assert set(hit.cases) == {"hit_25", "hit_5"} and hit.material_keys == ("al.cs_c", "al.cs_p")
    assert page.speed_note.text() == RATES_NOTE.format("속도 항 C·p") and page.key_problems() == {}


def test_one_speed_dropping_the_quasi_static_stage_warns(make_window, copy):
    """QA: 한 속도 카드가 사용자의 준정적 단계를 빼면(테이프와 같은 speed_plan) 경고색 안내 + 속도 칸 말풍선."""
    root = copy(2)
    with compression_registered():
        app = _open(root)
        add_measured_dataset(app, "cyl_1", 0.5, CYL)
    _app, page = _loaded(make_window, root)
    _pick(page, "속도 항까지")
    base, _hit = page.model.rows
    _pick(page, "한 속도 카드 · 5 m/s")
    assert base.stage_id not in {r.stage_id for r in page.model.rows}
    assert page.message.text().startswith("계획에서 뺀 ") and page.message.property("tone") == "warning"
    tip = page.speed_combo.toolTip()
    assert tip.startswith("⚠ 계획에서 뺀 ") and base.stage_id in tip.partition("\n")[0] and tip.endswith(SP.SPEED_TIP)
