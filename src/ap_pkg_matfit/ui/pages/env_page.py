"""환경 탭: 프로젝트·프로필 선택·환경 점검, 최근 프로젝트(고정 + 최근 10), 새 프로젝트(빈 프로젝트 또는 예시),
솔버 실행 프로필(머신 프로필 등록·수정·삭제, 목록에서 선택), 고급(작업당 코어 ncpu·최대 동시 작업 수·적응형 탐색,
[설정 저장] 하나로 실행 설정과 레시피 최적화기를 함께 저장), 시험기·지그 라이브러리, 재료카드 라이브러리(단계 18)."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSizePolicy, QSpinBox,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ap_pkg_matfit.application import project_folder, project_templates
from ap_pkg_matfit.ui import _files, theme
from ap_pkg_matfit.ui import run_data as rd
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages._recipe_picker import RecipePicker
from ap_pkg_matfit.ui.pages.fixture_library_panel import FixtureLibraryPanel
from ap_pkg_matfit.ui.pages.material_cards_page import MaterialCardsPanel
from ap_pkg_matfit.ui.pages.solver_profiles import SolverProfilePanel, kind_text, source_text
from ap_pkg_matfit.ui.recent_projects import list_entries
from ap_pkg_matfit.domain.labels import ERROR_CODE_KO, SEVERITY_KO, label
from ap_pkg_matfit.ui.stage_model import ADAPTIVE_OPTIMIZER, DEFAULT_OPTIMIZER, StageModel
from ap_pkg_matfit.ui.view_models import describe_error, dump_recipe, load_recipe_dict, to_project_relative
from ap_pkg_matfit.ui.widgets import check_icon

PROFILES = ("local_dyna", "local_dyna_mpp", "mock_test")
ADAPTIVE_KEY = "optimizer.adaptive"
PIN_ROLE = Qt.UserRole + 1       # 최근 목록 항목: 고정 여부
BLANK = "빈 프로젝트"
BLANK_HINT = "만들면 2. 모델에서 어떤 시험을 할지 고릅니다. 예시는 가상 데이터가 들어 있어 기능을 먼저 돌려 볼 때 고르세요."
EXISTS_ROLE = Qt.UserRole + 2    # 최근 목록 항목: project.json 존재 여부(없으면 열기 불가)


class EnvPage(QWidget):
    project_open_requested = Signal(str)
    adaptive_changed = Signal(bool)
    profile_changed = Signal(str, str)     # (예전 프로젝트 기본, 새 프로젝트 기본) — 4번 계획 프로필이 따라간다

    def __init__(self, app: AppLike, parent: QWidget | None = None,
                 app_factory: Callable[[Path], AppLike] | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._factory = app_factory
        self._settings = getattr(app, "user_settings", None)
        self._project_default = ""
        self.path_label = QLabel(str(app.project_root))
        self.project_label = QLabel("-")
        self.profile_combo = QComboBox()
        self.profile_combo.setEditable(True)
        self.check_btn = QPushButton("환경 점검")
        theme.set_role("primary", self.check_btn)
        self.open_btn = QPushButton("프로젝트 열기...")
        self.result_label = QLabel("아직 점검하지 않았습니다.")
        theme.set_badge(self.result_label, "neutral")
        self.table = theme.Table(["수준", "항목 종류", "항목", "내용"], "점검에서 발견된 문제가 여기에 표시됩니다.")
        theme.muted(self.path_label)
        self.path_label.setToolTip(str(app.project_root))
        self.path_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.project_label.setObjectName("cardTitle")

        # ---- 프로젝트
        proj, pl = theme.card("프로젝트")
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        form.addRow("프로젝트 폴더", self.path_label)
        form.addRow("프로젝트", self.project_label)
        form.addRow("솔버 실행 설정", self.profile_combo)
        pl.addLayout(form)
        row = QHBoxLayout()
        row.addWidget(self.check_btn)
        row.addWidget(self.open_btn)
        row.addStretch(1)
        pl.addLayout(row)
        pl.addWidget(self.result_label)
        pl.addStretch(1)

        # ---- 최근 프로젝트
        self.recent_list = QListWidget()
        self.recent_list.setAlternatingRowColors(True)
        self.recent_list.setMinimumHeight(270)           # 항목(이름+경로 2줄) 6개 정도가 보이게
        self.recent_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.recent_list.setTextElideMode(Qt.ElideMiddle)   # 긴 경로는 가운데를 줄임(툴팁에 전체 경로)
        self.recent_open_btn = QPushButton("열기")
        self.recent_pin_btn = QPushButton("고정")
        self.recent_remove_btn = QPushButton("목록에서 제거")
        self.recent_prune_btn = QPushButton("없는 경로 정리")
        self.recent_message = QLabel("")
        self.recent_message.setWordWrap(True)
        theme.muted(self.recent_message)
        recent, rl = theme.card("최근 프로젝트", "고정한 프로젝트가 위, 그 아래 최근에 연 프로젝트 10개. "
                                             "더블클릭으로 열기, 고정하면 목록에서 밀려나지 않습니다.", spacing=6)
        rl.addWidget(self.recent_list, 1)
        rrow = QHBoxLayout()
        rrow.addWidget(self.recent_pin_btn)
        rrow.addWidget(self.recent_remove_btn)
        rrow.addWidget(self.recent_prune_btn)
        rrow.addStretch(1)
        rrow.addWidget(self.recent_open_btn)
        rl.addLayout(rrow)
        rl.addWidget(self.recent_message)

        # ---- 새 프로젝트: 이름과 위치만 있으면 된다. 시험은 2. 모델에서 더한다. 예시 데이터가 든 프로젝트는 고를 때만
        self.example_combo = QComboBox()
        self.example_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)   # 긴 예시 이름이 카드를 넓히지 않게
        self.example_combo.setMinimumContentsLength(12)
        self.example_combo.addItem(BLANK, "")
        for t in project_templates.example_templates():
            self.example_combo.addItem(t.title, t.template_id)
            self.example_combo.setItemData(self.example_combo.count() - 1, t.description, Qt.ToolTipRole)
        self.new_hint = QLabel("")
        self.new_hint.setWordWrap(True)
        theme.muted(self.new_hint)
        self.new_location = QLineEdit(str(Path(app.project_root).parent))   # 기본: 지금 프로젝트의 상위 폴더
        self.new_location.setPlaceholderText("새 프로젝트 폴더를 만들 위치(상위 폴더)")
        self.new_location.setToolTip("이 위치 아래에 ID 이름의 폴더를 만듭니다. 없는 폴더면 함께 만듭니다.")
        self.new_browse = QPushButton("...")
        self.new_id = QLineEdit()
        self.new_id.setPlaceholderText("프로젝트 ID (예: pkg_b_2026) — 폴더 이름으로도 씀")
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("프로젝트 이름")
        self.new_target = QLabel("-")
        self.new_target.setWordWrap(True)
        self.new_target.setTextInteractionFlags(Qt.TextSelectableByMouse)
        theme.muted(self.new_target)
        self.create_btn = QPushButton("새 프로젝트 만들기")
        self.create_btn.setToolTip("위치 아래에 ID 이름의 폴더를 만들고, 그 안에 프로젝트를 만든 뒤 엽니다.")
        theme.set_role("primary", self.create_btn)
        self.new_message = QLabel("")
        self.new_message.setWordWrap(True)
        theme.muted(self.new_message)
        tpl, tl = theme.card("새 프로젝트", spacing=6)
        tform = QFormLayout()
        tform.setVerticalSpacing(6)
        frow = QHBoxLayout()
        frow.addWidget(self.new_location, 1)
        frow.addWidget(self.new_browse)
        tform.addRow("위치", frow)
        tform.addRow("ID", self.new_id)
        tform.addRow("이름", self.new_name)
        tform.addRow("만들 폴더", self.new_target)
        tform.addRow("예시(선택)", self.example_combo)
        tl.addLayout(tform)
        tl.addWidget(self.new_hint)
        tl.addWidget(self.create_btn)
        tl.addWidget(self.new_message)

        # ---- 점검 항목
        checklist, cl = theme.card("점검 항목", "솔버 실행 설정이 이 컴퓨터에서 실행 가능한지 항목별로 확인합니다.")
        grid = QHBoxLayout()
        grid.setSpacing(10)
        self.check_items: dict[str, tuple[QFrame, QLabel, QLabel]] = {}
        for key, title, _ in rd.ENV_GROUPS:
            box = QFrame()
            box.setObjectName("kpiCard")
            bl = QHBoxLayout(box)
            bl.setContentsMargins(12, 10, 12, 10)
            icon = check_icon(None)
            txt = QVBoxLayout()
            txt.setSpacing(0)
            name = QLabel(title)
            name.setStyleSheet("font-weight:700;")
            detail = QLabel("점검 전")
            detail.setWordWrap(True)
            theme.muted(detail)
            txt.addWidget(name)
            txt.addWidget(detail)
            bl.addWidget(icon)
            bl.addLayout(txt, 1)
            grid.addWidget(box, 1)
            self.check_items[key] = (box, icon, detail)
        cl.addLayout(grid)
        details, dl = theme.card("세부 문제")
        dl.addWidget(self.table, 1)

        basic = QWidget()
        bl = theme.page_layout(basic)
        bl.setContentsMargins(0, 8, 0, 0)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(proj, 4)
        top.addWidget(recent, 4)
        top.addWidget(tpl, 4)
        bl.addLayout(top)
        bl.addWidget(checklist)
        bl.addWidget(details, 1)

        # ---- 고급
        self.ncpu_spin = QSpinBox()
        self.ncpu_spin.setRange(1, 256)
        self.jobs_spin = QSpinBox()
        self.jobs_spin.setRange(1, 256)
        for sp in (self.ncpu_spin, self.jobs_spin):
            sp.setMaximumWidth(160)
        self.effective_label = QLabel("")
        theme.muted(self.effective_label)
        self.save_btn = QPushButton("설정 저장")
        theme.set_role("primary", self.save_btn)
        self.save_btn.setToolTip("솔버 실행 설정 값(ncpu·동시 작업 수)을 저장하고, 계획 파일을 골랐으면 그 계획 파일의 "
                                 "모든 단계의 탐색 방법도 바꿔 저장합니다.")
        self.adaptive_check = QCheckBox("적응형 탐색 사용(첫 해석 결과로 범위 중심 옮김 · 최적값이 범위 끝이면 그쪽으로 범위 이동 · 충분히 맞으면 일찍 끝냄, 기본 켬)")
        self.adaptive_check.setChecked(self.adaptive_default())
        self.recipe_picker = RecipePicker(app.project_root)
        self.advanced_message = QLabel("")
        self.advanced_message.setWordWrap(True)
        theme.muted(self.advanced_message)
        exe, el = theme.card("솔버 실행 설정 고급(이 프로젝트 전용 값)", "선택한 솔버 실행 설정에 이 프로젝트 전용 값을 덮어씁니다. "
                                            "이 PC 설정의 한도가 우선합니다.")
        eform = QFormLayout()
        eform.setHorizontalSpacing(16)
        eform.setVerticalSpacing(8)
        eform.addRow("작업당 코어(ncpu)", self.ncpu_spin)
        eform.addRow("최대 동시 작업 수", self.jobs_spin)
        el.addLayout(eform)
        el.addWidget(self.effective_label)
        opt, ol = theme.card("탐색 방법", "체크하면 최적화 단계 표의 새 단계가 적응형 LHS(adaptive_lhs@3)를 씁니다(끄면 "
                                       "기본 LHS, lhs_search@1). 아래에서 계획 파일을 고르면 [설정 저장] 때 그 계획 파일의 모든 "
                                       "단계에도 반영합니다(비우면 계획 파일은 그대로).")
        ol.addWidget(self.adaptive_check)
        ol.addWidget(self.recipe_picker)
        srow = QHBoxLayout()
        srow.addWidget(self.save_btn)
        srow.addWidget(self.advanced_message, 1)
        adv = QWidget()
        al = theme.page_layout(adv)
        al.setContentsMargins(0, 8, 0, 0)
        al.addWidget(exe)
        al.addWidget(opt)
        al.addLayout(srow)
        al.addStretch(1)

        # ---- 솔버 실행 프로필(머신 프로필 등록·수정·삭제, 목록에서 골라 쓰기)
        self.solver_profiles = SolverProfilePanel(getattr(app, "profile_catalog", None))
        solver = QWidget()
        sl = theme.page_layout(solver)
        sl.setContentsMargins(0, 8, 0, 0)
        sl.addWidget(self.solver_profiles, 1)

        # ---- 시험기·지그 전역 라이브러리(프로그램 단위 등록, 프로젝트는 참조만)
        self.fixture_library = FixtureLibraryPanel(getattr(app, "fixture_library", None))
        fixtures = QWidget()
        fl = theme.page_layout(fixtures)
        fl.setContentsMargins(0, 8, 0, 0)
        fl.addWidget(self.fixture_library, 1)

        # ---- 재료카드 전역 라이브러리(단계 18 L2, 같은 루트의 materials/). 없으면 탭은 있되 비활성 + 이유 문구
        self.material_cards = MaterialCardsPanel(app)
        cards = QWidget()
        mcl = theme.page_layout(cards)
        mcl.setContentsMargins(0, 8, 0, 0)
        mcl.addWidget(self.material_cards, 1)

        self.sub_tabs = QTabWidget()
        self.sub_tabs.addTab(basic, "프로젝트·점검")
        self.sub_tabs.addTab(solver, "솔버 실행 설정")
        self.sub_tabs.addTab(adv, "고급")
        self.sub_tabs.addTab(fixtures, "시험기·지그 라이브러리")
        self.cards_tab_index = self.sub_tabs.addTab(cards, "재료카드 라이브러리")
        if not self.material_cards.available():
            self.sub_tabs.setTabToolTip(self.cards_tab_index, "재료카드 라이브러리를 쓸 수 없습니다(전역 라이브러리 "
                                                              "폴더 연결 안 됨).")
        self.solver_tab_index, self.advanced_tab_index, self.fixture_tab_index = 1, 2, 3
        lay = theme.page_layout(self)
        lay.addWidget(self.sub_tabs, 1)

        self.check_btn.clicked.connect(self.check)
        self.open_btn.clicked.connect(self._choose_project)
        self.recent_list.itemDoubleClicked.connect(lambda _it: self._open_recent())
        self.recent_list.currentItemChanged.connect(lambda *_a: self._recent_selection_changed())
        self.recent_open_btn.clicked.connect(self._open_recent)
        self.recent_pin_btn.clicked.connect(self._toggle_pin)
        self.recent_remove_btn.clicked.connect(self._remove_recent)
        self.recent_prune_btn.clicked.connect(self._prune_recent)
        self.new_browse.clicked.connect(self._choose_new_folder)
        self.new_location.textChanged.connect(lambda _t: self._update_new_target())
        self.new_id.textChanged.connect(lambda _t: self._update_new_target())
        self.create_btn.clicked.connect(self.create_project)
        self.example_combo.currentIndexChanged.connect(self._show_new_hint)
        self.profile_combo.currentTextChanged.connect(lambda _t: self.load_overrides())
        self.profile_combo.activated.connect(lambda _i: self.set_project_profile())
        self.save_btn.clicked.connect(self.save_settings)
        self.adaptive_check.toggled.connect(self._adaptive_toggled)
        self.solver_profiles.use_requested.connect(self.use_profile)
        self.solver_profiles.changed.connect(self.refresh_profiles)
        self.refresh()
        self._show_new_hint()
        self._update_new_target()

    # ---------------------------------------------------------------- 기본
    def refresh(self) -> None:
        try:
            m = self._app.project_service.load()
            self.project_label.setText(f"{m.name} ({m.project_id})")
            self._project_default = m.default_profile or ""
            default = m.default_profile or "local_dyna"
        except Exception as e:  # noqa: BLE001
            self.project_label.setText(describe_error(e))
            self._project_default = ""
            default = "local_dyna"
        self.solver_profiles.refresh()
        self.refresh_profiles(current=default)
        self.refresh_recent()
        self.load_overrides()

    def profile_choices(self) -> list[str]:
        """콤보 항목: 솔버 실행 프로필 목록(내장 + 머신 등록 + 프로젝트). 목록을 못 읽으면 기본 3개."""
        ids = self.solver_profiles.ids() or list(PROFILES)
        if self._project_default and self._project_default not in ids:
            ids.insert(0, self._project_default)
        return ids

    def refresh_profiles(self, current: str | None = None) -> None:
        """실행 프로필 콤보를 목록으로 다시 채운다(현재 선택 유지)."""
        cur = current if current is not None else self.profile_id()
        infos = {i.profile_id: i for i in self.solver_profiles.infos}
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        for pid in self.profile_choices():
            self.profile_combo.addItem(pid)
            info = infos.get(pid)
            if info is not None:
                tip = f"{kind_text(info)} · {source_text(info)}" + (
                    f"\n{' '.join(info.solver_command)}" if info.solver_command else "")
                self.profile_combo.setItemData(self.profile_combo.count() - 1, tip, Qt.ToolTipRole)
        self.profile_combo.setCurrentText(cur)
        self.profile_combo.blockSignals(False)
        if current is None:
            self.load_overrides()

    def set_project_profile(self) -> bool:
        """고른 실행 프로필을 프로젝트 기본(default_profile)으로 저장한다. 4번 계획 프로필이 이 값을 따라간다."""
        pid = self.profile_id()
        old = self._project_default
        if not pid or pid == old:
            return False
        try:
            self._app.project_service.set_default_profile(pid)
        except Exception as e:  # noqa: BLE001
            self.result_label.setText(describe_error(e))
            theme.set_badge(self.result_label, "danger")
            return False
        self._project_default = pid
        self.profile_changed.emit(old, pid)
        return True

    def use_profile(self, profile_id: str) -> None:
        """'이 프로필 사용': 실행 프로필 콤보를 바꾸고 프로젝트·점검 탭으로 돌아간다."""
        self.profile_combo.setCurrentText(profile_id)
        self.set_project_profile()
        self.sub_tabs.setCurrentIndex(0)
        self.result_label.setText(f"솔버 실행 설정 {profile_id}을(를) 골랐습니다. [환경 점검]으로 확인하세요.")
        theme.set_badge(self.result_label, "info")

    def show_material_cards(self) -> None:
        """재료카드 라이브러리 하위 탭을 고른다(2. 모델 카드 고르기 창의 [라이브러리 열기])."""
        self.sub_tabs.setCurrentIndex(self.cards_tab_index)

    def refresh_recent(self, select: str | None = None) -> None:
        """고정 → 최근 순으로 다시 채운다. 항목의 실제 경로는 Qt.UserRole, 고정 여부는 PIN_ROLE, 존재 여부는 EXISTS_ROLE."""
        self.recent_list.clear()
        pinned, recent = list_entries(self._settings)
        muted = QColor(theme.TEXT_FAINT)
        for e in (*pinned, *recent):
            head = f"고정 · {e.name}" if e.pinned else e.name
            if e.suffix:
                head += f"  {e.suffix}"
            it = QListWidgetItem(f"{head}\n{e.path}")
            it.setData(Qt.UserRole, e.path)
            it.setData(PIN_ROLE, e.pinned)
            it.setData(EXISTS_ROLE, e.exists)
            it.setToolTip(e.path if e.exists else f"{e.path}\nproject.json이 없어 열 수 없습니다.")
            if e.exists and e.suffix:
                it.setToolTip(f"{e.path}\n" + ("예전 버전 프로젝트 — 열면 새 형식 사본으로 변환합니다(원본은 그대로)."
                                                if e.schema == 1 else "이 버전에서 열 수 없는 프로젝트입니다."))
            if e.pinned:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            if not e.exists:
                it.setForeground(muted)
            self.recent_list.addItem(it)
            if select is not None and e.path == select:
                self.recent_list.setCurrentItem(it)
        if not pinned and not recent:
            self.recent_list.addItem("(최근 프로젝트 없음)")
            self.recent_list.item(0).setFlags(Qt.NoItemFlags)
        self._recent_selection_changed()

    def _recent_current(self) -> QListWidgetItem | None:
        it = self.recent_list.currentItem()
        return it if it is not None and it.data(Qt.UserRole) else None

    def _recent_selection_changed(self) -> None:
        it = self._recent_current()
        has = it is not None and self._settings is not None
        self.recent_open_btn.setEnabled(has and bool(it.data(EXISTS_ROLE)))
        self.recent_pin_btn.setEnabled(has)
        self.recent_remove_btn.setEnabled(has)
        self.recent_pin_btn.setText("고정 해제" if has and it.data(PIN_ROLE) else "고정")
        self.recent_prune_btn.setEnabled(self._settings is not None)

    def _toggle_pin(self) -> None:
        it = self._recent_current()
        if it is None or self._settings is None:
            return
        path = str(it.data(Qt.UserRole))
        try:
            self._settings.set_project_pinned(path, not bool(it.data(PIN_ROLE)))
        except Exception as e:  # noqa: BLE001
            self.recent_message.setText(describe_error(e))
            return
        self.refresh_recent(select=path)

    def _remove_recent(self) -> None:
        it = self._recent_current()
        if it is None or self._settings is None:
            return
        path = str(it.data(Qt.UserRole))
        try:
            self._settings.remove_recent_project(path)
        except Exception as e:  # noqa: BLE001
            self.recent_message.setText(describe_error(e))
            return
        self.recent_message.setText(f"목록에서 제거했습니다(폴더는 그대로): {path}")
        self.refresh_recent()

    def _prune_recent(self) -> None:
        if self._settings is None:
            return
        try:
            gone = self._settings.prune_missing_projects()
        except Exception as e:  # noqa: BLE001
            self.recent_message.setText(describe_error(e))
            return
        self.recent_message.setText(f"없는 경로 {len(gone)}개를 정리했습니다." if gone else "정리할 경로가 없습니다.")
        self.refresh_recent()

    def profile_id(self) -> str:
        return self.profile_combo.currentText().strip()

    def check(self) -> None:
        self.table.setRowCount(0)
        try:
            issues = list(self._app.project_service.check_environment(self.profile_id()))
        except Exception as e:  # noqa: BLE001
            self.result_label.setText(describe_error(e))
            return
        errors = [i for i in issues if i.severity == "error"]
        self._show_groups(issues)
        theme.set_badge(self.result_label, "success" if not issues else ("danger" if errors else "warning"))
        self.result_label.setText("환경 점검 통과: 문제가 없습니다." if not issues else
                                  f"문제 {len(errors)}건, 경고 {len(issues) - len(errors)}건")
        self.table.setRowCount(len(issues))
        for r, i in enumerate(issues):
            for c, v in enumerate((label(SEVERITY_KO, i.severity), label(ERROR_CODE_KO, i.code), i.path, i.message)):
                item = QTableWidgetItem(v)
                if c == 1:
                    item.setToolTip(str(i.code))
                self.table.setItem(r, c, item)

    def _show_groups(self, issues: list) -> None:
        for key, _title, items in rd.env_groups(issues):
            box, icon, detail = self.check_items[key]
            bad = any(i.severity == "error" for i in items)
            ok = not items
            new_icon = check_icon(True if ok else (False if bad else None))
            if not ok and not bad:
                new_icon.setText("!")
                bg, fg, _ = theme.BADGES["warning"]
                new_icon.setStyleSheet(f"background:{bg};color:{fg};border-radius:13px;font-weight:700;")
            box.layout().replaceWidget(icon, new_icon)
            icon.deleteLater()
            self.check_items[key] = (box, new_icon, detail)
            detail.setText("통과" if ok else "; ".join(f"{i.path}: {i.message}" for i in items[:2]))

    def _choose_project(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "프로젝트 폴더 선택", str(self._app.project_root))
        if d:
            self.project_open_requested.emit(d)

    def _open_recent(self) -> None:
        it = self._recent_current()
        if it is not None and self._settings is not None and it.data(EXISTS_ROLE):
            self.project_open_requested.emit(str(it.data(Qt.UserRole)))

    # ---------------------------------------------------------------- 새 프로젝트
    def _show_new_hint(self, *_a) -> None:  # noqa: ANN002
        """고른 것의 설명 한 줄: 빈 프로젝트면 다음에 할 일, 예시면 그 내용."""
        tid = self.example_combo.currentData()
        t = next((t for t in project_templates.example_templates() if t.template_id == tid), None)
        self.new_hint.setText(BLANK_HINT if t is None else f"{t.description} · 케이스 {len(t.cases)}개 · recipes/{t.template_id}.yaml")

    def _choose_new_folder(self) -> None:
        start = self.new_location.text().strip() or str(Path(self._app.project_root).parent)
        d = QFileDialog.getExistingDirectory(self, "새 프로젝트를 만들 위치(상위 폴더)", start)
        if d:
            self.new_location.setText(str(Path(d)))

    def _update_new_target(self) -> None:
        """입력 중 미리보기: 위치\\ID(글자만 계산, 폴더는 [새 프로젝트 만들기]에서 검사·생성)."""
        t = project_folder.preview_dir(self.new_location.text(), self.new_id.text())
        self.new_target.setText(t or "위치(전체 경로)와 ID를 넣으면 만들 폴더가 여기 보입니다.")
        self.new_target.setToolTip(t or "")

    def create_project(self) -> str | None:
        """위치 아래에 ID 이름의 폴더를 만들고(없으면 상위 폴더까지) 빈 프로젝트나 고른 예시 프로젝트를 만든 뒤 열기를 요청한다.
        만든 폴더 경로를 돌려준다. 폴더 규칙은 `application/project_folder.py`."""
        if self._factory is None:
            self.new_message.setText("이 창에서는 새 프로젝트를 만들 수 없습니다(바탕화면의 프로그램 아이콘으로 실행하세요).")
            return None
        pid = self.new_id.text().strip()
        try:
            target = project_folder.target_dir(self.new_location.text(), pid)
        except Exception as e:  # noqa: BLE001
            self.new_message.setText(describe_error(e))
            return None
        made = not target.exists()
        try:
            project_folder.make_dir(target)
            new_app = self._factory(target)
            name, profile = self.new_name.text().strip() or pid, self.profile_id() or "local_dyna"
            if example := str(self.example_combo.currentData()):
                project_templates.create_project(new_app.project_service, example, pid, name, profile, links=new_app.recipe_links)
            else:
                new_app.project_service.init_project(pid, name, profile)
        except Exception as e:  # noqa: BLE001
            left = f" — 폴더 {target}가 일부 만들어졌을 수 있습니다." if made and target.exists() else ""
            self.new_message.setText(describe_error(e) + left)
            return None
        folder = str(target)
        self.new_message.setText(f"만들었습니다: {folder}")
        self.project_open_requested.emit(folder)
        return folder

    # ---------------------------------------------------------------- 고급
    def adaptive_default(self) -> bool:
        """적응형 탐색 기본값: 켬(사용자가 끈 적이 있으면 그 설정)."""
        if self._settings is None:
            return True
        try:
            return bool(self._settings.get(ADAPTIVE_KEY, True))
        except Exception:  # noqa: BLE001
            return True

    def load_overrides(self) -> None:
        pid = self.profile_id()
        try:
            ov = dict(self._app.project_service.execution_overrides(pid))
        except Exception:  # noqa: BLE001
            ov = {}
        eff = None
        catalog = getattr(self._app, "profile_catalog", None)
        if catalog is not None:
            try:
                eff = catalog.execution(pid)
            except Exception:  # noqa: BLE001 - 없는 프로필
                eff = None
        self.ncpu_spin.setValue(int(ov.get("ncpu", eff.ncpu if eff else 1)))
        self.jobs_spin.setValue(int(ov.get("max_parallel_jobs", eff.max_parallel_jobs if eff else 1)))
        self.effective_label.setText(
            f"{pid}: 적용 값 ncpu {eff.ncpu} · 동시 작업 {eff.max_parallel_jobs} · 솔버 {eff.solver_ref}"
            + (" (이 프로젝트 전용 값 있음)" if ov else "") if eff else f"{pid}: 솔버 실행 설정을 찾을 수 없습니다.")

    def save_settings(self) -> bool:
        """[설정 저장]: 실행 프로필 덮어쓰기 저장 + (레시피를 골랐으면) 레시피 최적화기 반영·저장."""
        done = self.save_overrides()
        if not done:
            return False
        if self.recipe_picker.path():
            rec = self.save_recipe_optimizer()
            if rec is None:
                return False
            done += " · " + rec
        self.advanced_message.setText(done)
        theme.set_tone(self.advanced_message, "success")
        return True

    def save_overrides(self) -> str:
        """실행 프로필 덮어쓰기 저장. 성공하면 결과 문구, 실패하면 빈 문자열."""
        pid = self.profile_id()
        try:
            self._app.project_service.save_execution_overrides(pid, ncpu=int(self.ncpu_spin.value()),
                                                               max_parallel_jobs=int(self.jobs_spin.value()))
        except Exception as e:  # noqa: BLE001
            self.advanced_message.setText(describe_error(e))
            theme.set_tone(self.advanced_message, "danger")
            return ""
        self.load_overrides()
        return f"{pid} 실행 설정을 저장했습니다."

    def _adaptive_toggled(self, on: bool) -> None:
        if self._settings is not None:
            try:
                self._settings.set(ADAPTIVE_KEY, bool(on))
            except Exception as e:  # noqa: BLE001
                self.advanced_message.setText(describe_error(e))
        self.adaptive_changed.emit(bool(on))

    def save_recipe_optimizer(self) -> str | None:
        """고른 레시피의 모든 Stage 최적화기를 체크 상태대로 바꿔 저장. 결과 문구(실패면 None)."""
        try:
            rel = to_project_relative(self._app.project_root, self.recipe_picker.path())
            model = StageModel.from_recipe(load_recipe_dict(_files.read_recipe_text(self._app.project_root, rel)))
            ref = ADAPTIVE_OPTIMIZER if self.adaptive_check.isChecked() else DEFAULT_OPTIMIZER
            model.set_optimizer(ref)
            self._app.project_service.save_recipe(rel, dump_recipe(model.to_recipe()))
        except Exception as e:  # noqa: BLE001
            self.advanced_message.setText(describe_error(e))
            theme.set_tone(self.advanced_message, "danger")
            return None
        return f"{rel}: 모든 단계의 탐색 방법을 {ref}로 저장했습니다."
