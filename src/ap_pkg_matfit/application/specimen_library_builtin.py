"""시편 라이브러리의 기본 시편(단계 40 §2): 새 PKG·시편의 처음 치수에서 만든다. 공개해도 되는 예시 치수이고 재료 값은 없다."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from ap_pkg_matfit.domain.compression_spec import SHAPES, default_specimen
from ap_pkg_matfit.domain.geometry import PackageSpec, compression_package, frame_package, tape_package
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.specimen_library import LibrarySpecimen, SpecimenMaterial, material_names, specimen_kind
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import new_frame

from .first_specimens import NEW_PACKAGE, SHEAR_FRAME

_SHAPE_IDS = {"cylinder": "cyl_basic", "box": "box_basic", "frustum": "cone_basic"}


def _packages() -> dict[str, PackageSpec]:
    return {"pkg_2layer": NEW_PACKAGE, "dcb_basic": tape_package("", default_coupon("dcb")),
            "enf_basic": tape_package("", default_coupon("enf")), "dupont_basic": frame_package("", new_frame()),
            "dupont_shear_basic": frame_package("", replace(new_frame(), **SHEAR_FRAME[1])),  # type: ignore[arg-type]
            **{_SHAPE_IDS[s]: compression_package("", default_specimen(s)) for s in SHAPES}}  # type: ignore[arg-type]


def builtin_specimens() -> tuple[Mapping, ...]:
    """`RecipeLibraryStore`에 넘길 기본 항목(목록 순서)."""
    return tuple({"recipe_id": sid, "kind": specimen_kind(p), "body": to_jsonable(
        LibrarySpecimen(p, tuple(SpecimenMaterial(name) for name in sorted(material_names(p)))))}
        for sid, p in _packages().items())


__all__ = ["builtin_specimens"]
