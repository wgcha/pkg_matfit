"""GPU Dyna 출력(`gpu_hist.csv`·`gpu_meta.json`, 이슈 #34) 판독기.

LS-DYNA 덱의 OutputMapping(rcforc·rbdout 채널)을 GPU 이력 열에 대응시킨다.
- rcforc 접촉 i ↔ `c<i>_fx/fy/fz`: GPU 값은 슬레이브 쪽 합력(부호 그대로)이다. master 쪽은 크기가 같고 방향이
  반대이므로 (master, i) = −c<i>, (slave, i) = +c<i>로 둔다. i는 덱의 접촉 순번(= LS-DYNA rcforc 번호)으로 본다.
- rbdout 강체 pid ↔ `rb<pid>_dx/dy/dz`(global, LS-DYNA 부호 그대로).
- nodout 절점 ↔ `pm<k>_set<sid>_dof<d>_disp`: `*BOUNDARY_PRESCRIBED_MOTION_SET`이 걸린 절점 세트 sid의 d 방향
  변위(global, LS-DYNA 부호 그대로). 세트에 든 절점(덱의 `*SET_NODE_LIST`)은 모두 이 변위를 갖는다. 탄성 압자의
  변위 기록 절점(안쪽 면 = 처방 세트)이 여기에 해당한다. 채널에 `rigid_pid`가 있으면(강체 팁의 절점) 그 강체의
  `rb<pid>_d*`로 읽는다. 그래도 없으면(초기 속도로 나가는 탄성 팁 등) 그 채널을 쓰는 곡선만 빼고 품질 플래그
  `gpu_displacement_missing`을 단다. 남는 곡선이 없으면 OUTPUT_MISSING.
- secforc 단면 ↔ `<prefix>_secforc.csv`(`time_s, fx_N, fy_N, fz_N[, fres_N]`, 단면 1개). 부호는 LS-DYNA SECFORC와
  같다고 본다(실파일 미검증). 덱이 단면 2개 이상을 요구하면 OUTPUT_MISSING.
c<i> = 덱의 접촉 순번, 슬레이브 쪽 합력 부호는 GPU 실파일(이슈 #34, 2026-12-15 코멘트 `gpu_fd.csv` 대조)로 확인했다.
"""
from __future__ import annotations

import csv
import dataclasses
import io
import json
import posixpath
import re
from typing import NamedTuple

import numpy as np

from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping, RawResultRef
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.results import SimulationResult

from ...execution.local_process import GPU_HIST, GPU_PREFIX, GPU_SECFORC
from .output import _COMPONENT, LsDynaResultReader

GPU_META = f"{GPU_PREFIX}_meta.json"
DISP_MISSING_FLAG = "gpu_displacement_missing"
GPU_MAIN = "main.k"                      # GPU에 넘기는 입력 덱(LS-DYNA 덱 빌더의 main.k)
_CONTACT_RE = re.compile(r"^c(\d+)_f([xyz])$")
_RIGID_RE = re.compile(r"^rb(\d+)_d([xyz])$")
_PM_SET_RE = re.compile(r"^pm\d+_set(\d+)_dof([123])_disp$")
_DOF_AXIS = {"1": "x", "2": "y", "3": "z"}
_SEC_RE = re.compile(r"^f([xyz])(?:_n)?$")
_AXES = ("x", "y", "z")
_MAX_INCLUDE_DEPTH = 8


class GpuHist(NamedTuple):
    rcforc: dict[tuple[str, int], np.ndarray]   # {(side, i): [[t, fx, fy, fz]…]}
    rbdout: dict[int, np.ndarray]               # {pid: [[t, dx, dy, dz]…]}
    node_sets: dict[int, np.ndarray]            # 처방 운동 절점 세트 {sid: [[t, dx, dy, dz]…]}, 처방 안 된 방향은 NaN


def _read_csv(text: str, what: str) -> tuple[dict[str, int], np.ndarray]:
    """GPU CSV → ({열 이름: 번호}, 수치 행렬). 머리행에 time_s가 있어야 한다."""
    reader = csv.reader(io.StringIO(text))
    try:
        header = [h.strip() for h in next(reader)]
    except StopIteration:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU {what} 파일이 비어 있다") from None
    if "time_s" not in header:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU {what} 파일에 time_s 열이 없다")
    rows: list[list[float]] = []
    for r in reader:
        if not r or not any(c.strip() for c in r):
            continue
        try:
            rows.append([float(c) for c in r])
        except ValueError as e:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU {what} 수치 판독 실패: {e}") from e
    if not rows:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU {what} 파일에 행이 없다")
    if any(len(r) != len(header) for r in rows):
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU {what} 파일의 열 수가 머리행과 다르다")
    return {h: i for i, h in enumerate(header)}, np.array(rows, dtype=float)


def parse_gpu_secforc(text: str) -> np.ndarray:
    """`<prefix>_secforc.csv`(단면 1개) → [[t, fx, fy, fz]…]."""
    col, data = _read_csv(text, "단면력")
    axes: dict[str, int] = {}
    for h, i in col.items():
        m = _SEC_RE.match(h.lower())
        if m:
            axes[m.group(1)] = i
    if set(axes) != set(_AXES):
        raise MatfitError(ErrorCode.OUTPUT_MISSING, "GPU 단면력 파일에 fx_N·fy_N·fz_N 열이 없다")
    return np.column_stack([data[:, col["time_s"]]] + [data[:, axes[a]] for a in _AXES])


def parse_gpu_hist(text: str) -> GpuHist:
    """`<prefix>_hist.csv` → rcforc·rbdout 형태 채널과 처방 운동 절점 세트 변위."""
    col, data = _read_csv(text, "이력")
    t = data[:, col["time_s"]]
    contacts: dict[int, dict[str, int]] = {}
    rigids: dict[int, dict[str, int]] = {}
    pm_sets: dict[int, dict[str, int]] = {}
    for h, i in col.items():
        m = _CONTACT_RE.match(h)
        if m:
            contacts.setdefault(int(m.group(1)), {})[m.group(2)] = i
        m = _RIGID_RE.match(h)
        if m:
            rigids.setdefault(int(m.group(1)), {})[m.group(2)] = i
        m = _PM_SET_RE.match(h)
        if m:
            pm_sets.setdefault(int(m.group(1)), {})[_DOF_AXIS[m.group(2)]] = i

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
    nan = np.full_like(t, np.nan)
    ns = {sid: np.column_stack([t] + [data[:, cols[a]] if a in cols else nan for a in _AXES])
          for sid, cols in pm_sets.items()}
    return GpuHist(rc, rb, ns)


def _ints(line: str) -> list[int]:
    """키워드 데이터 줄 → 정수 필드(자유 형식 쉼표 또는 고정 10자). 빈 칸·정수가 아닌 칸은 0."""
    fields = line.split(",") if "," in line else [line[i:i + 10] for i in range(0, len(line), 10)]
    out = []
    for f in fields:
        try:
            out.append(int(f.strip()))
        except ValueError:
            out.append(0)
    return out


def parse_node_sets(text: str, wanted: set[int]) -> tuple[dict[int, list[int]], list[str]]:
    """키파일 본문 → ({sid: 절점 ID…} — `*SET_NODE_LIST[_TITLE]` 중 wanted만, `*INCLUDE` 파일 이름들)."""
    sets: dict[int, list[int]] = {}
    includes: list[str] = []
    kw = ""
    card = 0
    sid = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.startswith("$"):
            continue
        if line.startswith("*"):
            kw = line.split()[0].upper()
            card, sid = 0, None
            continue
        if kw == "*INCLUDE":
            includes.append(line.strip())
            continue
        if not kw.startswith("*SET_NODE_LIST"):
            continue
        if kw.endswith("_TITLE") and card == 0:      # 제목 줄
            card = 1
            continue
        if sid is None:
            sid = _ints(line)[0]
            continue
        if sid in wanted:
            sets.setdefault(sid, []).extend(n for n in _ints(line) if n > 0)
    return sets, includes


class GpuResultReader(LsDynaResultReader):  # ResultReader
    """GPU Dyna 결과 판독. 곡선 조립·조기 종료 판정은 LS-DYNA 판독기와 같다."""

    _hist: tuple[str, GpuHist] | None = None
    _nodes: tuple[str, dict[int, np.ndarray]] | None = None
    _sec_ids: list[int] = []

    def _gpu(self, base: str) -> GpuHist:
        if self._hist is None or self._hist[0] != base:
            text = self._text(f"{base}/{GPU_HIST}")
            if text is None:
                raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU 출력 파일 없음: {base}/{GPU_HIST}")
            self._hist = (base, parse_gpu_hist(text))
        return self._hist[1]

    def _deck_node_sets(self, base: str, wanted: set[int]) -> dict[int, list[int]]:
        """잡 덱(main.k와 그 `*INCLUDE`)에서 wanted 절점 세트의 절점 ID."""
        found: dict[int, list[int]] = {}
        seen: set[str] = set()
        todo = [(posixpath.normpath(f"{base}/{GPU_MAIN}"), 0)]
        while todo:
            rel, depth = todo.pop()
            if rel in seen or depth > _MAX_INCLUDE_DEPTH or rel.startswith(".."):
                continue
            seen.add(rel)
            text = self._text(rel)
            if text is None:
                continue
            sets, includes = parse_node_sets(text, wanted)
            for sid, ids in sets.items():
                found.setdefault(sid, []).extend(ids)
            here = posixpath.dirname(rel)
            todo += [(posixpath.normpath(f"{here}/{inc}"), depth + 1) for inc in includes
                     if inc and not inc.startswith("/") and "\\" not in inc and ":" not in inc]
        return found

    def _nodout(self, base: str) -> dict[int, np.ndarray]:
        """nodout 형태 {절점: [[t, dx, dy, dz]…]}: 처방 운동 절점 세트 변위를 세트의 모든 절점에 둔다."""
        if self._nodes is None or self._nodes[0] != base:
            ns = self._gpu(base).node_sets
            members = self._deck_node_sets(base, set(ns)) if ns else {}
            self._nodes = (base, {nid: ns[sid] for sid, ids in members.items() for nid in ids})
        return self._nodes[1]

    def _secforc(self, base: str) -> dict[int, np.ndarray]:
        """단면 1개 파일 → {요청 단면 ID: [[t, fx, fy, fz]…]}."""
        text = self._text(f"{base}/{GPU_SECFORC}")
        if text is None:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, f"GPU 단면력 파일 없음: {base}/{GPU_SECFORC}")
        return {sid: parse_gpu_secforc(text) for sid in self._sec_ids}

    def _parse_source(self, base: str, source: str) -> dict:
        if source == "secforc":
            return self._secforc(base)
        hist = self._gpu(base)
        if source == "rcforc":
            return hist.rcforc
        if source == "rbdout":
            return hist.rbdout
        if source == "nodout":
            return self._nodout(base)
        raise MatfitError(ErrorCode.OUTPUT_MISSING,
                          f"GPU 출력에는 {source}가 없다(접촉력 rcforc·단면력 secforc·강체 변위 rbdout·처방 절점 변위만 지원)")

    def _check_logs(self, base: str) -> None:
        pass                                  # GPU는 d3hsp·messag가 없다. 캐시는 read()에서 비운다

    def _node_channel(self, base: str, ch: ChannelMap) -> tuple[ChannelMap | None, str]:
        """nodout 채널 → (GPU에서 읽을 채널, ""), 못 읽으면 (None, 사유).
        처방 운동 세트 절점·처방 방향이면 그대로, 강체 절점(rigid_pid)이면 그 강체의 rbdout."""
        arr = self._nodout(base).get(ch.entity_id)
        if arr is not None and np.isfinite(arr[:, _COMPONENT[ch.component]]).all():
            return ch, ""
        if ch.rigid_pid and ch.rigid_pid in self._gpu(base).rbdout:
            return dataclasses.replace(ch, source="rbdout", entity_id=ch.rigid_pid, rigid_pid=0), ""
        if arr is not None:
            return None, (f"채널 {ch.channel}: 절점 {ch.entity_id}의 {ch.component} 방향 변위는 "
                          "처방되지 않아 GPU 출력에 없다")
        rigid = f"·강체 rb{ch.rigid_pid}_d* 열" if ch.rigid_pid else ""
        return None, (f"채널 {ch.channel}: GPU 출력에 절점 {ch.entity_id} 변위가 없다"
                      f"(처방 운동 절점 세트 pm<k>_set<sid>_dof<d>_disp 열{rigid}만 읽는다)")

    def read(self, raw: RawResultRef, mapping: OutputMapping) -> SimulationResult:
        base = raw.workdir.path
        self._hist = self._nodes = None
        self._sec_ids = sorted({ch.entity_id for ch in mapping.channels if ch.source == "secforc"})
        if len(self._sec_ids) > 1:
            raise MatfitError(ErrorCode.OUTPUT_MISSING,
                              f"GPU 단면력은 단면 1개만 읽는다(요청 단면 {self._sec_ids})")
        channels: list[ChannelMap] = []
        missing: dict[str, str] = {}
        for ch in mapping.channels:        # 절점 변위는 처방 운동 세트 절점·처방 방향·강체 절점만 GPU 출력에 있다
            if ch.source != "nodout":
                channels.append(ch)
                continue
            use, why = self._node_channel(base, ch)
            if use is None:
                missing.setdefault(ch.channel, why)
            else:
                channels.append(use)
        curves = tuple(c for c in mapping.curves if c[1] not in missing and c[2] not in missing)
        if missing and not curves:
            raise MatfitError(ErrorCode.OUTPUT_MISSING, next(iter(missing.values())))
        # 변위를 못 읽는 채널은 그 채널을 쓰는 곡선만 뺀다(예: 탄성 팁 CHIT의 하중-변위, 하중-시간은 남음)
        result = super().read(raw, OutputMapping(tuple(c for c in channels if c.channel not in missing), curves))
        if missing:
            result = dataclasses.replace(result, quality_flags=result.quality_flags + (DISP_MISSING_FLAG,))
        return result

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
