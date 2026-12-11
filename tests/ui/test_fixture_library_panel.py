"""1. 환경 > 시험기·지그 라이브러리 패널."""
from __future__ import annotations

from pathlib import Path

import ap_pkg_matfit
from ap_pkg_matfit.application.rig_library import FixtureLibrary
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO
from ap_pkg_matfit.ui.pages.fixture_library_panel import FixtureLibraryPanel

STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"


def test_register_and_remove(qapp, tmp_path):
    lib = FixtureLibrary(LocalProjectFiles(tmp_path), LsDynaRigIO())
    lib.ensure_builtin("chit_standin", STANDIN)
    p = FixtureLibraryPanel(lib)
    assert p.table.rowCount() == 1 and p.rows[0][1] == "builtin"
    p.table.selectRow(0)
    assert not p.remove_btn.isEnabled()                       # 내장은 뺄 수 없다
    assert p.register_file(str(STANDIN), "jig", "jig_x")
    assert ("jig", "library", "jig_x") in p.rows
    assert not p.register_file(str(STANDIN), "jig", "jig_x")  # 같은 ID 덮어쓰기 금지
    p.table.selectRow(p.rows.index(("jig", "library", "jig_x")))
    p.confirm = lambda _t: False
    assert not p.remove_selected()
    p.confirm = lambda _t: True
    assert p.remove_selected()
    assert ("jig", "library", "jig_x") not in p.rows
