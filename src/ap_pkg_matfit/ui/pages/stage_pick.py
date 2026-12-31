"""4. 해석 계획 › 최적화 > Stage 한 행의 케이스·피팅 키 체크 창.

- 케이스: 그 시험의 프로젝트 케이스(3단계)마다 PKG·역할·데이터·시험 레시피 상태(2단계 조합, `case_status`)를 보여 주고
  체크로 고른다. 위 [PKG ▾](기본 = 계획 PKG, "모든 PKG")로 그 PKG 케이스만 보인다. 골라 둔 케이스는 늘 보이고,
  거른 PKG와 다르면 "⚠ 다른 PKG"(한 계획은 PKG 하나만 쓴다 — 계획 PKG는 고른 케이스의 조합 PKG로 맞춰진다).
- 피팅 키: PKG 재료 × 재료 모델 파라미터 중 Stage role(static/dynamic/joint)에 맞는 것(`ProjectService.fit_key_options`).
  재료 모델을 바꿔 늘어난 변수가 바로 나온다. 계획에 있는데 후보에 없는 키는 'PKG에 없음'으로 맨 아래에 보인다.
- [변수 추천](단계 22 K3 §7.7, 예전 [시험 맞춤 제안] 자리): 시험 기본 키(`recommended_keys`)에서 출발해 `advise`
  (`stage_page`가 넘기는 `FitAdvisor.advise_plan`)로 정해지는 키(fit)만 체크한다. 고정 추천 키는 회색, 행 툴팁에
  이유·고정값, 위 한 줄에 변수 수·정해지는 방향·예산 기준·함께 움직이는 묶음·근거. 추천 함수가 없으면 시험 기본 키만 체크.
- 테이프 시험(단계 27c, 계약 §6.2): 체크한 케이스의 시편 종류로 기본 체크를 정하고, 창을 연 뒤 배경에서 케이스마다 곡선을 계산해
  (`tape_fit.TapeFit.judge`) 정하기 어려운 변수에 이유를 붙이고 체크를 푼다. 계획에 저장된 변수가 있거나 사람이 손댄 칸은 그대로
  둔다. 케이스를 바꾸면 다시 맞춘다. 한 계획이 여러 시편을 함께 쓰므로 거름의 처음 값은 "모든 시편"이다.
- 테이프 고속(단계 28, 계약 §8.5): 판정이 "주의"인 변수는 체크를 두고 이유만 붙인다. 고속 값을 찾는 단계는 검증 역할 케이스까지 함께
  계산해 테이프 속도가 한 수준뿐이면 알린다(`speed_note`).
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListView, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.recipe_links import link_for
from ap_pkg_matfit.application.scatter_service import representative_tag
from ap_pkg_matfit.application.tape_fit import KIND_TEXT, LABELS, CaseSenses, KeyNote, combine_senses, missing_coupon
from ap_pkg_matfit.domain.digest import sig4
from ap_pkg_matfit.domain.knowledge.identify import ACTION_KO, FIXED_SOURCE_KO, FLAG_KO, REASON_KO, budget_cap
from ap_pkg_matfit.domain.scatter import tag_label
from ap_pkg_matfit.domain.search_bounds import SOURCE_KO
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._tasks import start_task
from ap_pkg_matfit.ui.fit_keys import identifiability_note, identifiability_warning, recommended_keys, warnings_for
from ap_pkg_matfit.ui.pages.recipe_steps import recipe_status, status_display

ALL_PKGS = "모든 PKG"
OTHER_PKG = "⚠ 다른 PKG"
START_VALUE_HINT = "시작값은 시편 설계 탭의 [초기값 추정]으로 맞추면 강도를 더 잘 찾습니다."
JUDGING = "이 데이터로 정할 수 있는 변수인지 계산하고 있습니다…"
ADVICE_TEXT = "변수 추천"
BASIS_KO = {"doe": "최근 실행의 첫 DOE 결과", "prior": "참고값표·적층 계산", "rule": "참고값표 규칙"}
# 단계 역할의 화면 말(`speed_plan.stage_role`): joint = 충격 압축 함께 맞춤(확정값 없이 정적 값과 속도 항을 함께 찾음)
ROLE_TEXTS = {"static": "정적(1단계)", "dynamic": "정적 결과 확정 뒤 동적 단계", "joint": "속도가 다른 곡선을 함께 맞추는 단계"}
FIX_FG = QColor(theme.TEXT_FAINT)          # 고정 추천 키(회색 — 체크는 직접 다시 켤 수 있다)


def key_name(key: str) -> str:
    """변수 창에 보일 이름. 테이프 변수에는 초기값 추정 창·재료 표와 같은 우리말 이름을 붙인다(`tape.coh_t0 · 수직 강도`)."""
    ko = LABELS.get(key.rpartition(".")[2])
    return f"{key} · {ko}" if ko else key


def _reason_short(code: str) -> str:
    return REASON_KO.get(code, code).split(" — ")[0]


def advice_summary(adv: Any) -> str:
    """[변수 추천] 위 한 줄: 변수 수·정해지는 방향·예산 기준·고정 수·함께 움직임 + 근거(모두 추정). 예산 기준은
    예산이 허락하는 변수 수 ⌊budget/10⌋(`budget_cap`) — cap = min(정해지는 방향, 예산 기준)이라 cap을 r_eff가 정했을
    때 그 값을 "예산 기준"으로 붙이지 않는다."""
    fit, fix = adv.keys_with("fit"), adv.keys_with("fix")
    by_budget = budget_cap(adv.budget)
    tape = "TAPE_CURVES" in adv.flags and adv.basis == "rule"
    if tape:
        why = "시편의 하중 곡선을 계산한 기준"
    elif adv.basis == "rule":
        why = "수치 근거 없음" + (f", 시도 횟수 기준 {by_budget}" if by_budget is not None else "")
    else:
        why = f"데이터로 정할 수 있는 변수 {adv.r_eff}개, " + (f"시도 횟수 기준 {by_budget}" if by_budget is not None else "시도 횟수 자동")
    parts = [f"추천: 변수 {len(fit)}개({why})", f"고정 {len(fix)}개"]
    if tape and (hard := [a for a in adv.keys if any(r.startswith("TAPE_") for r in a.reasons)]):
        parts.append(f"정하기 어려움 {len(hard)}개")
    if adv.groups:
        parts.append("효과가 겹침 " + ", ".join("~".join(g.keys) for g in adv.groups))
    basis = "시편 곡선 계산" if tape else BASIS_KO.get(adv.basis, adv.basis) + (f" n={adv.n_samples}" if adv.basis == "doe" else "")
    flags = " · ".join(FLAG_KO.get(f, f) for f in adv.flags if not (tape and f == "TAPE_CURVES"))
    return " · ".join(parts) + f"\n근거: {basis}, 추정" + (f" · {flags}" if flags else "")


def advice_tip(ka: Any) -> str:
    """변수 행 툴팁의 추천 부분: 판정·이유·δ·불확도·기여도·고정값."""
    lines = [f"추천: {ACTION_KO.get(ka.action, ka.action)} — " + " / ".join(REASON_KO.get(r, r) for r in ka.reasons)]
    nums = []
    if ka.delta is not None:
        nums.append(f"민감도 δ {sig4(ka.delta):g}" + (f" (부트스트랩 10~90% {sig4(ka.delta_ci[0]):g}~"
                                                    f"{sig4(ka.delta_ci[1]):g})" if ka.delta_ci else ""))
    if ka.cr is not None:
        nums.append(f"추정 불확도 {sig4(ka.cr):g}(탐색 범위 절반 대비, Cramér–Rao)")
    if ka.share is not None:
        nums.append(f"굽힘 강성 기여도 {sig4(ka.share):g}")
    if nums:
        lines.append(" · ".join(nums) + " — 추정")
    if ka.fixed_value is not None:
        lines.append(f"고정값 {sig4(ka.fixed_value):g} ({FIXED_SOURCE_KO.get(ka.fixed_source, ka.fixed_source)})")
    return "\n".join(lines)


def _check_list(rows: Iterable[tuple]) -> QListWidget:
    """(키, 보이는 글, 체크, 툴팁[, 사용 가능]) → 체크 목록. 키는 UserRole. 사용 불가 행은 회색·체크 못 함.
    긴 글은 목록 폭에서 줄을 바꾼다(가로 스크롤 없음)."""
    w = QListWidget()
    w.setWordWrap(True)
    w.setResizeMode(QListView.Adjust)
    w.setStyleSheet("QListWidget::item { padding: 3px 0px; }")   # 줄바꿈 폭 = 목록 폭(테마 좌우 여백이 더해져 넘치지 않게)
    for row in rows:
        key, text, on, tip = row[:4]
        usable = row[4] if len(row) > 4 else True
        it = QListWidgetItem(text)
        it.setData(Qt.UserRole, key)
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
        if not usable and not on:
            it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
        it.setCheckState(Qt.Checked if on else Qt.Unchecked)
        it.setToolTip(tip)
        w.addItem(it)
    return w


def _checked(w: QListWidget) -> tuple[str, ...]:
    return tuple(str(w.item(i).data(Qt.UserRole)) for i in range(w.count())
                 if w.item(i).checkState() == Qt.Checked)


class StagePickDialog(QDialog):
    def __init__(self, stage_id: str, test: str, cases: Sequence[Any], stale: set[str], options: Sequence[Any],
                 picked_cases: Sequence[str], picked_keys: Sequence[str], role: str,
                 parent: QWidget | None = None, source_of: Any = None, *,
                 statuses: Mapping[str, str] | None = None, case_packages: Mapping[str, str] | None = None,
                 packages: Sequence[str] = (), plan_package: str | None = None,
                 advise: Callable[[tuple[str, ...], tuple[str, ...]], Any] | None = None,
                 coupons: Mapping[str, str] | None = None,
                 judge: Callable[[tuple[str, ...]], Sequence[CaseSenses]] | None = None,
                 speed_note: Callable[[Sequence[CaseSenses]], str] | None = None,
                 steady: Collection[str] = ()) -> None:
        """statuses = 케이스 → 시험 레시피 상태 글(`case_status`, 없으면 `recipe_status`), case_packages = 케이스 →
        시편 PKG, packages = 프로젝트 PKG(거름 콤보), plan_package = 계획 PKG(거름 기본값),
        advise = (고른 케이스, 후보 키) → `FitAdvice`([변수 추천], 없으면 시험 기본 키만 체크),
        coupons = 테이프 케이스 → 시편 종류("dcb"|"enf"|"frame"), judge = 케이스 → 곡선으로 정할 수 있는 변수(배경 스레드에서
        부른다), speed_note = 고른 케이스와 검증 역할 케이스의 판정 → 속도 수준이 하나뿐이면 경고,
        steady = 탄성계수가 속도에 따라 변하지 않는 재료(충격 시험의 기본 변수에서 뺀다, `recommended_keys`)."""
        super().__init__(parent)
        self._test = test
        self._advise = advise
        self.advice: Any = None
        self._options = tuple(options)
        self._steady = frozenset(steady)
        link = link_for(test)
        self._noun = noun = link.noun if link is not None else "PKG"
        self._tape = noun != "PKG"
        kind = TEST_KINDS.match(test)
        self._estimate = kind is not None and kind.start_estimate     # 시편 설계 탭에 [초기값 추정]이 있는 시험
        self._coupons = dict(coupons or {})
        self._judge, self._speed_note = judge, speed_note
        self._checks = tuple(c.case_id for c in cases if c.role != "fit") if speed_note is not None else ()     # 속도를 함께 셀 케이스
        self._judged: dict[str, CaseSenses] = {}
        self._notes: dict[str, KeyNote] = {}
        self._judging: tuple[str, ...] = ()     # 지금 배경에서 계산하는 케이스
        self._follow = self._tape and not picked_keys       # 기본 체크가 케이스와 계산 결과를 따라간다
        self._touched: set[str] = set()         # 사람이 켜거나 끈 변수(기본 체크를 다시 맞춰도 그대로)
        self._case_pkg = dict(case_packages or {})
        self._texts: dict[str, str] = {}
        self._heads: dict[str, str] = {}        # "케이스  ·  PKG" (다른 PKG 표시는 PKG 바로 뒤)
        self.setWindowTitle(f"{stage_id} · 케이스·피팅 변수")
        self.suggested = recommended_keys(test, options, self._coupon_kinds(picked_cases), self._steady)
        if not picked_keys:                  # 처음 고를 때는 시험에 맞춘 제안을 기본 체크로
            picked_keys = self.suggested
        self.resize(980, 560)                # 1280×720 창 안에 들어가는 크기
        known = {c.case_id for c in cases}
        rows = []
        for c in cases:
            data = "데이터 ✓" if c.dataset_id else "데이터 없음"
            rec = status_display(statuses.get(c.case_id, "-") if statuses is not None else recipe_status(c, stale))
            role_ko = "피팅" if c.role == "fit" else "검증"
            tag = representative_tag(c.case_id, known, source_of)
            rep = f"  ·  대표({tag_label(tag)})" if tag else ""
            pkg = self._case_pkg.get(c.case_id) or f"{noun} ?"
            if c.case_id in self._coupons:
                pkg += f" ({KIND_TEXT[self._coupons[c.case_id]]})"
            tip = f"시험 {c.test_id} · {noun} {pkg}" + (" · 산포 분석 대표 케이스(원본과 함께 넣으면 같은 시험을 겹쳐 맞춥니다)"
                                                    if tag else "") + (" · 검증 역할: 피팅 단계에 넣으면 경고가 납니다"
                                                                       if c.role != "fit" else "")
            self._heads[c.case_id] = f"{c.case_id}  ·  {pkg}"
            self._texts[c.case_id] = f"{self._heads[c.case_id]}  ·  {role_ko}{rep}  ·  {data}\n시험 레시피 {rec}"   # 두 줄
            rows.append((c.case_id, self._texts[c.case_id], c.case_id in picked_cases, tip))
        rows += [(cid, f"{cid}  ·  ⚠ 이 시험의 케이스가 아님(3. 시험 케이스·데이터 탭에서 삭제·변경됨)", True, "")
                 for cid in picked_cases if cid not in known]
        self.case_list = _check_list(rows)
        # 거름: [PKG ▾](프로젝트 PKG + "모든 PKG", 기본 = 계획 PKG, 테이프 시편은 여럿을 함께 써서 "모든 시편")
        self.pkg_filter = QComboBox()
        self.pkg_filter.setToolTip("이 시편의 케이스만 보입니다(골라 둔 케이스는 늘 보임). 재료 이름이 같은 시편은 한 계획에 함께 씁니다."
                                   if self._tape else
                                   "이 PKG의 케이스만 보입니다(골라 둔 케이스는 늘 보임). 한 계획은 PKG 하나만 씁니다.")
        for pid in dict.fromkeys([*packages, *(p for p in self._case_pkg.values() if p)]):
            self.pkg_filter.addItem(pid, pid)
        self.pkg_filter.addItem(f"모든 {noun}", None)
        i = self.pkg_filter.findData(plan_package) if plan_package and not self._tape else -1
        self.pkg_filter.setCurrentIndex(i if i >= 0 else self.pkg_filter.count() - 1)
        self.filter_note = QLabel("")
        theme.muted(self.filter_note)
        opt_keys = {o.key for o in options}
        ok = [o for o in options if o.enabled]          # 재료 → 재료 모델 파라미터 순서 그대로
        off = [o for o in options if not o.enabled]
        name_of = key_name if self._tape else str               # PKG 변수의 글은 그대로 둔다

        def label(o: Any) -> str:
            w = identifiability_warning(test, o.key)
            return (f"{'⚠ ' if w else ''}{name_of(o.key)}  [{o.unit}]  {o.lower:g} ~ {o.upper:g}"
                    + f" ({SOURCE_KO.get(getattr(o, 'bounds_source', ''), '범위')})"
                    + ("" if o.has_baseline else "  · 기준값 없음"))

        def tip(o: Any) -> str:
            w, note = identifiability_warning(test, o.key), identifiability_note(test, o.key)
            return " / ".join(x for x in (o.description, f"정하기 어려움 주의: {w}" if w else "", f"주의: {note}" if note else "",
                                         "" if o.has_baseline else f"{noun} 재료 물성 표에 기준값 없음") if x)
        self._labels = {o.key: label(o) for o in ok}
        self._tips = {o.key: tip(o) for o in ok}
        krows = [(o.key, label(o), o.key in picked_keys, tip(o), True) for o in ok]
        krows += [(o.key, f"{name_of(o.key)}  —  {o.reason}" + ("  ⚠ 계획에 있음: 체크를 푸세요" if o.key in picked_keys else ""),
                   o.key in picked_keys, o.description or "", False) for o in off]   # 회색(탐색 불가) 맨 아래
        krows += [(k, f"{k}  —  ⚠ {noun}에 없음(재료 이름·재료 모델이 바뀜)", True, "체크를 풀면 계획에서 뺍니다.")
                  for k in picked_keys if k not in opt_keys]
        self.key_list = _check_list(krows)
        name = kind.label if kind is not None else f"시험 {test}"          # 시험 번호 대신 표시 이름(모든 시험)
        self.case_hint = QLabel(f"{name}의 케이스(3. 시험 케이스·데이터 탭). 시험 레시피는 2. 모델 탭에서 확정하면 자동으로 반영됩니다.")
        self.key_hint = QLabel("탐색할 수 없는 변수는 회색으로 이유와 함께 보입니다."
                               + (f" {START_VALUE_HINT}" if self._estimate else "") if self._tape else
                               "PKG 재료 × 재료 모델의 모든 파라미터(시험과 무관, PKG를 바꾸면 갱신). 이 단계"
                               f"({ROLE_TEXTS.get(role, ROLE_TEXTS['dynamic'])})에서 탐색할 수 없는 "
                               "변수는 회색으로 이유와 함께 보입니다.")
        for lab in (self.case_hint, self.key_hint):
            lab.setWordWrap(True)
            theme.muted(lab)
        self.warn = QLabel("")
        self.warn.setWordWrap(True)
        theme.set_tone(self.warn, "warning")
        self.advice_line = QLabel("")
        self.advice_line.setWordWrap(True)
        self.advice_line.setVisible(False)
        self.suggest_btn = QPushButton(ADVICE_TEXT)
        self.suggest_btn.setToolTip("시험별 기본 피팅 변수(" + (", ".join(self.suggested) or "없음") + ")에서 출발해 데이터로 정해지는 "
                                    "변수만 체크합니다(최근 실행의 첫 DOE 결과 또는 참고값표·적층 계산 기준, 추정). 고정 추천 변수는 회색, "
                                    "이유·고정값은 행 툴팁에 있습니다.")
        self.suggest_btn.clicked.connect(self.apply_suggestion)
        self.key_list.itemChanged.connect(self._key_changed)
        self.judge_line = QLabel("")            # 테이프: 계산 중·체크를 푼 변수 수·판정하지 못한 케이스
        self.judge_line.setWordWrap(True)
        self.judge_line.setVisible(False)
        self.all_cases_btn = QPushButton("케이스 모두")
        self.all_cases_btn.setToolTip("보이는 케이스(거른 PKG)를 모두 체크합니다.")
        self.all_cases_btn.clicked.connect(lambda: self._set_all(self.case_list, True, visible_only=True))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("확인")        # 이 앱의 다른 창과 같은 말
        buttons.button(QDialogButtonBox.Cancel).setText("취소")
        theme.set_role("primary", buttons.button(QDialogButtonBox.Ok))
        self.buttons = buttons
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        frow = QHBoxLayout()
        frow.addWidget(QLabel(noun))
        frow.addWidget(self.pkg_filter)
        frow.addWidget(self.filter_note, 1)
        lay.addLayout(frow)
        cols = QHBoxLayout()
        left = QVBoxLayout()
        t1 = QLabel("케이스")
        t1.setObjectName("cardTitle")
        left.addWidget(t1)
        left.addWidget(self.case_hint)
        left.addWidget(self.case_list, 1)
        left.addWidget(self.all_cases_btn)
        right = QVBoxLayout()
        t2 = QLabel("피팅 변수")
        t2.setObjectName("cardTitle")
        right.addWidget(t2)
        right.addWidget(self.key_hint)
        right.addWidget(self.advice_line)
        right.addWidget(self.key_list, 1)
        right.addWidget(self.judge_line)
        right.addWidget(self.warn)
        right.addWidget(self.suggest_btn)
        cols.addLayout(left, 1)
        cols.addLayout(right, 1)
        lay.addLayout(cols, 1)
        lay.addWidget(buttons)
        self.pkg_filter.currentIndexChanged.connect(lambda _i: self.apply_filter())
        self.case_list.itemChanged.connect(lambda _it: self._cases_changed())
        self._update_warn()
        self.apply_filter()
        if self._tape:
            self._cases_changed()

    # ---- 테이프: 시편 종류와 곡선 계산으로 변수 고르기
    def _coupon_kinds(self, cases: Iterable[str]) -> set[str] | None:
        """이 케이스들의 시편 종류. 테이프 시험이 아니거나 고른 케이스가 없으면 None(거르지 않음)."""
        return {self._coupons[c] for c in cases if c in self._coupons} or None

    def _cases_changed(self) -> None:
        self.apply_filter(hide=False)
        if self._tape:
            self.suggested = recommended_keys(self._test, self._options, self._coupon_kinds(self.checked_cases()), self._steady)
            self._start_judge()
            self._show_notes()

    def _key_changed(self, it: QListWidgetItem) -> None:
        self._touched.add(str(it.data(Qt.UserRole)))
        self._update_warn()

    def _start_judge(self) -> None:
        """아직 계산하지 않은 케이스를 배경에서 계산한다. 한 번에 하나만 돌리고 끝나면 남은 케이스를 이어서 한다."""
        todo = tuple(c for c in dict.fromkeys((*self.checked_cases(), *self._checks))
                     if c in self._coupons and c not in self._judged)
        if self._judge is None or self._judging or not todo:
            return
        self._judging, judge = todo, self._judge
        start_task(lambda: judge(todo), self.parent() or self, self._judge_done, self._judge_failed)

    def _judge_done(self, found: Sequence[CaseSenses]) -> None:
        self._judged.update({c.case_id: c for c in found})
        self._judge_ended()

    def _judge_failed(self, exc: object) -> None:
        why = str(getattr(exc, "message", exc))
        self._judged.update({c: CaseSenses(c, error=why) for c in self._judging})
        self._judge_ended()

    def _judge_ended(self) -> None:
        for c in self._judging:                 # 그사이 없어진 케이스: 다시 묻지 않는다
            self._judged.setdefault(c, CaseSenses(c, error="케이스를 읽을 수 없습니다"))
        self._judging = ()
        self._start_judge()
        self._show_notes()

    def _key_reason(self, key: str) -> str:
        """정하기 어려운 이유(정할 수 있거나 아직 모르면 "")."""
        kinds = self._coupon_kinds(self.checked_cases())
        note = self._notes.get(key)
        return (missing_coupon(key, kinds) if kinds else "") or (note.reason if note is not None else "")

    def _key_note(self, key: str) -> str:
        """변수 줄에 붙일 글: 정하기 어려운 이유나, 정할 수 있어도 조심할 이유."""
        note = self._notes.get(key)
        return self._key_reason(key) or (f"주의: {note.caution}" if note is not None and note.caution else "")

    def _show_notes(self) -> None:
        """변수마다 이유를 붙이고, 사람이 손대지 않은 기본 체크를 케이스와 판정에 맞춘다."""
        checked = self.checked_cases()
        picked = [self._judged[c] for c in checked if c in self._judged]
        self._notes = combine_senses(picked)
        freed = []
        self.key_list.blockSignals(True)
        try:
            for i in range(self.key_list.count()):
                it = self.key_list.item(i)
                key = str(it.data(Qt.UserRole))
                if key not in self._labels:
                    continue
                if self._follow and key not in self._touched:
                    hard = key in self.suggested and bool(self._key_reason(key))
                    it.setCheckState(Qt.Checked if key in self.suggested and not hard else Qt.Unchecked)
                    freed += [key] if hard else []
                if self.advice is None:
                    it.setText(self._key_text(key))
                    it.setToolTip(self._key_tip(key))
        finally:
            self.key_list.blockSignals(False)
        lines = [JUDGING] if self._judging else []
        if freed:
            lines.append(f"정하기 어려운 변수 {len(freed)}개의 체크를 풀었습니다. 필요하면 다시 켜세요.")
        lines += [f"{c.case_id}: 정할 수 있는 변수를 계산하지 못했습니다 — {c.error}" for c in picked if c.error]
        told = list(dict.fromkeys(c.remark for c in picked if c.remark))
        if picked and self._speed_note is not None and not self._judging:
            others = [self._judged[c] for c in self._checks if c in self._judged and c not in checked]
            told += [text] if (text := self._speed_note([*picked, *others])) else []
        lines += told
        self.judge_line.setText("\n".join(lines))
        self.judge_line.setVisible(bool(lines))
        theme.set_tone(self.judge_line, "warning" if freed or told or any(c.error for c in picked) else "")
        self.suggest_btn.setEnabled(not self._judging)      # 추천도 같은 계산을 쓴다: 끝나면 바로 나온다
        self._update_warn()

    def _key_text(self, key: str) -> str:
        why, text = self._key_note(key), self._labels[key]
        return f"⚠ {text}  ·  {why}" if why else text

    def _key_tip(self, key: str) -> str:
        why = self._key_reason(key)
        return " / ".join(x for x in (self._tips.get(key, ""), f"{why}. 고를 수는 있지만 값을 믿기 어렵습니다" if why else "") if x)

    def filter_package(self) -> str | None:
        """거름 PKG(None = 모든 PKG)."""
        return self.pkg_filter.currentData()

    def apply_filter(self, hide: bool = True) -> None:
        """거름 PKG가 아닌 케이스는 숨긴다(골라 둔 케이스는 늘 보임). 골라 둔 케이스가 거름 PKG와 다르면 "⚠ 다른 PKG".
        hide=False = 체크만 바뀜: 숨김은 그대로 두고 표시만 맞춘다(체크를 풀어도 그 행이 바로 사라지지 않게)."""
        want = self.filter_package()
        w = self.case_list
        w.blockSignals(True)
        try:
            for i in range(w.count()):
                it = w.item(i)
                cid = str(it.data(Qt.UserRole))
                if cid not in self._texts:          # 이 시험의 케이스가 아님(삭제됨): 늘 보임
                    continue
                on = it.checkState() == Qt.Checked
                other = want is not None and self._case_pkg.get(cid) != want
                if hide:
                    it.setHidden(other and not on)
                head, text = self._heads[cid], self._texts[cid]
                it.setText(f"{head}  {OTHER_PKG}{text[len(head):]}" if other and on and not self._tape else text)
        finally:
            w.blockSignals(False)
        shown = sum(1 for cid in self.visible_cases() if cid in self._texts)
        self.filter_note.setText(f"케이스 {shown}/{len(self._texts)}개" + ("" if want is None else f" · {self._noun} {want}"))

    def visible_cases(self) -> tuple[str, ...]:
        """지금 보이는 케이스(거름 뒤, 시험용)."""
        w = self.case_list
        return tuple(str(w.item(i).data(Qt.UserRole)) for i in range(w.count()) if not w.item(i).isHidden())

    def case_text(self, case_id: str) -> str:
        w = self.case_list
        return next((w.item(i).text() for i in range(w.count()) if w.item(i).data(Qt.UserRole) == case_id), "")

    def _update_warn(self) -> None:
        if self._tape:          # 시편 시험: 곡선 계산의 이유, 없으면 시험 규칙(압축 — 테이프 규칙은 비어 있다)
            w = {k: why for k in self.checked_keys() if (why := self._key_reason(k) or identifiability_warning(self._test, k))}
        else:
            w = warnings_for(self._test, self.checked_keys())
        self.warn.setText(("⚠ 정하기 어려운 변수를 골랐습니다: " if self._tape else "⚠ 함께 정하기 어려운 변수: ") + " / ".join(f"{k}: {why}" for k, why in w.items()) if w else "")
        self.warn.setVisible(bool(w))

    def apply_suggestion(self) -> None:
        """[변수 추천]: 후보 = 시험 기본 키 → `advise` → fit만 체크, fix·either는 해제(고정은 회색), 행 툴팁에 이유·고정값,
        위 한 줄에 요약. 추천 함수가 없거나 실패하면 시험 기본 키만 체크한다."""
        adv = None
        err = ""
        if self._advise is not None and self.suggested:
            try:
                adv = self._advise(self.checked_cases(), tuple(self.suggested))
            except Exception as e:  # noqa: BLE001 - 추천은 보조 기능: 실패하면 시험 기본 키로
                err = str(getattr(e, "message", e))
        self.advice = adv
        self._follow = False                    # 이제부터 체크는 추천과 사람이 정한다
        self.key_list.blockSignals(True)
        try:
            for i in range(self.key_list.count()):
                it = self.key_list.item(i)
                if not it.flags() & Qt.ItemIsEnabled:
                    continue
                key = str(it.data(Qt.UserRole))
                ka = adv.key(key) if adv is not None else None
                on = (ka.action == "fit") if ka is not None else (adv is None and key in self.suggested)
                it.setCheckState(Qt.Checked if on else Qt.Unchecked)
                base = self._key_text(key) if key in self._labels else it.text()
                if ka is None:
                    it.setText(base)
                    it.setToolTip(self._tips.get(key, ""))
                    it.setData(Qt.ForegroundRole, None)
                    continue
                it.setText(f"{base}  ·  {ACTION_KO.get(ka.action, ka.action)} 추천"
                           + (f"({_reason_short(ka.reasons[0])})" if ka.reasons and ka.action != "fit"
                              and not (self._tape and self._key_reason(key)) else ""))
                it.setToolTip("\n".join(x for x in (self._tips.get(key, ""), advice_tip(ka)) if x))
                it.setData(Qt.ForegroundRole, QBrush(FIX_FG) if ka.action == "fix" else None)
        finally:
            self.key_list.blockSignals(False)
        self._update_warn()
        if adv is not None:
            self.advice_line.setText(advice_summary(adv))
            theme.set_tone(self.advice_line, "warning" if adv.groups or "BOOTSTRAP_UNSTABLE" in adv.flags else "")
            self.advice_line.setVisible(True)
        elif err:
            self.advice_line.setText(f"변수 추천을 계산하지 못했습니다({err}) — 시험별 기본 피팅 변수를 체크했습니다.")
            theme.set_tone(self.advice_line, "warning")
            self.advice_line.setVisible(True)
        else:
            self.advice_line.setVisible(False)

    @staticmethod
    def _set_all(w: QListWidget, on: bool, visible_only: bool = False) -> None:
        for i in range(w.count()):
            if not (visible_only and w.item(i).isHidden()):
                w.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def set_checked(self, which: str, key: str, on: bool) -> bool:
        """체크 바꾸기(시험·캡처용). which = 'cases'|'keys'."""
        w = self.case_list if which == "cases" else self.key_list
        for i in range(w.count()):
            if w.item(i).data(Qt.UserRole) == key:
                w.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
                return True
        return False

    def keys(self) -> tuple[str, ...]:
        return tuple(str(self.key_list.item(i).data(Qt.UserRole)) for i in range(self.key_list.count()))

    def case_ids(self) -> tuple[str, ...]:
        return tuple(str(self.case_list.item(i).data(Qt.UserRole)) for i in range(self.case_list.count()))

    def checked_cases(self) -> tuple[str, ...]:
        return _checked(self.case_list)

    def checked_keys(self) -> tuple[str, ...]:
        return _checked(self.key_list)


__all__ = ["ADVICE_TEXT", "ALL_PKGS", "BASIS_KO", "OTHER_PKG", "StagePickDialog", "advice_summary", "advice_tip"]
