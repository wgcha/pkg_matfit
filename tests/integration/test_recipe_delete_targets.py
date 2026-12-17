"""2단계 후속: CHIT 시험 레시피(방법) 삭제와 조합 확정 대상 규칙(이번 확정으로 연결될 케이스, 단계 18 조합 API).

- 삭제(`delete_method`): 방법 폴더와 목록의 그 ID만 지운다(조합 확정본은 남김). 그 방법 조건을 쓰거나 그 조합에
  연결된 케이스가 있으면 거절(사유에 케이스 목록), 끝나지 않은 실행이 그 조합 확정본을 쓰면 거절(사유에 실행 id).
  실제 경로가 프로젝트 `test_recipes/` 밖이면 아무것도 지우지 않는다.
- 연결 대상: 두 시험 같은 규칙(`sync_targets`) — 그 방법 조건 × 그 PKG 케이스 중 미연결이거나 같은 조합에 연결된
  케이스만 확정본에 연결하고, 다른 조합에 연결된 케이스는 건드리지 않는다.
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.chit_project import confirm_chit_method, make_chit_project
from tests.fixtures.combo_project import BEND_METHOD, confirm_bend_method

BENDS = ("bend_a_front", "bend_a_rear")
PKG = pt.CHIT_PACKAGE.package_id


def _chit(tmp_path, datasets: bool = False):
    fx = make_chit_project(tmp_path, datasets=datasets)
    app = fx.app()
    return fx, app, app.rig_recipes, app.project_service


def _method(app, mid: str, side: str = "rear") -> str:
    """대역 시험기로 CHIT 방법만 저장한다(적용 PKG = 템플릿 PKG, 확정 없음)."""
    rr = app.rig_recipes
    app.recipe_links.save_method("rig", rr.new_method(mid, pt.CHIT_RIG_ID, "compression", side, applies_to=(PKG,)))
    return mid


def _index(app) -> dict:
    return json.loads((app.project_root / "test_recipes" / "index.json").read_text(encoding="utf-8"))


def _move_cases(app, method_id: str, case_ids=pt.CHIT_CASE_IDS) -> None:
    for cid in case_ids:
        app.recipe_links.assign_case(cid, method_id, PKG)


# ---------------------------------------------------------------- 1. 삭제

def test_delete_unconfirmed_method_removes_only_its_folder(tmp_path):
    _fx, app, rr, _ps = _chit(tmp_path)
    before = rr.confirmed(pt.CHIT_COMBO_ID)
    folder = app.project_root / "test_recipes" / _method(app, "t_draft")
    assert (folder / "method.json").is_file() and "t_draft" in _index(app)["methods"]
    m = rr.delete_method("t_draft")
    assert m.method_id == "t_draft"                            # 지운 방법을 돌려준다
    assert not folder.exists() and "t_draft" not in _index(app)["methods"] and "t_draft" not in rr.methods()
    assert rr.confirmed(pt.CHIT_COMBO_ID).recipe_hash == before.recipe_hash      # 다른 방법·조합은 그대로
    with pytest.raises(MatfitError) as e:
        rr.delete_method("t_draft")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_delete_method_only_when_no_case_uses_it(tmp_path):
    _fx, app, rr, _ps = _chit(tmp_path)
    (combo,) = confirm_chit_method(app, "t_front", side="front")
    snap = app.project_root / "test_recipes" / combo
    assert snap.is_dir()
    rr.delete_method("t_front")                                # 확정본이 있어도 쓰는 케이스가 없으면 지운다
    assert not (app.project_root / "test_recipes" / "t_front").exists()
    assert snap.is_dir() and rr.confirmed(combo).method_id == "t_front"          # 조합 확정본은 남긴다
    # 케이스가 그 조건을 쓰면 지우지 않고 케이스를 사유에 적는다(파일도 그대로)
    with pytest.raises(MatfitError) as e:
        rr.delete_method(pt.CHIT_METHOD_ID)
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert all(cid in e.value.message for cid in pt.CHIT_CASE_IDS), e.value.message
    assert (app.project_root / "test_recipes" / pt.CHIT_METHOD_ID / "method.json").is_file()
    # 케이스를 다른 방법으로 옮기면 지울 수 있다(하나라도 남으면 거절)
    confirm_chit_method(app, "t_rear2")
    _move_cases(app, "t_rear2", pt.CHIT_CASE_IDS[:1])
    with pytest.raises(MatfitError) as e:
        rr.delete_method(pt.CHIT_METHOD_ID)
    assert pt.CHIT_CASE_IDS[1] in e.value.message and pt.CHIT_CASE_IDS[0] not in e.value.message
    _move_cases(app, "t_rear2", pt.CHIT_CASE_IDS[1:])
    rr.delete_method(pt.CHIT_METHOD_ID)
    assert not (app.project_root / "test_recipes" / pt.CHIT_METHOD_ID).exists()
    assert rr.confirmed(pt.CHIT_COMBO_ID).method_id == pt.CHIT_METHOD_ID       # 조합 확정본 폴더는 그대로


def test_delete_refuses_method_used_by_unfinished_run(tmp_path):
    """케이스를 다른 방법으로 옮겼어도 끝나지 않은(이어서 실행할 수 있는) 실행의 동결 계획이 그 조합 확정본을 쓰면
    방법을 지우지 않는다(지운 방법의 조합을 worker가 실행 중에 읽는다). 끝난 실행(성공·취소·재시도할 수 없는 실패)은
    막지 않는다. 사유에 실행 id."""
    import sqlite3

    from ap_pkg_matfit.application.events import RunStatus
    from ap_pkg_matfit.application.run_service import RunRequest

    fx, app, rr, _ps = _chit(tmp_path, datasets=True)
    runs = app.run_service
    done = runs.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == done
    queued = runs.submit(RunRequest("recipe", fx.recipe_path))
    confirm_chit_method(app, "alt_rear")
    _move_cases(app, "alt_rear")                               # 케이스 조건·연결은 다른 방법으로
    assert runs.runs_using_snapshot("rig_recipes", pt.CHIT_COMBO_ID) == (queued,)
    assert runs.runs_using_snapshot("rig_recipes", f"alt_rear--{PKG}") == ()
    folder = app.project_root / "test_recipes" / pt.CHIT_METHOD_ID

    def refused() -> str:
        with pytest.raises(MatfitError) as e:
            rr.delete_method(pt.CHIT_METHOD_ID)
        assert e.value.code == ErrorCode.INVALID_INPUT and (folder / "method.json").is_file()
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
    assert runs.runs_using_snapshot("rig_recipes", pt.CHIT_COMBO_ID) == ()
    rr.delete_method(pt.CHIT_METHOD_ID)
    assert not folder.exists()


def test_delete_refusal_for_unfinished_run_clears_when_run_ends(tmp_path):
    """대기 실행이 그 조합을 쓰는 동안은 방법을 지우지 않고, 그 실행이 끝나면(확정본을 그대로 읽어 성공) 지울 수 있다."""
    from ap_pkg_matfit.application.events import TERMINAL
    from ap_pkg_matfit.application.run_service import RunRequest

    fx, app, rr, _ps = _chit(tmp_path, datasets=True)
    runs = app.run_service
    rid = runs.submit(RunRequest("recipe", fx.recipe_path))
    confirm_chit_method(app, "alt_rear")
    _move_cases(app, "alt_rear")
    with pytest.raises(MatfitError):
        rr.delete_method(pt.CHIT_METHOD_ID)
    assert app.worker.run_once() == rid
    st = runs.status(rid)
    assert st.status in TERMINAL and st.error_code != str(ErrorCode.NOT_FOUND), st
    assert all("NOT_FOUND" not in (e.detail or "") for e in runs.events(rid, 0))
    rr.delete_method(pt.CHIT_METHOD_ID)


def test_delete_never_follows_a_link_out_of_the_recipes_folder(tmp_path):
    _fx, app, rr, _ps = _chit(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("남겨야 할 파일", encoding="utf-8")
    folder = app.project_root / "test_recipes" / _method(app, "t_link")
    shutil.copy2(folder / "method.json", outside / "method.json")       # 링크를 따라가도 방법으로 읽힌다
    shutil.rmtree(folder)
    try:
        os.symlink(outside, folder, target_is_directory=True)
    except (OSError, NotImplementedError) as e:          # 링크를 만들 권한이 없는 환경
        pytest.skip(f"심볼릭 링크를 만들 수 없음: {e}")
    with pytest.raises(MatfitError) as err:
        rr.delete_method("t_link")
    assert err.value.code == ErrorCode.INVALID_INPUT
    assert (outside / "keep.txt").is_file() and (outside / "method.json").is_file() and folder.is_symlink()
    assert "t_link" in rr.methods()


def test_method_id_with_trailing_newline_is_a_format_error(tmp_path):
    """ID 형식 검사는 문자열 전체를 본다(`$`가 끝 줄바꿈 앞에서도 맞아 "r1\n"이 통과하던 것)."""
    _fx, app, rr, _ps = _chit(tmp_path)
    _method(app, "r1")
    for call in (lambda: rr.delete_method("r1\n"), lambda: rr.method("r1\n"), lambda: rr.confirmed("r1\n"),
                 lambda: rr.new_method("r2\n", pt.CHIT_RIG_ID, "compression", "rear")):
        with pytest.raises(MatfitError) as e:
            call()
        assert e.value.code == ErrorCode.INVALID_INPUT and "형식 오류" in e.value.message
    assert "r1" in rr.methods()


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


# ---------------------------------------------------------------- 2. 조합 확정 대상 공통 규칙

def test_chit_confirm_links_only_its_condition_cases(tmp_path):
    """재확정(방법 값 변경)은 그 방법 조건 케이스 중 미연결이거나 같은 조합에 연결된 것만 새 확정본으로 옮기고, 다른
    방법 조합으로 옮긴 케이스는 건드리지 않는다. 이미 그 확정본이면 다시 연결하지 않는다."""
    _fx, app, rr, ps = _chit(tmp_path)
    links = app.recipe_links
    a, b = pt.CHIT_CASE_IDS
    (other,) = confirm_chit_method(app, "t_other")
    _move_cases(app, "t_other", (b,))
    before_b = ps.load().case(b)
    m = rr.method(pt.CHIT_METHOD_ID)
    tip = m.chit.tip
    links.save_method("rig", replace(m, chit=replace(m.chit, tip=replace(tip, length_mm=tip.length_mm + 1.0))))
    (r1,) = links.confirm_combos("rig", pt.CHIT_METHOD_ID, [PKG])
    assert r1.error is None and r1.linked == (a,)
    assert ps.load().case(a).test_recipe_hash == r1.snapshot.recipe_hash
    assert ps.load().case(b) == before_b and before_b.test_recipe_id == other
    (again,) = links.confirm_combos("rig", pt.CHIT_METHOD_ID, [PKG])
    assert again.linked == () and again.snapshot.recipe_hash == r1.snapshot.recipe_hash


def test_bend_confirm_follows_the_same_rule(project):
    app = project.app()
    ps, links = app.project_service, app.recipe_links
    r = confirm_bend_method(app, case_ids=BENDS[:1])
    other = confirm_bend_method(app, case_ids=BENDS[1:], method=replace(BEND_METHOD, method_id="bend_other"))
    assert ps.load().case(BENDS[0]).bend_recipe_id == r.recipe_id
    assert ps.load().case(BENDS[1]).bend_recipe_id == other.recipe_id == "bend_other--pkg_a"
    before = ps.load().case(BENDS[1])
    m = app.bend_recipes.method("bend_std")
    links.save_method("bend", replace(m, conditions=(replace(m.conditions[0], span_offset_mm=0.25),)
                                      + m.conditions[1:]))
    (res,) = links.confirm_combos("bend", "bend_std", ["pkg_a"])
    assert res.error is None and res.linked == (BENDS[0],) and res.snapshot.recipe_hash != r.recipe_hash
    assert ps.load().case(BENDS[1]) == before                  # 다른 방법 조합에 연결된 케이스는 그대로
    assert links.combo_status("bend", "bend_other", "pkg_a").state == "확정"
