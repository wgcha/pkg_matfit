"""2. 모델 탭: 하위 탭 시편 설계(PKG 또는 시편) + 시험 탭(시험 종류 설명서 TestKind가 정한다).

시편 설계 탭은 쪽(`SIDES`)으로 나뉜다: PKG(파라미터 적층 또는 상세 .k 가져오기)와 시편 쪽(테이프 시편 `CouponEditor`, 단계 27
T2-1 · 압축 시편 `CompressionEditor`, 단계 29 C2 — 압축 시편을 받는 시험이 등록됐을 때만 단추·콤보 항목이 생긴다). 재료 표·저장 단추·안내 글을 함께 쓰고, PKG 쪽인지 시편 쪽인지는 `_specimen_side()`, 시편 쪽의 편집기는
`_specimen_editor()`로 묻는다(시편 편집기는 같은 신호·메서드를 가진다). 한쪽을 떠날 때 저장 안 한 편집을 정리하므로(`_leave`)
두 쪽이 함께 미저장일 수 없다. 시편이 있을 때만 [PKG | 시편 …] 단추가 보인다. 시험 탭은 한 쪽만 쓴다(`tab_side`): 그 쪽의
상태·저장·열기를 `PanelContext`로 준다. 안내 글 아래 상태 줄로 시편 라이브러리(단계 40)에서 불러오고 등록한다
(`SpecimenLibraryActions`).

시험 탭 목록·이름 = `TEST_KINDS.model_tabs`, 탭 내용 = 그 탭 시험의 `TestKind.input_panel`로 고른 패널
(`PANEL_FACTORIES`): "jig" = 공용 지그 패널(`JigTestPanel`: 3점굽힘, 새 인장 …), "chit" = 소형충격 시험기
패널(`ChitPanel`), "tape" = 테이프 정적 패널(`TapePanel`), "tape_impact" = 테이프 고속 패널(`TapeImpactPanel`), "tape_shear" =
테이프 고속 전단 패널(`TapeShearPanel`), "compression" = 압축 패널(`CompressionPanel`: 준정적·충격 압축이 한 탭). 모든 시험 패널은 2단계 공통 틀(`TestPanelFrame`)을 쓴다: 단계 표시줄 ① PKG → ② 미리보기·검사 →
③ 시험 레시피 확정, 같은 하위 탭 순서·버튼·상태 배지·3D 미리보기·메쉬 검사. 새 시험이 "jig"이면 이 파일을
고치지 않는다(docs/contracts/test-kind.md §6). 이 페이지는 시험 키로 분기하지 않고 패널에 `PanelContext`
(① PKG 상태·PKG 저장·다시 읽기)를 준다.

PKG·시편 편집 값 검사는 `ProjectService.update_package`가 한다."""
from __future__ import annotations

import math
from dataclasses import replace
from functools import partial
from typing import Any, Callable, Iterable, Mapping, Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSplitter, QStackedWidget, QTabWidget, QToolButton, QWidget)

from ap_pkg_matfit.application.first_specimens import NEW_PACKAGE, add_test, free_id
from ap_pkg_matfit.application.project_service import material_modes_in_use
from ap_pkg_matfit.application.test_setup import add_first_recipe, recipes_of, remove_test
from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, FILL
from ap_pkg_matfit.domain.cohesive import COH_REQUIRED
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (COMPRESSION_TESTS, TAPE_TESTS, is_compression, is_imported, is_layered,
                                           is_specimen, is_tape)
from ap_pkg_matfit.domain.tape_coupon import ARM_DEFAULTS
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind
from ap_pkg_matfit.ui import combo_model as cm
from ap_pkg_matfit.ui import specimen_library_model as sm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages.ball_layer_dialog import BallLayerDialog
from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
from ap_pkg_matfit.ui.pages.compression_editor import CompressionEditor, CompressionPreview
from ap_pkg_matfit.ui.pages.compression_panel import CompressionPanel
from ap_pkg_matfit.ui.pages.coupon_editor import DELETE, FRAME, CouponEditor, CouponPreview
from ap_pkg_matfit.ui.pages.material_cards_page import CardInfo, CardPickDialog, card_fail_text
from ap_pkg_matfit.ui.pages.material_table import CARD_MODE_TIP, MaterialTable
from ap_pkg_matfit.ui.pages.method_panel import jig_test_panel
from ap_pkg_matfit.ui.pages.model_editors import PKG_ID_TIP, PackageEditor, check_package_id, issue_summary
from ap_pkg_matfit.ui.pages.package_import_panel import PackageImportPanel
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO, TODO
from ap_pkg_matfit.ui.pages.specimen_library_actions import SpecimenLibraryActions
from ap_pkg_matfit.ui.pages.tape_impact_panel import TapeImpactPanel
from ap_pkg_matfit.ui.pages.tape_panel import TapePanel
from ap_pkg_matfit.ui.pages.tape_shear_panel import TapeShearPanel
from ap_pkg_matfit.ui.pages.test_panel import PanelContext, ask, ask_save, say
from ap_pkg_matfit.ui.pages.test_tabs import TestTabs
from ap_pkg_matfit.ui.pkg_preview import PkgPreview
from ap_pkg_matfit.ui.view_models import describe_error

# 2단계 입력 화면 종류(TestKind.input_panel) → 시험 탭 패널. 새 전용 패널을 만들면 여기 한 줄을 더한다.
# "jig" = 시험 레시피 연결이 조합 API를 가지면(굽힘) 방법·조합 화면(`MethodTestPanel`), 아니면 공용 지그 패널.
PANEL_FACTORIES: dict[str, Callable[[PanelContext], QWidget]] = {
    "jig": jig_test_panel,
    "chit": lambda ctx: ChitPanel(ctx.app, ctx),
    "tape": TapePanel,
    "tape_impact": TapeImpactPanel,
    "tape_shear": TapeShearPanel,
    "compression": CompressionPanel,
}


SIDES = {"pkg": "PKG", "tape": "테이프 시편", "compression": "압축 시편"}      # 시편 설계 탭의 쪽
TAPE_HINT = "판 두 장 사이에 테이프를 붙인 시편의 치수와 재료를 정합니다."
FRAME_HINT = "창판에 사각 테두리 테이프를 붙인 시편의 치수와 재료를 정합니다."
COMPRESSION_HINT = "원기둥·직육면체·원뿔대 시편의 치수와 재료를 정합니다."
# PKG가 있는가 → '새 PKG ID' 옆 단추의 (글, 설명)
COPY_BUTTON = {True: ("PKG 복사", "지금 PKG(저장본)를 새 ID로 복사해 저장합니다(적층 PKG만)."),
               False: ("새로 만들기", "두 층 PKG를 만들어 저장합니다. 새 PKG ID를 비우면 자동으로 정합니다.")}
NO_ID = "(ID 없음)"              # 예전에 ID 없이 저장된 PKG를 부르는 말
NAME_IT = "이 PKG는 ID가 없습니다. '새 PKG ID' 칸에 ID를 넣고 [PKG 저장]을 누르세요."
NO_PACKAGE = "PKG가 없습니다. [새로 만들기]를 누르세요."
NO_PROJECT = "프로젝트가 없습니다. 1. 환경에서 프로젝트를 먼저 만들거나 여세요."


def _pending_panel(label: str) -> QWidget:
    """입력 화면(패널 만들기)이 아직 없는 시험의 2. 모델 하위 탭 자리."""
    w = QWidget()
    lay = theme.page_layout(w)
    msg = QLabel(f"{label} 시험의 모델 입력 화면은 아직 없습니다.")
    msg.setWordWrap(True)
    theme.muted(msg)
    lay.addWidget(msg)
    lay.addStretch(1)
    return w


def panel_kind(kinds: tuple[TestKind, ...]) -> str:
    """탭의 입력 화면 종류: 전용 패널(“jig” 아님) 시험이 있으면 그것, 없으면 공용 지그 패널("jig")."""
    return next((k.input_panel for k in kinds if k.input_panel != "jig"), "jig")


def side_of(package: Any) -> str:
    """PKG·시편이 보이는 시편 설계 탭의 쪽(`SIDES`)."""
    return "tape" if is_tape(package) else "compression" if is_compression(package) else "pkg"


def tab_side(kinds: Iterable[TestKind]) -> str:
    """시험 탭이 쓰는 시편 설계 탭의 쪽(`SIDES`): 테이프 시편만 받는 시험이면 "tape", 압축 시편만 받으면 "compression"."""
    tests = {k.test_id for k in kinds}
    return "tape" if tests <= set(TAPE_TESTS) else "compression" if tests <= set(COMPRESSION_TESTS) else "pkg"


def _same_geometry(a: Any, b: Any) -> bool:
    """편집기 PKG와 저장본 형상이 같은가(표 표시 자릿수 차이는 무시: 상대 1e-6). 블록(이름·크기·놓이는 곳·dx·dy·오버몰드)과
    층의 소속 블록(Layer.block)도 본다."""
    def close(x: float, y: float) -> bool:
        return math.isclose(float(x), float(y), rel_tol=1e-6, abs_tol=1e-9)
    ab, bb = getattr(a, "blocks", ()), getattr(b, "blocks", ())
    return (close(a.length_mm, b.length_mm) and close(a.width_mm, b.width_mm) and len(a.layers) == len(b.layers)
            and all(la.name == lb.name and la.material == lb.material and close(la.thickness_mm, lb.thickness_mm)
                    and getattr(la, "block", 0) == getattr(lb, "block", 0)
                    for la, lb in zip(a.layers, b.layers))
            and getattr(a, "balls", None) == getattr(b, "balls", None)
            and len(ab) == len(bb)
            and all(x.name == y.name and x.on_block == y.on_block and x.overmold == y.overmold
                    and close(x.length_mm, y.length_mm)
                    and close(x.width_mm, y.width_mm) and close(x.offset_x_mm, y.offset_x_mm)
                    and close(x.offset_y_mm, y.offset_y_mm) for x, y in zip(ab, bb)))


class _ResultLabel(QLabel):
    """저장 단추 아래의 결과 글. 글이 있는 동안 같은 자리의 설명(`hint`)을 가린다: 글이 나와도 아래 칸이 밀리지 않게."""

    def __init__(self, hint: QLabel) -> None:
        super().__init__("")
        self._hint = hint
        self.setWordWrap(True)
        self.setVisible(False)

    def setText(self, text: str) -> None:  # noqa: N802 (Qt 이름)
        super().setText(text)
        self.setVisible(bool(text))
        self._hint.setVisible(not text)


class _PkgSplitter(QSplitter):
    """QSplitter는 heightForWidth를 부모 레이아웃에 전하지 않는다: 스크롤 페이지가 줄바꿈 글의 선호 높이를 몰라 PKG 칸을
    최소 높이로 눌러 버린다(층 표가 1줄로). 보이는 칸들을 지금 나눔 비율의 폭으로 잰 heightForWidth 중 최대를 낸다 —
    가져오기 화면(미리보기 숨김)이면 PKG 카드 하나의 값이다.

    왼쪽 몫(`LEFT_SHARE`): 미리보기가 처음 보일 때 `fit_share`를 켜면 크기가 바뀔 때마다(첫 배치 포함) Qt가 나눈 뒤
    왼쪽을 그 몫으로 다시 맞춘다 — 배치 전 setSizes는 첫 배치에서 칸 최소·선호 폭에 따라 흐트러진다(블록 표가 좁아져
    가로 스크롤). 사용자가 나눔 막대를 끌면 끈다(그 폭 유지)."""

    LEFT_SHARE = 0.6

    def __init__(self, orientation: Qt.Orientation) -> None:
        super().__init__(orientation)
        self.fit_share = False
        self.splitterMoved.connect(lambda *_a: setattr(self, "fit_share", False))

    def fit(self) -> None:
        """두 칸이 다 보이면 왼쪽 `LEFT_SHARE`·오른쪽 나머지로 나눈다(아직 배치 전이면 지금 폭 기준)."""
        if self.count() != 2 or self.widget(1).isHidden():
            return
        total = sum(self.sizes()) or self.width()
        left = round(total * self.LEFT_SHARE)
        self.setSizes([left, total - left])

    def resizeEvent(self, e) -> None:  # noqa: ANN001, N802 (Qt 이름)
        super().resizeEvent(e)
        if self.fit_share:
            self.fit()

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt 이름)
        return True

    def heightForWidth(self, w: int) -> int:  # noqa: N802 (Qt 이름)
        items = [(self.widget(i), s) for i, s in enumerate(self.sizes()) if not self.widget(i).isHidden()]
        if not items:
            return super().heightForWidth(w)
        total = sum(s for _w, s in items) or len(items)
        avail = max(w - self.handleWidth() * (len(items) - 1), 1)
        h = 0
        for wid, s in items:
            ww = max(round(avail * ((s or 1) / total)), wid.minimumSizeHint().width())
            h = max(h, wid.heightForWidth(ww) if wid.hasHeightForWidth() else wid.sizeHint().height(),
                    wid.minimumSizeHint().height())
        return h


class ModelPage(SpecimenLibraryActions, QWidget):
    run_submitted = Signal(str)
    recipe_confirmed = Signal(str, str)       # 어느 시험 패널이든 시험 레시피를 확정함
    cases_changed = Signal()                  # 어느 시험 패널이든 케이스(하중)를 추가·삭제함 → 3·4단계 목록 갱신
    test_added = Signal(str)                  # [+ 시험]이 처음 시편을 만들었거나 만들지 못함, 시험을 뺌(결과 글) → 창 아래 상태 줄
    card_library_requested = Signal()         # 카드 고르기 창 [라이브러리 열기] → 창이 1. 환경 › 재료카드 라이브러리로

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._side = "pkg"                     # 지금 보는 쪽(`SIDES`)
        self._added: frozenset[str] = frozenset()      # [+ 시험]으로 추가한 시험이 쓰는 쪽(시편이 아직 없어도 단추를 보인다)
        self._has = {side: False for side in SIDES}    # 저장된 PKG·테이프 시편·압축 시편이 있는가(프로젝트가 없어도 쪽마다 칸)
        self._no_project = NO_PROJECT          # 프로젝트를 아직 한 번도 읽지 못한 까닭(읽었으면 "")
        self.package_editor = PackageEditor()
        self.pkg_preview = PkgPreview()        # 파라미터 적층(블록 수 1~5)에서 보이는 오른쪽 미리보기·배치 검사
        self.pkg_preview.setVisible(False)
        self._pkg_dirty = False                # PKG 칸 편집이 아직 [PKG 저장]되지 않음
        self._read_changed = False             # 미저장이 사람 편집이 아니라 읽을 때 바뀐 것이다(`PackageEditor.load_changed`)
        self._pkg_loading = False
        self._issue_msg = False                # PKG 메시지 줄이 실시간 검사 문구를 보이는 중
        self._save_failed = False              # 마지막 [PKG 저장]·[시편 저장]이 값 오류로 막혔다
        # ---- PKG: 파라미터 적층(층 두께·재료) 또는 상세 .k 가져오기 중 택1. 한 번 만들어 모든 시험이 같이 쓴다.
        # ---- PKG 고르기·복사(단계 18 E0): 프로젝트 PKG 전부 중 하나를 편집기에 연다
        self._pkg_id: str | None = None        # 편집기에 연 PKG(없으면 첫 적층 PKG)
        # 에이전트 재료 제안(단계 22 K5 §9.4): [적용]했지만 [PKG 저장] 전인 요청 ID → 적용한 재료(적용 대기). 저장이 성공해야
        # 요청을 applied로 기록하고, 버리면(PKG 전환 '버림') 다시 처리 전 제안으로 보인다
        self._agent_waiting: dict[str, tuple[str, ...]] = {}
        self.pkg_combo = QComboBox()
        self.pkg_combo.setToolTip("편집할 PKG(프로젝트 PKG 전부). 저장 안 한 편집이 있으면 먼저 묻습니다.")
        self.pkg_combo.setMinimumWidth(150)
        self.pkg_new_id = QLineEdit()
        self.pkg_new_id.setPlaceholderText("새 PKG ID")
        self.pkg_new_id.setToolTip(PKG_ID_TIP)
        self.pkg_new_id.setMaximumWidth(160)
        self.pkg_copy_btn = QPushButton()       # PKG가 하나도 없으면 [새로 만들기](`COPY_BUTTON`)
        self.confirm_switch: Callable[[str], str] = self._ask_switch   # 미저장 PKG 전환 → "save"/"discard"/"cancel"
        self.kind_combo = QComboBox()
        self.kind_combo.addItem("파라미터 적층(층 두께·재료)", "layered")
        self.kind_combo.addItem("상세 모델 가져오기(패키지 .k)", "imported")
        self.kind_combo.addItem("테이프 시편(DCB·ENF·듀폰)", "tape")      # 고르면 테이프 쪽을 연다(값은 앞의 것으로 되돌림)
        self._kind = "layered"
        self.import_panel = PackageImportPanel(app)
        self.pkg_stack = QStackedWidget()
        self.pkg_stack.addWidget(self.package_editor)
        self.pkg_stack.addWidget(self.import_panel)
        self.coupon_editor = CouponEditor(app)
        self.coupon_preview = CouponPreview(self)      # 테이프 쪽에서 `pkg_preview` 자리에 들어간다
        self.coupon_preview.setVisible(False)
        self._editors: dict[str, Any] = {"tape": self.coupon_editor}      # 시편 쪽 → 편집기(같은 신호·메서드)
        self._previews: dict[str, Any] = {"tape": self.coupon_preview}    # 시편 쪽 → 오른쪽 그림 칸
        self.pkg_save_btn = QPushButton("PKG 저장")
        theme.set_role("primary", self.pkg_save_btn)
        tabs = TEST_KINDS.model_tabs(include_legacy=True)
        kinds_of = {key: tuple(k for k in TEST_KINDS.all() if k.model_tab == key) for key, _l in tabs}
        self._side_of = {key: tab_side(kinds) for key, kinds in kinds_of.items()}      # 시험 탭 → 쓰는 쪽
        # 압축 시편 쪽: 압축 시편을 받는 시험이 카탈로그에 있을 때만 만든다(그 전에는 단추·콤보 항목·편집기가 없어 화면 그대로)
        self.compression_editor: CompressionEditor | None = None
        if "compression" in self._side_of.values():
            self.compression_editor = CompressionEditor(app)
            self.compression_preview = CompressionPreview(self)
            self.compression_preview.setVisible(False)
            self._editors["compression"] = self.compression_editor
            self._previews["compression"] = self.compression_preview
            self.kind_combo.addItem("압축 시편(원기둥·직육면체·원뿔대)", "compression")     # 고르면 압축 쪽을 연다
        self._pkg_hint = ("파라미터로 층을 쌓거나 상세 패키지 .k를 가져옵니다. 저장한 PKG는 "
                          f"{'·'.join(label for key, label in tabs if self._side_of[key] == 'pkg')}에서 조건별로 안착해 씁니다.")
        pkg_card, pl = theme.card(spacing=8)
        self.card_title = QLabel("PKG")
        self.card_title.setObjectName("cardTitle")
        self.side_buttons: dict[str, QToolButton] = {}
        side_group = QButtonGroup(self)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(self.card_title)
        for key, text in SIDES.items():
            if key != "pkg" and key not in self._editors:
                continue
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setProperty("role", "seg")
            b.clicked.connect(lambda _c=False, k=key: self.show_side(k))
            side_group.addButton(b)
            head.addWidget(b)
            self.side_buttons[key] = b
        head.addStretch(1)
        head.addWidget(self.pkg_save_btn)      # 저장과 결과 글은 첫 화면에 늘 보이게 카드 맨 위에 둔다
        pl.addLayout(head)
        self.card_hint = QLabel(self._pkg_hint)
        self.card_hint.setObjectName("cardHint")
        self.card_hint.setWordWrap(True)
        self.pkg_message = _ResultLabel(self.card_hint)
        theme.muted(self.pkg_message)
        pl.addWidget(self.pkg_message)
        pl.addWidget(self.card_hint)
        self.init_library(getattr(app, "specimen_library", None))      # 시편 라이브러리 상태 줄(단계 40)
        pl.addWidget(self.library_bar)
        srow = QHBoxLayout()
        srow.setSpacing(6)
        pkg_label, kind_label = QLabel("PKG"), QLabel("만드는 방법")
        srow.addWidget(pkg_label)
        srow.addWidget(self.pkg_combo, 1)
        srow.addWidget(self.pkg_new_id)
        srow.addWidget(self.pkg_copy_btn)
        pl.addLayout(srow)
        krow = QHBoxLayout()
        krow.addWidget(kind_label)
        krow.addWidget(self.kind_combo)
        krow.addStretch(1)
        pl.addLayout(krow)
        pl.addWidget(self.pkg_stack, 1)
        # 테이프 쪽에서 숨기는 것. 편집기를 쪽마다 숨기므로 서로의 폭·높이에 영향을 주지 않는다
        self._pkg_only: tuple[QWidget, ...] = (pkg_label, self.pkg_combo, self.pkg_new_id, self.pkg_copy_btn,
                                               kind_label, self.kind_combo, self.pkg_stack)
        for ed in self._editors.values():
            pl.addWidget(ed)
        mat_title = QLabel("재료 물성(기준값)")
        mat_title.setObjectName("cardTitle")
        pl.addWidget(mat_title)
        self.material_table = MaterialTable()
        self.material_table.setMinimumHeight(150)
        pl.addWidget(self.material_table)
        self.material_table.edited.connect(lambda: self._pkg_edited())   # 기준값·탐색 범위 편집도 PKG 미저장
        self.material_table.edited.connect(lambda: self._refresh_suggestions())   # 제안 표시 = 창과 같은 입력
        # 재료카드 칸(단계 18 L2): 누르면 카드 고르기 창. `run_pick`은 시험에서 바꿔 끼운다(창 띄우기)
        self.material_table.card_clicked.connect(self.pick_card)
        self.run_pick: Callable[[Any], Any] = lambda dlg: dlg.exec()
        # [재료 추천](단계 22 K2): 재료 제안 창. `run_propose`는 시험에서 바꿔 끼운다(창 띄우기)
        self.material_table.propose_clicked.connect(self.open_proposals)
        self.material_table.ball_clicked.connect(self.open_ball_layer)      # [볼 치수로 계산], 창은 같은 `run_propose`
        self._ball_sizes: dict[str, dict[str, float]] = {}                  # 재료 → 마지막에 넣은 볼 지름·간격(프로그램을 켜 둔 동안)
        # 에이전트 재료 제안 띠의 [보기](단계 22 K5 §9.4): 같은 창(에이전트 행만), 같은 `run_propose`
        self.material_table.agent_proposals_clicked.connect(self.open_agent_proposals)
        self.run_propose: Callable[[Any], Any] = lambda dlg: dlg.exec()
        self._alias_note = ""
        self._aim_note = ""                    # ID를 정한 저장이 대상으로 켠 시험 레시피(저장 결과 글에 붙인다)
        # 저장 전 첫 카드 [적용] 직전의 층 재료 모델(재료 키 → 그 재료 층들 모드): [직접 입력으로] 풀면 되돌린다
        self._modes_before_card: dict[str, tuple[str, ...]] = {}
        self.package_editor.layers_changed.connect(self.refresh_materials)
        self.package_editor.layers_changed.connect(lambda: self._pkg_edited())
        self.package_editor.table.itemChanged.connect(lambda _it: self._pkg_edited())
        # 층 이름·두께·순서·블록 편집도 표의 "제안"을 다시 만든다(이름 = 매칭 입력, 두께·블록 = 적층 위치). 재료 키·모델·
        # 층 수는 layers_changed → refresh_materials가 이미 다시 만든다. 한 번의 편집 묶음을 0 ms 단발로 모은다
        self._sugg_timer = QTimer(self)
        self._sugg_timer.setSingleShot(True)
        self._sugg_timer.setInterval(0)
        self._sugg_timer.timeout.connect(self._refresh_suggestions)
        self.package_editor.edited.connect(self._sugg_timer.start)
        for sp in (self.package_editor.length_spin, self.package_editor.width_spin):
            sp.valueChanged.connect(lambda _v: self._pkg_edited())
        self.package_editor.edited.connect(lambda: self._pkg_edited())
        self.package_editor.issues_changed.connect(self._pkg_issues_changed)
        self.package_editor.block_selected.connect(lambda _k: self._update_preview())
        self.pkg_preview.block_clicked.connect(self.package_editor.select_block)
        for side, ed in self._editors.items():
            ed.leave, ed.unsaved, ed.created = self._leave, self.unsaved_package, self._aim_recipes
            ed.edited.connect(lambda: self._pkg_edited())
            ed.checked.connect(lambda s=side: self._pkg_issues_changed() if self._side == s else None)
            ed.materials_changed.connect(self._coupon_materials_changed)
            ed.opened.connect(self._coupon_opened)
            ed.focused.connect(self._previews[side].diagram.set_focus_key)
        pkg_page = QWidget()
        ppl = theme.page_layout(pkg_page)
        self.pkg_split = _PkgSplitter(Qt.Horizontal)   # 왼쪽 편집, 오른쪽 미리보기(파라미터 적층이면 늘)
        self.pkg_split.setChildrenCollapsible(False)
        self.pkg_split.addWidget(pkg_card)
        self.pkg_split.addWidget(self.pkg_preview)
        self.pkg_split.setStretchFactor(0, 3)
        self.pkg_split.setStretchFactor(1, 2)
        ppl.addWidget(self.pkg_split, 1)
        self.kind_combo.currentIndexChanged.connect(lambda _i: self._kind_changed())
        self.pkg_save_btn.clicked.connect(self.save_package)
        self.pkg_combo.activated.connect(lambda _i: self.select_package(self.pkg_combo.currentData()))
        self.pkg_copy_btn.clicked.connect(lambda: self.copy_package() if self._has["pkg"] else self.new_package())

        # ---- 시험 탭: 목록·이름·내용 = 시험 종류 설명서(TEST_KINDS). 공용 지그 시험인데 자기 탭이 전용 패널인
        # 시험(예전 소형충격 impact.compact@1)과 모르는 시험의 지그·하중은 첫 공용 지그 탭이 가진다(예전과 같다).
        self.sub_tabs = QTabWidget()
        self.pkg_tab_index = self.sub_tabs.addTab(pkg_page, "시편 설계")
        self.test_panels: dict[str, QWidget] = {}
        self.tab_index: dict[str, int] = {}
        jig_tabs = [key for key, _l in tabs if panel_kind(kinds_of[key]) == "jig"]
        claimed = {k.test_id for key in jig_tabs for k in kinds_of[key]}
        for key, label in tabs:
            kind, side = panel_kind(kinds_of[key]), self._side_of[key]
            factory = PANEL_FACTORIES.get(kind)
            if factory is None:
                widget = _pending_panel(label)
            else:
                own = {k.test_id for k in kinds_of[key] if k.input_panel == kind}
                first = bool(jig_tabs) and key == jig_tabs[0]
                ctx = PanelContext(app, key, label, kinds_of[key],
                                   owns=(lambda tid, own=own, first=first: tid in own or (
                                       first and TEST_KINDS.input_panel(tid) == "jig" and tid not in claimed)),
                                   pkg_step=self._pkg_step if side == "pkg" else partial(self._coupon_step, side),
                                   apply_package=lambda side=side: self._apply_side(side),
                                   reload_project=self.reload_project)
                widget = factory(ctx)
                self.test_panels[key] = widget
                widget.pkg_tab_requested.connect(lambda side=side, panel=widget: self._open_design(side, panel))
                widget.recipe_confirmed.connect(self.recipe_confirmed)
                widget.cases_changed.connect(self.cases_changed)
                widget.run_submitted.connect(self.run_submitted)
            self.tab_index[key] = self.sub_tabs.addTab(widget, label)
        self.import_panel.on_changed = self._import_changed
        self.import_panel.on_shown = self.read_library       # 다른 가져온 PKG를 열었거나 연결·장착면·배치를 저장했다
        # 시험기를 쓰는 탭이 둘 이상이면 같은 시험기 파일을 고친다: 패널 → 마지막으로 읽은 시험기 설정
        rig_panels = [p for p in self.test_panels.values() if hasattr(p, "rig_box")]
        self._rigs_seen: dict[QWidget, Any] = dict.fromkeys(rig_panels) if len(rig_panels) > 1 else {}
        for p in self._rigs_seen:
            for signal in (p.rig_box.saved, p.rig_box.imported):
                signal.connect(lambda panel=p: self._rigs_changed(panel))
            self._rigs_seen[p] = self._rig_configs()
        self.sub_tabs.currentChanged.connect(lambda _i: self._sync_rigs())
        # 프로젝트에 든 시험 탭만 보이고, 없는 시험은 탭 줄 끝 [+ 시험]으로 켠다(reload_project가 맞춘다)
        self.test_tabs = TestTabs(self.sub_tabs, app.project_service, self.tab_index)
        self.test_tabs.add, self.test_tabs.remove = self._add_test, self._remove_test
        self.confirm_remove: Callable[[str], bool] = lambda text: ask(self, "시험 빼기", text)
        ppl.insertWidget(0, self.test_tabs.chooser)
        lay = theme.page_layout(self)
        lay.addWidget(self.sub_tabs, 1)
        self.reload_project()

    # ---- 예전 이름(시험·캡처 스크립트 호환). 페이지 동작은 시험 탭 키로 분기하지 않는다.
    @property
    def bend(self) -> Any:
        return self.test_panels.get("bending")

    @property
    def chit(self) -> Any:
        return self.test_panels.get("impact")

    @property
    def bend_tab_index(self) -> int:
        return self.tab_index.get("bending", -1)

    @property
    def impact_tab_index(self) -> int:
        return self.tab_index.get("impact", -1)

    def _each(self, method: str, side: str = "") -> list[Any]:
        """시험 패널마다(side를 주면 그 쪽을 쓰는 패널만) 메서드를 부른다."""
        return [getattr(p, method)() for key, p in self.test_panels.items()
                if hasattr(p, method) and side in ("", self._side_of[key])]

    # ---- 시험기를 함께 쓰는 탭(소형충격·테이프 고속)
    def _rig_configs(self) -> Any:
        """시험기마다의 지금 설정(읽지 못하면 None)."""
        try:
            return tuple((r.model.rig_id, r.config) for r in self._app.rigs.list())
        except Exception:  # noqa: BLE001 - 읽지 못한 까닭은 시험기 칸이 보인다
            return None

    def _rigs_changed(self, panel: QWidget) -> None:
        """이 탭에서 시험기를 저장했거나 새로 등록했다(이 탭은 이미 새 값이다)."""
        self._rigs_seen[panel] = self._rig_configs()
        self._sync_rigs()

    def _sync_rigs(self) -> None:
        """지금 보는 탭이 마지막으로 읽은 뒤 시험기가 바뀌었으면(다른 탭, 라이브러리에서 불러오기) 시험기 칸과 확정 상태를 다시
        읽는다. 고른 시험기와 고치던 칸은 그대로 둔다."""
        panel: Any = self.sub_tabs.currentWidget()
        if panel not in self._rigs_seen or (now := self._rig_configs()) == self._rigs_seen[panel]:
            return
        self._rigs_seen[panel] = now
        panel.rig_box.reload(show=panel.tabs.currentIndex() == panel.tab_index("rig"))
        panel.packages_changed()

    def run_panels(self) -> list[Any]:
        """시험 패널의 실행 진행 위젯(창이 실행 이벤트를 나눠 준다)."""
        return [rp for p in self.test_panels.values() for rp in getattr(p, "run_panels", lambda: [])()]

    # ---- 시편 설계 탭의 쪽: PKG | 시편(테이프 …)
    def _specimen_side(self) -> bool:
        """시편 쪽(PKG가 아닌 쪽)을 보고 있는가. PKG와 시편이 갈리는 곳은 모두 이것으로 먼저 가른다."""
        return self._side != "pkg"

    def _specimen_editor(self) -> Any:
        """지금 쪽의 시편 편집기(PKG 쪽이면 None)."""
        return self._editors.get(self._side)

    def _tape_side(self) -> bool:
        """테이프 시편 쪽을 보고 있는가(테이프만의 재료 검사·안내)."""
        return self._side == "tape"

    @property
    def _open_id(self) -> str:
        """지금 쪽에 연 PKG나 시편의 ID(없으면 "")."""
        ed = self._specimen_editor()
        return ed.coupon_id if ed is not None else self._pkg_id or ""

    @property
    def library_id(self) -> str:
        """라이브러리 상태 줄이 가리키는 것 = 화면에 보이는 PKG나 시편의 ID(없으면 ""). PKG 쪽은 만드는 방법마다 연 PKG가 다를 수 있다."""
        ed = self._specimen_editor()
        if ed is not None:
            return str(ed.coupon_id or "")
        imported = self.kind_combo.currentData() == "imported"
        return str((self.import_panel if imported else self.package_editor).package_id or "")

    def _side_hint(self) -> str:
        """시편 쪽 카드의 안내 글."""
        if self._side == "compression":
            return COMPRESSION_HINT
        return FRAME_HINT if self.coupon_editor.is_frame else TAPE_HINT

    def _sync_side(self) -> None:
        """지금 쪽에 맞는 단추·제목·칸만 보인다. 쪽 단추 줄은 저장된 시편이나 시편을 쓰는 추가한 시험([+ 시험])이 있거나 시편
        쪽을 볼 때만 보이고, 단추는 PKG와 그 시편 쪽만 보인다."""
        spec = self._specimen_side()
        used = {self._side, *self._added, *(s for s in self._editors if self._has[s])}
        row = any(s in self._editors for s in used)
        for key, b in self.side_buttons.items():
            b.setVisible(row and (key == "pkg" or key in used))
            b.setChecked(key == self._side)
        self.card_title.setText("시편 설계" if row else SIDES[self._side])
        self.card_hint.setText(self._side_hint() if spec else self._pkg_hint)
        for w in self._pkg_only:
            w.setVisible(not spec)
        for side, ed in self._editors.items():
            ed.setVisible(side == self._side)
        self.pkg_save_btn.setText("시편 저장" if spec else "PKG 저장")
        text, tip = COPY_BUTTON[self._has["pkg"]]
        self.pkg_copy_btn.setText(text)
        self.pkg_copy_btn.setToolTip(self._no_project or tip)
        self.pkg_save_btn.setToolTip(self._no_project)
        for w in (self.pkg_copy_btn, self.kind_combo):
            w.setEnabled(not self._no_project)
        if self.material_table.view != self._side:
            self.material_table.set_view(self._side)

    def show_side(self, side: str) -> bool:
        """[PKG | 테이프 시편]: 그 쪽을 연다. 저장 안 한 편집이 있으면 먼저 묻고, 취소·저장 실패면 그대로 둔다."""
        ok = side == self._side or self._leave(SIDES[side])
        if ok and side != self._side:
            self._side = side
            say(self.pkg_message, "", "neutral")
            self._modes_before_card.clear()
            ed = self._specimen_editor()
            if ed is not None and not ed.coupon_id:
                ed.show_first()
            self._reload_side()
        else:
            self._sync_side()              # 누른 단추를 지금 쪽으로 되돌린다
        return ok

    def _add_test(self, key: str) -> None:
        """[+ 시험]: 시험을 켜고, 쓸 시편이 하나도 없으면 처음 시편을(`add_test`), 시험 레시피가 하나도 없으면 표준 시험 레시피를
        (`_add_recipe`) 함께 만들어 저장한다. 저장 안 한 편집이 없으면 만든 시편을 시편 설계 탭에 연다. 만든 시편과 다음에 할 일은 시편
        설계 탭과 창 아래 상태 줄에, 시험 레시피는 그 시험 탭에 알린다(추가한 시험 탭이 보이므로)."""
        label, side = self.sub_tabs.tabText(self.tab_index[key]), self._side_of[key]
        try:
            made = add_test(self._app.project_service, key)
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            self._reload_side()
            text = f"{label} 시험을 추가하지 못했습니다 — {describe_error(e)}"
            if key in self.test_tabs.sync():                    # 시험은 켰는데 시편을 만들지 못했다
                text = f"{label} 시험에 쓸 시편을 만들지 못했습니다 — {describe_error(e)}"
            say(self.pkg_message, text, "danger")
            self.test_added.emit(text)
            return
        if made:
            self._show_made(label, side, made)
        self._add_recipe(key, label)

    def _show_made(self, label: str, side: str, made: Sequence[str]) -> None:
        """[+ 시험]이 만든 시편을 시편 설계 탭에 열고 다음에 할 일을 알린다."""
        aimed = "".join(self._aim_recipes(pid) for pid in made)
        busy = self.unsaved_package()
        self._reload_side()
        if not busy:
            self._open_saved(side, made[0])
        self._each("packages_changed", side)
        what, save = ("PKG", "PKG 저장") if side == "pkg" else ("시편", "시편 저장")
        text = (f"{label} 시험에 쓸 {what} {', '.join(made)}을(를) 처음 치수로 만들었습니다. 시편 설계 탭에서 치수와 재료 값을 "
                f"확인하고 [{save}]을 누르세요.{aimed}")
        if not busy:                                            # 저장 안 한 편집을 알리는 중이면 그 글을 둔다
            say(self.pkg_message, text, "success")
        self.test_added.emit(text)

    def show_loaded(self, packages: Sequence[Any], text: str, tone: str) -> None:
        """라이브러리에서 불러온 PKG·시편(`packages`)을 읽고 하나를 연다. 저장 안 한 편집이 있으면 그대로 두고 열지 않는다."""
        aimed = "".join(self._aim_recipes(p.package_id) for p in packages)
        busy = self.unsaved_package()
        self.reload_project()
        if not busy:
            first = next((p for p in packages if side_of(p) == self._side), packages[0])      # 보던 쪽의 것을 먼저
            self._open_saved(side_of(first), first.package_id)
        for side in dict.fromkeys(side_of(p) for p in packages):
            self._each("packages_changed", side)
        say(self.pkg_message, text + aimed + (" 고치던 편집을 저장한 뒤 목록에서 여세요." if busy else ""), tone)

    def show_updated(self, package_id: str, before: Any, text: str) -> None:
        """연 PKG·시편의 저장본이 라이브러리 버전으로 바뀌었다: 다시 읽고, 다시 확정할 시험을 알린다."""
        aimed = self._aim_recipes(package_id, before)
        self.reload_project()
        redo = self._redo_text(sm.noun(self._side))
        say(self.pkg_message, " ".join(filter(None, [text, aimed.strip(), redo])), "warning" if redo else "success")

    def _add_recipe(self, key: str, label: str) -> None:
        """그 시험의 시험 레시피가 하나도 없으면 표준 시험 레시피를 만들어 시험 탭에 보인다. 대상은 [새로 만들기]와 같은 규칙으로 켠다."""
        panel: Any = self.test_panels.get(key)
        library, links = (getattr(self._app, name, None) for name in ("recipe_library", "recipe_links"))
        if library is None or links is None or not hasattr(panel, "show_library_method"):
            return
        try:
            packages = [p for p in self._app.project_service.load().packages if panel.takes(p)]
            made = add_first_recipe(links, library, key, lambda mid: panel.valid_targets(mid, packages))
        except Exception as e:  # noqa: BLE001 - 시험은 이미 켰다. [새로 만들기]로 만들 수 있다
            panel.say(f"표준 시험 레시피를 만들지 못했습니다 — {describe_error(e)}", "danger")
            return
        if made is None:
            return
        if made.error:
            panel.say(f"표준 시험 레시피를 만들지 못했습니다 — {made.error}", "danger")
            return
        panel.show_library_method(made.method_id)
        panel.say(f"{label} 시험의 표준 시험 레시피 {made.method_id}을(를) 만들었습니다. [미리보기]로 모양을 확인하고 "
                  "[시험 레시피 확정]을 누르세요.", "success")

    def _remove_test(self, key: str) -> None:
        """[+ 시험] › [○○ 빼기]: 물어보고 그 시험의 시험 레시피와 함께 뺀다. 시편은 다른 시험도 쓸 수 있어 남긴다."""
        label, links = self.sub_tabs.tabText(self.tab_index[key]), getattr(self._app, "recipe_links", None)
        try:
            recipes = ", ".join(mid for _kind, mid in recipes_of(links, key))
            if not self.confirm_remove(f"{label} 시험을 뺄까요?" + (f" 시험 레시피 {recipes}도 함께 지웁니다." if recipes else "")
                                       + " 시편은 남습니다."):
                return
            remove_test(self._app.project_service, links, key)
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            self.test_added.emit(f"{label} 시험을 빼지 못했습니다 — {describe_error(e)}")
        else:
            self.test_added.emit(f"{label} 시험을 뺐습니다. 시편은 시편 설계 탭에 남아 있습니다.")
            if hasattr(self.test_panels.get(key), "forget_method"):
                self.test_panels[key].forget_method()  # type: ignore[attr-defined]
        self.reload_project()

    def _open_saved(self, side: str, package_id: str) -> None:
        """저장된 PKG·시편을 시편 설계 탭에 연다(저장 안 한 편집이 없을 때 부른다)."""
        self.show_side(side)
        if side == "pkg":
            self._pkg_id = None              # 다시 읽으며 이미 고른 PKG여도 편집기에 연다(가져온 PKG 하나뿐인 프로젝트)
            self.select_package(package_id)
            return
        coupon = self._app.project_service.load().package(package_id)
        if coupon is not None and is_tape(coupon):
            self.coupon_editor.select_kind(coupon.tape.kind if coupon.tape is not None else FRAME)
        self._editors[side].select_coupon(package_id)

    def _open_design(self, side: str, panel: Any = None) -> None:
        """시험 패널에서 시편 설계 탭으로: 그 시험이 쓰는 쪽을 연다. 패널에 보이던 시편을, 테이프에서 그것이 없으면 그 시험이 쓰는
        시편 종류를 연다(저장 안 한 편집이 있으면 고치던 시편 그대로). 쓸 시편이 없다고 하는 시험(`new_specimen`)이면 그 처음 치수의 새
        시편을 연다: 다른 시험의 시편을 고치면 그 시험의 확정이 풀린다."""
        self.sub_tabs.setCurrentIndex(self.pkg_tab_index)
        if not self.show_side(side) or side == "pkg":
            return
        new_specimen = getattr(panel, "new_specimen", lambda: None)
        if new_specimen() is not None and not self.coupon_editor.draft:
            if self._leave("새 시편") and (new := new_specimen()) is not None:      # 고치던 시편을 저장해서 쓸 시편이 생겼을 수 있다
                self.coupon_editor.open_draft(*new)
                say(self.pkg_message, "", "neutral")
            return
        if self.unsaved_package():
            return
        coupon = self._app.project_service.load().package(getattr(panel, "shown_package", None) or "")
        kinds = getattr(panel, "design_kinds", ())
        if side == "tape" and coupon is not None and is_tape(coupon):
            self.coupon_editor.select_kind(coupon.tape.kind if coupon.tape is not None else FRAME)
            self.coupon_editor.select_coupon(coupon.package_id)
        elif side == "tape" and kinds and self.coupon_editor.kind not in kinds:
            self.coupon_editor.select_kind(kinds[0])
        elif coupon is not None and side_of(coupon) == side:
            self._editors[side].select_coupon(coupon.package_id)

    def _coupon_opened(self) -> None:
        """다른 시편을 열었거나 시편을 만들고 지웠다(바로 저장): 재료 표와 그림, 테이프 시험의 대상 시편까지 다시 읽는다."""
        self._modes_before_card.clear()
        say(self.pkg_message, "", "neutral")
        self._reload_side()
        self._each("packages_changed", self._side)

    def _import_changed(self) -> None:
        """상세 모델을 가져왔거나 그 연결·장착면·배치를 고쳤다(바로 저장)."""
        cb = self.pkg_combo
        seen = {cb.itemData(i) for i in range(cb.count())}
        self._fill_pkg_combo()
        self._has["pkg"] = cb.count() > 0
        self._sync_side()
        for i in range(cb.count()):
            if cb.itemData(i) not in seen and (note := self._aim_recipes(cb.itemData(i))):
                say(self.pkg_message, f"PKG {cb.itemData(i)}을(를) 가져왔습니다.{note}", "success")
        self._each("packages_changed")
        self.refresh_materials()

    def _aim_recipes(self, package_id: str, before: Any = None) -> str:
        """새로 저장한 PKG·시편을 대상이 하나도 없는 시험 레시피의 대상으로 켠다(시험 레시피를 먼저 만들었을 때). 고쳐 저장한 시편이면
        `before`(고치기 전)로는 쓸 수 없던 시험에만 켠다: 사람이 끈 대상을 다시 켜지 않는다. 반환 = 안내 글."""
        if getattr(self._app, "recipe_links", None) is None:
            return ""
        try:
            package = self._app.project_service.load().package(package_id)
            aimed = [p.aim(package) for p in self.test_panels.values() if hasattr(p, "aim")
                     and not (before is not None and p.fits(before))]
        except Exception as e:  # noqa: BLE001 - PKG·시편은 이미 저장됐다
            aimed = [([], [e])]
        done = [mid for mids, _failed in aimed for mid in mids]
        failed = [describe_error(e) for _mids, errors in aimed for e in errors]
        return ((f" 시험 레시피 {', '.join(done)}의 대상으로 켰습니다." if done else "")
                + (f" 시험 레시피의 대상으로 켜지 못했습니다 — {' / '.join(failed)}" if failed else ""))

    def _reload_side(self) -> None:
        """프로젝트를 다시 읽어 시편 설계 탭만 채운다(시험 패널은 그대로)."""
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self._load_failed(e)
            return
        self._load_side(m)
        self.refresh_steps()

    def _load_failed(self, e: Exception) -> None:
        """프로젝트를 읽지 못했다. 아직 한 번도 읽지 못했으면(첫 실행) 시편 설계 탭의 단추를 끄고 먼저 할 일을 알린다."""
        if not self._no_project:
            say(self.pkg_message, describe_error(e), "danger")
            return
        missing = isinstance(e, MatfitError) and e.code == ErrorCode.NOT_FOUND
        self._no_project = NO_PROJECT if missing else describe_error(e)
        self._sync_side()
        self._pkg_issues_changed()

    def _leave(self, target: str) -> bool:
        """지금 편집을 떠나도 되는가. 미저장이면 저장/버림/취소를 묻는다(취소·저장 실패면 False)."""
        if not self.unsaved_package():
            return True
        ans = self.confirm_switch(target)
        if ans == "save":
            return self.save_package()
        if ans != "discard":
            return False
        self._discard()
        if self._specimen_side():          # 버린 값이 칸에 남지 않게(PKG 쪽은 다음에 여는 PKG가 채운다)
            self._reload_side()
        return True

    def _discard(self) -> None:
        """저장 안 한 편집을 버린다."""
        self._pkg_dirty = False
        self.material_table.mark_saved()
        self._agent_waiting.clear()        # 버린 적용: 그 에이전트 제안은 다시 처리 전으로 보인다
        self._aim_note = ""                # 이 PKG의 저장 결과 글에 붙일 말이었다

    # ---- 저장 안 된 편집(다시 읽기 전에 지그·하중은 자동 저장, PKG는 화면 값 유지)
    def _pkg_edited(self) -> None:
        if not self._pkg_loading:
            self._pkg_dirty, self._read_changed = True, False
        if self._save_failed and self._specimen_side():   # 저장을 막은 값을 고치는 중이다(저장할 때 다시 검사한다)
            self._save_failed = False
            say(self.pkg_message, "", "neutral")
        self.refresh_steps()
        self._update_preview()

    def _blocks_on(self) -> bool:
        return not self._specimen_side() and self.kind_combo.currentData() != "imported" and self.package_editor.block_mode

    def _preview_on(self) -> bool:
        """오른쪽 미리보기: 파라미터 적층이면 블록 수와 상관없이 보인다(1블록도 같은 화면, 2026-12-15 사용자 요청).
        상세 .k 가져오기 화면은 그대로(미리보기 없음). 프로젝트가 없으면 그릴 것이 없다."""
        return not self._no_project and self.kind_combo.currentData() != "imported"

    def _update_preview(self) -> None:
        """파라미터 적층이면 오른쪽 미리보기(150 ms 모아 다시 그림)·배치 검사 칩을 지금 편집값으로, 가져오기면 숨긴다.
        1블록 칩·제목은 `preview_issues`(같은 검사, 저장 버튼·빨간 칸은 그대로)로 본다. 시편은 치수 그림을 보인다."""
        if not hasattr(self, "pkg_preview"):
            return
        ed = self._specimen_editor()
        pane = self._previews[self._side] if ed is not None else self.pkg_preview
        on = ed is not None or self._preview_on()
        if self.pkg_split.widget(1) is not pane:       # 다른 쪽을 열었다: 오른쪽 칸을 그 쪽 미리보기로 바꾼다
            self.pkg_split.replaceWidget(1, pane).setParent(self)
            pane.setVisible(False)
        was = pane.isVisibleTo(self)
        pane.setVisible(on)
        # 미리보기가 보이면 왼쪽 칸이 좁아진다 — 숨은 가져오기 화면 폭이 왼쪽 최소 폭을 넓히지 않게(탐색 범위 제목은
        # 표 쪽에서 늘 줄바꿈)
        self.pkg_stack.setMinimumWidth(460 if on else 0)
        if not on:
            return
        if not was:                       # 처음 보일 때 왼쪽 60 %(첫 배치 뒤에도 다시 맞춤, 사용자가 끌면 그 폭)
            self.pkg_split.fit_share = True
            self.pkg_split.fit()
        if ed is not None:
            pane.show_coupon(ed, self._pkg_dirty)
            return
        ed = self.package_editor
        try:
            pkg = ed.package()
        except Exception:  # noqa: BLE001 - 미리보기는 보조 표시
            pkg = None
        self.pkg_preview.set_package(pkg, ed.selected_block, ed.preview_issues(), "new" if not self._has["pkg"] else
                                     "unsaved" if self._pkg_dirty else "saved")

    def _pkg_issues_changed(self) -> None:
        """실시간 검사(블록 모드·시편): 오류가 있으면 저장 단추를 끄고 첫 문구 + " 외 N건". 1블록 모드는 늘 켜짐."""
        ed = self._specimen_editor()
        tape = ed is not None
        issues = ed.errors if tape else self.package_editor.issues if self._blocks_on() else ()
        opened = not self._no_project and (ed.saved() is not None if tape else
                                           self._has["pkg"] or self.kind_combo.currentData() == "imported")
        self.package_editor.setEnabled(self._has["pkg"])
        self.pkg_save_btn.setEnabled(opened and not issues)
        self.material_table.setEnabled(opened)
        if self._no_project or issues or not (opened or tape):
            say(self.pkg_message, *((self._no_project, "danger") if self._no_project else
                                    (issue_summary(issues), "danger") if issues else (NO_PACKAGE, "neutral")))
            self._issue_msg = True
        elif self._issue_msg:
            say(self.pkg_message, "", "neutral")
            self._issue_msg = False
        self.refresh_steps()
        self._update_preview()

    @property
    def unsaved(self) -> bool:
        return self._pkg_dirty or any(getattr(p, "unsaved", False) for p in self.test_panels.values())

    def unsaved_edits(self) -> list[tuple[str, Callable[[], bool]]]:
        """창을 떠날 때 물을 저장 안 한 편집: (이름, 저장하기). 저장하지 못하면 그 탭을 보이고 False. 사람이 고친 것이 없는
        미저장(`_read_changed`)은 뺀다."""
        def shown(tab: int, save: Callable[[], bool]) -> bool:
            ok = save()
            if not ok:
                self.sub_tabs.setCurrentIndex(tab)
            return ok
        out = ([(self._open_name(), partial(shown, self.pkg_tab_index, self.save_package))]
               if self.unsaved_package() and (not self._read_changed or self.material_table.dirty) else [])
        for key, p in self.test_panels.items():
            flush = getattr(p, "flush", None) or getattr(p, "flush_jig_edits", None)
            if flush is not None and p.unsaved:
                tab = self.tab_index[key]
                out.append((f"{self.sub_tabs.tabText(tab)} 탭의 시험 레시피·하중", partial(shown, tab, partial(flush, "저장"))))
        return out

    # ---- 단계 표시줄 ① PKG(모든 시험 패널 공통)
    def _pkg_step(self) -> tuple[str, ...]:
        """PKG 편집값이 저장본과 같은가(적층 형상 비교 + 재료 물성·탐색 범위 편집, 가져온 모델은 바꾸면 바로 저장된다).
        시편 쪽을 보고 있으면 PKG는 늘 저장된 상태다(떠날 때 정리했다)."""
        try:
            m = self._app.project_service.load()
        except Exception:  # noqa: BLE001
            return TODO, "시편 설계 탭에서 저장"
        if all(is_specimen(p) for p in m.packages):
            return TODO, "시편 설계 탭에서 저장"
        if self._specimen_side():
            return DONE, "저장됨"
        if self._blocks_on() and self.package_editor.issues:
            return REDO, "입력 오류", self.package_editor.issues[0].message
        if self.material_table.dirty:
            return REDO, "미저장", "재료 물성·탐색 범위 편집을 시편 설계 탭에서 [PKG 저장]"
        if self.kind_combo.currentData() == "imported":
            return DONE, "저장됨"
        saved = m.package(self.package_editor.package_id) if self.package_editor.package_id else None
        try:
            same = saved is not None and _same_geometry(self.package_editor.package(), saved)
        except Exception:  # noqa: BLE001 - 칸이 비었거나 숫자가 아니면 '미저장'
            same = False
        return (DONE, "저장됨") if same else (REDO, "미저장", "시편 설계 탭에서 [PKG 저장]")

    def _coupon_step(self, side: str = "tape") -> tuple[str, ...]:
        """그 쪽 시편의 편집값이 저장본과 같은가(다른 쪽을 보고 있으면 늘 저장된 상태다)."""
        if not self._has.get(side):
            return TODO, "시편 설계 탭에서 저장"
        if self._side == side and self.unsaved_package():
            return REDO, "미저장", "시편 설계 탭에서 [시편 저장]"
        return DONE, "저장됨"

    def refresh_steps(self) -> None:
        self.sync_library_bar()
        if hasattr(self, "test_panels"):
            self._each("refresh_steps")

    def _kind_changed(self) -> None:
        side = self.kind_combo.currentData()
        if side in self._editors:                         # PKG를 만드는 방법이 아니라 시편 쪽으로 가는 입구
            self.kind_combo.blockSignals(True)
            self.kind_combo.setCurrentIndex(self.kind_combo.findData(self._kind))
            self.kind_combo.blockSignals(False)
            self.show_side(side)
            return
        self._kind = self.kind_combo.currentData()
        imported = self.kind_combo.currentData() == "imported"
        self.pkg_stack.setCurrentIndex(1 if imported else 0)
        self.refresh_materials()
        self.read_library()
        self._pkg_issues_changed()

    def _apply_side(self, side: str) -> None:
        """시험 패널의 [미리보기]·[시험 레시피 확정] 전 저장: 그 시험이 쓰는 쪽을 보고 있을 때만(다른 쪽 편집은 건드리지
        않는다). 테이프 시편은 고친 것이 있을 때만(연 시편이 없을 수 있다). 저장 전인 새 시편은 저장하지 않는다: [시편 저장]만
        프로젝트에 만들고 대상으로 켠다."""
        if side == self._side and (side == "pkg" or self.unsaved_package()) and not getattr(self._specimen_editor(), "draft", ""):
            self._apply_package()

    def _apply_package(self) -> None:
        """지금 쪽의 현재 값을 프로젝트에 저장(적층·시편 = 매니페스트 패키지, 가져온 모델 = 연결·장착면·배치)."""
        ed = self._specimen_editor()
        if ed is not None:
            ed.sync_materials()                          # 이름을 고치던 재료 칸 → 재료 표의 행
            ps, gone = self._app.project_service, ed.coupon_id
            m = ps.load()
            made = bool(getattr(ed, "draft", ""))
            if made:
                self._table_input()                      # 표를 저장할 수 없으면 새 시편도 만들지 않는다
                if m.package(gone) not in (None, ed.written):
                    ed.reload(m, keep=True)              # 그새 다른 곳에서 같은 ID를 썼다: 새 시편이 ID를 바꾼다
            elif m.package(gone) is None:                # 다른 곳에서 지운 시편을 말없이 되살리지 않는다
                raise ValueError(f"시편 {gone}이(가) 프로젝트에 없습니다(다른 곳에서 지웠습니다). 필요하면 [새로 만들기]로 "
                                 "다시 만드세요.")
            package = ed.package()
            ps.update_package(package)
            if made:
                ed.written = package                     # 아래에서 재료 값을 쓰다 실패하면 아직 새 시편이다(`draft`가 남는다)
        elif self.kind_combo.currentData() == "imported":
            if not self.import_panel.apply():
                raise ValueError(self.import_panel.message.text() or "가져온 패키지 적용 실패")
        else:
            self._save_layers()
        vals, clear, bounds, limits = self._table_input()
        ps = self._app.project_service
        changes = sorted(self.material_table.link_changes().items())
        # 재료카드 연결 변경: 쓰기 전에 적용할 카드를 모두 검사한다(apply와 같은 검사, 쓰기 없음). 하나라도 못 쓰면
        # 연결·기준값·범위를 하나도 쓰지 않고 멈춘다
        for mat, card in changes:
            if card is not None:
                try:
                    ps.check_material_card(mat, card.card_id)
                except Exception as e:  # noqa: BLE001
                    raise ValueError(card_fail_text(mat, card, e, self.pkg_save_btn.text())) from e
        try:
            # 연결 변경을 먼저(적용 = 그 재료 기준값을 카드 값으로 교체, 해제 = 연결만 뺌)
            for mat, card in changes:
                if card is None:
                    ps.clear_material_card(mat)
                    continue
                try:
                    ps.apply_material_card(mat, card.card_id)
                except Exception as e:  # noqa: BLE001
                    raise ValueError(card_fail_text(mat, card, e, self.pkg_save_btn.text())) from e
            ps.update_baseline(vals, clear)
            # 사용자 지정 범위·절대 한계: 이 표의 재료는 표 기준으로 바꾸고, 다른 재료(다른 패키지)의 지정은 그대로 둔다. 같은
            # 재료라도 다른 PKG·시편이 쓰지만 이 표에는 보일 수 없는 계수(판은 탄성이라 σy 없음 등)는 저장된 대로 둔다.
            # 원본 카드 재료는 범위 표에 없다(탐색 대상 아님): 저장된 설정을 그대로 둔다(연결을 풀면 다시 쓴다).
            mt = self.material_table
            shown = set(mt.materials()) - set(mt.raw_materials())
            m = ps.load()
            uses = material_modes_in_use(m)

            def kept(key: str) -> bool:
                mat = key.partition(".")[0]
                return mat not in shown or mt.used_elsewhere(key, uses.get(mat, ()))
            keep = {k: b for k, b in m.manual_bounds().items() if kept(k)} | bounds
            # 재료 추천으로 넣은 범위의 출처(catalog|history, 단계 22 K2). 그 밖 키는 값이 그대로면 기존 출처를 지킨다
            ps.set_search_bounds([(k, lo, hi) for k, (lo, hi) in sorted(keep.items())], origins=mt.pending_origins())
            keep_lim = {k: lim for k, lim in m.limits().items() if kept(k)} | limits
            ps.set_search_limits([(k, lo, hi) for k, (lo, hi) in sorted(keep_lim.items())])
            self._save_families(ps)
            unsaved_aliases = self._remember_aliases()
        except Exception:
            if changes:          # 연결을 쓰다 멈췄다: 표의 저장 상태(연결·기준값)를 프로젝트에서 다시 읽는다(편집은 남김)
                self.refresh_materials()
            raise
        if ed is not None:
            ed.draft, ed.written = "", None
        self.material_table.mark_saved()
        self.material_table.keep_remember(unsaved_aliases)      # 별칭 쓰기 실패: 다음 [PKG 저장]이 다시 쓴다
        self._modes_before_card.clear()
        self._pkg_dirty = False
        self._settle_agent_requests()                            # 저장 성공 → 적용 대기 요청을 applied로

    def _table_input(self) -> tuple[Any, Any, Any, Any]:
        """재료 표의 (값, 지운 칸, 탐색 범위, 절대 한계). 읽을 수 없는 칸이 있으면 ValueError."""
        mt = self.material_table
        vals, clear, errs = mt.values()
        if errs:
            raise ValueError("재료 물성: " + " / ".join(errs[:3]))
        bounds, berrs = mt.manual_bounds()
        if berrs:
            raise ValueError("탐색 범위: " + " / ".join(berrs[:3]))
        limits, lerrs = mt.search_limits()
        if lerrs:
            raise ValueError("절대 한계: " + " / ".join(lerrs[:3]))
        return vals, clear, bounds, limits

    def _save_layers(self) -> None:
        """적층 PKG의 층·크기 저장. 블록 수를 1로 줄인 저장은 블록 정보를 지운다(편집기만 허용). 예전에 ID 없이 저장된 PKG는
        '새 PKG ID' 칸의 ID로 바꿔 저장한다."""
        ps, pkg = self._app.project_service, self.package_editor.package()
        if pkg.package_id:
            ps.update_package(pkg, allow_drop_blocks=True)
            return
        if not self._has["pkg"]:
            raise ValueError(self._no_project or NO_PACKAGE)
        new = self.pkg_new_id.text().strip()
        why = check_package_id(new, {p.package_id for p in ps.load().packages if not is_specimen(p)})
        if why:
            raise ValueError(why if new else NAME_IT)
        ps.update_package(replace(pkg, package_id=new), allow_drop_blocks=True, names_blank=True)
        self._pkg_id = self.package_editor.package_id = new
        self.package_editor.package_label.setText(new)
        self.pkg_new_id.clear()
        self._aim_note = self._aim_recipes(new)
        self._fill_pkg_combo()

    def save_package(self) -> bool:
        """[PKG 저장]·[시편 저장]: 지금 쪽만 저장하고 그 쪽을 쓰는 시험 패널에 알린다(재확정이 필요한 시험이면 안내). 블록
        모드나 시편에서 실시간 검사 오류가 있으면 저장하지 않는다(False)."""
        ed = self._specimen_editor()
        if self._blocks_on() and self.package_editor.check_now():
            return False
        if ed is not None and not ed.check_now():
            return False
        try:
            before = None if ed is None else self._app.project_service.load().package(ed.coupon_id)
            made = bool(getattr(ed, "draft", ""))
            self._apply_package()
        except Exception as e:  # noqa: BLE001
            # 표 입력 오류(ValueError)는 내용만 보여 준다("INTERNAL: ValueError:" 접두 없이)
            say(self.pkg_message, str(e) if type(e) is ValueError else describe_error(e), "danger")
            self._save_failed = True
            return False
        self._save_failed = False
        if made or before is not None:
            self._aim_note = self._aim_recipes(ed.coupon_id, None if made else before)
        self.reload_project()
        alias_note, self._alias_note = self._alias_note, ""
        aim_note, self._aim_note = self._aim_note, ""
        # 시험 패널에는 늘 알린다(별칭 기억 실패와 무관하게 시편은 저장됐다)
        redo = self._redo_text("시편" if ed is not None else "PKG")
        if ed is not None:
            notes = [aim_note.strip(), redo, *(i.message for i in ed.warnings), *self._missing_note(), alias_note]
            text = " ".join(t if t.endswith(".") else f"{t}." for t in notes if t)
            say(self.pkg_message, f"시편 저장됨 — {text}" if text else "시편 저장됨", "warning" if text else "success")
            return True
        if redo:
            text = f"PKG 저장됨 — {redo}"
        else:
            shown = [label for key, label in self._side_tabs().items() if self.sub_tabs.isTabVisible(self.tab_index[key])]
            text = f"PKG 저장됨 — {'·'.join(shown) or '시험 탭'}에서 씁니다."
        text += aim_note
        if alias_note:                    # 별칭 기억 실패는 저장을 막지 않는다(경고만)
            text += f" {alias_note}"
        say(self.pkg_message, text, "warning" if redo or alias_note else "success")
        return True

    def _side_tabs(self) -> dict[str, str]:
        """지금 쪽을 쓰는 시험 탭의 키 → 이름(패널이 있는 것만)."""
        return {key: self.sub_tabs.tabText(self.tab_index[key]) for key in self.test_panels if self._side_of[key] == self._side}

    def _redo_text(self, what: str) -> str:
        """저장본이 바뀐 것을 지금 쪽의 시험 패널에 알리고, 다시 확정해야 하는 시험이 있으면 그 안내 글."""
        stale = [label for key, label in self._side_tabs().items() if self.test_panels[key].package_saved()]  # type: ignore[attr-defined]
        return (f"확정된 시험 레시피와 형상이 달라졌습니다. {'·'.join(stale)}: [미리보기]로 새 {cm.josa(what, '을/를')} 확인한 뒤 "
                "[시험 레시피 확정]을 다시 누르세요.") if stale else ""

    def _missing_note(self) -> list[str]:
        """저장은 되지만 해석하기 전에 채워야 할 테이프 값(파괴에너지 II는 공개 값이 없어 처음에 비어 있다)."""
        tape = self.coupon_editor.saved() if self._tape_side() else None
        empty = self.material_table.empty_columns(tape.tape_material, COH_REQUIRED) if tape is not None else []
        return [f"테이프의 {'·'.join(empty)}가 비어 있습니다. 해석하기 전에 넣으세요."] if empty else []

    # ---- PKG 고르기·복사(단계 18 E0)
    def _fill_pkg_combo(self, packages: Any = None) -> None:
        """[PKG ▾]: 프로젝트 PKG 전부(가져온 모델은 표시), 지금 연 PKG를 고른다."""
        if packages is None:
            try:
                packages = self._app.project_service.load().packages
            except Exception:  # noqa: BLE001
                return
        cb = self.pkg_combo
        cb.blockSignals(True)
        cb.clear()
        for p in packages:
            if not is_specimen(p):
                cb.addItem(f"{p.package_id} · 가져온 모델" if is_imported(p) else p.package_id or NO_ID, p.package_id)
        i = cb.findData(self._pkg_id)
        cb.setCurrentIndex(i if i >= 0 else (0 if cb.count() else -1))
        cb.blockSignals(False)

    def _ask_switch(self, target: str) -> str:
        """미저장 편집을 어떻게 할지 묻는다. target = 바꿔 열 것(PKG ID, 시편, 다른 쪽), 지금 시편을 지우면 `DELETE`."""
        what, name = ("시편" if self._specimen_side() else "PKG"), self._open_name()
        title, then = (f"{what} 삭제", "삭제할까요?") if target == DELETE else (f"{what} 전환", f"{target}(으)로 바꿀까요?")
        return ask_save(self, title, f"{name} 편집이 저장되지 않았습니다. 저장하고 {then}")

    def _open_name(self) -> str:
        """지금 연 것의 이름: "시편 dcb", "PKG pkg_a"."""
        return f"시편 {self._open_id}" if self._specimen_side() else f"PKG {self.package_editor.package_id or NO_ID}"

    def select_package(self, package_id: str | None) -> bool:
        """[PKG ▾]: 편집기에 그 PKG를 연다. 미저장 편집이 있으면 저장/버림/취소를 묻는다(취소·저장 실패면 그대로)."""
        if package_id is None or package_id == self._pkg_id or not self._leave(package_id or NO_ID):
            self._fill_pkg_combo()
            return False
        try:
            pkg = self._app.project_service.load().package(package_id)
        except Exception as e:  # noqa: BLE001
            say(self.pkg_message, describe_error(e), "danger")
            return False
        if pkg is None:
            self._fill_pkg_combo()
            return False
        self._pkg_id = package_id
        # 앞 PKG에서 저장 전 [적용]한 재료카드의 '첫 모드' 기록은 그 PKG 층의 것이다: 버리거나 저장했으니 비운다(남기면
        # 새 PKG에서 카드를 풀 때 앞 PKG 층 모드로 되돌린다)
        self._modes_before_card.clear()
        if is_layered(pkg):
            self._pkg_loading = True
            try:
                self.package_editor.load(pkg)
                self.kind_combo.setCurrentIndex(self.kind_combo.findData("layered"))
            finally:
                self._pkg_loading = False
            self._pkg_dirty = self._read_changed = bool(self.package_editor.load_changed)
        else:
            self.kind_combo.setCurrentIndex(self.kind_combo.findData("imported"))
            self.import_panel.show_package(package_id)
        self._fill_pkg_combo()
        self.refresh_materials()
        self._update_preview()
        self.read_library()
        self.refresh_steps()
        say(self.pkg_message, *((f"PKG {package_id}을(를) 열었습니다.", "neutral") if package_id else (NAME_IT, "warning")))
        return True

    def unsaved_package(self) -> bool:
        """시편 설계 탭에 저장 안 한 편집이 있다(PKG의 층·크기, 시편의 치수, 재료 물성)."""
        return self._pkg_dirty or bool(getattr(self.material_table, "dirty", False))

    def copy_package(self) -> str | None:
        """[PKG 복사]: 지금 적층 PKG(저장본)를 새 ID로 복사해 저장하고 그 PKG를 연다. 미저장 편집이 있으면 먼저 저장하라고
        안내한다(복사는 저장본 기준)."""
        new = self.pkg_new_id.text().strip()
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            say(self.pkg_message, describe_error(e), "danger")
            return None
        src = m.package(self._pkg_id) if self._pkg_id is not None else None
        if src is None:
            say(self.pkg_message, NO_PACKAGE, "danger")
            return None
        if not src.package_id:
            say(self.pkg_message, NAME_IT, "danger")
            return None
        if not is_layered(src):
            say(self.pkg_message, "가져온 모델 PKG는 복사할 수 없습니다(적층 PKG만).", "danger")
            return None
        if self.unsaved_package():
            say(self.pkg_message, f"PKG {src.package_id} 편집을 먼저 [PKG 저장]하세요(복사는 저장본 기준).", "danger")
            return None
        return self._add_package(m, replace(src, package_id=new),
                                 f"PKG 복사: {src.package_id} → {new}(저장됨).", " 시험 탭 '대상 PKG'에서 켜세요.")

    def new_package(self) -> str | None:
        """[새로 만들기](PKG가 하나도 없을 때): 처음 치수의 두 층 PKG를 만들어 저장하고 편집기에 연다."""
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            say(self.pkg_message, describe_error(e), "danger")
            return None
        new = self.pkg_new_id.text().strip() or free_id("pkg_a", {p.package_id for p in m.packages})
        return self._add_package(m, replace(NEW_PACKAGE, package_id=new),
                                 f"PKG {new}을(를) 만들었습니다. 치수와 재료 값을 확인하고 [PKG 저장]을 누르세요.")

    def _add_package(self, m: Any, pkg: Any, done: str, hint: str = "") -> str | None:
        """새 적층 PKG를 저장하고 연다. 쓸 수 없는 ID면 이유를 보이고 None. `hint` = 대상으로 켠 시험 레시피가 없을 때의 안내."""
        why = check_package_id(pkg.package_id, {p.package_id for p in m.packages if not is_specimen(p)})
        if why:
            say(self.pkg_message, why, "danger")
            return None
        try:
            self._app.project_service.update_package(pkg)
        except Exception as e:  # noqa: BLE001
            say(self.pkg_message, describe_error(e), "danger")
            return None
        self.pkg_new_id.clear()
        self._pkg_id = pkg.package_id
        self.kind_combo.setCurrentIndex(self.kind_combo.findData("layered"))
        note = self._aim_recipes(pkg.package_id)
        self.reload_project()
        say(self.pkg_message, done + (note or hint), "success")
        return pkg.package_id

    def _save_families(self, ps: Any) -> None:
        """재료 분류(단계 22 K1, `_apply_package` 끝): 이 표 재료는 표 기준으로, 다른 재료(다른 패키지)는 그대로.
        값이 그대로인 분류는 주체(user|agent)를 지키고, 바뀐 분류는 사람(user)."""
        if getattr(self._app, "knowledge", None) is None:
            return
        mt = self.material_table
        saved = {f.material: f for f in ps.load().material_families}
        shown = set(mt.materials())
        out: dict[str, tuple[str, str]] = {m: (f.family_id, f.by) for m, f in saved.items() if m not in shown}
        for m, fid in mt.families().items():
            old = saved.get(m)
            pending = mt.family_by(m)                  # 에이전트 제안을 적용한 분류(K5)는 by agent
            if pending is not None and not (old is not None and old.family_id == fid):
                out[m] = (fid, pending)
            else:
                out[m] = (fid, old.by if old is not None and old.family_id == fid else "user")
        if out != {m: (f.family_id, f.by) for m, f in saved.items()}:
            ps.set_material_families(out)

    def _remember_aliases(self) -> list[tuple[str, str]]:
        """재료 제안 창에서 "이 이름 기억"을 켠 행(사람이 확정한 분류)의 재료 키를 사용자 별칭 파일에 쓴다(단계 22 K2,
        `_apply_package` 끝 — 저장할 때만). 쓰기 실패는 PKG 저장을 막지 않고 경고만 남기며, 쓰지 못한 쌍을 돌려준다
        (표가 저장 뒤에도 들고 있다가 다음 [PKG 저장]에서 다시 쓴다)."""
        kn = getattr(self._app, "knowledge", None)
        pairs = self.material_table.remember_pairs()
        if kn is None or not pairs:
            return []
        try:
            kn.remember_aliases(pairs)
        except Exception as e:  # noqa: BLE001
            self._alias_note = f"이름 기억(다른 이름 파일 쓰기) 실패: {describe_error(e)}"
            return pairs
        return []

    def _propose_context(self) -> dict[str, Any]:
        """재료 추천 입력: 재료 표의 저장 전 상태(입력 값·분류·PKG·재료·카드·사용자 절대 한계, 가져온 모델 여부)."""
        from ap_pkg_matfit.domain.knowledge.proposal import CardRef
        mt = self.material_table
        ed = self._specimen_editor()
        imported = ed is None and self.kind_combo.currentData() == "imported"
        package = ed.package() if ed is not None else self.package_editor.package() if not imported else None
        cards = {}
        for mat in mt.materials():
            c = mt.card_of(mat)
            cards[mat] = None if c is None else CardRef(c.kind, c.name, c.mode)
        return {"pending_values": mt.entered_values(), "pending_families": mt.families(), "package": package,
                "materials": mt.materials(), "cards": cards, "limits": mt.user_limits(), "imported": imported}

    def open_proposals(self) -> Any:
        """[재료 추천]: 지금 PKG 재료 키마다 분류·값·범위 제안 창. [적용]하면 체크한 행을 표에 넣는다(PKG 미저장)."""
        from ap_pkg_matfit.application.material_advisor import MaterialAdvisor
        from ap_pkg_matfit.ui.pages.material_propose import MaterialProposeDialog
        kn = getattr(self._app, "knowledge", None)
        if kn is None:
            say(self.pkg_message, "재료 참고값표를 쓸 수 없습니다.", "danger")
            return None
        mt = self.material_table
        advisor = MaterialAdvisor(kn, self._app.project_service)
        pkg_id = self._open_id
        try:
            ctx = self._propose_context()
            proposals = advisor.propose(pkg_id, **ctx)
        except Exception as e:  # noqa: BLE001
            say(self.pkg_message, describe_error(e), "danger")
            return None
        specimen = self._specimen_editor() is not None
        if not proposals:
            say(self.pkg_message, f"제안할 재료가 없습니다({'시편' if specimen else 'PKG'}에 재료 이름이 없습니다).", "warning")
            return None
        options = list(mt.family_options())
        values, _clear, _errs = mt.values()
        now_bounds = {k: (b.lower, b.upper, b.source) for k, (_s, b) in mt.key_bounds().items()}
        dlg = MaterialProposeDialog(proposals, options, values,
                                    lambda mat, fid: advisor.proposal_for(pkg_id, mat, fid, **ctx), self,
                                    current_bounds=now_bounds, save=self.pkg_save_btn.text(), specimen=specimen)
        self.run_propose(dlg)
        if not dlg.applied:
            return dlg
        plan = advisor.apply_plan(dlg.selected(), dlg.remember())
        if not plan.families:
            say(self.pkg_message, "적용한 제안이 없습니다.", "neutral")
            return dlg
        n = mt.apply_plan(plan) + len(plan.bounds) + len(plan.autos)
        say(self.pkg_message, f"재료 추천 {len(plan.families)}개 적용(값·범위 {n}칸) — "
                              f"[{self.pkg_save_btn.text()}]을 누르면 저장됩니다.", "warning")
        return dlg

    # ---- 에이전트 재료 제안(단계 22 K5 §9.4)
    def _agent_rows(self, advisor: Any, kn: Any, ctx: Mapping[str, Any]
                    ) -> tuple[list[Any], list[str], list[str], dict[str, str]]:
        """처리 전 제안 요청(최신 먼저, 적용 대기 요청 제외) → (재료마다 가장 최근 제안을 지금 상태로 다시 만든 행, 뺀 이유,
        읽은 요청 ID, 재료 → 그 행을 낸 요청 ID).
        다시 만들 수 없는 제안(그 사이 family가 없어짐·값이 지금 한계 밖·재료가 표에 없음)은 이유와 함께 뺀다."""
        from dataclasses import replace as _replace
        reqs = [r for r in kn.agent_proposals(self._open_id)
                if str(r.get("request_id")) not in self._agent_waiting]
        try:
            now_hash = self._app.project_service.manifest_hash()
        except Exception:  # noqa: BLE001
            now_hash = ""
        rows: list[Any] = []
        skipped: list[str] = []
        by_mat: dict[str, str] = {}
        seen: set[str] = set()
        shown = set(self.material_table.materials())
        for req in reqs:
            changed = bool(now_hash) and req.get("manifest_hash") != now_hash
            for it in req.get("items") or []:
                if not isinstance(it, Mapping):
                    continue
                mat, fid = str(it.get("material") or ""), str(it.get("family_id") or "")
                if not mat or mat in seen:
                    continue
                seen.add(mat)
                by_mat[mat] = str(req.get("request_id") or "")
                if mat not in shown:
                    skipped.append(f"{mat}: 지금 PKG 표에 없는 재료 이름")
                    continue
                vals = it.get("values") if isinstance(it.get("values"), Mapping) else {}
                note = " ".join(str(it.get("note") or "").split())[:300]
                try:
                    p = advisor.agent_proposal(self._open_id, mat, fid,
                                               confidence=str(it.get("confidence") or "medium"),
                                               values={str(k): float(v) for k, v in vals.items()}, note=note, **ctx)
                except Exception as e:  # noqa: BLE001 - 지금 상태로 검사해 안 되면 그 제안만 뺀다
                    skipped.append(f"{mat}: {describe_error(e)}")
                    continue
                if changed:
                    p = _replace(p, notes=(*p.notes, "제안 뒤 프로젝트가 바뀜 — 지금 값과 비교해 확인하세요"))
                rows.append(p)
        return rows, skipped, [str(r.get("request_id")) for r in reqs if r.get("request_id")], by_mat

    def _mark_requests(self, kn: Any, request_ids: Sequence[str], reqs_by_mat: Mapping[str, str],
                       applied: Iterable[str]) -> None:
        """창을 처리한 뒤: 적용한 행이 있는 요청은 적용 대기(`_agent_waiting` — [PKG 저장]이 성공해야 applied), 보여 준
        나머지 요청은 dismissed."""
        applied = list(applied)
        done = {reqs_by_mat[m] for m in applied if m in reqs_by_mat}
        for rid in request_ids:
            if rid in done:
                self._agent_waiting[rid] = tuple(sorted(m for m in applied if reqs_by_mat.get(m) == rid))
                continue
            try:
                kn.mark_proposal(rid, "dismissed")
            except Exception:  # noqa: BLE001 - 이미 처리된 요청 등: 띠만 다시 센다
                pass

    def _settle_agent_requests(self) -> None:
        """[PKG 저장] 성공 뒤(`_apply_package` 끝): 적용 대기 요청을 applied로 기록하고 띠를 다시 센다."""
        if not self._agent_waiting:
            return
        kn = getattr(self._app, "knowledge", None)
        waiting, self._agent_waiting = self._agent_waiting, {}
        for rid in sorted(waiting):
            try:
                kn.mark_proposal(rid, "applied")
            except Exception:  # noqa: BLE001 - 이미 처리된 요청 등(다른 창이 먼저 처리): 띠만 다시 센다
                pass
        try:
            self.refresh_agent_band()
        except Exception:  # noqa: BLE001 - 알림 띠는 보조
            self.material_table.set_agent_proposals(0)

    def refresh_agent_band(self) -> int:
        """PKG 재료 표 위 띠: 지금 프로젝트·지금 PKG의 처리 전 에이전트 제안을 지금 상태로 다시 검사한 행 수(창에 보일
        행 — 띠 건수 = 창의 행 수), 다시 검사해 뺀 제안 수, 적용 대기 재료 수."""
        kn = getattr(self._app, "knowledge", None)
        n = skipped = 0
        if kn is not None and self._open_id:
            from ap_pkg_matfit.application.material_advisor import MaterialAdvisor
            if any(str(r.get("request_id")) not in self._agent_waiting for r in kn.agent_proposals(self._open_id)):
                rows, skip, _rids, _by = self._agent_rows(MaterialAdvisor(kn, self._app.project_service), kn,
                                                          self._propose_context())
                n, skipped = len(rows), len(skip)
        waiting = sum(len(m) for m in self._agent_waiting.values())
        self.material_table.set_agent_proposals(n, skipped=skipped, waiting=waiting)
        return n

    def open_agent_proposals(self) -> Any:
        """띠의 [보기]: 에이전트 제안 행만 있는 재료 제안 창. [적용]하면 체크한 행을 표에 넣고(분류 주체 agent, PKG
        미저장) 적용한 재료가 있는 요청은 적용 대기([PKG 저장]이 성공하면 applied), 나머지 읽은 요청은 dismissed.
        [닫기]면 모두 dismissed. 별칭은 쓰지 않는다."""
        from ap_pkg_matfit.application.material_advisor import MaterialAdvisor
        from ap_pkg_matfit.ui.pages.material_propose import MaterialProposeDialog
        kn = getattr(self._app, "knowledge", None)
        if kn is None:
            return None
        mt = self.material_table
        advisor = MaterialAdvisor(kn, self._app.project_service)
        pkg_id = self._open_id
        try:
            ctx = self._propose_context()
            rows, skipped, rids, reqs_by_mat = self._agent_rows(advisor, kn, ctx)
        except Exception as e:  # noqa: BLE001
            say(self.pkg_message, describe_error(e), "danger")
            return None
        options = list(mt.family_options())
        values, _clear, _errs = mt.values()
        now_bounds = {k: (b.lower, b.upper, b.source) for k, (_s, b) in mt.key_bounds().items()}
        dlg = MaterialProposeDialog(rows, options, values,
                                    lambda mat, fid: advisor.proposal_for(pkg_id, mat, fid, **ctx), self,
                                    current_bounds=now_bounds, agent=True, skipped=skipped,
                                    save=self.pkg_save_btn.text(), specimen=self._specimen_editor() is not None)
        self.run_propose(dlg)
        applied: list[str] = []
        if dlg.applied:
            plan = advisor.apply_plan(dlg.selected(), ())
            if plan.families:
                n = mt.apply_plan(plan) + len(plan.bounds) + len(plan.autos)
                applied = list(plan.families)
                say(self.pkg_message, f"AI 에이전트 재료 제안 {len(plan.families)}개 적용(값·범위 {n}칸) — "
                                      f"[{self.pkg_save_btn.text()}]을 누르면 저장되고 제안이 처리됩니다(그 전에는 적용 "
                                      "대기).", "warning")
        self._mark_requests(kn, rids, reqs_by_mat, applied)
        self.refresh_agent_band()
        return dlg

    def _knowledge_context(self, m: Any) -> None:
        """재료 표에 카탈로그 family 목록·판정·카탈로그 한계·분류·제안을 넘긴다(지식 서비스가 없으면 아무것도 안 함)."""
        kn = getattr(self._app, "knowledge", None)
        if kn is None:
            return
        try:
            cat = kn.catalog()
            order = [g for g, _label in cat.groups]
            options = [(f.family_id, f.label_ko, cat.group_label(f.group))
                       for f in sorted(cat.families, key=lambda f: (order.index(f.group) if f.group in order else 99,
                                                                     f.label_ko))]
            self.material_table.set_knowledge(
                options, lambda fams, vals, mats: kn.check_values(fams, vals, materials=mats),
                kn.default_limits, kn.status_line())
            assigned = {f.material: f.family_id for f in m.material_families}
            # 제안 표시는 행을 채운 뒤 재료 제안 창과 같은 입력으로 만든다(`_refresh_suggestions`)
            self.material_table.set_families(assigned, self.material_table.suggestions())
        except Exception as e:  # noqa: BLE001 - 카탈로그 오류는 분류 칸만 잃는다(기본 카탈로그 오류는 프로그램 오류)
            msg = f"재료 참고값표를 읽지 못했습니다 — 재료 종류·물리 타당성 표시 없음: {describe_error(e)}"
            self.material_table.set_knowledge((), status=(msg, ""))      # 표 아래 줄에 이유를 남긴다
            say(self.pkg_message, msg, "danger")

    def open_ball_layer(self, material: str) -> Any:
        """볼 치수 창을 열고 계산한 채움 비율을 재료 표에 넣는다(저장은 [PKG 저장])."""
        mt = self.material_table
        if material not in mt.ball_materials():
            return None
        height = next(la.thickness_mm for la in self.package_editor.layers()
                      if la.material == material and la.material_model == BALL_LAYER)
        dlg = BallLayerDialog(material, mt.row_values(material),
                              {**self._ball_sizes.get(material, {}), "height": height}, self)
        if self.run_propose(dlg) and dlg.fill is not None:
            self._ball_sizes[material] = {k: v for k, v in dlg.sizes().items() if k != "height"}
            mt.apply_estimate({f"{material}.{FILL}": dlg.fill}, self.material_table.ball_btn.text())
        return dlg

    def refresh_materials(self) -> None:
        """재료 물성 표 행: 적층 = 층 표 재료 키·모델, 가져온 모델 = 연결한 재료 키(모델 자동), 시편 = 편집기가 정한 줄."""
        if not hasattr(self, "material_table"):
            return
        defaults = None
        ed = self._specimen_editor()
        if ed is not None:
            rows, defaults = ed.material_rows(), self._coupon_defaults() if self._tape_side() else ed.material_defaults()
        elif self.kind_combo.currentData() == "imported":
            keys = sorted({lk.material for lk in self.import_panel.links() if lk.mode == "link" and lk.material})
            rows = [(k, "auto") for k in keys]
        else:
            rows = self.package_editor.material_rows()
        try:
            m = self._app.project_service.load()
            base = m.baseline.as_dict()
            self.material_table.set_bounds_context(self._app.project_service.material_specs(), m.manual_bounds(),
                                                   m.limits(), m.origins())
            self.material_table.set_cards(self._saved_cards(m))
            self._knowledge_context(m)
        except Exception:  # noqa: BLE001
            base = {}
        self.material_table.set_rows(rows, base, defaults)
        self._sync_card_notes()
        self._refresh_suggestions()
        try:
            self.refresh_agent_band()
        except Exception:  # noqa: BLE001 - 알림 띠는 보조
            self.material_table.set_agent_proposals(0)

    def _coupon_materials_changed(self, renamed: Sequence[tuple[str, str]]) -> None:
        """시편의 재료 이름을 바꿨다((옛 이름, 새 이름), …): 새 이름이 프로젝트에 없는 재료면 표에 있던 값을 옮긴다. 이미 있는
        재료면 그 재료의 값을 보인다(값은 이름으로 함께 쓴다)."""
        mt = self.material_table
        try:
            m = self._app.project_service.load()
            known = set(material_modes_in_use(m)) | {k.partition(".")[0] for k in m.baseline.as_dict()}
        except Exception:  # noqa: BLE001 - 읽지 못하면 옮기지 않는다(표는 아래에서 다시 채운다)
            known = {b for _a, b in renamed}
        for old, new in renamed:
            if new not in known or mt.renamed_from(old) == new:       # 뒤쪽: 방금 바꾼 이름을 되돌렸다
                mt.rename_material(old, new)
        self.refresh_materials()

    def _coupon_defaults(self) -> dict[str, dict[str, float]]:
        """테이프 시편 재료의 기본값(판 = 알루미늄, 테이프 = 참고값표 대표값). 참고값표를 못 쓰면 판만."""
        c = self.coupon_editor.coupon()
        if c is None:
            return {}
        try:
            return self._app.knowledge.coupon_defaults(c)
        except Exception:  # noqa: BLE001 - 기본값은 보조(빈 칸이면 사람이 넣는다)
            return {c.tape_material: {}, c.arm_material: dict(ARM_DEFAULTS)}

    def _refresh_suggestions(self) -> None:
        """재료 표 분류 칸의 "제안: … — 확인 필요" = [재료 추천] 창과 같은 분류(`MaterialAdvisor.suggestions` — 같은
        표 상태 입력·같은 `classify`, 단계 22 K2 최종 검증). 행을 다시 채울 때와 표를 고칠 때 다시 만든다."""
        kn = getattr(self._app, "knowledge", None)
        mt = self.material_table
        if kn is None or not mt.family_options():
            return
        from ap_pkg_matfit.application.material_advisor import MaterialAdvisor
        try:
            ctx = self._propose_context()
            ctx.pop("limits", None)
            sugg = MaterialAdvisor(kn, self._app.project_service).suggestions(self._open_id, **ctx)
        except Exception:  # noqa: BLE001 - 제안 표시는 보조(못 만들면 표시 없음, 창은 열 때 오류를 보인다)
            sugg = {}
        mt.set_suggestions(sugg)

    # ---- 재료카드(단계 18 L2): 칸 누르기 → 고르기 창 → 표만 바꿈(PKG 미저장), [PKG 저장] 때 연결 반영
    def _saved_cards(self, m: Any) -> dict[str, CardInfo]:
        """프로젝트에 저장된 연결 → 표 카드 요약(프로젝트 사본 card.json). 사본을 못 읽으면 ID만. 이름은 라이브러리
        이름을 쓴다(1. 환경에서 바꾼 이름, 라이브러리에 없으면 사본 이름)."""
        out: dict[str, CardInfo] = {}
        for lk in getattr(m, "material_cards", ()):
            try:
                got = self._app.project_service.material_card(lk.material)
                out[lk.material] = CardInfo.from_entry(got[1])
            except Exception:  # noqa: BLE001 - 사본 손상: 이름 대신 ID, 저장 때 다시 적용하라는 오류가 난다
                out[lk.material] = CardInfo(lk.card_id, lk.card_id, lk.kind, "", lk.mode)
        names = self._library_names({c.card_id for c in out.values()})
        return {mat: (replace(c, name=names[c.card_id]) if c.card_id in names else c) for mat, c in out.items()}

    def _library_names(self, card_ids: set[str]) -> dict[str, str]:
        """card_id → 라이브러리 이름(라이브러리가 없거나 그 카드가 없으면 뺀다)."""
        lib = getattr(self._app, "material_cards", None)
        out: dict[str, str] = {}
        for cid in sorted(card_ids) if lib is not None else ():
            try:
                name = lib.get(cid).name
            except Exception:  # noqa: BLE001 - 없거나 손상: 지금 이름 유지
                name = ""
            if name:
                out[cid] = name
        return out

    def refresh_card_names(self) -> None:
        """1. 환경 › 재료카드 라이브러리에서 이름 등이 바뀌었다: 표의 카드 이름만 다시 읽는다(저장 전 값·적용 그대로)."""
        mt = self.material_table
        mt.rename_cards(self._library_names(mt.card_ids()))

    def _sync_card_notes(self) -> None:
        """층 표 재료 모델 칸 툴팁: 카드가 연결된 재료 키 = '재료카드 연결: 카드가 모델을 정함'."""
        if self._specimen_side():
            return
        mt = self.material_table
        self.package_editor.set_card_notes({mat: CARD_MODE_TIP for mat in mt.materials()
                                            if mt.card_of(mat) is not None})

    def pick_card(self, material: str) -> None:
        """재료카드 칸을 눌렀다: 카드 고르기 창(라이브러리 목록에서 할당만) → [적용]/[직접 입력으로].
        [라이브러리 열기]는 아무것도 바꾸지 않고 `card_library_requested`로 올린다(표 편집은 그대로 남음)."""
        lib = getattr(self._app, "material_cards", None)
        if lib is None:
            say(self.pkg_message, "재료카드 라이브러리를 쓸 수 없습니다(1. 환경 › 재료카드 라이브러리).", "danger")
            return
        cur = self.material_table.card_of(material)
        dlg = CardPickDialog(lib, material, cur.card_id if cur is not None else "", self)
        dlg.library_requested.connect(self.card_library_requested)
        self.run_pick(dlg)
        if dlg.action == "apply" and dlg.choice is not None:
            self.apply_card(material, CardInfo.from_entry(dlg.choice))
        elif dlg.action == "clear":
            self.apply_card(material, None)

    def apply_card(self, material: str, card: CardInfo | None) -> None:
        """표만 바꾼다(PKG 미저장): 값 카드면 값을 채우고 그 재료 층들의 재료 모델을 카드 mode로(층 표 모델 칸),
        원본 카드면 값 칸을 잠근다. None = 직접 입력으로(연결 해제)."""
        if self._specimen_side():
            if self._coupon_card_ok(material, card):
                self.material_table.apply_card(material, card)
                self._say_card(material, card)
            return
        ed = self.package_editor
        if card is not None:            # 저장 전 첫 [적용] 직전 모드를 기억(카드를 바꿔 끼워도 첫 모드가 되돌릴 곳)
            self._modes_before_card.setdefault(material, ed.material_modes(material))
        self.material_table.apply_card(material, card)
        if card is not None and card.kind == "value":
            ed.set_material_mode(material, card.mode)
        elif card is None and material in self._modes_before_card:
            ed.restore_material_modes(material, self._modes_before_card.pop(material))
        self._sync_card_notes()
        self._say_card(material, card)

    def _say_card(self, material: str, card: CardInfo | None) -> None:
        what = "직접 입력으로 돌림" if card is None else f"카드 {card.name}({card.label}) 적용"
        say(self.pkg_message, f"{material}: {what} — [{self.pkg_save_btn.text()}]을 누르면 저장됩니다.", "warning")

    def _coupon_card_ok(self, material: str, card: CardInfo | None) -> bool:
        """시편이 쓸 수 있는 카드인가(저장 때와 같은 검사). 못 쓰면 이유를 보인다. 아직 저장하지 않은 재료 이름은 저장할 때 본다."""
        ed, ps = self._specimen_editor(), self._app.project_service
        try:
            saved = ps.load().package(ed.coupon_id) if card is not None and ed.saved() is not None else None
        except Exception:  # noqa: BLE001 - 읽지 못하면 저장할 때 본다
            saved = None
        if saved is None or material not in {la.material for la in saved.layers}:
            return True
        try:
            ps.check_material_card(material, card.card_id)
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            say(self.pkg_message, f"{material}: {getattr(e, 'message', e)}", "danger")
            return False
        return True

    def reload_project(self) -> None:
        """프로젝트 매니페스트에서 패키지를 다시 읽고 시험 패널도 다시 읽게 한다(지그·하중 편집은 패널이 먼저 저장)."""
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self._load_failed(e)
            return
        self.import_panel.reload()
        self._load_side(m)
        if not hasattr(self, "test_tabs"):
            return
        self._each("reload_project")
        self.test_tabs.sync()
        self.refresh_steps()

    def sync_loads(self) -> None:
        """4번 탭이 자동 하중(종료 시간·속도)을 다시 계산해 저장했다: 시험 탭의 하중 표를 파일에 맞춘다."""
        self._each("sync_loads")

    def _load_side(self, m: Any) -> None:
        """시편 설계 탭을 프로젝트 `m`으로 채운다: 쪽 단추, 지금 쪽의 편집기(저장 안 한 편집은 둔다), 재료 표, 그림."""
        pkgs = [p for p in m.packages if not is_specimen(p)]
        sides = [side_of(p) for p in m.packages if side_of(p) in self._editors]
        self._has = {"pkg": bool(pkgs), **{s: s in sides for s in self._editors}}
        self._added = frozenset(self._side_of[k] for k in m.enabled_tests if k in self._side_of)
        first, self._no_project = bool(self._no_project), ""
        if first and sides and not self._has["pkg"]:       # 시편만 있는 프로젝트는 첫 시편의 쪽부터
            self._side = sides[0]
        spec = self._specimen_side()
        layered = [p for p in pkgs if is_layered(p)]
        ids = [p.package_id for p in pkgs]
        if self._pkg_id not in ids:          # 고른 PKG가 없으면 첫 적층 PKG(없으면 첫 PKG)
            self._pkg_id = layered[0].package_id if layered else (ids[0] if ids else None)
        self._fill_pkg_combo(m.packages)
        for side, ed in self._editors.items():
            keep = side == self._side and self._pkg_dirty
            if keep != ed.reload(m, keep=keep):
                self._discard()              # 고치던 시편이 프로젝트에서 사라졌다(밖에서 지움): 남길 편집이 없다
            if first:
                ed.show_first()
        self._sync_side()
        pick = m.package(self._pkg_id) if self._pkg_id is not None else None
        if self._pkg_dirty:                  # 저장 전 편집은 덮어쓰지 않는다(단계 ① '미저장' 유지)
            say(self.pkg_message, f"⚠ {'시편' if spec else 'PKG'} 편집이 아직 저장되지 않았습니다 — 화면 값을 그대로 둡니다. "
                                  f"[{self.pkg_save_btn.text()}]을 누르세요.", "warning")
        elif not spec and (pick is None or is_layered(pick) or not self.package_editor.table.rowCount()):
            layers = pick is not None and is_layered(pick)
            self._pkg_loading = True
            try:
                self.package_editor.load(pick if layers else NEW_PACKAGE)      # 적층 PKG가 없으면 처음 치수
            finally:
                self._pkg_loading = False
            if pick is not None and not layers:                    # 가져온 PKG만 있는 프로젝트
                self.kind_combo.setCurrentIndex(self.kind_combo.findData("imported"))
            if self._pkg_id == "":
                say(self.pkg_message, NAME_IT, "warning")
            if self.package_editor.load_changed:   # 블록 1개 PKG = 1블록으로 읽음 → 저장하면 blocks 키가 빠진다
                self._pkg_dirty = self._read_changed = True
                say(self.pkg_message, "블록이 1개인 PKG를 1블록으로 읽었습니다 — [PKG 저장]하면 블록 정보 없이 저장합니다.",
                    "warning")
        self.refresh_materials()
        self.read_library()
        self._pkg_issues_changed()

    def show_combo(self, test_id: str, method_id: str, package_id: str) -> bool:
        """3단계 [2단계에서 확정](단계 18 E3): 그 시험의 탭 → 조합 현황 → (방법, PKG) 칸을 고르고 표에 초점. 조합 화면이
        없는 시험이면 False. 패널은 방법·조합을 다시 읽는다(폼 미저장 편집은 화면에 그대로)."""
        k = TEST_KINDS.get(test_id)
        key = k.model_tab if k is not None else None
        panel = self.test_panels.get(key) if key else None
        matrix = getattr(panel, "matrix", None)
        if panel is None or matrix is None:
            return False
        refresh = getattr(panel, "packages_changed", None)
        if callable(refresh):
            refresh()
        i = self.tab_index[key]
        if not self.sub_tabs.isTabVisible(i):
            self.sub_tabs.setTabVisible(i, True)
        self.sub_tabs.setCurrentIndex(i)
        panel.show_tab("matrix")
        matrix.select_cell(method_id, package_id)
        matrix.table.setFocus(Qt.OtherFocusReason)
        return True


__all__ = ["ModelPage", "PANEL_FACTORIES", "panel_kind", "tab_side"]
