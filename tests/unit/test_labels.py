from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.domain import labels as L
from ap_pkg_matfit.domain.errors import ErrorCode


def test_every_enum_value_has_korean_name():
    for st in RunStatus:
        assert L.RUN_STATUS_KO[st.value] != st.value
    for m in MessageCode:
        assert L.MESSAGE_KO[m.value] != m.value
    for e in ErrorCode:
        assert L.ERROR_CODE_KO[e.value] != e.value


def test_other_tables_nonempty_and_translated():
    for table in (L.APPROVAL_KO, L.GATE_OUTCOME_KO, L.GATE_POLICY_KO, L.GATE_REASON_KO, L.RANK_OUTCOME_KO,
                  L.LOCK_MODE_KO, L.SEVERITY_KO, L.REPORT_STATUS_KO, L.VARIANT_STATUS_KO):
        assert table and all(k != v for k, v in table.items())
    assert set(L.RANK_OUTCOME_KO) == {"agree", "inversion", "tie", "undetermined"}
    assert L.RUN_STATUS_KO["gate_blocked"] == "합격 기준 미달로 멈춤"


def test_variant_status_covers_every_design_study_status():
    assert set(L.VARIANT_STATUS_KO) == {"ok", "partial", "failed", "not_evaluated"}


def test_label_fallback():
    assert L.label(L.RUN_STATUS_KO, "succeeded") == "성공"
    assert L.label(L.RUN_STATUS_KO, "unknown_code") == "unknown_code"
    assert L.label(L.RUN_STATUS_KO, RunStatus.FAILED) == "실패"


def test_error_text_formats():
    assert L.error_text(ErrorCode.INVALID_INPUT, "값이 비었습니다") == "입력 오류: 값이 비었습니다 (INVALID_INPUT)"
    assert L.error_text("ZZZ", "x") == "ZZZ: x"


def test_internal_error():
    t = L.internal_error("세대 불일치")
    assert t.startswith("프로그램 내부 오류입니다(세대 불일치).")
    assert "다시 시작" in t
