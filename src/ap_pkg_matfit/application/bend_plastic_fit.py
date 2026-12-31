"""단일 재료 3점 굽힘 탄소성 역추정(계약 stage38-bend-plastic): 입력 JSON·곡선 글 → 공통 계산 → matfit 단위 결과.

계산은 `domain.bend_plastic` 한 파일이 한다(MatNexus와 같은 파일, SI). 여기서는 mm·MPa를 SI로 바꾸고 되돌린다.
솔버는 쓰지 않는다.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np

from ap_pkg_matfit.domain import bend_plastic as core
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

TOP_KEYS = frozenset({"specimens", "deflection_source", "support_radius_mm", "poisson", "youngs_modulus_gpa", "section",
                      "swift_weight", "extrapolate_to"})
SPECIMEN_KEYS = frozenset({"label", "curve", "span_mm", "width_mm", "thickness_mm", "contact_mm"})
SOURCES = ("gauge", "crosshead")


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


def _number(d: Mapping[str, Any], key: str, where: str = "", *, required: bool = False) -> float | None:
    v = d.get(key)
    if v is None:
        if required:
            raise _invalid(f"{where}{key} 값이 없습니다")
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise _invalid(f"{where}{key}는 숫자여야 합니다: {v!r}")
    return float(v)


def _check_keys(d: Mapping[str, Any], allowed: frozenset[str], where: str) -> None:
    extra = sorted(set(d) - allowed)
    if extra:
        raise _invalid(f"{where}모르는 항목이 있습니다: {', '.join(extra)}")


def parse_curve(text: str, name: str) -> tuple[np.ndarray, np.ndarray]:
    """두 열(처짐 mm, 하중 N) CSV. 숫자가 처음 나오기 전의 줄은 머리글로 보고, 그 뒤에 숫자가 아닌 줄이 있으면 멈춘다."""
    rows: list[tuple[float, float]] = []
    for no, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        cells = line.replace("\t", ",").replace(";", ",").split(",")
        try:
            pair = (float(cells[0]), float(cells[1]))
        except (ValueError, IndexError):
            if rows:
                raise _invalid(f"{name} {no}번째 줄을 숫자 두 개로 읽을 수 없습니다") from None
            continue
        rows.append(pair)
    if not rows:
        raise _invalid(f"{name}에 숫자 두 열(처짐 mm, 하중 N)이 없습니다")
    a = np.asarray(rows, dtype=np.float64)
    return a[:, 0], a[:, 1]


def fit_request(data: object, read_text: Callable[[str], str]) -> dict[str, Any]:
    """`read_text(곡선 경로)`는 곡선 파일의 글을 준다. 결과의 단위는 mm·N·MPa다."""
    if not isinstance(data, Mapping):
        raise _invalid("입력은 JSON 객체여야 합니다")
    _check_keys(data, TOP_KEYS, "")
    items = data.get("specimens")
    if not isinstance(items, list) or not items or not all(isinstance(i, Mapping) for i in items):
        raise _invalid("specimens에 시편을 하나 이상 적으세요")
    source = data.get("deflection_source")
    if source not in SOURCES:
        raise _invalid("deflection_source에 처짐을 잰 방법을 적으세요: gauge(처짐계) 또는 crosshead(크로스헤드)")
    options = {k: _number(data, k) for k in
               ("support_radius_mm", "poisson", "youngs_modulus_gpa", "swift_weight", "extrapolate_to")}
    try:
        specimens = [_specimen(item, i, read_text) for i, item in enumerate(items, 1)]
        radius, modulus = options["support_radius_mm"], options["youngs_modulus_gpa"]
        found = core.solve(
            specimens, section_state=str(data.get("section", "auto")), swift_weight=options["swift_weight"],
            extrapolate_to=options["extrapolate_to"], youngs_modulus=None if modulus is None else modulus * 1e9,
            support_radius=None if radius is None else radius / 1e3, poisson=options["poisson"],
            deflection_source=source)
    except core.BendPlasticError as e:
        raise _invalid(str(e)) from e
    return _result(found)


def _specimen(item: Mapping[str, Any], no: int, read_text: Callable[[str], str]) -> core.Specimen:
    label = str(item.get("label") or f"시편 {no}")
    where = f"{label}: "
    _check_keys(item, SPECIMEN_KEYS, where)
    path = item.get("curve")
    if not isinstance(path, str) or not path:
        raise _invalid(f"{where}curve에 곡선 파일을 적으세요")
    size = {k: _number(item, f"{k}_mm", where, required=True) or 0.0 for k in ("span", "width", "thickness")}
    x, force = parse_curve(read_text(path), path)
    x = x - (_number(item, "contact_mm", where) or 0.0)
    return core.specimen(label, x / 1e3, force, **{k: v / 1e3 for k, v in size.items()})


def _result(found: core.Outcome) -> dict[str, Any]:
    v, d = found.values, found.detail
    measured = v["plastic_strain_max"]
    return {
        "procedure": d["procedure"],
        "verification": d["verification"],
        "input_sha256": d["input_sha256"],
        "youngs_modulus_mpa": v["youngs_modulus_fit"] / 1e6,
        "youngs_modulus_given": d["modulus_given"],
        "poisson": d["poisson_ratio"],
        "poisson_given": d["poisson_given"],
        "section": d["section"],
        "deflection_source": d["deflection_source"],
        "yield_stress_02_mpa": v["yield_stress_fit"] / 1e6,
        "plastic_strain_max": measured,
        "force_rmse": v["force_rmse"],
        "form_spread": v["form_spread"],
        "hardening": hardening_params(v),
        "table": [{"plastic_strain": float(e), "true_stress_mpa": float(s) / 1e6, "measured": bool(e <= measured)}
                  for e, s in zip(found.plastic_strain, found.true_stress, strict=True)],
        "specimens": [{"label": m["label"], "force_rmse": m["rmse"], "plastic_strain_max": m["plastic_strain_max"],
                       "machine_compliance_mm_per_n": m["machine_compliance"] * 1e3,
                       "deflection_mm": [x * 1e3 for x in m["deflection"]], "force_n": m["force"],
                       "force_fitted_n": m["force_fitted"]} for m in d["members"]],
        "warnings": list(found.warnings),
    }


def hardening_params(v: Mapping[str, float]) -> dict[str, float]:
    """공통 표기(Hockett-Sherby σ0·Q·b·m) → matfit 재료 파라미터 이름(`domain.hardening`)."""
    return {
        "swift_k": v["swift_k"] / 1e6, "swift_e0": v["swift_e0"], "swift_n": v["swift_n"],
        "sigma_y": v["hs_sigma_0"] / 1e6, "hs_sat": (v["hs_sigma_0"] + v["hs_q"]) / 1e6,
        "hs_m": v["hs_b"], "hs_p": v["hs_n"], "hs_weight": v["swift_weight"],
    }


def table_csv(result: Mapping[str, Any]) -> str:
    lines = [f"# {result['procedure']} ({result['verification']}) input_sha256={result['input_sha256']}",
             "plastic_strain,true_stress_mpa,range"]
    lines += [f"{r['plastic_strain']:.9g},{r['true_stress_mpa']:.9g},{'measured' if r['measured'] else 'extrapolated'}"
              for r in result["table"]]
    return "\n".join(lines) + "\n"
