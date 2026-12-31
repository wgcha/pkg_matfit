"""테이프 정적 시험의 솔버 연결(계약 stage27c-tape-tab §4·§5): LS-DYNA 덱 작성·결과 판독, Mock, 평가 실행기까지.

시험 종류와 확정본 없이 `Geometry(tape=…)`를 직접 만들어 부른다. LS-DYNA 결과는 1차원 계산기 곡선으로 만든 합성이다.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.evaluations import BuiltModel, EvalRequest, EvaluationRunner
from ap_pkg_matfit.application.ports import (
    ExecutionProfile, JobHandle, JobSpec, JobState, JobStatus, RawResultRef, SolverComponents,
)
from ap_pkg_matfit.domain.curves import FailureRule
from ap_pkg_matfit.domain.energy_check import FLAG_NOTES
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.tape_case import curve_of, laws_of
from ap_pkg_matfit.domain.tape_plan import TapeLoad, carried_mass
from ap_pkg_matfit.domain.tape_static import TapeMeshSpec, TapeStaticJig
from ap_pkg_matfit.domain.tests import MetricProfile
from ap_pkg_matfit.infrastructure.execution.remote_gateway import flatten_deck
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers import mock as mock_module
from ap_pkg_matfit.infrastructure.solvers.lsdyna.provider import LsDynaProvider
from ap_pkg_matfit.infrastructure.solvers.mock import MockSolverProvider, mock_response, payload_curves
from tests.fixtures.lsdyna_cases import small_case
from tests.fixtures.tape_cases import REQUEST, tape_case, tape_state, write_results

KINDS = ("dcb", "enf")
WORKDIR = WorkspaceRef("runs/r1/jobs/s1.c0001.tape_1/attempt-0001")


def _load_tool():
    script = Path(__file__).resolve().parents[2] / "tools" / "tape_static_decks.py"
    spec = importlib.util.spec_from_file_location("tape_static_decks_reference", script)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                # dataclass가 모듈을 찾는다
    spec.loader.exec_module(mod)
    return mod


class Clock:
    def now_utc(self) -> str:
        return "2026-12-23T00:00:00Z"


def dyna(files, mode="smp"):
    return LsDynaProvider(files, Clock()).components(ExecutionProfile("p", "lsdyna@1", solver_command=("ls-dyna",), solver_mode=mode))


def mock(files):
    return MockSolverProvider(files, None, Clock()).components(ExecutionProfile("p", "mock@1", executor="in_process"))


@pytest.fixture
def files(tmp_path):
    return LocalProjectFiles(tmp_path)


def beam(case):
    """이 케이스의 1차원 계산기 곡선(전체 폭)과 하중 계획."""
    asm = case.geometry.tape
    arm, law = laws_of(asm, {m.material: dict(m.fields) for m in case.material.materials})
    load = case.setup.load
    plan = TapeLoad(0.95 * load.velocity_mm_s * load.end_time_s, load.end_time_s, load.velocity_mm_s, 1.0)
    return curve_of(asm, arm, law, plan), plan


def failure(call):
    with pytest.raises(MatfitError) as e:
        call()
    return e.value


# ---------------------------------------------------------------- 덱

@pytest.mark.parametrize("index", [0, 1])
def test_deck_is_the_check_tool_deck(files, index):
    """화면에서 만든 덱이 사내에서 먼저 돌려 볼 확인 덱과 바이트까지 같다."""
    tool = _load_tool()
    example = tool.EXAMPLES[index]
    body, texts, _issues = tool._case(example)
    case = tape_case(example.kind, tape_state(dict(example.tape)), end_mm=example.end_mm)
    deck = dyna(files).deck_builder.build(case, REQUEST, WorkspaceRef("deck"))
    for name in ("main.k", "model.k", "material.k"):
        assert files.read_bytes(f"deck/{name}") == texts[name].encode("utf-8"), name
    assert to_jsonable(deck.output_mapping) == body["mapping"]
    meta = files.read_json("deck/deck_meta.json")
    assert meta["end_time_s"] == body["load"]["time_s"] and meta["carried_mass_t"] == body["carried_mass_t"]
    assert meta["tape_load"] == pytest.approx(body["load"], rel=1e-14)


def test_same_shape_shares_one_model_file(files, monkeypatch):
    """재료·하중·시간 간격이 달라도 형상이 같으면 실행 폴더의 model.k 하나를 나눠 쓴다."""
    written, real = [], LocalProjectFiles.write_bytes_atomic

    def write(self, rel, data, kind):
        written.append(rel)
        return real(self, rel, data, kind)

    monkeypatch.setattr(LocalProjectFiles, "write_bytes_atomic", write)
    build = dyna(files).deck_builder.build
    cases = [tape_case(), tape_case(state=tape_state(coh_g1c=0.7)), tape_case(end_mm=6.0, dt2ms=-2e-7),
             tape_case(jig=TapeStaticJig(mesh=TapeMeshSpec(size_x_mm=2.0)))]
    decks = [build(c, REQUEST, WorkspaceRef(f"runs/r1/jobs/s1.c000{i}.tape_1/attempt-0001")) for i, c in enumerate(cases)]
    models = [d.includes[0] for d in decks]
    assert len({m.path for m in models[:3]}) == 1 and models[3].path != models[0].path
    assert sum(rel.endswith("/model.k") for rel in written) == 2 and len({d.fingerprint for d in decks}) == 4
    for i, (d, m) in enumerate(zip(decks, models)):
        folder = f"runs/r1/jobs/s1.c000{i}.tape_1/attempt-0001"
        name = "../../../" + m.path.removeprefix("runs/r1/")
        main = files.read_bytes(d.main.path).decode("ascii")
        assert main.endswith(f"*INCLUDE\n{name}\n*INCLUDE\nmaterial.k\n*END\n")
        meta = files.read_json(f"{folder}/deck_meta.json")
        assert (meta["model"], meta["model_sha256"]) == (name, m.sha256)
        whole = flatten_deck(files, d.main.path).decode("utf-8")                # 원격 실행은 한 파일로 합쳐 보낸다
        assert "\n*INCLUDE" not in whole and all(kw in whole for kw in ("*NODE\n", "*MAT_COHESIVE", "*CONTROL_TERMINATION"))
    timestep = files.read_bytes(decks[2].main.path).decode("ascii").split("*CONTROL_TIMESTEP")[1].splitlines()[2]
    assert float(timestep[40:50]) == -2e-7


def test_gpu_dyna_is_refused(files):
    e = failure(lambda: dyna(files, "gpu").deck_builder.build(tape_case(), REQUEST, WORKDIR))
    assert e.code is ErrorCode.INVALID_INPUT and e.message == "테이프 요소는 GPU Dyna가 지원하지 않습니다 — LS-DYNA 프로필을 고르세요"
    assert not list(files.root.rglob("*.k"))
    assert dyna(files, "gpu").deck_builder.build(small_case(), REQUEST, WorkspaceRef("pkg"))                 # PKG는 그대로 된다


@pytest.mark.parametrize("solver", [dyna, mock])
@pytest.mark.parametrize("kind", KINDS)
def test_impossible_material_values_are_a_failed_candidate(files, solver, kind):
    """5 MPa까지 늘어나는 데 0.0125 N/mm가 들므로 파괴 에너지는 이보다 커야 한다."""
    assert solver(files).deck_builder.build(tape_case(kind, tape_state(coh_g1c=0.05)), REQUEST, WORKDIR)
    bad = tape_case(kind, tape_state(coh_g1c=0.012))
    e = failure(lambda: solver(files).deck_builder.build(bad, REQUEST, WorkspaceRef("bad")))
    assert e.code is ErrorCode.NUMERICAL_FAILURE
    assert "두께 방향(모드 I) 법칙이 두께 0.2 mm에서 성립하지 않습니다" in e.message and "최대 응력을 낮추세요" in e.message
    assert not (files.root / "bad").exists()


def test_package_decks_are_untouched(files):
    """PKG 덱의 파일과 메타에는 테이프 칸이 생기지 않는다(글의 바이트는 기존 golden 시험이 고정한다)."""
    case = small_case()
    dyna(files).deck_builder.build(case, REQUEST, WorkspaceRef("d"))
    assert set(files.read_json("d/deck_meta.json")) == {
        "end_time_s", "model", "model_sha256", "material_sha256", "encoder_version", "test_id", "impactor", "static_check"}
    deck = mock(files).deck_builder.build(case, REQUEST, WorkspaceRef("m"))
    assert "tape" not in files.read_json("m/deck.json") and {c.scale for c in deck.output_mapping.channels} == {1.0}


# ---------------------------------------------------------------- 결과 판독

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """시편마다 (케이스, 덱, 덱 폴더의 deck_meta.json 글, 계산기 곡선, 하중)."""
    files, out = LocalProjectFiles(tmp_path_factory.mktemp("decks")), {}
    for kind in KINDS:
        case = tape_case(kind)
        deck = dyna(files).deck_builder.build(case, REQUEST, WorkspaceRef(kind))
        out[kind] = case, deck, files.read_bytes(f"{kind}/deck_meta.json"), *beam(case)
    return out


def results(files, built, kind, *, force=1.0, **kw):
    """합성 결과를 쓴 폴더를 읽는 함수."""
    case, deck, meta, curve, load = built[kind]
    files.write_bytes_atomic("job/deck_meta.json", meta, "meta")
    write_results(files, "job", case, deck, load, curve.displacement, np.asarray(force * curve.force), **kw)
    return lambda: dyna(files).reader.read(RawResultRef(case.job_id, WorkspaceRef("job"), ()), deck.output_mapping)


@pytest.mark.parametrize("kind", KINDS)
def test_half_model_results_become_full_width_once(files, built, kind):
    result = results(files, built, kind)()
    curve = result.curve("force_displacement")
    want = built[kind][3]
    assert np.allclose(curve.x, want.displacement, atol=1e-12) and np.allclose(curve.y, want.force, atol=1e-9)
    assert (result.termination, result.quality_flags, result.case_id) == ("normal", (), "tape_1")
    meta = json.loads(built[kind][2])
    assert decode(TapeLoad, meta["tape_load"]).end_mm == pytest.approx(want.displacement[-1])
    assert meta["carried_mass_t"] == carried_mass(built[kind][0].geometry.tape, built[kind][0].mesh)


@pytest.mark.parametrize("kind", KINDS)
def test_kinetic_energy_is_checked(files, built, kind):
    assert results(files, built, kind, kinetic=0.049)().quality_flags == ()                # 끌려가는 지그의 양은 빼고 본다
    assert results(files, built, kind, kinetic=0.051)().quality_flags == ("kinetic_energy_high",)
    assert "종료 시간을 늘리세요" in FLAG_NOTES["kinetic_energy_high"]


@pytest.mark.parametrize("kw", [{"glstat": False}, {"names": ("ke", "ie", "he")}])
def test_missing_energies_leave_a_note_only(files, built, kw):
    result = results(files, built, "dcb", **kw)()
    assert result.termination == "normal" and result.quality_flags == ("energy_unchecked",)
    assert "점검하지 못했습니다" in FLAG_NOTES["energy_unchecked"]


def test_energies_from_the_text_file(files, built):
    """binout에 에너지가 없으면 ASCII glstat을 본다. 지수가 세 자리면 E가 빠지고, 칸을 넘치면 `****`가 적힌다."""
    read = results(files, built, "enf", glstat=False)

    def glstat(kinetic):
        t = built["enf"][4].time_s
        rows = [(0.0, "0.00000E+00", "1.00000-120"), (0.6 * t, "1.00000E-09", "1.00000E+02"), (t, kinetic, "1.00000E+02")]
        text = "".join(f" time........................... {at:12.5E}\n kinetic energy................. {ke}\n"
                       f" internal energy................ {ie}\n" for at, ke, ie in rows)
        files.write_bytes_atomic("job/glstat", text.encode("ascii"), "glstat")

    glstat("1.00000E-09")
    assert read().quality_flags == ()
    glstat("5.00000E+01")
    assert read().quality_flags == ("kinetic_energy_high",)
    glstat("************")
    assert failure(read).code is ErrorCode.NUMERICAL_FAILURE


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_energies_that_are_not_numbers_fail_the_run(files, built, bad):
    e = failure(results(files, built, "dcb", bad=bad))
    assert e.code is ErrorCode.NUMERICAL_FAILURE and "에너지 기록에 숫자가 아닌 값" in e.message and "발산" in e.message


def test_without_the_tape_mark_results_are_read_as_before(files, built):
    """`tape_load`가 없는 덱(PKG 시험, 확인 덱)은 에너지를 보지 않고 예전 글을 낸다."""
    read = results(files, built, "dcb", bad=float("nan"))
    meta = {k: v for k, v in json.loads(built["dcb"][2]).items() if k != "tape_load"}
    files.write_json_atomic("job/deck_meta.json", meta, "meta")
    assert read().quality_flags == ()
    short = results(files, built, "dcb", records=20)
    files.write_json_atomic("job/deck_meta.json", meta, "meta")
    assert (short().termination, short().quality_flags) == ("error", ("early_termination",))
    files.write_bytes_atomic("job/messag", b" E r r o r   t e r m i n a t i o n", "log")
    assert failure(short).message == "솔버 오류 종료(messag)"
    (files.root / "job" / "messag").unlink()
    (files.root / "job" / "binout0000").unlink()
    assert failure(short).message == "출력 파일 없음: job/secforc (binout도 없음)"


@pytest.mark.parametrize("kind", KINDS)
def test_a_run_that_stopped_says_what_happened(files, built, kind):
    """테이프가 모두 지워지는 등 끝까지 못 간 해석, 오류로 멈춘 해석, 기록이 없는 해석."""
    read = results(files, built, kind, records=40)
    e = failure(read)
    assert e.code is ErrorCode.OUTPUT_MISSING and e.message.startswith("계산이 끝까지 가지 않았습니다(기록 0.0")
    assert "테이프가 모두 떨어졌거나" in e.message and "messag" in e.message
    files.write_bytes_atomic("job/d3hsp", b" E r r o r   t e r m i n a t i o n", "log")
    e = failure(read)
    assert e.code is ErrorCode.NUMERICAL_FAILURE and e.message.startswith("LS-DYNA가 오류로 멈췄습니다 — 테이프나 판의 요소가")
    (files.root / "job" / "d3hsp").unlink()
    e = failure(results(files, built, kind, records=1))
    assert e.code is ErrorCode.OUTPUT_MISSING and e.message.startswith("하중 기록을 읽지 못했습니다 — 계산이 시작하자마자")
    (files.root / "job" / "binout0000").unlink()
    e = failure(read)
    assert e.code is ErrorCode.OUTPUT_MISSING and e.message.startswith("하중 기록을 읽지 못했습니다")


class Backwards(TapeLoad):
    """끝 변위에서 시작해 되돌아오는 하중(변위 기록이 줄기만 한다)."""

    def time_at(self, fraction):
        return self.time_s * (1.0 - fraction)


def test_reasons_are_told_without_program_words(files, built, caplog):
    """출력 번호·채널·솔버 파일 이름 같은 말은 프로그램 로그에만 남는다."""
    log = b" E r r o r   t e r m i n a t i o n"
    told = [failure(results(files, built, "dcb", records=1)).message]
    assert "secforc 엔티티" in caplog.text
    (files.root / "job" / "binout0000").unlink()
    told.append(failure(lambda: dyna(files).reader.read(RawResultRef("tape_1", WorkspaceRef("job"), ()),
                                                        built["dcb"][1].output_mapping)).message)
    assert "출력 파일 없음: job/secforc" in caplog.text
    for name in ("messag", "d3hsp"):
        files.write_bytes_atomic(f"job/{name}", log, "log")
        told.append(failure(results(files, built, "dcb")).message)
        assert f"작업 폴더의 {name}에서" in told[-1]
        (files.root / "job" / name).unlink()
    case, deck, _meta, curve, load = built["dcb"]                                 # 변위가 줄기만 하면 곡선을 만들 수 없다
    back = Backwards(load.end_mm, load.time_s, load.velocity_mm_s, load.period_s)
    write_results(files, "job", case, deck, back, np.linspace(load.end_mm, 0.0, 61), np.full(61, 100.0))
    told.append(failure(lambda: dyna(files).reader.read(RawResultRef(case.job_id, WorkspaceRef("job"), ()),
                                                        deck.output_mapping)).message)
    assert told[-1].startswith("변위가 늘어난 구간이 없어 하중-변위 곡선을 만들지 못했습니다")
    for text in told:
        assert not [w for w in ("채널", "엔티티", "secforc", "binout", "punch_", "솔버 오류", "force_displacement") if w in text], text


@pytest.mark.parametrize(("force", "code", "text"), [
    (0.0, ErrorCode.OUTPUT_MISSING, "하중 기록이 처음부터 끝까지 0입니다"),
    (-1.0, ErrorCode.OUTPUT_MISSING, "하중 부호가 반대로 기록됐습니다"),
    (np.where(np.arange(61) == 50, np.nan, 1.0), ErrorCode.NUMERICAL_FAILURE, "하중이나 변위에 숫자가 아닌 값"),
])
def test_unusable_force_history(files, built, force, code, text):
    e = failure(results(files, built, "dcb", force=force))
    assert e.code is code and text in e.message


# ---------------------------------------------------------------- Mock

@pytest.mark.parametrize("kind", KINDS)
def test_mock_answers_with_the_calculator_through_the_same_factor(files, kind):
    case = tape_case(kind)
    comps, want = mock(files), beam(case)[0]
    deck = comps.deck_builder.build(case, REQUEST, WORKDIR)
    handle = comps.executor.submit(JobSpec(case.job_id, WORKDIR, deck, 1, "", 60.0, "x"))
    assert comps.executor.poll(handle).state == JobState.FINISHED
    stored = files.read_json(f"{WORKDIR.path}/result.json")["curves"]["force_displacement"]
    assert np.allclose(stored["y"], want.force / 2.0)                                    # 결과 파일은 반폭 값
    got = comps.reader.read(RawResultRef(case.job_id, WORKDIR, ()), deck.output_mapping)
    curve = got.curve("force_displacement")
    assert np.allclose(curve.y, want.force) and np.allclose(curve.x, want.displacement) and got.quality_flags == ()
    direct = payload_curves(mock_response(case))["force_displacement"]                    # 시험 데이터로 쓰는 곡선도 전체 폭
    assert np.array_equal(direct.y, curve.y) and np.array_equal(direct.x, curve.x)
    payload = files.read_json(f"{WORKDIR.path}/deck.json")
    assert set(payload["tape"]) == {"coupon", "jig", "load"} and payload["tape"]["coupon"]["kind"] == kind


def test_mock_reports_values_the_calculator_cannot_solve(files, monkeypatch):
    real = mock_module.curve_of
    monkeypatch.setattr(mock_module, "curve_of", lambda *a: dataclasses.replace(real(*a), converged=False))
    e = failure(lambda: mock_response(tape_case()))
    assert e.code is ErrorCode.NUMERICAL_FAILURE and "하중–변위를 풀지 못했습니다" in e.message


# ---------------------------------------------------------------- 평가 실행기

class WritesResults:
    """제출하면 합성 결과를 바로 쓰는 실행기."""

    def __init__(self, files, case, **kw):
        self.files, self.case, self.kw = files, case, kw

    def submit(self, spec):
        curve, load = beam(self.case)
        write_results(self.files, spec.workdir.path, self.case, spec.deck, load, curve.displacement, curve.force, **self.kw)
        return JobHandle(spec.job_id, None, "")

    def poll(self, handle):
        return JobStatus(JobState.FINISHED, 0)

    def cancel(self, handle):
        pass


def evaluate(files, comps, case):
    profile = MetricProfile(case.setup.test_id, "force_displacement", ("force_displacement",), ("max_load",), FailureRule())
    model = BuiltModel("m-1", case.case, case.setup, case.geometry, case.mesh, profile, "fp")
    req = EvalRequest(case.job_id, model, case.material, case.card_context, WorkspaceRef(f"runs/r1/jobs/{case.job_id}"))
    runner = EvaluationRunner(comps, ExecutionProfile("p", "mock@1", poll_interval_s=0.0), files, Clock(), lambda _s: None)
    return runner.run([req])[0]


def test_runner_treats_impossible_values_as_a_failure_with_both_solvers(files):
    bad = tape_case(state=tape_state(coh_t0=100.0))
    for comps in (dyna(files), mock(files)):
        out = evaluate(files, comps, bad)
        assert (out.status, out.error_code) == ("failed", ErrorCode.NUMERICAL_FAILURE)
    good = evaluate(files, mock(files), tape_case())
    assert good.status == "finished" and good.result.curve("force_displacement").y.max() == pytest.approx(beam(tape_case())[0].force.max())


def test_runner_reads_the_deck_it_wrote_and_keeps_the_reason(files):
    case, comps = tape_case("enf"), dyna(files)
    for kw, status, detail in (({}, "finished", ""), ({"bad": float("nan")}, "failed", "계산이 발산했습니다"),
                               ({"records": 30}, "not_evaluated", "계산이 끝까지 가지 않았습니다")):
        out = evaluate(files, SolverComponents(comps.deck_builder, WritesResults(files, case, **kw), comps.reader, comps.encoders), case)
        assert out.status == status and detail in out.detail, out
