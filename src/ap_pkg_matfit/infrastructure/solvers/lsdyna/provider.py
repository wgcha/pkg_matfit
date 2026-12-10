"""`lsdyna@1` SolverProvider: 덱 빌더 + 로컬 프로세스 실행기 + ASCII 출력 판독기 + MAT_024/ADD_EROSION 인코더.

클러스터(Slurm/LSF)는 `JobExecutor` 뒤 어댑터로 예약하고 구현하지 않는다(설계서 §11-1).
"""
from __future__ import annotations

from ap_pkg_matfit.application.ports import (
    Clock, ExecutionProfile, SolverCapabilities, SolverComponents,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from ...execution.local_process import LocalProcessExecutor
from ...files.project_files import LocalProjectFiles
from .deck import LsDynaDeckBuilder
from .material_cards import MODEL_REF, Mat024ErosionEncoder
from .output import LsDynaResultReader

SOLVER_REF = "lsdyna@1"
_TESTS = ("bending.3point@1", "bending.4point@1", "impact.compact@1", "impact.chit@1")
_CHANNELS = ("punch_force", "punch_displacement", "contact_force", "impactor_displacement")


class LsDynaProvider:  # SolverProvider
    solver_ref = SOLVER_REF

    def __init__(self, files: LocalProjectFiles, clock: Clock) -> None:
        self._files = files
        self._clock = clock

    def capabilities(self) -> SolverCapabilities:
        return SolverCapabilities(SOLVER_REF, _TESTS, (MODEL_REF,), _CHANNELS)

    def components(self, profile: ExecutionProfile) -> SolverComponents:
        if profile.solver_ref != SOLVER_REF:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"lsdyna@1 프로필이 아니다: {profile.solver_ref}")
        if profile.executor != "local_process":
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"lsdyna@1은 local_process 실행기만 지원한다(클러스터 예약): {profile.executor}")
        enc = Mat024ErosionEncoder()
        return SolverComponents(LsDynaDeckBuilder(self._files, enc),
                                LocalProcessExecutor(self._files, profile, self._clock),
                                LsDynaResultReader(self._files), ((MODEL_REF, enc),))
