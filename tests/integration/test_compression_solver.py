"""압축 시험의 솔버 연결(계약 stage29-compression §6·D15): LS-DYNA 덱 작성(확인 도구 덱과 바이트까지 같음, model.k 나눠 쓰기,
GPU), 결과 판독(binout·ASCII, 조기 종료), Mock, 평가 실행기까지.

시험 종류와 확정본 없이 `Geometry(compression=…)`를 직접 만들어 부른다. LS-DYNA 결과는 Mock 해석식 곡선으로 만든 합성이다.
치수·재료 값은 교과서 예시값(알루미늄)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.evaluations import BuiltModel, EvalRequest, EvaluationRunner
from ap_pkg_matfit.application.ports import (
    ExecutionProfile, JobHandle, JobSpec, JobState, JobStatus, RawResultRef, SolverComponents,
)
from ap_pkg_matfit.domain.compression_case import curve_of, laws_of, load_of
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionMeshSpec
from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.tests import MetricProfile
from ap_pkg_matfit.infrastructure.execution.remote_gateway import flatten_deck
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.chit_deck import STEEL
from ap_pkg_matfit.infrastructure.solvers.lsdyna.provider import LsDynaProvider
from ap_pkg_matfit.infrastructure.solvers.mock import MockSolverProvider, mock_response, payload_curves
from tests.fixtures.compression import compression_case, compression_registered, compression_state, write_results
from tests.fixtures.lsdyna_cases import small_case

WORKDIR = WorkspaceRef("runs/r1/jobs/s1.c0001.cyl_1/attempt-0001")


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


def _load_tool():
    script = Path(__file__).resolve().parents[2] / "tools" / "compression_decks.py"
    spec = importlib.util.spec_from_file_location("compression_decks_reference", script)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                # dataclass가 모듈을 찾는다
    spec.loader.exec_module(mod)
    return mod


class Clock:
    def now_utc(self) -> str:
        return "2026-12-24T00:00:00Z"


def dyna(files, mode="smp"):  # noqa: ANN001, ANN201
    return LsDynaProvider(files, Clock()).components(ExecutionProfile("p", "lsdyna@1", solver_command=("ls-dyna",), solver_mode=mode))


def mock(files):  # noqa: ANN001, ANN201
    return MockSolverProvider(files, None, Clock()).components(ExecutionProfile("p", "mock@1", executor="in_process"))


@pytest.fixture
def files(tmp_path):  # noqa: ANN001, ANN201
    return LocalProjectFiles(tmp_path)


def calculator(case):  # noqa: ANN001, ANN201
    """이 케이스의 Mock 해석식 하중–변위(변위 mm, 하중 N)."""
    asm, load = case.geometry.compression, case.setup.load
    law = laws_of(asm, {m.material: dict(m.fields) for m in case.material.materials})
    return curve_of(asm, law, load_of(load.velocity_mm_s, load.end_time_s, load.impactor_mass_t, load.dt2ms_s))


def failure(call):  # noqa: ANN001, ANN201
    with pytest.raises(MatfitError) as e:
        call()
    return e.value


# ---------------------------------------------------------------- 덱

@pytest.mark.parametrize("index", [0, 1, 2])
def test_deck_is_the_check_tool_deck(files, index):
    """화면에서 만든 덱이 먼저 LS-DYNA로 돌려 볼 확인 덱과 바이트까지 같다(원기둥, 위 평판 질량을 넣은 직육면체, 마찰 0.2 원뿔대)."""
    tool = _load_tool()
    example = tool.EXAMPLES[index]
    body, texts, _issues = tool._case(example)
    case = compression_case(example.specimen, example.jig, velocity=example.velocity, end_mm=example.end_mm,
                            mass=example.mass_t, state=compression_state(**tool.VALUES))
    deck = dyna(files).deck_builder.build(case, case.setup.output_request, WorkspaceRef("deck"))
    for name in ("main.k", "model.k", "material.k"):
        assert files.read_bytes(f"deck/{name}") == texts[name].encode("utf-8"), name
    assert to_jsonable(deck.output_mapping) == body["mapping"]
    meta = files.read_json("deck/deck_meta.json")
    assert meta["end_time_s"] == body["load"]["end_time_s"] and meta["test_id"] == "compression.static@1"
    assert meta["compression"] == body["meta"]["compression"]
    assert meta["compression"]["platen_top_density"] == (
        STEEL[0] if example.mass_t is None else pytest.approx(example.mass_t / meta["compression"]["platen_volume_mm3"]))


def test_same_specimen_shares_one_model_file(files, monkeypatch):
    """속도·종료 시간·시간 간격이 달라도 시편·지그·위 평판 질량이 같으면 실행 폴더의 model.k 하나를 나눠 쓴다.
    질량(위 평판 밀도)·마찰·요소 크기는 model.k에 들어 따로 쓴다."""
    written, real = [], LocalProjectFiles.write_bytes_atomic

    def write(self, rel, data, kind):  # noqa: ANN001, ANN202
        written.append(rel)
        return real(self, rel, data, kind)

    monkeypatch.setattr(LocalProjectFiles, "write_bytes_atomic", write)
    build = dyna(files).deck_builder.build
    cases = [compression_case(), compression_case(velocity=50.0), compression_case(end_mm=0.8, dt2ms=-2e-7),
             compression_case(mass=1.0e-3), compression_case(jig=CompressionJig(friction_static=0.2)),
             compression_case(jig=CompressionJig(mesh=CompressionMeshSpec(1.0)))]
    decks = [build(c, c.setup.output_request, WorkspaceRef(f"runs/r1/jobs/s1.c000{i}.cyl_1/attempt-0001"))
             for i, c in enumerate(cases)]
    models = [d.includes[0] for d in decks]
    assert len({m.path for m in models[:3]}) == 1 and len({m.path for m in models[2:]}) == 4
    assert sum(rel.endswith("/model.k") for rel in written) == 4 and len({d.fingerprint for d in decks}) == 6
    for i, (d, m) in enumerate(zip(decks, models)):
        folder = f"runs/r1/jobs/s1.c000{i}.cyl_1/attempt-0001"
        name = "../../../" + m.path.removeprefix("runs/r1/")
        main = files.read_bytes(d.main.path).decode("ascii")
        assert main.endswith(f"*INCLUDE\n{name}\n*INCLUDE\nmaterial.k\n*END\n")
        meta = files.read_json(f"{folder}/deck_meta.json")
        assert (meta["model"], meta["model_sha256"]) == (name, m.sha256)
        whole = flatten_deck(files, d.main.path).decode("utf-8")                # 원격 실행은 한 파일로 합쳐 보낸다
        assert "\n*INCLUDE" not in whole and all(kw in whole for kw in (
            "*NODE\n", "*MAT_RIGID", "*MAT_PIECEWISE_LINEAR_PLASTICITY", "*BOUNDARY_PRESCRIBED_MOTION_RIGID"))
    timestep = files.read_bytes(decks[2].main.path).decode("ascii").split("*CONTROL_TIMESTEP")[1].splitlines()[2]
    assert float(timestep[40:50]) == -2e-7


def test_gpu_dyna_writes_the_deck(files):
    """GPU로 푼 압축 결과는 확인 전이라 계획 점검에서 알리지만, 덱 작성은 막지 않는다."""
    case = compression_case()
    deck = dyna(files, "gpu").deck_builder.build(case, case.setup.output_request, WORKDIR)
    assert files.read_bytes(deck.main.path).decode("ascii").startswith("*KEYWORD")


@pytest.mark.parametrize("solver", [dyna, mock])
def test_impossible_material_values_are_a_failed_candidate(files, solver):
    """접선계수가 탄성계수보다 크면 재료 법칙이 서지 않는다: 덱을 쓰기 전에 계산 실패로 돌려준다."""
    good = compression_case()
    assert solver(files).deck_builder.build(good, good.setup.output_request, WORKDIR)
    bad = compression_case(state=compression_state(etan=8.0e4))
    e = failure(lambda: solver(files).deck_builder.build(bad, bad.setup.output_request, WorkspaceRef("bad")))
    assert e.code is ErrorCode.NUMERICAL_FAILURE
    assert not (files.root / "bad").exists()


def test_package_decks_are_untouched(files):
    """PKG 덱의 파일과 메타에는 압축 칸이 생기지 않는다(글의 바이트는 기존 golden 시험이 고정한다)."""
    case = small_case()
    dyna(files).deck_builder.build(case, case.setup.output_request, WorkspaceRef("d"))
    assert set(files.read_json("d/deck_meta.json")) == {
        "end_time_s", "model", "model_sha256", "material_sha256", "encoder_version", "test_id", "impactor", "static_check"}
    mock(files).deck_builder.build(case, case.setup.output_request, WorkspaceRef("m"))
    assert "compression" not in files.read_json("m/deck.json")


# ---------------------------------------------------------------- 결과 판독

@pytest.fixture(scope="module")
def built(tmp_path_factory):  # noqa: ANN001, ANN201
    """(케이스, 덱, 덱 폴더의 deck_meta.json 글, 해석식 곡선)."""
    files = LocalProjectFiles(tmp_path_factory.mktemp("decks"))
    case = compression_case()
    deck = dyna(files).deck_builder.build(case, case.setup.output_request, WorkspaceRef("cyl"))
    return case, deck, files.read_bytes("cyl/deck_meta.json"), calculator(case)


def results(files, built, **kw):  # noqa: ANN001, ANN003, ANN201
    case, deck, meta, (delta, force) = built
    files.write_bytes_atomic("job/deck_meta.json", meta, "meta")
    write_results(files, "job", case, deck, delta, force, **kw)
    return dyna(files).reader.read(RawResultRef(case.job_id, WorkspaceRef("job"), ()), deck.output_mapping)


@pytest.mark.parametrize("text", [False, True])
def test_results_are_read_as_force_and_platen_travel(files, built, text):
    """아래 평판 반력(시편 쪽)이 하중, 위 평판이 내려온 거리가 변위다: 둘 다 양수로 읽힌다."""
    result = results(files, built, text=text)
    curve = result.curve("force_displacement")
    delta, force = built[3]
    assert np.allclose(curve.x, delta, rtol=1e-4, atol=1e-9) and np.allclose(curve.y, force, rtol=1e-4)
    assert (result.termination, result.quality_flags, result.case_id) == ("normal", (), "cyl_1")
    assert curve.y.max() > 0 and curve.x[-1] == pytest.approx(0.5, rel=1e-4)


def test_a_run_that_stopped_is_marked(files, built):
    result = results(files, built, records=30)
    assert (result.termination, result.quality_flags) == ("error", ("early_termination",))


# ---------------------------------------------------------------- Mock

def test_mock_answers_with_the_calculator(files):
    case = compression_case(mass=1.0e-3)
    comps, (delta, force) = mock(files), calculator(case)
    deck = comps.deck_builder.build(case, case.setup.output_request, WORKDIR)
    handle = comps.executor.submit(JobSpec(case.job_id, WORKDIR, deck, 1, "", 60.0, "x"))
    assert comps.executor.poll(handle).state == JobState.FINISHED
    got = comps.reader.read(RawResultRef(case.job_id, WORKDIR, ()), deck.output_mapping)
    curve = got.curve("force_displacement")
    assert np.allclose(curve.y, force) and np.allclose(curve.x, delta) and got.quality_flags == ()
    direct = payload_curves(mock_response(case))["force_displacement"]                    # 시험 데이터로 쓰는 곡선
    assert np.array_equal(direct.y, curve.y) and np.array_equal(direct.x, curve.x)
    payload = files.read_json(f"{WORKDIR.path}/deck.json")
    assert set(payload["compression"]) == {"assembly", "load", "samples"}
    assert payload["compression"]["load"]["mass_t"] == 1.0e-3
    assert payload["compression"]["assembly"]["specimen"]["shape"] == "cylinder"


# ---------------------------------------------------------------- 평가 실행기

class WritesResults:
    """제출하면 합성 결과를 바로 쓰는 실행기."""

    def __init__(self, files, case, **kw):  # noqa: ANN001, ANN003
        self.files, self.case, self.kw = files, case, kw

    def submit(self, spec):  # noqa: ANN001, ANN201
        delta, force = calculator(self.case)
        write_results(self.files, spec.workdir.path, self.case, spec.deck, delta, force, **self.kw)
        return JobHandle(spec.job_id, None, "")

    def poll(self, handle):  # noqa: ANN001, ANN201
        return JobStatus(JobState.FINISHED, 0)

    def cancel(self, handle):  # noqa: ANN001
        pass


def evaluate(files, comps, case):  # noqa: ANN001, ANN201
    profile = MetricProfile(case.setup.test_id, "force_displacement", ("force_displacement",), ("max_load",), FailureRule())
    model = BuiltModel("m-1", case.case, case.setup, case.geometry, case.mesh, profile, "fp")
    req = EvalRequest(case.job_id, model, case.material, case.card_context, WorkspaceRef(f"runs/r1/jobs/{case.job_id}"))
    runner = EvaluationRunner(comps, ExecutionProfile("p", "mock@1", poll_interval_s=0.0), files, Clock(), lambda _s: None)
    return runner.run([req])[0]


def test_runner_treats_impossible_values_as_a_failure_with_both_solvers(files):
    bad = compression_case(state=compression_state(etan=8.0e4))
    for comps in (dyna(files), mock(files)):
        out = evaluate(files, comps, bad)
        assert (out.status, out.error_code) == ("failed", ErrorCode.NUMERICAL_FAILURE)
    good = evaluate(files, mock(files), compression_case())
    assert good.status == "finished"
    assert good.result.curve("force_displacement").y.max() == pytest.approx(calculator(compression_case())[1].max())


def test_runner_reads_the_deck_it_wrote(files):
    """binout·ASCII 결과를 읽고, PKG 시험과 같이 일찍 멈춘 계산은 판정하지 않는다."""
    comps = dyna(files)
    for i, (kw, status, detail) in enumerate((({}, "finished", ""), ({"text": True}, "finished", ""),
                                              ({"records": 30}, "not_evaluated", "early_termination"))):
        case = compression_case(job_id=f"r1.s1.c000{i + 1}.cyl_1")                # 작업 폴더를 따로 쓴다
        out = evaluate(files, SolverComponents(comps.deck_builder, WritesResults(files, case, **kw), comps.reader, comps.encoders),
                       case)
        assert out.status == status and detail in out.detail, out
