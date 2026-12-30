"""`lsdyna@1` SolverProvider: 덱 빌더 + 로컬 프로세스 실행기 + ASCII 출력 판독기 + MAT_024/ADD_EROSION 인코더.
`solver_mode="gpu"`(GPU Dyna)면 판독기만 `GpuResultReader`(gpu_hist.csv)로 바꾼다.

`executor="remote_gateway"`면 실행기만 원격 HPC 게이트웨이(`GatewayExecutor`, 단계 21)로 바꾼다(덱·판독기는 같다).
"""
from __future__ import annotations

from typing import Any

from ap_pkg_matfit.application.ports import (
    Clock, ExecutionProfile, SolverCapabilities, SolverComponents,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimen_load import LoadLine
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from ...execution.local_process import LocalProcessExecutor
from ...execution.remote_gateway import GatewayExecutor
from ...files.project_files import LocalProjectFiles
from .deck import LsDynaDeckBuilder
from .gpu_output import GpuResultReader
from .material_cards import MODEL_REF, Mat024ErosionEncoder
from .output import LsDynaResultReader
from .specimen_load import load_plan, read_loads

SOLVER_REF = "lsdyna@1"
_CHANNELS = ("punch_force", "punch_displacement", "contact_force", "impactor_displacement")


class LsDynaProvider:  # SolverProvider
    solver_ref = SOLVER_REF

    def __init__(self, files: LocalProjectFiles, clock: Clock) -> None:
        self._files = files
        self._clock = clock

    def capabilities(self) -> SolverCapabilities:
        # 지원 시험 = 등록된 시험 종류 전체(domain/test_kinds.py, 예전 시험 포함)
        return SolverCapabilities(SOLVER_REF, TEST_KINDS.ids(), (MODEL_REF,), _CHANNELS)

    def components(self, profile: ExecutionProfile) -> SolverComponents:
        if profile.solver_ref != SOLVER_REF:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"lsdyna@1 솔버 실행 설정이 아니다: {profile.solver_ref}")
        if profile.executor not in ("local_process", "remote_gateway"):
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"lsdyna@1은 local_process·remote_gateway 실행기만 지원한다: {profile.executor}")
        if profile.executor == "remote_gateway" and profile.solver_mode == "gpu":
            raise MatfitError(ErrorCode.INVALID_INPUT, "원격 HPC 게이트웨이는 LS-DYNA(SMP·MPP)만 실행한다(GPU 불가)")
        enc = Mat024ErosionEncoder()
        # GPU Dyna(이슈 #34): 같은 키파일을 풀고 결과만 CSV로 낸다 → 판독기만 바꾼다(테이프 요소는 없어 덱 작성기가 거절한다)
        gpu = profile.solver_mode == "gpu"
        reader = GpuResultReader(self._files) if gpu else LsDynaResultReader(self._files)
        executor = (GatewayExecutor(self._files, profile, self._clock) if profile.executor == "remote_gateway"
                    else LocalProcessExecutor(self._files, profile, self._clock))
        return SolverComponents(LsDynaDeckBuilder(self._files, enc, gpu), executor, reader, ((MODEL_REF, enc),))

    def specimen_load(self, case: CaseSpec, snapshot: Any | None, workdir: WorkspaceRef,
                      result: SimulationResult) -> tuple[tuple[LoadLine, ...], str]:
        """`SpecimenLoadReader`: LS-DYNA가 푼 잡 폴더의 접촉력(rcforc, MPP면 binout)."""
        plan = load_plan(TEST_KINDS.require(case.test_id).recipe_link, snapshot)
        return read_loads(LsDynaResultReader(self._files), workdir.path, plan, result), plan.note
