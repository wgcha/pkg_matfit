"""압축 시편 케이스와 가져온 상세 모델(.k) 케이스를 한 계획에 넣으면 계획 검사가 오류로 막는다(QA: 전에는 화면 경고만 뜨고 검사는
통과해, 실행하면 모든 후보가 INVALID_INPUT으로 실패했다). 4번 탭 검사(`validate_recipe`)와 에이전트 `plan_validate`는 같은 컴파일
검사를 쓴다.

모델은 합성 예시(tests/fixtures/package_models.py "a", 가상 치수), 재료 값은 교과서 예시값이다. 솔버는 Mock."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.agent.registry import dumps
from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import MIXED_SPECIMEN_MSG
from ap_pkg_matfit.domain.package_import import PartLink
from ap_pkg_matfit.domain.specimens import Specimen
from tests.fixtures.agent_host import make_host
from tests.fixtures.compression import (
    CYL, METHOD, RECIPE, CompressionProject, add_line_dataset, compression_registered, make_compression_project,
    write_compression_recipe,
)
from tests.fixtures.package_models import synthetic_package_bytes

PKG = "pkg_imp"
LINKS = {31: "al", 32: "al"}           # 가져온 모델의 연결 파트(재료 이름을 압축 시편과 맞춘다)


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


def build_mixed(tmp_path: Path) -> CompressionProject:
    """원기둥 시편 케이스 `cyl_1`과, 같은 방법으로 확정한 가져온 PKG의 케이스 `imp_1`을 한 단계에 넣은 계획(`RECIPE`)의 프로젝트.
    `compression_registered` 안에서, APPDATA를 따로 둔 채 부른다."""
    fx, app = make_compression_project(tmp_path, specimens=(CYL,))
    pkg = app.packages.import_package(synthetic_package_bytes("a"), PKG, name="synthetic_a.k")
    app.packages.set_links(PKG, [PartLink(p.pid, "link", LINKS[p.pid]) if p.pid in LINKS else PartLink(p.pid, "keep", "")
                                 for p in pkg.imported.parts])
    svc = app.recipe_links.service("compression")
    svc.set_applies_to(METHOD, (CYL, PKG))
    m = app.project_service.load()
    app.project_service.save(replace(m, specimens=(*m.specimens, Specimen("spec_imp", PKG))))
    app.project_service.add_case(svc.case_for_condition(METHOD, "imp_1", "spec_imp"), join_stages=False)
    add_line_dataset(app, "imp_1", 0.05)
    for r in app.recipe_links.confirm_combos("compression", METHOD, (CYL, PKG)):
        assert r.error is None, r.error
    write_compression_recipe(fx.root, ("cyl_1", "imp_1"), package=CYL)
    return fx


@pytest.fixture
def mixed(tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setenv("APPDATA", str(tmp_path / "_appdata"))
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "_appdata" / "settings.json"))
    fx = build_mixed(tmp_path)
    return fx, fx.app()


MIXED = f"{MIXED_SPECIMEN_MSG} (압축 시편 케이스: cyl_1 · PKG 케이스: imp_1)"     # 어느 케이스가 어느 쪽인지 밝힌다


def _messages(issues) -> list[str]:  # noqa: ANN001
    return [i.message for i in issues if i.severity == "error"]


def test_the_plan_check_refuses_the_mix(mixed):
    _fx, app = mixed
    assert _messages(app.run_service.validate_recipe(RECIPE)) == [MIXED]
    with pytest.raises(MatfitError) as e:
        app.run_service.compile_plan(RECIPE)
    assert [i.path for i in e.value.issues] == ["stages"] and MIXED in e.value.message


def test_one_kind_of_target_still_compiles(mixed):
    fx, app = mixed
    write_compression_recipe(fx.root, ("cyl_1",), package=CYL)
    assert not _messages(app.run_service.validate_recipe(RECIPE))


def test_the_agent_plan_check_uses_the_same_rule(mixed, tmp_path, monkeypatch):
    fx, _app = mixed
    hf = make_host(tmp_path / "host", monkeypatch)
    app = hf.host.open_project(Path(fx.root))
    out = build_toolset().call(hf.ctx(app, Mode.READ_ONLY), "plan_validate", {"recipe_path": RECIPE, "mode": "recipe"})
    assert out["ok"] and out["data"]["valid"] is False, dumps(out)
    assert [i["message"] for i in out["data"]["issues"]] == [MIXED], dumps(out)
