"""2. 모델 › 시편 설계 탭 고침: PKG가 없는 프로젝트, 시편이 함께 쓰는 재료, 저장 안 한 편집, 저장 단추 자리, 시험 레시피의 대상.
치수·재료 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import is_tape


def _empty(project):
    """PKG도 시편도 없는 프로젝트의 앱."""
    app = project.app()
    app.project_service.save(replace(app.project_service.load(), packages=(), specimens=(), cases=()))
    return app


def _pkgs(app) -> dict:
    return {p.package_id: p for p in app.project_service.load().packages if not is_tape(p)}


# ------------------------------------------------------------------------------ PKG가 없는 프로젝트
def test_first_pkg_is_made_with_the_button(make_window, project):
    app = _empty(project)
    mp = make_window(app).pages["model"]
    assert mp.pkg_copy_btn.text() == "새로 만들기" and "[새로 만들기]" in mp.pkg_message.text()
    assert not mp.pkg_save_btn.isEnabled() and not mp.package_editor.isEnabled()
    assert not mp.save_package() and _pkgs(app) == {}                 # 예전에는 ID ""로 저장했다
    mp.pkg_new_id.setText("Bad ID")
    mp.pkg_copy_btn.click()
    assert _pkgs(app) == {} and "소문자" in mp.pkg_message.text()
    mp.pkg_new_id.clear()
    mp.pkg_copy_btn.click()
    assert list(_pkgs(app)) == ["pkg_a"] and len(_pkgs(app)["pkg_a"].layers) == 2
    assert mp.pkg_copy_btn.text() == "PKG 복사" and mp.pkg_combo.currentData() == "pkg_a"
    mp.package_editor.length_spin.setValue(9.0)
    mp.pkg_save_btn.click()
    assert _pkgs(app)["pkg_a"].length_mm == 9.0, mp.pkg_message.text()


def test_pkg_saved_without_an_id_gets_one(make_window, project):
    """예전에 ID ""로 저장된 프로젝트: 열리고, ID를 정해 저장하면 그 PKG를 대신한다(시편 연결도)."""
    app = project.app()
    ps = app.project_service
    m = ps.load()
    ps.save(replace(m, packages=(replace(m.packages[0], package_id="", length_mm=8.0),),
                    specimens=tuple(replace(s, package_id="") for s in m.specimens)))
    mp = make_window(project.app()).pages["model"]
    assert mp.package_editor.length_spin.value() == 8.0 and "ID가 없습니다" in mp.pkg_message.text()
    mp.pkg_save_btn.click()
    assert list(_pkgs(app)) == [""] and "'새 PKG ID' 칸" in mp.pkg_message.text()
    mp.pkg_new_id.setText("pkg_b")
    mp.pkg_save_btn.click()
    assert list(_pkgs(app)) == ["pkg_b"] and _pkgs(app)["pkg_b"].length_mm == 8.0, mp.pkg_message.text()
    assert {s.package_id for s in ps.load().specimens} == {"pkg_b"} and mp.pkg_combo.currentText() == "pkg_b"


def test_empty_id_is_refused_on_every_way_in(project):
    ps = project.app().project_service
    pkg = ps.load().packages[0]
    for bad in ("", "  "):
        with pytest.raises(MatfitError, match="PKG ID가 비어 있습니다"):
            ps.update_package(replace(pkg, package_id=bad))
