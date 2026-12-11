"""단계 9 §7: S9 설계안별 패키지 — 구조가 다른 가져온 패키지 2개를 같은 CHIT 시험으로 비교(Mock).

합성 모델은 가상 치수·가상 물성이다(실제 제품 치수가 아님).
"""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant, study_spec_hash
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.package_import import PartLink
from tests.fixtures.cards import EMC, card_text, write_card_folder
from tests.fixtures.chit_project import make_chit_project
from tests.fixtures.package_models import synthetic_package_bytes

LINKS = {31: "die", 32: "emc"}


def _import(app, pid, variant):
    pkg = app.packages.import_package(synthetic_package_bytes(variant), pid, name=f"synthetic_{variant}.k")
    return app.packages.set_links(pid, [PartLink(p.pid, "link", LINKS[p.pid]) if p.pid in LINKS
                                        else PartLink(p.pid, "keep", "") for p in pkg.imported.parts])


def _card(app, tmp_path, name, e):
    folder = write_card_folder(tmp_path / "dl" / name, card_text({**EMC, "emc.static_e": e}), name=name,
                               materials={"emc": 1})
    return app.library.import_folder(str(folder)).card_id


@pytest.fixture()
def study_app(tmp_path):
    fx = make_chit_project(tmp_path, datasets=False)
    app = fx.app()
    _import(app, "pkg_imp_a", "a")
    _import(app, "pkg_imp_b", "b")
    svc = app.rig_recipes
    svc.save_draft(svc.new_draft("imp_rear", "chit_standin", "pkg_imp_a", "compression", "rear"))
    r = svc.confirm("imp_rear")
    app.project_service.link_rig_recipe(["chit_25", "chit_32"], r.recipe_id, r.recipe_hash)
    return fx, app


def _spec(variants, **kw):
    args = dict(study_id="pkgcmp", test_id="impact.chit@1", case_ids=("chit_25",), package_id="pkg_imp_a",
                mesh_id="aligned_hexa_v1", variants=tuple(variants), metrics=("peak_force", "max_load"),
                profile_id="mock_test")
    args.update(kw)
    return DesignStudySpec(**args)


def test_old_spec_hash_and_json_compatible():
    old = DesignStudySpec("s", "bending.3point@1", ("c",), "pkg_a", "aligned_hexa_v1",
                          (DesignVariant("v1", ("card",), "L"),), ("stiffness",))
    legacy = to_jsonable(old)
    for v in legacy["variants"]:
        v.pop("package_id")                    # 단계 9 이전 직렬화 모양
    assert study_spec_hash(old) == content_hash(legacy)
    assert decode(DesignStudySpec, legacy) == old
    new = DesignStudySpec("s", "bending.3point@1", ("c",), "pkg_a", "aligned_hexa_v1",
                          (DesignVariant("v1", ("card",), "L", "pkg_b"),), ("stiffness",))
    assert study_spec_hash(new) != study_spec_hash(old)


def test_variants_with_different_imported_packages(study_app, tmp_path):
    fx, app = study_app
    card = _card(app, tmp_path, "emc_std", 2.0e4)
    spec = _spec([DesignVariant("pop_a", (card,), "A"), DesignVariant("pop_b", (card,), "B", "pkg_imp_b")])
    prof = app.profile_catalog.execution("mock_test")
    res = app.virtual_test_service.run_comparison(spec, prof)
    assert [v.status for v in res.variants] == ["ok", "ok"], res.variants
    assert [v.package_id for v in res.variants] == [None, "pkg_imp_b"]
    peaks = [dict(v.cases[0].values)["peak_force"] for v in res.variants]
    assert peaks[0] != pytest.approx(peaks[1])                   # 구조가 다르면 응답이 다르다
    # 설계안 패키지용 레시피를 같은 rig·사양으로 파생·확정
    derived = app.rig_recipes.confirmed("imp_rear--pkg_imp_b")
    assert derived.package.package_id == "pkg_imp_b" and derived.chit == app.rig_recipes.confirmed("imp_rear").chit
    base = fx.root / "design_studies" / "pkgcmp"
    man = json.loads((base / "manifest.json").read_bytes())
    assert [v.get("package_id") for v in man["variants"]] == [None, "pkg_imp_b"]
    decks = sorted((base / "results" / "pop_b").rglob("deck.json"))
    assert decks and json.loads(decks[0].read_bytes())["chit"]["recipe_hash"] == derived.recipe_hash
    # 재실행: 파생 레시피 재사용(같은 해시)
    res2 = app.virtual_test_service.run_comparison(spec, prof)
    assert res2.spec_hash == res.spec_hash
    assert app.rig_recipes.confirmed("imp_rear--pkg_imp_b").recipe_hash == derived.recipe_hash


def test_variant_package_failure_isolated(study_app, tmp_path):
    fx, app = study_app
    card = _card(app, tmp_path, "emc_std", 2.0e4)
    # 패키지 b를 PCB 밖으로 밀어 레시피 파생이 실패하게 한다 → 그 설계안만 실패
    from ap_pkg_matfit.domain.package_import import ImportedPlacement
    app.packages.set_placement("pkg_imp_b", ImportedPlacement(0, 500.0, 0.0))
    spec = _spec([DesignVariant("ok_a", (card,)), DesignVariant("bad_b", (card,), "", "pkg_imp_b")])
    res = app.virtual_test_service.run_comparison(spec, app.profile_catalog.execution("mock_test"))
    assert [v.status for v in res.variants] == ["ok", "failed"]
    assert res.variants[1].error_codes == (str(ErrorCode.INVALID_INPUT),)


def test_unknown_variant_package_blocks_study(study_app, tmp_path):
    fx, app = study_app
    card = _card(app, tmp_path, "emc_std", 2.0e4)
    spec = _spec([DesignVariant("v", (card,), "", "nope")])
    with pytest.raises(MatfitError) as e:
        app.virtual_test_service.run_comparison(spec, app.profile_catalog.execution("mock_test"))
    assert any(i.path == "variants.v.package_id" for i in e.value.issues)
    assert not (fx.root / "design_studies" / "pkgcmp").exists()
