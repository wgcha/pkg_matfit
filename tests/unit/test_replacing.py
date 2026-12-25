"""파일 바꾸기·읽기의 다시 해 보기(Windows에서 다른 프로그램이 잠깐 잡고 있는 파일)."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.bootstrap import _default_profile
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files import replacing
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.version_guard import PROJECT_STAMP, ProjectVersionGuard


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
    files = LocalProjectFiles(tmp_path)
    block(2, winerror)
    files.write_bytes_atomic("a.json", b"new", "t")
    assert files.read_bytes("a.json") == b"new" and waits == [0.1, 0.2]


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


# ---------------------------------------------------------------- 읽기: 다른 프로세스가 바꾸는 순간

@pytest.fixture
def reading(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    """Windows인 척한다. `left`의 `denied`번은 읽기가 거절되고(`open()`의 오류라 winerror가 없다), `gone`번은 있는 파일도
    없다고 나온다. 기다린 시간은 `waits`에 쌓인다."""
    real_open, real_is_file, left, waits = Path.open, Path.is_file, {"denied": 0, "gone": 0}, []

    def take(key):  # noqa: ANN001, ANN202
        left[key] -= 1
        return left[key] >= 0

    def open_(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if take("denied"):
            raise PermissionError(13, "Permission denied", str(self))
        return real_open(self, *a, **k)
    (tmp_path / "project.json").write_text('{"schema_version": 2, "default_profile": "p1", "future": 1}', encoding="utf-8")
    monkeypatch.setattr(Path, "open", open_)
    monkeypatch.setattr(Path, "is_file", lambda self: not take("gone") and real_is_file(self))
    monkeypatch.setattr(replacing.time, "sleep", waits.append)
    monkeypatch.setattr(replacing, "_IS_WINDOWS", True)
    return LocalProjectFiles(tmp_path), left, waits


def test_a_file_being_replaced_is_read_a_moment_later(reading):
    files, left, waits = reading
    left["denied"] = 2
    assert files.read_json("project.json")["default_profile"] == "p1" and waits == [0.1, 0.2]


def test_the_original_read_error_comes_up_within_a_second(reading):
    files, left, waits = reading
    left["denied"] = 99
    with pytest.raises(PermissionError) as e:
        files.read_bytes("project.json")
    assert e.value.errno == 13 and 0.5 < sum(waits) <= 1.0


def test_a_read_permission_error_elsewhere_is_not_repeated(reading, monkeypatch):
    files, left, waits = reading
    monkeypatch.setattr(replacing, "_IS_WINDOWS", False)
    left["denied"] = 1
    with pytest.raises(PermissionError):
        files.read_bytes("project.json")
    assert waits == []


def test_a_file_that_looks_gone_for_a_moment_is_found_without_waiting(reading):
    files, left, waits = reading
    left["gone"] = 1
    assert files.exists("project.json")
    left["gone"] = 1
    assert files.read_bytes("project.json")
    with pytest.raises(MatfitError) as e:
        files.read_bytes("none.json")
    assert e.value.code == ErrorCode.NOT_FOUND and not files.exists("none.json") and waits == []


def test_opening_a_project_does_not_miss_a_file_being_replaced(reading):
    """읽지 못하면 말없이 기본값을 쓰던 곳: 더 새 버전이 저장한 프로젝트 확인, 프로젝트의 기본 실행 프로필."""
    files, left, _waits = reading
    files.write_bytes_atomic(PROJECT_STAMP, b'{"newest": "2999.1.1"}', "t")
    left["denied"] = 1
    assert ProjectVersionGuard(files.root).newer_project().lost == ("future",)
    left["denied"] = 1
    assert _default_profile(files.root, SimpleNamespace(execution=lambda pid: pid), None) == "p1"
