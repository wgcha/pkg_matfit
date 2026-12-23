"""원격 HPC 게이트웨이(단계 21): 덱 합치기, 토큰 저장, 실행 프로필(내장 remote_hpc·등록·검증)."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.execution import remote_gateway as rg
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles


def _files(tmp_path, tree: dict[str, str]) -> LocalProjectFiles:
    f = LocalProjectFiles(tmp_path)
    for rel, text in tree.items():
        f.write_bytes_atomic(rel, text.encode("utf-8"), kind="t")
    return f


def test_flatten_inlines_nested_includes(tmp_path):
    f = _files(tmp_path, {
        "runs/r/models/m-1/model.k": "*KEYWORD 100m\n*TITLE\nmodel\n*INCLUDE\nparts/pcb.k\n*NODE\n1,0,0,0\n*END\n$ after end\n",
        "runs/r/models/m-1/parts/pcb.k": "*KEYWORD\n*PART\npcb\n*END\n",
        "runs/r/jobs/j/attempt-0001/material.k": "*KEYWORD\r\n*MAT_ELASTIC\r\n1\r\n*END\r\n",
        "runs/r/jobs/j/attempt-0001/main.k": ("*KEYWORD\n*INCLUDE\n$ comment\n../../../models/m-1/model.k\n"
                                              "*include\nmaterial.k\n*END\n"),
    })
    out = rg.flatten_deck(f, "runs/r/jobs/j/attempt-0001/main.k").decode("utf-8")
    lines = [ln.rstrip("\r") for ln in out.splitlines()]
    assert lines[0] == "*KEYWORD" and lines[-1] == "*END"
    assert [ln for ln in lines if ln.startswith("*")] == [
        "*KEYWORD", "*TITLE", "*PART", "*NODE", "*MAT_ELASTIC", "*END"]
    assert "$ after end" not in out and "*KEYWORD 100m" not in out
    assert sum(ln.startswith("$ ---- *INCLUDE") for ln in lines) == 3
    assert "runs/r/models/m-1/parts/pcb.k" in out


def test_flatten_long_name_continuation(tmp_path):
    f = _files(tmp_path, {"a/very/long/dir/model.k": "*KEYWORD\n*NODE\n*END\n",
                          "a/main.k": "*KEYWORD\n*INCLUDE\nvery/long/ +\ndir/model.k\n*END\n"})
    assert b"*NODE" in rg.flatten_deck(f, "a/main.k")


@pytest.mark.parametrize("main, msg", [
    ("*KEYWORD\n*INCLUDE_PATH\nC:/x\n*END\n", "지원하지 않는"),
    ("*KEYWORD\n*INCLUDE\nC:\\models\\m.k\n*END\n", "상대 \\*INCLUDE"),
    ("*KEYWORD\n*INCLUDE\n/abs/m.k\n*END\n", "상대 \\*INCLUDE"),
    ("*KEYWORD\n*INCLUDE\n../../outside.k\n*END\n", "프로젝트 밖"),
    ("*KEYWORD\n*INCLUDE\nmain.k\n*END\n", "순환"),
    ("*KEYWORD\n*INCLUDE\nmissing.k\n*END\n", "파일 없음"),
])
def test_flatten_rejects(tmp_path, main, msg):
    f = _files(tmp_path, {"a/main.k": main})
    with pytest.raises(MatfitError, match=msg):
        rg.flatten_deck(f, "a/main.k")


def test_token_store_roundtrip_and_env_override(tmp_path, monkeypatch):
    monkeypatch.delenv(rg.TOKEN_ENV, raising=False)
    assert rg.read_token("remote_hpc") == "" and not rg.token_saved("remote_hpc")
    rg.save_token("remote_hpc", "  tok-1 ")
    rg.save_token("other", "tok-2")
    assert rg.read_token("remote_hpc") == "tok-1" and rg.read_token("other") == "tok-2"
    assert rg.token_path().parent == tmp_path / "_appdata" / "ap_pkg_matfit"     # 사용자 폴더(conftest APPDATA)
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(tmp_path / "shared" / "machine_profile.json"))
    assert rg.token_path().parent == tmp_path / "_appdata" / "ap_pkg_matfit"     # 공유 머신 프로필 옆에 두지 않음
    rg.save_token("remote_hpc", "")
    assert rg.read_token("remote_hpc") == "" and rg.read_token("other") == "tok-2"
    monkeypatch.setenv(rg.TOKEN_ENV, "env-tok")
    assert rg.read_token("remote_hpc") == "env-tok"


def test_uploaded_bytes_shapes():
    f = rg._uploaded_bytes                                                      # noqa: SLF001
    assert f({"files": [], "bytes": 0}, "main.k") == 0
    assert f({"files": [{"name": "main.k", "size": 12}]}, "main.k") == 12
    assert f({"files": [{"name": "other.k", "size": 3}], "bytes": 3}, "main.k") == 0
    assert f({"files": ["dir/main.k"], "bytes": 7}, "main.k") == 7
    assert f({"bytes": 9}, "main.k") == 9 and f({}, "main.k") is None


def _catalog(tmp_path) -> tuple[FileProfileCatalog, object]:
    machine = tmp_path / "machine_profile.json"
    return FileProfileCatalog(tmp_path / "proj", machine_file=machine, machine_optional=True), machine


def test_builtin_remote_profile_and_registration(tmp_path, monkeypatch):
    monkeypatch.delenv(rg.TOKEN_ENV, raising=False)
    cat, machine = _catalog(tmp_path)
    p = cat.execution("remote_hpc")
    assert (p.executor, p.solver_mode, p.ncpu, p.memory, p.poll_interval_s, p.gateway_app, p.gateway_url) == (
        "remote_gateway", "mpp", 128, "2000m", 20.0, "lsdyna", "")
    info = {i.profile_id: i for i in cat.list_execution_profiles()}["remote_hpc"]
    assert info.command_status == "unset" and not info.token_set and info.gateway_app == "lsdyna"

    cat.save_machine_execution("remote_hpc", {"gateway_url": "https://hpc.example/gw", "max_parallel_jobs": 4})
    assert {i.profile_id: i for i in cat.list_execution_profiles()}["remote_hpc"].command_status == "unset"
    cat.save_gateway_token("remote_hpc", "pat-1")
    info = {i.profile_id: i for i in cat.list_execution_profiles()}["remote_hpc"]
    assert info.command_status == "set" and info.token_set and info.gateway_url == "https://hpc.example/gw"
    assert "pat-1" not in machine.read_text(encoding="utf-8")                   # 토큰은 머신 프로필에 없음

    # 새 id를 원격으로 등록하면 원격 내장 값(폴링 20 s·128코어)을 바탕으로
    cat.save_machine_execution("hpc_b", {"executor": "remote_gateway", "solver_mode": "mpp",
                                         "gateway_url": "https://hpc.example/gw"})
    b = cat.execution("hpc_b")
    assert b.executor == "remote_gateway" and b.poll_interval_s == 20.0 and b.ncpu == 128 and not b.solver_command
    cat.save_gateway_token("hpc_b", "pat-b")
    cat.delete_machine_execution("hpc_b")                                       # 삭제하면 저장 토큰도 지운다
    assert rg.read_token("hpc_b") == "" and rg.read_token("remote_hpc") == "pat-1"


def test_remote_profile_validation(tmp_path):
    cat, _ = _catalog(tmp_path)
    with pytest.raises(MatfitError, match="https://"):
        cat.save_machine_execution("remote_hpc", {"gateway_url": "http://hpc.example/gw"})
    with pytest.raises(MatfitError, match="GPU"):
        cat.save_machine_execution("hpc_gpu", {"executor": "remote_gateway", "solver_mode": "gpu"})
    proj = tmp_path / "proj" / "config" / "profiles" / "execution"
    proj.mkdir(parents=True)
    (proj / "remote_hpc.json").write_text(json.dumps({"gateway_url": "https://x.example"}), encoding="utf-8")
    with pytest.raises(MatfitError) as e:                                       # 주소는 머신 프로필에서만
        cat.execution("remote_hpc")
    assert e.value.code == ErrorCode.INVALID_INPUT and "이 PC 설정" in e.value.message

