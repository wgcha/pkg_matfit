"""가상검증 실행(단계 19 §4.4·§5): 칸 조립(모델·재료·카드 컨텍스트)과 칸 결과·실행 결과 파일.

실행기(`pipeline.RunExecutor._run_verify`)가 이 함수들을 부른다. 이 모듈은 `pipeline`·`virtual_test_service`를 import하지
않는다(README §6.3). 결과 파일에는 시각·run_id·시도 번호·재사용 여부를 넣지 않는다: 같은 계획이면 결과 바이트가 같다
(끊김 없이 돈 실행 = 중단·재개한 실행).
"""
from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.curves import (
    AxisKind,
    CurveSeries,
    feature_value,
    impact_features,
    metric_summary,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.materials import MaterialState, with_raw_cards
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.verify import METRIC_UNITS, default_metrics, diff_pct

from ._codec import decode
from .evaluations import (
    BuiltModel,
    EvalOutcome,
    EvalRequest,
    ModelBuilder,
    _mid_card_context,
    material_rate,
)
from .package_import import package_mesh_loader
from .ports import ProjectFiles
from .project_service import load_observation
from .recipe_links import case_card_context
from .registry import Registry
from .verify_plan import (
    CellExclusion,
    VariantMaterial,
    VerifyCellPlan,
    VerifyPlan,
    VerifyVariantPlan,
)

VERIFY_DIR = "verify"                                   # 실행 폴더 기준
RESULT_FILE = f"{VERIFY_DIR}/result.json"
METRICS_FILE = f"{VERIFY_DIR}/metrics.csv"
CHANGED_NOTE = "시험 데이터가 실행 요청 뒤 바뀌어 비교하지 않음"
CellStatus = Literal["ok", "failed", "cancelled", "not_run"]
WRITTEN = ("ok", "failed")                              # 칸 결과 파일을 쓰는 상태(§10)


def job_id(run_id: str, variant_id: str, case_id: str) -> str:
    return f"{run_id}.{variant_id}.{case_id}"


def cell_key(variant_id: str, case_id: str) -> str:
    """칸 파일 이름(`<variant_id>.<case_id>`, 실행 폴더 기준 경로에 쓴다)."""
    return f"{variant_id}.{case_id}"


def cell_path(variant_id: str, case_id: str) -> str:
    return f"{VERIFY_DIR}/cells/{cell_key(variant_id, case_id)}.json"


def curve_path(variant_id: str, case_id: str) -> str:
    return f"{VERIFY_DIR}/curves/{cell_key(variant_id, case_id)}.csv"


# ---------------------------------------------------------------- 결과 DTO(§5.1·§5.2)

@dataclass(frozen=True, slots=True)
class VerifyCellResult:
    """칸 결과(`verify/cells/<v>.<c>.json`). metrics·observed·diff_pct = (지표, 값|None) 시험 종류 지표 순.
    curve_file = 실행 폴더 기준 곡선 CSV(모든 결과 곡선, `curve,x,y,x_unit,y_unit`)."""
    variant_id: str
    case_id: str
    test_id: str
    status: CellStatus
    error_code: str | None
    detail: str
    combo: str
    model_id: str | None
    primary_curve: str | None
    metrics: tuple[tuple[str, float | None], ...]
    observed: tuple[tuple[str, float | None], ...] = ()
    diff_pct: tuple[tuple[str, float | None], ...] = ()
    dataset_id: str | None = None
    note: str = ""
    curve_file: str | None = None
    curve_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class ResultVariant:
    variant_id: str
    label: str
    package_id: str
    package_geometry_hash: str
    materials: tuple[VariantMaterial, ...]
    error: str = ""


@dataclass(frozen=True, slots=True)
class ResultCase:
    case_id: str
    test_id: str
    condition_id: str | None
    dataset_id: str | None
    metrics: tuple[str, ...]
    units: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ResultCounts:
    planned: int
    ok: int
    failed: int
    cancelled: int
    not_run: int
    excluded: int


@dataclass(frozen=True, slots=True)
class VerifyRunResult:
    """`verify/result.json`: 쓴 카드(card_id·sha256·이름·kind·출처)와 칸별 확정본(combo)이 남는다. demo = Mock 솔버 또는
    합성 데이터. cells = 실행 칸만(설계안 순 × 케이스 순)."""
    schema: int
    plan_hash: str
    study_hash: str
    profile_id: str
    solver_ref: str
    demo: bool
    variants: tuple[ResultVariant, ...]
    cases: tuple[ResultCase, ...]
    cells: tuple[VerifyCellResult, ...]
    excluded: tuple[CellExclusion, ...]
    counts: ResultCounts


# ---------------------------------------------------------------- 칸 조립(§4.4-3)

def material_line(v: VerifyVariantPlan) -> str:
    """STAGE_STARTED 글: "재료 emc ← EMC_A(값 카드), die ← DIE_1(값 카드, 수정됨), sub ← 직접 입력"."""
    parts = []
    for m in v.materials:
        if m.source == "input":
            parts.append(f"{m.material} ← 직접 입력")
            continue
        kind = {"value": "값 카드", "raw": "원본 카드"}.get(m.kind, m.kind or "?")
        extra = ", 수정됨" if m.edited else ""
        tag = " [설계안]" if m.source == "override" else ""
        parts.append(f"{m.material} ← {m.name or m.card_id}({kind}{extra}){tag}")
    return "재료 " + (", ".join(parts) if parts else "-")


def build_cells(plan: VerifyPlan, registry: Registry, files: ProjectFiles, run_id: str,
                register: Callable[[str, str, str | None, str, str], None]
                ) -> tuple[list[EvalRequest], dict[str, BuiltModel], list[tuple[str, ErrorCode, str]]]:
    """실행 칸 → 평가 요청(칸 순서). (설계안, 메쉬)별 ModelBuilder, (설계안, 속도)별 재료를 한 번만 만든다. 모든 칸을
    `register(job_id, variant_id, None, case_id, 작업 폴더)`한 뒤 조립한다. 모델·재료 조립 실패(MatfitError)는 그 칸만
    실패: (job_id, 코드, 사유)."""
    model = registry.get("material", plan.material_model_ref)
    snapshots = plan.link_snapshots()
    loader = package_mesh_loader(files)
    builders: dict[tuple[str, str], ModelBuilder] = {}
    materials: dict[tuple[str, str], MaterialState | MatfitError] = {}
    requests: list[EvalRequest] = []
    built: dict[str, BuiltModel] = {}
    failed: list[tuple[str, ErrorCode, str]] = []
    for cell in plan.cells:
        cid = cell.case.case_id
        jid = job_id(run_id, cell.variant_id, cid)
        register(jid, cell.variant_id, None, cid, f"runs/{run_id}/jobs/{cell_key(cell.variant_id, cid)}")
    for cell in plan.cells:
        cid = cell.case.case_id
        jid = job_id(run_id, cell.variant_id, cid)
        v = plan.variant(cell.variant_id)
        try:
            bkey = (v.variant_id, content_hash(cell.mesh))
            if bkey not in builders:
                builders[bkey] = ModelBuilder(registry, v.package, cell.mesh, snapshots, package_mesh=loader)
            builder = builders[bkey]
            rate = material_rate(cell.case.test_id)
            mkey = (v.variant_id, rate)
            if mkey not in materials:
                try:
                    materials[mkey] = with_raw_cards(
                        model.resolve(v.baseline, v.material_modes, rate), v.raw_cards)  # type: ignore[attr-defined]
                except MatfitError as e:
                    materials[mkey] = e
            material = materials[mkey]
            if isinstance(material, MatfitError):
                raise material
            b = builder.build(cell.case)
            cctx = case_card_context(_mid_card_context(plan.profile.solver_ref, v.package), cell.case, snapshots)
        except MatfitError as e:
            failed.append((jid, e.code, e.message))
            continue
        built[jid] = b
        requests.append(EvalRequest(jid, b, material, cctx,
                                    WorkspaceRef(f"runs/{run_id}/jobs/{cell_key(cell.variant_id, cid)}")))
    return requests, built, failed


# ---------------------------------------------------------------- 칸 결과(§5.1)

def _fmt(v: float) -> str:
    return repr(float(v))


def curve_csv(result: SimulationResult) -> bytes:
    """S9 형식 곡선 CSV(모든 결과 곡선): `curve,x,y,x_unit,y_unit`. 곡선 이름·단위는 csv 규칙으로 이스케이프한다(쉼표·
    따옴표·줄바꿈이 있으면 따옴표로 감쌈, 없으면 그대로)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["curve", "x", "y", "x_unit", "y_unit"])
    for name, c in result.curves:
        w.writerows([name, _fmt(x), _fmt(y), c.x_unit, c.y_unit] for x, y in zip(c.x.tolist(), c.y.tolist()))
    return buf.getvalue().encode("utf-8")


def metric_values(curve: CurveSeries, cell: VerifyCellPlan, flexure: object
                  ) -> tuple[tuple[tuple[str, float | None], ...], str]:
    """곡선 → 칸 지표(시험 종류 지표 순). x가 변위면 `metric_summary`(계획의 파손 판정·강성 구간), 시간이면 `impact_features`.
    계산 실패는 값만 None(사유 글)."""
    try:
        if curve.x_kind == AxisKind.DISPLACEMENT:
            summary, impact = metric_summary(curve, flexure, cell.failure_rule, cell.stiffness_fraction), None  # type: ignore[arg-type]
        else:
            summary, impact = None, impact_features(curve)
    except MatfitError as e:
        return tuple((m, None) for m in cell.metrics), f"지표 계산 실패: {e.message}"
    out: list[tuple[str, float | None]] = []
    for m in cell.metrics:
        try:
            val = feature_value(m, summary, impact, curve)
        except MatfitError:
            val = None
        out.append((m, None if val is None else float(val)))
    return tuple(out), ""


def _clean(detail: str, run_id: str) -> str:
    """결과 파일에 실행 ID·실행 폴더 경로가 들어가지 않게 한다(같은 계획 = 같은 바이트)."""
    return detail.replace(f"runs/{run_id}/", "").replace(run_id, "<run>") if detail else ""


def cell_result(files: ProjectFiles, plan: VerifyPlan, cell: VerifyCellPlan, outcome: EvalOutcome | None,
                built: BuiltModel | None, run_id: str) -> tuple[VerifyCellResult, bytes | None]:
    """칸 결과와 곡선 CSV 바이트(끝난 칸만). outcome None = 풀지 않음."""
    cid = cell.case.case_id
    base = dict(variant_id=cell.variant_id, case_id=cid, test_id=cell.case.test_id, combo=cell.combo,
                model_id=built.model_id if built is not None else None, dataset_id=cell.case.dataset_id)
    none_metrics = tuple((m, None) for m in cell.metrics)
    if outcome is None or outcome.status != "finished" or outcome.result is None:
        if outcome is None:
            status: CellStatus = "not_run"
        elif outcome.status == "cancelled":
            status = "cancelled" if outcome.attempts > 0 else "not_run"
        else:
            status = "failed"
        code = None if outcome is None or outcome.error_code is None else str(outcome.error_code)
        if status == "failed" and code is None:
            code = str(ErrorCode.INTERNAL)
        detail = _clean(outcome.detail, run_id) if outcome is not None else ""
        return VerifyCellResult(**base, status=status, error_code=code, detail=detail, primary_curve=None,  # type: ignore[arg-type]
                                metrics=none_metrics, note=cell.note), None
    result = outcome.result
    assert built is not None
    name = built.profile.curve
    primary = result.curve(name)
    notes = [cell.note] if cell.note else []
    metrics: tuple[tuple[str, float | None], ...] = none_metrics
    if primary is None:
        notes.append(f"주 곡선 {name} 없음")
    else:
        metrics, why = metric_values(primary, cell, built.geometry.flexure)
        if why:
            notes.append(why)
    observed: tuple[tuple[str, float | None], ...] = ()
    diffs: tuple[tuple[str, float | None], ...] = ()
    obs = cell.observation
    if obs is not None:
        try:
            target = load_observation(files, obs.path, obs.sha256).target
        except MatfitError:
            notes.append(CHANGED_NOTE)
        else:
            observed, why = metric_values(target, cell, built.geometry.flexure)
            if why:
                notes.append(f"시험 데이터 {why}")
            sim = dict(metrics)
            diffs = tuple((m, diff_pct(sim.get(m), o)) for m, o in observed)
    data = curve_csv(result)
    return VerifyCellResult(**base, status="ok", error_code=None, detail="", primary_curve=name if primary else None,  # type: ignore[arg-type]
                            metrics=metrics, observed=observed, diff_pct=diffs, note="; ".join(notes),
                            curve_file=curve_path(cell.variant_id, cid), curve_sha256=sha256_bytes(data)), data


def write_cell(files: ProjectFiles, run_id: str, res: VerifyCellResult, curve: bytes | None) -> None:
    rd = f"runs/{run_id}"
    if curve is not None and res.curve_file is not None:
        files.write_bytes_atomic(f"{rd}/{res.curve_file}", curve, kind="verify_curve")
    files.write_json_atomic(f"{rd}/{cell_path(res.variant_id, res.case_id)}", res, kind="verify_cell")


def read_cell(files: ProjectFiles, run_id: str, variant_id: str, case_id: str) -> VerifyCellResult | None:
    rel = f"runs/{run_id}/{cell_path(variant_id, case_id)}"
    if not files.exists(rel):
        return None
    try:
        return decode(VerifyCellResult, files.read_json(rel))  # type: ignore[no-any-return]
    except (MatfitError, ValueError):
        return None


# ---------------------------------------------------------------- 실행 결과(§5.2)

def run_result(files: ProjectFiles, plan: VerifyPlan, plan_hash: str, cells: Sequence[VerifyCellResult]
               ) -> VerifyRunResult:
    """demo = Mock 솔버이거나, 실제로 비교한 칸(ok·시험 데이터 지표 있음)의 시험 데이터 중 합성 데이터가 있다."""
    demo = str(plan.profile.solver_ref).startswith("mock")
    if not demo:
        compared = {(c.variant_id, c.case_id) for c in cells if c.status == "ok" and c.observed}
        for cell in plan.cells:
            if cell.observation is None or (cell.variant_id, cell.case.case_id) not in compared:
                continue
            try:
                if load_observation(files, cell.observation.path, cell.observation.sha256).target.synthetic:
                    demo = True
                    break
            except MatfitError:
                continue
    variants = tuple(ResultVariant(v.variant_id, v.label, v.package.package_id, package_geometry_hash(v.package),
                                   v.materials, v.error) for v in plan.variants)
    cases = []
    for c in plan.cases:
        ms = next((cell.metrics for cell in plan.cells if cell.case.case_id == c.case_id), None)
        if ms is None:
            try:
                ms = default_metrics(c.test_id)
            except MatfitError:
                ms = ()
        cases.append(ResultCase(c.case_id, c.test_id, c.condition_id, c.dataset_id, tuple(ms),
                                tuple(METRIC_UNITS.get(m, "") for m in ms)))
    st = [c.status for c in cells]
    counts = ResultCounts(len(plan.cells), st.count("ok"), st.count("failed"), st.count("cancelled"),
                          st.count("not_run"), len(plan.excluded))
    return VerifyRunResult(1, plan_hash, plan.study_hash, plan.profile.profile_id, plan.profile.solver_ref, demo,
                           variants, tuple(cases), tuple(cells), plan.excluded, counts)


def _num(v: float | None) -> str:
    return "" if v is None else _fmt(v)


def metrics_csv(plan: VerifyPlan, result: VerifyRunResult) -> bytes:
    """`variant_id,label,case_id,test_id,status,metric,unit,value,observed,diff_pct`(실행 칸 × 지표)."""
    labels = {v.variant_id: v.label for v in plan.variants}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["variant_id", "label", "case_id", "test_id", "status", "metric", "unit", "value", "observed",
                "diff_pct"])
    for c in result.cells:
        obs, diff = dict(c.observed), dict(c.diff_pct)
        for m, val in c.metrics:
            w.writerow([c.variant_id, labels.get(c.variant_id, ""), c.case_id, c.test_id, c.status, m,
                        METRIC_UNITS.get(m, ""), _num(val), _num(obs.get(m)), _num(diff.get(m))])
    return buf.getvalue().encode("utf-8")


def finish(files: ProjectFiles, plan: VerifyPlan, plan_hash: str, run_id: str,
           outcomes: Mapping[str, EvalOutcome], built: Mapping[str, BuiltModel]) -> VerifyRunResult:
    """모든 실행 칸의 결과를 다시 계산해 `result.json`·`metrics.csv`를 쓴다(결정적). 칸 결과 파일은 끝난 칸(ok·failed)만
    쓴다(훅이 쓴 파일을 덮어씀). 취소·미실행 칸은 `result.json`에만 있고, 이전 시도의 칸 파일이 있으면 그대로 둔다
    (격자는 취소 잡 행을 그 파일보다 먼저 본다)."""
    cells: list[VerifyCellResult] = []
    for cell in plan.cells:
        jid = job_id(run_id, cell.variant_id, cell.case.case_id)
        res, curve = cell_result(files, plan, cell, outcomes.get(jid), built.get(jid), run_id)
        if res.status in WRITTEN:
            write_cell(files, run_id, res, curve)
        cells.append(res)
    result = run_result(files, plan, plan_hash, cells)
    files.write_json_atomic(f"runs/{run_id}/{RESULT_FILE}", result, kind="verify_result")
    files.write_bytes_atomic(f"runs/{run_id}/{METRICS_FILE}", metrics_csv(plan, result), kind="verify_metrics")
    return result


def read_result(files: ProjectFiles, run_id: str) -> VerifyRunResult | None:
    rel = f"runs/{run_id}/{RESULT_FILE}"
    if not files.exists(rel):
        return None
    return decode(VerifyRunResult, json.loads(files.read_bytes(rel)))  # type: ignore[no-any-return]


__all__ = [
    "CHANGED_NOTE",
    "METRICS_FILE",
    "RESULT_FILE",
    "VERIFY_DIR",
    "WRITTEN",
    "ResultCase",
    "ResultCounts",
    "ResultVariant",
    "VerifyCellResult",
    "VerifyPlan",
    "VerifyRunResult",
    "build_cells",
    "cell_key",
    "cell_path",
    "cell_result",
    "curve_csv",
    "curve_path",
    "finish",
    "job_id",
    "material_line",
    "metric_values",
    "metrics_csv",
    "read_cell",
    "read_result",
    "run_result",
    "write_cell",
]
