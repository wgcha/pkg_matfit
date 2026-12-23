from __future__ import annotations

import os

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles


def test_write_and_read_roundtrip(tmp_path):
    f = LocalProjectFiles(tmp_path)
    ref = f.write_bytes_atomic("a/b/c.txt", b"hello", kind="t")
    assert ref.path == "a/b/c.txt" and ref.sha256 == sha256_bytes(b"hello")
    assert f.read_bytes("a/b/c.txt", ref.sha256) == b"hello"
    jref = f.write_json_atomic("x.json", {"b": 1, "a": [1.5]}, kind="j")
    assert (tmp_path / "x.json").read_bytes() == b'{"a":[1.5],"b":1}\n'
    assert f.read_json("x.json") == {"a": [1.5], "b": 1}
    assert jref.sha256 == sha256_bytes(b'{"a":[1.5],"b":1}\n')
    assert f.exists("x.json") and not f.exists("y.json")


def test_failure_mid_write_keeps_original(tmp_path, monkeypatch):
    f = LocalProjectFiles(tmp_path)
    f.write_bytes_atomic("d/file.bin", b"original", kind="t")

    def boom(src, dst):
        raise OSError("disk failure")
    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        f.write_bytes_atomic("d/file.bin", b"new content", kind="t")
    assert (tmp_path / "d" / "file.bin").read_bytes() == b"original"
    assert [p.name for p in (tmp_path / "d").iterdir()] == ["file.bin"]  # 임시 파일 정리


def test_last_written_tells_own_writes_from_others(tmp_path):
    f = LocalProjectFiles(tmp_path)
    assert f.last_written("m/a/method.json") is None
    f.write_bytes_atomic("m/a/method.json", b"one", kind="t")
    f.write_bytes_atomic("m/a/method.json", b"two", kind="t")
    LocalProjectFiles(tmp_path).write_bytes_atomic("m/a/method.json", b"other window", kind="t")
    assert f.last_written("m/a/method.json") == sha256_bytes(b"two") != sha256_bytes(f.read_bytes("m/a/method.json"))
    assert f.remove_dir("m/a", "m") and f.last_written("m/a/method.json") == ""     # 이 창이 폴더째 지웠다
    f.write_bytes_atomic("m/a/method.json", b"again", kind="t")
    assert f.last_written("m/a/method.json") == sha256_bytes(b"again")
    f.write_bytes_atomic("runs/r1/result.json", b"x", kind="t")
    assert f.last_written("runs/r1/result.json") is None                             # 실행 결과는 적지 않는다


def test_hash_mismatch_and_missing(tmp_path):
    f = LocalProjectFiles(tmp_path)
    f.write_bytes_atomic("f.txt", b"abc", kind="t")
    with pytest.raises(MatfitError) as e:
        f.read_bytes("f.txt", "0" * 64)
    assert e.value.code == ErrorCode.HASH_MISMATCH
    with pytest.raises(MatfitError) as e:
        f.read_bytes("nope.txt")
    assert e.value.code == ErrorCode.NOT_FOUND


@pytest.mark.parametrize("rel", ["../x", "/abs", "a\\b", "C:/x", ""])
def test_rejects_non_relative_paths(tmp_path, rel):
    with pytest.raises(MatfitError) as e:
        LocalProjectFiles(tmp_path).write_bytes_atomic(rel, b"", kind="t")
    assert e.value.code == ErrorCode.INVALID_INPUT
