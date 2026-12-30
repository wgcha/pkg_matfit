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
    # 사용자 설정 폴더(설정·재료 카탈로그·피팅 이력 history.jsonl)도 같은 임시 폴더로: 개발 환경에
    # AP_PKG_MATFIT_SETTINGS가 있어도 실제 폴더에 쓰지 않는다(값은 APPDATA 기본 위치와 같다)
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "_appdata" / "ap_pkg_matfit" / "settings.json"))
    # 로컬 데이터 폴더(PC 전체 동시 해석 자리 job_slots.sqlite3 등, 단계 37)도 시험마다 따로: 병렬 시험이 자리를 나눠 쓰지 않게
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "_localappdata"))


@pytest.fixture
def compression():
    """압축 시험(단계 29 C1)의 종류와 연결을 이 시험 동안만 등록한다. 앱에는 `tests.fixtures.compression.attach_compression`로
    붙인다(C3에서 기본 등록이 되면 이 고정 장치는 아무것도 하지 않는다)."""
    from tests.fixtures.compression import compression_registered

    with compression_registered():
        yield
