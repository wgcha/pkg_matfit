"""솔버 실행 프로필 목록·등록 대화상자(1. 환경 탭). 저장은 `profile_catalog`(ExecutionProfileStore 포트)로만 한다.

등록 프로필은 이 컴퓨터의 머신 프로필(`%APPDATA%\\ap_pkg_matfit\\machine_profile.json` 또는
`AP_PKG_MATFIT_MACHINE_PROFILE`)의 `execution.<id>`에 저장된다. 실행 위치가 원격 HPC 게이트웨이(단계 21)면 주소·앱·코어·
메모리만 받고, 개인 토큰(PAT)은 머신 프로필이 아닌 사용자 폴더 토큰 파일에 따로 저장한다(`save_gateway_token`).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Mapping, Sequence

from PySide6.QtCore import QRegularExpression, Qt, Signal
from PySide6.QtGui import QColor, QRegularExpressionValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.ports import NCPU_ENV, ExecutionProfileInfo, command_target
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.view_models import describe_error

ID_PATTERN = r"[a-z0-9][a-z0-9_]{0,63}"
SOLVER_FILTER = "솔버 실행 파일 또는 배치 (*.exe *.bat *.cmd);;모든 파일 (*)"
MPIEXEC_FILTER = "mpiexec (mpiexec*.exe);;실행 파일 (*.exe);;모든 파일 (*)"
MOCK_KIND = "시험용 가상 솔버"
COLUMNS = ("이름", "종류", "출처", "상태", "명령")
STATUS_TEXT = {"set": ("명령 설정됨", "success"), "unset": ("미설정", "warning"),
               "missing": ("파일 없음", "danger"), "none": ("필요 없음", "neutral")}
REMOTE_STATUS_TEXT = {"set": ("연결 설정됨", "success"), "unset": ("주소·토큰 미설정", "warning")}
REMOTE = "remote_gateway"


def is_batch(path: str) -> bool:
    return Path(path).suffix.lower() in (".bat", ".cmd")


def build_command(solver: str, mode: str, mpiexec: str = "") -> list[str]:
    """찾아본 파일로 명령을 만든다. 배치: `cmd /c <bat> i={input}`(코어 수는 AP_PKG_MATFIT_NCPU 환경 변수),
    SMP exe: `<exe> i={input} ncpu={ncpu} memory={memory}`, MPP exe: `<mpiexec> -localonly -np {ncpu} <exe>
    i={input} memory={memory}`, GPU: `[cmd /c] <bat> {input} --out {out}`(장치·정밀도 인자는 실행기가 붙인다).
    경로에 공백이 있어도 되게 인자 목록으로 돌려준다."""
    solver = solver.strip()
    if not solver:
        return []
    if mode == "gpu":   # GPU Dyna(이슈 #34): <bat> <키파일> --out <잡 폴더>\gpu → gpu_fd/hist/meta 파일
        head = ["cmd", "/c", solver] if is_batch(solver) else [solver]
        return head + ["{input}", "--out", "{out}"]
    if is_batch(solver):
        return ["cmd", "/c", solver, "i={input}"]
    if mode == "mpp":
        return [mpiexec.strip() or "mpiexec", "-localonly", "-np", "{ncpu}", solver, "i={input}", "memory={memory}"]
    return [solver, "i={input}", "ncpu={ncpu}", "memory={memory}"]


def _is_mpiexec(part: str) -> bool:
    # 파일 이름은 '\\'·'/' 모두 구분자로(명령은 Windows 경로): POSIX Path("C:\\mpi\\mpiexec.exe").name은 전체 문자열이다
    return part.replace("\\", "/").rsplit("/", 1)[-1].lower().startswith("mpiexec")


def split_command(command: Sequence[str]) -> tuple[str, str]:
    """기존 명령 → (솔버 exe/배치, mpiexec). 알아볼 수 없으면 (첫 요소, "")."""
    cmd = [str(c) for c in command]
    if not cmd:
        return "", ""
    target = command_target(cmd)
    if _is_mpiexec(target):
        exe = next((c for c in cmd[1:] if c.lower().endswith(".exe")), "")
        return exe, target
    return target, ""


def kind_text(info: ExecutionProfileInfo) -> str:
    if info.executor == "in_process" or info.solver_ref.startswith("mock"):
        return MOCK_KIND
    if info.executor == REMOTE:
        return "원격 HPC"
    return info.solver_mode.upper() if info.solver_mode else "-"


def source_text(info: ExecutionProfileInfo) -> str:
    if info.source == "builtin":
        return "기본값(이 PC에서 바꿈)" if info.machine_override else "기본값"
    return "등록" if info.source == "machine" else "프로젝트"


def command_summary(command: Sequence[str]) -> str:
    """경로는 파일 이름만 보여 준다(툴팁에 전체)."""
    out = []
    for part in command:
        s = str(part)
        out.append(Path(s).name if ("\\" in s or "/" in s.lstrip("/")) else s)   # "/c" 같은 스위치는 그대로
    return " ".join(out)


class SolverProfileDialog(QDialog):
    """실행 프로필 등록·수정. `on_save(id, fields)`가 예외를 내면 대화상자에 표시하고 닫지 않는다."""

    def __init__(self, on_save: Callable[[str, dict], None], parent: QWidget | None = None, *,
                 profile_id: str = "", values: Mapping[str, object] | None = None, editing: bool = False,
                 verify_choices: Sequence[str] = (),
                 on_token: Callable[[str, str], None] | None = None,
                 on_check: Callable[[str, str, str, str], str] | None = None,
                 token_set: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("솔버 실행 설정 수정" if editing else "솔버 실행 설정 등록")
        self.setMinimumWidth(720)
        self._on_save = on_save
        self._on_token = on_token
        self._on_check = on_check
        self._token_set = token_set
        self._warned_missing = ""
        v = dict(values or {})
        self._initial_executor = str(v.get("executor", "local_process") or "local_process")
        self.where_combo = QComboBox()
        self.where_combo.addItem("이 PC", "local_process")
        self.where_combo.addItem("원격 HPC 게이트웨이(SLURM)", REMOTE)
        self.url_edit = QLineEdit(str(v.get("gateway_url", "") or ""))
        self.url_edit.setPlaceholderText("https://<게이트웨이 주소> (이 PC 설정에만 저장)")
        self.app_edit = QLineEdit(str(v.get("gateway_app", "") or "lsdyna"))
        self.app_edit.setMaximumWidth(200)
        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.Password)
        self.token_edit.setPlaceholderText("저장됨 · 바꿀 때만 입력" if token_set else
                                           "게이트웨이 포털 'API 토큰' 화면에서 발급한 개인 토큰(PAT)")
        self.test_btn = QPushButton("연결 시험")
        self.test_label = QLabel("")
        self.test_label.setWordWrap(True)
        self.id_edit = QLineEdit(profile_id)
        self.id_edit.setPlaceholderText("예: dyna_r16_mpp (영소문자·숫자·_)")
        self.id_edit.setValidator(QRegularExpressionValidator(QRegularExpression(ID_PATTERN), self))
        self.id_edit.setReadOnly(editing)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("SMP (공유 메모리)", "smp")
        self.mode_combo.addItem("MPP (MPI 병렬)", "mpp")
        self.mode_combo.addItem("GPU (GPU Dyna)", "gpu")
        self.device_edit = QLineEdit()
        self.device_edit.setPlaceholderText("비우면 기본 GPU (예: cuda:1)")
        self.device_edit.setMaximumWidth(200)
        self.precision_combo = QComboBox()
        self.precision_combo.addItem("혼합 정밀도 (기본, 빠름)", "mixed")
        self.precision_combo.addItem("FP64 (검증용, 느림)", "fp64")
        self.verify_combo = QComboBox()
        self.verify_combo.setEditable(True)
        for vid in verify_choices:
            self.verify_combo.addItem(vid)
        self.solver_edit = QLineEdit()
        self.solver_edit.setPlaceholderText(r"예: C:\LSDYNA\ls-dyna_smp_d.exe 또는 D:\matfit\run_lsdyna_mpp.bat")
        self.solver_browse = QPushButton("찾아보기...")
        self.mpiexec_edit = QLineEdit()
        self.mpiexec_edit.setPlaceholderText("비우면 PATH의 mpiexec")
        self.mpiexec_browse = QPushButton("찾아보기...")
        self.ncpu_spin = QSpinBox()
        self.ncpu_spin.setRange(1, 256)
        self.memory_edit = QLineEdit()
        self.memory_edit.setPlaceholderText("예: 200m")
        self.jobs_spin = QSpinBox()
        self.jobs_spin.setRange(1, 256)
        for sp in (self.ncpu_spin, self.jobs_spin):
            sp.setMaximumWidth(140)
        self.memory_edit.setMaximumWidth(140)
        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        theme.muted(self.hint_label)
        self.manual_check = QCheckBox("명령 직접 편집(고급)")
        self.command_edit = QPlainTextEdit()
        self.command_edit.setFixedHeight(130)
        theme.style_code(self.command_edit, "한 줄에 인자 하나. 자리표시 {input} {ncpu} {memory}")
        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        theme.set_tone(self.error_label, "danger")
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("저장")
        self.buttons.button(QDialogButtonBox.Cancel).setText("취소")
        theme.set_role("primary", self.buttons.button(QDialogButtonBox.Save))

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        form.addRow("설정 ID", self.id_edit)
        form.addRow("실행 위치", self.where_combo)
        form.addRow("게이트웨이 주소", self.url_edit)
        form.addRow("앱", self.app_edit)
        trow = QHBoxLayout()
        trow.addWidget(self.token_edit, 1)
        trow.addWidget(self.test_btn)
        form.addRow("개인 토큰(PAT)", trow)
        self._token_row = trow
        form.addRow("", self.test_label)
        form.addRow("종류", self.mode_combo)
        srow = QHBoxLayout()
        srow.addWidget(self.solver_edit, 1)
        srow.addWidget(self.solver_browse)
        form.addRow("솔버 실행 파일 또는 배치(.exe/.bat/.cmd)", srow)
        self._solver_row = srow
        mrow = QHBoxLayout()
        mrow.addWidget(self.mpiexec_edit, 1)
        mrow.addWidget(self.mpiexec_browse)
        form.addRow("mpiexec (MPP .exe)", mrow)
        self._mpi_row = mrow
        form.addRow("작업당 코어(ncpu)", self.ncpu_spin)
        form.addRow("메모리(memory)", self.memory_edit)
        form.addRow("GPU 장치(--device)", self.device_edit)
        form.addRow("GPU 정밀도", self.precision_combo)
        form.addRow("LS-DYNA 검증용 설정", self.verify_combo)
        form.addRow("최대 동시 작업 수", self.jobs_spin)
        self._form = form
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        lay.addLayout(form)
        lay.addWidget(self.hint_label)
        head = QHBoxLayout()
        cap = QLabel("실행 명령 미리보기")
        cap.setStyleSheet("font-weight:700;")
        self._command_cap = cap
        head.addWidget(cap)
        head.addStretch(1)
        head.addWidget(self.manual_check)
        lay.addLayout(head)
        lay.addWidget(self.command_edit)
        lay.addWidget(self.error_label)
        lay.addWidget(self.buttons)

        # 값 채우기(수정: 기존 명령에서 파일 경로를 되살리고, 자동 생성과 다르면 직접 편집으로 둔다)
        mode = str(v.get("solver_mode", "smp"))
        remote = self._initial_executor == REMOTE
        self.where_combo.setCurrentIndex(max(0, self.where_combo.findData(self._initial_executor)))
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(mode)))
        self.ncpu_spin.setValue(int(v.get("ncpu", 128 if remote else 4 if mode == "smp" else 2)))  # type: ignore[arg-type]
        self.memory_edit.setText(str(v.get("memory", "2000m" if remote else "200m")))
        self.jobs_spin.setValue(int(v.get("max_parallel_jobs", 1)))                 # type: ignore[arg-type]
        self.device_edit.setText(str(v.get("gpu_device", "") or ""))
        self.precision_combo.setCurrentIndex(max(0, self.precision_combo.findData(str(v.get("gpu_precision", "mixed")))))
        self.verify_combo.setCurrentText(str(v.get("verify_profile", "") or (verify_choices[0] if verify_choices else "")))
        existing = [str(c) for c in (v.get("solver_command") or ())]                # type: ignore[union-attr]
        solver, mpi = split_command(existing)
        self.solver_edit.setText(solver)
        self.mpiexec_edit.setText(mpi)
        if existing and existing != build_command(solver, mode, mpi):
            self.manual_check.setChecked(True)
            self.command_edit.setPlainText("\n".join(existing))

        self.solver_browse.clicked.connect(self._browse_solver)
        self.mpiexec_browse.clicked.connect(self._browse_mpiexec)
        self.test_btn.clicked.connect(self.check_connection)
        self.where_combo.currentIndexChanged.connect(self._where_changed)
        for sig in (self.solver_edit.textChanged, self.mpiexec_edit.textChanged, self.mode_combo.currentIndexChanged):
            sig.connect(lambda *_a: self._update())
        self.manual_check.toggled.connect(lambda *_a: self._update())
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        self._update()

    # ---------------------------------------------------------------- 상태
    def mode(self) -> str:
        return str(self.mode_combo.currentData())

    def remote(self) -> bool:
        return self.where_combo.currentData() == REMOTE

    def _where_changed(self) -> None:
        if self.remote():                       # 게이트웨이 앱 기본값: 1잡 = 노드 1대(128코어), 메모리 2000m
            if self.mode() == "gpu":
                self.mode_combo.setCurrentIndex(self.mode_combo.findData("mpp"))
            self.ncpu_spin.setValue(128)
            if not self.memory_edit.text().strip() or self.memory_edit.text().strip() == "200m":
                self.memory_edit.setText("2000m")
        self._update()

    def auto_command(self) -> list[str]:
        return build_command(self.solver_edit.text(), self.mode(), self.mpiexec_edit.text())

    def command(self) -> list[str]:
        if self.manual_check.isChecked():
            return [ln.strip() for ln in self.command_edit.toPlainText().splitlines() if ln.strip()]
        return self.auto_command()

    def _update(self) -> None:
        solver = self.solver_edit.text().strip()
        batch = is_batch(solver)
        remote = self.remote()
        gpu = self.mode() == "gpu" and not remote
        needs_mpi = self.mode() == "mpp" and bool(solver) and not batch
        self.mpiexec_edit.setEnabled(needs_mpi)
        self.mpiexec_browse.setEnabled(needs_mpi)
        # GPU: ncpu·메모리·mpiexec는 쓰지 않고 장치·정밀도·검증 프로필을 받는다
        # 원격: 솔버 파일·명령 대신 게이트웨이 주소·앱·토큰(코어·메모리는 게이트웨이 잡 인자)
        local = not remote
        for row, show in ((self.url_edit, remote), (self.app_edit, remote), (self._token_row, remote),
                          (self.test_label, remote), (self.mode_combo, local),
                          (self._solver_row, local), (self._mpi_row, local and not gpu),
                          (self.ncpu_spin, not gpu), (self.memory_edit, not gpu),
                          (self.device_edit, gpu), (self.precision_combo, gpu), (self.verify_combo, gpu)):
            self._form.setRowVisible(row, show)
        for w in (self._command_cap, self.manual_check, self.command_edit):
            w.setVisible(local)
        self._form.labelForField(self.jobs_spin).setText("동시 해석 수(= 점유 노드 수)" if remote else "최대 동시 작업 수")
        if remote:
            hint = ("원격 HPC: 해석 입력 파일을 main.k 하나로 합쳐 게이트웨이에 올리고 SLURM 작업으로 실행 요청한 뒤 20초마다 상태를 확인합니다. "
                    "끝나면 결과를 읽는 데 필요한 파일(binout·d3hsp 등)만 받아 옵니다(d3plot은 받지 않음). "
                    "개인 토큰은 처음 한 번만 넣으면 되고, 작업마다 필요한 업로드 허가는 자동으로 발급받습니다. "
                    "실행 중 토큰이 만료되면 여기서 새 PAT를 넣으면 진행 중인 SLURM 작업을 이어서 받습니다.")
        elif gpu:
            hint = ("GPU Dyna는 <배치> {input} --out {out}으로 실행하고 결과(gpu_hist.csv)를 접촉력·강체 변위로 읽습니다. "
                    "장치·정밀도 인자는 실행 때 붙습니다. 최적화가 끝나면 확정 카드를 'LS-DYNA 검증용 설정'으로 다시 풀어 "
                    "GPU 결과와의 차이를 알려 줍니다(실행 화면에서 끌 수 있음).")
        elif batch:
            hint = (f"배치 파일은 cmd /c <배치> i={{input}}으로 실행합니다. 코어 수(ncpu)는 환경 변수 {NCPU_ENV}로 "
                    "배치에 전달되고, 메모리는 배치 안의 값을 씁니다.")
        elif needs_mpi:
            hint = "MPP .exe는 mpiexec -localonly -np {ncpu}로 실행합니다(mpiexec를 비우면 PATH에서 찾습니다)."
        elif solver:
            hint = "SMP .exe는 i={input} ncpu={ncpu} memory={memory} 인자로 실행합니다."
        else:
            hint = "솔버 실행 파일(.exe) 또는 배치(.bat/.cmd)를 고르면 실행 명령을 자동으로 만듭니다."
        self.hint_label.setText(hint)
        manual = self.manual_check.isChecked()
        self.command_edit.setReadOnly(not manual)
        if not manual:
            self.command_edit.setPlainText("\n".join(self.auto_command()))
        self._warned_missing = ""
        self.error_label.setText("")

    def _browse_solver(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "솔버 실행 파일 또는 배치", self.solver_edit.text(), SOLVER_FILTER)
        if f:
            self.solver_edit.setText(str(Path(f)))

    def _browse_mpiexec(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "mpiexec 선택", self.mpiexec_edit.text(), MPIEXEC_FILTER)
        if f:
            self.mpiexec_edit.setText(str(Path(f)))

    def fields(self) -> dict:
        if self.remote():
            return {"executor": REMOTE, "solver_mode": "mpp", "solver_command": [],
                    "gateway_url": self.url_edit.text().strip(), "gateway_app": self.app_edit.text().strip(),
                    "ncpu": int(self.ncpu_spin.value()), "memory": self.memory_edit.text().strip(),
                    "max_parallel_jobs": int(self.jobs_spin.value())}
        back = {"executor": "local_process", "gateway_url": ""} if self._initial_executor == REMOTE else {}
        return {**back, **self._local_fields()}

    def _local_fields(self) -> dict:
        if self.mode() == "gpu":
            return {"solver_mode": "gpu", "solver_command": self.command(),
                    "max_parallel_jobs": int(self.jobs_spin.value()),
                    "gpu_device": self.device_edit.text().strip(),
                    "gpu_precision": str(self.precision_combo.currentData()),
                    "verify_profile": self.verify_combo.currentText().strip()}
        return {"solver_mode": self.mode(), "solver_command": self.command(), "ncpu": int(self.ncpu_spin.value()),
                "memory": self.memory_edit.text().strip(), "max_parallel_jobs": int(self.jobs_spin.value())}

    def check_connection(self) -> bool:
        """[연결 시험]: 업로드 티켓을 하나 발급받아 주소·토큰을 확인한다(토큰을 비우면 저장된 토큰)."""
        if self._on_check is None:
            self.test_label.setText("이 화면에서는 연결 시험을 할 수 없습니다.")
            theme.set_tone(self.test_label, "warning")
            return False
        try:
            msg = self._on_check(self.url_edit.text().strip(), self.app_edit.text().strip(),
                                 self.token_edit.text().strip(), self.id_edit.text().strip())
        except Exception as e:  # noqa: BLE001
            self.test_label.setText(describe_error(e))
            theme.set_tone(self.test_label, "danger")
            return False
        self.test_label.setText(msg)
        theme.set_tone(self.test_label, "success")
        return True

    def _save_remote(self, pid: str) -> bool:
        url = self.url_edit.text().strip()
        token = self.token_edit.text().strip()
        if not url.lower().startswith("https://"):
            self.error_label.setText("게이트웨이 주소를 https://로 시작하게 입력하세요.")
            return False
        if not token and not self._token_set:
            self.error_label.setText("개인 토큰(PAT)을 입력하세요. 게이트웨이 포털 'API 토큰' 화면에서 발급받습니다.")
            return False
        if token and self._on_token is None:
            self.error_label.setText("이 화면에서는 토큰을 저장할 수 없습니다.")
            return False
        try:
            self._on_save(pid, self.fields())
            if token and self._on_token is not None:
                self._on_token(pid, token)
        except Exception as e:  # noqa: BLE001
            self.error_label.setText(describe_error(e))
            return False
        self.accept()
        return True

    def save(self) -> bool:
        """저장. 솔버 파일이 없으면 한 번 경고하고, 다시 누르면 그대로 저장한다."""
        pid = self.id_edit.text().strip()
        if not re.fullmatch(ID_PATTERN, pid):
            self.error_label.setText("설정 ID를 영소문자·숫자·_로 입력하세요(첫 글자는 영소문자·숫자).")
            return False
        if self.remote():
            return self._save_remote(pid)
        cmd = self.command()
        if not cmd:
            self.error_label.setText("솔버 실행 파일 또는 배치를 고르세요.")
            return False
        target = command_target(cmd)
        missing = [p for p in (target, *([cmd[0]] if _is_mpiexec(cmd[0]) and cmd[0] != target else []))
                   if ("\\" in p or "/" in p) and not Path(p).is_file()]
        key = "|".join(missing)
        if missing and self._warned_missing != key:
            self._warned_missing = key
            self.error_label.setText("파일이 없습니다: " + ", ".join(missing) +
                                     "\n다른 컴퓨터용 경로라면 [저장]을 한 번 더 누르면 그대로 저장합니다.")
            return False
        try:
            self._on_save(pid, self.fields())
        except Exception as e:  # noqa: BLE001
            self.error_label.setText(describe_error(e))
            return False
        self.accept()
        return True


class SolverProfilePanel(QWidget):
    """'솔버 실행 프로필' 카드: 목록(이름·종류·출처·상태·명령) + 등록·수정·삭제(초기화)·이 프로필 사용."""

    use_requested = Signal(str)
    changed = Signal()

    def __init__(self, catalog: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._catalog = catalog
        self.infos: list[ExecutionProfileInfo] = []
        # 확인 대화상자(시험에서 바꿔 끼운다): 질문 → 예/아니오
        self.confirm: Callable[[str], bool] = lambda text: QMessageBox.question(
            self, "솔버 실행 설정", text) == QMessageBox.Yes
        self.dialog: SolverProfileDialog | None = None
        self.table = theme.Table(COLUMNS, "솔버 실행 설정이 없습니다.")
        self.table.setMinimumHeight(260)
        self.add_btn = QPushButton("등록...")
        self.edit_btn = QPushButton("수정...")
        self.delete_btn = QPushButton("삭제")
        self.use_btn = QPushButton("이 설정 사용")
        theme.set_role("primary", self.add_btn)
        self.location_label = QLabel("")
        self.location_label.setWordWrap(True)
        self.location_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        theme.muted(self.location_label)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        card, cl = theme.card("솔버 실행 설정",
                              "LS-DYNA 실행 방법(이 PC의 실행 파일·배치·코어 수, 또는 원격 HPC 게이트웨이)을 이름을 붙여 등록하고 "
                              "목록에서 골라 씁니다. "
                              "기본 제공 설정은 지울 수 없고, 같은 이름으로 등록한 값은 [초기화]로 되돌립니다.", spacing=8)
        cl.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(self.add_btn)
        row.addWidget(self.edit_btn)
        row.addWidget(self.delete_btn)
        row.addStretch(1)
        row.addWidget(self.use_btn)
        cl.addLayout(row)
        cl.addWidget(self.location_label)
        cl.addWidget(self.message)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(card, 1)

        self.add_btn.clicked.connect(self.register)
        self.edit_btn.clicked.connect(self.edit_selected)
        self.delete_btn.clicked.connect(self.delete_selected)
        self.use_btn.clicked.connect(self._use)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.itemDoubleClicked.connect(lambda _it: self._use())
        self.refresh()

    # ---------------------------------------------------------------- 목록
    def available(self) -> bool:
        return hasattr(self._catalog, "list_execution_profiles")

    def set_catalog(self, catalog: object) -> None:
        self._catalog = catalog
        self.refresh()

    def refresh(self, select: str | None = None) -> None:
        keep = select or self.current_id()
        self.infos = []
        if self.available():
            try:
                self.infos = list(self._catalog.list_execution_profiles())   # type: ignore[attr-defined]
            except Exception as e:  # noqa: BLE001
                self.message.setText(describe_error(e))
        loc = ""
        if hasattr(self._catalog, "machine_profile_location"):
            loc = str(self._catalog.machine_profile_location())               # type: ignore[attr-defined]
        self.location_label.setText(f"등록 위치(이 PC 설정): {loc}" if loc else
                                    "이 PC 설정 파일 위치를 알 수 없어 등록할 수 없습니다.")
        self.table.setRowCount(len(self.infos))
        faint = QColor(theme.TEXT_FAINT)
        for r, info in enumerate(self.infos):
            remote = info.executor == REMOTE
            if info.error:
                status, kind = f"오류: {info.error}", "danger"
            elif remote:
                status, kind = REMOTE_STATUS_TEXT.get(info.command_status, (info.command_status, "neutral"))
            else:
                status, kind = STATUS_TEXT.get(info.command_status, (info.command_status, "neutral"))
            if remote:
                cmd = f"게이트웨이 앱 {info.gateway_app} · {info.ncpu}코어 · 동시 해석 {info.max_parallel_jobs}개"
            else:
                cmd = command_summary(info.solver_command) if info.solver_command else (
                    "(시험용 가상 솔버: 명령 없음)" if info.command_status == "none" else "(명령 없음)")
            cells = (info.profile_id, kind_text(info) if not info.error else "-", source_text(info), status, cmd)
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if c == 0:
                    it.setData(Qt.UserRole, info.profile_id)
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                if c == 3:
                    it.setForeground(QColor(theme.BADGES[kind][1]))
                if c == 4:
                    it.setToolTip(info.gateway_url if remote else (" ".join(info.solver_command) or text))
                    if not info.solver_command and not remote:
                        it.setForeground(faint)
                self.table.setItem(r, c, it)
        row = next((i for i, info in enumerate(self.infos) if info.profile_id == keep), -1)
        if row >= 0:
            self.table.selectRow(row)
        self._selection_changed()

    def ids(self) -> list[str]:
        return [i.profile_id for i in self.infos]

    def current(self) -> ExecutionProfileInfo | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        r = rows[0].row()
        return self.infos[r] if 0 <= r < len(self.infos) else None

    def current_id(self) -> str | None:
        cur = self.current()
        return cur.profile_id if cur else None

    def select(self, profile_id: str) -> None:
        row = next((i for i, info in enumerate(self.infos) if info.profile_id == profile_id), -1)
        if row >= 0:
            self.table.selectRow(row)

    def _selection_changed(self) -> None:
        cur = self.current()
        can = self.available() and hasattr(self._catalog, "save_machine_execution")
        self.add_btn.setEnabled(can)
        self.edit_btn.setEnabled(can and cur is not None and kind_text(cur) != MOCK_KIND)
        self.use_btn.setEnabled(cur is not None)
        if cur is not None and cur.source == "builtin":
            self.delete_btn.setText("초기화")
            self.delete_btn.setEnabled(can and cur.machine_override)
        else:
            self.delete_btn.setText("삭제")
            self.delete_btn.setEnabled(can and cur is not None and cur.source == "machine")

    # ---------------------------------------------------------------- 동작
    def _save(self, pid: str, fields: dict) -> None:
        self._catalog.save_machine_execution(pid, fields)                      # type: ignore[attr-defined]

    def _gateway_hooks(self) -> dict:
        hooks: dict = {}
        if hasattr(self._catalog, "save_gateway_token"):
            hooks["on_token"] = self._catalog.save_gateway_token               # type: ignore[attr-defined]
        if hasattr(self._catalog, "check_gateway"):
            hooks["on_check"] = self._catalog.check_gateway                    # type: ignore[attr-defined]
        return hooks

    def open_dialog(self, info: ExecutionProfileInfo | None = None) -> SolverProfileDialog:
        """등록(info 없음) 또는 수정 대화상자를 만든다(모달 실행은 호출자가)."""
        choices = [i.profile_id for i in self.infos if not i.error and kind_text(i) in ("SMP", "MPP")]
        hooks = self._gateway_hooks()
        if info is None:
            dlg = SolverProfileDialog(self._save, self, verify_choices=choices, **hooks)
        else:
            values: dict = {"solver_mode": info.solver_mode, "solver_command": list(info.solver_command),
                            "ncpu": info.ncpu, "memory": info.memory, "max_parallel_jobs": info.max_parallel_jobs,
                            "gpu_device": info.gpu_device, "gpu_precision": info.gpu_precision,
                            "verify_profile": info.verify_profile, "executor": info.executor,
                            "gateway_url": info.gateway_url, "gateway_app": info.gateway_app or "lsdyna"}
            try:
                values.update(self._catalog.machine_execution_entry(info.profile_id))  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                pass
            dlg = SolverProfileDialog(self._save, self, profile_id=info.profile_id, values=values, editing=True,
                                      verify_choices=choices, token_set=info.token_set, **hooks)
        self.dialog = dlg
        return dlg

    def _after_dialog(self, dlg: SolverProfileDialog, verb: str) -> None:
        pid = dlg.id_edit.text().strip()
        self.refresh(select=pid)
        self.message.setText(f"{pid}: {verb}했습니다.")
        self.changed.emit()

    def register(self) -> None:
        dlg = self.open_dialog()
        if dlg.exec() == QDialog.Accepted:
            self._after_dialog(dlg, "등록")

    def edit_selected(self) -> None:
        cur = self.current()
        if cur is None:
            return
        dlg = self.open_dialog(cur)
        if dlg.exec() == QDialog.Accepted:
            self._after_dialog(dlg, "수정")

    def delete_selected(self) -> bool:
        cur = self.current()
        if cur is None:
            return False
        reset = cur.source == "builtin"
        q = (f"기본 제공 설정 {cur.profile_id}에 등록한 값을 지우고 내장 값으로 되돌릴까요?" if reset else
             f"등록한 설정 {cur.profile_id}을(를) 삭제할까요? (솔버 파일은 지우지 않습니다)")
        if not self.confirm(q):
            return False
        try:
            self._catalog.delete_machine_execution(cur.profile_id)              # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return False
        self.refresh(select=cur.profile_id if reset else None)
        self.message.setText(f"{cur.profile_id}: " + ("내장 값으로 초기화했습니다." if reset else "삭제했습니다."))
        self.changed.emit()
        return True

    def _use(self) -> None:
        pid = self.current_id()
        if pid:
            self.use_requested.emit(pid)
