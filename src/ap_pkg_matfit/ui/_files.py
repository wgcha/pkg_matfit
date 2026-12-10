"""화면 표시용 읽기 전용 파일 접근(리포트·모델 요약·레시피 목록).

실행 제어·계산·쓰기는 여기서 하지 않는다(레시피 저장은 `ProjectService.save_recipe`).
실행 결과를 *보여주기* 위해 프로젝트 폴더의 산출물을 읽기만 한다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError


def _run_dir(root: Path, run_id: str) -> Path:
    if not run_id or "/" in run_id or "\\" in run_id or ".." in run_id:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"잘못된 실행 ID: {run_id!r}")
    return Path(root) / "runs" / run_id


def run_path(root: Path, run_id: str) -> Path:
    """실행 폴더 경로(검증된 실행 ID만)."""
    return _run_dir(root, run_id)


@dataclass(frozen=True, slots=True)
class ReportPaths:
    html: Path | None
    metrics_csv: Path | None
    parameters_csv: Path | None
    material_card: Path | None


def report_paths(root: Path, run_id: str) -> ReportPaths:
    pub = _run_dir(root, run_id) / "publish"

    def found(name: str) -> Path | None:
        p = pub / name
        return p if p.is_file() else None

    return ReportPaths(found("report.html"), found("metrics.csv"), found("parameters.csv"), found("material.k"))


def read_text(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8-sig")


def read_model_summaries(root: Path, run_id: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    d = _run_dir(root, run_id) / "models"
    if d.is_dir():
        for p in sorted(d.glob("*/model_summary.json")):
            out.append(json.loads(p.read_text(encoding="utf-8")))
    return out


def list_recipes(root: Path) -> list[str]:
    d = Path(root) / "recipes"
    if not d.is_dir():
        return []
    return sorted(f"recipes/{p.name}" for p in d.iterdir()
                  if p.suffix.lower() in (".yaml", ".yml", ".json") and not p.name.startswith("_fit_"))


def read_recipe_text(root: Path, rel: str) -> str:
    p = Path(root).joinpath(*rel.split("/"))
    if not p.is_file():
        raise MatfitError(ErrorCode.NOT_FOUND, f"레시피 파일 없음: {rel}")
    return read_text(p)


def read_json_file(path: str) -> Any:
    p = Path(path)
    if not p.is_file():
        raise MatfitError(ErrorCode.NOT_FOUND, f"파일 없음: {path}")
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"JSON 형식 오류: {path}: {e}") from e


def _project_file(root: Path, rel: str) -> Path:
    if not rel or ".." in rel.split("/") or rel.startswith("/") or "\\" in rel:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"잘못된 프로젝트 상대 경로: {rel!r}")
    return Path(root).joinpath(*rel.split("/"))


def read_project_json(root: Path, rel: str) -> Any | None:
    """프로젝트 상대 JSON(표시용, 예: 확정 시험 레시피의 rig_fixed.json). 없으면 None."""
    p = _project_file(root, rel)
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def project_file_mtime(root: Path, rel: str) -> float | None:
    """프로젝트 상대 파일의 수정 시각(epoch 초, 표시용). 없으면 None."""
    p = _project_file(root, rel)
    return p.stat().st_mtime if p.is_file() else None


def study_report_path(root: Path, study_id: str) -> Path | None:
    p = Path(root) / "design_studies" / study_id / "comparison_report.html"
    return p if p.is_file() else None
