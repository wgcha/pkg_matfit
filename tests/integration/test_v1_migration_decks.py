"""v1 → v2 변환 덱 바이트 행렬(단계 18 D3 §7.3)과 원본 불변(§7.4).

시나리오마다: 빌더로 v1 원본 → 계획 → 변환 → 조합 상태(재확정 필요·사유) → 조합 전부 확정(자동 연결) → 케이스마다 덱 `.k`
바이트가 v1 원본에서 만든 덱과 같다(같은 세션). 골든을 만든 환경(SAME_ENV)이면 v1 덱 sha도 골든과 같다. 환경 무관 단언:
CHIT 조합 해시 == v1 해시(v1에서 확정한 조합), 굽힘 확정본의 mesh_spec_hash·package_geometry_hash 같음·조건 setup_hash가
v1 확정본 것 중 하나. 원본 트리(sha + mtime, 폴더 mtime)는 계획·변환·확정 뒤에도 같다."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ap_pkg_matfit.application import rig_service
from ap_pkg_matfit.application.legacy_record import reconfirm_reason
from ap_pkg_matfit.application.recipe_links import link_for
from tests.fixtures import v1_projects as V
from tests.fixtures.v1_migration import close, confirm_all, migration, tree_snapshot, v2_app

GOLDEN = json.loads(V.GOLDEN_PATH.read_text(encoding="utf-8"))
SAME_ENV = GOLDEN["_environment"] == V.environment()


@pytest.fixture
def no_base_fix(monkeypatch):
    """시험기 밑면 구속(2026-12-29) 전 규칙. v1 확정본에는 구속이 없으므로 변환·템플릿 구조의 덱 동등성만 볼 때 쓴다
    (지금 규칙으로 다시 확정했을 때의 차이는 `test_reconfirm_after_conversion_adds_only_base_fix`)."""
    monkeypatch.setattr(rig_service, "default_base_fix", lambda _model: ())


def _json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _snapshot(root: Path, kind_dir: str, rid: str, h: str) -> dict:
    (d,) = [x for x in (root / kind_dir / rid).iterdir() if x.is_dir() and x.name.startswith(h[:12])]
    return _json(d / "recipe.json")


@pytest.mark.parametrize("scenario", V.SCENARIOS)
def test_decks_equal_after_conversion_and_source_untouched(tmp_path, scenario, no_base_fix):
    info = V.build_v1(tmp_path / "src" / scenario, scenario)
    before = tree_snapshot(info.root)
    mig = migration()
    plan = mig.plan(info.root)
    assert plan.ok, plan.blockers
    assert tree_snapshot(info.root) == before
    res = mig.convert(info.root)
    assert tree_snapshot(info.root) == before
    assert not any(k.endswith("-shm") or "__pycache__" in k for k in before)
    dest = Path(res.dest)
    rec = _json(dest / "legacy_v1" / "migration.json")
    app = v2_app(dest)
    try:
        # 변환 직후: 변환한 조합은 전부 재확정 필요(해시 없음), 사유 두 종류
        table = {st.combo_id: st for st in app.recipe_links.combo_table() if st.package_id}
        assert set(res.combos_to_reconfirm) == set(rec["combos"]) and set(rec["combos"]) <= set(table)
        for cid, ref in rec["combos"].items():
            st = table[cid]
            assert (st.state, st.reason, st.recipe_hash) == ("재확정 필요", reconfirm_reason(ref), None), cid
        assert confirm_all(app) == []
        table = {st.combo_id: st for st in app.recipe_links.combo_table() if st.package_id}
        assert {st.state for st in table.values()} == {"확정"}
        # 환경 무관 해시 단언
        for cid, ref in rec["combos"].items():
            if ref is None:
                continue
            rid, _, h12 = ref.rpartition("@")
            st = table[cid]
            if st.kind == "rig":
                assert st.recipe_hash[:12] == h12, (cid, ref)          # CHIT 조합 해시 == v1 해시
            else:
                old = _snapshot(info.root, "bend_recipes", rid, h12)
                new = _snapshot(dest, "bend_recipes", cid, st.recipe_hash)
                assert new["mesh_spec_hash"] == old["mesh_spec_hash"]
                assert new["package_geometry_hash"] == old["package_geometry_hash"]
                assert {c["setup_hash"] for c in new["conditions"]} <= {c["setup_hash"] for c in old["conditions"]}
    finally:
        close(app)
    v1 = {c: V.deck_files(info.root, c, tmp_path / "s1") for c in info.deck_cases}
    v2 = {c: V.deck_files(dest, c, tmp_path / "s2") for c in info.deck_cases}
    assert v1 and v1 == v2
    if SAME_ENV:
        assert v1 == GOLDEN["scenarios"][scenario]["decks"]
    assert tree_snapshot(info.root) == before


def test_reconfirm_after_conversion_adds_only_base_fix(tmp_path):
    """변환한 v1 프로젝트를 지금 규칙으로 확정하면 소형충격 덱은 시험기 고정 파일(밑면 구속)만 바뀌고 굽힘 덱은 그대로다."""
    info = V.build_v1(tmp_path / "src", "tpl_standard_2stage")
    dest = Path(migration().convert(info.root).dest)
    app = v2_app(dest)
    try:
        assert confirm_all(app) == []
        chit = {c.case_id for c in app.project_service.load().cases if link_for(c).kind == "rig"}
    finally:
        close(app)
    assert chit and chit < set(info.deck_cases)
    for cid in info.deck_cases:
        v1, v2 = V.deck_files(info.root, cid, tmp_path / "s1"), V.deck_files(dest, cid, tmp_path / "s2")
        assert set(v1) == set(v2)
        changed = {Path(n).name for n in v1 if v1[n] != v2[n]}
        assert changed == ({"rig_fixed.k"} if cid in chit else set()), cid


@pytest.mark.parametrize("template_id", V.TEMPLATES)
def test_new_v2_template_decks_equal_v1_template(tmp_path, template_id, monkeypatch, no_base_fix):
    """"새 템플릿" 열: v2 템플릿(방법·조합) + 예시 CHIT 케이스의 덱 == v1 템플릿 덱.

    PCB 기본 물성은 2026-12-21에 Al → PCB 대표값으로 바뀌었다. v1 빌더는 옛 Al을 쓰므로 여기서는 v1 시절 기본값으로
    맞춰 템플릿 구조(방법·조합·예시 케이스)의 덱 동등성만 본다."""
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.domain import chit_geometry

    monkeypatch.setattr(chit_geometry, "DEFAULT_PCB_ELASTIC", chit_geometry.DEFAULT_ELASTIC)

    info = V.build_v1(tmp_path / "v1", f"tpl_{template_id}")
    app = v2_app(tmp_path / "v2")
    try:
        pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test",
                          links=app.recipe_links)
        if template_id in ("standard_2stage", "chit_impact"):
            pt.add_chit_examples(app.project_service, app.recipe_links)
            st = {s.combo_id: s for s in app.recipe_links.combo_table("rig")}[pt.CHIT_COMBO_ID]
            assert st.state == "확정" and st.recipe_hash == info.recipes["rig"]["chit_rear_comp"][-1]
    finally:
        close(app)
    v1 = {c: V.deck_files(info.root, c, tmp_path / "s1") for c in info.deck_cases}
    v2 = {c: V.deck_files(tmp_path / "v2", c, tmp_path / "s2") for c in info.deck_cases}
    assert v1 and v1 == v2
