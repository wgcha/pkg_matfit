"""4. 최적화 계획 > Stage 한 행의 케이스·피팅 키 체크 창.

- 케이스: 그 시험의 프로젝트 케이스(3단계)마다 역할·데이터·확정 시험 레시피 상태(2단계)를 보여 주고 체크로 고른다.
- 피팅 키: PKG 재료 × 재료 모델 파라미터 중 Stage role(static/dynamic)에 맞는 것(`ProjectService.fit_key_options`).
  재료 모델을 바꿔 늘어난 변수가 바로 나온다. 계획에 있는데 후보에 없는 키는 'PKG에 없음'으로 맨 아래에 보인다.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.scatter_service import representative_tag
from ap_pkg_matfit.domain.search_bounds import SOURCE_KO
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.fit_keys import identifiability_warning, suggest_keys, warnings_for
from ap_pkg_matfit.ui.pages.recipe_steps import recipe_status


def _check_list(rows: Iterable[tuple]) -> QListWidget:
    """(키, 보이는 글, 체크, 툴팁[, 사용 가능]) → 체크 목록. 키는 UserRole. 사용 불가 행은 회색·체크 못 함."""
    w = QListWidget()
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
                 parent: QWidget | None = None, source_of: Any = None) -> None:
        super().__init__(parent)
        self._test = test
        self._options = tuple(options)
        self.setWindowTitle(f"{stage_id} · 케이스·피팅 키")
        self.suggested = suggest_keys(test, options)
        if not picked_keys:                  # 처음 고를 때는 시험에 맞춘 제안을 기본 체크로
            picked_keys = self.suggested
        self.resize(820, 520)
        known = {c.case_id for c in cases}
        rows = []
        for c in cases:
            data = "데이터 ✓" if c.dataset_id else "데이터 없음"
            rec = recipe_status(c, stale)
            role_ko = "피팅" if c.role == "fit" else "검증"
            tag = representative_tag(c.case_id, known, source_of)
            rep = f"  ·  대표({tag})" if tag else ""
            tip = f"시험 {c.test_id}" + (" · 산포 분석 대표 케이스(원본과 함께 넣으면 같은 시험을 겹쳐 맞춥니다)"
                                         if tag else "") + (" · 검증 역할: 피팅 Stage에 넣으면 경고가 납니다"
                                                            if c.role != "fit" else "")
            rows.append((c.case_id, f"{c.case_id}  ·  {role_ko}{rep}  ·  {data}  ·  레시피 {rec}",
                         c.case_id in picked_cases, tip))
        rows += [(cid, f"{cid}  ·  ⚠ 이 시험의 케이스가 아님(3단계에서 삭제·변경됨)", True, "")
                 for cid in picked_cases if cid not in known]
        self.case_list = _check_list(rows)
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
        self.all_cases_btn.clicked.connect(lambda: self._set_all(self.case_list, True))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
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
        self._update_warn()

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
    def _set_all(w: QListWidget, on: bool) -> None:
        for i in range(w.count()):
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


__all__ = ["StagePickDialog"]
