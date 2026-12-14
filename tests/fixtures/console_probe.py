"""(Windows 시험용) 이 프로세스와, 플래그 없이 띄운 손자 프로세스에 보이는 콘솔 창이 있는지 파일에 적는다.

사용: python console_probe.py OUT  → OUT = "<자기>,<손자>" (1 = 보이는 콘솔 창 있음, 0 = 없음)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def visible_console() -> int:
    if sys.platform != "win32":  # pragma: no cover
        return 0
    import ctypes
    hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    return int(bool(hwnd) and bool(ctypes.windll.user32.IsWindowVisible(hwnd)))


def main() -> None:
    out = Path(sys.argv[1])
    if len(sys.argv) > 2 and sys.argv[2] == "--child":
        out.write_text(str(visible_console()), encoding="utf-8")
        return
    child = out.with_name(out.name + ".child")
    subprocess.run([sys.executable, __file__, str(child), "--child"], check=False, timeout=60)   # 배치·MPI 런처 흉내
    grand = child.read_text(encoding="utf-8") if child.is_file() else "?"
    out.write_text(f"{visible_console()},{grand}", encoding="utf-8")


if __name__ == "__main__":
    main()
