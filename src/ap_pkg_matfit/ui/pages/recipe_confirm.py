"""3점굽힘 시험 레시피 확정(2. 모델 > 3점굽힘, 단계 13).

[미리보기]가 성공하고 메쉬 검사를 모두 통과하면 [시험 레시피 확정]이 켜진다. 확정 뒤 PKG 형상이나 지그·위치
조건이 달라지면 안내 띠(`stale_label`)가 뜨고 버튼이 바로 켜진다 — 누르면 페이지가 미리보기·검사부터 다시 한 뒤
확정한다(`on_confirm_click`). 확정하면 체크한 굽힘 케이스 조건을
불변 스냅샷(`bend_recipes/<id>/<hash12>/`)으로 남기고 그 케이스들에 바로 연결한다. 조건을 고치면 다시 꺼진다.
확정 뒤 조건이 바뀐 채 최적화를 실행하면 컴파일 검사가 막는다(다시 확정).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidgetItem, QVBoxLayout, QWidget

from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.view_models import describe_error

DEFAULT_ID = "bend_std"
NOT_READY = "[미리보기]가 성공하고 메쉬 검사를 모두 통과하면 확정할 수 있습니다."


class BendRecipePanel(QWidget):
    """확정 버튼(`confirm_btn`, 3점굽힘 버튼줄에 놓는다) + 확정 목록 표(이 위젯)."""
    confirmed = Signal(str, str)        # recipe_id, recipe_hash

    def __init__(self, app: Any, recipe_path: Callable[[], str], case_ids: Callable[[], Sequence[str]],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._recipe_path = recipe_path
        self._case_ids = case_ids
        self.svc = getattr(app, "bend_recipes", None)
        self.link = RECIPE_LINKS.require("bend")     # 굽힘 시험 레시피 연결(TestKind.recipe_link == "bend")
        self.id_edit = QLineEdit(DEFAULT_ID)
        self.id_edit.setPlaceholderText("레시피 ID(예: bend_front_01)")
        self.id_edit.setMaximumWidth(160)
        self.confirm_btn = QPushButton("시험 레시피 확정")
        self.on_confirm_click: Callable[[], object] | None = None   # 페이지가 미리보기→확정으로 잇는다
        self.confirm_btn.clicked.connect(lambda: self.on_confirm_click() if self.on_confirm_click else self.confirm())
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.stale_label = QLabel("")       # PKG 변경 안내 띠(3점굽힘 버튼줄 위에 놓는다)
        self.stale_label.setWordWrap(True)
        theme.set_tone(self.stale_label, "warning")
        self.stale_label.setVisible(False)
        self._ready = False
        self._dirty = False                 # 확정 뒤 지그·하중 칸을 고쳤지만 아직 저장·미리보기 전
        self._stale: dict[str, str] = {}
        self.table = theme.Table(["시험 레시피", "해시", "조건 수", "연결 케이스"], "확정된 굽힘 시험 레시피가 없습니다.")
        hint = QLabel("확정본은 불변 스냅샷입니다(bend_recipes/<id>/<hash12>/). 확정하면 체크한 굽힘 케이스에 바로 "
                      "연결됩니다. 확정 뒤 지그·위치 조건을 바꾸면 최적화 실행 전에 다시 확정해야 합니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)
        row = QHBoxLayout()
        row.addWidget(QLabel("레시피 ID"))
        row.addWidget(self.id_edit)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.message)
        lay.addWidget(hint)
        self.set_ready(False)
        self.refresh()
        self.refresh_stale()

    def set_ready(self, ready: bool, reason: str = NOT_READY) -> None:
        self._ready = bool(ready)
        redo = bool(self._stale) or (self._dirty and bool(self.linked()))
        ok = (self._ready or redo) and self.svc is not None
        self.confirm_btn.setEnabled(ok)
        if redo and not self._ready:
            tip = "확정 뒤 값이 바뀌어 다시 확정합니다(미리보기·검사를 먼저 하고, 통과하면 확정·연결)."
        else:
            tip = "체크한 굽힘 케이스 조건을 불변 스냅샷으로 확정하고 연결합니다." if ok else reason
        self.confirm_btn.setToolTip(tip)
        theme.set_role("primary" if ok else "secondary", self.confirm_btn)

    def set_dirty(self, dirty: bool) -> None:
        self._dirty = bool(dirty)
        self.refresh_stale()

    @property
    def ready(self) -> bool:
        """마지막 [미리보기]가 성공하고 검사를 모두 통과했다."""
        return self._ready

    @property
    def dirty(self) -> bool:
        return self._dirty

    def linked(self) -> dict[str, str]:
        """연결된 굽힘 케이스 → 'id@hash8'."""
        try:
            cases = self._app.project_service.load().cases
        except Exception:  # noqa: BLE001
            return {}
        out: dict[str, str] = {}
        for c in cases:
            pair = self.link.linked(c) if self.link.handles(c) else None
            if pair is not None:
                out[c.case_id] = f"{pair[0]}@{pair[1][:8]}"
        return out

    def stale(self) -> dict[str, str]:
        return dict(self._stale)

    def refresh_stale(self) -> tuple[str, ...]:
        """확정 때와 PKG·지그·위치 조건이 달라진 굽힘 케이스 → 안내 띠·확정 버튼."""
        try:
            self._stale = dict(self.svc.stale()) if self.svc is not None else {}
        except Exception:  # noqa: BLE001 - 안내는 보조 표시
            self._stale = {}
        old = sorted(set(self.linked().values()))
        if self._stale or (self._dirty and old):
            why = sorted(set(self._stale.values())) or ["지그·하중 값을 고쳤다(아직 저장 전)"]
            cases = f"({', '.join(self._stale)}) " if self._stale else ""
            self.stale_label.setText(
                f"⚠ PKG나 지그·위치 조건이 바뀌어 시험 레시피를 다시 확정해야 합니다 {cases}— {'; '.join(why)}. "
                f"예전 레시피: {', '.join(old)}. [미리보기]로 확인한 뒤 [시험 레시피 확정]을 누르세요"
                "(바로 눌러도 미리보기·검사부터 합니다). 다시 확정하기 전에는 최적화 실행이 막힙니다.")
            self.stale_label.setVisible(True)
        else:
            self.stale_label.setVisible(False)
        self.set_ready(self._ready)
        return tuple(self._stale)

    def bend_case_ids(self) -> list[str]:
        try:
            cases = {c.case_id: c for c in self._app.project_service.load().cases}
        except Exception:  # noqa: BLE001
            return []
        return [cid for cid in self._case_ids() if cid in cases and self.link.handles(cases[cid])]

    def confirm(self) -> bool:
        if self.svc is None:
            return False
        ids = self.bend_case_ids()
        ids += [c for c in self._stale if c not in ids]      # 바뀐 연결 케이스도 함께 다시 확정
        rid = self.id_edit.text().strip()
        try:
            r = self.svc.confirm(rid, self._recipe_path(), ids)
            self._app.project_service.link_bend_recipe([c.case_id for c in r.conditions], r.recipe_id, r.recipe_hash)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return False
        self.refresh()
        self._dirty = False
        self.refresh_stale()
        self.message.setText(f"확정·연결: {r.recipe_id}@{r.recipe_hash[:8]} → {', '.join(c.case_id for c in r.conditions)}")
        theme.set_tone(self.message, "success")
        self.confirmed.emit(r.recipe_id, r.recipe_hash)
        return True

    def refresh(self) -> None:
        rows: list[tuple[str, str, str, str]] = []
        if self.svc is not None:
            try:
                cases = self._app.project_service.load().cases
            except Exception:  # noqa: BLE001
                cases = ()
            for s in self.svc.list():
                for h in reversed(s.confirmed):
                    try:
                        n = len(self.svc.confirmed(s.recipe_id, h).conditions)
                    except Exception:  # noqa: BLE001
                        n = 0
                    used = [c.case_id for c in cases if self.link.fields(c) == (s.recipe_id, h)]
                    tag = " · 최신" if h == s.latest_hash else ""
                    rows.append((s.recipe_id + tag, h[:8], str(n), ", ".join(used) or "-"))
        self.table.setRowCount(len(rows))
        for r, vals in enumerate(rows):
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(v))


__all__ = ["BendRecipePanel"]
