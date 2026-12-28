"""승인 물성 → `publish/material.k` (해석 덱과 같은 MaterialEncoder).

경화식 계수가 있는 재료는 같은 표를 `hardening_<재료>.csv`(eps_p, sigma_MPa)로도 남긴다."""
from __future__ import annotations

import dataclasses
from typing import Callable

from ap_pkg_matfit.application.approval_service import ApprovedMaterialSet
from ap_pkg_matfit.application.ports import CardContext, MaterialEncoder, ProjectFiles
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hardening import law_from_fields
from ap_pkg_matfit.domain.materials import MaterialModel
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef

CARD_FILE = "material.k"


def hardening_csv_files(state, materials) -> dict[str, bytes]:  # noqa: ANN001
    """재료 상태 → {파일 이름: CSV 바이트}. `materials`에 있는 재료 중 경화식 계수가 있는 것만."""
    out: dict[str, bytes] = {}
    for m in state.materials:
        if m.material not in materials:
            continue
        law = law_from_fields(dict(m.fields))
        if law is None:
            continue
        eps, sig = law.table()
        rows = ["eps_p,sigma_MPa"] + [f"{a:.8g},{b:.8g}" for a, b in zip(eps, sig)]
        out[f"hardening_{m.material}.csv"] = ("\n".join(rows) + "\n").encode("utf-8")
    return out


class LsDynaMatExporter:  # MatExporter
    def __init__(self, files: ProjectFiles, model_of: Callable[[str], MaterialModel],
                 encoders: Callable[[str], MaterialEncoder]) -> None:
        """`model_of(model_ref)`: 재료 모델, `encoders(model_ref)`: lsdyna@1 components의 같은 인코더."""
        self._files = files
        self._model_of = model_of
        self._encoders = encoders

    def write(self, approved: ApprovedMaterialSet, ctx: CardContext, target: WorkspaceRef, note: str = "") -> ArtifactRef:
        if approved.unit_system != U.REQUIRED_UNIT_SYSTEM or ctx.unit_system != U.REQUIRED_UNIT_SYSTEM:
            raise MatfitError(ErrorCode.CARD_INVALID,
                              f"단위계 불일치: {approved.unit_system} / {ctx.unit_system} != {U.REQUIRED_UNIT_SYSTEM}")
        modes = tuple(getattr(approved, "material_modes", ()) or ())   # P4가 추가하는 필드, 없으면 auto
        state = self._model_of(approved.model_ref).resolve(approved.parameters, modes)
        # 원본 재료카드 재료(모드 "card", 단계 18)는 피팅 결과가 아니라 발행 카드에서 뺀다(발행 경고는 PublishService).
        card_mats = {m for m, md in modes if md == "card"}
        if card_mats:
            ctx = dataclasses.replace(ctx, mid_map=tuple((m, i) for m, i in ctx.mid_map if m not in card_mats))
        bundle = self._encoders(approved.model_ref).encode(state, ctx)
        for name, data in hardening_csv_files(state, dict(ctx.mid_map)).items():
            self._files.write_bytes_atomic(f"{target.path}/{name}", data, kind="hardening_curve")
        text = bundle.text
        if note:                                               # 인코더가 쓴 첫 줄(`$# matfit …`) 바로 아래
            head, _, body = text.partition("\n")
            text = "\n".join((head, *(f"$ {line}" for line in note.split("\n")), body))
        return self._files.write_bytes_atomic(f"{target.path}/{CARD_FILE}", text.encode("utf-8"),
                                              kind="lsdyna_material_card")
