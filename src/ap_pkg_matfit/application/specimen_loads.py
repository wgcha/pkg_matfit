"""끝난 실행의 케이스마다 소재(시편)에 가해진 하중을 모은다(단계 33, 계약 docs/contracts/stage33-specimen-load.md).

피팅 단계는 최적 후보, 검증 단계는 최종 값의 해석을 읽는다. 재는 하중이 곧 소재 하중인 시험(`TestKind.load_at_specimen`)은 판독해 둔
결과를 그대로 쓰고, 나머지는 솔버 제공자(`SpecimenLoadReader`)가 작업 폴더의 결과 파일에서 접촉력을 읽는다. 읽지 못하면 까닭만
남긴다: 소재 하중이 없어도 리포트와 물성 카드는 나온다.
"""
from __future__ import annotations

import json
import logging
import posixpath
from collections.abc import Callable, Iterator, Sequence
from typing import Any

import numpy as np

from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimen_load import LINE_KEYS, SPECIMEN, LoadLine, SpecimenLoad
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from ._codec import decode
from ._snapshot import run_dir
from .pipeline import LSDYNA_CHECK_SUFFIX, run_ancestors, stage_origin_run
from .ports import ExecutionProfile, JobRecord, JobState, ProjectFiles, RunStore
from .recipe_compiler import RunPlan, StagePlan
from .registry import Registry

_log = logging.getLogger(__name__)
VALIDATION_CANDIDATE = "c0001"        # 검증 단계는 최종 값 하나만 푼다(`pipeline._run_validation`)
CSV_HEADER = ("stage_id,candidate_id,case_id,time_s,displacement_mm," + ",".join(f"{k}_force_n" for k in LINE_KEYS))
DIRECT_LABEL = "소재 하중(시험이 재는 하중)"
DIRECT_NOTE = "이 시험은 지그가 시편에 직접 힘을 주므로 시험이 재는 하중이 곧 소재에 가해진 하중입니다."
GPU_NOTE = "GPU 해석 결과에는 소재 하중 기록이 없어 그리지 못했습니다."
GPU_HINT = " 솔버 실행 설정의 'LS-DYNA 검증 설정'을 고르고 실행하면 확정한 값을 LS-DYNA로 다시 푼 결과에서 그립니다."
GPU_CHECK_MISSING = " 확정한 값을 LS-DYNA로 다시 푼 해석도 끝나지 않았습니다."
UNREADABLE_NOTE = "해석 작업 폴더의 접촉력 기록(rcforc 또는 binout)을 읽지 못해 그리지 못했습니다. 결과 파일을 지웠거나 옮겼는지 보세요."
UNSUPPORTED_NOTE = "이 솔버의 결과에서는 소재 하중을 읽을 수 없습니다."


def _workdir(rec: JobRecord) -> str:
    """잡의 원본 출력이 있는 폴더 = 판독해 둔 결과 파일이 있는 폴더."""
    return posixpath.dirname(str(rec.result_path))


class SpecimenLoads:
    """`plan_of(run_id)` = 그 실행의 동결 계획(가져온 단계의 솔버 설정을 원래 실행에서 읽는다)."""

    def __init__(self, files: ProjectFiles, store: RunStore, registry: Registry, plan_of: Callable[[str], RunPlan]) -> None:
        self._files = files
        self._store = store
        self._registry = registry
        self._plan_of = plan_of

    def read(self, run_id: str, plan: RunPlan, snapshot_for: Callable[[CaseSpec], Any | None]) -> tuple[SpecimenLoad, ...]:
        """단계·케이스 순서. 값을 정하지 못한 단계와 풀지 못한 케이스는 빠진다."""
        out = []
        for st in plan.stages:
            cand = self._candidate(run_id, st)
            if cand is None:
                continue
            for case in st.cases:
                try:
                    load = self._case(run_id, plan, st, cand, case, snapshot_for)
                except Exception as e:  # noqa: BLE001 - 결과 파일이 상했어도 리포트는 나와야 한다
                    _log.warning("소재 하중 %s/%s/%s: %s", run_id, st.stage_id, case.case_id, e)
                    load = SpecimenLoad(st.stage_id, cand, case.case_id, (), UNREADABLE_NOTE)
                if load is not None:
                    out.append(load)
        return tuple(out)

    def _candidate(self, run_id: str, st: StagePlan) -> str | None:
        if st.kind == "validate":
            return VALIDATION_CANDIDATE
        rel = f"{run_dir(run_id)}/{st.result_dir}/stage_result.json"
        if st.kind != "fit" or not self._files.exists(rel):
            return None
        raw = self._files.read_json(rel)
        best = raw.get("best_candidate_id") if isinstance(raw, dict) else None
        return str(best) if best else None

    def _case(self, run_id: str, plan: RunPlan, st: StagePlan, cand: str, case: CaseSpec,
              snapshot_for: Callable[[CaseSpec], Any | None]) -> SpecimenLoad | None:
        def made(lines: tuple[LoadLine, ...], note: str) -> SpecimenLoad:
            return SpecimenLoad(st.stage_id, cand, case.case_id, lines, note)

        run, solved = run_id, plan
        if st.stage_id in plan.carried_ids():          # 이전 실행에서 가져온 단계: 해석은 그 실행에 있다
            origin = stage_origin_run(self._files, self._store, run_id, st.stage_id)
            if origin is None:
                return None
            run, solved = origin, self._plan_of(origin)
        kind = TEST_KINDS.require(case.test_id)
        if kind.load_at_specimen:
            rec = self._finished(run, st.stage_id, cand, case.case_id)
            curve = self._result(rec).curve("force_time" if kind.x_axis == "time" else "force_displacement") if rec else None
            return None if curve is None else made((LoadLine(SPECIMEN, DIRECT_LABEL, curve),), DIRECT_NOTE)
        profile: ExecutionProfile = solved.profile
        job_cand = cand
        if profile.solver_mode == "gpu":
            if solved.verify_profile is None or st.kind != "fit":           # 다시 푸는 것은 피팅 단계의 확정값뿐이다
                return made((), GPU_NOTE + (GPU_HINT if st.kind == "fit" else ""))
            profile, job_cand = solved.verify_profile, f"{cand}{LSDYNA_CHECK_SUFFIX}"
        rec = self._finished(run, st.stage_id, job_cand, case.case_id)
        if rec is None:
            return made((), GPU_NOTE + GPU_CHECK_MISSING) if job_cand != cand else None
        read = getattr(self._registry.get("solver", profile.solver_ref), "specimen_load", None)
        if read is None:
            return made((), UNSUPPORTED_NOTE)
        result, snapshot = self._result(rec), snapshot_for(case)
        for workdir in self._workdirs(run, rec):
            try:
                return made(*read(case, snapshot, WorkspaceRef(workdir), result))
            except (MatfitError, OSError, ValueError) as e:
                _log.warning("소재 하중 %s: %s", workdir, e)
        return made((), UNREADABLE_NOTE)

    def _finished(self, run_id: str, stage_id: str, cand: str, case_id: str) -> JobRecord | None:
        job_id = f"{run_id}.{stage_id}.{cand}.{case_id}"
        return next((j for j in self._store.load(run_id).jobs
                     if j.job_id == job_id and j.state == JobState.FINISHED and j.result_path), None)

    def _result(self, rec: JobRecord) -> SimulationResult:
        return decode(SimulationResult, json.loads(self._files.read_bytes(str(rec.result_path), rec.result_sha256)))

    def _workdirs(self, run_id: str, rec: JobRecord) -> Iterator[str]:
        """이 잡의 폴더, 그다음 이전 실행들에서 같은 입력으로 푼 잡의 폴더(추가 탐색은 이전 결과를 다시 쓰면서 판독 결과만 옮긴다)."""
        yield _workdir(rec)
        for older in run_ancestors(self._files, self._store, run_id):
            for j in self._store.load(older).jobs:
                if j.state == JobState.FINISHED and j.result_path and j.input_fingerprint == rec.input_fingerprint:
                    yield _workdir(j)


def _cells(values: np.ndarray | None, n: int) -> list[str]:
    return [""] * n if values is None else ["" if np.isnan(v) else format(v, ".9g") for v in values.tolist()]


def specimen_load_csv(loads: Sequence[SpecimenLoad]) -> str:
    """케이스를 이어 붙인 표. 줄은 소재 하중을 기록한 시각(정적은 변위)이고, 다른 하중은 그 시각의 값으로 잇는다(기록이 없는
    구간은 빈칸)."""
    rows = [CSV_HEADER]
    for ld in loads:
        first = ld.line(SPECIMEN)
        if first is None:
            continue
        x, n = first.curve.x, first.curve.x.size
        by_time = first.curve.x_kind == AxisKind.TIME
        columns = [_cells(x if by_time else None, n), _cells(None if by_time else x, n)]
        for key in LINE_KEYS:
            line = ld.line(key)
            columns.append(_cells(None if line is None else np.interp(x, line.curve.x, line.curve.y, np.nan, np.nan), n))
        head = f"{ld.stage_id},{ld.candidate_id},{ld.case_id},"
        rows += [head + ",".join(r) for r in zip(*columns)]
    return "\n".join(rows) + "\n"


def drawn(loads: Sequence[SpecimenLoad]) -> bool:
    return any(ld.lines for ld in loads)


__all__ = ["CSV_HEADER", "DIRECT_NOTE", "GPU_NOTE", "UNREADABLE_NOTE", "SpecimenLoads", "drawn", "specimen_load_csv"]
