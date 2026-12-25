"""재료 제안 창(단계 22 K2 §6.7): PKG 재료 표의 [재료 추천]이 연다. 재료 키마다 한 행.

칸: ☐ | 재료 키 | 층 이름 | 추천 분류(콤보) | 확신도 | 근거 | 바꿀 값 수 | 이 이름 기억. 선택한 행 아래 상세: 파라미터 |
지금 값 | 제안 값 | 출처 | 지금 탐색 범위 | 제안 탐색 범위(+ 지울 값·메모). 지금 범위가 사용자 지정이면 바뀐다는 메모.

- 기본 체크: 높음·보통 켬. 낮음은 끄고 분류 칸을 비운다 — 사람이 계열을 직접 골라야 체크할 수 있다. 이미 분류된 재료는
  "지정됨"·끔(값을 덮어쓰므로). 에이전트 제안 창(K5)도 같다 — 이미 분류된 재료의 행은 끔이고, 그 분류를 다른 계열로
  바꾸는 행은 확신도 칸에 "분류 변경"을 붙이며 사람이 켜면 단추 위에 확인 문구(바뀐 계열 카탈로그 한계가 더 넓으면 그
  파라미터)를 보인다.
- "이 이름 기억": 사람이 확인하는 규칙 행에서 적용할 수 있을 때만 켜고 끌 수 있다. 기본값은 높음이면서 정확 별칭(또는
  기억한 이름) 일치로 나온 1위 계열일 때만 켬(`MaterialProposal.remember_default`) — 앞부분·비슷한 이름·짧은 별칭·
  이름 없음·직접 고른 계열은 끔. 사람이 칸을 건드리지 않았으면 계열을 바꿀 때 새 기본값을 따르고, 건드렸으면 그대로
  둔다. 낮음은 계열을 고르기 전엔 끈 채 비활성, 가져온 PKG의 재료 키(.k 이름에서 옴)는 끈 채 잠근다("기억 안 함"),
  에이전트 제안 행에는 칸이 없다(K5). 켠 행은 재료 키(정규화)만 별칭으로 기억한다 — 층 이름·.k 이름은 기억하지
  않는다. 실제로 쓰는 때는 [PKG 저장](저장 안 하면 기억도 안 함).
- 한계 충돌: 사용자 절대 한계와 카탈로그 한계를 쪽별로 합친 유효 한계가 뒤집힌 파라미터(`MaterialProposal.held`)는
  값·범위를 제안하지 않고 상세 표에 "(제안 안 함)"·"한계 충돌"로 보이며 메모에 원인을 적는다.
- [적용](기본 단추): 체크한 행을 표의 편집 상태에 넣는다(창을 연 쪽이 `selected()`·`remember()`로 적용 계획을 만든다).
- 층 이름·근거의 별칭은 신뢰하지 않는 입력이라 일반 글(표 칸·PlainText 라벨)로만 보인다."""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QLabel, QPushButton,
                               QSplitter, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.knowledge.matching import evidence_text
from ap_pkg_matfit.domain.knowledge.plausibility import ROOM_TEMPERATURE_KO
from ap_pkg_matfit.domain.knowledge.proposal import CONFIDENCE_KO, ORIGIN_KO, MaterialProposal, changed_count
from ap_pkg_matfit.domain.search_bounds import SOURCE_KO
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.material_table import COLUMNS as PARAM_COLUMNS

COLUMNS = ("", "재료 이름", "층 이름", "추천 종류", "일치 정도", "근거", "바꿀 값 수", "이 이름 기억")
C_CHECK, C_MAT, C_LAYERS, C_FAMILY, C_CONF, C_EVIDENCE, C_COUNT, C_REMEMBER = range(len(COLUMNS))
DETAIL_COLUMNS = ("파라미터", "지금 값", "제안 값", "출처", "지금 탐색 범위", "제안 탐색 범위")
PICK_TEXT = "— 재료 종류를 고르세요 —"
CONF_FG = {"high": theme.SUCCESS, "medium": theme.WARNING, "low": theme.DANGER, "assigned": theme.TEXT_MUTED}
LOW_TIP = "일치 정도가 낮습니다: 추천 종류 칸에서 재료 종류를 직접 골라야 체크할 수 있습니다."
ASSIGNED_TIP = "이미 종류가 지정된 재료입니다. 체크하면 지금 값을 참고값표 값으로 덮어씁니다."
REMEMBER_TIP = ("켜면 [PKG 저장] 때 이 재료 이름을 이 재료 종류의 다른 이름으로 기억합니다(이 PC의 사용자 설정 폴더, knowledge/). "
                "층 이름·.k 이름은 기억하지 않습니다.")
REMEMBER_OFF_TIP = ("이름이 정확한 다른 이름으로 맞은 높음 행이 아니라(앞부분·비슷한 이름·짧은 다른 이름·직접 고름 등) 기본으로 "
                    "끕니다. 이 재료 이름이 이 재료 종류가 맞으면 켜세요.")
REMEMBER_PICK_TIP = "재료 종류를 고르면 이 이름을 기억할 수 있습니다."
HELD_VALUE = "(제안 안 함)"
HELD_ORIGIN = "탐색 범위가 한계와 맞지 않음"
REMEMBER_IMPORT_TIP = "가져온 모델(.k)의 재료 이름은 .k 이름에서 와서 기억하지 않습니다."
REPLACE_NOTE = "적용하면 지금 사용자 지정 탐색 범위를 바꿉니다: "
HEAD_TEXT = ("재료 이름·층 이름·입력한 값·적층 위치로 재료 종류와 초기값·탐색 범위를 제안합니다. 체크한 행을 [적용]하면 "
             "PKG 재료 표에 들어가고 [PKG 저장] 때 저장됩니다. 층 재료 모델은 바꾸지 않습니다.")
# 시편(테이프·압축) 재료 표에서 열 때: 층·적층 위치가 없고, 재료 이름과 표에 입력한 값(저장 전 값 포함)만 근거다
SPECIMEN_HEAD_TEXT = ("재료 이름과 재료 표에 입력한 값(저장 전 값도 씀 · 기울임 처음 값은 근거로 쓰지 않음)으로 재료 종류와 "
                      "초기값·탐색 범위를 제안합니다. 체크한 행을 [적용]하면 재료 표에 들어가고 [PKG 저장] 때 저장됩니다. 재료 "
                      "모델(탄성·탄소성 등)은 바꾸지 않습니다.")
# 시편 화면에서 PKG 말을 시편 말로(안내·말풍선·메모 글)
SPECIMEN_WORDS = (("층 이름·.k 이름은 기억하지 않습니다.", "재료 이름만 기억합니다."), ("층 모델 ", "재료 모델 "))

AGENT_TITLE = "AI 에이전트 재료 제안"
AGENT_HEAD_TEXT = ("AI 에이전트가 제안한 재료 종류·값입니다 — 사람 확인 필요. 지금 프로젝트·참고값표로 다시 검사한 제안만 "
                   "보입니다. 체크한 행을 [적용]하면 PKG 재료 표에 들어가고 [PKG 저장] 때 저장됩니다(지정한 쪽 'AI 에이전트'). "
                   "이미 종류가 지정된 재료는 기본으로 꺼 둡니다. 이름(다른 이름)은 기억하지 않습니다. [닫기]는 제안을 버립니다.")
RECLASS_TEXT = "재료 종류 바꾸기 제안"
RECLASS_TIP = ("AI 에이전트가 이미 정한 재료 종류를 다른 재료 종류로 바꾸자고 제안했습니다. 기본으로 꺼 둡니다 — 켜면 재료 종류와 값을 "
               "덮어씁니다(아래 확인 문구).")

_SCALE = {p: s for p, _h, s in PARAM_COLUMNS}
_HEAD = {p: h for p, h, _s in PARAM_COLUMNS}


def _num(param: str, v: float | None) -> str:
    return "-" if v is None else f"{float(v) * _SCALE.get(param, 1.0):g}"


def origin_text(origin: str, n_history: int = 0) -> str:
    """출처 칸: 이력 n건(중앙값)·사용자·팀·기본·에이전트·카탈로그."""
    if origin == "history":
        return f"과거 피팅 {n_history}건 중앙값"
    return ORIGIN_KO.get(origin, origin)


class MaterialProposeDialog(QDialog):
    """재료 제안 행 표 + 선택 행 상세. `propose_for(재료, family)`가 있으면 계열을 고를 때 값을 다시 만든다."""

    def __init__(self, proposals: Sequence[MaterialProposal], options: Sequence[tuple[str, str, str]],
                 current: Mapping[str, float] | None = None,
                 propose_for: Callable[[str, str], MaterialProposal] | None = None,
                 parent: QWidget | None = None, *,
                 current_bounds: Mapping[str, tuple[float, float, str]] | None = None,
                 agent: bool = False, skipped: Sequence[str] = (), save: str = "PKG 저장",
                 specimen: bool = False) -> None:
        """`current` = 지금 값(키 `재료.파라미터`), `current_bounds` = 지금 탐색 범위(키 → (하한, 상한, 출처
        auto|manual|model|limit)). `agent` = 에이전트 재료 제안 창(단계 22 K5 §9.4): 제목·안내가 다르고 "이 이름 기억"
        칸이 없다(사람이 계열을 바꾼 행도 기억하지 않음). `skipped` = 지금 상태로 다시 만들 수 없어 뺀 제안의 이유.
        `save` = 안내 글에 쓰는 저장 단추 이름(테이프 시편은 "시편 저장"). `specimen` = 테이프·압축 시편 재료 표에서 열었다:
        층·적층 위치 말 없이 시편 문장으로, 층 이름 칸은 숨긴다(시편 안쪽 이름이라 사람에게 뜻이 없다)."""
        super().__init__(parent)
        self._save = save
        self._specimen = bool(specimen)
        self._agent = bool(agent)
        self.setWindowTitle(AGENT_TITLE if self._agent else "재료 추천")
        self.resize(1040, 600)
        self.applied = False
        self._props: list[MaterialProposal] = list(proposals)
        self._options = list(options)
        self._labels = {fid: label for fid, label, _g in options}
        self._current = dict(current or {})
        self._current_bounds = dict(current_bounds or {})
        self._propose_for = propose_for
        self._combos: list[QComboBox] = []
        self._remember_touched: set[int] = set()        # 사람이 "이 이름 기억"을 직접 켜거나 끈 행
        self._syncing = False
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        self.head = QLabel(self._text(AGENT_HEAD_TEXT if self._agent else SPECIMEN_HEAD_TEXT if self._specimen
                                      else HEAD_TEXT))
        self.head.setWordWrap(True)
        self.skipped = QLabel("\n".join(f"뺀 제안 — {t}" for t in skipped))
        self.skipped.setWordWrap(True)
        self.skipped.setTextFormat(Qt.PlainText)
        theme.set_tone(self.skipped, "warning")
        self.skipped.setVisible(bool(skipped))
        self.temperature = QLabel(f"{ROOM_TEMPERATURE_KO} · 절대 한계는 바꾸지 않습니다(종류를 지정하면 참고값표의 물리 한계가 "
                                  "탐색 절대 한계 기본값이 됩니다).")
        theme.muted(self.temperature)
        self.table = theme.Table(list(COLUMNS), "제안할 재료가 없습니다.", max_widths={C_LAYERS: 220, C_EVIDENCE: 320})
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeaderItem(C_CHECK).setToolTip("체크한 행을 [적용]합니다.")
        self.table.horizontalHeaderItem(C_REMEMBER).setToolTip(self._text(REMEMBER_TIP))
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.detail_title = QLabel("")
        self.detail_title.setObjectName("cardTitle")
        self.detail_title.setTextFormat(Qt.PlainText)
        self.detail = theme.Table(list(DETAIL_COLUMNS), "제안 값이 없습니다(종류만 적용하거나 재료 종류를 고르세요).")
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setTextFormat(Qt.PlainText)
        theme.set_tone(self.notes, "warning")
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        bl.addWidget(self.detail_title)
        bl.addWidget(self.detail, 1)
        bl.addWidget(self.notes)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(bottom)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        # 분류 변경 행(에이전트 제안이 이미 정한 분류를 바꿈, K5 검증 수정)을 켜면 보이는 확인 문구
        self.confirm = QLabel("")
        self.confirm.setWordWrap(True)
        self.confirm.setTextFormat(Qt.PlainText)
        theme.set_tone(self.confirm, "danger")
        self.confirm.setVisible(False)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.apply_btn: QPushButton = self.buttons.button(QDialogButtonBox.Ok)
        self.apply_btn.setText("적용")
        self.apply_btn.setDefault(True)
        self.buttons.button(QDialogButtonBox.Cancel).setText("닫기")
        theme.set_role("primary", self.apply_btn)
        self.buttons.accepted.connect(self.apply)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.head)
        lay.addWidget(self.skipped)
        lay.addWidget(self.temperature)
        lay.addWidget(split, 1)
        lay.addWidget(self.confirm)
        lay.addWidget(self.buttons)
        self._fill()
        self.table.setColumnHidden(C_REMEMBER, self._agent)
        self.table.setColumnHidden(C_LAYERS, self._specimen)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._show_detail)
        if self._props:
            self.table.selectRow(0)
        self._show_detail()
        self._sync_apply()

    # ---- 채우기
    def _text(self, text: str) -> str:
        """안내 글의 저장 단추 이름을 지금 화면의 것으로, 시편 화면이면 층 말을 시편 말로(`SPECIMEN_WORDS`)."""
        if self._save != "PKG 저장":
            text = text.replace("PKG 재료 표", "재료 표")
            text = text.replace("PKG 저장", self._save)
        if self._specimen:
            for pkg_words, words in SPECIMEN_WORDS:
                text = text.replace(pkg_words, words)
        return text

    def _fill(self) -> None:
        self._syncing = True
        try:
            self.table.setRowCount(0)
            self._combos.clear()
            for r, p in enumerate(self._props):
                self.table.insertRow(r)
                for c in range(len(COLUMNS)):
                    it = QTableWidgetItem("")
                    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    self.table.setItem(r, c, it)
                box = self._combo(p)
                box.currentIndexChanged.connect(lambda _i, row=r: self._picked(row))
                self._combos.append(box)
                self.table.setCellWidget(r, C_FAMILY, box)
                self._fill_row(r, initial=True)
        finally:
            self._syncing = False

    def _combo(self, p: MaterialProposal) -> QComboBox:
        box = QComboBox()
        box.addItem(PICK_TEXT, "")
        model = box.model()

        def header(text: str) -> None:
            box.addItem(text, None)
            it = model.item(box.count() - 1) if isinstance(model, QStandardItemModel) else None
            if it is not None:
                it.setEnabled(False)

        cands = [c.family_id for c in p.candidates if c.family_id in self._labels]
        if cands:
            header("— 후보 —")
            for fid in cands:
                c = p.candidate(fid)
                box.addItem(f"  {self._labels[fid]}", fid)
                if c is not None:
                    box.setItemData(box.count() - 1, f"점수 {c.score:.2f} · {evidence_text(c)}", Qt.ToolTipRole)
        group = None
        for fid, label, glabel in self._options:
            if glabel != group:
                group = glabel
                header(f"— {glabel} —")
            box.addItem(f"  {label}", fid)
        i = box.findData(p.family_id) if p.family_id else 0
        box.setCurrentIndex(max(i, 0))
        box.setToolTip("재료 종류를 고르면 그 재료 종류 참고값표 값으로 제안을 다시 만듭니다.")
        return box

    def _fill_row(self, r: int, *, initial: bool = False) -> None:
        p = self._props[r]
        was = self._syncing
        self._syncing = True
        try:
            check = self.table.item(r, C_CHECK)
            flags = Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
            if p.applicable:
                flags |= Qt.ItemIsEnabled
            check.setFlags(flags)
            if initial:
                on = p.applicable and p.confidence in ("high", "medium")
                check.setCheckState(Qt.Checked if on else Qt.Unchecked)
            elif not p.applicable:
                check.setCheckState(Qt.Unchecked)
            check.setToolTip(LOW_TIP if not p.applicable else RECLASS_TIP if p.reclassify else
                             (ASSIGNED_TIP if p.confidence == "assigned" else ""))
            self.table.item(r, C_MAT).setText(p.material)
            layers = ", ".join(p.layer_names)
            self.table.item(r, C_LAYERS).setText(layers or "-")
            self.table.item(r, C_LAYERS).setToolTip(layers)
            conf = self.table.item(r, C_CONF)
            conf.setText(CONFIDENCE_KO.get(p.confidence, p.confidence) + (" · 직접 고름" if p.chosen else "")
                         + (f" · {RECLASS_TEXT}" if p.reclassify else ""))
            conf.setForeground(QBrush(QColor(theme.DANGER if p.reclassify else
                                             CONF_FG.get(p.confidence, theme.TEXT))))
            conf.setToolTip(LOW_TIP if p.confidence == "low" else RECLASS_TIP if p.reclassify else "")
            ev = self.table.item(r, C_EVIDENCE)
            ev.setText(p.evidence())
            ev.setToolTip(ev.text())
            cnt = self.table.item(r, C_COUNT)
            if p.raw_card:
                cnt.setText("종류만(원본 그대로 넣는 카드)")
            elif not p.family_id:
                cnt.setText("-")
            else:
                n = changed_count(p, self._material_values(p.material))
                cnt.setText(f"{n}" + (f" · 범위 {len(p.bounds)}" if p.bounds else "")
                            + (f" · {HELD_ORIGIN} {len(p.held)}" if p.held else ""))
            cnt.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            rem = self.table.item(r, C_REMEMBER)
            if self._agent:                         # 에이전트 제안 창(K5): 어느 행도 이름을 기억하지 않는다
                rem.setFlags(Qt.ItemIsSelectable)
                rem.setData(Qt.CheckStateRole, None)
                rem.setText("")
                rem.setToolTip("")
            elif p.rememberable:                      # 사람이 확인하는 행(낮음은 고른 뒤): 기본값은 높음·정확 일치만 켬
                rem.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                if initial or r not in self._remember_touched:
                    rem.setCheckState(Qt.Checked if p.remember_default else Qt.Unchecked)
                rem.setText("기억")
                rem.setToolTip(self._text(REMEMBER_TIP if p.remember_default else
                                          REMEMBER_TIP + "\n" + REMEMBER_OFF_TIP))
                rem.setForeground(QBrush(QColor(theme.TEXT)))
            elif p.source == "rules":               # 가져온 모델 재료 키(.k 이름)·계열을 고르기 전 낮음 행: 끈 채 잠금
                rem.setFlags(Qt.ItemIsSelectable)
                rem.setCheckState(Qt.Unchecked)
                rem.setText("기억 안 함" if p.imported else "기억")
                rem.setToolTip(REMEMBER_IMPORT_TIP if p.imported else REMEMBER_PICK_TIP)
                rem.setForeground(QBrush(QColor(theme.TEXT_MUTED)))
            else:                                   # 에이전트 제안 행(K5): 칸 없음
                rem.setFlags(Qt.ItemIsSelectable)
                rem.setData(Qt.CheckStateRole, None)
                rem.setText("")
                rem.setToolTip("")
        finally:
            self._syncing = was

    def _material_values(self, material: str) -> dict[str, float]:
        prefix = f"{material}."
        return {k[len(prefix):]: v for k, v in self._current.items() if k.startswith(prefix)}

    # ---- 동작
    def _picked(self, r: int) -> None:
        if self._syncing:
            return
        fid = self._combos[r].currentData()
        if fid is None:
            return
        p = self._props[r]
        if fid == p.family_id:
            return
        if self._propose_for is not None:
            try:
                new = self._propose_for(p.material, str(fid))
            except Exception as e:  # noqa: BLE001 - 고르기 실패: 이전 제안 유지
                self.notes.setText(f"{p.material}: {e}")
                self._syncing = True
                self._combos[r].setCurrentIndex(max(self._combos[r].findData(p.family_id), 0))
                self._syncing = False
                return
        else:
            new = replace(p, family_id=str(fid), chosen=bool(fid), values=(), bounds=(), clears=())
        self._props[r] = new
        self._fill_row(r)
        self.table.item(r, C_CHECK).setCheckState(Qt.Checked if new.applicable else Qt.Unchecked)
        if self.table.currentRow() == r:
            self._show_detail()
        self._sync_apply()

    def _item_changed(self, it: QTableWidgetItem) -> None:
        if self._syncing:
            return
        if it.column() == C_REMEMBER and self._props[it.row()].rememberable:
            self._remember_touched.add(it.row())
        if it.column() == C_CHECK:
            p = self._props[it.row()]
            if it.checkState() == Qt.Checked and not p.applicable:     # low: 계열을 고르기 전엔 체크 불가
                self._syncing = True
                it.setCheckState(Qt.Unchecked)
                self._syncing = False
            self._sync_apply()

    def _sync_apply(self) -> None:
        sel = self.selected()
        n = len(sel)
        self.apply_btn.setEnabled(n > 0)
        self.apply_btn.setText(f"적용({n})" if n else "적용")
        # 분류 변경 행을 켰으면 확인 문구(바뀐 계열 한계가 더 넓으면 그 사실)를 단추 위에 보인다
        texts = [f"{p.material}: {p.confirm}" for p in sel if p.reclassify and p.confirm]
        self.confirm.setText("\n".join(texts))
        self.confirm.setVisible(bool(texts))

    def _show_detail(self) -> None:
        r = self.table.currentRow()
        self.detail.setRowCount(0)
        if not (0 <= r < len(self._props)):
            self.detail_title.setText("")
            self.notes.setText("")
            return
        p = self._props[r]
        fam = self._labels.get(p.family_id, p.family_id) if p.family_id else "재료 종류를 고르지 않음"
        hint = ""
        if p.mode_hint:
            hint = f" · 권장 모델 {p.mode_hint}/{p.hardening}"
        self.detail_title.setText(f"{p.material} → {fam}{hint}")
        cur = self._material_values(p.material)
        bounds = {b.param: b for b in p.bounds}
        rows: list[tuple[str, ...]] = []
        replaced: list[str] = []
        for v in p.values:
            b = bounds.get(v.param)
            rng = f"{_num(v.param, b.lower)} ~ {_num(v.param, b.upper)} ({ORIGIN_KO.get(b.origin, b.origin)})" \
                if b is not None else "-"
            now = self._current_bounds.get(f"{p.material}.{v.param}")
            now_txt = "-" if now is None else \
                f"{_num(v.param, now[0])} ~ {_num(v.param, now[1])} ({SOURCE_KO.get(now[2], now[2])})"
            if (b is not None and now is not None and now[2] == "manual" and not p.raw_card
                    and (b.origin == "auto" or (b.lower, b.upper) != (now[0], now[1]))):
                replaced.append(_HEAD.get(v.param, v.param))
            rows.append((_HEAD.get(v.param, v.param), _num(v.param, cur.get(v.param)), _num(v.param, v.value),
                         origin_text(v.origin, v.n_history), now_txt, rng))
        for c in p.clears:
            rows.append((_HEAD.get(c, c), _num(c, cur.get(c)), "(지움)", "다른 경화 형식", "-", "-"))
        for h in p.held:                    # 유효 한계가 뒤집혀 제안하지 않음(지금 값 유지, 원인은 메모)
            now = self._current_bounds.get(f"{p.material}.{h}")
            now_txt = "-" if now is None else \
                f"{_num(h, now[0])} ~ {_num(h, now[1])} ({SOURCE_KO.get(now[2], now[2])})"
            rows.append((_HEAD.get(h, h), _num(h, cur.get(h)), HELD_VALUE, HELD_ORIGIN, now_txt, "-"))
        for i, row in enumerate(rows):
            self.detail.insertRow(i)
            for c, text in enumerate(row):
                it = QTableWidgetItem(text)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                if c in (1, 2):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if row[3] == HELD_ORIGIN and c in (2, 3):
                    it.setForeground(QBrush(QColor(theme.WARNING)))
                self.detail.setItem(i, c, it)
        notes = list(p.notes)
        if replaced:
            notes.insert(0, REPLACE_NOTE + ", ".join(replaced))
        if p.note:
            notes.append(f"AI 에이전트 메모: {p.note}" if p.source == "agent" else p.note)
        if p.confidence == "low" and not p.family_id:
            notes.insert(0, LOW_TIP)
        self.notes.setText(self._text("\n".join(notes)))
        self.notes.setVisible(bool(notes))

    def apply(self) -> None:
        """[적용]: 체크한 행이 있으면 창을 닫는다(`applied` = True)."""
        if not self.selected():
            return
        self.applied = True
        self.accept()

    # ---- 결과·시험용
    def proposals(self) -> list[MaterialProposal]:
        return list(self._props)

    def selected(self) -> list[MaterialProposal]:
        """체크한(적용할 수 있는) 행의 제안."""
        return [p for r, p in enumerate(self._props)
                if p.applicable and self.table.item(r, C_CHECK).checkState() == Qt.Checked]

    def remember(self) -> set[str]:
        """"이 이름 기억"을 켠 체크 행의 재료 키(기억할 수 있는 규칙 행만 — 가져온 PKG 재료 키·고르기 전 낮음 아님)."""
        out: set[str] = set()
        if self._agent:
            return out
        for p in self.selected():
            if p.rememberable and self.can_remember(p.material) and self.remember_checked(p.material):
                out.add(p.material)
        return out

    def materials(self) -> list[str]:
        return [p.material for p in self._props]

    def row_of(self, material: str) -> int:
        return next(i for i, p in enumerate(self._props) if p.material == material)

    def proposal(self, material: str) -> MaterialProposal:
        return self._props[self.row_of(material)]

    def is_checked(self, material: str) -> bool:
        return self.table.item(self.row_of(material), C_CHECK).checkState() == Qt.Checked

    def can_check(self, material: str) -> bool:
        return bool(self.table.item(self.row_of(material), C_CHECK).flags() & Qt.ItemIsEnabled)

    def set_checked(self, material: str, on: bool) -> None:
        self.table.item(self.row_of(material), C_CHECK).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def family_choice(self, material: str) -> str:
        return str(self._combos[self.row_of(material)].currentData() or "")

    def pick(self, material: str, family_id: str) -> None:
        """추천 분류 칸에서 계열을 고른다("" = 고르지 않음)."""
        box = self._combos[self.row_of(material)]
        box.setCurrentIndex(box.findData(family_id))

    def has_remember(self, material: str) -> bool:
        """"이 이름 기억" 칸에 체크 상자가 보인다(잠겼어도)."""
        return self.table.item(self.row_of(material), C_REMEMBER).data(Qt.CheckStateRole) is not None

    def can_remember(self, material: str) -> bool:
        """"이 이름 기억"을 켜고 끌 수 있다."""
        flags = self.table.item(self.row_of(material), C_REMEMBER).flags()
        return bool(flags & Qt.ItemIsUserCheckable and flags & Qt.ItemIsEnabled)

    def remember_checked(self, material: str) -> bool:
        it = self.table.item(self.row_of(material), C_REMEMBER)
        return self.has_remember(material) and it.checkState() == Qt.Checked

    def set_remember(self, material: str, on: bool) -> None:
        self.table.item(self.row_of(material), C_REMEMBER).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def cell_text(self, material: str, column: int) -> str:
        return self.table.item(self.row_of(material), column).text()

    def select(self, material: str) -> None:
        self.table.selectRow(self.row_of(material))
        self._show_detail()

    def detail_texts(self) -> list[str]:
        return [" | ".join(self.detail.item(r, c).text() for c in range(self.detail.columnCount()))
                for r in range(self.detail.rowCount())]


__all__ = ["MaterialProposeDialog", "COLUMNS", "AGENT_TITLE", "RECLASS_TEXT", "SPECIMEN_HEAD_TEXT", "origin_text"]
