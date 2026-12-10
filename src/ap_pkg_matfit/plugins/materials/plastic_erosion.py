"""재료 모델 `plastic_erosion@1` (설계서 §11-3).

Stage 1 탄소성(`*MAT_024`, `sigma_y` 없으면 탄성 `*MAT_001`), Stage 2 `*MAT_ADD_EROSION` 인장·압축 분리.
층별 재료 모드(`resolve(values, modes)`)로 재료마다 elastic/plastic/plastic_erosion을 강제할 수 있다.
파라미터 키는 `<material>.<name>`이며 `parameters()`는 재료와 무관한 `name` 목록을 돌려준다.
"""
from __future__ import annotations

import math
import re
from collections.abc import Sequence

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.materials import MaterialProps, MaterialState, ParameterSet, ParameterSpec

_KEY_RE = re.compile(r"^([a-z0-9_]+)\.([a-z0-9_]+)$")

_SPECS: tuple[ParameterSpec, ...] = (
    ParameterSpec("rho", U.DENSITY, 1e-10, 1e-7, None, "fixed", description="ro"),
    ParameterSpec("nu", U.DIMENSIONLESS, 0.0, 0.49, None, "fixed", description="pr"),
    ParameterSpec("static_e", U.STRESS, 1e2, 5e5, None, "static", description="e (Stage 1)"),
    ParameterSpec("sigma_y", U.STRESS, 1.0, 1e4, None, "static", optional=True, description="sigy"),
    ParameterSpec("etan", U.STRESS, 0.0, 1e5, None, "static", optional=True, description="etan"),
    ParameterSpec("dynamic_e", U.STRESS, 1e2, 5e5, None, "dynamic", optional=True,
                  description="e 대체"),
    ParameterSpec("tens_stress", U.STRESS, 1.0, 1e4, None, "dynamic", optional=True,
                  description="sigp1"),
    ParameterSpec("tens_strain", U.DIMENSIONLESS, 1e-4, 1.0, None, "dynamic", optional=True,
                  description="mxeps"),
    ParameterSpec("comp_pressure", U.STRESS, 1.0, 1e5, None, "dynamic", optional=True,
                  description="mxpres"),
    ParameterSpec("comp_strain", U.DIMENSIONLESS, 1e-4, 1.0, None, "dynamic", optional=True,
                  description="mneps = -값"),
)
_BY_NAME = {s.name: s for s in _SPECS}
# 침식 필드: 파라미터 → (해석 필드, 부호)
_EROSION = (("tens_stress", "sigp1", 1.0), ("tens_strain", "mxeps", 1.0),
            ("comp_pressure", "mxpres", 1.0), ("comp_strain", "mneps", -1.0))
_MODES = ("auto", "elastic", "plastic", "plastic_erosion")


class PlasticErosion:
    model_ref = "plastic_erosion@1"
    schema_version = 1

    def parameters(self) -> Sequence[ParameterSpec]:
        return _SPECS

    def resolve(self, values: ParameterSet, modes: tuple[tuple[str, str], ...] = ()) -> MaterialState:
        """modes: 재료 키 → 모드(`geometry.material_modes`). 빠진 재료·"auto"는 지금 규칙(`sigma_y` 유무).
        elastic: `ro, pr, e`만(→ `*MAT_001`). plastic: `sigma_y` 필수, 침식 필드 제거(→ `*MAT_024`).
        plastic_erosion: `sigma_y` 필수, 침식 필드 유지. `parameters`는 입력 그대로(Lock 해시 불변)."""
        issues: list[Issue] = []

        def bad(path: str, msg: str) -> None:
            issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

        mode_of: dict[str, str] = {}
        for mat, mode in modes:
            if mode not in _MODES:
                bad(f"{mat}.material_model", f"알 수 없는 재료 모드: {mode!r}")
            elif mat in mode_of and mode_of[mat] != mode:
                bad(f"{mat}.material_model", f"모드가 둘이다: {mode_of[mat]!r}, {mode!r}")
            else:
                mode_of[mat] = mode
        per_mat: dict[str, dict[str, float]] = {}
        for key, v in values.values:
            m = _KEY_RE.match(key)
            if m is None or m.group(2) not in _BY_NAME:
                bad(key, "알 수 없는 파라미터 키")
                continue
            spec = _BY_NAME[m.group(2)]
            if not (math.isfinite(v) and spec.lower <= v <= spec.upper):
                bad(key, f"범위 밖: {v!r} ∉ [{spec.lower}, {spec.upper}]")
            per_mat.setdefault(m.group(1), {})[m.group(2)] = float(v)
        materials: list[MaterialProps] = []
        for mat in sorted(per_mat):
            p = per_mat[mat]
            mode = mode_of.get(mat, "auto")
            for req in ("rho", "nu", "static_e"):
                if req not in p:
                    bad(f"{mat}.{req}", "필수 파라미터 누락")
            if mode in ("plastic", "plastic_erosion") and "sigma_y" not in p:
                bad(f"{mat}.sigma_y", f"재료 모드 {mode}에는 sigma_y가 필요하다")
            if mode != "elastic" and "etan" in p and "sigma_y" not in p:
                bad(f"{mat}.etan", "etan은 sigma_y 없이 줄 수 없다")
            fields: dict[str, float] = {}
            if "rho" in p:
                fields["ro"] = p["rho"]
            if "nu" in p:
                fields["pr"] = p["nu"]
            e = p.get("dynamic_e", p.get("static_e"))
            if e is not None:
                fields["e"] = e
            if mode != "elastic" and "sigma_y" in p:
                fields["sigy"] = p["sigma_y"]
                fields["etan"] = p.get("etan", 0.0)
            if mode in ("auto", "plastic_erosion"):
                for name, field, sign in _EROSION:
                    if name in p and p[name] > 0:
                        fields[field] = sign * p[name]
            materials.append(MaterialProps(mat, tuple(sorted(fields.items()))))
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, "plastic_erosion@1 파라미터 오류",
                              issues=tuple(issues))
        return MaterialState(
            model_id=self.model_ref, schema_version=self.schema_version,
            unit_system=U.REQUIRED_UNIT_SYSTEM, materials=tuple(materials),
            parameters=ParameterSet.of(values.as_dict()),
        )
