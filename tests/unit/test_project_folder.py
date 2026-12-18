"""새 프로젝트 폴더 규칙(application/project_folder.py): 위치/ID, 같은 이름 위치, 빈 폴더만, 프로젝트 안 거절."""
from __future__ import annotations

from pathlib import Path

import pytest

from ap_pkg_matfit.application import project_folder as pf
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError


def _err(location: str, name: str) -> str:
    with pytest.raises(MatfitError) as ei:
        pf.target_dir(location, name)
    assert ei.value.code is ErrorCode.INVALID_INPUT
    return ei.value.message


def test_target_is_location_slash_id_and_nothing_written(tmp_path: Path):
    where = tmp_path / "a" / "b"
    t = pf.target_dir(f"  {where}  ", " pkg_b_2026 ")
    assert t == where / "pkg_b_2026" and not where.exists()        # 검사만, 쓰지 않음
    assert pf.make_dir(t) == t and t.is_dir()                       # 상위 폴더까지 만든다
    assert pf.target_dir(str(where), "pkg_b_2026") == t             # 이미 있는 빈 폴더는 그대로 쓴다


def test_location_with_same_name_is_used_as_is(tmp_path: Path):
    same = tmp_path / "PKG_B"
    assert pf.target_dir(str(same), "pkg_b") == same                # 없는 폴더도(대소문자 무시)
    same.mkdir()
    assert pf.target_dir(str(same), "pkg_b") == same
    (same / "x.txt").write_text("x", encoding="utf-8")
    assert "비어 있지 않습니다" in _err(str(same), "pkg_b")
    assert pf.preview_dir(str(same), "pkg_b") == str(same)
    assert pf.preview_dir(str(tmp_path), "pkg_b") == str(tmp_path / "pkg_b")


def test_refuses_existing_project_nonempty_file_and_inside_project(tmp_path: Path):
    proj = tmp_path / "p1"
    proj.mkdir()
    (proj / "project.json").write_text("{}", encoding="utf-8")
    assert "이미 프로젝트" in _err(str(tmp_path), "p1")
    assert "프로젝트 폴더 안" in _err(str(proj), "inner")
    assert "프로젝트 폴더 안" in _err(str(proj / "deeper"), "inner")
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "keep").mkdir()
    assert "비어 있지 않습니다" in _err(str(tmp_path), "busy")
    (tmp_path / "f").write_text("x", encoding="utf-8")
    assert "같은 이름의 파일" in _err(str(tmp_path), "f")


@pytest.mark.parametrize("name", ["", "a/b", "a\\b", "a:b", "a*b", "con", "LPT1.txt", "x.", ".", "..", "a" * 65])
def test_bad_folder_names(tmp_path: Path, name: str):
    assert pf.folder_name_problem(name) is not None
    _err(str(tmp_path), name)
    assert pf.preview_dir(str(tmp_path), name) is None
    assert pf.folder_name_problem(" x") is not None and pf.target_dir(str(tmp_path), " x ") == tmp_path / "x"


def test_location_must_be_absolute(tmp_path: Path):
    assert "위치" in _err("", "p")
    assert "전체 경로" in _err("relative/dir", "p")
    assert "ID를 입력" in _err(str(tmp_path), "  ")
    assert pf.preview_dir("relative/dir", "p") is None and pf.preview_dir("", "p") is None


def test_make_dir_reports_os_error(tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(MatfitError) as ei:
        pf.make_dir(blocker / "sub")
    assert ei.value.code is ErrorCode.INVALID_INPUT and "만들 수 없습니다" in ei.value.message
