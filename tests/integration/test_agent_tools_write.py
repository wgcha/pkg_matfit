"""단계 20 A2 쓰기 도구 — 모델·데이터 부분(P3, §9.12 `test_agent_tools_write`)과 P4 통합 뒤 더한 `bounds_set` 병합·
`nondefault`, `result_export`, 열린 프로젝트 없이 A2 프로젝트 도구 23개. 전체 도구 묶음(`build_toolset()`)으로 부른다.

확인: 읽기 도구가 시험 프로젝트에서 계약 키를 준다, 쓰기 도구는 `expected_manifest_hash`가 필요하고 틀리면 CONFLICT
(`hash_mismatch`·`project_switched`), 모드별 등급(R1은 assist부터, R2는 operate만), `package_patch` 층 추가 거절,
`case_set`·`combo_confirm` 일부 실패 → 아무것도 안 씀(적용 PKG 포함), `data_import` 허용 밖 경로 → `INPUT_DIR`·기존 데이터 → `HUMAN_ONLY`,
`scatter_make_cases` 기존 대표 → `HUMAN_ONLY`, 조합 확정(R2)·재확정 흐름, 감사 끝 줄 `created`(출처), `bounds_set`
병합(지우기·덮어쓰기·같은 값)·키별 `nondefault`·`NONDEFAULT_BOUNDS`, `result_export`(사람 실행도, project.json 불변),
열린 프로젝트 없이 → INVALID_STATE + hint(R1·R2는 감사 두 줄이 사용자 설정 폴더). 실행 도구 나머지는
`test_agent_run_tools`·`test_agent_policy_approval`·`test_agent_e2e_a2`."""
from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.registry import MAX_RESULT_BYTES, dumps
from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.tools.data import DATA_TOOLS
from ap_pkg_matfit.agent.tools.model import MODEL_TOOLS
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from tests.fixtures.agent_host import make_host
from tests.fixtures.combo_project import make_combo_project
from tests.fixtures.make_project import make_project
from tests.fixtures.toe_table import toe_csv


REG = build_toolset()
P3_PROJECT_TOOLS = tuple(s.name for s in (*MODEL_TOOLS, *DATA_TOOLS))
# 열린 프로젝트가 필요한 A2 도구 23개(§9.3.6): A2 25개 − project_create·request_human_action
A2_PROJECT_TOOLS = tuple(sorted(s.name for s in REG.specs() if s.since == "0.5.0"
                                and s.name not in ("project_create", "request_human_action")))
_BEND = (("end_time", 0.015), ("velocity", 100.0))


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


def _audit(root: Path) -> list[dict]:
    p = Path(root).joinpath(*AUDIT_REL.split("/"))
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


def _end(root: Path, tool: str) -> dict:
    return [r for r in _audit(root) if r["tool"] == tool and r.get("phase") == "end"][-1]


def _hash(app) -> str:
    return app.project_service.manifest_hash()


@pytest.fixture
def world(tmp_path, monkeypatch):
    hf = make_host(tmp_path, monkeypatch)
    fx = make_project(tmp_path / "a")
    app = hf.host.open_project(fx.root)
    return hf, fx, app


# ---------------------------------------------------------------- PKG

def test_package_get_and_patch(world):
    hf, fx, app = world
    ctx = hf.ctx(app, Mode.ASSIST)
    lst = _ok(ctx, "package_get")
    assert [p["package_id"] for p in lst["packages"]] == ["pkg_a"] and lst["packages_more"] == 0
    row = lst["packages"][0]
    assert (row["layers_n"], row["blocks_n"], row["materials"], row["combos"]) == (2, 0, ["die", "emc"], [])
    assert row["height_mm"] == pytest.approx(0.5)
    one = _ok(ctx, "package_get", {"package_id": "pkg_a"})
    assert [la["index"] for la in one["layers"]] == [0, 1] and one["blocks"] == []
    assert one["layers"][1] == {"index": 1, "name": "emc", "thickness_mm": 0.3, "material": "emc",
                                "material_model": "auto", "block": 0}
    assert _err(ctx, "package_get", {"package_id": "nope"})["code"] == "NOT_FOUND"

    h0 = _hash(app)
    out = _ok(ctx, "package_patch", {"package_id": "pkg_a", "layers": [{"index": 1, "thickness_mm": 0.35}],
                                     "length_mm": 14.0, "expected_manifest_hash": h0})
    assert out["changed"] == ["layers[1].thickness_mm"] and out["height_mm"] == pytest.approx(0.55)
    assert out["manifest_hash"] == _hash(app) != h0 and out["project_root"] == str(fx.root.resolve())
    assert app.project_service.load().package("pkg_a").layers[1].thickness_mm == 0.35
    same = _ok(ctx, "package_patch", {"package_id": "pkg_a", "layers": [{"index": 1, "thickness_mm": 0.35}],
                                      "expected_manifest_hash": out["manifest_hash"]})
    assert same["changed"] == [] and same["manifest_hash"] == out["manifest_hash"]
    # 옛 해시 → CONFLICT, 없는 층(추가 시도) → INVALID_INPUT, 해시 없음 → INVALID_INPUT(스키마), 아무것도 안 씀
    stale = _err(ctx, "package_patch", {"package_id": "pkg_a", "width_mm": 3.0, "expected_manifest_hash": h0})
    assert stale["code"] == "CONFLICT" and stale["detail"]["reason"] == "hash_mismatch"
    assert stale["hint"] == ["project_overview"]
    h1 = _hash(app)
    add = _err(ctx, "package_patch", {"package_id": "pkg_a", "layers": [{"index": 2, "thickness_mm": 0.1}],
                                      "expected_manifest_hash": h1})
    assert add["code"] == "INVALID_INPUT" and add["issues"][0]["path"] == "layers[0].index"
    assert add["hint"] == ["request_human_action"]
    neg = _err(ctx, "package_patch", {"package_id": "pkg_a", "layers": [{"index": 0, "thickness_mm": -1.0}],
                                      "expected_manifest_hash": h1})
    assert neg["code"] == "INVALID_INPUT"
    blk = _err(ctx, "package_patch", {"package_id": "pkg_a", "blocks": [{"index": 0, "length_mm": 3.0}],
                                      "expected_manifest_hash": h1})
    assert blk["code"] == "INVALID_INPUT" and blk["issues"][0]["path"] == "blocks"
    missing = _err(ctx, "package_patch", {"package_id": "pkg_a", "width_mm": 3.0})
    assert missing["code"] == "INVALID_INPUT" and missing["issues"][0]["path"] == "expected_manifest_hash"
    assert _hash(app) == h1
    # 감사: R1 두 줄(같은 seq), 시작 줄 manifest_hash, 끝 줄 manifest_hash_after
    recs = [r for r in _audit(fx.root) if r["tool"] == "package_patch"]
    assert (recs[0]["phase"], recs[1]["phase"], recs[0]["seq"]) == ("start", "end", recs[1]["seq"])
    assert recs[0]["manifest_hash"] == h0 and recs[1]["manifest_hash_after"] == out["manifest_hash"]


def test_package_without_an_id_is_not_saved(world):
    """예전에 ID ""로 저장된 PKG는 도구로 고쳐 저장하지 않는다(화면에서 ID를 정한다)."""
    hf, _fx, app = world
    ps = app.project_service
    m = ps.load()
    ps.save(dataclasses.replace(m, packages=(dataclasses.replace(m.packages[0], package_id=""), *m.packages[1:])))
    h = _hash(app)
    e = _err(hf.ctx(app, Mode.ASSIST), "package_patch",
             {"package_id": "", "length_mm": 9.0, "expected_manifest_hash": h})
    assert e["code"] == "INVALID_INPUT" and _hash(app) == h


def test_mode_tiers(world):
    hf, _fx, app = world
    h = _hash(app)
    ro = hf.ctx(app, Mode.READ_ONLY)
    for name in ("package_get", "combo_status", "data_summary"):
        _ok(ro, name)
    for name, args in (("package_patch", {"package_id": "pkg_a", "expected_manifest_hash": h}),
                       ("case_set", {"case_ids": ["bend_a_front"], "velocity_mm_s": 120.0,
                                     "expected_manifest_hash": h}),
                       ("data_import", {"case_id": "bend_a_front", "paths": ["/x.csv"], "expected_manifest_hash": h}),
                       ("scatter_make_cases", {"case_id": "bend_a_front", "expected_manifest_hash": h}),
                       ("combo_confirm", {"kind": "bend", "method_id": "m", "package_ids": ["pkg_a"],
                                          "expected_manifest_hash": h})):
        err = _err(ro, name, args)
        assert err["code"] == "POLICY_DENIED" and err["issues"][0]["path"] == "tool", name
        assert err["detail"]["reason"] == "MODE_TIER", name               # §9.4 1단계
    assist = hf.ctx(app, Mode.ASSIST)
    err = _err(assist, "combo_confirm", {"kind": "bend", "method_id": "m", "package_ids": ["pkg_a"],
                                         "expected_manifest_hash": h})
    assert err["code"] == "POLICY_DENIED"                          # R2는 operate만
    assert err["detail"] == {"reason": "MODE_TIER", "mode": "assist", "tier": "R2"}
    _ok(assist, "case_set", {"case_ids": ["bend_a_front"], "velocity_mm_s": 120.0, "expected_manifest_hash": h})
    assert _hash(app) != h


# ---------------------------------------------------------------- 조합(방법 × PKG)

def test_combo_status_preview_confirm_and_reconfirm(tmp_path, monkeypatch):
    hf = make_host(tmp_path, monkeypatch)
    cp = make_combo_project(tmp_path)
    app = hf.host.open_project(cp.root)
    links = app.recipe_links
    links.set_applies_to("bend", "bend_std", ["pkg_a"])          # pkg_b는 combo_confirm이 더한다
    ctx = hf.ctx(app, Mode.OPERATE)
    st = _ok(ctx, "combo_status")
    assert [(c["kind"], c["method_id"], c["package_id"], c["state"]) for c in st["combos"]] == [
        ("bend", "bend_std", "pkg_a", "unconfirmed")]
    assert st["combos"][0]["combo_id"] == "bend_std--pkg_a" and st["combos"][0]["cases_n"] == 2
    assert st["methods"][0] == {"kind": "bend", "method_id": "bend_std", "applies_to": ["pkg_a"], "issues_n": 0}
    assert st["stale_cases"] == [] and st["flags"] == []
    bad = _err(ctx, "combo_status", {"kind": "nope"})
    assert bad["code"] == "INVALID_INPUT" and bad["issues"][0]["path"] == "kind"
    assert _err(ctx, "model_preview", {"kind": "nope", "method_id": "bend_std", "package_id": "pkg_a"})["hint"] == [
        "combo_status"]
    assert _err(ctx, "model_preview", {"kind": "bend", "method_id": "zz", "package_id": "pkg_a"})["code"] == "NOT_FOUND"
    assert _err(ctx, "model_preview", {"kind": "bend", "method_id": "bend_std", "package_id": "pz"})["code"] == \
        "NOT_FOUND"

    before = sorted(p.relative_to(cp.root).as_posix() for p in cp.root.rglob("*") if ".runtime" not in p.parts)
    pv = _ok(ctx, "model_preview", {"kind": "bend", "method_id": "bend_std", "package_id": "pkg_b"})
    assert pv["ok"] is True and [m["case_id"] for m in pv["models"]] == ["bend_std:front", "bend_std:rear"]
    assert all(m["nodes_n"] > 0 and m["elements_n"] > 0 for m in pv["models"])
    assert pv["checks"] and all(c["passed"] for c in pv["checks"])
    after = sorted(p.relative_to(cp.root).as_posix() for p in cp.root.rglob("*")
                   if ".runtime" not in p.parts and p.name != "audit.jsonl")
    assert after == [x for x in before if not x.endswith("audit.jsonl")] or set(after) <= set(before) | {"agent"}

    # 메쉬 검사 실패는 오류가 아니라 ok: false + 실패한 검사(먼저)
    def bad_mesh(self, method_id, package_id, keys=None):
        raise MatfitError(ErrorCode.MESH_INVALID, "메쉬 검사 실패: min_jacobian",
                          issues=(Issue(ErrorCode.MESH_INVALID, "min_jacobian", "0.01 (한도 ≥ 0.2)"),))
    with monkeypatch.context() as mp:
        mp.setattr(type(app.bend_recipes), "preview_combo", bad_mesh)
        fail = _ok(ctx, "model_preview", {"kind": "bend", "method_id": "bend_std", "package_id": "pkg_a"})
    assert fail["ok"] is False and fail["models"] == []
    assert fail["checks"][0] == {"name": "min_jacobian", "passed": False, "detail": "0.01", "limit": "≥ 0.2",
                                 "case_id": "bend_std:front"}

    h0 = _hash(app)
    out = _ok(ctx, "combo_confirm", {"kind": "bend", "method_id": "bend_std", "package_ids": ["pkg_a", "pkg_b"],
                                     "expected_manifest_hash": h0})
    assert out["added_applies_to"] == ["pkg_b"]
    assert [(r["package_id"], r["combo_id"], r["ok"]) for r in out["results"]] == [
        ("pkg_a", "bend_std--pkg_a", True), ("pkg_b", "bend_std--pkg_b", True)]
    assert sorted(out["results"][0]["linked_case_ids"]) == ["bend_a_front", "bend_a_rear"]
    assert out["manifest_hash"] == _hash(app) != h0
    end = _end(cp.root, "combo_confirm")
    assert end["created"] == [{"kind": "combo", "ref": "bend_std--pkg_a"}, {"kind": "combo", "ref": "bend_std--pkg_b"}]
    assert {c["state"] for c in _ok(ctx, "combo_status", {"kind": "bend"})["combos"]} == {"confirmed"}
    # PKG 형상 변경 → 그 PKG 조합 재확정 필요, 연결된 케이스 STALE_RECIPE
    pp = _ok(ctx, "package_patch", {"package_id": "pkg_a", "layers": [{"index": 1, "thickness_mm": 0.45}],
                                    "expected_manifest_hash": out["manifest_hash"]})
    assert pp["stale_combos"] == [{"kind": "bend", "method_id": "bend_std", "state": "reconfirm"}]
    st2 = _ok(ctx, "combo_status")
    assert {(c["package_id"], c["state"]) for c in st2["combos"]} == {("pkg_a", "reconfirm"), ("pkg_b", "confirmed")}
    assert sorted(s["case_id"] for s in st2["stale_cases"]) == ["bend_a_front", "bend_a_rear"]
    assert {s["kind"] for s in st2["stale_cases"]} == {"bend"}
    assert st2["flags"] == ["STALE_RECIPE:bend_a_front", "STALE_RECIPE:bend_a_rear"]
    # 옛 해시 → CONFLICT(확정 안 함), 모르는 PKG → NOT_FOUND
    stale = _err(ctx, "combo_confirm", {"kind": "bend", "method_id": "bend_std", "package_ids": ["pkg_a"],
                                        "expected_manifest_hash": h0})
    assert stale["code"] == "CONFLICT"
    nf = _err(ctx, "combo_confirm", {"kind": "bend", "method_id": "bend_std", "package_ids": ["pkg_z"],
                                     "expected_manifest_hash": pp["manifest_hash"]})
    assert nf["code"] == "NOT_FOUND" and nf["issues"][0]["path"] == "package_ids[0]"
    again = _ok(ctx, "combo_confirm", {"kind": "bend", "method_id": "bend_std", "package_ids": ["pkg_a"],
                                       "expected_manifest_hash": pp["manifest_hash"]})
    assert again["added_applies_to"] == [] and again["results"][0]["ok"]
    assert _ok(ctx, "combo_status")["flags"] == []
    assert [r["package_id"] for r in _ok(ctx, "package_get")["packages"][0:1]] == ["pkg_a"]


def test_combo_confirm_failure_restores_applies_to_and_project(tmp_path, monkeypatch):
    """검증 뒤 수정(2026-12-18): 확정 도중 예외 → 더한 적용 PKG(방법 파일)와 project.json(케이스 연결)을 호출 전으로."""
    from ap_pkg_matfit.application.bend_recipes import method_path

    hf = make_host(tmp_path, monkeypatch)
    cp = make_combo_project(tmp_path)
    app = hf.host.open_project(cp.root)
    links = app.recipe_links
    links.set_applies_to("bend", "bend_std", ["pkg_a"])
    ctx = hf.ctx(app, Mode.OPERATE)
    method_file = cp.root.joinpath(*method_path("bend_std").split("/"))
    before = {"project": (cp.root / "project.json").read_bytes(), "method": method_file.read_bytes()}
    real = links.confirm_combos

    def flaky(kind, method_id, package_ids):
        real(kind, method_id, ["pkg_a"])                 # 앞 조합은 확정·케이스 연결(project.json 씀)
        raise MatfitError(ErrorCode.INTERNAL, "확정 도중 실패(시험)")
    monkeypatch.setattr(links, "confirm_combos", flaky)
    err = _err(ctx, "combo_confirm", {"kind": "bend", "method_id": "bend_std", "package_ids": ["pkg_a", "pkg_b"],
                                      "expected_manifest_hash": _hash(app)})
    assert err["code"] == "INTERNAL"
    assert (cp.root / "project.json").read_bytes() == before["project"]
    assert method_file.read_bytes() == before["method"]
    assert tuple(app.bend_recipes.applies_to("bend_std")) == ("pkg_a",)


def test_model_preview_rig(tmp_path, monkeypatch):
    hf = make_host(tmp_path, monkeypatch)
    cp = make_combo_project(tmp_path, chit=True)
    app = hf.host.open_project(cp.root)
    ctx = hf.ctx(app, Mode.READ_ONLY)
    st = _ok(ctx, "combo_status", {"kind": "rig"})
    assert {(c["method_id"], c["package_id"], c["state"]) for c in st["combos"]} == {
        ("chit_rear", "pkg_a", "unconfirmed"), ("chit_rear", "pkg_b", "unconfirmed")}
    pv = _ok(ctx, "model_preview", {"kind": "rig", "method_id": "chit_rear", "package_id": "pkg_a"})
    assert pv["models"][0]["model_id"] == "chit_rear--pkg_a" and pv["models"][0]["case_id"] is None
    assert pv["models"][0]["elements_n"] > 0 and isinstance(pv["ok"], bool) and pv["checks"]


# ---------------------------------------------------------------- 케이스 하중·종료 시간·마찰

def test_case_set_loads_end_time_friction(world, monkeypatch):
    hf, _fx, app = world
    ctx = hf.ctx(app, Mode.ASSIST)
    ps = app.project_service
    h0 = _hash(app)
    auto = ps.auto_end_time("bend_a_front")
    out = _ok(ctx, "case_set", {"case_ids": ["bend_a_front", "bend_a_rear"], "velocity_mm_s": 120.0,
                                "dt2ms_s": -1e-7, "friction_static": 0.2, "expected_manifest_hash": h0})
    assert out["changed"] == ["bend_a_front", "bend_a_rear"] and out["flags"] == []
    row = out["cases"][0]
    assert (row["velocity_mm_s"], row["dt2ms_s"], row["friction_static"], row["mass_g"]) == (120.0, -1e-7, 0.2, None)
    c = ps.load().case("bend_a_front")
    assert dict(c.load)["velocity"] == 120.0 and c.friction_static == 0.2 and not c.end_time_manual
    assert row["end_time_auto_s"] == pytest.approx(ps.auto_end_time("bend_a_front")) and auto is not None
    # 직접 종료 시간: 자동값과 다르면 NONDEFAULT_END_TIME, 화면 값(4 유효숫자) 다시 적기는 기본
    t = float(row["end_time_auto_s"])
    man = _ok(ctx, "case_set", {"case_ids": ["bend_a_front"], "end_time_s": t * 2.0,
                                "expected_manifest_hash": out["manifest_hash"]})
    assert man["cases"][0]["end_time_manual"] and man["flags"] == ["NONDEFAULT_END_TIME:bend_a_front"]
    near = _ok(ctx, "case_set", {"case_ids": ["bend_a_front"], "end_time_s": float(f"{t:.4g}"),
                                 "expected_manifest_hash": man["manifest_hash"]})
    assert near["flags"] == []
    back = _ok(ctx, "case_set", {"case_ids": ["bend_a_front"], "end_time_auto": True,
                                 "expected_manifest_hash": near["manifest_hash"]})
    assert not back["cases"][0]["end_time_manual"] and back["cases"][0]["end_time_s"] == pytest.approx(t)
    # 질량 g → ton 저장(충격 시험만)
    imp = _ok(ctx, "case_set", {"case_ids": ["impact_a_30"], "mass_g": 25.0,
                                "expected_manifest_hash": back["manifest_hash"]})
    assert imp["cases"][0]["mass_g"] == pytest.approx(25.0)
    assert dict(ps.load().case("impact_a_30").load)["mass"] == pytest.approx(25.0e-6)
    h = imp["manifest_hash"]
    # 하나라도 틀리면 아무것도 안 씀: 굽힘 + 충격 케이스에 마찰(충격은 마찰 불가), 굽힘에 질량, 둘 다 준 종료 시간,
    # 바꿀 칸 없음, 없는 케이스
    for args, code in (({"case_ids": ["bend_a_front", "impact_a_30"], "velocity_mm_s": 99.0,
                         "friction_static": 0.3}, "INVALID_INPUT"),
                       ({"case_ids": ["bend_a_front"], "mass_g": 10.0}, "INVALID_INPUT"),
                       ({"case_ids": ["bend_a_front"], "end_time_s": 0.01, "end_time_auto": True}, "INVALID_INPUT"),
                       ({"case_ids": ["bend_a_front"], "friction_dynamic": 0.1}, "INVALID_INPUT"),
                       ({"case_ids": ["bend_a_front"], "friction_static": 1.5}, "INVALID_INPUT"),
                       ({"case_ids": ["bend_a_front"]}, "INVALID_INPUT"),
                       ({"case_ids": ["bend_a_front", "nope"], "velocity_mm_s": 99.0}, "NOT_FOUND")):
        err = _err(ctx, "case_set", {**args, "expected_manifest_hash": h})
        assert err["code"] == code, args
        assert _hash(app) == h
    # 서비스 도중 실패(하중은 이미 씀) → 처음 project.json으로 되돌림
    def boom(*a, **k):
        raise MatfitError(ErrorCode.INVALID_INPUT, "마찰 저장 실패(시험)")
    monkeypatch.setattr(ps, "set_friction", boom)
    err = _err(ctx, "case_set", {"case_ids": ["bend_a_front"], "velocity_mm_s": 77.0, "friction_static": 0.1,
                                 "expected_manifest_hash": h})
    assert err["code"] == "INVALID_INPUT" and _hash(app) == h
    assert dict(ps.load().case("bend_a_front").load)["velocity"] == 120.0


def test_project_switched_and_stale_hash(world, tmp_path):
    hf, fx, _app = world
    copy = tmp_path / "copy"
    shutil.copytree(fx.root, copy, ignore=shutil.ignore_patterns(".runtime", "agent"))
    ws = hf.workspace()
    ctx = hf.ctx(workspace=ws)
    ha = _ok(ctx, "project_open", {"path": str(fx.root)})["manifest_hash"]
    ws.open(copy)                                    # 복사본으로 전환(해시 값은 같다)
    for name, args in (("case_set", {"case_ids": ["bend_a_front"], "velocity_mm_s": 130.0}),
                       ("package_patch", {"package_id": "pkg_a", "width_mm": 2.5}),
                       ("data_import", {"case_id": "bend_a_front", "paths": [str(copy / "x.csv")]}),
                       ("scatter_make_cases", {"case_id": "bend_a_front"})):
        err = _err(ctx, name, {**args, "expected_manifest_hash": ha})
        assert err["code"] == "CONFLICT" and err["detail"]["reason"] == "project_switched", name
        assert err["detail"]["project_root"] == str(copy.resolve())
    a_bytes = (fx.root / "project.json").read_bytes()
    hb = _ok(ctx, "project_overview")["manifest_hash"]
    assert hb == ha                                  # 값은 같아도 전환 뒤 발급된 해시만 받는다
    _ok(ctx, "case_set", {"case_ids": ["bend_a_front"], "velocity_mm_s": 130.0, "expected_manifest_hash": hb})
    assert (fx.root / "project.json").read_bytes() == a_bytes
    assert dict(ws.require().project_service.load().case("bend_a_front").load)["velocity"] == 130.0


# ---------------------------------------------------------------- 데이터

def _write_csv(path: Path, x: np.ndarray, y: np.ndarray, header: str = "Stroke (mm),Load (N)") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [header] + [f"{a:.6g},{b:.6g}" for a, b in zip(x, y)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _replicate_files(app, folder: Path, scales=(0.8, 1.0, 1.25, 1.05)) -> list[Path]:
    base = app.project_service.dataset_curves("bend_a_front")[0]
    return [_write_csv(folder / f"rep{i + 1}.csv", base.x, base.y * s) for i, s in enumerate(scales)]


def _add_case(app, cid: str) -> None:
    app.project_service.add_case(CaseSpec(cid, "spec_a", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                                          _BEND), join_stages=False)


def test_data_preview_import_summary_scatter(world, tmp_path):
    hf, fx, app = world
    ctx = hf.ctx(app, Mode.ASSIST)
    _add_case(app, "bend_new")
    _add_case(app, "bend_new2")
    files = _replicate_files(app, fx.root / "incoming")
    outside = _replicate_files(app, tmp_path / "outside")
    # 목록: 데이터 없는 케이스는 NO_DATA
    lst = _ok(ctx, "data_summary")
    rows = {r["case_id"]: r for r in lst["cases"]}
    assert rows["bend_new"]["replicates_n"] == 0 and rows["bend_new"]["flags"] == ["NO_DATA:bend_new"]
    assert rows["bend_a_front"]["replicates_n"] == 2 and rows["bend_a_front"]["x_kind"] == "displacement"
    assert "NO_DATA:bend_new" in lst["flags"]
    one = _ok(ctx, "data_summary", {"case_id": "bend_a_front"})
    assert one["cov_pct"] is None and len(one["replicates"]) == 2 and one["x_unit"] == "mm"   # 반복 2개
    assert _err(ctx, "data_summary", {"case_id": "nope"})["code"] == "NOT_FOUND"

    # 미리보기: 허용 밖 → INPUT_DIR, 프로젝트 안 → 추천 매핑, 파일 글은 untrusted 아래
    den = _err(ctx, "data_preview_table", {"path": str(outside[0])})
    assert den["code"] == "POLICY_DENIED" and den["detail"]["reason"] == "INPUT_DIR"
    assert den["hint"] == ["request_human_action"]
    pv = _ok(ctx, "data_preview_table", {"path": str(files[0]), "case_id": "bend_new"})
    assert pv["mapping"] == {"x_column": "Stroke (mm)", "y_column": "Load (N)", "x_kind": "displacement",
                             "x_unit": "mm", "y_unit": "N", "sign_x": 1.0, "sign_y": 1.0}
    assert pv["untrusted"]["header"] == ["Stroke (mm)", "Load (N)"] and pv["untrusted"]["file"] == "rep1.csv"
    assert pv["trim"]["n_raw"] == pv["rows_n"] and pv["issues"] == []
    assert pv["x_range"][0] == pytest.approx(0.0, abs=1e-6)
    wrong = _ok(ctx, "data_preview_table", {"path": str(files[0]), "x_column": "zzz", "y_column": "Load (N)",
                                            "x_kind": "displacement"})
    assert [i["path"] for i in wrong["issues"]][:1] == ["x_column"]
    assert all("Stroke" not in i["message"] for i in wrong["issues"])          # 머리글 글은 메시지에 없다
    half = _err(ctx, "data_preview_table", {"path": str(files[0]), "x_column": "Stroke (mm)"})
    assert half["code"] == "INVALID_INPUT" and half["hint"] == ["data_preview_table"]

    # 등록: 허용 밖 → INPUT_DIR(아무것도 안 씀), 옛 해시 → CONFLICT, 데이터 있는 케이스 → HUMAN_ONLY
    h0 = _hash(app)
    den2 = _err(ctx, "data_import", {"case_id": "bend_new", "paths": [str(files[0]), str(outside[1])],
                                     "expected_manifest_hash": h0})
    assert den2["code"] == "POLICY_DENIED" and den2["detail"]["reason"] == "INPUT_DIR" and _hash(app) == h0
    assert not (fx.root / "inputs" / "raw").exists() or not any(
        "rep1.csv" in p.name for p in (fx.root / "inputs" / "raw").rglob("*"))
    human = _err(ctx, "data_import", {"case_id": "bend_a_front", "paths": [str(files[0])],
                                      "expected_manifest_hash": h0})
    assert human["code"] == "POLICY_DENIED" and human["detail"]["reason"] == "HUMAN_ONLY"
    assert human["hint"] == ["request_human_action"]
    col = _err(ctx, "data_import", {"case_id": "bend_new", "paths": [str(files[0])], "x_column": "zz",
                                    "y_column": "Load (N)", "x_kind": "displacement", "expected_manifest_hash": h0})
    assert col["code"] == "INVALID_INPUT" and "Stroke" not in col["message"] and _hash(app) == h0
    imp = _ok(ctx, "data_import", {"case_id": "bend_new", "paths": [str(p) for p in files],
                                   "expected_manifest_hash": h0})
    assert imp["replicates_n"] == 4 and len(imp["trims"]) == 4 and imp["dataset_id"].startswith("ds-")
    assert imp["trims"][0]["end_index"] == imp["trims"][0]["recommended_end_index"]
    assert "HIGH_SCATTER:bend_new" in imp["flags"] and imp["end_time_s"] is not None
    assert imp["manifest_hash"] == _hash(app) != h0
    assert app.project_service.load().case("bend_new").dataset_id == imp["dataset_id"]
    assert _end(fx.root, "data_import")["created"] == [{"kind": "dataset", "ref": imp["dataset_id"]}]
    again = _err(ctx, "data_import", {"case_id": "bend_new", "paths": [str(files[0])],
                                      "expected_manifest_hash": imp["manifest_hash"]})
    assert again["detail"]["reason"] == "HUMAN_ONLY"
    # 정책 input_dirs에 적으면 밖 폴더도 읽는다
    hf.write_policy({"v": 1, "input_dirs": [str(tmp_path / "outside")]})
    imp2 = _ok(ctx, "data_import", {"case_id": "bend_new2", "paths": [str(outside[0])], "end_indices": [20],
                                    "update_end_time": False, "expected_manifest_hash": imp["manifest_hash"]})
    assert imp2["replicates_n"] == 1 and imp2["trims"][0]["end_index"] == 20

    summ = _ok(ctx, "data_summary", {"case_id": "bend_new"})
    assert summ["replicates_n"] == 4 and summ["features_n"] == 4 and summ["cov_pct"]["peak_load"] > 10.0
    assert summ["flags"] == ["HIGH_SCATTER:bend_new"]

    # 산포 대표 케이스: 새로만, 이미 있으면 HUMAN_ONLY, 데이터 없는 케이스 → INVALID_INPUT
    h = imp2["manifest_hash"]
    sc = _ok(ctx, "scatter_make_cases", {"case_id": "bend_new", "expected_manifest_hash": h})
    assert sc["created_cases"] == ["bend_new_p05", "bend_new_p50", "bend_new_p95"] and sc["replicates_n"] == 4
    assert {f["name"] for f in sc["features"]} >= {"peak_load", "stiffness"} and sc["family"]
    m = app.project_service.load()
    assert all(m.case(c) is not None and m.case(c).dataset_id for c in sc["created_cases"])
    created = _end(fx.root, "scatter_make_cases")["created"]
    assert [c["ref"] for c in created if c["kind"] == "case"] == sc["created_cases"]
    assert len([c for c in created if c["kind"] == "dataset"]) == 3
    dup = _err(ctx, "scatter_make_cases", {"case_id": "bend_new", "quantiles": [0.5],
                                           "expected_manifest_hash": sc["manifest_hash"]})
    assert dup["code"] == "POLICY_DENIED" and dup["detail"]["reason"] == "HUMAN_ONLY"
    assert _hash(app) == sc["manifest_hash"]
    _add_case(app, "bend_new3")
    h3 = _hash(app)
    nodata = _err(ctx, "scatter_make_cases", {"case_id": "bend_new3", "expected_manifest_hash": h3})
    assert nodata["code"] == "INVALID_INPUT" and nodata["hint"] == ["data_summary"]
    few = _err(ctx, "scatter_make_cases", {"case_id": "bend_new", "quantiles": [0.25], "exclude": ["r01", "r02"],
                                           "expected_manifest_hash": h3})
    assert few["code"] == "INVALID_INPUT" and _hash(app) == h3


def test_data_toe_is_reported_and_removed_only_when_asked(world):
    """굽힘 데이터의 처음 휜 구간: 미리보기가 찾은 폭을 알리고, `remove_toe`를 준 등록만 없앤다."""
    hf, fx, app = world
    ctx = hf.ctx(app, Mode.ASSIST)
    src = toe_csv(fx.root / "toe.csv")
    assert _ok(ctx, "data_preview_table", {"path": str(src)})["toe"] is None        # 케이스를 모르면 시험도 모른다
    toe = _ok(ctx, "data_preview_table", {"path": str(src), "case_id": "bend_a_front"})["toe"]
    assert toe["status"] == "found" and toe["shift_mm"] == pytest.approx(0.06, abs=0.003) and 0.08 < toe["line_from_mm"] < 0.16
    trims = []
    for cid, extra in (("bend_new", {}), ("bend_new2", {"remove_toe": True})):
        _add_case(app, cid)
        trims += _ok(ctx, "data_import", {"case_id": cid, "paths": [str(src)], "expected_manifest_hash": _hash(app), **extra})["trims"]
    assert "toe" not in trims[0] and (trims[1]["toe"], trims[1]["toe_mm"]) == ("found", toe["shift_mm"])
    assert app.project_service.toe_shifts("bend_new") == () and len(app.project_service.toe_shifts("bend_new2")) == 1


def test_scatter_failure_restores_project(world, monkeypatch):
    hf, fx, app = world
    ctx = hf.ctx(app, Mode.ASSIST)
    _add_case(app, "bend_new")
    files = _replicate_files(app, fx.root / "incoming")
    imp = _ok(ctx, "data_import", {"case_id": "bend_new", "paths": [str(p) for p in files],
                                   "expected_manifest_hash": _hash(app)})
    real = app.project_service.register_curves
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise MatfitError(ErrorCode.INVALID_INPUT, "두 번째 대표 곡선 등록 실패(시험)")
        return real(*a, **k)
    monkeypatch.setattr(app.project_service, "register_curves", flaky)
    err = _err(ctx, "scatter_make_cases", {"case_id": "bend_new", "expected_manifest_hash": imp["manifest_hash"]})
    assert err["code"] == "INVALID_INPUT" and _hash(app) == imp["manifest_hash"]
    assert app.project_service.load().case("bend_new_p05") is None
    # 다시 하면 된다. sigma를 주면 화면과 같은 ±kσ·중앙 케이스
    sc = _ok(ctx, "scatter_make_cases", {"case_id": "bend_new", "sigma": 3, "expected_manifest_hash": imp["manifest_hash"]})
    assert sc["created_cases"] == ["bend_new_lo3s", "bend_new_p50", "bend_new_hi3s"] and "시험 4개의 범위" in sc["notes"][0]


# ---------------------------------------------------------------- 계획·결과(P4 통합 뒤): bounds_set 병합, result_export

def test_bounds_set_merges_and_marks_nondefault(world):
    hf, fx, app = world
    ctx = hf.ctx(app, Mode.ASSIST)
    rows0 = {r["key"]: r for r in _ok(ctx, "fit_key_options", {"role": "static"})["keys"]}
    assert rows0["die.static_e"]["nondefault"] is True                  # 시험 프로젝트는 사용자 범위가 있다
    # 지우기 → 자동 범위(기본), 다른 키의 사용자 범위는 그대로(병합)
    out = _ok(ctx, "bounds_set", {"clear_bounds": ["die.static_e"], "expected_manifest_hash": _hash(app)})
    rows = {r["key"]: r for r in out["bounds"]}
    assert out["changed"] == ["die.static_e"] and rows["die.static_e"]["nondefault"] is False
    assert "NONDEFAULT_BOUNDS:die.static_e" not in out["flags"]
    kept = dict((k, (lo, hi)) for k, lo, hi in app.project_service.load().search_bounds)
    assert "die.static_e" not in kept and kept["emc.static_e"] == (1.5e4, 2.5e4)
    # 덮어쓰기 → 기본과 다름(NONDEFAULT_BOUNDS), 같은 값 다시 → changed 없음·해시 그대로
    out2 = _ok(ctx, "bounds_set", {"bounds": [{"key": "die.static_e", "lower": 1.1e5, "upper": 1.5e5}],
                                   "expected_manifest_hash": out["manifest_hash"]})
    assert out2["changed"] == ["die.static_e"] and "NONDEFAULT_BOUNDS:die.static_e" in out2["flags"]
    assert {r["key"]: r for r in out2["bounds"]}["die.static_e"]["nondefault"] is True
    kept = dict((k, (lo, hi)) for k, lo, hi in app.project_service.load().search_bounds)
    assert kept["die.static_e"] == (1.1e5, 1.5e5) and kept["emc.static_e"] == (1.5e4, 2.5e4)
    same = _ok(ctx, "bounds_set", {"bounds": [{"key": "die.static_e", "lower": 1.1e5, "upper": 1.5e5}],
                                   "expected_manifest_hash": out2["manifest_hash"]})
    assert same["changed"] == [] and same["manifest_hash"] == out2["manifest_hash"]
    both = _err(ctx, "bounds_set", {"bounds": [{"key": "die.static_e", "lower": 1.0e5, "upper": 1.5e5}],
                                    "clear_bounds": ["die.static_e"], "expected_manifest_hash": _hash(app)})
    assert both["code"] == "INVALID_INPUT" and _hash(app) == out2["manifest_hash"]


def test_result_export_of_human_run(world):
    """`result_export`(R1)는 사람이 제출한 실행도 내보낸다(출처 export.json `created_by` = 에이전트 세션)."""
    hf, fx, app = world
    from ap_pkg_matfit.application.run_service import RunRequest

    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == rid
    ctx = hf.ctx(app, Mode.ASSIST)
    before = (fx.root / "project.json").read_bytes()
    out = _ok(ctx, "result_export", {"run_id": rid, "case_ids": ["bend_a_front"]})
    assert out["export_dir"] == f"runs/{rid}/exports/0001" and out["project_root"] == str(fx.root.resolve())
    names = [f["path"] for f in out["files"]]
    assert names == ["report.html", "parameters.csv", "metrics.csv", "specimen_load.csv", "curves/bend_a_front.csv"]
    meta = json.loads((fx.root / out["export_dir"] / "export.json").read_text(encoding="utf-8"))
    assert meta["created_by"] == out["created_by"] and meta["created_by"].startswith("agent:")
    assert (fx.root / "project.json").read_bytes() == before and out["manifest_hash"] == _hash(app)
    assert not (fx.root / "runs" / rid / "agent.json").exists()            # 실행 출처는 그대로(사람 실행)
    assert _err(hf.ctx(app, Mode.READ_ONLY), "result_export", {"run_id": rid})["code"] == "POLICY_DENIED"


# ---------------------------------------------------------------- 열린 프로젝트 없이

def test_tools_without_open_project(tmp_path, monkeypatch):
    """§9.3.6: 열린 프로젝트 없이 A2 프로젝트 도구 23개 각각 → INVALID_STATE + hint project_recent·project_open(R1·R2는
    감사 두 줄이 사용자 설정 폴더). request_human_action은 프로젝트 없이 성공(`project_root: null`)."""
    hf = make_host(tmp_path, monkeypatch)
    ctx = hf.ctx()
    h = "0" * 64
    args = {"package_get": {}, "package_patch": {"package_id": "p", "expected_manifest_hash": h},
            "model_preview": {"kind": "bend", "method_id": "m", "package_id": "p"}, "combo_status": {},
            "combo_confirm": {"kind": "bend", "method_id": "m", "package_ids": ["p"], "expected_manifest_hash": h},
            "case_set": {"case_ids": ["c"], "velocity_mm_s": 1.0, "expected_manifest_hash": h},
            "data_summary": {}, "data_preview_table": {"path": str(tmp_path / "x.csv")},
            "data_import": {"case_id": "c", "paths": [str(tmp_path / "x.csv")], "expected_manifest_hash": h},
            "scatter_make_cases": {"case_id": "c", "expected_manifest_hash": h},
            "fit_key_options": {"role": "static"},
            "bounds_set": {"clear_bounds": ["die.static_e"], "expected_manifest_hash": h},
            "plan_draft": {"recipe_id": "x", "stages": [{"stage_id": "s1", "test": "bending.3point@1",
                                                         "material_keys": "die.static_e"}],
                           "expected_manifest_hash": h},
            "plan_validate": {"recipe_path": "recipes/x.yaml"},
            "run_submit": {"recipe_path": "recipes/x.yaml", "expected_manifest_hash": h},
            "run_cancel": {"run_id": "run-x"}, "run_resume": {"run_id": "run-x"},
            "run_continue_preview": {"run_id": "run-x", "stage_id": "s1"},
            "run_continue": {"run_id": "run-x", "stage_id": "s1", "expected_manifest_hash": h},
            "run_confirm_lock": {"run_id": "run-x", "stage_id": "s1"}, "verify_grid": {},
            "verify_submit": {"expected_manifest_hash": h}, "result_export": {"run_id": "run-x"}}
    assert set(args) == set(A2_PROJECT_TOOLS) and len(args) == 23
    for name, a in args.items():
        err = _err(ctx, name, a)
        assert err["code"] == "INVALID_STATE" and err["hint"] == ["project_recent", "project_open"], name
    recs = _audit(hf.settings_dir)
    for name in A2_PROJECT_TOOLS:
        lines = [r for r in recs if r["tool"] == name]
        tier = REG.get(name).tier.name
        assert len(lines) == (1 if tier == "R0" else 2), name
        assert all(r["project_root"] is None and r["code"] in (None, "INVALID_STATE") for r in lines)
        if len(lines) == 2:
            assert lines[0]["seq"] == lines[1]["seq"] and [r["phase"] for r in lines] == ["start", "end"]
    req = _ok(ctx, "request_human_action", {"kind": "setup", "summary": "새 프로젝트 폴더를 정해 주세요"})
    assert req["project_root"] is None and req["state"] == "pending"
    assert Path(req["path"]).is_file() and hf.settings_dir in Path(req["path"]).parents
