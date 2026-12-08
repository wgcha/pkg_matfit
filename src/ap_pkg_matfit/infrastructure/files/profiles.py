"""프로필 카탈로그: 내장 `resources/profiles/<kind>/<id>.json`, 프로젝트 `config/profiles/<kind>/<id>.json`이 덮어씀."""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from ap_pkg_matfit.application.ports import ExecutionProfile, ValidationProfile
from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.objectives import GatePolicy, MetricSpec, ObjectiveSpec

BUILTIN_PROFILES = Path(__file__).resolve().parents[2] / "resources" / "profiles"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.@-]{0,63}$")


def _make(cls, data: dict, path: str):
    names = {f.name: f for f in dataclasses.fields(cls)}
    extra = sorted(set(data) - set(names))
    if extra:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: 알 수 없는 키 {extra}")
    kw = {k: tuple(v) if isinstance(v, list) else v for k, v in data.items()}
    try:
        return cls(**kw)
    except TypeError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: {e}") from e


MACHINE_PROFILE_ENV = "AP_PKG_MATFIT_MACHINE_PROFILE"
MACHINE_PATH_FIELD = "solver_command"   # 머신 경로: 머신 프로필·내장 실행 프로필에서만 받는다
# 머신 안전 한도(상한)를 걸 수 있는 실행 프로필 필드
_LIMIT_FIELDS = ("ncpu", "max_parallel_jobs", "job_timeout_s", "max_attempts", "license_max_retries")


def machine_profile_path() -> Path | None:
    """머신 프로필 JSON 경로(환경 변수 `AP_PKG_MATFIT_MACHINE_PROFILE`). 없으면 None."""
    import os

    p = os.environ.get(MACHINE_PROFILE_ENV)
    return Path(p) if p else None


class FileProfileCatalog:  # ProfileCatalog
    """실행 프로필 값 우선순위(설계서 §6): 프로그램 기본(dataclass 기본값·내장 JSON) → 머신 프로필
    (`defaults`, `execution.<id>`) → 프로젝트 `config/profiles/execution/<id>.json` → 이후 레시피·실행 요청이
    프로필 ID를 고른다. 머신 `limits`는 상한이며 어떤 상위 단계도 넘을 수 없다(넘으면 한도로 낮춤).

    머신 프로필 형식: `{"defaults": {필드: 값}, "execution": {"<id>": {필드: 값}}, "limits": {필드: 상한}}`.
    """

    def __init__(self, project_root: Path, builtin_dir: Path = BUILTIN_PROFILES,
                 machine_file: Path | None = None) -> None:
        self._root = Path(project_root)
        self._builtin = Path(builtin_dir)
        self._machine_file = machine_file

    def _machine(self) -> dict:
        if self._machine_file is None:
            return {}
        p = Path(self._machine_file)
        if not p.is_file():
            raise MatfitError(ErrorCode.NOT_FOUND, f"머신 프로필 없음: {p}")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"머신 프로필 JSON 오류: {e}") from e
        if not isinstance(data, dict) or set(data) - {"defaults", "execution", "limits"}:
            raise MatfitError(ErrorCode.INVALID_INPUT, "머신 프로필 형식 오류(defaults·execution·limits만 허용)")
        bad = sorted(set(data.get("limits", {})) - set(_LIMIT_FIELDS))
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"머신 한도로 쓸 수 없는 필드: {bad}")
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
        if not isinstance(pid, str) or not _ID_RE.match(pid):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"프로필 ID 형식 오류: {pid!r}")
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
        raise MatfitError(ErrorCode.NOT_FOUND, f"프로필 없음: {kind}/{pid}", detail=(("kind", kind), ("id", pid)))

    def execution(self, profile_id: str) -> ExecutionProfile:
        if not isinstance(profile_id, str) or not _ID_RE.match(profile_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"프로필 ID 형식 오류: {profile_id!r}")
        path = f"execution/{profile_id}"
        machine = self._machine()
        builtin = self._file(self._builtin, "execution", profile_id)
        mine = machine.get("execution", {}).get(profile_id)
        project = self._file(self._root / "config" / "profiles", "execution", profile_id)
        if builtin is None and mine is None and project is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"프로필 없음: {path}",
                              detail=(("kind", "execution"), ("id", profile_id)))
        if project is not None and MACHINE_PATH_FIELD in project:
            # 머신 경로는 머신 프로필(또는 내장 실행 프로필)에서만 해석한다(설계서 §6). 프로젝트 설정은 거부.
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"{path}: 프로젝트 실행 프로필에 {MACHINE_PATH_FIELD} 지정 불가(머신 프로필에서 지정)",
                              issues=(Issue(ErrorCode.INVALID_INPUT, MACHINE_PATH_FIELD,
                                            f"config/profiles/{path}.json: 머신 경로는 머신 프로필에서만 지정한다"),))
        data: dict = {}
        for layer in (builtin, machine.get("defaults"), mine, project):
            if layer:
                data.update(layer)
        data["profile_id"] = profile_id
        p: ExecutionProfile = _make(ExecutionProfile, data, path)
        for f, limit in sorted(machine.get("limits", {}).items()):   # 머신 안전 한도: 상한
            cur = getattr(p, f)
            if cur > limit:
                p = dataclasses.replace(p, **{f: type(cur)(limit)})
        if not (10.0 <= p.license_wait_s <= 600.0):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: 10 ≤ license_wait_s ≤ 600")
        if p.executor not in ("local_process", "in_process"):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}: 지원하지 않는 실행기 {p.executor}")
        return p

    def objective(self, objective_id: str) -> ObjectiveSpec:
        data, path = self._load("objectives", objective_id)
        data.setdefault("objective_id", objective_id)
        data["metrics"] = tuple(_make(MetricSpec, m, path) for m in data.get("metrics", ()))
        if "failure_rule" in data:
            data["failure_rule"] = _make(FailureRule, data["failure_rule"], path)
        return _make(ObjectiveSpec, data, path)

    def gate(self, profile_id: str, policy: str) -> GatePolicy:
        data, path = self._load("gates", profile_id)
        data.setdefault("profile_id", profile_id)
        data["policy"] = policy
        if policy not in ("stop", "continue_with_warning"):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 게이트 정책: {policy}")
        return _make(GatePolicy, data, path)

    def mesh(self, mesh_id: str) -> MeshSpec:
        data, path = self._load("meshes", mesh_id)
        data.setdefault("mesh_id", mesh_id)
        return _make(MeshSpec, data, path)

    def validation(self, profile_id: str) -> ValidationProfile:
        data, path = self._load("validation", profile_id)
        data.setdefault("profile_id", profile_id)
        return _make(ValidationProfile, data, path)
