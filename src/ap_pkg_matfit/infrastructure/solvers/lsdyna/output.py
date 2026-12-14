"""LS-DYNA ASCII 출력(rcforc·rbdout·nodout 최소 부분집합) 판독기. ASCII가 없으면 MPP `binout*`에서 rcforc·nodout을 읽는다.
secforc(센서 단면력)는 항상 `binout*`에서 읽는다(덱이 binary 3으로 요청).

세 형식 모두 합성 fixture(`tests/fixtures/lsdyna/`) 기준이다. 특히 nodout(변형체 임팩터 변위)은 실제 R16
출력 파일로 검증하지 않았다: 블록 머리의 `at time <t>`와 `<절점 ID> <x-disp> <y-disp> <z-disp> …` 행만 읽는다.
CHIT(단계 8)은 충격 축이 x·y·z 어느 것이든 될 수 있어 rcforc·nodout의 x·y·z 성분을 모두 읽는다
(`ChannelMap.component`). `_ID` 접촉의 rcforc 행 번호가 cid인지는 합성 fixture 기준이며 실파일 미검증이다.
"""
from __future__ import annotations

import json
import re

import numpy as np

from ap_pkg_matfit.application.ports import OutputMapping, RawResultRef
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.results import SimulationResult

from ...files.project_files import LocalProjectFiles
from .lsda import binout_nodout, binout_rcforc, binout_secforc, read_lsda

_RCFORC_RE = re.compile(r"^\s*(master|slave)\s+(\d+)\s+time\s+(\S+)\s+x\s+(\S+)\s+y\s+(\S+)\s+z\s+(\S+)")
_TIME_RE = re.compile(r"time\s*=\s*(\S+)")
_BODY_RE = re.compile(r"rigid body\s+(\d+)")
_NODOUT_TIME_RE = re.compile(r"at\s+time\s+(\S+?)\s*\)?\s*$")
_NODOUT_ROW_RE = re.compile(r"^\s*(\d+)\s*([-+]?(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?.*)$")
_NUM_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?")
_ERROR_TERM = "E r r o r   t e r m i n a t i o n"
_COMPONENT = {"x": 1, "y": 2, "z": 3}
_EARLY_FRACTION = 0.9
_SIDE = "master"   # 접촉 힘은 시편(master) 쪽 값을 쓴다(부호 규칙은 OutputMapping.sign)


def _float(s: str) -> float:
    try:
        return float(s)
    except ValueError as e:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"수치 판독 실패: {s!r}") from e


def parse_rcforc(text: str) -> dict[tuple[str, int], np.ndarray]:
    rows: dict[tuple[str, int], list[list[float]]] = {}
    for line in text.splitlines():
        m = _RCFORC_RE.match(line)
        if m:
            rows.setdefault((m.group(1), int(m.group(2))), []).append([_float(m.group(i)) for i in range(3, 7)])
    return {k: np.array(v, dtype=float) for k, v in rows.items()}


def parse_rbdout(text: str) -> dict[int, np.ndarray]:
    rows: dict[int, list[list[float]]] = {}
    t: float | None = None
    body: int | None = None
    want: list[float] | None = None
    for line in text.splitlines():
        if want is not None:
            want += [_float(s) for s in line.split()[: 3 - len(want)]]
            if len(want) >= 3:
                if t is not None and body is not None:
                    rows.setdefault(body, []).append([t, *want[:3]])
                want = None
            continue
        mt = _TIME_RE.search(line)
        if mt:
            t = _float(mt.group(1))
        mb = _BODY_RE.search(line)
        if mb:
            body = int(mb.group(1))
        if "displacements:" in line:
            rest = line.split("displacements:", 1)[1].split()
            want = [_float(s) for s in rest[:3]]
            if len(want) >= 3:
                if t is not None and body is not None:
                    rows.setdefault(body, []).append([t, *want[:3]])
                want = None
    return {k: np.array(v, dtype=float) for k, v in rows.items()}


def parse_nodout(text: str) -> dict[int, np.ndarray]:
    """절점 ID → [[t, dx, dy, dz], …]. 숫자가 붙어 나오는 고정 폭(e12.4) 행도 읽는다."""
    rows: dict[int, list[list[float]]] = {}
    t: float | None = None
    for line in text.splitlines():
        mt = _NODOUT_TIME_RE.search(line)
        if mt and "time" in line and not _NODOUT_ROW_RE.match(line):
            t = _float(mt.group(1))
            continue
        mr = _NODOUT_ROW_RE.match(line)
        if mr is None or t is None:
            continue
        nums = _NUM_RE.findall(mr.group(2))
        if len(nums) >= 3:
            rows.setdefault(int(mr.group(1)), []).append([t, *(_float(x) for x in nums[:3])])
    return {k: np.array(v, dtype=float) for k, v in rows.items()}


def _unique_time(t: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(t, kind="stable")
    t, y = t[order], y[order]
    keep = np.concatenate(([True], np.diff(t) > 0))
    return t[keep], y[keep]


def _common(series: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, list[np.ndarray]]:
    """겹치는 시각 구간의 교집합에서 첫 계열의 시각으로 선형 보간."""
    lo = max(float(t[0]) for t, _ in series)
    hi = min(float(t[-1]) for t, _ in series)
    t0 = series[0][0]
    grid = t0[(t0 >= lo) & (t0 <= hi)]
    return grid, [np.interp(grid, t, y) for t, y in series]


def _increasing(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    keep: list[int] = []
    last = -np.inf
    for i, v in enumerate(x):
        if v > last:
            keep.append(i)
            last = v
    return x[keep], y[keep]


class LsDynaResultReader:  # ResultReader
    def __init__(self, files: LocalProjectFiles) -> None:
        self._files = files
        self._tree: tuple[str, dict] | None = None

    def _text(self, rel: str) -> str | None:
        if not self._files.exists(rel):
            return None
        return self._files.read_bytes(rel).decode("utf-8", errors="replace")

    def _from_binout(self, base: str, source: str) -> dict:
        """ASCII 파일이 없으면 MPP `binout*`(LSDA)에서 읽는다(이슈 #15)."""
        if self._tree is None or self._tree[0] != base:
            names = [n for n in self._files.list_names(base, "binout") if not n.endswith((".tmp", ".lock"))]
            if not names:
                raise MatfitError(ErrorCode.OUTPUT_MISSING, f"출력 파일 없음: {base}/{source} (binout도 없음)")
            self._tree = (base, read_lsda(self._files.read_bytes(n) for n in names))
        tree = self._tree[1]
        if source == "secforc":
            return binout_secforc(tree)
        return binout_rcforc(tree) if source == "rcforc" else binout_nodout(tree)

    def _parse_source(self, base: str, source: str) -> dict:
        """출력 원천(rcforc·rbdout·nodout) → {키: [[t, x, y, z], …]}. rcforc 키는 (master|slave, 접촉 ID)."""
        if source == "secforc":
            return self._from_binout(base, source)
        text = self._text(f"{base}/{source}")
        if text is None and source in ("rcforc", "nodout"):
            return self._from_binout(base, source)
        if text is None:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"출력 파일 없음: {base}/{source}")
        if source == "rcforc":
            return parse_rcforc(text)
        if source == "rbdout":
            return parse_rbdout(text)
        if source == "nodout":
            return parse_nodout(text)
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"지원하지 않는 출력 원천: {source}")

    def _check_logs(self, base: str) -> None:
        for log in ("d3hsp", "messag"):
            text = self._text(f"{base}/{log}")
            if text is not None and _ERROR_TERM in text:
                raise MatfitError(ErrorCode.NUMERICAL_FAILURE, f"솔버 오류 종료({log})")

    def _extra_flags(self, base: str) -> tuple[str, ...]:
        return ()

    def read(self, raw: RawResultRef, mapping: OutputMapping) -> SimulationResult:
        base = raw.workdir.path
        self._tree = None
        self._check_logs(base)
        parsed: dict[str, dict] = {}
        channels: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {}
        for ch in mapping.channels:
            if ch.source not in parsed:
                parsed[ch.source] = self._parse_source(base, ch.source)
            data = parsed[ch.source]
            key = (_SIDE, ch.entity_id) if ch.source == "rcforc" else ch.entity_id
            arr = data.get(key)
            if arr is None or arr.shape[0] < 2:
                raise MatfitError(ErrorCode.OUTPUT_MISSING, f"채널 {ch.channel}: {ch.source} 엔티티 {ch.entity_id} 없음")
            t, y = _unique_time(arr[:, 0], ch.sign * ch.scale * arr[:, _COMPONENT[ch.component]])
            channels.setdefault(ch.channel, []).append((t, y))
        merged: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for name, parts in channels.items():
            if len(parts) == 1:
                merged[name] = parts[0]
            else:  # 같은 채널의 여러 엔티티(4점 두 가압 접촉)는 합산
                grid, ys = _common(parts)
                merged[name] = (grid, np.sum(ys, axis=0))
        curves: list[tuple[str, CurveSeries]] = []
        t_end = 0.0
        for cname, xch, ych in mapping.curves:
            if ych not in merged or (xch != "time" and xch not in merged):
                raise MatfitError(ErrorCode.OUTPUT_MISSING, f"곡선 {cname}의 채널 없음")
            if xch == "time":
                x, y = merged[ych]
                kind = AxisKind.TIME
            else:
                _, (yv, xv) = _common([merged[ych], merged[xch]])
                x, y = _increasing(xv, yv)
                kind = AxisKind.DISPLACEMENT
            t_end = max(t_end, float(merged[ych][0][-1]))
            if x.size < 2:
                raise MatfitError(ErrorCode.OUTPUT_MISSING, f"곡선 {cname}의 점이 부족하다")
            curves.append((cname, CurveSeries(x, y, kind, AxisKind.FORCE,
                                              U.TIME if kind == AxisKind.TIME else U.LENGTH, U.FORCE,
                                              source_sha256=None, label=cname)))
        termination: str = "normal"
        flags: tuple[str, ...] = ()
        meta = self._text(f"{base}/deck_meta.json")
        if meta is not None:
            end = float(json.loads(meta).get("end_time_s") or 0.0)
            if end > 0 and t_end < _EARLY_FRACTION * end:
                termination, flags = "error", ("early_termination",)
        flags = flags + self._extra_flags(base)
        case_id = raw.job_id.rsplit(".", 1)[-1]
        return SimulationResult(case_id, tuple(sorted(curves, key=lambda c: c[0])), None, None,
                                termination, flags)  # type: ignore[arg-type]
