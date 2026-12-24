"""충격 압축의 솔버 연결(계약 stage29-compression §16.5·§16.6·§16.9·§16.12): LS-DYNA 덱 작성(확인 도구 충격 덱과 바이트까지 같음,
준정적과 model.k 나눠 쓰기), 결과 판독(binout·ASCII의 F–t·F–δ, 조기 종료, GPU `c2_fz`·`rb3_dz`), 펄스 잘림 표시와 시작점 맞춤,
Mock 1자유도(F–t 1,001점, 질량·속도가 크면 최대 하중↑), 평가 실행기, 확인 도구의 결과 비교, 준정적 Mock payload 불변(C1 기준값).

시험 종류와 확정본 없이 `Geometry(compression=…)`를 직접 만들어 부른다. LS-DYNA 결과는 Mock 1자유도 곡선으로 만든 합성이다.
치수·재료 값은 교과서 예시값(알루미늄), 충격은 5 kg·5 m/s(계약 §16.2)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.evaluations import BuiltModel, EvalRequest, EvaluationRunner
from ap_pkg_matfit.application.ports import ExecutionProfile, JobSpec, JobState, RawResultRef
from ap_pkg_matfit.domain.compression_case import impact_history, laws_of, load_of
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionSpecimen
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, FailureRule, impact_features
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.objectives import evaluate as evaluate_curves
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.specimens import ObservationSet
from ap_pkg_matfit.domain.tests import MetricProfile
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.gpu_output import DISP_MISSING_FLAG, GpuResultReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.provider import LsDynaProvider
from ap_pkg_matfit.infrastructure.solvers.mock import MockSolverProvider, mock_response, payload_curves
from tests.fixtures.compression import (
    IMPACT_LOAD, TRIGGER_S, TRUTH, compression_case, compression_registered, compression_state, measured_impact,
    write_results,
)
from tests.fixtures.compression_c1 import assert_same, c1_reference
from tests.fixtures.legacy_bend import rounded_mesh_digest

V0, MASS, END = IMPACT_LOAD["velocity"], IMPACT_LOAD["mass"], IMPACT_LOAD["end_time"]
TRUE = compression_state(**{k.partition(".")[2]: v for k, v in TRUTH.items()})            # 가상 측정값을 만든 재료


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


def _load_tool():
    script = Path(__file__).resolve().parents[2] / "tools" / "compression_decks.py"
    spec = importlib.util.spec_from_file_location("compression_decks_impact", script)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                # dataclass가 모듈을 찾는다
    spec.loader.exec_module(mod)
    return mod


class Clock:
    def now_utc(self) -> str:
        return "2026-12-24T00:00:00Z"


def dyna(files):  # noqa: ANN001, ANN201
    return LsDynaProvider(files, Clock()).components(ExecutionProfile("p", "lsdyna@1", solver_command=("ls-dyna",)))


def mock(files):  # noqa: ANN001, ANN201
    return MockSolverProvider(files, None, Clock()).components(ExecutionProfile("p", "mock@1", executor="in_process"))


@pytest.fixture
def files(tmp_path):  # noqa: ANN001, ANN201
    return LocalProjectFiles(tmp_path)


def hit(**kw):  # noqa: ANN003, ANN201
    """충격 케이스(원기둥, 기본 5 kg·5 m/s·1.5 ms)."""
    return compression_case(impact=True, **{"velocity": V0, "mass": MASS, "end_time": END, **kw})


def history(case):  # noqa: ANN001, ANN201
    """이 케이스의 Mock 1자유도 이력(종료 시간까지)."""
    asm, load = case.geometry.compression, case.setup.load
    law = laws_of(asm, {m.material: dict(m.fields) for m in case.material.materials})
    plan = load_of(load.velocity_mm_s, load.end_time_s, load.impactor_mass_t, load.dt2ms_s, load.kind)
    return impact_history(asm, law, plan, load.end_time_s)


def sampled(case, n: int = 301):  # noqa: ANN001, ANN201
    """(시각, 하중, 내려온 거리, 이력)을 등간격 `n`점으로."""
    h = history(case)
    t = np.linspace(0.0, case.setup.load.end_time_s, n)
    return t, np.interp(t, h.time, h.force), np.interp(t, h.time, h.delta), h


# ---------------------------------------------------------------- 덱

def test_deck_is_the_check_tool_impact_deck(files):
    """화면에서 만든 충격 덱이 먼저 LS-DYNA로 돌려 볼 확인 덱(예시 cylinder_impact)과 바이트까지 같다."""
    tool = _load_tool()
    example = tool.EXAMPLES[3]
    assert example.impact_end_s == END and (example.velocity, example.mass_t) == (V0, MASS)
    body, texts, issues = tool._case(example)
    assert [i for i in issues if i.severity == "error"] == []
    case = hit(state=compression_state(**tool.VALUES))
    deck = dyna(files).deck_builder.build(case, case.setup.output_request, WorkspaceRef("deck"))
    for name in ("main.k", "model.k", "material.k"):
        assert files.read_bytes(f"deck/{name}") == texts[name].encode("utf-8"), name
    assert to_jsonable(deck.output_mapping) == body["mapping"]
    meta = files.read_json("deck/deck_meta.json")
    assert (meta["end_time_s"], meta["test_id"]) == (END, "compression.impact@1")
    assert meta["compression"] == body["meta"]["compression"] and meta["compression"]["load"]["kind"] == "initial_velocity"
    assert body["expected"]["peak_force_n"] > 0 and 0 < body["expected"]["contact_time_s"] < END


def test_impact_and_quasi_static_share_one_model_file(files):
    """같은 시편·지그·위 평판 질량이면 준정적과 충격 케이스가 실행 폴더의 model.k 하나를 나눠 쓴다(위 평판 운동은 main.k에만)."""
    build = dyna(files).deck_builder.build
    cases = [compression_case(mass=MASS), hit(), hit(mass=2 * MASS)]
    decks = [build(c, c.setup.output_request, WorkspaceRef(f"runs/r1/jobs/s1.c000{i}.cyl_1/attempt-0001"))
             for i, c in enumerate(cases)]
    paths = [d.includes[0].path for d in decks]
    assert paths[0] == paths[1] != paths[2]
    mains = [files.read_bytes(d.main.path).decode("ascii") for d in decks]
    assert "*INITIAL_VELOCITY_RIGID_BODY" not in mains[0] and "*BOUNDARY_PRESCRIBED_MOTION_RIGID" not in mains[1]


# ---------------------------------------------------------------- LS-DYNA 결과 판독

@pytest.fixture(scope="module")
def built(tmp_path_factory):  # noqa: ANN001, ANN201
    """(케이스, 덱, 덱 폴더의 deck_meta.json 글): 가상 측정값의 재료로 친 충격."""
    files = LocalProjectFiles(tmp_path_factory.mktemp("impact_decks"))
    case = hit(state=TRUE)
    deck = dyna(files).deck_builder.build(case, case.setup.output_request, WorkspaceRef("hit"))
    return case, deck, files.read_bytes("hit/deck_meta.json")


def results(files, built, **kw):  # noqa: ANN001, ANN003, ANN201
    case, deck, meta = built
    t, f, d, _h = sampled(case)
    files.write_bytes_atomic("job/deck_meta.json", meta, "meta")
    write_results(files, "job", case, deck, d, f, time=t, **kw)
    return dyna(files).reader.read(RawResultRef(case.job_id, WorkspaceRef("job"), ()), deck.output_mapping), (t, f, d)


@pytest.mark.parametrize("text", [False, True])
def test_results_are_read_as_force_time_and_force_travel(files, built, text):
    """아래 평판 반력이 하중(+), 시간이 가로축. 하중–변위는 위 평판이 내려온 구간만(되튀는 구간은 판독기가 뺀다)."""
    result, (t, f, d) = results(files, built, text=text)
    ft = result.curve("force_time")
    assert ft.x_kind == AxisKind.TIME and np.allclose(ft.x, t, rtol=1e-4) and np.allclose(ft.y, f, rtol=1e-4, atol=1e-3)
    fd = result.curve("force_displacement")
    assert np.all(np.diff(fd.x) > 0) and fd.x[-1] == pytest.approx(d.max(), rel=1e-4)
    assert fd.y.max() == pytest.approx(f.max(), rel=1e-3)
    assert (result.termination, result.quality_flags, result.case_id) == ("normal", (), "cyl_1")


def test_a_run_that_stopped_is_marked(files, built):
    result, _ = results(files, built, records=30)
    assert (result.termination, result.quality_flags) == ("error", ("early_termination",))


def gpu_job(files, t, f, d, rigid: bool = True):  # noqa: ANN001, ANN201
    """GPU Dyna 이력(`gpu_hist.csv`): 접촉 i의 슬레이브 쪽 합력 `c<i>_f*`(시편 master 쪽 = −c<i>), 위 평판 강체 `rb3_d*`."""
    head = ["time_s", "c1_fx", "c1_fy", "c1_fz", "c2_fx", "c2_fy", "c2_fz"] + (["rb3_dx", "rb3_dy", "rb3_dz"] if rigid else [])
    rows = [",".join(head)] + [",".join(f"{v:.10g}" for v in (ti, 0, 0, fi, 0, 0, -fi, *((0, 0, -di) if rigid else ())))
                               for ti, fi, di in zip(t, f, d)]
    files.write_bytes_atomic("gpu/gpu_hist.csv", ("\n".join(rows) + "\n").encode("ascii"), "test_result")
    files.write_bytes_atomic("gpu/deck_meta.json", b'{"end_time_s": %r}' % float(t[-1]), "meta")
    return GpuResultReader(files), RawResultRef("r1.s1.c0001.cyl_1", WorkspaceRef("gpu"), ())


def test_gpu_results_are_read_from_contact_and_rigid_body_columns(files, built):
    """GPU는 nodout이 없다: 하중 = `c2_fz`(아래 평판 접촉, 부호 뒤집음), 내려온 거리 = 위 평판 강체 `rb3_dz`."""
    case, deck, _meta = built
    t, f, d, _h = sampled(case)
    reader, raw = gpu_job(files, t, f, d)
    result = reader.read(raw, deck.output_mapping)
    assert np.allclose(result.curve("force_time").y, f, rtol=1e-8, atol=1e-6) and result.quality_flags == ()
    assert result.curve("force_displacement").x[-1] == pytest.approx(d.max(), rel=1e-8)
    reader, raw = gpu_job(files, t, f, d, rigid=False)                      # 강체 열이 없는 예전 출력: 하중–시간만
    result = reader.read(raw, deck.output_mapping)
    assert result.curve("force_displacement") is None and result.quality_flags == (DISP_MISSING_FLAG,)
    assert np.allclose(result.curve("force_time").y, f, rtol=1e-8, atol=1e-6)


# ---------------------------------------------------------------- 평가: 시작점 맞춤·펄스 잘림

def observed() -> ObservationSet:
    t, force = measured_impact()                          # 트리거 50 μs 뒤에 닿은 가상 측정
    target = CurveSeries(t, force, AxisKind.TIME, AxisKind.FORCE, "s", "N", source_sha256=None, synthetic=True)
    return ObservationSet("ds", "cyl_1", "fit", target, None, (), None, None, "mean")


@pytest.fixture(scope="module")
def objective(tmp_path_factory):  # noqa: ANN001, ANN201
    return FileProfileCatalog(tmp_path_factory.mktemp("cat"), machine_optional=True).objective("compression_impact_v1")


def test_simulation_is_aligned_to_the_measured_onset(files, built, objective):
    result, _ = results(files, built)
    ev = evaluate_curves(observed(), result, objective)
    assert ev.status == "evaluated" and ev.notes == ()
    assert ev.time_shift_s == pytest.approx(-TRIGGER_S, abs=2e-6)
    errors = {m.name: m.rel_error_pct for m in ev.metrics}
    assert all(errors[n] < 2.0 for n in ("peak_force", "contact_time", "impulse")), errors


def test_a_cut_pulse_is_flagged(files, built, objective):
    """종료 시간(0.4 ms)이 접촉(약 0.85 ms)보다 짧으면 지표가 하한값이라 평가가 `sim_pulse_incomplete`를 단다."""
    short = hit(state=TRUE, end_time=4.0e-4)
    deck = dyna(files).deck_builder.build(short, short.setup.output_request, WorkspaceRef("short"))
    result, (t, f, _d) = results(files, (short, deck, files.read_bytes("short/deck_meta.json")))
    assert result.termination == "normal" and f[-1] > 0.5 * f.max()
    assert "sim_pulse_incomplete" in evaluate_curves(observed(), result, objective).notes


# ---------------------------------------------------------------- Mock

def run_mock(files, case, workdir: str = "w"):  # noqa: ANN001, ANN201
    comps = mock(files)
    deck = comps.deck_builder.build(case, case.setup.output_request, WorkspaceRef(workdir))
    handle = comps.executor.submit(JobSpec(case.job_id, WorkspaceRef(workdir), deck, 1, "", 60.0, "x"))
    assert comps.executor.poll(handle).state == JobState.FINISHED
    return comps.reader.read(RawResultRef(case.job_id, WorkspaceRef(workdir), ()), deck.output_mapping)


def test_mock_answers_with_the_one_degree_of_freedom_curve(files):
    case = hit()
    got = run_mock(files, case)
    t, f, d, h = sampled(case, 1001)
    ft = got.curve("force_time")
    assert np.array_equal(ft.x, t) and np.array_equal(ft.y, f) and got.quality_flags == ()
    fd = got.curve("force_displacement")
    assert fd.x[-1] == pytest.approx(d.max()) and np.all(np.diff(fd.x) >= 0)
    contact = impact_features(ft).contact_time
    assert contact == pytest.approx(h.separated_s, rel=0.05) and 2e-4 < contact < END       # 1 ms 안팎(5 kg·지름 10 mm 알루미늄)
    direct = payload_curves(mock_response(case))["force_time"]                               # 시험 데이터로 쓰는 곡선
    assert np.array_equal(direct.y, ft.y)
    payload = files.read_json("w/deck.json")["compression"]
    assert payload["samples"] == 1001 and payload["load"]["kind"] == "initial_velocity" and payload["load"]["mass_t"] == MASS


def test_heavier_or_faster_platen_hits_harder(files):
    peaks = {}
    for i, (name, kw) in enumerate((("base", {}), ("mass", {"mass": 2 * MASS}), ("speed", {"velocity": 1.5 * V0}))):
        peaks[name] = float(run_mock(files, hit(**kw), f"w{i}").curve("force_time").y.max())
    assert peaks["mass"] > peaks["base"] and peaks["speed"] > peaks["base"]


def test_quasi_static_mock_payload_matches_c1(files):
    """준정적 Mock payload(deck.json)가 C1 코드로 만든 기준값과 같다: 구조·키·글·정수는 그대로, 실수는 상대 1e-9
    (`tests/fixtures/compression_c1.py`). `mesh_fingerprint`는 절점 좌표(cos·sin) 바이트의 sha256이라 OS·numpy 판마다
    갈리므로, 케이스 메쉬의 지문인지와 그 메쉬가 C1과 같은지(좌표 1e-9 mm 반올림 + 정수 배열·세트 지문)로 나눠 본다."""
    cases = (compression_case(), compression_case(CompressionSpecimen("frustum", 10.0, 10.0, 8.0, material="al"),
                                                  CompressionJig(friction_static=0.2), velocity=50.0, mass=1e-3, dt2ms=-1e-7))
    want = c1_reference()["mock_payloads"]
    assert len(want) == len(cases)
    comps = mock(files)
    for i, (case, ref) in enumerate(zip(cases, want)):
        comps.deck_builder.build(case, case.setup.output_request, WorkspaceRef(f"w{i}"))
        got = files.read_json(f"w{i}/deck.json")
        assert "kind" not in got["compression"]["load"]
        assert got.pop("mesh_fingerprint") == case.mesh.fingerprint()
        assert rounded_mesh_digest(case.mesh) == ref["mesh_rounded"]
        assert_same(got, {k: v for k, v in ref["deck_json"].items() if k != "mesh_fingerprint"}, f"mock_payloads[{i}]")


def test_runner_finishes_an_impact_case_and_fails_a_too_soft_one(files):
    """평가 실행기: Mock 충격 케이스는 끝나고, 높이의 70 %를 넘게 눌리는 무른 후보는 계산 실패(나쁜 후보)다."""
    def evaluate(case):  # noqa: ANN001, ANN202
        profile = MetricProfile(case.setup.test_id, "force_time", ("force_time",), ("peak_force",), FailureRule())
        model = BuiltModel("m-1", case.case, case.setup, case.geometry, case.mesh, profile, "fp")
        req = EvalRequest(case.job_id, model, case.material, case.card_context, WorkspaceRef(f"runs/r1/jobs/{case.job_id}"))
        runner = EvaluationRunner(mock(files), ExecutionProfile("p", "mock@1", poll_interval_s=0.0), files, Clock(),
                                  lambda _s: None)
        return runner.run([req])[0]

    good = evaluate(hit())
    assert good.status == "finished" and good.result.curve("force_time").y.max() > 0
    soft = evaluate(hit(state=compression_state(sigma_y=20.0, etan=50.0), end_time=3.0e-3, job_id="r1.s1.c0002.cyl_1"))
    assert (soft.status, soft.error_code) == ("failed", ErrorCode.NUMERICAL_FAILURE)


# ---------------------------------------------------------------- 확인 도구의 결과 비교

def test_check_tool_compares_impact_results(tmp_path):
    """확인 도구 `compare`: 최대 하중·접촉 시간이 Mock과 같고 에너지가 맞는 결과는 통과, 위·아래 접촉 하중이 다르면 확인 필요."""
    tool = _load_tool()
    example = tool.EXAMPLES[3]
    folder = tmp_path / "decks"
    tool.write_decks(folder, (example,))
    files = LocalProjectFiles(folder)
    case = hit(state=compression_state(**tool.VALUES))
    deck = dyna(LocalProjectFiles(tmp_path / "builder")).deck_builder.build(case, case.setup.output_request, WorkspaceRef("d"))
    t, f, d, h = sampled(case)
    v = np.gradient(h.delta, h.time)
    internal = np.concatenate(([0.0], np.cumsum(0.5 * (h.force[1:] + h.force[:-1]) * np.diff(h.delta))))
    energies = tuple(np.interp(t, h.time, e) for e in (0.5 * MASS * v ** 2, internal, 0.002 * internal))

    def compare(**kw):  # noqa: ANN003, ANN202
        write_results(files, example.name, case, deck, d, f, time=t, energies=energies, **kw)    # type: ignore[arg-type]
        return tool.compare(folder)

    ok, lines = compare()
    assert ok, lines
    ok, lines = compare(top_scale=1.1)
    assert not ok and "위·아래 접촉 최대 하중 차이가 10.0%입니다" in lines[1], lines
