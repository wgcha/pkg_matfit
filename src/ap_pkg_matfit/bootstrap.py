"""유일한 조립 지점: 구현을 만들고 Registry에 명시 목록으로 등록해 App을 돌려준다."""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ap_pkg_matfit.application.pipeline import RunExecutor
from ap_pkg_matfit.application.ports import Clock
from ap_pkg_matfit.application.project_service import ProjectService
from ap_pkg_matfit.application.registry import Registry
from ap_pkg_matfit.application.run_service import RunService
from ap_pkg_matfit.infrastructure.files.curve_import import CsvCurveImporter
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import YamlJsonRecipeReader
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions, MockSolverProvider
from ap_pkg_matfit.infrastructure.storage.sqlite_runs import SqliteRunStore
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.plugins.optimizers.lhs_search import LhsSearchFactory
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
from ap_pkg_matfit.worker import WorkerRuntime


class _SystemClock:
    def now_utc(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(frozen=True)
class AppOverrides:
    clock: Clock | None = None
    sleep: Callable[[float], None] | None = None
    mock_options: MockOptions | None = None


@dataclass(frozen=True)
class App:
    project_root: Path
    registry: Registry
    project_service: ProjectService
    run_service: RunService
    worker: WorkerRuntime
    approval_service: object | None = None      # 단계 4
    publish_service: object | None = None       # 단계 4
    library: object | None = None               # 단계 5
    matnexus: object | None = None              # 단계 5
    virtual_test_service: object | None = None  # 단계 5


def build_registry(files: LocalProjectFiles, mock_options: MockOptions | None, clock: Clock) -> Registry:
    reg = Registry()
    for t in (ThreePointBending(), FourPointBending(), CompactImpact()):
        reg.register("test", t.test_ref, t)
    reg.register("material", PlasticErosion.model_ref, PlasticErosion())
    reg.register("optimizer", LhsSearchFactory.optimizer_ref, LhsSearchFactory())
    reg.register("solver", MockSolverProvider.solver_ref, MockSolverProvider(files, mock_options, clock))
    return reg


def build_app(project_root: Path, profile: str | None = None, overrides: AppOverrides | None = None) -> App:
    ov = overrides or AppOverrides()
    root = Path(project_root).resolve()
    clock: Clock = ov.clock or _SystemClock()
    sleep = ov.sleep or time.sleep
    files = LocalProjectFiles(root)
    catalog = FileProfileCatalog(root)
    registry = build_registry(files, ov.mock_options, clock)
    store = SqliteRunStore(root / ".runtime" / "runs.sqlite3", clock)
    projects = ProjectService(files, CsvCurveImporter(files), catalog, registry)
    runs = RunService(registry, files, store, catalog, YamlJsonRecipeReader(files), projects, clock,
                      default_profile=profile, launcher=None, project_root=str(root))
    executor = RunExecutor(registry, files, store, catalog, clock, sleep)
    worker = WorkerRuntime(store, executor, sleep=sleep)
    return App(root, registry, projects, runs, worker)
