"""단계 25 §9: 시험 레시피 라이브러리 서비스 — 불러오기·상태·새 버전으로 바꾸기·등록(굽힘·시험기 어댑터 모두, 실제 확정).

프로젝트마다 폴더가 다르고 라이브러리 폴더만 같이 쓴다(= 같은 PC의 다른 프로젝트). 라이브러리는 언제나 임시 폴더다.
시험기는 대역 시험기, 치수는 예시 값만 쓴다."""
from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path

import pytest

import ap_pkg_matfit.bootstrap as bootstrap
from ap_pkg_matfit.application.bend_recipes import BendMethodCondition
from ap_pkg_matfit.application.recipe_library import LoadPick, RecipeLibraryService
from ap_pkg_matfit.application.recipe_library_kinds import (
    RECIPE_LIBRARY_KINDS, BendLibraryKind, RecipeLibraryKind, RecipeLibraryKinds,
)
from ap_pkg_matfit.application.recipe_library_store import safe_error_text
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.application.tape_recipes import TapeMethod
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, frame_package, tape_package
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.recipe_library import ValueChange, format_ref
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.tape_static import TapeStaticJig
from tests.fixtures.combo_project import PKG_A, PKG_B
from tests.fixtures.make_project import FakeClock, Sleeper

SID = "chit_standin"
A, B = "pkg_a", "pkg_b"
PKG_TINY = PackageSpec("pkg_tiny", 8.0, 8.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
BASE = {"bend": "bend3_std", "rig": "comp_rear"}                # 종류마다 쓰는 기본 레시피


class Pc:
    """라이브러리 폴더 하나를 같이 쓰는 프로젝트들."""

    def __init__(self, tmp: Path, lib: str = "lib") -> None:
        self.tmp, self.lib = tmp, tmp / lib

    def open(self, name: str) -> App:
        return build_app(self.tmp / name, "mock_test", AppOverrides(
            clock=FakeClock(), sleep=Sleeper(), launch_worker=False, library_root=self.lib))

    def project(self, name: str) -> App:
        app = self.open(name)
        ps = app.project_service
        m = ps.init_project(name, name)
        ps.save(replace(m, packages=(PKG_A, PKG_B), default_profile="mock_test"))
        return app

    def files(self, *roots: Path) -> dict[str, bytes]:
        """프로젝트·라이브러리 파일(잠금·실행 폴더 제외)."""
        return {p.relative_to(self.tmp).as_posix(): p.read_bytes() for r in (roots or (self.tmp,)) for p in sorted(r.rglob("*"))
                if p.is_file() and ".runtime" not in p.parts and not p.name.startswith(".lock")}


@pytest.fixture()
def pc(tmp_path) -> Pc:
    return Pc(tmp_path)


def _load(app: App, kind: str, *ids: str, pkgs=(A,), **kw) -> tuple:  # noqa: ANN002, ANN003
    out = app.recipe_library.load(kind, [LoadPick(i, **kw) for i in ids], pkgs)
    assert [r.error for r in out] == [""] * len(ids), out
    return out


def _confirm(app: App, kind: str, mid: str, *pkgs: str) -> list[str]:
    res = app.recipe_links.confirm_combos(kind, mid, pkgs or (A,))
    assert [r.error for r in res] == [None] * len(res), res
    return [r.snapshot.recipe_hash for r in res]


def _edit(app: App, kind: str, mid: str, step: float = 1.0) -> None:
    """방법 값 하나를 바꿔 저장한다(굽힘 = 지지 스팬, 시험기 = 팁 지름)."""
    m = app.recipe_links.service(kind).method(mid)
    if kind == "bend":
        new = replace(m, jig_overrides=(("support_span_mm", 8.0 + step),))
    else:
        new = replace(m, chit=replace(m.chit, tip=replace(m.chit.tip, diameter_mm=m.chit.tip.diameter_mm + step / 10)))
    app.recipe_links.save_method(kind, new)


def _flip(app: App, rig_id: str = SID) -> None:
    """시험기 탭에서 하중 부호를 바꾼 것(시험기 설정 변경)."""
    ifc = app.rigs.get(rig_id).config.interface
    app.rigs.set_interface(rig_id, replace(ifc, force=replace(ifc.force, sign=-ifc.force.sign)))


def _bump(app: App, dz: float, rig_id: str = SID) -> None:
    ifc = app.rigs.get(rig_id).config.interface
    x, y, z = ifc.mount_center
    app.rigs.set_interface(rig_id, replace(ifc, mount_center=(x, y, z + dz)))


def _register(app: App, kind: str, mid: str, rid: str | None = None, new: bool = False, note: str = ""):  # noqa: ANN202
    lib = app.recipe_library
    plan = lib.plan_register(kind, mid, rid or mid, new)
    assert plan.error == "", plan
    return lib.register(kind, mid, rid or mid, new, plan.base_rev, note)


def _seed(pc: Pc, *steps: float, kind: str = "rig") -> App:
    """`comp_rear`(또는 굽힘 기본)를 불러와 값을 바꿔 가며 v2, v3 …로 등록한 프로젝트. 시험기는 단계마다 설정도 바꾼다."""
    app = pc.project("seed")
    rid = BASE[kind]
    _load(app, kind, rid)
    for s in steps:
        _edit(app, kind, rid, s)
        if kind == "rig":
            _bump(app, s)
        _confirm(app, kind, rid)
        _register(app, kind, rid)
    return app


def _update_standin(pc: Pc, monkeypatch, old: bytes = b"", new: bytes = b"") -> None:  # noqa: ANN001
    """프로그램이 내장 시험기 원본을 갱신한 것과 같게 한다(다음에 여는 앱부터). old → new = 내용도 바꿀 때."""
    data = b"$ updated rig\n" + Path(bootstrap.STANDIN_RIG).read_bytes()
    assert old in data
    f = pc.tmp / "updated.k"
    f.write_bytes(data.replace(old, new) if old else data)
    monkeypatch.setattr(bootstrap, "STANDIN_RIG", f)


def _state(app: App, kind: str, mid: str, pkg: str = A) -> str:
    return app.recipe_links.combo_status(kind, mid, pkg).state


def _raises(code: ErrorCode, fn) -> MatfitError:  # noqa: ANN001
    with pytest.raises(MatfitError) as e:
        fn()
    assert e.value.code == code, e.value
    return e.value


# ---------------------------------------------------------------- 목록

def test_builtin_rows_and_loaded_methods(pc):
    app = pc.project("p1")
    lib = app.recipe_library
    assert isinstance(lib, RecipeLibraryService)
    rows = lib.recipes("rig")
    assert [(r.entry.recipe_id, r.test, r.side, r.rig_id, r.loaded, r.error) for r in rows] == [
        ("comp_front", "압축", "전면", "", (), ""), ("comp_rear", "압축", "후면", "", (), ""),
        ("bend_front", "굽힘", "전면", "", (), ""), ("bend_rear", "굽힘", "후면", "", (), "")]
    [b] = lib.recipes("bend")
    assert (b.entry.recipe_id, b.test, b.side, b.rig_id) == ("bend3_std", "3점 굽힘", "전면·후면", "")
    assert _load(app, "rig", "comp_rear", "comp_rear")[1].method_id == "comp_rear_2"
    assert next(r for r in lib.recipes("rig") if r.entry.recipe_id == "comp_rear").loaded == ("comp_rear", "comp_rear_2")
    assert not (pc.lib / "test_recipes").exists()                   # 기본 레시피는 라이브러리 폴더로 복사하지 않는다
    lib.set_hidden("comp_front", True)
    assert "comp_front" not in [r.entry.recipe_id for r in lib.recipes("rig")]
    assert "comp_front" in [r.entry.recipe_id for r in lib.recipes("rig", include_hidden=True)]
    [t] = lib.recipes("tape")
    assert (t.entry.recipe_id, t.test, t.side, t.rig_id, t.loaded, t.error) == ("tape_static_std", "테이프 정적", "", "", (), "")
    _raises(ErrorCode.NOT_FOUND, lambda: lib.recipes("tensile"))


def test_damaged_version_marks_only_its_row(pc):
    app = _seed(pc, 1.0)
    f = pc.lib / "test_recipes" / "comp_rear" / "v0002.json"
    f.write_bytes(f.read_bytes().replace(b'"rear"', b'"front"', 1))
    lib = app.recipe_library
    rows = {r.entry.recipe_id: r for r in lib.recipes("rig")}
    assert "등록 때와 다릅니다" in rows["comp_rear"].error and all(not r.error for i, r in rows.items() if i != "comp_rear")
    [plan] = lib.plan_load("rig", [LoadPick("comp_rear")], [A])
    assert "등록 때와 다릅니다" in plan.error
    assert lib.plan_load("rig", [LoadPick("comp_rear", rev=1)], [A])[0].error == ""      # 다른 버전은 쓸 수 있다
    assert lib.status("rig", "comp_rear").state == "unknown"


# ---------------------------------------------------------------- 불러오기 → 확정 → 등록 → 다른 프로젝트

@pytest.mark.parametrize("kind", ["bend", "rig"])
def test_load_change_confirm_register_and_same_hash_in_other_project(pc, kind):
    app, rid = pc.project("p1"), BASE[kind]
    lib, links, svc = app.recipe_library, app.recipe_links, app.recipe_links.service(kind)
    _load(app, kind, rid, pkgs=(A, B))
    m = svc.method(rid)
    assert m.applies_to == (A, B) and m.library_ref == format_ref(rid, 1, lib.versions(rid)[0].sha256)
    st = lib.status(kind, rid)
    assert (st.state, st.changes, st.latest_rev, st.newer, st.can_register) == ("same", (), 1, False, False)
    assert "확정" in st.why

    ps = app.project_service                                            # 하중 케이스: 라이브러리에는 들어가지 않는다
    cond = f"{rid}:front" if kind == "bend" else rid
    ps.add_case(links.case_for_condition(kind, cond, "case_1", ps.specimen_for(A)), join_stages=False)
    ps.set_case_loads(["case_1"], velocity=123.0)
    [first] = _confirm(app, kind, rid)
    assert lib.status(kind, rid).can_register

    _edit(app, kind, rid)
    if kind == "rig":
        _flip(app)                                                      # 시험기 설정도 레시피와 함께 옮겨야 한다
    st = lib.status(kind, rid)
    assert (st.state, st.can_register) == ("changed", False)
    [second] = _confirm(app, kind, rid)
    assert second != first
    paths = {c.path for c in lib.status(kind, rid).changes}
    assert paths == ({"jig_overrides.support_span_mm"} if kind == "bend" else {"chit.tip.diameter_mm"})
    plan = lib.plan_register(kind, rid, rid, False)
    assert (plan.base_rev, plan.next_rev, plan.same, plan.is_new, plan.error) == (1, 2, False, False, "")
    assert {c.path for c in plan.changes} == paths | ({"rig.interface.force.sign"} if kind == "rig" else set())
    v2 = lib.register(kind, rid, rid, False, plan.base_rev, "스팬·팁 변경")
    assert (v2.rev, v2.note) == (2, "스팬·팁 변경") and [v.rev for v in lib.versions(rid)] == [1, 2]
    assert svc.method(rid).library_ref == format_ref(rid, 2, v2.sha256) and _state(app, kind, rid) == "확정"
    assert lib.status(kind, rid).state == "same"

    body = json.loads((pc.lib / "test_recipes" / rid / "v0002.json").read_bytes())["body"]
    assert not {"method_id", "applies_to", "library_ref", "note"} & set(body)
    assert b"case_1" not in (pc.lib / "test_recipes" / rid / "v0002.json").read_bytes()

    other = pc.project("p2")
    [plan2] = other.recipe_library.plan_load(kind, [LoadPick(rid)], [A])
    assert plan2.rev == 2 and (plan2.rig.action if plan2.rig else None) == ("apply" if kind == "rig" else None)
    _load(other, kind, rid)
    assert _confirm(other, kind, rid) == [second]
    assert other.recipe_library.status(kind, rid).state == "same"
    if kind == "rig":                       # 방법만 옮기고 시험기 설정을 안 옮기면 조용히 다른 확정본이 된다
        other.rigs.restore_config(other.rigs.global_config(SID))
        assert _confirm(other, kind, rid) != [second]


@pytest.mark.parametrize("kind", ["bend", "rig"])
def test_register_needs_confirmed_combo_and_same_values_only_link(pc, kind):
    app, rid = pc.project("p1"), BASE[kind]
    lib, svc = app.recipe_library, app.recipe_links.service(kind)
    _load(app, kind, rid)
    before = pc.files(pc.lib)
    assert "확정" in lib.plan_register(kind, rid, rid, False).error
    _raises(ErrorCode.INVALID_STATE, lambda: lib.register(kind, rid, rid, False, 1))
    _confirm(app, kind, rid)
    app.recipe_links.save_method(kind, replace(svc.method(rid), library_ref=""))
    assert lib.status(kind, rid).state == "none" and lib.status(kind, rid).ref is None
    plan = lib.plan_register(kind, rid, rid, False)
    assert plan.same and plan.changes == ()
    assert lib.register(kind, rid, rid, False, plan.base_rev).rev == 1
    assert pc.files(pc.lib) == before and lib.status(kind, rid).state == "same"             # 새 버전 없음, 참조만
    _edit(app, kind, rid)                                                                   # 확정 뒤 값이 바뀌면 다시 거절
    _raises(ErrorCode.INVALID_STATE, lambda: lib.register(kind, rid, rid, False, 1))
    assert pc.files(pc.lib) == before


def test_register_as_new_recipe_and_targets(pc):
    app = pc.project("p1")
    lib = app.recipe_library
    _load(app, "rig", "comp_rear")
    _confirm(app, "rig", "comp_rear")
    assert lib.register_targets("rig", "comp_rear") == ("comp_rear", "comp_front", "bend_front", "bend_rear")
    assert "이미 있는" in lib.plan_register("rig", "comp_rear", "comp_front", True).error
    assert "이미 있는" in lib.plan_register("rig", "comp_rear", "bend3_std", True).error      # ID는 종류를 가리지 않고 하나
    assert lib.plan_register("rig", "comp_rear", "a--b", True).error
    assert "다른 시험" in lib.plan_register("rig", "comp_rear", "bend3_std", False).error
    plan = lib.plan_register("rig", "comp_rear", "my_comp", True)
    assert (plan.is_new, plan.base_rev, plan.next_rev, plan.same, plan.changes, plan.error) == (True, None, 1, False, (), "")
    v = lib.register("rig", "comp_rear", "my_comp", True, None, "표준")
    assert v.rev == 1 and lib.status("rig", "comp_rear").ref.recipe_id == "my_comp"
    row = lib.recipes("rig")[-1]
    assert (row.entry.recipe_id, row.entry.base, row.test, row.side, row.rig_id, row.loaded) == \
        ("my_comp", "user", "압축", "후면", SID, ("comp_rear",))
    assert lib.register_targets("rig", "comp_rear")[0] == "my_comp"
    lib.set_hidden("my_comp", True)                                      # 숨겨도 이 방법이 참조하면 갱신할 수 있다
    lib.set_hidden("bend_rear", True)
    assert lib.register_targets("rig", "comp_rear") == ("my_comp", "comp_front", "comp_rear", "bend_front")
    _raises(ErrorCode.INVALID_INPUT, lambda: lib.register("rig", "comp_rear", "my_comp", True, None))
    _raises(ErrorCode.INVALID_INPUT, lambda: lib.register("rig", "comp_rear", "my_comp", False, None))


def test_register_conflict_and_older_start_note(pc):
    app = _seed(pc, 1.0)                                                 # v2
    lib = app.recipe_library
    other = pc.project("p2")
    _load(other, "rig", "comp_rear")
    _edit(other, "rig", "comp_rear", 3.0)
    _confirm(other, "rig", "comp_rear")
    stale = other.recipe_library.plan_register("rig", "comp_rear", "comp_rear", False)
    _edit(app, "rig", "comp_rear", 2.0)
    _confirm(app, "rig", "comp_rear")
    assert _register(app, "rig", "comp_rear").rev == 3
    e = _raises(ErrorCode.CONFLICT, lambda: other.recipe_library.register("rig", "comp_rear", "comp_rear", False,
                                                                          stale.base_rev))
    assert dict(e.detail)["reason"] == "newer_version" and "v3" in e.message
    again = other.recipe_library.plan_register("rig", "comp_rear", "comp_rear", False)
    assert (again.base_rev, again.next_rev) == (3, 4)
    assert again.notes == ("지금 레시피는 v2에서 시작했습니다. v3에서 바뀐 값도 지금 값으로 바뀝니다",)
    assert lib.plan_register("rig", "comp_rear", "comp_rear", False).notes == ()
    assert _register(other, "rig", "comp_rear").rev == 4


def test_register_body_is_the_method_that_was_checked(pc, monkeypatch):
    """확정 확인과 쓰기 사이에 다른 곳에서 방법을 고쳐도, 등록되는 것은 확인한 값이고 고친 값은 그대로 남는다."""
    app = pc.project("p1")
    lib, svc = app.recipe_library, app.rig_recipes
    _load(app, "rig", "comp_rear")
    _edit(app, "rig", "comp_rear")
    _confirm(app, "rig", "comp_rear")
    checked = svc.method("comp_rear")
    real = svc.combo_status

    def status_then_edit(*a, **kw):  # noqa: ANN002, ANN003, ANN202
        out = real(*a, **kw)
        monkeypatch.setattr(svc, "combo_status", real)
        _edit(app, "rig", "comp_rear", 5.0)
        return out

    monkeypatch.setattr(svc, "combo_status", status_then_edit)
    lib.register("rig", "comp_rear", "comp_rear", False, 1)
    body = json.loads((pc.lib / "test_recipes/comp_rear/v0002.json").read_bytes())["body"]
    assert body["chit"]["tip"]["diameter_mm"] == checked.chit.tip.diameter_mm
    now = svc.method("comp_rear")
    assert now.chit.tip.diameter_mm != checked.chit.tip.diameter_mm and now.library_ref.startswith("comp_rear@2:")
    assert [c.path for c in lib.status("rig", "comp_rear").changes] == ["chit.tip.diameter_mm"]


def test_register_reports_when_only_the_link_failed(pc, monkeypatch):
    app = pc.project("p1")
    lib = app.recipe_library
    _load(app, "bend", "bend3_std")
    _edit(app, "bend", "bend3_std")
    _confirm(app, "bend", "bend3_std")

    def fail(*_a):  # noqa: ANN002, ANN202
        raise MatfitError(ErrorCode.CONFLICT, "잠금 대기 초과")

    with monkeypatch.context() as mp:
        mp.setattr(app.recipe_links, "save_method", fail)
        e = _raises(ErrorCode.INVALID_STATE, lambda: lib.register("bend", "bend3_std", "bend3_std", False, 1))
    assert "v2로 등록했지만" in e.message and "잠금 대기 초과" in e.message and dict(e.detail)["reason"] == "ref_not_saved"
    assert [v.rev for v in lib.versions("bend3_std")] == [1, 2] and lib.status("bend", "bend3_std").ref.rev == 1
    assert lib.plan_register("bend", "bend3_std", "bend3_std", False).same
    assert lib.register("bend", "bend3_std", "bend3_std", False, 2).rev == 2           # 다시 하면 연결만
    assert [v.rev for v in lib.versions("bend3_std")] == [1, 2] and lib.status("bend", "bend3_std").ref.rev == 2


def test_register_refuses_rig_missing_from_library(pc):
    """예전 프로젝트처럼 시험기가 프로젝트에만 있으면 등록을 막는다. 라이브러리에 들어가면(다시 열 때 복사) 등록된다."""
    app = pc.project("p1")
    lib = app.recipe_library
    mine = pc.tmp / "mine.k"
    mine.write_bytes(b"$ my rig\n" + app.standin_rig.read_bytes())        # 대역과 다른 원본
    app.rigs.project.import_rig(mine, "only_here")
    assert lib.load("rig", [LoadPick("comp_rear")], [A], rig_id="only_here")[0].error == ""
    _confirm(app, "rig", "comp_rear")
    st = lib.status("rig", "comp_rear")
    assert st.state == "same" and not st.can_register and "먼저 라이브러리에 등록" in st.why
    assert lib.plan_register("rig", "comp_rear", "my_comp", True).error == st.why
    e = _raises(ErrorCode.INVALID_INPUT, lambda: lib.register("rig", "comp_rear", "my_comp", True, None))
    assert e.message == st.why and lib.recipes("rig")[-1].entry.recipe_id == "bend_rear"
    again = pc.open("p1")
    assert again.recipe_library.status("rig", "comp_rear").can_register
    assert _register(again, "rig", "comp_rear", "my_comp", new=True).rev == 1


def test_register_refuses_a_method_confirmed_on_an_older_rig_source(pc, monkeypatch):
    """확정한 뒤 시험기 원본(.k)이 바뀌면 조합은 확정 그대로지만, 그 원본의 시험기가 없어 아무도 못 불러오는 버전이 된다.
    등록 전에 거절하고(쓰기 없음), 지금 원본으로 다시 확정하면 등록된다."""
    app = _seed(pc, 1.0)
    old = app.rig_recipes.method("comp_rear")
    _update_standin(pc, monkeypatch)
    app = pc.open("seed")
    lib = app.recipe_library
    before = pc.files()
    st = lib.status("rig", "comp_rear")
    assert _state(app, "rig", "comp_rear") == "확정" and st.state == "same" and not st.can_register
    assert st.why.startswith(f"시험기 {SID}의 원본이 확정 뒤 바뀌었습니다") and "다시 확정한 뒤 등록하세요" in st.why
    for rid, new in (("comp_rear", False), ("mine", True)):
        assert lib.plan_register("rig", "comp_rear", rid, new).error == st.why
        e = _raises(ErrorCode.INVALID_STATE, lambda rid=rid, new=new: lib.register("rig", "comp_rear", rid, new,
                                                                                   None if new else 2))
        assert e.message == st.why
    assert pc.files() == before
    with pytest.raises(MatfitError):                                      # [복사]는 저장 검사에 걸린다: 사유에 적지 않는다
        app.rig_recipes.copy_method("comp_rear")
    assert "[복사]" not in st.why
    app.rigs.apply_config(replace(old.rig, rig_sha256=app.rigs.get(SID).model.sha256), SID)
    _confirm(app, "rig", "comp_rear")
    assert lib.status("rig", "comp_rear").can_register and _register(app, "rig", "comp_rear").rev == 3
    [plan] = pc.project("p2").recipe_library.plan_load("rig", [LoadPick("comp_rear")], [A])
    assert (plan.rev, plan.error, plan.warnings, plan.rig.source_changed) == (3, "", (), False)


def test_register_uses_the_source_the_method_was_confirmed_on(pc, monkeypatch):
    """프로젝트 복사본이 예전 원본을 갖고 있으면 그 원본의 전역 시험기 이름으로 등록한다(같은 ID의 지금 원본이 아니라)."""
    app = pc.project("p1")
    app.rigs.project.copy_from(app.fixture_library.builtin, SID, SID)     # 예전 프로젝트의 복사본
    _load(app, "rig", "comp_rear")
    _confirm(app, "rig", "comp_rear")
    old = app.rigs.get(SID).model.sha256
    _update_standin(pc, monkeypatch)
    app = pc.open("p1")                                                   # 열 때 복사본이 라이브러리에 다른 이름으로 들어간다
    twin = app.rigs.global_rig_id(SID)
    assert twin not in (None, SID) and app.recipe_library.status("rig", "comp_rear").can_register
    _register(app, "rig", "comp_rear", "mine", new=True)
    body = json.loads((pc.lib / "test_recipes/mine/v0001.json").read_bytes())["body"]
    assert (body["rig"]["rig_id"], body["rig"]["rig_sha256"]) == (twin, old)
    [plan] = pc.project("p2").recipe_library.plan_load("rig", [LoadPick("mine")], [A])
    assert (plan.error, plan.rig.rig_id, plan.rig.source_changed) == ("", twin, False)


def test_register_refuses_when_the_rig_is_not_on_this_pc(pc, tmp_path):
    app = pc.project("p1")
    app.rigs.import_rig(app.standin_rig, "lab_rig")
    assert app.recipe_library.load("rig", [LoadPick("comp_rear")], [A], rig_id="lab_rig")[0].error == ""
    _confirm(app, "rig", "comp_rear")
    app = Pc(tmp_path, "lib_away").open("p1")                             # 그 시험기가 없는 다른 PC에서 연 프로젝트
    st = app.recipe_library.status("rig", "comp_rear")
    assert not st.can_register and st.why == "시험기 lab_rig가 이 PC에 없습니다. 시험기 탭에서 먼저 등록하세요"
    before = pc.files()
    for rid, new in (("comp_rear", False), ("mine", True)):
        assert app.recipe_library.plan_register("rig", "comp_rear", rid, new).error == st.why
        _raises(ErrorCode.NOT_FOUND, lambda rid=rid, new=new: app.recipe_library.register(
            "rig", "comp_rear", rid, new, None if new else 1))
    assert pc.files() == before


def test_reserved_name_is_refused_for_the_library_only(pc):
    app = pc.project("p1")
    _load(app, "bend", "bend3_std", method_id="con")                      # 프로젝트의 시험 레시피 ID 규칙은 그대로
    _confirm(app, "bend", "con")
    assert "Windows 예약 이름" in app.recipe_library.plan_register("bend", "con", "con", True).error
    _raises(ErrorCode.INVALID_INPUT, lambda: app.recipe_library.register("bend", "con", "con", True, None))
    assert not (pc.lib / "test_recipes").exists()


# ---------------------------------------------------------------- 새 버전 알림·바꾸기

@pytest.mark.parametrize("kind", ["bend", "rig"])
def test_newer_version_update_and_reconfirm(pc, kind):
    rid = BASE[kind]
    user = pc.project("p2")
    _load(user, kind, rid, pkgs=(A, B))
    svc, lib = user.recipe_links.service(kind), user.recipe_library
    user.recipe_links.save_method(kind, replace(svc.method(rid), note="내 메모"))
    [mine, _b] = _confirm(user, kind, rid, A, B)
    assert not lib.status(kind, rid).newer
    seed = _seed(pc, 1.0, kind=kind)
    st = lib.status(kind, rid)
    assert (st.state, st.newer, st.latest_rev) == ("same", True, 2)

    before = pc.files(user.project_root)
    plan = lib.plan_update(kind, rid)
    assert (plan.recipe_id, plan.rev, plan.error) == (rid, 2, "") and pc.files(user.project_root) == before
    assert plan.affected == (f"{rid}--{A}", f"{rid}--{B}")
    want = {"jig_overrides.support_span_mm"} if kind == "bend" else \
        {"chit.tip.diameter_mm", "rig.interface.mount_center"}
    assert {c.path for c in plan.changes} == want
    assert (plan.rig.action if plan.rig else None) == ("apply" if kind == "rig" else None)
    r = lib.update(kind, rid)
    assert (r.recipe_id, r.rev, r.method_id, r.error) == (rid, 2, rid, "")
    m = svc.method(rid)
    assert (m.applies_to, m.note) == ((A, B), "내 메모") and lib.status(kind, rid).state == "same"
    assert not lib.status(kind, rid).newer
    assert [_state(user, kind, rid, p) for p in (A, B)] == ["재확정 필요"] * 2
    theirs = seed.recipe_links.combo_status(kind, rid, A).recipe_hash
    assert _confirm(user, kind, rid) == [theirs]

    back = lib.plan_update(kind, rid, rev=1)            # 예전 버전으로도 바꾼다: 예전 확정본이 있으면 재확정이 필요 없다
    assert back.rev == 1 and back.error == ""
    if kind == "bend":
        assert back.affected == ()
        assert lib.update(kind, rid, rev=1).error == "" and _state(user, kind, rid) == "확정"
        assert user.recipe_links.combo_status(kind, rid, A).recipe_hash == mine
    assert lib.plan_update(kind, rid, rev=9).error


def test_update_without_reference_or_changed_builtin(pc, monkeypatch):
    app = pc.project("p1")
    lib = app.recipe_library
    _load(app, "bend", "bend3_std")
    svc = app.bend_recipes
    m = svc.method("bend3_std")
    app.recipe_links.save_method("bend", replace(m, library_ref=""))
    assert lib.plan_update("bend", "bend3_std").error and lib.update("bend", "bend3_std").error
    app.recipe_links.save_method("bend", replace(m, library_ref="bend3_std@1:0123456789ab"))   # 프로그램 기본이 바뀐 뒤
    st = lib.status("bend", "bend3_std")
    assert (st.state, st.newer, st.latest_rev) == ("unknown", True, 1)
    assert lib.update("bend", "bend3_std").error == "" and lib.status("bend", "bend3_std").state == "same"


def test_update_refuses_to_drop_condition_used_by_case(pc):
    seed = pc.project("seed")
    _load(seed, "bend", "bend3_std")
    m = seed.bend_recipes.method("bend3_std")
    seed.recipe_links.save_method("bend", replace(m, conditions=(BendMethodCondition("front", "front"),)))
    _confirm(seed, "bend", "bend3_std")
    user = pc.project("p2")
    _load(user, "bend", "bend3_std")
    ps = user.project_service
    ps.add_case(user.recipe_links.case_for_condition("bend", "bend3_std:rear", "case_r", ps.specimen_for(A)),
                join_stages=False)
    _confirm(user, "bend", "bend3_std")
    _register(seed, "bend", "bend3_std")
    before = pc.files(user.project_root)
    plan = user.recipe_library.plan_update("bend", "bend3_std")
    assert plan.affected == ()                                                            # 바꾸지 못하니 풀릴 확정도 없다
    assert "case_r" in plan.error and "conditions.rear.orientation" in {c.path for c in plan.changes}
    with pytest.raises(MatfitError) as e:                                                 # 확정 서비스의 글 그대로
        user.recipe_links.save_method("bend", replace(m, conditions=(BendMethodCondition("front", "front"),)))
    assert plan.error == e.value.message == user.recipe_library.update("bend", "bend3_std").error
    assert pc.files(user.project_root) == before


def test_update_keeps_the_rig_this_method_already_uses(pc):
    """같은 원본 시험기가 둘이면 바꾸기는 지금 쓰는 시험기를 먼저 본다(이름만 바뀌어 재확정하는 일이 없게)."""
    _seed(pc, 1.0)
    user = pc.project("p2")
    _load(user, "rig", "comp_front")
    [r] = _load(user, "rig", "comp_rear")                                 # comp_front가 쓰므로 새 시험기로 추가된다
    svc, lib = user.rig_recipes, user.recipe_library
    assert svc.method(r.method_id).rig.rig_id == f"{SID}_2"
    [h] = _confirm(user, "rig", "comp_rear")
    user.rigs.apply_config(user.rigs.get(f"{SID}_2").config, SID)         # 원래 시험기도 같은 설정이 됐다
    plan = lib.plan_update("rig", "comp_rear")
    assert (plan.rig.action, plan.rig.rig_id, plan.changes, plan.affected) == ("same", f"{SID}_2", (), ())
    assert lib.update("rig", "comp_rear").error == "" and _confirm(user, "rig", "comp_rear") == [h]


def test_update_back_to_confirmed_version_needs_no_reconfirm(pc):
    """예전에 확정한 버전으로 돌아가면 그 확정본이 다시 맞는다: 계획도 재확정할 조합이 없다고 알린다."""
    _seed(pc, 1.0, 2.0)                                                   # v2·v3: 값과 시험기 설정이 서로 다르다
    app = pc.project("p2")
    lib = app.recipe_library
    _load(app, "rig", "comp_rear", rev=2)
    _confirm(app, "rig", "comp_rear")
    assert lib.plan_update("rig", "comp_rear").affected == (f"comp_rear--{A}",)
    assert lib.update("rig", "comp_rear").error == "" and _state(app, "rig", "comp_rear") == "재확정 필요"
    _confirm(app, "rig", "comp_rear")
    back = lib.plan_update("rig", "comp_rear", rev=2)
    assert (back.rig.action, back.affected, back.error) == ("apply", (), "") and back.changes
    assert lib.update("rig", "comp_rear", rev=2).error == "" and _state(app, "rig", "comp_rear") == "확정"


# ---------------------------------------------------------------- 시험기 설정 맞춤

def test_rig_same_apply_add_replace(pc):
    _seed(pc, 1.0)                                                        # v2: 시험기 설정이 기본과 다르다
    app = pc.project("p2")
    lib, svc = app.recipe_library, app.rig_recipes
    default = app.rigs.get(SID).config
    pick = LoadPick("comp_rear")
    [p] = lib.plan_load("rig", [pick], [A])
    assert (p.rig.action, p.rig.rig_id, p.affected, p.error) == ("apply", SID, (), "")
    _load(app, "rig", "comp_rear")
    want = app.rigs.get(SID).config
    assert want != default and svc.method("comp_rear").rig == want
    assert lib.plan_load("rig", [pick], [A])[0].rig.action == "same"

    app = pc.project("p3")                                                # 다른 시험 레시피가 그 시험기를 쓴다 → 고르기
    lib, svc = app.recipe_library, app.rig_recipes
    _load(app, "rig", "comp_front", pkgs=(A, B))
    _confirm(app, "rig", "comp_front", A)
    [add] = lib.plan_load("rig", [pick], [A])
    [rep] = lib.plan_load("rig", [replace(pick, rig_choice="replace")], [A])
    assert add.rig.action == rep.rig.action == "conflict" and add.rig.changes == rep.rig.changes != ()
    assert (add.affected, rep.affected) == ((), (f"comp_front--{A}",))    # 확정된 조합만
    _load(app, "rig", "comp_rear")                                        # 기본 = 새 시험기로 추가
    assert app.rigs.get(SID).config == default and app.rigs.origin(f"{SID}_2") == "project"
    assert svc.method("comp_rear").rig == app.rigs.get(f"{SID}_2").config == replace(want, rig_id=f"{SID}_2")
    assert _state(app, "rig", "comp_front") == "확정" and lib.status("rig", "comp_rear").state == "same"

    app = pc.project("p4")
    lib, svc = app.recipe_library, app.rig_recipes
    _load(app, "rig", "comp_front", pkgs=(A, B))
    _confirm(app, "rig", "comp_front", A)
    _load(app, "rig", "comp_rear", rig_choice="replace")
    assert svc.method("comp_rear").rig == app.rigs.get(SID).config == want
    assert _state(app, "rig", "comp_front") == "재확정 필요" and len(app.rigs.list()) == 1
    assert "값 오류" in lib.plan_load("rig", [replace(pick, rig_choice="both")], [A])[0].error  # type: ignore[arg-type]


def test_refused_load_plan_reports_no_affected_combo(pc, monkeypatch):
    """저장 검사에 걸려 불러오지 못하는 레시피는 다른 방법의 확정도 풀지 않는다."""
    _seed(pc, 1.0)
    app = pc.project("p2")
    lib, pick = app.recipe_library, LoadPick("comp_rear", rig_choice="replace")
    _load(app, "rig", "comp_front")
    _confirm(app, "rig", "comp_front")
    assert lib.plan_load("rig", [pick], [A])[0].affected == (f"comp_front--{A}",)

    def refuse(self, method):  # noqa: ANN001, ANN202
        raise MatfitError(ErrorCode.INVALID_INPUT, "검사 실패")

    monkeypatch.setattr(type(app.rig_recipes), "check_method", refuse)
    [p] = lib.plan_load("rig", [pick], [A])
    assert (p.error, p.affected, p.checks) == ("검사 실패", (), ())
    assert lib.load("rig", [pick], [A])[0].error == "검사 실패" and _state(app, "rig", "comp_front") == "확정"


def test_rig_missing_on_this_pc(pc):
    _seed(pc, 1.0)
    body = json.loads((pc.lib / "test_recipes/comp_rear/v0002.json").read_bytes())["body"]
    body["rig"].update(rig_id="lab_rig", rig_sha256="2" * 64)             # 이 PC에 없는 시험기를 쓰는 레시피
    app = pc.project("p2")
    app.recipe_library._store.add_version("lab", "rig", body, {}, "", None)  # noqa: SLF001
    lib = app.recipe_library
    before = pc.files(app.project_root)
    [bad, ok] = lib.plan_load("rig", [LoadPick("lab"), LoadPick("comp_rear", rev=1)], [A])
    assert bad.rig.action == "missing" and not bad.rig.source_changed
    assert bad.error == "시험기 lab_rig가 이 PC에 없습니다. 시험기 탭에서 먼저 등록하세요"
    assert ok.error == ""
    assert "시험기 none가" in lib.plan_load("rig", [LoadPick("comp_rear", rev=1)], [A], rig_id="none")[0].error
    assert lib.load("rig", [LoadPick("lab")], [A])[0].error == bad.error and pc.files(app.project_root) == before
    assert next(r for r in lib.recipes("rig") if r.entry.recipe_id == "lab").rig_id == "lab_rig"


SOURCE_NOTE = f"시험기 {SID}의 원본이 등록 때와 달라졌습니다. 지금 원본으로 불러옵니다 — [미리보기]로 확인하세요"


def test_recipe_of_an_updated_rig_loads_with_the_current_source(pc, monkeypatch):
    """프로그램이 내장 시험기 원본을 갱신해도 등록한 레시피를 불러온다: 레시피 설정이 지금 원본에 맞으면 지금 원본으로
    판정(적용·같음·고르기)을 이어 가고 경고를 단다."""
    _seed(pc, 1.0)                                                        # v2: 시험기 설정(장착 중심)이 기본과 다르다
    body = json.loads((pc.lib / "test_recipes/comp_rear/v0002.json").read_bytes())["body"]
    _update_standin(pc, monkeypatch)

    app = pc.project("p2")
    lib, svc, pick = app.recipe_library, app.rig_recipes, LoadPick("comp_rear")
    sha = app.rigs.get(SID).model.sha256
    assert sha != body["rig"]["rig_sha256"]
    [p] = lib.plan_load("rig", [pick], [A])
    assert (p.error, p.rig.action, p.rig.source_changed, p.warnings) == ("", "apply", True, (SOURCE_NOTE,))
    _load(app, "rig", "comp_rear")
    rig = svc.method("comp_rear").rig
    assert rig == app.rigs.get(SID).config and rig.rig_sha256 == sha
    assert list(rig.interface.mount_center) == body["rig"]["interface"]["mount_center"]
    assert [c.path for c in lib.status("rig", "comp_rear").changes] == ["rig.rig_sha256"]
    [again] = lib.plan_load("rig", [pick], [A])                           # 같은 설정이 이미 있다
    assert (again.rig.action, again.warnings) == ("same", (SOURCE_NOTE,))
    assert lib.plan_load("rig", [LoadPick("comp_rear", rev=1)], [A])[0].warnings == ()       # 기본 레시피는 늘 지금 원본
    _confirm(app, "rig", "comp_rear")
    assert _register(app, "rig", "comp_rear").rev == 3                    # 지금 원본의 새 버전이 된다
    assert lib.plan_load("rig", [pick], [A])[0].warnings == ()

    v2 = LoadPick("comp_rear", rev=2)
    for name, choice in (("p3", "add"), ("p4", "replace")):               # 다른 시험 레시피가 쓰면 고르기도 그대로
        app = pc.project(name)
        lib, svc = app.recipe_library, app.rig_recipes
        _load(app, "rig", "comp_front")
        _confirm(app, "rig", "comp_front")
        [p] = lib.plan_load("rig", [replace(v2, rig_choice=choice)], [A])
        assert (p.error, p.rig.action, p.warnings) == ("", "conflict", (SOURCE_NOTE,))
        _load(app, "rig", "comp_rear", rev=2, rig_choice=choice)
        rid = f"{SID}_2" if choice == "add" else SID
        assert svc.method("comp_rear").rig == app.rigs.get(rid).config == replace(rig, rig_id=rid)
        assert _state(app, "rig", "comp_front") == ("확정" if choice == "add" else "재확정 필요")
        _confirm(app, "rig", "comp_rear")


def test_recipe_that_does_not_fit_the_updated_rig_says_why(pc, monkeypatch):
    """지금 원본에 레시피의 파트가 없으면 불러올 수 없다. 'PC에 없음'이 아니라 원본이 달라진 것이 사유다."""
    _seed(pc, 1.0)
    user = pc.project("p2")
    _load(user, "rig", "comp_rear", rev=1)
    _update_standin(pc, monkeypatch, b"10007", b"10017")                  # 파트 번호가 바뀐 새 원본
    why = f"시험기 {SID}의 원본이 등록 때와 달라 이 레시피의 파트 역할을 쓸 수 없습니다"
    app = pc.project("p3")
    before = pc.files(app.project_root)
    [bad, ok] = app.recipe_library.plan_load("rig", [LoadPick("comp_rear"), LoadPick("comp_rear", rev=1)], [A])
    assert (bad.error, bad.rig.action, bad.rig.source_changed, bad.warnings, bad.checks) == (why, "unfit", True, (), ())
    assert ok.error == "" and app.recipe_library.load("rig", [LoadPick("comp_rear")], [A])[0].error == why
    assert pc.files(app.project_root) == before
    assert pc.open("p2").recipe_library.plan_update("rig", "comp_rear").error == why


def test_update_to_a_version_of_an_older_rig_source_warns(pc, monkeypatch):
    user = pc.project("p2")
    _load(user, "rig", "comp_rear")
    _confirm(user, "rig", "comp_rear")
    _seed(pc, 1.0)
    _update_standin(pc, monkeypatch)
    user = pc.open("p2")
    lib = user.recipe_library
    plan = lib.plan_update("rig", "comp_rear")
    assert (plan.rev, plan.error, plan.rig.action, plan.warnings) == (2, "", "apply", (SOURCE_NOTE,))
    assert plan.affected == (f"comp_rear--{A}",)
    assert {c.path for c in plan.changes} == {"rig.rig_sha256", "rig.interface.mount_center", "chit.tip.diameter_mm"}
    assert lib.update("rig", "comp_rear").error == "" and _state(user, "rig", "comp_rear") == "재확정 필요"
    assert user.rig_recipes.method("comp_rear").rig == user.rigs.get(SID).config
    _confirm(user, "rig", "comp_rear")
    assert lib.plan_update("rig", "comp_rear", rev=1).warnings == ()


def test_plan_names_the_recipes_whose_rig_setting_changes_too(pc):
    """시험기 설정 바꾸기를 고르면 함께 바뀌는 다른 시험 레시피(확정하지 않은 것, 함께 고른 앞 레시피)를 계획에 싣는다."""
    _seed(pc, 1.0, 2.0)
    app = pc.project("p2")
    lib = app.recipe_library
    v2 = LoadPick("comp_rear", rev=2)
    plans = lib.plan_load("rig", [LoadPick("comp_front"), replace(v2, rig_choice="replace")], [A])
    assert [(p.rig.action, p.shared, p.affected) for p in plans] == \
        [("same", (), ()), ("conflict", ("comp_front",), ())]
    _load(app, "rig", "bend_front")                                       # 프로젝트에 있던 미확정 시험 레시피
    picks = [LoadPick("comp_front"), replace(v2, rig_choice="replace"), LoadPick("comp_rear", rig_choice="replace")]
    assert [p.shared for p in lib.plan_load("rig", picks, [A])] == \
        [(), ("bend_front", "comp_front"), ("bend_front", "comp_front", "comp_rear")]
    assert [p.shared for p in lib.plan_load("rig", [picks[0], v2], [A])] == [(), ()]      # 새 시험기로 추가하면 그대로다
    _load(app, "rig", "comp_rear", rev=2, rig_choice="replace")
    up = lib.plan_update("rig", "comp_rear", rig_choice="replace")
    assert (up.rig.action, up.shared) == ("conflict", ("bend_front",))
    assert lib.plan_update("rig", "comp_rear").shared == ()


def test_unreadable_method_makes_every_rig_in_use(pc):
    """읽을 수 없는 시험 레시피가 어느 시험기를 쓰는지 모르므로 말없이 설정을 바꾸지 않는다. "함께 바뀝니다"에는 넣지 않고
    모른다고 따로 알린다."""
    _seed(pc, 1.0, 2.0)                                                   # v2·v3: 시험기 설정이 서로 다르다
    app = pc.project("p2")
    lib = app.recipe_library
    _load(app, "rig", "comp_rear", rev=2)
    _load(app, "rig", "comp_front", method_id="odd")
    app.rig_recipes.delete_method("odd")
    pick = LoadPick("comp_rear", rev=3)
    [p] = lib.plan_load("rig", [pick], [A])
    assert (p.rig.action, p.warnings) == ("conflict", ())                 # 읽을 수 있는 comp_rear가 쓴다
    assert lib.plan_update("rig", "comp_rear").rig.action == "apply"      # 혼자 쓰는 시험기는 바꿔도 된다

    _load(app, "bend", "bend3_std")
    (app.project_root / "bend_recipes/bend3_std/method.json").write_text("{", encoding="utf-8")
    assert lib.plan_update("rig", "comp_rear").rig.action == "apply"      # 시험기를 쓰지 않는 종류는 세지 않는다

    _load(app, "rig", "comp_front")
    (app.project_root / "test_recipes/comp_front/method.json").write_text("{", encoding="utf-8")
    for choice, shared in (("add", ()), ("replace", ("comp_rear",))):
        [p] = lib.plan_load("rig", [replace(pick, rig_choice=choice)], [A])
        assert (p.rig.action, p.error, p.affected, p.shared) == ("conflict", "", (), shared)
        assert len(p.warnings) == 1 and "comp_front" in p.warnings[0] and SID in p.warnings[0]
    for choice in ("add", "replace"):
        up = lib.plan_update("rig", "comp_rear", rig_choice=choice)
        assert (up.rig.action, up.error, up.shared) == ("conflict", "", ())
        assert len(up.warnings) == 1 and "comp_front" in up.warnings[0]
    [same] = lib.plan_load("rig", [replace(pick, rev=2)], [A])            # 설정이 같으면 바꿀 것이 없다
    assert (same.rig.action, same.warnings) == ("same", ())
    before = app.rigs.get(SID).config
    assert lib.update("rig", "comp_rear").added_rig == f"{SID}_2"
    assert app.rigs.get(SID).config == before


def test_same_source_under_another_name(pc, tmp_path):
    """등록한 PC의 시험기 이름과 달라도 원본이 같으면 이 PC의 시험기를 쓴다. 이름이 해시에 들어가므로 값만 같다."""
    seed = pc.project("seed")
    seed.rigs.import_rig(seed.standin_rig, "lab_rig")                     # 대역과 같은 원본, 이 PC만 아는 이름
    lib = seed.recipe_library
    assert lib.load("rig", [LoadPick("comp_rear")], [A], rig_id="lab_rig")[0].error == ""
    _bump(seed, 1.0, "lab_rig")
    _edit(seed, "rig", "comp_rear")
    [h] = _confirm(seed, "rig", "comp_rear")
    assert _register(seed, "rig", "comp_rear").rev == 2
    data = json.loads((pc.lib / "test_recipes/comp_rear/v0002.json").read_bytes())
    assert data["body"]["rig"]["rig_id"] == "lab_rig"

    far = Pc(tmp_path, "lib_far").project("far")                          # 다른 PC: 내장 대역 시험기만 있다
    far.recipe_library._store.add_version("lab", "rig", data["body"], data["context"], "", None)  # noqa: SLF001
    [p] = far.recipe_library.plan_load("rig", [LoadPick("lab")], [A])
    assert (p.rig.action, p.rig.rig_id, p.error) == ("apply", SID, "")
    _load(far, "rig", "lab")
    assert far.rig_recipes.method("lab").rig.rig_id == SID and far.recipe_library.status("rig", "lab").state == "same"
    assert _confirm(far, "rig", "lab") != [h]


def test_register_writes_global_rig_name_and_variant_is_not_migrated(pc):
    _seed(pc, 1.0)
    app = pc.project("p2")
    _load(app, "rig", "comp_front", "comp_rear")
    assert app.rig_recipes.method("comp_rear").rig.rig_id == f"{SID}_2"
    _edit(app, "rig", "comp_rear", 4.0)
    _confirm(app, "rig", "comp_rear")
    assert _register(app, "rig", "comp_rear").rev == 3
    body = json.loads((pc.lib / "test_recipes/comp_rear/v0003.json").read_bytes())["body"]
    assert body["rig"]["rig_id"] == SID                                   # 프로젝트에만 있는 이름을 적지 않는다
    before = pc.files(pc.lib)
    again = pc.open("p2")                                                 # 다시 열면 migrate_to_library가 돈다
    assert pc.files(pc.lib) == before and [e.record.model.rig_id for e in again.fixture_library.entries("rig")] == [SID]
    assert again.recipe_library.status("rig", "comp_rear").state == "same"


# ---------------------------------------------------------------- 여러 개 불러오기

def _outcome(app: App) -> dict:
    """불러온 결과: 방법 전부와 시험기 설정."""
    return {"methods": {m: app.rig_recipes.method(m) for m in app.rig_recipes.methods()},
            "rigs": {r.model.rig_id: r.config for r in app.rigs.list()}}


@pytest.mark.parametrize("choices", [("add", "add", "add", "add"), ("replace", "replace", "add", "replace"),
                                     ("add", "replace", "replace", "add")])
def test_plan_of_several_equals_result(pc, choices):
    """뒤 레시피의 계획은 앞 레시피가 바꾼 시험기 설정·새 시험기·새 ID를 반영한다: 계획한 대로 저장되고, 하나씩 차례로
    계획한 것과도 같다."""
    _seed(pc, 1.0, 2.0)                                                   # v2·v3: 시험기 설정이 서로 다르다
    app = pc.project("p2")
    lib = app.recipe_library
    _load(app, "rig", "comp_front")
    _confirm(app, "rig", "comp_front")
    picks = [LoadPick("comp_rear", rev=2, rig_choice=choices[0]), LoadPick("comp_rear", rev=3, rig_choice=choices[1]),
             LoadPick("bend_rear"), LoadPick("comp_rear", rev=2, rig_choice=choices[2]), LoadPick("없음"),
             LoadPick("comp_rear", rev=1, method_id="picked", rig_choice=choices[3])]
    before = pc.files(app.project_root)
    plans = lib.plan_load("rig", picks, [A, B])
    assert pc.files(app.project_root) == before
    assert [p.method_id for p in plans] == ["comp_rear", "comp_rear_2", "bend_rear", "comp_rear_3", "", "picked"]
    assert [bool(p.error) for p in plans] == [False] * 4 + [True, False]

    twin = pc.project("p3")                                               # 같은 프로젝트에서 하나씩: 계획 → 불러오기
    _load(twin, "rig", "comp_front")
    _confirm(twin, "rig", "comp_front")
    for want, pick in zip(plans, picks):
        [one] = twin.recipe_library.plan_load("rig", [pick], [A, B])
        assert one == want
        [r] = twin.recipe_library.load("rig", [pick], [A, B])
        assert (r.method_id, r.rev, r.error) == (want.method_id, want.rev, want.error)
    results = lib.load("rig", picks, [A, B])
    assert [(r.recipe_id, r.rev, r.method_id, r.error) for r in results] == \
        [(p.pick.recipe_id, p.rev, p.method_id, p.error) for p in plans]
    assert _outcome(app) == _outcome(twin)
    lost = {c for p in plans for c in p.affected}
    assert (_state(app, "rig", "comp_front") == "재확정 필요") == (f"comp_front--{A}" in lost)


@pytest.mark.parametrize("choice", ["add", "replace"])
def test_failed_pick_is_undone_and_others_continue(pc, monkeypatch, choice):
    _seed(pc, 1.0)
    app = pc.project("p2")
    lib, links = app.recipe_library, app.recipe_links
    _load(app, "rig", "comp_front")
    before, rigs = pc.files(app.project_root), _outcome(app)["rigs"]
    real = links.save_method

    def fail_after_write(kind, method):  # noqa: ANN001, ANN202
        out = real(kind, method)
        if method.method_id == "comp_rear":
            raise MatfitError(ErrorCode.CONFLICT, "잠금 대기 초과")
        return out

    with monkeypatch.context() as mp:
        mp.setattr(links, "save_method", fail_after_write)
        [r] = lib.load("rig", [LoadPick("comp_rear", rig_choice=choice)], [A])
        assert r.error == "잠금 대기 초과"
        assert _outcome(app)["rigs"] == rigs and app.rig_recipes.methods() == ("comp_front",)
        left = {k for k in pc.files(app.project_root) if k not in before}
        assert all(k.endswith(("rig_refs/chit_standin.json", "fixtures/index.json")) for k in left), left
        got = lib.load("rig", [LoadPick("comp_rear", rig_choice=choice), LoadPick("bend_rear")], [A])
        assert [bool(g.error) for g in got] == [True, False]
    assert app.rig_recipes.methods() == ("bend_rear", "comp_front") and _outcome(app)["rigs"] == rigs
    _load(app, "rig", "comp_rear", rig_choice=choice)                     # 되돌린 뒤 다시 해도 같은 이름을 쓴다
    assert app.rig_recipes.method("comp_rear").rig.rig_id == (f"{SID}_2" if choice == "add" else SID)


def test_failed_update_restores_method_and_rig(pc, monkeypatch):
    _seed(pc, 1.0)
    app = pc.project("p2")
    lib, links = app.recipe_library, app.recipe_links
    _load(app, "rig", "comp_rear", rev=1)
    old, rig = app.rig_recipes.method("comp_rear"), app.rigs.get(SID).config
    real, calls = links.save_method, []

    def fail_once(kind, method):  # noqa: ANN001, ANN202
        out = real(kind, method)
        calls.append(method.library_ref)
        if len(calls) == 1:
            raise OSError("disk")
        return out

    monkeypatch.setattr(links, "save_method", fail_once)
    assert "disk" in lib.update("rig", "comp_rear").error
    assert app.rig_recipes.method("comp_rear") == old and app.rigs.get(SID).config == rig
    assert lib.update("rig", "comp_rear").error == "" and app.rigs.get(SID).config != rig


def test_load_ids_packages_and_checks(pc):
    app = pc.project("p1")
    ps, lib = app.project_service, app.recipe_library
    long = PackageSpec("p" * 60, 14.0, 14.0, PKG_A.layers)
    taped = replace(PKG_A, package_id="other", kind="imported")
    ps.save(replace(ps.load(), packages=(PKG_A, PKG_TINY, long, taped)))
    assert lib.packages("bend") == (A, "pkg_tiny", long.package_id)
    assert lib.packages("rig") == (A, "pkg_tiny", long.package_id, "other")
    [p] = lib.plan_load("bend", [LoadPick("bend3_std")], [A, "pkg_tiny", long.package_id, "other", "gone", A])
    assert p.error == "" and [c.package_id for c in p.checks] == [A, "pkg_tiny"]
    assert p.checks[0].errors == () and any("스팬" in e for e in p.checks[1].errors)
    assert [w.split("에는")[0] for w in p.warnings] == [f"PKG {long.package_id}", "PKG other", "PKG gone"]
    _load(app, "bend", "bend3_std", pkgs=(A, "pkg_tiny", "other"))         # 치수가 안 맞아도 적용은 한다
    assert app.bend_recipes.method("bend3_std").applies_to == (A, "pkg_tiny")
    assert "이미 있는" in lib.plan_load("bend", [LoadPick("bend3_std", method_id="bend3_std")], [A])[0].error
    assert lib.plan_load("bend", [LoadPick("bend3_std", method_id="a--b")], [A])[0].error
    (app.project_root / "bend_recipes/bend3_std_2").mkdir()               # 목록에 없는 방법 파일도 덮어쓰지 않는다
    (app.project_root / "bend_recipes/bend3_std_2/method.json").write_text("{", encoding="utf-8")
    assert _load(app, "bend", "bend3_std")[0].method_id == "bend3_std_3"
    assert "다른 시험" in lib.plan_load("rig", [LoadPick("bend3_std")], [A])[0].error


def test_long_recipe_id_stays_within_method_id_limit(pc):
    app = pc.project("p1")
    lib, rid = app.recipe_library, "r" * 40
    _load(app, "bend", "bend3_std")
    _confirm(app, "bend", "bend3_std")
    _register(app, "bend", "bend3_std", rid, new=True)
    got = [_load(app, "bend", rid)[0].method_id for _ in range(3)]
    assert got == [rid, "r" * 38 + "_2", "r" * 38 + "_3"]
    assert lib.recipes("bend")[-1].loaded == tuple(sorted(["bend3_std", *got]))


def test_mesh_setting_changed_since_registration_warns(pc):
    app = pc.project("p1")
    _load(app, "bend", "bend3_std")
    _edit(app, "bend", "bend3_std")
    _confirm(app, "bend", "bend3_std")
    _register(app, "bend", "bend3_std")
    other = pc.project("p2")
    assert other.recipe_library.plan_load("bend", [LoadPick("bend3_std")], [A])[0].warnings == ()
    src = Path(bootstrap.__file__).parent / "resources/profiles/meshes/aligned_hexa_v1.json"
    data = json.loads(src.read_text(encoding="utf-8"))
    key = next(k for k, v in data.items() if isinstance(v, float))
    dst = other.project_root / "config/profiles/meshes/aligned_hexa_v1.json"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps({**data, key: data[key] * 1.25}), encoding="utf-8")
    [p] = pc.open("p2").recipe_library.plan_load("bend", [LoadPick("bend3_std")], [A])
    assert p.error == "" and p.warnings == ("메쉬 설정 aligned_hexa_v1의 내용이 등록 때와 다릅니다",)
    assert pc.open("p2").recipe_library.plan_load("bend", [LoadPick("bend3_std", rev=1)], [A])[0].warnings == ()


def test_mesh_setting_missing_in_this_project_is_known_before_loading(pc):
    """저장이 거절될 값은 계획에서 같은 글로 알린다(아무것도 쓰지 않는다)."""
    app = pc.project("p1")
    src = Path(bootstrap.__file__).parent / "resources/profiles/meshes/aligned_hexa_v1.json"
    dst = app.project_root / "config/profiles/meshes/my_mesh.json"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())
    app = pc.open("p1")
    _load(app, "bend", "bend3_std")
    app.recipe_links.save_method("bend", replace(app.bend_recipes.method("bend3_std"), mesh_id="my_mesh"))
    _confirm(app, "bend", "bend3_std")
    _register(app, "bend", "bend3_std")
    other = pc.project("p2")
    before = pc.files()
    [plan] = other.recipe_library.plan_load("bend", [LoadPick("bend3_std")], [A])
    assert "my_mesh" in plan.error and plan.checks == ()
    [res] = other.recipe_library.load("bend", [LoadPick("bend3_std")], [A])
    assert res.error == plan.error and other.bend_recipes.methods() == () and pc.files() == before


# ---------------------------------------------------------------- 상태·다른 PC·조립

def test_project_opened_on_pc_without_the_library(pc, tmp_path):
    _seed(pc, 1.0)
    app = pc.project("p2")
    _load(app, "rig", "comp_rear")
    _confirm(app, "rig", "comp_rear")
    away = Pc(tmp_path, "lib_away").open("p2")
    st = away.recipe_library.status("rig", "comp_rear")
    assert (st.ref.recipe_id, st.ref.rev, st.state, st.changes, st.latest_rev, st.newer) == \
        ("comp_rear", 2, "unknown", (), 1, False)
    assert st.can_register and _state(away, "rig", "comp_rear") == "확정"
    away.recipe_links.save_method("rig", replace(away.rig_recipes.method("comp_rear"),
                                                 library_ref="gone@3:0123456789ab"))
    st = away.recipe_library.status("rig", "comp_rear")
    assert (st.state, st.latest_rev, st.newer) == ("unknown", 0, False)
    assert away.recipe_library.plan_update("rig", "comp_rear").error


def test_status_tells_unreadable_library_from_missing_version(pc, tmp_path, monkeypatch):
    """라이브러리를 읽지 못한 것은 사유를 달아, 이 PC에 그 레시피·버전이 없는 것과 구분한다."""
    app = _seed(pc, 1.0)
    lib = app.recipe_library
    assert lib.status("rig", "comp_rear").error == ""
    f = pc.lib / "test_recipes/comp_rear/recipe.json"
    good = f.read_bytes()
    f.write_text("{", encoding="utf-8")
    st = lib.status("rig", "comp_rear")
    assert st.state == "unknown" and "손상" in st.error
    f.write_bytes(good)
    with monkeypatch.context() as mp:
        def denied(*_a):  # noqa: ANN002, ANN202
            raise PermissionError(13, "거부됨")
        mp.setattr(lib._store, "entry", denied)  # noqa: SLF001
        st = lib.status("rig", "comp_rear")
        assert st.state == "unknown" and "라이브러리 폴더" in st.error and "거부됨" in st.error
    with monkeypatch.context() as mp:                                     # 글에는 라이브러리 안 상대 경로만
        v2 = pc.lib / "test_recipes/comp_rear/v0002.json"

        def locked(*_a):  # noqa: ANN002, ANN202
            raise PermissionError(13, "Permission denied", str(v2))
        mp.setattr(lib._store, "content", locked)  # noqa: SLF001
        e = _raises(ErrorCode.INVALID_STATE, lambda: lib._version(  # noqa: SLF001
            RECIPE_LIBRARY_KINDS.require("rig"), "comp_rear", 2))
        assert e.message.endswith("PermissionError: Permission denied(test_recipes/comp_rear/v0002.json)")
        assert isinstance(e.__cause__, PermissionError) and str(tmp_path) not in e.message
    away = Pc(tmp_path, "lib_away").open("seed").recipe_library          # v2가 없는 PC, 레시피가 없는 PC, 다른 시험의 레시피
    m = app.rig_recipes.method("comp_rear")
    for ref in (m.library_ref, "gone@3:0123456789ab", "bend3_std@1:0123456789ab"):
        app.recipe_links.save_method("rig", replace(m, library_ref=ref))
        st = away.status("rig", "comp_rear")
        assert (st.state, st.error) == ("unknown", ""), ref


def test_status_of_builtin_ignores_rig_setting_but_register_keeps_it(pc):
    """시험기 탭에서 바꾼 설정으로 기본 레시피를 불러오면 '바뀐 값 없음'이지만, 등록하면 그 설정까지 새 버전에 담는다."""
    app = pc.project("p1")
    lib = app.recipe_library
    _flip(app)
    _load(app, "rig", "comp_rear")
    _confirm(app, "rig", "comp_rear")
    assert lib.status("rig", "comp_rear").state == "same"
    plan = lib.plan_register("rig", "comp_rear", "comp_rear", False)
    sign = app.rigs.global_config(SID).interface.force.sign
    assert plan.changes == (ValueChange("rig.interface.force.sign", sign, -sign),) and not plan.same
    _flip(app)                                                            # 불러온 뒤에 바꿔도 같다
    assert app.rig_recipes.method("comp_rear").rig != app.rigs.get(SID).config
    assert lib.status("rig", "comp_rear").state == "same"
    _flip(app)
    assert _register(app, "rig", "comp_rear").rev == 2


def test_app_starts_without_builtin_resource_or_usable_library_folder(pc, tmp_path, monkeypatch, caplog):
    def broken():  # noqa: ANN202
        raise MatfitError(ErrorCode.INVALID_INPUT, "yaml 오류")

    app = _seed(pc, 1.0, kind="bend")
    with monkeypatch.context() as mp, caplog.at_level(logging.WARNING):
        mp.setattr(bootstrap, "load_builtin_recipes", broken)
        bare = pc.open("seed").recipe_library
        assert bare.recipes("rig") == () and "yaml 오류" in caplog.text
        assert [r.entry.recipe_id for r in bare.recipes("bend")] == ["bend3_std"]          # 등록한 버전은 남는다
        mp.setattr(bootstrap, "load_builtin_recipes", lambda: ({"recipe_id": "x"},))
        assert pc.open("seed").recipe_library.recipes("rig") == ()
    blocked = tmp_path / "not_a_folder"
    blocked.write_text("", encoding="utf-8")
    odd = Pc(tmp_path, "not_a_folder").open("seed")
    assert odd.recipe_library.status("bend", "bend3_std").state == "unknown"
    assert len(odd.recipe_library.recipes("rig")) == 4
    _raises(ErrorCode.INVALID_STATE, lambda: odd.recipe_library.register("bend", "bend3_std", "mine", True, None))
    assert app.recipe_library.status("bend", "bend3_std").ref.rev == 2


def test_agent_and_worker_apps_have_the_library(pc, monkeypatch):
    pc.project("p1")
    monkeypatch.setenv("AP_PKG_MATFIT_LIBRARY", str(pc.lib))
    app = bootstrap.build_agent_host("mock_test", AppOverrides(launch_worker=False, lock_label="mcp")).open_project(
        pc.tmp / "p1")
    assert [r.entry.recipe_id for r in app.recipe_library.recipes("bend")] == ["bend3_std"]


@pytest.mark.parametrize("exc, want", [
    (PermissionError(13, "Permission denied", "/lib/test_recipes/a/recipe.json"),
     "PermissionError: Permission denied(test_recipes/a/recipe.json)"),
    (PermissionError(13, "Permission denied", "/other/a.json"), "PermissionError: Permission denied"),
    (OSError(5, "Input/output error", "/lib"), "OSError: Input/output error"),
    (OSError("디스크"), "OSError: 디스크"), (OSError("no /home/me/a.json"), "OSError"),
    (RuntimeError(r"C:\Users\me\a.json"), "RuntimeError"), (ValueError(r"\\server\share"), "ValueError"),
    (MatfitError(ErrorCode.NOT_FOUND, "없음"), "없음")])
def test_error_text_has_no_absolute_path(exc, want):
    assert safe_error_text(exc, Path("/lib")) == want


# ---------------------------------------------------------------- 어댑터

def test_every_recipe_link_has_a_library_kind():
    assert {k.kind for k in RECIPE_LIBRARY_KINDS.all()} == set(RECIPE_LINKS.kinds())


@pytest.mark.parametrize("kind", ["bend", "rig"])
def test_body_round_trip_and_unknown_fields(pc, kind):
    app, rid = pc.project("p1"), BASE[kind]
    _load(app, kind, rid)
    _edit(app, kind, rid)
    k, m = RECIPE_LIBRARY_KINDS.require(kind), app.recipe_links.service(kind).method(rid)
    body = json.loads(json.dumps(k.body(m)))
    assert k.method(body, rid) == replace(m, applies_to=(), library_ref="", note="")
    assert content_hash(k.body(k.method(body, "x"))) == content_hash(body)
    assert not any(p.split(".")[0] in k.skip or p == "rig.rig_id" for p in k.values(m))
    nested = json.loads(json.dumps(body))
    (nested["conditions"][0] if kind == "bend" else nested["chit"]["tip"])["heat_c"] = 80.0   # 새 프로그램이 더한 칸
    for bad in ({**body, "heat_c": 80.0}, nested):
        assert "heat_c" in _raises(ErrorCode.INVALID_INPUT, lambda bad=bad: k.method(bad, "x")).message
    _raises(ErrorCode.INVALID_INPUT, lambda: k.method({}, "x"))


def test_kind_registry_rules():
    bend = BendLibraryKind()
    reg = RecipeLibraryKinds((bend,))
    reg.register(bend)
    _raises(ErrorCode.REGISTRY_CONFLICT, lambda: reg.register(BendLibraryKind()))
    _raises(ErrorCode.INVALID_INPUT, lambda: reg.register(RecipeLibraryKind()))
    _raises(ErrorCode.INVALID_INPUT, lambda: bend.draft(None, {"load_type": "compression"}, None))
    rig = RECIPE_LIBRARY_KINDS.require("rig")
    _raises(ErrorCode.INVALID_INPUT, lambda: rig.template_summary({"load_type": "pull", "side": "rear"}))
    reg.unregister("bend")
    _raises(ErrorCode.NOT_FOUND, lambda: reg.require("bend"))


# ---------------------------------------------------------------- 테이프 정적(단계 27 T2-2): 대상이 시편이다

COUPONS = ("dcb", "enf")


def _tape_project(pc: Pc, name: str) -> App:
    app = pc.project(name)
    for c in COUPONS:
        app.project_service.update_package(tape_package(c, default_coupon(c)))
    return app


def _set_span(app: App, span: float) -> None:
    m = app.recipe_links.service("tape").method("tape_static_std")
    app.recipe_links.save_method("tape", replace(m, jig=replace(m.jig, enf=replace(m.jig.enf, span_mm=span))))


def test_tape_recipe_goes_through_the_library(pc):
    """불러오기 → 확정 → 값 고쳐 새 버전으로 등록 → 다른 프로젝트에서 새 버전으로 바꾸기. 시편 치수·이름은 실리지 않는다."""
    rid = "tape_static_std"
    app, user = _tape_project(pc, "p1"), _tape_project(pc, "p2")
    lib, svc = app.recipe_library, app.recipe_links.service("tape")
    assert lib.packages("tape") == COUPONS and lib.packages("bend") == (A, B) and not lib.uses_rigs("tape")
    for a in (app, user):
        _load(a, "tape", rid, pkgs=COUPONS)
        _confirm(a, "tape", rid, *COUPONS)
    m = svc.method(rid)
    assert m == TapeMethod(rid, TapeStaticJig(), COUPONS, "", m.library_ref) and lib.status("tape", rid).state == "same"
    [plan] = lib.plan_load("tape", [LoadPick(rid)], [A, "enf"])                                # PKG는 대상에서 빠진다
    assert ([c.package_id for c in plan.checks], plan.error) == (["enf"], "") and any(A in w for w in plan.warnings), plan

    _set_span(app, 90.0)
    st = lib.status("tape", rid)
    assert (st.state, st.can_register, {c.path for c in st.changes}) == ("changed", False, {"jig.enf.span_mm"})
    # ENF 값만 바꾸면 DCB 확정은 그대로 맞는다. 그 확정은 새 ENF 값을 보지 않았으므로 등록할 수 없다
    assert (_state(app, "tape", rid, "dcb"), _state(app, "tape", rid, "enf")) == ("확정", "재확정 필요")
    assert "확정하지 않은 시편이 있습니다: enf" in lib.plan_register("tape", rid, rid, False).error and "enf" in st.why
    _confirm(app, "tape", rid, *COUPONS)
    assert _register(app, "tape", rid, note="스팬").rev == 2 and lib.status("tape", rid).state == "same"
    body = json.loads((pc.lib / "test_recipes" / rid / "v0002.json").read_bytes())["body"]
    assert set(body) == {"jig"} and body["jig"]["enf"]["span_mm"] == 90.0

    ulib = user.recipe_library
    assert ulib.status("tape", rid).newer
    plan = ulib.plan_update("tape", rid)
    assert (plan.rev, [c.path for c in plan.changes], plan.affected, plan.error) == (2, ["jig.enf.span_mm"], (f"{rid}--enf",), "")
    assert ulib.update("tape", rid).error == "" and ulib.status("tape", rid).state == "same"
    assert (_state(user, "tape", rid, "dcb"), _state(user, "tape", rid, "enf")) == ("확정", "재확정 필요")   # ENF 값만 바뀌었다
    assert _confirm(user, "tape", rid, "enf") == [app.recipe_links.combo_status("tape", rid, "enf").recipe_hash]
    assert user.recipe_links.service("tape").method(rid).applies_to == COUPONS


# ---------------------------------------------------------------- 테이프 고속(단계 28): 시편 + 시험기 + 지그

def test_the_dupont_recipe_goes_through_the_library(pc):
    """시험기를 골라 불러오기 → 확정 → 구멍을 고쳐 등록 → 다른 프로젝트에서 새 버전으로 바꾸기. 시편 치수와 대상은
    본문에 실리지 않는다."""
    kind, rid, frame = "tape_impact", "tape_impact_std", "frame"
    apps = [pc.project(name) for name in ("p1", "p2")]
    for a in apps:
        a.project_service.update_package(frame_package(frame, new_frame()))
        _load(a, kind, rid, pkgs=(frame,))
        _confirm(a, kind, rid, frame)
    app, user = apps
    lib, svc = app.recipe_library, app.recipe_links.service(kind)
    assert lib.packages(kind) == (frame,) and lib.uses_rigs(kind) and SID in lib.rig_ids(kind)
    m = svc.method(rid)
    assert (m.spec, m.rig.rig_id, m.applies_to) == (default_spec(), SID, (frame,)) and lib.status(kind, rid).state == "same"

    square = replace(m.spec.jig_plate, thickness_mm=6.0, opening=Opening("rect", None, 25.0, 24.0))
    app.recipe_links.save_method(kind, replace(m, spec=replace(m.spec, jig_plate=square)))
    st = lib.status(kind, rid)
    hole = "spec.jig_plate.opening"
    assert st.state == "changed" and {c.path for c in st.changes} >= {
        "spec.jig_plate.thickness_mm", f"{hole}.shape", f"{hole}.size_a_mm", f"{hole}.size_b_mm"}
    _confirm(app, kind, rid, frame)
    assert _register(app, kind, rid, note="사각 구멍").rev == 2 and lib.status(kind, rid).state == "same"
    body = json.loads((pc.lib / "test_recipes" / rid / "v0002.json").read_bytes())["body"]
    assert set(body) == {"rig", "spec", "ids"} and body["spec"]["jig_plate"]["opening"]["shape"] == "rect"

    ulib = user.recipe_library
    assert ulib.status(kind, rid).newer and ulib.plan_update(kind, rid).affected == (f"{rid}--{frame}",)
    assert ulib.update(kind, rid).error == "" and ulib.status(kind, rid).state == "same"
    assert _state(user, kind, rid, frame) == "재확정 필요"
    assert _confirm(user, kind, rid, frame) == [app.recipe_links.combo_status(kind, rid, frame).recipe_hash]
