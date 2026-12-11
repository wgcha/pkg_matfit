"""경화식(Swift·Hockett-Sherby·조합) 계수 → 재료 상태·MAT_024 LCSS 곡선 카드·판독·CSV."""
from __future__ import annotations

import math

import numpy as np
import pytest

from ap_pkg_matfit.application.approval_service import ApprovedMaterialSet
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hardening import CURVE_POINTS, law_from_params
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.reporting.mat_export import LsDynaMatExporter
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import (
    LCSS_BASE, Mat024ErosionEncoder, decode_cards, decoded_to_parameters,
)
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.lsdyna_cases import BASE, card_ctx

# 공개용 임의 계수(실제 재료값 아님)
SWIFT = {"emc.swift_k": 200.0, "emc.swift_e0": 0.01, "emc.swift_n": 0.2}
HS = {"emc.sigma_y": 60.0, "emc.hs_sat": 150.0, "emc.hs_m": 8.0, "emc.hs_p": 0.8}
COMBO = {**SWIFT, **HS, "emc.hs_weight": 0.4}
ENC = Mat024ErosionEncoder()


def _state(extra):
    return PlasticErosion().resolve(ParameterSet.of({**BASE, **extra}))


def _fields(state, mat="emc"):
    return dict(next(m for m in state.materials if m.material == mat).fields)


def _strip(d):
    return {k.split(".", 1)[1]: v for k, v in d.items()}


@pytest.mark.parametrize("extra, kind", [(SWIFT, "swift"), (HS, "hs"), (COMBO, "swift_hs")])
def test_law_kind_and_formula(extra, kind):
    law, errs = law_from_params(_strip(extra))
    assert errs == [] and law is not None and law.kind == kind
    e = np.array([0.0, 0.1, 0.5])
    sw = 200.0 * (0.01 + e) ** 0.2
    hs = 150.0 - (150.0 - 60.0) * np.exp(-8.0 * e ** 0.8)
    want = {"swift": sw, "hs": hs, "swift_hs": 0.4 * sw + 0.6 * hs}[kind]
    assert np.allclose(law.stress(e), want)
    eps, sig = law.table()
    assert len(eps) == CURVE_POINTS and eps[0] == 0.0 and eps[-1] == pytest.approx(1.0)
    assert eps[1] < eps[-1] - eps[-2]          # 0 근처가 촘촘하다
    assert np.all(np.diff(sig) >= 0)


@pytest.mark.parametrize("extra, path", [
    ({"emc.swift_k": 200.0, "emc.swift_n": 0.2}, "emc.swift_k"),            # 계수 일부만
    ({**SWIFT, "emc.sigma_y": 50.0}, "emc.sigma_y"),                         # Swift + sigma_y
    ({**HS, "emc.etan": 100.0}, "emc.etan"),                                 # 곡선 + etan
    ({**SWIFT, **HS}, "emc.hs_weight"),                                      # 조합에 가중치 없음
    ({**SWIFT, "emc.hs_weight": 0.5}, "emc.hs_weight"),                      # 가중치만
    ({**HS, "emc.hs_sat": 40.0}, "emc.hs_sat"),                              # 포화 < 항복
    ({"emc.hs_sat": 150.0, "emc.hs_m": 8.0, "emc.hs_p": 0.8}, "emc.sigma_y"),  # HS에 sigma_y 없음
])
def test_invalid_combinations_rejected(extra, path):
    with pytest.raises(MatfitError) as e:
        _state(extra)
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert path in {i.path for i in e.value.issues}


def test_resolve_fields_equivalent_bilinear():
    f = _fields(_state(SWIFT))
    assert f["sigy"] == pytest.approx(200.0 * 0.01 ** 0.2)
    assert 0.0 < f["etan"] < f["e"]
    assert f["hr_kind"] == 1.0 and f["hr_swift_k"] == 200.0


def test_plastic_mode_accepts_swift_without_sigma_y():
    st = PlasticErosion().resolve(ParameterSet.of({**BASE, **SWIFT}), (("emc", "plastic"),))
    assert "hr_kind" in _fields(st)
    st = PlasticErosion().resolve(ParameterSet.of({**BASE, **SWIFT}), (("emc", "elastic"),))
    assert "sigy" not in _fields(st) and "hr_kind" not in _fields(st)


def _curve(text):
    lines = text.splitlines()
    i = lines.index("*DEFINE_CURVE")
    head = lines[i + 2]
    pts = []
    for ln in lines[i + 3:]:
        if ln.startswith("*"):
            break
        if ln.startswith("$"):
            continue
        pts.append((float(ln[:20]), float(ln[20:40])))
    return int(head[:10]), pts


@pytest.mark.parametrize("extra", [SWIFT, HS, COMBO])
def test_card_lcss_curve_and_roundtrip(extra):
    state = _state(extra)
    text = ENC.encode(state, card_ctx()).text
    assert all(len(ln) <= 80 and ln.isascii() for ln in text.splitlines())
    assert "$# hardening (reference) mid 2:" in text
    lcid, pts = _curve(text)
    assert lcid == LCSS_BASE + 2 and len(pts) == CURVE_POINTS
    law, _ = law_from_params(_strip(extra))
    eps, sig = law.table()
    assert np.allclose([p[0] for p in pts], eps, rtol=1e-4, atol=1e-12)
    assert np.allclose([p[1] for p in pts], sig, rtol=1e-4)
    cards = decode_cards(text)
    c024 = next(c for c in cards if c.mid == 2 and c.keyword.startswith("*MAT_PIECEWISE"))
    d = dict(c024.values)
    assert d["lcss"] == lcid and d["etan"] == 0.0 and d["sigy"] == pytest.approx(sig[0], rel=1e-4)
    back = decoded_to_parameters(cards, {1: "die", 2: "emc"}).as_dict()
    for k, v in extra.items():
        assert back[k] == pytest.approx(v, rel=1e-12)
    assert "emc.etan" not in back
    if "emc.sigma_y" not in extra:
        assert "emc.sigma_y" not in back
    # 되돌린 값으로 다시 만들면 같은 카드
    assert ENC.encode(PlasticErosion().resolve(ParameterSet.of(back)), card_ctx()).text == text


def test_bilinear_card_unchanged():
    """경화식이 없으면 이전과 같은 카드(LCSS 0, 곡선·주석 없음)."""
    text = ENC.encode(_state({"emc.sigma_y": 50.0, "emc.etan": 1000.0}), card_ctx()).text
    assert "*DEFINE_CURVE" not in text and "matfit-hr" not in text


def test_lcss_card_without_coefficients_rejected():
    text = ENC.encode(_state(SWIFT), card_ctx()).text
    bare = "\n".join(ln for ln in text.splitlines() if "matfit-hr" not in ln)
    with pytest.raises(MatfitError) as e:
        decoded_to_parameters(decode_cards(bare), {1: "die", 2: "emc"})
    assert e.value.code == ErrorCode.CARD_INVALID


def test_curve_eps_max(tmp_path):
    text = ENC.encode(_state({**HS, "emc.curve_eps_max": 2.0}), card_ctx()).text
    _, pts = _curve(text)
    assert pts[-1][0] == pytest.approx(2.0)
    back = decoded_to_parameters(decode_cards(text), {1: "die", 2: "emc"}).as_dict()
    assert back["emc.curve_eps_max"] == 2.0


def test_publish_writes_hardening_csv(tmp_path):
    files = LocalProjectFiles(tmp_path)
    approved = ApprovedMaterialSet(
        run_id="run-x", decision_id="dec-1", model_ref="plastic_erosion@1", unit_system=U.REQUIRED_UNIT_SYSTEM,
        parameters=ParameterSet.of({**BASE, **COMBO}), units=(), lock_ids=(), result_hash="h", warnings=())
    exp = LsDynaMatExporter(files, lambda ref: PlasticErosion(), lambda ref: ENC)
    exp.write(approved, card_ctx(), WorkspaceRef("runs/run-x/publish"))
    rows = (tmp_path / "runs/run-x/publish/hardening_emc.csv").read_text().splitlines()
    assert rows[0] == "eps_p,sigma_MPa" and len(rows) == CURVE_POINTS + 1
    assert not (tmp_path / "runs/run-x/publish/hardening_die.csv").exists()
    e0, s0 = map(float, rows[1].split(","))
    assert e0 == 0.0 and math.isclose(s0, 0.4 * 200.0 * 0.01 ** 0.2 + 0.6 * 60.0, rel_tol=1e-6)


def test_library_decodes_published_curve_card():
    from ap_pkg_matfit.application.ports import CardMeta
    from ap_pkg_matfit.infrastructure.material_sources.local_library import decode_card_text
    text = "*KEYWORD\n" + ENC.encode(_state(COMBO), card_ctx()).text + "*END\n"
    meta = CardMeta("c", "plastic_erosion@1", (("die", 1), ("emc", 2)), U.REQUIRED_UNIT_SYSTEM)
    params, kws = decode_card_text(text, meta)
    assert params.get("emc.hs_weight") == 0.4 and params.get("emc.swift_k") == 200.0
