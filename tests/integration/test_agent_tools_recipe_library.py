"""단계 25 §10: 시험 레시피 라이브러리 도구(`recipe_library_list` R0, `recipe_library_load` R1). 전체 도구 묶음으로 부른다.

라이브러리는 임시 사용자 설정 폴더 아래(`make_host`)라 프로젝트끼리 같이 쓰고 실제 폴더는 건드리지 않는다. 시험기는 대역
시험기, 값은 예시 값만 쓴다."""
from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path

import pytest

import ap_pkg_matfit.agent.tools.recipe_library as tool
from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.mcp_server import instructions
from ap_pkg_matfit.agent.registry import MAX_RESULT_BYTES, dumps
from ap_pkg_matfit.agent.spec import AgentSession, Mode
from ap_pkg_matfit.agent.tools.common import SOFT_RESULT_BYTES, size_of
from ap_pkg_matfit.agent.tools.recipe_library import _shrink
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.domain.hashing import canonical_json, sha256_bytes
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.agent_host import make_host
from tests.fixtures.combo_project import CHIT_METHOD_ID, PKG_A, make_combo_project

REG = build_toolset()
SID = "chit_standin"
BUILTINS = {"comp_front", "comp_rear", "bend_front", "bend_rear", "bend3_std", "tape_static_std", "tape_impact_std",
            "tape_shear_std", "compression_std"}  # 고속 전단(단계 30 B3), 압축(단계 29 C3a)


def _call(ctx, name, args=None):
    env = REG.call(ctx, name, {} if args is None else args)
    assert len(dumps(env).encode("utf-8")) <= MAX_RESULT_BYTES + 400
    return env


def _ok(ctx, name, args=None):
    env = _call(ctx, name, args)
    assert env["ok"], env.get("error")
    return env["data"]


def _err(ctx, name, args=None):
    env = _call(ctx, name, args)
    assert not env["ok"], env.get("data")
    return env["error"]


def _end(root: Path, tool: str) -> dict:
    lines = Path(root).joinpath(*AUDIT_REL.split("/")).read_text(encoding="utf-8").splitlines()
    return [r for r in map(json.loads, lines) if r["tool"] == tool and r.get("phase") == "end"][-1]


def _args(app, kind: str, *ids: str, pkgs=("pkg_a",), **kw) -> dict:
    return {"kind": kind, "recipes": [{"recipe_id": i} for i in ids], "package_ids": list(pkgs),
            "expected_manifest_hash": app.project_service.manifest_hash(), **kw}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """(호스트, 프로젝트 만들기). 프로젝트 = PKG 2개 + 굽힘 방법 `bend_std`(`chit`이면 CHIT 방법 `chit_rear`도)."""
    hf = make_host(tmp_path, monkeypatch)

    def project(name: str = "p1", **kw):  # noqa: ANN003, ANN202
        fx = make_combo_project(tmp_path / name, **kw)
        return fx.root, hf.host.open_project(fx.root)

    return hf, project


def _recipe_dir(hf, recipe_id: str) -> Path:
    [found] = [p for p in hf.settings_dir.rglob(recipe_id) if p.is_dir() and p.parent.name == "test_recipes"]
    return found


def _register_v2(app, kind: str, recipe_id: str, mid: str) -> None:
    """불러온 방법 `mid`의 값을 바꿔 확정하고 `recipe_id`의 다음 버전으로 등록한다(사람이 GUI에서 하는 일)."""
    links, lib = app.recipe_links, app.recipe_library
    m = links.service(kind).method(mid)
    if kind == "bend":
        links.save_method(kind, replace(m, jig_overrides=(("support_span_mm", 9.0),)))
    else:
        links.save_method(kind, replace(m, chit=replace(m.chit, tip=replace(
            m.chit.tip, diameter_mm=m.chit.tip.diameter_mm + 0.1))))
    res = links.confirm_combos(kind, mid, ("pkg_a",))
    assert [r.error for r in res] == [None], res
    plan = lib.plan_register(kind, mid, recipe_id, False)
    assert plan.error == "", plan
    lib.register(kind, mid, recipe_id, False, plan.base_rev)


def _bump_rig(app, dz: float = 0.5) -> None:
    ifc = app.rigs.get(SID).config.interface
    x, y, z = ifc.mount_center
    app.rigs.set_interface(SID, replace(ifc, mount_center=(x, y, z + dz)))


def _seed_rig_v2(hf, project) -> None:
    """라이브러리의 `comp_rear` v2: 시험기 설정이 기본과 다르다(다른 프로젝트에서 등록)."""
    _root, seed = project("seed", cases=False)
    _ok(hf.ctx(seed, Mode.ASSIST), "recipe_library_load", _args(seed, "rig", "comp_rear"))
    _bump_rig(seed)
    _register_v2(seed, "rig", "comp_rear", "comp_rear")


def _rewrite(recipe_dir: Path, **change) -> None:  # noqa: ANN003
    """버전 파일 `v0002.json`의 내용을 바꾸고 기록한 해시도 맞춘다(해시는 맞는데 내용이 이상한 파일)."""
    f, meta = recipe_dir / "v0002.json", recipe_dir / "recipe.json"
    data = canonical_json({**json.loads(f.read_bytes()), **change}) + b"\n"
    m = json.loads(meta.read_bytes())
    m["versions"][0]["sha256"] = sha256_bytes(data)
    f.write_bytes(data)
    meta.write_text(json.dumps(m), encoding="utf-8")


def _deny(monkeypatch, tail: str) -> None:  # noqa: ANN001
    """`tail`로 끝나는 파일 읽기를 권한 오류로(시험을 root로 돌려도 되게 파일 권한 대신)."""
    real = LocalProjectFiles.read_bytes

    def read(self, rel, expect_sha256=None):  # noqa: ANN001, ANN202
        if rel.endswith(tail):
            raise PermissionError(13, "Permission denied", str(self.root / rel))
        return real(self, rel, expect_sha256)

    monkeypatch.setattr(LocalProjectFiles, "read_bytes", read)


def test_tool_specs():
    specs = {s.name: s for s in REG.specs() if s.since == "0.7.0"}
    assert {n: (s.tier.name, s.core) for n, s in specs.items()} == {
        "recipe_library_list": ("R0", False), "recipe_library_load": ("R1", False)}
    assert all(len(s.description) <= 1024 for s in specs.values())
    load = specs["recipe_library_load"]
    assert "expected_manifest_hash" in load.input_schema["required"]
    assert "rig_choice" not in json.dumps(load.input_schema)
    assert all(w in load.description for w in ("case_set", "combo_confirm", "사람이 GUI", "checks_more", "errors_n",
                                               "applies_to", "rig_changes"))
    assert load.description.index("combo_confirm") < load.description.index("case_set")
    assert "null인" in load.input_schema["properties"]["rig_id"]["description"]


def test_server_guide_goes_from_load_to_confirm():
    """불러오기 → 확정 → 케이스 만들기 → 하중 순서가 한국어·영어에서 같다."""
    lines = instructions(AgentSession("ses-1", Mode.ASSIST, "pytest"), None, 51).splitlines()
    rows = [line for line in lines if "recipe_library_load" in line]
    assert len(rows) == 2
    for line in rows:
        at = [line.index(w) for w in ("recipe_library_list", "recipe_library_load", "combo_confirm", "case_add",
                                         "case_set")]
        assert at == sorted(at), line


# ---------------------------------------------------------------- 목록

def test_list_builtins_targets_and_writes_nothing(world, tmp_path):
    hf, project = world
    _root, app = project(chit=True)
    ctx = hf.ctx(app, Mode.READ_ONLY)

    def files() -> dict[str, bytes]:
        return {str(p): p.read_bytes() for p in sorted(tmp_path.rglob("*")) if p.is_file()
                and ".runtime" not in p.parts and not p.name.startswith(".lock")
                and p.name != Path(AUDIT_REL).name}

    before = files()
    data = _ok(ctx, "recipe_library_list")
    assert files() == before
    assert {r["recipe_id"] for r in data["recipes"]} == BUILTINS and data["methods"] == []
    row = next(r for r in data["recipes"] if r["recipe_id"] == "comp_rear")
    assert row == {"kind": "rig", "recipe_id": "comp_rear", "title": "comp_rear", "test": "압축", "side": "후면",
                   "builtin": True, "rev": 1, "versions_n": 1, "rig_id": None, "loaded": [], "error": None}
    targets = {t["kind"]: t for t in data["targets"]}
    assert targets["bend"] == {"kind": "bend", "package_ids": ["pkg_a", "pkg_b"], "rig_ids": []}
    assert targets["rig"]["package_ids"] == ["pkg_a", "pkg_b"] and SID in targets["rig"]["rig_ids"]
    only = _ok(ctx, "recipe_library_list", {"kind": "bend"})
    assert [r["recipe_id"] for r in only["recipes"]] == ["bend3_std"] and [t["kind"] for t in only["targets"]] == ["bend"]
    err = _err(ctx, "recipe_library_list", {"kind": "tensile"})
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "kind"


def test_list_newer_hidden_and_damaged(world):
    hf, project = world
    _root, app = project()
    ctx = hf.ctx(app, Mode.ASSIST)
    _ok(ctx, "recipe_library_load", _args(app, "bend", "bend3_std"))
    second = _ok(ctx, "recipe_library_load", _args(app, "bend", "bend3_std"))
    assert second["results"][0]["method_id"] == "bend3_std_2"
    _register_v2(app, "bend", "bend3_std", "bend3_std_2")
    app.recipe_library.set_hidden("comp_front", True)

    data = _ok(ctx, "recipe_library_list")
    methods = {m["method_id"]: m for m in data["methods"]}
    assert set(methods) == {"bend3_std", "bend3_std_2"}                 # 라이브러리를 참조하는 방법만
    old = methods["bend3_std"]
    assert (old["recipe_id"], old["rev"], old["newer"], old["latest_rev"], old["state"]) == \
        ("bend3_std", 1, True, 2, "same")
    assert (methods["bend3_std_2"]["rev"], methods["bend3_std_2"]["newer"]) == (2, False)
    bend = next(r for r in data["recipes"] if r["recipe_id"] == "bend3_std")
    assert (bend["rev"], bend["versions_n"], bend["loaded"]) == (2, 2, ["bend3_std", "bend3_std_2"])
    assert "comp_front" not in {r["recipe_id"] for r in data["recipes"]}

    f = _recipe_dir(hf, "bend3_std") / "v0002.json"
    f.write_bytes(f.read_bytes() + b" ")
    index = f.parent.parent / "index.json"
    index.unlink()
    data = _ok(ctx, "recipe_library_list")
    assert not index.exists()                                           # 목록은 색인도 고쳐 쓰지 않는다
    rows = {r["recipe_id"]: r for r in data["recipes"]}
    assert "등록 때와 다릅니다" in rows["bend3_std"]["error"]
    assert all(r["error"] is None for i, r in rows.items() if i != "bend3_std") and len(rows) == len(BUILTINS) - 1


# ---------------------------------------------------------------- 불러오기

@pytest.mark.parametrize("kind, recipe_id", [("bend", "bend3_std"), ("rig", "comp_rear")])
def test_load_then_confirm(world, kind, recipe_id):
    hf, project = world
    root, app = project(cases=False)
    ctx = hf.ctx(app, Mode.OPERATE)
    out = _ok(ctx, "recipe_library_load", _args(app, kind, recipe_id, pkgs=("pkg_a", "pkg_b")))
    [row] = out["results"]
    assert (row["ok"], row["message"], row["method_id"], row["rev"]) == (True, None, recipe_id, 1)
    assert (row["rig_id"], row["rig_action"]) == ((None, None) if kind == "bend" else (SID, "same"))
    assert [c["package_id"] for c in row["checks"]] == ["pkg_a", "pkg_b"]
    assert out["added_rigs"] == [] and out["hint"] == ["combo_confirm", "case_add"]
    assert (row["applies_to"], row["errors_n"], row["rig_changes"]) == (["pkg_a", "pkg_b"], 0, [])
    assert out["manifest_hash"] == app.project_service.manifest_hash() and out["project_root"] == str(root.resolve())
    assert _end(root, "recipe_library_load")["created"] == [{"kind": "method", "ref": recipe_id}]
    done = _ok(ctx, "combo_confirm", {"kind": kind, "method_id": recipe_id, "package_ids": ["pkg_a"],
                                      "expected_manifest_hash": out["manifest_hash"]})
    assert [r["ok"] for r in done["results"]] == [True]


def test_one_of_several_fails_and_others_are_saved(world):
    hf, project = world
    root, app = project()
    ctx = hf.ctx(app, Mode.ASSIST)
    out = _ok(ctx, "recipe_library_load", _args(app, "rig", "comp_front", "no_such", "bend3_std", "comp_rear"))
    assert [(r["recipe_id"], r["ok"]) for r in out["results"]] == [
        ("comp_front", True), ("no_such", False), ("bend3_std", False), ("comp_rear", True)]
    bad = out["results"][1]
    assert bad["message"] and (bad["rig_id"], bad["rig_action"], bad["checks"]) == (None, None, [])
    assert app.rig_recipes.methods() == ("comp_front", "comp_rear")
    assert _end(root, "recipe_library_load")["created"] == [
        {"kind": "method", "ref": "comp_front"}, {"kind": "method", "ref": "comp_rear"}]


def test_different_rig_setting_adds_a_rig_and_keeps_the_confirmed_combo(world):
    hf, project = world
    _seed_rig_v2(hf, project)
    root, app = project("p2", chit=True)
    links = app.recipe_links
    assert [r.error for r in links.confirm_combos("rig", CHIT_METHOD_ID, ("pkg_a",))] == [None]
    before = app.rigs.get(SID).config
    out = _ok(hf.ctx(app, Mode.ASSIST), "recipe_library_load", _args(app, "rig", "comp_rear"))
    [row] = out["results"]
    assert (row["ok"], row["rev"], row["rig_action"]) == (True, 2, "add")
    assert row["rig_id"] != SID and out["added_rigs"] == [row["rig_id"]]
    assert app.rig_recipes.method("comp_rear").rig.rig_id == row["rig_id"]
    assert app.rigs.get(SID).config == before
    assert links.combo_status("rig", CHIT_METHOD_ID, "pkg_a").state == "확정"
    assert _end(root, "recipe_library_load")["created"] == [
        {"kind": "method", "ref": "comp_rear"}, {"kind": "rig", "ref": row["rig_id"]}]


def test_unreadable_method_counts_as_using_every_rig(world):
    """어느 시험기를 쓰는지 모르는 시험 레시피가 있으면 시험기 설정을 바꾸지 않고 새 시험기를 더한다."""
    hf, project = world
    _seed_rig_v2(hf, project)
    root, app = project("p2", chit=True)
    links = app.recipe_links
    assert [r.error for r in links.confirm_combos("rig", CHIT_METHOD_ID, ("pkg_a",))] == [None]
    before = app.rigs.get(SID).config
    f = root / "test_recipes" / CHIT_METHOD_ID / "method.json"
    good = f.read_bytes()
    f.write_text("{", encoding="utf-8")
    [row] = _ok(hf.ctx(app, Mode.ASSIST), "recipe_library_load", _args(app, "rig", "comp_rear"))["results"]
    assert (row["ok"], row["rig_action"], row["rig_changes"]) == (True, "add", []) and row["rig_id"] != SID
    assert any(CHIT_METHOD_ID in w and "읽을 수 없는" in w for w in row["warnings"])
    f.write_bytes(good)
    assert app.rigs.get(SID).config == before
    assert links.combo_status("rig", CHIT_METHOD_ID, "pkg_a").state == "확정"


def test_changed_rig_setting_keeps_the_old_values_in_the_result(world, monkeypatch):
    hf, project = world
    _seed_rig_v2(hf, project)
    for name, cap in (("p2", None), ("p3", 1)):
        if cap is not None:
            monkeypatch.setattr(tool, "MAX_RIG_CHANGES", cap)
        _root, app = project(name, cases=False)
        _bump_rig(app, 7.0)                                             # 사람이 정했지만 아직 쓰는 레시피가 없는 설정
        ifc = app.rigs.get(SID).config.interface
        app.rigs.set_interface(SID, replace(ifc, force=replace(ifc.force, sign=-ifc.force.sign)))
        old = app.rigs.get(SID).config.interface
        [row] = _ok(hf.ctx(app, Mode.ASSIST), "recipe_library_load", _args(app, "rig", "comp_rear"))["results"]
        new = app.rigs.get(SID).config.interface
        assert (row["rig_action"], row["rig_id"]) == ("apply", SID)
        want = [{"path": "interface.force.sign", "before": old.force.sign, "after": new.force.sign},
                {"path": "interface.mount_center", "before": list(old.mount_center), "after": list(new.mount_center)}]
        got = sorted(row["rig_changes"], key=lambda c: c["path"])
        if cap is None:
            assert got == want and "rig_changes_more" not in row
        else:
            assert len(got) == 1 and got[0] in want and row["rig_changes_more"] == 1


def test_unexpected_error_fails_only_that_recipe(world, monkeypatch, caplog, tmp_path):
    hf, project = world
    root, app = project()
    lib = type(app.recipe_library)
    real = lib.load

    def load(self, kind, picks, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        if picks[0].recipe_id == "comp_rear":
            raise RuntimeError(f"broken {tmp_path}")
        return real(self, kind, picks, *a, **kw)

    monkeypatch.setattr(lib, "load", load)
    out = _ok(hf.ctx(app, Mode.ASSIST), "recipe_library_load", _args(app, "rig", "comp_front", "comp_rear", "bend_rear"))
    assert [(r["recipe_id"], r["ok"]) for r in out["results"]] == [
        ("comp_front", True), ("comp_rear", False), ("bend_rear", True)]
    bad = out["results"][1]
    assert "RuntimeError" in bad["message"] and str(tmp_path) not in bad["message"]
    assert (bad["method_id"], bad["applies_to"], bad["checks"], bad["errors_n"]) == (None, [], [], 0)
    assert str(tmp_path) in caplog.text                                 # 전체는 로그에만
    assert app.rig_recipes.methods() == ("bend_rear", "comp_front")
    assert _end(root, "recipe_library_load")["created"] == [
        {"kind": "method", "ref": "comp_front"}, {"kind": "method", "ref": "bend_rear"}]


@pytest.mark.parametrize("added", [False, True])
def test_lookup_failure_after_saving_keeps_the_saved_row(world, monkeypatch, tmp_path, added):
    """저장한 뒤의 조회가 실패해도 저장된 방법·새 시험기는 결과와 감사에 남는다."""
    hf, project = world
    if added:
        _seed_rig_v2(hf, project)
    root, app = project("p2", chit=added)
    lib = type(app.recipe_library)
    real, saved = lib.load, []

    def load(self, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        out = real(self, *a, **kw)
        saved.append(out)
        return out

    def denied(self, *_a):  # noqa: ANN001, ANN002, ANN202
        raise PermissionError(13, "Permission denied", str(tmp_path / "x.json"))

    monkeypatch.setattr(lib, "load", load)
    monkeypatch.setattr(lib, "method_rig_id", denied)
    rigs = type(app.rigs)
    real_list = rigs.list
    monkeypatch.setattr(rigs, "list", lambda self: denied(self) if saved else real_list(self))
    out = _ok(hf.ctx(app, Mode.ASSIST), "recipe_library_load", _args(app, "rig", "comp_rear"))
    [row] = out["results"]
    assert (row["ok"], row["method_id"], row["applies_to"]) == (True, "comp_rear", ["pkg_a"])
    assert str(tmp_path) not in json.dumps(row)
    created = _end(root, "recipe_library_load")["created"]
    if added:
        assert row["rig_id"] == f"{SID}_2" and out["added_rigs"] == [f"{SID}_2"]
        assert created == [{"kind": "method", "ref": "comp_rear"}, {"kind": "rig", "ref": f"{SID}_2"}]
    else:
        assert row["rig_id"] is None and "PermissionError" in row["warnings"][0]
        assert created == [{"kind": "method", "ref": "comp_rear"}]


@pytest.mark.parametrize("change", [{"body": []}, {"context": []}, {"context": None}])
def test_odd_version_content_marks_only_its_recipe(world, change):
    hf, project = world
    root, app = project()
    ctx = hf.ctx(app, Mode.ASSIST)
    _ok(ctx, "recipe_library_load", _args(app, "bend", "bend3_std"))
    _register_v2(app, "bend", "bend3_std", "bend3_std")
    _rewrite(_recipe_dir(hf, "bend3_std"), **change)
    data = _ok(ctx, "recipe_library_list")
    rows = {r["recipe_id"]: r["error"] for r in data["recipes"]}
    assert set(rows) == BUILTINS and [i for i, e in rows.items() if e] == ["bend3_std"]
    assert "손상" in rows["bend3_std"]
    [row] = _ok(ctx, "recipe_library_load", _args(app, "bend", "bend3_std"))["results"]
    assert not row["ok"] and "손상" in row["message"]


@pytest.mark.parametrize("broken", ["rig.json", "rig_refs"])
def test_broken_rig_does_not_block_a_kind_without_rigs(world, broken):
    hf, project = world
    root, app = project(chit=True)
    ctx = hf.ctx(app, Mode.ASSIST)
    _ok(ctx, "recipe_library_load", _args(app, "rig", "comp_front"))    # 라이브러리를 참조하는 시험기 레시피도 하나 둔다
    if broken == "rig.json":
        [f] = [p for p in hf.settings_dir.rglob("rig.json") if p.parent.name == SID]
    else:
        _bump_rig(app)
        f = root / "inputs" / "rig_refs" / f"{SID}.json"
    f.write_text("{", encoding="utf-8")
    data = _ok(ctx, "recipe_library_list")
    assert {r["recipe_id"] for r in data["recipes"]} == BUILTINS and all(r["error"] is None for r in data["recipes"])
    targets = {t["kind"]: t for t in data["targets"]}
    assert targets["bend"] == {"kind": "bend", "package_ids": ["pkg_a", "pkg_b"], "rig_ids": []}
    assert targets["rig"]["error"] and targets["rig"]["rig_ids"] == []
    assert targets["rig"]["package_ids"] == ["pkg_a", "pkg_b"]
    for kw in ({}, {"rig_id": SID}):
        [row] = _ok(ctx, "recipe_library_load", _args(app, "bend", "bend3_std", **kw))["results"]
        assert row["ok"], row
    [row] = _ok(ctx, "recipe_library_load", _args(app, "rig", "comp_rear"))["results"]
    assert not row["ok"] and row["message"]


def test_unused_rig_id_is_reported(world):
    """목록의 rig_id가 null인 시험기 레시피에만 쓴다. 쓰지 않은 행은 그렇다고 적는다."""
    hf, project = world
    _seed_rig_v2(hf, project)                                           # comp_rear v2에는 시험기가 저장되어 있다
    _root, app = project("p2", cases=False)
    ctx = hf.ctx(app, Mode.ASSIST)
    listed = {r["recipe_id"]: r["rig_id"] for r in _ok(ctx, "recipe_library_list", {"kind": "rig"})["recipes"]}
    assert (listed["comp_rear"], listed["comp_front"]) == (SID, None)
    out = _ok(ctx, "recipe_library_load", _args(app, "rig", "comp_rear", "comp_front", rig_id=SID))
    assert [[w for w in r["warnings"] if "rig_id" in w] != [] for r in out["results"]] == [True, False]
    assert SID in out["results"][0]["warnings"][0]
    [row] = _ok(ctx, "recipe_library_load", _args(app, "bend", "bend3_std", rig_id=SID))["results"]
    assert row["ok"] and "rig_id" in row["warnings"][0]
    [row] = _ok(ctx, "recipe_library_load", _args(app, "bend", "bend3_std"))["results"]
    assert row["warnings"] == []


def test_row_counts_failed_packages_and_dropped_warnings(world):
    hf, project = world
    _root, app = project(cases=False)
    ps = app.project_service
    m = ps.load()
    wide = [replace(PKG_A, package_id=f"wide_{i}", length_mm=300.0, width_mm=300.0) for i in range(3)]
    odd = [replace(PKG_A, package_id=f"PKG_{i}_" + "x" * 45) for i in range(8)]      # 조합 ID로 쓸 수 없는 이름
    ps.save(replace(m, packages=(*m.packages, *wide, *odd)))
    ids = ["pkg_a", *(p.package_id for p in (*wide, *odd))]
    [row] = _ok(hf.ctx(app, Mode.ASSIST), "recipe_library_load", _args(app, "rig", "comp_rear", pkgs=ids))["results"]
    assert row["ok"] and row["applies_to"] == ["pkg_a", "wide_0", "wide_1", "wide_2"]
    assert row["errors_n"] == 3 == sum(bool(c["errors"]) for c in row["checks"])
    assert len(row["warnings"]) == 6 and row["warnings_more"] == 2


@pytest.mark.parametrize("tail, where", [("comp_rear/v0002.json", "test_recipes/comp_rear/v0002.json"),
                                         ("comp_rear/recipe.json", "recipe.json"), ("rig.json", "")])
def test_errors_do_not_show_absolute_paths(world, monkeypatch, caplog, tmp_path, tail, where):
    """파일을 읽지 못한 글에는 오류 종류와 라이브러리 안 상대 경로만 있고, 절대 경로는 로그에만 있다."""
    hf, project = world
    _seed_rig_v2(hf, project)
    _root, app = project("p2", cases=False)
    ctx = hf.ctx(app, Mode.ASSIST)
    _ok(ctx, "recipe_library_load", _args(app, "rig", "comp_rear", "comp_front"))
    _deny(monkeypatch, tail)
    with caplog.at_level(logging.WARNING):
        data = _ok(ctx, "recipe_library_list")
        out = _ok(ctx, "recipe_library_load", _args(app, "rig", "comp_rear"))
    methods = {m["method_id"]: m["error"] for m in data["methods"]}
    if tail == "rig.json":                          # comp_front는 만드는 법만 있어 상태를 보려면 시험기를 읽는다
        texts = [methods["comp_front"], next(t for t in data["targets"] if t["kind"] == "rig")["error"]]
    else:
        texts = [methods["comp_rear"], next(r for r in data["recipes"] if r["recipe_id"] == "comp_rear")["error"]]
        assert methods["comp_front"] is None
    texts.append(out["results"][0]["message"])
    assert all("PermissionError" in t and where in t for t in texts), texts
    # 경로는 그대로, 예외 글(repr)·JSON에서는 역슬래시가 두 번 쓰인다(Windows)
    forms = {str(tmp_path), repr(str(tmp_path))[1:-1], json.dumps(str(tmp_path))[1:-1]}
    shown = json.dumps([data, out["results"]], ensure_ascii=False)
    assert not any(f in shown for f in forms)
    assert any(f in caplog.text for f in forms)


def test_load_refusals_write_nothing(world):
    hf, project = world
    _root, app = project()
    ps = app.project_service
    m = ps.load()
    ps.save(replace(m, packages=(*m.packages, replace(PKG_A, package_id="pkg_imp", kind="imported"))))
    ctx = hf.ctx(app, Mode.ASSIST)
    h = ps.manifest_hash()
    base = _args(app, "bend", "bend3_std")

    err = _err(ctx, "recipe_library_load", {**base, "expected_manifest_hash": "0" * 64})
    assert err["code"] == "CONFLICT" and err["hint"] == ["project_overview"]
    err = _err(hf.ctx(app, Mode.READ_ONLY), "recipe_library_load", base)
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "MODE_TIER"
    for change, code, path in (
            ({"package_ids": ["pkg_a", "nope"]}, "NOT_FOUND", "package_ids[1]"),
            ({"package_ids": ["pkg_imp"]}, "INVALID_INPUT", "package_ids[0]"),
            ({"package_ids": []}, "INVALID_INPUT", "package_ids"),
            ({"rig_id": "no_rig"}, "NOT_FOUND", "rig_id"),
            ({"recipes": []}, "INVALID_INPUT", "recipes"),
            ({"recipes": [{"recipe_id": "bend3_std"}, {"recipe_id": "bend3_std", "rev": 1}]}, "INVALID_INPUT",
             "recipes[1].recipe_id"),
            ({"kind": "tensile"}, "INVALID_INPUT", "kind"),
            ({"kind": "tape", "recipes": [{"recipe_id": "tape_static_std"}]}, "INVALID_INPUT", "package_ids[0]")):
        err = _err(ctx, "recipe_library_load", {**base, **change})
        assert (err["code"], err["issues"][0]["path"]) == (code, path), change
    err = _err(ctx, "recipe_library_load", {**base, "rig_choice": "replace"})
    assert err["code"] == "INVALID_INPUT" and "request_human_action" in err["hint"]
    assert ps.manifest_hash() == h and app.bend_recipes.methods() == ("bend_std",)


def test_large_result_drops_checks_before_recipe_rows():
    check = {"package_id": "pkg", "errors": ["가" * 160] * 3, "warnings": []}
    clean = {"package_id": "ok", "errors": [], "warnings": []}
    data = {"results": [{"recipe_id": f"r{i}", "checks": [check] * 10 + [clean] * 10, "warnings": ["나" * 200] * 6}
                        for i in range(8)]}
    out = _shrink(data)
    assert size_of(out) <= SOFT_RESULT_BYTES and len(out["results"]) == 8
    assert all(r["checks_more"] + len(r["checks"]) == 20 for r in out["results"])
    assert all(r.get("warnings_more", 0) + len(r["warnings"]) == 6 for r in out["results"])


def test_largest_result_keeps_every_saved_row():
    """칸이 모두 꽉 차도 저장된 행은 남고 뺀 수를 적는다."""
    change = {"path": "interface.force.section_plane", "before": [1.234567] * 9, "after": [7.654321] * 9}
    data = {"results": [{
        "recipe_id": f"r{i}" + "x" * 30, "rev": 12, "method_id": f"r{i}" + "x" * 30, "ok": True, "message": "다" * 300,
        "applies_to": [f"pkg_{j}_" + "y" * 25 for j in range(20)], "rig_id": "z" * 60, "rig_action": "apply",
        "rig_changes": [change] * 20, "checks": [{"package_id": "p", "errors": ["가" * 160] * 3, "warnings": []}] * 20,
        "errors_n": 20, "warnings": ["나" * 200] * 6, "warnings_more": 3} for i in range(8)],
        "added_rigs": [], "hint": ["combo_confirm"], "manifest_hash": "0" * 64, "project_root": "/tmp/" + "d" * 80}
    out = _shrink(data)
    assert size_of(out) <= SOFT_RESULT_BYTES and len(out["results"]) == 8 and "results_more" not in out
    for r in out["results"]:
        assert r["errors_n"] == 20 and r["warnings_more"] + len(r["warnings"]) == 9
        assert all(r.get(f"{k}_more", 0) + len(r[k]) == 20 for k in ("applies_to", "rig_changes", "checks"))
