"""v1 빌더(계약 stage18d3 §7.1): 골든(삭제 전 코드로 만든 트리 지문·레시피 해시)과 같다. 옛 공개 API로 같은 시나리오를
만든 트리와 비교하던 커밋 1 동등성 시험은 D3b에서 옛 API와 함께 지웠다(골든이 그 결과를 지킨다).

트리 지문·덱 sha는 메쉬 좌표·mesh_summary 같은 플랫폼 값이 들어가 골든을 만든 환경(`SAME_ENV`)에서만 비교한다.
레시피 해시(PKG 형상·메쉬 스펙·설정·CHIT 사양·ID 기저)는 어디서나 같다."""
from __future__ import annotations

import json

import pytest

from tests.fixtures import v1_projects as V

GOLDEN = json.loads(V.GOLDEN_PATH.read_text(encoding="utf-8"))
SAME_ENV = GOLDEN["_environment"] == V.environment()


def test_golden_covers_scenarios():
    assert set(GOLDEN["scenarios"]) == set(V.SCENARIOS)


@pytest.mark.parametrize("scenario", V.SCENARIOS)
def test_builder_matches_golden(tmp_path, scenario):
    info = V.build_v1(tmp_path / scenario, scenario)
    want = GOLDEN["scenarios"][scenario]
    got_hashes = {k: {r: list(h) for r, h in v.items()} for k, v in info.recipes.items() if v}
    assert got_hashes == want["recipe_hashes"]
    raw = json.loads((info.root / "project.json").read_text(encoding="utf-8"))
    assert raw["schema_version"] == 1
    tree = V.tree_digest(info.root, skip=(".runtime", "runs"))
    assert len(tree) == want["files"]
    if SAME_ENV:
        assert V.digest_hash(tree) == want["v1_tree"]
