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
