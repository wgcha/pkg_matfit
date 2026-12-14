"""PKG·지그 모델 탭의 편집 위젯: 패키지 치수·층 표, 시험 종류별 지그 치수·충격체·케이스 하중 조건.

화면 값을 DTO(`PackageSpec`, 지그 덮어쓰기 dict, `ImpactorSpec`, `CaseSpec.load`)로 모아 서비스에 넘긴다.
값 검사는 서비스(`update_package`·`set_jig_overrides`·`set_impactor`·`update_case`)가 한다.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import MAX_LAYERS, Layer, PackageSpec
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH

MODE_LABELS = {"auto": "자동", "elastic": "탄성 MAT_001", "plastic": "탄소성 MAT_024",
               "plastic_erosion": "탄소성+EROSION"}
IMPACTOR_LABELS = {"rigid": "강체", "steel": "Steel", "aluminum": "Al", "urethane": "Urethane", "custom": "사용자"}
DEFAULT_TEXT = "기본(프로필)"
JIG_MATERIAL_LABELS = {"steel": "Steel(탄성)", "aluminum": "Al(탄성)", "rigid": "강체"}


def jig_groups(owns: Callable[[str], bool] | None = None) -> dict[str, tuple[str, tuple[tuple[str, str], ...]]]:
    """공용 지그 편집기 묶음: 시험 ID → (제목, 지그 덮어쓰기 키와 라벨). 시험 종류 설명서(TestKind)의
    `input_panel == "jig"`이고 지그 칸이 있는 시험만(CHIT 지그·팁 치수는 시험 레시피가 소유).
    `owns`를 주면 그 편집기가 가진 시험만(2단계 시험 탭마다 편집기 하나)."""
    return {k.test_id: (k.jig_title, k.jig_fields) for k in TEST_KINDS.all()
            if k.input_panel == "jig" and k.jig_fields and (owns is None or owns(k.test_id))}


def kind_of(test_id: str) -> str:
    """케이스가 속한 공용 지그 편집기 묶음 키(시험 ID), 없으면 ""."""
    return test_id if test_id in jig_groups() else ""


_ZERO = "지그 값 0은 프로필 기본값"
JIG_ZERO_HINT = f"{_ZERO}입니다."


def jig_default_hint(groups: Mapping[str, tuple[str, tuple[tuple[str, str], ...]]],
                     defaults: Callable[[str], Mapping[str, float]] | None) -> str:
    """'0 = 프로필 기본값' 안내: 묶음(시험)마다 기본 지그 프로필 값(시험 종류 설명서·플러그인 프로필에서)을 붙인다.
    값을 모르면 일반 문구만(다른 시험에 굽힘 값을 보이지 않는다)."""
    parts: list[str] = []
    for test_id, (title, fields) in groups.items():
        try:
            vals = dict(defaults(test_id)) if defaults is not None else {}
        except Exception:  # noqa: BLE001 - 안내는 보조 표시
            vals = {}
        items = []
        for key, label in fields:
            if key not in vals:
                continue
            name, _, unit = label.partition(" [")
            items.append(f"{name} {vals[key]:g}" + (f" {unit.rstrip(']')}" if unit else ""))
        if items:
            parts.append((f"{title}: " if len(groups) > 1 else "") + " · ".join(items))
    return f"{_ZERO}({' / '.join(parts)})입니다." if parts else JIG_ZERO_HINT


def _uses_jig_editor(test_id: str) -> bool:
    """케이스 지그·하중을 공용 지그·하중 편집기가 보이는가(전용 패널이 가진 시험은 제외)."""
    return TEST_KINDS.input_panel(test_id) == "jig"


UNIT_MM = " [mm]"


def unit_title(title: str, labels: Any) -> tuple[str, list[str]]:
    """묶음 제목에 단위를 한 번만: 칸 라벨이 모두 ' [mm]'로 끝나면 제목 뒤로 옮긴다(두 시험 같은 칸 모양)."""
    labels = list(labels)
    if labels and all(lab.endswith(UNIT_MM) for lab in labels):
        return title + UNIT_MM, [lab[: -len(UNIT_MM)] for lab in labels]
    return title, labels


def _dspin(lo: float, hi: float, decimals: int = 3, special: str | None = None) -> QDoubleSpinBox:
    sp = QDoubleSpinBox()
    sp.setRange(lo, hi)
    sp.setDecimals(decimals)
    sp.setKeyboardTracking(False)
    if special:
        sp.setSpecialValueText(special)
    return sp


class PackageEditor(QWidget):
    """패키지 길이·폭과 층 표(1~10행: 이름·두께·재료 키·재료 모델)."""

    layers_changed = Signal()        # 재료 키·재료 모델·층 수가 바뀜(재료 물성 표 갱신용)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.package_id = ""
        self.package_label = QLabel("-")
        self.package_label.setObjectName("cardTitle")
        self.length_spin = _dspin(0.1, 1000.0)
        self.width_spin = _dspin(0.1, 1000.0)
        self.layers_spin = QSpinBox()
        self.layers_spin.setRange(1, MAX_LAYERS)
        for sp in (self.length_spin, self.width_spin, self.layers_spin):
            sp.setMaximumWidth(180)
        self.total_label = QLabel("")
        theme.muted(self.total_label)
        self.table = theme.Table(["층", "이름", "두께 [mm]", "재료 키", "재료 모델"], "층이 없습니다.")
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(32)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(6)
        form.addRow("패키지", self.package_label)
        form.addRow("길이 [mm]", self.length_spin)
        form.addRow("폭 [mm]", self.width_spin)
        form.addRow("층 수 (1~10)", self.layers_spin)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(form)
        hint = QLabel("재료 모델: 자동은 재료 계수로 결정, 탄성은 *MAT_001, 탄소성은 *MAT_024, "
                      "탄소성+EROSION은 *MAT_024 + *MAT_ADD_EROSION. 같은 재료 키의 층은 같은 모델이어야 합니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        self.up_btn = QPushButton("▲ 위로")
        self.down_btn = QPushButton("▼ 아래로")
        for b in (self.up_btn, self.down_btn):
            b.setToolTip("고른 층을 표에서 한 칸 옮깁니다(층 1 = PCB에 붙는 맨 아래 층). 순서가 바뀌면 형상이 바뀌어 저장 뒤 시험 레시피를 "
                         "다시 확정해야 합니다.")
        self.up_btn.clicked.connect(lambda: self.move_layer(self.table.currentRow(), -1))
        self.down_btn.clicked.connect(lambda: self.move_layer(self.table.currentRow(), +1))
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("층 순서"))
        mrow.addWidget(self.up_btn)
        mrow.addWidget(self.down_btn)
        mrow.addStretch(1)
        lay.addLayout(mrow)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.total_label)
        lay.addWidget(hint)
        self.layers_spin.valueChanged.connect(self.set_layer_count)
        self.table.itemChanged.connect(lambda _i: self._update_total())
        self.table.itemChanged.connect(lambda it: self.layers_changed.emit() if it.column() == 3 else None)

    def load(self, pkg: PackageSpec | None) -> None:
        if pkg is None:
            return
        self.package_id = pkg.package_id
        self.package_label.setText(pkg.package_id)
        self.length_spin.setValue(pkg.length_mm)
        self.width_spin.setValue(pkg.width_mm)
        self.table.setRowCount(0)
        for la in pkg.layers:
            self._append(la)
        self.layers_spin.blockSignals(True)
        self.layers_spin.setValue(len(pkg.layers))
        self.layers_spin.blockSignals(False)
        self._update_total()
        self.layers_changed.emit()

    def _append(self, la: Layer) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        no = QTableWidgetItem(str(r + 1))
        no.setFlags(no.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(r, 0, no)
        self.table.setItem(r, 1, QTableWidgetItem(la.name))
        self.table.setItem(r, 2, QTableWidgetItem(f"{la.thickness_mm:g}"))
        self.table.setItem(r, 3, QTableWidgetItem(la.material))
        mode = QComboBox()
        for k, v in MODE_LABELS.items():
            mode.addItem(v, k)
        mode.setCurrentIndex(max(0, mode.findData(la.material_model)))
        mode.currentIndexChanged.connect(lambda _i: self.layers_changed.emit())
        self.table.setCellWidget(r, 4, mode)
        self.table.setRowHeight(r, 32)

    def set_layer_count(self, n: int) -> None:
        n = max(1, min(MAX_LAYERS, int(n)))
        while self.table.rowCount() > n:
            self.table.removeRow(self.table.rowCount() - 1)
        while self.table.rowCount() < n:
            last = self.layers()[-1] if self.table.rowCount() else Layer("layer1", 0.1, "emc")
            k = self.table.rowCount() + 1
            self._append(Layer(f"layer{k}", last.thickness_mm, last.material, True, last.material_model))
        if self.layers_spin.value() != n:
            self.layers_spin.blockSignals(True)
            self.layers_spin.setValue(n)
            self.layers_spin.blockSignals(False)
        self._update_total()
        self.layers_changed.emit()

    def move_layer(self, row: int, delta: int) -> bool:
        """층 `row`를 `delta`(-1 = 표에서 위, +1 = 아래)만큼 옮긴다. 이름·두께·재료·모델이 함께 옮겨진다."""
        layers = self.layers()
        dst = row + delta
        if not (0 <= row < len(layers) and 0 <= dst < len(layers)):
            return False
        layers[row], layers[dst] = layers[dst], layers[row]
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            for la in layers:
                self._append(la)
        finally:
            self.table.blockSignals(False)
        self.table.setCurrentCell(dst, 1)
        self._update_total()
        self.layers_changed.emit()
        return True

    def set_mode(self, row: int, mode: str) -> None:
        combo = self.table.cellWidget(row, 4)
        combo.setCurrentIndex(combo.findData(mode))

    def set_cell(self, row: int, col: int, text: str) -> None:
        self.table.item(row, col).setText(text)

    def layers(self) -> list[Layer]:
        out = []
        for r in range(self.table.rowCount()):
            def cell(c: int) -> str:
                it = self.table.item(r, c)
                return it.text().strip() if it is not None else ""
            try:
                th = float(cell(2))
            except ValueError:
                th = float("nan")
            combo = self.table.cellWidget(r, 4)
            out.append(Layer(cell(1), th, cell(3), True, str(combo.currentData()) if combo else "auto"))
        return out

    def material_rows(self) -> list[tuple[str, str]]:
        """(재료 키, 재료 모델) 처음 나온 순서, 중복 없음."""
        out: dict[str, str] = {}
        for la in self.layers():
            if la.material and la.material not in out:
                out[la.material] = la.material_model
        return list(out.items())

    def package(self) -> PackageSpec:
        return PackageSpec(self.package_id, float(self.length_spin.value()), float(self.width_spin.value()),
                           tuple(self.layers()))

    def _update_total(self) -> None:
        try:
            t = sum(la.thickness_mm for la in self.layers())
            self.total_label.setText(f"총 두께 {t:g} mm · 층 {self.table.rowCount()}개")
        except Exception:  # noqa: BLE001 - 표시 보조
            self.total_label.setText("")


class CaseLoadTable(QWidget):
    """케이스별 하중 조건 표(속도·질량·종료 시간 편집). `keep`으로 보일 케이스를 고른다.

    종료 시간은 기본이 자동(시험 데이터 끝점으로 계산)이고, 값을 넣으면 그 값으로 고정한다(`end_time_manual`:
    데이터 등록·하중 저장·시험 레시피 연결 때 다시 계산하지 않음). 칸을 비우면 자동으로 돌아간다."""
    edited = Signal()
    END_TIP_AUTO = "자동: 시험 데이터 끝점으로 계산합니다. 값을 넣으면 그 값으로 고정합니다."
    END_TIP_MANUAL = "직접 정한 값(데이터 등록·레시피 연결 때 다시 계산하지 않음). 칸을 비우면 자동으로 돌아갑니다."

    def __init__(self, keep: Callable[[Any], bool] = lambda _c: True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._keep = keep
        self._loading = False
        self.cases: list[Any] = []
        self._shown_end: list[str] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.table = theme.Table(["케이스", "시험", "속도 [mm/s]", "질량 [ton]", "종료 시간 [s]"], "케이스가 없습니다.")
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        hint = QLabel("속도·질량은 케이스별 하중 조건입니다(시험 레시피와 무관, 재확정 불필요). 종료 시간은 시험 데이터가 "
                      "있으면 저장할 때 끝점으로 다시 계산합니다(굽힘 δ_end / v, 충격 시험 시간폭 + gap / v0). "
                      "종료 시간에 값을 넣으면 그 값으로 고정하고, 비우면 자동으로 돌아갑니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        lay.addWidget(self.table, 1)
        lay.addWidget(hint)
        self.table.itemChanged.connect(self._item_changed)

    def _item_changed(self, *_a: object) -> None:
        if not self._loading:
            self.edited.emit()

    def load(self, cases) -> None:  # noqa: ANN001
        self._loading = True
        try:
            self.cases = [c for c in cases if self._keep(c)]
            self._shown_end = []
            t = self.table
            t.setRowCount(len(self.cases))
            for r, c in enumerate(self.cases):
                ld = dict(c.load)
                end = f"{ld.get('end_time', 0.0):.4g}"
                self._shown_end.append(end)
                vals = (c.case_id, c.test_id, f"{ld['velocity']:g}" if "velocity" in ld else "",
                        f"{ld['mass']:g}" if "mass" in ld else "", end)
                for col, v in enumerate(vals):
                    it = QTableWidgetItem(v)
                    if col in (0, 1) or (col == 3 and "mass" not in ld):
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    if col == 4:
                        manual = bool(getattr(c, "end_time_manual", False))
                        it.setToolTip(self.END_TIP_MANUAL if manual else self.END_TIP_AUTO)
                        font = it.font()
                        font.setBold(manual)
                        it.setFont(font)
                    t.setItem(r, col, it)
        finally:
            self._loading = False

    def sync_cases(self, cases) -> None:  # noqa: ANN001
        """케이스 목록만 다시 맞춘다(조건 삭제 뒤 등). 남은 케이스에 입력해 둔 속도·질량·종료 시간 글자는 그대로 둔다."""
        typed: dict[str, dict[int, str]] = {}
        for r, c in enumerate(self.cases):
            for col in (2, 3, 4):
                it = self.table.item(r, col)
                if it is not None:
                    typed.setdefault(c.case_id, {})[col] = it.text()
        self.load(cases)
        self._loading = True
        try:
            for r, c in enumerate(self.cases):
                for col, text in typed.get(c.case_id, {}).items():
                    it = self.table.item(r, col)
                    if it is not None and it.text() != text and it.flags() & Qt.ItemIsEditable:
                        it.setText(text)
        finally:
            self._loading = False

    def mark_cell(self, case_id: str, key: str, tooltip: str, color: str | None = None) -> None:
        """칸에 안내(툴팁·글자색)를 단다. 편집 신호는 내지 않는다."""
        col = {"velocity": 2, "mass": 3, "end_time": 4}[key]
        self._loading = True
        try:
            for r, c in enumerate(self.cases):
                it = self.table.item(r, col)
                if c.case_id == case_id and it is not None:
                    it.setToolTip(tooltip)
                    if color:
                        it.setForeground(QColor(color))
        finally:
            self._loading = False

    def set_cell(self, case_id: str, key: str, text: str) -> None:
        col = {"velocity": 2, "mass": 3, "end_time": 4}[key]
        for r, c in enumerate(self.cases):
            if c.case_id == case_id:
                self.table.item(r, col).setText(text)

    def changed_cases(self) -> list[Any]:
        """표에서 속도·질량·종료 시간을 바꾼 케이스(새 CaseSpec). 종료 시간을 넣으면 `end_time_manual`=True,
        비우면 False(자동)."""
        out = []
        for r, c in enumerate(self.cases):
            ld = dict(c.load)
            new = dict(ld)
            for col, key in ((2, "velocity"), (3, "mass")):
                it = self.table.item(r, col)
                if it is None or (key not in ld and col == 3):
                    continue
                try:
                    new[key] = float(it.text())
                except ValueError:
                    new[key] = float("nan")
            was = bool(getattr(c, "end_time_manual", False))
            manual = was
            it = self.table.item(r, 4)
            text = it.text().strip() if it is not None else ""
            if it is not None and r < len(self._shown_end) and text != self._shown_end[r]:
                if not text:
                    manual = False
                else:
                    manual = True
                    try:
                        new["end_time"] = float(text)
                    except ValueError:
                        new["end_time"] = float("nan")
            if new != ld or manual != was:
                out.append(replace(c, load=tuple(sorted(new.items())), end_time_manual=manual))
        return out

    def apply(self, service) -> list[str]:  # noqa: ANN001 - ProjectService
        """바뀐 하중만 저장(저장된 최신 케이스 기준). 종료 시간이 자동이고 시험 데이터가 있으면 다시 계산한다."""
        done: list[str] = []
        for c in self.changed_cases():
            ld = dict(c.load)
            if not ld.get("velocity", 0.0) > 0 or ("mass" in ld and not ld["mass"] > 0):
                raise MatfitError(ErrorCode.INVALID_INPUT, f"{c.case_id}: 속도·질량은 0보다 큰 숫자여야 합니다.")
            manual = bool(c.end_time_manual)
            if manual and not ld.get("end_time", 0.0) > 0:
                raise MatfitError(ErrorCode.INVALID_INPUT,
                                  f"{c.case_id}: 종료 시간은 0보다 큰 숫자여야 합니다(비우면 자동).")
            fresh = service.load().case(c.case_id)
            if fresh is None:
                continue                  # 그사이 지운 케이스: 저장할 곳이 없다
            load = dict(fresh.load)       # 표에서 고친 칸만 덮는다(그사이 다시 계산된 종료 시간 등은 유지)
            load.update({k: ld[k] for k in ("velocity", "mass") if k in ld})
            if manual:
                load["end_time"] = ld["end_time"]
            service.update_case(replace(fresh, load=tuple(sorted(load.items())), end_time_manual=manual))
            note = f"{c.case_id} 하중"
            if manual:
                note += "(종료 시간 직접)"
            elif fresh.dataset_id:
                try:
                    service.apply_auto_end_time(c.case_id)
                    note += "(종료 시간 재계산)"
                except MatfitError:
                    pass                  # 레시피 미연결 등: 종료 시간은 그대로
            done.append(note)
        return done


class JigEditor(QWidget):
    """시험 종류별 지그 치수(덮어쓰기, 0 = 프로필 기본), 충격체 재질, 케이스별 하중 조건(속도·질량).
    묶음·칸은 시험 종류 설명서(TestKind.jig_title·jig_fields)에서 만든다. 지그 재질 칸은 `elastic_jig`,
    충격체 칸은 `impactor`인 첫 시험 묶음에 둔다. `owns`(시험 ID → bool)는 이 편집기가 가진 시험(기본 = 공용
    편집기 시험 전부). 하중 표(`loads`)는 이 위젯 밖 '케이스별 하중' 탭에 놓는다(공통 틀)."""
    edited = Signal()                # 사용자가 칸을 고침(load 중에는 내지 않음)

    def __init__(self, parent: QWidget | None = None, owns: Callable[[str], bool] | None = None,
                 defaults: Callable[[str], Mapping[str, float]] | None = None) -> None:
        super().__init__(parent)
        self._owns = owns or _uses_jig_editor
        self._defaults = defaults            # 시험 ID → 프로필 기본값(예: ProjectService.jig_defaults)
        self._loading = False
        self._touched: set[str] = set()  # load 뒤 고친 지그 종류(하중 표 편집은 넣지 않는다)
        self.cases: list[Any] = []
        self.spins: dict[str, dict[str, QDoubleSpinBox]] = {}
        self.groups: dict[str, QGroupBox] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.jig_groups = jig_groups(self._owns)
        self.support_mat_combo = QComboBox()
        self.punch_mat_combo = QComboBox()
        for cb in (self.support_mat_combo, self.punch_mat_combo):
            for k, v in JIG_MATERIAL_LABELS.items():
                cb.addItem(v, k)
        self.impactor_combo = QComboBox()
        for k, v in IMPACTOR_LABELS.items():
            self.impactor_combo.addItem(v, k)
        self.e_spin = _dspin(0.0, 1.0e7, 1, "프리셋")
        self.nu_spin = _dspin(0.0, 0.499, 3, "프리셋")
        self.hourglass_check = QCheckBox("아워글래스(Hourglass) 제어(비우면 Urethane만)")
        self.hourglass_check.setTristate(True)
        self.hourglass_check.setCheckState(Qt.PartiallyChecked)
        self._material_group = self._first_group("elastic_jig")
        self._impactor_group = self._first_group("impactor")
        top = QHBoxLayout()
        top.setSpacing(8)
        for kind, (title, keys) in self.jig_groups.items():
            gtitle, labels = unit_title(title, [lab for _k, lab in keys])
            box = QGroupBox(gtitle)
            form = QFormLayout(box)
            form.setVerticalSpacing(4)
            form.setHorizontalSpacing(8)
            self.spins[kind] = {}
            for (key, _lab), lab in zip(keys, labels):
                sp = _dspin(0.0, 1000.0, 3, DEFAULT_TEXT)
                sp.setFixedWidth(FIELD_WIDTH)
                self.spins[kind][key] = sp
                form.addRow(lab, sp)
            if kind == self._material_group:
                form.addRow("받침 재질", self.support_mat_combo)
                form.addRow("압자 재질", self.punch_mat_combo)
            if kind == self._impactor_group:
                form.addRow("충격체 재질", self.impactor_combo)
                form.addRow("E [MPa]", self.e_spin)
                form.addRow("ν", self.nu_spin)
                form.addRow(self.hourglass_check)
            self.groups[kind] = box
            top.addWidget(box, 1)
        for sp in (self.e_spin, self.nu_spin):
            sp.setFixedWidth(FIELD_WIDTH)
        lay.addLayout(top)
        # 하중 표: 이 편집기 시험의 케이스만(전용 패널 시험(CHIT)의 하중은 그 패널이 소유). 놓는 자리는 패널이 정한다.
        self.loads = CaseLoadTable(lambda c: self._owns(c.test_id))
        self.load_table = self.loads.table
        self.hint = QLabel(jig_default_hint(self.jig_groups, self._defaults))
        self.hint.setWordWrap(True)
        theme.muted(self.hint)
        lay.addWidget(self.hint)
        lay.addStretch(1)
        def emit(kind: str) -> Callable[..., None]:
            return lambda *_a: self._emit_edited(kind)
        for kind, group in self.spins.items():
            for sp in group.values():
                sp.valueChanged.connect(emit(kind))
        for cb in (self.support_mat_combo, self.punch_mat_combo):
            cb.currentIndexChanged.connect(emit(self._material_group))
        self.impactor_combo.currentIndexChanged.connect(emit(self._impactor_group))
        for sp in (self.e_spin, self.nu_spin):
            sp.valueChanged.connect(emit(self._impactor_group))
        self.hourglass_check.stateChanged.connect(emit(self._impactor_group))
        self.loads.edited.connect(emit(""))

    def _first_group(self, flag: str) -> str:
        return next((tid for tid in self.jig_groups if getattr(TEST_KINDS.get(tid), flag, False)), "")

    def _emit_edited(self, kind: str = "") -> None:
        if not self._loading:
            if kind:
                self._touched.add(kind)
            self.edited.emit()

    @property
    def jig_touched(self) -> bool:
        """load 뒤 지그 치수·재질·충격체 칸을 고쳤다(하중 표 편집은 아니다)."""
        return bool(self._touched)

    def jig_edited_for(self, link_kind: str | None) -> bool:
        """load 뒤 그 시험 레시피 연결(TestKind.recipe_link) 시험의 지그 칸을 고쳤다(재확정 대상)."""
        return link_kind is not None and any(getattr(TEST_KINDS.get(k), "recipe_link", None) == link_kind
                                             for k in self._touched)

    @property
    def bend_jig_edited(self) -> bool:
        """load 뒤 굽힘 지그 치수·재질을 고쳤다(굽힘 시험 레시피 재확정 대상: TestKind.recipe_link == "bend").
        하중(속도·질량·종료 시간)만 고친 것은 아니다."""
        return self.jig_edited_for("bend")

    def load(self, cases) -> None:  # noqa: ANN001
        self._loading = True
        try:
            self._load(cases)
        finally:
            self._loading = False

    def _load(self, cases) -> None:  # noqa: ANN001
        self.cases = list(cases)
        self._touched.clear()
        for kind, box in self.groups.items():
            mine = [c for c in self.cases if c.test_id == kind]
            box.setVisible(bool(mine))
            ov = dict(mine[0].jig_overrides) if mine else {}
            for key, sp in self.spins[kind].items():
                sp.setValue(float(ov.get(key, 0.0)))
            if kind == self._material_group:
                sm = mine[0].support_material if mine else "steel"
                pm = mine[0].punch_material if mine else "steel"
                self.support_mat_combo.setCurrentIndex(max(0, self.support_mat_combo.findData(sm)))
                self.punch_mat_combo.setCurrentIndex(max(0, self.punch_mat_combo.findData(pm)))
            if kind == self._impactor_group:
                imp = mine[0].impactor if mine else None
                spec = imp or ImpactorSpec()
                self.impactor_combo.setCurrentIndex(max(0, self.impactor_combo.findData(spec.material)))
                self.e_spin.setValue(spec.e_mpa or 0.0)
                self.nu_spin.setValue(spec.nu or 0.0)
                self.hourglass_check.setCheckState(
                    Qt.PartiallyChecked if spec.hourglass is None else (Qt.Checked if spec.hourglass else Qt.Unchecked))
        self.loads.load(self.cases)

    def overrides(self, kind: str) -> dict[str, float]:
        return {k: float(sp.value()) for k, sp in self.spins[kind].items() if sp.value() > 0}

    def jig_materials(self) -> tuple[str, str]:
        return str(self.support_mat_combo.currentData()), str(self.punch_mat_combo.currentData())

    def impactor(self) -> ImpactorSpec | None:
        mat = str(self.impactor_combo.currentData())
        st = self.hourglass_check.checkState()
        hg = None if st == Qt.PartiallyChecked else st == Qt.Checked
        e = self.e_spin.value() or None
        nu = self.nu_spin.value() or None
        if mat == "rigid" and hg is None and e is None and nu is None:
            return None                   # 강체·기본 = 지정 없음(덱 바이트 동일)
        return ImpactorSpec(mat, e, nu, hg)  # type: ignore[arg-type]

    def changed_cases(self) -> list[Any]:
        return self.loads.changed_cases()

    def sync_cases(self, cases) -> None:  # noqa: ANN001
        """케이스 목록만 다시 맞춘다. 화면의 지그 치수·재질·충격체 값과 남은 케이스의 하중 입력은 그대로 둔다
        (`load`는 첫 케이스 저장값으로 칸을 덮어쓴다)."""
        self._loading = True
        try:
            self.cases = list(cases)
            for kind, box in self.groups.items():
                box.setVisible(any(c.test_id == kind for c in self.cases))
            self.loads.sync_cases(self.cases)
        finally:
            self._loading = False

    def apply(self, service) -> list[str]:  # noqa: ANN001 - ProjectService
        """지그 덮어쓰기(종류별 통째 교체) → 충격체 → 하중 조건. 바꾼 내용 요약을 돌려준다.

        편집기를 읽은 뒤 지운 케이스(2단계 조건 삭제·3단계 케이스 삭제)는 빼고 저장한다. 그래도 케이스를
        못 찾으면(NOT_FOUND) 화면 값은 두고 케이스 목록만 다시 읽은 뒤 오류를 올린다 — 다음 저장은 된다."""
        live = service.load().cases
        ids = {c.case_id for c in live}
        if any(c.case_id not in ids for c in self.cases):
            self.sync_cases([c for c in self.cases if c.case_id in ids])
        try:
            return self._apply(service)
        except MatfitError as e:
            if e.code == ErrorCode.NOT_FOUND:
                self.sync_cases(service.load().cases)
            raise

    def _apply(self, service) -> list[str]:  # noqa: ANN001
        done: list[str] = []
        for kind, (title, _keys) in self.jig_groups.items():
            ids = [c.case_id for c in self.cases if c.test_id == kind]
            if not ids:
                continue
            ov = self.overrides(kind)
            service.set_jig_overrides(ids, ov)
            done.append(f"{title} {len(ids)}건" + (f"({', '.join(ov)})" if ov else "(기본)"))
            if kind == self._impactor_group:
                service.set_impactor(ids, self.impactor())
            if kind == self._material_group:
                sm, pm = self.jig_materials()
                service.set_jig_materials(ids, sm, pm)
                done.append(f"지그 재질 받침 {JIG_MATERIAL_LABELS[sm]} · 압자 {JIG_MATERIAL_LABELS[pm]}")
        done.extend(self.loads.apply(service))
        return done


__all__ = ["PackageEditor", "JigEditor", "CaseLoadTable", "MODE_LABELS", "IMPACTOR_LABELS", "JIG_ZERO_HINT", "jig_groups",
           "jig_default_hint", "kind_of"]
