"""2단계 변수 도식: 3점굽힘·소형충격 모두 '위치 조건'·'지그·치수' 탭 아래 같은 자리·같은 제목에 보이고(다른 탭에서는
숨김), 입력 칸을 누르면 그 변수를 강조한다. 지그 칸 0은 프로필 기본값으로 보인다(도식 없는 새 시험은
test_test_panel)."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.ui.bend_diagram import BendDiagram
from ap_pkg_matfit.ui.chit_diagram import ChitDiagram
from ap_pkg_matfit.ui.pages.test_panel import DIAGRAM_TABS, DIAGRAM_TITLE


def _visible_on(panel) -> list[str]:
    """변수 도식이 보이는 하위 탭(탭을 차례로 바꿔 본다)."""
    out = []
    for i, key in enumerate(panel.tab_keys()):
        panel.tabs.setCurrentIndex(i)
        if not panel.diagram_box.isHidden():
            out.append(key)
    return out


def test_both_tests_show_diagram_under_position_and_jig_tabs(make_window):
    model = make_window().pages["model"]
    bend, chit = model.bend, model.chit
    assert isinstance(bend.diagram, BendDiagram) and isinstance(chit.diagram, ChitDiagram)
    for p in (bend, chit):
        assert p.diagram_box.title() == DIAGRAM_TITLE
        assert p.tab_split.widget(0) is p.tabs and p.tab_split.widget(1) is p.diagram_box   # 탭 바로 아래
        assert _visible_on(p) == [k for k in p.tab_keys() if k in DIAGRAM_TABS] == ["conditions", "jig"]
    # 3D 옆 보조 보기에는 도식이 없다(굽힘 = 단면만, 소형충격 = 3D만)
    assert [chit.view_tabs.tabText(i) for i in range(chit.view_tabs.count())] == ["3D"]
    assert [bend.view_tabs.tabText(i) for i in range(bend.view_tabs.count())] == ["3D", "단면"]


def test_bend_diagram_follows_jig_and_condition_fields(make_window):
    bend = make_window().pages["model"].bend
    assert bend.new_method() == "bend_std"                                # 굽힘 칸은 시험 레시피(방법) 값
    bend.show_tab("jig")
    spins = bend.method_editor.spins["bending.3point@1"]
    bend._focus_changed(None, spins["support_span_mm"].lineEdit())      # 스핀 상자 안 글칸 → 부모 칸
    d = bend.diagram
    assert d.focus_key == "support_span_mm" and d.values["kind"] == "three_point"
    # 0 = 프로필 기본값: 도식은 기본값(10 mm)을 보이고 설명 줄에 '기본(프로필)'
    assert spins["support_span_mm"].value() == 0 and d.values["support_span_mm"] == 10.0
    assert d.value_text("support_span_mm") == "기본(솔버 실행 설정) 10"
    spins["support_span_mm"].setValue(12.5)                              # 고치면 바로 따라온다
    assert d.values["support_span_mm"] == 12.5 and d.value_text("support_span_mm") == "12.5"
    d.grab()
    # 위치 조건 행: 전면/후면·굽힘선·스팬 이동 칸 → 그 칸 키, 그 행 값(바꾸면 바로 저장)
    bend.show_tab("conditions")
    t = bend.conditions.table
    assert t.rowCount() >= 1
    side = t.cellWidget(0, 1)
    side.setCurrentIndex(side.findData("rear"))
    line = t.cellWidget(0, 2)
    line.setCurrentIndex(line.findData("along_length"))
    t.cellWidget(0, 3).setValue(1.5)
    for col, key in ((1, "orientation"), (2, "bend_line"), (3, "span_offset_mm")):
        w = t.cellWidget(0, col)
        bend._focus_changed(None, w.lineEdit() if col == 3 else w)
        assert d.focus_key == key
        d.grab()                                                         # 그리기 오류 없음
    assert (d.values["orientation"], d.values["bend_line"], d.values["span_offset_mm"]) == ("rear", "along_length", 1.5)
    assert d.value_text("orientation") == "후면" and "스팬 중심" in d.describe("span_offset_mm")
    assert d.values["support_span_mm"] == 12.5                           # 조건 저장이 지그 폼 편집을 지우지 않는다
    # 다른 칸(재질 콤보)은 도식 키가 없다
    assert bend.diagram_key(bend.method_editor.support_mat_combo) is None


@pytest.mark.parametrize("kind", ["three_point", "four_point"])
@pytest.mark.parametrize("line", ["along_width", "along_length"])
def test_bend_diagram_draws_every_key(qapp, kind, line):
    d = BendDiagram()
    d.resize(640, 280)
    d.set_values({"kind": kind, "support_span_mm": 10.0, "support_radius_mm": 1.0, "punch_radius_mm": 1.0,
                  "load_span_mm": 4.0, "jig_length_mm": 20.0, "defaults": ("support_radius_mm",),
                  "orientation": "front", "bend_line": line, "span_offset_mm": -0.5})
    for key in ("", "support_span_mm", "support_radius_mm", "punch_radius_mm", "load_span_mm", "jig_length_mm",
                "orientation", "bend_line", "span_offset_mm"):
        d.set_focus_key(key)
        assert d.grab().width() == 640
        assert not key or d.describe(key)
    assert d.value_text("support_radius_mm") == "기본(솔버 실행 설정) 1"


def test_chit_diagram_explains_position_fields(make_window):
    chit = make_window().pages["model"].chit
    chit.show_tab("conditions")
    for w, key in ((chit.point_a, "point.a"), (chit.point_b, "point.b"), (chit.load_combo, "load"),
                   (chit.side_combo, "side")):
        chit._focus_changed(None, w.lineEdit() if key.startswith("point") else w)
        assert chit.diagram.focus_key == key and chit.diagram.describe(key)
        chit.diagram.grab()
    assert "타점" in chit.diagram.describe("point.a") and chit.diagram.value_text("side") == ""
    chit.diagram.set_mode("bending", False)
    chit.diagram.set_values({**chit.diagram.values, "side": "rear"})
    assert "후면 굽힘" in chit.diagram.view_titles()[1]
    chit.diagram.grab()


def test_chit_diagram_shows_the_groove_offset(qapp):
    """음각 오프셋: 값이 있으면 옆 단면의 홈이 패키지보다 깊고, 칸을 누르면(0이어도) 틈을 강조한다."""
    def shot(offset, key="", side="rear"):
        d = ChitDiagram()
        d.resize(640, 280)
        d.set_mode("compression", False)
        d.set_values({"side": side, "plate.groove_offset_mm": offset})
        d.set_focus_key(key)
        assert "음각 오프셋" in d.describe("plate.groove_width_mm") and "틈" in d.describe("plate.groove_offset_mm")
        return d.grab().toImage()
    assert shot(0.0) != shot(0.05) and shot(0.05) == shot(0.2)          # 축척 없는 그림: 크기는 같다
    assert shot(0.0, "plate.groove_offset_mm") != shot(0.0)
    assert shot(0.0, side="front") == shot(0.05, side="front")


@pytest.mark.parametrize("load,side", [("compression", "front"), ("compression", "rear"), ("bending", "front"), ("bending", "rear"),
                                       ("direct", "front"), ("direct", "rear")])
def test_chit_diagram_shows_the_pin(qapp, load, side):
    """돌출 핀 값이 있으면 팁이 핀형으로 그려지고, 핀 칸을 누르면 그 치수선이 강조된다."""
    def shot(pin, key=""):
        d = ChitDiagram()
        d.resize(640, 280)
        d.set_mode(load, False)
        d.set_values({"side": side, "tip.pin_diameter_mm": pin, "tip.pin_length_mm": pin * 2})
        d.set_focus_key(key)
        return d.grab().toImage()
    plain, pin = shot(0.0), shot(4.0)
    assert plain != pin
    marked = [shot(4.0, k) for k in ("tip.pin_diameter_mm", "tip.pin_length_mm", "tip.length_mm", "tip.cap_radius_mm")]
    assert all(a != pin for a in marked) and all(a != b for i, a in enumerate(marked) for b in marked[i + 1:])
    d = ChitDiagram()
    assert "튀어나온" in d.describe("tip.pin_diameter_mm") and "둥근 끝을 포함" in d.describe("tip.pin_length_mm")


@pytest.mark.parametrize("load,groups", [("compression", ("plate", "pcb")), ("bending", ("supports", "pcb"))])
def test_chit_diagram_explains_material_fields(qapp, load, groups):
    """지그·PCB의 E·ν·ρ 칸: 설명 줄이 있고, 누르면 그 부품이 강조돼 그림이 달라진다."""
    d = ChitDiagram()
    d.resize(640, 280)
    d.set_mode(load, False)
    d.set_focus_key("")
    plain = d.grab().toImage()
    for group in groups:
        for name in ("e_mpa", "nu", "rho"):
            d.set_values({f"{group}.{name}": 0.3})
            d.set_focus_key(f"{group}.{name}")
            assert "재료의" in d.describe(f"{group}.{name}") and d.grab().toImage() != plain


def test_chit_diagram_draws_the_direct_mount(qapp):
    """직접 부착: 지그·PCB 없이 충격면 위의 패키지. 연결(TIED / 접촉만)과 앞뒤가 그림에 보이고, 설명에 지그·PCB가 나오지 않는다."""
    def shot(contact="tied", side="front", key=""):
        d = ChitDiagram()
        d.resize(640, 280)
        d.set_mode("direct", False)
        d.set_values({"side": side, "direct_contact": contact, "point.a": 1.0, "placement.offset_a_mm": 1.0})
        d.set_focus_key(key)
        assert "직접 부착" in d.view_titles()[1]
        for k in ("point.a", "point.b", "side", "tip.initial_gap_mm", "placement.offset_a_mm"):
            assert d.describe(k) and "PCB" not in d.describe(k)
        assert "TIED" in d.value_text("direct_contact") if contact == "tied" else "접촉만" in d.value_text("direct_contact")
        return d.grab().toImage()
    assert shot() != shot("automatic") and shot() != shot(side="rear")
    assert shot(key="direct_contact") != shot()
    for key in ("point.a", "placement.offset_b_mm", "tip.offset_a_mm", "tip.cap_radius_mm", "load"):
        shot(key=key)
