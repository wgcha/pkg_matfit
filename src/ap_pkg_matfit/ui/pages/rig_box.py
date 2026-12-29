"""시험기 칸(2. 모델의 '시험기' 하위 탭): 시험기 고르기·.k 등록·내장 표준 시험기, 파트 역할, 장착·측정 설정,
파일 읽기 경고, 시험기 고정 파일(rig_fixed) 보고. 시험기를 쓰는 시험 탭이 함께 쓴다(단계 28 B1, 소형충격 패널에서 떼어 냄).

역할과 장착·측정 설정은 바꾸면 바로 저장한다(`RigService.set_roles`·`set_interface`, 설정은 `AUTOSAVE_MS` 뒤 한 번).
시험 레시피는 모르고, 탭과는 아래 것만 주고받는다.

탭이 주는 함수
  say(글, 상태색)              메시지 줄에 보인다
  run_task(이름, 일, 끝나면)   배경에서 돌리고 UI 스레드에서 끝나면(결과). 시작하지 못하면 False
  viewer(제목)                 3D를 시험기 보기로 바꾸고 뷰어를 준다. 제목이 ""면 보기는 두고 뷰어만(그리지 못한 이유를 적는다)
  snapshots()                  이 탭의 확정본 (조합 ID, 폴더). 이 시험기를 쓰는 첫 확정본의 rig_fixed 보고를 보인다
신호
  selected(RigRecord)          칸을 이 시험기로 채웠다(고르기·다시 읽기·역할 저장 뒤)
  saved()                      역할이나 장착·측정 설정을 저장했다
  imported()                   새 시험기를 등록하고 목록을 다시 읽었다(이어서 그 시험기를 고른다)
다른 탭이 같은 시험기를 고쳤으면(그 탭의 `saved`·`imported`) `reload`를 부른다. 고른 시험기는 그대로 두고 칸만 다시 채운다.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSplitter, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.rig_service import section_force
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.ui import _files, chit_model as cm, theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.mesh_view import ROLE_COLORS, MeshViewer
from ap_pkg_matfit.ui.view_models import describe_error

PART_COLUMNS = ("PID", "이름", "요소", "절점", "외곽 크기(bbox) [mm]", "출처", "역할")
C_ROLE = len(PART_COLUMNS) - 1
AUTOSAVE_MS = 400              # 인터페이스 값 변경 → 자동 저장까지 지연(연달아 바꿀 때 한 번만 저장)
DROP_TAB = "시험기 고정 파일(rig_fixed) 보고"


class RigBox(QWidget):
    """시험기 칸(탭 하나 분량). 시험 레시피는 모른다."""
    selected = Signal(object)          # RigRecord
    saved = Signal()
    imported = Signal()

    def __init__(self, app: AppLike, *, say: Callable[[str, str], None],
                 run_task: Callable[[str, Callable[[], Any], Callable[[Any], None]], bool],
                 viewer: Callable[[str], MeshViewer], snapshots: Callable[[], Iterable[tuple[str, str]]],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.rigs = getattr(app, "rigs", None)
        self._say = say
        self._run_task = run_task
        self._viewer = viewer
        self._snapshots = snapshots

        self.rig_combo = QComboBox()
        self.rig_combo.setMinimumWidth(160)
        self.rig_id_edit = QLineEdit()
        self.rig_id_edit.setPlaceholderText("새 시험기 ID(비우면 파일 이름)")
        self.import_btn = QPushButton("시험기 .k 라이브러리에 등록…")
        self.standin_btn = QPushButton("내장 표준 시험기 쓰기")
        self.standin_badge = QLabel("내장 표준 시험기")
        theme.set_badge(self.standin_badge, "info")
        self.mesh_badge = QLabel("메쉬 없음 — 검토만 가능, 실행 불가")
        theme.set_badge(self.mesh_badge, "danger")
        for b in (self.standin_badge, self.mesh_badge):
            b.setVisible(False)
        self.rig_info = QLabel("시험기를 가져오세요.")
        theme.muted(self.rig_info)
        self.part_table = theme.Table(PART_COLUMNS, "시험기를 가져오면 파트가 표시됩니다.")
        self.part_table.verticalHeader().setDefaultSectionSize(32)
        self.axis_combo = QComboBox()
        for a in ("-x", "+x", "-y", "+y", "-z", "+z"):
            self.axis_combo.addItem(a, a)
        self.mount_combo = QComboBox()
        self.center_spins = [QDoubleSpinBox() for _ in range(3)]
        for sp in self.center_spins:
            sp.setRange(-1.0e5, 1.0e5)
            sp.setDecimals(3)
            sp.setKeyboardTracking(False)
        self.force_combo = QComboBox()
        self.base_fix_label = QLabel("")
        self.base_fix_label.setWordWrap(True)
        self.iface_note = QLabel("값을 바꾸면 바로 저장됩니다.")
        theme.muted(self.iface_note)
        self._iface_filling = False
        self._iface_rig: str | None = None     # 자동 저장을 기다리는 인터페이스의 rig
        self._iface_timer = QTimer(self)
        self._iface_timer.setSingleShot(True)
        self._iface_timer.setInterval(AUTOSAVE_MS)
        self._iface_timer.timeout.connect(self.flush_interface)
        self.issue_table = theme.Table(["위치", "내용"], "파일 읽기 경고가 없습니다.")
        self.drop_table = theme.Table(["종류", "ID", "사유"], "시험 레시피를 확정하면 시험기 고정 파일(rig_fixed.k)의 "
                                                            "남긴 파트·뺀 항목 보고가 표시됩니다.")
        self.drop_label = QLabel("")
        theme.muted(self.drop_label)
        self.drop_label.setWordWrap(True)

        rl = QVBoxLayout(self)
        rl.setContentsMargins(0, 8, 0, 0)
        rl.setSpacing(8)
        r1 = QHBoxLayout()
        r1.setSpacing(6)
        r1.addWidget(QLabel("시험기"))
        r1.addWidget(self.rig_combo, 1)
        r1.addWidget(self.standin_btn)
        r1.addWidget(self.import_btn)
        rl.addLayout(r1)
        r2 = QHBoxLayout()
        r2.setSpacing(6)
        r2.addWidget(self.rig_id_edit, 1)
        r2.addWidget(self.standin_badge)
        r2.addWidget(self.mesh_badge)
        rl.addLayout(r2)
        rl.addWidget(self.rig_info)
        iface = QWidget()
        il = QFormLayout(iface)
        il.setContentsMargins(4, 8, 4, 4)
        il.setVerticalSpacing(6)
        il.addRow("충격 축", self.axis_combo)
        il.addRow("장착 파트", self.mount_combo)
        crow = QHBoxLayout()
        for lab, sp in zip("xyz", self.center_spins):
            crow.addWidget(QLabel(lab))
            crow.addWidget(sp, 1)
        il.addRow("장착 중심 [mm]", crow)
        il.addRow("하중 측정 위치(센서)", self.force_combo)
        il.addRow("밑면 고정(SPC)", self.base_fix_label)
        il.addRow("", self.iface_note)
        drop = QWidget()
        dl = QVBoxLayout(drop)
        dl.setContentsMargins(0, 6, 0, 0)
        dl.addWidget(self.drop_label)
        dl.addWidget(self.drop_table, 1)
        self.rig_sub = QTabWidget()
        self.rig_sub.addTab(iface, "장착·측정 설정")
        self.rig_sub.addTab(self.issue_table, "파일 읽기 경고")
        self.rig_sub.addTab(drop, DROP_TAB)
        rsplit = QSplitter(Qt.Vertical)
        rsplit.setChildrenCollapsible(False)
        rsplit.addWidget(self.part_table)
        rsplit.addWidget(self.rig_sub)
        rsplit.setSizes([330, 150])
        rl.addWidget(rsplit, 1)

        self.import_btn.clicked.connect(self._pick_rig_file)
        self.standin_btn.clicked.connect(self.use_standin)
        self.rig_combo.activated.connect(lambda _i: self.select_rig(self.rig_combo.currentData()))
        for c in (self.axis_combo, self.mount_combo, self.force_combo):
            c.currentIndexChanged.connect(lambda _i: self._interface_changed())
        for sp in self.center_spins:
            sp.valueChanged.connect(lambda _v: self._interface_changed())

    # ================================================================ 목록·등록
    def reload(self, show: bool = False) -> None:
        """시험기 목록과 고른 시험기의 칸을 파일에서 다시 읽는다(선택 유지). show = 3D도 이 시험기로."""
        if self.rigs is None:
            return
        cur_rig = self.rig_combo.currentData()
        self.rig_combo.blockSignals(True)
        self.rig_combo.clear()
        origin = getattr(self.rigs, "origin", None)
        tag = {"builtin": " (내장)", "library": " (라이브러리)", "project": " (프로젝트)"}
        for rec in self.rigs.list():
            rid = rec.model.rig_id
            self.rig_combo.addItem(rid + (tag.get(origin(rid), "") if origin else ""), rid)
        self.rig_combo.blockSignals(False)
        rig = cur_rig if self.rig_combo.findData(cur_rig) >= 0 else self.rig_combo.itemData(0)
        if rig:
            self.select_rig(rig, show=show)

    def _pick_rig_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "시험기 LS-DYNA 키워드 파일", str(self._app.project_root),
                                              "LS-DYNA keyword (*.k *.key *.dyn);;모든 파일 (*)")
        if path:
            self.import_rig(path, self.rig_id_edit.text().strip() or cm.safe_rig_id(Path(path).stem))

    def import_rig(self, path: str, rig_id: str) -> bool:
        assert self.rigs is not None
        rigs = self.rigs

        def done(rec: object) -> None:
            self.reload()
            self.imported.emit()
            self.select_rig(rec.model.rig_id)  # type: ignore[attr-defined]
            n = len(rec.model.parts)  # type: ignore[attr-defined]
            self._say(f"가져옴: {rig_id} · 파트 {n}개 · 원본 파일 그대로 보관",  # type: ignore[attr-defined]
                      "success")
        return self._run_task("시험기 가져오기", lambda: rigs.import_rig(Path(path), rig_id), done)

    def use_standin(self) -> bool:
        """내장 대역 시험기(`App.standin_rig`). 이미 가져왔으면 그것을 고른다."""
        assert self.rigs is not None
        if any(r.model.rig_id == STANDIN_RIG_ID for r in self.rigs.list()):
            self.select_rig(STANDIN_RIG_ID)
            self._say(f"내장 표준 시험기 {STANDIN_RIG_ID}(이미 가져옴)", "success")
            return True
        return self.import_rig(str(self._app.standin_rig), STANDIN_RIG_ID)

    def current_rig(self) -> Any:
        rid = self.rig_combo.currentData()
        return self.rigs.get(rid) if (rid and self.rigs is not None) else None

    def select_rig(self, rig_id: str | None, show: bool = True) -> None:
        if not rig_id or self.rigs is None:
            return
        self.flush_interface()                # 칸을 다시 채우기 전에 앞 시험기의 변경을 저장
        i = self.rig_combo.findData(rig_id)
        if i >= 0:
            self.rig_combo.setCurrentIndex(i)
        try:
            rec = self.rigs.get(rig_id)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return
        m = rec.model
        self.standin_badge.setVisible(bool(m.standin))
        self.mesh_badge.setVisible(not m.has_mesh)
        roles = dict(rec.config.roles)
        n_rep = sum(1 for r in roles.values() if r == "replace")
        n_drop = sum(1 for r in roles.values() if r == "drop")
        self.rig_info.setText(f"{m.source_name} · {m.size_bytes / 1024:,.0f} KB · 파트 {len(m.parts)}개 "
                              f"(새로 생성 {n_rep}, 뺌 {n_drop}) · 재료 {len(m.materials)} · 접촉 {len(m.contacts)} · "
                              f"종료 시간 {m.end_time_s if m.end_time_s is not None else '-'} s")
        self._fill_parts(rec)
        self._fill_interface(rec)
        t = self.issue_table
        t.setRowCount(len(m.issues))
        for r, iss in enumerate(m.issues):
            t.setItem(r, 0, QTableWidgetItem(iss.path))
            t.setItem(r, 1, QTableWidgetItem(iss.message))
        self.rig_sub.setTabText(1, f"파일 읽기 경고 ({len(m.issues)})")
        self.fill_drops(rig_id)
        self.selected.emit(rec)
        if show:
            self.show_rig(rec)

    def _fill_parts(self, rec: Any) -> None:
        t = self.part_table
        rows = cm.part_rows(rec.model, rec.config)
        for r in range(t.rowCount()):                  # 옛 콤보는 지연 삭제라 즉시 숨긴다(잔상 방지)
            w = t.cellWidget(r, C_ROLE)
            if w is not None:
                w.hide()
                t.removeCellWidget(r, C_ROLE)
        t.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row[:-1]):
                t.setItem(r, c, QTableWidgetItem(str(v)))
            combo = QComboBox()
            for k, lab in cm.ROLE_LABELS.items():
                combo.addItem(lab, k)
            combo.setCurrentIndex(max(0, combo.findData(row[-1])))
            combo.currentIndexChanged.connect(lambda _i, pid=row[0], cb=combo: self._role_picked(pid, cb.currentData()))
            t.setCellWidget(r, C_ROLE, combo)
            t.setRowHeight(r, 32)
        QTimer.singleShot(0, self._part_widths)
        self._part_widths()

    def _part_widths(self) -> None:
        hh = self.part_table.horizontalHeader()
        for c, w in enumerate((82, 130, 62, 62, 150, 56)):
            hh.resizeSection(c, w)

    def role_combo(self, pid: int) -> QComboBox | None:
        for r in range(self.part_table.rowCount()):
            it = self.part_table.item(r, 0)
            if it is not None and it.text() == str(pid):
                return self.part_table.cellWidget(r, C_ROLE)  # type: ignore[return-value]
        return None

    def _role_picked(self, pid: int, role: str) -> None:
        # set_role이 표(보낸 콤보 포함)를 다시 만들므로 시그널 처리 밖에서 저장한다
        QTimer.singleShot(0, lambda: self.set_role(pid, role))

    def set_role(self, pid: int, role: str) -> bool:
        """역할 콤보 변경 → 즉시 저장(`RigService.set_roles`). 오류면 표를 되돌린다."""
        rec = self.current_rig()
        if rec is None or self.rigs is None:
            return False
        old_mount = rec.config.interface.mount_pid
        try:
            rec = self.rigs.set_roles(rec.model.rig_id, {int(pid): role})
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            self.select_rig(rec.model.rig_id)
            return False
        new_mount = rec.config.interface.mount_pid
        moved = (f" 장착 파트를 {old_mount} → {new_mount or '없음'}(으)로 바꿨습니다."
                 if new_mount != old_mount else "")
        self._say(f"역할 저장: PID {pid} → {cm.ROLE_LABELS.get(role, role)}.{moved} "
                  "(시험 레시피에는 다음 미리보기·확정부터 반영)", "success" if new_mount else "warning")
        self.select_rig(rec.model.rig_id, show=True)
        self.saved.emit()
        return True

    def _fill_interface(self, rec: Any) -> None:
        self._iface_filling = True
        try:
            self._fill_interface_values(rec)
        finally:
            self._iface_filling = False

    def _fill_interface_values(self, rec: Any) -> None:
        m, ifc = rec.model, rec.config.interface
        roles = dict(rec.config.roles)
        self.axis_combo.setCurrentIndex(max(0, self.axis_combo.findData(ifc.impact_axis)))
        self.mount_combo.clear()
        for p in sorted(m.parts, key=lambda q: q.pid):
            if roles.get(p.pid) == "fixed":
                self.mount_combo.addItem(f"{p.pid} {p.name.strip()}", p.pid)
        self.mount_combo.setCurrentIndex(max(0, self.mount_combo.findData(ifc.mount_pid)))
        for sp, v in zip(self.center_spins, ifc.mount_center):
            sp.setValue(float(v))
        self.force_combo.clear()
        for p in sorted(m.parts, key=lambda q: q.pid):     # 센서 파트만 자른 단면력(secforc)
            if roles.get(p.pid) == "fixed" and ("SENSOR" in p.name.upper() or
                                                (ifc.force.contact == "section" and ifc.force.entity_id == p.pid)):
                self.force_combo.addItem(f"센서 단면 {p.pid} {p.name.strip()}", f"section:{p.pid}")
        for c in sorted(m.contacts, key=lambda k: k.cid):
            self.force_combo.addItem(f"시험기 접촉 {c.cid} {c.title or c.keyword}", f"rig:{c.cid}")
        self.force_combo.addItem("팁 접촉(생성)", "tip:0")
        f = ifc.force
        key = f"{f.contact}:{f.entity_id}" if f.contact in ("rig", "section") else "tip:0"
        self.force_combo.setCurrentIndex(max(0, self.force_combo.findData(key)))
        self.base_fix_label.setText(cm.base_fix_text(m, rec.config))

    def _interface_changed(self) -> None:
        """인터페이스 칸 변경 → 잠시 뒤 자동 저장(연달아 바꾸면 한 번만)."""
        if self._iface_filling or self.rigs is None:
            return
        rid = self.rig_combo.currentData()
        if not rid:
            return
        if self._iface_rig not in (None, rid):
            self.flush_interface()
        self._iface_rig = rid
        self._iface_timer.start()

    @property
    def interface_pending(self) -> bool:
        return self._iface_timer.isActive()

    def flush_interface(self) -> bool:
        """기다리는 인터페이스 자동 저장을 지금 한다(없으면 아무것도 안 함)."""
        self._iface_timer.stop()
        rid, self._iface_rig = self._iface_rig, None
        if rid is None:
            return True
        return self.save_interface(rid)

    def save_interface(self, rig_id: str | None = None) -> bool:
        """인터페이스 칸 값을 저장(`RigService.set_interface`). 값을 바꾸면 자동으로 불린다."""
        if self.rigs is None:
            return False
        try:
            rec = self.rigs.get(rig_id) if rig_id else self.current_rig()
        except Exception:  # noqa: BLE001 - 없는 rig
            rec = None
        if rec is None:
            return False
        ifc = rec.config.interface
        contact, _sep, eid = str(self.force_combo.currentData() or "tip:0").partition(":")
        axis = str(self.axis_combo.currentData())
        if contact == "section" and (ifc.force.contact, ifc.force.entity_id) != ("section", int(eid)):
            force = section_force(rec.model, int(eid), axis[1], ifc.force.sign)   # 평면은 rig 원본 단면에서
        else:
            force = replace(ifc.force, contact=contact, entity_id=int(eid), component=axis[1],
                            section_plane=ifc.force.section_plane if contact == "section" else ())
        # 칸은 소수 셋째 자리까지만 보인다: 고치지 않은 칸은 보인 값이 아니라 원래 값을 그대로 둔다
        center = tuple(v if s.value() == round(v, s.decimals()) else float(s.value())
                       for s, v in zip(self.center_spins, ifc.mount_center))
        new = replace(ifc, impact_axis=axis, mount_pid=int(self.mount_combo.currentData() or 0),
                      mount_center=center, force=force)
        try:
            self.rigs.set_interface(rec.model.rig_id, new)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self._say("장착·측정 설정 저장(시험 레시피에는 다음 미리보기·확정부터 반영)", "success")
        self.saved.emit()
        return True

    # ================================================================ 보고·3D
    def fill_drops(self, rig_id: str) -> None:
        """이 rig을 쓰는 최신 조합 확정본의 rig_fixed.json(제외·삭제 보고)."""
        rows: list[tuple[str, int, str]] = []
        source = ""
        for combo_id, base in self._snapshots():
            rj = _files.read_project_json(self._app.project_root, f"{base}/recipe.json")
            if not rj or (rj.get("rig") or {}).get("rig_id") != rig_id:
                continue
            rep = _files.read_project_json(self._app.project_root, f"{base}/rig_fixed.json") or {}
            rows = [tuple(d) for d in rep.get("dropped", [])]  # type: ignore[misc]
            source = (f"{combo_id} 확정 때 남긴 파트 "
                      f"{len(rep.get('kept_parts', []))}개 · 뺀 항목 {len(rows)}건. 원본 의도와 다를 수 있으니 검토하세요.")
            break
        t = self.drop_table
        t.setRowCount(len(rows))
        for r, (kind, eid, why) in enumerate(rows):
            for c, v in enumerate((kind, eid, why)):
                t.setItem(r, c, QTableWidgetItem(str(v)))
        self.drop_label.setText(source or "확정 모델이 없어 보고가 없습니다(확정 때 rig_fixed.k를 쓰며 보고를 남깁니다).")
        self.rig_sub.setTabText(2, f"{DROP_TAB} ({len(rows)})")

    def show_rig(self, rec: Any) -> None:
        """시험기만 3D: 역할별 색(고정 회색·대체 주황·제외 빨강). 메쉬가 없으면 외곽 상자(bbox)."""
        if self.rigs is None:
            return
        try:
            scene = self.rigs.scene(rec.model.rig_id, roles=("fixed", "replace", "drop"))
        except Exception as e:  # noqa: BLE001 - 보조 표시
            viewer = self._viewer("")
            viewer.canvas.clear()
            viewer.info.setText(describe_error(e))
            return
        nodes, quads, pids = cm.scene_arrays(scene)
        roles = dict(rec.config.roles)
        colors = [ROLE_COLORS.get(roles.get(int(p), "fixed"), ROLE_COLORS["fixed"]) for p in pids]
        legend = [(f"{cm.ROLE_LABELS[k]} 파트", ROLE_COLORS[k]) for k in ("fixed", "replace", "drop")
                  if k in roles.values()]
        kind = "경계면" if len(scene.quads) else "외곽 크기(bbox, 메쉬 없음)"
        viewer = self._viewer(f"시험기 {rec.model.rig_id} · 파트 역할")
        viewer.set_faces(nodes, quads, colors, legend, label=f"{kind} {len(quads):,}",
                         home=cm.default_view(rec.config.interface.impact_axis),
                         impact_dir=cm.impact_direction(rec.config.interface.impact_axis))


__all__ = ["RigBox"]
