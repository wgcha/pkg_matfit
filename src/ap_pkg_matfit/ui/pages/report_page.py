"""6. 결과·리포트 탭: 하위 탭 [최적화 | 가상검증](4·5·6번 연동, `ui/modes.py`).

- 최적화: 실행 선택(탭을 열면 자동 갱신, 가상검증 실행 제외), 오버레이 HTML 열기, 승인(승인/보류/반려), 물성 카드
  내보내기(발행), [재료카드 라이브러리에 등록](승인·발행된 material.k → 1. 환경 › 재료카드 라이브러리, V2b §8.1).
  굽힘 단계의 목표가 '기울기와 강도'면 그래프 아래에 '강도' 카드(`StrengthCard`, 단계 38 §8).
- 가상검증: 케이스 × 설계안 지표 표 + 겹친 곡선 + [리포트 열기](`VerifyResultPanel`). 예전 '설계안 비교'는 4. 해석 계획 ›
  가상검증이 대신한다(재료카드 관리는 1. 환경 › 재료카드 라이브러리).

물리 타당성(단계 22 K1 §5.7): 판정이 있으면 승인 칸 위에 요약 한 줄, 주의 이상이면 사유 필수 표시, 비물리면 [승인]을
끈다(보류·반려는 됨). 실제 거부는 ApprovalService가 한다.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy, QSplitter, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.approval_service import ApprovalDecision, make_decision_id
from ap_pkg_matfit.application.speed_scope import speed_scope
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.knowledge.plausibility import GRADE_KO, GUARD_GRADES, Grade, summary_text, verdict_lines
from ap_pkg_matfit.domain.labels import APPROVAL_KO, REPORT_STATUS_KO, label
from ap_pkg_matfit.ui import _files, theme
from ap_pkg_matfit.ui import run_data as rd
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui._tasks import BackgroundTask, start_task
from ap_pkg_matfit.ui.modes import ModeTabs
from ap_pkg_matfit.ui.pages.strength_card import StrengthCard
from ap_pkg_matfit.ui.pages.verify_result import VerifyResultPanel
from ap_pkg_matfit.ui.view_models import (best_candidate_errors, describe_error, parse_csv,
                                          status_label)
from ap_pkg_matfit.ui.widgets import KpiCard, OverlayChart, Stepper, demo_banner, empty_axes, make_canvas

_APPROVABLE = ("succeeded", "completed_with_warnings")
REGISTER_TIP = ("승인 뒤 내보낸 물성 카드(material.k)를 재료마다 1. 환경 › 재료카드 라이브러리에 값 카드로 등록합니다(값으로 손실 "
                "없이 못 바꾸는 재료는 원본 카드). 같은 내용은 한 항목입니다.")
REGISTER_NO_CARD = "승인 뒤 내보낸 물성 카드가 없습니다 — [승인] 뒤 [물성 카드 내보내기]를 먼저 누르세요."
REGISTER_NO_LIBRARY = "재료카드 라이브러리를 쓸 수 없습니다(전역 라이브러리 폴더가 연결되지 않음)."
REGISTER_UNPHYSICAL = "물리 타당성: 물리적으로 불가능한 값은 재료카드 라이브러리에 등록할 수 없습니다."
REGISTER_DONE = ("재료카드 라이브러리에 등록: {names} — 2. 모델 › PKG 재료카드 칸이나 4 › 가상검증 설계안에서 고를 수 "
                 "있습니다.")
REGISTER_BUSY = "등록하는 중…"
REGISTER_EXISTING = " (이미 있음)"     # 같은 내용의 카드가 다른 출처(가져오기·다른 실행)로 이미 있음: 처음 값 유지
LOAD_BUSY = "소재 하중을 읽는 중…"
LOAD_SAVED = "실행 {run_id}의 소재 하중을 저장했습니다(케이스 {n}개): {path}"
VALIDATION_ITEM = "검증"                # 단계 고르기의 마지막 항목: 검증 케이스의 결과(있을 때만)
ERRORS_TITLE = "지표 오차 · 단계별 최적 후보"
REFERENCE_COLOR = "#9CA3AF"           # 점수에 안 들어간 지표의 막대
REGISTER_OTHER_RUN = "실행 {run_id}의 등록 결과 — "   # 등록하는 동안 다른 실행을 골랐으면 결과 글 앞에(어느 실행인지)


def _stepper_states(status: str, approval: str, published: bool) -> list[str]:
    """검토 → 승인 → 발행 단계 상태."""
    review = "done" if approval in ("approved", "held", "rejected") else (
        "current" if status in _APPROVABLE else "todo")
    appr = {"approved": "done", "held": "held", "rejected": "failed"}.get(approval, "todo")
    pub = "done" if published else ("current" if approval == "approved" else "todo")
    if approval == "pending" and status in _APPROVABLE:
        appr = "todo"
    return [review, appr, pub]
_NOT_PUBLISHABLE = ("queued", "running", "waiting_license", "interrupted")


class ReportPage(QWidget):
    published = Signal(str)
    cards_registered = Signal()          # 승인 물성을 전역 재료카드 라이브러리에 등록함(1번 목록·2번 카드 이름 다시 읽기)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.run_id: str | None = None
        self._plan: dict | None = None
        self.run_combo = QComboBox()
        self.run_combo.setToolTip("탭을 열 때마다 실행 목록과 상태를 다시 읽습니다.")
        self.status_label = QLabel("-")
        theme.set_badge(self.status_label, "neutral")
        self.path_label = QLabel("-")
        self.path_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        theme.muted(self.path_label)
        self.open_btn = QPushButton("리포트 열기")
        self.load_btn = QPushButton("소재 하중 저장(CSV)")
        self.load_btn.setEnabled(False)
        self.pick_save: Callable[[str], str] = lambda start: QFileDialog.getSaveFileName(
            self, "소재 하중 저장", start, "CSV (*.csv)")[0]
        self._load_ready = False                       # 끝난 실행을 골랐는가
        self._load_task: BackgroundTask | None = None
        self._load_goal = ("", "")                     # 저장을 시작한 실행과 파일
        self.gate_label = QLabel("")
        self.gate_label.setWordWrap(True)
        self.gate_label.setProperty("note", True)
        self.plaus_label = QLabel("")            # 물리 타당성 요약(판정이 없으면 숨김)
        self.plaus_label.setWordWrap(True)
        self.plaus_label.setVisible(False)
        self._plaus = None                       # 지금 실행의 판정(지금 근거)
        self.reviewer_edit = QLineEdit()
        self.reviewer_edit.setPlaceholderText("예: eng.kim")
        self.reason_edit = QPlainTextEdit()
        self.reason_edit.setMaximumHeight(64)
        self.reason_edit.setPlaceholderText("판단 근거(합격 판정·검증 결과 등)")
        self.approve_btn = QPushButton("승인")
        self.hold_btn = QPushButton("보류")
        self.reject_btn = QPushButton("반려")
        self.publish_btn = QPushButton("물성 카드 내보내기")
        self.publish_btn.setToolTip("승인된 물성으로 LS-DYNA *MAT 카드(material.k)와 리포트를 publish/ 폴더에 씁니다"
                                    "(보류·반려면 결정 기록만).")
        self.register_btn = QPushButton("재료카드 라이브러리에 등록")
        self.register_btn.setToolTip(REGISTER_TIP)
        self.register_btn.setEnabled(False)
        self._register_why = REGISTER_NO_CARD          # 버튼이 꺼진 이유("" = 켤 수 있음)
        self._register_task: BackgroundTask | None = None
        self._register_rid: str | None = None          # 등록을 시작한 실행("(이미 있음)" 판정·결과 글은 이 실행 기준)
        self.registered: list[Any] = []                # 마지막 등록 결과(일부만 등록됐으면 그 항목)
        theme.set_role("primary", self.approve_btn, self.publish_btn)
        theme.set_role("danger", self.reject_btn)
        self.archive_check = QCheckBox("실행 기록 압축본(zip) 포함")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.demo_banner = demo_banner()
        self.stepper = Stepper(("검토", "승인", "내보내기"))
        self.kpi_cards = [KpiCard(m) for m in rd.FIVE_METRICS]     # 5대 지표 단계(굽힘)
        self.tape_cards = [KpiCard(m) for m in rd.TAPE_METRICS]     # 흡수 에너지를 재는 단계(테이프 정적·준정적 압축)
        self.fast_cards = [KpiCard(m) for m in rd.FAST_METRICS]     # 하중–시간 단계(CHIT·테이프 고속·고속 전단·충격 압축)
        # 지표 묶음 → 카드. 고른 단계의 시험 설명서가 묶음을 정하고(`rd.card_metrics`), 처음 보는 묶음이면 카드를 더 만든다
        self._card_sets: dict[tuple[str, ...], list[KpiCard]] = {
            rd.FIVE_METRICS: self.kpi_cards, rd.TAPE_METRICS: self.tape_cards, rd.FAST_METRICS: self.fast_cards}
        self._rows: list = []                   # 지금 실행의 지표 행(피팅 단계, `rd.result_rows`)
        self._validation: rd.ValidationView | None = None
        self.tape_warning = QLabel("")          # 최적 후보 해석에 붙은 표시(운동 에너지 등)
        self.tape_warning.setWordWrap(True)
        theme.set_tone(self.tape_warning, "warning")
        self.tape_warning.setVisible(False)
        self.speed_note = QLabel("")            # 한 속도 카드라 다른 속도에서는 맞지 않을 수 있다는 참고(`speed_scope`)
        self.speed_note.setWordWrap(True)
        theme.muted(self.speed_note)
        self.speed_note.setVisible(False)
        self.canvas, self.figure = make_canvas(5, 3)
        self.overlay = OverlayChart("단계별 시험 vs 해석")
        self.strength = StrengthCard(app)       # 시험 하중에서 구한 층별 강도(그런 단계가 없는 실행은 숨김)
        self.stage_combo = QComboBox()
        self.stage_combo.setMinimumWidth(110)
        self.rank_label = QLabel("검증 케이스 순위 비교 결과가 아직 없습니다.")
        self.rank_label.setWordWrap(True)
        self.rank_badge = QLabel("-")
        theme.set_badge(self.rank_badge, "neutral")

        # 오른쪽: 실행·상태, 검토·승인, 순위 검증
        st_card, sl = theme.card("검토 대상 실행", spacing=8)
        head = QHBoxLayout()
        head.addWidget(self.run_combo, 1)
        sl.addLayout(head)
        srow = QHBoxLayout()
        srow.addWidget(self.status_label)
        srow.addStretch(1)
        srow.addWidget(self.open_btn)
        sl.addLayout(srow)
        lrow = QHBoxLayout()                    # 상태 배지("완료(경고 있음) · 승인됨")가 길어 한 줄에 못 넣는다
        lrow.addStretch(1)
        lrow.addWidget(self.load_btn)
        sl.addLayout(lrow)
        sl.addWidget(self.stepper)
        sl.addWidget(self.path_label)
        ap_card, al = theme.card("검토·승인", spacing=8)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        form.addRow("검토자", self.reviewer_edit)
        form.addRow("사유", self.reason_edit)
        al.addWidget(self.plaus_label)
        al.addLayout(form)
        b1 = QHBoxLayout()
        for b in (self.approve_btn, self.hold_btn, self.reject_btn):
            b1.addWidget(b)
        al.addLayout(b1)
        b2 = QHBoxLayout()
        b2.addWidget(self.archive_check)
        b2.addStretch(1)
        b2.addWidget(self.publish_btn)
        al.addLayout(b2)
        b3 = QHBoxLayout()
        b3.addStretch(1)
        b3.addWidget(self.register_btn)
        al.addLayout(b3)
        al.addWidget(self.gate_label)
        al.addWidget(self.message)
        rk_card, kl = theme.card(spacing=6)
        rh = QHBoxLayout()
        rt = QLabel("검증 케이스 순위 비교")
        rt.setObjectName("cardTitle")
        rh.addWidget(rt)
        rh.addStretch(1)
        rh.addWidget(self.rank_badge)
        kl.addLayout(rh)
        kl.addWidget(self.rank_label)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(12)
        rl.addWidget(st_card)
        rl.addWidget(ap_card)
        rl.addWidget(rk_card)
        rl.addStretch(1)
        right.setFixedWidth(380)

        # 왼쪽: KPI 행, 그래프
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(12)
        ll.addWidget(self.demo_banner)
        kpis = QHBoxLayout()
        kpis.setSpacing(10)
        self._kpi_row = kpis
        for k in (*self.kpi_cards, *self.tape_cards, *self.fast_cards):
            kpis.addWidget(k, 1)
        for k in (*self.tape_cards, *self.fast_cards):
            k.setVisible(False)
        ll.addLayout(kpis)
        ll.addWidget(self.tape_warning)
        ll.addWidget(self.speed_note)
        ov_card, ol = theme.card(spacing=6)
        lab = QLabel("단계")
        theme.picker(lab, self.stage_combo)              # 5번 탭과 같은 모양(케이스 고르기와 함께)
        self.overlay.head.insertWidget(2, lab)
        self.overlay.head.insertWidget(3, self.stage_combo)
        ol.addWidget(self.overlay, 1)
        er_card, el = theme.card(ERRORS_TITLE, spacing=6)
        self.errors_title = er_card.findChild(QLabel, "cardTitle")
        el.addWidget(self.canvas, 1)
        charts = QSplitter(Qt.Horizontal)
        charts.setChildrenCollapsible(False)
        charts.addWidget(ov_card)
        charts.addWidget(er_card)
        charts.setSizes([500, 500])
        ll.addWidget(charts, 1)
        ll.addWidget(self.strength)

        review = QWidget()
        rvl = QHBoxLayout(review)
        rvl.setContentsMargins(0, 12, 0, 0)
        rvl.setSpacing(12)
        rvl.addWidget(left, 1)
        rvl.addWidget(right)
        self.verify = VerifyResultPanel(app)
        self.mode_tabs = ModeTabs(review, self.verify)
        lay = theme.page_layout(self)
        lay.setContentsMargins(16, 8, 16, 16)
        lay.addWidget(self.mode_tabs)

        self.run_combo.activated.connect(self._combo_changed)
        self.open_btn.clicked.connect(self.open_report)
        self.load_btn.clicked.connect(self.save_loads)
        self.approve_btn.clicked.connect(lambda: self.decide("approved"))
        self.hold_btn.clicked.connect(lambda: self.decide("held"))
        self.reject_btn.clicked.connect(lambda: self.decide("rejected"))
        self.publish_btn.clicked.connect(self.publish)
        self.register_btn.clicked.connect(self.register_cards)
        self.stage_combo.activated.connect(lambda _i: self._show_stage())
        self.overlay.case_combo.activated.connect(lambda _i: (self._draw_overlay(), self._show_cards()))
        self.refresh_runs()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        """탭을 열면 자동 갱신(실행 목록·상태·그래프)."""
        super().showEvent(event)
        self.refresh_runs()

    # ---- 실행 선택
    def refresh_runs(self) -> None:
        try:
            runs = list(self._app.run_service.list_runs())
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        root = self._app.project_root
        runs = [s for s in runs if rd.run_brief(root, s.run_id).mode != "verify"]   # 가상검증 실행은 [가상검증] 탭
        self.run_combo.blockSignals(True)
        self.run_combo.clear()
        for s in runs:
            self.run_combo.addItem(f"{s.run_id} ({status_label(str(s.status))})", s.run_id)
        idx = self.run_combo.findData(self.run_id) if self.run_id else 0
        self.run_combo.setCurrentIndex(max(idx, 0) if runs else -1)
        self.run_combo.blockSignals(False)
        if self.run_id is None and runs:
            self.set_run(self.run_combo.currentData())
        else:
            self.refresh()

    def _combo_changed(self, _idx: int) -> None:
        self.set_run(self.run_combo.currentData())

    def set_run(self, run_id: str | None) -> None:
        self.run_id = run_id
        if run_id is not None and self.run_combo.findData(run_id) < 0:
            self.run_combo.addItem(run_id, run_id)
        if run_id is not None:
            self.run_combo.setCurrentIndex(self.run_combo.findData(run_id))
        self.refresh()

    def refresh(self) -> None:
        """선택 실행의 상태·리포트 경로·승인 가능 여부·그래프를 갱신한다."""
        rid = self.run_id
        self.figure.clear()
        self.canvas.draw_idle()
        if rid is None:
            self.status_label.setText("-")
            self.path_label.setText("-")
            self._show_plausibility(None)
            self._set_buttons(None, None)
            self._rows, self._validation = [], None
            self._plot([])
            self._draw_overlay()
            self.strength.show_run(None)
            return
        try:
            s = self._app.run_service.status(rid)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            self.strength.show_run(None)
            return
        paths = _files.report_paths(self._app.project_root, rid)
        self.status_label.setText(f"{status_label(str(s.status))} · {label(APPROVAL_KO, s.approval_state)}")
        self.path_label.setText(str(paths.html) if paths.html else "리포트가 아직 없습니다(실행 종료 후 자동 생성)")
        self.path_label.setToolTip(self.path_label.text())
        self._show_plausibility(rid)
        self._set_buttons(str(s.status), s.approval_state, paths.html is not None, paths.material_card is not None)
        self.gate_label.setText(
            "" if (s.approval_state == "approved" and paths.material_card is not None) else
            "승인 전에는 물성 카드(material.k)를 내보내지 않습니다. 검토용 리포트만 만들어집니다.")
        theme.set_badge(self.status_label, theme.status_kind(s.approval_state if s.approval_state != "none"
                                                             else str(s.status)))
        self.gate_label.setVisible(bool(self.gate_label.text()))
        # 발행: 승인 후 물성 카드가 나왔거나, 보류·반려 결정 뒤 발행 매니페스트가 남은 경우
        published = paths.material_card is not None or (
            s.approval_state in ("held", "rejected")
            and (_files.run_path(self._app.project_root, rid) / "publish" / "manifest.json").is_file())
        self.stepper.set_states(_stepper_states(str(s.status), s.approval_state, published))
        try:
            self._plan = rd.load_plan(self._app.project_root, rid)
            self.demo_banner.setVisible(rd.is_demo(self._app.project_root, rid))
        except Exception:  # noqa: BLE001
            self._plan = None
        csv_text = _files.read_text(paths.metrics_csv) if paths.metrics_csv is not None else ""
        rows = parse_csv(csv_text) if csv_text else []
        best = rd.best_ids(self._app.project_root, rid, self._plan)
        self._rows = rd.mark_reference(rd.result_rows(rows, self._plan, best), self._plan)
        self._validation = self._read_validation(rid)
        self.tape_warning.setText(rd.tape_warnings(self._app.project_root, rid, self._plan, (), best))
        self.tape_warning.setVisible(bool(self.tape_warning.text()))
        self.speed_note.setText(speed_scope(self._plan or {}))
        self.speed_note.setVisible(bool(self.speed_note.text()))
        cur = self.stage_combo.currentText()
        self.stage_combo.clear()
        for st in (self._plan or {}).get("stages", []):
            if st.get("kind") == "fit":
                self.stage_combo.addItem(str(st.get("stage_id")), str(st.get("stage_id")))
        if self._validation is not None:
            self.stage_combo.addItem(VALIDATION_ITEM, self._validation.stage_id)
        if cur:
            self.stage_combo.setCurrentText(cur)
        self._show_stage()
        self._show_ranks()
        self.strength.show_run(rid if rd.has_strength(self._plan) else None)

    def _read_validation(self, rid: str) -> rd.ValidationView | None:
        """검증 케이스의 곡선·지표. 읽을 수 없는 실행(계획이 없는 실패 등)은 없는 것으로 본다."""
        read = getattr(self._app.publish_service, "validation_cases", None)
        if read is None or not any(st.get("kind") == "validate" for st in (self._plan or {}).get("stages", [])):
            return None
        try:
            return rd.validation_view(self._plan, read(rid))
        except (MatfitError, KeyError, OSError, ValueError):
            return None

    def _show_stage(self) -> None:
        """고른 단계(또는 '검증')의 겹친 곡선·지표 카드·지표 오차."""
        self._draw_overlay()
        self._show_cards()
        v = self._picked_validation()
        self.errors_title.setText("지표 오차 · 검증 케이스" if v is not None else ERRORS_TITLE)
        self._plot(v.rows if v is not None else self._rows)

    def _picked_validation(self) -> rd.ValidationView | None:
        v = self._validation
        return v if v is not None and self.stage_combo.currentText() == VALIDATION_ITEM else None

    def _show_cards(self) -> None:
        """지표 카드: 고른 단계의 시험이 재는 지표(시험 설명서, `rd.card_metrics`) — 굽힘은 5대 지표, 테이프 정적·준정적 압축은 강성·
        최대 하중·흡수 에너지, 하중–시간 시험(CHIT·테이프 고속·고속 전단·충격 압축)은 최대 충격력·충격량·접촉 시간. 값은 그 단계의
        최적 후보 것이다(단계마다 따로: 노멀과 전단은 하중의 크기와 재는 방법이 달라 섞지 않는다). '검증'이면 고른 케이스와 같은
        시험의 검증 케이스만으로, 그 시험이 재는 지표를 보인다."""
        v = self._picked_validation()
        if v is not None:
            test = v.tests.get(self.overlay.case(), "")
            rows = [r for r in v.rows if v.tests[r["case_id"]] == test]
            on = rd.card_metrics(test)
            values = rd.kpis(rows) if on == rd.FIVE_METRICS else rd.tape_kpis(rows, on)
        else:
            sid = str(self.stage_combo.currentData() or "")
            on, values = rd.stage_kpis(self._rows, sid, rd.stage_tests(self._plan).get(sid, ""))
        ks = {k.metric: k for k in values}
        shown = self._cards_for(on)
        for cards in self._card_sets.values():
            for card in cards:
                card.setVisible(cards is shown)
                card.set_kpi(ks.get(card.metric_key) if cards is shown else None)

    def _cards_for(self, metrics: tuple[str, ...]) -> list[KpiCard]:
        """이 지표 묶음의 카드(없으면 만들어 카드 줄 끝에 넣는다)."""
        cards = self._card_sets.get(metrics)
        if cards is None:
            cards = self._card_sets[metrics] = [KpiCard(m) for m in metrics]
            for k in cards:
                self._kpi_row.addWidget(k, 1)
        return cards

    def _show_plausibility(self, rid: str | None) -> None:
        """승인 칸 위 요약 한 줄 + 사유 필수 표시(주의 이상)."""
        v = None
        fn = getattr(self._app.approval_service, "plausibility", None)
        if rid is not None and fn is not None:
            try:
                v = fn(rid)
            except Exception as e:  # noqa: BLE001 - 표시 보조(승인 때 서비스가 다시 판정): 못 낸 이유를 보인다
                self._plaus = None
                self.plaus_label.setText(f"물리 타당성: 판정하지 못했습니다 — {describe_error(e)} (승인할 때 다시 판정합니다)")
                self.plaus_label.setToolTip("")
                theme.set_tone(self.plaus_label, "danger")
                self.plaus_label.setVisible(True)
                self.reason_edit.setPlaceholderText("판단 근거(합격 판정·검증 결과 등)")
                return
        self._plaus = v
        if v is None:
            self.plaus_label.setText("")
            self.plaus_label.setVisible(False)
            self.reason_edit.setPlaceholderText("판단 근거(합격 판정·검증 결과 등)")
            return
        text = f"물리 타당성: {GRADE_KO[v.worst]} · {summary_text(v)}"
        if v.worst == Grade.UNPHYSICAL:
            text += " — 물리적으로 불가능한 값은 승인할 수 없습니다(보류·반려는 됨)"
        elif v.worst in GUARD_GRADES:
            text += " — 승인하려면 사유를 적어 주세요(필수)"
        self.plaus_label.setText(text)
        self.plaus_label.setToolTip("\n".join(verdict_lines(v)) + "\n참고값표의 값은 상온 기준입니다.")
        theme.set_tone(self.plaus_label, "danger" if v.worst == Grade.UNPHYSICAL else
                       "warning" if v.worst in GUARD_GRADES else "")
        self.plaus_label.setVisible(True)
        self.reason_edit.setPlaceholderText("판단 근거(필수: 물리 타당성 주의)" if v.worst in GUARD_GRADES
                                            else "판단 근거(합격 판정·검증 결과 등)")

    def _set_buttons(self, status: str | None, approval: str | None, has_report: bool = False,
                     has_card: bool = False) -> None:
        can = status in _APPROVABLE
        for b in (self.approve_btn, self.hold_btn, self.reject_btn):
            b.setEnabled(can)
        blocked = self._plaus is not None and self._plaus.worst == Grade.UNPHYSICAL
        if blocked:
            self.approve_btn.setEnabled(False)
        self.approve_btn.setToolTip("물리 타당성: 물리적으로 불가능한 값은 승인할 수 없습니다(보류·반려는 됨)." if blocked else "")
        # 승인 대기(pending) 중에는 발행하지 않는다: 승인·보류·반려 결정 뒤, 또는 승인 대상이 아닌 종료 실행만.
        self.publish_btn.setEnabled(status is not None and status not in _NOT_PUBLISHABLE and approval != "pending")
        self.open_btn.setEnabled(has_report)
        self._load_ready = has_report and status not in _NOT_PUBLISHABLE
        self.load_btn.setEnabled(self._load_ready and self._load_task is None)
        # [재료카드 라이브러리에 등록]: 승인 + 발행 카드 + 라이브러리 + 비물리 아님(서비스가 다시 확인한다)
        if getattr(self._app, "material_cards", None) is None:
            why = REGISTER_NO_LIBRARY
        elif approval != "approved" or not has_card:
            why = REGISTER_NO_CARD
        elif blocked:
            why = REGISTER_UNPHYSICAL
        else:
            why = ""
        self._register_why = why
        self._update_register_btn()

    def _update_register_btn(self) -> None:
        """등록 중에는 끈다(배경 작업). 툴팁은 꺼진 이유 또는 설명."""
        self.register_btn.setEnabled(not self._register_why and self._register_task is None)
        self.register_btn.setToolTip(self._register_why or REGISTER_TIP)

    def _plot(self, rows: list[dict[str, str]]) -> None:
        """단계별 최적 후보(또는 검증 케이스)의 지표 오차: 가로 막대(라벨 겹침 없음), 5%·10% 기준선. 점수에 안 들어간 지표는 회색 "참고",
        파손 전까지만 견준 단계가 견주지 않은 지표는 그리지 않는다. 축 글은 `케이스 · 지표 이름`(한국어 지표 이름, `rd.METRIC_KO`)."""
        self.figure.clear()
        rows = [r for r in rows if not r.get("uncompared")]
        data = best_candidate_errors(rows)
        ax = self.figure.add_subplot(111)
        if not data:
            empty_axes(ax, "표시할 오차 데이터 없음")
            self.canvas.draw_idle()
            return
        theme.style_axes(ax, grid_axis="x")
        stages = sorted({st for st, _, _ in data})
        names = rd.METRIC_KO
        ref = {(r.get("stage_id"), f"{r.get('case_id')}:{r.get('metric')}") for r in rows if r.get("reference")}
        # 눈금은 짧은 이름, 거른 값이라는 말은 축 아래에. 거르지 않은 케이스가 함께 있으면 눈금에서 거른 것을 가리킨다
        long = {(r.get("stage_id"), f"{r.get('case_id')}:{r.get('metric')}"): r["label"] for r in rows if r.get("label")}
        mixed = bool(long) and any(lab.endswith(":peak_force") and (st, lab) not in long for st, lab, _ in data)
        filtered = sorted({f"* {name}" if mixed else name for name in long.values()})
        labels = [f"{lab.partition(':')[0]} · {names.get(lab.partition(':')[2], lab.partition(':')[2])}"
                  + ("*" if mixed and (st, lab) in long else "") + ("(참고)" if (st, lab) in ref else "") for st, lab, _ in data]
        colors = [REFERENCE_COLOR if (st, lab) in ref else theme.CHART_COLORS[stages.index(st) % len(theme.CHART_COLORS)]
                  for st, lab, _ in data]
        errs = [abs(e) for _, _, e in data]
        ys = list(range(len(data)))[::-1]
        ax.barh(ys, errs, color=colors, height=0.62)
        ax.set_yticks(ys)
        ax.set_yticklabels(labels, fontsize=7)
        top = max(errs + [1.0])
        for y, e in zip(ys, errs):
            ax.text(e + top * 0.015, y, f"{e:.2f}", va="center", fontsize=6.5, color="#4B5563")
        for lim, col in ((5.0, "#D97706"), (10.0, theme.DANGER)):
            if lim <= top * 1.6:
                ax.axvline(lim, color=col, linewidth=1, linestyle=(0, (3, 3)))
        ax.set_xlim(0, top * 1.45)
        ax.set_xlabel("\n".join(["상대 오차 |%|  (점선: 5%·10% 기준)", *filtered]))
        from matplotlib.patches import Patch

        shown = {self._validation.stage_id: VALIDATION_ITEM} if self._validation is not None else {}
        ax.legend(handles=[Patch(color=theme.CHART_COLORS[i % len(theme.CHART_COLORS)], label=shown.get(st, st))
                           for i, st in enumerate(stages)]
                  + ([Patch(color=REFERENCE_COLOR, label="참고(점수에 안 들어감)")] if ref else []), loc="lower right")
        self.canvas.draw_idle()

    def _draw_overlay(self) -> None:
        stage = rd.plan_stage(self._plan, str(self.stage_combo.currentData())) if self.run_id else None
        if stage is None or self.run_id is None:
            self.overlay.set_cases([])
            self.overlay.draw(None, {}, None, None, "실행을 선택하면 최적 후보 곡선이 표시됩니다.")
            return
        root = self._app.project_root
        try:
            v = self._picked_validation()
            curves = v.curves if v is not None else rd.best_curves(root, self.run_id, stage)
            obs = rd.stage_observations(root, stage)
            best = rd.best_ids(root, self.run_id, self._plan).get(str(stage.get("stage_id")))
            cand = next((c for c in rd.stage_candidates(root, self.run_id, stage) if c.candidate_id == best), None)
        except Exception:  # noqa: BLE001
            curves, obs, cand = {}, {}, None
        self.overlay.set_cases(sorted(set(curves) | set(obs)))
        case = self.overlay.case()
        sim = curves.get(case, {}).get("simulated")
        drawn = {"후보": sim} if sim is not None else {}
        self.overlay.draw(obs.get(case), drawn, "후보", None, "단계 결과가 아직 없습니다.", scored=stage.get("kind") != "validate",
                          until=rd.compare_until(cand, case),
                          filtered=rd.filtered_for_display(rd.judging_stage(self._plan, stage, case), obs.get(case), drawn))

    def _show_ranks(self) -> None:
        ranks = rd.rank_summary(self._app.project_root, self.run_id) if self.run_id else []
        if not ranks:
            self.rank_label.setText("검증 케이스 순위 비교 결과가 아직 없습니다.")
            self.rank_badge.setText("-")
            theme.set_badge(self.rank_badge, "neutral")
            return
        lines, bad, pairs = [], 0, 0
        for r in ranks:
            inv = int(r.get("inversions", 0))
            bad += inv
            pairs += int(r.get("comparable_pairs", 0))
            lines.append(f"{r.get('set_id')}: 비교한 쌍 {r.get('comparable_pairs', 0)} · 순서 뒤바뀜 {inv} · "
                         f"같음 {r.get('ties', 0)} · 판정 못 함 {r.get('undetermined', 0)}")
        self.rank_label.setText("\n".join(lines))
        self.rank_badge.setText("비교 못 함" if pairs == 0 else "순위 일치" if bad == 0 else f"순서 뒤바뀜 {bad}")
        theme.set_badge(self.rank_badge, "neutral" if pairs == 0 else "success" if bad == 0 else "danger")

    # ---- 동작
    def open_report(self) -> None:
        if self.run_id is None:
            return
        p = _files.report_paths(self._app.project_root, self.run_id).html
        if p is None:
            self.message.setText("리포트 파일이 아직 없습니다.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def save_loads(self) -> bool:
        """[소재 하중 저장(CSV)]: 저장할 곳을 고르면 배경 작업이 해석 결과에서 읽어 쓴다. 시작했으면 True."""
        rid, svc = self.run_id, self._app.publish_service
        if rid is None or self._load_task is not None:
            return False
        path = self.pick_save(str(_files.run_path(self._app.project_root, rid).parents[1] / f"{rid}_specimen_load.csv"))
        if not path:
            return False
        if not path.lower().endswith(".csv"):
            path += ".csv"
        self._load_goal = (rid, path)
        self.load_btn.setEnabled(False)
        theme.set_tone(self.message, "")
        self.message.setText(LOAD_BUSY)
        self._load_task = start_task(lambda: svc.save_specimen_loads(rid, path), self, self._loads_saved, self._loads_failed)
        return True

    def _loads_saved(self, n: object) -> None:
        rid, path = self._load_goal
        self._loads_end(LOAD_SAVED.format(run_id=rid, n=n, path=path), "success")

    def _loads_failed(self, exc: object) -> None:
        self._loads_end(describe_error(exc), "danger")  # type: ignore[arg-type]

    def _loads_end(self, text: str, tone: str) -> None:
        self._load_task = None
        self.load_btn.setEnabled(self._load_ready)
        self.message.setText(text)
        theme.set_tone(self.message, tone)

    def decide(self, verdict: str) -> None:
        if self.run_id is None:
            return
        theme.set_tone(self.message, "")
        reviewer = self.reviewer_edit.text().strip()
        if not reviewer:
            self.message.setText("검토자 이름을 입력하세요.")
            return
        reason = self.reason_edit.toPlainText().strip()
        if verdict == "approved" and self._plaus is not None and self._plaus.worst in GUARD_GRADES and not reason:
            self.message.setText("물리 타당성 주의: 승인 이유를 적어 주세요")
            return
        try:
            svc = self._app.approval_service
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            h = svc.frozen_result_hash(self.run_id)
            did = make_decision_id(now, {"run_id": self.run_id, "verdict": verdict, "reviewer": reviewer,
                                         "reason": reason})
            dec = svc.record(self.run_id, ApprovalDecision(did, self.run_id, "manual", verdict,  # type: ignore[arg-type]
                                                           reviewer, now, reason, h))
            self.message.setText(f"결정 기록: {dec.decision_id} ({label(APPROVAL_KO, dec.verdict)}). [물성 카드 내보내기]하면 리포트에 반영됩니다.")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.refresh()

    def publish(self) -> None:
        if self.run_id is None:
            return
        theme.set_tone(self.message, "")
        try:
            m = self._app.publish_service.publish(self.run_id, archive=self.archive_check.isChecked())
            self.message.setText(f"물성 카드 내보내기 완료({label(REPORT_STATUS_KO, m.status_label)}): 파일 {len(m.files)}개")
            self.published.emit(self.run_id)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.refresh()

    def register_cards(self) -> bool:
        """[재료카드 라이브러리에 등록](19b §8.1): 승인·발행된 material.k를 재료마다 전역 라이브러리에 등록한다(같은 내용은
        한 항목). 배경 작업(`BackgroundTask`)에서 `approved_card`(K1 포함)와 라이브러리 쓰기를 하고, 그동안 버튼을 끄고
        아래 줄에 "등록하는 중…"을 보인다. 끝나면 결과 한 줄: 성공이면 이름, 거부(승인·발행 전, 결정 뒤 결과 변경,
        비물리, 라이브러리 충돌 — 아무것도 쓰지 않음)는 사유. 도중 쓰기 실패로 일부만 등록됐으면 그 사실을 쓰고 목록은
        다시 읽게 한다(`cards_registered`). 결과의 "(이미 있음)"은 시작한 실행 기준이고, 끝났을 때 다른 실행을 보고
        있으면 결과 글 앞에 그 실행을 밝힌다(`REGISTER_OTHER_RUN`). 시작했으면 True(결과는 `registered`, 기다리기는
        `wait_register`)."""
        lib = getattr(self._app, "material_cards", None)
        if self.run_id is None or lib is None or self._register_task is not None:
            return False
        rid, svc = self.run_id, self._app.approval_service

        def work() -> list[Any]:
            card = svc.approved_card(rid)
            # 승인 물성(정적·동적 E 따로)도 넘겨 카드와 함께 보관한다(단계 27 결정 1: 다음 최적화 초기값)
            return list(lib.register_approved(card.data, rid, dict(getattr(card, "fit_values", ()) or ()),
                                              dict(getattr(card, "notes", ()) or ()),
                                              example=bool(getattr(card, "example", False))))

        task = BackgroundTask(work, self)
        task.succeeded.connect(self._register_ok)
        task.failed.connect(self._register_failed)
        task.finished.connect(self._register_done)
        self._register_task, self._register_rid = task, rid
        self.registered = []
        self._update_register_btn()
        theme.set_tone(self.message, "")
        self.message.setText(REGISTER_BUSY)
        task.start()
        return True

    def _register_ok(self, entries: object) -> None:
        self.registered = list(entries)  # type: ignore[call-overload]
        source = f"최적화 승인 {self._register_rid}"      # 시작한 실행(그동안 다른 실행을 골랐어도)

        def tag(e: Any) -> str:
            return ((" (원본 카드)" if e.kind == "raw" else "")
                    + (REGISTER_EXISTING if getattr(e, "source_file", source) != source else ""))
        names = ", ".join(e.name + tag(e) for e in self.registered)
        self.message.setText(self._register_text(REGISTER_DONE.format(names=names)))
        theme.set_tone(self.message, "success")
        self.cards_registered.emit()

    def _register_failed(self, exc: object) -> None:
        written = list(getattr(exc, "written", ()) or ())     # PartialCommitError: 도중 실패 전에 등록한 항목
        self.registered = written
        self.message.setText(self._register_text(describe_error(exc)))  # type: ignore[arg-type]
        theme.set_tone(self.message, "warning" if written else "danger")
        if written:
            self.cards_registered.emit()

    def _register_text(self, text: str) -> str:
        """등록 결과 글: 지금 보는 실행이 등록을 시작한 실행과 다르면 어느 실행의 결과인지 앞에 붙인다."""
        rid = self._register_rid
        return text if rid == self.run_id else REGISTER_OTHER_RUN.format(run_id=rid) + text

    def _register_done(self) -> None:
        task, self._register_task = self._register_task, None
        if task is not None:
            task.deleteLater()
        self._update_register_btn()

    def wait_register(self, timeout_ms: int = 15000) -> bool:
        """등록 작업이 끝날 때까지 이벤트를 돌린다(시험·캡처용). 끝났으면 True."""
        end = time.monotonic() + timeout_ms / 1000.0
        while time.monotonic() < end:
            QApplication.processEvents()
            if self._register_task is None:
                return True
            time.sleep(0.005)
        return self._register_task is None
