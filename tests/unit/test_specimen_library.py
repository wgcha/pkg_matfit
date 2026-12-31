"""시편 라이브러리(단계 40)의 순수 계산과 저장 배치: 종류·재료 이름 바꾸기·비교할 값·ID 규칙, `specimens/` 폴더와 원본 파일."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.ports import NullProjectLock
from ap_pkg_matfit.application.project_service import check_package
from ap_pkg_matfit.application.recipe_library_store import RecipeLibraryStore
from ap_pkg_matfit.application.specimen_library import SPECIMEN_SPACE, check_specimen_id
from ap_pkg_matfit.application.specimen_library_builtin import builtin_specimens
from ap_pkg_matfit.domain.ball_array import BallArray, BallMask
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.specimen_library import (
    KIND_KO, SIDE_KINDS, LibrarySpecimen, SpecimenMaterial, back_names, changed_values, material_names, material_values,
    rename_materials, shape_values, size_text, specimen_kind)
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.ui.specimen_library_model import value_labels
from tests.fixtures.make_project import FakeClock

BLOCKS = PackageSpec("p", 14.0, 14.0, (Layer("sub", 0.2, "sub"), Layer("mold", 0.5, "emc", block=1)),
                     blocks=(Block("base", 14.0, 14.0), Block("top", 8.0, 8.0, 0)))


def _builtins() -> dict[str, PackageSpec]:
    return {str(b["recipe_id"]): decode(LibrarySpecimen, b["body"]).package for b in builtin_specimens()}


def _code(fn, *args, **kw) -> ErrorCode:
    with pytest.raises(MatfitError) as e:
        fn(*args, **kw)
    return e.value.code


# ---------------------------------------------------------------- 순수 계산

def test_every_kind_has_one_side_and_a_name():
    sides = [k for kinds in SIDE_KINDS.values() for k in kinds]
    assert sorted(sides) == sorted(set(sides)) == sorted(KIND_KO)


def test_builtins_are_named_kinds_without_values():
    pkgs = _builtins()
    assert {specimen_kind(p) for p in pkgs.values()} == set(KIND_KO) - {"imported"}
    for b in builtin_specimens():
        spec = decode(LibrarySpecimen, b["body"])
        assert spec.package.package_id == "" and size_text(spec.package)
        assert [m.values for m in spec.materials] == [()] * len(spec.materials)
        assert {m.name for m in spec.materials} == set(material_names(spec.package))
        check_specimen_id(str(b["recipe_id"]))


@pytest.mark.parametrize("name", sorted(_builtins()))
def test_rename_and_back_gives_the_same_specimen(name):
    """이름을 모두 바꿨다가 되돌리면 같은 시편이고, 형상 값은 재료 이름 칸만 달라진다."""
    pkg = replace(_builtins()[name], package_id="p")
    names = {n: f"{n}_2" for n in material_names(pkg)}
    new = rename_materials(pkg, names)
    check_package(new)
    assert set(material_names(new)) == set(names.values())
    old = set(names)
    assert {str(c.old) for c in changed_values(shape_values(pkg), shape_values(new))} <= old
    assert rename_materials(new, back_names(new, tuple(names.items()))) == pkg


def test_back_names_never_merges_two_materials():
    """새 이름으로 넣은 뒤(`sub` → `emc_2`) 다른 재료를 라이브러리 이름으로 바꿨으면 되돌리지 않는다."""
    pkg = rename_materials(BLOCKS, {"sub": "emc_2"})                    # 재료 = emc_2, emc
    assert back_names(pkg, (("emc", "emc_2"),)) == {}
    assert back_names(pkg, (("sub", "emc_2"), ("die", "gone"))) == {"emc_2": "sub"}


def test_changed_values_ignore_unit_round_off_only():
    a = shape_values(BLOCKS)
    near = replace(BLOCKS, layers=(replace(BLOCKS.layers[0], thickness_mm=0.2 * (1 + 1e-12)), BLOCKS.layers[1]))
    far = replace(BLOCKS, layers=(replace(BLOCKS.layers[0], thickness_mm=0.2001), BLOCKS.layers[1]))
    assert changed_values(a, shape_values(near)) == ()
    assert [c.path for c in changed_values(a, shape_values(far))] == ["layers.1.thickness_mm"]
    assert changed_values({"x": True}, {"x": False})


def test_block_shape_values_count_from_one():
    v = shape_values(BLOCKS)
    assert (v["blocks.2.on_block"], v["layers.2.block"], v["blocks.1.length_mm"]) == (1, 2, 14.0)
    assert "pkg.length_mm" not in v                                      # 외곽은 첫 블록과 같다


def test_ball_array_values_are_compared_and_named():
    """볼 간격이나 마스킹만 바꿔도 라이브러리는 달라진 시편으로 본다."""
    layers = (Layer("ball", 0.2, "solder"), Layer("sub", 0.3, "sub"))
    a = PackageSpec("p", 10.0, 8.0, layers, balls=BallArray(0.3, 0.6))
    b = replace(a, balls=BallArray(0.3, 0.5, (BallMask(4.0, 3.0, 1.0),)))
    plain = replace(a, balls=None)
    assert not [k for k in shape_values(plain) if k.startswith(("balls", "masks"))]
    keys = {c.path: (c.old, c.new) for c in changed_values(shape_values(a), shape_values(b))}
    assert keys["balls.pitch_mm"] == (0.6, 0.5) and set(keys) == {"balls.pitch_mm"} | {
        f"masks.1.{n}" for n in ("length_mm", "width_mm", "offset_x_mm", "offset_y_mm")}
    labels = value_labels(())
    assert set(keys) - {"balls.pitch_mm"} == {f"masks.1.{k.split('.')[2]}" for k in labels if k.startswith("masks.")}
    assert labels["balls.pitch_mm"].label == "볼 간격 [mm]"
    assert size_text(a).endswith("2층 · 볼 배열") and size_text(plain).endswith("2층")


def test_material_values_are_flat():
    assert material_values((SpecimenMaterial("emc", (("nu", 0.3),), "emc.general"), SpecimenMaterial("die"))) == {
        "materials.emc.nu": 0.3, "materials.emc.family": "emc.general"}


@pytest.mark.parametrize("bad", ["", "Pkg", "a b", "../x", "a/b", "con", "-a", "a-", "a" * 22, "한글"])
def test_specimen_id_rules(bad):
    assert _code(check_specimen_id, bad) is ErrorCode.INVALID_INPUT


def test_specimen_id_allows_the_project_id_length():
    check_specimen_id("a" * 21)


# ---------------------------------------------------------------- 저장 배치

class _Files(LocalProjectFiles):
    """쓴 순서를 적는다."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.writes: list[str] = []

    def write_bytes_atomic(self, rel, data, kind, format_version=1):
        self.writes.append(rel)
        return super().write_bytes_atomic(rel, data, kind, format_version)


DATA = b"*KEYWORD\n*END\n"
NAME = f"{sha256_bytes(DATA)}.k"


def _store(root: Path) -> tuple[RecipeLibraryStore, _Files]:
    files = _Files(root)
    return RecipeLibraryStore(files, NullProjectLock(), FakeClock(), builtin_specimens(), SPECIMEN_SPACE), files


def _add(store: RecipeLibraryStore, base_rev: int | None, body: dict, blobs=None):
    return store.add_version("chip", "imported", body, {}, "", base_rev, blobs)


def test_folder_layout_and_source_written_before_the_version(tmp_path):
    store, files = _store(tmp_path)
    _add(store, None, {"a": 1}, {NAME: DATA})
    assert files.writes == [f"specimens/chip/files/{NAME}", "specimens/chip/v0001.json", "specimens/chip/specimen.json",
                            "specimens/index.json"]
    assert json.loads((tmp_path / "specimens/index.json").read_text("utf-8")) == {"schema": 1, "specimens": ["chip"]}
    assert json.loads((tmp_path / "specimens/chip/v0001.json").read_text("utf-8"))["specimen_id"] == "chip"
    assert store.blob("chip", NAME) == DATA


def test_same_source_is_kept_once_and_repaired_when_damaged(tmp_path):
    store, files = _store(tmp_path)
    _add(store, None, {"a": 1}, {NAME: DATA})
    files.writes.clear()
    _add(store, 1, {"a": 2}, {NAME: DATA})
    assert not [w for w in files.writes if "/files/" in w]
    (tmp_path / "specimens/chip/files" / NAME).write_bytes(b"x")
    assert _code(store.blob, "chip", NAME) is ErrorCode.HASH_MISMATCH
    _add(store, 2, {"a": 3}, {NAME: DATA})
    assert store.blob("chip", NAME) == DATA


@pytest.mark.parametrize("name", ["../v0001.json", "v0001.json", f"{'0' * 64}.k", f"../../{NAME}", ""])
def test_blob_reads_only_its_own_files(tmp_path, name):
    store, _ = _store(tmp_path)
    _add(store, None, {"a": 1}, {NAME: DATA})
    assert _code(store.blob, "chip", name) is ErrorCode.NOT_FOUND
    assert _code(store.blob, "../chip", NAME) is ErrorCode.NOT_FOUND


@pytest.mark.parametrize("name", [f"{'0' * 64}.k", "../x.k", "a.k"])
def test_blob_name_must_be_the_content_hash(tmp_path, name):
    store, _ = _store(tmp_path)
    assert _code(_add, store, None, {"a": 1}, {name: DATA}) is ErrorCode.INVALID_INPUT
    assert not (tmp_path / "specimens/chip/v0001.json").exists() and not list(tmp_path.rglob("x.k"))
