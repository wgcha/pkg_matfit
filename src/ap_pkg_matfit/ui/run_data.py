"""그래픽 화면용 데이터: 실행 폴더 산출물을 *표시용으로 읽고* 그림에 맞게 정리한다(Qt 비의존).

계산·실행 제어는 하지 않는다. 읽기만 하며, 파일이 아직 없으면 빈 값으로 돌려준다.
"""
from __future__ import annotations

import csv
import io
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, onset_shift_s, pulse_incomplete
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import _files

FIVE_METRICS = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
METRIC_KO = {"stiffness": "강성", "max_load": "최대 하중", "failure_energy": "파괴 에너지",
             "failure_stress": "파괴 응력", "failure_displacement": "파괴 변위",
             "peak_force": "최대 충격력", "peak_time": "최대 시각", "impulse": "충격량", "rise_time": "상승 시간",
             "contact_time": "접촉 시간", "loading_slope": "상승 기울기"}
DEMO_TEXT = "데모 데이터(Mock/합성) — 실제 물성 아님"


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _read_csv(p: Path) -> list[dict[str, str]]:
    try:
        return list(csv.DictReader(io.StringIO(p.read_text(encoding="utf-8-sig"))))
    except OSError:
        return []


def _f(v: object) -> float:
    try:
        return float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float("nan")


# ---------------------------------------------------------------- 계획·데모 판별

@dataclass(frozen=True)
class RunBrief:
    """실행 목록 한 줄용 요약(실행 폴더 manifest.json 표시용 읽기)."""
    run_id: str
    mode: str = ""
    recipe_id: str = ""
    recipe_path: str = ""
    created_utc: str = ""


def run_brief(root: Path, run_id: str) -> RunBrief:
    d = _read_json(_files.run_path(root, run_id) / "manifest.json")
    if not isinstance(d, dict):
        return RunBrief(run_id)
    return RunBrief(run_id, str(d.get("mode") or ""), str(d.get("recipe_id") or ""), str(d.get("recipe_path") or ""),
                    str(d.get("created_utc") or ""))


def load_plan(root: Path, run_id: str) -> dict[str, Any] | None:
    d = _read_json(_files.run_path(root, run_id) / "snapshot" / "plan.json")
    return d.get("plan") if isinstance(d, dict) else None


def is_demo(root: Path, run_id: str) -> bool:
    """Mock 솔버 프로필이거나 관측 데이터가 합성(synthetic)이면 데모 데이터다."""
    rd = _files.run_path(root, run_id)
    prof = _read_json(rd / "snapshot" / "execution_profile.json") or {}
    if str(prof.get("solver_ref", "")).startswith("mock"):
        return True
    inputs = _read_json(rd / "snapshot" / "inputs.json") or {}
    for ob in inputs.get("observations", []):
        meta = _read_json(Path(root).joinpath(*str(ob.get("path", "")).split("/")))
        if isinstance(meta, dict) and meta.get("synthetic"):
            return True
    return False


# ---------------------------------------------------------------- 파이프라인 상태

PENDING, RUNNING, DONE, FAILED, BLOCKED, CANCELLED = "pending", "running", "done", "failed", "blocked", "cancelled"
AWAITING = "awaiting"            # 수동 Lock 확정 대기


@dataclass
class Node:
    key: str
    title: str
    subtitle: str = ""
    state: str = PENDING
    done: int = 0
    planned: int | None = None
    column: int = -1                 # 플로차트 열(같은 열 = 같은 Wave, 세로로 나란히). -1이면 목록 순서


def _test_label(test_id: str) -> str:
    """Stage 부제: 시험(또는 같은 계열)의 곡선 이름(TestKind.curve_label), 모르면 ID 앞부분."""
    k = TEST_KINDS.match(test_id)
    return k.curve_label if k is not None else test_id.partition("@")[0]


test_label = _test_label


def pipeline_nodes(plan: Mapping[str, Any] | None) -> list[Node]:
    """환경 → 모델·메쉬 → Wave별 Stage(같은 Wave는 같은 열) → Lock → … → 검증 → 승인·발행."""
    nodes = [Node("env", "환경", "프로필·입력", column=0), Node("model", "모델·메쉬", "덱 생성", column=1)]
    stages = (plan or {}).get("stages") or [
        {"stage_id": "static_fit", "kind": "fit", "test_id": "bending", "lock_output": "static_properties"},
        {"stage_id": "impact_fit", "kind": "fit", "test_id": "impact"},
        {"stage_id": "validation", "kind": "validate", "test_id": "impact"}]
    if (plan or {}).get("mode") == "model_only":
        return nodes
    col = 2
    fit_no = 0
    groups: list[list[Mapping[str, Any]]] = []
    for i, st in enumerate(stages):
        wave = st.get("wave", i)
        if groups and st.get("kind") != "validate" and groups[-1][0].get("kind") != "validate" \
                and groups[-1][0].get("wave", -1) == wave:
            groups[-1].append(st)
        else:
            groups.append([st])
    for grp in groups:
        locks: list[Node] = []
        for st in grp:
            sid = str(st.get("stage_id"))
            if st.get("kind") == "validate":
                nodes.append(Node(sid, "검증", "독립 순위", column=col))
                continue
            fit_no += 1
            sub = _test_label(str(st.get("test_id", "")))
            if len(grp) > 1:
                sub = f"{sub} · 병렬"
            nodes.append(Node(sid, f"Stage {fit_no}", sub, column=col))
            if st.get("lock_output"):
                manual = st.get("lock_confirmation") == "manual"
                locks.append(Node(f"lock:{sid}", "Lock", f"{st.get('lock_output')}{' · 수동 확정' if manual else ''}"))
        col += 1
        for n in locks:
            n.column = col
            nodes.append(n)
        if locks:
            col += 1
    nodes.append(Node("approve", "승인·발행", "검토", column=col))
    return nodes


class PipelineTracker:
    """실행 이벤트를 받아 플로차트 노드 상태를 갱신한다(이벤트 순서대로 다시 재생 가능)."""

    def __init__(self, plan: Mapping[str, Any] | None = None) -> None:
        self.nodes = pipeline_nodes(plan)
        self._by = {n.key: n for n in self.nodes}
        self.current: str | None = None
        self._approved = False
        self.awaiting: list[str] = []          # Lock 확정 대기 Stage ID(이벤트 순)

    def node(self, key: str) -> Node | None:
        return self._by.get(key)

    def _finish_before(self, key: str) -> None:
        """`key` 노드보다 앞 열(같은 Wave는 제외)의 미완료 노드를 완료로 둔다."""
        target = self._by[key]
        for n in self.nodes:
            if n.key == key:
                break
            if n.column >= 0 and target.column >= 0 and n.column >= target.column:
                continue
            if n.state in (PENDING, RUNNING, AWAITING):
                n.state = DONE

    def feed(self, ev: Any) -> None:
        code = str(ev.message_code)
        sid = ev.stage_id
        if code == "RUN_QUEUED":
            if self._by["env"].state == PENDING:
                self._by["env"].state = RUNNING
        elif code == "RUN_STARTED":
            if self._by["env"].state != DONE:
                self._by["env"].state = DONE
            if self._by["model"].state != DONE:
                self._by["model"].state = RUNNING
                self.current = "model"
        elif code == "MODEL_WRITTEN":
            m = self._by["model"]
            m.state, m.done, m.planned = RUNNING, ev.done_count, ev.planned_count
        elif code == "STAGE_STARTED" and sid in self._by:
            self._finish_before(sid)
            n = self._by[sid]
            n.state, n.done, n.planned = RUNNING, ev.done_count, ev.planned_count
            self.current = sid
        elif sid in self._by and code in ("JOB_FINISHED", "JOB_REUSED", "CHECKPOINT_COMMITTED", "BATCH_PROPOSED",
                                          "JOB_STARTED", "JOB_FAILED", "VALIDATION_FINISHED"):
            n = self._by[sid]
            n.done, n.planned = ev.done_count, ev.planned_count
            if n.state == PENDING:
                n.state = RUNNING
        elif code == "GATE_DECIDED" and sid in self._by:
            if str(ev.detail) not in ("passed", "pass", "warn", "warning"):
                self._by[sid].state = BLOCKED
        elif code == "LOCK_WRITTEN" and sid is not None and f"lock:{sid}" in self._by:
            self._by[f"lock:{sid}"].state = DONE
        elif code == "LOCK_AWAITING" and sid is not None:
            if sid in self._by and self._by[sid].state in (PENDING, RUNNING):
                self._by[sid].state = DONE
            lk = self._by.get(f"lock:{sid}")
            if lk is not None:
                lk.state = AWAITING
            if sid not in self.awaiting:
                self.awaiting.append(sid)
        elif code == "LOCK_CONFIRMED" and sid is not None:
            lk = self._by.get(f"lock:{sid}")
            if lk is not None:
                lk.state = DONE
                lk.subtitle = lk.subtitle.split(" · ")[0] + " · 확정됨"
            if sid in self.awaiting:
                self.awaiting.remove(sid)
        elif code == "STAGE_FINISHED" and sid in self._by:
            n = self._by[sid]
            if n.state != BLOCKED:
                n.state = DONE
            if n.planned:
                n.done = n.planned
        elif code in ("RUN_FINISHED", "RUN_CANCELLED", "RUN_INTERRUPTED"):
            st = str(ev.state)
            self.awaiting.clear()
            if st in ("succeeded", "completed_with_warnings"):
                for n in self.nodes:
                    if n.key != "approve" and n.state in (PENDING, RUNNING, AWAITING):
                        n.state = DONE
                if (a := self._by.get("approve")) is not None:   # model_only 계획에는 승인 노드가 없다
                    a.state = RUNNING
            else:
                bad = {"gate_blocked": BLOCKED, "cancelled": CANCELLED, "interrupted": CANCELLED}.get(st, FAILED)
                for n in self.nodes:
                    if n.state in (RUNNING, AWAITING):
                        n.state = bad
        elif code == "APPROVAL_RECORDED" and (a := self._by.get("approve")) is not None:
            self._approved = str(ev.detail).split()[-1:] == ["approved"]
            a.state = RUNNING
            a.subtitle = "승인 기록" if self._approved else "결정 기록"
        elif code == "PUBLISHED" and (a := self._by.get("approve")) is not None:
            a.state = DONE if self._approved else RUNNING   # 승인 전 발행은 검토용 리포트뿐
            a.subtitle = "발행 완료" if self._approved else "검토 대기"
        elif code == "REPORT_WRITTEN" and (a := self._by.get("approve")) is not None and a.state == PENDING:
            a.state = RUNNING
            a.subtitle = "검토 대기"


# ---------------------------------------------------------------- 후보·수렴

@dataclass
class Candidate:
    candidate_id: str
    loss: float
    params: dict[str, float]
    job_ids: tuple[str, ...]
    status: str


def plan_stage(plan: Mapping[str, Any] | None, stage_id: str) -> dict[str, Any] | None:
    return next((s for s in (plan or {}).get("stages", []) if s.get("stage_id") == stage_id), None)


def _candidates(items: Sequence[Mapping[str, Any]], stage_id: str) -> list[Candidate]:
    out = []
    for c in items:
        if c.get("stage_id", stage_id) != stage_id:
            continue
        vals = (c.get("parameters") or {}).get("values") or []
        out.append(Candidate(str(c.get("candidate_id")), _f(c.get("loss")), {str(k): _f(v) for k, v in vals},
                             tuple(c.get("job_ids") or ()), str(c.get("status", ""))))
    return sorted(out, key=lambda c: c.candidate_id)


def stage_candidates(root: Path, run_id: str, stage: Mapping[str, Any]) -> list[Candidate]:
    """완료 단계는 evaluations.json, 진행 중이면 그 단계의 최신 체크포인트에서 후보 목록을 읽는다."""
    return stage_live(root, run_id, stage).cands


@dataclass
class StageLive:
    """실행 중 단계 현황: 반영된 후보(`cands`), 지금 평가 중인 후보(`pending`, 아직 loss 없음),
    최적화기의 현재 탐색 상자(`box`: 키 → (하한, 상한), 적응형 탐색만), 쓴 평가 수·예산."""
    cands: list[Candidate] = field(default_factory=list)
    pending: list[Candidate] = field(default_factory=list)
    box: dict[str, tuple[float, float]] = field(default_factory=dict)
    used: int = 0
    budget: int = 0


def _box_of(state: Any) -> dict[str, tuple[float, float]]:
    """최적화기 스냅샷의 현재 탐색 상자(adaptive_lhs `box_lower`·`box_upper`). 없으면 빈 dict."""
    try:
        p = json.loads(state["payload_json"]) if isinstance(state, dict) else None
        keys = (p.get("space") or {}).get("keys") or []
        lo, hi = p["box_lower"], p["box_upper"]
        return {str(k): (float(a), float(b)) for k, a, b in zip(keys, lo, hi)}
    except (KeyError, TypeError, ValueError, AttributeError):
        return {}


def stage_live(root: Path, run_id: str, stage: Mapping[str, Any]) -> StageLive:
    """단계 현황. 완료 단계는 evaluations.json. 진행 중이면 최신 체크포인트의 그 단계 커서(Wave 체크포인트의
    `cursors`, 없으면 최상위 필드)에서 반영된 후보·제안됐지만 아직 반영 안 된 후보(평가 중)·탐색 상자를 읽는다.
    한 라운드 안에서 먼저 끝난 잡의 곡선은 평가 중 후보의 job_ids로 찾는다(`job_curve`)."""
    rd = _files.run_path(root, run_id)
    sid = str(stage.get("stage_id"))
    mx = _f(stage.get("max_evaluations"))
    budget = int(mx) if math.isfinite(mx) else 0
    ev = _read_json(rd.joinpath(*str(stage.get("result_dir", "")).split("/")) / "evaluations.json")
    if isinstance(ev, list):
        cands = _candidates(ev, sid)
        return StageLive(cands, [], {}, len(cands), budget)
    cps = rd / "checkpoints"
    if not cps.is_dir():
        return StageLive(budget=budget)
    for p in sorted(cps.glob("*.json"), reverse=True):
        cp = _read_json(p)
        if not isinstance(cp, dict):
            continue
        cursors = [c for c in cp.get("cursors") or [] if isinstance(c, dict)]
        cur = next((c for c in cursors if c.get("stage_id") == sid), None)
        if cur is None and cp.get("stage_id") == sid:
            cur = cp                                     # 예전 체크포인트(커서 없음): 최상위 필드
        if cur is None:
            if cursors:                                  # 최신 Wave에 없고 결과도 없음 = 아직 시작 전
                return StageLive(budget=budget)
            continue
        cands = _candidates(cur.get("evaluations") or [], sid)
        told = {c.candidate_id for c in cands}
        batch = [c for c in _candidates(cur.get("batch") or [], sid) if c.candidate_id not in told]
        # 라운드 안에서 케이스가 다 끝난 후보: 파이프라인이 후보마다 live/<stage>.json에 남긴 평가(표시용)
        live = _read_json(rd / "live" / f"{sid}.json")
        ids = {c.candidate_id for c in batch}
        done = [c for c in _candidates(live if isinstance(live, list) else [], sid) if c.candidate_id in ids]
        cands = sorted(cands + done, key=lambda c: c.candidate_id)
        finished = {c.candidate_id for c in done}
        pending = [Candidate(c.candidate_id, float("nan"), c.params, _pending_jobs(sid, c.candidate_id, stage),
                             "running") for c in batch if c.candidate_id not in finished]
        used = int(_f(cur.get("budget_used"))) if math.isfinite(_f(cur.get("budget_used"))) else len(told)
        return StageLive(cands, pending, _box_of(cur.get("optimizer_state")), used + len(done), budget)
    return StageLive(budget=budget)


def _pending_jobs(stage_id: str, candidate_id: str, stage: Mapping[str, Any]) -> tuple[str, ...]:
    """평가 중 후보의 잡 id(실행 폴더 jobs/ 아래 이름): `<stage>.<candidate>.<case>`(파이프라인 `_requests`와 같음)."""
    return tuple(f"{stage_id}.{candidate_id}.{c.get('case_id')}" for c in stage.get("cases") or []
                 if isinstance(c, Mapping) and c.get("case_id"))


def best_of(cands: Sequence[Candidate]) -> Candidate | None:
    ok = [c for c in cands if np.isfinite(c.loss)]
    return min(ok, key=lambda c: (c.loss, c.candidate_id)) if ok else None


def best_so_far(losses: Sequence[float]) -> list[float]:
    out, cur = [], float("inf")
    for v in losses:
        if np.isfinite(v):
            cur = min(cur, v)
        out.append(cur if np.isfinite(cur) else float("nan"))
    return out


@dataclass
class ParamRow:
    key: str
    value: float
    unit: str
    lower: float | None
    upper: float | None
    box: tuple[float, float] | None = None          # 최적화기의 현재 탐색 상자(적응형 탐색, 실행 중)
    pending: tuple[float, ...] = ()                 # 지금 평가 중인 후보들의 값
    evaluating: bool = False                        # value가 최적값이 아니라 평가 중 후보 값(아직 반영된 후보 없음)

    def frac(self, v: float) -> float | None:
        if self.lower is None or self.upper is None or not self.upper > self.lower or not math.isfinite(v):
            return None
        return (v - self.lower) / (self.upper - self.lower)

    @property
    def fraction(self) -> float | None:
        return self.frac(self.value)

    @property
    def at_bound(self) -> bool:
        """탐색 범위의 1% 이내로 경계에 붙었는가(평가 중 값은 판정하지 않음)."""
        f = self.fraction
        return not self.evaluating and f is not None and (f <= 0.01 or f >= 0.99)


def param_rows(stage: Mapping[str, Any] | None, best: Candidate | None,
               explored: Sequence[Candidate] = (), *, box: Mapping[str, tuple[float, float]] | None = None,
               pending: Sequence[Candidate] = ()) -> list[ParamRow]:
    """범위 = 계획 탐색 범위 ∪ 현재 탐색 상자 ∪ 실제로 평가한 점·평가 중인 점(적응형 탐색이 상자를 옮기면 계획 범위
    밖도 탐색한다, stage15). 반영된 후보가 아직 없으면 평가 중 첫 후보의 값을 보여 준다(`evaluating`)."""
    shown = best if best is not None else (pending[0] if pending else None)
    if shown is None:
        return []
    s = (stage or {}).get("search") or {}
    keys = list(s.get("keys") or [])
    units = list(s.get("units") or [])
    box = box or {}
    rows = []
    for k in sorted(shown.params):
        pv = tuple(c.params[k] for c in pending if k in c.params and math.isfinite(c.params[k]))
        if k in keys:
            i = keys.index(k)
            lo, hi = _f(s["lower"][i]), _f(s["upper"][i])
            b = box.get(k)
            vals = [c.params[k] for c in (*explored, *pending) if k in c.params and math.isfinite(c.params[k])]
            vals += [v for v in (b or ()) if math.isfinite(v)]
            if vals and math.isfinite(lo) and math.isfinite(hi):
                lo, hi = min(lo, *vals), max(hi, *vals)
            rows.append(ParamRow(k, shown.params[k], str(units[i]) if i < len(units) else "", lo, hi, b, pv,
                                 best is None))
        else:
            rows.append(ParamRow(k, shown.params[k], "", None, None, None, pv, best is None))
    return rows


# ---------------------------------------------------------------- 곡선

@dataclass
class Observation:
    case_id: str
    x_kind: str
    x_unit: str
    y_unit: str
    x: np.ndarray
    mean: np.ndarray
    lo: np.ndarray
    hi: np.ndarray
    synthetic: bool = False


def read_observation(root: Path, meta_rel: str) -> Observation | None:
    mp = Path(root).joinpath(*meta_rel.split("/"))
    meta = _read_json(mp)
    if not isinstance(meta, dict):
        return None
    band = _read_csv(mp.parent / "band.csv")
    if band:
        x = np.array([_f(r["x"]) for r in band])
        mean = np.array([_f(r["mean"]) for r in band])
        lo = np.array([_f(r["min"]) for r in band])
        hi = np.array([_f(r["max"]) for r in band])
    else:
        tgt = _read_csv(mp.parent / "target.csv")
        if not tgt:
            return None
        x = np.array([_f(r["x"]) for r in tgt])
        mean = np.array([_f(r["y"]) for r in tgt])
        lo, hi = mean, mean
    return Observation(str(meta.get("case_id")), str(meta.get("x_kind", "")), str(meta.get("x_unit", "")),
                       str(meta.get("y_unit", "N")), x, mean, lo, hi, bool(meta.get("synthetic")))


def stage_observations(root: Path, stage: Mapping[str, Any] | None) -> dict[str, Observation]:
    out: dict[str, Observation] = {}
    for ob in (stage or {}).get("observations") or []:
        o = read_observation(root, str(ob.get("path", "")))
        if o is not None:
            out[o.case_id] = o
    return out


def job_curve(root: Path, run_id: str, job_id: str, x_kind: str = "") -> tuple[np.ndarray, np.ndarray] | None:
    """잡의 마지막 시도 simulation_result.json에서 x_kind가 맞는 곡선(없으면 첫 곡선)의 (x, y)."""
    jd = _files.run_path(root, run_id) / "jobs" / job_id
    if not jd.is_dir():
        return None
    for att in sorted(jd.glob("attempt-*"), reverse=True):
        d = _read_json(att / "simulation_result.json")
        if isinstance(d, dict) and d.get("curves"):
            cs = [c for _, c in d["curves"]]
            c = next((c for c in cs if c.get("x_kind") == x_kind), cs[0])
            return np.asarray(c.get("x", []), dtype=float), np.asarray(c.get("y", []), dtype=float)
    return None


def case_of_job(job_id: str) -> str:
    return job_id.rsplit(".", 1)[-1]


@dataclass(frozen=True)
class AlignedCurve:
    """모니터 표시용 해석 F–t 곡선: 목적함수 시간 정렬을 적용한 (x, y), 당긴 양 [s](정렬 안 하면 None),
    펄스가 끝나기 전에 해석이 끝났는지(종료 시간 부족)."""
    xy: tuple[np.ndarray, np.ndarray]
    shift_s: float | None = None
    incomplete: bool = False


def _time_curve(x: np.ndarray, y: np.ndarray) -> CurveSeries | None:
    try:
        return CurveSeries(np.asarray(x, dtype=float), np.asarray(y, dtype=float), AxisKind.TIME, AxisKind.FORCE,
                           "s", "N", None)
    except MatfitError:
        return None


def align_for_display(stage: Mapping[str, Any] | None, obs: "Observation | None",
                      xy: tuple[np.ndarray, np.ndarray]) -> AlignedCurve:
    """Stage 목적함수(계획 스냅샷)가 F–t 시작점 정렬이면 평가와 같은 규칙(`onset_shift_s`)으로 해석 곡선을 옮긴다
    (이슈 88). F–δ·정렬 안 함·곡선 이상이면 그대로."""
    obj = (stage or {}).get("objective") or {}
    if not isinstance(obj, Mapping) or obj.get("curve") != "force_time":
        return AlignedCurve(xy)
    sim = _time_curve(*xy)
    if sim is None:
        return AlignedCurve(xy)
    incomplete = pulse_incomplete(sim)
    if obs is None or obj.get("time_align", "none") != "onset" or obs.x_kind != "time":
        return AlignedCurve(xy, None, incomplete)
    ob = _time_curve(obs.x, obs.mean)
    if ob is None:
        return AlignedCurve(xy, None, incomplete)
    force = obj.get("onset_force_n")
    try:
        shift = onset_shift_s(ob, sim, "onset", float(obj.get("onset_fraction", 0.05)),
                              float(force) if force is not None else None)
    except (MatfitError, TypeError, ValueError):
        shift = None
    if shift is None:
        return AlignedCurve(xy, None, incomplete)
    return AlignedCurve((np.asarray(xy[0], dtype=float) - shift, xy[1]), shift, incomplete)


def alignment_note(cid: str | None, aligned: AlignedCurve | None) -> str:
    """오버레이 안내 글: 정렬 이동량과 종료 시간 부족 경고(최적·선택 후보 기준)."""
    if cid is None or aligned is None:
        return ""
    parts = []
    if aligned.shift_s is not None:
        parts.append(f"해석 시작점 정렬: {cid} {-aligned.shift_s * 1e6:+.1f} μs 이동")
    if aligned.incomplete:
        parts.append(f"⚠ {cid} 해석이 펄스 끝 전에 종료 → 종료 시간을 늘리세요")
    return "\n".join(parts)


# ---------------------------------------------------------------- 리포트 KPI

@dataclass
class Kpi:
    metric: str
    unit: str
    observed: float
    simulated: float
    error_pct: float

    @property
    def level(self) -> str:
        e = abs(self.error_pct)
        if not np.isfinite(e):
            return "neutral"
        return "success" if e <= 5.0 else ("warning" if e <= 10.0 else "danger")


def best_rows(rows: Sequence[Mapping[str, str]]) -> list[Mapping[str, str]]:
    """metrics.csv 행 중 단계별 최적 후보(평균 |오차| 최소)의 행."""
    by: dict[tuple[str, str], list[Mapping[str, str]]] = {}
    for r in rows:
        by.setdefault((r.get("stage_id", ""), r.get("candidate_id", "")), []).append(r)
    best: dict[str, tuple[float, str]] = {}
    for (st, cand), items in by.items():
        errs = [abs(_f(r.get("rel_error_pct"))) for r in items]
        errs = [e for e in errs if np.isfinite(e)]
        score = sum(errs) / len(errs) if errs else float("inf")
        if st not in best or (score, cand) < best[st]:
            best[st] = (score, cand)
    return [r for (st, cand), items in sorted(by.items()) if best.get(st, (0, None))[1] == cand for r in items]


def kpis(rows: Sequence[Mapping[str, str]]) -> list[Kpi]:
    sel = best_rows(rows)
    out = []
    for m in FIVE_METRICS:
        rs = [r for r in sel if r.get("metric") == m]
        if not rs:
            out.append(Kpi(m, "", float("nan"), float("nan"), float("nan")))
            continue
        obs = [_f(r.get("observed")) for r in rs]
        sim = [_f(r.get("simulated")) for r in rs]
        err = [abs(_f(r.get("rel_error_pct"))) for r in rs]
        out.append(Kpi(m, rs[0].get("unit", ""), float(np.nanmean(obs)), float(np.nanmean(sim)),
                       float(np.nanmax(err)) if np.isfinite(err).any() else float("nan")))
    return out


def best_curves(root: Path, run_id: str, stage: Mapping[str, Any]) -> dict[str, dict[str, tuple[np.ndarray, np.ndarray]]]:
    """results/stageN/best_curves.csv → {case_id: {source: (x, y)}}."""
    p = _files.run_path(root, run_id).joinpath(*str(stage.get("result_dir", "")).split("/")) / "best_curves.csv"
    acc: dict[str, dict[str, tuple[list[float], list[float]]]] = {}
    for r in _read_csv(p):
        xs, ys = acc.setdefault(r["case_id"], {}).setdefault(r["source"], ([], []))
        xs.append(_f(r["x"]))
        ys.append(_f(r["y"]))
    return {c: {s: (np.array(x), np.array(y)) for s, (x, y) in d.items()} for c, d in acc.items()}


def rank_summary(root: Path, run_id: str) -> list[dict[str, Any]]:
    d = _read_json(_files.run_path(root, run_id) / "results" / "validation" / "rank_summary.json")
    return list(d.get("rank_summaries", [])) if isinstance(d, dict) else []


# ---------------------------------------------------------------- 설계안 비교

@dataclass
class StudyData:
    variants: list[str] = field(default_factory=list)
    metrics: dict[str, dict[str, float]] = field(default_factory=dict)       # metric -> variant -> 값(첫 케이스)
    units: dict[str, str] = field(default_factory=dict)
    curves: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)   # variant -> 첫 케이스 곡선
    case_id: str = ""
    x_label: str = ""


def read_study(root: Path, study_id: str) -> StudyData:
    base = Path(root) / "design_studies" / study_id
    sd = StudyData()
    rows = _read_csv(base / "metrics_summary.csv")
    cases = sorted({r["case_id"] for r in rows})
    sd.case_id = cases[0] if cases else ""
    for r in rows:
        if r["variant_id"] not in sd.variants:
            sd.variants.append(r["variant_id"])
        if r["case_id"] != sd.case_id or r.get("status") != "ok":
            continue
        sd.metrics.setdefault(r["metric"], {})[r["variant_id"]] = _f(r["value"])
        sd.units[r["metric"]] = r.get("unit", "")
    acc: dict[str, tuple[list[float], list[float]]] = {}
    for r in _read_csv(base / "curves_overlay.csv"):
        if r["case_id"] != sd.case_id:
            continue
        xs, ys = acc.setdefault(r["variant_id"], ([], []))
        xs.append(_f(r["x"]))
        ys.append(_f(r["y"]))
        sd.x_label = f"{'변위' if r['curve'] == 'force_displacement' else '시간'} [{r['x_unit']}]"
    sd.curves = {v: (np.array(x), np.array(y)) for v, (x, y) in acc.items()}
    return sd


# ---------------------------------------------------------------- 환경 체크리스트

ENV_GROUPS = (("solver", "솔버", ("solver_ref", "solver_command", "solver_mode", "executor")),
              ("mpi", "MPI·병렬", ("ncpu", "max_parallel_jobs", "mpi", "memory")),
              ("license", "라이선스", ("license",)),
              ("workdir", "작업 폴더", ("work", "folder", "path", "runs", "inputs", "project_defaults")),
              ("profile", "프로필", ("profile", "timeout", "lease", "poll", "backoff", "attempt")))


def env_groups(issues: Sequence[Any]) -> list[tuple[str, str, list[Any]]]:
    """점검 문제를 솔버·MPI·라이선스·작업 폴더·프로필 묶음으로 나눈다(맞는 묶음이 없으면 프로필)."""
    buckets: dict[str, list[Any]] = {k: [] for k, _, _ in ENV_GROUPS}
    for i in issues:
        path = str(getattr(i, "path", "")).lower()
        key = next((k for k, _, words in ENV_GROUPS if any(w in path for w in words)), "profile")
        buckets[key].append(i)
    return [(k, title, buckets[k]) for k, title, _ in ENV_GROUPS]
