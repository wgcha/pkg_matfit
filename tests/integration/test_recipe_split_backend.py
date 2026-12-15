"""단계 18 E 백엔드 보탬(B1–B6, 계약 stage18e-recipe-split-ui.md §4): 방법 저장 + 케이스 조건 사본, 케이스 조건·PKG
맞추기, 새 조건 케이스 자동 연결, PKG 시편, 조건별 미리보기, 쓰는 조건 키 삭제 거절. 값은 모두 예시 값이다."""
from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from ap_pkg_matfit.application.recipe_links import ASSIGN_LINKED, ASSIGN_REDO, ASSIGN_TODO
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from tests.fixtures.combo_project import BEND_METHOD, make_combo_project, thicker


@pytest.fixture
def combo(tmp_path):
    fx = make_combo_project(tmp_path, rig=False)
    return fx, fx.app()


def _case(app, cid):
    c = app.project_service.load().case(cid)
    assert c is not None
    return c


def _confirm(app, *pkgs):
    res = app.recipe_links.confirm_combos("bend", "bend_std", list(pkgs))
    assert all(r.error is None for r in res), [r.error for r in res]
    return res


# ---------------------------------------------------------------- B4 specimen_for

def test_specimen_for_existing_new_and_unknown(combo):
    _fx, app = combo
    ps = app.project_service
    assert ps.specimen_for("pkg_a") == "spec_a"
    ps.update_package(PackageSpec("pkg_c", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.5, "emc"))))
    sid = ps.specimen_for("pkg_c")
    assert sid == "spec_pkg_c"
    assert any(s.specimen_id == sid and s.package_id == "pkg_c" for s in ps.load().specimens)
    assert ps.specimen_for("pkg_c") == sid                      # 두 번째는 그대로(새로 만들지 않음)
    with pytest.raises(MatfitError) as e:
        ps.specimen_for("no_such_pkg")
    assert e.value.code == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------- B5 preview_combo(keys)

def test_preview_combo_keys_filter_and_unknown_key(combo):
    _fx, app = combo
    svc = app.recipe_links.service("bend")
    both = svc.preview_combo("bend_std", "pkg_a")
    assert len(both) == 2
    one = svc.preview_combo("bend_std", "pkg_a", keys=["rear"])
    assert len(one) == 1 and one[0].case.orientation == "rear"
    assert one[0].case.condition_id == "bend_std:rear"
    with pytest.raises(MatfitError) as e:
        svc.preview_combo("bend_std", "pkg_a", keys=["nope"])
    assert e.value.code == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------- B1 save_method + sync_cases

def test_save_method_syncs_condition_copies_to_cases(combo):
    _fx, app = combo
    links = app.recipe_links
    m = links.service("bend").method("bend_std")
    rear = replace(m.conditions[1], span_offset_mm=0.5)
    done = links.save_method("bend", replace(m, conditions=(m.conditions[0], rear), friction_static=0.2))
    assert set(done) == {"bend_a_front", "bend_a_rear"}          # 마찰은 두 조건 모두, 스팬은 rear만
    assert _case(app, "bend_a_rear").span_offset_mm == 0.5
    assert _case(app, "bend_a_front").span_offset_mm == 0.0
    assert _case(app, "bend_a_front").friction_static == 0.2
    assert links.save_method("bend", links.service("bend").method("bend_std")) == ()    # 그대로면 바뀐 케이스 없음


# ---------------------------------------------------------------- B6 쓰는 조건 키 삭제 거절

def test_save_method_refuses_removing_used_condition_key(combo):
    _fx, app = combo
    links = app.recipe_links
    m = links.service("bend").method("bend_std")
    with pytest.raises(MatfitError) as e:
        links.save_method("bend", replace(m, conditions=(m.conditions[0],)))
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert "bend_a_rear" in e.value.message and "rear" in e.value.message
    assert [c.key for c in links.service("bend").method("bend_std").conditions] == ["front", "rear"]   # 저장 안 됨
    app.project_service.delete_case("bend_a_rear")
    links.save_method("bend", replace(m, conditions=(m.conditions[0],)))       # 쓰는 케이스가 없으면 된다
    assert [c.key for c in links.service("bend").method("bend_std").conditions] == ["front"]


# ---------------------------------------------------------------- B2 assign_case

def test_assign_case_moves_specimen_condition_and_links_when_confirmed(combo):
    _fx, app = combo
    links = app.recipe_links
    _confirm(app, "pkg_a", "pkg_b")
    assert links.case_status(_case(app, "bend_a_rear")).startswith("✓")
    note = links.assign_case("bend_a_rear", "bend_std:front", "pkg_b")
    c = _case(app, "bend_a_rear")
    assert c.specimen_id == "spec_b" and c.condition_id == "bend_std:front" and c.orientation == "front"
    assert c.bend_recipe_id == "bend_std--pkg_b"                   # 다른 조합의 확정본에 다시 연결
    assert note == ASSIGN_LINKED.format(rid="bend_std--pkg_b")


def test_assign_case_unconfirmed_combo_unlinks_and_says_todo(combo):
    _fx, app = combo
    links = app.recipe_links
    _confirm(app, "pkg_a")
    assert _case(app, "bend_a_front").bend_recipe_id == "bend_std--pkg_a"
    note = links.assign_case("bend_a_front", "bend_std:front", "pkg_b")
    c = _case(app, "bend_a_front")
    assert c.bend_recipe_id is None and c.bend_recipe_hash is None    # 조합이 바뀌어 연결을 풀었다
    assert note == ASSIGN_TODO.format(rid="bend_std--pkg_b")
    assert links.case_status(c) == "미확정 bend_std--pkg_b"


def test_assign_case_redo_note_and_refuses_pkg_not_applied(combo):
    _fx, app = combo
    links = app.recipe_links
    _confirm(app, "pkg_b")
    thicker(app, "pkg_b")
    assert links.assign_case("bend_a_front", "bend_std:front", "pkg_b") == ASSIGN_REDO.format(rid="bend_std--pkg_b")
    assert links.case_status(_case(app, "bend_a_front")).startswith("⚠ 재확정 필요")
    links.save_method("bend", replace(BEND_METHOD, method_id="bend_alt", applies_to=("pkg_a",)))
    with pytest.raises(MatfitError) as e:
        links.assign_case("bend_a_front", "bend_alt:front", "pkg_b")
    assert e.value.code == ErrorCode.INVALID_INPUT and "적용 PKG" in e.value.message
    assert _case(app, "bend_a_front").condition_id == "bend_std:front"     # 거절이면 그대로


# ---------------------------------------------------------------- B3 autolink_new_case(조건 경로)

def test_autolink_new_condition_case_links_confirmed_or_says_todo(combo):
    _fx, app = combo
    links, ps = app.recipe_links, app.project_service
    _confirm(app, "pkg_a")
    ps.add_case(links.case_for_condition("bend", "bend_std:rear", "rear_a2", ps.specimen_for("pkg_a")),
                join_stages=False)
    assert links.autolink_new_case("rear_a2").strip() == ASSIGN_LINKED.format(rid="bend_std--pkg_a")
    assert _case(app, "rear_a2").bend_recipe_id == "bend_std--pkg_a"
    ps.add_case(links.case_for_condition("bend", "bend_std:rear", "rear_b1", ps.specimen_for("pkg_b")),
                join_stages=False)
    assert links.autolink_new_case("rear_b1").strip() == ASSIGN_TODO.format(rid="bend_std--pkg_b")
    assert _case(app, "rear_b1").bend_recipe_id is None


# ---------------------------------------------------------------- 확정 두 단계(화면: 배경 = 스냅샷, UI 스레드 = 연결)

def test_confirm_snapshots_write_no_project_then_link_combos_links(combo):
    _fx, app = combo
    links = app.recipe_links
    project = app.project_root / "project.json"
    before = project.read_bytes()
    snaps = links.confirm_snapshots("bend", "bend_std", ["pkg_a", "pkg_b"])
    assert [r.error for r in snaps] == [None, None]
    assert all(r.snapshot is not None and r.linked == () for r in snaps)
    assert project.read_bytes() == before                     # 배경 작업 단계는 project.json을 쓰지 않는다
    assert _case(app, "bend_a_front").bend_recipe_id is None
    done = links.link_combos("bend", snaps)
    assert [(r.combo_id, r.error, r.linked) for r in done] == [
        ("bend_std--pkg_a", None, ("bend_a_front", "bend_a_rear")), ("bend_std--pkg_b", None, ())]
    assert _case(app, "bend_a_rear").bend_recipe_id == "bend_std--pkg_a"
    assert {s.state for s in links.combo_table("bend")} == {"확정"}
    # 실패한 1단계 결과는 2단계를 그대로 지난다(스냅샷 없음)
    bad = links.confirm_snapshots("bend", "bend_std", ["pkg_zz"])
    assert bad[0].error is not None and bad[0].snapshot is None
    assert links.link_combos("bend", bad) == bad


def test_unlinked_cases_and_relink_combos_finish_interrupted_confirm(combo):
    """확정 1단계(스냅샷)만 남은 조합(2단계 전에 프로세스가 끝남): `unlinked_cases`가 찾고 `relink_combos`가 스냅샷을 쓰지
    않고 연결만 한다. 확정이 아닌 조합은 오류 결과."""
    _fx, app = combo
    links = app.recipe_links
    assert links.unlinked_cases(links.combo_table("bend")) == {}               # 미확정 조합은 세지 않는다
    links.confirm_snapshots("bend", "bend_std", ["pkg_a", "pkg_b"])
    assert links.unlinked_cases(links.combo_table("bend")) == {"bend_std--pkg_a": ("bend_a_front", "bend_a_rear")}
    snaps = sorted(p.name for p in (app.project_root / "recipes").rglob("*") if p.is_file())
    done = links.relink_combos("bend", ["bend_std--pkg_a"])
    assert [(r.combo_id, r.error, r.linked) for r in done] == [
        ("bend_std--pkg_a", None, ("bend_a_front", "bend_a_rear"))]
    assert sorted(p.name for p in (app.project_root / "recipes").rglob("*") if p.is_file()) == snaps
    assert links.unlinked_cases(links.combo_table("bend")) == {}
    assert _case(app, "bend_a_front").bend_recipe_hash == done[0].snapshot.recipe_hash
    thicker(app, "pkg_b")                                                       # pkg_b 재확정 필요
    bad = links.relink_combos("bend", ["bend_std--pkg_b", "not-a-combo"])
    assert [r.error.code for r in bad] == [ErrorCode.INVALID_STATE, ErrorCode.INVALID_INPUT]


def test_join_stages_and_drop_unused_specimens(combo):
    """[하중 추가] 되돌리기용: 케이스를 단계에 나중에 넣고(`join_stages`), 새로 만든 빈 시편을 지운다(쓰는 케이스가 있거나
    지울 것이 없으면 그대로 — 저장도 하지 않음)."""
    _fx, app = combo
    ps = app.project_service
    ps.update_package(PackageSpec("pkg_c", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.5, "emc"))))
    project = app.project_root / "project.json"
    before = project.read_bytes()
    sid = ps.specimen_for("pkg_c")
    assert ps.drop_unused_specimens({sid, "spec_a"}) == (sid,)                  # spec_a는 케이스가 쓴다
    assert project.read_bytes() == before
    assert ps.drop_unused_specimens({"spec_a"}) == () and project.read_bytes() == before
    ps.add_case(replace(_case(app, "bend_a_front"), case_id="late_join", bend_recipe_id=None, bend_recipe_hash=None),
                join_stages=False)
    recipe = (app.project_root / "recipes" / "combo_bend.yaml").read_text(encoding="utf-8")
    assert "late_join" not in recipe
    assert "static_fit" in ps.join_stages("late_join")
    assert "late_join" in (app.project_root / "recipes" / "combo_bend.yaml").read_text(encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        ps.join_stages("no_such_case")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_mutate_waits_for_other_thread_read_modify_save(combo):
    """`_mutate`는 읽기-바꾸기-저장을 잠금 안에서: 다른 스레드의 쓰기가 끝나기 전 매니페스트로 덮어쓰지 않는다."""
    _fx, app = combo
    ps = app.project_service
    inside, release = threading.Event(), threading.Event()

    def slow(m):  # noqa: ANN001, ANN202 - 배경 스레드 쓰기(읽은 뒤 멈춤)
        inside.set()
        assert release.wait(10)
        return replace(m, name="예시 이름")

    t1 = threading.Thread(target=ps._mutate, args=(slow,))
    t2 = threading.Thread(target=ps.update_case, args=(replace(_case(app, "bend_a_rear"), role="validation"),))
    t1.start()
    try:
        assert inside.wait(10)
        t2.start()
        t2.join(0.3)
        assert t2.is_alive()                                   # 앞 쓰기가 끝날 때까지 기다린다
    finally:
        release.set()
        t1.join(10)
        if t2.ident is not None:
            t2.join(10)
    m = ps.load()
    assert m.name == "예시 이름" and m.case("bend_a_rear").role == "validation"
