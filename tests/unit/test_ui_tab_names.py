"""단계 19 B §7·§9.2 문구 가드: 4번 탭은 "4. 해석 계획"(하위 탭 최적화 | 가상검증)이다. 화면 소스·MCP 서버 안내·README에
옛 이름("최적화 계획"·"단독 Stage 실행"·"설계안 비교 카드")이 남지 않는다."""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "src" / "ap_pkg_matfit"
OLD_NAMES = ("최적화 계획", "단독 Stage 실행", "설계안 비교 카드")


def _sources() -> list[Path]:
    files = sorted((PKG / "ui").rglob("*.py"))
    return [*files, PKG / "agent" / "mcp_server.py", ROOT / "README.md"]


@pytest.mark.parametrize("old", OLD_NAMES)
def test_old_tab_names_are_gone(old):
    hits = [f"{p.relative_to(ROOT)}:{i}" for p in _sources()
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1) if old in line]
    assert hits == [], f"옛 이름 '{old}'이 남았습니다: {hits}"


def test_new_tab_name_is_used():
    from ap_pkg_matfit.ui.main_window import TABS

    assert dict(TABS)["stage"] == "4. 해석 계획"
    text = (PKG / "agent" / "mcp_server.py").read_text(encoding="utf-8")
    assert "4. 해석 계획(하위 탭 " in text and "4 Analysis plan " in text and "verify_submit" in text
