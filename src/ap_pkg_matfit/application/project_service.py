"""프로젝트 매니페스트·데이터셋 등록·관측 조회."""
from __future__ import annotations

import math
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Sequence

import numpy as np

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import (
    AxisKind, BandSpec, CurveBand, CurveSeries, FailureRule, InstrumentQC, build_band,
    compute_instrument_qc, detect_failure,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes, to_jsonable
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.specimens import CaseSpec, ObservationSet, Specimen

from ._codec import decode
from .ports import CurveImporter, ImportSpec, ProfileCatalog, ProjectFiles
from .registry import Registry

PROJECT_FILE = "project.json"
NORMALIZED_DIR = "inputs/normalized"


@dataclass(frozen=True, slots=True)
class ProjectManifest:
    schema_version: int
    project_id: str
    name: str
    unit_system: str
    packages: tuple[PackageSpec, ...]
    specimens: tuple[Specimen, ...]
    cases: tuple[CaseSpec, ...]
    baseline: ParameterSet
    search_bounds: tuple[tuple[str, float, float], ...]
    default_profile: str

    def case(self, case_id: str) -> CaseSpec | None:
        return next((c for c in self.cases if c.case_id == case_id), None)

    def package(self, package_id: str) -> PackageSpec | None:
        return next((p for p in self.packages if p.package_id == package_id), None)


# ---------------------------------------------------------------- 정규화 데이터셋 IO (내부)

def _fmt(v: float) -> str:
    return repr(float(v))


def _csv(header: Sequence[str], cols: Sequence[np.ndarray]) -> bytes:
    lines = [",".join(header)]
    for row in zip(*cols):
        lines.append(",".join(_fmt(v) for v in row))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _parse_csv(data: bytes) -> tuple[list[str], list[list[str]]]:
    rows = [ln.split(",") for ln in data.decode("utf-8").splitlines() if ln.strip()]
    return rows[0], rows[1:]


def dataset_meta_path(dataset_id: str) -> str:
    return f"{NORMALIZED_DIR}/{dataset_id}/meta.json"


def load_observation(files: ProjectFiles, meta_rel: str, expect_sha256: str | None = None) -> ObservationSet:
    """정규화 데이터셋 `meta.json`(과 target.csv·band.csv)을 ObservationSet으로 읽는다."""
    import json

    meta = json.loads(files.read_bytes(meta_rel, expect_sha256))
    base = meta_rel.rsplit("/", 1)[0]
    x_kind = AxisKind(meta["x_kind"])
    _, rows = _parse_csv(files.read_bytes(f"{base}/target.csv", meta["target_sha256"]))
    arr = np.array([[float(v) for v in r] for r in rows])
    target = CurveSeries(arr[:, 0], arr[:, 1], x_kind, AxisKind.FORCE, meta["x_unit"], meta["y_unit"],
                         source_sha256=meta["target_sha256"], synthetic=bool(meta["synthetic"]),
                         label=f"{meta['dataset_id']}:target", history=tuple(meta["history"]))
    band = None
    if meta.get("band_sha256"):
        _, brows = _parse_csv(files.read_bytes(f"{base}/band.csv", meta["band_sha256"]))
        b = np.array([[float(v) for v in r] for r in brows]) if brows else np.zeros((0, 6))
        band = CurveBand(x=b[:, 0], mean=b[:, 1], min=b[:, 2], max=b[:, 3], std=b[:, 4], cov_pct=b[:, 5],
                         n_curves=int(meta["n_curves"]), x_kind=x_kind, x_unit=meta["x_unit"],
                         y_unit=meta["y_unit"], status=meta["band_status"],
                         source_hashes=tuple(meta["source_hashes"]))
    qc = decode(InstrumentQC | None, meta.get("qc"))
    return ObservationSet(
        dataset_id=meta["dataset_id"], case_id=meta["case_id"], role=meta["role"], target=target,
        band=band, replicates=tuple(meta["replicates"]), failure_observed=meta["failure_observed"],
        qc=qc, target_choice=meta["target_choice"],
    )


class ProjectService:
    def __init__(self, files: ProjectFiles, importer: CurveImporter, catalog: ProfileCatalog,
                 registry: Registry) -> None:
        self._files = files
        self._importer = importer
        self._catalog = catalog
        self._registry = registry

    # -------------------------------------------------------------- 매니페스트

    def init_project(self, project_id: str, name: str) -> ProjectManifest:
        if self._files.exists(PROJECT_FILE):
            raise MatfitError(ErrorCode.INVALID_STATE, "이미 프로젝트가 있다")
        m = ProjectManifest(1, project_id, name, U.REQUIRED_UNIT_SYSTEM, (), (), (),
                            ParameterSet(()), (), "local_dyna")
        for d in ("config", "recipes", "inputs", "library", ".runtime"):
            self._files.write_bytes_atomic(f"{d}/.keep", b"", kind="placeholder")
        self._files.write_json_atomic("config/project_defaults.json", {}, kind="project_defaults")
        self.save(m)
        return m

    def save(self, manifest: ProjectManifest) -> ArtifactRef:
        return self._files.write_json_atomic(PROJECT_FILE, manifest, kind="project")

    def load(self) -> ProjectManifest:
        if not self._files.exists(PROJECT_FILE):
            raise MatfitError(ErrorCode.NOT_FOUND, "project.json 없음")
        m: ProjectManifest = decode(ProjectManifest, self._files.read_json(PROJECT_FILE))
        if m.schema_version != 1:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 프로젝트 스키마: {m.schema_version}")
        U.require_unit_system(m.unit_system)
        return m

    # -------------------------------------------------------------- 레시피

    def save_recipe(self, rel: str, text: str) -> ArtifactRef:
        """레시피 텍스트를 `recipes/` 아래에 원자적으로 저장한다(수동 피팅 UI의 `recipes/_fit_<stage>.yaml` 등).

        내용 검증은 하지 않는다 — 저장 뒤 `RunService.validate_recipe`로 검증한다.
        """
        parts = rel.replace("\\", "/").split("/")
        if (len(parts) < 2 or parts[0] != "recipes" or any(p in ("", ".", "..") for p in parts)
                or ":" in rel or not parts[-1].lower().endswith((".yaml", ".yml", ".json"))):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"레시피는 recipes/ 아래 .yaml/.yml/.json으로만 저장한다: {rel}")
        return self._files.write_bytes_atomic("/".join(parts), text.encode("utf-8"), kind="recipe")

    # -------------------------------------------------------------- 데이터셋

    def import_dataset(self, sources: Sequence[Path], mapping: ImportSpec, case_id: str,
                       band: BandSpec = BandSpec(), qc_group: str | None = None,
                       qc_values: Sequence[float] = ()) -> ObservationSet:
        manifest = self.load()
        if manifest.case(case_id) is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        if not sources:
            raise MatfitError(ErrorCode.INVALID_INPUT, "원본 파일이 없다")
        curves: list[CurveSeries] = []
        raw_refs: list[ArtifactRef] = []
        for i, src in enumerate(sources):
            data = Path(src).read_bytes()
            sha = sha256_bytes(data)
            input_id = "in-" + sha[:12]
            ref = self._files.write_bytes_atomic(f"inputs/raw/{input_id}/{Path(src).name}", data,
                                                 kind="raw_curve")
            raw_refs.append(ref)
            rep = mapping.replicate_id or f"r{i + 1:02d}"
            curves.append(self._importer.read(ref, replace(mapping, replicate_id=rep)))
        qc = None
        if qc_group is not None:
            qc = compute_instrument_qc(qc_group, "max_load", U.FORCE, list(qc_values),
                                       [r.sha256 for r in raw_refs])
        return self._register_dataset(case_id, curves, band, tuple(raw_refs), qc)

    def _register_dataset(self, case_id: str, curves: Sequence[CurveSeries], band_spec: BandSpec,
                          raw_refs: tuple[ArtifactRef, ...] = (),
                          qc: InstrumentQC | None = None) -> ObservationSet:
        """정규화 곡선을 밴드·타깃으로 정리해 `inputs/normalized/<dataset_id>/`에 등록하고 케이스에 연결."""
        manifest = self.load()
        case = manifest.case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        for c in curves:
            if c.y_unit != U.FORCE:
                raise MatfitError(ErrorCode.INVALID_INPUT, "힘 단위는 N이어야 한다")
        band = build_band(curves, band_spec)
        target = band.target_curve(band_spec.target)
        first = curves[0]
        reps = tuple(c.label or f"r{i + 1:02d}" for i, c in enumerate(curves))
        rep_col: list[str] = []
        xs: list[float] = []
        ys: list[float] = []
        for name, c in zip(reps, curves):
            rep_col += [name] * c.x.size
            xs += c.x.tolist()
            ys += c.y.tolist()
        curves_csv = ("replicate,x,y\n" + "".join(
            f"{r},{_fmt(x)},{_fmt(y)}\n" for r, x, y in zip(rep_col, xs, ys))).encode("utf-8")
        band_csv = _csv(("x", "mean", "min", "max", "std", "cov_pct"),
                        (band.x, band.mean, band.min, band.max, band.std, band.cov_pct))
        target_csv = _csv(("x", "y"), (target.x, target.y))
        failed, _ = detect_failure(target, FailureRule())
        meta = {
            "case_id": case_id, "role": case.role, "x_kind": first.x_kind.value,
            "x_unit": first.x_unit, "y_unit": first.y_unit,
            "synthetic": any(c.synthetic for c in curves), "replicates": list(reps),
            "failure_observed": failed, "qc": to_jsonable(qc), "target_choice": band_spec.target,
            "band_status": band.status, "n_curves": band.n_curves,
            "source_hashes": list(band.source_hashes),
            "history": list(target.history),
            "raw": to_jsonable(raw_refs),
            "curves_sha256": sha256_bytes(curves_csv), "band_sha256": sha256_bytes(band_csv),
            "target_sha256": sha256_bytes(target_csv),
        }
        dataset_id = "ds-" + content_hash(meta)[:12]
        meta["dataset_id"] = dataset_id
        base = f"{NORMALIZED_DIR}/{dataset_id}"
        self._files.write_bytes_atomic(f"{base}/curves.csv", curves_csv, kind="curves_csv")
        self._files.write_bytes_atomic(f"{base}/band.csv", band_csv, kind="band_csv")
        self._files.write_bytes_atomic(f"{base}/target.csv", target_csv, kind="target_csv")
        self._files.write_json_atomic(f"{base}/meta.json", meta, kind="dataset_meta")
        cases = tuple(replace(c, dataset_id=dataset_id) if c.case_id == case_id else c
                      for c in manifest.cases)
        self.save(replace(manifest, cases=cases))
        return load_observation(self._files, f"{base}/meta.json")

    def observation(self, case_id: str) -> ObservationSet:
        case = self.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        if case.dataset_id is None or not self._files.exists(dataset_meta_path(case.dataset_id)):
            raise MatfitError(ErrorCode.NOT_FOUND, f"케이스 {case_id}의 관측 데이터셋 없음")
        return load_observation(self._files, dataset_meta_path(case.dataset_id))

    # -------------------------------------------------------------- 환경

    def check_environment(self, profile_id: str) -> Sequence[Issue]:
        issues: list[Issue] = []
        defaults_rel = "config/project_defaults.json"
        if self._files.exists(defaults_rel):
            try:
                defaults = self._files.read_json(defaults_rel)
            except MatfitError as e:
                defaults = None
                issues.append(Issue(e.code, "project_defaults", e.message))
            if _has_key(defaults, "solver_command"):   # 머신 경로는 프로젝트 기본에서 받지 않는다
                issues.append(Issue(ErrorCode.INVALID_INPUT, "project_defaults.solver_command",
                                    "solver_command(머신 경로)는 머신 프로필에서만 지정한다(프로젝트 기본 지정 불가)"))
        try:
            p = self._catalog.execution(profile_id)
        except MatfitError as e:
            return tuple(issues) + (e.issues or (Issue(e.code, "profile", e.message),))
        if p.solver_ref not in self._registry.refs("solver"):
            issues.append(Issue(ErrorCode.NOT_FOUND, "solver_ref", f"등록되지 않은 솔버: {p.solver_ref}"))
        if p.executor not in ("local_process", "in_process"):
            issues.append(Issue(ErrorCode.INVALID_INPUT, "executor", f"지원하지 않는 실행기: {p.executor}"))
        if not (10.0 <= p.license_wait_s <= 600.0):
            issues.append(Issue(ErrorCode.INVALID_INPUT, "license_wait_s", "10 ≤ license_wait_s ≤ 600"))
        for f in ("max_parallel_jobs", "max_attempts", "ncpu"):
            if getattr(p, f) < 1:
                issues.append(Issue(ErrorCode.INVALID_INPUT, f, "1 이상이어야 한다"))
        if p.executor == "local_process":
            if not p.solver_command:
                issues.append(Issue(ErrorCode.INVALID_INPUT, "solver_command",
                                    "솔버 경로 미설정: 로컬 실행기는 solver_command 필요(머신 프로필에서 지정)"))
            elif not _executable_exists(p.solver_command[0]):
                issues.append(Issue(ErrorCode.NOT_FOUND, "solver_command",
                                    f"솔버 실행 파일 없음: {p.solver_command[0]}"))
        if not math.isfinite(p.job_timeout_s) or p.job_timeout_s <= 0:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "job_timeout_s", "양수여야 한다"))
        longest_wait = max(p.license_wait_s, p.backoff_s, p.poll_interval_s)
        if p.lease_s < longest_wait:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "lease_s",
                                f"lease_s {p.lease_s} < 최장 대기 주기 {longest_wait} (대기 중 lease 만료)"))
        for i, pat in enumerate(p.license_patterns):
            try:
                re.compile(pat)
            except re.error as e:
                issues.append(Issue(ErrorCode.INVALID_INPUT, f"license_patterns[{i}]", f"정규식 오류: {e}"))
        return tuple(issues)


def _has_key(data: object, key: str) -> bool:
    if isinstance(data, dict):
        return key in data or any(_has_key(v, key) for v in data.values())
    if isinstance(data, list):
        return any(_has_key(v, key) for v in data)
    return False


def _executable_exists(exe: str) -> bool:
    """실행 파일 경로가 있거나 PATH에서 찾을 수 있는지."""
    return Path(exe).is_file() or shutil.which(exe) is not None
