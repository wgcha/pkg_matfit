"""4. 해석 계획 › 가상검증(단계 19 B §3, 목업 45f): 설계안(PKG + 재료카드 덮어쓰기) × 3단계 케이스를 최적화 없이 바로
해석한다. 재료카드·PKG·시험 레시피·케이스는 최적화와 같은 자산이고, 여기서는 고르기만 한다.

편집 값은 `VerifyStudy` 하나(`study()`)이고 편집은 Qt 없는 `ui/verify_model.py` 함수로 새 값을 만든다. 바꾸면 400 ms 뒤
배경 스레드에서 `VerifyService.preview`(쓰기 없음)를 돌리고(늦게 온 옛 결과는 버림), 구조 오류가 없으면 화면 스레드에서
조용히 `save_study`(자동 저장, 저장 버튼 없음). 창을 닫거나(프로젝트 전환 포함) 저장 설정을 다시 읽기 전에 아직 저장되지
않은 편집이 있으면 미리보기를 기다리지 않고 바로 저장한다(`flush`, 같은 검사 — 오류 설정은 쓰지 않음).
[가상검증 실행] = `VerifyService.submit` → `submitted`(창이 5번 › 가상검증).
오류·경고는 창 안 글로만 보인다(모달 경고 창 없음).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Mapping

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.project_service import dataset_meta_path
from ap_pkg_matfit.application.specimen_manage import renamed_study
from ap_pkg_matfit.application.verify_plan import package_materials
from ap_pkg_matfit.domain.geometry import COMPRESSION_TESTS, TAPE_TESTS, is_compression, is_specimen
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.verify import MAX_CELLS, VerifyStudy, label_problem, normalized, study_hash
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui import verify_model as vm
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui._tasks import BackgroundTask
from ap_pkg_matfit.ui.pages.material_cards_page import CardPickDialog, chip_label, kind_text
from ap_pkg_matfit.ui.pages.material_table import FullCellDelegate
from ap_pkg_matfit.ui.view_models import describe_error

VARIANT_COLUMNS = ("설계안", "PKG", "재료", "해석")
MATERIAL_COLUMNS = ("재료 이름", "PKG 기본", "이 설계안")
CASE_COLUMNS = ("", "케이스", "시험", "조건", "하중", "시험 데이터", "PKG별 확정")
V_LABEL, V_PKG, V_MAT, V_RUNS = range(4)
M_KEY, M_DEFAULT, M_VARIANT = range(3)
C_CHECK, C_CASE, C_TEST, C_COND, C_LOAD, C_DATA, C_COMBO = range(7)
DEBOUNCE_MS = 400
ROW_H = 32
SUBTITLE = ("최적화 없이 고른 재료로 바로 해석해 하중을 봅니다. PKG·시험 레시피·케이스·재료카드는 최적화와 같은 것을 "
            "씁니다.")
UNAVAILABLE = "가상검증을 쓸 수 없습니다"
NO_CASES = "3. 시험 케이스·데이터에 케이스가 없습니다."
TAPE_CASES_ONLY = "가상검증에 쓸 케이스가 없습니다. 테이프 시편의 케이스는 가상검증에 쓰지 않습니다."
SPECIMEN_CASES_ONLY = "가상검증에 쓸 케이스가 없습니다. 테이프·압축 시편의 케이스는 가상검증에 쓰지 않습니다."
SPECIMEN_TESTS = (*TAPE_TESTS, *COMPRESSION_TESTS)      # 시편(PKG 아님)을 쓰는 시험: 가상검증(PKG 설계안 비교) 밖
NO_PACKAGE = "가상검증할 PKG가 없습니다. 2. 모델 › 시편 설계에서 PKG를 만드세요(테이프 시편은 가상검증에 쓰지 않습니다)."
NO_LIBRARY_TIP = "재료카드 라이브러리를 쓸 수 없습니다"
COMBO_LINK = "2. 모델 탭에서 확정"
MATERIAL_NOTE = "값 카드는 값을, 원본 카드는 원본을 이 설계안에만 씁니다. 다른 설계안·최적화·PKG는 그대로입니다."
CASE_NOTE = ("⚠·✕ 칸은 실행에서 빠집니다(실행을 막지 않음). 지표는 고르지 않고 시험 종류별로 자동입니다(굽힘: 최대 하중·"
             "초기 강성·파손 변위, 충격: 최대 힘·충격량).")
RUN_NOTE = ("설정은 바꾸면 자동 저장됩니다(저장 버튼 없음). 실행하면 5. 실행·진행 상황 탭으로 이동하고, 결과는 6. 결과·리포트 › "
            "가상검증에 나옵니다.")
USES = (("재료카드", "1. 환경 › 재료카드 라이브러리"), ("PKG(재료카드 적용 포함)", "2. 모델 › 시편 설계"),
        ("시험 레시피·PKG별 확정", "2. 모델 › 시험 탭"), ("케이스(조건·하중)", "3. 시험 케이스·데이터"))
NOT_NEEDED = ("4 › 최적화의 단계·최적화 실행·승인·결과 확정. 시험 데이터는 있으면 결과에서 겹쳐 비교합니다.")
FLOW = ("[가상검증 실행] → 5. 실행·진행 상황 › 가상검증. 끝나면 6. 결과·리포트 › 가상검증.")
_TONE_COLOR = {"success": theme.SUCCESS, "warning": theme.WARNING, "danger": theme.DANGER,
               "neutral": theme.TEXT_MUTED, "info": theme.ACCENT}


def _ro(text: str, tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    if tip:
        it.setToolTip(tip)
    return it


def _heading(title: str, hint: str = "") -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 6, 0, 0)
    lay.setSpacing(10)
    t = QLabel(title)
    t.setStyleSheet("font-weight:700; font-size:10.5pt;")
    lay.addWidget(t)
    if hint:
        h = QLabel(hint)
        theme.muted(h)
        h.setWordWrap(True)
        h.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(h, 1)
    else:
        lay.addStretch(1)
    w.title = t  # type: ignore[attr-defined]
    return w


def _note(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    theme.muted(lab)
    return lab


class _Line(QLabel):
    """안내 한 줄: 글이 없으면 숨어 빈 칸을 차지하지 않는다."""

    def __init__(self) -> None:
        super().__init__("")
        self.setVisible(False)

    def setText(self, text: str) -> None:  # noqa: N802 (Qt 이름)
        super().setText(text)
        self.setVisible(bool(text))


def _fit_height(table: QWidget, rows: int, min_rows: int) -> None:
    """표 높이 = 머리글 + 행(최소 min_rows행): 안쪽 세로 스크롤 없이 바깥 페이지 스크롤이 맡는다."""
    hh = table.horizontalHeader().sizeHint().height()  # type: ignore[attr-defined]
    table.setFixedHeight(hh + ROW_H * max(rows, min_rows) + 6)


class VerifyPlanPanel(QWidget):
    submitted = Signal(str)                      # [가상검증 실행] 제출(run_id)
    combo_requested = Signal(str, str, str)      # 링크 "2. 모델에서 확정" → (test_id, method_id, package_id)
    library_requested = Signal()                 # 카드 고르기 창 [라이브러리 열기] → 1. 환경 › 재료카드 라이브러리

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._svc = getattr(app, "verify", None)
        self._study: VerifyStudy | None = None
        self._vid = ""
        self._loaded = False
        self._loading = False
        self._preview: Any = None
        self._req = 0                   # 편집 번호(늦게 온 미리보기 버림)
        self._applied = -1              # 화면에 반영한 미리보기의 편집 번호
        self._task: BackgroundTask | None = None
        self._task_req = -1
        self._saved_hash: str | None = None
        self._closed = False            # 창을 닫았다(`shutdown`): 늦게 온 미리보기는 저장·새 미리보기를 하지 않는다
        self._pkgs: list[Any] = []
        self._coupon_ids: dict[str, str] = {}          # 테이프·압축 시편 ID → 종류 이름(가상검증에 쓸 수 없다)
        self._cases: list[Any] = []
        self._tape_cases: set[str] = set()             # 테이프·압축 시편의 케이스 ID(가상검증에 쓰지 않는다)
        self._compression = False                      # 압축 케이스가 있다(안내 글에 압축도 적는다)
        self._defaults: dict[str, tuple[Any, ...]] = {}       # PKG → variant_materials(pkg, ()) 캐시
        self._card_names: dict[str, str] = {}
        self._mat_rows: list[Any] = []
        # 카드 고르기 창 띄우기(시험에서 바꿔 끼운다, ModelPage와 같은 훅)
        self.run_pick: Callable[[Any], Any] = lambda dlg: dlg.exec()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self._start_preview)

        # ---- ① 설계안
        self.variant_table = theme.Table(VARIANT_COLUMNS, "설계안이 없습니다.",
                                         max_widths={V_LABEL: 200, V_PKG: 220, V_MAT: 440})
        self.variant_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.variant_table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.variant_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.variant_table.setItemDelegateForColumn(V_PKG, FullCellDelegate(self.variant_table))
        self.variant_table.setItemDelegateForColumn(V_RUNS, FullCellDelegate(self.variant_table))
        self.variant_table.verticalHeader().setDefaultSectionSize(ROW_H)
        self.add_variant_btn = QPushButton("+ 설계안")
        self.remove_variant_btn = QPushButton("− 설계안")
        # ---- ② 설계안 재료
        self.materials_title = _heading("설계안의 재료", "바꾼 재료만 표시가 달라집니다. 고르기 창은 PKG 재료 표와 같습니다.")
        self.materials_table = theme.Table(MATERIAL_COLUMNS, "PKG 재료가 없습니다.",
                                           max_widths={M_KEY: 160, M_DEFAULT: 380})
        self.materials_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.materials_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.materials_table.verticalHeader().setDefaultSectionSize(ROW_H)
        for c in (M_DEFAULT, M_VARIANT):
            self.materials_table.setItemDelegateForColumn(c, FullCellDelegate(self.materials_table))
        # ---- ③ 시험 케이스
        self.case_table = theme.Table(CASE_COLUMNS, NO_CASES,
                                      max_widths={C_CHECK: 34, C_CASE: 180, C_COND: 180, C_LOAD: 220})
        self.case_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.case_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.case_table.verticalHeader().setDefaultSectionSize(ROW_H)
        self.case_table.setItemDelegateForColumn(C_COMBO, FullCellDelegate(self.case_table))
        # ---- ④ 실행
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(170)
        self.count_label = QLabel("해석 —")
        self.run_btn = QPushButton("가상검증 실행")
        theme.set_role("primary", self.run_btn)
        self.run_btn.setEnabled(False)
        self.issues_label = _Line()
        self.issues_label.setWordWrap(True)
        theme.set_tone(self.issues_label, "danger")
        self.warn_label = _Line()
        self.warn_label.setWordWrap(True)
        theme.muted(self.warn_label)
        self.message = _Line()
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.unavailable = QLabel(UNAVAILABLE)
        theme.set_tone(self.unavailable, "danger")

        left, ll = theme.card("가상검증", SUBTITLE, spacing=8)
        self.form = QWidget()
        fl = QVBoxLayout(self.form)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(8)
        fl.addWidget(_heading("설계안", "행 = PKG + 재료 조합. 기본 1개, 비교할 때만 추가"))
        fl.addWidget(self.variant_table)
        vrow = QHBoxLayout()
        vrow.addWidget(self.add_variant_btn)
        vrow.addWidget(self.remove_variant_btn)
        vrow.addStretch(1)
        fl.addLayout(vrow)
        fl.addWidget(self.materials_title)
        fl.addWidget(self.materials_table)
        fl.addWidget(_note(MATERIAL_NOTE))
        fl.addWidget(_heading("시험 케이스", "3. 시험 케이스·데이터 탭의 케이스(조건·하중). 굽힘·충격 섞어도 됨, 시험 데이터 없어도 됨"))
        fl.addWidget(self.case_table)
        fl.addWidget(_note(CASE_NOTE))
        fl.addWidget(_heading("실행"))
        rrow = QHBoxLayout()
        rrow.setSpacing(8)
        plab = QLabel("솔버 실행 설정")
        theme.muted(plab)
        rrow.addWidget(plab)
        rrow.addWidget(self.profile_combo)
        rrow.addSpacing(12)
        rrow.addWidget(self.count_label, 1)
        rrow.addWidget(self.run_btn)
        fl.addLayout(rrow)
        fl.addWidget(self.issues_label)
        fl.addWidget(self.warn_label)
        fl.addWidget(self.message)
        fl.addWidget(_note(RUN_NOTE))
        ll.addWidget(self.unavailable)
        ll.addWidget(self.form)
        ll.addStretch(1)
        self.unavailable.setVisible(self._svc is None)

        right, rl = theme.card("가상검증이 쓰는 것", "모두 최적화와 같은 자산입니다. 여기서는 고르기만 합니다.", spacing=8)
        for title, where in USES:
            rl.addWidget(self._use_box(title, where))
        nt = QLabel("필요 없는 것")
        nt.setStyleSheet("font-weight:700;")
        rl.addSpacing(4)
        rl.addWidget(nt)
        rl.addWidget(_note(NOT_NEEDED))
        flow = QLabel(FLOW)
        flow.setWordWrap(True)
        flow.setStyleSheet(f"background:{theme.SURFACE_ALT};border:1px solid {theme.BORDER};border-radius:6px;"
                           "padding:8px 10px;")
        rl.addWidget(flow)
        rl.addStretch(1)
        right.setFixedWidth(280)

        body = QHBoxLayout()            # 오른쪽 안내 칸은 폭 고정이라 나눔막대 없이 왼쪽이 남는 폭을 다 쓴다
        body.setSpacing(12)
        body.addWidget(left, 1)
        body.addWidget(right)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.addLayout(body, 1)

        self.variant_table.itemSelectionChanged.connect(self._variant_picked)
        self.variant_table.itemChanged.connect(self._variant_item_changed)
        self.add_variant_btn.clicked.connect(self.add_variant)
        self.remove_variant_btn.clicked.connect(self.remove_variant)
        self.materials_table.cellClicked.connect(self._material_cell_clicked)
        self.case_table.itemChanged.connect(self._case_item_changed)
        self.profile_combo.currentIndexChanged.connect(self._profile_picked)
        self.run_btn.clicked.connect(self.run_verify)
        if self._svc is None:
            self.form.setEnabled(False)
            self.form.setVisible(False)

    @staticmethod
    def _use_box(title: str, where: str) -> QFrame:
        box = QFrame()
        box.setStyleSheet(f"QFrame{{background:{theme.ACCENT_SOFT};border:1px solid #BFDBFE;border-radius:6px;}}"
                          "QLabel{border:none;background:transparent;}")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet("font-weight:700;")
        w = QLabel(where)
        theme.muted(w)
        lay.addWidget(t)
        lay.addWidget(w)
        return box

    # ---------------------------------------------------------------- 불러오기·다시 읽기

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        """탭을 열면 다시 읽는다(처음엔 저장 설정 전체, 그 뒤엔 PKG·케이스·카드 이름만 — 편집 값 유지)."""
        super().showEvent(event)
        if self._svc is None:
            return
        if not self._loaded:
            self.reload()
        else:
            self.project_changed()

    def _ensure_loaded(self) -> bool:
        if self._svc is None:
            return False
        if not self._loaded:
            self.reload()
        return self._study is not None

    def _read_project(self) -> None:
        try:
            m = self._app.project_service.load()
            self._pkgs = [p for p in m.packages if not is_specimen(p)]
            self._coupon_ids = {p.package_id: "압축 시편" if is_compression(p) else "테이프 시편"
                                for p in m.packages if is_specimen(p)}
            self._cases = [c for c in m.cases if c.test_id not in SPECIMEN_TESTS]
            self._tape_cases = {c.case_id for c in m.cases if c.test_id in SPECIMEN_TESTS}
            self._compression = any(c.test_id in COMPRESSION_TESTS for c in m.cases)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            self._pkgs, self._cases, self._coupon_ids, self._tape_cases = [], [], {}, set()
            self._compression = False
        only = SPECIMEN_CASES_ONLY if self._compression else TAPE_CASES_ONLY
        self.case_table.placeholder = only if self._tape_cases and not self._cases else NO_CASES
        self._defaults.clear()
        names: dict[str, str] = {}
        lib = getattr(self._app, "material_cards", None)
        if lib is not None:
            try:
                names = {e.card_id: e.name for e in lib.list(include_hidden=True)}
            except Exception:  # noqa: BLE001 - 이름은 표시 보조(없으면 card_id)
                names = {}
        self._card_names = names

    def _drop_gone_cases(self) -> None:
        assert self._study is not None
        self._study, gone = vm.drop_cases(self._study, [c.case_id for c in self._cases])
        tape = [c for c in gone if c in self._tape_cases]
        lost = [c for c in gone if c not in self._tape_cases]
        said = ([f"지운 케이스를 설정에서 뺐습니다: {', '.join(lost)}"] if lost else []) + (
            [f"{'테이프·압축' if self._compression else '테이프'} 시편의 케이스는 가상검증에 쓰지 않아 설정에서 뺐습니다: "
             f"{', '.join(tape)}"] if tape else [])
        if said:
            self._say(" · ".join(said), "warning")

    def reload(self) -> None:
        """저장 설정(`load_study`)을 다시 읽어 화면 전체를 채운다."""
        if self._svc is None:
            return
        self.flush()                        # 아직 저장 안 된 편집을 버리지 않는다(디바운스·미리보기 대기 중)
        self._loaded = True
        self._read_project()
        self._say("")
        try:
            study = self._svc.load_study()
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return
        self._study = study
        self._saved_hash = study_hash(normalized(study))
        self._drop_gone_cases()
        self._vid = study.variants[0].variant_id if study.variants else ""
        self.fill_profiles()
        self._fill_all()
        self._edited()

    def project_changed(self) -> None:
        """다른 탭에서 PKG·케이스·카드가 바뀌었다: 목록·카드 이름만 다시 읽고 편집 값은 유지 + 미리보기."""
        if self._svc is None or not self._loaded or self._study is None:
            return
        self._read_project()
        self._drop_gone_cases()
        self.fill_profiles()
        self._fill_all()
        self._edited()

    def names_changed(self, packages: Mapping[str, str], cases: Mapping[str, str]) -> None:
        """PKG·시편 ID나 케이스 이름을 바꿨다(저장된 설정은 이미 새 이름이다): 편집 중인 설정도 새 이름으로."""
        if self._svc is None or self._study is None:
            return
        self._study = renamed_study(self._study, packages, cases)
        try:
            self._saved_hash = study_hash(normalized(self._svc.load_study()))
        except Exception:  # noqa: BLE001 - 읽지 못하면 다음 자동 저장이 새 이름으로 쓴다
            self._saved_hash = ""

    # ---------------------------------------------------------------- 상태

    def study(self) -> VerifyStudy | None:
        return self._study

    def current_variant(self) -> str:
        return self._vid

    def preview(self) -> Any:
        return self._preview

    def _variant(self, vid: str | None = None) -> Any:
        if self._study is None:
            return None
        want = vid or self._vid
        return next((v for v in self._study.variants if v.variant_id == want), None)

    def _say(self, text: str, tone: str = "") -> None:
        self.message.setText(text)
        if tone:
            theme.set_tone(self.message, tone)
        else:
            self.message.setProperty("tone", None)
            theme.muted(self.message)

    def _pkg_materials(self, package_id: str) -> tuple[str, ...]:
        pkg = next((p for p in self._pkgs if p.package_id == package_id), None)
        return package_materials(pkg) if pkg is not None else ()

    # ---------------------------------------------------------------- 표 채우기

    def _fill_all(self) -> None:
        self._fill_variants()
        self._fill_materials()
        self._fill_cases()
        self._update_buttons()

    def _fill_variants(self) -> None:
        t = self.variant_table
        study = self._study
        self._loading = True
        try:
            t.setRowCount(0)
            if study is None:
                return
            pick = 0
            for r, v in enumerate(study.variants):
                t.insertRow(r)
                lab = QTableWidgetItem(v.label)
                lab.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
                lab.setData(Qt.UserRole, v.variant_id)
                lab.setToolTip(f"{v.variant_id} · 두 번 누르거나 F2로 이름을 고칩니다.")
                t.setItem(r, V_LABEL, lab)
                t.setItem(r, V_PKG, _ro(""))
                t.setCellWidget(r, V_PKG, self._pkg_combo(v.variant_id, v.package_id))
                t.setItem(r, V_MAT, _ro(vm.material_summary(v.overrides, self._card_names)))
                t.setItem(r, V_RUNS, _ro(""))
                t.setCellWidget(r, V_RUNS, self._runs_label(v.variant_id))
                if v.variant_id == self._vid:
                    pick = r
            _fit_height(t, len(study.variants), 3)
            if study.variants:
                t.selectRow(pick)
        finally:
            self._loading = False

    def _pkg_combo(self, vid: str, current: str) -> QComboBox:
        c = QComboBox()
        c.setStyleSheet("QComboBox{padding:1px 6px;min-height:0px;border-radius:4px;}")
        for p in self._pkgs:
            c.addItem(p.package_id, p.package_id)
        if current and c.findData(current) < 0:            # 지운 PKG·테이프 시편: 빨간 글로 고른 채 둔다(실행은 check가 막음)
            coupon = self._coupon_ids.get(current, "")
            c.addItem(f"{current} ({f'{coupon}: 쓸 수 없음' if coupon else '없음'})", current)
            c.setItemData(c.count() - 1, QBrush(QColor(theme.DANGER)), Qt.ForegroundRole)
            c.setStyleSheet(c.styleSheet() + f"QComboBox{{color:{theme.DANGER};}}")
            c.setToolTip(f"{current}은(는) {coupon}이라 가상검증에 쓸 수 없습니다 — PKG를 고르세요." if coupon else
                         f"PKG {current}가 프로젝트에 없습니다 — 다른 PKG를 고르세요.")
        c.setCurrentIndex(max(0, c.findData(current)))
        c.currentIndexChanged.connect(lambda _i, w=c, v=vid: self.set_package(v, str(w.currentData() or "")))
        return c

    def _runs_label(self, vid: str) -> QLabel:
        lab = QLabel("—")
        lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lab.setContentsMargins(4, 0, 8, 0)
        lab.setProperty("vid", vid)
        return lab

    def _update_runs(self) -> None:
        pv = self._preview
        cells = pv.cells if pv is not None else ()
        t = self.variant_table
        for r in range(t.rowCount()):
            it = t.item(r, V_LABEL)
            vid = str(it.data(Qt.UserRole)) if it is not None else ""
            text, excl = vm.runs_text(cells, vid)
            lab = t.cellWidget(r, V_RUNS)
            if isinstance(lab, QLabel):
                if excl:
                    n, _sp, rest = text.partition(" ")
                    lab.setText(f"{n} <span style='color:{theme.WARNING}'>{rest}</span>")
                else:
                    lab.setText(text)
                lab.setProperty("plain", text)

    def _fill_materials(self) -> None:
        t = self.materials_table
        v = self._variant()
        self.materials_title.title.setText(f"설계안 '{v.label}'의 재료" if v is not None else "설계안의 재료")  # type: ignore[attr-defined]
        t.setRowCount(0)
        self._mat_rows = []
        if v is None or self._svc is None:
            _fit_height(t, 0, 4)
            return
        try:
            rows = list(self._svc.variant_materials(v.package_id, v.overrides))
            if v.package_id not in self._defaults:
                self._defaults[v.package_id] = tuple(self._svc.variant_materials(v.package_id, ()))
            defaults = {m.material: m for m in self._defaults[v.package_id]}
        except Exception as e:  # noqa: BLE001 - 없는 PKG 등: 표를 비우고 사유
            t.placeholder = describe_error(e).splitlines()[0] if v.package_id else NO_PACKAGE
            _fit_height(t, 0, 4)
            return
        t.placeholder = "PKG 재료가 없습니다."
        self._mat_rows = rows
        lib_ok = getattr(self._app, "material_cards", None) is not None
        for r, m in enumerate(rows):
            t.insertRow(r)
            key = _ro(m.material)
            if m.source == "override":
                f = QFont(key.font())
                f.setBold(True)
                key.setFont(f)
            t.setItem(r, M_KEY, key)
            t.setItem(r, M_DEFAULT, _ro(""))
            t.setCellWidget(r, M_DEFAULT, self._default_cell(defaults.get(m.material)))
            t.setItem(r, M_VARIANT, _ro(""))
            t.setCellWidget(r, M_VARIANT, self._variant_cell(m, lib_ok))
        _fit_height(t, len(rows), 4)

    def _default_cell(self, m: Any) -> QWidget:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(8, 0, 4, 0)
        lay.setSpacing(6)
        if m is None or m.source == "input":
            lab = QLabel("직접 입력")
            lay.addWidget(lab)
        else:
            lab = QLabel(m.name or m.card_id)
            lab.setToolTip(kind_text(m.kind) + f" · {m.card_id}")
            lay.addWidget(lab)
            chip = chip_label("원본" if m.kind == "raw" else "값", "raw" if m.kind == "raw" else "value")
            chip.setStyleSheet("padding:0px 8px;")
            lay.addWidget(chip)
            if m.edited:
                mark = QLabel("수정됨")
                theme.set_tone(mark, "warning")
                mark.setToolTip("2. 모델 › 시편 설계에서 카드 값을 고친 값(프로젝트 기준값)을 씁니다.")
                lay.addWidget(mark)
        lay.addStretch(1)
        box.setProperty("plain", lab.text())
        return box

    def _variant_cell(self, m: Any, lib_ok: bool) -> QWidget:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(6)
        if m.source == "override":
            btn = QPushButton(f"{m.name or m.card_id} ▸")
            btn.setStyleSheet("QPushButton{padding:1px 8px;min-height:0px;font-weight:600;}")
            btn.setToolTip(f"{m.name} · {kind_text(m.kind) if m.kind else '카드를 읽지 못함'}\n눌러서 다른 카드를 "
                           "고르거나 기본과 같게 돌립니다.")
            chip = chip_label("원본" if m.kind == "raw" else "값", "raw" if m.kind == "raw" else "value")
            chip.setStyleSheet("padding:0px 8px;")
            chip.setVisible(bool(m.kind))
            lay.addWidget(btn)
            lay.addWidget(chip)
        else:
            btn = QPushButton("기본과 같음 ▸")
            btn.setStyleSheet(f"QPushButton{{padding:1px 8px;min-height:0px;font-weight:400;color:{theme.TEXT_MUTED};"
                              "border:1px solid transparent;background:transparent;text-align:left;}"
                              f"QPushButton:hover{{border-color:{theme.BORDER_STRONG};}}")
            btn.setToolTip("이 설계안에서만 이 재료의 카드를 바꿔 끼웁니다(PKG는 그대로).")
            lay.addWidget(btn)
        if not lib_ok:
            btn.setEnabled(False)
            btn.setToolTip(NO_LIBRARY_TIP)
        btn.clicked.connect(lambda _c=False, mat=m.material: self.pick_card(mat))
        lay.addStretch(1)
        box.setProperty("plain", btn.text())
        return box

    def material_texts(self) -> list[tuple[str, str, str]]:
        """재료 표 (재료 키, PKG 기본 글, 이 설계안 글)(시험·캡처용)."""
        t = self.materials_table
        out = []
        for r in range(t.rowCount()):
            d = t.cellWidget(r, M_DEFAULT)
            v = t.cellWidget(r, M_VARIANT)
            out.append((t.item(r, M_KEY).text(), str(d.property("plain") if d else ""),
                        str(v.property("plain") if v else "")))
        return out

    def _fill_cases(self) -> None:
        t = self.case_table
        study = self._study
        checked = set(study.case_ids) if study is not None else set()
        labels = " · ".join(v.label for v in study.variants) if study is not None else ""
        t.setHorizontalHeaderItem(C_COMBO, QTableWidgetItem(f"PKG별 확정 ({labels})" if labels else "PKG별 확정"))
        root = Path(self._app.project_root)
        self._loading = True
        try:
            t.setRowCount(0)
            for r, c in enumerate(self._cases):
                t.insertRow(r)
                chk = QTableWidgetItem("")
                chk.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                chk.setCheckState(Qt.Checked if c.case_id in checked else Qt.Unchecked)
                chk.setData(Qt.UserRole, c.case_id)
                t.setItem(r, C_CHECK, chk)
                kind = TEST_KINDS.get(c.test_id)
                short, full = vm.load_text(c.load)
                has = bool(c.dataset_id) and (root / dataset_meta_path(str(c.dataset_id))).is_file()
                data = _ro("있음" if has else "없음", str(c.dataset_id or ""))
                if not has:
                    data.setForeground(QBrush(QColor(theme.TEXT_MUTED)))
                for col, it in ((C_CASE, _ro(c.case_id)), (C_TEST, _ro(kind.label if kind else c.test_id, c.test_id)),
                                (C_COND, _ro(c.condition_id or "—")), (C_LOAD, _ro(short, full)), (C_DATA, data)):
                    t.setItem(r, col, it)
                t.setItem(r, C_COMBO, _ro(""))
                lab = QLabel("—")
                lab.setContentsMargins(8, 0, 4, 0)
                lab.setTextFormat(Qt.RichText)
                lab.linkActivated.connect(lambda _href, cid=c.case_id: self.open_combo(cid))
                t.setCellWidget(r, C_COMBO, lab)
            _fit_height(t, len(self._cases), 5)
        finally:
            self._loading = False
        self._update_combo_cells()

    def _case_cells(self, case_id: str) -> list[Any]:
        pv = self._preview
        if pv is None or self._study is None:
            return []
        order = {v.variant_id: i for i, v in enumerate(self._study.variants)}
        cells = [c for c in pv.cells if c.case_id == case_id]
        return sorted(cells, key=lambda c: order.get(c.variant_id, 99))

    def _update_combo_cells(self) -> None:
        t = self.case_table
        checked = set(self._study.case_ids) if self._study is not None else set()
        labels = {v.variant_id: v.label for v in self._study.variants} if self._study is not None else {}
        for r in range(t.rowCount()):
            cid = str(t.item(r, C_CHECK).data(Qt.UserRole))
            lab = t.cellWidget(r, C_COMBO)
            if not isinstance(lab, QLabel):
                continue
            cells = self._case_cells(cid) if cid in checked else []
            if not cells:
                lab.setText("—")
                lab.setToolTip("체크한 케이스만 확정 상태를 봅니다." if cid not in checked else "")
                lab.setProperty("plain", "—")
                continue
            parts, plain, tips = [], [], []
            for c in cells:
                text, tone = vm.combo_mark(c)
                parts.append(f"<span style='color:{_TONE_COLOR[tone]}'>{text}</span>")
                plain.append(text)
                tips.append(f"{labels.get(c.variant_id, c.variant_id)}: {c.reason or '실행'}")
            html = " · ".join(parts)
            text = " · ".join(plain)
            if any(c.code == "combo" for c in cells):
                html += f"&nbsp;&nbsp;<a href='combo' style='color:{theme.ACCENT}'>{COMBO_LINK}</a>"
                text += f" {COMBO_LINK}"
            lab.setText(html)
            lab.setToolTip("\n".join(tips))
            lab.setProperty("plain", text)

    def combo_text(self, case_id: str) -> str:
        """케이스 조합 확정 칸 글(링크 포함, 시험·캡처용)."""
        t = self.case_table
        for r in range(t.rowCount()):
            if str(t.item(r, C_CHECK).data(Qt.UserRole)) == case_id:
                lab = t.cellWidget(r, C_COMBO)
                return str(lab.property("plain") or lab.text()) if lab is not None else ""
        return ""

    def variant_runs_text(self, vid: str) -> str:
        t = self.variant_table
        for r in range(t.rowCount()):
            if str(t.item(r, V_LABEL).data(Qt.UserRole)) == vid:
                lab = t.cellWidget(r, V_RUNS)
                return str(lab.property("plain") or lab.text()) if lab is not None else ""
        return ""

    def open_combo(self, case_id: str) -> bool:
        """링크 "2. 모델에서 확정": 첫 combo 제외 칸의 조합(방법, PKG)으로 `combo_requested`."""
        case = next((c for c in self._cases if c.case_id == case_id), None)
        cell = next((c for c in self._case_cells(case_id) if c.code == "combo" and c.combo), None)
        if case is None or cell is None:
            return False
        method, pkg = vm.split_combo(cell.combo)
        self.combo_requested.emit(case.test_id, method, pkg)
        return True

    def _update_buttons(self) -> None:
        study = self._study
        nv = len(study.variants) if study is not None else 0
        nc = len(study.case_ids) if study is not None else 0
        over = (nv + 1) * max(nc, 1) > MAX_CELLS
        self.add_variant_btn.setEnabled(study is not None and not over)
        self.add_variant_btn.setToolTip(f"설계안 × 케이스는 {MAX_CELLS}칸까지입니다(지금 {nv} × {nc})." if over else
                                        "지금 설계안의 PKG로 새 설계안을 더합니다(덮어쓰기 없음).")
        self.remove_variant_btn.setEnabled(nv > 1)
        self.remove_variant_btn.setToolTip("고른 설계안을 지웁니다." if nv > 1 else "설계안이 하나면 지울 수 없습니다.")

    # ---------------------------------------------------------------- 편집

    def _edited(self) -> None:
        """편집 뒤: 편집 번호를 올리고 400 ms 뒤 미리보기(+ 자동 저장)."""
        self._req += 1
        self._preview_pending_ui()
        self._timer.start()

    def _preview_pending_ui(self) -> None:
        self.count_label.setText(vm.count_text(None, computing=True))
        self.run_btn.setEnabled(self._svc is not None and self._study is not None)

    def select_variant(self, vid: str) -> bool:
        t = self.variant_table
        for r in range(t.rowCount()):
            if str(t.item(r, V_LABEL).data(Qt.UserRole)) == vid:
                t.selectRow(r)
                return True
        return False

    def _variant_picked(self) -> None:
        if self._loading:
            return
        rows = self.variant_table.selectionModel().selectedRows()
        if not rows:
            return
        it = self.variant_table.item(rows[0].row(), V_LABEL)
        vid = str(it.data(Qt.UserRole)) if it is not None else ""
        if vid and vid != self._vid:
            self._vid = vid
            self._fill_materials()

    def add_variant(self) -> str:
        if not self._ensure_loaded():
            return ""
        cur = self._variant()
        pkg = cur.package_id if cur is not None else (self._pkgs[0].package_id if self._pkgs else "")
        self._study, vid = vm.add_variant(self._study, pkg)
        self._vid = vid
        self._fill_variants()
        self._fill_materials()
        self._fill_cases()
        self._update_buttons()
        self._edited()
        return vid

    def remove_variant(self) -> bool:
        if not self._ensure_loaded() or len(self._study.variants) <= 1:
            return False
        idx = next((i for i, v in enumerate(self._study.variants) if v.variant_id == self._vid), 0)
        self._study = vm.remove_variant(self._study, self._vid)
        self._vid = self._study.variants[min(idx, len(self._study.variants) - 1)].variant_id
        self._fill_variants()
        self._fill_materials()
        self._fill_cases()
        self._update_buttons()
        self._edited()
        return True

    def set_package(self, vid: str, package_id: str) -> bool:
        if not self._ensure_loaded():
            return False
        v = self._variant(vid)
        if v is None or not package_id:
            return False
        if v.package_id == package_id:
            return True
        self._study, dropped = vm.set_package(self._study, vid, package_id, self._pkg_materials(package_id))
        if dropped:
            self._say(f"PKG에 없는 재료 이름의 덮어쓰기를 뺐습니다: {', '.join(dropped)}", "warning")
        self._vid = vid
        self._fill_variants()
        self._fill_materials()
        self._edited()
        return True

    def _variant_item_changed(self, it: QTableWidgetItem) -> None:
        """이름 칸 편집 확정(Enter 등). 표를 다시 채우면 편집기가 지워지므로 편집기 처리가 끝난 뒤에 반영한다."""
        if self._loading or it.column() != V_LABEL:
            return
        vid, text = str(it.data(Qt.UserRole)), it.text()
        QTimer.singleShot(0, self, lambda: self.set_label(vid, text))

    def set_label(self, vid: str, label: str) -> bool:
        """이름 고치기: 형식(`label_problem`)·중복 검사, 틀리면 되돌리고 `issues_label`에 사유."""
        if not self._ensure_loaded():
            return False
        v = self._variant(vid)
        if v is None:
            return False
        why = label_problem(label)
        if why is None and any(x.label.strip() == label.strip() for x in self._study.variants
                               if x.variant_id != vid):
            why = f"표시 이름 중복: {label.strip()}"
        if why is not None:
            self.issues_label.setText(f"설계안 이름: {why}")
            self._fill_variants()
            return False
        if label == v.label:
            return True
        self.issues_label.setText("")
        self._study = vm.set_label(self._study, vid, label.strip())
        self._fill_variants()
        self._fill_materials()
        self._fill_cases()
        self._edited()
        return True

    def _material_cell_clicked(self, row: int, col: int) -> None:
        if col == M_VARIANT and 0 <= row < len(self._mat_rows):
            self.pick_card(self._mat_rows[row].material)

    def pick_card(self, material: str) -> None:
        """'이 설계안' 칸: 카드 고르기 창(가져오기 없음, [라이브러리 열기]) → 덮어쓰기 / 기본과 같음 / 라이브러리로 이동."""
        lib = getattr(self._app, "material_cards", None)
        if lib is None or not self._ensure_loaded():
            self._say(NO_LIBRARY_TIP, "danger")
            return
        v = self._variant()
        cur = next((o.card_id for o in v.overrides if o.material == material), "") if v is not None else ""
        dlg = CardPickDialog(lib, material, cur, self, clear_text="기본과 같음", context="verify")
        dlg.library_requested.connect(self.library_requested)
        self.run_pick(dlg)
        if dlg.action == "apply" and dlg.choice is not None:
            self.set_override(material, dlg.choice.card_id)
        elif dlg.action == "clear":
            self.set_override(material, None)

    def set_override(self, material: str, card_id: str | None) -> None:
        if not self._ensure_loaded() or self._variant() is None:
            return
        self._study = vm.set_override(self._study, self._vid, material, card_id)
        if card_id and card_id not in self._card_names:
            self._read_card_names()
        self._fill_variants()
        self._fill_materials()
        self._edited()

    def _read_card_names(self) -> None:
        lib = getattr(self._app, "material_cards", None)
        try:
            self._card_names = {e.card_id: e.name for e in lib.list(include_hidden=True)} if lib is not None else {}
        except Exception:  # noqa: BLE001
            pass

    def _case_item_changed(self, it: QTableWidgetItem) -> None:
        if self._loading or it.column() != C_CHECK:
            return
        self.set_case_checked(str(it.data(Qt.UserRole)), it.checkState() == Qt.Checked)

    def set_case_checked(self, case_id: str, on: bool) -> bool:
        if not self._ensure_loaded():
            return False
        order = [c.case_id for c in self._cases]
        if case_id not in order:
            return False
        want = set(self._study.case_ids)
        if on == (case_id in want):
            return True
        want = want | {case_id} if on else want - {case_id}
        self._study = vm.set_cases(self._study, sorted(want, key=order.index), order)
        t = self.case_table
        self._loading = True
        try:
            for r in range(t.rowCount()):
                chk = t.item(r, C_CHECK)
                if str(chk.data(Qt.UserRole)) == case_id:
                    chk.setCheckState(Qt.Checked if on else Qt.Unchecked)
        finally:
            self._loading = False
        self._update_combo_cells()
        self._update_buttons()
        self._edited()
        return True

    # ---------------------------------------------------------------- 실행 프로필

    def _project_default(self) -> str:
        try:
            return str(self._app.project_service.load().default_profile or "")
        except Exception:  # noqa: BLE001
            return ""

    def fill_profiles(self) -> None:
        """콤보 = 내장·머신·프로젝트 프로필 + 프로젝트 기본 "(기본)"(고르면 profile_id = None: 기본을 따라간다)."""
        default = self._project_default()
        cat = getattr(self._app, "profile_catalog", None)
        try:
            ids = [i.profile_id for i in cat.list_execution_profiles()] if cat is not None else []
        except Exception:  # noqa: BLE001
            ids = []
        cur = (self._study.profile_id if self._study is not None else None) or ""
        for extra in (default, cur):
            if extra and extra not in ids:
                ids.insert(0, extra)
        c = self.profile_combo
        c.blockSignals(True)
        try:
            c.clear()
            for pid in ids:
                if pid == default:
                    c.addItem(f"{pid} (기본)", "")
                else:
                    c.addItem(pid, pid)
            i = c.findData(cur) if cur and cur != default else c.findData("")
            c.setCurrentIndex(max(0, i))
        finally:
            c.blockSignals(False)
        self._profile_tip()

    def _profile_tip(self) -> None:
        pid = str(self.profile_combo.currentData() or "") or self._project_default()
        tip = "가상검증을 실행할 솔버 실행 설정. '(기본)'은 1. 환경의 프로젝트 기본을 따라갑니다."
        cat = getattr(self._app, "profile_catalog", None)
        try:
            p = cat.execution(pid) if cat is not None and pid else None
        except Exception:  # noqa: BLE001
            p = None
        if p is not None:
            tip += f"\n{pid}: 솔버 {p.solver_ref} · ncpu {p.ncpu} · 동시 작업 {p.max_parallel_jobs}"
        self.profile_combo.setToolTip(tip)

    def _profile_picked(self, _i: int = 0) -> None:
        self.set_profile(str(self.profile_combo.currentData() or "") or None)

    def set_profile(self, profile_id: str | None) -> bool:
        if not self._ensure_loaded():
            return False
        default = self._project_default()
        pid = None if (not profile_id or profile_id == default) else profile_id
        i = self.profile_combo.findData(pid or "")
        if i < 0:
            return False
        if self.profile_combo.currentIndex() != i:
            self.profile_combo.blockSignals(True)
            self.profile_combo.setCurrentIndex(i)
            self.profile_combo.blockSignals(False)
        self._profile_tip()
        if self._study.profile_id == pid:
            return True
        self._study = vm.set_profile(self._study, pid)
        self._edited()
        return True

    # ---------------------------------------------------------------- 미리보기·자동 저장

    def _start_preview(self) -> None:
        if self._svc is None or self._study is None or self._closed:
            return
        if self._task is not None:                  # 끝나면 `_preview_done`이 다시 부른다
            return
        req, study, svc = self._req, self._study, self._svc
        task = BackgroundTask(lambda: (req, svc.preview(study)), self)
        task.succeeded.connect(self._preview_ok)
        task.failed.connect(self._preview_failed)
        task.finished.connect(self._preview_done)
        self._task, self._task_req = task, req
        task.start()

    def _preview_ok(self, result: object) -> None:
        req, pv = result  # type: ignore[misc]
        if req != self._req:              # 늦게 온 옛 결과
            return
        self._apply_preview(pv, req)

    def _preview_failed(self, exc: object) -> None:
        if self._task_req != self._req:
            return
        self._show_preview_error(exc, self._task_req)

    def _show_preview_error(self, exc: object, req: int) -> None:
        self._preview = None
        self._applied = req
        self._update_runs()                 # 미리보기 오류: 설계안 '해석' 칸·조합 칸은 "—"(옛 수를 남기지 않음)
        self._update_combo_cells()
        self.count_label.setText("해석 —")
        self.issues_label.setText(describe_error(exc))  # type: ignore[arg-type]
        self.run_btn.setEnabled(False)

    def _preview_done(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.deleteLater()
        if self._applied != self._req and not self._timer.isActive():
            self._start_preview()

    def refresh_preview(self, sync: bool = False) -> None:
        """미리보기를 지금 다시 계산한다(sync = 화면 스레드에서 바로, 시험·캡처용)."""
        if not self._ensure_loaded():
            return
        self._timer.stop()
        if sync:
            try:
                pv = self._svc.preview(self._study)
            except Exception as e:  # noqa: BLE001
                self._show_preview_error(e, self._req)
                return
            self._apply_preview(pv, self._req)
            return
        self._start_preview()

    def wait_preview(self, timeout_ms: int = 10000) -> bool:
        """미리보기가 화면에 반영될 때까지 이벤트를 돌린다(시험·캡처용). 반영되면 True."""
        if not self._ensure_loaded():
            return False
        if self._timer.isActive():
            self._timer.stop()
            self._start_preview()
        end = time.monotonic() + timeout_ms / 1000.0
        while time.monotonic() < end:
            QApplication.processEvents()
            if self._applied == self._req and self._task is None and not self._timer.isActive():
                return True
            time.sleep(0.005)
        return self._applied == self._req

    def _apply_preview(self, pv: Any, req: int) -> None:
        self._preview = pv
        self._applied = req
        self._update_runs()
        self._update_combo_cells()
        self.count_label.setText(vm.count_text(pv))
        errors = [i for i in pv.issues if i.severity == "error"]
        warns = [i.message for i in pv.issues if i.severity != "error"]
        for c in pv.cells:
            warns.extend(w for w in c.warnings if w not in warns)
        if errors:
            more = f" 외 {len(errors) - 3}건" if len(errors) > 3 else ""
            self.issues_label.setText("설정 오류: " + " / ".join(i.message for i in errors[:3]) + more)
        else:
            self.issues_label.setText("")
        self.warn_label.setText(("참고: " + " / ".join(warns[:3]) + (f" 외 {len(warns) - 3}건" if len(warns) > 3
                                                                    else "")) if warns else "")
        self.run_btn.setEnabled(not errors and pv.runnable > 0)
        self.run_btn.setToolTip("" if self.run_btn.isEnabled() else
                                ("설정 오류를 고치면 켜집니다." if errors else "실행할 칸이 없습니다(모든 칸 제외)."))
        if not errors and not self._closed and pv.study_hash != self._saved_hash:
            try:
                self._svc.save_study(self._study)
                self._saved_hash = pv.study_hash
            except Exception as e:  # noqa: BLE001 - 자동 저장 실패는 창 안 글로
                self.issues_label.setText(f"자동 저장 실패: {describe_error(e)}")

    def pending_save(self) -> bool:
        """지금 편집 값이 마지막으로 저장(또는 읽은) 설정과 다르다(자동 저장 대기 중이거나 오류 설정)."""
        return self._study is not None and study_hash(normalized(self._study)) != self._saved_hash

    def flush(self) -> bool:
        """아직 저장되지 않은 편집을 지금(화면 스레드에서) 저장한다 — 디바운스·배경 미리보기를 기다리지 않는다. 검사는
        `save_study`의 것(구조 검사 + 프로젝트 대조, 자동 저장이 보는 미리보기 오류와 같은 `check`)이라 오류 설정은 쓰지
        않는다. 창 닫기·프로젝트 전환(`shutdown`)과 저장 설정 다시 읽기(`reload`) 전에 부른다. 썼으면 True."""
        if self._svc is None or not self.pending_save():
            return False
        assert self._study is not None
        try:
            saved = self._svc.save_study(self._study)
        except Exception:  # noqa: BLE001 - 오류 설정은 쓰지 않는다(오류 글은 미리보기가 창 안에 보인다)
            return False
        self._saved_hash = study_hash(normalized(saved))
        return True

    def shutdown(self) -> None:
        """창을 닫기 전(프로젝트 전환 포함, `MainWindow.shutdown`): 대기 중 편집을 바로 저장하고, 그 뒤에 끝나는 배경
        미리보기는 저장·새 미리보기를 하지 않는다(늦은 쓰기 없음)."""
        self._timer.stop()
        self.flush()
        self._closed = True

    # ---------------------------------------------------------------- 실행

    def run_verify(self) -> str | None:
        """[가상검증 실행]: 서비스가 다시 검사·저장·제출 → 워커 → `submitted`(창이 5번 › 가상검증으로)."""
        if not self._ensure_loaded():
            return None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            run_id = str(self._svc.submit(self._study, None))
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            lines = describe_error(e).splitlines()
            issues = list(getattr(e, "issues", ()) or ())
            text = lines[0] if lines else str(e)
            if issues:
                text += "\n" + "\n".join(f"· {i.message}" for i in issues[:3])
                if len(issues) > 3:
                    text += f"\n외 {len(issues) - 3}건"
            self._say(text, "danger")
            return None
        finally:
            QApplication.restoreOverrideCursor()
        self._saved_hash = study_hash(normalized(self._study))
        self._say(f"실행 요청됨: {run_id}. 5. 실행·진행 상황 › 가상검증에서 진행을 봅니다.", "success")
        self.submitted.emit(run_id)
        return run_id

    def busy(self) -> bool:
        return self._task is not None


__all__ = ["VerifyPlanPanel", "VARIANT_COLUMNS", "MATERIAL_COLUMNS", "CASE_COLUMNS", "COMBO_LINK"]
