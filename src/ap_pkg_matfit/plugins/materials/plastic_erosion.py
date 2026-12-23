"""재료 모델 `plastic_erosion@1` (설계서 §11-3).

Stage 1 탄소성(`*MAT_024`, `sigma_y`·경화식 계수 없으면 탄성 `*MAT_001`), Stage 2 `*MAT_ADD_EROSION` 인장·압축 분리.
경화는 이선형(`sigma_y`, `etan`) 또는 경화식 계수(Swift·Hockett-Sherby·가중 조합, `domain.hardening`) 중 하나.
층별 재료 모드(`resolve(values, modes)`)로 재료마다 elastic/plastic/plastic_erosion을 강제할 수 있다.
파라미터 키는 `<material>.<name>`이며 `parameters()`는 재료와 무관한 `name` 목록을 돌려준다.
"""
from __future__ import annotations

import math
import re
from collections.abc import Sequence

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hardening import law_fields, law_from_params
from ap_pkg_matfit.domain.materials import MaterialProps, MaterialState, ParameterSet, ParameterSpec

_KEY_RE = re.compile(r"^([a-z0-9_]+)\.([a-z0-9_]+)$")

_SPECS: tuple[ParameterSpec, ...] = (
    ParameterSpec("rho", U.DENSITY, 1e-10, 1e-7, None, "fixed", description="ro"),
    ParameterSpec("nu", U.DIMENSIONLESS, 0.0, 0.49, None, "fixed", description="pr"),
    ParameterSpec("static_e", U.STRESS, 1e2, 5e5, None, "static", description="e (Stage 1)", scale_kind="modulus",
                  soft_lower=1e-3),
    ParameterSpec("sigma_y", U.STRESS, 1.0, 1e4, None, "static", optional=True, description="sigy",
                  scale_kind="strength"),
    ParameterSpec("etan", U.STRESS, 0.0, 1e5, None, "static", optional=True, description="etan"),
    ParameterSpec("dynamic_e", U.STRESS, 1e2, 5e5, None, "dynamic", optional=True,
                  description="e 대체", initial_from="static_e", scale_kind="modulus", soft_lower=1e-3),
    ParameterSpec("tens_stress", U.STRESS, 1.0, 1e4, None, "dynamic", optional=True,
                  description="sigp1", soft_lower=1e-2),
    ParameterSpec("tens_strain", U.DIMENSIONLESS, 1e-4, 1.0, None, "dynamic", optional=True,
                  description="mxeps", scale_kind="failure_strain"),
    ParameterSpec("comp_pressure", U.STRESS, 1.0, 1e5, None, "dynamic", optional=True,
                  description="mxpres"),
    ParameterSpec("comp_strain", U.DIMENSIONLESS, 1e-4, 1.0, None, "dynamic", optional=True,
                  description="mneps = -값", scale_kind="failure_strain"),
    # 경화식 계수(domain.hardening). HS 초기 항복은 sigma_y.
    ParameterSpec("swift_k", U.STRESS, 1.0, 1e5, None, "static", optional=True,
                  description="Swift K: σ = K(ε0+εp)^n", scale_kind="strength"),
    ParameterSpec("swift_e0", U.DIMENSIONLESS, 1e-6, 1.0, None, "static", optional=True,
                  description="Swift ε0"),
    ParameterSpec("swift_n", U.DIMENSIONLESS, 1e-3, 1.0, None, "static", optional=True,
                  description="Swift n"),
    ParameterSpec("hs_sat", U.STRESS, 1.0, 1e5, None, "static", optional=True,
                  description="Hockett-Sherby σs: σ = σs − (σs−σy)exp(−m εp^p)", scale_kind="strength"),
    ParameterSpec("hs_m", U.DIMENSIONLESS, 1e-3, 1e3, None, "static", optional=True,
                  description="Hockett-Sherby m"),
    ParameterSpec("hs_p", U.DIMENSIONLESS, 0.05, 3.0, None, "static", optional=True,
                  description="Hockett-Sherby p"),
    ParameterSpec("hs_weight", U.DIMENSIONLESS, 0.0, 1.0, None, "static", optional=True,
                  description="조합 Swift 몫 α: σ = α·Swift + (1−α)·HS", bound_rule="fraction"),
    ParameterSpec("curve_eps_max", U.DIMENSIONLESS, 0.05, 5.0, None, "fixed", optional=True,
                  description="경화 곡선 표 끝 소성변형률(기본 1.0)"),
)
_BY_NAME = {s.name: s for s in _SPECS}
# 침식 필드: 파라미터 → (해석 필드, 부호)
_EROSION = (("tens_stress", "sigp1", 1.0), ("tens_strain", "mxeps", 1.0),
            ("comp_pressure", "mxpres", 1.0), ("comp_strain", "mneps", -1.0))
_MODES = ("auto", "elastic", "plastic", "plastic_erosion", "card")
_CARD = "card"     # 원본 재료카드(단계 18): 파라미터 요구 없음, 결과 materials에서 뺀다(덱에는 카드 그대로)


class PlasticErosion:
    model_ref = "plastic_erosion@1"
    schema_version = 1

    def parameters(self) -> Sequence[ParameterSpec]:
        return _SPECS

    def resolve(self, values: ParameterSet, modes: tuple[tuple[str, str], ...] = (),
                rate: str = "dynamic") -> MaterialState:
        """modes: 재료 키 → 모드(`geometry.material_modes`). 빠진 재료·"auto"는 지금 규칙(`sigma_y` 유무).
        rate: "static"(굽힘 등 준정적 시험)이면 탄성계수 e = static_e, "dynamic"(충격)이면 dynamic_e(없으면 static_e).
        elastic: `ro, pr, e`만(→ `*MAT_001`). plastic: `sigma_y` 필수, 침식 필드 제거(→ `*MAT_024`).
        plastic_erosion: `sigma_y` 필수, 침식 필드 유지. card(원본 재료카드): 그 재료의 키는 검사하지 않고 결과
        materials에서 뺀다(`MaterialState.raw_cards`로 붙인다). `parameters`는 입력 그대로(Lock 해시 불변)."""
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
            if m is not None and mode_of.get(m.group(1)) == _CARD:
                continue
            if m is None or m.group(2) not in _BY_NAME:
                bad(key, "알 수 없는 파라미터 키")
                continue
            spec = _BY_NAME[m.group(2)]
            if not (math.isfinite(v) and spec.floor <= v <= spec.upper):
                bad(key, f"범위 밖: {v!r} ∉ [{spec.floor}, {spec.upper}]")
            elif soft := spec.soft_issue(v, values.get(f"{m.group(1)}.nu")):
                bad(key, f"범위 밖: {soft}")
            per_mat.setdefault(m.group(1), {})[m.group(2)] = float(v)
        materials: list[MaterialProps] = []
        for mat in sorted(per_mat):
            p = per_mat[mat]
            mode = mode_of.get(mat, "auto")
            for req in ("rho", "nu", "static_e"):
                if req not in p:
                    bad(f"{mat}.{req}", "필수 파라미터 누락")
            law, law_errs = law_from_params(p)
            for name, msg in law_errs:
                bad(f"{mat}.{name}", msg)
            if mode in ("plastic", "plastic_erosion") and "sigma_y" not in p and law is None and not law_errs:
                bad(f"{mat}.sigma_y", f"재료 모드 {mode}에는 sigma_y 또는 경화식 계수가 필요하다")
            if mode != "elastic" and "etan" in p and "sigma_y" not in p and law is None and not law_errs:
                bad(f"{mat}.etan", "etan은 sigma_y 없이 줄 수 없다")
            fields: dict[str, float] = {}
            if "rho" in p:
                fields["ro"] = p["rho"]
            if "nu" in p:
                fields["pr"] = p["nu"]
            e = p.get("static_e") if rate == "static" else p.get("dynamic_e", p.get("static_e"))
            if e is not None:
                fields["e"] = e
            if mode != "elastic" and law is not None:
                # sigy·etan은 등가 이선형(근사 솔버용), LS-DYNA 인코더는 hr_* 계수로 곡선 표를 쓴다.
                fields["sigy"] = law.initial_yield()
                fields["etan"] = law.equivalent_etan(fields.get("e", p.get("static_e", 1.0)))
                fields.update(law_fields(law))
            elif mode != "elastic" and "sigma_y" in p:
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
