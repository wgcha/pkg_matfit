"""단계 18 재료카드 가져오기: `.k` 분해·판정(계약 stage18 §2, §7-1·2). 합성 카드만 쓴다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.material_cards import (
    MaterialCardLink, check_card_id, check_card_name, effective_material_modes, raw_curve_id, safe_card_name,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, material_modes, validate_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader, normalize_lines
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import fields
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.material_card_files import (
    CURVE_E, DROPPED_MIDS, JH1_H, LOGI_M, ORTHO_G, RAW_MIDS, REJECTED_MIDS, UNKNOWN_CLAIMED_N, VALUE_MIDS, card_024,
    curve, dropped_fields_file, library_file,
)


def _split(text: str) -> dict[int, object]:
    return {c.source_mid: c for c in LsDynaMaterialCardReader().split(text.encode("utf-8"), "lib.k")}


@pytest.fixture(scope="module")
def cards():
    return _split(library_file())


def test_library_file_judgements(cards):
    assert sorted(cards) == sorted(VALUE_MIDS + RAW_MIDS + REJECTED_MIDS)
    assert {m: cards[m].status for m in VALUE_MIDS} == dict.fromkeys(VALUE_MIDS, "value")
    assert {m: cards[m].status for m in RAW_MIDS} == dict.fromkeys(RAW_MIDS, "raw")
    assert {m: cards[m].status for m in REJECTED_MIDS} == dict.fromkeys(REJECTED_MIDS, "rejected")


def test_value_cards_modes_values_and_bundles(cards):
    a, b, c, d = (cards[m] for m in VALUE_MIDS)
    assert (a.mode, dict(a.values)) == ("elastic", {"rho": 7.8e-9, "static_e": 210000.0, "nu": 0.3})
    assert b.mode == "plastic" and dict(b.values)["sigma_y"] == 250.0 and dict(b.values)["etan"] == 1000.0
    assert c.mode == "plastic_erosion" and c.bundle == ("*MAT_ADD_EROSION",)
    assert dict(c.values)["tens_strain"] == 0.05 and dict(c.values)["comp_strain"] == pytest.approx(0.08)
    # 자체 경화식: matfit-hr 계수로 되돌리고 LCSS 곡선을 묶는다
    assert d.mode == "plastic" and dict(d.values)["swift_k"] == 520.0 and "sigma_y" not in dict(d.values)
    assert d.curves == (8_000_104,) and d.bundle == ("*DEFINE_CURVE 8000104",)
    assert "*MAT_ADD_EROSION" in c.text and c.text.index("*MAT_PIECEWISE") < c.text.index("*MAT_ADD_EROSION")
    for x in (a, b, c, d):
        assert x.reasons == () and x.text.endswith("\n") and "*KEYWORD" not in x.text and "*END" not in x.text
        # 값 카드는 재료 모델이 그대로 받는다
        PlasticErosion().resolve(ParameterSet.of({f"m.{k}": v for k, v in x.values}), (("m", x.mode),))


def test_raw_cards_curves_tables_and_hints(cards):
    e, f, g, h = (cards[m] for m in RAW_MIDS)
    assert e.curves == (2001,) and e.bundle == ("*DEFINE_CURVE_TITLE 2001",) and "LCSS" in e.reasons[0]
    assert f.curves == (3001, 3101, 3102) and f.title == ""
    assert f.bundle == ("*DEFINE_TABLE 3001", "*DEFINE_CURVE 3101", "*DEFINE_CURVE 3102")
    assert f.text.index("*DEFINE_TABLE") < f.text.index("3101         0")
    assert g.curves == () and dict(g.hint) == {"ro": 1.9e-9, "e": 24000.0, "pr": 0.12}
    assert e.mode is None and e.values == ()


def test_jh1_issue75_format(cards):
    """이슈 #75 구조: 제목 없음 → $HMNAME 이름, 7자리 MID 뒤 RHO가 붙은 줄, 빈 칸, 잘린 끝 줄."""
    h = cards[7001234]
    assert (h.status, h.keyword, h.base_keyword, h.title) == (
        "raw", "*MAT_JOHNSON_HOLMQUIST_JH1", "*MAT_JOHNSON_HOLMQUIST_JH1", "Synthetic_JH1")
    hint = dict(h.hint)
    g, k = 50000.0, 90000.0
    assert hint["ro"] == 3.1e-9
    assert hint["e"] == pytest.approx(9 * k * g / (3 * k + g))
    assert hint["pr"] == pytest.approx((3 * k - 2 * g) / (2 * (3 * k + g)))
    assert h.text == JH1_H + "\n"          # 주석 보존, 끝 줄바꿈만 더함
    first = h.text.splitlines()[4]
    assert fields(first.encode(), 10)[:2] == ["7001234", "3.1000E-09"]   # 칸 사이 공백 없음


def test_rejected_reasons(cards):
    why = {m: cards[m].reasons[0] for m in REJECTED_MIDS}
    assert "강체" in why[109]
    assert "참조 곡선·표가 파일에 없음" in why[110] and "4001" in why[110]
    assert "곡선 칸 위치를 모르는 키워드" in why[111] and "5001" in why[111]
    assert "긴 형식" in why[112]
    assert all(cards[m].text == "" and cards[m].values == () for m in REJECTED_MIDS)


def test_dropped_fields_downgrade_to_raw_with_field_names():
    got = _split(dropped_fields_file())
    assert {m: c.status for m, c in got.items()} == dict.fromkeys(DROPPED_MIDS, "raw")
    assert "FAIL" in got[201].reasons[0]
    assert "LCSR" in got[202].reasons[0] and got[202].curves == (9001,)
    assert "C, P" in got[203].reasons[0]
    assert "DA" in got[204].reasons[0]
    assert got[205].reasons == ("읽기 도구가 버리는 칸 값 있음: VP",)
    assert got[206].reasons == ("읽기 도구가 버리는 칸 값 있음: EPS1, EPS2, ES1, ES2",)
    assert all(got[m].values == () and got[m].mode is None for m in DROPPED_MIDS)


def test_unknown_keyword_without_curves_is_raw_assumed():
    text = "*MAT_PLASTIC_KINEMATIC\n       301   7.8e-09  210000.0       0.3     200.0\n"
    c = _split(text)[301]
    assert c.status == "raw" and c.reasons == ("곡선 참조 없음으로 가정",)
    assert dict(c.hint) == {"ro": 7.8e-9, "e": 210000.0, "pr": 0.3}


def test_unknown_keyword_rejected_when_file_has_curves_or_include():
    """곡선 칸 위치를 모르는 키워드: 파일에 곡선·표·INCLUDE가 하나라도 있으면 거부. 예전에는 다른 재료가 차지한
    곡선(또는 INCLUDE 속 곡선)을 참조해도 "곡선 참조 없음으로 가정"으로 받아 덱의 다른 곡선(굽힘 model.k 곡선 1 등)에
    묶였다."""
    got = _split(CURVE_E + UNKNOWN_CLAIMED_N)
    assert got[105].status == "raw" and got[105].curves == (2001,)
    n = got[113]
    assert n.status == "rejected" and n.text == ""
    assert "곡선 칸 위치를 모르는 키워드 + 파일에 곡선/INCLUDE 있음" in n.reasons[0] and "2001" in n.reasons[0]
    # 곡선 없이 INCLUDE만 있어도 거부(INCLUDE 속 곡선을 참조할 수 있다)
    kin = "*MAT_PLASTIC_KINEMATIC\n       301   7.8e-09  210000.0       0.3     200.0\n"
    inc = _split("*KEYWORD\n*INCLUDE\nshared_curves.k\n" + kin)[301]
    assert inc.status == "rejected" and "*INCLUDE" in inc.reasons[0]
    # 아무도 쓰지 않는 표만 있어도 거부
    table = "*DEFINE_TABLE\n      3001\n               0.001                3101\n"
    assert _split(kin + table + curve(3101))[301].status == "rejected"
    # 곡선 칸 위치를 아는 키워드(JH1·MAT_002)는 곡선이 있는 파일에서도 그대로 원본
    both = _split(CURVE_E + JH1_H + "\n" + ORTHO_G)
    assert both[7001234].status == "raw" and both[107].status == "raw"


def test_mat024_log_interpolation_uses_024_curve_fields():
    """`_LOG_INTERPOLATION` 변형은 024와 카드 1·2 배치가 같다: LCSS 곡선을 묶는다(다른 재료와 같은 곡선이어도)."""
    got = _split(CURVE_E + LOGI_M)
    c = got[114]
    assert (c.status, c.base_keyword) == ("raw", "*MAT_PIECEWISE_LINEAR_PLASTICITY_LOG_INTERPOLATION")
    assert c.curves == (2001,) and c.bundle == ("*DEFINE_CURVE_TITLE 2001",) and "*DEFINE_CURVE_TITLE" in c.text
    assert dict(c.hint) == {"ro": 7.9e-9, "e": 200000.0, "pr": 0.3}
    assert got[105].curves == (2001,)                                  # 원래 재료도 같은 곡선을 묶는다
    num = _split(card_024(115, card2="       0.0       0.0      2002         0       0.0",
                          keyword="*MAT_024_LOG_INTERPOLATION") + curve(2002))[115]
    assert (num.status, num.curves) == ("raw", (2002,))
    # 곡선이 파일에 없으면 거부(모르는 키워드처럼 '가정'하지 않는다)
    assert "참조 곡선·표가 파일에 없음" in _split(LOGI_M)[114].reasons[0]


def test_mat024_lcf_field_is_a_curve_reference():
    """024 카드 2의 6번째 칸(LCF, 파손 변형률 곡선·표)도 곡선 칸이다: 묶어서 덱에서 ID를 바꾼다."""
    c = _split(card_024(207, card2="       0.0       0.0         0         0       0.0      9002") + curve(9002))[207]
    assert (c.status, c.curves, c.bundle) == ("raw", (9002,), ("*DEFINE_CURVE 9002",))
    missing = _split(card_024(208, card2="       0.0       0.0         0         0       0.0      9003"))[208]
    assert missing.status == "rejected" and "9003" in missing.reasons[0]


def test_mat002_coordinate_system_aopt_rejected():
    """*MAT_002 AOPT < 0 = 좌표계 ID 참조(카드에 묶지 않아 덱에서 끊어진다) → 거부."""
    neg = ORTHO_G.replace("    4000.0       0.0\n", "    4000.0      -3.0\n", 1)
    assert neg != ORTHO_G
    c = _split(neg)[107]
    assert c.status == "rejected" and "AOPT" in c.reasons[0] and "-3" in c.reasons[0]
    comma = "*MAT_002\n108,1.9e-9,24000.0,24000.0,10000.0,0.12,0.3,0.3\n5000.0,4000.0,4000.0,-1\n" \
            "0.0,0.0,0.0,1.0,0.0,0.0\n0.0,0.0,0.0,0.0,1.0,0.0\n"
    assert _split(comma)[108].status == "rejected"
    ok = _split(comma.replace(",-1\n", ",2.0\n"))[108]
    assert ok.status == "raw"
    assert _split(ORTHO_G)[107].status == "raw"


def test_more_rejections():
    orphan = _split("*MAT_ADD_EROSION\n       401       0.0       0.0      -0.1\n")[401]
    assert orphan.status == "rejected" and "단독" in orphan.reasons[0]
    bad_num = _split("*MAT_ELASTIC\n       402   7.8e-09     abcde       0.3\n")[402]
    assert bad_num.status == "rejected" and "숫자 읽기 실패" in bad_num.reasons[0]
    param = _split("*PARAMETER\nR ee      210000.0\n*MAT_ELASTIC\n       403   7.8e-09    &ee         0.3\n")[403]
    assert param.status == "rejected" and "파라미터 참조" in param.reasons[0]
    card3 = _split("*MAT_ELASTIC\n       404   7.8e-09  210000.0       0.3\n*MAT_ADD_EROSION\n"
                   "       404\n\n       1.0\n")[404]
    assert card3.status == "rejected" and "3번째 카드" in card3.reasons[0]
    long_kw = _split("*KEYWORD long=Y\n*MAT_ELASTIC\n       405   7.8e-09  210000.0       0.3\n")[405]
    assert long_kw.status == "rejected" and "긴 형식" in long_kw.reasons[0]
    # 탄성 + 값 있는 침식은 단계 27부터 값 카드(mode auto, 최적화기가 같은 덱을 쓰는 층 모드)
    el = _split("*MAT_ELASTIC\n       406   7.8e-09  210000.0       0.3\n*MAT_ADD_EROSION\n"
                "       406       0.0       0.0       0.0\n       0.0       0.0       0.0       0.1\n")[406]
    assert (el.status, el.mode, el.reasons) == ("value", "auto", ())
    assert dict(el.values) == {"rho": 7.8e-9, "static_e": 210000.0, "nu": 0.3, "tens_strain": 0.1}


def test_comma_format_value_card_round_trip_precision():
    """쉼표 형식 값 카드: 인코더(유효숫자 7자리)로 다시 쓸 때 값이 바뀌면 원본으로 내린다."""
    ok = _split("*MAT_ELASTIC\n501,7.8e-9,210000.0,0.3\n")[501]
    assert ok.status == "value"
    lossy = _split("*MAT_ELASTIC\n502,7.8e-9,210000.123456789,0.3\n")[502]
    assert lossy.status == "raw" and "왕복 검사 불일치" in lossy.reasons[0] and "static_e" in lossy.reasons[0]


def test_crlf_and_lf_normalize_to_same_text():
    lf = library_file()
    crlf = lf.replace("\n", "\r\n")
    a, b = _split(lf), _split(crlf)
    assert {m: c.text for m, c in a.items()} == {m: c.text for m, c in b.items()}
    assert normalize_lines(b"a  \r\nb\r\n") == ["a", "b"]


# ---------------------------------------------------------------- domain 도우미

def test_card_id_and_name_rules():
    assert check_card_id("mc-0123456789ab") == "mc-0123456789ab"
    for bad in ("../mc-0123456789ab", "mc-0123456789AB", "mc-0123/56789ab", "mc-..23456789ab", ""):
        with pytest.raises(MatfitError):
            check_card_id(bad)
    assert check_card_name("  강판 A  ") == "강판 A"
    for bad in ("", "a/b", "a\\b", "..", "x..y", "a\nb", "x" * 81):
        with pytest.raises(MatfitError):
            check_card_name(bad)
    assert safe_card_name("a/b..c", "f") == "a_b_c" and safe_card_name("", "fallback") == "fallback"
    assert raw_curve_id(7, 1) == 8_100_701
    with pytest.raises(MatfitError):
        raw_curve_id(7, 100)
    # 절대 경로·드라이브 문자·UNC
    for bad in ("/etc/x", "C:\\x", "\\\\server\\share", "C:mc-0123456789ab", "c:", "mc-0123456789ab:x"):
        with pytest.raises(MatfitError):
            check_card_id(bad)
    for bad in ("/etc/x", "C:\\x", "\\\\server\\share", "C:x", "c:", "Z:/x"):
        with pytest.raises(MatfitError):
            check_card_name(bad)
    assert check_card_name("강판: A형") == "강판: A형"                                  # 드라이브 문자 접두만 금지
    assert safe_card_name("C:x", "f") == "C_x" and safe_card_name("/etc/x", "f") == "_etc_x"
    check_card_name(safe_card_name("C:x", "f"))


def test_raw_curve_id_int32_limit():
    """새 곡선 ID = 8_100_000 + MID*100 + j는 int32(2_147_483_647)를 넘으면 CARD_INVALID. CHIT 기본 MID 기저
    (9_000_001)는 들어간다."""
    assert raw_curve_id(9_000_001, 1) == 908_100_101
    assert raw_curve_id(9_000_100, 99) == 908_110_099
    assert raw_curve_id(21_393_836, 47) == 2_147_483_647
    for mid, j in ((21_393_836, 48), (30_000_000, 1), (9_999_999_999, 1)):
        with pytest.raises(MatfitError) as e:
            raw_curve_id(mid, j)
        assert e.value.code is ErrorCode.CARD_INVALID and "2147483647" in str(e.value)


def test_effective_material_modes_and_layer_rule():
    pkg = PackageSpec("p", 10.0, 2.0, (Layer("die", 0.2, "die", material_model="plastic_erosion"),
                                       Layer("emc", 0.3, "emc"), Layer("pcb", 0.3, "pcb")))
    assert effective_material_modes(pkg) == material_modes(pkg)
    links = (MaterialCardLink("die", "mc-0123456789ab", "s", "value", "plastic"),
             MaterialCardLink("emc", "mc-0123456789ac", "s", "raw", "card"),
             MaterialCardLink("other", "mc-0123456789ad", "s", "raw", "card"))
    assert effective_material_modes(pkg, links) == (("die", "plastic"), ("emc", "card"))
    # "card"는 층 입력값으로 받지 않는다
    bad = PackageSpec("p", 10.0, 2.0, (Layer("die", 0.2, "die", material_model="card"),))  # type: ignore[arg-type]
    assert any("material_model" in i.path for i in validate_package(bad))
    with pytest.raises(MatfitError):
        material_modes(bad)


def test_resolve_skips_card_mode_materials():
    vals = ParameterSet.of({"die.rho": 2.3e-9, "die.nu": 0.28, "die.static_e": 1.3e5, "emc.junk": 1.0})
    st = PlasticErosion().resolve(vals, (("emc", "card"),))
    assert [m.material for m in st.materials] == ["die"]
