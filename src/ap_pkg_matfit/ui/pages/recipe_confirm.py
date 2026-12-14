"""공용 지그 시험의 시험 레시피 확정(2. 모델 > 3점굽힘 등, 단계 13): 확정 목록 탭 + 확정·재확정 상태.

연결 종류(`TestKind.recipe_link`, 굽힘 = "bend")의 어댑터(`RECIPE_LINKS`)와 그 확정 서비스
(`App.recipe_links.service(kind)`, 굽힘 = `BendRecipeService`)만 부른다 — 시험 ID로 분기하지 않는다.
버튼·안내 띠·메시지·레시피 콤보는 2단계 공통 틀(`TestPanelFrame`)의 것을 쓴다.

[미리보기]가 성공하고 메쉬 검사를 모두 통과하면 [시험 레시피 확정]이 켜진다. 확정 뒤 PKG 형상이나 지그·위치
조건이 달라지면 안내 띠(`frame.notice`, 문구 틀 `stale_notice`)가 뜨고 버튼이 바로 켜진다 — 누르면 패널이
미리보기·검사부터 다시 한 뒤 확정한다(`on_confirm_click`). 확정하면 체크한 케이스 조건을
불변 스냅샷(`bend_recipes/<id>/<hash12>/`)으로 남기고 그 케이스들에 바로 연결한다. 조건을 고치면 다시 꺼진다.
확정 뒤 조건이 바뀐 채 최적화를 실행하면 컴파일 검사가 막는다(다시 확정).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QTableWidgetItem, QVBoxLayout, QWidget

from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.test_panel import stale_notice
from ap_pkg_matfit.ui.view_models import describe_error

NOT_READY = "[미리보기]가 성공하고 메쉬 검사를 모두 통과하면 확정할 수 있습니다."
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def confirm_service(app: Any, kind: str) -> Any:
    """연결 종류의 확정 서비스: `App.recipe_links.service(kind)`, 없으면 `App.<kind>_recipes`(예전 구성)."""
    links = getattr(app, "recipe_links", None)
    svc = links.service(kind) if links is not None else None
    return svc if svc is not None else getattr(app, f"{kind}_recipes", None)


class RecipeConfirmPanel(QWidget):
    """확정 목록 표(이 위젯, '확정 목록' 탭) + 확정 버튼 상태·재확정 안내(공통 틀의 위젯)."""
    confirmed = Signal(str, str)        # recipe_id, recipe_hash

    def __init__(self, app: Any, kind: str, frame: Any, recipe_path: Callable[[], str],
                 case_ids: Callable[[], Sequence[str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._frame = frame
        self._recipe_path = recipe_path
        self._case_ids = case_ids
        self.link = RECIPE_LINKS.require(kind)     # 시험 레시피 연결(TestKind.recipe_link)
        self.svc = confirm_service(app, kind)
        self.default_id = f"{kind}_std"
        self.confirm_btn = frame.confirm_btn
        self.notice = frame.notice
        self.message = frame.message
        self.on_confirm_click: Callable[[], object] | None = None   # 패널이 미리보기→확정으로 잇는다
        self.confirm_btn.clicked.connect(lambda: self.on_confirm_click() if self.on_confirm_click else self.confirm())
        self._new_ids: list[str] = []      # [새 시험 레시피]로 만든, 아직 확정 안 한 ID
        self._ready = False
        self._dirty = False                 # 확정 뒤 지그 칸을 고쳤지만 아직 저장·미리보기 전
        self._stale: dict[str, str] = {}
        self.table = theme.Table(["시험 레시피", "해시", "조건 수", "연결 케이스"], "확정된 시험 레시피가 없습니다.")
        hint = QLabel(f"확정본은 불변 스냅샷입니다. 확정하면 체크한 {self.link.case_label}에 바로 연결합니다. 확정 뒤 "
                      "지그·위치 조건을 바꾸면 최적화 실행 전에 다시 확정해야 합니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.table, 1)
        lay.addWidget(hint)
        self.set_ready(False)
        self.refresh()
        self.refresh_stale()

    # ---------------------------------------------------------------- 레시피 ID(공통 틀 맨 위 콤보)
    def recipe_id(self) -> str:
        rid = self._frame.recipe_combo.currentData()
        return str(rid) if rid else self.default_id

    def recipe_ids(self) -> list[str]:
        return [s.recipe_id for s in self.svc.list()] if self.svc is not None else []

    def refresh_ids(self, select: str | None = None) -> None:
        """콤보 = 확정된 레시피 + 새로 만든 ID(없으면 기본 ID). 고른 것 유지, 없으면 케이스가 연결된 레시피."""
        combo = self._frame.recipe_combo
        cur = select or combo.currentData()
        counts = {s.recipe_id: len(s.confirmed) for s in self.svc.list()} if self.svc is not None else {}
        extra = [i for i in self._new_ids if i not in counts]
        if not counts and not extra:
            extra = [self.default_id]
        combo.blockSignals(True)
        combo.clear()
        for rid, n in counts.items():
            combo.addItem(f"{rid}  (확정 {n})", rid)
        for rid in extra:
            combo.addItem(f"{rid}  (미확정)", rid)
        if cur is None or combo.findData(cur) < 0:
            used = sorted({v.partition("@")[0] for v in self.linked().values()})
            cur = used[0] if used else combo.itemData(0)
        combo.setCurrentIndex(max(0, combo.findData(cur)))
        combo.blockSignals(False)

    def suggest_id(self) -> str:
        taken = set(self.recipe_ids()) | set(self._new_ids)
        n = 1
        while f"{self.link.kind}_{n:02d}" in taken:
            n += 1
        return f"{self.link.kind}_{n:02d}"

    def new_recipe(self, recipe_id: str | None = None) -> str | None:
        """[새 시험 레시피]: 콤보에 새 ID를 더하고 고른다(지금 조건으로 확정하면 이 이름으로 남는다)."""
        rid = (recipe_id or "").strip() or self.suggest_id()
        if not _ID_RE.match(rid):
            self._say(f"레시피 ID 형식 오류: {rid!r} — 영문 소문자·숫자·_·-만, 첫 글자는 소문자나 숫자.", "danger")
            return None
        if rid not in self.recipe_ids() and rid not in self._new_ids:
            self._new_ids.append(rid)
        self.refresh_ids(select=rid)
        self._say(f"새 시험 레시피 {rid}: 지금 조건으로 [미리보기] → [시험 레시피 확정]을 누르면 이 이름으로 확정합니다.",
                  "success")
        return rid

    # ---------------------------------------------------------------- 상태
    def set_ready(self, ready: bool, reason: str = NOT_READY) -> None:
        self._ready = bool(ready)
        redo = bool(self._stale) or (self._dirty and bool(self.linked()))
        ok = (self._ready or redo) and self.svc is not None
        self.confirm_btn.setEnabled(ok)
        if redo and not self._ready:
            tip = "확정 뒤 값이 바뀌어 다시 확정합니다(미리보기·검사를 먼저 하고, 통과하면 확정·연결)."
        else:
            tip = f"체크한 {self.link.case_label} 조건을 불변 스냅샷으로 확정하고 연결합니다." if ok else reason
        self.confirm_btn.setToolTip(tip)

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
        """연결된 케이스 → 'id@hash8'."""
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

    def latest_hash(self, recipe_id: str) -> str | None:
        if self.svc is None:
            return None
        return next((s.latest_hash for s in self.svc.list() if s.recipe_id == recipe_id), None)

    def stale(self) -> dict[str, str]:
        return dict(self._stale)

    def refresh_stale(self) -> tuple[str, ...]:
        """확정 때와 PKG·지그·위치 조건이 달라진 연결 케이스 → 안내 띠·확정 버튼."""
        try:
            self._stale = dict(self.svc.stale()) if self.svc is not None else {}
        except Exception:  # noqa: BLE001 - 안내는 보조 표시
            self._stale = {}
        old = sorted(set(self.linked().values()))
        if self._stale or (self._dirty and old):
            why = sorted(set(self._stale.values())) or ["지그 값을 고쳤습니다(아직 저장 전)"]
            self._frame.show_notice([stale_notice("PKG·지그·위치 조건", ", ".join(old), cases=list(self._stale),
                                                  why=why)])
        else:
            self._frame.show_notice([])
        self.set_ready(self._ready)
        return tuple(self._stale)

    def confirm_case_ids(self) -> list[str]:
        try:
            cases = {c.case_id: c for c in self._app.project_service.load().cases}
        except Exception:  # noqa: BLE001
            return []
        return [cid for cid in self._case_ids() if cid in cases and self.link.handles(cases[cid])]

    def confirm(self) -> bool:
        if self.svc is None:
            return False
        ids = self.confirm_case_ids()
        ids += [c for c in self._stale if c not in ids]      # 바뀐 연결 케이스도 함께 다시 확정
        rid = self.recipe_id()
        try:
            r = self.svc.confirm(rid, self._recipe_path(), ids)
            self._app.project_service.link_recipe(self.link.kind, [c.case_id for c in r.conditions], r.recipe_id,
                                                  r.recipe_hash)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        if rid in self._new_ids:
            self._new_ids.remove(rid)
        self.refresh()
        self.refresh_ids(select=rid)
        self._dirty = False
        self.refresh_stale()
        self._say(f"확정·연결: {r.recipe_id}@{r.recipe_hash[:8]} → {', '.join(c.case_id for c in r.conditions)}",
                  "success")
        self.confirmed.emit(r.recipe_id, r.recipe_hash)
        return True

    def _say(self, text: str, tone: str) -> None:
        self._frame.say(text, tone)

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
        self._frame.set_tab_count("confirmed", len(rows))


__all__ = ["NOT_READY", "RecipeConfirmPanel", "confirm_service"]
