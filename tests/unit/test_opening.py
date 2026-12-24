"""판의 구멍(원형·사각)의 간격 계산과 검사(계약 stage28-tape-impact §5). 치수는 모두 일반 예시값이다."""
from __future__ import annotations

import math

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.opening import Opening, circle_gap, edge_gap, normalized, opening_issues

CIRCLE = Opening("circle", 25.0)
RECT = Opening("rect", size_a_mm=25.0, size_b_mm=25.0)


@pytest.mark.parametrize(("d", "edge", "circle"), [
    ((0.0, 0.0), (2.0, 2.0), (2.5, 2.5)),
    ((1.0, -0.5), (1.0, 1.0), (2.5 - math.hypot(1.0, 0.5), 1.5)),
    ((-3.0, 4.0), (-2.0, -2.0), (-2.5, -1.5)),
])
def test_gaps_of_both_shapes(d, edge, circle):
    """`edge` = 반폭 14.5인 사각까지, `circle` = 반지름 10인 원이 지날 때. (원형, 사각) 순."""
    assert (edge_gap(CIRCLE, *d, 14.5, 14.5), edge_gap(RECT, *d, 14.5, 14.5)) == pytest.approx(edge)
    assert (circle_gap(CIRCLE, *d, 10.0), circle_gap(RECT, *d, 10.0)) == pytest.approx(circle)


def test_each_side_of_a_long_hole_counts():
    slot = Opening("rect", size_a_mm=20.0, size_b_mm=30.0)
    assert edge_gap(slot, 0.0, 0.0, 14.5, 16.0) == 1.0 and edge_gap(slot, 0.0, 0.0, 11.0, 30.0) == 1.0
    assert circle_gap(slot, 0.0, 4.0, 9.0) == 1.0 and circle_gap(slot, 0.0, 6.5, 8.0) == 0.5


def test_unused_sizes_are_cleared():
    mixed = Opening("circle", 25.0, 20.0, 30.0, 1.0, -1.0)
    assert normalized(mixed) == Opening("circle", 25.0, offset_a_mm=1.0, offset_b_mm=-1.0)
    assert normalized(Opening("rect", 25.0, 20.0, 30.0)) == Opening("rect", None, 20.0, 30.0)
    assert normalized(RECT) == RECT


@pytest.mark.parametrize(("o", "fields", "text"), [
    (CIRCLE, [], ""), (RECT, [], ""),
    (Opening("circle", 25.0, size_a_mm=-1.0), [], ""),                       # 쓰지 않는 치수는 보지 않는다
    (Opening("circle", 0.1, offset_a_mm=100.0, offset_b_mm=-100.0), [], ""),
    (Opening("circle"), ["diameter_mm"], "구멍 지름 값이 비어 있습니다"),
    (Opening("circle", 25.0, offset_b_mm=100.5), ["offset_b_mm"], "-100 ~ 100 mm"),
    (Opening("rect", 25.0, 600.0, math.nan), ["size_a_mm", "size_b_mm"], "0.1 ~ 500 mm"),
    (Opening("slot", 25.0), ["shape"], "circle, rect"),
])
def test_issues_name_the_field_and_the_range(o, fields, text):
    issues = opening_issues(o, "spec.jig_plate.opening")
    assert [(i.code, i.path) for i in issues] == [
        (ErrorCode.INVALID_INPUT, f"spec.jig_plate.opening.{f}") for f in fields]
    assert all(text in i.message for i in issues)
