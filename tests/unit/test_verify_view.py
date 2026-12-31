"""단계 19 B §9.2: 가상검증 화면의 Qt 없는 부분(`ui/verify_model.py`) — 실행 이름, 격자 칸 글·색, 힘·하중 글,
재료·해석 칸, 해석 n회, 결과 표 행, 설정 편집 함수(원본 불변). 지어낸 값만."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.verify_plan import CellExclusion
from ap_pkg_matfit.application.verify_run import ResultCase, VerifyCellResult
from ap_pkg_matfit.application.verify_service import CellState, PreviewCell, VerifyRunRow
from ap_pkg_matfit.domain.errors import ErrorCode, Issue
from ap_pkg_matfit.domain.verify import CardOverride, VerifyStudy, VerifyVariant
from ap_pkg_matfit.ui import verify_model as vm


def _row(rid: str, utc: str) -> VerifyRunRow:
    return VerifyRunRow(rid, "succeeded", utc, 1, 1, 1, 1, 0, "mock_test")


def _cell(state: str, *, headline=None, code=None, reason="", attempt=1) -> CellState:  # noqa: ANN001
    return CellState("v1", "c1", state, headline, code, reason, attempt, "run-x.v1.c1")


def _pc(vid: str, runnable: bool, code: str = "", reason: str = "", state: str = "") -> PreviewCell:
    return PreviewCell(vid, "c1", runnable, "m--pkg", state, code, reason)


# ---------------------------------------------------------------- 5 › 가상검증

def test_run_labels_number_per_day_in_submit_order():
    rows = [_row("run-20261215T091000Z-aa", "2026-12-15T09:10:00Z"),
            _row("run-20261215T101000Z-bb", "2026-12-15T10:10:00Z"),
            _row("run-20261216T080000Z-cc", "2026-12-16T08:00:00Z"),
            _row("run-20261216T090000Z-dd", "")]                 # 시각이 없으면 run_id의 날짜
    assert vm.run_labels(rows) == {"run-20261215T091000Z-aa": "v-1215-01", "run-20261215T101000Z-bb": "v-1215-02",
                                   "run-20261216T080000Z-cc": "v-1216-01", "run-20261216T090000Z-dd": "v-1216-02"}
    assert vm.grid_shape_text(3, 3, 1) == "3 × 3 (제외 1)" and vm.grid_shape_text(2, 1, 0) == "2 × 1"


@pytest.mark.parametrize(("cell", "lines", "tone"), [
    (_cell("ok", headline=("max_load", 412.3)), ("✓ 완료", "최대 412 N"), "success"),
    (_cell("ok", headline=("peak_force", 1923.0)), ("✓ 완료", "최대 1.92 kN"), "success"),
    (_cell("ok"), ("✓ 완료", ""), "success"),
    (_cell("failed", code="NUMERICAL_FAILURE"), ("✕ 실패", "NUMERICAL_FAILURE"), "danger"),
    (_cell("running"), ("● 실행 중", ""), "info"),
    (_cell("running", attempt=2), ("● 실행 중", "시도 2"), "info"),
    (_cell("waiting_license"), ("⏸ 라이선스 대기", ""), "warning"),
    (_cell("pending"), ("○ 대기", ""), "neutral"),
    (_cell("cancelled"), ("취소", ""), "neutral"),
    (_cell("not_run"), ("미실행", ""), "neutral"),
    (_cell("excluded", code="combo", reason="조합이 확정되지 않았다"), ("— 제외", "PKG 미확정"), "neutral"),
    (_cell("excluded", code="combo", reason="재확정 필요(확정 뒤 바뀜)"), ("— 제외", "다시 확정 필요"), "neutral"),
    (_cell("excluded", code="card", reason="카드 없음"), ("— 제외", "카드"), "neutral"),
    (_cell("excluded", code="no_condition"), ("— 제외", "조건 없음"), "neutral"),
])
def test_cell_lines_and_tone_for_every_state(cell, lines, tone):
    assert vm.cell_lines(cell) == lines and vm.cell_tone(cell.state) == tone


def test_cell_log_line():
    ev = SimpleNamespace(time_utc="2026-12-15T10:20:31Z", detail="재료 emc ← EMC_A(값 카드)")
    assert vm.cell_log_line(ev, "Stage 시작") == "[19:20:31] Stage 시작 재료 emc ← EMC_A(값 카드)"   # 서울 시간
    assert vm.cell_log_line(SimpleNamespace(time_utc="x", detail=""), "잡 완료") == "[x] 잡 완료"


# ---------------------------------------------------------------- 힘·하중·지표 글

def test_force_text_n_kn_boundary():
    assert vm.force_text(None) == "—"
    assert vm.force_text(12.34) == "12.3 N" and vm.force_text(412.4) == "412 N"
    assert vm.force_text(999.4) == "999 N" and vm.force_text(999.5) == "1 kN"
    assert vm.force_text(1923.0) == "1.92 kN" and vm.force_text(-2050.0) == "-2.05 kN"
    assert vm.value_text("stiffness", 1180.0) == "1180 N/mm" and vm.value_text("max_load", 437.0) == "437 N"
    assert vm.pct_text(1.66) == "+1.7%" and vm.pct_text(-9.6) == "-9.6%" and vm.pct_text(None) == "—"


def test_load_text_short_and_full():
    short, full = vm.load_text((("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0)))
    assert short == "속도 2.5 m/s · 질량 5.6 g"
    assert full == "end_time = 0.00026 s · mass = 5.6e-06 ton · velocity = 2500 mm/s"
    assert vm.load_text((("end_time", 0.015), ("velocity", 100.0)))[0] == "속도 100 mm/s"
    assert vm.load_text((("end_time", 0.015),))[0] == "종료 15 ms"
    assert vm.load_text(()) == ("—", "")


# ---------------------------------------------------------------- 4 › 가상검증 표 글

def test_material_summary_runs_and_count_text():
    names = {"mc-1": "EMC_A"}
    assert vm.material_summary((), names) == "PKG 재료 그대로"
    assert vm.material_summary((CardOverride("die", "mc-9"), CardOverride("emc", "mc-1")), names) == \
        "die ← mc-9, emc ← EMC_A"
    cells = (_pc("v1", True), _pc("v1", True), _pc("v1", False, "combo"), _pc("v2", True))
    assert vm.runs_text(cells, "v1") == ("2 (1 제외)", 1)
    assert vm.runs_text(cells, "v2") == ("1", 0) and vm.runs_text(cells, "v9") == ("—", 0)
    pv = SimpleNamespace(issues=(), variants=("a", "b", "c"), cases=("x", "y", "z"), runnable=8, excluded=1)
    assert vm.count_text(pv) == "해석 8회 = 설계안 3 × 케이스 3 − 제외 1"
    assert vm.count_text(SimpleNamespace(**{**pv.__dict__, "excluded": 0, "runnable": 9})) == \
        "해석 9회 = 설계안 3 × 케이스 3"
    assert vm.count_text(pv, computing=True) == "해석 … 계산 중" and vm.count_text(None) == "해석 —"
    bad = SimpleNamespace(issues=(Issue(ErrorCode.INVALID_INPUT, "case_ids", "케이스 없음"),
                                  Issue(ErrorCode.INVALID_INPUT, "x", "경고", "warning")),
                          variants=(), cases=(), runnable=0, excluded=0)
    assert vm.count_text(bad) == "해석 — (설정 오류 1건)"


def test_combo_mark_and_split():
    assert vm.combo_mark(_pc("v", True)) == ("✓", "success")
    assert vm.combo_mark(_pc("v", False, "combo", "확정 안 됨", "미확정")) == ("⚠ 미확정", "warning")
    assert vm.combo_mark(_pc("v", False, "combo", "재확정 필요", "")) == ("⚠ 다시 확정 필요", "warning")
    assert vm.combo_mark(_pc("v", False, "card")) == ("✕ 카드", "danger")
    assert vm.combo_mark(_pc("v", False, "no_condition")) == ("✕", "danger")
    assert vm.split_combo("chit_m--pkg_b") == ("chit_m", "pkg_b")
    assert vm.split_combo("bend_m--pkg_a@3") == ("bend_m", "pkg_a")


# ---------------------------------------------------------------- 6 › 가상검증 결과 표

def _res_cell(v: str, c: str, status: str, metrics, observed=(), diff=(), code=None, detail="", note=""):  # noqa: ANN001
    return VerifyCellResult(v, c, "t", status, code, detail, "m--p", None, None, tuple(metrics), tuple(observed),
                            tuple(diff), None, note)


def test_result_rows_cases_by_variants_with_exclusions_and_impact():
    variants = (SimpleNamespace(variant_id="base", label="기본"), SimpleNamespace(variant_id="emc", label="EMC_A로"),
                SimpleNamespace(variant_id="thin", label="얇은 다이"))
    cases = (ResultCase("b_front", "bending.3point@1", "bend_m:front", "ds1",
                        ("max_load", "stiffness", "failure_displacement"), ("N", "N/mm", "mm")),
             ResultCase("c_new", "impact.chit@1", "chit_m", None, ("peak_force", "impulse"), ("N", "N·s")))
    cells = (
        _res_cell("base", "b_front", "ok", (("max_load", 412.0), ("stiffness", 1180.0), ("failure_displacement", 0.6)),
                  (("max_load", 405.0),), (("max_load", 1.7),)),
        _res_cell("emc", "b_front", "failed", (), code="NUMERICAL_FAILURE", detail="음수 체적"),
        _res_cell("thin", "b_front", "cancelled", ()),
        _res_cell("base", "c_new", "ok", (("peak_force", 1923.0), ("impulse", 0.0012))),
        _res_cell("emc", "c_new", "not_run", ()),
    )
    excluded = (CellExclusion("thin", "c_new", "combo", "조합(chit_m, pkg_b)이 확정되지 않았다", "chit_m--pkg_b"),)
    rows = vm.result_rows(SimpleNamespace(variants=variants, cases=cases, cells=cells, excluded=excluded))
    assert [(r.case_id, r.show_case, r.label) for r in rows] == [
        ("b_front", True, "기본"), ("b_front", False, "EMC_A로"), ("b_front", False, "얇은 다이"),
        ("c_new", True, "기본"), ("c_new", False, "EMC_A로"), ("c_new", False, "얇은 다이")]
    ok, failed, cancelled, impact, not_run, excl = rows
    assert (ok.max_text, ok.obs_text, ok.diff_text, ok.stiff_text, ok.status_text, ok.tone) == \
        ("412 N", "405 N", "+1.7%", "1180", "완료", "success")
    assert "최대 하중: 412 N · 시험 405 N · 차이 +1.7% [N]" in ok.tooltip and "확정 모델: m--p" in ok.tooltip
    assert (failed.status_text, failed.tone, failed.max_text) == ("실패 NUMERICAL_FAILURE", "danger", "—")
    assert "음수 체적" in failed.tooltip
    assert (cancelled.status_text, not_run.status_text) == ("취소", "미실행")
    assert (impact.max_text, impact.obs_text, impact.diff_text, impact.stiff_text) == ("1.92 kN", "—", "—", "—")
    assert (excl.status_text, excl.tone, excl.max_text) == ("제외(미확정)", "neutral", "—")
    assert "확정되지 않았다" in excl.tooltip and "chit_m--pkg_b" in excl.tooltip
    # 설계안 오류(제출 때 카드 문제) 행: 그 설계안의 모든 케이스가 제외(카드)
    bad = (CellExclusion("emc", "b_front", "card", "카드 사본 복사 실패"),)
    rows = vm.result_rows(SimpleNamespace(variants=variants[:2], cases=cases[:1], cells=cells[:1], excluded=bad))
    assert [r.status_text for r in rows] == ["완료", "제외(카드)"]


# ---------------------------------------------------------------- 편집 함수(원본 불변)

def _study() -> VerifyStudy:
    return VerifyStudy((VerifyVariant("base", "기본", "pkg_a"),
                        VerifyVariant("v2", "EMC C", "pkg_a", (CardOverride("emc", "mc-1"),))), ("b", "a"))


def test_add_remove_variant_numbering():
    s = _study()
    s2, vid = vm.add_variant(s, "pkg_a")
    assert vid == "v3" and s2.variants[-1] == VerifyVariant("v3", "설계안 3", "pkg_a")   # v2는 이미 있다
    s3, vid3 = vm.add_variant(vm.remove_variant(s2, "v2"), "pkg_b")
    assert vid3 == "v2" and s3.variants[-1].label == "설계안 2"                            # 빈 번호를 다시 쓴다
    taken = VerifyStudy((VerifyVariant("base", "설계안 2", "pkg_a"),), ("a",))
    assert vm.add_variant(taken, "pkg_a")[0].variants[-1] == VerifyVariant("v3", "설계안 3", "pkg_a")
    assert s == _study()                                                                   # 원본 불변


def test_package_override_cases_profile_edits():
    s = _study()
    s2, dropped = vm.set_package(s, "v2", "pkg_b", ("die", "sub"))
    assert dropped == ("emc",) and s2.variants[1].package_id == "pkg_b" and s2.variants[1].overrides == ()
    s3, kept = vm.set_package(s, "v2", "pkg_b", ("die", "emc"))
    assert kept == () and s3.variants[1].overrides == (CardOverride("emc", "mc-1"),)
    s4 = vm.set_override(s, "v2", "die", "mc-2")
    assert s4.variants[1].overrides == (CardOverride("die", "mc-2"), CardOverride("emc", "mc-1"))   # 재료 키 순
    assert vm.set_override(s4, "v2", "emc", None).variants[1].overrides == (CardOverride("die", "mc-2"),)
    assert vm.set_label(s, "base", "기준").variants[0].label == "기준"
    assert vm.set_cases(s, ("z", "a", "c"), ("a", "b", "c")).case_ids == ("a", "c", "z")    # 매니페스트 순, 모르는 건 뒤
    assert vm.set_profile(s, "mock_strict").profile_id == "mock_strict" and vm.set_profile(s, "").profile_id is None
    s5, gone = vm.drop_cases(s, ("a",))
    assert gone == ("b",) and s5.case_ids == ("a",)
    assert vm.drop_cases(s, ("a", "b")) == (s, ())
    with pytest.raises(KeyError):
        vm.set_label(s, "nope", "x")
    assert s == _study()
