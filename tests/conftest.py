"""루트 conftest: `tests.fixtures` 헬퍼 import 경로, 접근 불가한 기본 임시 루트 우회."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _default_temproot_usable() -> bool:
    try:
        user = os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"
        p = Path(tempfile.gettempdir()) / f"pytest-of-{user}"
        if p.exists():
            list(os.scandir(p))
        return True
    except OSError:
        return False


# 기본 임시 루트(%TEMP%/pytest-of-<user>)가 다른 권한으로 만들어져 접근할 수 없으면 저장소 안 폴더를 쓴다.
if "PYTEST_DEBUG_TEMPROOT" not in os.environ and not _default_temproot_usable():
    _tmp = _ROOT / ".pytest_tmp"
    _tmp.mkdir(exist_ok=True)
    os.environ["PYTEST_DEBUG_TEMPROOT"] = str(_tmp)


@pytest.fixture(autouse=True)
def _isolated_machine_profile(tmp_path, monkeypatch):
    """머신 프로필 기본 위치(%APPDATA%\\ap_pkg_matfit\\machine_profile.json)를 시험마다 임시 폴더로.
    사용자의 실제 머신 프로필·환경 변수를 읽거나 쓰지 않는다(시험이 직접 setenv하면 그 값이 우선)."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "_appdata"))
    monkeypatch.delenv("AP_PKG_MATFIT_MACHINE_PROFILE", raising=False)
