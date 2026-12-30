"""충격 압축 속도 항(Cowper–Symonds `cs_c`·`cs_p`, 계약 stage29-compression §17)의 재료 쪽 실행 연결(C1c, 화면·속도 고르기는 C3):

- 속도 항을 쓰지 않는 계획은 그대로다: C1b 흐름 A·B의 계획 해시가 C1c 앞과 같고, 단위 표·후보 행에 cs 키가 없다.
- 단위 표에는 기준값에 있거나, 어느 단계가 찾거나, 받는 프로젝트 확정값 파일에 있는 cs 키만 들어간다.
- "속도 항까지"의 압축 모양(테이프 고속 계약 §9.1의 바탕 단계 ①): 준정적 압축(σy·Etan) → 결과 확정 → 충격 압축 두 속도(2.5·5 m/s)
  에서 cs_c·cs_p를 찾아 합격·확정·발행하고, 발행 카드에 C·P가 실리며 다시 읽으면 같은 값이다.
- 확정값 없는 단계에서 속도 항을 찾는 함께 맞춤(C3b, `TestKind.rate_base` "joint")은 속도가 다른 곡선이 2개 이상일 때만 되고, 짝이
  없으면 그 키 탓으로 막는다. 한 속도 계획(C3b부터 충격 압축도 `rate_by_stage`)은 재료 표의 속도 값을 쓰지 않는다.

치수·재료 값은 교과서 예시값(알루미늄, C 6500 /s·p 4)이고 측정 데이터는 Mock 식으로 만든 가상 데이터다. 솔버는 Mock."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hardening import RATE_PAIR_MSG
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import KW_024, decode_cards, decoded_to_parameters
from tests.fixtures.approval_helpers import decision
from tests.fixtures.compression import (
    CASES, CYL, RECIPE, TRUTH, add_impact_dataset, add_measured_dataset, compression_registered, make_compression_project,
)
from tests.fixtures.make_project import submit_and_run
from tests.integration.test_compression_impact_run import (
    FLOW_A, FLOW_B, HIT, IMPACT, STATIC_STAGE, _isolated, _open, add_method_case, write_recipe,
)

# C1b 흐름 A·B의 계획 해시(C1c 앞 커밋 31c7918의 코드로 뜬 값). 메쉬 지문·합성 곡선의 부동소수 끝자리 때문에 Linux에서만 견준다
# (`test_compression_impact_run.test_quasi_static_plan_hash_is_unchanged`와 같은 까닭).
FLOW_A_HASH = "3e25fd3b84701ff0e91f3b91f4e9f81a254790435b935abf8d581b3f1155d93c"
FLOW_B_HASH = "4df553dc96b1c5545f47b6ad85a6dcca4bdcb269ec5de8a375fb1649fb57c6da"
RATE = {"al.cs_c": 6500.0, "al.cs_p": 4.0}
SLOW_HIT = "cyl_hit_slow"                        # 2.5 m/s 충격 케이스(같은 원기둥·같은 5 kg)


def rate_stage(keys: str = "al.cs_c, al.cs_p", lock_from: str | None = "compression_fit.compression",
               cases: str = f"{HIT}, {SLOW_HIT}", evaluations: int = 8) -> str:
    after = "" if lock_from is None else f"    lock_from: {lock_from}\n"
    return f"""  - id: impact_fit
    test: compression.impact@1
    cases: [{cases}]
{after}    material_keys: [{keys}]
    optimizer: {{id: lhs_search@1, max_evaluations: {evaluations}, batch_size: 4}}
    objective: compression_impact_v1
    gate: {{policy: stop, profile: compression_impact_qualification_v1}}
    outputs: {{lock: impact}}
"""


RATE_FLOW = STATIC_STAGE + rate_stage()


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


def _build(base: Path, *, rate: bool) -> Path:
    """C1b와 같은 프로젝트(세 시편 준정적 + 5 m/s 충격 `cyl_hit`). `rate`면 C1b 대신: 충격 데이터를 속도 항이 있는 참값으로 만들고
    2.5 m/s 케이스를 더하며, 기준값에 cs 처음 값(참값의 1.1배)과 탐색 범위(0.9 ~ 1.1배)를 넣는다(dynamic_e 없음 = static_e)."""
    with pytest.MonkeyPatch.context() as mp:
        _isolated(mp, base)
        fx, app = make_compression_project(base, datasets=False)
        e = _open(fx.root)
        truth = {**TRUTH, **RATE} if rate else TRUTH
        e.ps.update_baseline({k: 1.1 * v for k, v in truth.items()} if rate else
                             {**{k: 1.1 * v for k, v in TRUTH.items()}, "al.dynamic_e": 7.7e4})
        e.ps.set_search_bounds([(k, 0.9 * v, 1.1 * v) for k, v in truth.items()] +
                               ([] if rate else [("al.dynamic_e", 6.3e4, 7.7e4)]))
        for cid, (package_id, end_mm) in CASES.items():
            add_measured_dataset(app, cid, end_mm, package_id)
        hits = ((HIT, 5000.0), (SLOW_HIT, 2500.0)) if rate else ((HIT, 5000.0),)
        for cid, velocity in hits:
            add_method_case(e, cid)
            e.ps.set_case_test(cid, IMPACT)
            if rate:
                e.ps.set_case_loads([cid], velocity=velocity)
                add_impact_dataset(app, cid, truth=truth, velocity=velocity)     # type: ignore[arg-type]
            else:
                add_impact_dataset(app, cid)
        write_recipe(fx.root, FLOW_A)
    return fx.root


@pytest.fixture(scope="module")
def c1b(tmp_path_factory) -> Path:  # noqa: ANN001
    return _build(tmp_path_factory.mktemp("compression_rate_c1b"), rate=False)


@pytest.fixture(scope="module")
def rated(tmp_path_factory) -> Path:  # noqa: ANN001
    return _build(tmp_path_factory.mktemp("compression_rate_tpl"), rate=True)


@pytest.fixture()
def env(rated, tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    _isolated(monkeypatch, tmp_path)
    return _open(shutil.copytree(rated, tmp_path / "compression", ignore=shutil.ignore_patterns(".runtime")))


@pytest.fixture(scope="module")
def rate_run(rated, tmp_path_factory):  # noqa: ANN001, ANN201
    base = tmp_path_factory.mktemp("compression_rate_run")
    with pytest.MonkeyPatch.context() as mp:
        _isolated(mp, base)
        e = _open(shutil.copytree(rated, base / "compression", ignore=shutil.ignore_patterns(".runtime")))
        rid = submit_and_run(e.app, write_recipe(e.root, RATE_FLOW))
        e.app.approval_service.record(rid, decision(e.app, rid, "approved", e.fx.clock))
        manifest = e.app.publish_service.publish(rid, archive=False)
        return e, rid, e.root / "runs" / rid, manifest


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def units_of(e, stages: str) -> set[str]:  # noqa: ANN001
    plan, _profile, _warnings = e.runs.compile_plan(write_recipe(e.root, stages))
    return {k for k, _unit in plan.units}


def compile_error(e, stages: str) -> MatfitError:  # noqa: ANN001
    with pytest.raises(MatfitError) as err:
        e.runs.compile_plan(write_recipe(e.root, stages))
    return err.value


# ---------------------------------------------------------------- 속도 항을 쓰지 않는 계획은 그대로

@pytest.mark.skipif(sys.platform == "win32",
                    reason="메쉬 좌표(cos·sin)·합성 곡선의 부동소수 끝자리가 Windows numpy에서 달라 계획 해시가 다름")
def test_c1b_plan_hashes_are_unchanged(c1b, tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    monkeypatch.setattr("ap_pkg_matfit.application.recipe_compiler.APP_BUILD", "0.2.0")   # 해시를 잰 때의 버전
    e = _open(c1b)
    for stages, want in ((FLOW_A, FLOW_A_HASH), (FLOW_B, FLOW_B_HASH)):
        plan, _profile, _w = e.runs.compile_plan(write_recipe(e.root, stages))
        assert plan.plan_hash() == want


def test_without_rate_values_no_rate_key_appears(c1b, tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    e = _open(c1b)
    for stages in (FLOW_A, FLOW_B):
        assert not {k for k in units_of(e, stages) if k.endswith((".cs_c", ".cs_p"))}
    for role in ("static", "dynamic"):
        keys = [o.key for o in e.ps.fit_key_options(role, CYL)]
        assert "al.sigma_y" in keys and not [k for k in keys if k.endswith((".cs_c", ".cs_p"))]


# ---------------------------------------------------------------- 단위 표·후보 행·검사

def test_rate_keys_enter_the_unit_table_from_the_baseline_or_a_stage(env):
    assert {"al.cs_c", "al.cs_p"} <= units_of(env, FLOW_A)                 # 기준값에 있으면(찾지 않아도) 넣는다
    assert not {k for k in units_of(env, FLOW_B) if ".cs_" in k}           # 한 속도 카드는 재료 표의 속도 값을 쓰지 않는다(C3b)
    env.ps.update_baseline({}, clear=["al.cs_c", "al.cs_p"])
    assert not {k for k in units_of(env, FLOW_A) if ".cs_" in k}           # 없고 찾지 않으면 뺀다
    assert {"al.cs_c", "al.cs_p"} <= units_of(env, RATE_FLOW)              # 찾는 단계가 있으면 넣는다


def test_rate_rows_show_when_values_exist(env):
    rows = {o.key: o for o in env.ps.fit_key_options("dynamic", CYL)}       # 압축 시편 재료는 그 시편을 주면 나온다
    assert rows["al.cs_c"].enabled and rows["al.cs_p"].enabled and rows["al.cs_c"].role == "dynamic"
    assert rows["al.cs_c"].unit == "1/s" and rows["al.cs_c"].has_baseline
    static_rows = {o.key: o for o in env.ps.fit_key_options("static", CYL)}
    assert not static_rows["al.cs_c"].enabled and "동적 단계" in static_rows["al.cs_c"].reason


def test_rate_keys_need_a_lock_and_their_pair(env):
    err = compile_error(env, rate_stage(lock_from=None, cases=HIT))         # 확정값 없이 한 속도로 속도 항: 함께 맞춤은 2속도부터(C3b)
    assert any(i.message.startswith("al.cs_c, al.cs_p: 앞 단계 확정값 없이 속도 항을 찾으려면 속도가 다른 곡선이 2개 이상")
               for i in err.issues), err.issues
    env.ps.update_baseline({}, clear=["al.cs_p"])                          # 기준값에 C만: 속도 항을 쓰는 계획이면 그 키 탓
    err = compile_error(env, FLOW_A)
    assert any(i.path == "baseline.al.cs_c" and i.message == RATE_PAIR_MSG for i in err.issues), err.issues
    env.ps.update_baseline({}, clear=["al.cs_c"])                          # 기준값에 없고 C만 찾음: 찾는 키 탓
    err = compile_error(env, STATIC_STAGE + rate_stage(keys="al.cs_c"))
    assert any(i.path.endswith("material_keys") and i.message.startswith("al.cs_c: " + RATE_PAIR_MSG)
               for i in err.issues), err.issues


def test_a_project_lock_with_rate_keys_brings_their_units(rate_run, env):
    """프로젝트 확정값 파일(앞 실행의 충격 단계 확정값 = cs_c·cs_p)을 받는 계획: 기준값에서 cs를 지워도 단위 표에 cs가 있어 확정값
    검사(단위 일치)를 통과한다."""
    _e, _rid, run, _manifest = rate_run
    lock = env.root / "locks" / "rate.json"
    lock.parent.mkdir(exist_ok=True)
    shutil.copy(run / "results" / "stage2" / "locked_material.json", lock)
    sha = hashlib.sha256(lock.read_bytes()).hexdigest()
    env.ps.update_baseline({}, clear=["al.cs_c", "al.cs_p"])
    assert not {k for k in env.ps.load().baseline.as_dict() if ".cs_" in k}
    stage = rate_stage(keys="al.dynamic_e", lock_from=f"project:locks/rate.json#sha256={sha}", cases=HIT)
    env.ps.set_search_bounds([*((k, 0.9 * v, 1.1 * v) for k, v in TRUTH.items()), ("al.dynamic_e", 6.3e4, 7.7e4)])
    env.ps.update_baseline({"al.dynamic_e": 7.0e4})
    assert {"al.cs_c", "al.cs_p"} <= units_of(env, stage)


# ---------------------------------------------------------------- 속도 항까지(바탕 = 준정적 압축)

def test_static_base_then_two_impact_speeds_find_c_and_p(rate_run):
    e, rid, run, manifest = rate_run
    assert e.runs.status(rid).status == RunStatus.SUCCEEDED and manifest.status_label == "approved"
    for stage in ("stage1", "stage2"):
        assert read(run / "results" / stage / "gate.json")["outcome"] == "passed", stage
    locked = dict(read(run / "results" / "stage2" / "locked_material.json")["values"]["values"])
    assert set(locked) == {"al.cs_c", "al.cs_p"}
    assert {"al.cs_c", "al.cs_p"} <= {k for k, _u in read(run / "snapshot" / "plan.json")["plan"]["units"]}
    payload = read(next((run / "jobs").glob(f"impact_fit.*{SLOW_HIT}/attempt-*/deck.json")))
    fields = {m["material"]: dict(m["fields"]) for m in payload["material"]["materials"]}["al"]
    assert 0.9 * 6500.0 <= fields["c"] <= 1.1 * 6500.0 and 0.9 * 4.0 <= fields["p"] <= 1.1 * 4.0
    assert payload["compression"]["load"]["velocity_mm_s"] == 2500.0
    static_payload = read(next((run / "jobs").glob("compression_fit.*/attempt-*/deck.json")))
    assert all("c" not in m["fields"] for m in static_payload["material"]["materials"])      # 준정적 단계는 속도 항 없음


def test_published_card_carries_c_and_p_and_reads_back(rate_run):
    _e, _rid, run, _manifest = rate_run
    text = (run / "publish" / "material.k").read_text(encoding="utf-8")
    locked = dict(read(run / "results" / "stage2" / "locked_material.json")["values"]["values"])
    cards = decode_cards(text)
    mat = next(c for c in cards if c.keyword == KW_024)
    d = dict(mat.values)
    assert d["c"] == pytest.approx(locked["al.cs_c"], rel=1e-4) and d["p"] == pytest.approx(locked["al.cs_p"], rel=1e-4)
    back = decoded_to_parameters(cards, {mat.mid: "al"}).as_dict()
    assert back["al.cs_c"] == pytest.approx(locked["al.cs_c"], rel=1e-4)
    assert back["al.cs_p"] == pytest.approx(locked["al.cs_p"], rel=1e-4)


# ---------------------------------------------------------------- 확인 덱(LS-DYNA로 돌려 볼 것 ⑮)

def _load_tool():  # noqa: ANN202
    import importlib.util

    script = Path(__file__).resolve().parents[2] / "tools" / "compression_decks.py"
    spec = importlib.util.spec_from_file_location("compression_decks_rate", script)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                # dataclass가 모듈을 찾는다
    spec.loader.exec_module(mod)
    return mod


def test_check_tool_writes_a_rate_deck(tmp_path):
    """`deck --impact --rate C P`: 재료 카드 둘째 줄에 C·P, 기대값(Mock)은 속도 항을 넣은 최대 하중. 준정적 덱에는 쓰지 않는다."""
    tool = _load_tool()
    args = ["deck", "--shape", "cylinder", "--height", "10", "--diameter", "10", "--impact", "--mass", "0.005"]
    assert tool.main([*args, "--out", str(tmp_path / "plain")]) == 0
    assert tool.main([*args, "--out", str(tmp_path / "rate"), "--rate", "6500", "4"]) == 0
    card = (tmp_path / "rate" / "cylinder_impact_rate" / "material.k").read_text(encoding="utf-8")
    assert "    6500.0       4.0         0         0       0.0" in card.splitlines()
    plain = (tmp_path / "plain" / "cylinder_impact" / "material.k").read_text(encoding="utf-8")
    assert "       0.0       0.0         0         0       0.0" in plain.splitlines()
    peak = {}
    for name, folder in (("plain", "cylinder_impact"), ("rate", "cylinder_impact_rate")):
        text = (tmp_path / name / "check.json").read_text(encoding="utf-8")
        case = next(c for c in json.loads(text)["cases"] if c["name"] == folder)
        peak[name] = case["expected"]["peak_force_n"]
    assert peak["rate"] / peak["plain"] == pytest.approx(1.13, abs=0.03)
    assert tool.main(["deck", "--shape", "cylinder", "--height", "10", "--diameter", "10", "--rate", "6500", "4",
                      "--out", str(tmp_path / "bad")]) == 2
