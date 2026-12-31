"""가져온 패키지(.k, `kind: imported`) 편집 패널 (단계 9, 계약 stage9-package-import.md §2·§5·§8).

[패키지 .k 가져오기] → 판독 요약·경고, 파트별 재료 연결(최적화 재료 키 또는 원본 카드 유지), 장착면(자동 결과 +
6방향 선택), 배치(회전·오프셋), 3D 미리보기(장착면 강조). 값 검사·저장은 `PackageImportService`가 한다.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel,
                               QLineEdit, QPushButton, QSplitter, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.geometry import is_imported
from ap_pkg_matfit.domain.package_import import (
    MOUNT_FACES, ROTATIONS, ImportedPlacement, PartLink, preview_surface, side_mount_suspect,
)
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.mesh_view import CHIT_LAYER_COLORS, MeshViewer
from ap_pkg_matfit.ui.view_models import describe_error

KEEP = "keep"
KEEP_TEXT = "원본 그대로 넣는 카드 유지"
MOUNT_COLOR = "#F97316"
FACE_KO = {"-z": "−z (아래)", "+z": "+z (위)", "-x": "−x", "+x": "+x", "-y": "−y", "+y": "+y"}
PART_COLORS = CHIT_LAYER_COLORS + ("#14B8A6", "#F59E0B", "#84CC16", "#8B5CF6", "#0EA5E9")
EMPTY_TEXT = "사내 패키지 상세 .k(고체 요소)를 가져오면 파트·재료가 표시됩니다."
APPLY_DELAY_MS = 400           # 값 변경 → 자동 적용까지 지연(연달아 바꿀 때 한 번만 저장)


class PackageImportPanel(QWidget):
    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.package_id: str | None = None
        self.on_changed = None                 # 가져오기 뒤 부를 함수(시험기 탭 패키지 목록 갱신 등)
        self.on_shown = None                   # 저장된 PKG를 화면에 보인 뒤(고르기·가져오기·자동 저장) 부를 함수
        self.id_edit = QLineEdit("pkg_imported")
        self.id_edit.setMinimumWidth(130)
        self.id_edit.setMaximumWidth(180)
        self.import_btn = QPushButton("패키지 .k 가져오기")
        theme.set_role("primary", self.import_btn)
        self.pkg_combo = QComboBox()
        self.summary = QLabel(EMPTY_TEXT)
        self.summary.setWordWrap(True)
        self.warnings = QLabel("")
        self.warnings.setWordWrap(True)
        theme.muted(self.warnings)
        self.mount_note = QLabel("")            # 높이 > 가로·세로: 장착면이 옆면으로 잡혔을 때만 보인다
        self.mount_note.setWordWrap(True)
        theme.set_badge(self.mount_note, "warning")
        self.mount_note.setVisible(False)
        self.table = theme.Table(["PID", "파트", "요소", "부피 [mm³]", "원본 재료", "재료 연결"],
                                 "가져온 파트가 없습니다.")
        self.table.verticalHeader().setDefaultSectionSize(30)
        hh = self.table.horizontalHeader()
        for c in range(6):
            hh.setSectionResizeMode(c, QHeaderView.Stretch if c in (1, 4) else QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.Interactive)
        self.table.setColumnWidth(5, 150)
        self.mount_combo = QComboBox()
        self.tol_spin = QDoubleSpinBox()
        self.tol_spin.setRange(0.0, 10.0)
        self.tol_spin.setDecimals(4)
        self.tol_spin.setSpecialValueText("자동")
        self.rot_combo = QComboBox()
        for r in ROTATIONS:
            self.rot_combo.addItem(f"{r}°", r)
        self.ox_spin = QDoubleSpinBox()
        self.oy_spin = QDoubleSpinBox()
        for sp in (self.ox_spin, self.oy_spin):
            sp.setRange(-1000.0, 1000.0)
            sp.setDecimals(3)
            sp.setKeyboardTracking(False)
        self.tol_spin.setKeyboardTracking(False)
        for w in (self.mount_combo, self.tol_spin, self.rot_combo, self.ox_spin, self.oy_spin):
            w.setMaximumWidth(220)
        self._filling = False                  # 화면 채우는 중(자동 적용 안 함)
        self._apply_timer = QTimer(self)        # 표·장착면·배치 값을 바꾸면 잠시 뒤 자동 적용
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(APPLY_DELAY_MS)
        self._apply_timer.timeout.connect(self.apply)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.viewer = MeshViewer()

        top = QHBoxLayout()
        top.addWidget(QLabel("패키지"))
        top.addWidget(self.pkg_combo, 1)
        top.addWidget(QLabel("새 ID"))
        top.addWidget(self.id_edit)
        top.addWidget(self.import_btn)
        mount_box = QGroupBox("장착면·배치")
        mf = QFormLayout(mount_box)
        mf.setVerticalSpacing(4)
        mf.addRow("장착면(PCB와 TIED)", self.mount_combo)
        mf.addRow("평면 허용 오차 [mm]", self.tol_spin)
        mf.addRow("회전(z축)", self.rot_combo)
        mf.addRow("오프셋 x [mm]", self.ox_spin)
        mf.addRow("오프셋 y [mm]", self.oy_spin)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)
        ll.addLayout(top)
        ll.addWidget(self.summary)
        ll.addWidget(self.table, 1)
        ll.addWidget(mount_box)
        hint = QLabel("재료 연결·장착면·배치는 바꾸면 바로 저장됩니다([미리보기] 때도 저장). "
                      "저장 뒤 시험 레시피는 다시 확정해야 합니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        ll.addWidget(hint)
        ll.addWidget(self.message)
        ll.addWidget(self.warnings)
        ll.addWidget(self.mount_note)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(self.viewer)
        split.setSizes([700, 600])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split, 1)
        self.import_btn.clicked.connect(self._pick_file)
        self.pkg_combo.activated.connect(lambda _i: self._switch_package(self.pkg_combo.currentData()))
        for c in (self.mount_combo, self.rot_combo):
            c.currentIndexChanged.connect(lambda _i: self._form_changed())
        for sp in (self.tol_spin, self.ox_spin, self.oy_spin):
            sp.valueChanged.connect(lambda _v: self._form_changed())
        self.reload()

    # ---- 목록
    def imported_packages(self) -> list[Any]:
        try:
            return [p for p in self._app.project_service.load().packages if is_imported(p)]
        except Exception:  # noqa: BLE001
            return []

    def reload(self) -> None:
        pkgs = self.imported_packages()
        cur = self.package_id
        self.pkg_combo.clear()
        for p in pkgs:
            self.pkg_combo.addItem(f"{p.package_id} · {p.imported.source_name}", p.package_id)
        pick = cur if cur in {p.package_id for p in pkgs} else (pkgs[0].package_id if pkgs else None)
        if pick:
            self.show_package(pick)
        elif cur:
            self._show_empty()                 # 보이던 패키지를 지웠고 남은 것이 없다

    def _show_empty(self) -> None:
        """가져온 패키지가 없는 처음 화면으로."""
        self.package_id = None
        self._apply_timer.stop()
        self._filling = True
        try:
            self.table.setRowCount(0)
            self.mount_combo.clear()
        finally:
            self._filling = False
        self.summary.setText(EMPTY_TEXT)
        self.warnings.setText("")
        self.mount_note.setVisible(False)
        self._say("")
        self.viewer.canvas.clear()
        self.viewer.info.setText("")
        if self.on_shown is not None:
            self.on_shown()

    # ---- 가져오기
    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "패키지 상세 LS-DYNA 키워드", str(self._app.project_root),
                                              "LS-DYNA keyword (*.k *.key *.dyn);;모든 파일 (*)")
        if path:
            self.import_file(path, self.id_edit.text().strip())

    def import_file(self, path: str, package_id: str) -> bool:
        svc = getattr(self._app, "packages", None)
        if svc is None:
            self._say("이 설치본에는 패키지 가져오기 기능이 없습니다.", "danger")
            return False
        try:
            from pathlib import Path
            svc.import_package(Path(path), package_id)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self.package_id = package_id
        self.reload()
        self._say(f"가져옴: {package_id} — 재료 연결·장착면을 확인하세요(바꾸면 바로 저장됩니다).", "success")
        if self.on_changed is not None:
            self.on_changed()
        return True

    # ---- 표시
    def _switch_package(self, package_id: str | None) -> None:
        self.flush()                       # 앞 패키지에 남은 변경을 먼저 저장
        self.show_package(package_id)

    def show_package(self, package_id: str | None) -> None:
        self._filling = True
        try:
            self._show_package(package_id)
        finally:
            self._filling = False
        if self.on_shown is not None:
            self.on_shown()

    def _show_package(self, package_id: str | None) -> None:
        svc = getattr(self._app, "packages", None)
        if not package_id or svc is None:
            return
        try:
            pkg = svc.get(package_id)
            model = svc.model(package_id)
            det = svc.detection(package_id)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return
        self.package_id = package_id
        i = self.pkg_combo.findData(package_id)
        if i >= 0:
            self.pkg_combo.setCurrentIndex(i)
        imp = pkg.imported
        warns = [w for w in model.issues if w.severity == "warning"]
        self.summary.setText(
            f"{imp.source_name} · 파트 {len(imp.parts)}개 · "
            f"요소 {sum(p.n_elements for p in imp.parts):,} · 배치 뒤 {pkg.length_mm:.4g} × {pkg.width_mm:.4g} × "
            f"{imp.height_mm:.4g} mm · 연결 재료 {', '.join(imp.link_keys()) or '-'}")
        self.warnings.setText(("파일 읽기 경고 " + str(len(warns)) + "건: " + " / ".join(w.message for w in warns[:4]))
                              if warns else "파일 읽기 경고 없음")
        side = side_mount_suspect(pkg.length_mm, pkg.width_mm, imp.height_mm)
        self.mount_note.setText(f"높이 {imp.height_mm:.4g} mm가 가로·세로({pkg.length_mm:.4g} × {pkg.width_mm:.4g} mm)보다 "
                                "큽니다 — 장착면이 옆면으로 잡힌 것 같습니다. '장착면'에서 두께 방향 면(솔더볼 쪽, "
                                "'· 자동' 표시)을 고르세요." if side else "")
        self.mount_note.setVisible(side)
        mats = {m.mid: m for m in model.materials}
        links = {lk.pid: lk for lk in imp.links}
        keys = sorted({lk.material for lk in imp.links if lk.mode == "link"})
        for r in range(self.table.rowCount()):          # 이전 연결 콤보를 확실히 지운다(겹쳐 그려지지 않게)
            w = self.table.cellWidget(r, 5)
            if w is not None:
                w.hide()
                self.table.removeCellWidget(r, 5)
        self.table.setRowCount(0)
        self.table.setRowCount(len(imp.parts))
        for r, p in enumerate(imp.parts):
            m = mats.get(p.mid)
            orig = f"MID {p.mid}" + (f" {m.keyword.removesuffix('_TITLE')} {m.title}".rstrip() if m else " (카드 없음)")
            for c, v in enumerate((p.pid, p.name, p.n_elements, f"{p.volume_mm3:.4g}", orig)):
                it = QTableWidgetItem(str(v))
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r, c, it)
            combo = QComboBox()
            combo.setEditable(True)
            combo.addItem(KEEP_TEXT, KEEP)
            for k in keys:
                combo.addItem(k, k)
            lk = links.get(p.pid)
            if lk is not None and lk.mode == "link":
                combo.setCurrentIndex(combo.findData(lk.material))
            else:
                combo.setCurrentIndex(0)
            combo.currentIndexChanged.connect(lambda _i: self._form_changed())
            combo.lineEdit().editingFinished.connect(self._form_changed)
            self.table.setCellWidget(r, 5, combo)
        self.mount_combo.clear()
        for f in MOUNT_FACES:
            c = det.candidate(f)
            tag = " · 자동" if f == det.auto else ""
            self.mount_combo.addItem(f"{FACE_KO[f]}{tag} · {c.area_mm2:.3g} mm² · {c.n_segments}면", f)
        self.mount_combo.setCurrentIndex(self.mount_combo.findData(imp.mount))
        self.tol_spin.setValue(imp.mount_tol_mm)
        self.rot_combo.setCurrentIndex(self.rot_combo.findData(imp.placement.rotation_deg))
        self.ox_spin.setValue(imp.placement.offset_x_mm)
        self.oy_spin.setValue(imp.placement.offset_y_mm)
        self._draw(pkg, imp.mount, imp.placement, imp.mount_tol_mm)

    def _draw(self, pkg: Any, face: str, placement: ImportedPlacement, tol: float) -> None:
        try:
            mesh = self._app.packages.mesh(pkg.package_id)
            nodes, quads, fpid, mount = preview_surface(mesh, face, placement, tol)
        except Exception as e:  # noqa: BLE001 - 3D는 보조 표시
            self.viewer.canvas.clear()
            self.viewer.info.setText(describe_error(e))
            return
        names = {p.pid: p.name for p in pkg.imported.parts}
        order = sorted(names)
        col = {pid: PART_COLORS[i % len(PART_COLORS)] for i, pid in enumerate(order)}
        colors = [MOUNT_COLOR if m else col.get(int(p), "#CBD5E1") for p, m in zip(fpid.tolist(), mount.tolist())]
        legend = [(names[pid][:14], col[pid]) for pid in order][:6] + [(f"장착면 {face}", MOUNT_COLOR)]
        self.viewer.set_faces(nodes, quads, colors, legend, home=(-35.0, -28.0),
                              label=f"{pkg.package_id} · 외곽면 {len(quads):,} · 장착면 {int(mount.sum())}면(주황)")

    def _preview_form(self) -> None:
        if not self.package_id:
            return
        try:
            pkg = self._app.packages.get(self.package_id)
        except Exception:  # noqa: BLE001
            return
        self._draw(pkg, self.mount_combo.currentData(), self.placement(), self.tol_spin.value())

    # ---- 값
    def links(self) -> list[PartLink]:
        out = []
        for r in range(self.table.rowCount()):
            pid = int(self.table.item(r, 0).text())
            combo = self.table.cellWidget(r, 5)
            text = combo.currentText().strip()
            if text == KEEP_TEXT or text.lower() == KEEP:
                out.append(PartLink(pid, "keep", ""))
            else:
                out.append(PartLink(pid, "link", text))
        return out

    def set_link(self, pid: int, key: str | None) -> None:
        """파트 연결 변경(None = 원본 카드 유지). 시험·캡처용."""
        for r in range(self.table.rowCount()):
            if int(self.table.item(r, 0).text()) == pid:
                combo = self.table.cellWidget(r, 5)
                if key is None:
                    combo.setCurrentIndex(0)
                else:
                    i = combo.findData(key)
                    if i < 0:
                        combo.addItem(key, key)
                        i = combo.findData(key)
                    combo.setCurrentIndex(i)

    def placement(self) -> ImportedPlacement:
        return ImportedPlacement(int(self.rot_combo.currentData() or 0), float(self.ox_spin.value()),
                                 float(self.oy_spin.value()))

    def set_mount(self, face: str) -> None:
        self.mount_combo.setCurrentIndex(self.mount_combo.findData(face))

    def _form_changed(self) -> None:
        """표·장착면·배치 값 변경 → 3D 미리보기 갱신 + 잠시 뒤 자동 적용(연달아 바꾸면 한 번만)."""
        if self._filling or not self.package_id:
            return
        self._preview_form()
        self._apply_timer.start()

    @property
    def pending(self) -> bool:
        """자동 적용을 기다리는 변경이 있다."""
        return self._apply_timer.isActive()

    def flush(self) -> bool:
        """기다리는 자동 적용을 지금 한다(없으면 아무것도 안 함)."""
        if self._apply_timer.isActive():
            return self.apply()
        return True

    def apply(self) -> bool:
        """연결·장착면·배치를 저장한다(바뀐 것만). 값 변경 때 자동으로, [미리보기] 때도 불린다."""
        self._apply_timer.stop()
        if not self.package_id:
            self._say("먼저 패키지 .k를 가져오세요.", "warning")
            return False
        svc = self._app.packages
        done: list[str] = []
        try:
            pkg = svc.get(self.package_id)
            imp = pkg.imported
            links = self.links()
            if tuple(sorted(links, key=lambda lk: lk.pid)) != imp.links:
                svc.set_links(self.package_id, links)
                done.append("재료 연결")
            face, tol = self.mount_combo.currentData(), float(self.tol_spin.value())
            if face != imp.mount or tol != imp.mount_tol_mm:
                svc.set_mount(self.package_id, face, tol)
                done.append("장착면")
            if self.placement() != imp.placement:
                svc.set_placement(self.package_id, self.placement())
                done.append("배치")
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        if not done:
            return True
        self.show_package(self.package_id)
        self._say(f"저장: {self.package_id} {'·'.join(done)} (시험 레시피는 다시 확정해야 합니다)", "success")
        return True

    def _say(self, text: str, tone: str = "neutral") -> None:
        self.message.setText(text)
        theme.set_tone(self.message, tone if tone != "neutral" else "")


__all__ = ["PackageImportPanel", "KEEP", "KEEP_TEXT"]
