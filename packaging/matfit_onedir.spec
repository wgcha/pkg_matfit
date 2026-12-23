# -*- mode: python ; coding: utf-8 -*-
# 설치 파일(InnoSetup) 입력용 onedir 빌드: dist\matfit\ 아래에 exe 둘과 의존 파일이 생긴다.
#   AP_PKG_MatFit.exe  창 전용(콘솔 창 없음)   matfit.exe  콘솔(CLI·worker·MCP 서버)
# 빌드: pyinstaller packaging\matfit_onedir.spec
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"
ICON = str(SRC / "ap_pkg_matfit" / "resources" / "icons" / "matfit.ico")
VERSION = re.search(r'__version__\s*=\s*"([\d.]+)"',
                    (SRC / "ap_pkg_matfit" / "__init__.py").read_text(encoding="utf-8")).group(1)

datas = [(str(SRC / "ap_pkg_matfit" / "resources"), "ap_pkg_matfit/resources")]   # schemas, profiles
datas += collect_data_files("jsonschema_specifications")


def version_info(exe_name, description):
    """탐색기 파일 속성과 Windows 보안 창에 보이는 이름·버전(Windows 빌드만)."""
    import sys

    if sys.platform != "win32":
        return None
    from PyInstaller.utils.win32 import versioninfo as V

    numbers = tuple(([int(x) for x in VERSION.split(".")] + [0] * 4)[:4])
    strings = {"FileDescription": description, "FileVersion": VERSION, "ProductName": "AP PKG MatFit",
               "ProductVersion": VERSION, "OriginalFilename": exe_name}
    return V.VSVersionInfo(
        ffi=V.FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[V.StringFileInfo([V.StringTable("041204B0", [V.StringStruct(k, v) for k, v in strings.items()])]),
              V.VarFileInfo([V.VarStruct("Translation", [0x0412, 1200])])])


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


def build_exe(name, console, description):
    return EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, icon=ICON, debug=False, strip=False, upx=False,
               console=console, version=version_info(f"{name}.exe", description))


coll = COLLECT(
    build_exe("AP_PKG_MatFit", False, "AP PKG MatFit"),
    build_exe("matfit", True, "AP PKG MatFit 계산·명령 창"),
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="matfit",
)
