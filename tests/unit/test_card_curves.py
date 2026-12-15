"""단계 18 L2: 재료카드 화면 표시용 곡선·표 블록 읽기(`card_curves`) — 합성 카드만."""
from __future__ import annotations

from ap_pkg_matfit.application.material_card_library import CardCurve, card_curves
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from tests.fixtures.material_card_files import CURVE_E, ELASTIC_A, TABLE_F, hardening_card


def test_fixed_width_curve_with_title():
    (c,) = card_curves(CURVE_E)
    assert c == CardCurve("*DEFINE_CURVE", 2001, ((0.0, 300.0), (0.1, 380.0), (1.0, 450.0)))


def test_table_and_comma_curves_in_order():
    got = card_curves(TABLE_F)
    assert [(c.keyword, c.curve_id) for c in got] == [("*DEFINE_TABLE", 3001), ("*DEFINE_CURVE", 3101),
                                                     ("*DEFINE_CURVE", 3102)]
    assert got[0].points == ((0.001, 3101.0), (100.0, 3102.0))
    assert got[2].points == ((0.0, 260.0), (1.0, 390.0))          # 쉼표 형식


def test_normalized_card_text_and_no_curves():
    """가져오기 판독기가 정규화한 card.k 텍스트(경화식 카드의 LCSS 곡선)도 같은 규칙으로 읽는다."""
    (parsed,) = LsDynaMaterialCardReader().split(hardening_card().encode("utf-8"), "hr.k")
    (c,) = card_curves(parsed.text)
    assert c.curve_id == parsed.curves[0] and len(c.points) > 10 and c.points[0][0] == 0.0
    assert card_curves(ELASTIC_A) == ()
    assert card_curves("*DEFINE_CURVE\n$ only comment\n") == ()
    assert card_curves("*DEFINE_CURVE\n   bad_id\n 0.0 1.0\n") == ()   # 읽히지 않는 ID 줄: 블록을 뺀다
