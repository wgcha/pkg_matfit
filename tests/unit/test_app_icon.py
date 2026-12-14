import struct
import sys

from ap_pkg_matfit.ui.app_icon import icon_path, set_windows_app_id


def _ico_sizes(data: bytes) -> set[int]:
    reserved, kind, n = struct.unpack_from("<HHH", data, 0)
    assert (reserved, kind) == (0, 1)
    out = set()
    for i in range(n):
        w, h = struct.unpack_from("<BB", data, 6 + 16 * i)
        size, off = struct.unpack_from("<II", data, 6 + 16 * i + 8)
        assert data[off:off + 8] == b"\x89PNG\r\n\x1a\n" and off + size <= len(data)
        out.add(w or 256)
    return out


def test_icon_resources_ship_with_package():
    for name in ("matfit.ico", "matfit.png", "matfit.svg", "matfit_small.svg"):
        assert icon_path(name).is_file(), name


def test_ico_has_taskbar_and_large_sizes():
    sizes = _ico_sizes(icon_path().read_bytes())
    assert {16, 24, 32, 48, 256} <= sizes


def test_app_id_is_windows_only():
    if sys.platform != "win32":
        assert set_windows_app_id() is False
