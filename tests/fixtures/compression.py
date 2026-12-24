"""압축 시험(단계 29 C1·C1b)의 공용 시험 장치. 시험 종류와 연결을 프로그램에 켜기 전(C3 전)이라, 시험이 도는 동안에만 등록했다가
되돌린다(이미 켜져 있으면 그대로 둔다). 치수·재료 값은 모두 교과서 예시값(알루미늄)이고 솔버는 Mock이다.

쓰는 법: conftest의 고정 장치 `compression`(전역 등록부, 시험 하나) 또는 `compression_registered()`(모듈 고정 장치 안에서) +
`attach_compression(app)`(앱마다: 플러그인과 확정 서비스), 또는 그 둘과 프로젝트까지 만드는 `make_compression_project`.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

import numpy as np

from ap_pkg_matfit.application.compression_recipes import COMPRESSION_LINK, CompressionRecipeService, compression_geometry
from ap_pkg_matfit.application.ports import CardContext, DeckRef, SimulationCase
from ap_pkg_matfit.application.project_service import ProjectManifest
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.compression_case import INITIAL, curve_of, impact_history, law_of, load_of
from ap_pkg_matfit.domain.compression_mesh import mesh_assembly
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionSpecimen, build_assembly
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, compression_package
from ap_pkg_matfit.domain.materials import MaterialState, ParameterSet
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen
from ap_pkg_matfit.domain.tests import DT2MS_KEY
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC, TEST_KINDS
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.plugins.test_types.compression_impact import CompressionImpact
from ap_pkg_matfit.plugins.test_types.compression_static import MASS_KEY, CompressionStatic
from tests.fixtures.lsda_writer import lsda_bytes
from tests.fixtures.make_project import FakeClock, Sleeper

CYL, BOX, FRU = "cyl", "box", "fru"           # 시편 ID
SPECIMENS: Mapping[str, CompressionSpecimen] = MappingProxyType({
    CYL: CompressionSpecimen("cylinder", 10.0, 10.0, material="al"),
    BOX: CompressionSpecimen("box", 10.0, length_mm=10.0, width_mm=8.0, material="al"),
    FRU: CompressionSpecimen("frustum", 10.0, 10.0, 8.0, material="al"),
})
METHOD = "comp_std"
JIG = CompressionJig()                     # 방법의 처음 값(마찰 0.1, 요소 0.5 mm)
# 케이스 → (시편, 데이터 끝 변위 mm). 장비 휨이 없는 Mock 곡선은 탄성 구간이 0.03 mm쯤이라, 끝 변위가 길면 밴드(201점)에서
# 처음 기울기(최대 하중 20 % 아래 점)를 잴 수 없다
CASES = {"cyl_1": (CYL, 0.5), "box_1": (BOX, 0.5), "fru_1": (FRU, 0.5)}
# 교과서 알루미늄 값(탄성계수 70 GPa, 푸아송비 0.33, 밀도 2.7 g/cm³)과 예시 항복 응력·접선계수
BASELINE = {"al.rho": 2.7e-9, "al.nu": 0.33, "al.static_e": 7.0e4, "al.sigma_y": 250.0, "al.etan": 700.0}
TRUTH = {"al.sigma_y": 220.0, "al.etan": 900.0}            # 가상 측정 데이터를 만든 값
RECIPE = "recipes/compression.yaml"
MIDS = (("al", 1),)                        # 덱의 재료 번호
MESHES: dict = {}                          # 조립 형상 → 메쉬(원기둥 하나에 0.1초쯤 걸려 나눠 쓴다)


KINDS = (COMPRESSION_STATIC, COMPRESSION_IMPACT)     # 준정적(C1)·충격(C1b): 같은 압축 탭·같은 연결


@contextmanager
def compression_registered() -> Iterator[None]:
    """`COMPRESSION_STATIC`·`COMPRESSION_IMPACT`·`COMPRESSION_LINK`를 전역 등록부에 넣었다가 되돌린다. C3부터 기본 등록이라
    이미 있으면 아무것도 바꾸지 않는다(같은 설명서를 다시 등록 = 그대로, 되돌릴 때도 빼지 않음)."""
    kinds = [k for k in KINDS if TEST_KINDS.get(k.test_id) is None]
    links = RECIPE_LINKS.get(COMPRESSION_LINK.kind) is None
    for k in KINDS:
        TEST_KINDS.register(k)
    RECIPE_LINKS.register(COMPRESSION_LINK)
    try:
        yield
    finally:
        if links:
            RECIPE_LINKS.unregister(COMPRESSION_LINK.kind)
        for k in kinds:
            TEST_KINDS.unregister(k.test_id)


@contextmanager
def compression_unregistered() -> Iterator[None]:
    """압축 시험 둘과 연결을 잠깐 전역 등록부에서 뺐다가 되돌린다: 압축 시험이 없는 프로그램(C1·C2만 병합)에서도 화면이
    그대로인지 보는 시험용(압축 시편을 받는 시험이 없으면 단추·콤보 항목·탭이 없다)."""
    kinds = [k for k in KINDS if TEST_KINDS.get(k.test_id) is not None]
    link = RECIPE_LINKS.get(COMPRESSION_LINK.kind)
    for k in kinds:
        TEST_KINDS.unregister(k.test_id)
    if link is not None:
        RECIPE_LINKS.unregister(COMPRESSION_LINK.kind)
    try:
        yield
    finally:
        for k in kinds:
            TEST_KINDS.register(k)
        if link is not None:
            RECIPE_LINKS.register(link)


def attach_compression(app: App) -> CompressionRecipeService:
    """앱에 시험 플러그인 둘과 압축 확정 서비스를 붙인다(이미 있으면 그대로)."""
    for plugin in (CompressionStatic(), CompressionImpact()):
        if plugin.test_ref not in app.registry.refs("test"):
            app.registry.register("test", plugin.test_ref, plugin)
    assert app.recipe_links is not None
    svc = app.recipe_links.service(COMPRESSION_LINK.kind)
    if svc is None:
        assert app.project_files is not None
        svc = CompressionRecipeService(app.project_files, app.project_service)    # type: ignore[arg-type]
        svc.attach_run_usage(lambda rid: app.run_service.runs_using_snapshot(str(COMPRESSION_LINK.plan_field), rid))
        app.recipe_links.attach(COMPRESSION_LINK.kind, svc)
    return svc  # type: ignore[return-value]


@dataclass
class CompressionProject:
    root: Path
    clock: FakeClock = field(default_factory=FakeClock)

    def app(self, mock_options: MockOptions | None = None) -> App:
        """새로 연 앱(압축 연결까지 붙인 것)."""
        app = build_app(self.root, "mock_test", AppOverrides(clock=self.clock, sleep=Sleeper(), launch_worker=False,
                                                              mock_options=mock_options))
        attach_compression(app)
        return app


def make_compression_project(tmp_path: Path, *, confirm: bool = True, datasets: bool = True,
                             specimens: Sequence[str] = tuple(SPECIMENS)) -> tuple[CompressionProject, App]:
    """PKG `pkg_a`, 같은 재료 이름(al)의 압축 시편 `cyl`·`box`·`fru`, 방법 `comp_std`(시편 전부), 케이스 `cyl_1`·`box_1`·`fru_1`이
    있는 프로젝트. `compression_registered` 안에서 부른다. confirm = 시편을 확정하고 케이스에 반영, datasets = 직선 데이터 등록."""
    fx = CompressionProject(Path(tmp_path) / "compression")
    app = fx.app()
    ps, svc = app.project_service, attach_compression(app)
    ps.init_project("compression_demo", "Compression demo")
    m: ProjectManifest = ps.load()
    ps.save(ProjectManifest(
        schema_version=m.schema_version, project_id=m.project_id, name=m.name, unit_system=m.unit_system,
        packages=(PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))),
                  *(compression_package(p, SPECIMENS[p]) for p in specimens)),
        specimens=(Specimen("spec_a", "pkg_a"), *(Specimen(f"spec_{p}", p) for p in specimens)), cases=(),
        baseline=ParameterSet.of(BASELINE), search_bounds=(), default_profile="mock_test"))
    svc.save_method(svc.new_method(METHOD, tuple(specimens)))
    for cid, (package_id, end_mm) in CASES.items():
        if package_id not in specimens:
            continue
        ps.add_case(svc.case_for_condition(METHOD, cid, f"spec_{package_id}"), join_stages=False)
        if datasets:
            add_line_dataset(app, cid, end_mm)
    if confirm:
        for r in app.recipe_links.confirm_combos(COMPRESSION_LINK.kind, METHOD, tuple(specimens)):   # type: ignore[union-attr]
            assert r.error is None, r.error
    return fx, app


def add_line_dataset(app: App, case_id: str, end_mm: float) -> None:
    """끝 변위만 뜻이 있는 직선 데이터(합성)."""
    x = np.linspace(0.0, end_mm, 21)
    curves = [CurveSeries(x, x * s, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None,
                          synthetic=True, label=f"r{k + 1:02d}") for k, s in enumerate((9.9e3, 1.01e4))]
    app.project_service._register_dataset(case_id, curves, BandSpec())  # noqa: SLF001 - 시험 보조


def measured(package_id: str, end_mm: float, truth: Mapping[str, float] = MappingProxyType(TRUTH),
             velocity: float = 100.0) -> tuple[np.ndarray, np.ndarray]:
    """기본 지그로 그 시편을 Mock 해석식으로 푼 하중–변위(변위 mm, 하중 N)."""
    asm = build_assembly(SPECIMENS[package_id], JIG)
    model = PlasticErosion().resolve(ParameterSet.of({**BASELINE, **truth}), (("al", "plastic"),), "static")
    law = law_of(dict(model.materials[0].fields))
    return curve_of(asm, law, load_of(velocity, end_mm / velocity))


def add_measured_dataset(app: App, case_id: str, end_mm: float, package_id: str) -> None:
    """`TRUTH`로 만든 반복 곡선 2개(±1 %, 합성)를 등록하고 종료 시간을 맞춘다."""
    x, y = measured(package_id, end_mm)
    curves = [CurveSeries(x, y * s, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None,
                          synthetic=True, label=f"r{k + 1:02d}") for k, s in enumerate((0.99, 1.01))]
    app.project_service._register_dataset(case_id, curves, BandSpec())  # noqa: SLF001 - 시험 보조
    app.project_service.apply_auto_end_time(case_id)


TRIGGER_S = 5.0e-5          # 충격 데이터: 기록 시작(트리거)부터 위 평판이 닿기까지 s


def measured_impact(package_id: str = CYL, truth: Mapping[str, float] = MappingProxyType(TRUTH), *,
                    velocity: float = 5000.0, mass: float = 5.0e-3, window: float = 1.0e-3,
                    samples: int = 401) -> tuple[np.ndarray, np.ndarray]:
    """기본 지그의 위 평판(질량 t, 닿는 속도 mm/s)이 그 시편을 친 하중–시간(시간 s, 하중 N, Mock 1자유도 식). 기록은 닿기
    `TRIGGER_S` 앞에서 시작해 닿은 뒤 `window`까지다(떨어진 뒤는 0)."""
    asm = build_assembly(SPECIMENS[package_id], JIG)
    model = PlasticErosion().resolve(ParameterSet.of({**BASELINE, **truth}), (("al", "plastic"),), "dynamic")
    hist = impact_history(asm, law_of(dict(model.materials[0].fields)), load_of(velocity, window, mass, kind=INITIAL), window)
    t = np.linspace(0.0, TRIGGER_S + window, samples)
    return t, np.interp(t - TRIGGER_S, hist.time, hist.force, left=0.0, right=0.0)


def add_impact_dataset(app: App, case_id: str, package_id: str = CYL, **kw: float) -> None:
    """`TRUTH`로 만든 충격 하중–시간 반복 곡선 2개(±1 %, 합성)를 등록하고 종료 시간을 맞춘다(`measured_impact`의 인자)."""
    t, f = measured_impact(package_id, **kw)                                       # type: ignore[arg-type]
    curves = [CurveSeries(t, f * s, AxisKind.TIME, AxisKind.FORCE, U.TIME, U.FORCE, source_sha256=None,
                          synthetic=True, label=f"r{k + 1:02d}") for k, s in enumerate((0.99, 1.01))]
    app.project_service._register_dataset(case_id, curves, BandSpec())  # noqa: SLF001 - 시험 보조
    app.project_service.apply_auto_end_time(case_id)


def write_compression_recipe(root: Path, cases: Sequence[str] = tuple(CASES), *, keys: Sequence[str] = tuple(TRUTH),
                             evaluations: int = 12, package: str = CYL, profile: str = "mock_test", batch: int = 4,
                             lock_confirmation: str = "auto") -> str:
    """단계 하나(압축)의 계획 파일을 쓰고 경로를 돌려준다."""
    text = f"""schema_version: 1
id: compression
revision: 1
seed: 3
execution_profile: {profile}
project_inputs:
  package: {package}
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: compression_fit
    test: compression.static@1
    cases: [{", ".join(cases)}]
    material_keys: [{", ".join(keys)}]
    optimizer: {{id: lhs_search@1, max_evaluations: {evaluations}, batch_size: {batch}}}
    objective: compression_curve_v1
    gate: {{policy: stop, profile: compression_qualification_v1}}
    outputs: {{lock: compression}}
    lock_confirmation: {lock_confirmation}
publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""
    path = root / RECIPE
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return RECIPE


# ---------------------------------------------------------------- 솔버 시험용 케이스와 합성 결과

def compression_state(**changes: float) -> MaterialState:
    """`BASELINE`(알루미늄)에 `changes`(파라미터 이름 → 값)를 덮은 재료 상태."""
    values = {**BASELINE, **{f"al.{k}": v for k, v in changes.items()}}
    return PlasticErosion().resolve(ParameterSet.of(values), (("al", "plastic"),), "static")


IMPACT_LOAD = {"velocity": 5000.0, "mass": 5.0e-3, "end_time": 1.5e-3}     # 충격 압축 예시(5 kg·5 m/s, 계약 §16.2)


def compression_case(spec: CompressionSpecimen = SPECIMENS[CYL], jig: CompressionJig = JIG, *, velocity: float = 100.0,
                     end_mm: float = 0.5, mass: float | None = None, dt2ms: float | None = None,
                     state: MaterialState | None = None, job_id: str = "r1.s1.c0001.cyl_1",
                     impact: bool = False, end_time: float | None = None) -> SimulationCase:
    """확정된 시험 레시피가 만들 케이스(확정본 없이 바로): 준정적은 속도와 끝 변위에서 정한 종료 시간으로, 충격(`impact`)은
    닿는 속도·질량·종료 시간(`end_time`)으로 저장된다."""
    load = {"end_time": end_mm / velocity if end_time is None else end_time, "velocity": velocity}
    load |= {} if mass is None else {MASS_KEY: mass}
    load |= {} if dt2ms is None else {DT2MS_KEY: dt2ms}
    kind, plugin = (COMPRESSION_IMPACT, CompressionImpact()) if impact else (COMPRESSION_STATIC, CompressionStatic())
    case = CaseSpec("cyl_1", "spec_cyl", kind.test_id, kind.default_jig, "front", None, "fit",
                    tuple(sorted(load.items())), test_recipe_id=f"{METHOD}--{CYL}", test_recipe_hash="0" * 64)
    setup = plugin.setup(case)
    asm = build_assembly(spec, jig)
    if asm not in MESHES:
        MESHES[asm] = mesh_assembly(asm)
    geo = compression_geometry(compression_package(CYL, spec), asm, setup)
    return SimulationCase(job_id, case, setup, geo, MESHES[asm], state or compression_state(),
                          CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, MIDS))


def write_results(files: LocalProjectFiles, folder: str, case: SimulationCase, deck: DeckRef, delta: np.ndarray,
                  force: np.ndarray, *, text: bool = False, records: int | None = None, time: np.ndarray | None = None,
                  top_scale: float = 1.0, energies: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None) -> None:
    """하중–변위를 LS-DYNA 결과로 쓴다: 접촉 힘(rcforc, 시편 쪽 master: 아래 평판 +z, 위 평판 −z)과 위 평판 절점의 z
    변위(nodout, 내려오므로 −). `text` = ASCII 파일, 아니면 `binout0000`. `records` = 앞의 몇 기록만 쓰고 멈춤.
    `time` = 기록 시각(충격, 주지 않으면 위 평판이 일정한 속도로 내려온 시각), `top_scale` = 위 평판 하중 배율(위·아래 차이),
    `energies` = binout glstat의 (운동, 내부, 아워글라스) 에너지 mJ(기록마다)."""
    node = next(c.entity_id for c in deck.output_mapping.channels
                if c.channel in ("punch_displacement", "impactor_displacement"))
    end = case.setup.load.end_time_s
    t = end * np.asarray(delta, dtype=float) / float(delta[-1]) if time is None else np.asarray(time, dtype=float)
    n = len(t) if records is None else records
    rows = [(float(t[i]), float(force[i]), -float(delta[i])) for i in range(n)]
    if text:
        rc = "".join(f" {side:>6}{cid:11d} time {at:12.5E} x {0.0:12.5E} y {0.0:12.5E} z {fz:12.5E}\n"
                     for at, f, _d in rows for side, cid, fz in (("slave", 1, f), ("slave", 2, -f),
                                                                  ("master", 1, -f), ("master", 2, f)))
        nod = "".join(f" n o d a l   p r i n t   o u t   f o r   t i m e  s t e p{i + 1:8d}   ( at time {at:12.7E} )\n"
                      f"{node:9d}{0.0:12.4E}{0.0:12.4E}{d:12.4E}\n" for i, (at, _f, d) in enumerate(rows))
        files.write_bytes_atomic(f"{folder}/rcforc", rc.encode("ascii"), "test_result")
        files.write_bytes_atomic(f"{folder}/nodout", nod.encode("ascii"), "test_result")
        return
    tree: dict = {"/nodout/metadata/ids": [node], "/rcforc/metadata/ids": [1, 2, 1, 2], "/rcforc/metadata/side": [0, 0, 1, 1]}
    for i, (at, f, d) in enumerate(rows):
        key, ft = f"d{i + 1:06d}", f * top_scale
        tree |= {f"/rcforc/{key}/time": [at], f"/nodout/{key}/time": [at],
                 f"/rcforc/{key}/x_force": [0.0] * 4, f"/rcforc/{key}/y_force": [0.0] * 4,
                 f"/rcforc/{key}/z_force": [ft, -f, -ft, f],
                 f"/nodout/{key}/x_displacement": [0.0], f"/nodout/{key}/y_displacement": [0.0],
                 f"/nodout/{key}/z_displacement": [d]}
        if energies is not None:
            tree |= {f"/glstat/{key}/time": [at], **{f"/glstat/{key}/{name}_energy": [float(e[i])] for name, e in zip(
                ("kinetic", "internal", "hourglass"), energies)}}
    files.write_bytes_atomic(f"{folder}/binout0000", lsda_bytes(tree), "test_result")


__all__ = ["BASELINE", "BOX", "CASES", "CYL", "FRU", "IMPACT_LOAD", "JIG", "KINDS", "MIDS", "METHOD", "RECIPE", "SPECIMENS",
           "TRIGGER_S", "TRUTH",
           "CompressionProject", "add_impact_dataset", "add_line_dataset", "add_measured_dataset", "attach_compression",
           "compression_case", "compression_registered", "compression_state", "compression_unregistered", "make_compression_project", "measured",
           "measured_impact", "write_compression_recipe", "write_results"]
