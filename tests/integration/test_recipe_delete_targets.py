"""2단계 후속: CHIT 시험 레시피(조건) 삭제 서비스와 확정 대상 공통 규칙(이번 확정으로 연결될 케이스).

- 삭제: 미확정 초안은 바로, 확정본은 연결된 케이스가 없을 때만(있으면 사유에 케이스 목록). 그 레시피 폴더만 지우고,
  실제 경로가 프로젝트 `test_recipes/` 밖이면 아무것도 지우지 않는다.
- 연결 대상: 두 시험 같은 규칙(`recipe_links.link_targets`) — 후보 중 미연결이거나 같은 레시피 ID의 확정본에 연결된
  케이스만 기본 체크, 확정하면 체크한 케이스만 연결, 방향을 몰래 바꾸지 않는다.
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.bend_recipes import BEND_LINK
from ap_pkg_matfit.application.recipe_links import confirmed_rows, link_targets
from ap_pkg_matfit.application.rig_recipes import RIG_LINK
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.chit_project import make_chit_project

BENDS = ("bend_a_front", "bend_a_rear")


def _chit(tmp_path):
    app = make_chit_project(tmp_path, datasets=False, v1=True).app()   # 옛 레시피 API 시험(D3b에서 조합 API로)
    return app, app.rig_recipes, app.project_service


def _draft(rr, rid: str, side: str = "rear"):
    r0 = rr.confirmed("chit_rear_comp")
    rr.save_draft(rr.new_draft(rid, r0.rig.rig_id, r0.package.package_id, "compression", side))
    return rid


def _index(app) -> list[str]:
    return json.loads((app.project_root / "test_recipes" / "index.json").read_text(encoding="utf-8"))["recipes"]


# ---------------------------------------------------------------- 1. 삭제

def test_delete_unconfirmed_draft_removes_only_its_folder(tmp_path):
    app, rr, _ps = _chit(tmp_path)
    before = rr.confirmed("chit_rear_comp")
    folder = app.project_root / "test_recipes" / _draft(rr, "t_draft")
    assert (folder / "draft.json").is_file() and "t_draft" in _index(app)
    s = rr.delete("t_draft")
    assert s.has_draft and s.confirmed == ()
    assert not folder.exists() and "t_draft" not in _index(app)
    assert "t_draft" not in [x.recipe_id for x in rr.list()]
    assert rr.confirmed("chit_rear_comp").recipe_hash == before.recipe_hash      # 다른 레시피는 그대로
    with pytest.raises(MatfitError) as e:
        rr.delete("t_draft")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_delete_confirmed_recipe_only_when_no_case_links_it(tmp_path):
    app, rr, ps = _chit(tmp_path)
    r = rr.confirm(_draft(rr, "t_front", "front"))
    snap = app.project_root / RIG_LINK.snapshot_file(r.recipe_id, r.recipe_hash)
    assert snap.is_file()
    assert rr.linked_cases("t_front") == ()
    s = rr.delete("t_front")                                   # 확정본이 있어도 연결이 없으면 지운다
    assert s.confirmed == (r.recipe_hash,) and not snap.parent.parent.exists()
    # 연결된 레시피는 지우지 않고 연결 케이스를 사유에 적는다(파일도 그대로)
    linked = rr.linked_cases("chit_rear_comp")
    assert set(linked) == set(pt.CHIT_CASE_IDS)
    with pytest.raises(MatfitError) as e:
        rr.delete("chit_rear_comp")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert all(cid in e.value.message for cid in pt.CHIT_CASE_IDS), e.value.message
    old = rr.confirmed("chit_rear_comp")
    assert (app.project_root / RIG_LINK.snapshot_file(old.recipe_id, old.recipe_hash)).is_file()
    # 연결을 다른 레시피로 옮기면 지울 수 있다(옛 확정본이라도 연결이 하나라도 남으면 거절)
    r2 = rr.confirm(_draft(rr, "t_rear2"))
    ps.link_rig_recipe([pt.CHIT_CASE_IDS[0]], r2.recipe_id, r2.recipe_hash)
    with pytest.raises(MatfitError) as e:
        rr.delete("chit_rear_comp")
    assert pt.CHIT_CASE_IDS[1] in e.value.message and pt.CHIT_CASE_IDS[0] not in e.value.message
    ps.link_rig_recipe([pt.CHIT_CASE_IDS[1]], r2.recipe_id, r2.recipe_hash)
    assert rr.delete("chit_rear_comp").confirmed
    assert not (app.project_root / "test_recipes" / "chit_rear_comp").exists()


def test_delete_refuses_recipe_used_by_unfinished_run(tmp_path):
    """케이스 연결을 옮겼어도 끝나지 않은(이어서 실행할 수 있는) 실행의 동결 계획이 그 확정 스냅샷을 쓰면 지우지 않는다:
    worker가 실행 중에 스냅샷 파일(recipe.json·rig_fixed.k)을 읽어, 지우면 그 실행이 NOT_FOUND로 실패한다.
    끝난 실행(성공·취소·재시도할 수 없는 실패)은 막지 않는다. 사유에 실행 id."""
    import sqlite3

    from ap_pkg_matfit.application.events import RunStatus
    from ap_pkg_matfit.application.run_service import RunRequest

    fx = make_chit_project(tmp_path, v1=True)
    app = fx.app()
    rr, ps, runs = app.rig_recipes, app.project_service, app.run_service
    done = runs.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == done
    queued = runs.submit(RunRequest("recipe", fx.recipe_path))
    r2 = rr.confirm(_draft(rr, "alt_rear"))
    ps.link_rig_recipe(list(pt.CHIT_CASE_IDS), r2.recipe_id, r2.recipe_hash)     # 케이스 연결은 다른 레시피로
    assert rr.linked_cases("chit_rear_comp") == ()
    assert runs.runs_using_snapshot("rig_recipes", "chit_rear_comp") == (queued,)
    assert runs.runs_using_snapshot("rig_recipes", "alt_rear") == ()
    old = rr.confirmed("chit_rear_comp")
    snap = app.project_root / RIG_LINK.snapshot_file(old.recipe_id, old.recipe_hash)

    def refused() -> str:
        with pytest.raises(MatfitError) as e:
            rr.delete("chit_rear_comp")
        assert e.value.code == ErrorCode.INVALID_INPUT and snap.is_file()
        return e.value.message

    msg = refused()
    assert queued in msg and done not in msg, msg
    # 재시도할 수 있는 실패(이어서 실행 가능)도 막고, 그렇지 않은 실패는 막지 않는다
    con = sqlite3.connect(app.project_root / ".runtime" / "runs.sqlite3")
    with con:
        con.execute("UPDATE runs SET status=?, error_code=? WHERE run_id=?",
                    (RunStatus.FAILED.value, str(ErrorCode.SOLVER_TIMEOUT), queued))
    assert queued in refused()
    with con:
        con.execute("UPDATE runs SET error_code=? WHERE run_id=?", (str(ErrorCode.MESH_INVALID), queued))
    con.close()
    assert runs.runs_using_snapshot("rig_recipes", "chit_rear_comp") == ()
    assert rr.delete("chit_rear_comp").confirmed and not snap.exists()


def test_delete_refusal_for_unfinished_run_clears_when_run_ends(tmp_path):
    """대기 실행이 그 레시피를 쓰는 동안은 지우지 않고, 그 실행이 끝나면(스냅샷을 그대로 읽어 성공) 지울 수 있다."""
    from ap_pkg_matfit.application.events import TERMINAL
    from ap_pkg_matfit.application.run_service import RunRequest

    fx = make_chit_project(tmp_path, v1=True)
    app = fx.app()
    rr, ps, runs = app.rig_recipes, app.project_service, app.run_service
    rid = runs.submit(RunRequest("recipe", fx.recipe_path))
    r2 = rr.confirm(_draft(rr, "alt_rear"))
    ps.link_rig_recipe(list(pt.CHIT_CASE_IDS), r2.recipe_id, r2.recipe_hash)
    with pytest.raises(MatfitError):
        rr.delete("chit_rear_comp")
    assert app.worker.run_once() == rid
    st = runs.status(rid)
    assert st.status in TERMINAL and st.error_code != str(ErrorCode.NOT_FOUND), st
    assert all("NOT_FOUND" not in (e.detail or "") for e in runs.events(rid, 0))
    assert rr.delete("chit_rear_comp").confirmed


def test_delete_never_follows_a_link_out_of_the_recipes_folder(tmp_path):
    app, rr, _ps = _chit(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("남겨야 할 파일", encoding="utf-8")
    folder = app.project_root / "test_recipes" / _draft(rr, "t_link")
    shutil.rmtree(folder)
    try:
        os.symlink(outside, folder, target_is_directory=True)
    except (OSError, NotImplementedError) as e:          # 링크를 만들 권한이 없는 환경
        pytest.skip(f"심볼릭 링크를 만들 수 없음: {e}")
    with pytest.raises(MatfitError) as err:
        rr.delete("t_link")
    assert err.value.code == ErrorCode.INVALID_INPUT
    assert (outside / "keep.txt").is_file() and folder.is_symlink()
    msg = err.value.message                                   # 화면 사유: 내부 저장 경로 대신 레시피 ID
    assert "t_link" in msg and "test_recipes" not in msg and str(tmp_path) not in msg, msg


def test_recipe_id_with_trailing_newline_is_a_format_error(tmp_path):
    """ID 형식 검사는 문자열 전체를 본다(`$`가 끝 줄바꿈 앞에서도 맞아 "r1\n"이 통과하던 것)."""
    app, rr, _ps = _chit(tmp_path)
    _draft(rr, "r1")
    r0 = rr.confirmed("chit_rear_comp")
    for call in (lambda: rr.delete("r1\n"), lambda: rr.draft("r1\n"),
                 lambda: rr.new_draft("r2\n", r0.rig.rig_id, r0.package.package_id, "compression", "rear")):
        with pytest.raises(MatfitError) as e:
            call()
        assert e.value.code == ErrorCode.INVALID_INPUT and "형식 오류" in e.value.message
    assert "r1" in _index(app)


def test_remove_dir_stays_inside_the_named_folder(tmp_path):
    files = LocalProjectFiles(tmp_path)
    (tmp_path / "test_recipes" / "a").mkdir(parents=True)
    (tmp_path / "test_recipes" / "a" / "x.json").write_text("{}", encoding="utf-8")
    (tmp_path / "keep").mkdir()
    for rel, within in (("test_recipes", "test_recipes"), ("keep", "test_recipes"), ("test_recipes/../keep",
                                                                                      "test_recipes")):
        with pytest.raises(MatfitError):
            files.remove_dir(rel, within)
    assert (tmp_path / "keep").is_dir() and (tmp_path / "test_recipes" / "a" / "x.json").is_file()
    assert files.remove_dir("test_recipes/none", "test_recipes") is False
    assert files.remove_dir("test_recipes/a", "test_recipes") is True
    assert not (tmp_path / "test_recipes" / "a").exists() and (tmp_path / "test_recipes").is_dir()


def test_remove_dir_checks_real_path_even_if_link_detection_misses(tmp_path, monkeypatch):
    """링크 판별을 놓쳐도(Python 3.11의 `is_symlink()`는 Windows 연결 지점을 링크로 보지 않는다) 실제 경로가 `within`
    바로 아래의 같은 이름이 아니면 지우지 않는다 — 이웃 레시피 폴더를 가리키는 연결 지점을 따라가 그 폴더를 지우지 않게.
    리눅스에서는 심볼릭 링크로 흉내 낸다."""
    from ap_pkg_matfit.infrastructure.files import project_files as pf

    files = LocalProjectFiles(tmp_path)
    rec = tmp_path / "test_recipes"
    victim, deep, outside = rec / "t_victim", rec / "deep" / "t_deep", tmp_path / "outside"
    for d in (victim, deep, outside):
        d.mkdir(parents=True)
        (d / "keep.json").write_text("{}", encoding="utf-8")
    links = {"t_sib": victim, "t_deep": deep, "t_out": outside}   # 이웃(이름 다름)·더 깊은 곳(같은 이름)·밖
    try:
        for name, dest in links.items():
            os.symlink(dest, rec / name, target_is_directory=True)
    except (OSError, NotImplementedError) as e:          # 링크를 만들 권한이 없는 환경
        pytest.skip(f"심볼릭 링크를 만들 수 없음: {e}")
    assert all(pf._is_link(rec / name) for name in links)          # noqa: SLF001
    monkeypatch.setattr(pf, "_is_link", lambda _p: False)           # 링크 판별을 놓친 경우
    for name in links:
        with pytest.raises(MatfitError) as e:
            files.remove_dir(f"test_recipes/{name}", "test_recipes")
        assert e.value.code == ErrorCode.INVALID_INPUT
    assert all((d / "keep.json").is_file() for d in (victim, deep, outside))
    assert files.remove_dir("test_recipes/t_victim", "test_recipes") is True     # 일반 폴더는 지운다
    assert not victim.exists() and (deep / "keep.json").is_file()


# ---------------------------------------------------------------- 2. 확정 대상 공통 규칙

def test_chit_targets_default_rule_and_link_exactly_checked(tmp_path):
    app, rr, ps = _chit(tmp_path)
    old = rr.confirmed("chit_rear_comp")
    a, b = pt.CHIT_CASE_IDS
    # 같은 레시피 ID의 확정본에 연결된 같은 방향 케이스 → 기본 체크
    assert [(t.case_id, t.default) for t in rr.link_targets("chit_rear_comp", "rear")] == [(a, True), (b, True)]
    # 다른 레시피에 연결된 케이스는 후보로 보이되 기본 체크 아님, 다른 방향 케이스는 후보가 아님
    assert [(t.case_id, t.default) for t in rr.link_targets("t_new", "rear")] == [(a, False), (b, False)]
    assert rr.link_targets("t_new", "front") == ()
    # 재확정(값 변경) → 체크한 a만 새 확정본으로, b는 그대로
    d = rr.draft("chit_rear_comp")
    tip = d.chit.tip
    rr.save_draft(replace(d, chit=replace(d.chit, tip=replace(tip, length_mm=tip.length_mm + 1.0))))
    r1 = rr.confirm("chit_rear_comp")
    assert rr.link_confirmed(r1, [a]) == (a,)
    assert ps.load().case(a).test_recipe_hash == r1.recipe_hash
    assert ps.load().case(b).test_recipe_hash == old.recipe_hash
    assert rr.link_confirmed(r1, [a]) == ()                     # 이미 그 확정본이면 다시 연결하지 않는다
    # 방향이 다른 케이스는 연결하지 않는다(방향을 몰래 바꾸지 않음)
    ps.update_case(replace(ps.load().case(b), orientation="front", test_recipe_id=None, test_recipe_hash=None))
    with pytest.raises(MatfitError) as e:
        rr.link_confirmed(r1, [b])
    assert e.value.code == ErrorCode.INVALID_INPUT and b in e.value.message
    assert ps.load().case(b).orientation == "front" and ps.load().case(b).test_recipe_id is None
    assert [t.case_id for t in rr.link_targets("chit_rear_comp", "rear")] == [a]
    # 기본 체크 그대로 연결(autolink)도 같은 규칙: b는 후보가 아니어서 미연결로 남고 안내 목록에 든다
    assert rr.autolink(r1) == ()
    assert rr.last_unmatched == (b,)


def test_bend_targets_follow_the_same_rule(project):
    app = project.app()
    svc, ps = app.bend_recipes, app.project_service
    r = svc.confirm("bend_std", project.recipe_path, BENDS)
    ps.link_bend_recipe([BENDS[0]], "bend_std", r.recipe_hash)
    other = svc.confirm("bend_other", project.recipe_path, (BENDS[1],))
    ps.link_bend_recipe([BENDS[1]], "bend_other", other.recipe_hash)
    got = link_targets(BEND_LINK, ps.load().cases, "bend_std", BENDS)
    assert [(t.case_id, t.default) for t in got] == [(BENDS[0], True), (BENDS[1], False)]
    assert got[1].current == f"bend_other@{other.recipe_hash[:8]}" and "다른 레시피" in got[1].note
    # 후보(레시피 조건) 밖 케이스는 목록에 없다
    assert [t.case_id for t in link_targets(BEND_LINK, ps.load().cases, "bend_std", BENDS[:1])] == [BENDS[0]]
    # 확정 목록 행: 열 내용(조건 = 개수·방향, 연결 케이스)
    rows = {(x.recipe_id, x.recipe_hash): x for x in app.recipe_links.confirmed_rows("bend")}
    assert rows[("bend_std", r.recipe_hash)].summary == "2개(전면·후면)"
    assert rows[("bend_std", r.recipe_hash)].cases == (BENDS[0],)
    assert rows[("bend_other", other.recipe_hash)].summary == "1개(후면)"


def test_chit_confirmed_rows_show_korean_condition(tmp_path):
    app, rr, ps = _chit(tmp_path)
    rows = app.recipe_links.confirmed_rows("rig")
    row = next(x for x in rows if x.recipe_id == "chit_rear_comp")
    assert row.summary == "압축 · 후면" and row.latest and set(row.cases) == set(pt.CHIT_CASE_IDS)
    assert "rear" not in row.summary and row.snapshot_file
    assert confirmed_rows(RIG_LINK, None, None, ps.load().cases) == ()
