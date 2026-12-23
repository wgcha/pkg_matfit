"""가상검증(단계 19) 공용 프로젝트: 통합 시험(`tests/integration/test_verify_run.py`)과 화면 시험
(`tests/ui/test_verify_ui.py`)이 같이 쓴다. Mock 솔버·합성 카드·합성 데이터만(지어낸 값).

템플릿 `chit_impact`(PKG A = pkg_pop) + 두 번째 PKG B, 굽힘 방법 bend_m(조건 front·rear, A·B 확정) +
CHIT 방법 chit_m(A만 확정), 케이스 b_front(합성 데이터)·b_rear·c_new + 템플릿 예전 연결 케이스 chit_25·chit_32,
라이브러리 카드 eroding·curve(값)·soil(원본, 곡선 참조 없음)·elastic(값), 합성 데이터를 받지 않는 프로필 mock_strict.
`verify_template`로 한 번 만들고 `copy_env`로 시험마다 복사한다.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application import pipeline
from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition
from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen
from ap_pkg_matfit.domain.verify import CardOverride, VerifyStudy, VerifyVariant
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from tests.fixtures.chit_project import RECIPE_PATH, ChitProject, make_chit_project
from tests.fixtures.make_project import FakeClock, Sleeper, write_config_profile
from tests.fixtures.material_card_files import CURVE_E, ELASTIC_A, ERODING_C

A, B = "pkg_pop", "pkg_pop2"
PKG_B = PackageSpec(B, 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.4, "emc")))
BEND = (("end_time", 0.015), ("velocity", 100.0))
CHIT_LOAD = (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0))
CASES = ("b_front", "b_rear", "c_new")
# 곡선 참조 없는 모르는 키워드(원본 카드, hint 없음 → Mock에서 그 칸 실패). 지어낸 값.
NO_HINT = "*MAT_SOIL_AND_FOAM_TITLE\nsoil_x\n       401   1.0e-09     100.0     300.0\n"


def _dataset(app, case_id: str) -> None:  # noqa: ANN001
    i = np.arange(21, dtype=np.float64)
    curves = [CurveSeries(i * 0.0625, i * 2.5, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None,
                          synthetic=True, label=f"r{k:02d}") for k in (1, 2)]
    app.project_service._register_dataset(case_id, curves, BandSpec())  # noqa: SLF001 - 시험 보조


def _commit(app, root: Path, text: str, name: str) -> str:  # noqa: ANN001
    p = root / "downloads" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    (entry,) = app.material_cards.commit(p)
    return entry.card_id


@dataclass(frozen=True)
class VerifyTemplate:
    base: Path                  # global_library가 있는 폴더
    root: Path                  # 프로젝트 폴더
    cards: dict[str, str]       # 이름(eroding·curve·soil·elastic) → card_id


def verify_template(base: Path) -> VerifyTemplate:
    """`base` 아래에 프로젝트와 전역 카드 라이브러리를 한 번 만든다(환경 변수는 이 안에서만 바꾼다)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.delenv("AP_PKG_MATFIT_MACHINE_PROFILE", raising=False)
        mp.setenv(LIBRARY_ENV, str(base / "global_library"))
        fx = make_chit_project(base, datasets=False)
        app = fx.app()
        ps = app.project_service
        ps.update_package(PKG_B)
        m = ps.load()
        ps.save(replace(m, specimens=m.specimens + (Specimen("spec_b", B),)))
        app.bend_recipes.save_method(BendMethod(
            "bend_m", "bending.3point@1", "jig.3pt.std@1", (), "aligned_hexa_v1",
            (BendMethodCondition("front", "front"), BendMethodCondition("rear", "rear")), (A, B)))
        rig = app.rig_recipes
        rig.save_method(rig.new_method("chit_m", "chit_standin", "compression", "rear", applies_to=(A, B)))
        for cid, orient, cond in (("b_front", "front", "bend_m:front"), ("b_rear", "rear", "bend_m:rear")):
            ps.add_case(CaseSpec(cid, "spec_pop", "bending.3point@1", "jig.3pt.std@1", orient, None, "fit", BEND,
                                 condition_id=cond), join_stages=False)
        ps.add_case(CaseSpec("c_new", "spec_pop", "impact.chit@1", "jig.chit@1", "rear", None, "fit", CHIT_LOAD,
                             condition_id="chit_m"), join_stages=False)
        _dataset(app, "b_front")
        app.recipe_links.confirm_combos("bend", "bend_m", [A, B])
        app.recipe_links.confirm_combos("rig", "chit_m", [A])
        cards = {name: _commit(app, base, text, f"{name}.k")
                 for name, text in (("eroding", ERODING_C), ("curve", CURVE_E), ("soil", NO_HINT),
                                    ("elastic", ELASTIC_A))}
        # 합성 데이터를 받지 않는 Mock 프로필(§7-7)
        data = json.loads((Path(pipeline.__file__).parents[1] / "resources" / "profiles" / "execution"
                           / "mock_test.json").read_text(encoding="utf-8"))
        write_config_profile(fx.root, "execution", "mock_strict", {**data, "synthetic_allowed": False})
    return VerifyTemplate(base, fx.root, cards)


@dataclass
class Env:
    fx: ChitProject
    cards: dict[str, str]

    @property
    def root(self) -> Path:
        return self.fx.root

    def app(self, mock_options: MockOptions | None = None):  # noqa: ANN201
        return self.fx.app(mock_options)


def copy_env(tpl: VerifyTemplate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    """템플릿을 `tmp_path`로 복사하고 전역 카드 라이브러리 위치를 그 복사본으로 돌린다."""
    shutil.copytree(tpl.base / "global_library", tmp_path / "global_library")
    dst = tmp_path / "chit"
    shutil.copytree(tpl.root, dst, ignore=shutil.ignore_patterns(".runtime"))
    monkeypatch.setenv(LIBRARY_ENV, str(tmp_path / "global_library"))
    return Env(ChitProject(dst, RECIPE_PATH, FakeClock(), Sleeper()), tpl.cards)


def three_variants(env: Env) -> tuple[VerifyVariant, ...]:
    """기본 / EMC를 값 카드 eroding으로 덮어쓴 설계안 / PKG B."""
    return (VerifyVariant("base", "기본", A),
            VerifyVariant("emc_c", "EMC C", A, (CardOverride("emc", env.cards["eroding"]),)),
            VerifyVariant("pkg_b", "PKG B", B))


def study_of(env: Env, cases=CASES, *variants: VerifyVariant) -> VerifyStudy:  # noqa: ANN001
    return VerifyStudy(tuple(variants or three_variants(env)), tuple(cases))


__all__ = ["A", "B", "PKG_B", "BEND", "CHIT_LOAD", "CASES", "NO_HINT", "VerifyTemplate", "Env", "verify_template",
           "copy_env", "three_variants", "study_of"]
