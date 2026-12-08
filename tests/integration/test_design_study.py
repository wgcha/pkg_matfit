"""S9 설계안 가상 비교(Mock): 라이브러리 카드 → 같은 가상 시험 → 지표·중첩 곡선·리포트."""
from __future__ import annotations

import csv
import io
import json
from html.parser import HTMLParser

import pytest

from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from tests.fixtures.approval_helpers import decision
from tests.fixtures.cards import EMC, card_text, write_card_folder
from tests.fixtures.make_project import submit_and_run

FIVE = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
E_VALUES = {"v1": 1.5e4, "v2": 2.0e4, "v3": 3.0e4}


def _import(app, tmp_path, name: str, params: dict, materials=None, text: str | None = None):
    folder = write_card_folder(tmp_path / "downloads" / name, text or card_text(params),
                               name=name, materials=materials or {"emc": 1})
    return app.library.import_folder(str(folder))


def _cards(app, tmp_path) -> dict[str, str]:
    return {vid: _import(app, tmp_path, f"emc_{vid}", {**EMC, "emc.static_e": e}).card_id
            for vid, e in E_VALUES.items()}


def _spec(cards: dict[str, str], study_id: str = "cmp1", case_ids=("bend_a_front",), **kw) -> DesignStudySpec:
    args = dict(study_id=study_id, test_id="bending.3point@1", case_ids=tuple(case_ids), package_id="pkg_a",
                mesh_id="aligned_hexa_v1",
                variants=tuple(DesignVariant(vid, (cid,), f"E={vid}") for vid, cid in cards.items()),
                metrics=FIVE, objective_id="bending_stiffness_v1", profile_id="mock_test")
    args.update(kw)
    return DesignStudySpec(**args)


def _profile(project):
    return FileProfileCatalog(project.root).execution("mock_test")


class _Html(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.external: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        for k, v in attrs:
            if k in ("src", "href") or tag == "script":
                self.external.append(f"{tag}:{k}={v}")


def _rows(path) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))


def test_three_cards_stiffness_follows_e_and_reports(project, tmp_path):
    app = project.app()
    cards = _cards(app, tmp_path)
    spec = _spec(cards, case_ids=("bend_a_front", "bend_a_rear"))
    res = app.virtual_test_service.run_comparison(spec, _profile(project))
    assert [v.status for v in res.variants] == ["ok", "ok", "ok"]
    stiff = [dict(v.cases[0].values)["stiffness"] for v in res.variants]
    assert stiff[0] < stiff[1] < stiff[2]                       # E 순서 = 강성 순서
    assert all(c.evaluation is not None and c.evaluation.status == "evaluated" for v in res.variants for c in v.cases)
    base = project.root / "design_studies" / "cmp1"
    spec_file = json.loads((base / "study_spec.json").read_bytes())
    assert spec_file["spec_hash"] == res.spec_hash
    for vid in cards:
        for cid in spec.case_ids:
            assert (base / "results" / vid / cid / "curve.csv").is_file()
            assert (base / "results" / vid / cid / "attempt-0001" / "deck.json").is_file()
    # 리포트: 자체 포함 HTML + 인라인 SVG 중첩
    p = _Html()
    p.feed((base / "comparison_report.html").read_text(encoding="utf-8"))
    assert p.tags.count("svg") == 2 and p.tags.count("polyline") == 6 and not p.external
    m = _rows(base / "metrics_summary.csv")
    assert list(m[0]) == ["variant_id", "case_id", "metric", "value", "unit", "status", "error_code"]
    assert len(m) == 3 * 2 * len(FIVE)
    c = _rows(base / "curves_overlay.csv")
    assert list(c[0]) == ["variant_id", "case_id", "curve", "x", "y", "x_unit", "y_unit"]
    assert len(c) == 3 * 2 * 101 and {r["curve"] for r in c} == {"force_displacement"}
    man = json.loads((base / "manifest.json").read_bytes())
    assert {f["path"].rsplit("/", 1)[-1] for f in man["files"]} >= {
        "study_spec.json", "comparison_report.html", "metrics_summary.csv", "curves_overlay.csv", "curve.csv"}
    assert res.artifacts[-1].path.endswith("manifest.json")


def test_one_variant_failure_is_isolated(project, tmp_path):
    app = project.app(MockOptions(fail_jobs=((".v2.", ErrorCode.NUMERICAL_FAILURE),)))
    cards = _cards(app, tmp_path)
    res = app.virtual_test_service.run_comparison(_spec(cards), _profile(project))
    st = {v.variant_id: v for v in res.variants}
    assert st["v2"].status == "failed" and st["v2"].error_codes == ("NUMERICAL_FAILURE",)
    assert st["v1"].status == "ok" and st["v3"].status == "ok"
    base = project.root / "design_studies" / "cmp1"
    assert (base / "results" / "v1" / "bend_a_front" / "curve.csv").is_file()
    assert (base / "results" / "v3" / "bend_a_front" / "curve.csv").is_file()
    assert not (base / "results" / "v2" / "bend_a_front" / "curve.csv").exists()
    rows = [r for r in _rows(base / "metrics_summary.csv") if r["variant_id"] == "v2"]
    assert rows and all(r["status"] == "failed" and r["error_code"] == "NUMERICAL_FAILURE" for r in rows)
    assert "NUMERICAL_FAILURE" in (base / "comparison_report.html").read_text(encoding="utf-8")
    assert {r["variant_id"] for r in _rows(base / "curves_overlay.csv")} == {"v1", "v3"}


def test_undecodable_and_incompatible_cards_isolated(project, tmp_path):
    app = project.app()
    good = _import(app, tmp_path, "good", {**EMC, "emc.static_e": 2.2e4}).card_id
    bad = _import(app, tmp_path, "bad", {}, text="*KEYWORD\n*MAT_JOHNSON_COOK\n         1\n*END\n").card_id
    alien = _import(app, tmp_path, "alien", {"cu.rho": 8.9e-9, "cu.nu": 0.34, "cu.static_e": 1.2e5},
                    materials={"cu": 1}).card_id
    assert app.library.get(bad).parameters is None
    spec = _spec({"good": good}, variants=(DesignVariant("good", (good,)), DesignVariant("bad", (bad,)),
                                           DesignVariant("alien", (alien,)),
                                           DesignVariant("missing", ("mc-000000000000",))))
    res = app.virtual_test_service.run_comparison(spec, _profile(project))
    st = {v.variant_id: (v.status, v.error_codes) for v in res.variants}
    assert st == {"good": ("ok", ()), "bad": ("failed", ("CARD_INVALID",)),
                  "alien": ("failed", ("INVALID_INPUT",)), "missing": ("failed", ("NOT_FOUND",))}
    # Mock 제출 로그(잡 workspace 폴더): 호환 불가·판독 불가·없는 카드는 실행 자체가 차단된다
    subs = [json.loads(x)["job_id"] for p in (project.root / "design_studies").rglob("mock_submissions.jsonl")
            for x in p.read_text(encoding="utf-8").splitlines()]
    assert subs == ["cmp1.good.bend_a_front"]


def test_stage2_approved_material_used_as_variant(project, tmp_path):
    app = project.app()
    rid = submit_and_run(app, project.recipe_path)
    with pytest.raises(MatfitError) as e:          # 승인 전
        app.library.register_approved(rid)
    assert e.value.code == ErrorCode.APPROVAL_DENIED
    app.approval_service.record(rid, decision(app, rid, "approved", project.clock))
    app.publish_service.publish(rid)
    rec = app.library.register_approved(rid)
    assert rec.source == "stage_result" and rec.source_ref.startswith(f"{rid}/dec-")
    pub = project.root / "runs" / rid / "publish"
    assert (project.root / rec.card.path).read_bytes() == (pub / "material.k").read_bytes()
    approved = json.loads((pub / "approved_material.json").read_bytes())
    assert rec.parameters.as_dict() == dict(approved["parameters"]["values"])
    local = _import(app, tmp_path, "local", {**EMC, "emc.static_e": 1.6e4}).card_id
    spec = _spec({}, study_id="approved_vs_local",
                 variants=(DesignVariant("stage2", (rec.card_id,)), DesignVariant("local", (local,))))
    res = app.virtual_test_service.run_comparison(spec, _profile(project))
    assert [v.status for v in res.variants] == ["ok", "ok"]
    # 반려 뒤에는 승인 물성으로 등록할 수 없다(무효본)
    app.approval_service.record(rid, decision(app, rid, "rejected", project.clock))
    app.publish_service.publish(rid)
    with pytest.raises(MatfitError) as e:
        app.library.register_approved(rid)
    assert e.value.code == ErrorCode.APPROVAL_DENIED


def test_impact_case_and_matnexus_cache(project, tmp_path):
    app = project.app()
    with pytest.raises(MatfitError) as e:          # 오프라인 캐시 없음
        app.matnexus.fetch_card("MNX-1", "1")
    assert e.value.code == ErrorCode.OFFLINE_CACHE_MISS
    write_card_folder(project.root / "library" / "matnexus_cache" / "MNX-1@1",
                      card_text({**EMC, "emc.static_e": 2.4e4}), name="MNX EMC", materials={"emc": 1})
    mnx = app.matnexus.fetch_card("MNX-1", "1")
    local = _import(app, tmp_path, "local", {**EMC, "emc.static_e": 1.6e4}).card_id
    spec = _spec({}, study_id="impact_cmp", test_id="impact.compact@1", case_ids=("impact_a_30",),
                 variants=(DesignVariant("mnx", (mnx.card_id,)), DesignVariant("local", (local,))),
                 metrics=("peak_force", "impulse", "contact_time", "stiffness"), objective_id=None)
    res = app.virtual_test_service.run_comparison(spec, _profile(project))
    assert [v.status for v in res.variants] == ["ok", "ok"]
    vals = {v.variant_id: dict(v.cases[0].values) for v in res.variants}
    assert vals["mnx"]["peak_force"] > vals["local"]["peak_force"] > 0
    c = _rows(project.root / "design_studies" / "impact_cmp" / "curves_overlay.csv")
    assert {r["curve"] for r in c} == {"force_time"} and {r["x_unit"] for r in c} == {"s"}


def test_invalid_study_blocked_before_any_output(project, tmp_path):
    app = project.app()
    cards = _cards(app, tmp_path)
    for bad in (dict(case_ids=("nope",)), dict(case_ids=("impact_a_30",)), dict(metrics=("bogus",)),
                dict(variants=(DesignVariant("v1", (cards["v1"],)), DesignVariant("v1", (cards["v2"],)))),
                dict(study_id="Bad Id"), dict(mesh_id="no_mesh"), dict(package_id="pkg_x")):
        with pytest.raises(MatfitError) as e:
            app.virtual_test_service.run_comparison(_spec(cards, **bad), _profile(project))
        assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues
    assert not (project.root / "design_studies").exists()


DIE = {"die.rho": 2.3e-9, "die.nu": 0.28, "die.static_e": 1.3e5, "die.tens_strain": 0.01}


def test_multi_card_variant_with_same_card_mid_uses_package_mids(project, tmp_path):
    """설계안의 두 카드가 모두 MID 1이어도 재료 키로 병합하고 덱은 패키지 MID 규칙으로 다시 인코딩한다."""
    app = project.app()
    emc = _import(app, tmp_path, "emc_soft", {**EMC, "emc.static_e": 1.2e4}).card_id
    die = _import(app, tmp_path, "die_x", DIE, materials={"die": 1}).card_id
    assert app.library.get(emc).materials == (("emc", 1),) and app.library.get(die).materials == (("die", 1),)
    spec = _spec({}, study_id="multi", variants=(DesignVariant("pair", (emc, die)), DesignVariant("emc", (emc,))))
    res = app.virtual_test_service.run_comparison(spec, _profile(project))
    assert [v.status for v in res.variants] == ["ok", "ok"]
    deck = json.loads(next((project.root / "design_studies" / "multi" / "results" / "pair").rglob("deck.json"))
                      .read_bytes())
    mids = dict(deck["card_context"]["mid_map"])
    assert set(mids) == {"die", "emc"} and len(set(mids.values())) == 2      # MID 충돌 없음(패키지 규칙)
    vals = dict(deck["material"]["parameters"]["values"])
    assert vals["die.static_e"] == DIE["die.static_e"] and vals["emc.static_e"] == 1.2e4   # 두 카드 모두 반영


def test_variant_exception_leaves_no_overlay_curves(project, tmp_path, monkeypatch):
    """설계안 중간 예외(두 번째 케이스 지표 계산)면 그 설계안의 앞선 곡선도 중첩 곡선·리포트에서 빠진다."""
    from ap_pkg_matfit.application import virtual_test_service as vts
    app = project.app()
    cards = _cards(app, tmp_path)
    real = vts.VirtualTestService._case_result

    def flaky(self, spec, variant_id, built, out, *a):
        if variant_id == "v2" and built.case.case_id == "bend_a_rear":
            raise RuntimeError("boom")
        return real(self, spec, variant_id, built, out, *a)

    monkeypatch.setattr(vts.VirtualTestService, "_case_result", flaky)
    res = app.virtual_test_service.run_comparison(
        _spec(cards, study_id="leak", case_ids=("bend_a_front", "bend_a_rear")), _profile(project))
    st = {v.variant_id: (v.status, v.error_codes) for v in res.variants}
    assert st["v2"] == ("failed", ("INTERNAL",)) and st["v1"][0] == st["v3"][0] == "ok"
    rows = _rows(project.root / "design_studies" / "leak" / "curves_overlay.csv")
    assert {r["variant_id"] for r in rows} == {"v1", "v3"}
