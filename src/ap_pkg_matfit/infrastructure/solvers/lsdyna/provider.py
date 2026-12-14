"""`lsdyna@1` SolverProvider: 덱 빌더 + 로컬 프로세스 실행기 + ASCII 출력 판독기 + MAT_024/ADD_EROSION 인코더.
`solver_mode="gpu"`(GPU Dyna)면 판독기만 `GpuResultReader`(gpu_hist.csv)로 바꾼다.

클러스터(Slurm/LSF)는 `JobExecutor` 뒤 어댑터로 예약하고 구현하지 않는다(설계서 §11-1).
"""
from __future__ import annotations

from ap_pkg_matfit.application.ports import (
    Clock, ExecutionProfile, SolverCapabilities, SolverComponents,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from ...execution.local_process import LocalProcessExecutor
from ...files.project_files import LocalProjectFiles
from .deck import LsDynaDeckBuilder
from .gpu_output import GpuResultReader
from .material_cards import MODEL_REF, Mat024ErosionEncoder
from .output import LsDynaResultReader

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
            raise MatfitError(ErrorCode.INVALID_INPUT, f"lsdyna@1 프로필이 아니다: {profile.solver_ref}")
        if profile.executor != "local_process":
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"lsdyna@1은 local_process 실행기만 지원한다(클러스터 예약): {profile.executor}")
        enc = Mat024ErosionEncoder()
        # GPU Dyna(이슈 #34): 같은 키파일을 풀고 결과만 CSV로 낸다 → 판독기만 바꾼다
        reader = GpuResultReader(self._files) if profile.solver_mode == "gpu" else LsDynaResultReader(self._files)
        return SolverComponents(LsDynaDeckBuilder(self._files, enc),
                                LocalProcessExecutor(self._files, profile, self._clock),
                                reader, ((MODEL_REF, enc),))
