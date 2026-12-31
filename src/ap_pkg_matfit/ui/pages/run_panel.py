"""실행 진행 표시와 취소·이어서 실행(재개) 제어(모델·피팅·자동 페이지 공용). 실행 제어는 RunService로만 한다.

monitor=True이면 파이프라인 플로차트, 시험 vs 해석 오버레이, 수렴 이력, 현재 최적 파라미터 카드를 함께 보여준다.
그래프는 실행 폴더 산출물을 표시용으로 읽어 그리며, 이벤트 수신 시 스로틀(400 ms)로 갱신한다.
`advisor`(단계 22 K3 §7.7, `FitAdvisor.monitor_advice`)가 있으면 고른 Stage의 DOE 표본이 다 찼을 때 변수 판별 한 줄
(추정)을 보인다. 버튼 없음 — 바꾸려면 4번 탭에서.
`goal_advice`(단계 38 §5, `GoalAdvisor.after`)가 있으면 끝난 실행의 굽힘 단계에 '맞출 목표' 제안이 있을 때만 메시지 줄 아래에 한 줄과
[기울기로 다시 고르기]를 보인다. 결과 파일을 모두 읽는 계산이라 배경 작업에서 하고, 그 사이 실행을 바꾸면 늦게 온 결과를 버린다.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy,
                               QSplitter, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.events import RunEvent
from ap_pkg_matfit.application.goal_advisor import REPICK, RunAdvice
from ap_pkg_matfit.application.plan_builder import goals_of
from ap_pkg_matfit.application.ports import RunSummary
from ap_pkg_matfit.application.run_service import RunService
from ap_pkg_matfit.domain.knowledge.identify import min_samples
from ap_pkg_matfit.domain.knowledge.plausibility import GUARD_GRADES, key_message
from ap_pkg_matfit.ui import run_data as rd
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._tasks import start_task
from ap_pkg_matfit.ui.view_models import (common_job_failure, describe_error, format_event, format_summary, is_terminal,
                                          run_time_text)
from ap_pkg_matfit.ui.widgets import (Collapsible, ConvergenceChart, ElideBadge, FlowChart, OverlayChart, ParamCard,
                                      demo_banner)

# 잡이 끝날 때마다 다시 읽는다: 파이프라인이 후보의 케이스가 다 끝나면 live/<stage>.json에 평가를 바로 남기므로
# 수렴 이력·곡선·파라미터가 라운드 끝(tell)을 기다리지 않고 후보마다 갱신된다.
_JOB_CODES = ("JOB_FINISHED", "JOB_REUSED", "JOB_FAILED")
_CAUSE_STATUSES = ("gate_blocked", "failed")     # 공통 실패 원인을 보일 끝 상태
_REFRESH_CODES = ("JOB_FINISHED", "JOB_FAILED", "JOB_REUSED", "CHECKPOINT_COMMITTED", "BATCH_PROPOSED",
                  "STAGE_STARTED", "STAGE_FINISHED", "GATE_DECIDED", "RUN_FINISHED", "VALIDATION_FINISHED",
                  "LSDYNA_CHECK_FINISHED")


# [추가 탐색…]을 켤 끝난 실행 상태(stage17 B)
_CONTINUABLE = ("succeeded", "completed_with_warnings", "gate_blocked")
# 다시 고르기·새 실행 말고 남는 방법(제안 글 끝에 붙인다)
OTHER_WAY = ("파손까지 맞추려면 재료 표의 인장 파단변형률(취성 모델은 인장 파단응력)을 해석이 시험의 파손 변위에서 깨지게 고친 뒤 새로 "
             "실행하세요")
IDENT_TAIL = "바꾸려면 4. 해석 계획 › 최적화"


def _fallback_reason(adv: Any, n_keys: int) -> str:
    """DOE 근거로 판정하지 못한 실제 이유: 표본이 모자라면 "표본 부족(필요 N)", 아니면 추천 서비스가 남긴 DOE 이유
    (`FitAdvisor._doe`의 "DOE …" note — 예: 지표 값이 유한하지 않아 DOE 특징 없음)."""
    need = min_samples(n_keys)
    if adv.n_samples < need:
        return f"DOE 점 부족(필요 {need})"
    return next((str(n) for n in adv.notes if str(n).startswith("DOE ")), "첫 DOE 결과 없음")


IDENT_PRIOR = "참고값표·적층 계산 기준"         # basis prior: 고정·묶음·방향은 PKG 굽힘 강성 몫에서(추정)
IDENT_RULE = "참고값표 규칙만(데이터로 정할 수 있는 변수는 판정 안 함)"   # basis rule: 수치 근거 없음


def ident_text(adv: Any) -> str:
    """모니터 변수 판별 한 줄(단계 22 K3 §7.7). 모두 추정. 근거(basis)마다 문구: doe = 정해지는 방향 / 변수,
    prior = DOE를 못 쓴 이유 → 카탈로그·적층 기준 정해지는 방향 / 변수, rule = 이유 → 카탈로그 규칙만."""
    n_keys = len(adv.keys)
    fixed = adv.keys_with("fix")
    head = f"변수 판별(추정, DOE n={adv.n_samples}): "
    if adv.basis == "doe":
        body = f"데이터로 정할 수 있는 변수 {adv.r_eff}개 / 전체 {n_keys}개"
    elif adv.basis == "prior":
        body = f"{_fallback_reason(adv, n_keys)} → {IDENT_PRIOR} 데이터로 정할 수 있는 변수 {adv.r_eff}개 / 전체 {n_keys}개"
    else:
        body = f"{_fallback_reason(adv, n_keys)} → {IDENT_RULE}"
    parts = [body, "고정 추천 " + (", ".join(fixed) if fixed else "없음")]
    if adv.groups:
        parts.append("효과가 겹침 " + ", ".join("~".join(g.keys) for g in adv.groups))
    return head + " · ".join(parts) + f" — {IDENT_TAIL}"


class RunPanel(QWidget):
    finished = Signal(str, str)        # run_id, status
    continued = Signal(str)            # [추가 탐색…]·[기울기로 다시 고르기]로 새 실행을 냈다(새 run_id)

    def __init__(self, run_service: RunService, parent: QWidget | None = None, *, root: Path | None = None,
                 monitor: bool = False, advisor: Callable[[str, str], Any] | None = None,
                 goal_advice: Callable[[str, str], RunAdvice | None] | None = None) -> None:
        """advisor = (실행, Stage) → FitAdvice | None(DOE 표본이 다 찼을 때만, `FitAdvisor.monitor_advice`).
        goal_advice = (실행, Stage) → RunAdvice | None(끝난 실행만, `GoalAdvisor.after`, 배경 작업에서 부른다)."""
        super().__init__(parent)
        self._svc = run_service
        self._advisor = advisor
        self._ident_sig: tuple | None = None
        self._goal_advice = goal_advice
        self._goal_asked: str | None = None               # 제안을 물은 실행(실행마다 한 번)
        self._goals: dict[str, RunAdvice] = {}            # 보고 있는 실행의 단계 → 제안
        self._root = Path(root) if root is not None else None
        self.run_id: str | None = None
        self._finished_sent = False
        self._job_events: list[RunEvent] = []      # 해석 끝·재사용·실패: 멈춘 실행의 공통 실패 원인(`common_job_failure`)
        self._ended = ""                           # 끝난 실행의 상태(끝나기 전 "")
        self.run_label = QLabel("실행 없음")
        self.run_label.setObjectName("cardTitle")
        self.run_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.run_label.setMinimumWidth(120)
        self.status_label = ElideBadge("-")      # 긴 글은 '…'로 줄인다(전체는 툴팁)
        theme.set_badge(self.status_label, "neutral")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.demo_banner = demo_banner()
        self.demo_banner.setWordWrap(True)
        self.cancel_btn = QPushButton("취소")
        self.resume_btn = QPushButton("이어서 실행")
        self.resume_btn.setToolTip("중간에 멈추거나 실패한 실행을 마지막 중간 저장 지점부터 이어서 실행합니다.")
        self.more_btn = QPushButton("추가 탐색…")
        self.more_btn.setToolTip("정한 시도 횟수를 다 써도 수렴하지 못했을 때: 이 실행의 현재 최적값을 중심으로 탐색 범위를 다시 잡아 "
                                 "새 실행으로 이어서 탐색합니다(앞 단계 결과·확정값은 가져오고, 절대 한계는 넘지 않음).")
        self.more_btn.setVisible(monitor)
        self.more_btn.setEnabled(False)
        theme.set_role("danger", self.cancel_btn)
        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        theme.muted(self.message_label)
        # '맞출 목표' 제안(단계 38): 제안이 있는 끝난 실행에서만 보인다
        self.repick_label = QLabel("")
        self.repick_label.setWordWrap(True)
        theme.set_tone(self.repick_label, "warning")
        self.repick_btn = QPushButton("기울기로 다시 고르기")
        self.repick_btn.setToolTip("이미 푼 후보에서 기울기가 시험과 가장 잘 맞는 것을 다시 고릅니다. 이 단계의 해석은 다시 하지 않습니다. 누르면 "
                                   "지금 값과 새 값을 먼저 보여 줍니다.")
        self.repick_row = QWidget()
        advice_row = QHBoxLayout(self.repick_row)
        advice_row.setContentsMargins(0, 0, 0, 0)
        advice_row.setSpacing(10)
        advice_row.addWidget(self.repick_label, 1)
        advice_row.addWidget(self.repick_btn)
        self.repick_row.setVisible(False)
        # 탐색 범위 이동 기록(adaptive_lhs@3, stage15): 단계별 최근 3개를 한 줄로. 전체는 이벤트 로그.
        self.search_label = QLabel("")
        self.search_label.setWordWrap(True)
        self.search_label.setVisible(False)
        self.search_label.setToolTip("첫 해석으로 탐색 범위를 옮기거나 유지·멈춘 기록(단계별 최근 3개). "
                                     "전체 기록은 진행 기록에 있습니다.")
        self._search_notes: dict[str, list[str]] = {}
        # 변수 판별 한 줄(단계 22 K3): DOE 표본이 다 차면 — 정해지는 방향·고정 추천·함께 움직이는 키(추정)
        self.ident_label = QLabel("")
        self.ident_label.setWordWrap(True)
        self.ident_label.setVisible(False)
        self.ident_label.setToolTip("첫 DOE 결과로 본 변수 판별(선형 근사 추정): 데이터로 정할 수 있는 변수 수, 영향이 작아 고정해도 되는 변수, "
                                    "다른 변수와 효과가 겹쳐 따로 정할 수 없는 변수. 이 실행은 그대로 진행되고, 다음 계획의 피팅 변수는 "
                                    "4. 해석 계획 › 최적화의 [변수 추천]으로 고릅니다.")
        theme.muted(self.ident_label)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self._hl = theme.style_log(self.log, "실행을 요청하면 진행 기록이 여기에 표시됩니다.")
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.run_label, 1)
        top.addWidget(self.status_label)
        top.addWidget(self.cancel_btn)
        top.addWidget(self.resume_btn)
        top.addWidget(self.more_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(top)
        lay.addWidget(self.progress)
        lay.addWidget(self.demo_banner)          # 예제일 때만 한 줄. 머리 줄에 두면 1280 폭에서 화면이 옆으로 넘친다
        lay.addWidget(self.message_label)
        lay.addWidget(self.repick_row)
        lay.addWidget(self.search_label)
        lay.addWidget(self.ident_label)

        # ---- 그래픽 모니터
        self.monitor = monitor
        self._plan: dict | None = None
        self.tracker = rd.PipelineTracker(None)
        self.selected: str | None = None
        self._follow = True
        self._curve_cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._obs_cache: dict[str, dict[str, rd.Observation]] = {}
        self._cands: list[rd.Candidate] = []
        self._live = rd.StageLive()
        self._grade_sig: tuple | None = None          # 물리 타당성 등급 판정 캐시(같은 값이면 다시 읽지 않음)
        self._grade_verdict = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(400)
        self._refresh_timer.timeout.connect(self.refresh_graphics)
        # 그래픽 위젯은 이 패널을 부모로 만든다: 모니터가 아닌 패널(숨김)에서도 부모 없는 최상위 창으로 남지 않고 패널과
        # 함께 지워진다(부모가 없으면 창을 닫은 뒤에도 남아 대기 중이던 그래프 그리기를 다음 화면에서 처리했다).
        self.flow = FlowChart(self)
        self.stage_combo = QComboBox(self)
        self.overlay = OverlayChart(parent=self)
        self.convergence = ConvergenceChart(self)
        self.params = ParamCard(self)
        self.log_section = Collapsible("진행 기록", self.log, expanded=not monitor)
        if monitor:
            self.flow.set_nodes(self.tracker.nodes)
            lay.addWidget(self.flow)
            left, ll = theme.card(spacing=6)
            ll.addWidget(self.overlay, 1)
            right, rl = theme.card(spacing=8)
            st_row = QHBoxLayout()
            lab = QLabel("단계")
            theme.picker(lab, self.stage_combo)          # 케이스 고르기와 같은 모양(큰 굵은 글자·강조색)
            st_row.addWidget(lab)
            st_row.addWidget(self.stage_combo, 1)
            rl.addLayout(st_row)
            rl.addWidget(self.convergence, 1)
            rl.addWidget(self.params)
            split = QSplitter(Qt.Horizontal)
            split.setChildrenCollapsible(False)
            split.addWidget(left)
            split.addWidget(right)
            split.setStretchFactor(0, 3)
            split.setStretchFactor(1, 2)
            lay.addWidget(split, 1)
            lay.addWidget(self.log_section)
            self.log.setMinimumHeight(150)
            self.overlay.case_combo.activated.connect(lambda _i: self.refresh_graphics())   # 바꾼 케이스의 새 곡선도 바로 읽는다
            self.stage_combo.activated.connect(self._stage_chosen)
            self.convergence.candidate_picked.connect(self.select_candidate)
        else:
            for w in (self.flow, self.stage_combo, self.overlay, self.convergence, self.params):
                w.setVisible(False)
            lay.addWidget(self.log_section, 1)
        self.cancel_btn.clicked.connect(self.cancel)
        self.resume_btn.clicked.connect(self.resume)
        self.more_btn.clicked.connect(self.continue_search)
        self.repick_btn.clicked.connect(self.repick)
        self._sync_buttons(None)

    # ---- 상태
    def set_run(self, run_id: str | None) -> None:
        self.run_id = run_id
        self._finished_sent = False
        self._job_events = []
        self._ended = ""
        self._goal_asked = None
        self._goals = {}
        self._show_goal()
        self.log.clear()
        self.message_label.setText("")
        theme.set_tone(self.message_label, "")
        self._search_notes.clear()
        self.search_label.setText("")
        self.search_label.setVisible(False)
        self._ident_sig = None
        self.ident_label.setText("")
        self.ident_label.setVisible(False)
        # 실행 ID 속 숫자는 UTC(`Z`)라 시작 시각(서울)을 앞에 따로 보인다
        when = run_time_text("", run_id) if run_id else ""
        self.run_label.setText(("실행 " + (f"{when} · " if when != run_id else "") + run_id) if run_id else "실행 없음")
        self.run_label.setToolTip(run_id or "")
        self.status_label.setText("실행 요청됨" if run_id else "-")
        self.status_label.setToolTip("")
        theme.set_badge(self.status_label, "info" if run_id else "neutral")
        self.progress.setRange(0, 0 if run_id else 1)
        self._sync_buttons(None)
        self._plan = None
        demo = False
        if run_id and self._root is not None:
            try:
                self._plan = rd.load_plan(self._root, run_id)
                demo = rd.is_demo(self._root, run_id)
            except Exception:  # noqa: BLE001 - 표시 보조 정보
                self._plan = None
        self.demo_banner.setVisible(demo)
        self.tracker = rd.PipelineTracker(self._plan)
        self.selected = None
        self._follow = True
        self._curve_cache.clear()
        self._obs_cache.clear()
        self._cands = []
        self._live = rd.StageLive()
        if self.monitor:
            self.flow.set_nodes(self.tracker.nodes)
            self.stage_combo.clear()
            for st in (self._plan or {}).get("stages", []):
                self.stage_combo.addItem(str(st.get("stage_id")))
            self.refresh_graphics()

    def set_advisor(self, advisor: Callable[[str, str], Any] | None) -> None:
        """변수 판별 함수를 바꾼다(없으면 한 줄을 숨김)."""
        self._advisor = advisor
        self._ident_sig = None
        self._update_ident(self._stage() if self.monitor else None)

    def _update_ident(self, stage: dict | None) -> None:
        """고른 피팅 Stage의 변수 판별 한 줄. 평가가 늘 때만 다시 묻는다(추천 쪽이 (실행, Stage, 표본 수)로 캐시)."""
        if self._advisor is None or self.run_id is None or stage is None or stage.get("kind", "fit") != "fit":
            self.ident_label.setVisible(False)
            return
        sid = str(stage.get("stage_id"))
        sig = (self.run_id, sid, len(self._live.cands), len(self._live.pending), self._live.used)
        if sig == self._ident_sig:
            return
        self._ident_sig = sig
        try:
            adv = self._advisor(self.run_id, sid)
        except Exception:  # noqa: BLE001 - 보조 표시
            adv = None
        text = ident_text(adv) if adv is not None else ""
        self.ident_label.setText(text)
        self.ident_label.setVisible(bool(text))
        theme.set_tone(self.ident_label, "warning" if adv is not None and (adv.groups or adv.keys_with("fix")) else "")

    def _sync_buttons(self, status: str | None) -> None:
        active = self.run_id is not None and (status is None or not is_terminal(status))
        self.cancel_btn.setEnabled(active)
        self.resume_btn.setEnabled(status in ("interrupted", "failed"))
        self.more_btn.setEnabled(self.run_id is not None and status in _CONTINUABLE)

    def on_event(self, ev: RunEvent) -> None:
        if ev.run_id != self.run_id:
            return
        self.log.appendPlainText(format_event(ev))
        if str(ev.message_code) in _JOB_CODES:
            self._job_events.append(ev)
            if self._ended:
                self._show_cause()
        if str(ev.message_code) == "SEARCH_SHIFTED":
            self._search_notes.setdefault(ev.stage_id or "", []).append(ev.detail)
            cont = (self._plan or {}).get("continuation") or {}
            picked = cont.get("stage_id") if cont.get("repick") else None       # 다시 고른 단계는 탐색하지 않는다: 글이 '다시 고르기'로 시작한다
            self.search_label.setText("\n".join(
                ("" if sid == picked else "탐색 범위 · ") + f"{sid or '-'}: " + " → ".join(ns[-3:])
                for sid, ns in self._search_notes.items()))
            self.search_label.setVisible(True)
        if not self.monitor:
            return
        self.tracker.feed(ev)
        self.flow.update()
        code = str(ev.message_code)
        st = rd.plan_stage(self._plan, ev.stage_id or "")
        if code == "STAGE_STARTED" and self._follow and st is not None and st.get("kind") == "fit":
            i = self.stage_combo.findText(ev.stage_id)
            if i >= 0 and i != self.stage_combo.currentIndex():
                self.stage_combo.setCurrentIndex(i)
                self.selected = None
        if code in _REFRESH_CODES and not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def on_summary(self, s: RunSummary) -> None:
        if s.run_id != self.run_id:
            return
        st = str(s.status)
        self.status_label.setText(format_summary(s))
        self.status_label.setToolTip(self.status_label.text())
        theme.set_badge(self.status_label, theme.status_kind(st))
        if s.planned_count:
            self.progress.setRange(0, s.planned_count)
            self.progress.setValue(min(s.done_count, s.planned_count))
        else:
            self.progress.setRange(0, 0 if not is_terminal(st) else 1)
        self._sync_buttons(st)
        if is_terminal(st):
            self._ended = st
            self._show_cause()
            self._ask_goal()
            if s.planned_count is None:
                self.progress.setRange(0, 1)
                self.progress.setValue(1)
            if not self._finished_sent:
                self._finished_sent = True
                self.finished.emit(s.run_id, st)

    def _show_cause(self) -> None:
        """합격 기준 미달·실패로 끝났는데 모든 후보 해석이 같은 오류로 실패했으면 그 오류를 그대로 보인다(진짜 원인)."""
        if self._ended not in _CAUSE_STATUSES:
            return
        text = common_job_failure(self._job_events)
        if text:
            self.message_label.setText(f"⚠ {text} — 실행이 멈춘 실제 원인입니다.")
            theme.set_tone(self.message_label, "danger")

    # ---- '맞출 목표' 제안(끝난 실행, 계약 stage38-bend-goals §5·§8)
    def _ask_goal(self) -> None:
        """끝난 실행의 굽힘 단계마다 제안을 배경 작업으로 묻는다(실행마다 한 번)."""
        run, ask = self.run_id, self._goal_advice
        if ask is None or run is None or run == self._goal_asked or self._ended not in _CONTINUABLE:
            return
        self._goal_asked = run
        stages = [str(s.get("stage_id")) for s in (self._plan or {}).get("stages", [])
                  if s.get("kind") == "fit" and goals_of(str(s.get("test_id")))]
        if stages:
            start_task(lambda: (run, {sid: a for sid in stages if (a := ask(run, sid)) is not None}), self, self._goal_loaded,
                       self._goal_failed)

    def _goal_loaded(self, result: object) -> None:
        run, goals = result  # type: ignore[misc]
        if run != self.run_id:           # 계산하는 동안 다른 실행을 골랐다
            return
        self._goals = goals
        self._show_goal()

    def _goal_failed(self, _exc: object) -> None:
        """보조 표시: 결과 파일을 읽지 못하면 제안 없이 둔다."""

    def _goal_now(self) -> RunAdvice | None:
        """보일 제안: 고른 단계의 것, 없으면 앞 단계부터 첫 제안."""
        return self._goals.get(self.stage_combo.currentText()) or next(iter(self._goals.values()), None)

    def _show_goal(self) -> None:
        a = self._goal_now() if self._goals else None
        self.repick_row.setVisible(a is not None)
        if a is None:
            return
        fits = [s for s in (self._plan or {}).get("stages", []) if s.get("kind") == "fit"]
        self.repick_label.setText((f"{a.stage_id}: " if len(fits) > 1 else "") + f"{a.message}. {OTHER_WAY}")
        self.repick_btn.setVisible(a.code == REPICK)

    # ---- 그래픽
    def _stage_chosen(self, _idx: int) -> None:
        self._follow = False
        self.selected = None
        self.refresh_graphics()

    def select_candidate(self, cid: str) -> None:
        """수렴 그래프 점·후보 선택 → 오버레이에서 그 후보 곡선을 강조."""
        self.selected = None if cid == self.selected else cid
        self._redraw()

    def _stage(self) -> dict | None:
        return rd.plan_stage(self._plan, self.stage_combo.currentText())

    def refresh_graphics(self) -> None:
        if not self.monitor:
            return
        stage = self._stage()
        if self.run_id is None or self._root is None or stage is None:
            self._cands = []
            self._live = rd.StageLive()
            self.overlay.set_cases([])
            self._redraw()
            return
        try:
            self._live = rd.stage_live(self._root, self.run_id, stage)
            self._cands = self._live.cands
            sid = str(stage.get("stage_id"))
            if sid not in self._obs_cache:
                self._obs_cache[sid] = rd.stage_observations(self._root, stage)
            cases = sorted(self._obs_cache[sid]) or [str(c.get("case_id")) for c in stage.get("cases", [])]
            self.overlay.set_cases(cases)
            # 모든 케이스의 곡선을 읽어 둔다(잡마다 한 번): 고른 케이스만 읽으면 다른 케이스로 바꿨을 때 다음 잡이 끝날 때까지
            # 예전 곡선만 보였다(원격 HPC는 잡 하나가 수 분 이상 — 이슈 148). 해석 중 후보도 끝난 케이스 곡선은 바로 읽는다.
            for c in (*self._cands, *self._live.pending):
                for jid in c.job_ids:
                    if jid not in self._curve_cache:
                        ob = self._obs_cache[sid].get(rd.case_of_job(jid))
                        cur = rd.job_curve(self._root, self.run_id, jid, ob.x_kind if ob is not None else "")
                        if cur is not None:
                            self._curve_cache[jid] = cur
        except Exception as e:  # noqa: BLE001 - 그래프는 보조 표시
            self.message_label.setText(describe_error(e))
        self._update_ident(stage)
        self._redraw()

    def _redraw(self) -> None:
        if not self.monitor:
            return
        self._show_goal()
        stage = self._stage()
        sid = str((stage or {}).get("stage_id", ""))
        case = self.overlay.case()
        best = rd.best_of(self._cands)
        shown = next((c for c in self._cands if c.candidate_id == self.selected), best)
        live = self._live
        obs = self._obs_cache.get(sid, {}).get(case)
        curves, aligned, solved = {}, {}, {}
        for c in (*self._cands, *live.pending):
            jid = next((j for j in c.job_ids if rd.case_of_job(j) == case), None)
            if jid and jid in self._curve_cache:
                solved[c.candidate_id] = self._curve_cache[jid]
                a = rd.align_for_display(stage, obs, self._curve_cache[jid])    # F–t 시작점 정렬(이슈 88)
                aligned[c.candidate_id] = a
                curves[c.candidate_id] = a.xy
        running = [c.candidate_id for c in live.pending]
        bid = best.candidate_id if best else None
        focus = self.selected if self.selected in aligned else bid
        self.overlay.draw(obs, curves, bid, self.selected, running=running, scored=(stage or {}).get("kind") != "validate",
                          note=rd.alignment_note(focus, aligned.get(focus) if focus else None),
                          until=rd.compare_until(shown, case),
                          filtered=rd.filtered_for_display(rd.judging_stage(self._plan, stage, case), obs, solved))
        self.convergence.draw(self._cands if (stage or {}).get("kind") != "validate" else [], bid, self.selected)
        rows = self._graded(sid, rd.param_rows(stage, shown, self._cands, box=live.box, pending=live.pending))
        self.params.set_rows(rows, shown.candidate_id if shown else (running[0] if running else None))
        self.params.set_progress(live.used, live.budget if (stage or {}).get("kind") == "fit" else 0, running,
                                 len(live.queued))
        self.params.title.setText("선택 후보 파라미터" if shown is not None and shown is not best
                                  else "현재 최적 파라미터" if shown is not None
                                  else "해석 중 파라미터" if running else "현재 최적 파라미터")

    def _graded(self, stage_id: str, rows: list) -> list:
        """물리 타당성 등급(단계 22 K1): 계획 근거로 지금 값의 주의 이상 키에 `grade`·`grade_tip`을 붙인다.
        판정이 없거나(종류 미지정 실행) 읽지 못하면 그대로."""
        fn = getattr(self._svc, "value_verdict", None)
        values = {r.key: float(r.value) for r in rows if not r.evaluating}
        if fn is None or self.run_id is None or not values:
            return rows
        sig = (self.run_id, stage_id, tuple(sorted(values.items())))
        if self._grade_sig != sig:
            try:
                self._grade_verdict = fn(self.run_id, stage_id, values)
            except Exception:  # noqa: BLE001 - 보조 표시
                self._grade_verdict = None
            self._grade_sig = sig
        v = self._grade_verdict
        if v is None:
            return rows
        kg = v.key_grades()
        return [replace(r, grade=str(kg[r.key]), grade_tip=key_message(v, r.key))
                if not r.evaluating and kg.get(r.key) in GUARD_GRADES else r for r in rows]

    # ---- 제어 (RunService로만)
    def cancel(self) -> None:
        if self.run_id is None:
            return
        try:
            self._svc.cancel(self.run_id)  # type: ignore[arg-type]
            self.message_label.setText("취소를 요청했습니다.")
        except Exception as e:  # noqa: BLE001
            self.message_label.setText(describe_error(e))

    def continue_search(self) -> str | None:
        """[추가 탐색…]: 대화상자에서 단계·예산을 고르고 새 실행을 낸다(새 run_id, 취소면 None)."""
        if self.run_id is None:
            return None
        from ap_pkg_matfit.ui.pages.continue_dialog import ContinueDialog

        return self._open_new_run(ContinueDialog(self._svc, self.run_id, self))

    def repick(self) -> str | None:
        """[기울기로 다시 고르기]: 확인 창에서 지금 값과 새 값을 보고 [실행]하면 새 실행을 낸다(새 run_id, 취소면 None)."""
        a = self._goal_now()
        if self.run_id is None or a is None or a.code != REPICK:
            return None
        from ap_pkg_matfit.ui.pages.repick_dialog import RepickDialog

        search = (rd.plan_stage(self._plan, a.stage_id) or {}).get("search") or {}
        units = dict(zip(search.get("keys") or (), search.get("units") or ()))
        return self._open_new_run(RepickDialog(self._svc, self.run_id, a.stage_id, a.goal, units, self))

    def _open_new_run(self, dlg: Any) -> str | None:
        """대화상자를 열고, 낸 실행(`dlg.run_id`)이 있으면 실행기를 켜고 그 실행을 보여 주게 알린다."""
        ok, run_id = dlg.exec(), dlg.run_id
        dlg.deleteLater()
        if not ok or run_id is None:
            return None
        try:
            self._svc.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self.message_label.setText(describe_error(e))
        self.continued.emit(run_id)
        return run_id

    def resume(self) -> None:
        if self.run_id is None:
            return
        try:
            self._svc.resume(self.run_id)  # type: ignore[arg-type]
            self._svc.ensure_worker()
            self._finished_sent = False
            self.message_label.setText("이어서 실행을 요청했습니다.")
        except Exception as e:  # noqa: BLE001
            self.message_label.setText(describe_error(e))
