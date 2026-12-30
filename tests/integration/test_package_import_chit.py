"""단계 9: 가져온 패키지 → CHIT 시험 레시피(방법 × PKG 조합)·model.k·Mock 실행 (계약 stage9-package-import.md §3·§4·§6).

합성 모델(tests/fixtures/package_models.py)은 가상 치수·가상 물성이다(실제 제품 치수가 아님). 실제 LS-DYNA 실행 없음.
"""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.recipe_combos import combo_id
from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.package_import import ImportedPlacement, PartLink
from tests.fixtures.chit_project import make_chit_project
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.package_models import synthetic_package_bytes

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna" / "chit_imported_cards.k"
FIT_LINKS = {31: "die", 32: "emc"}          # 피팅 대상만 연결, 나머지 keep(원본 카드)


@pytest.fixture()
def chit(tmp_path):
    return make_chit_project(tmp_path, datasets=False)


def _import(app, pid="pkg_imp_a", variant="a", links=FIT_LINKS):
    pkg = app.packages.import_package(synthetic_package_bytes(variant), pid, name=f"synthetic_{variant}.k")
    if links is not None:
        pkg = app.packages.set_links(pid, [PartLink(p.pid, "link", links[p.pid]) if p.pid in links
                                           else PartLink(p.pid, "keep", "") for p in pkg.imported.parts])
    return pkg


def _confirm(app, rid="imp_rear", pkg="pkg_imp_a", side="rear", load="compression"):
    """CHIT 방법 `rid`(없으면 대역 시험기로 저장, 적용 PKG `pkg`) × `pkg` 조합을 확정한다(단계 18). 확정본을 돌려준다."""
    svc = app.rig_recipes
    if rid not in svc.methods():
        app.recipe_links.save_method("rig", svc.new_method(rid, "chit_standin", load, side, applies_to=(pkg,)))
    return svc.confirm_combo(rid, pkg)


def _assign(app, case_ids, rid="imp_rear", pkg="pkg_imp_a"):
    """케이스를 방법 `rid` × `pkg` 조합으로 옮긴다(시편 = 그 PKG의 시편, 확정이면 연결)."""
    for cid in case_ids:
        app.recipe_links.assign_case(cid, rid, pkg)


def _model_k(root, r) -> str:
    return (root / "test_recipes" / r.recipe_id / r.recipe_hash[:12] / "model.k").read_text(encoding="utf-8")


def test_import_stores_source_and_derives_spec(chit):
    app = chit.app()
    pkg = _import(app, links=None)
    imp = pkg.imported
    assert pkg.kind == "imported" and (pkg.length_mm, pkg.width_mm) == (10.0, 10.0)
    assert imp.height_mm == pytest.approx(1.35) and imp.mount == imp.mount_auto == "-z"
    assert [la.material for la in pkg.layers] == sorted(imp.link_keys())
    base = chit.root / "inputs" / "packages" / "pkg_imp_a" / imp.source_sha256[:12]
    assert (base / "package.k").read_bytes() == synthetic_package_bytes("a")
    assert {p.name for p in base.iterdir()} == {"package.k", "mesh.npz", "model.json"}
    # 다시 열어도 같은 사양(project.json 왕복)
    assert app.project_service.load().package("pkg_imp_a") == pkg
    pkg2 = app.packages.set_mount("pkg_imp_a", "+z")
    assert pkg2.imported.mount == "+z" and pkg2.imported.height_mm == pytest.approx(1.35)
    pkg3 = app.packages.set_placement("pkg_imp_a", ImportedPlacement(90, 1.0, 0.0))
    assert pkg3.imported.placement.rotation_deg == 90
    with pytest.raises(MatfitError) as e:
        app.packages.set_links("pkg_imp_a", [PartLink(11, "link", "Bad")])
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_recipe_ids_no_collision_and_deterministic(chit, tmp_path):
    app = chit.app()
    _import(app)
    r = _confirm(app)
    assert all(c.passed for c in r.mesh_checks)
    names = {c.name for c in r.mesh_checks}
    assert {"imported_volume", "mount_segments", "id_range", "tie_gap"} <= names
    text = _model_k(chit.root, r)
    # 원본 절점 ID 1..은 rig와 겹치므로 생성 대역으로 재번호
    node_block = text.split("*NODE\n", 1)[1].split("*ELEMENT_SOLID", 1)[0]
    nids = [int(ln[:8]) for ln in node_block.splitlines()[1:]]
    assert min(nids) == r.ids.node and len(nids) == len(set(nids))
    rig_nodes = next(u for u in r.rig_id_use if u.kind == "node")
    assert min(nids) > rig_nodes.hi
    # 다른 프로젝트에서 같은 입력 → 같은 model.k
    other = make_chit_project(tmp_path / "again", datasets=False)
    app2 = other.app()
    _import(app2)
    r2 = _confirm(app2)
    assert r2.recipe_hash == r.recipe_hash and r2.model_sha256 == r.model_sha256


def test_link_and_keep_cards(chit):
    app = chit.app()
    _import(app)
    r = _confirm(app)
    text = _model_k(chit.root, r)
    ids = r.ids
    # link 파트(die, emc) → mid_map MID, 원본 MAT 카드는 옮기지 않는다
    assert "\ndie\n" not in text.split("$ ---- imported", 1)[1]
    parts = re.findall(r"\$# title\n(\S+)\n.*\n\s*(\d+)\s+(\d+)\s+(\d+)", text)
    mid_of = {name: int(mid) for name, _pid, _sec, mid in parts}
    assert mid_of["AP_DIE"] == ids.mid + 0 and mid_of["EMC_MOLD"] == ids.mid + 1
    # keep 파트 → 원본 카드(MID만 바꿈), 원본 MID 오름차순 rank
    keep = sorted(m for n, m in mid_of.items() if n not in ("AP_DIE", "EMC_MOLD", "bending_jig", "pcb", "tip"))
    assert keep[0] == ids.mid + 200
    tail = text.split("$ ---- imported package cards", 1)[1]
    assert tail.count("*MAT_ELASTIC_TITLE") == 5 and tail.count("*MAT_RIGID_TITLE") == 1
    assert f"{ids.mid + 200:10d}" in tail
    assert tail.count("*CONTACT_TIED_SURFACE_TO_SURFACE_ID") == 3       # 내부 TIED 3개 재번호
    assert f"{ids.contact + 4:10d}" in tail
    # PCB 장착: k2 TIED_OFFSET 세그먼트 세트 = 솔더볼 바닥 9개
    seg = text.split("$# package_bottom", 1)[1].split("*", 1)[0]
    assert len([ln for ln in seg.splitlines() if ln and not ln.startswith("$")]) == 1 + 9
    # golden: 원본에서 옮긴 카드 부분(재번호 규칙 고정)
    got = "$ ---- imported package cards" + tail
    assert got == GOLDEN.read_text(encoding="utf-8")


def test_recipe_hash_changes_with_package_content_links_placement(chit):
    app = chit.app()
    _import(app)
    h0 = _confirm(app).recipe_hash
    app.packages.set_placement("pkg_imp_a", ImportedPlacement(0, 0.5, 0.0))
    h1 = _confirm(app).recipe_hash
    pkg = app.packages.get("pkg_imp_a")
    app.packages.set_links("pkg_imp_a", [dataclasses.replace(lk, mode="keep", material="") if lk.pid == 32 else lk
                                         for lk in pkg.imported.links])
    h2 = _confirm(app).recipe_hash
    app.packages.import_package(synthetic_package_bytes("a").replace(b"0.100000", b"0.100001", 1),
                                "pkg_imp_a", name="a2.k")
    h3 = _confirm(app).recipe_hash
    assert len({h0, h1, h2, h3}) == 4


def test_imported_rejected_for_bending_cases(chit):
    app = chit.app()
    _import(app)
    text = (chit.root / chit.recipe_path).read_text(encoding="utf-8")
    assert "package: pkg_pop" in text
    from ap_pkg_matfit.application import project_templates as pt
    app.project_service.add_case(pt._bend_case("bend_x", "front"))  # noqa: SLF001
    rel = "recipes/bend_imp.yaml"
    (chit.root / rel).write_text(text.replace("package: pkg_pop", "package: pkg_imp_a")
                                 .replace("test: impact.chit@1", "test: bending.3point@1")
                                 .replace("cases: [chit_25, chit_32]", "cases: [bend_x]"), encoding="utf-8")
    issues = app.run_service.validate_recipe(rel, None)
    assert any(i.path == "package.kind" and i.severity == "error" for i in issues)


def test_mock_run_with_imported_package(chit):
    app = chit.app()
    _import(app)
    _confirm(app)
    _assign(app, ["chit_25", "chit_32"])
    from tests.fixtures.chit_project import register_truth
    register_truth(app)
    text = (chit.root / chit.recipe_path).read_text(encoding="utf-8")
    (chit.root / chit.recipe_path).write_text(text.replace("package: pkg_pop", "package: pkg_imp_a"),
                                              encoding="utf-8")
    errs = [i for i in app.run_service.validate_recipe(chit.recipe_path, None) if i.severity == "error"]
    assert not errs, errs
    run_id = submit_and_run(app, chit.recipe_path, mode="model_only")
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    models = [p for p in (chit.root / "runs" / run_id / "models").iterdir() if p.is_dir()]
    summ = json.loads((models[0] / "model_summary.json").read_bytes())
    assert all(c["passed"] for c in summ["checks"])
    run2 = submit_and_run(app, chit.recipe_path)
    st = app.run_service.status(run2)
    assert st.status in (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED), st
    decks = [json.loads(p.read_bytes()) for p in sorted((chit.root / "runs" / run2 / "jobs").rglob("deck.json"))]
    assert decks and all("imported" in d["chit"] for d in decks)
    parts = decks[0]["chit"]["imported"]["parts"]
    assert {p["mode"] for p in parts} == {"link", "keep"}


def test_cli_package_import_links_place(chit, tmp_path, capsys):
    from ap_pkg_matfit.cli import main
    src = tmp_path / "synthetic_b.k"
    src.write_bytes(synthetic_package_bytes("b"))
    root = str(chit.root)
    assert main(["--project", root, "package", "import", str(src), "--id", "pkg_cli"]) == 0
    assert "pkg_cli" in capsys.readouterr().out
    assert main(["--project", root, "package", "links", "pkg_cli", "11=keep", "71=lid_cu"]) == 0
    assert main(["--project", root, "package", "place", "pkg_cli", "--rotation", "90", "--offset-x", "0.5"]) == 0
    pkg = chit.app().project_service.load().package("pkg_cli")
    by = {lk.pid: lk for lk in pkg.imported.links}
    assert by[11].mode == "keep" and by[71].material == "lid_cu"
    assert pkg.imported.placement == ImportedPlacement(90, 0.5, 0.0)
    assert main(["--project", root, "package", "links", "pkg_cli", "71=Bad Key"]) != 0


def test_mock_stiffness_follows_linked_e(chit):
    """대리 모델: 연결 재료 E가 크면 피크 힘이 커진다(부피 가중 등가 E)."""
    from ap_pkg_matfit.application.evaluations import ModelBuilder
    from ap_pkg_matfit.application.package_import import package_mesh_loader
    from ap_pkg_matfit.application.ports import SimulationCase
    from ap_pkg_matfit.application.rig_recipes import base_card_context, card_context_for
    from ap_pkg_matfit.domain.materials import ParameterSet
    from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
    from ap_pkg_matfit.infrastructure.solvers.mock import mock_response, payload_curves

    app = chit.app()
    pkg = _import(app)
    r = _confirm(app, side="front")
    case = dataclasses.replace(app.project_service.load().case("chit_25"), orientation="front",
                               test_recipe_id=r.recipe_id, test_recipe_hash=r.recipe_hash)
    b = ModelBuilder(app.registry, pkg, FileProfileCatalog(app.project_root).mesh("aligned_hexa_v1"),
                     {r.recipe_hash: r}, package_mesh=package_mesh_loader(app.project_service._files))  # noqa: SLF001
    built = b.build(case)
    assert built.mesh.ok
    model = app.registry.get("material", "plastic_erosion@1")
    ctx = card_context_for(base_card_context("mock@1", pkg), r)
    peaks = []
    for e in (1.0e4, 4.0e4):
        params = app.project_service.load().baseline.merged(ParameterSet.of({"emc.static_e": e}))
        sc = SimulationCase("t", case, built.setup, built.geometry, built.mesh, model.resolve(params), ctx)
        c = payload_curves(mock_response(sc, r), synthetic=True)["force_time"]
        peaks.append(float(np.max(c.y)))
    assert peaks[1] > peaks[0]


# ---------------------------------------------------------------- 두께 방향이 z가 아닌 모델(후면 압축 홈)

def test_x_normal_model_gets_thickness_mount_and_rear_groove(chit):
    """충격 축 x 시험기 모델에서 잘라 온 것처럼 두께 방향이 x인 .k: 장착면 자동 = 두께 축(솔더볼 쪽 −x),
    배치 뒤 외곽 10 × 10 × 1.35 → 후면 압축 홈(깊이 = 높이)이 받침판 안에 생기고 확정된다.
    예전 규칙(−z 우선)은 옆면을 장착면으로 잡아 높이 10 mm → '받침판 두께보다 크다'로 막혔다."""
    app = chit.app()
    pkg = app.packages.import_package(synthetic_package_bytes("a", bottom_face="-x"), "pkg_imp_x", name="x.k")
    imp = pkg.imported
    assert imp.mount == imp.mount_auto == "-x"
    assert (pkg.length_mm, pkg.width_mm, imp.height_mm) == pytest.approx((10.0, 10.0, 1.35))
    r = _confirm(app, rid="imp_rear_x", pkg="pkg_imp_x")
    assert all(c.passed for c in r.mesh_checks)
    # 음각 오프셋: 가져온 모델의 가장 높은 면과 홈 바닥 사이 틈
    m = app.rig_recipes.new_method("imp_rear_gap", "chit_standin", "compression", "rear", applies_to=("pkg_imp_x",))
    chit_gap = dataclasses.replace(m.chit, plate=dataclasses.replace(m.chit.plate, groove_offset_mm=0.05))
    pv = app.rig_recipes.generate(RigRecipeDraft(combo_id("imp_rear_gap", "pkg_imp_x"), m.rig, "pkg_imp_x", chit_gap,
                                                 m.ids))
    assert all(c.passed for c in pv.mesh.checks)
    detail = next(c.detail for c in pv.mesh.checks if c.name == "rear_clearance")
    assert "패키지 윗면과 홈 바닥 틈=0.05" in detail


def test_side_mounted_package_error_points_to_mount_face(chit):
    """예전에 옆면으로 잡힌 채 저장된 패키지: 오류가 두께 값·필요 두께와 함께 시편 설계 탭 장착면을 가리킨다.
    다시 가져오면(자동이었던 장착면만) 새 판정으로 바뀌고, 사용자가 고른 장착면은 유지된다."""
    app = chit.app()
    data = synthetic_package_bytes("a", bottom_face="-x")
    pkg = app.packages.import_package(data, "pkg_side", name="x.k")
    side = app.packages.set_mount("pkg_side", "-z")              # 옆면(예전 자동 판정 재현)
    app.project_service.update_package(dataclasses.replace(
        side, imported=dataclasses.replace(side.imported, mount_auto="-z")))
    assert app.project_service.load().package("pkg_side").imported.height_mm == pytest.approx(10.0)
    svc = app.rig_recipes
    m = svc.new_method("imp_side", "chit_standin", "compression", "rear", applies_to=("pkg_side",))
    with pytest.raises(MatfitError) as e:
        svc.generate(RigRecipeDraft(combo_id("imp_side", "pkg_side"), m.rig, "pkg_side", m.chit, m.ids))
    msg = next(i.message for i in e.value.issues if i.path == "chit.plate.thickness_mm")
    assert "받침판 두께 7 mm" in msg and "10.0001 mm보다 크게" in msg
    assert "장착면이 옆면" in msg and "시편 설계 탭" in msg
    again = app.packages.import_package(data, "pkg_side", name="x.k")
    assert again.imported.mount == "-x" and again.imported.height_mm == pytest.approx(1.35)
    app.packages.set_mount("pkg_side", "+x")                     # 사용자가 고른 면은 다시 가져와도 유지
    assert app.packages.import_package(data, "pkg_side", name="x.k").imported.mount == "+x"
    assert pkg.imported.mount == "-x"


# ---------------------------------------------------------------- 이슈 76: 계획 PKG ≠ 레시피 확정 PKG

def _recipe_errors(app, rel):
    return [i for i in app.run_service.validate_recipe(rel, None)
            if i.severity == "error" and i.path.endswith(".test_recipe")]


def test_plan_package_differs_from_recipe_package_issue76(chit):
    """가져온 PKG로 시험 레시피를 확정·연결했는데 계획(project_inputs.package)은 템플릿 PKG(pkg_pop) 그대로면
    '형상이 달라졌다(재확정)'가 아니라 '다른 PKG로 확정됐다 — 계획 PKG를 바꾸라'로 막는다. 2단계 재확정 표시는 없다."""
    app = chit.app()
    _import(app)
    _confirm(app)
    _assign(app, ["chit_25", "chit_32"])                              # 케이스·시편은 pkg_imp_a, 계획은 pkg_pop 그대로
    assert app.recipe_links.stale_cases("rig") == ()                  # 2단계: 레시피 자기 PKG와 비교 → 문제 없음
    errs = _recipe_errors(app, chit.recipe_path)
    assert [i.path for i in errs] == ["cases.chit_25.test_recipe", "cases.chit_32.test_recipe"]
    for i in errs:
        assert "pkg_imp_a로 확정" in i.message and "pkg_pop" in i.message and "재확정" not in i.message
    pick = app.recipe_links.plan_package(["chit_25", "chit_32"])
    assert pick.package_id == "pkg_imp_a" and not pick.conflict
    assert dict(pick.cases) == {"pkg_imp_a": ("chit_25", "chit_32")}
    # 계획 PKG를 맞추면 통과
    text = (chit.root / chit.recipe_path).read_text(encoding="utf-8")
    (chit.root / chit.recipe_path).write_text(text.replace("package: pkg_pop", "package: pkg_imp_a"),
                                             encoding="utf-8", newline="\n")
    assert _recipe_errors(app, chit.recipe_path) == []
    # 같은 PKG의 형상이 확정 뒤 바뀐 경우는 예전처럼 재확정 안내
    app.packages.set_placement("pkg_imp_a", ImportedPlacement(0, 0.5, 0.0))
    errs = _recipe_errors(app, chit.recipe_path)
    assert errs and all("형상이 시험 레시피 imp_rear--pkg_imp_a 확정 때와 다르다(시험 레시피를 다시 확정하세요)" in i.message
                        for i in errs)


def test_plan_package_conflict_and_unlinked(chit):
    """Stage 케이스가 서로 다른 PKG로 확정한 레시피에 연결되면 conflict(맞출 PKG 없음). 고른 케이스만 본다."""
    app = chit.app()
    _import(app)
    _confirm(app)
    _confirm(app, rid="pop_rear", pkg="pkg_pop")
    _assign(app, ["chit_25"])
    _assign(app, ["chit_32"], rid="pop_rear", pkg="pkg_pop")
    pick = app.recipe_links.plan_package(["chit_25", "chit_32"])
    assert pick.conflict and pick.package_id is None
    assert dict(pick.cases) == {"pkg_imp_a": ("chit_25",), "pkg_pop": ("chit_32",)}
    assert app.recipe_links.plan_package(["chit_25"]).package_id == "pkg_imp_a"
    assert app.recipe_links.plan_package(["chit_32"]).package_id == "pkg_pop"
    assert app.recipe_links.plan_package([]).package_id is None       # 연결 케이스 없음: 맞추지 않는다


@pytest.mark.parametrize("contact", ["tied", "automatic"])
@pytest.mark.parametrize("side", ["front", "rear"])
def test_imported_package_mounted_directly(chit, side, contact):
    """직접 부착(단계 33): 가져온 패키지를 지그·PCB 없이 충격면에 놓는다. 후면은 장착면 반대쪽이 닿는다."""
    app = chit.app()
    pkg = _import(app)
    rid = f"imp_{side}"
    m = app.rig_recipes.new_method(rid, "chit_standin", "direct", side, applies_to=("pkg_imp_a",))
    app.recipe_links.save_method("rig", dataclasses.replace(m, chit=dataclasses.replace(m.chit, direct_contact=contact)))
    r = app.rig_recipes.confirm_combo(rid, "pkg_imp_a")
    checks = {c.name: c for c in r.mesh_checks}
    assert all(c.passed for c in checks.values()), [c for c in checks.values() if not c.passed]
    want = pkg.imported.mount if side == "front" else pkg.imported.mount.translate(str.maketrans("+-", "-+"))
    assert f"face={want}" in checks["mount_segments"].detail
    text = _model_k(chit.root, r)
    mine = {t: kw for kw, t in re.findall(r"^(\*CONTACT_\w+)\n[^\n]*\n\s*\d+(matfit_package\w+)", text, re.M)}
    assert ("TIED" in mine["matfit_package_mount"]) == (contact == "tied")
    assert "matfit_package_pcb" not in mine and "matfit_pcb" not in text
    assert mine.get("matfit_package_mount_gap", "*CONTACT_AUTOMATIC").startswith("*CONTACT_AUTOMATIC")
