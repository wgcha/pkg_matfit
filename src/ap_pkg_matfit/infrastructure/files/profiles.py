"""프로필 카탈로그: 내장 `resources/profiles/<kind>/<id>.json`, 프로젝트 `config/profiles/<kind>/<id>.json`이 덮어씀."""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from ap_pkg_matfit.application.ports import ExecutionProfile, ValidationProfile
from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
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


class FileProfileCatalog:  # ProfileCatalog
    def __init__(self, project_root: Path, builtin_dir: Path = BUILTIN_PROFILES) -> None:
        self._root = Path(project_root)
        self._builtin = Path(builtin_dir)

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
        data, path = self._load("execution", profile_id)
        data.setdefault("profile_id", profile_id)
        p: ExecutionProfile = _make(ExecutionProfile, data, path)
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
