"""구멍 칸(`OpeningFields`, 계약 stage28-tape-impact §10): 모양을 바꾸면 그 모양의 칸만 보이고, 손대지 않은 값은 그대로 돌려준다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.ui.opening_fields import OpeningFields


@pytest.fixture
def box(qapp):  # noqa: ANN001, ANN201
    w = OpeningFields("구멍 [mm]", 104)
    w.seen = []
    w.edited.connect(lambda: w.seen.append(1))
    w.show()
    yield w
    w.close()


def _shown(w: OpeningFields) -> set[str]:
    return {k for k, sp in w.spins.items() if sp.isVisible()}


def test_only_the_fields_of_the_shape_show(box):
    box.set_opening(Opening("circle", 25.0))
    assert _shown(box) == {"diameter_mm", "offset_a_mm", "offset_b_mm"} and not box.seen
    box.shape_buttons["rect"].click()                                            # 새 칸은 지금 크기에서 채운다
    assert _shown(box) == {"size_a_mm", "size_b_mm", "offset_a_mm", "offset_b_mm"} and len(box.seen) == 1
    assert box.opening() == Opening("rect", None, 25.0, 25.0)
    box.shape_buttons["rect"].click()                                            # 같은 단추를 다시 눌러도 그대로다
    assert len(box.seen) == 1 and box.shape_buttons["rect"].isChecked()
    box.spins["size_b_mm"].setValue(18.0)
    box.shape_buttons["circle"].click()
    assert box.opening() == Opening("circle", 18.0)                              # 가로·세로 가운데 작은 쪽


def test_untouched_values_come_back_as_they_were(box):
    odd = Opening("rect", None, 24.12345, 900.0, 0.12345, -2.0)                  # 소수 자리와 범위 밖의 값
    box.set_opening(odd)
    assert box.opening() == odd and box.spins["size_b_mm"].value() == 900.0 and not box.seen
    box.spins["offset_b_mm"].setValue(1.5)
    assert box.opening() == Opening("rect", None, 24.12345, 900.0, 0.12345, 1.5) and box.seen


def test_field_names(box):
    assert box.key_of(box.shape_buttons["circle"]) == box.key_of(box.shape_buttons["rect"]) == "shape"
    assert all(box.key_of(sp) == name for name, sp in box.spins.items()) and box.key_of(box) is None
    assert box.focus_key("shape") is box.shape_buttons[box.shape] and box.focus_key("none") is None
    assert all(b.fontMetrics().horizontalAdvance(b.text()) < b.width() for b in box.shape_buttons.values())
