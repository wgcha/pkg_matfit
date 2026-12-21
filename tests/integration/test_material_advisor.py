"""단계 22 K2 재료 추천 서비스(§6.7): 제안 → 적용 계획 → 저장 경로(기존 ProjectService 메서드)로 분류 by user·범위 출처
catalog·기준값, 별칭 기억은 재료 키만 사용자 파일에(층 이름·.k 이름 안 씀, 가져온 PKG 재료 키도 안 씀), 에이전트 제안은
별칭을 쓰지 않음, 저장 안 하면 별칭도 안 씀, 기억한 이름은 다음 제안에서 high, 저장 전 절대 한계로 값·범위를 맞춤, 못
읽은 별칭 파일은 덮지 않음. 기본 카탈로그(공개 값) + 합성 이름·값."""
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
from ap_pkg_matfit.domain.package_import import ImportedPackage, ImportedPart, PartLink, normalize_key
from ap_pkg_matfit.domain.search_bounds import check_bounds, key_bounds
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
    keep = {k: b for k, b in ps.load().manual_bounds().items() if k not in plan.autos}   # 자동 규칙 = 사용자 범위 지움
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
    # 가져온 PKG: .k 부품 이름으로 분류는 하지만 재료 키도 기억하지 않는다(§0a-6, 키가 .k 이름에서 왔을 수 있음)
    imp = ImportedPackage("syn.k", "0" * 64, (ImportedPart(1, "MOLD_TOP_PART", 1, 1, 8, ("solid",), 1.0),),
                          (PartLink(1, "link", "mat_7"),))
    pkg = PackageSpec("pkg_k", 10.0, 10.0, (Layer("mat_7", 1.0, "mat_7"),), kind="imported", imported=imp)
    (p,) = adv.propose("pkg_k", package=pkg)
    assert p.family_id == "polymer.emc" and p.candidate().alias == "mold" and p.imported
    assert adv.apply_plan([p], remember={"mat_7"}).remember == ()
    assert "mat_7" not in _aliases() and "mold_top" not in _alias_file().read_text(encoding="utf-8").lower()


def test_imported_k_names_never_reach_the_alias_file(tmp_path):
    """D4: 가져온 .k의 부품 이름(합성, 사내 품번 모양) → 기본 재료 키 = 정규화한 부품 이름. 기억을 켜도 별칭 파일에 없다."""
    _fx, app, adv = _app(tmp_path)
    part = "EMC_MOLD_CAP_TOP_P01"
    key = normalize_key(part)
    assert key == "emc_mold_cap_top_p01"
    imp = ImportedPackage("syn.k", "0" * 64, (ImportedPart(1, part, 1, 1, 8, ("solid",), 1.0),),
                          (PartLink(1, "link", key),))
    pkg = PackageSpec("pkg_k", 10.0, 10.0, (), kind="imported", imported=imp)
    (p,) = adv.propose("pkg_k", package=pkg)
    assert (p.family_id, p.confidence) == ("polymer.emc", "high") and p.imported and not p.rememberable
    plan = adv.apply_plan([p], remember={key})
    assert plan.families == {key: ("polymer.emc", "user")} and plan.remember == ()
    _save(app, plan)
    assert not _alias_file().exists()
    # 화면이 가져온 모델을 보는 중(저장 전 — 프로젝트 PKG는 아직 적층)이어도 기억하지 않는다
    (q,) = [x for x in adv.propose("pkg_a", materials=[key], imported=True) if x.material == key]
    assert q.imported and adv.apply_plan([q], remember={key}).remember == ()
    q = adv.proposal_for("pkg_a", key, "polymer.emc", materials=[key], imported=True)
    assert q.imported and not q.rememberable


def test_pending_table_limits_are_used_for_values_and_ranges(tmp_path):
    """D1·D2: 저장 전 표의 절대 한계가 저장된 한계 대신 쓰이고, 제안 값은 유효 한계 안, 범위는 그 값을 품는다."""
    _fx, app, adv = _app(tmp_path)
    ps = app.project_service
    ps.set_search_limits([("emc.static_e", None, 18000.0)])                    # 저장된 한계
    by = {p.material: p for p in adv.propose("pkg_a")}
    assert {v.param: v.value for v in by["emc"].values}["static_e"] == 18000.0
    # 표에서 한계를 지웠다(저장 전): 저장된 한계를 쓰지 않는다
    by = {p.material: p for p in adv.propose("pkg_a", limits={})}
    assert {v.param: v.value for v in by["emc"].values}["static_e"] == 20000.0
    assert {b.param: (b.lower, b.upper) for b in by["emc"].bounds}["static_e"] == (11000.0, 30000.0)
    # 표에 상한 28000을 입력만 했다: 범위가 그 안으로
    lim = {"emc.static_e": (None, 28000.0)}
    by = {p.material: p for p in adv.propose("pkg_a", limits=lim)}
    assert {b.param: (b.lower, b.upper) for b in by["emc"].bounds}["static_e"] == (11000.0, 28000.0)
    p = adv.proposal_for("pkg_a", "emc", "polymer.emc", limits=lim)
    assert {b.param: (b.lower, b.upper) for b in p.bounds}["static_e"] == (11000.0, 28000.0)
    # 그대로 저장하면 컴파일러와 같은 검사를 통과한다
    ps.set_search_limits([("emc.static_e", None, 28000.0)])
    plan = adv.apply_plan(list(by.values()))
    _save(app, plan)
    m = ps.load()
    specs = app.knowledge.specs()
    dl = app.knowledge.manifest_default_limits(m)
    for key in ("emc.static_e", "die.static_e"):
        p_ = key.partition(".")[2]
        kb = key_bounds(specs[p_], m.baseline.as_dict()[key], m.manual_bounds().get(key), m.limits().get(key),
                        dl.get(key))
        assert check_bounds(key, specs[p_], kb) == [], key


def test_malformed_user_alias_file_is_never_overwritten(tmp_path):
    """D3: 맞는 항목 하나 + 틀린 항목 하나 → 별칭 파일 전체를 무시(경고)하고, 기억은 쓰지 않고 INVALID_STATE, 파일 그대로."""
    _fx, app, _adv = _app(tmp_path)
    f = _alias_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    text = "schema: 1\naliases:\n  - {name: keep_me, family: polymer.emc}\n  - {name: broken}\n"
    f.write_text(text, encoding="utf-8")
    kn = app.knowledge
    assert any("다른 이름 파일" in i for s in kn.layers_status() if s.layer == "user" for i in s.issues)
    with pytest.raises(MatfitError) as e:
        kn.remember_aliases([("emc_new", "polymer.emc")])
    assert e.value.code == ErrorCode.INVALID_STATE and "그대로 둡니다" in str(e.value)
    assert f.read_text(encoding="utf-8") == text
    kn.remember_aliases([("x", "polymer.nope")])                                 # 쓸 것이 없으면 조용히
    f.write_text("schema: 1\naliases: [\n", encoding="utf-8")                   # yaml 오류도 같다
    with pytest.raises(MatfitError):
        kn.remember_aliases([("emc_new", "polymer.emc")])
    assert f.read_text(encoding="utf-8") == "schema: 1\naliases: [\n"
    # 고치면 다시 쓰고, 맞는 항목은 남는다
    f.write_text("schema: 1\naliases:\n  - {name: keep_me, family: polymer.emc}\n", encoding="utf-8")
    kn.remember_aliases([("emc_new", "polymer.emc")])
    assert _aliases() == {"keep_me": "polymer.emc", "emc_new": "polymer.emc"}


def test_unreadable_user_layer_is_never_overwritten(tmp_path, monkeypatch):
    """D3: 사용자 층을 읽다 예상 못 한 오류(권한 등) → 별칭 파일 상태를 모르므로 쓰지 않는다."""
    from ap_pkg_matfit.infrastructure.files import knowledge_files as KF
    _fx, app, _adv = _app(tmp_path)
    f = _alias_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    text = "schema: 1\naliases:\n  - {name: keep_me, family: polymer.emc}\n"
    f.write_text(text, encoding="utf-8")
    real = KF.FileKnowledgeSource._local

    def broken(self, layer, label, d):
        if layer == "user":
            raise PermissionError("합성 권한 오류")
        return real(self, layer, label, d)

    monkeypatch.setattr(KF.FileKnowledgeSource, "_local", broken)
    with pytest.raises(MatfitError) as e:
        app.knowledge.remember_aliases([("emc_new", "polymer.emc")])
    assert e.value.code == ErrorCode.INVALID_STATE and "PermissionError" in str(e.value)
    assert f.read_text(encoding="utf-8") == text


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


def test_table_suggestions_are_the_window_classification(tmp_path):
    """K2 최종 검증: 표의 "제안: … — 확인 필요" = 창과 같은 입력(이름·입력한 값·적층 위치)·같은 classify(high·medium
    1위, low·분류됨 제외)."""
    _fx, _app_, adv = _app(tmp_path)
    pkg = PackageSpec("pkg_a", 14.0, 2.0, (Layer("L1", 0.3, "die_a"), Layer("L2", 0.2, "die_att"),
                                           Layer("L3", 0.02, "sic_die"), Layer("L4", 0.4, "mat_x")))
    mats = ("die_a", "die_att", "sic_die", "mat_x")

    def both(**kw):
        sugg = adv.suggestions("pkg_a", package=pkg, materials=mats, **kw)
        props = adv.propose("pkg_a", package=pkg, materials=mats, **kw)
        assert sugg == {p.material: p.family_id for p in props
                        if p.confidence in ("high", "medium") and p.material not in (kw.get("pending_families") or {})}
        return sugg
    # die_att(이름 겹침)은 두꺼운 중간층이라 다이 접착 위치가 아님 → 다이 medium(상한), sic_die는 재료 토큰 다름 medium
    assert both(pending_values={}) == {"die_a": "semiconductor.si_die", "die_att": "semiconductor.si_die",
                                       "sic_die": "semiconductor.si_die"}
    # 입력한 값이 바뀌면 표·창이 같이 바뀐다(die_att에 다이 접착 E → 다이 접착)
    assert both(pending_values={"die_att.static_e": 5256.0})["die_att"] == "polymer.die_attach"
    # 이미 분류된 재료는 제안하지 않는다
    assert "die_a" not in both(pending_values={}, pending_families={"die_a": "semiconductor.si_die"})
