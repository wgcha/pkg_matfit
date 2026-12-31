"""반복 시험 산포 분석 유스케이스: 분석 저장, 분위 대표 케이스 생성 (계약 stage10-scatter.md).

저장 위치(데이터셋별): `inputs/normalized/<dataset_id>/scatter/<analysis_id>/`
  stats.json · features.csv · shape.csv · representatives.csv
대표 케이스: `<원본 케이스>_<꼬리표>`, 꼬리표는 lo3s·p50·hi3s(±3σ) 또는 pNN(분위) (원본 케이스 복사 + 대표 커브 1개를 타깃으로 하는 데이터셋).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

import numpy as np

from ap_pkg_matfit.domain.curves import BandSpec
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.scatter import (
    FEATURES, Representative, ScatterResult, ScatterSpec, analyze_scatter,
)

from .ports import ProjectFiles
from .project_service import ProjectService, dataset_meta_path

SCATTER_DIR = "scatter"


def _invalid(msg: str, path: str = "scatter") -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, path, msg),))


def _fmt(v: float | None) -> str:
    return "" if v is None or not np.isfinite(v) else repr(float(v))


def _csv(header: Sequence[str], rows: Sequence[Sequence[object]]) -> bytes:
    lines = [",".join(header)] + [",".join(_fmt(v) if not isinstance(v, str) else v for v in r) for r in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


@dataclass(frozen=True, eq=False, slots=True)
class ScatterReport:
    case_id: str
    dataset_id: str
    analysis_id: str
    rel_dir: str
    spec: ScatterSpec
    result: ScatterResult


def representative_case_id(case_id: str, tag: str) -> str:
    return f"{case_id}_{tag}"


# Level.tag 모양: 분위 p05·p50·p100·p2_5·p97_5, 시그마 lo3s·hi3s·lo2_5s
_REP_RE = re.compile(r"^(.+)_(p\d+(?:_\d+)?|(?:lo|hi)\d+(?:_\d+)?s)$")


def representative_tag(case_id: str, case_ids: Iterable[str],
                       source_of: Callable[[str], str | None] | None = None) -> str | None:
    """산포 대표 케이스(`<원본>_<꼬리표>`, 원본 케이스가 있을 때)면 꼬리표('p05', 'p2_5', 'lo3s'), 아니면 None.
    `source_of`(보통 `ScatterService.source_of`)를 주면 데이터셋의 산포 출처까지 맞아야 대표로 본다
    (굽힘 위치 조건 복사본 `_p10` 같은 이름과 구분)."""
    m = _REP_RE.match(case_id)
    if m is None or m.group(1) not in set(case_ids):
        return None
    if source_of is not None:
        try:
            if source_of(case_id) != m.group(1):
                return None
        except MatfitError:
            return None
    return m.group(2)


def _sigma(rep: Representative) -> dict[str, float]:
    return {} if rep.level.sigma is None else {"sigma": rep.level.sigma}


def stats_json(case_id: str, dataset_id: str, spec: ScatterSpec, r: ScatterResult) -> dict:
    def fit(f):  # noqa: ANN001, ANN202
        return {"family": f.family, "params": dict(f.params), "loglik": f.loglik, "aic": f.aic,
                "ks_d": f.ks_d, "ks_p": f.ks_p}
    levels = spec.levels
    return {
        "case_id": case_id, "dataset_id": dataset_id,
        "method": "feature_quantile_shape_median",
        # 자리를 정한 칸 하나만 둔다(분위로 정한 옛 분석의 analysis_id를 바꾸지 않는다)
        "spec": {**({"sigma": float(spec.sigma)} if spec.quantiles is None else {"quantiles": list(spec.quantiles)}),
                 "families": list(spec.families), "family": spec.family,
                 "n_points": spec.n_points, "exclude": list(spec.exclude)},
        "n": len(r.replicates), "replicates": list(r.replicates), "excluded": list(r.excluded),
        "x_kind": r.x_kind.value, "x_unit": r.x_unit, "y_unit": r.y_unit,
        "has_post_peak": r.has_post_peak,
        "rank_corr": dict(r.rank_corr), "coupling": dict(r.coupling),
        "features": {
            f.name: {
                "mean": f.mean, "cov_pct": f.cov_pct, "best": fit(f.best), "fits": [fit(d) for d in f.fits],
                "outliers": [r.replicates[i] for i in f.outliers],
                "quantiles": {lv.tag: {"fitted": f.at(lv), "empirical": f.empirical(lv.quantile)} for lv in levels},
            } for f in r.fits
        },
        "representatives": [
            {"tag": rep.tag, "quantile": rep.quantile, **_sigma(rep), "features": dict(rep.features)}
            for rep in r.representatives
        ],
        "notes": list(r.notes),
    }


class ScatterService:
    def __init__(self, files: ProjectFiles, projects: ProjectService) -> None:
        self._files = files
        self._projects = projects

    def analyze(self, case_id: str, spec: ScatterSpec = ScatterSpec()) -> ScatterReport:
        """케이스 데이터셋의 반복 곡선을 분석해 저장하고 결과를 돌려준다(같은 입력이면 같은 analysis_id)."""
        case = self._projects.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        curves = self._projects.dataset_curves(case_id)
        result = analyze_scatter(curves, spec)
        dataset_id = str(case.dataset_id)
        stats = stats_json(case_id, dataset_id, spec, result)
        analysis_id = "sc-" + content_hash({"dataset_id": dataset_id, "spec": stats["spec"]})[:12]
        stats["analysis_id"] = analysis_id
        base = dataset_meta_path(dataset_id).rsplit("/", 1)[0]
        rel = f"{base}/{SCATTER_DIR}/{analysis_id}"
        feats = _csv(("replicate",) + FEATURES,
                     [(f.replicate,) + tuple(f.get(k) for k in FEATURES) for f in result.features])
        shape = _csv(("s", "v_median", "v_p05", "v_p95"),
                     list(zip(result.shape_s, result.shape_v, result.shape_lo, result.shape_hi)))
        reps = _csv(("tag", "x", "y"),
                    [(rep.tag, x, y) for rep in result.representatives
                     for x, y in zip(rep.curve.x, rep.curve.y)])
        stats["files"] = {"features.csv": sha256_bytes(feats), "shape.csv": sha256_bytes(shape),
                          "representatives.csv": sha256_bytes(reps)}
        self._files.write_bytes_atomic(f"{rel}/features.csv", feats, kind="scatter_features")
        self._files.write_bytes_atomic(f"{rel}/shape.csv", shape, kind="scatter_shape")
        self._files.write_bytes_atomic(f"{rel}/representatives.csv", reps, kind="scatter_representatives")
        self._files.write_json_atomic(f"{rel}/stats.json", stats, kind="scatter_stats")
        return ScatterReport(case_id, dataset_id, analysis_id, rel, spec, result)

    def make_representative_cases(self, case_id: str, spec: ScatterSpec = ScatterSpec()
                                  ) -> tuple[ScatterReport, tuple[str, ...]]:
        """분석 후 대표 커브마다 `<case>_<꼬리표>` 케이스를 만들거나(있으면 데이터셋만 교체) 대표 커브를 타깃으로 등록한다.

        이미 있는 케이스는 같은 원본 케이스에서 만든 대표 케이스일 때만 갱신한다(사용자 케이스 덮어쓰기 금지).
        """
        report = self.analyze(case_id, spec)
        manifest = self._projects.load()
        new_ids = [representative_case_id(case_id, rep.tag) for rep in report.result.representatives]
        for cid in new_ids:
            existing = manifest.case(cid)
            if existing is not None and self.source_of(cid) != case_id:
                raise _invalid(f"이미 있는 케이스 {cid}는 {case_id}의 대표 케이스가 아니다", "case_id")
        made: list[str] = []
        for cid, rep in zip(new_ids, report.result.representatives):
            if self._projects.load().case(cid) is None:
                self._projects.copy_case(case_id, cid)
            meta = {"scatter": {"source_case": case_id, "source_dataset": report.dataset_id,
                                "analysis_id": report.analysis_id, "quantile": rep.quantile,
                                "tag": rep.tag, **_sigma(rep), "features": dict(rep.features)}}
            self._projects.register_curves(cid, [rep.curve], BandSpec(), import_meta=meta)
            try:
                self._projects.apply_auto_end_time(cid)
            except MatfitError:
                pass                          # 속도·레시피가 없는 케이스는 종료 시간을 그대로 둔다
            made.append(cid)
        return report, tuple(made)

    def source_of(self, case_id: str) -> str | None:
        """대표 케이스면 원본 케이스 ID, 아니면 None."""
        case = self._projects.load().case(case_id)
        if case is None or case.dataset_id is None or not self._files.exists(dataset_meta_path(case.dataset_id)):
            return None
        meta = self._files.read_json(dataset_meta_path(case.dataset_id))
        sc = (meta.get("import") or {}).get("scatter") if isinstance(meta, dict) else None
        return sc.get("source_case") if isinstance(sc, dict) else None


__all__ = ["ScatterReport", "ScatterService", "representative_case_id", "stats_json"]
