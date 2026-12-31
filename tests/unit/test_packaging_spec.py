"""패키징 정적 검사: PyInstaller·InnoSetup이 없어도 spec·iss·진입 스크립트의 형태를 확인한다."""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "packaging"
ONEFILE = PKG / "matfit_onefile.spec"
ONEDIR = PKG / "matfit_onedir.spec"
ISS = PKG / "matfit.iss"
ENTRY = PKG / "entry.py"


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def test_files_exist_and_specs_parse():
    for p in (ONEFILE, ONEDIR, ISS, ENTRY):
        assert p.is_file(), p
    for p in (ONEFILE, ONEDIR, ENTRY):
        ast.parse(_text(p))


def test_onefile_spec():
    t = _text(ONEFILE)
    assert "COLLECT" not in t
    assert re.search(r"EXE\(\s*pyz,\s*a\.scripts,\s*a\.binaries,\s*a\.datas", t)
    assert "console=True" in t and "AP_PKG_MatFit" in t
    assert "resources" in t and "ap_pkg_matfit/resources" in t
    assert "PySide6.QtSvg" in t and "matplotlib.backends.backend_qtagg" in t
    assert "entry.py" in t


def test_onedir_spec():
    t = _text(ONEDIR)
    assert "COLLECT(" in t and "exclude_binaries=True" in t and "entry.py" in t and "resources" in t
    assert 'name="matfit"' in t          # dist\\matfit\\ (InnoSetup 입력)
    assert 'build_exe("AP_PKG_MatFit", False' in t and 'build_exe("matfit", True' in t   # 창 전용 GUI + 콘솔 CLI·worker
    from ap_pkg_matfit.infrastructure.execution import frozen_app as F

    assert (Path(F.GUI_EXE).stem, Path(F.CLI_EXE).stem) == ("AP_PKG_MatFit", "matfit")


def test_spec_paths_resolve():
    assert (ROOT / "src" / "ap_pkg_matfit" / "resources" / "schemas").is_dir()
    assert (ROOT / "src" / "ap_pkg_matfit" / "resources" / "profiles").is_dir()
    for spec in (ONEFILE, ONEDIR):
        assert 'ROOT / "packaging" / "entry.py"' in _text(spec)


def test_inno_script():
    t = _text(ISS)
    for section in ("[Setup]", "[Files]", "[Icons]"):
        assert section in t
    assert r"dist\matfit" in t and "{autopf}" in t
    assert "uninsneveruninstall" in t
    version = re.search(r'__version__\s*=\s*"([^"]+)"', _text(ROOT / "src" / "ap_pkg_matfit" / "__init__.py")).group(1)
    assert f'#define MyAppVersion "{version}"' in t or f'MyAppVersion "{version}"' in t
    assert f"## {version}에서 바뀐 점" in _text(ROOT / "packaging" / "release_notes.md")   # Release 안내문도 이 버전 것으로


def test_inno_script_keeps_user_files_and_refuses_while_running():
    """계약 deploy-installer: 이름이 앱 코드와 같고, 고친 배치는 조건부로만 덮어쓰고, 계산 중인 worker를 끊지 않는다."""
    from ap_pkg_matfit.infrastructure.execution import frozen_app as F

    raw = ISS.read_bytes()
    t = raw.decode("utf-8-sig")
    assert raw.startswith(b"\xef\xbb\xbf")                # InnoSetup이 한글을 UTF-8로 읽게
    assert f"MutexPrefix = '{F.MUTEX_PREFIX}'" in t
    assert f"StopFile = '{{localappdata}}\\ap_pkg_matfit\\{F.STOP_FILE}'" in t
    for kind in ("gui", "mcp", "cli", "worker"):
        assert f"Running('{kind}')" in t
    assert "CloseApplications=no" in t and "PrivilegesRequired=lowest" in t
    assert "PrivilegesRequiredOverridesAllowed" not in t   # 설치 폴더에 .gemini·dyna 수정본을 써야 한다
    (bat,) = [ln for ln in t.splitlines() if ln.startswith("Source:") and "run_lsdyna_mpp.bat" in ln
              and "DestName" not in ln]
    assert "Check: BatchNotEdited" in bat and "uninsneveruninstall" in bat
    code = [ln for ln in t.splitlines() if not ln.lstrip().startswith(";")]
    assert "[UninstallDelete]" not in code and not any("userappdata" in ln for ln in code)
    for bat_name in ("connect_gemini.bat", "disconnect_gemini.bat"):
        assert f'Source: "..\\{bat_name}"; DestDir: "{{app}}"' in t


def test_entry_branches_on_args(monkeypatch):
    sys.path.insert(0, str(PKG))
    try:
        import importlib

        entry = importlib.import_module("entry")
        calls = []
        import ap_pkg_matfit.cli as cli

        monkeypatch.setattr(cli, "main", lambda argv: calls.append(("cli", list(argv))) or 7)
        assert entry.main(["run", "status", "R"]) == 7 and calls == [("cli", ["run", "status", "R"])]
        src = _text(ENTRY)
        assert "if not args" in src and "ui.__main__" in src
    finally:
        sys.path.remove(str(PKG))
        sys.modules.pop("entry", None)


def test_entry_is_importable_without_side_effects():
    out = subprocess.run([sys.executable, "-c", f"import runpy; runpy.run_path(r'{ENTRY}', run_name='x')"],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr


def test_frozen_worker_command_is_accepted_by_entry_cli(monkeypatch, tmp_path):
    """패키징 exe에서 launcher가 띄우는 `<exe> worker --project P --generation N`을 entry→cli가 그대로 해석한다."""
    from ap_pkg_matfit.cli import build_parser
    from ap_pkg_matfit.infrastructure.execution.local_worker import worker_command

    from ap_pkg_matfit.infrastructure.execution import frozen_app as F

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / F.GUI_EXE))
    cmd = worker_command(str(tmp_path), 3, "mock_test", 0.5, 10.0)
    assert cmd[:2] == [sys.executable, "worker"]             # 단일 exe: 옆에 콘솔 exe가 없으면 자기 자신
    (tmp_path / F.CLI_EXE).write_bytes(b"")
    cmd = worker_command(str(tmp_path), 3, "mock_test", 0.5, 10.0)
    assert cmd[:2] == [str(tmp_path / F.CLI_EXE), "worker"]  # 설치본: 창 전용 GUI가 콘솔 exe로 worker를 띄운다
    args = build_parser().parse_args(cmd[1:])
    assert args.generation == 3 and args.project == str(tmp_path) and args.max_idle == 10.0
    assert "if not args" in _text(ENTRY)                     # 인자가 있으면 GUI가 아닌 CLI로 간다


def test_spec_datas_cover_schemas_and_profiles():
    res = ROOT / "src" / "ap_pkg_matfit" / "resources"
    assert any((res / "schemas").glob("*.json")) and any((res / "profiles").rglob("*.json"))
    for spec in (ONEFILE, ONEDIR):
        t = _text(spec)
        assert '(str(SRC / "ap_pkg_matfit" / "resources"), "ap_pkg_matfit/resources")' in t
        assert "datas=datas" in t


def test_knowledge_catalog_resources_packaged():
    """단계 22 K1: 기본 카탈로그(resources/knowledge/*.yaml)가 패키지 데이터·PyInstaller datas에 들어간다."""
    res = ROOT / "src" / "ap_pkg_matfit" / "resources" / "knowledge"
    assert (res / "catalog.yaml").is_file() and (res / "sources.yaml").is_file()
    assert 'ap_pkg_matfit = ["resources/**/*"]' in _text(ROOT / "pyproject.toml")
    for spec in (ONEFILE, ONEDIR):
        assert '(str(SRC / "ap_pkg_matfit" / "resources"), "ap_pkg_matfit/resources")' in _text(spec)


def test_release_is_published_only_from_main_after_every_installer_test():
    """계약 deploy-installer §4: 공개는 main push에서만, 두 설치 시험이 모두 통과한 뒤에만. 쓰기 권한도 그 작업에만."""
    import yaml

    wf = yaml.safe_load(_text(ROOT / ".github" / "workflows" / "windows-installer.yml"))
    jobs = wf["jobs"]
    writers = [name for name, job in jobs.items() if "gh release create" in str(job) or "write" in str(job.get("permissions", ""))]
    assert writers == ["publish"] and wf["permissions"] == {"contents": "read"}
    publish = jobs["publish"]
    assert set(publish["needs"]) == {"plan", "installer", "upgrade-from-previous"}
    for cond in ("github.event_name == 'push'", "github.ref == 'refs/heads/main'", "needs.plan.outputs.unreleased == 'true'"):
        assert cond in publish["if"]
    assert "||" not in publish["if"] and "always()" not in publish["if"]
    assert wf[True]["push"] == {"branches": ["main"]}      # YAML 1.1은 on을 참으로 읽는다
