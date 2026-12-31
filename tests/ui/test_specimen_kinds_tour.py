"""2. 모델 › 시편 설계 탭에서 시험마다의 시편을 같은 방식으로 다루는가(사용자 요구 "시편탭에 각 시험별 시편 설계하는것도 잘
확인하거"): 빈 프로젝트에서 PKG(적층) → 테이프 DCB·ENF·듀폰 프레임 → 압축 원기둥·직육면체·원뿔대를 차례로 만들고, 고치기 →
떠날 때 취소·버림·저장, 복사, 삭제, 다시 열기를 같은 단추·같은 글로 확인한다. 압축 시험은 등록 고정 장치로 켠다. 치수·재료 값은
모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

from ap_pkg_matfit.domain.geometry import is_specimen
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO
from tests.fixtures.compression import attach_compression
from tests.fixtures.specimen_dialogs import confirm_manage

# (쪽, 종류·모양, 만들 때의 ID, 고칠 칸, 새 값). 원뿔대는 윗면을 아랫면보다 넓게 고친다
TOUR = (("tape", "dcb", "dcb", "length_spin", 160.0), ("tape", "enf", "enf", "width_spin", 20.0),
        ("tape", "dupont", "dupont", "panel_thickness_spin", 2.5),
        ("compression", "cylinder", "cyl", "height_spin", 15.0), ("compression", "box", "box", "width_spin", 8.0),
        ("compression", "frustum", "frustum", "top_diameter_spin", 14.0))
FIELD = {"length_spin": "length_mm", "width_spin": "width_mm", "panel_thickness_spin": "panel_thickness_mm",
         "height_spin": "height_mm", "top_diameter_spin": "top_diameter_mm"}


def _saved(app, package_id: str, field: str) -> float:
    """저장된 시편의 치수 하나."""
    p = app.project_service.load().package(package_id)
    return getattr(p.tape or p.frame or p.compression, field)


def _visible(mp) -> dict[str, bool]:
    return {k: b.isVisibleTo(mp) for k, b in mp.side_buttons.items()}


def test_every_specimen_kind_is_made_changed_copied_deleted_and_reopened_the_same_way(make_window, project, compression):
    app = project.app()
    attach_compression(app)
    ps = app.project_service
    ps.save(replace(ps.load(), packages=(), specimens=(), cases=()))
    mp = make_window(app).pages["model"]
    editors = {"tape": mp.coupon_editor, "compression": mp.compression_editor}
    asked: list[str] = []

    def answer(choice: str) -> None:
        mp.confirm_switch = lambda target: asked.append(target) or choice

    # ---- PKG: [새로 만들기] → 고치기 → 다른 쪽으로 갈 때 취소·저장
    assert mp._side == "pkg" and not mp.pkg_copy_btn.isEnabled() and _visible(mp) == dict.fromkeys(mp.side_buttons, False)
    assert mp.new_package() == "pkg_a"
    mp.package_editor.length_spin.setValue(16.0)
    assert mp.unsaved_package() and mp._pkg_step()[0] == REDO
    answer("cancel")
    assert not mp.show_side("tape") and mp._side == "pkg" and mp.unsaved_package()
    answer("save")
    assert mp.show_side("tape") and ps.load().package("pkg_a").length_mm == 16.0 and asked == ["테이프 시편", "테이프 시편"]
    assert _visible(mp) == {"pkg": True, "tape": True, "compression": False}           # 보는 쪽 + PKG

    for side, kind, made, field, value in TOUR:
        ed = editors[side]
        assert mp.show_side(side) and mp._side == side and mp.pkg_save_btn.text() == "시편 저장"
        if side == "tape":
            assert ed.select_kind(kind) and ed.coupon_id == ""                         # 종류 단추: 그 종류는 아직 없다
            assert ed.new_coupon() == made
        elif not ed.coupon_id:
            ed.shape_combo.setCurrentIndex(ed.shape_combo.findData(kind))              # 시편이 없으면 만들 모양을 고른다
            assert not mp.unsaved_package() and ed.new_coupon() == made
        else:                                                                          # 모양을 바꾸면 연 시편의 편집이다
            was = ed.coupon_id
            ed.shape_combo.setCurrentIndex(ed.shape_combo.findData(kind))
            assert mp.unsaved_package()
            answer("discard")
            assert ed.new_coupon() == made and asked[-1] == "새 시편"
            assert ps.load().package(was).compression.shape != kind                    # 버린 모양 바꾸기는 남지 않는다
        assert ed.coupon_id == made and ed.note.text().startswith(f"시편 {made}을(를) 만들었습니다.")
        assert _visible(mp)[side] and _visible(mp)["pkg"]
        # 고치기 → 미저장 → 떠날 때 취소(그대로)·버림(저장본으로)·저장
        before = _saved(app, made, FIELD[field])
        getattr(ed, field).setValue(value)
        assert mp.unsaved_package() and mp._coupon_step(side)[0] == REDO, kind
        assert ed.check_now() and mp.pkg_save_btn.isEnabled(), (kind, ed.note.text())
        answer("cancel")
        assert not mp.show_side("pkg") and getattr(ed, field).value() == value
        answer("discard")
        assert mp.show_side("pkg") and _saved(app, made, FIELD[field]) == before
        assert mp.show_side(side) and ed.coupon_id == made and getattr(ed, field).value() == before
        getattr(ed, field).setValue(value)
        answer("save")
        assert mp.show_side("pkg") and _saved(app, made, FIELD[field]) == value, kind
        assert mp._coupon_step(side)[0] == DONE
        # 복사·ID 변경·삭제(바로 저장, 같은 글)
        assert mp.show_side(side) and ed.coupon_id == made
        copy = f"{made}_2"
        assert ed.copy_coupon() == copy and ed.note.text() == f"시편 복사: {made} → {copy}(저장됨)."
        assert _saved(app, copy, FIELD[field]) == value
        confirm_manage(mp, new_id="other")
        ed.rename_btn.click()
        assert ed.coupon_id == "other" and ed.note.text() == f"{copy}의 ID를 other(으)로 바꿨습니다."
        assert _saved(app, "other", FIELD[field]) == value and ps.load().package(copy) is None
        confirm_manage(mp, new_id=copy)
        assert mp.rename_open() == copy == ed.coupon_id
        assert ed.delete_coupon() and ed.note.text() == f"시편 {copy}을(를) 삭제했습니다."
        assert ps.load().package(copy) is None and ps.load().package(made) is not None

    # ---- 시편 설계 탭 밖 목록: PKG 콤보·3점굽힘·소형충격 대상에는 PKG만
    assert [mp.pkg_combo.itemData(i) for i in range(mp.pkg_combo.count())] == ["pkg_a"]
    assert mp.bend.new_method() and mp.bend.applies.packages == mp.chit.applies.packages == ["pkg_a"]
    specimens = sorted(p.package_id for p in ps.load().packages if is_specimen(p))
    assert specimens == sorted(made for *_x, made, _f, _v in TOUR)

    # ---- 다시 열기: 새 창에서 모든 쪽·모든 시편이 저장한 값으로
    mp2 = make_window(app).pages["model"]
    assert mp2._side == "pkg" and _visible(mp2) == {"pkg": True, "tape": True, "compression": True}
    assert mp2.package_editor.length_spin.value() == 16.0
    for side, kind, made, field, value in TOUR:
        ed = {"tape": mp2.coupon_editor, "compression": mp2.compression_editor}[side]
        assert mp2.show_side(side)
        if side == "tape":
            assert ed.select_kind(kind)
        assert ed.select_coupon(made) or ed.coupon_id == made
        assert getattr(ed, field).value() == value and not mp2.unsaved_package(), kind
        if side == "compression":
            assert ed.shape == kind
