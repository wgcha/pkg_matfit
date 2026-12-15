"""단계 19 V1 §7-1: 가상검증 설정(study.json) 왕복·OMIT·해시, 구조 검사, 지표 규칙, 카드 적용 규칙(메모리) =
`ProjectService.apply_material_card`."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.material_card_library import apply_card_values, card_link
from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
from ap_pkg_matfit.application.verify_run import curve_csv
from ap_pkg_matfit.application.verify_service import _csv_curve
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, content_hash
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.verify import (
    MAX_CELLS,
    CardOverride,
    VerifyStudy,
    VerifyVariant,
    default_metrics,
    diff_pct,
    normalized,
    study_hash,
    study_issues,
)
from tests.fixtures.make_project import make_project
from tests.fixtures.material_card_files import CURVE_E, ERODING_C

CARD = "mc-0123456789ab"


def _study(**kw) -> VerifyStudy:  # noqa: ANN003
    args = dict(variants=(VerifyVariant("base", "기본", "pkg_a"),
                          VerifyVariant("emc_c", "EMC C", "pkg_a", (CardOverride("emc", CARD),))),
                case_ids=("c1", "c2"))
    args.update(kw)
    return VerifyStudy(**args)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 저장 형식·해시

def test_round_trip_omit_and_hash_stable():
    s = _study()
    raw = json.loads(canonical_json(s))
    # OMIT 기본값(프로필·재료 모델·메쉬·빈 덮어쓰기)은 JSON·해시에서 빠진다
    assert raw == {"variants": [{"variant_id": "base", "label": "기본", "package_id": "pkg_a"},
                                {"variant_id": "emc_c", "label": "EMC C", "package_id": "pkg_a",
                                 "overrides": [{"material": "emc", "card_id": CARD}]}],
                   "case_ids": ["c1", "c2"], "schema": 1}
    assert decode(VerifyStudy, raw) == s
    assert study_hash(s) == content_hash(raw) == study_hash(decode(VerifyStudy, raw))
    assert study_hash(s) == "5f9f9e5e70601e6ac27f184a0acf399680414590cbf30f6369d08105135c1338"
    # 기본값이 아닌 칸은 실린다
    t = _study(profile_id="mock_test", mesh_id="m2")
    raw2 = json.loads(canonical_json(t))
    assert raw2["profile_id"] == "mock_test" and raw2["mesh_id"] == "m2" and "material_model" not in raw2
    assert decode(VerifyStudy, raw2) == t and study_hash(t) != study_hash(s)


def test_normalized_strips_label_and_sorts_overrides():
    v = VerifyVariant("v1", "  이름 ", "p", (CardOverride("emc", CARD), CardOverride("die", "mc-aaaaaaaaaaaa")))
    n = normalized(_study(variants=(v,)))
    assert n.variants[0].label == "이름"
    assert [o.material for o in n.variants[0].overrides] == ["die", "emc"]


# ---------------------------------------------------------------- 구조 검사

def _paths(s: VerifyStudy) -> list[str]:
    return [i.path for i in study_issues(s)]


def test_study_issues_ok():
    assert study_issues(_study()) == ()


@pytest.mark.parametrize("study, path", [
    (_study(variants=()), "variants"),
    (_study(case_ids=()), "case_ids"),
    (_study(schema=2), "schema"),
    (_study(variants=(VerifyVariant("Bad.ID", "x", "p"),)), "variants.Bad.ID"),
    (_study(variants=(VerifyVariant("a", "x", "p"), VerifyVariant("a", "y", "p"))), "variants.a"),
    (_study(variants=(VerifyVariant("a", "  ", "p"),)), "variants.a.label"),
    (_study(variants=(VerifyVariant("a", "x" * 41, "p"),)), "variants.a.label"),
    (_study(variants=(VerifyVariant("a", "x\ty", "p"),)), "variants.a.label"),
    (_study(variants=(VerifyVariant("a", "같음", "p"), VerifyVariant("b", " 같음", "p"))), "variants.b.label"),
    (_study(variants=(VerifyVariant("a", "x", ""),)), "variants.a.package_id"),
    (_study(variants=(VerifyVariant("a", "x", "p", (CardOverride("EMC", CARD),)),)), "variants.a.overrides.EMC"),
    (_study(variants=(VerifyVariant("a", "x", "p", (CardOverride("emc", "card-1"),)),)), "variants.a.overrides.emc"),
    (_study(variants=(VerifyVariant("a", "x", "p", (CardOverride("emc", CARD), CardOverride("emc", CARD))),)),
     "variants.a.overrides.emc"),
    (_study(case_ids=("c1", "c1")), "case_ids"),
    (_study(case_ids=("c.1",)), "case_ids"),
])
def test_study_issues_rules(study, path):
    assert path in _paths(study)
    assert all(i.code == ErrorCode.INVALID_INPUT and i.severity == "error" for i in study_issues(study))


def test_cell_limit():
    variants = tuple(VerifyVariant(f"v{i}", f"안{i}", "p") for i in range(4))
    ok = _study(variants=variants, case_ids=tuple(f"c{i}" for i in range(MAX_CELLS // 4)))
    assert study_issues(ok) == ()
    over = _study(variants=variants, case_ids=tuple(f"c{i}" for i in range(MAX_CELLS // 4 + 1)))
    (issue,) = study_issues(over)
    assert issue.path == "case_ids" and f"{MAX_CELLS}칸" in issue.message


# ---------------------------------------------------------------- 지표

def test_default_metrics_and_diff():
    assert default_metrics("bending.3point@1") == ("max_load", "stiffness", "failure_displacement")
    assert default_metrics("bending.4point@1") == ("max_load", "stiffness", "failure_displacement")
    assert default_metrics("impact.chit@1") == ("peak_force", "impulse")
    with pytest.raises(MatfitError) as e:
        default_metrics("nope@1")
    assert e.value.code == ErrorCode.NOT_FOUND
    assert diff_pct(110.0, 100.0) == pytest.approx(10.0)
    assert diff_pct(90.0, -100.0) == pytest.approx(190.0)
    assert diff_pct(1.0, 0.0) is None and diff_pct(None, 1.0) is None and diff_pct(1.0, None) is None


# ---------------------------------------------------------------- 카드 적용 규칙(메모리) = 프로젝트 적용

@pytest.mark.parametrize("text", [ERODING_C, CURVE_E], ids=["value", "raw"])
def test_apply_rules_equal_project_apply(tmp_path: Path, monkeypatch, text: str):
    monkeypatch.setenv(LIBRARY_ENV, str(tmp_path / "global_library"))
    fx = make_project(tmp_path, n_cases=1, budgets=(4, 3), validation=False)
    app = fx.app()
    ps = app.project_service
    ps.update_baseline({"emc.dynamic_e": 3.3e4, "emc.mxeps": 0.2})
    src = tmp_path / "downloads" / "c.k"
    src.parent.mkdir(parents=True)
    src.write_text(text, encoding="utf-8")
    (entry,) = app.material_cards.commit(src)
    before = ps.load()
    after = ps.apply_material_card("emc", entry.card_id)
    assert apply_card_values(before.baseline, "emc", entry) == after.baseline
    assert card_link("emc", entry) == after.card_link("emc")


# ---------------------------------------------------------------- 곡선 CSV(§4.2 S9 형식)

def test_curve_csv_escapes_names_and_round_trips():
    def series(y0: float) -> CurveSeries:
        return CurveSeries(np.array([0.0, 0.5]), np.array([y0, y0 + 1.0]), AxisKind.DISPLACEMENT, AxisKind.FORCE,
                           "mm", "N", source_sha256=None, synthetic=True)
    names = ("force_displacement", 'rf, "top"', "line\nbreak")
    res = SimulationResult("c1", tuple((n, series(float(i))) for i, n in enumerate(names)), None, None, "normal")
    data = curve_csv(res)
    rows = list(csv.reader(io.StringIO(data.decode("utf-8"))))
    assert rows[0] == ["curve", "x", "y", "x_unit", "y_unit"] and len(rows) == 1 + 2 * len(names)
    assert [r[0] for r in rows[1:]] == [n for n in names for _ in range(2)]
    assert rows[3] == ['rf, "top"', "0.0", "1.0", "mm", "N"] and b'"rf, ""top"""' in data
    # 이스케이프가 필요 없는 이름은 예전(따옴표 없는) 바이트 그대로
    plain = SimulationResult("c1", (("force_displacement", series(0.0)),), None, None, "normal")
    assert curve_csv(plain) == b"curve,x,y,x_unit,y_unit\nforce_displacement,0.0,0.0,mm,N\nforce_displacement,0.5,1.0,mm,N\n"
    x, y, xu, yu = _csv_curve(data, 'rf, "top"')
    assert x.tolist() == [0.0, 0.5] and y.tolist() == [1.0, 2.0] and (xu, yu) == ("mm", "N")
