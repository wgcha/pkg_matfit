"""노멀과 전단을 한 계획에 넣은 실행(계약 stage30-tape-shear §7): 한 카드에 T0·G1C·S0·G2C, 한쪽만 속도 항까지, 중단 뒤 이어하기, 실제 덱
작성기가 쓰는 모델. 재료·치수는 일반 예시값이고 측정 데이터는 빠른 계산기로 만든 가상 데이터다."""
from __future__ import annotations

import json
import re
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.application.tape_shear_recipes import TAPE_SHEAR_LINK
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from tests.fixtures import tape_impact as normal
from tests.fixtures.approval_helpers import decision
from tests.fixtures.make_project import submissions, submit_and_run
from tests.fixtures.tape_impact import RECIPE, add_measured_dataset, tape_impact_registered, write_impact_recipe
from tests.fixtures.tape_shear import (
    BASELINE, METHOD, NORMAL_FRAME, NORMAL_KEYS, SHEAR_A, SHEAR_B, SHEAR_CASES, SHEAR_KEYS, SHEAR_RATES, make_shear_project, measured,
    stage, tape_shear_registered,
)

FAKE = str(Path(__file__).resolve().parents[1] / "fixtures" / "fake_lsdyna.py")
FOUND = (*NORMAL_KEYS, *SHEAR_KEYS)


@pytest.fixture(scope="module", autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered(), tape_shear_registered():
        yield


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def project(base: Path):  # noqa: ANN201
    """느린 케이스의 데이터는 속도 항 없이 만들고, 탐색 범위는 참값의 0.9 ~ 1.1배로 둔다(적은 평가로 합격 기준을 넘게)."""
    fx, app = make_shear_project(base)
    add_measured_dataset(app, "imp_3", normal.measured(NORMAL_FRAME, 3000.0, rated=False))
    add_measured_dataset(app, "shear_2", measured(SHEAR_A, 2000.0, rated=False))
    app.project_service.update_baseline({k: 1.05 * BASELINE[k] for k in FOUND})
    app.project_service.set_search_bounds([(k, 0.9 * BASELINE[k], 1.1 * BASELINE[k]) for k in (*FOUND, *SHEAR_RATES)])
    return fx, app


@pytest.fixture(scope="module")
def runs(registered, tmp_path_factory):  # noqa: ANN001, ANN201
    """`one` = 두 시험 모두 한 속도(`shear_3`은 검증 역할), `rated` = 전단만 속도 항까지. 둘 다 승인하고 발행한다."""
    base = tmp_path_factory.mktemp("shear_run")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, app = project(base)
        out, ps = {}, app.project_service
        ps.update_case(replace(ps.load().case("shear_3"), role="validation"))
        first = stage(TAPE_IMPACT, "normal", ["imp_3"], NORMAL_KEYS, evaluations=8)
        plans = {"one": [first, stage(TAPE_SHEAR, "shear", ["shear_2"], SHEAR_KEYS, evaluations=8)],
                 "rated": [first, stage(TAPE_SHEAR, "low", ["shear_2"], SHEAR_KEYS, evaluations=8, lock="static"),
                           stage(TAPE_SHEAR, "high", ["shear_3"], SHEAR_RATES, evaluations=8, lock="rated", lock_from="low.static")]}
        for name, stages in plans.items():
            if name == "rated":
                ps.update_case(replace(ps.load().case("shear_3"), role="fit"))
                rates = TAPE_SHEAR_LINK.base_rates(app.recipe_links.env(), [ps.load().case("shear_2")])
                add_measured_dataset(app, "shear_3", measured(SHEAR_B, 3000.0, values=rates))
            rid = submit_and_run(app, write_impact_recipe(fx.root, stages, package=NORMAL_FRAME))
            assert app.run_service.status(rid).status == RunStatus.SUCCEEDED, app.run_service.status(rid)
            app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
            app.publish_service.publish(rid, archive=False)
            out[name] = SimpleNamespace(rid=rid, dir=fx.root / "runs" / rid)
            fx.clock.advance(60)
        yield SimpleNamespace(fx=fx, app=app, **out)


def tape_fields(run: Path) -> dict[str, list[dict[str, float]]]:
    """케이스 → 작업마다 덱에 쓴 테이프 재료 필드."""
    out: dict[str, list[dict[str, float]]] = {}
    for p in sorted((run / "jobs").glob("*/attempt-*/deck.json")):
        deck = read(p)
        (tape,) = [dict(m["fields"]) for m in deck["material"]["materials"] if m["material"] == "tape"]
        out.setdefault(deck["case"]["case_id"], []).append(tape)
    return out


def card_of(run: Path) -> tuple[list[str], dict[str, float]]:
    """발행한 재료 파일의 (설명 줄, 테이프 카드의 값)."""
    text = (run / "publish" / "material.k").read_text(encoding="utf-8").splitlines()
    at = next(i for i, line in enumerate(text) if line.startswith("*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE"))
    rows = [line for line in text[at + 1:] if not line.startswith("$")]
    rows = rows[1:] if text[at].endswith("_TITLE") else rows
    names = (("mid", "ro", "roflg", "intfail", "emod", "gmod", "thick", "inicrt"),
             ("g1c_0", "g1c_inf", "edot_g1", "t0", "t1", "edot_t", "fg1", "lcg1c"),
             ("g2c_0", "g2c_inf", "edot_g2", "s0", "s1", "edot_s", "fg2", "lcg2c"))
    return text[:4], {n: float(row[10 * i:10 * i + 10] or 0) for own, row in zip(names, rows) for i, n in enumerate(own)}


def found(run: Path, count: int) -> dict[str, float]:
    out: dict[str, float] = {}
    for k in range(1, count + 1):
        assert read(run / "results" / f"stage{k}" / "gate.json")["outcome"] == "passed", k
        out.update(read(run / "results" / f"stage{k}" / "stage_result.json")["best_parameters"]["values"])
    return out


def test_one_card_holds_both_directions_without_rate_terms(runs):
    best = found(runs.one.dir, 2)
    assert set(best) == set(FOUND)
    top, card = card_of(runs.one.dir)
    assert "$ SINGLE SPEED 3 m/s (T0 G1C), SINGLE SPEED 2 m/s (S0 G2C) - NO RATE TERMS" in top
    assert {f"tape.coh_{k}": card[f] for k, f in (("t0", "t0"), ("g1c", "g1c_0"), ("s0", "s0"), ("g2c", "g2c_0"))} == pytest.approx(
        best, rel=1e-3)
    rate_fields = ("t1", "s1", "g1c_inf", "g2c_inf", "edot_t", "edot_s", "edot_g1", "edot_g2")
    assert not any(card[f] for f in rate_fields)
    seen = tape_fields(runs.one.dir)
    assert set(seen) == {"imp_3", "shear_2", "shear_3"} and not any(t[f] for own in seen.values() for t in own for f in rate_fields)
    (check,) = seen["shear_3"]                                             # 검증은 두 단계의 결과를 합친 값으로 푼다
    assert (check["t0"], check["g1c_0"], check["s0"], check["g2c_0"]) == tuple(best[k] for k in FOUND)
    assert runs.app.project_service.load().baseline.as_dict()["tape.coh_s1"] == BASELINE["tape.coh_s1"]       # 재료 표는 그대로다


def test_only_the_shear_side_gets_rate_terms(runs):
    best = found(runs.rated.dir, 3)
    assert set(best) == {*FOUND, *SHEAR_RATES}
    top, card = card_of(runs.rated.dir)
    assert "$ SINGLE SPEED 3 m/s (T0 G1C) - NO RATE TERMS" in top
    assert card["t0"] > 0 and card["g1c_0"] > 0 and not any(card[f] for f in ("t1", "g1c_inf", "edot_t", "edot_g1"))
    assert card["s0"] < 0 and card["g2c_0"] < 0 and card["edot_s"] == card["edot_g2"] > 1000
    assert (-card["s1"], card["g2c_inf"]) == pytest.approx([best[k] for k in SHEAR_RATES], rel=1e-3)
    seen = tape_fields(runs.rated.dir)
    assert all(t["s0"] > 0 and not t["s1"] for cid in ("imp_3", "shear_2") for t in seen[cid])
    assert all(t["s0"] < 0 and t["s1"] < 0 and t["t0"] > 0 for t in seen["shear_3"])
    flags = {sid: "SINGLE_SPEED" in runs.app.run_reader.stage_digest(runs.rated.rid, sid)["flags"] for sid in ("normal", "low", "high")}
    assert flags == {"normal": True, "low": False, "high": False}


def test_an_interrupted_run_continues(runs):
    """전단 단계 가운데에서 멈춘 실행을 이으면 끝난 작업은 다시 풀지 않고, 결과는 멈추지 않은 실행과 바이트까지 같다."""
    fx = runs.fx
    app = fx.app(MockOptions(crash_after_jobs=18))                         # 노멀 8 + 전단 정적 8 + 속도 단계 첫 묶음의 반
    rid = app.run_service.submit(RunRequest("recipe", RECIPE))
    with pytest.raises(InjectedCrash):
        app.worker.run_once()
    done = submissions(fx.root, rid)
    assert any("high" in s for s in done), done
    app = fx.app()
    app.run_service.resume(rid)
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    subs = submissions(fx.root, rid)
    assert len(subs) == len(set(subs)) > len(done)
    assert MessageCode.JOB_REUSED in [e.message_code for e in app.run_service.events(rid, 0)]
    for stage_dir in ("stage1", "stage2", "stage3"):
        for name in ("stage_result.json", "evaluations.json", "gate.json"):
            one, two = ((fx.root / "runs" / r / "results" / stage_dir / name).read_bytes() for r in (runs.rated.rid, rid))
            assert one == two, (stage_dir, name)


def test_written_decks_use_the_confirmed_model(tmp_path, monkeypatch):
    """실제 덱 작성기: 케이스마다 `tape_shear_recipes/`의 확정한 `model.k`를 그대로 쓰고, 재료 카드의 번호가 그 파트와 맞는다."""
    machine = tmp_path / "machine.json"
    machine.write_text(json.dumps({"execution": {"real": {
        "solver_ref": "lsdyna@1", "executor": "local_process", "solver_command": [sys.executable, FAKE, "i={input}"],
        "synthetic_allowed": True}}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    fx, app = make_shear_project(tmp_path)
    write_impact_recipe(fx.root, [stage(TAPE_SHEAR, "card", tuple(SHEAR_CASES), SHEAR_KEYS)], package=SHEAR_A)
    rid = app.run_service.submit(RunRequest("model_only", RECIPE, profile_id="real", case_ids=tuple(SHEAR_CASES)))
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    svc, seen = app.recipe_links.service(TAPE_SHEAR_LINK.kind), set()
    for folder in (fx.root / "runs" / rid / "models").iterdir():
        cid = read(folder / "model_summary.json")["case"]["case_id"]
        recipe = svc.confirmed(f"{METHOD}--{SHEAR_CASES[cid][0]}")
        base = fx.root / "tape_shear_recipes" / recipe.recipe_id / recipe.recipe_hash[:12]
        assert (folder / "model.k").read_bytes() == (base / "model.k").read_bytes()
        mids = {int(v) for v in re.findall(r"^\*MAT_\S*\n(?:\$.*\n|[^\d\s].*\n)*\s*(\d+)",
                                           (folder / "material.k").read_text(encoding="utf-8"), re.M)}
        assert mids == {recipe.ids.mid, recipe.ids.mid + 1}, mids
        seen.add(cid)
    assert seen == set(SHEAR_CASES)
