"""승인 물성 → `publish/material.k` (해석 덱과 같은 MaterialEncoder)."""
from __future__ import annotations

from typing import Callable

from ap_pkg_matfit.application.approval_service import ApprovedMaterialSet
from ap_pkg_matfit.application.ports import CardContext, MaterialEncoder, ProjectFiles
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import MaterialModel
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef

CARD_FILE = "material.k"


class LsDynaMatExporter:  # MatExporter
    def __init__(self, files: ProjectFiles, model_of: Callable[[str], MaterialModel],
                 encoders: Callable[[str], MaterialEncoder]) -> None:
        """`model_of(model_ref)`: 재료 모델, `encoders(model_ref)`: lsdyna@1 components의 같은 인코더."""
        self._files = files
        self._model_of = model_of
        self._encoders = encoders

    def write(self, approved: ApprovedMaterialSet, ctx: CardContext, target: WorkspaceRef) -> ArtifactRef:
        if approved.unit_system != U.REQUIRED_UNIT_SYSTEM or ctx.unit_system != U.REQUIRED_UNIT_SYSTEM:
            raise MatfitError(ErrorCode.CARD_INVALID,
                              f"단위계 불일치: {approved.unit_system} / {ctx.unit_system} != {U.REQUIRED_UNIT_SYSTEM}")
        modes = tuple(getattr(approved, "material_modes", ()) or ())   # P4가 추가하는 필드, 없으면 auto
        state = self._model_of(approved.model_ref).resolve(approved.parameters, modes)
        bundle = self._encoders(approved.model_ref).encode(state, ctx)
        return self._files.write_bytes_atomic(f"{target.path}/{CARD_FILE}", bundle.text.encode("utf-8"),
                                              kind="lsdyna_material_card")
