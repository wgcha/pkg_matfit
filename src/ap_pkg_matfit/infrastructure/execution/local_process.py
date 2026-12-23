"""로컬 프로세스 실행기: 잡 폴더를 cwd로 솔버 자식 프로세스를 띄우고 폴링·타임아웃·트리 종료를 한다.

Windows에서는 솔버·taskkill 모두 콘솔 창 없이 띄운다(`win_console`). 솔버 출력은 잡 폴더의 로그 파일로 간다.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import IO, Callable

from ap_pkg_matfit.application.ports import (
    NCPU_ENV, Clock, ExecutionProfile, JobHandle, JobSpec, JobState, JobStatus,
)
from ap_pkg_matfit.domain.errors import ErrorCode

from ..files.project_files import LocalProjectFiles
from .frozen_app import external_dll_search, external_env
from .win_console import CREATE_NEW_PROCESS_GROUP, no_window

STDOUT_LOG = "solver.stdout.log"
STDERR_LOG = "solver.stderr.log"
DONE_FILE = "done.json"
_EXTRA_LOGS = ("messag", "d3hsp")
GPU_PREFIX = "gpu"                       # GPU Dyna `--out <잡 폴더>/gpu` → gpu_fd.csv·gpu_hist.csv·gpu_meta.json
GPU_HIST = f"{GPU_PREFIX}_hist.csv"
GPU_SECFORC = f"{GPU_PREFIX}_secforc.csv"   # 센서 단면력(덱이 secforc를 요구할 때만)
_KILL_WAIT_S = 10.0
_IS_WINDOWS = sys.platform == "win32"


@dataclass
class _Job:
    spec: JobSpec
    proc: subprocess.Popen | None
    started_mono: float
    started_utc: str
    out: IO[bytes] | None
    err: IO[bytes] | None
    status: JobStatus | None = None     # 확정된 최종 상태


def gpu_args(profile: ExecutionProfile, command: list[str] | tuple[str, ...] = ()) -> list[str]:
    """GPU 프로필 설정에서 오는 인자(`--device`, `--fp64`). 명령에 이미 있으면 다시 붙이지 않는다."""
    have = {str(c) for c in command}
    out: list[str] = []
    if profile.gpu_device and "--device" not in have:
        out += ["--device", profile.gpu_device]
    if profile.gpu_precision == "fp64" and "--fp64" not in have:
        out.append("--fp64")
    return out


def _command(profile: ExecutionProfile, input_name: str, workdir: str = "") -> list[str]:
    subs = {"{input}": input_name, "{ncpu}": str(profile.ncpu), "{memory}": profile.memory,
            "{workdir}": workdir, "{out}": os.path.join(workdir, GPU_PREFIX) if workdir else GPU_PREFIX}
    out = []
    for part in profile.solver_command:
        for k, v in subs.items():
            part = part.replace(k, v)
        out.append(part)
    if profile.solver_mode == "gpu" and out:
        out += gpu_args(profile, out)
    return out


def _last_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""


def _kill_tree(pid: int) -> None:
    """프로세스 트리 강제 종료 (Windows: taskkill /T /F, POSIX: 프로세스 그룹 SIGKILL)."""
    if _IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False,
                       creationflags=no_window())
    else:  # pragma: no cover - Windows 대상
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


class LocalProcessExecutor:  # JobExecutor
    def __init__(self, files: LocalProjectFiles, profile: ExecutionProfile, clock: Clock,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self._files = files
        self._profile = profile
        self._clock = clock
        self._mono = monotonic
        self._jobs: dict[tuple[str, int | None], _Job] = {}
        self._patterns = tuple(re.compile(p) for p in profile.license_patterns)

    # -------------------------------------------------------------- 내부

    def _close(self, job: _Job) -> None:
        for f in (job.out, job.err):
            if f is not None and not f.closed:
                f.close()

    def _done(self, job: _Job, status: JobStatus) -> JobStatus:
        self._close(job)
        job.status = status
        self._files.write_json_atomic(f"{job.spec.workdir.path}/{DONE_FILE}", {
            "job_id": job.spec.job_id, "pid": job.proc.pid if job.proc else None,
            "exit_code": status.exit_code, "state": status.state.value,
            "error_code": None if status.error_code is None else str(status.error_code),
            "started_utc": job.started_utc, "finished_utc": self._clock.now_utc(), "detail": status.detail,
        }, kind="done")
        return status

    def _logs(self, job: _Job) -> str:
        texts = []
        root = self._files.root
        for name in (STDOUT_LOG, STDERR_LOG, *_EXTRA_LOGS):
            p = root.joinpath(*job.spec.workdir.path.split("/"), name)
            if p.is_file():
                texts.append(p.read_bytes().decode("utf-8", errors="replace"))
        return "\n".join(texts)

    def _missing_outputs(self, job: _Job) -> list[str]:
        """덱 OutputMapping 채널이 요구하는 솔버 출력 파일(rcforc·rbdout 등) 중 잡 폴더에 없는 것."""
        wd = self._files.root.joinpath(*job.spec.workdir.path.split("/"))
        if self._profile.solver_mode == "gpu":
            need = [GPU_HIST]
            if any(c.source == "secforc" for c in job.spec.deck.output_mapping.channels):
                need.append(GPU_SECFORC)
        else:
            need = sorted({c.source for c in job.spec.deck.output_mapping.channels})
        return [n for n in need if not (wd / n).is_file()]

    def _terminate(self, job: _Job) -> bool:
        """트리 종료 후 최대 10 s 종료 확인."""
        proc = job.proc
        if proc is None:
            return True
        _kill_tree(proc.pid)
        try:
            proc.wait(timeout=_KILL_WAIT_S)
        except subprocess.TimeoutExpired:
            return False
        return True

    # -------------------------------------------------------------- 공개

    def submit(self, spec: JobSpec) -> JobHandle:
        workdir = self._files.root.joinpath(*spec.workdir.path.split("/"))
        workdir.mkdir(parents=True, exist_ok=True)
        input_name = spec.deck.main.path.rsplit("/", 1)[-1]
        cmd = _command(self._profile, input_name, str(workdir))
        now = self._clock.now_utc()
        out = open(workdir / STDOUT_LOG, "wb")
        err = open(workdir / STDERR_LOG, "wb")
        kwargs: dict = {}
        if _IS_WINDOWS:
            kwargs["creationflags"] = no_window(CREATE_NEW_PROCESS_GROUP)   # 검은 콘솔 창 없이(손자도 상속)
        else:  # pragma: no cover
            kwargs["start_new_session"] = True
        try:
            if not cmd:
                raise OSError("solver_command가 비어 있다")
            env = external_env()                      # 기존 환경 상속 + 코어 수(배치 파일이 읽는다)
            env[NCPU_ENV] = str(self._profile.ncpu)
            with external_dll_search():
                proc = subprocess.Popen(cmd, cwd=str(workdir), stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                                        env=env, **kwargs)
        except OSError as e:
            job = _Job(spec, None, self._mono(), now, out, err)
            self._jobs[(spec.job_id, None)] = job
            self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.NOT_FOUND, f"솔버 시작 실패: {e}"))
            return JobHandle(spec.job_id, None, now)
        job = _Job(spec, proc, self._mono(), now, out, err)
        self._jobs[(spec.job_id, proc.pid)] = job
        return JobHandle(spec.job_id, proc.pid, now)

    def poll(self, handle: JobHandle) -> JobStatus:
        job = self._jobs.get((handle.job_id, handle.pid))
        if job is None:
            return JobStatus(JobState.UNKNOWN, None, None, "이 실행기가 시작한 해석이 아니다")
        if job.status is not None:
            return job.status
        assert job.proc is not None
        code = job.proc.poll()
        if code is None:
            if self._mono() - job.started_mono > job.spec.timeout_s:
                ok = self._terminate(job)
                if not ok:
                    return self._done(job, JobStatus(JobState.UNKNOWN, None, ErrorCode.SOLVER_TIMEOUT,
                                                     "타임아웃 후 종료 확인 실패"))
                return self._done(job, JobStatus(JobState.FAILED, job.proc.returncode, ErrorCode.SOLVER_TIMEOUT,
                                                 f"타임아웃 {job.spec.timeout_s} s"))
            return JobStatus(JobState.RUNNING)
        self._close(job)
        if code == 0:
            missing = self._missing_outputs(job)
            if missing and any(p.search(self._logs(job)) for p in self._patterns):
                # 종료 코드 0이어도 필수 출력이 없고 로그가 라이선스 불가면 재시도 가능한 라이선스 대기로 분류
                return self._done(job, JobStatus(JobState.FAILED, 0, ErrorCode.LICENSE_UNAVAILABLE,
                                                 f"라이선스 불가(종료 0, 출력 없음: {','.join(missing)})"))
            return self._done(job, JobStatus(JobState.FINISHED, 0))
        logs = self._logs(job)
        if any(p.search(logs) for p in self._patterns):
            return self._done(job, JobStatus(JobState.FAILED, code, ErrorCode.LICENSE_UNAVAILABLE, "라이선스 불가"))
        detail = f"종료 코드 {code}"
        if self._profile.solver_mode == "gpu":       # GPU Dyna는 지원하지 않는 키워드 등을 콘솔 마지막 줄에 남긴다
            last = _last_line(logs)
            detail += f": {last}" if last else ""
        return self._done(job, JobStatus(JobState.FAILED, code, ErrorCode.NUMERICAL_FAILURE, detail))

    def cancel(self, handle: JobHandle) -> None:
        job = self._jobs.get((handle.job_id, handle.pid))
        if job is None or job.status is not None:
            return
        if job.proc is not None and job.proc.poll() is None:
            ok = self._terminate(job)
            if not ok:
                self._done(job, JobStatus(JobState.UNKNOWN, None, ErrorCode.CANCELLED, "취소 후 종료 확인 실패"))
                return
        self._done(job, JobStatus(JobState.CANCELLED, job.proc.returncode if job.proc else None,
                                  ErrorCode.CANCELLED, "취소"))
