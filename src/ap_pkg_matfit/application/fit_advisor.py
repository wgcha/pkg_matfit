"""변수 추천 서비스(단계 22 K3 §7.6): Stage의 피팅 키 중 무엇을 피팅하고 무엇을 고정할지, 몇 개까지 맞출지.

- `advise_run(run_id, stage_id)`: 그 실행의 식별성 표본(첫 DOE, `RunReader.doe_data`)으로 회귀(basis `doe`). 표본이
  부족하면(`INSUFFICIENT_SAMPLES`) 카탈로그·적층(`prior`)·규칙(`rule`)으로 내려간다.
- `advise_plan(stage_id, test_id, case_ids, keys, budget)`: 같은 Stage ID·시험·케이스 집합인 가장 최근 실행의 DOE가
  충분하면 doe(그 실행에 없는 변수는 prior/rule), 아니면 prior/rule. DOE와 사전 근거는 같은 열에 행으로 쌓는다
  (`identify.combine_sensitivity` — 블록 대각 아님, DOE가 강성을 잰 PKG는 사전 행 대신 그 DOE 강성 행에 넣음).
- `monitor_advice(run_id, stage_id)`: 모니터 한 줄용 — DOE 표본이 다 찼을 때만 결과, (실행, Stage, 표본 수)로 캐시.

테이프 정적 시험(단계 27c §6.2)은 굽힘 강성 근거를 쓸 수 없다. DOE에 없는 변수는 시편의 하중 곡선을 계산해(`tape_fit.TapeFit.judge`)
정하기 어려우면 선택(`either`) 추천으로 낮추고 이유를 붙인다.

계산은 `domain/knowledge/identify.py`(순수). 여기서는 실행·프로젝트·카탈로그에서 사실(특징·잡음·적층·규칙·고정값)을
모은다. 모두 추정이다(`FitAdvice.estimate`). A1 식별성(`digest.identifiability`)은 그대로 둔다(추가이지 대체 아님).
UI·에이전트는 `App`의 서비스로 그 자리에서 만든다(`advisor_for`)."""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from typing import Any, Collection, Iterable, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, plane_modulus
from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveSeries, FailureRule, FlexureGeometry, cov_percent, feature_value, impact_features, load_span,
    metric_summary, span_slope,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.first_failure import first_failure
from ap_pkg_matfit.domain.geometry import PackageSpec
from ap_pkg_matfit.domain.hashing import derive_seed
from ap_pkg_matfit.domain.knowledge import identify as I
from ap_pkg_matfit.domain.knowledge.stack import center_stack
from ap_pkg_matfit.domain.run_view import BASIS_UNKNOWN, plan_stage
from ap_pkg_matfit.domain.scatter import MIN_REPLICATES
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR, TAPE_STATIC, TEST_KINDS

from ._codec import decode
from .dupont_fit import DupontFit, dupont_fit_for, is_rated, speed_note
from .project_service import ProjectManifest, ProjectService
from .run_reader import DoeData, RunReader
from .tape_fit import CaseSenses, TapeFit, combine_senses, is_fit_param, missing_coupon, tape_fit_for

__all__ = ["FitAdvisor", "advisor_for", "MAX_RUNS_SCANNED", "NOTE_PRIOR", "WHY_NO_FEATURES", "WHY_NO_SAMPLE"]

MAX_RUNS_SCANNED = 50                  # advise_plan: 최근 실행을 이만큼까지 본다(가장 최근 일치 실행 하나만 씀)
NOTE_PRIOR = "참고값표·적층 계산 기준(추정)"
NOTE_TAPE = "시편의 하중 곡선을 계산한 기준(추정)"
_TAPE_REASONS = {"weak": "TAPE_WEAK", "correlated": "TAPE_SAME_SHAPE"}
# DOE 근거로 내려가지 못한 이유(notes 첫 줄, 모두 "DOE "로 시작 — 모니터 한 줄이 그대로 보인다)
WHY_NO_SAMPLE = "DOE 표본 없음(분석에 쓸 DOE 점을 고를 수 없는 탐색 방법)"
WHY_NO_FEATURES = "DOE 특징 없음(지표 값이 유한하지 않음)"
STIFFNESS = I.STIFFNESS_METRIC
_UNIT_GEOM = FlexureGeometry(span_mm=1.0, width_mm=1.0, thickness_mm=1.0)   # CoV는 상수배에 무관 — 파괴 응력 CoV용


def _invalid(code: ErrorCode, path: str, message: str) -> MatfitError:
    return MatfitError(code, message, issues=(Issue(code, path, message),))


def _is_bending(test_id: str) -> bool:
    """굽힘 시험인가(적층 굽힘 강성의 사전 근거를 쓸 수 있는가). 같은 정적 시험이라도 테이프 시편은 아니다."""
    try:
        k = TEST_KINDS.resolve(str(test_id))
    except MatfitError:
        return False
    return k.family == "bending" and k.rate == "static" and k.x_axis == "displacement"


@dataclass(frozen=True)
class _Doe:
    """DOE 근거(회귀까지 끝낸 것): S(특징 × DOE 키), 부트스트랩 S들, 특징 ID, 표본 수, 플래그·비선형 여부,
    키마다 u 한 단위의 ln θ 폭(`identify.doe_half_widths` — 사전 몫을 DOE 열 단위로 바꿀 때), 특징마다 ln 잡음(CoV —
    DOE 강성 행에 사전 도함수를 넣을 때 그 행의 σ)."""
    keys: tuple[str, ...]
    S: np.ndarray
    boot: tuple[np.ndarray, ...]
    features: tuple[str, ...]
    n: int
    nonlinear: bool
    flags: frozenset[str]
    notes: tuple[str, ...] = ()
    widths: Mapping[str, float] = dataclasses.field(default_factory=dict)
    ln_sigma: tuple[float, ...] = ()


@dataclass(frozen=True)
class _Prior:
    """굽힘 시험 사전 근거: PKG마다 몫·잡음·케이스(`identify.PkgPrior`), `static_e` 키의 ln 반폭, 기본 잡음을 쓴
    PKG 특징, 플래그·notes."""
    pkgs: tuple[I.PkgPrior, ...] = ()
    widths: Mapping[str, float] = dataclasses.field(default_factory=dict)
    default_noise: frozenset[str] = frozenset()
    flags: frozenset[str] = frozenset()
    notes: tuple[str, ...] = ()


class FitAdvisor:
    def __init__(self, knowledge: Any, projects: ProjectService, reader: RunReader, tape: TapeFit | None = None,
                 dupont: DupontFit | None = None, shear: DupontFit | None = None) -> None:
        """knowledge = `KnowledgeService`(없으면 카탈로그 규칙·대표값·범위 없이 계산), tape·dupont·shear = 테이프 정적·고속·고속 전단의
        곡선 판정."""
        self._curves = {TAPE_STATIC.test_id: tape, TAPE_IMPACT.test_id: dupont, TAPE_SHEAR.test_id: shear}
        self._knowledge = knowledge
        self._projects = projects
        self._reader = reader
        self._monitor: dict[tuple[str, str, int], I.FitAdvice] = {}
        self._cov: dict[tuple[str, str, str, float, float, tuple[float, float] | None],
                        tuple[float | None, float | None]] = {}

    # -------------------------------------------------------------- 공개

    def advise_run(self, run_id: str, stage_id: str) -> I.FitAdvice:
        """그 실행 Stage의 DOE 기준 추천. 실행·Stage가 없으면 NOT_FOUND, 피팅 Stage가 아니면 INVALID_INPUT."""
        doe = self._reader.doe_data(str(run_id), str(stage_id))
        return self._run_advice(str(run_id), str(stage_id), doe)

    def advise_plan(self, stage_id: str, test_id: str, case_ids: Sequence[str], keys: Sequence[str],
                    budget: int | None = None) -> I.FitAdvice:
        """계획(4번) 추천: 같은 Stage ID·시험·케이스 집합인 가장 최근 실행의 DOE가 충분하면 doe, 아니면 prior/rule."""
        keys = tuple(dict.fromkeys(str(k) for k in keys))
        cases = tuple(dict.fromkeys(str(c) for c in case_ids))
        if budget is not None and int(budget) < 1:
            raise _invalid(ErrorCode.INVALID_INPUT, "budget", f"시도 횟수 한도는 1 이상: {budget}")
        doe: _Doe | None = None
        notes: list[str] = []
        flags: set[str] = set()
        found = self._recent_run(str(stage_id), str(test_id), cases)
        if found is not None:
            rid, plan, st = found
            try:
                data = self._reader.doe_data(rid, str(stage_id))
            except MatfitError:
                data = None
            if data is not None:
                doe, why = self._doe(st, data)
                if doe is not None and not set(doe.keys) & set(keys):
                    doe = None
                    notes.append(f"최근 실행 {rid}의 DOE 키가 후보에 없음")
                elif doe is not None:
                    notes.append(f"최근 실행 {rid} DOE 기준")
                else:
                    flags.add("INSUFFICIENT_SAMPLES")
                    notes.append(f"최근 실행 {rid}: {why}")
        return self._build(stage_id=str(stage_id), test_id=str(test_id), case_ids=cases, keys=keys,
                           budget=None if budget is None else int(budget), doe=doe, flags=flags, notes=notes)

    def monitor_advice(self, run_id: str, stage_id: str) -> I.FitAdvice | None:
        """모니터 한 줄: DOE 표본이 다 찼을 때만 추천(아니면·못 읽으면 None). (실행, Stage, 표본 수)로 캐시."""
        try:
            doe = self._reader.doe_data(str(run_id), str(stage_id))
        except MatfitError:
            return None
        if not doe.complete or doe.sample_basis == BASIS_UNKNOWN:
            return None
        key = (str(run_id), str(stage_id), doe.n)
        if key not in self._monitor:
            try:
                self._monitor[key] = self._run_advice(str(run_id), str(stage_id), doe)
            except MatfitError:
                return None
        return self._monitor[key]

    # -------------------------------------------------------------- 실행 기준

    def _run_advice(self, run_id: str, stage_id: str, data: DoeData) -> I.FitAdvice:
        plan = self._reader.plan(run_id)
        st = plan_stage(plan, stage_id)
        if st is None:
            raise _invalid(ErrorCode.NOT_FOUND, "stage_id", f"단계 없음: {stage_id}")
        if str(st.get("kind", "fit")) == "validate":
            raise _invalid(ErrorCode.INVALID_INPUT, "stage_id", f"피팅 단계가 아니다(검증 단계): {stage_id}")
        keys = tuple(str(k) for k in (st.get("search") or {}).get("keys") or [])
        cases = tuple(str(c.get("case_id")) for c in st.get("cases") or [] if isinstance(c, Mapping))
        mx = st.get("max_evaluations")
        budget = int(mx) if isinstance(mx, (int, float)) and not isinstance(mx, bool) and mx >= 1 else None
        doe, why = self._doe(st, data)
        flags: set[str] = set()
        notes: list[str] = []
        if doe is not None:
            notes.append(f"실행 {run_id} DOE 기준")
        else:
            if why:
                notes.append(why)
            flags.add("INSUFFICIENT_SAMPLES")
        return self._build(stage_id=stage_id, test_id=str(st.get("test_id") or ""), case_ids=cases, keys=keys,
                           budget=budget, doe=doe, flags=flags, notes=notes, n_samples=data.n,
                           package=self._plan_package(plan))

    def _recent_run(self, stage_id: str, test_id: str, case_ids: Sequence[str]
                    ) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
        """같은 Stage ID·시험·케이스 집합인 가장 최근 실행(최신순 `MAX_RUNS_SCANNED`개 안)."""
        want = set(case_ids)
        try:
            rows = self._reader.run_list(MAX_RUNS_SCANNED)
        except MatfitError:
            return None
        for row in rows:
            rid = str(row.get("run_id"))
            plan = self._reader.plan(rid)
            st = plan_stage(plan, stage_id)
            if st is None or str(st.get("kind", "fit")) != "fit" or str(st.get("test_id")) != test_id:
                continue
            got = {str(c.get("case_id")) for c in st.get("cases") or [] if isinstance(c, Mapping)}
            if got == want:
                return rid, plan, st
        return None

    @staticmethod
    def _plan_package(plan: Mapping[str, Any]) -> PackageSpec | None:
        raw = plan.get("package")
        if not isinstance(raw, dict):
            return None
        try:
            return decode(PackageSpec, raw)
        except (MatfitError, TypeError, ValueError, KeyError):
            return None

    # -------------------------------------------------------------- DOE 근거

    def _doe(self, st: Mapping[str, Any], data: DoeData) -> tuple[_Doe | None, str]:
        """DOE 회귀(§7.1·§7.2). 표본 부족·특징 없음이면 (None, 이유)."""
        need = I.min_samples(len(data.keys))
        if data.sample_basis == BASIS_UNKNOWN or not data.keys:
            return None, WHY_NO_SAMPLE
        if data.n < need:
            return None, f"DOE 표본 {data.n}개 < 필요 {need}개"
        obj = st.get("objective") if isinstance(st.get("objective"), Mapping) else {}
        metrics = [str(m.get("name")) for m in (obj or {}).get("metrics") or [] if isinstance(m, Mapping)]
        cases = [str(c.get("case_id")) for c in st.get("cases") or [] if isinstance(c, Mapping)]
        ft = I.doe_features(data.evaluations, cases, metrics)
        if not ft.ids:
            return None, WHY_NO_FEATURES
        z, logs = I.log_features(ft.values)
        curve = str((obj or {}).get("curve") or "force_displacement")
        rule = (obj or {}).get("failure_rule") or {}
        drop = float(rule.get("drop_fraction", 0.5)) if isinstance(rule, Mapping) else 0.5
        frac = float((obj or {}).get("stiffness_fraction", 0.2))
        rng = (obj or {}).get("stiffness_range")
        load_range = (float(rng[0]), float(rng[1])) if isinstance(rng, (list, tuple)) and len(rng) == 2 else None
        sigma: list[float] = []
        ln_sigma: list[float] = []
        default_used = False
        for k, fid in enumerate(ft.ids):
            case, _, metric = fid.partition(":")
            cov, mean = self._replicate_cov(case, metric, curve, drop, frac, load_range)
            scale = mean if cov is not None else ft.observed[k]
            if scale is None or not math.isfinite(scale) or scale == 0:
                scale = float(np.mean(np.abs(ft.values[:, k])))
            s, dflt = I.feature_noise(cov, logs[k], scale)
            sigma.append(s)
            ln_sigma.append(I.feature_noise(cov, True, None)[0])
            default_used |= dflt
        u = I.normalize_points(data.points, data.keys, data.box, data.log_keys)
        widths = I.doe_half_widths(data.points, data.keys, data.box, data.log_keys)
        fit = I.doe_sensitivity(z, u, sigma)
        seed = derive_seed(int(st.get("seed") or 0), I.SEED_TAG)
        boot = I.bootstrap_sensitivities(z, u, sigma, seed=seed)
        flags = set()
        notes: list[str] = []
        if ft.excluded_event:
            flags.add("EVENT_FEATURES_EXCLUDED")
        if default_used:
            flags.add("DEFAULT_NOISE")
        bad = [fid for fid, nl in zip(ft.ids, fit.nonlinear) if nl]
        if bad:
            flags.add("NONLINEAR_FEATURE_EST")
            notes.append("비선형 특징: " + ", ".join(bad[:3]) + (f" 외 {len(bad) - 3}개" if len(bad) > 3 else ""))
        return _Doe(tuple(data.keys), fit.S, boot, ft.ids, data.n, bool(bad), frozenset(flags), tuple(notes),
                    widths, tuple(ln_sigma)), ""

    def _replicate_cov(self, case_id: str, metric: str, curve: str, drop: float, frac: float,
                       load_range: tuple[float, float] | None = None) -> tuple[float | None, float | None]:
        """케이스 반복 곡선(≥ MIN_REPLICATES)으로 지표 CoV(비율)·평균. 없으면 (None, None). `load_range`(목적함수의
        `stiffness_range`)가 있으면 강성을 첫 파손 전 하중의 그 구간에서 읽는다."""
        key = (case_id, metric, curve, drop, frac, load_range)
        if key in self._cov:
            return self._cov[key]
        out: tuple[float | None, float | None] = (None, None)
        try:
            curves = self._projects.dataset_curves(case_id)
        except (MatfitError, ValueError, KeyError, OSError, TypeError):
            curves = ()
        if len(curves) >= MIN_REPLICATES:
            vals = [v for c in curves if (v := self._metric_of(c, metric, curve, drop, frac, load_range)) is not None]
            if len(vals) >= MIN_REPLICATES:
                cv = cov_percent(vals)
                if cv.status == "ok" and cv.value_pct is not None:
                    out = (cv.value_pct / 100.0, cv.mean)
        self._cov[key] = out
        return out

    @staticmethod
    def _metric_of(c: CurveSeries, metric: str, curve: str, drop: float, frac: float,
                   load_range: tuple[float, float] | None = None) -> float | None:
        try:
            if curve == "force_time":
                if c.x_kind != AxisKind.TIME:
                    return None
                v = feature_value(metric, None, impact_features(c), c)
            else:
                if c.x_kind != AxisKind.DISPLACEMENT:
                    return None
                if metric == "stiffness" and load_range is not None:
                    span = load_span(c, *load_range, first_failure(c, drop).x)
                    return None if span is None else span_slope(c, *span)
                v = feature_value(metric, metric_summary(c, _UNIT_GEOM, FailureRule(drop), frac), None, c)
        except (MatfitError, ValueError, IndexError, FloatingPointError):
            return None
        return float(v) if v is not None and math.isfinite(float(v)) else None

    # -------------------------------------------------------------- 사전 근거·규칙·고정값

    def _manifest(self) -> ProjectManifest | None:
        try:
            return self._projects.load()
        except MatfitError:
            return None

    def _family(self, manifest: ProjectManifest | None, material: str) -> Any:
        if manifest is None or self._knowledge is None:
            return None
        fid = next((f.family_id for f in manifest.material_families if f.material == material), None)
        if fid is None:
            return None
        try:
            return self._knowledge.family(fid)
        except MatfitError:
            return None

    def _entry(self, manifest: ProjectManifest | None, key: str) -> tuple[Any, Any]:
        m, _, p = key.partition(".")
        fam = self._family(manifest, m)
        return fam, (fam.param(p) if fam is not None else None)

    def _rules(self, manifest: ProjectManifest | None, keys: Iterable[str], test_id: str) -> dict[str, str]:
        """카탈로그 규칙 고정(§7.3): `fix: always` → RULE_FIX_ALWAYS, `identifiable_by`에 있는데 이 시험이 없음 →
        NOT_IDENTIFIABLE_BY_TEST."""
        out: dict[str, str] = {}
        for k in keys:
            fam, entry = self._entry(manifest, k)
            if fam is None:
                continue
            if entry is not None and entry.fix == "always":
                out[k] = "RULE_FIX_ALWAYS"
                continue
            tests = dict(fam.identifiable_by).get(k.partition(".")[2])
            if tests and test_id not in tests:
                out[k] = "NOT_IDENTIFIABLE_BY_TEST"
        return out

    def _fixed(self, manifest: ProjectManifest | None, keys: Iterable[str]) -> dict[str, tuple[float, str]]:
        """고정값: 기준값 → 이력 중앙값(n ≥ 3, K4) → 카탈로그 typical(비 항목은 대상 기준값 × 비)."""
        base = manifest.baseline.as_dict() if manifest is not None else {}
        out: dict[str, tuple[float, str]] = {}
        for k in keys:
            if k in base and math.isfinite(float(base[k])):
                out[k] = (float(base[k]), "baseline")
                continue
            fam, entry = self._entry(manifest, k)
            if fam is None:
                continue
            p = k.partition(".")[2]
            hist = self._history(fam.family_id, p)
            if hist is not None:
                out[k] = (hist, "history")
                continue
            if entry is None:
                continue
            if entry.ratio_to:
                ref = base.get(f"{k.partition('.')[0]}.{entry.ratio_to}")
                if ref is None:
                    continue
                out[k] = (float(entry.typical) * float(ref), "catalog")
            else:
                out[k] = (float(entry.typical), "catalog")
        return out

    def _history(self, family_id: str, param: str) -> float | None:
        fn = getattr(self._knowledge, "history_stats", None)
        if fn is None:
            return None
        try:
            stats = fn(family_id)
        except MatfitError:
            return None
        for s in stats or ():
            if getattr(s, "param", None) == param and int(getattr(s, "n", 0)) >= 3:
                v = getattr(s, "median", None)
                if v is not None and math.isfinite(float(v)):
                    return float(v)
        return None

    def _modulus(self, manifest: ProjectManifest | None, material: str, balls: bool = False) -> float | None:
        """적층 탄성계수 E: 기준값 static_e → 카탈로그 typical. `balls`(볼층 등가 층)면 굽힘을 받는 옆 방향 등가 E."""
        if balls:
            return plane_modulus({n: v for k, v in (manifest.baseline.values if manifest is not None else ())
                                  for owner, _, n in (k.partition("."),) if owner == material})
        key = f"{material}.static_e"
        base = manifest.baseline.as_dict() if manifest is not None else {}
        v = base.get(key)
        if v is not None and math.isfinite(float(v)) and float(v) > 0:
            return float(v)
        _fam, entry = self._entry(manifest, key)
        if entry is not None and not entry.ratio_to and float(entry.typical) > 0:
            return float(entry.typical)
        return None

    def _half_width(self, manifest: ProjectManifest | None, key: str) -> float:
        _fam, entry = self._entry(manifest, key)
        if entry is not None and not entry.ratio_to:
            w = I.log_half_width(float(entry.range[0]), float(entry.range[1]))
            if w is not None and w > 0:
                return w
        return I.AUTO_HALF_WIDTH

    def _prior(self, manifest: ProjectManifest | None, test_id: str, case_ids: Sequence[str],
               keys: Sequence[str], package: PackageSpec | None) -> _Prior:
        """굽힘 시험 사전 근거(§7.3): PKG마다 중심 단면의 굽힘 강성 몫·잡음·케이스(`static_e` 키가 있을 때만)."""
        static = [k for k in keys if I.is_prior_key(k)]
        if not static or not _is_bending(test_id):
            return _Prior()
        flags: set[str] = set()
        notes: list[str] = []
        pkgs: dict[str, PackageSpec] = {}
        by_pkg: dict[str, list[str]] = {}
        if manifest is not None:
            spec_pkg = {s.specimen_id: s.package_id for s in manifest.specimens}
            for cid in case_ids:
                c = manifest.case(cid)
                pid = spec_pkg.get(c.specimen_id) if c is not None else None
                pk = manifest.package(pid) if pid else None
                if pk is None and package is not None and pid == package.package_id:
                    pk = package
                if pk is not None:
                    pkgs.setdefault(pk.package_id, pk)
                    by_pkg.setdefault(pk.package_id, []).append(cid)
        if not pkgs and package is not None:
            pkgs[package.package_id] = package
            by_pkg[package.package_id] = list(case_ids)
        out: list[I.PkgPrior] = []
        default_noise: set[str] = set()
        for pid, pk in pkgs.items():
            stack = center_stack(pk)
            if not stack:
                flags.add("NO_STACK")
                notes.append(f"PKG {pid}: 적층 정보 없음(적층 PKG가 아님)")
                continue
            if pk.balls is not None:       # 볼 배열(맨 아래 층)은 굽힘을 받지 않는다
                stack = tuple(s for s in stack if s.z_bottom > 0.0)
            if pk.blocks:
                flags.add("BLOCK_PKG_APPROX")
            moduli: dict[str, float] = {}
            missing = []
            balls = {la.material for la in pk.layers if la.material_model == BALL_LAYER}
            for mat in dict.fromkeys(s.material for s in stack):
                e = self._modulus(manifest, mat, mat in balls)
                if e is None:
                    missing.append(mat)
                else:
                    moduli[mat] = e
            sh = I.bending_shares(stack, moduli) if not missing else {}
            if not sh:
                flags.add("NO_STACK")
                notes.append(f"PKG {pid}: 탄성계수 없음({', '.join(missing) or '-'})")
                continue
            if soft := I.soft_interlayers(stack, moduli):
                flags.add("SOFT_LAYER")
                notes.append(f"PKG {pid}: 층 사이 연질층({', '.join(soft)}) — 굽힘 강성 기여도는 완전 접합 가정이라 쓰지 않음")
                continue
            cases = tuple(by_pkg.get(pid, ()))
            covs = [c for cid in cases if (c := self._replicate_cov(
                cid, STIFFNESS, "force_displacement", 0.5, 0.2)[0]) is not None]
            s, dflt = I.feature_noise(float(np.mean(covs)) if covs else None, True, None)
            feat = f"{pid}:bending_stiffness"
            if dflt:
                default_noise.add(feat)
            out.append(I.PkgPrior(feat, sh, s, cases))
        widths = {k: self._half_width(manifest, k) for k in static}
        return _Prior(tuple(out), widths, frozenset(default_noise), frozenset(flags), tuple(notes))

    # -------------------------------------------------------------- 조립

    def _build(self, *, stage_id: str, test_id: str, case_ids: Sequence[str], keys: Sequence[str],
               budget: int | None, doe: _Doe | None, flags: set[str], notes: list[str], n_samples: int = 0,
               package: PackageSpec | None = None) -> I.FitAdvice:
        """S 조립(§7.3 섞임 규칙): DOE 행과 PKG 굽힘 강성 사전 행을 후보 키 열에 쌓는다(블록 대각 아님).
        사전 근거는 후보에 실행 DOE에 없는 `static_e` 키가 있을 때만 쓴다(DOE가 다 덮으면 예전 그대로)."""
        manifest = self._manifest()
        keys = tuple(keys)
        doe_keys = tuple(k for k in keys if doe is not None and k in doe.keys)
        need_prior = any(I.is_prior_key(k) and k not in doe_keys for k in keys)
        prior = self._prior(manifest, test_id, case_ids, keys, package) if need_prior else _Prior()
        kw: dict[str, Any] = {}
        if doe is not None and doe_keys:
            kw = {"doe_keys": doe.keys, "doe_features": doe.features, "doe_widths": doe.widths,
                  "doe_ln_sigma": doe.ln_sigma}
        comb = I.combine_sensitivity(keys, prior.pkgs, prior.widths, doe_S=doe.S if kw else None, **kw)
        s_keys = comb.keys
        others = tuple(k for k in keys if k not in s_keys)
        boot: list[np.ndarray] | None = None
        features: list[str] = []
        allow = True
        if kw:
            boot = [I.combine_sensitivity(keys, prior.pkgs, prior.widths, doe_S=b, **kw).S for b in doe.boot]
            features += doe.features
            flags |= set(doe.flags)
            notes += doe.notes
            allow = not doe.nonlinear
            n_samples = doe.n
        features += comb.prior_features
        if prior.default_noise & set(comb.prior_features):
            flags.add("DEFAULT_NOISE")
        flags |= set(prior.flags)
        notes += [n for n in prior.notes if n not in notes]
        non_doe = tuple(k for k in s_keys if k not in doe_keys)
        tape_test = test_id in self._curves
        basis_note = NOTE_TAPE if tape_test else NOTE_PRIOR
        if doe_keys and (non_doe or others):
            notes.append(f"실행에 없는 변수 {len(non_doe) + len(others)}개: {basis_note}")
        elif not doe_keys:
            notes.append(basis_note)
        basis = "doe" if doe_keys else "prior" if s_keys else "rule"
        shares = {k: max(float(p.shares.get(k.partition(".")[0], 0.0)) for p in prior.pkgs)
                  for k in non_doe} if prior.pkgs else {}
        adv = I.advise(comb.S, s_keys, budget=budget, rules=self._rules(manifest, keys, test_id), bootstrap=boot,
                       others=others, fixed=self._fixed(manifest, keys), shares=shares,
                       allow_insensitive=allow, stage_id=stage_id, basis=basis, n_samples=n_samples,
                       features=features, flags=flags, notes=tuple(dict.fromkeys(notes)))
        order = {k: i for i, k in enumerate(keys)}
        # 부트스트랩 δ 구간은 DOE 키만(사전·몫으로 채운 열은 실행에서 움직이지 않은 키)
        out = [dataclasses.replace(a, delta_ci=None) if a.key in non_doe else a for a in adv.keys]
        adv = dataclasses.replace(adv, keys=tuple(sorted(out, key=lambda a: order.get(a.key, len(order)))))
        return self._judged(adv, test_id, case_ids, doe_keys, self._fixed(manifest, keys)) if tape_test else adv

    @staticmethod
    def _senses(fit: TapeFit | DupontFit, case_ids: Sequence[str], keys: Sequence[str]) -> tuple[tuple[CaseSenses, ...], str]:
        """(케이스마다의 곡선 판정, 고속 값을 맞추는 케이스들의 속도가 한 수준뿐이면 경고)."""
        if not case_ids or not isinstance(fit, DupontFit):
            return fit.judge(case_ids) if case_ids else (), ""
        if not any(map(is_rated, keys)):
            return fit.judge(case_ids, rated=False), ""
        found = fit.judge((*case_ids, *fit.checks()))
        return tuple(c for c in found if c.case_id in case_ids), speed_note(found)

    def _judged(self, adv: I.FitAdvice, test_id: str, case_ids: Sequence[str], doe_keys: Collection[str],
                fixed: Mapping[str, tuple[float, str]]) -> I.FitAdvice:
        """테이프 단계: DOE 근거도 규칙도 없는 변수를 곡선 판정으로 다시 나눈다. 정하기 어려우면 선택 추천이고, 남은 자리(시도
        횟수 한도)는 정할 수 있다고 나온 변수부터 채운다. 판정하지 못한 케이스는 notes에."""
        open_keys = [a for a in adv.keys if a.key not in doe_keys and a.reasons in (("NO_ESTIMATE",), ("BUDGET",))]
        fit = self._curves[test_id]
        if fit is None or not open_keys:
            return adv
        kinds = tuple(fit.coupon_kinds(case_ids).values()) if case_ids else ()
        found, speed = self._senses(fit, case_ids, [a.key for a in adv.keys])
        senses = combine_senses(found)
        notes = {k: n for k, n in senses.items() if n.status != "empty"}
        kind = TEST_KINDS.require(test_id)
        # 정적 시험이 없으면 창과 4번 탭이 빼는 값(`TestKind.slow_base_unseen`)은 여기서도 추천하지 않는다
        slow_base = kind.slow_base_unseen if isinstance(fit, DupontFit) and not fit.has_static() else ()
        why: dict[str, str] = {}
        for a in open_keys:
            note = notes.get(a.key)
            if a.key.partition(".")[2] in slow_base:
                why[a.key] = "TAPE_WEAK"
            elif not is_fit_param(a.key):
                why[a.key] = "TAPE_OTHER_VALUE"
            elif kinds and missing_coupon(a.key, kinds):
                why[a.key] = "TAPE_NO_COUPON"
            elif note is not None:
                why[a.key] = _TAPE_REASONS.get(note.status, "IDENTIFIED")
        free = [a.key for a in open_keys if why.get(a.key) == "IDENTIFIED"] + [a.key for a in open_keys if a.key not in why]
        chosen = set(free[:sum(a.action == "fit" for a in open_keys)])
        again: dict[str, I.KeyAdvice] = {}
        for a in open_keys:
            if a.key in chosen:
                new = dataclasses.replace(a, action="fit", reasons=(why.get(a.key, "NO_ESTIMATE"),),
                                          fixed_value=None, fixed_source="")
            else:
                value, source = fixed.get(a.key, (None, ""))
                new = dataclasses.replace(a, action="either", reasons=("BUDGET" if a.key in free else why[a.key],),
                                          fixed_value=value, fixed_source=source)
            again[a.key] = new
        told = [f"{c.case_id}: 정할 수 있는 변수를 계산하지 못함 — {c.error}" for c in found if c.error]
        for n in senses.values():
            if text := kind.slow_base_reason if n.key.partition(".")[2] in slow_base else n.caution:
                told.append(f"{n.key}: {text}")
        told += dict.fromkeys(t for t in (*(c.remark for c in found), speed) if t)
        return dataclasses.replace(adv, keys=tuple(again.get(a.key, a) for a in adv.keys), notes=(*adv.notes, *told),
                                   flags=I.ordered_flags((*adv.flags, *(("TAPE_CURVES",) if notes else ()))))


def advisor_for(app: Any) -> FitAdvisor | None:
    """`App`(또는 같은 모양)의 서비스로 FitAdvisor를 만든다. 프로젝트 서비스·실행 판독기가 없으면 None."""
    projects = getattr(app, "project_service", None)
    reader = getattr(app, "run_reader", None)
    if projects is None or reader is None:
        return None
    return FitAdvisor(getattr(app, "knowledge", None), projects, reader, tape_fit_for(app), dupont_fit_for(app),
                      dupont_fit_for(app, TAPE_SHEAR.test_id))
