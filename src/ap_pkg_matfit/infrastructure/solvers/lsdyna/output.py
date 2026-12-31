"""LS-DYNA ASCII 출력(rcforc·rbdout·nodout 최소 부분집합) 판독기. ASCII가 없으면 MPP `binout*`에서 rcforc·nodout을 읽는다.
secforc(센서 단면력)는 항상 `binout*`에서 읽는다(덱이 binary 3으로 요청).

세 형식 모두 합성 fixture(`tests/fixtures/lsdyna/`) 기준이다. 특히 nodout(변형체 임팩터 변위)은 실제 R16
출력 파일로 검증하지 않았다: 블록 머리의 `at time <t>`와 `<절점 ID> <x-disp> <y-disp> <z-disp> …` 행만 읽는다.
CHIT(단계 8)은 충격 축이 x·y·z 어느 것이든 될 수 있어 rcforc·nodout의 x·y·z 성분을 모두 읽는다
(`ChannelMap.component`). `_ID` 접촉의 rcforc 행 번호가 cid인지는 합성 fixture 기준이며 실파일 미검증이다.
테이프 정적 시험(단계 27c §4.3)은 `deck_meta.json`의 `tape_load`로 알아보고, 에너지 점검과 쉬운 말의 실패 이유를 더한다.
굽힘은 `static_check`가 있으면 같은 에너지 점검만 하고, 기록이 없으면 넘어간다(계약 bend-deck-elements).
"""
from __future__ import annotations

import contextlib
import json
import logging
import re

import numpy as np

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping, RawResultRef
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.energy_check import INVALID_FLAG, UNCHECKED_FLAG, EnergyHistory, energy_flags, kinetic_ratio
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.tape_plan import TapeLoad, carried_energy

from ...files.project_files import LocalProjectFiles
from .energies import binout_energies, parse_glstat_energies
from .lsda import binout_nodout, binout_rcforc, binout_secforc, read_lsda

_log = logging.getLogger(__name__)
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
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"수치 읽기 실패: {s!r}") from e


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


# ---------------------------------------------------------------- 테이프 정적 시험의 실패 이유(계약 stage27c §4.3)

_TAPE_CHANNELS = (("punch_force", "하중"), ("punch_displacement", "변위"))


def _see_log(log: str = "messag") -> str:
    return f"작업 폴더의 {log}에서 LS-DYNA가 멈춘 이유를 확인하세요"


def _tape_values(merged: dict[str, tuple[np.ndarray, np.ndarray]], end: float) -> None:
    """곡선을 만들기 전에 하중·변위 기록이 쓸 만한지 본다. `end` = 덱의 종료 시간 s."""
    if not all(np.isfinite(a).all() for pair in merged.values() for a in pair):
        raise MatfitError(ErrorCode.NUMERICAL_FAILURE,
                          "하중이나 변위에 숫자가 아닌 값(NaN·무한대)이 있습니다 — 계산이 발산했습니다")
    last = min(float(t[-1]) for t, _ in merged.values())
    if last < _EARLY_FRACTION * end:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"계산이 끝까지 가지 않았습니다(기록 {last:.4g} s까지, 종료 시간 {end:.4g} s) — "
                                                    "테이프가 모두 떨어졌거나 요소가 심하게 찌그러졌을 수 있습니다. " + _see_log())
    for name, what in _TAPE_CHANNELS:
        low, high = float(merged[name][1].min()), float(merged[name][1].max())
        if low == high == 0.0:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"{what} 기록이 처음부터 끝까지 0입니다 — 덱의 {what} 출력 자리가 결과와 맞지 "
                                                        "않습니다. 프로그램 담당자에게 알려 주세요")
        if -low > high:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"{what} 부호가 반대로 기록됐습니다(최소 {low:.4g}, 최대 {high:.4g}) — 이 "
                                                        "LS-DYNA의 출력 규칙이 덱과 달라 쓸 수 없습니다. 프로그램 담당자에게 알려 주세요")


class LsDynaResultReader:  # ResultReader
    def __init__(self, files: LocalProjectFiles) -> None:
        self._files = files
        self._tree: tuple[str, dict] | None = None

    def _text(self, rel: str) -> str | None:
        if not self._files.exists(rel):
            return None
        return self._files.read_bytes(rel).decode("utf-8", errors="replace")

    def _binout(self, base: str) -> dict | None:
        """`binout*` 조각을 합친 트리(한 번만 읽는다). 파일이 없으면 None."""
        if self._tree is None or self._tree[0] != base:
            names = [n for n in self._files.list_names(base, "binout") if not n.endswith((".tmp", ".lock"))]
            if not names:
                return None
            self._tree = (base, read_lsda(self._files.read_bytes(n) for n in names))
        return self._tree[1]

    def _from_binout(self, base: str, source: str) -> dict:
        """ASCII 파일이 없으면 MPP `binout*`(LSDA)에서 읽는다(이슈 #15)."""
        tree = self._binout(base)
        if tree is None:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"출력 파일 없음: {base}/{source} (binout도 없음)")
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

    def _error_log(self, base: str) -> str | None:
        """오류 종료가 적힌 솔버 로그의 이름. 없으면 None."""
        for log in ("d3hsp", "messag"):
            text = self._text(f"{base}/{log}")
            if text is not None and _ERROR_TERM in text:
                return log
        return None

    def _check_logs(self, base: str) -> None:
        log = self._error_log(base)
        if log is not None:
            raise MatfitError(ErrorCode.NUMERICAL_FAILURE, f"솔버 오류 종료({log})")

    def _tape_meta(self, base: str) -> dict | None:
        """테이프 정적 시험의 덱이면 `deck_meta.json`, 아니면 None(PKG 시험은 지금 그대로 읽는다)."""
        meta = self._deck_meta(base)
        return meta if meta is not None and "tape_load" in meta else None

    def _deck_meta(self, base: str) -> dict | None:
        text = self._text(f"{base}/deck_meta.json")
        return None if text is None else json.loads(text)

    def _energies(self, base: str) -> EnergyHistory | None:
        """에너지 이력: `binout*`의 glstat, 없으면 ASCII glstat. 쓸 기록이 없으면 None."""
        def binout() -> EnergyHistory | None:
            tree = self._binout(base)
            return None if tree is None else binout_energies(tree)

        def ascii_file() -> EnergyHistory | None:
            text = self._text(f"{base}/glstat")
            return None if text is None else parse_glstat_energies(text)

        for read in (binout, ascii_file):
            with contextlib.suppress(MatfitError):       # 이름이 다르거나 기록이 비어 있음
                hist = read()
                if hist is not None:
                    return hist
        return None

    def _extra_flags(self, base: str) -> tuple[str, ...]:
        """하중을 너무 빠르게 줬는지 에너지로 점검한다(테이프 정적 시험·굽힘). 테이프는 발산한 에너지면 실패다."""
        meta = self._tape_meta(base)
        if meta is None:
            return self._bend_flags(base)
        hist = self._energies(base)
        if hist is None:
            return (UNCHECKED_FLAG,)
        load = decode(TapeLoad, meta["tape_load"])
        start, carried = load.time_at(0.1), carried_energy(load, float(meta["carried_mass_t"]), hist.time)
        flags = energy_flags(hist, start, carried=carried)
        if INVALID_FLAG in flags:
            raise MatfitError(ErrorCode.NUMERICAL_FAILURE,
                              "에너지 기록에 숫자가 아닌 값(NaN·무한대)이 있습니다 — 계산이 발산했습니다")
        return (UNCHECKED_FLAG,) if kinetic_ratio(hist, start, carried) is None else flags

    def _bend_flags(self, base: str) -> tuple[str, ...]:
        """굽힘 덱(`static_check`)만. 볼 에너지 기록이 없거나 숫자가 아니면 표시 없이 로그만 남긴다 — 곡선 판독은 그대로다."""
        check = (self._deck_meta(base) or {}).get("static_check")
        if check is None:
            return ()
        hist = self._energies(base)
        if hist is None or not hist.finite:
            _log.info("%s: 에너지 기록이 없어 하중 속도를 점검하지 못했다", base)
            return ()
        return energy_flags(hist, float(check["start_s"]), carried=np.full(hist.time.shape, float(check["carried_mj"])))

    def _channel(self, base: str, ch: ChannelMap, parsed: dict[str, dict]) -> tuple[np.ndarray, np.ndarray]:
        """(시각, 부호·배율을 곱한 값). `parsed`에는 읽은 원천을 모아 둔다."""
        if ch.source not in parsed:
            parsed[ch.source] = self._parse_source(base, ch.source)
        key = (_SIDE, ch.entity_id) if ch.source == "rcforc" else ch.entity_id
        arr = parsed[ch.source].get(key)
        if arr is None or arr.shape[0] < 2:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"채널 {ch.channel}: {ch.source} 엔티티 {ch.entity_id} 없음")
        return _unique_time(arr[:, 0], ch.sign * ch.scale * arr[:, _COMPONENT[ch.component]])

    def channel(self, base: str, ch: ChannelMap, parsed: dict[str, dict]) -> tuple[np.ndarray, np.ndarray]:
        """끝난 해석의 작업 폴더에서 채널 하나를 다시 읽는다(리포트의 소재 하중, `specimen_load`)."""
        return self._channel(base, ch, parsed)

    def read(self, raw: RawResultRef, mapping: OutputMapping) -> SimulationResult:
        base = raw.workdir.path
        self._tree = None
        tape = self._tape_meta(base)
        if tape is None:
            self._check_logs(base)
        elif (log := self._error_log(base)) is not None:
            raise MatfitError(ErrorCode.NUMERICAL_FAILURE, "LS-DYNA가 오류로 멈췄습니다 — 테이프나 판의 요소가 심하게 찌그러졌을 수 "
                                                           "있습니다. " + _see_log(log))
        parsed: dict[str, dict] = {}
        channels: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {}
        for ch in mapping.channels:
            try:
                channels.setdefault(ch.channel, []).append(self._channel(base, ch, parsed))
            except MatfitError as e:
                if tape is None:
                    raise
                _log.warning("%s: %s", base, e.message)      # 화면 글에는 출력 번호·파일 이름을 넣지 않는다
                raise MatfitError(e.code, f"{dict(_TAPE_CHANNELS)[ch.channel]} 기록을 읽지 못했습니다 — 계산이 시작하자마자 멈췄을 수 "
                                          f"있습니다. {_see_log()}") from e
        merged: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for name, parts in channels.items():
            if len(parts) == 1:
                merged[name] = parts[0]
            else:  # 같은 채널의 여러 엔티티(4점 두 가압 접촉)는 합산
                grid, ys = _common(parts)
                merged[name] = (grid, np.sum(ys, axis=0))
        if tape is not None:
            _tape_values(merged, float(tape["end_time_s"]))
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
                raise MatfitError(ErrorCode.OUTPUT_MISSING, f"곡선 {cname}의 점이 부족하다" if tape is None else
                                  "변위가 늘어난 구간이 없어 하중-변위 곡선을 만들지 못했습니다 — 계산이 제대로 진행되지 않았습니다. "
                                  + _see_log())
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
