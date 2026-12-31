"""결과 내보내기(단계 20 A2 §9.3.3 `result_export`, §9.11): 끝난 최적화 실행의 발행 파일과 케이스 곡선을 실행 폴더 안
`runs/<id>/exports/<NNNN>/`에 모은다. 쓰는 곳은 그 폴더뿐이다(`project.json`·발행 폴더·실행 색인은 읽기만).

- 대상: 종료 상태(`events.TERMINAL`)이고 `publish/report.html`이 있는 recipe 실행. 없는 실행 = NOT_FOUND, 끝나지 않았거나
  발행 리포트가 없거나 모델 생성·가상검증 실행 = INVALID_STATE(issue path `run_id`).
- 파일: `publish/{report.html, parameters.csv, metrics.csv, specimen_load.csv, bend_strength.csv}` 바이트 그대로 복사
  (report.html 말고는 있으면), `curves`면 케이스마다 `curves/<case>.csv`(`RunReader.case_curves`: 관측 대표 곡선 `obs`·
  최선 후보 해석 곡선 `sim`, 긴 형식 `stage_id,candidate_id,series,x,y,x_unit,y_unit`), 마지막에 `export.json` `{v, run_id, created_by, created_utc, files}`
  (출처 표시 §9.11). 승인 물성 카드(`material.k`)는 복사하지 않는다(발행·승인은 사람 일).
- 번호 `NNNN`은 `export.json`이 없는 첫 번호(0001부터). 쓰기는 모두 `ProjectFiles.write_bytes_atomic`(임시 파일 →
  교체)이라 중간에 실패한 내보내기 폴더는 다음 내보내기가 같은 번호로 덮어 끝낸다.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from ._snapshot import run_dir
from .events import TERMINAL, RunStatus
from .ports import ProjectFiles
from .run_reader import CaseCurve, RunReader

__all__ = ["ExportFile", "ExportResult", "ResultExporter", "EXPORT_VERSION", "EXPORTS_DIR", "PUBLISH_FILES",
           "MAX_EXPORTS"]

EXPORT_VERSION = 1
EXPORTS_DIR = "exports"
# 첫 파일(리포트)은 꼭 있어야 한다
PUBLISH_FILES = ("report.html", "parameters.csv", "metrics.csv", "specimen_load.csv", "bend_strength.csv")
MAX_EXPORTS = 9999
CURVE_HEADER = ("stage_id", "candidate_id", "series", "x", "y", "x_unit", "y_unit")
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]")


@dataclass(frozen=True, slots=True)
class ExportFile:
    path: str            # 내보내기 폴더 상대(예 report.html, curves/bend_a.csv)
    bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ExportResult:
    run_id: str
    export_dir: str      # 프로젝트 상대 runs/<id>/exports/<NNNN>
    files: tuple[ExportFile, ...]
    created_by: str
    created_utc: str


def _state(message: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_STATE, message, issues=(Issue(ErrorCode.INVALID_STATE, "run_id", message),))


def curve_file_name(case_id: str) -> str:
    """케이스 ID → 파일 이름 한 토막(영문·숫자·`_.-` 밖은 `_`, 앞 `.` 없음)."""
    name = _UNSAFE.sub("_", case_id).lstrip(".") or "case"
    return f"{name}.csv"


def _num(v: float) -> str:
    return format(float(v), ".9g")


def curves_csv(rows: Sequence[CaseCurve]) -> bytes:
    """케이스 하나의 곡선 행들 → CSV 바이트(UTF-8, `\\n`). 관측 `obs` 다음 해석 `sim`, Stage 순서 그대로."""
    buf = io.StringIO()
    buf.write(",".join(CURVE_HEADER) + "\n")
    for r in rows:
        for series, xy in (("obs", r.obs), ("sim", r.sim)):
            if xy is None:
                continue
            x, y = np.asarray(xy[0], dtype=float), np.asarray(xy[1], dtype=float)
            for a, b in zip(x, y):
                if not (np.isfinite(a) and np.isfinite(b)):
                    continue
                buf.write(f"{r.stage_id},{r.candidate_id or ''},{series},{_num(a)},{_num(b)},{r.x_unit},{r.y_unit}\n")
    return buf.getvalue().encode("utf-8")


class ResultExporter:
    """`ProjectFiles`(App.project_files) + `RunReader`(실행 상태·종류·곡선 판독)."""

    def __init__(self, files: ProjectFiles, reader: RunReader) -> None:
        self._files = files
        self._reader = reader

    def check(self, run_id: str) -> None:
        """내보낼 수 있는 실행인지(없으면 NOT_FOUND, 아니면 INVALID_STATE). 쓰기 없음."""
        s = self._reader.summary(run_id)                       # 없으면 NOT_FOUND(issue path run_id)
        mode = self._reader.mode(run_id)
        if mode != "recipe":
            raise _state(f"최적화(recipe) 실행만 내보낸다: {run_id}은 {mode or '알 수 없는'} 실행")
        status = RunStatus(str(s.status))
        if status not in TERMINAL:
            raise _state(f"끝난 실행만 내보낸다: {run_id}은 {status.value} — run_wait로 끝나기를 기다리세요")
        if not self._files.exists(f"{run_dir(run_id)}/publish/{PUBLISH_FILES[0]}"):
            raise _state(f"내보내기 리포트(publish/{PUBLISH_FILES[0]})가 없다: {run_id} — 실행이 끝난 뒤 백그라운드 실행기가 만든다")

    def _next_dir(self, run_id: str) -> str:
        base = f"{run_dir(run_id)}/{EXPORTS_DIR}"
        for n in range(1, MAX_EXPORTS + 1):
            rel = f"{base}/{n:04d}"
            if not self._files.exists(f"{rel}/export.json"):
                return rel
        raise _state(f"내보내기 폴더가 {MAX_EXPORTS}개를 넘었다: {base}")

    def export(self, run_id: str, *, created_by: str, created_utc: str, curves: bool = True,
               case_ids: Sequence[str] = ()) -> ExportResult:
        self.check(run_id)
        rows: tuple[CaseCurve, ...] = ()
        if curves:
            rows = self._reader.case_curves(run_id, tuple(case_ids))   # 모르는 케이스는 쓰기 전에 NOT_FOUND
        out_dir = self._next_dir(run_id)
        written: list[ExportFile] = []

        def put(name: str, data: bytes, kind: str) -> None:
            ref = self._files.write_bytes_atomic(f"{out_dir}/{name}", data, kind=kind)
            written.append(ExportFile(name, len(data), ref.sha256))

        for name in PUBLISH_FILES:
            src = f"{run_dir(run_id)}/publish/{name}"
            if self._files.exists(src):
                put(name, self._files.read_bytes(src), "export_copy")
        by_case: dict[str, list[CaseCurve]] = {}
        for r in rows:
            by_case.setdefault(r.case_id, []).append(r)
        used: set[str] = set()
        for cid, case_rows in by_case.items():
            name = curve_file_name(cid)
            stem = name[:-4]
            k = 2
            while name in used:                    # 정리한 이름이 겹치면 번호를 붙인다(결정적)
                name = f"{stem}_{k}.csv"
                k += 1
            used.add(name)
            put(f"curves/{name}", curves_csv(case_rows), "export_curves")
        record: dict[str, Any] = {
            "v": EXPORT_VERSION, "run_id": run_id, "created_by": created_by, "created_utc": created_utc,
            "files": [{"path": f.path, "bytes": f.bytes, "sha256": f.sha256} for f in written]}
        self._files.write_json_atomic(f"{out_dir}/export.json", record, kind="export")
        return ExportResult(run_id, out_dir, tuple(written), created_by, created_utc)
