"""예전 시험 레시피 확정 목록·확정 흐름 — 조합 API가 없는 연결의 공용 지그 시험(`jig_panel.JigTestPanel`, 예: 시험용 인장)만
쓴다. 굽힘·소형충격(CHIT)은 방법·조합 화면(단계 18 E: 적용 PKG·조합 현황)이라 이 파일을 쓰지 않는다. D3가 옛 연결 API
(`link_targets`·`confirmed_rows`)를 지울 때 이 파일과 JigTestPanel의 '확정 목록' 탭도 함께 정리한다(계약
stage18e-recipe-split-ui.md §9 E3, 가드 시험 tests/unit/test_ui_no_legacy_api.py 예외).

(단계 13 설명, 예전 화면 그대로)

`RecipeConfirmList` = '확정 목록' 탭(3점굽힘·소형충격 같은 모양·같은 규칙):
- 확정한 시험 레시피 표: 시험 레시피 / 해시 / 확정 시각 / 조건 / 연결 케이스(`CONFIRM_COLUMNS`). 조건 글은 연결
  어댑터가 정한다(`RecipeLink.summary`: 굽힘 "2개(전면·후면)", 소형충격 "압축 · 후면").
- "이번 확정으로 연결될 케이스" 체크 목록(`recipe_links.link_targets`): 후보 = 이 레시피가 적용되는 이 시험의
  케이스(굽힘: 레시피에 넣을 조건 케이스, 소형충격: 같은 방향 케이스 — 패널이 넘긴다), 기본 체크 = 그중 미연결이거나
  같은 레시피 ID의 확정본에 연결된 케이스. 다른 레시피에 연결된 케이스는 체크하지 않은 채 보인다. 사용자가 체크를
  바꿀 수 있고, [시험 레시피 확정]은 체크한 케이스만 연결한다.

`RecipeConfirmPanel` = 공용 지그 시험(설명서 `input_panel == "jig"`)의 확정 흐름: 위 목록 + 확정 버튼 상태·재확정
안내. 연결 종류(`TestKind.recipe_link`, 굽힘 = "bend")의 어댑터(`RECIPE_LINKS`)와 그 확정 서비스
(`App.recipe_links.service(kind)`, 굽힘 = `BendRecipeService`)만 부른다 — 시험 ID로 분기하지 않는다.
버튼·안내 띠·메시지·레시피 콤보는 2단계 공통 틀(`TestPanelFrame`)의 것을 쓴다.

[미리보기]가 성공하고 메쉬 검사를 모두 통과하면 [시험 레시피 확정]이 켜진다. 확정 뒤 PKG 형상이나 지그·위치
조건이 달라지면 안내 띠(`frame.notice`, 문구 틀 `stale_notice`)가 뜨고 버튼이 바로 켜진다 — 누르면 패널이
미리보기·검사부터 다시 한 뒤 확정한다(`on_confirm_click`). 확정하면 미리보기 대상 케이스(+ 조건이 바뀐 연결
케이스)의 조건을 불변 스냅샷으로 남기고, 확정 목록 탭에서 체크한 케이스에 연결한다. 조건을 고치면 다시 꺼진다.
확정 뒤 조건이 바뀐 채 최적화를 실행하면 컴파일 검사가 막는다(다시 확정).
"""
from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QTableWidgetItem, QVBoxLayout, QWidget

from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, LinkTarget, confirmed_rows, link_targets
from ap_pkg_matfit.ui import _files, theme
from ap_pkg_matfit.ui.pages.test_panel import stale_notice
from ap_pkg_matfit.ui.view_models import describe_error

NOT_READY = "[미리보기]가 성공하고 메쉬 검사를 모두 통과하면 확정할 수 있습니다."
CONFIRM_COLUMNS = ("시험 레시피", "해시", "확정 시각", "조건", "연결 케이스")
_CONFIRM_WIDTHS = (150, 104, 146, 130)
TARGETS_TITLE = "이번 확정으로 연결될 케이스"
TARGETS_RULE = ("기본 체크: 미연결이거나 같은 레시피의 예전 확정본에 연결된 케이스. 체크를 풀면 연결하지 않고, "
                "다른 레시피에 연결된 케이스를 체크하면 새 확정본으로 옮깁니다.")
LIST_HINT = ("확정본은 바꿀 수 없는 스냅샷입니다. [시험 레시피 확정]은 위에서 체크한 케이스만 새 확정본에 연결합니다. "
             "연결은 '3. 시험 케이스·데이터'에서도 바꿀 수 있습니다.")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def confirm_service(app: Any, kind: str) -> Any:
    """연결 종류의 확정 서비스: `App.recipe_links.service(kind)`, 없으면 `App.<kind>_recipes`(예전 구성)."""
    links = getattr(app, "recipe_links", None)
    svc = links.service(kind) if links is not None else None
    return svc if svc is not None else getattr(app, f"{kind}_recipes", None)


def time_text(ts: float | None) -> str:
    """확정 시각 표시(없으면 '-')."""
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "-"


class RecipeConfirmList(QWidget):
    """'확정 목록' 탭(두 시험 같은 모양): 확정 레시피 표 + "이번 확정으로 연결될 케이스" 체크 목록 + 안내.
    `recipe_id()` = 지금 확정할 레시피 ID, `candidates()` = 그 레시피가 적용되는 케이스(패널이 정한다)."""

    def __init__(self, app: Any, kind: str, frame: Any, recipe_id: Callable[[], str],
                 candidates: Callable[[], Sequence[str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._frame = frame
        self._current_id = recipe_id
        self._candidates = candidates
        self.link = RECIPE_LINKS.require(kind)     # 시험 레시피 연결(TestKind.recipe_link)
        self.svc = confirm_service(app, kind)
        self._targets: tuple[LinkTarget, ...] = ()
        self._targets_for: str | None = None        # 체크 목록을 만든 레시피 ID(바뀌면 사용자 체크를 버린다)
        self._overrides: dict[str, bool] = {}       # 사용자가 바꾼 체크(케이스 → 체크)
        self._filling = False
        self.table = theme.Table(CONFIRM_COLUMNS, "확정된 시험 레시피가 없습니다.")
        # 표를 다 채운 뒤(다음 이벤트 루프) 열 폭을 맞춘다. 자식 타이머라 목록과 함께 지워진다 — QTimer.singleShot(0, self,
        # 함수)는 그 전에 self가 지워지면 PySide가 함수를 놓지 않아 목록(과 그것이 잡은 창의 파이썬 객체)이 끝까지 남는다.
        self._widths_timer = QTimer(self)
        self._widths_timer.setSingleShot(True)
        self._widths_timer.setInterval(0)
        self._widths_timer.timeout.connect(self._widths)
        self.targets_title = QLabel(TARGETS_TITLE)
        self.targets_title.setObjectName("cardTitle")
        self.targets = QListWidget()
        self.targets.setMaximumHeight(118)
        self.targets.setToolTip(TARGETS_RULE)
        self.targets_note = QLabel("")
        self.targets_note.setWordWrap(True)
        theme.muted(self.targets_note)
        self.hint = QLabel(LIST_HINT)
        self.hint.setWordWrap(True)
        theme.muted(self.hint)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.targets_title)
        lay.addWidget(self.targets)
        lay.addWidget(self.targets_note)
        lay.addWidget(self.hint)
        self.targets.itemChanged.connect(self._toggled)

    # ---------------------------------------------------------------- 확정 레시피 표
    def _cases(self) -> tuple[Any, ...]:
        try:
            return tuple(self._app.project_service.load().cases)
        except Exception:  # noqa: BLE001
            return ()

    def rows(self) -> tuple[Any, ...]:
        links = getattr(self._app, "recipe_links", None)
        try:
            if links is not None and links.service(self.link.kind) is not None:
                return tuple(links.confirmed_rows(self.link.kind))
            return confirmed_rows(self.link, None, self.svc, self._cases())
        except Exception:  # noqa: BLE001 - 표시는 보조
            return ()

    def refresh(self) -> None:
        """표·체크 목록을 다시 채운다(탭 이름 뒤 개수도)."""
        root = self._app.project_root
        rows = []
        for r in self.rows():
            try:
                ts = _files.project_file_mtime(root, r.snapshot_file) if r.snapshot_file else None
            except Exception:  # noqa: BLE001
                ts = None
            rows.append((r.recipe_id + (" · 최신" if r.latest else ""), r.recipe_hash[:12], time_text(ts), r.summary,
                         ", ".join(r.cases) or "-"))
        t = self.table
        t.setRowCount(len(rows))
        for i, vals in enumerate(rows):
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(v)
                t.setItem(i, c, it)
        self._widths_timer.start()
        self._frame.set_tab_count("confirmed", len(rows))
        self.refresh_targets()

    def _widths(self) -> None:
        hh = self.table.horizontalHeader()
        for c, w in enumerate(_CONFIRM_WIDTHS):
            hh.resizeSection(c, w)

    # ---------------------------------------------------------------- 이번 확정으로 연결될 케이스
    def refresh_targets(self) -> tuple[LinkTarget, ...]:
        """후보·기본 체크를 다시 계산한다(같은 레시피면 사용자가 바꾼 체크는 지킨다)."""
        rid = self._current_id() or ""
        if rid != self._targets_for:
            self._overrides.clear()
            self._targets_for = rid
        try:
            cand = tuple(self._candidates())
        except Exception:  # noqa: BLE001
            cand = ()
        self._targets = link_targets(self.link, self._cases(), rid, cand) if rid else ()
        self._filling = True
        try:
            self.targets.clear()
            for t in self._targets:
                it = QListWidgetItem(f"{t.case_id} — {t.note}")
                it.setData(Qt.UserRole, t.case_id)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if self._overrides.get(t.case_id, t.default) else Qt.Unchecked)
                self.targets.addItem(it)
        finally:
            self._filling = False
        self._note()
        return self._targets

    def _toggled(self, it: QListWidgetItem) -> None:
        if self._filling:
            return
        cid = str(it.data(Qt.UserRole))
        on = it.checkState() == Qt.Checked
        default = next((t.default for t in self._targets if t.case_id == cid), on)
        if on == default:
            self._overrides.pop(cid, None)
        else:
            self._overrides[cid] = on
        self._note()

    def _note(self) -> None:
        if not self._targets:
            self.targets_note.setText(f"연결할 {self.link.case_label}가 없습니다. " + self.empty_reason())
            return
        n = len(self.checked_targets())
        self.targets_note.setText(f"{len(self._targets)}개 중 {n}개 연결 — {TARGETS_RULE}")

    def empty_reason(self) -> str:
        """후보가 없을 때 안내(패널이 바꿀 수 있다)."""
        return "확정은 할 수 있고, 연결은 '3. 시험 케이스·데이터'에서 합니다."

    def targets_list(self) -> tuple[LinkTarget, ...]:
        return self._targets

    def checked_targets(self) -> list[str]:
        """체크한 케이스(목록 순서) = 확정하면 연결할 케이스."""
        return [str(self.targets.item(i).data(Qt.UserRole)) for i in range(self.targets.count())
                if self.targets.item(i).checkState() == Qt.Checked]

    def set_target(self, case_id: str, on: bool) -> bool:
        """체크 바꾸기(시험·캡처용 공개 진입점). 목록에 없으면 False."""
        for i in range(self.targets.count()):
            it = self.targets.item(i)
            if it.data(Qt.UserRole) == case_id:
                it.setCheckState(Qt.Checked if on else Qt.Unchecked)
                return True
        return False

    def reset_targets(self) -> None:
        """확정 뒤: 사용자 체크를 버리고 기본 규칙으로 다시."""
        self._overrides.clear()
        self.refresh_targets()

    def link_message(self, linked: Sequence[str]) -> str:
        """확정 뒤 연결 결과 한 줄(체크를 풀어 연결하지 않은 후보도 알린다)."""
        skipped = [t.case_id for t in self._targets if t.case_id not in set(linked)]
        text = (f"케이스 {', '.join(linked)}에 연결했습니다." if linked else
                "연결한 케이스가 없습니다('3. 시험 케이스·데이터'에서 연결할 수 있습니다).")
        if skipped:
            text += f" 체크하지 않은 {', '.join(skipped)}는 연결을 그대로 두었습니다."
        return text


class RecipeConfirmPanel(RecipeConfirmList):
    """공용 지그 시험의 확정 흐름: 확정 목록(이 위젯, '확정 목록' 탭) + 확정 버튼 상태·재확정 안내(공통 틀의 위젯).
    `condition_ids()` = 미리보기 대상 케이스(레시피에 넣을 조건). 연결 후보 = 그 조건 케이스 + 조건이 바뀐 연결 케이스 중
    같은 레시피 ID에 연결된 케이스."""
    confirmed = Signal(str, str)        # recipe_id, recipe_hash

    def __init__(self, app: Any, kind: str, frame: Any, recipe_path: Callable[[], str],
                 case_ids: Callable[[], Sequence[str]], parent: QWidget | None = None) -> None:
        super().__init__(app, kind, frame, lambda: self.recipe_id(), lambda: self.condition_ids(), parent)
        self._case_ids = case_ids
        self.default_id = f"{kind}_std"
        self._stale: dict[str, str] = {}
        self._recipe_path = recipe_path
        self.confirm_btn = frame.confirm_btn
        self.notice = frame.notice
        self.message = frame.message
        self.on_confirm_click: Callable[[], object] | None = None   # 패널이 미리보기→확정으로 잇는다
        self.confirm_btn.clicked.connect(lambda: self.on_confirm_click() if self.on_confirm_click else self.confirm())
        self._new_ids: list[str] = []      # [새 시험 레시피]로 만든, 아직 확정 안 한 ID
        self._ready = False
        self._dirty = False                 # 확정 뒤 지그 칸을 고쳤지만 아직 저장·미리보기 전
        self.set_ready(False)
        self.refresh()
        self.refresh_stale()

    def empty_reason(self) -> str:
        return "확정 대상은 아래 '미리보기 대상·진행 로그'에서 체크한 케이스입니다."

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
        self.refresh_targets()

    def suggest_id(self) -> str:
        taken = set(self.recipe_ids()) | set(self._new_ids)
        n = 1
        while f"{self.link.kind}_{n:02d}" in taken:
            n += 1
        return f"{self.link.kind}_{n:02d}"

    def new_recipe(self, recipe_id: str | None = None) -> str | None:
        """[새 시험 레시피]: 콤보에 새 ID를 더하고 고른다(지금 조건으로 확정하면 이 이름으로 남는다)."""
        rid = (recipe_id or "").strip() or self.suggest_id()
        if not _ID_RE.fullmatch(rid):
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
            tip = (f"미리보기 대상 {self.link.case_label} 조건을 불변 스냅샷으로 확정하고, 확정 목록 탭에서 체크한 "
                   "케이스에 연결합니다." if ok else reason)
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
        out: dict[str, str] = {}
        for c in self._cases():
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
        """확정 때와 PKG·지그·위치 조건이 달라진 연결 케이스 → 안내 띠·확정 버튼·연결 후보."""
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
        self.refresh_targets()
        return tuple(self._stale)

    def confirm_case_ids(self) -> list[str]:
        """미리보기 대상으로 체크한 이 연결의 케이스."""
        cases = {c.case_id: c for c in self._cases()}
        return [cid for cid in self._case_ids() if cid in cases and self.link.handles(cases[cid])]

    def condition_ids(self) -> list[str]:
        """레시피에 넣을 조건 케이스 = 미리보기 대상 + 조건이 바뀐 연결 케이스 중 이 레시피 ID(옛 확정본 포함)에 연결된
        케이스(함께 다시 확정). 연결 후보도 이것. 다른 레시피에 연결된 케이스는 넣지 않는다 — 그 레시피를 다시 확정할 때
        들어간다(넣으면 이 레시피 조건에만 들어가고 연결은 그대로라 재확정 안내가 다시 뜬다)."""
        ids = self.confirm_case_ids()
        rid = self.recipe_id()
        cases = {c.case_id: c for c in self._cases()}

        def same_recipe(cid: str) -> bool:
            c = cases.get(cid)
            return c is not None and self.link.fields(c)[0] in (None, "", rid)
        return ids + [c for c in self._stale if c not in ids and same_recipe(c)]

    def confirm(self) -> bool:
        if self.svc is None:
            return False
        ids = self.condition_ids()
        rid = self.recipe_id()
        self.refresh_targets()
        targets = self.checked_targets()
        kept: tuple[str, ...] = ()
        try:
            r = self.svc.confirm(rid, self._recipe_path(), ids)
            if targets:
                ps = self._app.project_service
                ps.link_recipe(self.link.kind, targets, r.recipe_id, r.recipe_hash)
                kept = tuple(getattr(ps, "last_end_time_kept", ()))
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        if rid in self._new_ids:
            self._new_ids.remove(rid)
        note = self.link_message(targets)
        if kept:
            note += f" 직접 정한 종료 시간은 그대로 두었습니다({', '.join(kept)})."
        self._overrides.clear()
        self.refresh()
        self.refresh_ids(select=rid)
        self._dirty = False
        self.refresh_stale()
        self._say(f"확정: {r.recipe_id}@{r.recipe_hash[:8]}(조건 {', '.join(c.case_id for c in r.conditions)}) · {note}",
                  "success")
        self.confirmed.emit(r.recipe_id, r.recipe_hash)
        return True

    def _say(self, text: str, tone: str) -> None:
        self._frame.say(text, tone)


__all__ = ["CONFIRM_COLUMNS", "NOT_READY", "TARGETS_TITLE", "RecipeConfirmList", "RecipeConfirmPanel",
           "confirm_service", "time_text"]
