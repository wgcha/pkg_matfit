"""단계 36: 5번 탭 파라미터 카드 진행 줄 — 해석 중 후보와 동시 해석 칸을 기다리는 후보 수를 나눠 보인다."""
from __future__ import annotations

from ap_pkg_matfit.ui.widgets import ParamCard


def test_progress_line_shows_running_and_queued(qapp):
    card = ParamCard()
    card.set_progress(3, 20, ["c0004", "c0005"], 13)
    assert card.progress_label.text() == "시도 3/20회 · 해석 중 c0004, c0005 · 대기 13개"
    card.set_progress(3, 20, ["c0004", "c0005"])                       # 대기 없음(회차 단위 계획·마지막 후보)
    assert card.progress_label.text() == "시도 3/20회 · 해석 중 c0004, c0005"
    card.set_progress(0, 0, [], 0)
    assert card.progress_label.isHidden()
