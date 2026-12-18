"""단계 22 K2 재료 추천 서비스(§6.7): 제안 → 적용 계획 → 저장 경로(기존 ProjectService 메서드)로 분류 by user·범위 출처
catalog·기준값, 별칭 기억은 재료 키만 사용자 파일에(층 이름·.k 이름 안 씀), 에이전트 제안은 별칭을 쓰지 않음, 저장 안
하면 별칭도 안 씀, 기억한 이름은 다음 제안에서 high. 기본 카탈로그(공개 값) + 합성 이름·값."""
from __future__ import annotations

import json

import pytest
import yaml

from ap_pkg_matfit.application.material_advisor import MaterialAdvisor
from ap_pkg_matfit.bootstrap import user_settings_dir
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.knowledge.catalog import MaterialFamily
from ap_pkg_matfit.domain.knowledge.proposal import propose_for
from ap_pkg_matfit.domain.package_import import ImportedPackage, ImportedPart, PartLink
from tests.fixtures.make_project import make_project


@pytest.fixture(autouse=True)
def _settings(tmp_path, monkeypatch):
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "settings" / "settings.json"))


def _alias_file():
    return user_settings_dir() / "knowledge" / "aliases.local.yaml"


def _aliases() -> dict[str, str]:
    p = _alias_file()
    if not p.exists():
        return {}
    return {e["name"]: e["family"] for e in yaml.safe_load(p.read_text(encoding="utf-8"))["aliases"]}


def _app(tmp_path):
    fx = make_project(tmp_path, n_cases=1, budgets=(4, 3))
    app = fx.app()
    return fx, app, MaterialAdvisor(app.knowledge, app.project_service)


def _save(app, plan) -> None:
    """[PKG 저장] 경로와 같은 순서·같은 서비스 메서드(model_page._apply_package): 기준값 → 범위(+출처) → 분류 → 별칭."""
    ps = app.project_service
    ps.update_baseline(plan.values, plan.clears)
    keep = dict(ps.load().manual_bounds())
    keep.update(plan.bounds)
    ps.set_search_bounds([(k, lo, hi) for k, (lo, hi) in sorted(keep.items())], origins=plan.origins)
    fams = {f.material: (f.family_id, f.by) for f in ps.load().material_families}
    fams.update(plan.families)
    ps.set_material_families(fams)
    app.knowledge.remember_aliases(plan.remember)


LAYERED = PackageSpec("pkg_a", 14.0, 2.0, (Layer("SUB_core", 0.3, "mat_1"), Layer("DA1", 0.02, "da1"),
                                           Layer("Die", 0.2, "die"), Layer("L4_EMC_A1", 0.4, "mat_9")))


def test_apply_writes_families_by_user_origins_catalog_and_baseline(tmp_path):
    fx, app, adv = _app(tmp_path)
    ps = app.project_service
    before = (fx.root / "project.json").read_bytes()
    props = adv.propose("pkg_a")
    assert (fx.root / "project.json").read_bytes() == before                 # 제안은 아무것도 쓰지 않는다
    by = {p.material: p for p in props}
    assert [p.material for p in props] == ["die", "emc"]
    assert (by["emc"].family_id, by["emc"].confidence) == ("polymer.emc", "high")
    assert (by["die"].family_id, by["die"].confidence) == ("semiconductor.si_die", "high")
    limits_before = ps.load().search_limits
    plan = adv.apply_plan(props, remember={"emc", "die"})
    assert not _alias_file().exists()                                          # 저장 전: 별칭 없음
    _save(app, plan)
    m = ps.load()
    assert m.material_families == (MaterialFamily("die", "semiconductor.si_die", "user"),
                                   MaterialFamily("emc", "polymer.emc", "user"))
    raw = json.loads((fx.root / "project.json").read_text(encoding="utf-8"))
    assert all("by" not in f for f in raw["material_families"])               # by user는 JSON에서 빠진다
    emc = app.knowledge.family("polymer.emc")
    e = emc.param("static_e")
    assert m.baseline.as_dict()["emc.static_e"] == e.typical
    assert m.manual_bounds()["emc.static_e"] == tuple(e.range)
    assert m.origins()["emc.static_e"] == "catalog" and set(m.origins().values()) == {"catalog"}
    assert m.search_limits == limits_before                                    # 절대 한계는 쓰지 않는다
    assert _aliases() == {"emc": "polymer.emc", "die": "semiconductor.si_die"}
    # 사람이 범위를 다시 고치면(출처 없이 저장) 그 키의 출처가 지워진다(K1 규칙 그대로)
    ps.set_search_bounds([(k, lo * 0.99, hi) if k == "emc.static_e" else (k, lo, hi)
                          for k, (lo, hi) in sorted(ps.load().manual_bounds().items())])
    assert "emc.static_e" not in ps.load().origins()


def test_alias_memory_uses_material_keys_only_not_layer_or_k_names(tmp_path):
    _fx, app, adv = _app(tmp_path)
    props = adv.propose("pkg_a", package=LAYERED)
    by = {p.material: p for p in props}
    assert by["mat_9"].family_id == "polymer.emc" and by["mat_9"].layer_names == ("L4_EMC_A1",)
    assert by["mat_1"].family_id == "laminate.substrate"
    plan = adv.apply_plan(props, remember={p.material for p in props})
    app.knowledge.remember_aliases(plan.remember)
    names = _aliases()
    assert set(names) <= {"mat_1", "mat_9", "da_1", "die"}                    # 재료 키(정규화)만
    assert names["mat_9"] == "polymer.emc" and names["mat_1"] == "laminate.substrate"
    text = _alias_file().read_text(encoding="utf-8").lower()
    for layer_name in ("emc_a", "l4", "sub_core", "subcore"):
        assert layer_name not in text
    # 가져온 PKG: .k 부품 이름으로 분류해도 기억은 재료 키만
    imp = ImportedPackage("syn.k", "0" * 64, (ImportedPart(1, "MOLD_TOP_PART", 1, 1, 8, ("solid",), 1.0),),
                          (PartLink(1, "link", "mat_7"),))
    pkg = PackageSpec("pkg_k", 10.0, 10.0, (Layer("mat_7", 1.0, "mat_7"),), kind="imported", imported=imp)
    (p,) = adv.propose("pkg_k", package=pkg)
    assert p.family_id == "polymer.emc" and p.candidate().alias == "mold"
    app.knowledge.remember_aliases(adv.apply_plan([p], remember={"mat_7"}).remember)
    assert _aliases()["mat_7"] == "polymer.emc"
    assert "mold_top" not in _alias_file().read_text(encoding="utf-8").lower()


def test_agent_proposals_never_write_aliases(tmp_path):
    _fx, app, adv = _app(tmp_path)
    inp = next(i for i in adv.inputs("pkg_a") if i.material == "emc")
    agent = propose_for(inp, "polymer.emc", app.knowledge.catalog(), app.knowledge.specs(), confidence="medium",
                        source="agent", note="합성 에이전트 제안")
    plan = adv.apply_plan([agent], remember={"emc"})
    assert plan.families == {"emc": ("polymer.emc", "agent")} and plan.remember == ()
    _save(app, plan)
    assert not _alias_file().exists()
    assert app.project_service.load().material_families == (MaterialFamily("emc", "polymer.emc", "agent"),)


def test_not_saved_means_not_remembered(tmp_path):
    _fx, app, adv = _app(tmp_path)
    props = adv.propose("pkg_a")
    adv.apply_plan(props, remember={"emc", "die"})
    adv.proposal_for("pkg_a", "emc", "polymer.emc")
    assert not _alias_file().exists()
    assert app.project_service.load().material_families == ()


def test_remembered_name_makes_next_proposal_high(tmp_path):
    _fx, app, adv = _app(tmp_path)
    pkg = PackageSpec("pkg_a", 14.0, 2.0, (Layer("SUB_core", 0.3, "mat_1"), Layer("X1", 0.02, "x1"),
                                           Layer("L3_EMC", 0.4, "mat_3")))
    (x1,) = [p for p in adv.propose("pkg_a", package=pkg) if p.material == "x1"]
    assert (x1.confidence, x1.family_id, x1.applicable) == ("low", "", False)
    assert adv.apply_plan([x1], remember={"x1"}).families == {}               # 고르기 전엔 적용 안 됨
    picked = adv.proposal_for("pkg_a", "x1", "polymer.underfill", package=pkg)
    assert picked.chosen and picked.applicable and picked.confidence == "low"
    plan = adv.apply_plan([picked], remember={"x1"})
    _save(app, plan)
    assert _aliases() == {"x_1": "polymer.underfill"}
    app.project_service.set_material_families({})
    (x1,) = [p for p in adv.propose("pkg_a", package=pkg) if p.material == "x1"]
    assert (x1.family_id, x1.confidence, x1.candidate().name_kind) == ("polymer.underfill", "high", "remembered")


def test_pending_state_and_errors(tmp_path):
    _fx, _app_, adv = _app(tmp_path)
    props = adv.propose("pkg_a", pending_families={"emc": "polymer.emc"},
                        pending_values={"emc.static_e": 2.0e4, "die.static_e": 1.3e5})
    by = {p.material: p for p in props}
    assert by["emc"].confidence == "assigned" and by["emc"].current_family == "polymer.emc"
    assert by["die"].candidate().values_n == 1                                # 저장 전 입력 값만 근거
    with pytest.raises(MatfitError) as e:
        adv.propose("no_such_pkg")
    assert e.value.code == ErrorCode.NOT_FOUND
    with pytest.raises(MatfitError) as e:
        adv.proposal_for("pkg_a", "emc", "polymer.nope")
    assert e.value.code == ErrorCode.NOT_FOUND
    with pytest.raises(MatfitError):
        adv.proposal_for("pkg_a", "zzz", "polymer.emc")
    assert adv.propose("pkg_a") == adv.propose("pkg_a")                         # 같은 입력 → 같은 출력
