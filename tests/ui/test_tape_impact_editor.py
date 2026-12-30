"""지그·치수 폼(`TapeImpactEditor`, 계약 stage28-tape-impact §10): 읽은 값 보존, 묶음 아래의 검사 글, 도식으로 가는 칸 이름."""
from __future__ import annotations

from dataclasses import fields, replace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ap_pkg_matfit.domain.dupont_spec import TapeImpactMethod, default_spec
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.ui.pages.tape_impact_editor import OTHER_TEXT, TapeImpactEditor
from ap_pkg_matfit.ui.pages.tape_shear_editor import TapeShearEditor

OPENING = "jig_plate.opening."


def _method(spec=None) -> TapeImpactMethod:  # noqa: ANN001
    return TapeImpactMethod("m", None, spec or default_spec())  # type: ignore[arg-type]


@pytest.fixture
def ed(qapp):  # noqa: ANN001, ANN201
    w = TapeImpactEditor()
    w.seen = []
    w.edited.connect(lambda: w.seen.append(1))
    return w


def test_form_gives_back_what_was_not_touched(ed):
    base = default_spec()
    assert not ed.isEnabled() and ed.method() is None
    odd = replace(base, supports=replace(base.supports, thickness_mm=15.12345, span_mm=2000.0,
                                         material=replace(base.supports.material, e_mpa=123456.0)),
                  jig_plate=replace(base.jig_plate, opening=Opening("rect", None, 24.12345, 20.0)),
                  contacts=replace(base.contacts, friction=0.1234567))
    m = _method(odd)
    ed.load(m)
    assert ed.isEnabled() and not ed.dirty and not ed.seen and ed.method() is m and ed.spec() == odd
    assert ed.fields["supports.material"].currentText() == OTHER_TEXT                     # 목록에 없는 재질도 그대로 둔다
    ed.fields["tip.length_mm"].setValue(18.0)
    assert ed.dirty and ed.seen and ed.method().spec == replace(odd, tip=replace(odd.tip, length_mm=18.0))
    ed.mark_saved(ed.method())
    assert not ed.dirty and ed.spec().tip.length_mm == 18.0


def test_every_value_of_the_test_has_a_field(ed):
    """시험 조건의 값마다 칸이 하나 있다. 칸이 없는 것은 자동으로 정하는 팁의 메쉬와 검사 기준, 소형충격만 쓰는 돌출 핀뿐이다."""
    ed.load(_method())
    spec, have = default_spec(), {*ed.fields, *(OPENING + n for n in ed.opening.spins), OPENING + "shape"}
    want = {f.name for f in fields(spec) if f.name.startswith("specimen_offset")}
    for part in ("supports", "jig_plate", "tip", "contacts", "mesh"):
        want |= {f"{part}.{f.name}" for f in fields(getattr(spec, part))}
    want |= {OPENING + f.name for f in fields(Opening)}
    auto = {k for k in want - have if k.startswith("mesh.tip_") or k in ("mesh.max_aspect_ratio", "mesh.min_scaled_jacobian")}
    assert want - have - auto == {"jig_plate.opening", "tip.pin_diameter_mm", "tip.pin_length_mm"} and have <= want
    assert all(ed.key_of(w) == k for k, w in ed.fields.items())
    assert ed.key_of(ed.opening.spins["size_a_mm"]) == OPENING + "size_a_mm"
    assert ed.focus_key(OPENING + "offset_a_mm") is ed.opening.spins["offset_a_mm"] and ed.focus_key("no.such") is None


def test_flat_tip_is_zero(ed):
    ed.load(_method())
    cap = ed.fields["tip.cap_radius_mm"]
    assert cap.text() == "평평" and ed.spec().tip.cap_radius_mm is None
    cap.setValue(30.0)
    assert ed.spec().tip.cap_radius_mm == 30.0
    cap.setValue(0.0)
    assert ed.spec().tip.cap_radius_mm is None


def test_checks_show_below_their_group(ed):
    ed.load(_method())
    assert all(m.isHidden() for m in ed.messages.values())
    ed.fields["tip.diameter_mm"].setValue(27.0)                                  # 구멍보다 큰 팁
    assert "구멍 가장자리에" in ed.messages["tip"].text() and ed.messages["tip"].text().startswith("오류:")
    ed.fields["tip.diameter_mm"].setValue(20.0)
    assert ed.messages["tip"].isHidden()
    # 시편을 알면 함께 본다: 구멍이 테이프 안쪽 변보다 크면 구멍 묶음에
    ed.opening.spins["diameter_mm"].setValue(31.0)
    assert ed.messages["opening"].isHidden()
    ed.set_frame("frame_a", new_frame())
    assert not ed.messages["opening"].isHidden()
    ed.opening.spins["diameter_mm"].setValue(25.0)
    ed.set_frame("frame_a", replace(new_frame(), tape_width_mm=40.0))
    assert "시편 frame_a: " in ed.messages["specimen"].text()


@pytest.mark.parametrize("editor", [TapeImpactEditor, TapeShearEditor])
def test_an_erased_cap_radius_is_flat(qapp, editor):
    """끝 R을 지우고 Enter를 누르거나 다른 칸으로 가면 평평이다. 다른 칸은 지우면 앞의 값으로 돌아간다."""
    w = editor()
    w.load(_method())
    cap, length = w.fields["tip.cap_radius_mm"], w.fields["tip.length_mm"]
    for leave in (lambda c: QTest.keyClick(c, Qt.Key_Return), lambda c: QApplication.sendEvent(c, QFocusEvent(QEvent.FocusOut))):
        cap.setValue(30.0)
        assert w.spec().tip.cap_radius_mm == 30.0
        cap.selectAll()
        QTest.keyClick(cap, Qt.Key_Backspace)
        leave(cap)
        assert cap.text() == "평평" and w.spec().tip.cap_radius_mm is None
    before = length.value()
    length.selectAll()
    QTest.keyClick(length, Qt.Key_Backspace)
    QTest.keyClick(length, Qt.Key_Return)
    assert length.value() == before
