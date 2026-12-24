"""CLI 통합: 임시 프로젝트(mock_test)로 명령 흐름과 종료 코드 규칙을 확인한다."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.cli import EXIT_CODES, build_parser, main
from ap_pkg_matfit.domain.errors import ErrorCode
from tests.fixtures.cards import EMC, card_text, write_card_folder
from tests.fixtures.make_project import write_config_profile

RECIPE = "recipes/standard_2stage.yaml"


def run(root, *argv: str) -> int:
    return main(["--project", str(root), *argv])


def submit(project) -> str:
    return _last(project, "run", "submit", RECIPE)


def _last(project, *argv: str) -> str:
    import io
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = run(project.root, *argv)
    assert code == 0
    return buf.getvalue().strip().splitlines()[-1]


def test_parser_accepts_all_subcommands():
    p = build_parser()
    for argv in (["project", "init", "--id", "a", "--name", "n"],
                 ["data", "import", "--case", "c", "--mapping", "m.json", "--qc-group", "g",
                  "--qc-values", "1,2", "f.csv"],
                 ["recipe", "validate", "r.yaml"], ["run", "submit", "r.yaml", "--model-only", "--cases", "a,b"],
                 ["run", "status", "R"], ["run", "events", "R", "--after", "3"], ["run", "cancel", "R"],
                 ["run", "resume", "R"], ["worker", "--once", "--poll-interval", "1", "--max-idle", "2"],
                 ["approve", "R", "--verdict", "approved", "--reviewer", "x", "--reason", "y", "--result-hash", "h"],
                 ["publish", "R", "--archive"], ["library", "list", "--model", "m", "--source", "s", "--text", "t"],
                 ["library", "import", "card.k", "--meta", "m.json"], ["library", "import", "--folder", "d"],
                 ["library", "import", "--from-run", "R"], ["study", "run", "s.json"], ["gui"],
                 ["--json", "--project", "p", "--profile", "x", "run", "status", "R"],
                 ["run", "status", "R", "--json", "--project", "p"], ["tools", "list"], ["tools", "schema", "run_list"],
                 ["tools", "call", "run_status", "--args", "{}", "--mode", "assist", "--client", "c"],
                 ["tools", "call", "run_list", "--args-file", "a.json"]):
        assert p.parse_args(argv).func


def test_usage_error_is_2(capsys):
    assert main(["run", "bogus"]) == 2
    assert main([]) == 2


def test_exit_code_table():
    assert EXIT_CODES[ErrorCode.INTERNAL] == 1
    for c in ("INVALID_INPUT", "MESH_INVALID", "KEY_OVERLAP", "LOCK_MISMATCH", "HASH_MISMATCH", "CARD_INVALID",
              "REGISTRY_CONFLICT"):
        assert EXIT_CODES[ErrorCode(c)] == 3
    assert EXIT_CODES[ErrorCode.NOT_FOUND] == EXIT_CODES[ErrorCode.OFFLINE_CACHE_MISS] == 4
    assert EXIT_CODES[ErrorCode.INVALID_STATE] == EXIT_CODES[ErrorCode.STALE_WORKER] \
        == EXIT_CODES[ErrorCode.APPROVAL_DENIED] == 5
    assert EXIT_CODES[ErrorCode.CONFLICT] == EXIT_CODES[ErrorCode.POLICY_DENIED] \
        == EXIT_CODES[ErrorCode.NEEDS_APPROVAL] == 5                       # 단계 20 에이전트 도구


def test_project_init_and_full_flow(project, capsys):
    # project init (새 폴더)
    new = project.root.parent / "fresh"
    assert run(new, "project", "init", "--id", "p1", "--name", "새 프로젝트") == 0
    assert (new / "project.json").is_file()
    assert run(new, "project", "init", "--id", "p1", "--name", "x") == 5     # 이미 있음 → INVALID_STATE
    capsys.readouterr()

    assert run(project.root, "recipe", "validate", RECIPE) == 0
    rid = submit(project)
    assert rid.startswith("run-")
    assert run(project.root, "run", "status", rid) == 8                       # 제출 직후 queued
    assert run(project.root, "worker", "--once") == 0
    capsys.readouterr()
    assert run(project.root, "run", "status", rid) == 0
    capsys.readouterr()
    assert run(project.root, "--json", "run", "status", rid) == 0
    st = json.loads(capsys.readouterr().out.strip())
    assert st["run_id"] == rid and st["status"] in ("succeeded", "completed_with_warnings")

    assert run(project.root, "--json", "run", "events", rid, "--after", "0") == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == st["last_seq"] and all(json.loads(x)["run_id"] == rid for x in lines)
    assert run(project.root, "run", "events", rid, "--after", str(st["last_seq"])) == 0
    assert capsys.readouterr().out.strip() == ""

    assert run(project.root, "run", "resume", rid) == 5                       # 완료 실행 재개
    assert run(project.root, "publish", rid) == 0                             # 검토용 리포트(미승인)
    assert not (project.root / "runs" / rid / "publish" / "material.k").exists()
    assert run(project.root, "approve", rid, "--verdict", "approved", "--reviewer", "eng.kim",
               "--reason", "검토 완료") == 0
    assert run(project.root, "publish", rid, "--archive") == 0
    assert (project.root / "runs" / rid / "publish" / "material.k").is_file()
    assert run(project.root, "approve", rid, "--verdict", "approved", "--reviewer", "x", "--reason", "y",
               "--result-hash", "0" * 64) == 3                                # HASH_MISMATCH
    assert run(project.root, "library", "import", "--from-run", rid) == 0
    capsys.readouterr()
    assert run(project.root, "--json", "library", "list") == 0
    assert len(json.loads(capsys.readouterr().out.strip())) == 1


def test_invalid_recipe_is_3_and_missing_is_4(project, capsys):
    (project.root / "recipes" / "bad.yaml").write_text("schema_version: 1\nid: Bad Id!\n", encoding="utf-8")
    assert run(project.root, "recipe", "validate", "recipes/bad.yaml") == 3
    assert run(project.root, "run", "submit", "recipes/bad.yaml") == 3
    assert run(project.root, "recipe", "validate", "recipes/none.yaml") == 4
    err = capsys.readouterr().err
    assert "INVALID_INPUT" in err and "NOT_FOUND" in err


def test_unknown_run_is_4(project):
    for sub in (("status",), ("events",), ("cancel",), ("resume",)):
        assert run(project.root, "run", *sub, "run-none") == 4
    assert run(project.root, "approve", "run-none", "--verdict", "held", "--reviewer", "a", "--reason", "b") == 4
    assert run(project.root, "publish", "run-none") == 4


def test_cancelled_status_is_7(project):
    rid = submit(project)
    assert run(project.root, "run", "cancel", rid) == 0
    assert run(project.root, "worker", "--once") == 0
    assert run(project.root, "run", "status", rid) == 7


def test_gate_blocked_is_6(project):
    write_config_profile(project.root, "gates", "bending_qualification_v1",
                         {"required_metrics": ["stiffness"], "max_rel_error_pct": -1.0})
    rid = submit(project)
    assert run(project.root, "worker", "--once") == 0
    assert run(project.root, "run", "status", rid) == 6


def test_worker_once_without_runs_is_0(project):
    assert run(project.root, "worker", "--once") == 0


def test_model_only_and_case_selection(project):
    rid = _last(project, "run", "submit", RECIPE, "--model-only", "--cases", "bend_a_front")
    assert run(project.root, "worker", "--once") == 0
    assert run(project.root, "run", "status", rid) == 0
    assert list((project.root / "runs" / rid / "models").iterdir())


def test_library_import_folder_card_and_study(project, tmp_path, capsys):
    folder = write_card_folder(tmp_path / "dl" / "emc1", card_text({**EMC, "emc.static_e": 2.2e4}),
                               name="emc1", materials={"emc": 1})
    assert run(project.root, "library", "import", "--folder", str(folder)) == 0
    assert run(project.root, "library", "import", str(folder / "card.k"), "--meta", str(folder / "meta.json")) == 0
    assert run(project.root, "library", "import", str(folder / "card.k")) == 3       # --meta 누락
    capsys.readouterr()
    assert run(project.root, "--json", "library", "list", "--text", "emc1") == 0
    recs = json.loads(capsys.readouterr().out.strip())
    assert len(recs) == 1
    cid = recs[0]["card_id"]

    study = {"study_id": "cli1", "test_id": "bending.3point@1", "case_ids": ["bend_a_front"],
             "package_id": "pkg_a", "mesh_id": "aligned_hexa_v1", "metrics": ["stiffness", "max_load"],
             "variants": [{"variant_id": "v1", "card_ids": [cid]}], "profile_id": "mock_test"}
    sp = tmp_path / "study.json"
    sp.write_text(json.dumps(study), encoding="utf-8")
    assert run(project.root, "study", "run", str(sp)) == 0
    assert (project.root / "design_studies" / "cli1" / "comparison_report.html").is_file()
    study["study_id"] = "cli2"
    study["variants"] = [{"variant_id": "v1", "card_ids": ["mc-000000000000"]}]
    sp.write_text(json.dumps(study), encoding="utf-8")
    assert run(project.root, "study", "run", str(sp)) == 7                            # 모든 설계안 실패
    sp.write_text("{bad", encoding="utf-8")
    assert run(project.root, "study", "run", str(sp)) == 3


def test_data_import_unknown_case_is_4(project, tmp_path):
    m = tmp_path / "map.json"
    m.write_text(json.dumps({"x_column": "d", "y_column": "f", "x_unit": "mm", "y_unit": "N",
                             "x_kind": "displacement"}), encoding="utf-8")
    f = tmp_path / "a.csv"
    f.write_text("d,f\n0,0\n1,1\n", encoding="utf-8")
    assert run(project.root, "data", "import", "--case", "nope", "--mapping", str(m), str(f)) == 4
    assert run(project.root, "data", "import", "--case", "nope", "--mapping", str(tmp_path / "x.json"), str(f)) == 4


def test_internal_error_is_1(project, monkeypatch):
    import ap_pkg_matfit.cli as cli

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(cli, "build_app", boom)
    assert run(project.root, "run", "status", "r") == 1


def test_worker_with_stale_generation_exits_0_without_running(project, capsys):
    rid = submit(project)
    capsys.readouterr()
    assert run(project.root, "--json", "worker", "--generation", "7", "--poll-interval", "0.01") == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and json.loads(out[0]) == {"run_id": None, "superseded": True}
    assert run(project.root, "run", "status", rid) == 8


def test_run_submit_start_worker_launches_detached_worker(project, capsys):
    import os
    import signal
    import time

    from ap_pkg_matfit.infrastructure.execution.local_worker import WorkerRegistry, pid_alive

    try:
        assert run(project.root, "--json", "run", "submit", RECIPE, "--start-worker") == 0
        rid = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["run_id"]
        end = time.monotonic() + 180
        code = 8
        while time.monotonic() < end and code == 8:
            code = run(project.root, "run", "status", rid)
            time.sleep(0.5)
        assert code == 0, (project.root / ".runtime" / "worker.log").read_text(encoding="utf-8", errors="replace")
        rec = WorkerRegistry(project.root).current()
        assert rec.generation == 1 and pid_alive(rec.pid) and rec.pid != os.getpid()
    finally:
        rec = WorkerRegistry(project.root).current()
        if rec is not None and rec.pid and pid_alive(rec.pid):
            os.kill(rec.pid, signal.SIGTERM)


def test_python_dash_m_entry_point():
    import subprocess
    import sys

    p = subprocess.run([sys.executable, "-m", "ap_pkg_matfit", "worker", "--help"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    assert p.returncode == 0 and "--once" in p.stdout


# ---------------------------------------------------------------- 단계 20: matfit tools

def _tool_out(capsys, root, *argv: str) -> tuple[int, dict]:
    capsys.readouterr()
    code = run(root, "tools", *argv)
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1                                          # 봉투 한 줄(항상 JSON)
    return code, json.loads(lines[0])


def test_tools_list_schema_and_call(project, capsys, tmp_path):
    from ap_pkg_matfit.agent.audit import AUDIT_REL
    from ap_pkg_matfit.agent.toolset import build_toolset

    names = [s.name for s in build_toolset().specs()]
    capsys.readouterr()
    assert run(project.root, "--json", "tools", "list") == 0
    rows = json.loads(capsys.readouterr().out.strip())
    assert [r["name"] for r in rows] == names and len(rows) == 51                  # 단계 27 T2-2: 도구 51개(toolset 0.10.0 이후 그대로)
    assert set(rows[0]) == {"name", "tier", "since", "title"} and {r["tier"] for r in rows} == {"R0", "R1", "R2"}
    assert {r["since"] for r in rows if r["tier"] == "R2"} == {"0.5.0"}
    assert run(project.root, "tools", "list") == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == len(names)
    assert run(project.root, "--json", "tools", "list", "--toolset", "core") == 0
    core = json.loads(capsys.readouterr().out.strip())
    assert [r["name"] for r in core] == [s.name for s in build_toolset("core").specs()] and len(core) == 24
    assert {"run_submit", "plan_draft", "request_human_action", "plausibility_check", "material_propose"} <= {
        r["name"] for r in core}
    assert run(project.root, "tools", "schema", "run_status") == 0
    schema = json.loads(capsys.readouterr().out.strip())
    assert schema["required"] == ["run_id"] and schema["additionalProperties"] is False
    assert run(project.root, "tools", "schema", "nope_tool") == 4

    code, env = _tool_out(capsys, project.root, "call", "run_list")
    assert code == 0 and env["ok"] and env["data"]["runs"] == [] and env["seq"] == 1
    rid = submit(project)
    args_file = tmp_path / "args.json"
    args_file.write_text(json.dumps({"run_id": rid}), encoding="utf-8")
    code, env = _tool_out(capsys, project.root, "call", "run_status", "--args-file", str(args_file))
    assert code == 0 and env["data"]["status"] == "queued"
    code, env = _tool_out(capsys, project.root, "call", "run_status", "--args", json.dumps({"run_id": "run-none"}))
    assert code == 4 and env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == ["run_list"]
    code, env = _tool_out(capsys, project.root, "call", "nope_tool")
    assert code == 4 and env["error"]["code"] == "NOT_FOUND"
    code, env = _tool_out(capsys, project.root, "call", "run_list", "--args", "{bad")
    assert code == 3 and env["error"]["code"] == "INVALID_INPUT" and env["error"]["issues"][0]["path"] == "args"
    code, env = _tool_out(capsys, project.root, "call", "run_list", "--args", '{"zz": 1}', "--mode", "operate")
    assert code == 3 and env["error"]["issues"][0]["path"] == "zz"
    code, env = _tool_out(capsys, project.root, "call", "result_run_digest", "--args", json.dumps({"run_id": rid}))
    assert code == 0 and {s["status"] for s in env["data"]["stages"]} == {"not_started"}   # 대기 중: 결과 없음
    assert run(project.root, "tools", "call", "run_list", "--mode", "root") == 2
    recs = [json.loads(x) for x in (project.root / AUDIT_REL).read_text(encoding="utf-8").splitlines()]
    assert len(recs) == 7 and {r["client"] for r in recs} == {"cli"}
    assert [r["mode"] for r in recs][-2:] == ["operate", "read_only"]


def test_tools_call_write_in_epoch_zero(project, capsys):
    """`tools call`은 호출마다 새 세션이고 시작할 때 연 프로젝트(epoch 0)라, 앞 호출에서 읽은 manifest_hash를 기대 해시로
    그대로 쓴다(§9.6.5). 그사이 바뀌었으면 CONFLICT hash_mismatch(종료 코드 5), R1 쓰기는 read_only에서 POLICY_DENIED."""
    code, ov = _tool_out(capsys, project.root, "call", "project_overview")
    assert code == 0
    h0 = ov["data"]["manifest_hash"]
    args = {"bounds": [{"key": "die.static_e", "lower": 1.1e5, "upper": 1.5e5}], "expected_manifest_hash": h0}
    code, env = _tool_out(capsys, project.root, "call", "bounds_set", "--args", json.dumps(args))
    assert code == 5 and env["error"]["code"] == "POLICY_DENIED" and env["error"]["detail"]["reason"] == "MODE_TIER"
    code, env = _tool_out(capsys, project.root, "call", "bounds_set", "--args", json.dumps(args), "--mode", "assist")
    assert code == 0 and env["ok"] and env["data"]["changed"] == ["die.static_e"]
    h1 = env["data"]["manifest_hash"]
    assert h1 != h0 and "NONDEFAULT_BOUNDS:die.static_e" in env["data"]["flags"]
    code, env = _tool_out(capsys, project.root, "call", "bounds_set", "--args", json.dumps(args), "--mode", "assist")
    assert code == 5 and env["error"]["code"] == "CONFLICT" and env["error"]["detail"]["reason"] == "hash_mismatch"
    code, ov = _tool_out(capsys, project.root, "call", "project_overview")
    assert ov["data"]["manifest_hash"] == h1


# ---------------------------------------------------------------- 단계 22 K1: matfit knowledge

def test_knowledge_families_and_validate(project, capsys, tmp_path):
    assert build_parser().parse_args(["knowledge", "check", "--run", "R", "--stage", "S"]).func
    assert run(project.root, "knowledge", "families") == 0
    out = capsys.readouterr().out
    assert "polymer.emc\t몰드 수지(EMC)\t기본 참고값표" in out and "참고값표 값은 상온 기준입니다" in out
    assert run(project.root, "knowledge", "families", "--family", "polymer.emc") == 0
    out = capsys.readouterr().out
    assert "static_e: 대표 20000 · 범위 11000~30000 · 한계 5500~60000" in out
    assert run(project.root, "knowledge", "families", "--family", "polymer.nope") == EXIT_CODES[ErrorCode.NOT_FOUND]
    assert run(project.root, "knowledge", "validate") == 0
    assert "병합 참고값표 검사 통과" in capsys.readouterr().out
    bad = tmp_path / "bad.local.yaml"                    # 이유·출처 없는 한계 변경(합성)
    bad.write_text("schema: 1\nunits: ton-mm-s\noverrides:\n  polymer.emc:\n    params:\n"
                   "      static_e: {limit: [5500, 200000]}\n", encoding="utf-8")
    assert run(project.root, "knowledge", "validate", "--file", str(bad)) == EXIT_CODES[ErrorCode.INVALID_INPUT]
    err = capsys.readouterr().err
    assert err.startswith("입력 오류: 참고값표 파일 검사 실패(2건)") and "reason" in err and "src" in err
    good = tmp_path / "good.local.yaml"
    good.write_text("schema: 1\nunits: ton-mm-s\nsources:\n  syn_src: {kind: internal_test, note: 합성}\n"
                    "overrides:\n  polymer.emc:\n    params:\n"
                    "      static_e: {limit: [5500, 200000], reason: 합성 시험, src: [syn_src]}\n", encoding="utf-8")
    assert run(project.root, "knowledge", "validate", "--file", str(good)) == 0
    assert run(project.root, "knowledge", "validate", "--file", str(tmp_path / "none.yaml")) == \
        EXIT_CODES[ErrorCode.NOT_FOUND]
    # 틀린 사용자 층이 있으면 병합 검사가 INVALID_INPUT(그 층은 무시됨)
    from ap_pkg_matfit.bootstrap import user_settings_dir
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True)
    (d / "catalog.local.yaml").write_text(bad.read_text(encoding="utf-8"), encoding="utf-8")
    capsys.readouterr()
    assert run(project.root, "knowledge", "validate") == EXIT_CODES[ErrorCode.INVALID_INPUT]
    assert "참고값표 층 오류" in capsys.readouterr().err


def test_knowledge_check_baseline_and_run(project, capsys):
    app = project.app()
    assert run(project.root, "knowledge", "check") == 0
    assert "판정 못 함(종류 미지정 재료): die, emc" in capsys.readouterr().out
    app.project_service.set_material_families({"emc": "polymer.emc"})
    app.project_service.update_baseline({"emc.static_e": 1.0e5})            # 합성: 한계 밖
    assert main(["--json", "--project", str(project.root), "knowledge", "check"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["scope"] == "baseline" and data["verdict"]["worst"] == "unphysical"
    assert run(project.root, "knowledge", "check", "--stage", "static_fit") == EXIT_CODES[ErrorCode.INVALID_INPUT]
    app.project_service.update_baseline({"emc.static_e": 2.0e4})
    capsys.readouterr()
    rid = submit(project)
    assert run(project.root, "worker", "--once") == 0
    capsys.readouterr()
    assert run(project.root, "knowledge", "check", "--run", rid) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"{rid} 물리 타당성(지금 근거): ") and "판정 못 함(종류 미지정 재료): die" in out
    assert run(project.root, "knowledge", "check", "--run", rid, "--stage", "static_fit") == 0
    assert f"{rid} static_fit 물리 타당성" in capsys.readouterr().out


def test_broken_user_catalog_does_not_break_submit_check_validate(project, capsys):
    """검증 재현(K1 수정): 사용자 catalog.local.yaml에 `note: 2026-02-30`(yaml 값 오류) → 제출·check·families는 기본
    카탈로그로 되고, validate는 INTERNAL이 아니라 그 층 오류(INVALID_INPUT)."""
    from ap_pkg_matfit.bootstrap import user_settings_dir
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    (d / "catalog.local.yaml").write_text("schema: 1\nunits: ton-mm-s\nnote: 2026-02-30\n", encoding="utf-8")
    app = project.app()
    app.project_service.set_material_families({"emc": "polymer.emc"})
    assert run(project.root, "knowledge", "check") == 0
    assert "기준값 물리 타당성: 판정 못 함(종류 미지정)" in capsys.readouterr().out          # die 미분류, emc는 기본 카탈로그로 판정
    assert run(project.root, "knowledge", "families") == 0
    assert "내 참고값표: 오류 — 무시됨" in capsys.readouterr().out
    assert run(project.root, "knowledge", "validate") == EXIT_CODES[ErrorCode.INVALID_INPUT]
    err = capsys.readouterr().err
    assert "참고값표 층 오류 1건" in err and "yaml 값 오류" in err
    rid = submit(project)
    assert run(project.root, "worker", "--once") == 0
    capsys.readouterr()
    assert run(project.root, "knowledge", "check", "--run", rid) == 0
    assert capsys.readouterr().out.startswith(f"{rid} 물리 타당성(지금 근거): ")



def test_huge_int_and_nul_team_path_do_not_break_submit_validate_families(project, capsys):
    """재검증 재현(D1 잔여): 사용자 층 출처 `year: 0x` + 'f' 3700개(4300자리 넘는 정수)는 층 검사에서 걸려 그 층만 버린다
    (예전엔 병합 끝 지문 계산이 ValueError → 제출·validate·families INTERNAL). 설정 `knowledge_dirs`의 NUL 경로는 그 팀
    층만 읽을 수 없는 층으로 보인다(예전엔 stamp() 예외)."""
    import json as _json
    from ap_pkg_matfit.bootstrap import user_settings_dir
    from ap_pkg_matfit.infrastructure.files.user_settings import default_settings_path
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    (d / "catalog.local.yaml").write_text(
        "schema: 1\nunits: ton-mm-s\nsources:\n  s_u: {kind: internal_test, note: x, year: 0x" + "f" * 3700 + "}\n",
        encoding="utf-8")
    sp = default_settings_path()
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(_json.dumps({"knowledge_dirs": [str(project.root / "team") + "\x00x"]}), encoding="utf-8")
    app = project.app()
    app.project_service.set_material_families({"emc": "polymer.emc"})
    rid = submit(project)
    assert rid.startswith("run-")
    capsys.readouterr()
    assert run(project.root, "knowledge", "families") == 0
    out = capsys.readouterr().out
    assert "내 참고값표: 오류 — 무시됨" in out and "year는 1900~2100 정수" in out
    assert "경로에 NUL 문자가 있다" in out
    assert run(project.root, "knowledge", "validate") == EXIT_CODES[ErrorCode.INVALID_INPUT]
    err = capsys.readouterr().err
    assert "INTERNAL" not in err and "year는 1900~2100 정수" in err
    assert run(project.root, "worker", "--once") == 0
    capsys.readouterr()
    assert run(project.root, "knowledge", "check", "--run", rid) == 0
    assert capsys.readouterr().out.startswith(f"{rid} 물리 타당성(지금 근거): ")

def test_knowledge_family_prints_relation_rule_text(project, capsys):
    from ap_pkg_matfit.bootstrap import user_settings_dir
    d = user_settings_dir() / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    (d / "catalog.local.yaml").write_text(
        "schema: 1\nunits: ton-mm-s\nsources:\n  syn_src: {kind: internal_test, note: 합성}\n"
        "overrides:\n  polymer.emc:\n    relations_add:\n"
        "      - {rule: 'tens_stress/static_e < 0.05', grade: caution, src: [syn_src]}\n", encoding="utf-8")
    assert run(project.root, "knowledge", "families", "--family", "polymer.emc") == 0
    out = capsys.readouterr().out
    assert "  물성 간 조건: tens_stress/static_e < 0.05 (caution, 출처 syn_src)" in out and "Term(" not in out
