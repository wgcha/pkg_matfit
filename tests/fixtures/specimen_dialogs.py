"""시편 설계 탭의 [ID 변경]·[삭제] 창을 `exec` 없이 답하는 도우미(단계 41)."""
from __future__ import annotations

from typing import Any


def confirm_manage(page: Any, new_id: str = "") -> None:
    """창이 뜨면 확인한다: [ID 변경]은 `new_id`를 넣고, [삭제]는 케이스도 함께 지운다고 체크한다."""
    def answer(dlg: Any) -> None:
        if hasattr(dlg, "id_edit"):
            dlg.id_edit.setText(new_id)
        else:
            dlg.cases_check.setChecked(True)
        assert dlg.submit(), dlg.message.text()
    page.run_manage_dialog = answer


def cancel_manage(page: Any) -> list[Any]:
    """창이 뜨면 취소한다. 반환 = 떴던 창(뜰 때마다 쌓인다)."""
    seen: list[Any] = []
    page.run_manage_dialog = seen.append
    return seen
