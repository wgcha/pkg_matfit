"""단계 20 A2 E2E(§9.12 `test_agent_e2e_a2`, P4): 프로젝트 없이 시작한 작업 공간에서 `operate` 모드·전체 도구 묶음으로,
**도구 호출만으로**(서비스 직접 호출 없음, worker만 `run_once`) 2. 모델 → 5. 실행 → 6. 결과까지 간다.

정책: `project_dirs` = tmp 프로젝트 부모, `input_dirs` = 시험 CSV 폴더. 시험 CSV는 굽힘 템플릿 케이스의 Mock 참값
곡선(합성 값, `agent_project.bend_csvs`).

흐름: server_info → project_recent → project_create(bending_3point, profile_id = mock_test) → project_overview →
package_get/package_patch → combo_status → model_preview → combo_confirm → data_preview_table/data_import →
data_summary → case_set → fit_key_options → bounds_set → plan_draft → plan_validate → run_submit →
`app.worker.run_once()` → run_wait → result_run_digest/result_stage_digest(`NONDEFAULT_BOUNDS:<key>`) →
result_export → journal_note. 끝에 두 번째 프로젝트를 project_open → 첫 프로젝트 해시로 bounds_set →
CONFLICT `project_switched`.

확인: R1 이상 호출마다 감사 시작·끝 두 줄(같은 seq), manifest_hash 사슬(쓰기 결과의 해시 = 다음 쓰기의 기대 해시 =
지금 project.json), project_create 뒤 바뀐 프로젝트 파일은 허용 경로뿐, 사용자 설정 폴더는 `agent/`와 `settings.json`
뿐."""
from __future__ import annotations

import hashlib
from pathlib import Path

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.spec import Tier
from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
from tests.fixtures.agent_project import REG, agent_world, audit_lines, bend_csvs
from tests.fixtures.make_project import make_project

ALLOWED = ("project.json", "recipes/agent_", "inputs/raw/", "inputs/normalized/", "bend_recipes/", "test_recipes/",
           "runs/", "agent/", ".runtime/")
CASES = ("bend_a_front", "bend_a_rear")


def _tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(root).rglob("*")) if p.is_file()}


def _changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def test_agent_drives_model_to_results(tmp_path, monkeypatch):
    # 전역 시험기 라이브러리(기본 = 사용자 설정 폴더/library)는 App을 만들 때 프로그램이 내장 시험기를 맞춰 두는 곳이라
    # (GUI도 같음 — "agent/·settings.json만" 규칙의 허용 예외, 결정 2026-12-18) 시험 위생상 따로 두고, 끝에 내장 사본 말고는
    # 바뀌지 않았는지만 본다
    library = tmp_path / "global_library"
    monkeypatch.setenv(LIBRARY_ENV, str(library))
    parent = tmp_path / "projects"
    parent.mkdir()
    incoming = tmp_path / "incoming"
    csvs = bend_csvs(incoming, tmp_path / "scratch")
    assert sorted(csvs) == list(CASES)
    w = agent_world(tmp_path, monkeypatch, project=False,
                    policy={"v": 1, "project_dirs": [str(parent)], "input_dirs": [str(incoming)]})
    settings_before = _tree(w.settings_dir)
    called: list[str] = []

    def ok(name: str, args: dict | None = None) -> dict:
        called.append(name)
        return w.ok(name, args)

    # ---- 시작(프로젝트 없음)
    info = ok("server_info")
    assert info["project_root"] is None and info["tools"] == 51 and info["toolset_version"] == TOOLSET_VERSION
    assert info["mode"] == "operate"
    assert ok("project_recent")["current"] is None

    # ---- 새 프로젝트
    cr = ok("project_create", {"parent_dir": str(parent), "project_id": "e2e_demo", "template_id": "bending_3point",
                               "name": "E2E demo", "profile_id": "mock_test"})
    root = Path(cr["project_root"])
    assert root == (parent / "e2e_demo").resolve() and w.root == root
    h = cr["manifest_hash"]
    after_create = _tree(root)
    ov = ok("project_overview")
    assert ov["manifest_hash"] == h

    def write(name: str, args: dict, *, changes: bool = True) -> dict:
        nonlocal h
        out = ok(name, {**args, "expected_manifest_hash": h})
        assert out["manifest_hash"] == w.hash(), name                   # 결과 해시 = 지금 project.json
        assert (out["manifest_hash"] != h) == changes, name             # 사슬: 바꾼 쓰기만 해시가 바뀐다
        h = out["manifest_hash"]
        return out

    # ---- 2. 모델: PKG·시험 레시피(조합) 확정
    pkg = ok("package_get", {"package_id": "pkg_a"})
    assert [la["material"] for la in pkg["layers"]] == ["die", "emc"]
    same = write("package_patch", {"package_id": "pkg_a", "width_mm": pkg["width_mm"]}, changes=False)
    assert same["changed"] == []
    st = ok("combo_status")
    combo = next(r for r in st["combos"] if r["method_id"] == "bend_std" and r["package_id"] == "pkg_a")
    assert combo["state"] != "confirmed"
    pv = ok("model_preview", {"kind": "bend", "method_id": "bend_std", "package_id": "pkg_a"})
    assert pv["package_id"] == "pkg_a"
    conf = write("combo_confirm", {"kind": "bend", "method_id": "bend_std", "package_ids": ["pkg_a"]})
    assert conf["results"][0]["ok"] and sorted(conf["results"][0]["linked_case_ids"]) == list(CASES)

    # ---- 3. 시험 데이터·케이스
    first = csvs["bend_a_front"][0]
    tbl = ok("data_preview_table", {"path": str(first), "case_id": "bend_a_front"})
    assert tbl["mapping"]["x_kind"] == "displacement" and tbl["untrusted"]["file"] == first.name
    for cid in CASES:
        imp = write("data_import", {"case_id": cid, "paths": [str(p) for p in csvs[cid]]})
        assert imp["replicates_n"] == 3
    summ = ok("data_summary")
    rows = {r["case_id"]: r for r in summ["cases"]}
    assert all(rows[c]["replicates_n"] == 3 for c in CASES)
    cs = write("case_set", {"case_ids": list(CASES), "velocity_mm_s": 100.0}, changes=False)
    assert cs["changed"] == [] and [r["case_id"] for r in cs["cases"]] == list(CASES)

    # ---- 4. 해석 계획 › 최적화
    keys = ok("fit_key_options", {"role": "static"})
    by_key = {k["key"]: k for k in keys["keys"]}
    assert {"die.static_e", "emc.static_e"} <= set(by_key)
    bs = write("bounds_set", {"bounds": [{"key": "die.static_e", "lower": 1.0e5, "upper": 1.6e5}]})
    assert "NONDEFAULT_BOUNDS:die.static_e" in bs["flags"]
    draft = write("plan_draft", {"recipe_id": "e2e", "stages": [
        {"stage_id": "static_fit", "test": "bending.3point@1", "material_keys": "die.static_e, emc.static_e",
         "max_evaluations": 8}]}, changes=False)                      # 레시피 파일만 씀(project.json 그대로)
    recipe = draft["recipe_path"]
    assert recipe == "recipes/agent_e2e.yaml"
    val = ok("plan_validate", {"recipe_path": recipe})
    assert val["valid"] and val["estimate"]["jobs"] == 8 * len(CASES) and val["policy"]["verdict"] == "allowed"
    assert "NONDEFAULT_BOUNDS:die.static_e" in val["flags"]

    # ---- 5. 실행
    sub = ok("run_submit", {"recipe_path": recipe, "expected_manifest_hash": h})
    rid = sub["run_id"]
    assert sub["policy"]["verdict"] == "allowed" and "NONDEFAULT_BOUNDS:die.static_e" in sub["flags"]
    assert sub["manifest_hash"] == w.hash()
    h = sub["manifest_hash"]
    assert w.app.worker.run_once() == rid
    wait = ok("run_wait", {"run_id": rid, "timeout_s": 0})
    assert wait["finished"] is True and wait["status"] == "succeeded"

    # ---- 6. 결과
    dig = ok("result_run_digest", {"run_id": rid})
    assert "NONDEFAULT_BOUNDS:die.static_e" in dig["flags"]
    sd = ok("result_stage_digest", {"run_id": rid, "stage_id": "static_fit"})
    assert "NONDEFAULT_BOUNDS:die.static_e" in sd["flags"] and sd["best"] is not None
    ex = ok("result_export", {"run_id": rid})
    assert ex["export_dir"] == f"runs/{rid}/exports/0001"
    assert {f["path"] for f in ex["files"]} >= {"report.html", "curves/bend_a_front.csv", "curves/bend_a_rear.csv"}
    note = ok("journal_note", {"text": "E2E: 정적 Stage 완료, 내보내기 0001", "kind": "handoff",
                               "goal": "정적 물성 피팅", "next_step": "사람 검토"})
    assert note["note_no"] == 1 and note["state"]["goal"] == "정적 물성 피팅"

    # ---- 감사: R1 이상은 시작·끝 두 줄(같은 seq), R0은 한 줄
    recs = audit_lines(w.settings_dir) + audit_lines(root)
    for name in set(called):
        lines = [r for r in recs if r["tool"] == name]
        assert lines, name
        if REG.get(name).tier >= Tier.R1:
            by_seq: dict[int, list] = {}
            for r in lines:
                by_seq.setdefault(r["seq"], []).append(r.get("phase"))
            assert all(v == ["start", "end"] for v in by_seq.values()), (name, by_seq)
            assert len(by_seq) == called.count(name), name
        else:
            assert all(r.get("phase") in (None, "") for r in lines) and len(lines) == called.count(name), name
    assert [r["tool"] for r in audit_lines(w.settings_dir)] == [
        "server_info", "project_recent", "project_create", "project_create"]
    assert sorted({r["seq"] for r in recs}) == list(range(1, len(called) + 1))      # 한 세션, 순번 이어짐

    # ---- 바뀐 파일: 프로젝트는 허용 경로만, 사용자 설정 폴더는 agent/·settings.json만
    changed = _changed(after_create, _tree(root))
    bad = [p for p in changed if not p.startswith(ALLOWED)]
    assert not bad, bad
    assert "project.json" in changed and "recipes/agent_e2e.yaml" in changed
    assert any(p.startswith("inputs/raw/") for p in changed) and any(p.startswith(f"runs/{rid}/") for p in changed)
    user_changed = _changed(settings_before, _tree(w.settings_dir))
    assert user_changed and all(p.startswith("agent/") or p == "settings.json" for p in user_changed), user_changed
    assert "settings.json" in user_changed                                  # GUI 최근 목록 맨 앞에 새 프로젝트
    assert all(p.startswith("builtin/") for p in _tree(library)), sorted(_tree(library))

    # ---- 두 번째 프로젝트로 전환 → 첫 프로젝트 해시는 project_switched
    second = make_project(tmp_path / "second")
    sw = w.ok("project_open", {"path": str(second.root)})
    assert sw["previous"] == str(root)
    err = w.err("bounds_set", {"bounds": [{"key": "die.static_e", "lower": 1.1e5, "upper": 1.5e5}],
                               "expected_manifest_hash": h})
    assert err["code"] == "CONFLICT" and err["detail"]["reason"] == "project_switched"
    assert err["hint"] == ["project_overview"]
    assert w.err("result_run_digest", {"run_id": rid})["code"] == "NOT_FOUND"
