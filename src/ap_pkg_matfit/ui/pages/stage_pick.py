"""4. 해석 계획 › 최적화 > Stage 한 행의 케이스·피팅 키 체크 창.

- 케이스: 그 시험의 프로젝트 케이스(3단계)마다 PKG·역할·데이터·시험 레시피 상태(2단계 조합, `case_status`)를 보여 주고
  체크로 고른다. 위 [PKG ▾](기본 = 계획 PKG, "모든 PKG")로 그 PKG 케이스만 보인다. 골라 둔 케이스는 늘 보이고,
  거른 PKG와 다르면 "⚠ 다른 PKG"(한 계획은 PKG 하나만 쓴다 — 계획 PKG는 고른 케이스의 조합 PKG로 맞춰진다).
- 피팅 키: PKG 재료 × 재료 모델 파라미터 중 Stage role(static/dynamic)에 맞는 것(`ProjectService.fit_key_options`).
  재료 모델을 바꿔 늘어난 변수가 바로 나온다. 계획에 있는데 후보에 없는 키는 'PKG에 없음'으로 맨 아래에 보인다.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListView, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.scatter_service import representative_tag
from ap_pkg_matfit.domain.search_bounds import SOURCE_KO
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.fit_keys import identifiability_warning, suggest_keys, warnings_for
from ap_pkg_matfit.ui.pages.recipe_steps import recipe_status

ALL_PKGS = "모든 PKG"
OTHER_PKG = "⚠ 다른 PKG"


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
                 packages: Sequence[str] = (), plan_package: str | None = None) -> None:
        """statuses = 케이스 → 시험 레시피 상태 글(`case_status`, 없으면 `recipe_status`), case_packages = 케이스 →
        시편 PKG, packages = 프로젝트 PKG(거름 콤보), plan_package = 계획 PKG(거름 기본값)."""
        super().__init__(parent)
        self._test = test
        self._options = tuple(options)
        self._case_pkg = dict(case_packages or {})
        self._texts: dict[str, str] = {}
        self._heads: dict[str, str] = {}        # "케이스  ·  PKG" (다른 PKG 표시는 PKG 바로 뒤)
        self.setWindowTitle(f"{stage_id} · 케이스·피팅 키")
        self.suggested = suggest_keys(test, options)
        if not picked_keys:                  # 처음 고를 때는 시험에 맞춘 제안을 기본 체크로
            picked_keys = self.suggested
        self.resize(980, 560)                # 1280×720 창 안에 들어가는 크기
        known = {c.case_id for c in cases}
        rows = []
        for c in cases:
            data = "데이터 ✓" if c.dataset_id else "데이터 없음"
            rec = statuses.get(c.case_id, "-") if statuses is not None else recipe_status(c, stale)
            role_ko = "피팅" if c.role == "fit" else "검증"
            tag = representative_tag(c.case_id, known, source_of)
            rep = f"  ·  대표({tag})" if tag else ""
            pkg = self._case_pkg.get(c.case_id) or "PKG ?"
            tip = f"시험 {c.test_id} · PKG {pkg}" + (" · 산포 분석 대표 케이스(원본과 함께 넣으면 같은 시험을 겹쳐 맞춥니다)"
                                                    if tag else "") + (" · 검증 역할: 피팅 Stage에 넣으면 경고가 납니다"
                                                                       if c.role != "fit" else "")
            self._heads[c.case_id] = f"{c.case_id}  ·  {pkg}"
            self._texts[c.case_id] = f"{self._heads[c.case_id]}  ·  {role_ko}{rep}  ·  {data}\n레시피 {rec}"   # 두 줄
            rows.append((c.case_id, self._texts[c.case_id], c.case_id in picked_cases, tip))
        rows += [(cid, f"{cid}  ·  ⚠ 이 시험의 케이스가 아님(3단계에서 삭제·변경됨)", True, "")
                 for cid in picked_cases if cid not in known]
        self.case_list = _check_list(rows)
        # 거름: [PKG ▾](프로젝트 PKG + "모든 PKG", 기본 = 계획 PKG)
        self.pkg_filter = QComboBox()
        self.pkg_filter.setToolTip("이 PKG의 케이스만 보입니다(골라 둔 케이스는 늘 보임). 한 계획은 PKG 하나만 씁니다.")
        for pid in dict.fromkeys([*packages, *(p for p in self._case_pkg.values() if p)]):
            self.pkg_filter.addItem(pid, pid)
        self.pkg_filter.addItem(ALL_PKGS, None)
        i = self.pkg_filter.findData(plan_package) if plan_package else -1
        self.pkg_filter.setCurrentIndex(i if i >= 0 else self.pkg_filter.count() - 1)
        self.filter_note = QLabel("")
        theme.muted(self.filter_note)
        opt_keys = {o.key for o in options}
        ok = [o for o in options if o.enabled]          # 재료 → 재료 모델 파라미터 순서 그대로
        off = [o for o in options if not o.enabled]
        def label(o: Any) -> str:
            w = identifiability_warning(test, o.key)
            return (f"{'⚠ ' if w else ''}{o.key}  [{o.unit}]  {o.lower:g} ~ {o.upper:g}"
                    + f" ({SOURCE_KO.get(getattr(o, 'bounds_source', ''), '범위')})"
                    + ("" if o.has_baseline else "  · 기준값 없음"))

        def tip(o: Any) -> str:
            w = identifiability_warning(test, o.key)
            return " / ".join(x for x in (o.description, f"식별 주의: {w}" if w else "",
                                         "" if o.has_baseline else "PKG 재료 물성 표에 기준값 없음") if x)
        krows = [(o.key, label(o), o.key in picked_keys, tip(o), True) for o in ok]
        krows += [(o.key, f"{o.key}  —  {o.reason}" + ("  ⚠ 계획에 있음: 체크를 푸세요" if o.key in picked_keys else ""),
                   o.key in picked_keys, o.description or "", False) for o in off]   # 회색(탐색 불가) 맨 아래
        krows += [(k, f"{k}  —  ⚠ PKG에 없음(재료 키·재료 모델이 바뀜)", True, "체크를 풀면 계획에서 뺍니다.")
                  for k in picked_keys if k not in opt_keys]
        self.key_list = _check_list(krows)
        self.case_hint = QLabel(f"시험 {test}의 케이스(3. 시험 케이스·데이터). 레시피는 2. 모델에서 확정하면 자동 연결됩니다.")
        self.key_hint = QLabel("PKG 재료 × 재료 모델의 모든 파라미터(시험과 무관, PKG를 바꾸면 갱신). 이 Stage"
                               f"({'정적 1단계' if role == 'static' else 'Lock 다음 동적 단계'})에서 탐색할 수 없는 "
                               "키는 회색으로 이유와 함께 보입니다.")
        for lab in (self.case_hint, self.key_hint):
            lab.setWordWrap(True)
            theme.muted(lab)
        self.warn = QLabel("")
        self.warn.setWordWrap(True)
        theme.set_tone(self.warn, "warning")
        self.suggest_btn = QPushButton("시험 맞춤 제안")
        self.suggest_btn.setToolTip("이 시험으로 정할 수 있는 키만 체크합니다: " + (", ".join(self.suggested) or "없음"))
        self.suggest_btn.clicked.connect(self.apply_suggestion)
        self.key_list.itemChanged.connect(lambda _it: self._update_warn())
        self.all_cases_btn = QPushButton("케이스 모두")
        self.all_cases_btn.setToolTip("보이는 케이스(거른 PKG)를 모두 체크합니다.")
        self.all_cases_btn.clicked.connect(lambda: self._set_all(self.case_list, True, visible_only=True))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        frow = QHBoxLayout()
        frow.addWidget(QLabel("PKG"))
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
        t2 = QLabel("피팅 키")
        t2.setObjectName("cardTitle")
        right.addWidget(t2)
        right.addWidget(self.key_hint)
        right.addWidget(self.key_list, 1)
        right.addWidget(self.warn)
        right.addWidget(self.suggest_btn)
        cols.addLayout(left, 1)
        cols.addLayout(right, 1)
        lay.addLayout(cols, 1)
        lay.addWidget(buttons)
        self.pkg_filter.currentIndexChanged.connect(lambda _i: self.apply_filter())
        self.case_list.itemChanged.connect(lambda _it: self.apply_filter(hide=False))
        self._update_warn()
        self.apply_filter()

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
                it.setText(f"{head}  {OTHER_PKG}{text[len(head):]}" if other and on else text)
        finally:
            w.blockSignals(False)
        shown = sum(1 for cid in self.visible_cases() if cid in self._texts)
        self.filter_note.setText(f"케이스 {shown}/{len(self._texts)}개" + ("" if want is None else f" · PKG {want}"))

    def visible_cases(self) -> tuple[str, ...]:
        """지금 보이는 케이스(거름 뒤, 시험용)."""
        w = self.case_list
        return tuple(str(w.item(i).data(Qt.UserRole)) for i in range(w.count()) if not w.item(i).isHidden())

    def case_text(self, case_id: str) -> str:
        w = self.case_list
        return next((w.item(i).text() for i in range(w.count()) if w.item(i).data(Qt.UserRole) == case_id), "")

    def _update_warn(self) -> None:
        w = warnings_for(self._test, self.checked_keys())
        self.warn.setText("⚠ 식별이 어려운 조합: " + " / ".join(f"{k}: {why}" for k, why in w.items()) if w else "")
        self.warn.setVisible(bool(w))

    def apply_suggestion(self) -> None:
        for i in range(self.key_list.count()):
            it = self.key_list.item(i)
            if it.flags() & Qt.ItemIsEnabled:
                it.setCheckState(Qt.Checked if it.data(Qt.UserRole) in self.suggested else Qt.Unchecked)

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


__all__ = ["ALL_PKGS", "OTHER_PKG", "StagePickDialog"]
