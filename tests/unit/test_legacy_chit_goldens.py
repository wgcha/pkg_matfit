"""단계 16 PR B §1 변경 전 골든: 블록 없는 PKG의 CHIT 덱·메쉬·검사·IdPlan·해시·Mock이 그대로인가.

골든은 블록 CHIT 기능을 넣기 전 코드로 `python -m tests.fixtures.legacy_chit`이 만든 값이다. 메쉬 원시 지문은
같은 환경(OS·CPU 종류·NumPy)에서만 비교하고, 어디서나 1e-9 mm 반올림 지문으로 비교한다(sin·cos 마지막 비트 차).
"""
from __future__ import annotations

import json

import pytest

from tests.fixtures import legacy_chit as LC

GOLDEN = json.loads(LC.GOLDEN_PATH.read_text(encoding="utf-8"))
SAME_ENV = GOLDEN["_environment"] == LC.environment()


def test_golden_covers_contract_matrix():
    names = set(GOLDEN["decks"])
    assert names == set(LC.deck_configs())
    for load in ("compression", "bending"):
        for side in ("front", "rear"):
            for tip in ("alu_cap", "rigid_flat"):
                assert f"{load}_{side}_{tip}" in names
    assert {"compression_rear_unbonded3", "bending_front_automatic_f01", "compression_front_rot90_offsets",
            "bending_rear_section", "compression_front_urethane", "compression_front_new_draft_mesh",
            "rig_board_front", "rig_board_rear"} <= names
    assert set(GOLDEN["meshes"]) == set(LC.mesh_configs())
    assert len(GOLDEN["meshes"]) == 4 * 2 + 1


@pytest.mark.parametrize("name", sorted(LC.deck_configs()))
def test_legacy_chit_deck_unchanged(name):
    want = GOLDEN["decks"][name]
    got = LC.deck_digest(LC.deck_configs()[name])
    for key in ("checks", "validate_chit", "ids", "recipe_hash", "package_geometry_hash", "assembly_hash",
                "output_mapping", "model_k_sha256", "case_k_sha256", "mock_curves", "mesh_rounded"):
        assert got[key] == want[key], key
    if SAME_ENV:
        assert got["mesh_fingerprint"] == want["mesh_fingerprint"]


@pytest.mark.parametrize("name", sorted(LC.mesh_configs()))
def test_legacy_chit_mesh_unchanged(name):
    want = GOLDEN["meshes"][name]
    got = LC.mesh_digest(LC.mesh_configs()[name])
    for key in ("checks", "ids", "assembly_hash", "mesh_rounded"):
        assert got[key] == want[key], key
    if SAME_ENV:
        assert got["mesh_fingerprint"] == want["mesh_fingerprint"]


def test_id_overlap_case_relocates_plan():
    """메쉬 행렬의 겹침 설정은 실제로 IdPlan을 재배치한다(골든이 그 경로를 덮는지)."""
    base = GOLDEN["meshes"]["compression_front_mx"]["ids"]
    moved = GOLDEN["meshes"]["compression_front_mx_id_overlap"]["ids"]
    assert moved["node"] != base["node"] and moved["part"] != base["part"] and moved["contact"] != base["contact"]
