"""단계 16 §7.1 변경 전 골든: 블록 없는 PKG의 굽힘 덱·메쉬·검사·Mock·해시·프로젝트 JSON이 그대로인가.

골든은 블록 기능을 넣기 전 코드로 `python -m tests.fixtures.legacy_bend`가 만든 값이다. 메쉬 지문(좌표 원시 바이트)은
같은 환경(OS·CPU 종류·NumPy)에서만 비교하고, 어디서나 1e-9 mm 반올림 지문으로 비교한다(sin·cos 마지막 비트 차).
"""
from __future__ import annotations

import hashlib
import json

import pytest

from tests.fixtures import legacy_bend as LB

GOLDEN = json.loads(LB.GOLDEN_PATH.read_text(encoding="utf-8"))
SAME_ENV = GOLDEN["_environment"] == LB.environment()


def test_golden_covers_contract_matrix():
    names = set(GOLDEN["decks"])
    assert names == set(LB.configs())
    for r in ("def", "0.1", "0.05"):
        for mat in ("rigid", "steel", "aluminum"):
            for ori in ("front", "rear"):
                for line in ("along_width", "along_length"):
                    assert f"3pt_R{r}_{mat}_{ori}_{line}" in names
    assert any(n.startswith("4pt_") for n in names)


@pytest.mark.parametrize("name", sorted(LB.configs()))
def test_legacy_bend_deck_and_mesh_unchanged(tmp_path, name):
    want = GOLDEN["decks"][name]
    got = LB.deck_digest(LB.configs()[name], tmp_path)
    assert got["checks"] == want["checks"]
    assert got["model_k_sha256"] == want["model_k_sha256"]
    assert got["output_mapping"] == want["output_mapping"]
    assert got["mock_curves"] == want["mock_curves"]
    assert got["mesh_rounded"] == want["mesh_rounded"]
    if SAME_ENV:
        assert got["mesh_fingerprint"] == want["mesh_fingerprint"]


def test_legacy_package_hashes_unchanged():
    assert LB.package_hashes() == GOLDEN["packages"]


def test_legacy_template_project_json_unchanged(tmp_path):
    raw = LB.template_project_json(tmp_path / "proj")
    assert json.loads(raw)["schema_version"] == 2
    assert hashlib.sha256(LB.v1_view(raw)).hexdigest() == GOLDEN["project_json_sha256"]
