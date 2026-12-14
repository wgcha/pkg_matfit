# -*- mode: python ; coding: utf-8 -*-
# InnoSetup 입력용 onedir 빌드: dist\matfit\ 아래에 AP_PKG_MatFit.exe와 의존 파일이 생긴다.
# 빌드: pyinstaller packaging\matfit_onedir.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"

datas = [(str(SRC / "ap_pkg_matfit" / "resources"), "ap_pkg_matfit/resources")]   # schemas, profiles
datas += collect_data_files("jsonschema_specifications")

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
    [],
    exclude_binaries=True,
    name="AP_PKG_MatFit",
    icon=str(SRC / "ap_pkg_matfit" / "resources" / "icons" / "matfit.ico"),
    debug=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="matfit",
)
