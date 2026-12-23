"""단계 27: 탄성 + 침식 값 카드(mode auto) — PKG 적용 → 초기값·피팅 키·덱(§3.3·§3.4), 라이브러리의 예전 원본 항목
다시 판정(§4.1), 이미 원본으로 연결한 프로젝트의 계획·덱 불변(§4.2·§3.5). 합성 카드·Mock 솔버만(지어낸 값)."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application.evaluations import _mid_card_context
from ap_pkg_matfit.application.material_card_library import CARDS_DIR, MaterialCardLibrary
from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import build_material_cards
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.material_cards import MaterialCardLink
from ap_pkg_matfit.domain.materials import ParameterSet, with_raw_cards
from ap_pkg_matfit.domain.verify import CardOverride, VerifyVariant
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.make_project import FakeClock, make_project, recipe_text, submit_and_run
from tests.fixtures.material_card_files import CURVE_E, ELASTIC_A
from tests.fixtures.verify_project import A, copy_env, study_of, verify_template

# 탄성 + 침식(인장 파단변형률·압축 파단압력), 지어낸 값
EE = ("*MAT_ELASTIC_TITLE\nee_card\n"
      "$#     mid        ro         e        pr        da        db         k\n"
      "       701   2.0e-09   21500.0       0.3       0.0       0.0       0.0\n"
      "*MAT_ADD_EROSION\n"
      "       701       0.0     150.0       0.0       0.0       0.0       1.0       1.0\n"
      "       0.0       0.0       0.0      0.03       0.0       0.0       0.0       0.0\n")
EE_VALUES = {"rho": 2.0e-9, "static_e": 21500.0, "nu": 0.3, "comp_pressure": 150.0, "tens_strain": 0.03}
# 다시 판정 대상이지만 값 카드가 아닌 001(DA ≠ 0)
EE_DA = ("*MAT_ELASTIC_TITLE\nee_da\n       702   1.9e-09   21500.0      0.31       0.1\n"
         "*MAT_ADD_EROSION\n       702       0.0     150.0\n       0.0       0.0       0.0     0.035\n")
OLD_REASON = "탄성(*MAT_ELASTIC) 카드의 침식 값은 값 카드로 바꾸지 않음"


@pytest.fixture
def lib_root(tmp_path, monkeypatch):
    root = tmp_path / "global_library"
    monkeypatch.setenv(LIBRARY_ENV, str(root))
    return root


def _write(tmp_path: Path, text: str, name: str) -> Path:
    p = tmp_path / "downloads" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _make_old(lib_root: Path, card_id: str, reasons: tuple[str, ...] = (OLD_REASON,)) -> bytes:
    """라이브러리 card.json을 단계 27 전 판정(kind raw, mode null, values {})으로 바꿔 쓴다(`_save`와 같은 바이트)."""
    p = lib_root / CARDS_DIR / card_id / "card.json"
    meta = json.loads(p.read_bytes())
    meta.update(kind="raw", mode=None, values={}, reasons=list(reasons))
    data = canonical_json(meta) + b"\n"
    p.write_bytes(data)
    return data


class CountingReader(LsDynaMaterialCardReader):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def split(self, data: bytes, name: str):  # noqa: ANN201
        self.calls += 1
        return super().split(data, name)


# ---------------------------------------------------------------- §4.1 예전 원본 항목: 읽을 때 다시 판정

def test_old_raw_entry_rejudged_in_memory_only(tmp_path, lib_root):
    lib = build_material_cards(lib_root, FakeClock())
    (e,) = lib.commit(_write(tmp_path, EE, "ee.k"))
    assert (e.kind, e.mode, dict(e.values)) == ("value", "auto", EE_VALUES)
    old = _make_old(lib_root, e.card_id)
    meta_p, card_p = lib_root / CARDS_DIR / e.card_id / "card.json", lib_root / CARDS_DIR / e.card_id / "card.k"
    card_k = card_p.read_bytes()
    for got in (lib.get(e.card_id), *lib.list()):
        assert (got.kind, got.mode, dict(got.values), got.reasons) == ("value", "auto", EE_VALUES, ())
        assert (got.card_id, got.sha256, got.name) == (e.card_id, e.sha256, e.name)
    assert meta_p.read_bytes() == old and card_p.read_bytes() == card_k              # 읽기만으로는 쓰지 않는다
    entry, data, meta = lib.card_files(e.card_id)                                    # 손상 아님
    assert entry.kind == "value" and data == card_k
    assert meta == canonical_json(entry.as_json()) + b"\n" and meta != old
    assert meta_p.read_bytes() == old
    # 다시 가져오기(숨김 아님)도 쓰지 않는다
    assert lib.commit(_write(tmp_path, EE, "ee.k"))[0].kind == "value" and meta_p.read_bytes() == old
    # 메모를 고치면 새 판정이 기록된다(이름 유지)
    lib.set_notes(e.card_id, "메모")
    saved = json.loads(meta_p.read_bytes())
    assert (saved["kind"], saved["mode"], saved["values"], saved["name"], saved["notes"]) == \
        ("value", "auto", EE_VALUES, e.name, "메모")
    assert card_p.read_bytes() == card_k and sorted(p.name for p in meta_p.parent.iterdir()) == ["card.json", "card.k"]


def test_rejudge_targets_only_old_elastic_raw_entries(tmp_path, lib_root):
    reader = CountingReader()
    lib = MaterialCardLibrary(build_material_cards(lib_root)._files, reader, FakeClock(),  # noqa: SLF001
                              PlasticErosion())
    (val,) = lib.commit(_write(tmp_path, ELASTIC_A, "a.k"))
    (raw024,) = lib.commit(_write(tmp_path, CURVE_E, "e.k"))
    (da,) = lib.commit(_write(tmp_path, EE_DA, "da.k"))
    assert (val.kind, raw024.kind, da.kind) == ("value", "raw", "raw") and "DA" in da.reasons[-1]
    reader.calls = 0
    assert lib.get(val.card_id) == val and lib.get(raw024.card_id) == raw024
    assert reader.calls == 0                                                         # 대상 밖은 card.k를 읽지 않는다
    assert lib.get(da.card_id) == da                                                 # 대상이지만 값 카드 아님 → 그대로
    # card.k가 빠진 예전 항목: get은 저장값 그대로, card_files는 지금 오류 그대로
    (e,) = lib.commit(_write(tmp_path, EE, "ee.k"))
    _make_old(lib_root, e.card_id)
    (lib_root / CARDS_DIR / e.card_id / "card.k").unlink()
    got = lib.get(e.card_id)
    assert (got.kind, got.mode, got.values, got.reasons) == ("raw", None, (), (OLD_REASON,))
    with pytest.raises(MatfitError):
        lib.card_files(e.card_id)


# ---------------------------------------------------------------- §3.3·§3.4 적용 → 초기값·피팅 키·덱

@pytest.fixture
def project(tmp_path, lib_root):
    return make_project(tmp_path, n_cases=1, budgets=(4, 3), validation=False)


def _recipe(project, static_keys: str, dynamic_keys: str | None) -> str:  # noqa: ANN001
    text = recipe_text(1, (4, 3), False).replace("material_keys: [die.static_e, emc.static_e]",
                                                 f"material_keys: [{static_keys}]")
    if dynamic_keys is None:
        text = text[:text.index("  - id: impact_fit")] + text[text.index("publish:"):]
    else:
        text = text.replace("material_keys: [emc.dynamic_e]", f"material_keys: [{dynamic_keys}]")
    rel = "recipes/ee_keys.yaml"
    (project.root / rel).write_text(text, encoding="utf-8", newline="\n")
    return rel


def _deck(plan) -> str:  # noqa: ANN001
    """계획의 기준값 덱 material.k(굽힘 rate static, 해석 덱과 같은 MID 매핑·인코더)."""
    state = with_raw_cards(PlasticErosion().resolve(plan.baseline, plan.material_modes, "static"), plan.raw_cards)
    return Mat024ErosionEncoder().encode(state, _mid_card_context("lsdyna@1", plan.package)).text


def _plan(app, rel: str):  # noqa: ANN001, ANN202
    return app.run_service._compile(RunRequest("recipe", rel))[3]                    # noqa: SLF001


def test_apply_elastic_erosion_card_gives_initial_values(project, tmp_path):
    app = project.app()
    ps = app.project_service
    ps.update_baseline({"emc.dynamic_e": 3.3e4, "emc.sigma_y": 55.0})
    (card,) = app.material_cards.commit(_write(tmp_path, EE, "ee.k"))
    m = ps.apply_material_card("emc", card.card_id)
    lk = m.card_link("emc")
    assert (lk.kind, lk.mode, lk.edited) == ("value", "auto", False)
    emc = {k: v for k, v in m.baseline.values if k.startswith("emc.")}
    assert emc == {f"emc.{k}": v for k, v in EE_VALUES.items()}                      # dynamic_e·sigma_y 지워짐
    st = {o.key: o for o in ps.fit_key_options("static")}
    dy = {o.key: o for o in ps.fit_key_options("dynamic")}
    for o in (dy["emc.tens_strain"], dy["emc.comp_pressure"]):                       # 카드 값 기준 자동 범위
        assert (o.reason, o.has_baseline, o.bounds_source) == ("", True, "auto"), o
        assert o.lower < EE_VALUES[o.key.partition(".")[2]] < o.upper
    # static_e: 시험 프로젝트에 저장된 사용자 지정 범위(지금 규칙 그대로), 원본 카드 고정 사유 없음
    assert (st["emc.static_e"].reason, st["emc.static_e"].has_baseline, st["emc.static_e"].bounds_source) == \
        ("", True, "manual")
    assert dy["emc.dynamic_e"].reason == "" and not dy["emc.dynamic_e"].has_baseline
    rel = _recipe(project, "emc.static_e", None)
    plan = _plan(app, rel)
    assert plan.raw_cards == () and dict(plan.material_modes).get("emc", "auto") == "auto"
    deck = _deck(plan)
    emc_card = next(c for c in LsDynaMaterialCardReader().split(deck.encode(), "deck.k") if c.title == "emc")
    assert emc_card.keyword == "*MAT_ELASTIC_TITLE" and emc_card.bundle == ("*MAT_ADD_EROSION",)
    assert (emc_card.mode, dict(emc_card.values)) == ("auto", EE_VALUES)
    rid = submit_and_run(app, rel)                                                   # Mock 끝-끝(정적 단계 emc.static_e)
    assert str(app.run_service.status(rid).status) in ("succeeded", "completed_with_warnings")


# ---------------------------------------------------------------- §4.2 이미 원본 카드로 연결한 프로젝트

def _old_raw_link(app, project_root: Path, lib_root: Path, card_id: str, sha: str) -> None:  # noqa: ANN001
    """단계 27 전 적용 상태를 만든다: 사본 = 예전 라이브러리 바이트(raw), 연결 raw/card, 그 재료 기준값 없음."""
    src = lib_root / CARDS_DIR / card_id
    dst = project_root / "inputs" / "material_cards" / card_id
    dst.mkdir(parents=True, exist_ok=True)
    for name in ("card.k", "card.json"):
        (dst / name).write_bytes((src / name).read_bytes())
    ps = app.project_service
    ps._mutate(lambda m: replace(                                                   # noqa: SLF001
        m, baseline=ParameterSet.of({k: v for k, v in m.baseline.values if not k.startswith("emc.")}),
        material_cards=(MaterialCardLink("emc", card_id, sha, "raw", "card"),)))


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_old_raw_linked_project_unchanged_until_reapply(project, tmp_path, lib_root):
    app = project.app()
    ps = app.project_service
    (card,) = app.material_cards.commit(_write(tmp_path, EE, "ee.k"))
    _make_old(lib_root, card.card_id)
    _old_raw_link(app, project.root, lib_root, card.card_id, card.sha256)
    copy = project.root / "inputs" / "material_cards"
    rel = _recipe(project, "die.static_e", None)
    plan = _plan(app, rel)
    assert [(c.material, c.card_id) for c in plan.raw_cards] == [("emc", card.card_id)]
    before = (plan.plan_hash(), plan.raw_cards, _deck(plan), _tree(copy), (project.root / "project.json").read_bytes())
    assert next(o for o in ps.fit_key_options("static") if o.key == "emc.static_e").reason.startswith("원본 카드 고정")
    # 라이브러리 읽기(다시 판정)는 프로젝트에 영향 없음
    assert app.material_cards.get(card.card_id).kind == "value" and app.material_cards.list()
    app.material_cards.card_files(card.card_id)
    plan2 = _plan(app, rel)
    assert (plan2.plan_hash(), plan2.raw_cards, _deck(plan2), _tree(copy),
            (project.root / "project.json").read_bytes()) == before
    # 다시 [적용] → 사본 card.json = 다시 판정한 항목 바이트, 연결 value/auto, 기준값 = 카드 값, 원본 카드 계획 항목 없음
    m = ps.apply_material_card("emc", card.card_id)
    assert (m.card_link("emc").kind, m.card_link("emc").mode) == ("value", "auto")
    assert (copy / card.card_id / "card.json").read_bytes() == app.material_cards.card_files(card.card_id)[2]
    assert json.loads((copy / card.card_id / "card.json").read_bytes())["kind"] == "value"
    assert {k: v for k, v in m.baseline.values if k.startswith("emc.")} == {f"emc.{k}": v for k, v in EE_VALUES.items()}
    assert _plan(app, rel).raw_cards == ()


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    return verify_template(tmp_path_factory.mktemp("ee_verify_tpl"))


def test_old_raw_linked_project_verify_preview_matches_submit(template, tmp_path, monkeypatch):
    """가상검증 미리보기(`card_source`)는 같은 sha의 온전한 사본 항목 전체를 쓴다 → 예전 원본 사본은 미리보기·제출 모두
    원본 카드, 사본 파일 바이트 불변(§3.5)."""
    env = copy_env(template, tmp_path, monkeypatch)
    lib_root = tmp_path / "global_library"
    app = env.app()
    (card,) = app.material_cards.commit(_write(tmp_path, EE, "ee.k"))
    _make_old(lib_root, card.card_id)
    _old_raw_link(app, env.root, lib_root, card.card_id, card.sha256)
    copy = env.root / "inputs" / "material_cards"
    copy_before = _tree(copy)
    study = study_of(env, ("b_front",), VerifyVariant("base", "기본", A),
                     VerifyVariant("same", "같은 카드", A, (CardOverride("emc", card.card_id),)))
    pv = app.verify.preview(study)
    rows = {v.variant_id: {r.material: r for r in v.materials} for v in pv.variants}
    assert rows["same"]["emc"].kind == "raw" and rows["base"]["emc"].kind == "raw"
    assert all(c.runnable for c in pv.cells), [(c.variant_id, c.reason) for c in pv.cells]
    rid = app.verify.submit(study)
    assert _tree(copy) == copy_before
    snap = json.loads((env.root / "runs" / str(rid) / "snapshot" / "plan.json").read_bytes())
    raws = {(v["variant_id"], c["material"]) for v in snap["plan"]["variants"] for c in v.get("raw_cards", ())}
    assert raws == {("base", "emc"), ("same", "emc")}


# ---------------------------------------------------------------- 결정 1: 승인 최적화 등록 카드의 fit_values(초기값)

RID = "run-20261214T090000Z-a1b2c3"
FIT = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.25e5, "die.dynamic_e": 1.4e5,
       "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 21234.5678, "emc.dynamic_e": 30123.4,
       "emc.tens_strain": 0.0312345, "emc.comp_pressure": 120.0,
       "mold.rho": 1.8e-9, "mold.nu": 0.35, "mold.static_e": 9000.0, "mold.dynamic_e": 12000.0,
       "mold.swift_k": 150.0, "mold.swift_e0": 0.01, "mold.swift_n": 0.3}
FIT_MODES = (("die", "elastic"), ("mold", "plastic"))          # emc = auto(층 모드 기본)
FIT_KEYS = {"die": {"rho", "nu", "static_e", "dynamic_e"},
            "emc": {"rho", "nu", "static_e", "dynamic_e", "tens_strain", "comp_pressure"},
            "mold": {"rho", "nu", "static_e", "dynamic_e", "swift_k", "swift_e0", "swift_n"}}


def _published(params: dict[str, float]) -> bytes:
    """발행 카드와 같은 길(재료 모델 resolve rate 기본 dynamic → 인코더, 제목 = 재료 키, MID 1..n)."""
    from ap_pkg_matfit.application.ports import CardContext
    from ap_pkg_matfit.domain import units as U
    state = PlasticErosion().resolve(ParameterSet.of(params), FIT_MODES)
    ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, (("die", 1), ("emc", 2), ("mold", 3)))
    return Mat024ErosionEncoder().encode(state, ctx).text.encode("utf-8")


def _fit_of(mat: str, params: dict[str, float] = FIT) -> dict[str, float]:
    return {k.partition(".")[2]: v for k, v in params.items() if k.partition(".")[0] == mat}


def _meta(lib_root: Path, card_id: str) -> dict:
    return json.loads((lib_root / CARDS_DIR / card_id / "card.json").read_bytes())


def test_register_approved_stores_fit_values_and_keeps_card(tmp_path, lib_root):
    from ap_pkg_matfit.application.material_card_library import card_id_of
    lib = build_material_cards(lib_root, FakeClock())
    data = _published(FIT)
    got = {e.name.split("_fit_")[0]: e for e in lib.register_approved(data, RID, FIT)}
    plain = {e.name.split("_fit_")[0]: e for e in
             build_material_cards(tmp_path / "plain", FakeClock()).register_approved(data, RID)}
    assert set(got) == {"die", "emc", "mold"}
    assert [(got[m].kind, got[m].mode) for m in ("die", "emc", "mold")] == \
        [("value", "elastic"), ("value", "auto"), ("value", "plastic")]
    for mat, e in got.items():
        card_k = (lib_root / CARDS_DIR / e.card_id / "card.k").read_text(encoding="utf-8")
        assert e.card_id == card_id_of(card_k) == plain[mat].card_id                 # card_id = card.k 내용 ID 그대로
        assert card_k == (tmp_path / "plain" / CARDS_DIR / e.card_id / "card.k").read_text(encoding="utf-8")
        want = {k: v for k, v in _fit_of(mat).items() if k in FIT_KEYS[mat]}
        assert set(want) == FIT_KEYS[mat] and _meta(lib_root, e.card_id)["fit_values"] == want
        assert dict(e.fit_values) == want and dict(e.initial_values) == want
        assert dict(e.values)["static_e"] == pytest.approx(want["dynamic_e"], rel=1e-6)   # 카드 E = 동적 E
        assert dict(lib.get(e.card_id).initial_values) == want                     # 읽을 때 확인 통과
        assert "fit_values" not in _meta(tmp_path / "plain", e.card_id)             # fit 없이 등록 = 예전 형식
    assert dict(got["emc"].initial_values)["static_e"] == FIT["emc.static_e"]


def test_tampered_fit_values_are_ignored_with_reason(tmp_path, lib_root):
    from ap_pkg_matfit.application.material_card_library import FIT_IGNORED
    lib = build_material_cards(lib_root, FakeClock())
    got = {e.name.split("_fit_")[0]: e for e in lib.register_approved(_published(FIT), RID, FIT)}
    emc = got["emc"]
    meta_p = lib_root / CARDS_DIR / emc.card_id / "card.json"
    good = meta_p.read_bytes()
    fit = _fit_of("emc")
    fit = {k: v for k, v in fit.items() if k in FIT_KEYS["emc"]}
    for bad, why in (({**fit, "dynamic_e": 31000.0}, "card.k와 다름"),           # 카드 E가 바뀜
                     ({**fit, "sigma_y": 50.0}, "카드에 없는 값"),
                     ({**fit, "zz_unknown": 1.0}, "카드에 없는 값"),
                     ({**fit, "static_e": 1.0}, "다시 쓰기 실패")):               # 재료 모델 범위 밖
        meta = json.loads(good)
        meta["fit_values"] = bad
        tampered = canonical_json(meta) + b"\n"
        meta_p.write_bytes(tampered)
        e = lib.get(emc.card_id)
        assert e.fit_values == () and e.initial_values == e.values, bad
        assert e.reasons[-1].startswith(FIT_IGNORED) and why in e.reasons[-1], e.reasons
        entry, _data, copy_meta = lib.card_files(emc.card_id)                      # 손상 아님: 카드 값으로 적용
        assert "fit_values" not in json.loads(copy_meta) and copy_meta == canonical_json(entry.as_json()) + b"\n"
        assert meta_p.read_bytes() == tampered                                    # 읽기만으로는 쓰지 않는다
    # NaN은 card.json 형식 오류(values와 같은 규칙)
    meta = json.loads(good)
    meta["fit_values"] = {**fit, "static_e": float("nan")}
    meta_p.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(MatfitError) as err:
        lib.get(emc.card_id)
    assert "손상" in err.value.message
    # 정적 E는 카드에 없으므로(동적 E가 있으면 E = 동적 E) 모델 범위 안의 다른 값은 card.k로 가려낼 수 없다(받음)
    meta = json.loads(good)
    meta["fit_values"] = {**fit, "static_e": 20000.0}
    meta_p.write_bytes(canonical_json(meta) + b"\n")
    assert dict(lib.get(emc.card_id).fit_values)["static_e"] == 20000.0
    # 원본 카드에 붙은 fit_values는 쓰지 않는다
    (raw,) = lib.commit(_write(tmp_path, CURVE_E, "e.k"))
    raw_p = lib_root / CARDS_DIR / raw.card_id / "card.json"
    meta = json.loads(raw_p.read_bytes())
    meta["fit_values"] = {"rho": 7.9e-9}
    raw_p.write_bytes(canonical_json(meta) + b"\n")
    r = lib.get(raw.card_id)
    assert r.fit_values == () and "원본 카드" in r.reasons[-1] and r.initial_values == ()
    # 인코더 없이 만든 라이브러리는 확인할 수 없어 쓰지 않는다
    meta_p.write_bytes(good)
    bare = MaterialCardLibrary(lib._files, LsDynaMaterialCardReader(), FakeClock(), PlasticErosion())  # noqa: SLF001
    assert bare.get(emc.card_id).fit_values == () and lib.get(emc.card_id).fit_values


def test_metadata_edits_keep_stored_fit_values_and_never_persist_ignore_reason(tmp_path, lib_root):
    """확인에 실패한 fit_values(동적 E를 고침)는 읽을 때만 버린다: 이름·메모·숨김 편집과 다시 가져와 숨김 풀기는 저장된
    fit_values를 그대로 두고 FIT_IGNORED 이유를 card.json에 쓰지 않는다(인코더 형식이 바뀌어도 편집만으로 지워지지
    않게). 다시 읽으면 여전히 이유와 함께 카드 값이다. 확인한 새 값으로 다시 등록하면 그때 바뀐다."""
    from ap_pkg_matfit.application.material_card_library import FIT_IGNORED
    lib = build_material_cards(lib_root, FakeClock())
    data = _published(FIT)
    emc = next(e for e in lib.register_approved(data, RID, FIT) if e.source_mid == 2)
    meta_p = lib_root / CARDS_DIR / emc.card_id / "card.json"
    meta = json.loads(meta_p.read_bytes())
    bad = {**meta["fit_values"], "dynamic_e": 31000.0}
    meta["fit_values"] = bad
    meta_p.write_bytes(canonical_json(meta) + b"\n")

    def stored_is(**changes: object) -> None:
        assert meta_p.read_bytes() == canonical_json({**meta, **changes}) + b"\n"   # 바꾼 표시 필드 말고는 그대로

    def ignored(e) -> None:  # noqa: ANN001
        assert e.fit_values == () and e.initial_values == e.values
        assert e.reasons[-1].startswith(FIT_IGNORED) and "card.k와 다름" in e.reasons[-1], e.reasons

    for name in ("emc 1차", "emc 2차"):
        ignored(lib.set_name(emc.card_id, name))
        stored_is(name=name)
    ignored(lib.set_notes(emc.card_id, "메모"))
    ignored(lib.hide(emc.card_id))
    stored_is(name="emc 2차", notes="메모", hidden=True)
    (again,) = [e for e in lib.commit_data(data, "published.k") if e.source_mid == 2]   # 다시 가져오면 숨김만 풂
    ignored(again)
    stored_is(name="emc 2차", notes="메모", hidden=False)
    assert json.loads(meta_p.read_bytes())["fit_values"] == bad
    assert not any(r.startswith(FIT_IGNORED) for r in json.loads(meta_p.read_bytes())["reasons"])
    ignored(lib.get(emc.card_id))
    (listed,) = [e for e in lib.list() if e.card_id == emc.card_id]
    ignored(listed)
    # 확인한 새 값으로 다시 등록하면 그 값으로 바뀐다(이름·메모 유지, 이유 없음)
    (fixed,) = [e for e in lib.register_approved(data, "run-20261220T010203Z-ffffff", FIT) if e.source_mid == 2]
    want = {k: v for k, v in _fit_of("emc").items() if k in FIT_KEYS["emc"]}
    assert dict(fixed.fit_values) == want and (fixed.name, fixed.notes) == ("emc 2차", "메모")
    assert not any(r.startswith(FIT_IGNORED) for r in fixed.reasons)
    assert _meta(lib_root, emc.card_id)["fit_values"] == want and dict(lib.get(emc.card_id).fit_values) == want


def test_unknown_fit_keys_in_reason_are_capped(tmp_path, lib_root):
    """card.json fit_values의 모르는 키(sha 밖이라 아주 길거나 많을 수 있음)는 이유 글에 앞 3개만, 키마다 40자까지 — 화면
    판정 근거와 프로젝트 사본 card.json(`card_files`)이 그 크기로 커지지 않는다."""
    from ap_pkg_matfit.application.material_card_library import FIT_IGNORED
    lib = build_material_cards(lib_root, FakeClock())
    emc = next(e for e in lib.register_approved(_published(FIT), RID, FIT) if e.source_mid == 2)
    meta_p = lib_root / CARDS_DIR / emc.card_id / "card.json"
    fit = {k: v for k, v in _fit_of("emc").items() if k in FIT_KEYS["emc"]}
    long_key = "q" * 200_000                                                    # 정렬하면 맨 앞
    meta = json.loads(meta_p.read_bytes())
    meta["fit_values"] = {**fit, long_key: 1.0, "zz_a": 1.0, "zz_b": 1.0, "zz_c": 1.0, "zz_d": 1.0}
    meta_p.write_bytes(canonical_json(meta) + b"\n")
    e = lib.get(emc.card_id)
    why = e.reasons[-1]
    assert e.fit_values == () and why == f"{FIT_IGNORED}: 카드에 없는 값 {'q' * 39}…, zz_a, zz_b 외 2개", why[:300]
    (listed,) = [x for x in lib.list() if x.card_id == emc.card_id]
    assert listed.reasons[-1] == why
    entry, _data, copy_meta = lib.card_files(emc.card_id)
    assert entry.reasons[-1] == why and len(copy_meta) < 5_000 and b"q" * 100 not in copy_meta
    # 모르는 키가 3개 이하면 모두 보인다(지금 글 그대로)
    meta["fit_values"] = {**fit, "zz_unknown": 1.0}
    meta_p.write_bytes(canonical_json(meta) + b"\n")
    assert lib.get(emc.card_id).reasons[-1] == f"{FIT_IGNORED}: 카드에 없는 값 zz_unknown"
    # 이름 형식이 틀린 아주 긴 키는 card.json 손상 — 오류 글도 키를 잘라 보인다
    meta["fit_values"] = {**fit, "Q" * 200_000: 1.0}
    meta_p.write_bytes(canonical_json(meta) + b"\n")
    with pytest.raises(MatfitError) as err:
        lib.get(emc.card_id)
    assert "card.json 손상" in err.value.message and len(err.value.message) < 300, err.value.message[:300]


def test_same_card_from_another_run_keeps_first_fit_values(tmp_path, lib_root):
    lib = build_material_cards(lib_root, FakeClock())
    data = _published(FIT)
    first = {e.name.split("_fit_")[0]: e for e in lib.register_approved(data, RID, FIT)}
    other = {**FIT, "emc.static_e": 19000.0}                                    # 카드(동적 E) 같고 정적 E만 다름
    assert _published(other) == data
    again = {e.name.split("_fit_")[0]: e for e in
             lib.register_approved(data, "run-20261220T010203Z-ffffff", other)}
    assert again["emc"].card_id == first["emc"].card_id and again["emc"].fit_values == first["emc"].fit_values
    assert again["emc"].source_file == f"최적화 승인 {RID}" and len(lib.list()) == 3
    # 먼저 파일로 가져온(fit_values 없는) 같은 카드에는 등록할 때 더한다(이름·출처 유지)
    lib2 = build_material_cards(tmp_path / "lib2", FakeClock())
    lib2.commit_data(data, "published.k", picks={2: "가져온 emc"})
    (emc,) = [e for e in lib2.register_approved(data, RID, FIT) if e.source_mid == 2]
    assert (emc.name, emc.source_file) == ("가져온 emc", "published.k")
    assert dict(emc.fit_values)["static_e"] == FIT["emc.static_e"]
    assert _meta(tmp_path / "lib2", emc.card_id)["fit_values"]["dynamic_e"] == FIT["emc.dynamic_e"]


def test_apply_card_with_fit_values_uses_fitted_static_and_dynamic_e(project, tmp_path):
    app = project.app()
    ps = app.project_service
    got = {e.name.split("_fit_")[0]: e for e in app.material_cards.register_approved(_published(FIT), RID, FIT)}
    m = ps.apply_material_card("emc", got["emc"].card_id)
    want = {f"emc.{k}": v for k, v in _fit_of("emc").items() if k in FIT_KEYS["emc"]}
    assert {k: v for k, v in m.baseline.values if k.startswith("emc.")} == want
    lk = m.card_link("emc")
    assert (lk.kind, lk.mode, lk.edited) == ("value", "auto", False)
    copy = json.loads((project.root / "inputs" / "material_cards" / got["emc"].card_id / "card.json").read_bytes())
    assert copy["fit_values"]["static_e"] == FIT["emc.static_e"]                  # 사본에도 같은 값
    st = {o.key: o for o in ps.fit_key_options("static")}
    dy = {o.key: o for o in ps.fit_key_options("dynamic")}
    assert (st["emc.static_e"].reason, st["emc.static_e"].has_baseline) == ("", True)
    assert (dy["emc.dynamic_e"].reason, dy["emc.dynamic_e"].has_baseline) == ("", True)
    # MAT_024 값 카드(경화식)도 같다: 다른 재료 키(die)에 적용
    m = ps.apply_material_card("die", got["mold"].card_id)
    assert {k: v for k, v in m.baseline.values if k.startswith("die.")} == \
        {f"die.{k}": v for k, v in _fit_of("mold").items() if k in FIT_KEYS["mold"]}
    assert (m.card_link("die").mode, m.card_link("die").edited) == ("plastic", False)
    assert ps.update_baseline({"emc.dynamic_e": 25000.0}).card_link("emc").edited
    assert not ps.update_baseline({"emc.dynamic_e": FIT["emc.dynamic_e"]}).card_link("emc").edited
    # 계획 기준값·덱: 굽힘(정적) 덱 E = 피팅 정적 E, 충격(동적) 기준값 = 피팅 동적 E
    rel = _recipe(project, "emc.static_e", "emc.dynamic_e")
    plan = _plan(app, rel)
    assert plan.baseline.get("emc.static_e") == FIT["emc.static_e"]
    assert plan.baseline.get("emc.dynamic_e") == FIT["emc.dynamic_e"]
    emc_card = next(c for c in LsDynaMaterialCardReader().split(_deck(plan).encode(), "deck.k") if c.title == "emc")
    assert dict(emc_card.values)["static_e"] == pytest.approx(FIT["emc.static_e"], rel=1e-6)


def test_register_from_approved_run_carries_fit_values_to_next_optimization(tmp_path, lib_root):
    """데모 실행(굽힘 emc.static_e → 충격 emc.dynamic_e) 승인·내보내기 → 등록 → 다른 프로젝트 PKG에 적용하면 정적·동적 E가
    모두 승인 결과 값이다(다음 최적화 출발점)."""
    from tests.fixtures.approval_helpers import decision
    fx = make_project(tmp_path / "p", budgets=(6, 4))
    app = fx.app()
    rid = submit_and_run(app, fx.recipe_path)
    svc = app.approval_service
    svc.record(rid, decision(app, rid, "approved", fx.clock))
    app.publish_service.publish(rid)
    card = svc.approved_card(rid)
    approved = json.loads((fx.root / "runs" / rid / "publish" / "approved_material.json").read_bytes())
    params = dict(card.fit_values)
    assert params and params["emc.static_e"] != params["emc.dynamic_e"]
    assert params == {k: v for k, v in approved["parameters"]["values"]}             # 같은 결정의 승인 물성
    entries = {e.source_mid: e for e in app.material_cards.register_approved(card.data, rid, params)}
    emc = entries[2]
    assert (emc.kind, emc.mode) == ("value", "auto")
    assert dict(emc.fit_values)["static_e"] == params["emc.static_e"]
    assert dict(emc.fit_values)["dynamic_e"] == params["emc.dynamic_e"]
    assert dict(emc.values)["static_e"] == pytest.approx(params["emc.dynamic_e"], rel=1e-6)   # 카드 E = 동적 E
    other = make_project(tmp_path / "q", n_cases=1, budgets=(4, 3), validation=False)
    ps = other.app().project_service
    m = ps.apply_material_card("emc", emc.card_id)
    assert m.baseline.get("emc.static_e") == params["emc.static_e"]
    assert m.baseline.get("emc.dynamic_e") == params["emc.dynamic_e"]
    # 승인 물성 파일이 없거나 다른 결정이면 fit_values 없이(카드 값만) 등록된다
    ap = fx.root / "runs" / rid / "publish" / "approved_material.json"
    orig = ap.read_bytes()
    ap.write_bytes(orig + b" ")
    assert svc.approved_card(rid).fit_values == () and svc.approved_card(rid).data == card.data
    ap.write_bytes(orig)
