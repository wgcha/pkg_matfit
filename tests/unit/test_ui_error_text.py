"""오류 창·상태 문구 형식(`표시명: 메시지 (CODE)`)과 공용 표시 이름 재내보내기(단계 23)."""
from __future__ import annotations

from ap_pkg_matfit.agent import messages as agent_messages
from ap_pkg_matfit.domain import labels
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.ui import view_models as vm


def test_describe_error_uses_display_name_with_code_in_parentheses():
    text = vm.describe_error(MatfitError(ErrorCode.NOT_FOUND, "케이스 c1이 없다"))
    assert text == "찾을 수 없음: 케이스 c1이 없다 (NOT_FOUND)"


def test_describe_error_lists_issues_not_already_in_message():
    exc = MatfitError(ErrorCode.INVALID_INPUT, "입력이 틀렸다", issues=(Issue("error", "a.b", "값이 없다"),))
    lines = vm.describe_error(exc).splitlines()
    assert lines[0] == "입력 오류: 입력이 틀렸다 (INVALID_INPUT)" and lines[1] == "  a.b: 값이 없다"


def test_describe_error_unexpected_exception_is_internal_error():
    assert vm.describe_error(ValueError("x")) == "프로그램 내부 오류: ValueError: x (INTERNAL)"


def test_describe_error_does_not_repeat_internal_error_heading():
    message = labels.internal_error("tell")
    assert vm.describe_error(MatfitError(ErrorCode.INTERNAL, message)) == f"{message} (INTERNAL)"


def test_view_model_labels_are_the_shared_mappings():
    assert vm.STATUS_LABELS is labels.RUN_STATUS_KO and vm.APPROVAL_LABELS is labels.APPROVAL_KO
    assert vm.MESSAGE_LABELS is labels.MESSAGE_KO
    assert vm.status_label("gate_blocked") == "합격 기준 미달로 멈춤" and vm.message_label("JOB_STARTED") == "해석 시작"


def test_agent_internal_error_is_the_shared_one():
    assert agent_messages.internal_error("x") == labels.internal_error("x")


def test_cli_has_no_private_label_tables():
    import ap_pkg_matfit.cli as cli
    assert not [n for n in vars(cli) if n in ("_RUN_STATUS_KO", "_APPROVAL_KO", "_MESSAGE_KO", "_ERROR_KO")]
