"""CSV/DAT 곡선 임포터: 열 매핑·부호·단위 변환 후 고정 단위계 CurveSeries."""
from __future__ import annotations

import numpy as np

from ap_pkg_matfit.application.curve_table import axis_problem, decode_bytes
from ap_pkg_matfit.application.ports import ImportSpec, ProjectFiles
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.record_axis import increasing_rows
from ap_pkg_matfit.domain.refs import ArtifactRef

_AXIS_UNIT = {AxisKind.DISPLACEMENT: U.LENGTH, AxisKind.TIME: U.TIME, AxisKind.FORCE: U.FORCE}


class CsvCurveImporter:  # CurveImporter
    def __init__(self, files: ProjectFiles) -> None:
        self._files = files

    def read(self, source: ArtifactRef, mapping: ImportSpec) -> CurveSeries:
        text, _, _ = decode_bytes(self._files.read_bytes(source.path, source.sha256))
        lines = [ln for ln in text.splitlines()[mapping.skip_rows:] if ln.strip()]
        if len(lines) < 3:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"곡선 행이 부족하다: {source.path}")

        def split(ln: str) -> list[str]:
            if mapping.delimiter in ("", " ", "whitespace"):
                return ln.split()
            return [c.strip() for c in ln.split(mapping.delimiter)]

        header = split(lines[0])
        try:
            xi = header.index(mapping.x_column)
            yi = header.index(mapping.y_column)
        except ValueError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"열 없음: {e} (헤더 {header})") from e
        try:
            rows = [split(ln) for ln in lines[1:]]
            x = np.array([float(r[xi]) for r in rows])
            y = np.array([float(r[yi]) for r in rows])
        except (ValueError, IndexError) as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"수치 읽기 실패: {source.path}: {e}") from e
        try:
            x_kind = AxisKind(mapping.x_kind)
        except ValueError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 x 종류: {mapping.x_kind}") from e
        xu, yu = _AXIS_UNIT[x_kind], U.FORCE
        x = np.asarray(U.convert(x, mapping.x_unit, xu)) * mapping.sign_x
        y = np.asarray(U.convert(y, mapping.y_unit, yu)) * mapping.sign_y
        axis = increasing_rows(x, y)
        if axis is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{source.path}: {axis_problem(x)}")
        history = (f"import:{source.path}#{source.sha256[:12]}",
                   f"x:{mapping.x_column}[{mapping.x_unit}]*{mapping.sign_x}->{xu}",
                   f"y:{mapping.y_column}[{mapping.y_unit}]*{mapping.sign_y}->{yu}")
        return CurveSeries(axis.x, axis.y, x_kind, AxisKind.FORCE, xu, yu, source_sha256=source.sha256,
                           synthetic=False, label=mapping.replicate_id, history=history)
