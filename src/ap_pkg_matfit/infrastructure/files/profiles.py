"""프로필 카탈로그: 내장 `resources/profiles/<kind>/<id>.json`, 프로젝트 `config/profiles/<kind>/<id>.json`이 덮어씀."""
from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Mapping, Sequence

from ap_pkg_matfit.application.ports import (
    ExecutionProfile, ExecutionProfileInfo, ValidationProfile, command_target, watch_profile_issues,
)
from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.objectives import GatePolicy, MetricSpec, ObjectiveSpec

from ..execution import remote_gateway
from .replacing import attempts

BUILTIN_PROFILES = Path(__file__).resolve().parents[2] / "resources" / "profiles"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.@-]{0,63}$")


def _make(cls, data: dict, path: str):
    names = {f.name: f for f in dataclasses.fields(cls)}
    extra = sorted(set(data) - set(names))
    if extra:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: 알 수 없는 항목 {extra}")
    kw = {k: tuple(v) if isinstance(v, list) else v for k, v in data.items()}
    try:
        return cls(**kw)
    except TypeError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: {e}") from e


_EXECUTORS = ("local_process", "in_process", "remote_gateway")
_APP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _check_execution(p: ExecutionProfile, path: str) -> None:
    if not (10.0 <= p.license_wait_s <= 600.0):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: 10 ≤ license_wait_s ≤ 600")
    if p.executor not in _EXECUTORS:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: 지원하지 않는 실행기 {p.executor}")
    if p.executor == "remote_gateway":
        if p.solver_mode == "gpu":
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: 원격 HPC 게이트웨이는 GPU 모드를 쓸 수 없다")
        if p.gateway_url and not p.gateway_url.lower().startswith("https://"):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: gateway_url은 https://로 시작해야 한다")
        if not _APP_RE.fullmatch(p.gateway_app):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: gateway_app 형식 오류: {p.gateway_app!r}")
    if p.solver_mode not in _TEMPLATE_BY_MODE:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: solver_mode는 smp·mpp·gpu: {p.solver_mode!r}")
    if p.gpu_precision not in ("mixed", "fp64"):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: gpu_precision은 mixed 또는 fp64: {p.gpu_precision!r}")
    if p.verify_profile and not _ID_RE.fullmatch(p.verify_profile):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: verify_profile 형식 오류: {p.verify_profile!r}")
    bad = watch_profile_issues(p)                  # 원격 HPC 감시자 필드(단계 23)
    if bad:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: {bad[0][1]}",
                          issues=tuple(Issue(ErrorCode.INVALID_INPUT, f, m) for f, m in bad))


MACHINE_PROFILE_ENV = "AP_PKG_MATFIT_MACHINE_PROFILE"
MACHINE_PROFILE_FILE = "machine_profile.json"
MACHINE_PATH_FIELD = "solver_command"   # 머신 경로: 머신 프로필·내장 실행 프로필에서만 받는다
GATEWAY_URL_FIELD = "gateway_url"       # 원격 HPC 주소도 머신 프로필에서만(프로젝트 설정 불가, 단계 21)
REMOTE_TEMPLATE = "remote_hpc"          # executor=remote_gateway 새 등록 id의 내장 기본값
# 머신 안전 한도(상한)를 걸 수 있는 실행 프로필 필드
_LIMIT_FIELDS = ("ncpu", "max_parallel_jobs", "job_timeout_s", "max_attempts", "license_max_retries")
DEFAULT_MPP_PROFILE = "local_dyna_mpp"   # 명령이 비어 있으면 저장소 dyna/run_lsdyna_mpp.bat을 쓴다
MPP_BATCH_NAME = "run_lsdyna_mpp.bat"
_TEMPLATE_BY_MODE = {"smp": "local_dyna", "mpp": "local_dyna_mpp", "gpu": "local_dyna_gpu"}   # 내장에 없는 등록 id의 기본값


def default_machine_profile_path() -> Path:
    """사용자별 기본 머신 프로필: `%APPDATA%\\ap_pkg_matfit\\machine_profile.json`(APPDATA 없으면
    `~/.ap_pkg_matfit/`). 사용자 설정(`user_settings.default_settings_path`)과 같은 폴더."""
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) / "ap_pkg_matfit" if appdata else Path.home() / ".ap_pkg_matfit"
    return base / MACHINE_PROFILE_FILE


def machine_profile_explicit() -> bool:
    """환경 변수로 머신 프로필을 지정했는가(지정했는데 파일이 없으면 오류, 기본 파일이 없으면 '머신 솔버 실행 설정 없음')."""
    return bool(os.environ.get(MACHINE_PROFILE_ENV))


def machine_profile_path() -> Path:
    """머신 프로필 JSON 경로: 환경 변수 `AP_PKG_MATFIT_MACHINE_PROFILE` → 사용자별 기본 파일."""
    p = os.environ.get(MACHINE_PROFILE_ENV)
    return Path(p) if p else default_machine_profile_path()


def default_mpp_batch() -> Path | None:
    """`dyna/run_lsdyna_mpp.bat`: 설치 폴더(frozen 실행 파일 옆) 또는 저장소 루트. 못 찾으면 None."""
    cands: list[Path] = []
    if getattr(sys, "frozen", False):
        cands.append(Path(sys.executable).resolve().parent / "dyna" / MPP_BATCH_NAME)
    parents = Path(__file__).resolve().parents
    if len(parents) > 4:                     # <저장소>/src/ap_pkg_matfit/infrastructure/files/profiles.py
        cands.append(parents[4] / "dyna" / MPP_BATCH_NAME)
    return next((p for p in cands if p.is_file()), None)


def batch_command(bat: Path | str) -> tuple[str, ...]:
    """배치 파일 실행 명령(코어 수는 실행기가 환경 변수 AP_PKG_MATFIT_NCPU로 넘긴다)."""
    return ("cmd", "/c", str(bat), "i={input}")


def _target_exists(target: str) -> bool:
    return bool(target) and (Path(target).is_file() or shutil.which(target) is not None)


def _objective(data: dict, objective_id: str, path: str) -> ObjectiveSpec:
    data = dict(data)
    data.setdefault("objective_id", objective_id)
    data["metrics"] = tuple(_make(MetricSpec, m, path) for m in data.get("metrics", ()))
    if "failure_rule" in data:
        data["failure_rule"] = _make(FailureRule, data["failure_rule"], path)
    return _make(ObjectiveSpec, data, path)


def _gate(data: dict, profile_id: str, policy: str, path: str) -> GatePolicy:
    data = dict(data)
    data.setdefault("profile_id", profile_id)
    data["policy"] = policy
    if policy not in ("stop", "continue_with_warning"):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 기준 미달 시 처리: {policy}")
    return _make(GatePolicy, data, path)


class FileProfileCatalog:  # ProfileCatalog, ExecutionProfileStore
    """실행 프로필 값 우선순위(설계서 §6): 프로그램 기본(dataclass 기본값·내장 JSON) → 머신 프로필
    (`defaults`, `execution.<id>`) → 프로젝트 `config/profiles/execution/<id>.json` → 이후 레시피·실행 요청이
    프로필 ID를 고른다. 머신 `limits`는 상한이며 어떤 상위 단계도 넘을 수 없다(넘으면 한도로 낮춤).

    머신 프로필 형식: `{"defaults": {필드: 값}, "execution": {"<id>": {필드: 값}}, "limits": {필드: 상한}}`.
    `machine_optional`이면 머신 프로필 파일이 없을 때 '머신 솔버 실행 설정 없음'으로 본다(사용자별 기본 파일).
    `default_mpp_command`는 `local_dyna_mpp`에 명령이 없을 때 쓰는 기본 명령(저장소 MPP 배치).
    """

    def __init__(self, project_root: Path, builtin_dir: Path = BUILTIN_PROFILES,
                 machine_file: Path | None = None, machine_optional: bool = False,
                 default_mpp_command: Sequence[str] = ()) -> None:
        self._root = Path(project_root)
        self._builtin = Path(builtin_dir)
        self._machine_file = machine_file
        self._machine_optional = machine_optional
        self._default_mpp = tuple(str(c) for c in default_mpp_command)

    def _machine(self) -> dict:
        if self._machine_file is None:
            return {}
        p = Path(self._machine_file)
        if not p.is_file():
            if self._machine_optional:
                return {}
            raise MatfitError(ErrorCode.NOT_FOUND, f"이 PC 설정 없음: {p}")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이 PC 설정 JSON 오류: {e}") from e
        if not isinstance(data, dict) or set(data) - {"defaults", "execution", "limits"}:
            raise MatfitError(ErrorCode.INVALID_INPUT, "이 PC 설정 형식 오류(defaults·execution·limits만 허용)")
        bad = sorted(set(data.get("limits", {})) - set(_LIMIT_FIELDS))
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이 PC 설정의 한도로 쓸 수 없는 필드: {bad}")
        return data

    def _file(self, base: Path, kind: str, pid: str) -> dict | None:
        p = base / kind / f"{pid}.json"
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{kind}/{pid}: JSON 오류 {e}") from e
        if not isinstance(data, dict):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{kind}/{pid}: 객체가 아니다")
        return data

    def _load(self, kind: str, pid: str) -> tuple[dict, str]:
        if not isinstance(pid, str) or not _ID_RE.fullmatch(pid):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"솔버 실행 설정 ID 형식 오류: {pid!r}")
        for base in (self._root / "config" / "profiles", self._builtin):
            p = base / kind / f"{pid}.json"
            if p.is_file():
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except json.JSONDecodeError as e:
                    raise MatfitError(ErrorCode.INVALID_INPUT, f"{kind}/{pid}: JSON 오류 {e}") from e
                if not isinstance(data, dict):
                    raise MatfitError(ErrorCode.INVALID_INPUT, f"{kind}/{pid}: 객체가 아니다")
                return data, f"{kind}/{pid}"
        raise MatfitError(ErrorCode.NOT_FOUND, f"솔버 실행 설정 없음: {kind}/{pid}", detail=(("kind", kind), ("id", pid)))

    def execution(self, profile_id: str) -> ExecutionProfile:
        if not isinstance(profile_id, str) or not _ID_RE.fullmatch(profile_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"솔버 실행 설정 ID 형식 오류: {profile_id!r}")
        path = f"execution/{profile_id}"
        machine = self._machine()
        builtin = self._file(self._builtin, "execution", profile_id)
        mine = machine.get("execution", {}).get(profile_id)
        project = self._file(self._root / "config" / "profiles", "execution", profile_id)
        if builtin is None and mine is None and project is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"솔버 실행 설정 없음: {path}",
                              detail=(("kind", "execution"), ("id", profile_id)))
        if project is not None and MACHINE_PATH_FIELD in project:
            # 머신 경로는 머신 프로필(또는 내장 실행 프로필)에서만 해석한다(설계서 §6). 프로젝트 설정은 거부.
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"{path}: 프로젝트 솔버 실행 설정에 {MACHINE_PATH_FIELD} 지정 불가(이 PC 설정에서 지정)",
                              issues=(Issue(ErrorCode.INVALID_INPUT, MACHINE_PATH_FIELD,
                                            f"config/profiles/{path}.json: 실행 파일 경로는 이 PC 설정에서만 지정한다"),))
        if project is not None and GATEWAY_URL_FIELD in project:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"{path}: 프로젝트 솔버 실행 설정에 {GATEWAY_URL_FIELD} 지정 불가(이 PC 설정에서 지정)",
                              issues=(Issue(ErrorCode.INVALID_INPUT, GATEWAY_URL_FIELD,
                                            f"config/profiles/{path}.json: 게이트웨이 주소는 이 PC 설정에서만 지정한다"),))
        data: dict = {}
        for layer in (builtin, machine.get("defaults"), mine, project):
            if layer:
                data.update(layer)
        data["profile_id"] = profile_id
        if profile_id == DEFAULT_MPP_PROFILE and not data.get(MACHINE_PATH_FIELD) and self._default_mpp:
            data[MACHINE_PATH_FIELD] = list(self._default_mpp)
        p: ExecutionProfile = _make(ExecutionProfile, data, path)
        for f, limit in sorted(machine.get("limits", {}).items()):   # 머신 안전 한도: 상한
            cur = getattr(p, f)
            if cur > limit:
                p = dataclasses.replace(p, **{f: type(cur)(limit)})
        _check_execution(p, path)
        return p

    # -------------------------------------------------------------- 머신 프로필 등록(ExecutionProfileStore)

    def _ids(self, base: Path) -> list[str]:
        d = base / "execution"
        return sorted(p.stem for p in d.glob("*.json") if _ID_RE.fullmatch(p.stem)) if d.is_dir() else []

    def list_execution_profiles(self) -> tuple[ExecutionProfileInfo, ...]:
        """내장 → 머신 등록 → 프로젝트 전용 순. 읽지 못한 프로필은 error에 이유를 담는다."""
        builtin = self._ids(self._builtin)
        try:
            machine_execs = dict(self._machine().get("execution", {}) or {})
            machine_err = ""
        except MatfitError as e:
            machine_execs, machine_err = {}, e.message
        project = self._ids(self._root / "config" / "profiles")
        order: list[tuple[str, str]] = [(i, "builtin") for i in builtin]
        order += [(i, "machine") for i in sorted(machine_execs) if i not in builtin]
        seen = {i for i, _ in order}
        order += [(i, "project") for i in project if i not in seen]
        out: list[ExecutionProfileInfo] = []
        for pid, source in order:
            override = source == "builtin" and pid in machine_execs
            if machine_err:
                out.append(ExecutionProfileInfo(pid, source, error=machine_err))  # type: ignore[arg-type]
                continue
            try:
                p = self.execution(pid)
            except MatfitError as e:
                out.append(ExecutionProfileInfo(pid, source, machine_override=override,  # type: ignore[arg-type]
                                                error=e.message))
                continue
            token_set = p.executor == "remote_gateway" and remote_gateway.token_saved(pid)
            if p.executor == "remote_gateway":
                status = "set" if (p.gateway_url and token_set) else "unset"
            elif p.executor != "local_process":
                status = "none"
            elif not p.solver_command:
                status = "unset"
            else:
                status = "set" if _target_exists(command_target(p.solver_command)) else "missing"
            out.append(ExecutionProfileInfo(
                pid, source, solver_ref=p.solver_ref, solver_mode=p.solver_mode,  # type: ignore[arg-type]
                executor=p.executor, solver_command=p.solver_command, ncpu=p.ncpu, memory=p.memory,
                max_parallel_jobs=p.max_parallel_jobs, machine_override=override,
                command_status=status, gpu_device=p.gpu_device, gpu_precision=p.gpu_precision,  # type: ignore[arg-type]
                verify_profile=p.verify_profile,
                gateway_url=p.gateway_url if p.executor == "remote_gateway" else "",
                gateway_app=p.gateway_app if p.executor == "remote_gateway" else "", token_set=token_set))
        return tuple(out)

    def machine_profile_location(self) -> str:
        return "" if self._machine_file is None else str(self._machine_file)

    def machine_execution_entry(self, profile_id: str) -> Mapping[str, object]:
        entry = self._machine().get("execution", {}).get(profile_id)
        return dict(entry) if isinstance(entry, dict) else {}

    def _write_machine(self, data: dict) -> None:
        if self._machine_file is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "이 PC 설정 경로가 없다")
        p = Path(self._machine_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        for attempt in attempts():
            with attempt:
                os.replace(tmp, p)

    def save_machine_execution(self, profile_id: str, fields: Mapping[str, object]) -> None:
        if not isinstance(profile_id, str) or not _ID_RE.fullmatch(profile_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"솔버 실행 설정 ID 형식 오류: {profile_id!r}")
        if self._machine_file is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "이 PC 설정 경로가 없다")
        allowed = {f.name for f in dataclasses.fields(ExecutionProfile)} - {"profile_id"}
        extra = sorted(set(fields) - allowed)
        if extra:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"솔버 실행 설정에 없는 필드: {extra}")
        mode = fields.get("solver_mode")
        if mode is not None and mode not in _TEMPLATE_BY_MODE:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"solver_mode는 smp·mpp·gpu: {mode!r}")
        raw = json.loads(json.dumps(self._machine()))           # 검증된 기존 내용의 사본(다른 키 보존)
        execs = raw.setdefault("execution", {})
        builtin = self._file(self._builtin, "execution", profile_id)
        entry = dict(execs.get(profile_id) or {})
        if builtin is None and not entry:       # 내장에 없는 새 id: 종류별 내장 값(솔버·실행기·라이선스 등)을 복사
            tid = REMOTE_TEMPLATE if fields.get("executor") == "remote_gateway" else _TEMPLATE_BY_MODE[str(mode or "smp")]
            template = self._file(self._builtin, "execution", tid) or {}
            entry = {k: v for k, v in template.items() if k != MACHINE_PATH_FIELD}
        entry.update({k: list(v) if isinstance(v, tuple) else v for k, v in fields.items()})
        path = f"execution/{profile_id}"
        merged = {**(builtin or {}), **(raw.get("defaults") or {}), **entry, "profile_id": profile_id}
        _check_execution(_make(ExecutionProfile, merged, path), path)
        execs[profile_id] = entry
        self._write_machine(raw)

    def delete_machine_execution(self, profile_id: str) -> None:
        raw = json.loads(json.dumps(self._machine()))
        execs = raw.get("execution") or {}
        if profile_id in execs:
            del execs[profile_id]
            self._write_machine(raw)
            remote_gateway.save_token(profile_id, "")      # 이 컴퓨터에 저장한 게이트웨이 토큰도 지운다
            return
        if isinstance(profile_id, str) and _ID_RE.fullmatch(profile_id) and \
                self._file(self._builtin, "execution", profile_id) is not None:
            raise MatfitError(ErrorCode.INVALID_STATE, f"내장 솔버 실행 설정은 삭제할 수 없다: {profile_id}")
        raise MatfitError(ErrorCode.NOT_FOUND, f"이 PC 설정에 등록되지 않은 솔버 실행 설정: {profile_id}")

    # -------------------------------------------------------------- 원격 HPC 게이트웨이(단계 21)

    def save_gateway_token(self, profile_id: str, token: str) -> None:
        if not isinstance(profile_id, str) or not _ID_RE.fullmatch(profile_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"솔버 실행 설정 ID 형식 오류: {profile_id!r}")
        remote_gateway.save_token(profile_id, token)

    def check_gateway(self, url: str, app: str, token: str, profile_id: str = "") -> str:
        tok = token.strip() or (remote_gateway.read_token(profile_id) if profile_id else "")
        return remote_gateway.check_connection(url, tok, app or "lsdyna")

    def objective(self, objective_id: str) -> ObjectiveSpec:
        data, path = self._load("objectives", objective_id)
        return _objective(data, objective_id, path)

    def gate(self, profile_id: str, policy: str) -> GatePolicy:
        data, path = self._load("gates", profile_id)
        return _gate(data, profile_id, policy, path)

    # -------------------------------------------------------------- 내장 기본(단계 20 A2 §9.7 NONDEFAULT 판정)

    def _builtin_data(self, kind: str, pid: str) -> dict | None:
        """내장 리소스 `resources/profiles/<kind>/<pid>.json`만(프로젝트 덮어쓰기 건너뜀). 없거나 ID 형식 오류면 None."""
        if not isinstance(pid, str) or not _ID_RE.fullmatch(pid):
            return None
        return self._file(self._builtin, kind, pid)

    def builtin_gate(self, profile_id: str, policy: str) -> GatePolicy | None:
        """내장 게이트 프로필(프로젝트 `config/profiles/gates/`가 덮었어도 내장 값). 없으면 None."""
        data = self._builtin_data("gates", profile_id)
        return None if data is None else _gate(data, profile_id, policy, f"gates/{profile_id}")

    def builtin_objective(self, objective_id: str) -> ObjectiveSpec | None:
        """내장 목적함수 프로필(프로젝트 덮어쓰기 건너뜀). 없으면 None."""
        data = self._builtin_data("objectives", objective_id)
        return None if data is None else _objective(data, objective_id, f"objectives/{objective_id}")

    def mesh(self, mesh_id: str) -> MeshSpec:
        data, path = self._load("meshes", mesh_id)
        data.setdefault("mesh_id", mesh_id)
        return _make(MeshSpec, data, path)

    def validation(self, profile_id: str) -> ValidationProfile:
        data, path = self._load("validation", profile_id)
        data.setdefault("profile_id", profile_id)
        return _make(ValidationProfile, data, path)
