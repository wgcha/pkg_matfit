"""단계 18 원본 재료카드의 덱 기록: MID·곡선·표 ID만 바꾸고 나머지는 원본 그대로(계약 stage18 §5, §7-6).

굽힘 덱(LsDynaDeckBuilder)과 CHIT 덱(rig_fixed.k 포함) 모두에서 곡선·표 ID가 덱 전체에서 유일한지 본다. 합성 카드만."""
from __future__ import annotations

import dataclasses

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.material_cards import raw_curve_id
from ap_pkg_matfit.domain.materials import MaterialState, ParameterSet, RawMaterialCard, with_raw_cards
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import fields, read_rig
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.raw_cards import check_curve_ids, curve_ids
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.lsdyna_cases import card_ctx, small_case
from tests.fixtures.material_card_files import CURVE_E, JH1_H, LOGI_M, ORTHO_G, TABLE_F, card_024, curve
from tests.unit.test_lsdyna_chit_deck import _case as chit_case
from tests.unit.test_lsdyna_chit_deck import _recipe as chit_recipe
from tests.unit.test_lsdyna_chit_deck import _snapshot as chit_snapshot

DIE_ONLY = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5}


def raw(text: str, material: str = "emc", name: str = "합성카드") -> RawMaterialCard:
    (p,) = LsDynaMaterialCardReader().split(text.encode("utf-8"), "card.k")
    assert p.status == "raw", p.reasons
    sha = sha256_bytes(p.text.encode("utf-8"))
    return RawMaterialCard(material, "mc-" + sha[:12], sha, p.base_keyword, p.text, p.curves, p.hint, name)


def _with_raw(case, card: RawMaterialCard):
    state = PlasticErosion().resolve(ParameterSet.of(DIE_ONLY), ((card.material, "card"),))
    return dataclasses.replace(case, material=with_raw_cards(state, (card,)))


def _bend(tmp_path, card: RawMaterialCard):
    files = LocalProjectFiles(tmp_path)
    case = _with_raw(small_case(), card)
    deck = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request,
                                                                  WorkspaceRef("d"))
    return case, (tmp_path / "d" / "material.k").read_text(encoding="utf-8"), deck


def _mat_lines(material_k: str, card_id: str) -> list[str]:
    lines = material_k.splitlines()
    i = next(i for i, ln in enumerate(lines) if ln.startswith(f"$# matfit raw card {card_id}"))
    return lines[i + 1:]


def test_bending_fixed_format_curve_card(tmp_path):
    card = raw(CURVE_E)
    _, text, _ = _bend(tmp_path, card)
    out = _mat_lines(text, card.card_id)
    src = CURVE_E.splitlines()
    new = raw_curve_id(2, 1)
    assert new == 8_100_201
    assert out[0] == "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE" and out[1] == "emc"     # 제목 = 접두어 + 재료 키
    assert out[2] == f"{2:>10}" + src[2][10:]                                         # MID만 바뀜(고정폭)
    assert out[3] == src[3][:20] + f"{new:>10}" + src[3][30:]                         # LCSS
    assert out[4:6] == src[4:6]
    assert out[6:9] == src[6:9] and out[9] == f"{new:>10}" + src[9][10:]              # 곡선 ID, 주석 보존
    assert out[10:13] == src[10:13]
    assert "$# matfit raw card " + card.card_id + " 합성카드 (원본 MID 105)" in text
    assert all(len(ln.encode("utf-8")) <= 80 for ln in text.splitlines())


def test_bending_comma_format_table_card(tmp_path):
    card = raw(TABLE_F)
    _, text, _ = _bend(tmp_path, card)
    out = _mat_lines(text, card.card_id)
    t, c1, c2 = (raw_curve_id(2, j) for j in (1, 2, 3))
    assert out[0] == "*MAT_PIECEWISE_LINEAR_PLASTICITY" and out[1] == "$ comma format card"   # 제목 없는 키워드
    assert out[2] == "2,2.8e-9,72000.0,0.33,0.0,0.0,0.0,0.0"
    assert out[3] == f"0.0,0.0,{t},0,0.0"
    assert out[6] == f"{t:>10}       1.0       0.0"
    assert out[8] == f"               0.001{c1:>20}" and out[9] == f"               100.0{c2:>20}"
    assert out[11] == f"{c1:>10}         0       1.0       1.0       0.0       0.0         0"
    assert out[15] == f"{c2},0,1.0,1.0,0.0,0.0,0" and out[16:] == ["0.0,260.0", "1.0,390.0"]
    ids = curve_ids(text.encode("utf-8"))
    assert sorted(ids) == [t, c1, c2]


def test_bending_reread_mid_and_unique_ids(tmp_path):
    card = raw(TABLE_F)
    case, text, deck = _bend(tmp_path, card)
    assert sorted(m.mid for m in read_rig(text.encode("utf-8"), "material.k").model.materials) == [1, 2]
    model = (tmp_path / deck.includes[0].path).read_bytes()
    assert not set(curve_ids(model)) & set(curve_ids(text.encode("utf-8")))
    # 같은 MID의 파라미터 재료와 원본 카드가 같이 오면 거부(with_raw_cards)
    with pytest.raises(MatfitError):
        with_raw_cards(PlasticErosion().resolve(ParameterSet.of({**DIE_ONLY, "emc.rho": 2e-9, "emc.nu": 0.3,
                                                                 "emc.static_e": 2e4})), (card,))


def test_jh1_title_rules_and_hm_comments_dropped(tmp_path):
    card = raw(JH1_H, name="Synthetic_JH1")
    _, text, _ = _bend(tmp_path, card)
    out = _mat_lines(text, card.card_id)
    assert out[0] == "*MAT_JOHNSON_HOLMQUIST_JH1"                  # _TITLE 없음 → 제목 줄을 만들지 않는다
    assert not any(ln.startswith(("$HMNAME", "$HWCOLOR")) for ln in out)
    body = [ln for ln in out if not ln.startswith("$")]
    src = [ln for ln in JH1_H.splitlines()[1:] if not ln.startswith("$")]
    assert body[1] == f"{2:>10}" + src[0][10:]                     # 7자리 MID + 붙은 RHO → MID만 바뀜
    assert body[2:] == src[1:]                                     # 빈 칸·잘린 끝 줄 그대로
    model = read_rig(text.encode("utf-8"), "material.k").model
    assert {m.mid for m in model.materials} >= {1, 2}


def test_curve_free_card_and_old_decks_unchanged(tmp_path):
    card = raw(ORTHO_G)
    _, text, _ = _bend(tmp_path, card)
    assert "*MAT_ORTHOTROPIC_ELASTIC" in text and curve_ids(text.encode("utf-8")) == []
    # 원본 카드가 없으면 인코더 출력이 예전과 같다
    st = PlasticErosion().resolve(ParameterSet.of(DIE_ONLY))
    a = Mat024ErosionEncoder().encode(st, card_ctx(mid_map=(("die", 1),)))
    b = Mat024ErosionEncoder().encode(dataclasses.replace(st, raw_cards=()), card_ctx(mid_map=(("die", 1),)))
    assert a == b and "matfit raw card" not in a.text


def test_log_interpolation_and_lcf_curves_renumbered_in_bend_deck(tmp_path):
    """024 변형(_LOG_INTERPOLATION)의 LCSS와 024 LCF 칸도 새 곡선 ID로 바뀐다(굽힘 model.k 곡선과 묶이지 않는다)."""
    card = raw(LOGI_M + CURVE_E[CURVE_E.index("*DEFINE_CURVE_TITLE"):])
    _, text, _ = _bend(tmp_path / "logi", card)
    out = _mat_lines(text, card.card_id)
    new = raw_curve_id(2, 1)
    assert out[0] == "*MAT_PIECEWISE_LINEAR_PLASTICITY_LOG_INTERPOLATION_TITLE"
    assert fields(out[3].encode(), 10)[2] == str(new)
    assert curve_ids(text.encode()) == [new]
    lcf = raw(card_024(207, card2="       0.0       0.0      9001         0       0.0      9002")
              + curve(9001) + curve(9002))
    _, text, _ = _bend(tmp_path / "lcf", lcf)
    out = _mat_lines(text, lcf.card_id)
    assert fields(out[3].encode(), 10)[2:6] == [str(new), "0", "0.0", str(new + 1)]
    assert curve_ids(text.encode()) == [new, new + 1]


def test_raw_curve_id_over_int32_rejected_in_encoder():
    """CHIT MID 기저가 크면(예: 30_000_001) 새 곡선 ID가 int32를 넘는다 → CARD_INVALID(10자 칸에는 들어가도 쓰지 않는다)."""
    card = raw(CURVE_E)
    state = with_raw_cards(PlasticErosion().resolve(ParameterSet.of(DIE_ONLY), (("emc", "card"),)), (card,))
    ok = Mat024ErosionEncoder().encode(state, card_ctx(mid_map=(("die", 9_000_001), ("emc", 9_000_002)),
                                                       mid_range=(9_000_001, 9_000_100)))
    assert curve_ids(ok.text.encode()) == [raw_curve_id(9_000_002, 1)] == [908_100_201]
    with pytest.raises(MatfitError) as e:
        Mat024ErosionEncoder().encode(state, card_ctx(mid_map=(("die", 30_000_001), ("emc", 30_000_002)),
                                                      mid_range=(30_000_001, 30_000_100)))
    assert e.value.code is ErrorCode.CARD_INVALID and "2147483647" in str(e.value)


def test_curve_id_collisions_rejected():
    mine = f"*DEFINE_CURVE\n{8_100_201:>10}\n0.0,1.0\n*DEFINE_CURVE\n{8_100_202:>10}\n0.0,1.0\n".encode()
    check_curve_ids(mine, (("model.k", b"*DEFINE_CURVE\n         1\n0.0,1.0\n"),))
    with pytest.raises(MatfitError) as e:
        check_curve_ids(mine, (("rig_fixed.k", f"*DEFINE_CURVE_TITLE\nx\n{8_100_202:>10}\n".encode()),))
    assert e.value.code is ErrorCode.CARD_INVALID and "rig_fixed.k" in str(e.value)
    with pytest.raises(MatfitError):
        check_curve_ids(mine + f"*DEFINE_TABLE\n{8_100_201:>10}\n".encode(), ())


def test_card_text_inconsistency_rejected(tmp_path):
    card = raw(CURVE_E)
    bad = dataclasses.replace(card, curves=(2001, 2002))
    with pytest.raises(MatfitError) as e:
        _bend(tmp_path, bad)
    assert e.value.code is ErrorCode.CARD_INVALID


# ---------------------------------------------------------------- CHIT 덱(rig .k 포함)

@pytest.fixture(scope="module")
def rb():
    return chit_recipe()


def test_chit_deck_with_raw_card(tmp_path, rb):
    files = chit_snapshot(tmp_path, rb)
    case = chit_case(rb)
    mids = dict(case.card_context.mid_map)
    card = raw(TABLE_F)
    case = _with_raw(case, card)
    deck = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request,
                                                                  WorkspaceRef("d"))
    text = (tmp_path / "d" / "material.k").read_bytes()
    t = raw_curve_id(mids["emc"], 1)
    assert sorted(curve_ids(text)) == [t, t + 1, t + 2]
    assert f"{mids['emc']},2.8e-9,72000.0".encode() in text
    others = [(tmp_path / r.path).read_bytes() for r in deck.includes[:3]]
    for o in others:
        assert not set(curve_ids(o)) & set(curve_ids(text))


def test_chit_deck_collision_with_rig_rejected(tmp_path, rb, monkeypatch):
    """rig_fixed.k가 같은 곡선 ID를 쓰면 CARD_INVALID(덱 전체 유일)."""
    case = chit_case(rb)
    mids = dict(case.card_context.mid_map)
    t = raw_curve_id(mids["emc"], 1)
    rig = rb.rig_fixed.replace(b"*END", f"*DEFINE_CURVE\n{t:>10}\n0.0,1.0\n*END".encode(), 1)
    if rig == rb.rig_fixed:
        rig = rb.rig_fixed + f"*DEFINE_CURVE\n{t:>10}\n0.0,1.0\n".encode()
    bundle = dataclasses.replace(rb, rig_fixed=rig,
                                 recipe=dataclasses.replace(rb.recipe, rig_fixed_sha256=sha256_bytes(rig)))
    files = chit_snapshot(tmp_path, bundle)
    case = _with_raw(chit_case(bundle), raw(TABLE_F))
    with pytest.raises(MatfitError) as e:
        LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(case, case.setup.output_request, WorkspaceRef("d"))
    assert e.value.code is ErrorCode.CARD_INVALID and "rig_fixed.k" in str(e.value)


def test_material_state_json_unchanged_without_raw_cards():
    from ap_pkg_matfit.domain.hashing import canonical_json

    st = PlasticErosion().resolve(ParameterSet.of(DIE_ONLY))
    assert b"raw_cards" not in canonical_json(st)
    assert isinstance(st, MaterialState) and st.raw_cards == ()
