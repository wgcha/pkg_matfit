"""단계 18 재료카드 시험용 합성 `.k`(값은 모두 지어낸 것 — 사내 값·이슈 #75 값을 쓰지 않는다, 구조만 따라 함)."""
from __future__ import annotations

from ap_pkg_matfit.application.ports import CardContext
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

Z8 = "       0.0" * 8

ELASTIC_A = """*MAT_ELASTIC_TITLE
elastic_a
$#     mid        ro         e        pr        da        db         k
       101   7.8e-09  210000.0       0.3       0.0       0.0       0.0
"""

BILINEAR_B = f"""*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE
bilinear_b
$#     mid        ro         e        pr      sigy      etan      fail      tdel
       102   2.7e-09   70000.0      0.33     250.0    1000.0       0.0       0.0
$#       c         p      lcss      lcsr        vp
       0.0       0.0         0         0       0.0
{Z8}
{Z8}
"""

ERODING_C = f"""*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE
eroding_c
       103   2.0e-09   15000.0       0.3      40.0     200.0
       0.0       0.0         0         0       0.0
{Z8}
{Z8}
*MAT_ADD_EROSION
$#     mid      excl    mxpres     mneps    effeps    voleps    numfip       ncs
       103       0.0       0.0     -0.08       0.0       0.0       1.0       1.0
$#  mnpres     sigp1     sigvm     mxeps     epssh     sigth   impulse    failtm
       0.0       0.0       0.0      0.05       0.0       0.0       0.0       0.0
"""

# 원본: 024 LCSS → 곡선(제목 있는 곡선, 묶음에 들어간다)
CURVE_E = f"""*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE
curve_e
       105   7.9e-09  200000.0       0.3     300.0       0.0
       0.0       0.0      2001         0       0.0
{Z8}
{Z8}
*DEFINE_CURVE_TITLE
hardening of curve_e
$#    lcid      sidr       sfa       sfo      offa      offo    dattyp
      2001         0       1.0       1.0       0.0       0.0         0
$#                a1                  o1
                 0.0               300.0
                 0.1               380.0
                 1.0               450.0
"""

# 원본: 024(쉼표 형식) LCSS → 표 + 곡선 2개
TABLE_F = """*MAT_PIECEWISE_LINEAR_PLASTICITY
$ comma format card
106,2.8e-9,72000.0,0.33,0.0,0.0,0.0,0.0
0.0,0.0,3001,0,0.0
*DEFINE_TABLE
$#    tbid       sfa      offa
      3001       1.0       0.0
$#             value                lcid
               0.001                3101
               100.0                3102
*DEFINE_CURVE
      3101         0       1.0       1.0       0.0       0.0         0
                 0.0               200.0
                 1.0               300.0
*DEFINE_CURVE
3102,0,1.0,1.0,0.0,0.0,0
0.0,260.0
1.0,390.0
"""

ORTHO_G = """*MAT_ORTHOTROPIC_ELASTIC_TITLE
ortho_g
$#     mid        ro        ea        eb        ec      prba      prca      prcb
       107   1.9e-09   24000.0   24000.0   10000.0      0.12      0.30      0.30
$#     gab       gbc       gca      aopt         g      sigf
    5000.0    4000.0    4000.0       0.0
$#      xp        yp        zp        a1        a2        a3      macf
       0.0       0.0       0.0       1.0       0.0       0.0
$#      v1        v2        v3        d1        d2        d3      beta      ref
       0.0       0.0       0.0       0.0       1.0       0.0       0.0
"""

# 이슈 #75 형식(구조만): 제목 없음, $HMNAME/$HWCOLOR, 7자리 MID 뒤에 RHO가 붙음, 빈 칸, 잘린 끝 줄
JH1_H = """*MAT_JOHNSON_HOLMQUIST_JH1
$HMNAME MATERIAL   7001234Synthetic_JH1
$HWCOLOR MATERIAL   7001234      12
$      MID       RHO         G        P1        S1        P2        S2         C
   70012343.1000E-09   50000.0    -100.0     300.0      40.0    1200.0       0.0
$     EPSI         T               ALPHA     SFMAX      BETA       DP1
       0.0     150.0                 1.0       8.0              2000.0
$   EPFMIN    EPFMAX        K1        K2        K3        FS      FDAM
       0.2       0.2   90000.0"""

RIGID_I = """*MAT_RIGID_TITLE
rigid_i
       109   7.8e-09  210000.0       0.3
       1.0         7         7
"""

MISSING_J = f"""*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE
missing_j
       110   7.8e-09  210000.0       0.3     200.0       0.0
       0.0       0.0      4001         0       0.0
{Z8}
{Z8}
"""

UNKNOWN_K = """*MAT_PLASTIC_KINEMATIC_TITLE
unknown_k
       111   7.8e-09  210000.0       0.3     200.0    1000.0       0.0
       0.0       0.0       0.0
*DEFINE_CURVE
      5001         0       1.0       1.0       0.0       0.0         0
                 0.0                 1.0
                 1.0                 1.0
"""

LONG_L = """*MAT_ELASTIC_TITLE+
long_l
                 112             7.8e-09            210000.0                 0.3
"""


def hardening_card(mid: int = 104, name: str = "hr_d") -> str:
    """matfit 자체 경화식(Swift) 카드: 인코더로 만든다(`$# matfit-hr` 줄 + LCSS 곡선)."""
    params = ParameterSet.of({f"{name}.rho": 7.85e-9, f"{name}.nu": 0.3, f"{name}.static_e": 205000.0,
                              f"{name}.swift_k": 520.0, f"{name}.swift_e0": 0.012, f"{name}.swift_n": 0.21})
    state = PlasticErosion().resolve(params, ((name, "plastic"),), "static")
    text = Mat024ErosionEncoder().encode(state, CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, ((name, mid),))).text
    return text.split("\n", 1)[1]        # 머리 주석 줄 제외


def library_file() -> str:
    """시험 1: 한 파일에 value 4 · raw 4 · rejected 4."""
    return ("*KEYWORD\n$ synthetic material card library test\n" + ELASTIC_A + BILINEAR_B + ERODING_C
            + hardening_card() + CURVE_E + TABLE_F + ORTHO_G + RIGID_I + MISSING_J + UNKNOWN_K + LONG_L
            + JH1_H)


VALUE_MIDS = (101, 102, 103, 104)
RAW_MIDS = (105, 106, 107, 7001234)
REJECTED_MIDS = (109, 110, 111, 112)


def card_024(mid: int, card1: str = "     250.0    1000.0       0.0       0.0",
             card2: str = "       0.0       0.0         0         0       0.0", card3: str = Z8, card4: str = Z8,
             keyword: str = "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE") -> str:
    title = f"m{mid}\n" if keyword.endswith("_TITLE") else ""
    return (f"{keyword}\n{title}{mid:>10d}   2.7e-09   70000.0      0.33{card1}\n"
            f"{card2}\n{card3}\n{card4}\n")


def curve(lcid: int) -> str:
    return (f"*DEFINE_CURVE\n{lcid:>10d}         0       1.0       1.0       0.0       0.0         0\n"
            "                 0.0               200.0\n                 1.0               300.0\n")


def dropped_fields_file() -> str:
    """시험 2: 판독기가 버리는 칸이 있는 카드(원본으로 내려가야 한다)."""
    return ("*KEYWORD\n"
            + card_024(201, card1="     250.0    1000.0      0.15       0.0")                 # FAIL
            + card_024(202, card2="       0.0       0.0         0      9001       0.0")       # LCSR
            + "*DEFINE_CURVE\n      9001         0       1.0       1.0       0.0       0.0         0\n"
              "                 0.0                 1.0\n                 1.0                 2.0\n"
            + card_024(203, card2="      40.0       5.0         0         0       0.0")       # C, P
            + "*MAT_ELASTIC_TITLE\nm204\n       204   7.8e-09  210000.0       0.3       0.1       0.0       0.0\n"  # DA
            + card_024(205, card2="       0.0       0.0         0         0       1.0")       # VP
            + card_024(206, card3="      0.01       0.1" + "       0.0" * 6,                  # EPS1·EPS2
                       card4="     250.0     300.0" + "       0.0" * 6)                     # ES1·ES2
            + "*END\n")


DROPPED_MIDS = (201, 202, 203, 204, 205, 206)

# 024 변형(_LOG_INTERPOLATION): 곡선 칸 위치는 024와 같다 — CURVE_E의 곡선 2001을 같이 참조
LOGI_M = """*MAT_PIECEWISE_LINEAR_PLASTICITY_LOG_INTERPOLATION_TITLE
logi_m
       114   7.9e-09  200000.0       0.3     300.0       0.0
       0.0       0.0      2001         0       0.0
"""

# 곡선 칸 위치를 모르는 키워드(*MAT_123 흉내) — 다른 재료(CURVE_E)가 차지한 곡선 2001을 LCSS로 참조
UNKNOWN_CLAIMED_N = """*MAT_MODIFIED_PIECEWISE_LINEAR_PLASTICITY_TITLE
unknown_n
       113   7.9e-09  200000.0       0.3     300.0       0.0
       0.0       0.0      2001         0       0.0
"""
