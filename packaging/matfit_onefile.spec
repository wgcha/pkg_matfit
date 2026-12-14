# -*- mode: python ; coding: utf-8 -*-
# 개발·검증용 단일 exe(AP_PKG_MatFit.exe). 빌드: pyinstaller packaging\matfit_onefile.spec
# 인자 없이 실행하면 GUI, 인자가 있으면 CLI(worker 포함). 콘솔 출력이 필요해 console=True.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"

datas = [(str(SRC / "ap_pkg_matfit" / "resources"), "ap_pkg_matfit/resources")]   # schemas, profiles
datas += collect_data_files("jsonschema_specifications")                            # 메타 스키마

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=["PySide6.QtSvg", "matplotlib.backends.backend_qtagg"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AP_PKG_MatFit",
    icon=str(SRC / "ap_pkg_matfit" / "resources" / "icons" / "matfit.ico"),
    debug=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=True,
)
