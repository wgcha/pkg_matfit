"""1. 환경 > 솔버 실행 프로필: 목록·등록 대화상자(명령 자동 생성)·콤보 반영·삭제/초기화."""
from __future__ import annotations

import json

from ap_pkg_matfit.ui.pages.solver_profiles import build_command, split_command


def _env(make_window):
    win = make_window()
    env = win.pages["env"]
    env.sub_tabs.setCurrentIndex(env.solver_tab_index)
    return win, env, env.solver_profiles


def _row(panel, pid: str) -> list[str]:
    r = panel.ids().index(pid)
    return [panel.table.item(r, c).text() for c in range(panel.table.columnCount())]


def test_build_command_rules():
    assert build_command(r"D:\dyna\run mpp.bat", "mpp") == ["cmd", "/c", r"D:\dyna\run mpp.bat", "i={input}"]
    assert build_command(r"C:\LS DYNA\smp.exe", "smp") == [r"C:\LS DYNA\smp.exe", "i={input}", "ncpu={ncpu}",
                                                           "memory={memory}"]
    assert build_command(r"C:\x\mpp.exe", "mpp", r"C:\mpi\mpiexec.exe") == [
        r"C:\mpi\mpiexec.exe", "-localonly", "-np", "{ncpu}", r"C:\x\mpp.exe", "i={input}", "memory={memory}"]
    assert build_command("", "smp") == []
    assert split_command(build_command(r"C:\x\mpp.exe", "mpp", r"C:\mpi\mpiexec.exe")) == (r"C:\x\mpp.exe",
                                                                                          r"C:\mpi\mpiexec.exe")


def test_list_shows_builtin_profiles(make_window):
    _, env, panel = _env(make_window)
    assert panel.ids()[:4] == ["local_dyna", "local_dyna_gpu", "local_dyna_mpp", "mock_test"]
    assert _row(panel, "local_dyna")[1:4] == ["SMP", "기본값", "미설정"]
    mpp = _row(panel, "local_dyna_mpp")
    assert mpp[1:4] == ["MPP", "기본값", "명령 설정됨"] and "run_lsdyna_mpp.bat" in mpp[4]   # 저장소 기본 배치
    assert _row(panel, "mock_test")[1] == "시험용 가상 솔버"
    assert [env.profile_combo.itemText(i) for i in range(env.profile_combo.count())][:3] == panel.ids()[:3]
    assert "machine_profile.json" in panel.location_label.text()


def test_dialog_generates_commands(make_window, tmp_path):
    _, _, panel = _env(make_window)
    dlg = panel.open_dialog()
    bat = tmp_path / "run lsdyna.bat"
    dlg.mode_combo.setCurrentIndex(dlg.mode_combo.findData("mpp"))
    dlg.solver_edit.setText(str(bat))
    assert dlg.command() == ["cmd", "/c", str(bat), "i={input}"]
    assert "AP_PKG_MATFIT_NCPU" in dlg.hint_label.text() and not dlg.mpiexec_edit.isEnabled()
    assert dlg.command_edit.toPlainText().splitlines() == dlg.command() and dlg.command_edit.isReadOnly()
    dlg.solver_edit.setText(r"C:\LSDYNA\mpp.exe")
    assert dlg.mpiexec_edit.isEnabled()
    dlg.mpiexec_edit.setText(r"C:\MPI\mpiexec.exe")
    assert dlg.command()[:4] == [r"C:\MPI\mpiexec.exe", "-localonly", "-np", "{ncpu}"]
    dlg.mode_combo.setCurrentIndex(dlg.mode_combo.findData("smp"))
    assert dlg.command() == [r"C:\LSDYNA\mpp.exe", "i={input}", "ncpu={ncpu}", "memory={memory}"]
    dlg.manual_check.setChecked(True)                    # 고급: 직접 편집
    dlg.command_edit.setPlainText("C:/a b/x.exe\ni={input}\n\n")
    assert dlg.command() == ["C:/a b/x.exe", "i={input}"]
    dlg.reject()


def test_register_edit_delete_and_use(make_window, tmp_path):
    win, env, panel = _env(make_window)
    bat = tmp_path / "run_lsdyna_mpp.bat"
    bat.write_bytes(b"@echo off\r\n")
    dlg = panel.open_dialog()
    dlg.id_edit.setText("dyna_r16_mpp")
    dlg.mode_combo.setCurrentIndex(dlg.mode_combo.findData("mpp"))
    dlg.solver_edit.setText(str(bat))
    dlg.ncpu_spin.setValue(16)
    assert dlg.save(), dlg.error_label.text()
    panel.refresh(select="dyna_r16_mpp")
    panel.changed.emit()
    assert _row(panel, "dyna_r16_mpp")[1:4] == ["MPP", "등록", "명령 설정됨"]
    assert "dyna_r16_mpp" in [env.profile_combo.itemText(i) for i in range(env.profile_combo.count())]
    p = env._app.profile_catalog.execution("dyna_r16_mpp")  # noqa: SLF001 - 시험에서 저장 결과 확인
    assert p.solver_command == ("cmd", "/c", str(bat), "i={input}") and p.ncpu == 16 and p.solver_ref == "lsdyna@1"
    data = json.loads(open(env._app.profile_catalog.machine_profile_location(), encoding="utf-8").read())  # noqa: SLF001
    assert data["execution"]["dyna_r16_mpp"]["solver_mode"] == "mpp"

    # 없는 exe: 한 번 경고, 두 번째 저장은 허용
    dlg = panel.open_dialog()
    dlg.id_edit.setText("dyna_smp_8c")
    dlg.solver_edit.setText(str(tmp_path / "missing" / "ls-dyna_smp.exe"))
    assert not dlg.save() and "파일이 없습니다" in dlg.error_label.text()
    assert dlg.save()
    panel.refresh()
    assert _row(panel, "dyna_smp_8c")[3] == "파일 없음"

    # 수정: 기존 값이 채워진다
    panel.select("dyna_r16_mpp")
    dlg = panel.open_dialog(panel.current())
    assert dlg.id_edit.isReadOnly() and dlg.solver_edit.text() == str(bat) and dlg.ncpu_spin.value() == 16
    dlg.ncpu_spin.setValue(8)
    assert dlg.save()
    assert env._app.profile_catalog.execution("dyna_r16_mpp").ncpu == 8  # noqa: SLF001

    # 이 프로필 사용 → 콤보·프로젝트 탭
    panel.select("dyna_r16_mpp")
    panel.use_btn.click()
    assert env.profile_id() == "dyna_r16_mpp" and env.sub_tabs.currentIndex() == 0

    # 삭제(등록한 것) / 내장은 초기화만
    panel.confirm = lambda _q: True
    panel.select("dyna_smp_8c")
    assert panel.delete_btn.text() == "삭제" and panel.delete_selected()
    assert "dyna_smp_8c" not in panel.ids()
    assert "dyna_smp_8c" not in [env.profile_combo.itemText(i) for i in range(env.profile_combo.count())]
    panel.select("local_dyna")
    assert panel.delete_btn.text() == "초기화" and not panel.delete_btn.isEnabled()
    assert win.pages["env"] is env


def test_gpu_profile_dialog_register_and_edit(make_window, tmp_path):
    """GPU Dyna: 명령 자동 생성, ncpu·메모리·mpiexec 숨김, 장치·정밀도·LS-DYNA 검증 프로필 저장·되살리기."""
    _, _, panel = _env(make_window)
    bat = tmp_path / "gpu_dyna.bat"
    bat.write_bytes(b"@echo off\r\n")
    assert build_command(str(bat), "gpu") == ["cmd", "/c", str(bat), "{input}", "--out", "{out}"]
    dlg = panel.open_dialog()
    dlg.show()
    dlg.id_edit.setText("my_gpu")
    dlg.mode_combo.setCurrentIndex(dlg.mode_combo.findData("gpu"))
    dlg.solver_edit.setText(str(bat))
    assert dlg.command() == ["cmd", "/c", str(bat), "{input}", "--out", "{out}"]
    assert not dlg.ncpu_spin.isVisible() and not dlg.memory_edit.isVisible() and not dlg.mpiexec_edit.isVisible()
    assert dlg.device_edit.isVisible() and dlg.verify_combo.isVisible()
    assert "GPU Dyna" in dlg.hint_label.text()
    choices = [dlg.verify_combo.itemText(i) for i in range(dlg.verify_combo.count())]
    assert "local_dyna_mpp" in choices and "local_dyna_gpu" not in choices and "mock_test" not in choices
    dlg.device_edit.setText("cuda:1")
    dlg.precision_combo.setCurrentIndex(dlg.precision_combo.findData("fp64"))
    dlg.verify_combo.setCurrentText("local_dyna_mpp")
    assert dlg.save(), dlg.error_label.text()
    panel.refresh(select="my_gpu")
    assert _row(panel, "my_gpu")[1] == "GPU"
    entry = panel._catalog.machine_execution_entry("my_gpu")
    assert entry["gpu_device"] == "cuda:1" and entry["gpu_precision"] == "fp64"
    assert entry["verify_profile"] == "local_dyna_mpp" and entry["solver_mode"] == "gpu"
    assert entry.get("license_patterns") == []                 # 내장 GPU 값 복사(라이선스 판별 없음)
    edit = panel.open_dialog(panel.current())
    assert edit.mode() == "gpu" and edit.device_edit.text() == "cuda:1"
    assert edit.precision_combo.currentData() == "fp64" and edit.verify_combo.currentText() == "local_dyna_mpp"
    assert not edit.manual_check.isChecked()
    edit.reject()


def test_remote_hpc_profile_dialog(make_window, monkeypatch):
    """원격 HPC 게이트웨이(단계 21): 주소·앱·토큰만 받고 명령 칸은 숨긴다. 토큰은 머신 프로필이 아닌 사용자 토큰 파일에."""
    from ap_pkg_matfit.infrastructure.execution import remote_gateway as rg
    monkeypatch.delenv(rg.TOKEN_ENV, raising=False)
    win, env, panel = _env(make_window)
    assert _row(panel, "remote_hpc")[1:4] == ["원격 HPC", "기본값", "주소·토큰 미설정"]
    dlg = panel.open_dialog()
    dlg.id_edit.setText("hpc_alpha")
    dlg.where_combo.setCurrentIndex(dlg.where_combo.findData("remote_gateway"))
    assert dlg.ncpu_spin.value() == 128 and dlg.memory_edit.text() == "2000m"
    assert dlg.url_edit.isVisibleTo(dlg) and not dlg.solver_edit.isVisibleTo(dlg)
    assert not dlg.command_edit.isVisibleTo(dlg) and not dlg.mode_combo.isVisibleTo(dlg)
    assert "업로드 허가" in dlg.hint_label.text()
    dlg.url_edit.setText("http://hpc.example/gw")
    dlg.token_edit.setText("pat-ui")
    assert not dlg.save() and "https://" in dlg.error_label.text()
    dlg.url_edit.setText("https://hpc.example/gw")
    dlg.token_edit.setText("")
    assert not dlg.save() and "개인 토큰" in dlg.error_label.text()
    # 연결 시험: 카탈로그 check_gateway를 부른다(여기서는 가짜)
    seen = []
    dlg._on_check = lambda url, app, tok, pid: seen.append((url, app, tok, pid)) or "연결됨: 시험"  # noqa: SLF001
    dlg.token_edit.setText("pat-ui")
    assert dlg.check_connection() and "연결됨" in dlg.test_label.text()
    assert seen == [("https://hpc.example/gw", "lsdyna", "pat-ui", "hpc_alpha")]
    dlg.jobs_spin.setValue(3)
    assert dlg.save(), dlg.error_label.text()
    panel.refresh(select="hpc_alpha")
    assert _row(panel, "hpc_alpha")[1:4] == ["원격 HPC", "등록", "연결 설정됨"]
    cat = env._app.profile_catalog  # noqa: SLF001
    p = cat.execution("hpc_alpha")
    assert (p.executor, p.gateway_url, p.max_parallel_jobs, p.ncpu) == ("remote_gateway", "https://hpc.example/gw", 3, 128)
    assert "pat-ui" not in open(cat.machine_profile_location(), encoding="utf-8").read()
    assert rg.read_token("hpc_alpha") == "pat-ui"

    # 수정: 토큰은 '저장됨'으로 두고 비워도 저장된다
    panel.select("hpc_alpha")
    dlg = panel.open_dialog(panel.current())
    assert dlg.remote() and dlg.url_edit.text() == "https://hpc.example/gw" and "저장됨" in dlg.token_edit.placeholderText()
    dlg.jobs_spin.setValue(5)
    assert dlg.save(), dlg.error_label.text()
    assert cat.execution("hpc_alpha").max_parallel_jobs == 5 and rg.read_token("hpc_alpha") == "pat-ui"
