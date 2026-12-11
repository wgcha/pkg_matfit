"""GPU Dyna 출력(`gpu_hist.csv`·`gpu_meta.json`, 이슈 #34) 판독기.

LS-DYNA 덱의 OutputMapping(rcforc·rbdout 채널)을 GPU 이력 열에 대응시킨다.
- rcforc 접촉 i ↔ `c<i>_fx/fy/fz`: GPU 값은 슬레이브 쪽 합력(부호 그대로)이다. master 쪽은 크기가 같고 방향이
  반대이므로 (master, i) = −c<i>, (slave, i) = +c<i>로 둔다. i는 덱의 접촉 순번(= LS-DYNA rcforc 번호)으로 본다.
- rbdout 강체 pid ↔ `rb<pid>_dx/dy/dz`(global, LS-DYNA 부호 그대로).
- nodout(변형체 절점 변위)은 GPU 출력에 없다 → OUTPUT_MISSING.
c<i>가 접촉 순번인지, 부호 규약이 LS-DYNA rcforc와 같은지는 이슈 #34 설명서 기준이며 실파일로 검증하지 않았다.
"""
from __future__ import annotations

import csv
import io
import json
import re

import numpy as np

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from ...execution.local_process import GPU_HIST, GPU_PREFIX
from .output import LsDynaResultReader

GPU_META = f"{GPU_PREFIX}_meta.json"
_CONTACT_RE = re.compile(r"^c(\d+)_f([xyz])$")
_RIGID_RE = re.compile(r"^rb(\d+)_d([xyz])$")
_AXES = ("x", "y", "z")


def parse_gpu_hist(text: str) -> tuple[dict[tuple[str, int], np.ndarray], dict[int, np.ndarray]]:
    """`<prefix>_hist.csv` → (rcforc 형태 {(side, i): [[t, fx, fy, fz]…]}, rbdout 형태 {pid: [[t, dx, dy, dz]…]})."""
    reader = csv.reader(io.StringIO(text))
    try:
        header = [h.strip() for h in next(reader)]
    except StopIteration:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, "GPU 이력 파일이 비어 있다") from None
    if "time_s" not in header:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, "GPU 이력 파일에 time_s 열이 없다")
    rows: list[list[float]] = []
    for r in reader:
        if not r or not any(c.strip() for c in r):
            continue
        try:
            rows.append([float(c) for c in r])
        except ValueError as e:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU 이력 수치 판독 실패: {e}") from e
    if not rows:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, "GPU 이력 파일에 행이 없다")
    data = np.array(rows, dtype=float)
    if data.shape[1] != len(header):
        raise MatfitError(ErrorCode.OUTPUT_MISSING, "GPU 이력 파일의 열 수가 머리행과 다르다")
    col = {h: i for i, h in enumerate(header)}
    t = data[:, col["time_s"]]
    contacts: dict[int, dict[str, int]] = {}
    rigids: dict[int, dict[str, int]] = {}
    for h, i in col.items():
        m = _CONTACT_RE.match(h)
        if m:
            contacts.setdefault(int(m.group(1)), {})[m.group(2)] = i
        m = _RIGID_RE.match(h)
        if m:
            rigids.setdefault(int(m.group(1)), {})[m.group(2)] = i

    def stack(cols: dict[str, int], sign: float) -> np.ndarray | None:
        if set(cols) != set(_AXES):
            return None
        return np.column_stack([t] + [sign * data[:, cols[a]] for a in _AXES])

    rc: dict[tuple[str, int], np.ndarray] = {}
    for cid, cols in contacts.items():
        slave = stack(cols, 1.0)
        if slave is not None:
            rc[("slave", cid)] = slave
            rc[("master", cid)] = stack(cols, -1.0)  # type: ignore[assignment]
    rb = {pid: arr for pid, cols in rigids.items() if (arr := stack(cols, 1.0)) is not None}
    return rc, rb


class GpuResultReader(LsDynaResultReader):  # ResultReader
    """GPU Dyna 결과 판독. 곡선 조립·조기 종료 판정은 LS-DYNA 판독기와 같다."""

    _hist: tuple[str, tuple[dict, dict]] | None = None

    def _gpu(self, base: str) -> tuple[dict, dict]:
        if self._hist is None or self._hist[0] != base:
            text = self._text(f"{base}/{GPU_HIST}")
            if text is None:
                raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU 출력 파일 없음: {base}/{GPU_HIST}")
            self._hist = (base, parse_gpu_hist(text))
        return self._hist[1]

    def _parse_source(self, base: str, source: str) -> dict:
        rc, rb = self._gpu(base)
        if source == "rcforc":
            return rc
        if source == "rbdout":
            return rb
        raise MatfitError(ErrorCode.OUTPUT_MISSING,
                          f"GPU 출력에는 {source}가 없다(접촉력 rcforc·강체 변위 rbdout만 지원)")

    def _check_logs(self, base: str) -> None:
        self._hist = None

    def _extra_flags(self, base: str) -> tuple[str, ...]:
        text = self._text(f"{base}/{GPU_META}")
        if text is None:
            return ()
        try:
            meta = json.loads(text)
        except json.JSONDecodeError:
            return ()
        try:
            overflow = int(meta.get("candidate_overflow") or 0) if isinstance(meta, dict) else 0
        except (TypeError, ValueError):
            overflow = 0
        return ("gpu_candidate_overflow",) if overflow > 0 else ()
