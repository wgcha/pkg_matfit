"""시험 레시피 라이브러리 화면의 Qt 없는 계산(단계 25 §8): 상태 줄 글, 값 표시 이름(기본 레시피 5개의 모든 값에 이름이 있다)·
서식, 구분 글, 치수 검사 줄, 시험기 설정 글. 값은 모두 예시 값이다."""
from __future__ import annotations

import dataclasses

import pytest

from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition
from ap_pkg_matfit.application.recipe_library import (
    LibraryStatus, LoadPick, LoadPlan, LoadResult, PackageCheck,
)
from ap_pkg_matfit.application.recipe_library_store import LibraryEntry, LibraryVersion
from ap_pkg_matfit.application.rig_library import RigMatch
from ap_pkg_matfit.application.tape_impact_recipes import TapeImpactMethod
from ap_pkg_matfit.domain import chit_spec as cs
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.recipe_library import LibraryRef, ValueChange, diff_values, flatten
from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, RigInterface
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.ui import recipe_library_model as rm

REF = LibraryRef("comp_rear", 2, "0123456789ab")


def _status(state="same", changes=(), latest=2, newer=False, ref=REF, ok=True, why=""):  # noqa: ANN001, ANN202
    return LibraryStatus(ref, state, tuple(changes), latest, newer, ok, why)


def _version(rev: int, builtin: bool = False, note: str = "") -> LibraryVersion:
    return LibraryVersion(rev, "a" * 64, "" if builtin else "2026-12-23T01:02:03Z", note, builtin)


def _line(kind: str, path: str, old, new) -> tuple[str, str, str]:  # noqa: ANN001
    x = rm.change_lines(kind, [ValueChange(path, old, new)])[0]
    return x.label, x.old, x.new


# ---------------------------------------------------------------- 상태 줄

@pytest.mark.parametrize(("status", "has", "text", "tone"), [
    (None, False, "라이브러리에서 표준 시험 레시피를 불러올 수 있습니다.", ""),
    (_status("none", ref=None), True, "라이브러리에 없는 시험 레시피", ""),
    (_status("same"), True, "라이브러리 comp_rear v2", ""),
    (_status("changed", [ValueChange("chit.side", "front", "rear")] * 2), True,
     "라이브러리 comp_rear v2 · 바뀐 값 2개", "info"),
    (_status("unknown"), True, "라이브러리 comp_rear v2에서 불러옴 (이 PC 라이브러리에 같은 버전 없음)", ""),
    (_status("same", latest=3, newer=True), True, "라이브러리 comp_rear v2 · 새 버전 v3 있음", "warning"),
    (_status("changed", [ValueChange("chit.side", "front", "rear")], 3, True), True,
     "라이브러리 comp_rear v2 · 바뀐 값 1개 · 새 버전 v3 있음", "warning"),
])
def test_bar_text_by_state(status, has, text, tone):
    t = rm.bar_text(status, has, "rig")
    assert (t.plain, t.tone) == (text, tone)
    assert t.newer_rev == (3 if status is not None and status.newer else None)


def test_bar_text_marks_names_and_lists_changes_in_the_tip():
    t = rm.bar_text(_status("changed", [ValueChange("chit.plate.groove_width_mm", 30.0, 36.0)]), True, "rig")
    assert "<b>" in t.rich and t.rich.replace("\u200b", "").replace("<b>", "").replace("</b>", "") == t.plain
    assert "받침판 홈 폭 a [mm]: 30 → 36" in t.tip
    many = [ValueChange(f"rig.roles.{i}", "fixed", "drop") for i in range(rm.TIP_CHANGES + 3)]
    assert "그 밖에 3개" in rm.bar_text(_status("changed", many), True, "rig").tip


def test_bar_text_same_number_new_builtin_and_unreadable_library():
    """기본 레시피는 늘 v1이라 프로그램이 내용을 바꾸면 번호가 같은 새 버전이다."""
    ref = LibraryRef("comp_rear", 1, "0" * 12)
    t = rm.bar_text(_status("unknown", latest=1, newer=True, ref=ref), True, "rig")
    assert t.plain.endswith("기본 레시피가 새로 바뀜") and t.newer_rev == 1
    bad = rm.bar_text(None, True, "rig", "폴더를 열 수 없음 <x>")
    assert bad.plain == "라이브러리를 읽지 못했습니다 — 폴더를 열 수 없음 <x>" and "&lt;x&gt;" in bad.rich


def test_bar_text_unknown_with_a_reason_is_not_a_missing_version():
    st = dataclasses.replace(_status("unknown"), error="파일이 손상됐습니다 <x>")
    t = rm.bar_text(st, True, "rig")
    assert t.plain == "라이브러리 comp_rear v2에서 불러옴 (이 PC 라이브러리를 읽지 못함: 파일이 손상됐습니다 <x>)"
    assert (t.tone, t.tip) == ("warning", st.error) and "&lt;x&gt;" in t.rich


def test_register_error_text_by_reason():
    def conflict(reason: str) -> MatfitError:
        return MatfitError(ErrorCode.CONFLICT, "그 사이 v4가 등록됐습니다", detail=(("reason", reason),))
    assert rm.register_error_text(conflict("newer_version")) == \
        "그 사이 v4가 등록됐습니다 — 최신 버전과 다시 비교했습니다. 확인하고 다시 누르세요."
    assert rm.register_error_text(conflict("lock_timeout")) == \
        "다른 창에서 라이브러리를 쓰는 중입니다. 잠시 뒤 다시 누르세요."
    assert rm.register_error_text(conflict("other")) == "그 사이 v4가 등록됐습니다"


def test_shared_text():
    assert rm.shared_text(()) == ""
    assert rm.shared_text(("a", "b")) == "시험 레시피 a, b의 시험기 설정도 함께 바뀝니다."


def test_register_button_reason_order():
    ok = _status()
    assert rm.register_state(ok, True, False, False) == (True, rm.REGISTER_TIP)
    assert rm.register_state(ok, True, False, True) == (False, rm.BUSY_WHY)
    assert rm.register_state(ok, True, True, False) == (False, rm.UNSAVED_WHY) and "먼저 확정하세요" in rm.UNSAVED_WHY
    assert rm.register_state(_status(ok=False, why="확정 없음"), True, False, False) == (False, "확정 없음")
    assert not rm.register_state(None, False, False, False)[0]


# ---------------------------------------------------------------- 값 이름·서식

def test_values_are_shown_with_names_and_units():
    assert _line("rig", "chit.pcb.material.rho", 1.85e-9, 1.9e-9) == ("PCB ρ [g/cm³]", "1.85", "1.9")
    assert _line("rig", "chit.supports.material.rho", 7.85e-9, 2.7e-9) == ("지그 지지 L/R ρ [g/cm³]", "7.85", "2.7")
    assert _line("rig", "rig.roles.12", "fixed", "drop") == ("파트 12 역할", "그대로 사용", "빼기")
    assert _line("rig", "chit.contacts.friction", 0.0, 0.1) == ("정적 마찰 μs", "0", "0.1")
    assert _line("rig", "chit.contacts.friction_dynamic", None, 0.05) == ("동적 마찰 μd", "정적과 같음", "0.05")
    assert _line("rig", "chit.tip.cap_radius_mm", None, 5.0) == ("충격체 팁 곡률 R [mm]", "평팁", "5")
    assert _line("rig", "chit.tip.material.material", "rigid", "urethane") == ("충격체 팁 재질", "강체", "Urethane")
    assert _line("rig", "chit.plate.pocket", True, False) == ("받침판 후면 홈(음각)", "있음", "없음")
    assert _line("rig", "chit.pcb.material.e_mpa", 2.0e4, 1.0e7) == ("PCB E [MPa]", "20000", "10000000")
    assert _line("rig", "rig.interface.mount_center", (0.0, 0.0, 0.0), (0.0, 1.5, 0.0)) == \
        ("장착 중심 [mm]", "0, 0, 0", "0, 1.5, 0")
    label, old, new = _line("rig", "rig.rig_sha256", "a" * 64, "b" * 64)
    assert label == "시험기 파일" and (old, new) == ("식별값 aaaaaaaa", "식별값 bbbbbbbb")
    assert _line("bend", "jig_overrides.support_span_mm", None, 11.0) == ("지지 스팬 [mm]", "기본 지그 값", "11")
    assert _line("bend", "conditions.rear.orientation", None, "rear") == ("조건 rear 방향", "조건 없음", "후면")
    assert _line("bend", "conditions.front.span_offset_mm", 0.0, 0.5) == ("조건 front 스팬 이동 [mm]", "0", "0.5")
    assert _line("bend", "test_id", "bending.3point@1", "bending.4point@1") == ("시험", "3점 굽힘", "4점 굽힘")


def test_unknown_path_is_shown_as_is_and_close_numbers_stay_different():
    assert _line("rig", "chit.new_field", 1, None) == ("chit.new_field", "1", "없음")
    assert _line("tape", "x.y", "a", "b") == ("x.y", "a", "b")          # 이름표가 아직 없는 종류
    _l, old, new = _line("rig", "chit.plate.groove_width_mm", 30.0, 30.0000001)
    assert old != new


def test_every_value_has_a_name():
    """시험기를 쓰는 두 종류와 굽힘 방법의 모든 값(칸이 다 있는 예)에 표시 이름이 있다: 새 칸을 더하면 여기서 알려 준다."""
    e = cs.ElasticSpec(7.0e4, 0.33, 2.7e-9)
    rig = RigConfig("r", "0" * 64, ((1, "fixed"), (2, "replace")), RigInterface(force=ForceChannelSpec()))
    chit = cs.ChitSpec("compression", "rear", cs.SupportSpec(1, 1, 1, 1, e), cs.PlateSpec(1, 1, 1, e),
                       cs.PcbSpec(1, 1, 1, e), cs.PlacementSpec(), cs.TipSpec(1, 1, 1, ImpactorSpec()))
    skip = ("method_id", "applies_to", "library_ref", "note")
    cond = BendMethodCondition("front", "front", jig_overrides=(("support_span_mm", 1.0),))
    bend = BendMethod("m", "bending.3point@1", "j", (("support_span_mm", 1.0), ("load_span_mm", 1.0)), "mesh", (cond,))
    fast = TapeImpactMethod("m", rig, default_spec())
    rect = dataclasses.replace(fast, spec=dataclasses.replace(fast.spec, jig_plate=dataclasses.replace(
        fast.spec.jig_plate, opening=Opening("rect", None, 24.0, 24.0))))
    for kind, method in (("rig", cs.RigMethod("m", rig, chit)), ("bend", bend), ("tape_impact", fast), ("tape_impact", rect)):
        labels = rm.VALUE_LABELS[kind]
        missing = [p for p in flatten(method, skip) if rm.find_label(labels, p) is None]
        assert not missing, (kind, missing)
        for path, value in flatten(method, skip).items():
            assert rm.change_lines(kind, [ValueChange(path, value, None)])[0].old, path


def test_jig_material_names_match_the_editor():
    pytest.importorskip("PySide6")
    from ap_pkg_matfit.ui.pages.model_editors import JIG_MATERIAL_LABELS
    assert dict(rm.JIG_MATERIALS) == JIG_MATERIAL_LABELS


def test_rig_setting_changes_use_the_same_names():
    a = RigConfig("r", "0" * 64, ((12, "fixed"), (13, "fixed")), RigInterface())
    b = dataclasses.replace(a, roles=((12, "drop"), (13, "fixed")), interface=RigInterface(impact_axis="+z"))
    m = RigMatch("conflict", "chit_standin", a, diff_values(flatten(a), flatten(b)))
    assert rm.rig_diff_text(m) == ("시험기 chit_standin 설정이 다릅니다(파트 12 역할: 그대로 사용 → 빼기, "
                                   "충격 축: -x → +z)")
    assert rm.rig_diff_text(m, limit=1).endswith("파트 12 역할: 그대로 사용 → 빼기 외 1개)")
    assert rm.rig_apply_text(m).startswith("시험기 chit_standin 설정을 레시피 값으로 맞춥니다(")
    assert rm.replace_rig(()) == "지금 시험기 설정 바꾸기"
    assert rm.replace_rig(("a--p", "b--p")) == "지금 시험기 설정 바꾸기 — PKG별 시험 모델 2개 다시 확정"
    assert [rm.affected_subject(a, {"dcb"}) for a in ((), ("a--p",), ("a--dcb",), ("a--p", "b--dcb"))] == ["PKG", "PKG", "시편", "PKG·시편"]
    assert rm.replace_rig(("a--dcb",), "시편").endswith("시편별 시험 모델 1개 다시 확정")


# ---------------------------------------------------------------- 불러오기 창 글

def test_origin_and_version_text():
    def entry(base, *versions, hidden=False, error=""):  # noqa: ANN001, ANN202
        return LibraryEntry("x", "rig", base, hidden, versions, error)
    assert rm.origin_text(entry("builtin", _version(1, True))) == "기본"
    assert rm.origin_text(entry("builtin", _version(1, True), _version(2))) == "내가 갱신함"
    assert rm.origin_text(entry("user", _version(1))) == "등록"
    assert rm.origin_text(entry("user", _version(1), hidden=True)) == "등록 · 숨김"
    assert rm.origin_text(entry("user", error="깨짐")) == rm.DAMAGED
    assert rm.version_text(_version(1, True)) == "v1 · 기본"
    assert rm.version_text(_version(3, note="홈 폭 넓힘")) == "v3 · 2026-12-23 · 홈 폭 넓힘"


def _plan(rid: str, checks=(), error="") -> LoadPlan:  # noqa: ANN001
    return LoadPlan(LoadPick(rid), 1, rid, None, (), tuple(checks), (), error)


def test_check_lines_group_packages_with_the_same_result():
    ok = [PackageCheck(p, (), ()) for p in ("pkg_a", "pkg_b")]
    bad = PackageCheck("pkg_c", ("홈 폭 30 mm가 PKG 폭 32 mm보다 좁음", "다른 오류"), ())
    warn = PackageCheck("pkg_d", (), ("모서리에 걸림",))
    lines = rm.check_lines([_plan("comp_rear", [*ok, bad, warn]), _plan("comp_front", (), "시험기 X가 이 PC에 없습니다"),
                            _plan("bend_rear")])
    assert [(x.target, x.tone) for x in lines] == [
        ("comp_rear × pkg_a, pkg_b", "success"), ("comp_rear × pkg_c", "warning"), ("comp_rear × pkg_d", "success"),
        ("comp_front", "danger"), ("bend_rear", "warning")]
    assert lines[0].result == "맞음"
    assert lines[1].result == "홈 폭 30 mm가 PKG 폭 32 mm보다 좁음 외 1건 → 불러온 뒤 수정"
    assert "모서리에 걸림" in lines[2].result and lines[3].result == "불러올 수 없음: 시험기 X가 이 PC에 없습니다"


def test_check_reasons_drop_the_package_name_already_in_the_row():
    """서비스 사유 앞의 'PKG <ID>:'는 줄 이름과 겹쳐 빼고, 그래서 같은 사유의 PKG는 한 줄이 된다."""
    checks = [PackageCheck(p, (f"PKG {p}: 홈 폭 30 mm가 좁다",), ()) for p in ("pkg_a", "pkg_b")]
    checks.append(PackageCheck("pkg_c", ("PKG pkg_c 조건 front: 지지 스팬이 길다",), ()))
    assert [(x.target, x.result) for x in rm.check_lines([_plan("r", checks)])] == [
        ("r × pkg_a, pkg_b", "홈 폭 30 mm가 좁다 → 불러온 뒤 수정"),
        ("r × pkg_c", "조건 front: 지지 스팬이 길다 → 불러온 뒤 수정")]


def test_load_summary_and_affected_text():
    ok, renamed = LoadResult("comp_front", 1, "comp_front", ""), LoadResult("comp_rear", 2, "comp_rear_2", "")
    bad = LoadResult("bend_rear", 1, "", "시험기 없음")
    text, tone = rm.load_summary([ok, renamed])
    assert text == "불러옴: comp_front, comp_rear_2(comp_rear v2) — 하중을 정하고 [시험 레시피 확정]을 누르세요."
    assert tone == "success"
    text, tone = rm.load_summary([ok, bad])
    assert tone == "warning" and "불러오지 못함: bend_rear: 시험기 없음" in text
    assert rm.load_summary([bad])[1] == "danger"
    assert rm.affected_text(("comp_rear--pkg_a",)) == "다시 확정해야 하는 PKG별 시험 모델 1개: comp_rear × pkg_a"
    assert rm.affected_text(()) == ""


def test_error_text_hides_codes_and_paths():
    e = MatfitError(ErrorCode.INVALID_STATE, "확정한 조합이 없습니다",
                    issues=(Issue(ErrorCode.INVALID_STATE, "recipe_id", "확정한 조합이 없습니다"),
                            Issue(ErrorCode.INVALID_STATE, "x.y", "다른 사유")))
    assert rm.error_text(e) == "확정한 조합이 없습니다 / 다른 사유"


def test_long_names_can_wrap():
    assert rm.breakable("comp_rear") == "comp_\u200brear"
    long = "a" * 40
    assert rm.breakable(long).replace("\u200b", "") == long and rm.breakable(long).count("\u200b") == 3
