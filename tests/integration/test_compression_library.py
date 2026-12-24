"""압축 시험 레시피와 라이브러리(계약 stage29-compression §10): 기본 레시피 `compression_std` 불러오기 → 확정 → 마찰을 고쳐 새
버전으로 등록 → 다른 프로젝트에서 새 버전으로 바꾸기. 시편 치수·이름과 케이스 하중(속도·질량)은 본문에 실리지 않는다.

치수는 교과서 예시값이고 솔버는 쓰지 않는다."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from ap_pkg_matfit.application.compression_recipes import CompressionMethod
from ap_pkg_matfit.application.method_fields import METHOD_RULES
from ap_pkg_matfit.application.recipe_library import LoadPick
from ap_pkg_matfit.application.recipe_library_kinds import RECIPE_LIBRARY_KINDS, CompressionLibraryKind
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionSpecimen
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, compression_package
from ap_pkg_matfit.ui.recipe_library_model import VALUE_LABELS
from tests.fixtures.make_project import FakeClock, Sleeper

KIND, RID = "compression", "compression_std"
SPECS = ("cyl", "box")
PKG = PackageSpec("pkg_a", 14.0, 14.0, (Layer("die", 0.2, "die"),))


def _project(tmp: Path, name: str) -> App:
    app = build_app(tmp / name, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False,
                                                          library_root=tmp / "lib"))
    ps = app.project_service
    m = ps.init_project(name, name)
    ps.save(replace(m, packages=(PKG,), default_profile="mock_test"))
    ps.update_package(compression_package("cyl", CompressionSpecimen("cylinder", 10.0, 10.0, material="al")))
    ps.update_package(compression_package("box", CompressionSpecimen("box", 15.0, length_mm=10.0, width_mm=10.0,
                                                                     material="al")))
    return app


def _confirm(app: App, *pkgs: str) -> list[str]:
    res = app.recipe_links.confirm_combos(KIND, RID, pkgs)
    assert [r.error for r in res] == [None] * len(res), res
    return [r.snapshot.recipe_hash for r in res]


def _state(app: App, pkg: str) -> str:
    return app.recipe_links.combo_status(KIND, RID, pkg).state


def test_the_kind_is_registered_for_the_library_and_the_tools():
    assert isinstance(RECIPE_LIBRARY_KINDS.require(KIND), CompressionLibraryKind)
    assert RECIPE_LIBRARY_KINDS.all()[-1] is RECIPE_LIBRARY_KINDS.require(KIND)
    rules = METHOD_RULES[KIND]
    assert set(rules.limits) >= {"jig.friction_static", "jig.mesh.size_mm"}
    assert {"jig.friction_static", "jig.mesh.size_mm"} <= set(VALUE_LABELS[KIND])            # 라이브러리 비교 표의 이름


def test_the_builtin_recipe_goes_through_the_library(tmp_path):
    app, user = _project(tmp_path, "p1"), _project(tmp_path, "p2")
    lib, svc = app.recipe_library, app.recipe_links.service(KIND)
    assert lib.packages(KIND) == SPECS and not lib.uses_rigs(KIND)                 # PKG는 대상이 아니다
    [row] = lib.recipes(KIND)
    assert (row.entry.recipe_id, row.test, row.error) == (RID, "압축(준정적·충격)", "")
    for a in (app, user):
        out = a.recipe_library.load(KIND, [LoadPick(RID)], SPECS)
        assert [r.error for r in out] == [""], out
        _confirm(a, *SPECS)
    m = svc.method(RID)
    assert m == CompressionMethod(RID, CompressionJig(), SPECS, "", m.library_ref) and lib.status(KIND, RID).state == "same"

    app.recipe_links.save_method(KIND, replace(m, jig=replace(m.jig, friction_static=0.05)))     # 테플론 시트 수준
    st = lib.status(KIND, RID)
    assert (st.state, st.can_register, {c.path for c in st.changes}) == ("changed", False, {"jig.friction_static"})
    assert (_state(app, "cyl"), _state(app, "box")) == ("재확정 필요", "재확정 필요")       # 마찰은 두 시편 모두에 든다
    _confirm(app, *SPECS)
    plan = lib.plan_register(KIND, RID, RID, False)
    assert plan.error == "", plan
    assert lib.register(KIND, RID, RID, False, plan.base_rev, "테플론").rev == 2
    body = json.loads((tmp_path / "lib" / "test_recipes" / RID / "v0002.json").read_bytes())["body"]
    assert set(body) == {"jig"} and body["jig"]["friction_static"] == 0.05
    assert "velocity" not in json.dumps(body) and "mass" not in json.dumps(body)      # 하중은 케이스 몫

    ulib = user.recipe_library
    assert ulib.status(KIND, RID).newer
    up = ulib.plan_update(KIND, RID)
    assert (up.rev, [c.path for c in up.changes], up.error) == (2, ["jig.friction_static"], "")
    assert ulib.update(KIND, RID).error == "" and ulib.status(KIND, RID).state == "same"
    assert _confirm(user, *SPECS) == [app.recipe_links.combo_status(KIND, RID, p).recipe_hash for p in SPECS]
