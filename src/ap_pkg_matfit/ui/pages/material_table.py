"""시편 설계 탭 재료 물성 표(PKG·테이프 시편이 함께 쓴다): 재료 키마다 기준값(ρ·ν·E·σy·Etan·침식 키)을 보여 주고
고치게 한다.

- 행 = 패키지의 재료 키(층 표 또는 가져온 패키지 연결 재료), 모델 = 층 표의 재료 모델.
- 프로젝트 기준값이 있으면 그 값을, 없으면 기본값(재료 키 이름으로 고른 일반 물성)을 채워 보여 준다.
  기본값 칸은 기울임·흐린 글씨이고, [PKG 저장] 때 기준값으로 저장된다.
- 재료 모델에 안 쓰는 칸은 잠근다(탄성: σy 이후, 취성: 항복·파단변형률, 탄소성: 침식 키). 필수 칸이 비면 저장하지 않는다.
- 아래 탐색 범위 표: 탐색할 수 있는 계수(고정 물성 제외)마다 초기값·하한·상한. 초기값을 고치면 범위가 바로 따라
  바뀐다(자동: ×0.5~×2, Swift 몫 α ±0.3, 모델 한계로 자름). 하한·상한을 고치면 "사용자 지정"으로 고정되고,
  두 칸을 비우면 자동으로 돌아간다. [PKG 저장] 때 사용자 지정 범위만 저장된다(stage14).
- 절대 하한·상한(선택, 한쪽만 가능): 최적화기가 범위를 옮기거나 넓혀도 절대 넘지 않는 선(stage17). 비우면 모델 한계.
  자동 범위도 이 한계로 자른다. 초기값이나 사용자 지정 범위가 한계 밖이면 저장하지 않는다.
- 재료카드 열(단계 18 L2, 계약 stage18 §9.3): 재료 키 다음 칸 = "직접 입력" 또는 연결한 카드(이름 + 값/원본 칩 + 값을
  고쳤으면 "수정됨"). 칸을 누르면 `card_clicked`(창이 카드 고르기 창을 연다). [적용]은 표만 바꾸고(PKG 미저장) 저장 때
  `link_changes()`를 창이 프로젝트에 반영한다. 값 카드 = 행 값을 카드 값으로(카드에 없는 칸은 비움), 모델 = 카드 mode.
  원본 카드 = 값 칸 잠금("카드 원본 사용"), `values()`·탐색 범위에서 빠지고 범위 표에 회색 한 줄. 연결이 없으면 예전 그대로.
- 재료 분류(단계 22 K1 §5.7): 재료 키 다음 칸. 확정 = family 이름, 정확 별칭 제안 = 기울임 호박색 "제안: … — 확인
  필요", 없음 = 회색 "미분류". 칸을 두 번 누르면 group별 family 콤보(+ 미분류). [PKG 저장] 때 `families()`를 저장한다.
  기준값 칸 배경: 물리 타당성 주의 호박색, 비물리 빨강(툴팁 범위·한계·출처). 범위 표의 절대 하한·상한: 사용자 한계가
  없는 쪽에 카탈로그 한계가 있으면 회색 기울임 값(입력하면 사용자 한계, 지우면 카탈로그로 돌아감). 표 아래 상온 줄.
- [재료 추천](단계 22 K2 §6.7, 볼층 등가 재료가 있으면 옆에 [볼 치수로 계산]도 보인다 — 계약 ball-layer §5): `propose_clicked` → 창이 재료 제안 창을 연다(저장 전 절대 한계
  `user_limits()`·지금 범위도 넘긴다). [적용]한 제안(`apply_plan`)은 표의 편집 상태에만 들어간다(기준값·지울 칸·사용자
  지정 범위 + 범위 출처, 자동으로 되돌릴 범위, 분류, 기억할 별칭 — 재료마다 마지막 적용이 이긴다). 저장은 [PKG 저장]이고,
  그때 창이 `pending_origins()`로 범위 출처를, `remember_pairs()`로 별칭을 쓴다(저장 안 하면 안 씀).
- 테이프 시편(단계 27 T2-1, `set_view("tape")`): 판(탄성)·테이프(점착 요소) 두 줄에 필요한 열만 보이고 저장 단추 이름은
  [시편 저장]이다. 기본값은 이름이 아니라 `set_rows(defaults=…)`로 받는다. 테이프 줄에는 재료카드를 쓸 수 없다. 좁은 화면에서
  값이 먼저 보이게 재료 종류·재료카드를 값 열 뒤에 두고, 줄마다 정해진 모델 열은 숨긴다(재료 이름의 말풍선에 보인다).
- 압축 시편(단계 29 C2, `set_view("compression")`): 시편 재료 한 줄(탄소성)의 ρ·ν·E·σy·Etan, 체크 칸으로 동적 E·속도 항 C·p·경화식
  열. 테이프 보기와 같은 틀(값 열 먼저, 위아래 배치, [시편 저장])이다. 속도 항 C·p(검사 글·[재료 추천]이 시작값을 넣으라는 곳)는
  PKG 보기에도 같은 묶음에 있다(가져온 모델 압축은 PKG 재료를 쓴다). 둘 중 하나만 넣으면 저장하지 않는다.
- 체크 칸으로 여닫는 열은 보기마다, 테이프 보기에서는 DCB·ENF와 듀폰 프레임마다 따로 기억한다. 프레임은 속도 값을 넣어야 하므로
  처음부터 열려 있다(단계 28 §10). 연 시편의 종류는 같은 창의 시편 편집기를 찾아 읽는다.
- [초기값 추정](단계 27c §6.3): 테이프 보기에서만 [재료 추천] 옆에 보인다. 처음 테이프 보기로 바꿀 때 같은 창의 시편 편집기를 찾아
  스스로 잇는다(`tape_estimate.TapeEstimator`). 추정할 수 없으면 꺼 두고 이유를 말풍선에 보인다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace

from typing import Any, Callable, NamedTuple

from PySide6.QtCore import QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QSplitter, QStyledItemDelegate, QStyleOptionViewItem, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, BALL_ONLY, ETA, ETA_DEFAULT, FILL
from ap_pkg_matfit.domain.cohesive import COH_REQUIRED, COHESIVE
from ap_pkg_matfit.domain.hardening import RATE_KEYS, law_from_params
from ap_pkg_matfit.domain.knowledge.catalog import LAYER_KO
from ap_pkg_matfit.domain.knowledge.plausibility import ROOM_TEMPERATURE_KO, Grade, model_hint
from ap_pkg_matfit.domain.material_modes import BRITTLE, FAILURE_PARAMS, MODE_KO, STRENGTH, mode_uses, unsearchable
from ap_pkg_matfit.domain.materials import ParameterSpec
from ap_pkg_matfit.domain.search_bounds import (SOURCE_KO, KeyBounds, Limit, auto_rule_text, check_bounds,
                                                key_bounds, model_lower)
from ap_pkg_matfit.application.dupont_fit import NORMAL, SHEAR, frame_side
from ap_pkg_matfit.application.material_card_library import values_match
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.ball_layer_dialog import effective_text
from ap_pkg_matfit.ui.pages.coupon_editor import CouponEditor
from ap_pkg_matfit.ui.pages.material_cards_page import CardInfo, set_chip, short_keyword

RHO_SCALE = 1.0e9          # t/mm³ ↔ g/cm³(표시)
# 탐색 범위 표 열
B_LO, B_HI, B_LIM_LO, B_LIM_HI, B_SRC = 2, 3, 4, 5, 6

# (파라미터, 머리글, 표시 배율). 순서 = 열 순서.
COLUMNS: tuple[tuple[str, str, float], ...] = (
    ("rho", "ρ [g/cm³]", RHO_SCALE), ("nu", "ν", 1.0), ("static_e", "E [MPa]", 1.0),
    # 볼층 등가(PKG 보기에서 그 모델을 쓰는 재료가 있을 때만 보인다)
    ("ball_fill", "채움 비율", 1.0), ("ball_eta", "두께 방향 효율 η", 1.0),
    ("sigma_y", "σy [MPa]", 1.0), ("etan", "Etan [MPa]", 1.0),
    ("tens_stress", "인장 파단응력 [MPa]", 1.0), ("tens_strain", "인장 파단변형률", 1.0),
    ("comp_pressure", "압축 파단압력 [MPa]", 1.0), ("comp_strain", "압축 파단변형률", 1.0),
    # 경화식·동적 계수(선택). 비우면 쓰지 않는다. [경화식·동적 계수 열] 체크로 숨길 수 있다. 속도 항 C·p(Cowper–Symonds,
    # 계약 stage29 §17)는 짝으로만 쓰고 충격으로 푼 *MAT_024에만 들어간다(비우면 카드 C·P는 0).
    ("dynamic_e", "동적 E [MPa]", 1.0), ("cs_c", "속도 항 C [1/s]", 1.0), ("cs_p", "속도 항 p", 1.0),
    ("swift_k", "Swift K [MPa]", 1.0), ("swift_e0", "Swift ε0", 1.0), ("swift_n", "Swift n", 1.0),
    ("hs_sat", "HS σs [MPa]", 1.0), ("hs_m", "HS m", 1.0), ("hs_p", "HS p", 1.0),
    ("hs_weight", "Swift 비중 α", 1.0), ("curve_eps_max", "곡선 끝 εp", 1.0),
    # 점착 요소(테이프 시편에서만 보인다)
    ("coh_t0", "수직 강도 [MPa]", 1.0), ("coh_s0", "전단 강도 [MPa]", 1.0),
    ("coh_g1c", "파괴에너지 I [N/mm]", 1.0), ("coh_g2c", "파괴에너지 II [N/mm]", 1.0),
    ("coh_e", "수직 강성 [MPa]", 1.0), ("coh_g", "전단 강성 [MPa]", 1.0),
    ("coh_fg1", "평탄 비율 I", 1.0), ("coh_fg2", "평탄 비율 II", 1.0),
    ("coh_t1", "고속 강도 기울기 [MPa]", 1.0), ("coh_edot_t", "강도 기준 속도 [1/s]", 1.0),
    ("coh_g1c_inf", "고속 파괴에너지 I [N/mm]", 1.0), ("coh_edot_g1", "파괴에너지 기준 속도 [1/s]", 1.0),
    ("coh_s1", "고속 전단 강도 기울기 [MPa]", 1.0), ("coh_edot_s", "전단 강도 기준 속도 [1/s]", 1.0),
    ("coh_g2c_inf", "고속 파괴에너지 II [N/mm]", 1.0), ("coh_edot_g2", "파괴에너지 II 기준 속도 [1/s]", 1.0),
)
COLUMN_OF = {p: 2 + k for k, (p, _h, _s) in enumerate(COLUMNS)}          # 파라미터 → 표의 열 번호
PARAMS = tuple(p for p in COLUMN_OF if p not in SHEAR.rates)              # 전단의 속도 열은 따로다: 전단 시편에서만 보인다(`_show_extra`)
EROSION = FAILURE_PARAMS
HARDENING = ("swift_k", "swift_e0", "swift_n", "hs_sat", "hs_m", "hs_p", "hs_weight", "curve_eps_max")
RATE = RATE_KEYS                     # 속도 항 C·p 열(경화식·동적 계수 묶음)
COHESIVE_COLUMNS = tuple(p for p in PARAMS if p.startswith("coh_"))


class _View(NamedTuple):
    """표의 보기 하나(`set_view`)."""
    shown: frozenset[str]            # 늘 보이는 열
    extra: frozenset[str]            # 체크 칸으로 여닫는 열
    extra_on: bool                   # 처음에 열려 있는가
    extra_text: str                  # 체크 칸 글
    save: str                        # 저장 단추 이름
    note: str                        # 표 아래 안내 글
    empty: str                       # 행이 없을 때 글
    layout: tuple[Qt.Orientation, tuple[int, int]]      # 물성 표 | 탐색 범위 표를 놓는 방향과 처음 크기
    values_first: bool               # 값 열을 재료 종류·재료카드보다 앞에 두고 모델 열을 숨기는가(머리글 단위는 아랫줄로)
    family_width: int                # 재료 종류 열의 최대 폭(긴 글은 줄임표, 말풍선에 전체 글)


VIEWS: Mapping[str, _View] = {
    "pkg": _View(
        frozenset(PARAMS) - {"dynamic_e", *RATE, *HARDENING, *COHESIVE_COLUMNS, *BALL_ONLY}, frozenset({"dynamic_e", *RATE, *HARDENING}),
        True,
        "경화식·동적 계수 열 보기", "PKG 저장",
        "칸을 두 번 눌러 초기값(기준값)을 고치고 [PKG 저장]을 누르면 저장됩니다. 최적화는 이 값에서 출발하며 시험 레시피를 "
        "다시 확정할 필요는 없습니다. 기울임 흐린 값은 기본값, 회색 칸은 고른 재료 모델이 쓰지 않는 값, 빈 칸은 쓰지 "
        "않습니다. 경화식은 Swift(K·ε0·n), HS(σs·m·p, 초기 항복 σy) 또는 둘 다(+α)를 주고 Etan은 비웁니다.",
        "패키지 재료가 없습니다.", (Qt.Horizontal, (600, 400)),      # 3 : 2(사용자가 끌어 바꿀 수 있다)
        False, 320),
    "tape": _View(
        frozenset({"rho", "nu", "static_e", *COH_REQUIRED}), frozenset({*COHESIVE_COLUMNS, *SHEAR.rates}) - set(COH_REQUIRED), False,
        "강성·평탄 비율·속도 열 보기", "시편 저장",
        "칸을 두 번 눌러 초기값(기준값)을 고치고 [시편 저장]을 누르면 저장됩니다. 기울임 흐린 값은 기본값, 회색 칸은 그 재료가 "
        "쓰지 않는 값입니다. 강성은 비우면 E와 ν로 정하고, 평탄 비율은 비우면 0입니다.",
        "시편 재료가 없습니다.", (Qt.Vertical, (150, 250)),          # 늘 두 줄이라 위아래로 놓아 값 열을 넓게 보인다
        True, 150),
    "compression": _View(                                         # 압축 시편: 재료 하나, 탄소성(단계 29 §9.1)
        frozenset({"rho", "nu", "static_e", "sigma_y", "etan"}), frozenset({"dynamic_e", *RATE, *HARDENING}), False,
        "경화식·동적 계수 열 보기", "시편 저장",
        "칸을 두 번 눌러 초기값(기준값)을 고치고 [시편 저장]을 누르면 저장됩니다. 기울임 흐린 값은 기본값입니다. 경화식(Swift·"
        "HS)을 쓰면 Etan은 비웁니다. 충격 압축에서 속도 항까지 맞추려면 속도 항 C·p에 시작값을 둘 다 넣습니다(비우면 쓰지 "
        "않음).",
        "시편 재료가 없습니다.", (Qt.Vertical, (150, 250)),          # 테이프 시편과 같은 틀
        True, 150),
}
MODE_NAMES = {**MODE_KO, COHESIVE: "점착 요소(cohesive)"}
TAPE_CARD_TIP = "테이프 재료에는 재료카드를 쓸 수 없습니다. 값을 직접 넣으세요."
# 재료카드 열: 논리 위치는 맨 끝(물성 열 번호 2 + k 그대로), 화면에서는 재료 키 다음으로 옮긴다
C_CARD = 2 + len(COLUMNS)
C_FAM = C_CARD + 1                         # 재료 분류 열(단계 22 K1): 논리 위치는 맨 끝, 화면에서는 재료 키 다음
FAM_ROLE = Qt.UserRole + 3                 # 분류 칸: 확정 family ID("" = 미분류)
GRADE_TIP_ROLE = Qt.UserRole + 4           # 등급 표시 전 원래 툴팁(등급을 지우면 되돌림)
UNCLASSIFIED_TEXT = "미지정"
GRADE_BG = {Grade.CAUTION: "#FEF3C7", Grade.AT_LIMIT: "#FEF3C7", Grade.UNPHYSICAL: "#FEE2E2"}
RAW_MODE = "card"                          # 원본 카드 연결 행의 유효 모드(값 칸 잠금)
EXACT_TEXT_ROLE = Qt.UserRole + 1          # 카드 연결 행 칸: 보인 글과 정확한 값(표시 자릿수 반올림 없이 저장·비교)
EXACT_VALUE_ROLE = Qt.UserRole + 2
CARD_MODE_TIP = "재료카드 연결: 카드가 모델을 정함"
RAW_BG = "#F5F3FF"

# 일반 물성 기본값(교과서 수준 대표값, 사용자가 확인·수정하는 출발점). 재료 키 앞부분으로 고른다.
_DEFAULTS: tuple[tuple[str, Mapping[str, float]], ...] = (
    ("die", {"rho": 2.33e-9, "nu": 0.28, "static_e": 1.3e5, "sigma_y": 1000.0, "etan": 1000.0, "tens_stress": 400.0,
             "tens_strain": 0.01}),
    ("si", {"rho": 2.33e-9, "nu": 0.28, "static_e": 1.3e5, "sigma_y": 1000.0, "etan": 1000.0, "tens_stress": 400.0,
            "tens_strain": 0.01}),
    ("emc", {"rho": 2.0e-9, "nu": 0.3, "static_e": 2.0e4, "sigma_y": 100.0, "etan": 500.0, "tens_stress": 130.0,
             "tens_strain": 0.03}),
    ("mold", {"rho": 2.0e-9, "nu": 0.3, "static_e": 2.0e4, "sigma_y": 100.0, "etan": 500.0, "tens_stress": 130.0,
              "tens_strain": 0.03}),
    ("sub", {"rho": 1.9e-9, "nu": 0.3, "static_e": 2.5e4, "sigma_y": 200.0, "etan": 1000.0, "tens_stress": 480.0,
             "tens_strain": 0.03}),
    ("pcb", {"rho": 1.9e-9, "nu": 0.3, "static_e": 2.5e4, "sigma_y": 200.0, "etan": 1000.0, "tens_stress": 480.0,
             "tens_strain": 0.03}),
    ("solder", {"rho": 7.4e-9, "nu": 0.35, "static_e": 4.0e4, "sigma_y": 30.0, "etan": 500.0, "tens_stress": 40.0,
                "tens_strain": 0.2}),
    ("sn", {"rho": 7.4e-9, "nu": 0.35, "static_e": 4.0e4, "sigma_y": 30.0, "etan": 500.0, "tens_stress": 40.0,
            "tens_strain": 0.2}),
    ("cu", {"rho": 8.9e-9, "nu": 0.34, "static_e": 1.17e5, "sigma_y": 200.0, "etan": 1000.0, "tens_stress": 220.0,
            "tens_strain": 0.3}),
    ("af", {"rho": 1.2e-9, "nu": 0.35, "static_e": 3.0e3, "sigma_y": 30.0, "etan": 100.0, "tens_stress": 40.0,
            "tens_strain": 0.05}),
    ("underfill", {"rho": 1.7e-9, "nu": 0.3, "static_e": 8.0e3, "sigma_y": 60.0, "etan": 300.0, "tens_stress": 70.0,
                   "tens_strain": 0.03}),
)
# 볼층 등가: 재료 이름과 상관없이 솔더 본래 값에서 출발한다(채움 비율은 볼 치수로 정하므로 비워 둔다)
_BALL_DEFAULTS = {"rho": 7.4e-9, "nu": 0.35, "static_e": 5.0e4, ETA: ETA_DEFAULT}
_FALLBACK = {"rho": 2.0e-9, "nu": 0.3, "static_e": 1.0e4, "sigma_y": 100.0, "etan": 100.0, "tens_stress": 100.0,
             "tens_strain": 0.05}


class _FamilyDelegate(QStyledItemDelegate):
    """재료 분류 칸 편집기: group별 family 콤보(머리 줄은 고를 수 없음) + "미분류"."""

    def __init__(self, owner: "MaterialTable") -> None:
        super().__init__(owner.table)
        self.owner = owner

    def createEditor(self, parent: QWidget, option: QStyleOptionViewItem, index: QModelIndex) -> QWidget:  # noqa: N802
        box = QComboBox(parent)
        box.addItem(UNCLASSIFIED_TEXT, "")
        group = None
        model = box.model()
        for fid, label, glabel in self.owner.family_options():
            if glabel != group:
                group = glabel
                box.addItem(f"— {glabel} —", None)
                it = model.item(box.count() - 1) if isinstance(model, QStandardItemModel) else None
                if it is not None:
                    it.setEnabled(False)
            box.addItem(f"  {label}", fid)
        return box

    def setEditorData(self, editor: QWidget, index: QModelIndex) -> None:  # noqa: N802
        cur = index.data(FAM_ROLE) or ""
        i = editor.findData(cur)  # type: ignore[attr-defined]
        editor.setCurrentIndex(max(i, 0))  # type: ignore[attr-defined]
        editor.showPopup()  # type: ignore[attr-defined]

    def setModelData(self, editor: QWidget, model, index: QModelIndex) -> None:  # noqa: N802, ANN001
        fid = editor.currentData()  # type: ignore[attr-defined]
        if fid is None:
            return
        mat = index.sibling(index.row(), 0).data()
        self.owner.set_family(str(mat), str(fid))


class FullCellDelegate(theme.NumericDelegate):
    """칸 위젯(재료카드 칸 버튼 등)은 칸 전체를 쓴다(기본은 테마 `QTableView::item` 안쪽 여백을 뺀 글 영역이라 버튼이
    잘렸다). 2. 모델 › 시편 설계의 재료카드 칸과 4 › 가상검증 설계안 재료 표가 같이 쓴다."""

    def updateEditorGeometry(self, editor: QWidget, option: QStyleOptionViewItem,  # noqa: N802 (Qt 이름)
                             index: QModelIndex) -> None:
        editor.setGeometry(option.rect)


def _raw_tip(card: CardInfo) -> str:
    return (f"{card.name}: 덱에 원본 그대로 넣는 카드(MID·곡선 ID만 바꿈)가 들어가고 최적화에서는 고정 재료입니다. "
            "값을 넣으려면 재료카드 칸 → [직접 입력으로].")


def column_head(param: str) -> str:
    """단위를 붙인 열 머리글(예: "수직 강도 [MPa]")."""
    return next(h for p, h, _s in COLUMNS if p == param)


def _head(param: str) -> str:
    """열 머리글에서 단위를 뺀 이름(예: "E", "Swift K")."""
    return next(h for p, h, _s in COLUMNS if p == param).split(" [")[0]


def _two_lines(head: str) -> str:
    """머리글을 두 줄로(좁은 열): "수직 강도 [MPa]" → 단위를, "파괴에너지 I [N/mm]" → 번호부터 아랫줄로."""
    return re.sub(r" (?=I+\b|\[)", "\n", head, count=1)


def default_props(material: str, mode: str = "auto") -> Mapping[str, float]:
    if mode == BALL_LAYER:
        return _BALL_DEFAULTS
    key = material.lower()
    for prefix, props in _DEFAULTS:
        if key.startswith(prefix):
            return props
    return _FALLBACK


def applicable(mode: str, param: str) -> bool:
    """이 재료 모델이 쓰는 칸인가."""
    return mode_uses(mode, param)


def required(mode: str, param: str, swift_only: bool = False) -> bool:
    """필수 칸. Swift만 쓰면 초기 항복이 K·ε0^n이라 σy는 필수가 아니다(비워야 한다). 취성은 강도(인장 파단응력), 볼층 등가는 채움
    비율이 필수다."""
    return (param in ("rho", "nu", "static_e") or (mode == BRITTLE and param == STRENGTH) or (mode == BALL_LAYER and param == FILL)
            or (mode in ("plastic", "plastic_erosion") and param == "sigma_y" and not swift_only))


def _shown_default(mode: str, param: str) -> bool:
    """기준값이 없을 때 기본값을 채울 칸: 필수 칸 + 탄소성의 Etan + EROSION의 인장 파단변형률 + 볼층 등가의 η."""
    return (required(mode, param) or (mode in ("plastic", "plastic_erosion") and param == "etan")
            or (mode == "plastic_erosion" and param == "tens_strain") or (mode == BALL_LAYER and param == ETA))


class MaterialTable(QWidget):
    """재료 키 × 물성 표. `set_rows`로 채우고 `values()`로 (저장할 값, 지울 키, 오류)를 얻는다.
    사용자가 기준값·탐색 범위를 고치면 `edited`를 보내고, [PKG 저장](`mark_saved`) 전까지 다시 읽어도 그 편집을 지킨다."""
    edited = Signal()                   # 사용자가 기준값이나 탐색 범위를 고쳤다(PKG 미저장)
    card_clicked = Signal(str)          # 재료카드 칸을 눌렀다(재료 키)
    propose_clicked = Signal()          # [재료 추천]을 눌렀다(단계 22 K2)
    ball_clicked = Signal(str)          # [볼 치수로 계산]을 눌렀다(볼층 등가 재료 이름)
    agent_proposals_clicked = Signal()  # 에이전트 재료 제안 띠의 [보기]를 눌렀다(단계 22 K5 §9.4)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # 편집 중인 칸의 표를 신호 안에서 다시 만들지 않게 범위 표 갱신은 다음 이벤트 루프로 미룬다. 자식 타이머라 표와 함께
        # 지워진다(QTimer.singleShot(0, self, 함수)는 그 전에 self가 지워지면 PySide가 함수를 놓지 않아 객체가 남는다).
        self._bounds_timer = QTimer(self)
        self._bounds_timer.setSingleShot(True)
        self._bounds_timer.setInterval(0)
        self._bounds_timer.timeout.connect(self.refresh_bounds)
        self.table = theme.Table(["재료 이름", "모델", *(h for _p, h, _s in COLUMNS), "재료카드", "재료 종류"])
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.horizontalHeaderItem(C_CARD).setToolTip("칸을 누르면 재료카드를 고르거나 직접 입력으로 돌립니다.")
        self.table.setItemDelegateForColumn(C_CARD, FullCellDelegate(self.table))
        self.table.setItemDelegateForColumn(C_FAM, _FamilyDelegate(self))
        self.table.setColumnHidden(C_FAM, True)        # 카탈로그(set_knowledge)가 있을 때만 보인다
        # theme.Table은 읽기 전용·행 선택이 기본이다: 칸 단위로 고치게 연다(두 번 누르기·F2·바로 입력)
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed | QAbstractItemView.SelectedClicked)
        self.note = QLabel()
        self.view = "pkg"
        self._extra_on = {**{v: spec.extra_on for v, spec in VIEWS.items()}, "frame": True, "shear": True}      # `_extra_slot` → 켜짐
        self._editor: CouponEditor | None = None           # 시편 편집기: 처음 테이프 보기로 바꿀 때 찾는다
        self.extra_check = QCheckBox()
        self.extra_check.toggled.connect(self._show_extra)
        # [재료 추천](단계 22 K2): 카탈로그(set_knowledge)가 있을 때만 보인다
        self.propose_btn = QPushButton("재료 추천")
        self.propose_btn.setVisible(False)
        self.propose_btn.clicked.connect(lambda _c=False: self.propose_clicked.emit())
        # [볼 치수로 계산]: 볼층 등가 재료가 있을 때만 보인다
        self.ball_btn = QPushButton("볼 치수로 계산")
        self.ball_btn.setToolTip("볼 지름·간격·층 두께로 볼층 등가 재료의 채움 비율을 계산해 표에 넣습니다.")
        self.ball_btn.setVisible(False)
        self.ball_btn.clicked.connect(lambda _c=False: self.ball_clicked.emit(self.ball_material()))
        self.estimate_btn: QPushButton | None = None       # [초기값 추정]: 처음 테이프 보기로 바꿀 때 만든다
        self._estimator: Any = None
        self.note.setWordWrap(True)
        theme.muted(self.note)
        # 물성 표(왼쪽) | 탐색 범위 표(오른쪽): 세로 공간이 좁아 나란히 둔다. 범위 규칙은 제목 한 줄 + 툴팁.
        self.bounds_title = QLabel("탐색 범위 — 자동: 초기값 ×0.5~×2 · 하한·상한을 고치면 사용자 지정(비우면 자동) · "
                                   "절대 하한·상한: 최적화가 절대 넘지 않는 선(선택)")
        self.bounds_title.setWordWrap(True)
        self.bounds = theme.Table(["계수", "초기값", "하한", "상한", "절대 하한", "절대 상한", "범위"],
                                  "탐색할 계수가 없습니다(초기값을 넣으세요).")
        self.bounds.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.bounds.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                    | QAbstractItemView.AnyKeyPressed | QAbstractItemView.SelectedClicked)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        self._buttons = top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.propose_btn)
        top.addWidget(self.ball_btn)
        top.addWidget(self.extra_check)
        top.addStretch(1)
        ll.addLayout(top)
        ll.addWidget(self.table, 1)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        rl.addWidget(self.bounds_title)
        rl.addWidget(self.bounds, 1)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(left)
        self.split.addWidget(right)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        # 에이전트 재료 제안 알림 띠(단계 22 K5 §9.4): 처리 전 제안이 있을 때만 보인다. [보기] = 사람이 확인하는 창
        self.agent_band = QFrame()
        self.agent_band.setObjectName("agentBand")
        band = QHBoxLayout(self.agent_band)
        band.setContentsMargins(12, 4, 6, 4)
        band.setSpacing(8)
        self.agent_band_text = QLabel("")
        self.agent_band_text.setObjectName("agentBandText")
        self.agent_band_text.setTextFormat(Qt.PlainText)
        self.agent_band_btn = QPushButton("보기")
        self.agent_band_btn.clicked.connect(lambda _c=False: self.agent_proposals_clicked.emit())
        band.addWidget(self.agent_band_text, 1)
        band.addWidget(self.agent_band_btn)
        self.agent_band.setVisible(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.agent_band)
        lay.addWidget(self.split, 1)
        # 상온 가정·카탈로그 층·미분류 줄(단계 22 K1). 카탈로그가 없으면 숨김
        self.knowledge_line = QLabel("")
        self.knowledge_line.setWordWrap(True)
        self.knowledge_line.setVisible(False)
        theme.muted(self.knowledge_line)
        lay.addWidget(self.knowledge_line)
        lay.addWidget(self.note)
        self._rows: list[tuple[str, str]] = []
        self._loading = False
        self._specs: dict[str, ParameterSpec] = {}
        self._manual: dict[str, tuple[float, float]] = {}
        self._user_bounds: dict[str, tuple[float, float] | None] = {}   # 저장 전 범위 편집(None = 자동으로 되돌림)
        self._limits: dict[str, Limit] = {}
        self._user_limits: dict[str, Limit] = {}       # 저장 전 절대 한계 편집((None, None) = 지움)
        self._dirty = False
        self._bound_keys: list[str] = []
        self._derived: dict[str, str] = {}
        self._saved_cards: dict[str, CardInfo] = {}           # 프로젝트에 저장된 연결(재료 키 → 카드)
        self._pending_cards: dict[str, CardInfo | None] = {}  # [적용]했지만 저장 전(None = 직접 입력으로)
        self._reset: set[str] = set()                         # 다음 set_rows에서 사용자 편집을 버릴 재료(카드 적용)
        self._input_rows: list[tuple[str, str]] = []
        self._baseline: dict[str, float] = {}
        self._defaults: dict[str, dict[str, float]] = {}       # `set_rows`가 받은 재료별 기본값(테이프 시편)
        self._card_widgets: dict[str, tuple[QPushButton, QLabel, QLabel]] = {}
        # 재료 분류·물리 타당성(단계 22 K1)
        self._fam_options: list[tuple[str, str, str]] = []     # (family ID, 이름, group 이름) group 순
        self._fam_labels: dict[str, str] = {}
        self._checker: Callable[[Mapping[str, str], Mapping[str, float], list[str]], Any] | None = None
        self._limits_fn: Callable[[Mapping[str, str]], Mapping[str, Any]] | None = None
        self._status: tuple[str, str] = ("", "")
        self._saved_fams: dict[str, str] = {}
        self._suggest: dict[str, str] = {}
        self._user_fams: dict[str, str] = {}                    # 저장 전 분류 편집("" = 미분류로)
        self._user_fam_by: dict[str, str] = {}                  # 저장 전 분류의 주체(제안 적용: agent | user)
        self._agent_n = 0                                       # 처리 전 에이전트 재료 제안 행 수(띠, 다시 검사한 뒤)
        self._default_limits: dict[str, Any] = {}               # 키 → CatalogLimit(지금 분류)
        self._origins: dict[str, str] = {}                      # 키 → catalog | history(범위 출처 표시)
        self._grade_marked: set[tuple[int, int]] = set()
        # 재료 제안 적용(단계 22 K2): 저장 전 범위 출처(키 → catalog|history), 기억할 별칭(재료 키 → family)
        self._pending_origins: dict[str, str] = {}
        self._remember: dict[str, str] = {}
        self._renamed: dict[str, str] = {}                     # 저장 전에 이름을 바꾼 재료: 지금 이름 → 저장된 이름
        self.table.itemChanged.connect(self._edited)
        self.table.itemDelegate().commitData.connect(self._committed)    # 보인 처음 값과 같은 값을 넣어도 입력한 값이다
        self.table.cellClicked.connect(lambda r, c: self._card_cell_clicked(r) if c == C_CARD else None)
        self.bounds.itemChanged.connect(self._bound_edited)
        self.set_view("pkg")

    # ---- 보기(PKG | 테이프 시편)
    @property
    def save_name(self) -> str:
        """지금 보기의 저장 단추 이름(안내 글에 쓴다)."""
        return VIEWS[self.view].save

    def set_view(self, view: str) -> None:
        """"pkg" | "tape" | "compression": 보이는 열, 체크 칸, 안내 글의 저장 단추 이름을 바꾼다. 행은 `set_rows`가 채운다."""
        self.view = view
        if view == "tape" and self._editor is None:
            self._find_editor()
        v, save = VIEWS[view], VIEWS[view].save
        self.split.setOrientation(v.layout[0])
        self.split.setSizes(list(v.layout[1]))
        self.table.placeholder = v.empty
        hh = self.table.horizontalHeader()
        if v.values_first:                            # 화면 순서: 재료 키 | 물성… | 재료 분류 | 재료카드
            hh.moveSection(hh.visualIndex(C_FAM), hh.count() - 1)
            hh.moveSection(hh.visualIndex(C_CARD), hh.count() - 1)
        else:                                         # 화면 순서: 재료 키 | 재료 분류 | 재료카드 | 모델 | 물성…
            hh.moveSection(hh.visualIndex(C_CARD), 1)
            hh.moveSection(hh.visualIndex(C_FAM), 1)
        self.table.setColumnHidden(1, v.values_first)
        self.table.fit_margin = 6 if v.values_first else 12
        for k, (p, head, _s) in enumerate(COLUMNS):
            self.table.setColumnHidden(2 + k, p not in v.shown and p not in v.extra)
            self.table.horizontalHeaderItem(2 + k).setText(_two_lines(head) if v.values_first else head)
        self.extra_check.setText(v.extra_text)
        self._sync_extra()
        self._sync_balls()
        self.note.setText(v.note)
        self.table.horizontalHeaderItem(C_FAM).setToolTip(
            "재료 종류(참고값표). 칸을 두 번 눌러 고릅니다. 종류를 지정하면 기준값·피팅 결과의 물리 타당성을 검사하고 참고값표 "
            f"물리 한계가 탐색 절대 한계 기본값이 됩니다. [{save}] 때 저장됩니다.")
        self.propose_btn.setToolTip("재료 이름·층 이름·값·적층 위치로 재료 종류와 초기값·탐색 범위를 "
                                    f"제안합니다. 고른 제안은 표에만 들어가고 [{save}] 때 저장됩니다.")
        tip = ("최적화는 첫 후보를 초기값으로 시도하고 이 범위를 탐색합니다. 자동 = 초기값 ×0.5~×2(log 눈금), "
               "Swift 비중 α는 ±0.3, 재료 모델 한계 안으로 자름. 동적 E가 비면 정적 E에서 탐색합니다. 하한·상한을 고치면 "
               "사용자 지정(굵게)으로 고정되고, 두 칸을 비우면 자동으로 돌아갑니다. 절대 하한·상한(선택, 한쪽만 가능)은 "
               "적응형 탐색이 범위를 옮기거나 넓혀도 절대 넘지 않는 선이고 자동 범위도 이 선으로 자릅니다. 비우면 재료 "
               f"모델 한계. [{save}] 때 저장됩니다.")
        self.bounds_title.setToolTip(tip)
        self.bounds.setToolTip(tip)
        self.agent_band_btn.setToolTip(f"AI 에이전트가 제안한 재료 종류·값을 확인합니다. 적용하면 표에만 들어가고 [{save}] 때 "
                                       "저장됩니다. 닫으면 제안을 버립니다.")
        if view == "tape" and self._estimator is None:
            from ap_pkg_matfit.ui.pages.tape_estimate import TapeEstimator      # 그쪽이 이 표를 쓴다(서로 부르지 않게 늦게)
            self._estimator = TapeEstimator.attach(self)
            if self._estimator is not None:
                self.estimate_btn = QPushButton("초기값 추정")
                self.estimate_btn.clicked.connect(lambda _c=False: self._estimator.open())
                self._buttons.insertWidget(1, self.estimate_btn)
        if self.estimate_btn is not None:
            self.estimate_btn.setVisible(view == "tape")
            self.refresh_estimate()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().showEvent(event)
        self.refresh_estimate()               # 다른 탭에서 데이터를 등록하거나 시험 레시피를 확정하고 돌아왔다

    def refresh_estimate(self) -> None:
        """[초기값 추정]을 켜거나, 추정할 수 없는 이유를 말풍선에 달아 끈다."""
        if self.estimate_btn is None or self.view != "tape":
            return
        why = self._estimator.reason()
        self.estimate_btn.setEnabled(not why)
        curve = "하중–시간" if self._extra_slot() in ("frame", "shear") else "하중–변위"
        self.estimate_btn.setToolTip(why or f"등록한 {curve} 데이터로 테이프 재료의 시작값을 추정합니다. 고른 값은 표에만 들어가고 "
                                            f"[{self.save_name}] 때 저장됩니다.")

    def _find_editor(self) -> None:
        """같은 창의 시편 편집기를 찾아, 다른 종류의 시편을 열 때 체크 칸이 따라가게 잇는다."""
        at = self.parentWidget()
        while self._editor is None and at is not None:
            self._editor, at = at.findChild(CouponEditor), at.parentWidget()
        if self._editor is not None:
            self._editor.checked.connect(self._sync_extra)

    def _extra_slot(self) -> str:
        """체크 칸을 따로 기억하는 이름: "pkg" | "tape" | "frame"(테이프 보기에서 듀폰 프레임을 열었을 때) | "shear"(그 가운데 전단
        시험의 시편)."""
        if self.view != "tape" or self._editor is None or not self._editor.is_frame:
            return self.view
        package = self._editor.package()
        side = None if package is None else frame_side(self._editor.app.project_service.load(), package)
        return "shear" if side is SHEAR else "frame"

    def _sync_extra(self) -> None:
        """체크 칸과 열을 기억한 상태로 맞춘다."""
        on = self._extra_on[self._extra_slot()]
        self.extra_check.blockSignals(True)
        self.extra_check.setChecked(on)
        self.extra_check.blockSignals(False)
        self._show_extra(on)

    def _show_extra(self, on: bool) -> None:
        slot = self._extra_slot()
        self._extra_on[slot] = bool(on)
        other = (NORMAL if slot == "shear" else SHEAR).rates           # 속도 열은 지금 시편의 시험이 정하는 것만
        for p in VIEWS[self.view].extra:
            self.table.setColumnHidden(COLUMN_OF[p], not on or p in other)

    # ---- 볼층 등가(계약 ball-layer §5)
    def ball_materials(self) -> list[str]:
        return [m for m, md in self._rows if md == BALL_LAYER] if self.view == "pkg" else []

    def ball_material(self) -> str:
        """[볼 치수로 계산]의 대상: 고른 줄이 볼층이면 그 재료, 아니면 채움 비율이 빈 첫 볼층, 모두 차 있으면 첫 볼층("" = 없음)."""
        balls, r = self.ball_materials(), self.table.currentRow()
        if 0 <= r < len(self._rows) and self._rows[r][0] in balls:
            return self._rows[r][0]
        return next((m for m in balls if not self.cell_text(m, FILL).strip()), balls[0] if balls else "")

    def _sync_balls(self) -> None:
        """볼층 재료가 있을 때만 그 열과 단추를 보인다."""
        on = bool(self.ball_materials())
        for p in BALL_ONLY:
            self.table.setColumnHidden(COLUMN_OF[p], not on)
        self.ball_btn.setVisible(on)

    def row_values(self, material: str) -> dict[str, float]:
        """이 재료 줄에 적힌 값(내부 단위). 비었거나 숫자가 아닌 칸은 뺀다."""
        prefix = f"{material}."
        return {k.removeprefix(prefix): v for k, v in self.values()[0].items() if k.startswith(prefix)}

    def _ball_tips(self) -> None:
        """채움 비율 칸의 말풍선: 해석에 들어가는 등가 값."""
        for mat in self.ball_materials():
            it, v = self.table.item(self._row_of(mat), COLUMN_OF[FILL]), self.row_values(mat)
            if it is not None and {"rho", "static_e", FILL} <= v.keys():
                it.setToolTip("해석에 들어가는 값\n" + effective_text(v["rho"], v["static_e"], v[FILL], v.get(ETA, ETA_DEFAULT)))

    # ---- 채우기
    def set_bounds_context(self, specs: Mapping[str, ParameterSpec],
                           manual: Mapping[str, tuple[float, float]],
                           limits: Mapping[str, Limit] | None = None,
                           origins: Mapping[str, str] | None = None) -> None:
        """재료 모델 파라미터(범위 규칙·한계)와 프로젝트의 사용자 지정 범위·절대 한계·범위 출처(catalog|history).
        `set_rows` 전에 부른다. 아직 저장하지 않은 범위·한계 편집은 저장본 위에 다시 얹는다(다시 읽어도 잃지 않는다)."""
        self._specs = dict(specs)
        self._origins = dict(origins or {})
        self._manual = {k: (float(lo), float(hi)) for k, (lo, hi) in manual.items()}
        for k, b in self._user_bounds.items():
            if b is None:
                self._manual.pop(k, None)
            else:
                self._manual[k] = b
        self._limits = dict(limits or {})
        for k, lim in self._user_limits.items():
            if lim == (None, None):
                self._limits.pop(k, None)
            else:
                self._limits[k] = lim

    @property
    def dirty(self) -> bool:
        """[PKG 저장] 뒤 기준값·탐색 범위를 고쳤다."""
        return self._dirty

    def mark_saved(self) -> None:
        """[PKG 저장] 뒤: 지금 값이 저장본이다(저장 전 범위 편집·카드 적용·분류 기록을 비운다)."""
        self._user_bounds.clear()
        self._user_limits.clear()
        self._pending_cards.clear()
        self._saved_fams = self.families()
        self._user_fams.clear()
        self._user_fam_by.clear()
        self._pending_origins.clear()
        self._remember.clear()
        self._renamed.clear()
        was, self._loading = self._loading, True
        try:
            for r in range(self.table.rowCount()):      # 고친 칸은 이제 저장본: 다음 다시 읽기는 기준값을 쓴다
                for k in range(len(COLUMNS)):
                    it = self.table.item(r, 2 + k)
                    if it is not None and it.data(Qt.UserRole) == "user":
                        it.setData(Qt.UserRole, None)
        finally:
            self._loading = was
        self._dirty = False

    # ---- 재료 분류·물리 타당성(단계 22 K1)
    def set_knowledge(self, options: Sequence[tuple[str, str, str]],
                      checker: Callable[[Mapping[str, str], Mapping[str, float], list[str]], Any] | None = None,
                      limits_fn: Callable[[Mapping[str, str]], Mapping[str, Any]] | None = None,
                      status: tuple[str, str] = ("", "")) -> None:
        """카탈로그 family 목록 (ID, 이름, group 이름), 기준값 판정 함수(분류, 값, 재료 → Verdict), 분류 → 카탈로그 한계
        함수, 상온·층 줄 (글, 툴팁). `set_rows` 전에 부른다. 부르지 않으면 분류 칸·상온 줄이 없다(예전 그대로)."""
        self._fam_options = list(options)
        self._fam_labels = {fid: label for fid, label, _g in options}
        self._checker = checker
        self._limits_fn = limits_fn
        self._status = status
        self.table.setColumnHidden(C_FAM, not options)
        self.propose_btn.setVisible(bool(options))

    def family_options(self) -> list[tuple[str, str, str]]:
        """분류 콤보 항목 (family ID, 이름, group 이름), group 순."""
        return list(self._fam_options)

    def set_families(self, assigned: Mapping[str, str], suggestions: Mapping[str, str] | None = None) -> None:
        """저장된 분류 {재료 키: family ID}와 분류 제안(표시만, 저장하지 않음). `set_rows` 전에 부른다."""
        self._saved_fams = {m: f for m, f in assigned.items() if f}
        self._suggest = {m: f for m, f in (suggestions or {}).items() if f}

    def suggestions(self) -> dict[str, str]:
        """지금 분류 제안 {재료 키: family ID}(표시만)."""
        return dict(self._suggest)

    def set_suggestions(self, suggestions: Mapping[str, str]) -> None:
        """분류 제안만 바꾼다(재료 제안 창과 같은 분류 결과, 단계 22 K2 최종 검증): 바뀌었으면 분류 칸을 다시 그린다."""
        new = {m: f for m, f in suggestions.items() if f}
        if new == self._suggest:
            return
        self._suggest = new
        for mat in self.materials():
            self._family_cell(self._row_of(mat), mat)
        self._fit_family_column()

    def family_of(self, material: str) -> str:
        """지금 확정 분류(저장 전 편집 우선, "" = 미분류)."""
        if material in self._user_fams:
            return self._user_fams[material]
        return self._saved_fams.get(material, "")

    def families(self) -> dict[str, str]:
        """표 재료의 확정 분류 {재료 키: family ID}(미분류는 뺀다)."""
        return {m: self.family_of(m) for m in self.materials() if self.family_of(m)}

    def set_family(self, material: str, family_id: str) -> None:
        """분류 칸 편집(콤보·시험): "" = 미분류. 표만 바꾼다(PKG 미저장)."""
        if family_id == self.family_of(material):
            return
        self._user_fams[material] = family_id
        self._user_fam_by.pop(material, None)            # 사람이 고친 분류
        self._family_cell(self._row_of(material), material)
        self._fit_family_column()
        self._refresh_knowledge()
        self._user_edit()

    def family_by(self, material: str) -> str | None:
        """저장 전 분류 편집의 주체: 에이전트 제안을 적용했으면 "agent", 사람이 고쳤으면 "user", 편집 없음 None."""
        if material not in self._user_fams:
            return None
        return self._user_fam_by.get(material, "user")

    # ---- 에이전트 재료 제안 띠(단계 22 K5 §9.4)
    def set_agent_proposals(self, n: int, *, skipped: int = 0, waiting: int = 0) -> None:
        """처리 전 에이전트 재료 제안 띠(K5 검증 수정): `n` = 지금 상태로 다시 검사해 창에 보일 행 수, `skipped` = 다시
        검사해 뺀 제안 수(창 위에 이유 — [보기]·[닫기]로 버린다), `waiting` = [적용]했지만 [PKG 저장] 전인 재료 수(적용
        대기 — 저장하면 처리됨). 셋 다 0이면 띠를 숨기고, 볼 행·뺀 제안이 없으면 [보기]를 숨긴다."""
        self._agent_n = max(int(n), 0)
        skipped, waiting = max(int(skipped), 0), max(int(waiting), 0)
        extra = []
        if skipped:
            extra.append(f"다시 검사해 뺀 제안 {skipped}건")
        if waiting:
            extra.append(f"적용 대기 {waiting}건 — [{self.save_name}]하면 처리됩니다")
        head = f"AI 에이전트 재료 제안 {self._agent_n}건 — 사람 확인 필요" if self._agent_n else "AI 에이전트 재료 제안"
        self.agent_band_text.setText(" · ".join([head, *extra]) if self._agent_n else f"{head} — {' · '.join(extra)}")
        self.agent_band_btn.setVisible(bool(self._agent_n or skipped))
        self.agent_band.setVisible(bool(self._agent_n or skipped or waiting))

    def agent_proposals_n(self) -> int:
        return self._agent_n

    def family_text(self, material: str) -> str:
        it = self.table.item(self._row_of(material), C_FAM)
        return it.text() if it is not None else ""

    def _family_cell(self, r: int, mat: str) -> None:
        fid = self.family_of(mat)
        # 미분류(분류를 정했다가 "미분류"로 푼 재료 포함)면 제안을 보인다 — [재료 추천] 창과 같은 결과(K2 최종 검증 잔여)
        sug = "" if fid else self._suggest.get(mat, "")
        if fid:
            text, tip = self._fam_labels.get(fid, fid), f"{fid} · 두 번 눌러 바꿉니다."
        elif sug:
            text = f"제안: {self._fam_labels.get(sug, sug)} — 확인 필요"
            basis = "재료 이름·층 이름·입력한 값·적층 위치)로" if self.view == "pkg" else "재료 이름·입력한 값)으로"   # 시편엔 층이 없다
            tip = (f"[재료 추천] 창과 같은 기준({basis} 일치 정도 높음·보통인 재료 종류입니다. "
                   "두 번 눌러 고르면 확정됩니다(저장 전엔 검사하지 않음).")
        else:
            text, tip = UNCLASSIFIED_TEXT, "종류를 지정하지 않으면 물리 타당성 검사를 하지 않습니다. 두 번 눌러 고릅니다."
        was = self._loading
        self._loading = True
        try:
            it = self.table.item(r, C_FAM)
            if it is None:                       # 편집기가 고친 칸은 그 자리에서 바꾼다(항목을 갈아 끼우지 않음)
                it = QTableWidgetItem("")
                self.table.setItem(r, C_FAM, it)
            it.setText(text)
            it.setData(FAM_ROLE, fid)
            it.setToolTip(f"{text}\n{tip}" if VIEWS[self.view].family_width < 320 else tip)
            f = QFont(it.font())
            f.setItalic(not fid and bool(sug))
            it.setFont(f)
            it.setForeground(QBrush(QColor(theme.WARNING if sug else theme.TEXT_FAINT)) if not fid else QBrush())
        finally:
            self._loading = was

    def _fit_family_column(self) -> None:
        """분류 열 폭 = 가장 긴 글, 보기마다 정한 최대 폭까지(논리 열 맨 끝이라 표의 자동 맞춤에서 빠진다)."""
        if self.table.isColumnHidden(C_FAM):
            return
        hh = self.table.horizontalHeader()
        w = hh.fontMetrics().horizontalAdvance("재료 종류") + 28
        for r in range(self.table.rowCount()):
            it = self.table.item(r, C_FAM)
            if it is not None:
                f = QFont(it.font())
                f.setItalic(False)
                w = max(w, QFontMetrics(f).horizontalAdvance(it.text()) + 28)
        hh.resizeSection(C_FAM, min(max(w, 96), VIEWS[self.view].family_width))

    def _refresh_knowledge(self) -> None:
        """분류가 바뀌면: 카탈로그 한계 기본값·기준값 색·상온 줄·범위 표."""
        fams = self.families()
        try:
            self._default_limits = dict(self._limits_fn(fams)) if self._limits_fn is not None else {}
        except Exception:  # noqa: BLE001 - 표시 보조
            self._default_limits = {}
        self._grade_cells()
        self._status_line()
        self.refresh_bounds()

    def _status_line(self) -> None:
        text, tip = self._status
        if not text:
            self.knowledge_line.setVisible(False)
            return
        n = sum(1 for m in self.materials() if not self.family_of(m)) if self._fam_options else 0
        if n:            # family 목록이 없으면(카탈로그 오류) 그 줄만 보인다
            text += f" · 종류 미지정 재료 {n}개: 물리 타당성 검사를 하지 않습니다(결과 확정은 막지 않음)"
        self.knowledge_line.setText(text)
        self.knowledge_line.setToolTip(tip)
        self.knowledge_line.setVisible(True)

    def _grade_cells(self) -> None:
        """기준값 칸 배경: 주의 호박색, 비물리 빨강(정상·미판정은 없음). 툴팁 범위·한계·출처."""
        self._loading = True
        try:
            self._ball_tips()
            for r, c in self._grade_marked:
                it = self.table.item(r, c)
                if it is None:
                    continue
                it.setBackground(QBrush())
                old = it.data(GRADE_TIP_ROLE)
                if old is not None:
                    it.setToolTip(str(old))
                    it.setData(GRADE_TIP_ROLE, None)
            self._grade_marked.clear()
            if self._checker is None or not self.families():
                return
            vals, _clear, _errs = self.values()
            try:
                verdict = self._checker(self.families(), vals, self.materials())
            except Exception:  # noqa: BLE001 - 표시 보조
                return
            rows = {m: i for i, (m, _md) in enumerate(self._rows)}
            for key, g in verdict.key_grades().items():
                if g not in GRADE_BG:
                    continue
                mat, _, p = key.partition(".")
                if mat not in rows or p not in COLUMN_OF:
                    continue
                r, c = rows[mat], COLUMN_OF[p]
                it = self.table.item(r, c)
                if it is None:
                    continue
                f0 = next((f for f in verdict.findings if f.key == key and f.grade == g), None)
                it.setData(GRADE_TIP_ROLE, it.toolTip())
                it.setBackground(QBrush(QColor(GRADE_BG[g])))
                it.setToolTip(self._grade_tip(p, f0, g))
                self._grade_marked.add((r, c))
        finally:
            self._loading = False

    @staticmethod
    def _grade_tip(param: str, f: Any, g: Grade) -> str:
        from ap_pkg_matfit.domain.knowledge.plausibility import GRADE_KO, limit_mark
        scale = next(s for q, _h, s in COLUMNS if q == param)
        unit = next(h for q, h, _s in COLUMNS if q == param).partition(" [")[2].rstrip("]")
        if f is None:
            return GRADE_KO[g]
        u = "" if f.ratio_to else (f" {unit}" if unit else "")
        k = 1.0 if f.ratio_to else scale
        parts = [f"물리 타당성 {GRADE_KO[g]}"]
        if f.range is not None:
            parts.append(f"범위 {f.range[0] * k:g}~{f.range[1] * k:g}{u}" + (f" (÷ {f.ratio_to})" if f.ratio_to else ""))
        if f.limit is not None:
            parts.append(f"한계 {f.limit[0] * k:g}~{f.limit[1] * k:g}{u} "
                         f"({LAYER_KO.get(f.limit_layer, f.limit_layer)}: {', '.join(f.limit_src)}){limit_mark(f)}")
        if f.relation:
            parts.append(f"물성 간 조건 {f.relation}")
        hint = model_hint(f)
        return " · ".join(parts) + f"\n{ROOM_TEMPERATURE_KO}." + (f"\n{hint}" if hint else "")

    def grade_of(self, material: str, param: str) -> str:
        """기준값 칸 등급 표시(시험용): "" | caution | at_limit | unphysical(배경색으로)."""
        it = self.table.item(self._row_of(material), COLUMN_OF[param])
        if it is None or (self._row_of(material), COLUMN_OF[param]) not in self._grade_marked:
            return ""
        col = it.background().color().name().upper()
        return "unphysical" if col == GRADE_BG[Grade.UNPHYSICAL] else "caution"

    # ---- 재료카드 연결
    def set_cards(self, saved: Mapping[str, CardInfo]) -> None:
        """프로젝트에 저장된 연결(`set_rows` 전에 부른다). [적용]했지만 저장하지 않은 연결은 그 위에 남는다."""
        self._saved_cards = dict(saved)

    def card_of(self, material: str) -> CardInfo | None:
        """지금 표의 연결(저장 전 [적용] 우선)."""
        if material in self._pending_cards:
            return self._pending_cards[material]
        return self._saved_cards.get(material)

    def is_raw(self, material: str) -> bool:
        card = self.card_of(material)
        return card is not None and card.kind == "raw"

    def raw_materials(self) -> list[str]:
        return [m for m, _md in self._rows if self.is_raw(m)]

    def apply_card(self, material: str, card: CardInfo | None) -> None:
        """[적용](카드) 또는 [직접 입력으로](None): 표만 바꾼다(PKG 미저장). 카드를 적용하면 그 행의 이전 편집을 버리고
        카드 값으로 채운다(카드에 없는 칸은 비움). 저장 전 적용한 카드를 풀면 저장본 값으로 돌아가고, 저장된 연결을 풀면
        지금 칸 값을 그대로 둔다."""
        before = self.card_of(material)
        if card is not None or (before is not None and material in self._pending_cards):
            self._reset.add(material)
        if card is None and material not in self._saved_cards:
            self._pending_cards.pop(material, None)
        else:
            self._pending_cards[material] = card
        self.set_rows(self._input_rows, self._baseline, self._defaults)
        self._user_edit()

    def link_changes(self) -> dict[str, CardInfo | None]:
        """[PKG 저장] 때 프로젝트에 반영할 연결 변경 {재료 키: 카드(적용) | None(해제)} — 표에 있는 재료만."""
        mats = set(self.materials())
        return {m: c for m, c in self._pending_cards.items()
                if m in mats and (c is not None or m in self._saved_cards)}

    def card_ids(self) -> set[str]:
        """표가 아는 카드(저장된 연결 + 저장 전 [적용])의 card_id."""
        return {c.card_id for c in (*self._saved_cards.values(), *self._pending_cards.values()) if c is not None}

    def rename_cards(self, names: Mapping[str, str]) -> bool:
        """라이브러리에서 이름이 바뀐 카드 {card_id: 새 이름}: 카드 요약 이름과 재료카드 칸 글만 바꾼다(값·저장 전 적용·
        편집·미저장 상태는 그대로). 바뀐 것이 있으면 True."""
        def renamed(c: CardInfo | None) -> CardInfo | None:
            new = names.get(c.card_id) if c is not None else None
            return replace(c, name=new) if c is not None and new and new != c.name else c
        changed = False
        for cards in (self._saved_cards, self._pending_cards):
            for mat, card in list(cards.items()):
                new = renamed(card)
                if new is not card:
                    cards[mat] = new
                    changed = True
        if not changed:
            return False
        for r, (mat, mode) in enumerate(self._rows):
            self._card_cell(r, mat)
            card = self.card_of(mat)
            if mode == RAW_MODE and card is not None:
                self.table.item(r, 2).setToolTip(_raw_tip(card))
        self._update_card_marks()
        self._fit_card_column()
        return True

    def card_text(self, material: str) -> str:
        """재료카드 칸 글(시험·자동화용): "직접 입력" 또는 "<이름> · 값|원본" (+ " · 수정됨")."""
        card = self.card_of(material)
        if card is None:
            return "직접 입력"
        return f"{card.name} · {'원본' if card.kind == 'raw' else '값'}" + (
            " · 수정됨" if self.card_edited(material) else "")

    def card_button(self, material: str) -> QPushButton:
        return self._card_widgets[material][0]

    def raw_text(self, material: str) -> str:
        """원본 카드 행의 잠긴 값 칸 글."""
        r = self._row_of(material)
        return self.table.item(r, 2).text()

    def _row_of(self, material: str) -> int:
        return next(i for i, (m, _md) in enumerate(self._rows) if m == material)

    def _card_cell_clicked(self, r: int) -> None:
        if 0 <= r < len(self._rows) and self._rows[r][1] != COHESIVE:
            self.card_clicked.emit(self._rows[r][0])

    def _row_numbers(self, r: int) -> dict[str, float] | None:
        """행의 채운 칸 값(내부 단위, 고치지 않은 카드 칸은 정확한 값). 숫자가 아니면 None."""
        _mat, mode = self._rows[r]
        out: dict[str, float] = {}
        for k, (p, _h, scale) in enumerate(COLUMNS):
            it = self.table.item(r, 2 + k)
            text = it.text().strip() if it is not None else ""
            if not text or not applicable(mode, p):
                continue
            if it.data(EXACT_TEXT_ROLE) == text:
                out[p] = float(it.data(EXACT_VALUE_ROLE))
                continue
            try:
                out[p] = float(text) / scale
            except ValueError:
                return None
        return out

    def card_edited(self, material: str) -> bool:
        """값 카드 행의 지금 값이 카드 값과 다른가(상대 1e-9, 칸 집합 같음)."""
        card = self.card_of(material)
        if card is None or card.kind != "value" or material not in self.materials():
            return False
        r = self._row_of(material)
        mode = self._rows[r][1]
        cur = self._row_numbers(r)
        want = {k: v for k, v in card.values if k in COLUMN_OF and applicable(mode, k)}
        return cur is None or not values_match(want, cur)

    def _card_cell(self, r: int, mat: str) -> None:
        """재료카드 칸: [<카드 이름> ▸ | 직접 입력 ▸] + 값/원본 칩 + 수정됨(주황)."""
        card = self.card_of(mat)
        it = QTableWidgetItem("")
        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.table.setItem(r, C_CARD, it)
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(6)
        tape = self._rows[r][1] == COHESIVE                # 점착 요소 = 테이프 줄: 카드를 연결할 수 없다
        btn = QPushButton("직접 입력" if tape else f"{card.name if card is not None else '직접 입력'} ▸")
        btn.setEnabled(not tape)
        btn.setStyleSheet("QPushButton{padding:1px 8px;min-height:0px;font-weight:500;}")
        btn.setToolTip(TAPE_CARD_TIP if tape else "재료카드를 고르거나 직접 입력으로 돌립니다." if card is None else
                       f"{card.name} · {card.label} · {card.keyword}\n눌러서 다른 카드를 고르거나 직접 입력으로 돌립니다.")
        btn.clicked.connect(lambda _c=False, m=mat: self.card_clicked.emit(m))
        chip = QLabel("" if card is None else ("원본" if card.kind == "raw" else "값"))
        chip.setStyleSheet("padding:0px 8px;")
        set_chip(chip, "raw" if card is not None and card.kind == "raw" else "value")
        chip.setVisible(card is not None)
        mark = QLabel("수정됨")
        theme.set_tone(mark, "warning")
        mark.setToolTip("카드 값과 다릅니다(같게 되돌리면 사라집니다). 저장하면 이 프로젝트 값으로 씁니다.")
        mark.setVisible(False)
        lay.addWidget(btn)
        lay.addWidget(chip)
        lay.addWidget(mark)
        lay.addStretch(1)
        self.table.setCellWidget(r, C_CARD, box)
        self._card_widgets[mat] = (btn, chip, mark)

    def _update_card_marks(self) -> None:
        for mat, (_b, _c, mark) in self._card_widgets.items():
            mark.setVisible(self.card_edited(mat))

    def _fit_card_column(self) -> None:
        """재료카드 열 폭 = 가장 넓은 칸(버튼 + 칩 + 값 카드면 '수정됨' 자리까지 — 고칠 때 폭이 튀지 않게)."""
        w = 0
        for mat, (btn, chip, mark) in self._card_widgets.items():
            parts = [btn] + ([chip] if not chip.isHidden() else [])
            card = self.card_of(mat)
            if card is not None and card.kind == "value":
                parts.append(mark)
            for p in parts:
                p.ensurePolished()
            w = max(w, sum(p.sizeHint().width() for p in parts) + 6 * (len(parts) - 1) + 8)
        hh = self.table.horizontalHeader()
        hh.resizeSection(C_CARD, max(w + 12, hh.fontMetrics().horizontalAdvance("재료카드") + 28, 110))

    def _user_edit(self) -> None:
        self._dirty = True
        self.edited.emit()
        self.refresh_estimate()

    def _row_mode(self, material: str, layer_mode: str) -> str:
        """행의 유효 모드: 원본 카드 = "card"(값 칸 잠금), 값 카드 = 카드 mode, 연결 없음 = 층 표 모델."""
        card = self.card_of(material)
        if card is None:
            return layer_mode
        return RAW_MODE if card.kind == "raw" else card.mode

    def set_rows(self, rows: Sequence[tuple[str, str]], baseline: Mapping[str, float],
                 defaults: Mapping[str, Mapping[str, float]] | None = None) -> None:
        """rows: (재료 키, 모델). 표에서 이미 고친 값은 유지하고, 새 행·새로 쓰는 칸만 기준값 → 기본값으로 채운다.
        defaults {재료 키: {칸: 값}}: 이 재료의 기본값(있는 칸만 채운다). 없는 재료는 이름으로 고른 일반 물성.
        카드 연결 행: 저장 전 적용한 값 카드는 카드 값(카드에 없는 칸은 비움), 저장된 연결은 기준값(기본값 없음),
        원본 카드는 값 칸 잠금."""
        prev = {k: v for k, v in self._current_text().items() if k[0] not in self._reset}
        prev_exact = {k: v for k, v in self._user_exact().items() if k[0] not in self._reset}
        self._reset.clear()
        self._input_rows = [(m, md) for m, md in rows]
        self._baseline = dict(baseline)
        self._defaults = {m: dict(v) for m, v in (defaults or {}).items()}
        self._loading = True
        try:
            self.table.clearSpans()
            self.table.setRowCount(0)
            self._card_widgets.clear()
            self._rows = [(m, self._row_mode(m, md)) for m, md in rows]
            for r, (mat, mode) in enumerate(self._rows):
                self.table.insertRow(r)
                card = self.card_of(mat)
                model = "원본 그대로 넣는 카드" if mode == RAW_MODE else MODE_NAMES.get(mode, mode)
                for c, text in ((0, mat), (1, model)):
                    it = QTableWidgetItem(text)
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    if c == 0 and VIEWS[self.view].values_first:        # 모델 열이 숨어 있다
                        it.setToolTip(f"{mat} · 모델: {model}")
                    if c == 1 and card is not None:
                        it.setToolTip(CARD_MODE_TIP)
                    self.table.setItem(r, c, it)
                self._card_cell(r, mat)
                self._family_cell(r, mat)
                if mode == RAW_MODE:
                    self._fill_raw_row(r, card)  # type: ignore[arg-type]
                    continue
                pending = card is not None and mat in self._pending_cards
                card_vals = dict(card.values) if card is not None else {}
                own = self._defaults.get(mat)
                dflt = default_props(mat, mode) if own is None else own
                for k, (p, _h, scale) in enumerate(COLUMNS):
                    it = QTableWidgetItem("")
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    key = f"{mat}.{p}"
                    old = prev.get((mat, p))
                    exact: float | None = None
                    if not applicable(mode, p):
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable & ~Qt.ItemIsEnabled)
                        it.setBackground(QBrush(QColor("#EEF0F3")))
                        it.setToolTip(f"{MODE_NAMES.get(mode, mode)} 모델은 이 값을 쓰지 않습니다.")
                    elif old is not None and old[1]:        # 이번 화면에서 사용자가 고친 값
                        it.setText(old[0])
                        ex = prev_exact.get((mat, p))
                        if ex is not None and ex[0] == old[0]:   # 제안 적용 값: 표시 자릿수 반올림 없이 지킨다
                            it.setData(EXACT_TEXT_ROLE, ex[0])
                            it.setData(EXACT_VALUE_ROLE, ex[1])
                    elif pending:                           # 저장 전 적용한 값 카드: 카드 값(없는 칸은 비움)
                        if p in card_vals:
                            exact = float(card_vals[p])
                    elif key in baseline:
                        it.setText(f"{baseline[key] * scale:g}")
                        if card is not None or self.view != "pkg":      # 시편: 고치지 않은 값을 표시 자릿수로 줄이지 않는다
                            exact = float(baseline[key])
                    elif card is None and p in dflt and (own is not None or _shown_default(mode, p)):
                        it.setText(f"{dflt[p] * scale:g}")
                        self._mark_default(it)
                    if old is not None and old[1] and applicable(mode, p):
                        it.setData(Qt.UserRole, "user")     # 저장 전 편집은 몇 번을 다시 읽어도 지킨다(mark_saved까지)
                    if exact is not None:
                        it.setText(f"{exact * scale:g}")
                        it.setData(EXACT_TEXT_ROLE, it.text())
                        it.setData(EXACT_VALUE_ROLE, exact)
                        it.setData(Qt.UserRole, "card")
                    if required(mode, p) and applicable(mode, p):
                        it.setToolTip((it.toolTip() + " " if it.toolTip() else "") + "필수 값")
                    self.table.setItem(r, 2 + k, it)
        finally:
            self._loading = False
        self._grade_marked.clear()
        self._sync_balls()
        self._update_card_marks()
        self._fit_card_column()
        self._fit_family_column()
        self._refresh_knowledge()
        self.refresh_estimate()

    def renamed_from(self, material: str) -> str:
        """저장 전에 `rename_material`로 이름을 바꾼 재료의 저장된 이름(안 바꿨으면 "")."""
        return self._renamed.get(material, "")

    def rename_material(self, old: str, new: str) -> None:
        """재료 `old` 행을 `new`로 바꾸고 표에 있던 값·재료 종류·사용자 지정 범위·절대 한계를 `new`의 저장 전 편집으로 옮긴다
        (`old`의 저장본은 그대로). 기본값 칸은 새 이름의 기본값을 쓴다. 저장된 재료카드 연결은 옮기지 않는다(값만). 이어서
        `set_rows`로 다시 채운다."""
        if old not in self.materials() or new in self.materials():
            return
        first = self._renamed.pop(old, old)
        if first != new:                                        # 처음 이름으로 되돌리면 기록도 없다
            self._renamed[new] = first
        r = self._row_of(old)
        mode = self._rows[r][1]
        self._rows[r] = (new, mode)
        cells = [self.table.item(r, c) for c in range(2, C_CARD)] if mode != RAW_MODE else []
        self._loading = True
        try:
            for it in cells:                                    # 빈 칸은 사용자가 지운 칸만 옮긴다
                if it is not None and it.data(Qt.UserRole) != "default" and it.text().strip():
                    it.setData(Qt.UserRole, "user")
        finally:
            self._loading = False
        fid = self.family_of(old)
        if first == new or (fid and not self.family_of(new)):
            self._user_fams[new] = fid
            if old in self._user_fam_by:
                self._user_fam_by[new] = self._user_fam_by[old]
        self._user_fams.pop(old, None)
        self._user_fam_by.pop(old, None)
        if old in self._pending_cards:
            self._pending_cards[new] = self._pending_cards.pop(old)

        def moved(key: str) -> str:
            return f"{new}.{key.partition('.')[2]}"

        def keys(*maps: Mapping[str, Any]) -> list[str]:
            return [k for k in {k: None for m in maps for k in m} if k.partition(".")[0] == old]
        for key in keys(self._manual, self._user_bounds):
            origin = self.origin_of(key)
            self._user_bounds.pop(key, None)
            self._pending_origins.pop(key, None)
            self._user_bounds[moved(key)] = self._manual.pop(key, None)
            if origin:
                self._pending_origins[moved(key)] = origin
        for key in keys(self._limits, self._user_limits):
            self._user_limits.pop(key, None)
            self._user_limits[moved(key)] = self._limits.pop(key, (None, None))

    def _fill_raw_row(self, r: int, card: CardInfo) -> None:
        """원본 카드 행: 값 칸을 잠그고 한 칸으로 합쳐 "카드 원본 사용 · <키워드>"를 보인다."""
        for k in range(len(COLUMNS)):
            it = QTableWidgetItem("")
            it.setFlags(it.flags() & ~Qt.ItemIsEditable & ~Qt.ItemIsEnabled)
            it.setBackground(QBrush(QColor(RAW_BG)))
            it.setData(Qt.UserRole, "raw")
            self.table.setItem(r, 2 + k, it)
        first = self.table.item(r, 2)
        first.setText(f"카드 원본 사용 · {short_keyword(card.keyword)} (값 칸 잠금)")
        first.setToolTip(_raw_tip(card))
        self.table.setSpan(r, 2, 1, len(PARAMS))              # 전단의 속도 열은 숨어 있거나 빈 잠긴 칸으로 보인다

    def _mark_default(self, it: QTableWidgetItem) -> None:
        f = QFont(it.font())
        f.setItalic(True)
        it.setFont(f)
        it.setForeground(QBrush(QColor("#7A8594")))
        it.setData(Qt.UserRole, "default")
        it.setToolTip(f"기본값: 확인 후 고치세요. [{self.save_name}] 때 기준값으로 저장됩니다.")

    def _edited(self, it: QTableWidgetItem) -> None:
        if self._loading or it.column() < 2 or it.column() >= C_CARD:
            return
        self._loading = True
        try:
            f = QFont(it.font())
            f.setItalic(False)
            it.setFont(f)
            it.setForeground(QBrush())
            it.setData(Qt.UserRole, "user")
            it.setToolTip("")
            it.setData(GRADE_TIP_ROLE, None)
        finally:
            self._loading = False
        self._grade_cells()                             # 기준값 물리 타당성 색(분류가 있을 때)
        self.refresh_bounds()                           # 초기값을 고치면 자동 범위가 따라 바뀐다(다른 표라 바로 갱신)
        self._update_card_marks()                       # 값 카드 행: 카드 값과 다르면 "수정됨"
        self._user_edit()

    def _committed(self, editor: QWidget) -> None:
        """값 칸 편집을 마쳤다(`itemChanged` 뒤). 기울임 처음 값과 같은 글을 넣으면 칸이 바뀌지 않아 `itemChanged`가 없으므로
        여기서 입력한 값으로 바꾼다 — 그래야 [재료 추천]이 저장 전에도 값 근거로 쓴다(`entered_values`)."""
        it = self.table.itemFromIndex(self.table.indexAt(editor.geometry().center())) or self.table.currentItem()
        if it is not None and 2 <= it.column() < C_CARD and it.data(Qt.UserRole) == "default" and it.text().strip():
            self._edited(it)

    def _user_exact(self) -> dict[tuple[str, str], tuple[str, float]]:
        """사용자 칸 중 정확한 값을 가진 칸(제안 적용 값) {(재료, 파라미터): (보인 글, 값)}."""
        out: dict[tuple[str, str], tuple[str, float]] = {}
        for r, (mat, _md) in enumerate(self._rows):
            for k, (p, _h, _s) in enumerate(COLUMNS):
                it = self.table.item(r, 2 + k)
                if it is not None and it.data(Qt.UserRole) == "user" and it.data(EXACT_TEXT_ROLE) is not None:
                    out[(mat, p)] = (str(it.data(EXACT_TEXT_ROLE)), float(it.data(EXACT_VALUE_ROLE)))
        return out

    def _current_text(self) -> dict[tuple[str, str], tuple[str, bool]]:
        out: dict[tuple[str, str], tuple[str, bool]] = {}
        for r, (mat, _md) in enumerate(self._rows):
            for k, (p, _h, _s) in enumerate(COLUMNS):
                it = self.table.item(r, 2 + k)
                if it is not None:
                    out[(mat, p)] = (it.text().strip(), it.data(Qt.UserRole) == "user")
        return out

    # ---- 읽기
    def set_value(self, material: str, param: str, text: str) -> None:
        r = next(i for i, (m, _md) in enumerate(self._rows) if m == material)
        self.table.item(r, COLUMN_OF[param]).setText(text)

    def cell_text(self, material: str, param: str) -> str:
        r = next(i for i, (m, _md) in enumerate(self._rows) if m == material)
        return self.table.item(r, COLUMN_OF[param]).text()

    def is_default(self, material: str, param: str) -> bool:
        r = next(i for i, (m, _md) in enumerate(self._rows) if m == material)
        return self.table.item(r, COLUMN_OF[param]).data(Qt.UserRole) == "default"

    def empty_columns(self, material: str, params: Iterable[str]) -> list[str]:
        """이 재료 행에서 비어 있는 칸의 열 이름(단위 뺌)."""
        return [_head(p) for p in params if material in self.materials() and not self.cell_text(material, p).strip()]

    def values(self) -> tuple[dict[str, float], list[str], list[str]]:
        """(저장할 기준값 {키: 값(내부 단위)}, 지울 키, 오류 메시지)."""
        vals: dict[str, float] = {}
        clear: list[str] = []
        errs: list[str] = []
        for r, (mat, mode) in enumerate(self._rows):
            if mode == RAW_MODE:
                continue                # 원본 카드 행: 값을 쓰지 않는다(값 쓰기 거부 규칙)
            has_erosion = False
            filled = {p for k, (p, _h, _s) in enumerate(COLUMNS)
                      if self.table.item(r, 2 + k) is not None and self.table.item(r, 2 + k).text().strip()
                      and applicable(mode, p)}
            swift_only = {"swift_k", "swift_e0", "swift_n"} <= filled and not filled & {"hs_sat", "hs_m", "hs_p"}
            row: dict[str, float] = {}
            for k, (p, h, scale) in enumerate(COLUMNS):
                key = f"{mat}.{p}"
                it = self.table.item(r, 2 + k)
                text = it.text().strip() if it is not None else ""
                if not applicable(mode, p):
                    continue            # 이 모델이 안 쓰는 값: 기준값에 있으면 그대로 둔다(모델을 바꿔도 보존)
                if not text:
                    if required(mode, p, swift_only):
                        errs.append(f"{mat} {h.split(' [')[0]}: 필수 값이 비었습니다")
                    else:
                        clear.append(key)
                    continue
                try:
                    v = float(it.data(EXACT_VALUE_ROLE)) if it.data(EXACT_TEXT_ROLE) == text else float(text) / scale
                except ValueError:
                    errs.append(f"{mat} {h.split(' [')[0]}: 숫자가 아닙니다({text})")
                    continue
                vals[key] = v
                row[p] = v
                has_erosion = has_erosion or p in EROSION
            if mode in ("plastic", "plastic_erosion", "auto") and set(row) & set(HARDENING):
                law_in = {p: v for p, v in row.items() if p in (*HARDENING, "sigma_y", "etan")}
                for _name, msg in law_from_params(law_in)[1]:
                    errs.append(f"{mat} 경화식: {msg}")
            if len(set(row) & set(RATE)) == 1:          # 모델 `resolve`와 같은 짝 규칙(하나만 있으면 덱을 만들 수 없다)
                errs.append(f"{mat} 속도 항: C와 p는 함께 넣어야 합니다(하나만 넣으면 덱에 쓸 수 없습니다)")
            if mode == "plastic_erosion" and not has_erosion:
                errs.append(f"{mat}: 탄소성+파단(요소 삭제)에는 파단 값(인장·압축) 중 하나 이상이 필요합니다")
        return vals, clear, errs

    # ---- 탐색 범위
    def _initial(self, r: int, p: str) -> float | None:
        it = self.table.item(r, COLUMN_OF[p])
        text = it.text().strip() if it is not None and it.flags() & Qt.ItemIsEnabled else ""
        try:
            return float(text) if text else None
        except ValueError:
            return None

    def _searched(self, mode: str, p: str) -> bool:
        """이 재료 모델이 탐색하는 계수인가(고정 물성이 아니고 그 모델이 쓴다). 탄성 모델과 원본 카드는 아무것도 탐색하지 않는다."""
        spec = self._specs.get(p)
        return spec is not None and spec.role != "fixed" and mode not in ("elastic", RAW_MODE) and applicable(mode, p) \
            and not unsearchable(mode, p)

    def used_elsewhere(self, key: str, modes: Iterable[str]) -> bool:
        """이 표에는 행이 생길 수 없는 계수인데 그 재료를 `modes`(저장된 PKG·시편들이 쓰는 모델)로 쓰는 곳에서는 탐색하는가.
        그런 계수의 범위와 한계는 여기서 보고 지운 것이 아니므로 저장할 때 남긴다. 값을 비워 행이 사라진 계수는 아니다."""
        mat, _, p = key.partition(".")
        here = p in COLUMN_OF and self._searched(self.row_modes().get(mat, "auto"), p)
        return not here and any(self._searched(mode, p) for mode in modes)

    def key_bounds(self) -> dict[str, tuple[ParameterSpec, KeyBounds]]:
        """표의 현재 초기값으로 계산한 탐색 범위 {키: (spec, 범위)}: 탐색 가능한 계수(고정 물성 제외)이고 초기값이 있는
        칸. 빈 칸이어도 모델이 대신 쓰는 값이 있으면(동적 E ← 정적 E) 그 값을 초기값으로 넣는다."""
        out: dict[str, tuple[ParameterSpec, KeyBounds]] = {}
        self._derived: dict[str, str] = {}
        for r, (mat, mode) in enumerate(self._rows):
            for p in COLUMN_OF:
                if not self._searched(mode, p):
                    continue
                spec = self._specs[p]
                key = f"{mat}.{p}"
                x0 = self._initial(r, p)
                if x0 is None and spec.initial_from in COLUMN_OF:
                    x0 = self._initial(r, spec.initial_from)
                    if x0 is not None:
                        self._derived[key] = _head(spec.initial_from)
                if x0 is None:
                    continue
                dl = self._default_limits.get(key)
                out[key] = (spec, key_bounds(spec, x0, self._manual.get(key), self._limits.get(key),
                                             None if dl is None else (dl.lo, dl.hi)))
        return out

    def _bound_errors(self, key: str, spec: ParameterSpec, b: KeyBounds, label: str | None = None) -> list[str]:
        """범위 오류 + 연질 재료 값 검사(E 22 같은 단위 실수 — 모델 `resolve`와 같은 규칙)."""
        name = key if label is None else label
        out = check_bounds(name, spec, b, self._limit_src(key))
        if b.initial is not None:
            soft = spec.soft_issue(b.initial, self._initial(self._row_of(key.partition(".")[0]), "nu"))
            out += [f"{name}: 초기값 {soft}"] if soft else []
        return out

    def refresh_bounds(self) -> None:
        kb = self.key_bounds()
        self._loading = True
        try:
            self.bounds.clearSpans()
            self.bounds.setRowCount(0)
            self._bound_keys = list(kb)
            for r, (key, (spec, b)) in enumerate(kb.items()):
                self.bounds.insertRow(r)
                mat, _, p = key.partition(".")
                unit = next(h for q, h, _s in COLUMNS if q == p).partition(" [")[2].rstrip("]")
                x0 = "-" if b.initial is None else f"{b.initial:g}"
                if key in self._derived:
                    x0 += f" (= {self._derived[key]})"
                lim_lo, lim_hi = b.limit
                src = SOURCE_KO[b.source] + (f" {auto_rule_text(spec)}" if b.source == "auto" else "")
                origin = self.origin_of(key) if b.source == "manual" else ""
                if origin:
                    src += {"catalog": "(참고값표)", "history": "(과거 피팅 기록)"}.get(origin, "")
                cells = (f"{mat} {_head(p)}" + (f" [{unit}]" if unit else ""), x0, f"{b.lower:g}", f"{b.upper:g}",
                         "" if lim_lo is None else f"{lim_lo:g}", "" if lim_hi is None else f"{lim_hi:g}", src)
                errs = self._bound_errors(key, spec, b)
                for c, text in enumerate(cells):
                    it = QTableWidgetItem(text)
                    if c not in (B_LO, B_HI, B_LIM_LO, B_LIM_HI):
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    if c in (1, B_LO, B_HI, B_LIM_LO, B_LIM_HI):
                        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    side = {B_LIM_LO: 0, B_LIM_HI: 1}.get(c)
                    from_catalog = side is not None and b.limit_origin[side] == "catalog"
                    if (b.source == "manual" and c in (B_LO, B_HI, B_SRC)) or (
                            text and side is not None and not from_catalog):
                        f = QFont(it.font())
                        f.setBold(True)
                        it.setFont(f)
                    if from_catalog:                       # 카탈로그 한계(사용자 한계가 없는 쪽): 회색 기울임
                        f = QFont(it.font())
                        f.setItalic(True)
                        it.setFont(f)
                        it.setForeground(QBrush(QColor(theme.TEXT_FAINT)))
                        it.setData(Qt.UserRole, "catalog")
                    if errs:
                        it.setForeground(QBrush(QColor("#B42318")))
                        it.setToolTip(" / ".join(errs))
                    elif c == 1 and key in self._derived:
                        it.setToolTip(f"값이 비어 있어 모델이 {self._derived[key]} 값을 씁니다. 이 값에서 탐색합니다.")
                    elif c in (B_LO, B_HI):
                        it.setToolTip(f"모델 한계 {model_lower(spec, b.limit, b.initial):g} ~ {spec.upper:g}. 고치면 사용자 지정, 두 칸을 비우면 자동.")
                    elif from_catalog:
                        from ap_pkg_matfit.domain.knowledge.catalog import rule_limit_text
                        dl = self._default_limits.get(key)
                        fam = self._fam_labels.get(getattr(dl, "family_id", ""), getattr(dl, "family_id", ""))
                        mark = rule_limit_text(getattr(dl, "basis", ()), "lower" if side == 0 else "upper")
                        it.setToolTip(f"참고값표 한계({fam}, {LAYER_KO.get(getattr(dl, 'layer', ''), '')})"
                                      f"{' · ' + mark if mark else ''}. "
                                      "입력하면 사용자 한계, 지우면 참고값표 한계로 돌아갑니다.")
                    elif c in (B_LIM_LO, B_LIM_HI):
                        side_ko = "하한" if c == B_LIM_LO else "상한"
                        model = model_lower(spec, b.limit, b.initial) if c == B_LIM_LO else spec.upper
                        it.setToolTip(f"최적화가 절대 넘지 않는 {side_ko}(선택). 비우면 모델 한계 {model:g}. "
                                      "자동 범위도 이 값으로 자릅니다.")
                    self.bounds.setItem(r, c, it)
            for mat in self.raw_materials():               # 원본 카드 재료: 행 대신 회색 한 줄
                r = self.bounds.rowCount()
                self.bounds.insertRow(r)
                for c, text in ((0, f"{mat}.*"), (1, "— 원본 그대로 넣는 카드 고정: 탐색 대상 아님(최적화 피팅 변수에서도 회색)")):
                    it = QTableWidgetItem(text)
                    it.setFlags(Qt.NoItemFlags)
                    it.setForeground(QBrush(QColor(theme.TEXT_FAINT)))
                    it.setData(Qt.UserRole, "raw")
                    self.bounds.setItem(r, c, it)
                self.bounds.setSpan(r, 1, 1, self.bounds.columnCount() - 1)
        finally:
            self._loading = False

    def _bound_edited(self, it: QTableWidgetItem) -> None:
        if (self._loading or it.column() not in (B_LO, B_HI, B_LIM_LO, B_LIM_HI)
                or it.row() >= len(self._bound_keys)):
            return
        if it.column() in (B_LIM_LO, B_LIM_HI):
            self._limit_edited(it.row(), it.column())
            return
        r = it.row()
        key = self._bound_keys[r]
        self._pending_origins.pop(key, None)               # 사람이 고치면 사용자 지정(제안 출처 없음)
        lo_t = self.bounds.item(r, B_LO).text().strip()
        hi_t = self.bounds.item(r, B_HI).text().strip()
        old = self._manual.pop(key, None)
        cur = self.key_bounds().get(key)                   # 직접 정한 값이 없을 때(자동)의 범위
        auto = (cur[1].lower, cur[1].upper) if cur else (float("nan"), float("nan"))
        try:
            lo, hi = (float(t) if t else a for t, a in zip((lo_t, hi_t), auto))
        except ValueError:
            if old is not None:
                self._manual[key] = old
            self._bounds_timer.start()
            return
        # 빈 칸은 그 칸의 자동 값. 한 칸을 비울 때마다 표를 다시 채우므로 두 칸을 차례로 비우면 나머지 칸에는 이미 자동 값이
        # 적혀 있다 — 비운 뒤 두 칸이 모두 자동 값이면 자동으로 되돌린다.
        if not it.text().strip() and all(f"{v:g}" == f"{a:g}" for v, a in zip((lo, hi), auto)):
            self._user_bounds[key] = None
        else:
            self._manual[key] = (lo, hi)
            self._user_bounds[key] = (lo, hi)
        self._user_edit()
        self._bounds_timer.start()

    def _limit_edited(self, r: int, edited: int | None = None) -> None:
        """절대 하한·상한 칸: 빈 칸 = 그쪽 한계 없음(모델 한계, 분류가 있으면 카탈로그 한계). 숫자가 아니면 되돌린다.
        고치지 않은 회색 카탈로그 칸은 사용자 한계가 아니다."""
        key = self._bound_keys[r]
        vals: list[float | None] = []
        for c in (B_LIM_LO, B_LIM_HI):
            cell = self.bounds.item(r, c)
            if c != edited and cell.data(Qt.UserRole) == "catalog":
                vals.append(None)
                continue
            t = cell.text().strip()
            try:
                vals.append(float(t) if t else None)
            except ValueError:
                self._bounds_timer.start()
                return
        lim: Limit = (vals[0], vals[1])
        if lim == (None, None):
            self._limits.pop(key, None)
        else:
            self._limits[key] = lim
        self._user_limits[key] = lim
        self._user_edit()
        self._bounds_timer.start()

    def set_bound(self, key: str, lower: str, upper: str) -> None:
        """테스트·자동화용: 하한·상한 칸 입력(빈 문자열 둘 = 자동으로)."""
        r = self._bound_keys.index(key)
        self.bounds.item(r, B_LO).setText(lower)
        self.bounds.item(r, B_HI).setText(upper)

    def set_limit(self, key: str, lower: str, upper: str) -> None:
        """테스트·자동화용: 절대 하한·상한 칸 입력(빈 문자열 = 그쪽 한계 없음)."""
        r = self._bound_keys.index(key)
        self.bounds.item(r, B_LIM_LO).setText(lower)
        self.bounds.item(r, B_LIM_HI).setText(upper)

    def manual_bounds(self) -> tuple[dict[str, tuple[float, float]], list[str]]:
        """(저장할 사용자 지정 범위 {키: (하한, 상한)}, 오류). 표에 없는 키(값을 비운 계수)는 버린다."""
        kb = self.key_bounds()
        errs = [f"{k}{e}" for k, (spec, b) in kb.items() if b.source == "manual"
                for e in self._bound_errors(k, spec, b, "")]
        return {k: (b.lower, b.upper) for k, (_s, b) in kb.items() if b.source == "manual"}, errs

    def search_limits(self) -> tuple[dict[str, Limit], list[str]]:
        """(저장할 사용자 절대 한계 {키: (하한|None, 상한|None)}, 오류: 한계 형식·초기값·범위가 한계 밖). 표에 없는 키는
        버린다. 카탈로그 한계(사용자 한계가 없는 쪽)는 저장하지 않는다(분류에서 다시 나온다)."""
        kb = self.key_bounds()
        errs = [f"{k}{e}" for k, (spec, b) in kb.items() if b.limited
                for e in self._bound_errors(k, spec, b, "")]
        return {k: self._limits[k] for k in kb if k in self._limits and self._limits[k] != (None, None)}, errs

    def _limit_src(self, key: str) -> str:
        """카탈로그 한계 출처 id(쪽별 병합이 뒤집혔을 때 오류 문구에 붙임). 없으면 ""."""
        dl = self._default_limits.get(key)
        return ", ".join(str(x) for x in getattr(dl, "src", ()) or ())

    def materials(self) -> list[str]:
        return [m for m, _md in self._rows]

    def bound_row_texts(self) -> list[str]:
        """탐색 범위 표 행의 글(칸을 ' | '로 이음, 시험·자동화용)."""
        return [" | ".join(self.bounds.item(r, c).text() for c in range(self.bounds.columnCount())
                           if self.bounds.item(r, c) is not None) for r in range(self.bounds.rowCount())]

    # ---- 재료 제안(단계 22 K2)
    def entered_values(self) -> dict[str, float]:
        """입력한 값 {키: 값(내부 단위)}: 기준값·사용자 입력·카드 값 칸(기본값 칸·숫자 아님·이 모델이 안 쓰는 칸 제외).
        재료 제안의 값 근거로 쓴다(기본값은 재료 키 이름으로 고른 출발점이라 근거가 아니다)."""
        out: dict[str, float] = {}
        for r, (mat, mode) in enumerate(self._rows):
            if mode == RAW_MODE:
                continue
            for k, (p, _h, scale) in enumerate(COLUMNS):
                it = self.table.item(r, 2 + k)
                text = it.text().strip() if it is not None else ""
                if not text or not applicable(mode, p) or it.data(Qt.UserRole) == "default":
                    continue
                try:
                    out[f"{mat}.{p}"] = (float(it.data(EXACT_VALUE_ROLE)) if it.data(EXACT_TEXT_ROLE) == text
                                         else float(text) / scale)
                except (TypeError, ValueError):
                    continue
        return out

    def row_modes(self) -> dict[str, str]:
        """재료 키 → 표 행의 유효 모드(원본 카드 = "card")."""
        return dict(self._rows)

    def origin_of(self, key: str) -> str:
        """범위 출처 표시(catalog | history | ""): 저장 전 제안 적용 > 저장된 출처(사람이 고치지 않은 키만)."""
        if key in self._pending_origins:
            return self._pending_origins[key]
        return self._origins.get(key, "") if key not in self._user_bounds else ""

    def user_limits(self) -> dict[str, Limit]:
        """사용자 절대 한계 {키: (하한|None, 상한|None)} — 저장본 + 저장 전 편집(카탈로그 회색 칸은 빠짐). 재료 제안이
        값·범위를 맞출 때 쓴다(저장 전 한계도 지킨다)."""
        mats = set(self.materials())
        return {k: lim for k, lim in self._limits.items() if lim != (None, None) and k.partition(".")[0] in mats}

    def pending_origins(self) -> dict[str, str]:
        """[PKG 저장] 때 `set_search_bounds(origins=…)`로 넘길 저장 전 범위 출처(제안을 적용하고 고치지 않은 키)."""
        manual = self._manual
        return {k: o for k, o in self._pending_origins.items() if k in manual}

    def remember_pairs(self) -> list[tuple[str, str]]:
        """[PKG 저장] 때 기억할 별칭 (재료 키, family): 제안 창에서 "이 이름 기억"을 켠 행 중 지금 표의 분류가 그
        family인 재료만(재료 키만 — 층 이름·.k 이름은 기억하지 않는다)."""
        mats = set(self.materials())
        return sorted((m, f) for m, f in self._remember.items() if m in mats and self.family_of(m) == f)

    def keep_remember(self, pairs: Iterable[tuple[str, str]]) -> None:
        """별칭 파일 쓰기가 실패한 (재료 키, family)를 `mark_saved` 뒤에도 남긴다 — 파일을 고친 뒤 다음 [PKG 저장]이
        다시 쓴다(버림·다른 기억 설정 적용 전까지)."""
        for mat, fid in pairs:
            self._remember[mat] = fid

    def apply_plan(self, plan: Any) -> int:
        """재료 제안 적용 계획(`ApplyPlan`)을 표의 편집 상태에 넣는다(PKG 미저장): 분류, 기준값(정확한 값으로), 지울 칸,
        사용자 지정 범위 + 출처, 자동으로 되돌릴 범위(`autos`), 기억할 별칭(적용한 재료마다 이번 계획대로 — 이번에 끈
        재료는 이전 적용의 기억도 지운다). 원본 카드 행·이 모델이 안 쓰는 칸·표에 없는 재료는 건너뛴다.
        바꾼 칸 수를 돌려준다."""
        rows = {m: i for i, (m, _md) in enumerate(self._rows)}
        n = 0
        for mat, (fid, by) in sorted(plan.families.items()):
            if mat in rows and fid and fid != self.family_of(mat):
                self._user_fams[mat] = fid
                if by == "agent":                       # 에이전트 제안을 사람이 적용(K5): 저장 때 by agent
                    self._user_fam_by[mat] = "agent"
                else:
                    self._user_fam_by.pop(mat, None)
                self._family_cell(rows[mat], mat)
        self._loading = True
        try:
            for key in plan.clears:
                mat, _, p = key.partition(".")
                it = self._value_item(rows, mat, p)
                if it is None or not it.text().strip():
                    continue
                it.setText("")
                self._mark_user(it)
                n += 1
            for key, v in sorted(plan.values.items()):
                mat, _, p = key.partition(".")
                it = self._value_item(rows, mat, p)
                if it is None:
                    continue
                self._put_value(it, p, float(v), "재료 추천")
                n += 1
        finally:
            self._loading = False
        for key, (lo, hi) in sorted(plan.bounds.items()):
            if key.partition(".")[0] not in rows or self.is_raw(key.partition(".")[0]):
                continue
            self._manual[key] = (float(lo), float(hi))
            self._user_bounds[key] = (float(lo), float(hi))
            self._pending_origins.pop(key, None)
            if plan.origins.get(key):
                self._pending_origins[key] = plan.origins[key]
        for key in getattr(plan, "autos", ()):         # 제안 값 기준 자동 규칙: 사용자 지정 범위를 지운다
            if key.partition(".")[0] not in rows or self.is_raw(key.partition(".")[0]):
                continue
            self._manual.pop(key, None)
            self._user_bounds[key] = None
            self._pending_origins.pop(key, None)
        remember = dict(plan.remember)
        for mat in plan.families:                       # 재료마다 마지막 적용이 이긴다(끄면 이전 기억도 지움)
            if mat not in rows:
                continue
            if mat in remember:
                self._remember[mat] = remember[mat]
            else:
                self._remember.pop(mat, None)
        self._fit_family_column()
        self._refresh_knowledge()
        self._update_card_marks()
        self._user_edit()
        return n

    def apply_estimate(self, values: Mapping[str, float], source: str = "초기값 추정") -> int:
        """[초기값 추정]·[볼 치수로 계산]의 값 {키: 값}을 저장 전 값으로 넣는다. source = 말풍선에 쓰는 단추 이름. 숨은 강성 열을 바꾸면 그 열을 펼친다. 바꾼 칸 수를 돌려준다."""
        rows, n = {m: i for i, (m, _md) in enumerate(self._rows)}, 0
        self._loading = True
        try:
            for key, v in values.items():
                mat, _, p = key.partition(".")
                it = self._value_item(rows, mat, p)
                if it is not None:
                    self._put_value(it, p, float(v), source)
                    n += 1
        finally:
            self._loading = False
        if any(key.partition(".")[2] in VIEWS[self.view].extra for key in values):
            self.extra_check.setChecked(True)
        self._refresh_knowledge()
        self._update_card_marks()
        self._user_edit()
        return n

    def start_value_problem(self, key: str, value: float) -> str:
        """초기값을 `value`로 바꾸면 저장을 막는 이유: 사람이 정한 탐색 범위나 절대 한계 밖(없으면 ""). 자동 범위는 초기값을 따라
        옮겨지므로 문제가 되지 않는다."""
        p, dl = key.partition(".")[2], self._default_limits.get(key)
        if p not in self._specs:
            return ""
        b = key_bounds(self._specs[p], value, self._manual.get(key), self._limits.get(key),
                       None if dl is None else (dl.lo, dl.hi))
        return next(iter(check_bounds(_head(p), self._specs[p], b, self._limit_src(key))), "")

    def _put_value(self, it: QTableWidgetItem, p: str, v: float, source: str) -> None:
        """칸에 정확한 값을 저장 전 값으로 넣는다. source = 말풍선에 쓰는 단추 이름."""
        text = f"{v * next(s for q, _h, s in COLUMNS if q == p):g}"
        it.setText(text)
        self._mark_user(it, source)
        it.setData(EXACT_TEXT_ROLE, text)
        it.setData(EXACT_VALUE_ROLE, v)

    def _value_item(self, rows: Mapping[str, int], mat: str, p: str) -> QTableWidgetItem | None:
        if mat not in rows or p not in COLUMN_OF:
            return None
        r = rows[mat]
        mode = self._rows[r][1]
        if mode == RAW_MODE or not applicable(mode, p):
            return None
        return self.table.item(r, COLUMN_OF[p])

    def _mark_user(self, it: QTableWidgetItem, source: str = "재료 추천") -> None:
        f = QFont(it.font())
        f.setItalic(False)
        it.setFont(f)
        it.setForeground(QBrush())
        it.setData(Qt.UserRole, "user")
        it.setToolTip(f"{source}에서 넣은 값 — [{self.save_name}] 때 기준값으로 저장됩니다.")
        it.setData(GRADE_TIP_ROLE, None)
        it.setData(EXACT_TEXT_ROLE, None)
        it.setData(EXACT_VALUE_ROLE, None)
