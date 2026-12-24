"""2단계 방법·조합 화면의 Qt 없는 계산(`ui/combo_model.py`, 단계 18 E): '변경됨' 판정 키, 미리보기 칸 글, 단계 표시줄,
상태 배지, 안내 띠, 방법 콤보 글, 검사 행. 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

from ap_pkg_matfit.application.recipe_combos import ComboStatus
from ap_pkg_matfit.application.tape_recipes import TapeMethod
from ap_pkg_matfit.domain.errors import ErrorCode, Issue
from ap_pkg_matfit.domain.geometry import tape_package
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.ui import combo_model as cm
from tests.fixtures.combo_project import BEND_METHOD, PKG_A, PKG_B


def _st(p: str, state: str, reason: str = "", h: str | None = None, m: str = "bend_std") -> ComboStatus:
    return ComboStatus("bend", m, p, f"{m}--{p}", state, reason, h, ())     # type: ignore[arg-type]


def _pv(p: str, *results: tuple[str, bool], key: str = "k") -> cm.PackagePreview:
    conds = tuple(cm.ConditionPreview(k, (cm.CheckLine("mid_span_gap", ok, 0.1, "0.01"),)) for k, ok in results)
    return cm.PackagePreview(p, conds, key)


# ---------------------------------------------------------------- '변경됨' 키

def test_method_key_ignores_applies_note_and_library_ref_but_not_friction():
    base = cm.method_key(BEND_METHOD)
    assert cm.method_key(replace(BEND_METHOD, library_ref="bend3_std@2:0123456789ab")) == base     # 단계 25
    assert cm.method_key(replace(BEND_METHOD, applies_to=("pkg_a",), note="memo")) == base
    assert cm.method_key(replace(BEND_METHOD, friction_static=0.2)) != base


def test_change_key_combines_method_and_package_geometry():
    a, b = cm.change_key(BEND_METHOD, PKG_A), cm.change_key(BEND_METHOD, PKG_B)
    assert a != b and a.split(":")[0] == b.split(":")[0]
    assert cm.change_key(BEND_METHOD, None).endswith(":")


def test_change_key_of_a_coupon_sees_only_the_values_it_uses():
    """ENF 지그·마찰을 고쳐도 DCB 미리보기는 '변경됨'이 아니다(반대도). 메쉬는 둘 다 쓴다."""
    method = TapeMethod("tape_std", applies_to=("dcb", "enf"))
    dcb, enf = (tape_package(k, default_coupon(k)) for k in ("dcb", "enf"))
    jig = method.jig

    def changed(new_jig) -> list[bool]:  # noqa: ANN001
        new = replace(method, jig=new_jig)
        return [cm.change_key(new, p) != cm.change_key(method, p) for p in (dcb, enf)]
    assert changed(replace(jig, enf=replace(jig.enf, span_mm=90.0))) == [False, True]
    assert changed(replace(jig, friction_static=0.2)) == [False, True]
    assert changed(replace(jig, dcb=replace(jig.dcb, block_length_mm=16.0))) == [True, False]
    assert changed(replace(jig, mesh=replace(jig.mesh, size_x_mm=2.0))) == [True, True]


def test_preview_text_states():
    assert cm.preview_text(None, "x") == ""
    ok = _pv("pkg_a", ("front", True), ("rear", True))
    assert cm.preview_text(ok, "k") == "통과 2/2"
    assert cm.preview_text(ok, "other") == "변경됨"
    bad = _pv("pkg_a", ("front", True), ("rear", False))
    assert cm.preview_text(bad, "k") == "실패 · rear: mid_span_gap"
    err = cm.PackagePreview("pkg_a", (cm.ConditionPreview("front", (), "지지 스팬이 PKG보다 길다"),), "k")
    assert not err.passed and cm.preview_text(err, "k") == "실패 · front: 지지 스팬이 PKG보다 길다"


# ---------------------------------------------------------------- 단계·배지·안내 띠

def _steps(**kw):
    args = dict(method_id="bend_std", dirty=False, issues=(), pkg_dirty=False, applies=("pkg_a", "pkg_b"),
                previews={}, keys={"pkg_a": "k", "pkg_b": "k"}, statuses={})
    args.update(kw)
    return cm.combo_steps(**args)


def test_combo_steps_no_method_and_condition_step():
    s1, s2, s3 = _steps(method_id=None)
    assert (s1.state, s1.text) == (cm.TODO, "시험 레시피 없음") and s2.text == s3.text == ""
    assert _steps()[0] == cm.Step(cm.DONE, "저장됨")
    assert _steps(dirty=True)[0].text == "미저장"
    errs = (Issue(ErrorCode.INVALID_INPUT, "conditions", "조건이 없다"),
            Issue(ErrorCode.INVALID_INPUT, "applies_to.pkg_b", "PKG 오류"))      # 적용 PKG 오류는 ②의 몫
    s1 = _steps(issues=errs)[0]
    assert (s1.state, s1.text, s1.detail) == (cm.REDO, "입력 오류 1", "조건이 없다")


def test_combo_steps_preview_and_confirm_counts():
    s2 = _steps(pkg_dirty=True)[1]
    assert (s2.state, s2.text) == (cm.REDO, "PKG 미저장")
    assert _steps(applies=())[1].text == "대상 PKG 없음"
    pv = {"pkg_a": _pv("pkg_a", ("front", True)), "pkg_b": _pv("pkg_b", ("front", False))}
    s2 = _steps(previews=pv)[1]
    assert (s2.state, s2.text) == (cm.REDO, "통과 1/2 · 실패 1")
    s2 = _steps(previews={"pkg_a": pv["pkg_a"]}, keys={"pkg_a": "old", "pkg_b": "k"})[1]
    assert s2.text == "통과 0/2"                                     # 미리본 뒤 바뀐 결과는 세지 않는다
    sts = {"pkg_a": _st("pkg_a", "확정", h="a" * 64), "pkg_b": _st("pkg_b", "재확정 필요", "PKG pkg_b 형상 변경")}
    _s1, s2, s3 = _steps(previews={"pkg_a": pv["pkg_a"]}, statuses=sts)
    assert s2.text == "통과 1/2"                                     # 확정 조합은 통과로 센다
    assert (s3.state, s3.text) == (cm.REDO, "확정 1/2 (pkg_b 다시 확정 필요)")
    sts["pkg_b"] = _st("pkg_b", "확정", h="b" * 64)
    assert _steps(statuses=sts)[2] == cm.Step(cm.DONE, "확정 2/2")
    assert _steps(statuses=sts)[1].state == cm.DONE


def test_combo_badge_states():
    sts = {"pkg_a": _st("pkg_a", "확정", h="a" * 64), "pkg_b": _st("pkg_b", "미확정")}
    base = dict(method_id="bend_std", dirty=False, applies=("pkg_a", "pkg_b"))
    assert cm.combo_badge(**{**base, "method_id": None}, statuses={}) == ("no_method", "")
    assert cm.combo_badge(**{**base, "dirty": True}, statuses=sts) == ("unsaved", "")
    assert cm.combo_badge(**base, statuses=sts) == ("combo_part", "1/2")
    assert cm.combo_badge(**base, statuses={}) == ("combo_none", "")
    sts["pkg_b"] = _st("pkg_b", "확정", h="b" * 64)
    assert cm.combo_badge(**base, statuses=sts) == ("combo_done", "2/2")
    sts["pkg_b"] = _st("pkg_b", "재확정 필요")
    assert cm.combo_badge(**base, statuses=sts) == ("redo", "")


def test_redo_notice_and_method_label():
    sts = [_st("pkg_a", "확정", h="a" * 64), _st("pkg_b", "재확정 필요", "PKG pkg_b 형상이 바뀌었다"),
           _st("pkg_a", "미확정", m="bend_alt")]
    assert cm.redo_notice(sts[:1]) == ""
    note = cm.redo_notice(sts)
    assert note.startswith("⚠ 다시 확정 필요 — bend_std--pkg_b: PKG pkg_b 형상이 바뀌었다")
    assert cm.method_label("bend_std", sts) == "bend_std · 확정 1/2"
    assert cm.method_label("bend_alt", sts) == "bend_alt · 확정 0/1"
    assert cm.method_label("bend_new", sts) == "bend_new · 대상 없음"


def test_error_lines_from_mesh_invalid_issues():
    lines = cm.error_lines((Issue(ErrorCode.MESH_INVALID, "aspect_ratio", "종횡비 12 (한도 10)"),))
    assert lines == (cm.CheckLine("aspect_ratio", False, None, "", "종횡비 12 (한도 10)"),)
    cp = cm.ConditionPreview("front", lines, "메쉬 검사 실패: aspect_ratio")
    assert not cp.passed and cp.first_fail() == "aspect_ratio"
