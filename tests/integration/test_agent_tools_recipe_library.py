"""단계 25 §10: 시험 레시피 라이브러리 도구(`recipe_library_list` R0, `recipe_library_load` R1). 전체 도구 묶음으로 부른다.

라이브러리는 임시 사용자 설정 폴더 아래(`make_host`)라 프로젝트끼리 같이 쓰고 실제 폴더는 건드리지 않는다. 시험기는 대역
시험기, 값은 예시 값만 쓴다."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.registry import MAX_RESULT_BYTES, dumps
from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.tools.common import SOFT_RESULT_BYTES, size_of
from ap_pkg_matfit.agent.tools.recipe_library import _shrink
from ap_pkg_matfit.agent.toolset import build_toolset
from tests.fixtures.agent_host import make_host
from tests.fixtures.combo_project import CHIT_METHOD_ID, PKG_A, make_combo_project

REG = build_toolset()
SID = "chit_standin"
BUILTINS = {"comp_front", "comp_rear", "bend_front", "bend_rear", "bend3_std"}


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


def _bump_rig(app) -> None:
    ifc = app.rigs.get(SID).config.interface
    x, y, z = ifc.mount_center
    app.rigs.set_interface(SID, replace(ifc, mount_center=(x, y, z + 0.5)))


def test_tool_specs():
    specs = {s.name: s for s in REG.specs() if s.since == "0.7.0"}
    assert {n: (s.tier.name, s.core) for n, s in specs.items()} == {
        "recipe_library_list": ("R0", False), "recipe_library_load": ("R1", False)}
    assert all(len(s.description) <= 1024 for s in specs.values())
    load = specs["recipe_library_load"]
    assert "expected_manifest_hash" in load.input_schema["required"]
    assert "rig_choice" not in json.dumps(load.input_schema)
    assert all(w in load.description for w in ("case_set", "combo_confirm", "사람이 GUI"))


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
    err = _err(ctx, "recipe_library_list", {"kind": "tape"})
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
    assert "해시 불일치" in rows["bend3_std"]["error"]
    assert all(r["error"] is None for i, r in rows.items() if i != "bend3_std") and len(rows) == 4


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
    assert out["added_rigs"] == [] and out["hint"] == ["case_set", "combo_confirm"]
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
    _r1, seed = project("seed", cases=False)
    ctx = hf.ctx(seed, Mode.ASSIST)
    _ok(ctx, "recipe_library_load", _args(seed, "rig", "comp_rear"))
    _bump_rig(seed)
    _register_v2(seed, "rig", "comp_rear", "comp_rear")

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
            ({"kind": "tape"}, "INVALID_INPUT", "kind")):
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
