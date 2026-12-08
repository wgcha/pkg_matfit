from __future__ import annotations

import ast
from pathlib import Path

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.material_sources import matnexus as matnexus_mod
from ap_pkg_matfit.infrastructure.material_sources.local_library import LocalMaterialLibrary
from ap_pkg_matfit.infrastructure.material_sources.matnexus import OfflineMatNexusClient
from tests.fixtures.cards import EMC, card_text, registry, write_card_folder


@pytest.fixture
def setup(tmp_path):
    files = LocalProjectFiles(tmp_path / "proj")
    lib = LocalMaterialLibrary(files, registry())
    return tmp_path / "proj", lib, OfflineMatNexusClient(files, lib)


def test_cache_hit_registers_in_library(setup):
    root, lib, client = setup
    write_card_folder(root / "library" / "matnexus_cache" / "MNX-0042@3", card_text(EMC),
                      name="MatNexus EMC 42", materials={"emc": 1}, source="local")
    rec = client.fetch_card("MNX-0042", "3")
    assert rec.source == "matnexus" and rec.source_ref == "MNX-0042@3"
    assert rec.parameters is not None
    assert lib.get(rec.card_id) == rec
    assert (root / "library" / "materials" / rec.card_id / "card.k").is_file()
    assert client.fetch_card("MNX-0042", "3") == rec   # 재조회 멱등


def test_cache_miss_is_offline_error(setup):
    _, _, client = setup
    with pytest.raises(MatfitError) as e:
        client.fetch_card("MNX-9999", "1")
    assert e.value.code == ErrorCode.OFFLINE_CACHE_MISS and not e.value.retryable


def test_bad_identifier_rejected(setup):
    _, _, client = setup
    with pytest.raises(MatfitError) as e:
        client.fetch_card("../x", "1")
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_no_network_modules_imported():
    for mod in (matnexus_mod,):
        tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
        names = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.append(node.module)
        assert not [n for n in names if n.split(".")[0] in ("urllib", "http", "socket", "requests", "httpx")]
