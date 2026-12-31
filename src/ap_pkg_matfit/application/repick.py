"""이전 실행이 푼 후보를 다른 목적함수로 다시 계산한다(계약 docs/contracts/stage38-bend-goals.md §5·§6). 읽기만 한다.

다시 고르기 실행(파이프라인)·미리보기(`RunService`)·실행 뒤 제안(`GoalAdvisor`)이 같은 후보와 같은 계산을 쓴다. 해석기를 부르지
않는다: 결과 파일이 없거나 내용이 깨진 후보는 뺀다."""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.objectives import ObjectiveSpec, evaluate
from ap_pkg_matfit.domain.optimization import Candidate, CandidateEvaluation, aggregate_candidate
from ap_pkg_matfit.domain.results import SimulationResult, StageResult
from ap_pkg_matfit.domain.specimens import ObservationSet

from ._codec import decode
from ._snapshot import run_dir
from .ports import JobRecord, JobState, ProjectFiles, RunStore
from .project_service import load_observation
from .recipe_compiler import StagePlan

SLOPE_METRIC = "stiffness"


@dataclass(frozen=True, slots=True)
class PastStage:
    """이전 실행의 단계 하나에서 다시 쓸 수 있는 후보."""
    origin_run_id: str                       # 그 단계를 실제로 푼 실행(추가 탐색이 가져온 단계면 조상 실행)
    candidates: tuple[Candidate, ...]        # 모든 케이스의 해석 결과를 읽은 후보(제안 순서, 같은 id·값)
    skipped: int                             # 결과가 없거나 읽지 못해 뺀 후보 수
    best_id: str | None                      # 이전 최적 후보(없던 단계면 None)
    records: Mapping[str, JobRecord]         # 푼 실행의 잡 기록
    results: Mapping[str, SimulationResult]  # 후보의 해석 결과(푼 실행의 잡 id로 찾는다)


@dataclass(frozen=True, slots=True)
class PickedCandidate:
    """후보 하나의 기울기 오차. `error_pct` = 케이스마다의 강성 오차 가운데 가장 큰 것, 한 케이스라도 계산하지 못했으면 None."""
    candidate_id: str
    error_pct: float | None
    values: tuple[tuple[str, float], ...]


def job_id(run_id: str, stage_id: str, candidate_id: str, case_id: str) -> str:
    return f"{run_id}.{stage_id}.{candidate_id}.{case_id}"


def past_stage(files: ProjectFiles, store: RunStore, run_id: str, origin: str, st: StagePlan) -> PastStage | None:
    """`run_id`의 단계 결과와, 그 단계를 푼 실행 `origin`의 잡 기록에서 다시 쓸 후보를 고른다. 단계 결과가 없으면 None."""
    rel = f"{run_dir(run_id)}/{st.result_dir}/stage_result.json"
    if not files.exists(rel):
        return None
    result: StageResult = decode(StageResult, files.read_json(rel))
    records = {j.job_id: j for j in store.load(origin).jobs}

    results: dict[str, SimulationResult] = {}

    def readable(candidate_id: str) -> bool:
        """모든 케이스의 결과 파일이 남아 있고 내용도 그대로인가. 읽은 결과는 `results`에 담는다."""
        jobs = [job_id(origin, st.stage_id, candidate_id, c.case_id) for c in st.cases]
        try:
            got = {j: past_result(files, records[j]) for j in jobs}
        except (KeyError, MatfitError):
            return False
        results.update(got)
        return bool(got)
    usable = tuple(Candidate(e.candidate_id, st.stage_id, i, e.parameters)
                   for i, e in enumerate(result.candidates) if readable(e.candidate_id))
    return PastStage(origin, usable, len(result.candidates) - len(usable), result.best_candidate_id, records, results)


def past_result(files: ProjectFiles, record: JobRecord) -> SimulationResult:
    """끝난 잡 기록이 가리키는 해석 결과(해시 확인). 끝나지 않았거나 읽을 수 없으면 MatfitError."""
    if record.state != JobState.FINISHED or not record.result_path:
        raise MatfitError(ErrorCode.OUTPUT_MISSING, f"해석 결과가 없다: {record.job_id}")
    data = files.read_bytes(record.result_path, record.result_sha256)
    try:
        return decode(SimulationResult, json.loads(data))
    except ValueError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"JSON 형식 오류: {record.result_path}: {e}") from e


def observations(files: ProjectFiles, st: StagePlan) -> dict[str, ObservationSet]:
    return {c.case_id: load_observation(files, ref.path, ref.sha256, case_id=c.case_id)
            for c, ref in zip(st.cases, st.observations)}


def rescore(files: ProjectFiles, st: StagePlan, past: PastStage, objective: ObjectiveSpec) -> tuple[CandidateEvaluation, ...]:
    """다시 쓸 후보마다 새 목적함수의 평가. 파손 응력 지표를 쓰지 않는 하중–변위 목적함수용이다(지그 치수를 넘기지 않는다)."""
    obs = observations(files, st)
    out = []
    for c in past.candidates:
        evs = [evaluate(obs[case.case_id], past.results[job_id(past.origin_run_id, st.stage_id, c.candidate_id, case.case_id)],
                        objective) for case in st.cases]
        out.append(aggregate_candidate(c, [f"{st.stage_id}.{c.candidate_id}.{case.case_id}" for case in st.cases], evs, []))
    return tuple(out)


def best_of(scored: tuple[CandidateEvaluation, ...]) -> CandidateEvaluation | None:
    """실행이 고르는 것과 같은 후보: 점수를 낸 것 가운데 손실이 가장 작은 첫 후보."""
    valid = [e for e in scored if e.status == "evaluated" and e.loss is not None]
    return min(valid, key=lambda e: e.loss) if valid else None       # type: ignore[arg-type,return-value]


def picked(e: CandidateEvaluation | None) -> PickedCandidate | None:
    if e is None:
        return None
    errors = [next((m.rel_error_pct for m in ev.metrics if m.name == SLOPE_METRIC), None) for ev in e.evaluations]
    worst = max(errors) if errors and all(x is not None for x in errors) else None       # type: ignore[type-var]
    return PickedCandidate(e.candidate_id, worst, tuple(e.parameters.values))


__all__ = ["PastStage", "PickedCandidate", "job_id", "past_stage", "past_result", "observations", "rescore", "best_of", "picked",
           "SLOPE_METRIC"]
