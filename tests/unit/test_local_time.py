"""사람에게 보이는 시각 = 서울 시간(KST): PC 시간대 설정과 상관없이 UTC 저장 값을 +9시간으로 보인다(2026-12-31)."""
from __future__ import annotations

import os
import sys
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.material_card_library import _run_mmdd
from ap_pkg_matfit.domain.local_time import SEOUL, id_stamp, now_seoul, parse_utc, seoul_text, to_seoul
from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui import verify_model as vm
from ap_pkg_matfit.ui.view_models import run_time_text


@pytest.mark.parametrize(("text", "shown"), [
    ("2026-12-31T09:09:45.123456Z", "2026-12-31 18:09:45"),
    ("2026-12-31T09:09:45Z", "2026-12-31 18:09:45"),
    ("2026-12-31T09:09:45+00:00", "2026-12-31 18:09:45"),
    ("2026-12-31T09:09", "2026-12-31 18:09:00"),                # 시간대 없음 = UTC(저장 규칙)
    ("20261231T090945Z", "2026-12-31 18:09:45"),                # 실행 ID 속 숫자
    ("2026-12-31T15:30:00Z", "2027-01-01 00:30:00"),            # 서울은 다음 날
    ("2026-12-31T18:09:45+09:00", "2026-12-31 18:09:45"),       # 이미 서울 시각이면 그대로
])
def test_seoul_text_adds_nine_hours(text, shown):
    assert seoul_text(text) == shown
    assert to_seoul(text).utcoffset() == timedelta(hours=9)


@pytest.mark.parametrize("bad", ["", None, "x", "2026-12-31", "2026-13-40T99:00:00Z"])
def test_unreadable_text_is_kept_or_defaulted(bad):
    assert parse_utc(bad) is None and to_seoul(bad) is None
    assert seoul_text(bad) == str(bad or "") and seoul_text(bad, default="-") == "-"


def test_id_stamp_and_now():
    assert id_stamp("run-20261231T090945Z-ab12cd") == "20261231T090945Z"
    assert id_stamp("dec-20261231T090945Z-0011aabb") == "20261231T090945Z"
    assert id_stamp("run-x-y") == "" and id_stamp("plain") == "" and id_stamp("") == ""
    assert now_seoul().utcoffset() == timedelta(hours=9) and SEOUL.tzname(None) == "KST"


@pytest.fixture
def utc_pc(monkeypatch):
    """PC 시간대가 UTC인 경우(사용자 PC에서 9시간 늦게 보이던 상황). tzset이 없는 Windows는 시간대를 못 바꾼다."""
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset 없음(Windows)")
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.skipif(sys.platform == "win32", reason="time.tzset 없음")
def test_display_is_seoul_even_on_utc_pc(utc_pc):
    assert os.environ["TZ"] == "UTC"
    assert run_time_text("2026-12-31T09:09:45Z", "x") == "12-31 18:09"
    assert run_time_text("", "run-20261231T090945Z-ab12cd") == "12-31 18:09"
    assert run_time_text("2026-12-31T15:30:00Z", "x") == "01-01 00:30"


def test_lists_and_logs_use_seoul_dates():
    ev = SimpleNamespace(time_utc="2026-12-31T09:09:45.5Z", detail="")
    assert vm.cell_log_line(ev, "잡 완료") == "[18:09:45] 잡 완료"
    rows = [SimpleNamespace(run_id="run-20261231T150000Z-aa", created_utc="2026-12-31T15:00:00Z"),   # 서울 1월 1일
            SimpleNamespace(run_id="run-20261231T160000Z-bb", created_utc=""),                       # run_id로
            SimpleNamespace(run_id="run-20261231T010000Z-cc", created_utc="2026-12-31T01:00:00Z")]
    assert vm.run_labels(rows) == {"run-20261231T150000Z-aa": "v-0101-01", "run-20261231T160000Z-bb": "v-0101-02",
                                   "run-20261231T010000Z-cc": "v-1231-01"}
    v = SimpleNamespace(rev=2, builtin=False, registered_utc="2026-12-22T16:00:00Z", note="")
    assert rm.version_text(v) == "v2 · 2026-12-23"


def test_card_name_date_is_seoul_day():
    assert _run_mmdd("run-20261214T090000Z-a1b2c3") == "1214"
    assert _run_mmdd("run-20261231T150000Z-a1b2c3") == "0101"          # 서울 1월 1일 00시에 낸 실행
