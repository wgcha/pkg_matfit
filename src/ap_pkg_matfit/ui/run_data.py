"""그래픽 화면용 데이터: 실행 폴더 산출물을 *표시용으로 읽고* 그림에 맞게 정리한다(Qt 비의존).

계산·실행 제어는 하지 않는다. 읽기만 하며, 파일이 아직 없으면 빈 값으로 돌려준다.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.application import estimate_check
from ap_pkg_matfit.domain import labels as _labels
from ap_pkg_matfit.domain.curves import ABSORBED_ENERGY
from ap_pkg_matfit.domain.energy_check import FLAG_NOTES
from ap_pkg_matfit.domain.run_view import (  # noqa: F401 - 화면 모듈·시험이 이 이름들을 run_data에서 import한다
    AlignedCurve, Candidate, FilteredCurves, Observation, ParamRow, StageLive, align_for_display, as_float, best_of, best_so_far,
    candidates_of, case_of_job, curve_from_result, filtered_for_display, judging_stage, param_rows, plan_stage, stage_live_from,
)
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import _files

FIVE_METRICS = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
METRIC_KO = {"stiffness": "강성", "max_load": "최대 하중", "failure_energy": "파괴 에너지",
             "failure_stress": "파괴 응력", "failure_displacement": "파괴 변위",
             "peak_force": "최대 충격력", "peak_time": "최대 시각", "impulse": "충격량", "rise_time": "상승 시간",
             "contact_time": "접촉 시간", "loading_slope": "상승 기울기", ABSORBED_ENERGY: "흡수 에너지"}
TAPE_METRICS = ("stiffness", "max_load", ABSORBED_ENERGY)      # 흡수 에너지를 재는 변위 시험(테이프 정적·준정적 압축)의 지표 카드
FAST_METRICS = ("peak_force", "impulse", "contact_time")       # 하중–시간 시험의 지표 카드(그래프에는 모두 보인다)
DEMO_TEXT = _labels.DEMO_TEXT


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


_f = as_float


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
    """단계 부제: 시험(또는 같은 계열)의 곡선 이름(TestKind.curve_label), 모르면 ID 앞부분."""
    k = TEST_KINDS.match(test_id)
    return k.curve_label if k is not None else test_id.partition("@")[0]


test_label = _test_label


def pipeline_nodes(plan: Mapping[str, Any] | None) -> list[Node]:
    """환경 → 모델·메쉬 → Wave별 Stage(같은 Wave는 같은 열) → Lock → … → 검증 → 승인·발행."""
    nodes = [Node("env", "환경", "솔버 설정·입력", column=0), Node("model", "모델·메쉬", "덱 생성", column=1)]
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
                nodes.append(Node(sid, "검증", "검증 케이스 순위 비교", column=col))
                continue
            fit_no += 1
            sub = _test_label(str(st.get("test_id", "")))
            if len(grp) > 1:
                sub = f"{sub} · 동시 실행"
            nodes.append(Node(sid, f"단계 {fit_no}", sub, column=col))
            if st.get("lock_output"):
                manual = st.get("lock_confirmation") == "manual"
                locks.append(Node(f"lock:{sid}", "결과 확정", f"{st.get('lock_output')}{' · 검토 후 확정' if manual else ''}"))
        col += 1
        for n in locks:
            n.column = col
            nodes.append(n)
        if locks:
            col += 1
    nodes.append(Node("approve", "승인·내보내기", "검토", column=col))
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
            a.subtitle = "내보내기 완료" if self._approved else "검토 대기"
        elif code == "REPORT_WRITTEN" and (a := self._by.get("approve")) is not None and a.state == PENDING:
            a.state = RUNNING
            a.subtitle = "검토 대기"


# ---------------------------------------------------------------- 후보·수렴
# 후보 파싱·단계 현황·best-so-far·경계 비율은 domain/run_view.py(순수 규칙, 에이전트 결과 요약과 공유)에 있다.


def stage_candidates(root: Path, run_id: str, stage: Mapping[str, Any]) -> list[Candidate]:
    """완료 단계는 evaluations.json, 진행 중이면 그 단계의 최신 체크포인트에서 후보 목록을 읽는다."""
    return stage_live(root, run_id, stage).cands


def _checkpoints(rd: Path) -> Iterator[Any]:
    """실행 폴더 체크포인트(최신 것부터, 필요한 만큼만 읽는다). 읽지 못한 파일은 None."""
    cps = rd / "checkpoints"
    if not cps.is_dir():
        return
    for p in sorted(cps.glob("*.json"), reverse=True):
        yield _read_json(p)


def stage_live(root: Path, run_id: str, stage: Mapping[str, Any]) -> StageLive:
    """단계 현황. 완료 단계는 evaluations.json. 진행 중이면 최신 체크포인트의 그 단계 커서(Wave 체크포인트의
    `cursors`, 없으면 최상위 필드)에서 반영된 후보·제안됐지만 아직 반영 안 된 후보(평가 중)·탐색 상자를 읽는다.
    한 라운드 안에서 먼저 끝난 잡의 곡선은 평가 중 후보의 job_ids로 찾는다(`job_curve`). 규칙은 `stage_live_from`.
    잡 폴더(jobs/<잡>)가 아직 없는 후보는 동시 해석 칸을 기다리는 후보(`queued`)로 나눈다(단계 36)."""
    rd = _files.run_path(root, run_id)
    sid = str(stage.get("stage_id"))
    ev = _read_json(rd.joinpath(*str(stage.get("result_dir", "")).split("/")) / "evaluations.json")
    return stage_live_from(stage, ev, _checkpoints(rd), lambda: _read_json(rd / "live" / f"{sid}.json"),
                           started=lambda job_id: (rd / "jobs" / job_id).is_dir())


# ---------------------------------------------------------------- 곡선

def read_observation(root: Path, meta_rel: str) -> Observation | None:
    mp = Path(root).joinpath(*meta_rel.split("/"))
    meta = _read_json(mp)
    if not isinstance(meta, dict):
        return None
    band, tgt = (_read_csv(mp.parent / f"{name}.csv") for name in ("band", "target"))
    target = (np.array([_f(r["x"]) for r in tgt]), np.array([_f(r["y"]) for r in tgt])) if tgt else None
    if band:
        x = np.array([_f(r["x"]) for r in band])
        mean = np.array([_f(r["mean"]) for r in band])
        lo = np.array([_f(r["min"]) for r in band])
        hi = np.array([_f(r["max"]) for r in band])
    else:
        if target is None:
            return None
        x, mean = target
        lo, hi = mean, mean
    return Observation(str(meta.get("case_id")), str(meta.get("x_kind", "")), str(meta.get("x_unit", "")),
                       str(meta.get("y_unit", "N")), x, mean, lo, hi, bool(meta.get("synthetic")), target)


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
        xy = curve_from_result(_read_json(att / "simulation_result.json"), x_kind)
        if xy is not None:
            return xy
    return None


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
    case_id: str = ""          # 값이 한 케이스의 것이면 그 케이스(테이프 시험)
    detail: str = ""           # 케이스별 값(툴팁)
    reference: bool = False    # 점수에 넣지 않는 지표(무게 0): 합격·불합격 색을 쓰지 않는다
    compared: bool = True      # 견준 지표인가. 파손 전까지만 맞추는 단계에서는 목적함수의 지표만 견준다
    label: str = ""            # `METRIC_KO` 대신 쓸 이름(거른 곡선에서 잰 최대 충격력)

    @property
    def level(self) -> str:
        e = abs(self.error_pct)
        if self.reference or not self.compared or not np.isfinite(e):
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
                       float(np.nanmax(err)) if np.isfinite(err).any() else float("nan"),
                       compared=not any(r.get("uncompared") for r in rs)))
    return out


# ---------------------------------------------------------------- 단계별 지표 카드(흡수 에너지·하중–시간 시험)

def card_metrics(test_id: str) -> tuple[str, ...]:
    """이 시험의 결과를 보일 지표 카드 묶음(시험 설명서): 설명서가 정한 카드(`TestKind.kpi_metrics`, 흡수 에너지를 재는 테이프
    정적·준정적 압축), 없으면 곡선 x 축으로 — 시간이면 하중–시간 지표(`FAST_METRICS`), 변위면 5대 지표. 모르는 시험은 5대 지표."""
    kind = TEST_KINDS.match(test_id)
    if kind is None:
        return FIVE_METRICS
    return tuple(kind.kpi_metrics) or (FAST_METRICS if kind.x_axis == "time" else FIVE_METRICS)


def stage_tests(plan: Mapping[str, Any] | None) -> dict[str, str]:
    """피팅 단계 → 시험 ID."""
    return {str(st.get("stage_id")): str(st.get("test_id", "")) for st in (plan or {}).get("stages", [])
            if st.get("kind") == "fit"}


def result_rows(rows: Sequence[Mapping[str, str]], plan: Mapping[str, Any] | None,
                best: Mapping[str, str] | None = None) -> list[Mapping[str, str]]:
    """6번 지표 카드·오차 그래프가 쓰는 metrics.csv 행. 5대 지표 단계(굽힘)는 그대로 두고(요약 행 포함, 최적 후보는 평균 오차로
    고른다), 그 밖의 단계(흡수 에너지·하중–시간 지표)는 단계 결과의 최적 후보가 평가한 지표만 남긴다(`tape_rows`). 파손 전까지만 맞춘
    굽힘 단계는 단계 결과의 최적 후보 행만 남긴다: 견주지 않은 지표의 오차까지 평균하면 다른 후보가 골라진다."""
    tests = stage_tests(plan)
    own = {sid: str((best or {})[sid]) for sid in _compared(plan) if sid in (best or {})}
    rows = [r for r in rows if str(r.get("candidate_id")) == own.get(str(r.get("stage_id")), str(r.get("candidate_id")))]
    five = [card_metrics(tests.get(str(r.get("stage_id")), "")) == FIVE_METRICS for r in rows]
    return [*(r for r, f in zip(rows, five) if f), *tape_rows([r for r, f in zip(rows, five) if not f], best)]


def stage_kpis(rows: Sequence[Mapping[str, str]], stage_id: str, test_id: str) -> tuple[tuple[str, ...], list[Kpi]]:
    """고른 단계의 (지표 카드 묶음, 카드 값). `rows`는 `result_rows`. 5대 지표는 최적 후보의 케이스 평균, 그 밖은 지표마다 오차가
    가장 큰 케이스(`tape_kpis`)."""
    metrics = card_metrics(test_id)
    mine = [r for r in rows if str(r.get("stage_id")) == stage_id]
    return metrics, (kpis(mine) if metrics == FIVE_METRICS else tape_kpis(mine, metrics))


def tape_rows(rows: Sequence[Mapping[str, str]], best: Mapping[str, str] | None = None) -> list[Mapping[str, str]]:
    """metrics.csv에서 단계별 최적 후보의 평가 지표 행. 리포트는 정적 단계의 최적 후보에 요약 행(verdict=summary)을 더하므로
    그것으로 찾고, 요약 행이 없는 고속 단계는 단계 결과의 최적 후보(`best_ids`)를 쓴다. 요약 행 자체는 뺀다."""
    pick = {str(k): str(v) for k, v in (best or {}).items()}
    pick.update((str(r.get("stage_id")), str(r.get("candidate_id"))) for r in rows if r.get("verdict") == "summary")
    chosen = [r for r in rows if pick.get(str(r.get("stage_id"))) == str(r.get("candidate_id"))]
    left = [r for r in rows if str(r.get("stage_id")) not in pick]
    return [r for r in (*chosen, *best_rows(left)) if r.get("verdict") != "summary"]


def _compared(plan: Mapping[str, Any] | None) -> dict[str, set[str]]:
    """파손 전까지만 견주는 단계(목적함수의 `compare_range` before_failure) → 견준 지표 이름."""
    specs = {str(st.get("stage_id")): st.get("objective") or {} for st in (plan or {}).get("stages", [])}
    return {sid: {str(m.get("name")) for m in spec.get("metrics") or ()} for sid, spec in specs.items()
            if spec.get("compare_range") == "before_failure"}


def has_strength(plan: Mapping[str, Any] | None) -> bool:
    """층별 강도를 구하는 피팅 단계(목적함수의 `strength`)가 있는 계획인가."""
    return any(st.get("kind") == "fit" and bool((st.get("objective") or {}).get("strength")) for st in (plan or {}).get("stages", []))


def compare_until(cand: Candidate | None, case_id: str) -> float | None:
    """후보의 이 케이스를 견준 마지막 변위(`Evaluation.compare_until`). 곡선 전체를 견준 단계는 None. 겹쳐 보기(`OverlayChart.draw`)의
    `until`에 그대로 넘긴다."""
    ev = next((e for e in (cand.evaluations if cand is not None else ()) if str(e.get("case_id")) == case_id), None)
    x = _f((ev or {}).get("compare_until"))
    return x if np.isfinite(x) else None


def mark_reference(rows: Sequence[Mapping[str, str]], plan: Mapping[str, Any] | None) -> list[Mapping[str, str]]:
    """목적함수의 무게가 0인 지표(점수에 넣지 않고 참고로만 재는 것)의 행에 `reference` 표시를, 거른 곡선에서 잰 최대 충격력의 행에
    그 이름(`label`)을, 파손 전까지만 견준 단계가 견주지 않은 지표의 행에 `uncompared` 표시를 더한다."""
    only = _compared(plan)
    rows = [{**r, "uncompared": "1"} if (names := only.get(str(r.get("stage_id")))) is not None and str(r.get("metric")) not in names
            else r for r in rows]
    specs = {str(st.get("stage_id")): st.get("objective") or {} for st in (plan or {}).get("stages", [])}
    zero = {(sid, str(m.get("name"))) for sid, spec in specs.items() for m in spec.get("metrics") or () if not m.get("weight", 1.0)}
    hz = {sid: float(spec.get("lowpass_hz") or 0.0) for sid, spec in specs.items()}
    rows = [{**r, "reference": "1"} if (r.get("stage_id"), r.get("metric")) in zero else r for r in rows]
    return [{**r, "label": name} if (name := _labels.filtered_name(str(r.get("metric")), hz.get(str(r.get("stage_id")), 0.0))) else r
            for r in rows]


def best_ids(root: Path, run_id: str, plan: Mapping[str, Any] | None) -> dict[str, str]:
    """끝난 단계의 {단계: 최적 후보}(단계 결과 파일)."""
    out = {}
    for st in (plan or {}).get("stages", []):
        d = _read_json(_files.run_path(root, run_id).joinpath(*str(st.get("result_dir", "")).split("/")) / "stage_result.json")
        if st.get("kind") == "fit" and isinstance(d, dict) and d.get("best_candidate_id"):
            out[str(st.get("stage_id"))] = str(d["best_candidate_id"])
    return out


def tape_kpis(rows: Sequence[Mapping[str, str]], metrics: Sequence[str] = TAPE_METRICS) -> list[Kpi]:
    """`tape_rows` → 지표 카드. 시편·속도마다 하중 크기가 달라 평균하지 않고, 지표마다 오차가 가장 큰 케이스의 값을 보인다."""
    out = []
    for m in metrics:
        ks = [Kpi(m, r.get("unit", ""), _f(r.get("observed")), _f(r.get("simulated")), abs(_f(r.get("rel_error_pct"))),
                  str(r.get("case_id", "")), reference=bool(r.get("reference")), label=r.get("label", "")) for r in rows if r.get("metric") == m]
        ks = [k for k in ks if np.isfinite(k.simulated)]
        if not ks:
            out.append(Kpi(m, "", float("nan"), float("nan"), float("nan")))
            continue
        worst = max(ks, key=lambda k: k.error_pct if np.isfinite(k.error_pct) else -1.0)
        if len(ks) > 1:
            worst.detail = "오차가 가장 큰 케이스의 값입니다.\n" + "\n".join(
                f"{k.case_id}: 해석 {k.simulated:.4g}, 시험 {k.observed:.4g} {k.unit} ({k.error_pct:.1f} %)" for k in ks)
        out.append(worst)
    return out


def tape_warnings(root: Path, run_id: str, plan: Mapping[str, Any] | None, rows: Sequence[Mapping[str, str]],
                  best: Mapping[str, str] | None = None) -> str:
    """최적 후보의 해석에 붙은 표시(운동 에너지가 커서 정적이라고 보기 어려움 등)와, 찾은 값이 곡선에서 어림한 값과 많이 다르다는
    기록(`estimate_check.json`, 리포트와 같은 글)을 사람 글로. 없으면 "". 최적 후보는 `best`(단계 → 후보, `best_ids`), 없으면
    `rows`(단계마다 한 후보의 행)에서."""
    best = ({str(k): str(v) for k, v in best.items()} if best is not None else
            {str(r.get("stage_id")): str(r.get("candidate_id")) for r in rows})
    cases: dict[str, list[str]] = {}
    far: list[str] = []
    for st in (plan or {}).get("stages", []):
        sid = str(st.get("stage_id"))
        folder = _files.run_path(root, run_id).joinpath(*str(st.get("result_dir", "")).split("/"))
        far += estimate_check.notes_of(_read_json(folder / estimate_check.FILE))
        if sid not in best:
            continue
        for ev in (e for c in stage_candidates(root, run_id, st) if c.candidate_id == best[sid] for e in c.evaluations):
            for n in ev.get("notes") or ():
                if n in FLAG_NOTES:
                    cases.setdefault(n, []).append(str(ev.get("case_id")))
    marks = [f"{', '.join(dict.fromkeys(ids))}: {FLAG_NOTES[n]}" for n, ids in cases.items()]
    return "\n".join(f"⚠ {text}" for text in (*marks, *far))


def best_curves(root: Path, run_id: str, stage: Mapping[str, Any]) -> dict[str, dict[str, tuple[np.ndarray, np.ndarray]]]:
    """results/stageN/best_curves.csv → {case_id: {source: (x, y)}}."""
    p = _files.run_path(root, run_id).joinpath(*str(stage.get("result_dir", "")).split("/")) / "best_curves.csv"
    acc: dict[str, dict[str, tuple[list[float], list[float]]]] = {}
    for r in _read_csv(p):
        xs, ys = acc.setdefault(r["case_id"], {}).setdefault(r["source"], ([], []))
        xs.append(_f(r["x"]))
        ys.append(_f(r["y"]))
    return {c: {s: (np.array(x), np.array(y)) for s, (x, y) in d.items()} for c, d in acc.items()}


@dataclass(frozen=True)
class ValidationView:
    """검증 케이스의 결과: 케이스 → (시험 ID, 해석 곡선)와 metrics.csv와 같은 모양의 지표 행."""
    stage_id: str
    tests: dict[str, str]
    curves: dict[str, dict[str, tuple[np.ndarray, np.ndarray]]]
    rows: list[dict[str, str]]


def validation_view(plan: Mapping[str, Any] | None, cases: Sequence[Any]) -> ValidationView | None:
    """검증 케이스의 결과(`PublishService.validation_cases`, 리포트의 검증 절과 같은 값)를 화면 모양으로. 끝난 케이스가 없으면 None."""
    st = next((s for s in (plan or {}).get("stages", []) if s.get("kind") == "validate"), None)
    done = [c for c in cases if c.evaluation is not None and c.overlay.simulated is not None]
    if st is None or not done:
        return None
    sid, tests = str(st.get("stage_id")), {str(c.get("case_id")): str(c.get("test_id")) for c in st.get("cases") or ()}
    view = ValidationView(sid, {}, {}, [])
    for c in done:
        cid, sim = c.overlay.case_id, c.overlay.simulated
        view.tests[cid] = tests[cid]
        view.curves[cid] = {"simulated": (sim.x, sim.y)}
        view.rows.extend({"stage_id": sid, "candidate_id": "c0001", "case_id": cid, "metric": m.name, "unit": m.unit,
                          **{k: "" if v is None else str(v) for k, v in (("observed", m.observed), ("simulated", m.simulated),
                                                                        ("rel_error_pct", m.rel_error_pct))},
                          "verdict": m.verdict, "reference": "1" if m.name in c.unscored else "",
                          "label": _labels.filtered_name(m.name, getattr(c, "lowpass_hz", 0.0))}
                         for m in c.evaluation.metrics)
    return view


def rank_summary(root: Path, run_id: str) -> list[dict[str, Any]]:
    d = _read_json(_files.run_path(root, run_id) / "results" / "validation" / "rank_summary.json")
    return list(d.get("rank_summaries", [])) if isinstance(d, dict) else []


# ---------------------------------------------------------------- 환경 체크리스트

ENV_GROUPS = (("solver", "솔버", ("solver_ref", "solver_command", "solver_mode", "executor")),
              ("mpi", "MPI·병렬", ("ncpu", "max_parallel_jobs", "mpi", "memory")),
              ("license", "라이선스", ("license",)),
              ("workdir", "작업 폴더", ("work", "folder", "path", "runs", "inputs", "project_defaults")),
              ("profile", "솔버 실행 설정", ("profile", "timeout", "lease", "poll", "backoff", "attempt")))


def env_groups(issues: Sequence[Any]) -> list[tuple[str, str, list[Any]]]:
    """점검 문제를 솔버·MPI·라이선스·작업 폴더·프로필 묶음으로 나눈다(맞는 묶음이 없으면 프로필)."""
    buckets: dict[str, list[Any]] = {k: [] for k, _, _ in ENV_GROUPS}
    for i in issues:
        path = str(getattr(i, "path", "")).lower()
        key = next((k for k, _, words in ENV_GROUPS if any(w in path for w in words)), "profile")
        buckets[key].append(i)
    return [(k, title, buckets[k]) for k, title, _ in ENV_GROUPS]
