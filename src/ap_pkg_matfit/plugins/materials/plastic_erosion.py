"""재료 모델 `plastic_erosion@1` (설계서 §11-3).

Stage 1 탄소성(`*MAT_024`, `sigma_y`·경화식 계수 없으면 탄성 `*MAT_001`), Stage 2 `*MAT_ADD_EROSION` 인장·압축 분리.
경화는 이선형(`sigma_y`, `etan`) 또는 경화식 계수(Swift·Hockett-Sherby·가중 조합, `domain.hardening`) 중 하나.
층별 재료 모드(`resolve(values, modes)`)로 재료마다 elastic/brittle/plastic/plastic_erosion을 강제할 수 있다.
모드 brittle(취성, `domain.material_modes`)은 소성 없이 `tens_stress`(강도)에서 깨진다: `*MAT_001` + `*MAT_ADD_EROSION` SIGP1.
모드 ball_layer(볼층 등가, `domain.ball_layer`)는 솔더 본래 값과 채움 비율로 방향별 탄성 `*MAT_002` 필드를 만든다.
모드 cohesive(점착 테이프, `domain.cohesive`)는 `coh_*` 파라미터로 `*MAT_240` 필드를 만든다.
선택 키 `cs_c`·`cs_p`(Cowper–Symonds 속도 항, 계약 stage29 §17)는 짝으로만 받고, 충격(dynamic)으로 푼 `*MAT_024` 재료에만
필드 c·p로 싣는다(값이 없으면 필드도 없어 카드 C·P는 0.0 그대로).
파라미터 키는 `<material>.<name>`이며 `parameters()`는 재료와 무관한 `name` 목록을 돌려준다.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, ETA, ETA_DEFAULT, FILL, effective
from ap_pkg_matfit.domain.cohesive import COH_REQUIRED, COHESIVE
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hardening import RATE_FIELDS, RATE_KEYS, RATE_PAIR_MSG, law_fields, law_from_params
from ap_pkg_matfit.domain.material_modes import BALL_NEEDS, BRITTLE, BRITTLE_NEEDS, STRENGTH, mode_uses
from ap_pkg_matfit.domain.materials import MaterialProps, MaterialState, ParameterSet, ParameterSpec

_KEY_RE = re.compile(r"^([a-z0-9_]+)\.([a-z0-9_]+)$")

_SPECS: tuple[ParameterSpec, ...] = (
    ParameterSpec("rho", U.DENSITY, 1e-10, 1e-7, None, "fixed", description="ro"),
    ParameterSpec("nu", U.DIMENSIONLESS, 0.0, 0.49, None, "fixed", description="pr"),
    ParameterSpec("static_e", U.STRESS, 1e2, 5e5, None, "static", description="e (1단계)", scale_kind="modulus",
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
                  description="Swift 비중 α: σ = α·Swift + (1−α)·HS", bound_rule="fraction"),
    ParameterSpec("curve_eps_max", U.DIMENSIONLESS, 0.05, 5.0, None, "fixed", optional=True,
                  description="경화 곡선 표 끝 소성변형률(기본 1.0)"),
    # 점착 요소(cohesive 모드 전용, 계약 stage26). 필수 여부·속도 계수 짝은 resolve가 본다.
    ParameterSpec("coh_e", U.STRESS, 1e-3, 5e5, None, "fixed", optional=True,
                  description="두께 방향 강성 계수 EMOD(비우면 E)", initial_from="static_e"),
    ParameterSpec("coh_g", U.STRESS, 1e-4, 5e5, None, "fixed", optional=True,
                  description="면내 전단 강성 계수 GMOD(비우면 EMOD/(2(1+ν)))"),
    ParameterSpec("coh_t0", U.STRESS, 1e-3, 1e3, None, "static", optional=True, description="두께 방향 최대 응력 T0"),
    ParameterSpec("coh_s0", U.STRESS, 1e-3, 1e3, None, "static", optional=True, description="전단 최대 응력 S0"),
    ParameterSpec("coh_g1c", U.FRACTURE_ENERGY, 1e-5, 1e3, None, "static", optional=True,
                  description="모드 I 파괴 에너지 G1C"),
    ParameterSpec("coh_g2c", U.FRACTURE_ENERGY, 1e-5, 1e3, None, "static", optional=True,
                  description="모드 II 파괴 에너지 G2C"),
    ParameterSpec("coh_fg1", U.DIMENSIONLESS, 0.0, 0.99, None, "fixed", optional=True,
                  description="모드 I 평탄 구간 에너지 비율 FG1(비우면 0)", bound_rule="fraction"),
    ParameterSpec("coh_fg2", U.DIMENSIONLESS, 0.0, 0.99, None, "fixed", optional=True,
                  description="모드 II 평탄 구간 에너지 비율 FG2(비우면 0)", bound_rule="fraction"),
    ParameterSpec("coh_t1", U.STRESS, 0.0, 1e3, None, "dynamic", optional=True,
                  description="T0 속도 계수: T = T0 + T1·ln(ε̇/EDOT_T)"),
    ParameterSpec("coh_s1", U.STRESS, 0.0, 1e3, None, "dynamic", optional=True,
                  description="S0 속도 계수: S = S0 + S1·ln(ε̇/EDOT_S)"),
    ParameterSpec("coh_edot_t", U.STRAIN_RATE, 1e-6, 1e7, None, "fixed", optional=True,
                  description="T1 기준 변형률 속도 EDOT_T"),
    ParameterSpec("coh_edot_s", U.STRAIN_RATE, 1e-6, 1e7, None, "fixed", optional=True,
                  description="S1 기준 변형률 속도 EDOT_S(비우면 EDOT_T)", initial_from="coh_edot_t"),
    ParameterSpec("coh_g1c_inf", U.FRACTURE_ENERGY, 1e-5, 1e3, None, "dynamic", optional=True,
                  description="아주 빠를 때 모드 I 파괴 에너지 G1C_INF"),
    ParameterSpec("coh_g2c_inf", U.FRACTURE_ENERGY, 1e-5, 1e3, None, "dynamic", optional=True,
                  description="아주 빠를 때 모드 II 파괴 에너지 G2C_INF"),
    ParameterSpec("coh_edot_g1", U.STRAIN_RATE, 1e-6, 1e7, None, "fixed", optional=True,
                  description="G1C_INF 기준 변형률 속도 EDOT_G1"),
    ParameterSpec("coh_edot_g2", U.STRAIN_RATE, 1e-6, 1e7, None, "fixed", optional=True,
                  description="G2C_INF 기준 변형률 속도 EDOT_G2(비우면 EDOT_G1)", initial_from="coh_edot_g1"),
    # 변형률 속도 항(Cowper–Symonds, `*MAT_024` 둘째 카드 C·P, 계약 stage29 §17). 끝에 두어 다른 키의 순서가 그대로다.
    # 짝 규칙은 resolve가 본다. C > 0, p ≥ 0.5(p가 작을수록 배율이 속도에 대해 가팔라 덱이 불안정해지기 쉽다).
    ParameterSpec("cs_c", U.STRAIN_RATE, 1e-2, 1e8, None, "dynamic", optional=True,
                  description="속도 항 C: σ = σs·(1 + (ε̇/C)^(1/p)), *MAT_024 C"),
    ParameterSpec("cs_p", U.DIMENSIONLESS, 0.5, 20.0, None, "dynamic", optional=True,
                  description="속도 항 p(*MAT_024 P)"),
    # 볼층 등가(ball_layer 모드 전용, 계약 ball-layer). 끝에 두어 다른 키의 순서가 그대로다.
    ParameterSpec("ball_fill", U.DIMENSIONLESS, 1e-3, 0.99, None, "fixed", optional=True,
                  description="볼 부피 ÷ 층 부피", bound_rule="fraction"),
    ParameterSpec("ball_eta", U.DIMENSIONLESS, 0.05, 1.0, None, "dynamic", optional=True,
                  description="두께 방향 효율 η: E_두께 = η·f·E(비우면 0.9)", bound_rule="fraction"),
)
_BY_NAME = {s.name: s for s in _SPECS}
# 침식 필드: 파라미터 → (해석 필드, 부호)
_EROSION = (("tens_stress", "sigp1", 1.0), ("tens_strain", "mxeps", 1.0),
            ("comp_pressure", "mxpres", 1.0), ("comp_strain", "mneps", -1.0))
_MODES = ("auto", "elastic", BRITTLE, "plastic", "plastic_erosion", BALL_LAYER, "card", COHESIVE)
_CARD = "card"     # 원본 재료카드(단계 18): 파라미터 요구 없음, 결과 materials에서 뺀다(덱에는 카드 그대로)


def _cohesive_errors(p: Mapping[str, float]) -> list[tuple[str, str]]:
    """cohesive 모드의 빠진 값 (이름, 메시지): 필수 값, 속도 계수를 줬는데 없는 기준 속도."""
    out = [(n, "재료 모드 cohesive의 필수 파라미터 누락") for n in COH_REQUIRED if n not in p]
    for given, name, other in (("coh_t1", "coh_edot_t", ""), ("coh_s1", "coh_edot_s", "coh_edot_t"),
                               ("coh_g1c_inf", "coh_edot_g1", ""), ("coh_g2c_inf", "coh_edot_g2", "coh_edot_g1")):
        if p.get(given, 0.0) > 0 and name not in p and other not in p:
            out.append((name, f"{given} 값에는 기준 변형률 속도 {name}{f'(또는 {other})' if other else ''}가 필요하다"))
    return out


def _cohesive_fields(p: Mapping[str, float], e: float, rated: bool) -> dict[str, float]:
    """`*MAT_240` 필드(LS-DYNA 부호). 속도 항이 있으면 T0·S0·G1C_0·G2C_0과 T1·S1(로그 1차식)을 음수로 쓰고, 없거나
    `rated`가 거짓이면 속도 필드는 모두 0이다."""
    emod = p.get("coh_e", e)
    f = {"emod": emod, "gmod": p.get("coh_g", emod / (2.0 * (1.0 + p["nu"]))),
         "fg1": p.get("coh_fg1", 0.0), "fg2": p.get("coh_fg2", 0.0)}
    edot_t, edot_g1 = p.get("coh_edot_t", 0.0), p.get("coh_edot_g1", 0.0)
    for s0, s1, edot, rate in (("t0", "t1", "edot_t", edot_t), ("s0", "s1", "edot_s", p.get("coh_edot_s", edot_t))):
        k = p.get(f"coh_{s1}", 0.0) if rated else 0.0
        f[s0], f[s1], f[edot] = (-p[f"coh_{s0}"], -k, rate) if k > 0 else (p[f"coh_{s0}"], 0.0, 0.0)
    for g, edot, rate in (("g1c", "edot_g1", edot_g1), ("g2c", "edot_g2", p.get("coh_edot_g2", edot_g1))):
        inf = p.get(f"coh_{g}_inf") if rated else None
        f[f"{g}_0"], f[f"{g}_inf"], f[edot] = (
            (p[f"coh_{g}"], 0.0, 0.0) if inf is None else (-p[f"coh_{g}"], inf, rate))
    return f


def _ball_fields(p: Mapping[str, float]) -> dict[str, float]:
    """방향별 탄성 필드: `e` = 옆 방향(a·b), `ec` = 두께 방향(c), `gab` = 층 면 안, `gc` = 두께를 가로지르는 전단. 푸아송 연성은 0이다.
    `ball_*` = 등가로 바꾸기 전 값(카드 주석으로 남겨 되읽는다)."""
    eta = p.get(ETA, ETA_DEFAULT)
    b = effective(p["rho"], p["static_e"], p[FILL], eta)
    return {"ro": b.rho, "pr": 0.0, "e": b.e_plane, "ec": b.e_thick, "gab": b.g_plane, "gc": b.g_thick,
            "ball_rho": p["rho"], "ball_nu": p["nu"], "ball_e": p["static_e"], "ball_fill": p[FILL], "ball_eta": eta}


class PlasticErosion:
    model_ref = "plastic_erosion@1"
    schema_version = 1

    def parameters(self) -> Sequence[ParameterSpec]:
        return _SPECS

    def resolve(self, values: ParameterSet, modes: tuple[tuple[str, str], ...] = (),
                rate: str = "dynamic") -> MaterialState:
        """modes: 재료 키 → 모드(`geometry.material_modes`). 빠진 재료·"auto"는 지금 규칙(`sigma_y` 유무).
        rate: "static"(굽힘 등 준정적 시험)이면 탄성계수 e = static_e, "dynamic"(충격)이면 dynamic_e(없으면 static_e).
        elastic: `ro, pr, e`만(→ `*MAT_001`). brittle: `ro, pr, e`에 `tens_stress`(필수)·`comp_pressure`만 더한다(→ `*MAT_001` +
        `*MAT_ADD_EROSION`), 항복·경화·파단변형률은 값이 있어도 쓰지 않는다. plastic: `sigma_y` 필수, 침식 필드 제거(→ `*MAT_024`).
        plastic_erosion: `sigma_y` 필수, 침식 필드 유지. ball_layer: `ball_fill` 필수, 방향별 탄성(→ `*MAT_002`), 속도·소성·파손
        값은 쓰지 않는다. cohesive: `coh_*`로 점착 요소 필드(→ `*MAT_240`), 침식·경화
        키는 쓰지 않음, rate "static"이면 속도 항을 모두 끈다. card(원본 재료카드): 그 재료의 키는 검사하지 않고 결과
        materials에서 뺀다(`MaterialState.raw_cards`로 붙인다). `parameters`는 입력 그대로(Lock 해시 불변).
        속도 항 `cs_c`·`cs_p`: 하나만 있으면 오류(경로 = 있는 키). rate가 "static"이 아니고 `*MAT_024` 카드(sigy 필드)인
        재료에만 필드 c·p로 싣는다 — 탄성·점착 요소·준정적으로 푼 재료는 값이 있어도 쓰지 않는다."""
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
                bad(key, "알 수 없는 파라미터 이름")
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
            law, law_errs = (None, []) if mode in (COHESIVE, BRITTLE, BALL_LAYER) else law_from_params(p)
            for name, msg in law_errs:
                bad(f"{mat}.{name}", msg)
            if mode in ("plastic", "plastic_erosion") and "sigma_y" not in p and law is None and not law_errs:
                bad(f"{mat}.sigma_y", f"재료 모드 {mode}에는 sigma_y 또는 경화식 계수가 필요하다")
            if mode == BRITTLE and not p.get(STRENGTH, 0.0) > 0:
                bad(f"{mat}.{STRENGTH}", BRITTLE_NEEDS)
            if mode == BALL_LAYER and FILL not in p:
                bad(f"{mat}.{FILL}", BALL_NEEDS)
            if mode not in ("elastic", BRITTLE, BALL_LAYER, COHESIVE) and "etan" in p and "sigma_y" not in p and law is None and not law_errs:
                bad(f"{mat}.etan", "etan은 sigma_y 없이 줄 수 없다")
            missing_coh = _cohesive_errors(p) if mode == COHESIVE else []
            for name, msg in missing_coh:
                bad(f"{mat}.{name}", msg)
            rate_given = [n for n in RATE_KEYS if n in p]
            if len(rate_given) == 1:
                bad(f"{mat}.{rate_given[0]}", RATE_PAIR_MSG)
            fields: dict[str, float] = {}
            if "rho" in p:
                fields["ro"] = p["rho"]
            if "nu" in p:
                fields["pr"] = p["nu"]
            e = p.get("static_e") if rate == "static" else p.get("dynamic_e", p.get("static_e"))
            if e is not None:
                fields["e"] = e
            if mode == BALL_LAYER:
                fields = _ball_fields(p) if {"rho", "nu", "static_e", FILL} <= set(p) else {}
            elif mode == COHESIVE:
                if not missing_coh and e is not None and "nu" in p:
                    fields.update(_cohesive_fields(p, e, rate != "static"))
            elif mode not in ("elastic", BRITTLE) and law is not None:
                # sigy·etan은 등가 이선형(근사 솔버용), LS-DYNA 인코더는 hr_* 계수로 곡선 표를 쓴다.
                fields["sigy"] = law.initial_yield()
                fields["etan"] = law.equivalent_etan(fields.get("e", p.get("static_e", 1.0)))
                fields.update(law_fields(law))
            elif mode not in ("elastic", BRITTLE) and "sigma_y" in p:
                fields["sigy"] = p["sigma_y"]
                fields["etan"] = p.get("etan", 0.0)
            if rate != "static" and "sigy" in fields and len(rate_given) == len(RATE_KEYS):
                fields.update({field: p[name] for name, field in RATE_FIELDS})
            if mode in ("auto", BRITTLE, "plastic_erosion"):
                for name, field, sign in _EROSION:
                    if name in p and p[name] > 0 and mode_uses(mode, name):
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
