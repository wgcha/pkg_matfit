"""파일 바꾸기의 다시 해 보기(Windows에서 다른 프로그램이 잠깐 잡고 있는 파일)."""
from __future__ import annotations

import os

import pytest

from ap_pkg_matfit.infrastructure.files import replacing
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.user_settings import JsonUserSettings


@pytest.fixture
def world(monkeypatch):  # noqa: ANN001, ANN201
    """`block(n, winerror)` = `os.replace`를 n번 실패하게 한다. 기다린 시간은 `waits`에 쌓인다."""
    real, left, waits = os.replace, {"n": 0, "winerror": 5}, []

    def replace(src, dst):  # noqa: ANN001, ANN202
        if left["n"] > 0:
            left["n"] -= 1
            e = PermissionError(13, "액세스가 거부되었습니다")
            e.winerror = left["winerror"]
            raise e
        real(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(replacing.time, "sleep", waits.append)
    return lambda n, winerror=5: left.update(n=n, winerror=winerror), waits


@pytest.mark.parametrize("winerror", [5, 32])
def test_a_file_held_for_a_moment_is_saved(tmp_path, world, winerror):
    block, waits = world
    files, settings = LocalProjectFiles(tmp_path), JsonUserSettings(tmp_path / "settings.json")
    block(2, winerror)
    files.write_bytes_atomic("a.json", b"new", "t")
    block(2, winerror)
    settings.add_recent_project("/p")
    assert files.read_bytes("a.json") == b"new" and settings.recent_projects() == ("/p",)
    assert waits == [0.1, 0.2] * 2


def test_the_original_error_comes_up_when_it_never_lets_go(tmp_path, world):
    block, waits = world
    files = LocalProjectFiles(tmp_path)
    files.write_bytes_atomic("a.json", b"old", "t")
    block(99)
    with pytest.raises(PermissionError) as e:
        files.write_bytes_atomic("a.json", b"new", "t")
    assert e.value.winerror == 5 and 1.0 < sum(waits) <= 2.0
    assert [p.name for p in tmp_path.iterdir()] == ["a.json"] and files.read_bytes("a.json") == b"old"


def test_a_real_permission_error_is_not_repeated(tmp_path, world):
    """winerror가 없는 운영체제(리눅스)의 권한 오류는 기다린다고 풀리지 않는다."""
    block, waits = world
    block(1, None)
    with pytest.raises(PermissionError):
        LocalProjectFiles(tmp_path).write_bytes_atomic("a.json", b"new", "t")
    assert waits == []
