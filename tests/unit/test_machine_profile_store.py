"""머신 프로필 기본 위치·환경 변수 우선, 실행 프로필 등록·수정·삭제(ExecutionProfileStore), 기본 MPP 배치."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ap_pkg_matfit.application.ports import command_target
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files import profiles as pr
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog

REPO = Path(__file__).resolve().parents[2]


def _catalog(tmp_path, machine: Path | None = None, optional: bool = True, **kw) -> FileProfileCatalog:
    return FileProfileCatalog(tmp_path / "proj", machine_file=machine or tmp_path / "m" / "machine_profile.json",
                              machine_optional=optional, **kw)


def test_default_location_and_env_priority(tmp_path, monkeypatch):
    # conftest가 APPDATA를 시험 임시 폴더로 바꿔 둔다(실제 사용자 파일을 읽지 않음)
    assert pr.default_machine_profile_path() == tmp_path / "_appdata" / "ap_pkg_matfit" / "machine_profile.json"
    assert pr.machine_profile_path() == pr.default_machine_profile_path() and not pr.machine_profile_explicit()
    monkeypatch.delenv("APPDATA")
    assert pr.default_machine_profile_path() == Path.home() / ".ap_pkg_matfit" / "machine_profile.json"
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(tmp_path / "x.json"))
    assert pr.machine_profile_path() == tmp_path / "x.json" and pr.machine_profile_explicit()


def test_missing_default_file_is_no_machine_profile_but_missing_env_file_is_error(tmp_path, monkeypatch):
    from tests.fixtures.make_project import make_project

    fx = make_project(tmp_path / "p", budgets=(2, 2))
    app = fx.app()                                   # 기본 파일 없음 → 머신 프로필 없음(오류 아님)
    assert app.profile_catalog.execution("local_dyna").solver_command == ()
    assert app.profile_catalog.machine_profile_location() == str(pr.default_machine_profile_path())
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(tmp_path / "nope.json"))
    with pytest.raises(MatfitError) as e:
        fx.app().profile_catalog.execution("local_dyna")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_build_app_reads_default_file(tmp_path):
    from tests.fixtures.make_project import make_project

    path = pr.default_machine_profile_path()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"execution": {"local_dyna": {"solver_command": ["x.exe", "i={input}"]}}}),
                    encoding="utf-8")
    app = make_project(tmp_path / "p", budgets=(2, 2)).app()
    assert app.profile_catalog.execution("local_dyna").solver_command == ("x.exe", "i={input}")


def test_register_new_id_preserves_other_keys_and_works_without_builtin(tmp_path):
    m = tmp_path / "m" / "machine_profile.json"
    m.parent.mkdir()
    m.write_text(json.dumps({"defaults": {"poll_interval_s": 2.0}, "limits": {"ncpu": 8},
                             "execution": {"local_dyna": {"memory": "300m"}}}), encoding="utf-8")
    cat = _catalog(tmp_path, m)
    cmd = ["cmd", "/c", r"D:\dyna\run_lsdyna_mpp.bat", "i={input}"]
    cat.save_machine_execution("dyna_r16_mpp", {"solver_mode": "mpp", "solver_command": cmd, "ncpu": 16,
                                                "memory": "", "max_parallel_jobs": 2})
    data = json.loads(m.read_text(encoding="utf-8"))
    assert data["defaults"] == {"poll_interval_s": 2.0} and data["limits"] == {"ncpu": 8}
    assert data["execution"]["local_dyna"] == {"memory": "300m"}
    entry = data["execution"]["dyna_r16_mpp"]
    assert entry["solver_ref"] == "lsdyna@1" and entry["executor"] == "local_process"   # 내장 local_dyna_mpp 값 복사
    p = cat.execution("dyna_r16_mpp")
    assert p.solver_mode == "mpp" and p.solver_command == tuple(cmd) and p.ncpu == 8      # 머신 한도 적용
    assert p.poll_interval_s == 5.0 and p.license_patterns                             # 내장 템플릿 값
    assert not list(m.parent.glob("*.tmp"))
    # 수정: 병합 저장
    cat.save_machine_execution("dyna_r16_mpp", {"ncpu": 4})
    assert cat.execution("dyna_r16_mpp").ncpu == 4 and cat.execution("dyna_r16_mpp").solver_command == tuple(cmd)
    # SMP 새 id는 local_dyna 값
    cat.save_machine_execution("dyna_smp_8c", {"solver_mode": "smp", "solver_command": ["C:/d/x.exe", "i={input}"]})
    assert cat.execution("dyna_smp_8c").solver_mode == "smp"
    infos = {i.profile_id: i for i in cat.list_execution_profiles()}
    assert [i.profile_id for i in cat.list_execution_profiles()][:4] == ["local_dyna", "local_dyna_gpu", "local_dyna_mpp", "mock_test"]
    assert infos["dyna_r16_mpp"].source == "machine" and infos["dyna_r16_mpp"].command_status == "missing"
    assert infos["local_dyna"].source == "builtin" and infos["local_dyna"].machine_override
    assert infos["local_dyna"].command_status == "unset" and infos["mock_test"].command_status == "none"
    # 삭제: 등록한 것만, 내장은 초기화(덮어쓰기 제거)만
    cat.delete_machine_execution("dyna_smp_8c")
    with pytest.raises(MatfitError) as e:
        cat.execution("dyna_smp_8c")
    assert e.value.code == ErrorCode.NOT_FOUND
    cat.delete_machine_execution("local_dyna")
    assert cat.execution("local_dyna").memory == "200m"
    with pytest.raises(MatfitError) as e:
        cat.delete_machine_execution("local_dyna")
    assert e.value.code == ErrorCode.INVALID_STATE
    with pytest.raises(MatfitError) as e:
        cat.delete_machine_execution("nothing_here")
    assert e.value.code == ErrorCode.NOT_FOUND
    assert json.loads(m.read_text(encoding="utf-8"))["limits"] == {"ncpu": 8}


def test_register_creates_default_file_and_validates(tmp_path):
    cat = _catalog(tmp_path)
    assert cat.list_execution_profiles()                     # 파일 없음 → 내장만
    with pytest.raises(MatfitError):
        cat.save_machine_execution("Bad Id", {"solver_mode": "smp"})
    with pytest.raises(MatfitError):
        cat.save_machine_execution("ok_id", {"solver_mode": "cuda"})
    with pytest.raises(MatfitError):
        cat.save_machine_execution("ok_id", {"no_such_field": 1})
    with pytest.raises(MatfitError):
        cat.save_machine_execution("ok_id", {"license_wait_s": 1.0})
    assert not (tmp_path / "m" / "machine_profile.json").exists()
    exe = tmp_path / "solver.exe"
    exe.write_bytes(b"")
    cat.save_machine_execution("ok_id", {"solver_command": [str(exe), "i={input}"]})
    assert (tmp_path / "m" / "machine_profile.json").is_file()
    assert {i.profile_id: i for i in cat.list_execution_profiles()}["ok_id"].command_status == "set"


def test_save_without_machine_path_is_invalid_state(tmp_path):
    cat = FileProfileCatalog(tmp_path)
    with pytest.raises(MatfitError) as e:
        cat.save_machine_execution("x1", {"solver_mode": "smp"})
    assert e.value.code == ErrorCode.INVALID_STATE


def test_default_mpp_batch_connects_local_dyna_mpp(tmp_path):
    bat = pr.default_mpp_batch()
    assert bat == REPO / "dyna" / "run_lsdyna_mpp.bat"       # 저장소(editable) 형태에서는 찾는다
    cmd = pr.batch_command(bat)
    assert cmd == ("cmd", "/c", str(bat), "i={input}") and command_target(cmd) == str(bat)
    cat = _catalog(tmp_path, default_mpp_command=cmd)
    assert cat.execution("local_dyna_mpp").solver_command == cmd
    assert cat.execution("local_dyna").solver_command == ()            # SMP에는 적용하지 않음
    info = {i.profile_id: i for i in cat.list_execution_profiles()}["local_dyna_mpp"]
    assert info.command_status == "set" and not info.machine_override
    cat.save_machine_execution("local_dyna_mpp", {"solver_command": ["C:/other.exe", "i={input}"]})
    assert cat.execution("local_dyna_mpp").solver_command == ("C:/other.exe", "i={input}")   # 머신 등록 우선
    assert FileProfileCatalog(Path(".")).execution("local_dyna_mpp").solver_command == ()     # 기본 명령 없이


def test_batch_file_has_crlf_ascii_and_ncpu_env():
    raw = (REPO / "dyna" / "run_lsdyna_mpp.bat").read_bytes()
    raw.decode("ascii")
    assert b"\r\n" in raw and raw.count(b"\n") == raw.count(b"\r\n")
    assert b"AP_PKG_MATFIT_NCPU" in raw and b"%* memory=230m" in raw


def test_command_target():
    assert command_target(()) == ""
    assert command_target(["C:/a b/x.exe", "i={input}"]) == "C:/a b/x.exe"
    assert command_target(["cmd", "/c", "D:/r.bat", "i={input}"]) == "D:/r.bat"
    assert command_target(["C:/Windows/System32/cmd.exe", "/C", "D:/r.bat"]) == "D:/r.bat"


def test_check_environment_reports_missing_batch(tmp_path):
    from tests.fixtures.make_project import make_project

    fx = make_project(tmp_path / "p", budgets=(2, 2))
    path = pr.default_machine_profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)   # 시험기 라이브러리가 같은 폴더를 먼저 만든다
    path.write_text(json.dumps({"execution": {"dyna_bat": {
        "solver_ref": "lsdyna@1", "solver_command": ["cmd", "/c", str(tmp_path / "missing.bat"), "i={input}"]}}}),
        encoding="utf-8")
    issues = list(fx.app().project_service.check_environment("dyna_bat"))
    assert [i.path for i in issues] == ["solver_command"] and "배치 파일 없음" in issues[0].message
    bat = tmp_path / "missing.bat"
    bat.write_bytes(b"@echo off\r\n")
    assert list(fx.app().project_service.check_environment("dyna_bat")) == []
