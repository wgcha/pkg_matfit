"""v1 → v2 변환 통합 시험(단계 18 D3 §7.4–§7.7): 데이터 같음, 조합·실행 규칙, 실패 주입, 긴 경로, 결정성, CLI.

덱 바이트 행렬은 test_v1_migration_decks.py. 원본은 언제나 `tree_snapshot`(sha + mtime, 폴더 mtime)으로 불변을 본다."""
from __future__ import annotations

import errno
import json
import os
import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ap_pkg_matfit import cli
from ap_pkg_matfit.application import migrate_v1 as mv
from ap_pkg_matfit.application.legacy_record import V1_RUN_MESSAGE
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import build_app
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.tree_copier import LocalTreeCopier
from tests.fixtures import v1_projects as V
from tests.fixtures import v2_templates as T
from tests.fixtures.v1_migration import close, confirm_all, migration, tree_snapshot, v2_app


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """시나리오별 v1 원본(모듈에서 한 번 만들고 읽기만 한다)."""
    cache: dict[str, V.V1Info] = {}

    def get(scenario: str) -> V.V1Info:
        if scenario not in cache:
            cache[scenario] = V.build_v1(tmp_path_factory.mktemp("v1") / scenario, scenario)
        return cache[scenario]
    return get


def _convert(info: V.V1Info, dest: Path, **kw):  # noqa: ANN003, ANN202
    return migration().convert(info.root, dest, **kw)


def _err(fn, *a, **k) -> MatfitError:  # noqa: ANN001
    with pytest.raises(MatfitError) as e:
        fn(*a, **k)
    return e.value


def _manifest(root: Path) -> dict:
    return json.loads((root / "project.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 데이터·상태(§7.7 통합)

@pytest.mark.parametrize("scenario", ["tpl_standard_2stage", "extras", "unlinked"])
def test_data_counts_and_values_equal(built, tmp_path, scenario):
    from ap_pkg_matfit.application import _codec
    from ap_pkg_matfit.application.project_service import ProjectManifest

    info = built(scenario)
    res = _convert(info, tmp_path / "v2")
    a = _codec.decode(ProjectManifest, {**_manifest(info.root), "schema_version": 2})
    b = _codec.decode(ProjectManifest, _manifest(Path(res.dest)))
    assert b.schema_version == 2
    for f in ("packages", "specimens", "baseline", "search_bounds", "material_cards", "project_id", "name"):
        assert getattr(a, f) == getattr(b, f), f
    assert [c.case_id for c in a.cases] == [c.case_id for c in b.cases]
    for ca, cb in zip(a.cases, b.cases):
        assert mv._norm_case(ca) == mv._norm_case(cb), ca.case_id       # noqa: SLF001 - 연결·조건 칸만 다르다
        assert (ca.dataset_id, ca.role, ca.load) == (cb.dataset_id, cb.role, cb.load)
        assert not cb.bend_recipe_id and not cb.test_recipe_id               # v1 연결은 비운다(재확정 뒤 자동 연결)
    for rel in [p.relative_to(info.root) for p in (info.root / "inputs").rglob("*") if p.is_file()]:
        assert (Path(res.dest) / rel).read_bytes() == (info.root / rel).read_bytes(), rel
    assert (Path(res.dest) / mv.PROJECT_V1_FILE).read_bytes() == (info.root / "project.json").read_bytes()


def test_extras_cards_studies_and_unknown_files_kept(built, tmp_path):
    info = built("extras")
    res = _convert(info, tmp_path / "v2")
    skip = ("project.json", "bend_recipes/", "test_recipes/", ".runtime/")
    for p in info.root.rglob("*"):
        rel = p.relative_to(info.root).as_posix()
        if p.is_file() and not rel.startswith(skip):
            assert (Path(res.dest) / rel).read_bytes() == p.read_bytes(), rel
    assert (Path(res.dest) / "verify" / "study.json").is_file()
    assert (Path(res.dest) / "design_studies" / "ds_example" / "study.json").is_file()


def test_s9_merge_and_rename(built, tmp_path):
    info = built("s9")
    plan = migration().plan(info.root, tmp_path / "v2")
    m = {p.method_id: p for p in plan.methods}
    assert "pkg_b" in m["s9_base"].applies_to                          # 같은 사양 파생본 → 기준 방법 applies_to
    assert m["s9_base-pkg_c_v1"].renamed_from == "s9_base--pkg_c"      # 다른 사양 → 자기 방법(`--` 정리)
    assert V.LONG_PKG in m[V.LONG_RECIPE].applies_to
    res = _convert(info, tmp_path / "v2")
    assert ("s9_base--pkg_c", "s9_base-pkg_c_v1") in res.renamed_methods
    assert "s9_base--pkg_b" in res.combos_to_reconfirm


def test_mixed_keeps_e_methods_and_combos(built, tmp_path):
    info = built("mixed")
    res = _convert(info, tmp_path / "v2")
    assert ("bend_std", "bend_std_v1") in res.renamed_methods
    app = v2_app(res.dest)
    try:
        table = {st.combo_id: st for st in app.recipe_links.combo_table() if st.package_id}
        kept = [c for c in table if c not in res.combos_to_reconfirm]
        assert kept and all(table[c].state == "확정" for c in kept)           # E 확정 조합은 그대로
        assert all(table[c].state == "재확정 필요" for c in res.combos_to_reconfirm)
    finally:
        close(app)


def test_reconfirm_then_mock_run_and_v1_runs_view_only(built, tmp_path):
    info = built("runs")
    before = tree_snapshot(info.root)
    res = _convert(info, tmp_path / "v2")
    assert set(res.cancelled_runs) == set(info.unfinished_runs)
    assert res.linked_files > 0
    app = v2_app(res.dest)
    try:
        rs = app.run_service
        statuses = {r: str(rs.status(r).status) for r in info.runs}
        assert all(statuses[r] == "cancelled" for r in info.unfinished_runs)        # 복사본에서만 취소
        for rid in info.runs:
            for call in (lambda: rs.resume(rid), lambda: rs.continue_stages(rid),
                         lambda: rs.continue_run(rid, "static_fit")):
                e = _err(call)
                assert e.code == ErrorCode.INVALID_STATE and e.message == V1_RUN_MESSAGE
        assert confirm_all(app) == []
        new = rs.submit(RunRequest("recipe", "recipes/runs.yaml"))
        assert app.worker.run_once() == new
        assert str(rs.status(new).status) in ("succeeded", "completed_with_warnings"), rs.status(new)
    finally:
        close(app)
    assert tree_snapshot(info.root) == before                    # 원본 실행 기록(바이트)·publish 파일은 그대로


def test_verify_excludes_until_reconfirmed(built, tmp_path):
    info = built("tpl_standard_2stage")
    res = _convert(info, tmp_path / "v2")
    app = v2_app(res.dest)
    try:
        study = app.verify.load_study()
        chit = [c for c in study.case_ids if c.startswith("chit_")]
        assert chit
        cells = {c.case_id: c for c in app.verify.preview(study).cells}
        assert all(not cells[c].runnable and cells[c].combo_state == "재확정 필요" for c in chit)
        assert confirm_all(app) == []
        cells = {c.case_id: c for c in app.verify.preview(app.verify.load_study()).cells}
        assert all(cells[c].runnable and cells[c].combo_state == "확정" for c in chit)
    finally:
        close(app)


def test_build_app_on_v1_creates_nothing(built, tmp_path):
    import shutil

    info = built("tpl_bending_3point")
    src = tmp_path / "copy"
    shutil.copytree(info.root, src, ignore=shutil.ignore_patterns(".runtime"))
    before = tree_snapshot(src)
    e = _err(build_app, src, "mock_test")
    assert e.code == ErrorCode.MIGRATION_REQUIRED
    assert not (src / ".runtime").exists() and tree_snapshot(src) == before


def test_conversion_is_deterministic(built, tmp_path):
    info = built("chit_sides")
    a = _convert(info, tmp_path / "a")
    b = _convert(info, tmp_path / "b")
    names = ["project.json", "legacy_v1/migration.json", "bend_recipes/index.json", "test_recipes/index.json"]
    names += [p.relative_to(a.dest).as_posix() for p in Path(a.dest).rglob("method.json")]
    for n in names:
        pa, pb = Path(a.dest) / n, Path(b.dest) / n
        assert pa.is_file() == pb.is_file(), n
        if pa.is_file():
            assert pa.read_bytes() == pb.read_bytes(), n
    assert (a.combos_to_reconfirm, a.unassigned_cases, a.renamed_methods) == \
        (b.combos_to_reconfirm, b.unassigned_cases, b.renamed_methods)


def test_unlinked_assignment(built, tmp_path):
    info = built("unlinked")
    res = _convert(info, tmp_path / "v2")
    assert res.unassigned_cases == ("u_c_front",)
    m = _manifest(Path(res.dest))
    cond = {c["case_id"]: c.get("condition_id") for c in m["cases"]}
    assert cond["u_c_front"] is None and all(v for k, v in cond.items() if k != "u_c_front")


# ---------------------------------------------------------------- 템플릿 v2(§1.4)

def test_template_v2_bytes_golden_and_load_save_stable(tmp_path):
    golden = json.loads(T.GOLDEN_PATH.read_text(encoding="utf-8"))
    app = T.make_app(tmp_path / "init")
    app.project_service.init_project("demo", "Demo")
    assert T.shas(tmp_path / "init", ("project.json",)) == golden["init"]
    for t in T.TEMPLATES:
        app = T.make_template(tmp_path / t, t)
        assert T.shas(tmp_path / t) == golden["templates"][t], t
        raw = (tmp_path / t / "project.json").read_bytes()
        app.project_service.save(app.project_service.load())
        assert (tmp_path / t / "project.json").read_bytes() == raw, t
        close(app)


# ---------------------------------------------------------------- 실패 주입(§7.5)

class _Wrap:
    """LocalTreeCopier 감싸기: 이름으로 메서드를 바꿔 끼운다."""

    def __init__(self, inner: LocalTreeCopier, **over) -> None:  # noqa: ANN003
        self._inner = inner
        self._over = over

    def __getattr__(self, name: str):  # noqa: ANN204
        if name in self._over:
            return self._over[name]
        return getattr(self._inner, name)


def _no_tmp(parent: Path) -> bool:
    return not [p for p in parent.iterdir() if ".tmp-" in p.name]


def _run_convert(info: V.V1Info, dest: Path, copier) -> MatfitError:  # noqa: ANN001
    mig = migration()
    with pytest.raises(MatfitError) as e:
        mv.convert_v1(str(info.root), copier, str(dest), env=mig.env)
    return e.value


def test_failure_disk_full_mid_copy(built, tmp_path):
    info = built("tpl_chit_impact")
    before = tree_snapshot(info.root)
    inner = LocalTreeCopier()
    n = {"i": 0}

    def copy_file(src, dst, **kw):  # noqa: ANN001, ANN003, ANN202
        n["i"] += 1
        if n["i"] == 3:
            raise OSError(errno.ENOSPC, "No space left on device", dst)
        return inner.copy_file(src, dst, **kw)

    e = _run_convert(info, tmp_path / "v2", _Wrap(inner, copy_file=copy_file))
    assert e.code in (ErrorCode.INTERNAL, ErrorCode.INVALID_STATE) and "No space" in e.message
    assert _no_tmp(tmp_path) and not (tmp_path / "v2").exists()
    assert tree_snapshot(info.root) == before


def test_failure_in_convert_step_and_verify(built, tmp_path, monkeypatch):
    info = built("tpl_bending_3point")
    before = tree_snapshot(info.root)
    real_write = mv._write_v2                                   # noqa: SLF001

    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise MatfitError(ErrorCode.INVALID_INPUT, "방법 쓰기 실패(주입)")

    monkeypatch.setattr(mv, "_write_v2", boom)
    e = _run_convert(info, tmp_path / "v2", LocalTreeCopier())
    assert e.code == ErrorCode.INVALID_INPUT and _no_tmp(tmp_path) and not (tmp_path / "v2").exists()

    def broken(files, copier, tmp, mp, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        out = real_write(files, copier, tmp, mp, *a, **k)
        for p in Path(tmp).joinpath("bend_recipes").rglob("method.json"):   # 일부러 깬 조건: 없는 메쉬
            raw = json.loads(p.read_text(encoding="utf-8"))
            p.write_text(json.dumps({**raw, "mesh_id": "no_such_mesh"}), encoding="utf-8")
        return out

    monkeypatch.setattr(mv, "_write_v2", broken)
    e = _run_convert(info, tmp_path / "v2", LocalTreeCopier())
    assert e.code == ErrorCode.INTERNAL and e.message.startswith("v2 검사 실패") and e.issues
    assert _no_tmp(tmp_path) and not (tmp_path / "v2").exists()
    assert tree_snapshot(info.root) == before


def test_cancel_mid_copy_cleans_tmp(built, tmp_path):
    info = built("tpl_chit_impact")
    before = tree_snapshot(info.root)
    seen = []
    asked = iter(range(10**6))
    mig = migration()
    with pytest.raises(MatfitError) as e:          # 단계 사이·파일 사이·8 MiB마다 본다: 몇 번째 물음에서 취소
        mig.convert(info.root, tmp_path / "v2", progress=seen.append,
                    cancel=lambda: any(p.phase == "copy" for p in seen) and next(asked) >= 4)
    assert e.value.code == ErrorCode.CANCELLED and e.value.message == mv.CANCEL_MSG
    assert _no_tmp(tmp_path) and not (tmp_path / "v2").exists()
    assert tree_snapshot(info.root) == before
    assert [p.phase for p in seen][0] == "scan"


def test_rename_retries_then_fails_and_cleans(built, tmp_path, monkeypatch):
    info = built("tpl_bending_3point")
    slept = []
    real = os.rename
    fails = {"n": 2}

    def flaky(a, b):  # noqa: ANN001, ANN202
        b = str(b).removeprefix("\\\\?\\")          # Windows에서는 긴 경로 접두사(\\?\)를 붙여 부른다
        if b == str(tmp_path / "ok") and fails["n"] > 0:
            fails["n"] -= 1
            raise PermissionError(errno.EACCES, "busy")
        if b == str(tmp_path / "never"):
            raise PermissionError(errno.EACCES, "busy")
        return real(a, b)

    monkeypatch.setattr(os, "rename", flaky)
    mig = migration()
    cp = LocalTreeCopier(sleep=slept.append)
    res = mv.convert_v1(str(info.root), cp, str(tmp_path / "ok"), env=mig.env)
    assert Path(res.dest).is_dir() and slept[:2] == [0.1, 0.2]
    e = _run_convert(info, tmp_path / "never", LocalTreeCopier(sleep=lambda s: None))
    assert e.code == ErrorCode.INVALID_STATE and "이름을 바꾸지 못함" in e.message
    assert _no_tmp(tmp_path) and not (tmp_path / "never").exists()


def test_source_changed_during_copy(tmp_path):
    info = V.build_v1(tmp_path / "src", "tpl_bending_3point")
    inner = LocalTreeCopier()
    done = {"x": False}

    def copy_file(src, dst, **kw):  # noqa: ANN001, ANN003, ANN202
        out = inner.copy_file(src, dst, **kw)
        if not done["x"]:
            done["x"] = True
            p = info.root / "recipes" / "bending_3point.yaml"
            p.write_text(p.read_text(encoding="utf-8") + "\n# 바뀜\n", encoding="utf-8")
        return out

    e = _run_convert(info, tmp_path / "v2", _Wrap(inner, copy_file=copy_file))
    assert e.code == ErrorCode.INVALID_STATE and e.message == mv.SOURCE_CHANGED_MSG
    assert _no_tmp(tmp_path) and not (tmp_path / "v2").exists()


def test_cleanup_failure_reports_tmp_and_next_run_removes_dead_tmp(built, tmp_path):
    info = built("tpl_bending_3point")
    inner = LocalTreeCopier()

    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise MatfitError(ErrorCode.INVALID_INPUT, "주입")

    def no_remove(root):  # noqa: ANN001, ANN202
        raise OSError(errno.EBUSY, "busy", root)

    import ap_pkg_matfit.application.migrate_v1 as m
    real = m._write_v2                                          # noqa: SLF001
    m._write_v2 = boom                                          # noqa: SLF001
    try:
        e = _run_convert(info, tmp_path / "v2", _Wrap(inner, remove_tree=no_remove))
    finally:
        m._write_v2 = real                                      # noqa: SLF001
    tmp = dict(e.detail)["tmp"]
    assert Path(tmp).is_dir() and tmp in e.message
    # 같은 pid가 살아 있는 동안은 막는 것
    plan = migration().plan(info.root, tmp_path / "v2")
    assert any("다른 변환이 진행 중" in b for b in plan.blockers)
    # 죽은 pid(같은 호스트)면 다음 변환이 지운다
    dead = LocalTreeCopier(pid_alive=lambda pid: False)
    res = mv.convert_v1(str(info.root), dead, str(tmp_path / "v2"), env=migration().env)
    assert not Path(tmp).exists() and Path(res.dest).is_dir()
    assert any("남은 변환 임시 폴더를 지웠다" in w for w in res.warnings)


def test_dest_rules(built, tmp_path):
    info = built("tpl_bending_3point")
    mig = migration()
    res = mig.convert(info.root, tmp_path / "p_v2")
    e = _err(mig.convert, info.root, tmp_path / "p_v2")
    assert e.code == ErrorCode.INVALID_STATE and dict(e.detail)["suggestion"] == str(tmp_path / "p_v2_2")
    (tmp_path / "p_v2_2").mkdir()
    plan = mig.plan(info.root, tmp_path / "p_v2")
    assert plan.dest_exists and not plan.ok and plan.suggestion == str(tmp_path / "p_v2_3")
    plan = mig.plan(info.root, info.root / "inside")
    assert any("원본 폴더 안" in b for b in plan.blockers)
    assert _err(mig.plan, res.dest).code == ErrorCode.INVALID_STATE              # 이미 v2
    assert _err(mig.plan, tmp_path / "nothing").code == ErrorCode.NOT_FOUND
    assert _err(mig.plan, info.root, tmp_path / "CON").code == ErrorCode.INVALID_INPUT
    odd = tmp_path / "odd"
    odd.mkdir()
    (odd / "project.json").write_text(json.dumps({"schema_version": 9}), encoding="utf-8")
    assert _err(mig.plan, odd).code == ErrorCode.INVALID_INPUT


def test_live_worker_blocks_and_source_untouched(tmp_path):
    import shutil

    info = V.build_v1(tmp_path / "src", "tpl_bending_3point")
    rt = info.root / ".runtime"
    rt.mkdir(exist_ok=True)
    con = sqlite3.connect(rt / "worker.sqlite3", isolation_level=None)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    con.execute("CREATE TABLE worker(generation INTEGER, pid INTEGER, state TEXT, heartbeat_utc TEXT)")
    con.execute("INSERT INTO worker VALUES (1, ?, 'running', ?)", (os.getpid(), now))
    con.close()
    before = tree_snapshot(info.root)
    plan = migration().plan(info.root)
    assert any("작업자가 돌고 있음" in b for b in plan.blockers) and not plan.ok
    assert tree_snapshot(info.root) == before
    shutil.rmtree(tmp_path / "src")


def _busy32() -> OSError:
    e = OSError(errno.EBUSY, "The process cannot access the file because it is being used by another process")
    e.winerror = 32  # type: ignore[attr-defined]
    return e


def test_legacy_move_retries_busy_then_fails_cleanly(built, tmp_path, monkeypatch):
    """legacy_v1/로 옮길 때 백신·색인기가 막 복사한 파일을 잡고 있으면(winerror 5·32) 재시도하고, 끝내 안 되면 한국어 오류 +
    tmp 정리(대상 없음, 원본 그대로)."""
    info = built("tpl_chit_impact")
    before = tree_snapshot(info.root)
    real = os.replace
    left = {"n": 2}

    def is_move(a, b) -> bool:  # noqa: ANN001 - 원자적 쓰기(.tmp-…→ 대상)가 아닌 v1 항목 옮기기
        return f"{os.sep}legacy_v1{os.sep}" in str(b) and not os.path.basename(str(a)).startswith(".tmp-")

    def flaky(a, b):  # noqa: ANN001, ANN202
        if is_move(a, b) and left["n"] > 0:
            left["n"] -= 1
            raise _busy32() if left["n"] else PermissionError(errno.EACCES, "Access is denied")
        return real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    slept: list[float] = []
    mig = migration()
    res = mv.convert_v1(str(info.root), LocalTreeCopier(sleep=slept.append), str(tmp_path / "ok"), env=mig.env)
    assert slept[:2] == [0.1, 0.2] and left["n"] == 0
    assert (Path(res.dest) / "legacy_v1" / "test_recipes" / "chit_rear_comp" / "draft.json").is_file()

    def stuck(a, b):  # noqa: ANN001, ANN202
        if is_move(a, b):
            raise _busy32()
        return real(a, b)

    monkeypatch.setattr(os, "replace", stuck)
    e = _run_convert(info, tmp_path / "never", LocalTreeCopier(sleep=lambda s: None))
    assert e.code == ErrorCode.INVALID_STATE
    assert e.message.startswith("복사본 안 항목을 옮기지 못함(백신·탐색기가 잡고 있을 수 있음): ") and "test_recipes" in e.message
    assert _no_tmp(tmp_path) and not (tmp_path / "never").exists()
    assert tree_snapshot(info.root) == before


def test_unreadable_file_fails_verification_cleanly(built, tmp_path):
    """sha 비교용으로 읽지 못한 파일(예: Windows 긴 경로)은 건너뛰지 않고 v2 검사 실패: tmp 정리, 대상 없음, 원본 그대로."""
    info = built("tpl_bending_3point")
    before = tree_snapshot(info.root)
    inner = LocalTreeCopier()
    read = []

    def file_sha(path):  # noqa: ANN001, ANN202
        read.append(path)
        if ".tmp-" in path and path.endswith("bending_3point.yaml"):
            raise FileNotFoundError(errno.ENOENT, "The system cannot find the path specified", path)
        return inner.file_sha(path)

    e = _run_convert(info, tmp_path / "v2", _Wrap(inner, file_sha=file_sha))
    assert e.code == ErrorCode.INTERNAL and e.message.startswith("v2 검사 실패(1건): ")
    assert "복사한 파일을 확인하려고 복사본에서 읽지 못했다: recipes/bending_3point.yaml" in e.message
    assert "The system cannot find the path specified" in e.message
    assert any(p == str(info.root / "recipes" / "bending_3point.yaml") for p in read)    # 원본도 복사기로 읽는다
    assert _no_tmp(tmp_path) and not (tmp_path / "v2").exists()
    assert tree_snapshot(info.root) == before


def _same_id_v1(root: Path) -> tuple[V.V1Info, str, str]:
    """굽힘 레시피와 CHIT 레시피가 같은 ID("dup")·같은 PKG(pkg_pop)인 v1 프로젝트(값은 예시)."""
    b = V._Builder(root, None)                                                          # noqa: SLF001
    b.project(["pkg_pop"], (V._bend("dup_front", "spec_pop", "front"),),                 # noqa: SLF001
              V._recipe_yaml("dup", "pkg_pop", V._bend_stage("bending.3point@1", ["dup_front"])   # noqa: SLF001
                             + V._chit_stage()), "recipes/dup.yaml")                    # noqa: SLF001
    hb = b.bend_confirm("dup", ["dup_front"], "pkg_pop")
    b.link("bend", ["dup_front"], "dup", hb)
    b.import_rig()
    b.chit_draft("dup", "pkg_pop", "compression", "rear")
    hr = b.chit_confirm("dup")
    b.add_case(V._chit("dup_rear", "spec_pop", "rear"))                                  # noqa: SLF001
    b.link("rig", ["dup_rear"], "dup", hr)
    b.finish()
    b.app.run_service._store.close()                                                    # noqa: SLF001
    return V.V1Info(b.root, "same_id", {}, ("dup_front", "dup_rear"), ()), hb, hr


def test_same_method_id_in_bend_and_chit_keeps_both_combos(tmp_path):
    """v2는 방법 ID를 종류마다 따로 둔다(bend_recipes/·test_recipes/). 같은 ID의 굽힘·CHIT 조합이 서로 덮어쓰지 않는다."""
    info, hb, hr = _same_id_v1(tmp_path / "src")
    before = tree_snapshot(info.root)
    plan = migration().plan(info.root, tmp_path / "v2")
    assert sorted((p.kind, p.method_id, p.renamed_from) for p in plan.methods) == [("bend", "dup", None),
                                                                                   ("rig", "dup", None)]
    assert "다시 확정할 PKG별 시험 모델 2개" in mv.plan_lines(plan)
    res = _convert(info, tmp_path / "v2")
    assert res.combos_to_reconfirm == ("dup--pkg_pop", "dup--pkg_pop")
    assert mv.result_lines(res, plan.methods)[1] == "다시 확정할 PKG별 시험 모델 2개(굽힘 1 · CHIT 1)"
    rec = json.loads((Path(res.dest) / "legacy_v1" / "migration.json").read_text(encoding="utf-8"))
    assert rec["combos"] == {}
    assert rec["combos_by_kind"] == {"bend": {"dup--pkg_pop": f"dup@{hb[:12]}"}, "rig": {"dup--pkg_pop": f"dup@{hr[:12]}"}}
    app = v2_app(res.dest)
    try:
        table = {(st.kind, st.combo_id): st for st in app.recipe_links.combo_table() if st.package_id}
        assert set(table) == {("bend", "dup--pkg_pop"), ("rig", "dup--pkg_pop")}
        assert table[("bend", "dup--pkg_pop")].state == table[("rig", "dup--pkg_pop")].state == "재확정 필요"
        assert table[("bend", "dup--pkg_pop")].reason == f"예전 버전 변환 — 다시 확정 (예전 확정 dup@{hb[:8]})"
        assert table[("rig", "dup--pkg_pop")].reason == f"예전 버전 변환 — 다시 확정 (예전 확정 dup@{hr[:8]})"
        m = app.project_service.load()
        assert {c.case_id: c.condition_id for c in m.cases} == {"dup_front": "dup:front", "dup_rear": "dup"}
        assert confirm_all(app) == []
        assert {k: st.state for k, st in ((k, app.recipe_links.combo_status(k[0], "dup", "pkg_pop"))
                                          for k in table)} == {k: "확정" for k in table}
    finally:
        close(app)
    assert tree_snapshot(info.root) == before


def test_link_unsupported_falls_back_to_copy(built, tmp_path, monkeypatch):
    info = built("runs")
    a = _convert(info, tmp_path / "linked")
    assert a.linked_files > 0

    def nolink(src, dst):  # noqa: ANN001, ANN202
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr(os, "link", nolink)
    b = _convert(info, tmp_path / "copied")
    assert b.linked_files == 0 and any("하드링크" in w for w in b.warnings)
    for p in Path(a.dest).joinpath("runs").rglob("*"):
        if p.is_file():
            rel = p.relative_to(a.dest)
            assert (Path(b.dest) / rel).read_bytes() == p.read_bytes(), rel


# ---------------------------------------------------------------- Windows 경로(§7.6, 모든 OS)

def test_long_nested_source_path_converts(tmp_path):
    info = V.build_v1(tmp_path / "src", "tpl_bending_3point")
    deep = info.root / "notes"
    for i in range(6):
        deep = deep / (f"d{i}_" + "x" * 40)
    deep.mkdir(parents=True)
    (deep / "memo.txt").write_text("예시\n", encoding="utf-8")
    assert len(str(deep / "memo.txt")) > 260
    before = tree_snapshot(info.root)
    res = migration().convert(info.root, tmp_path / "v2")
    rel = (deep / "memo.txt").relative_to(info.root)
    assert (Path(res.dest) / rel).read_text(encoding="utf-8") == "예시\n"
    assert mv.LONG_PATH_WARNING in res.warnings
    assert tree_snapshot(info.root) == before


# ---------------------------------------------------------------- CLI(§6.4)

def _cli(capsys, *argv) -> tuple[int, str, str]:  # noqa: ANN001
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_convert_v1(built, tmp_path, capsys):
    info = built("runs")
    before = tree_snapshot(info.root)
    src = str(info.root)
    dest = str(tmp_path / "out_v2")
    code, out, err = _cli(capsys, "--project", src, "project", "convert-v1", "--dest", dest, "--dry-run")
    assert code == 0 and "복사본: " + dest in out and "PKG 1 · 시편 1" in out and err == ""
    code, out, _ = _cli(capsys, "--project", src, "--json", "project", "convert-v1", "--dest", dest, "--dry-run")
    plan = json.loads(out)["plan"]
    assert code == 0 and plan["dest"] == dest and plan["dest_exists"] is False
    code, out, err = _cli(capsys, "--project", src, "project", "convert-v1", "--dest", dest)
    assert code == 0 and out.startswith(f"변환 완료: {dest}") and "원본 검사" in err and "마무리" in err
    assert "runs/ 파일" in out and "복사본에서 취소한 실행" in out
    code, out, err = _cli(capsys, "--project", src, "project", "convert-v1", "--dest", dest)
    assert code == 5 and f"suggestion: {dest}_2" in err and "대상 폴더가 이미 있다" in err
    code, out, err = _cli(capsys, "--project", src, "project", "convert-v1", "--dest", dest, "--dry-run")
    assert code == 5 and f"제안 {dest}_2" in out
    code, out, err = _cli(capsys, "--project", src, "--json", "project", "convert-v1", "--dest",
                          str(tmp_path / "nolink"), "--no-hardlink")
    result = json.loads(out)["result"]
    assert code == 0 and result["linked_files"] == 0 and err == ""
    assert set(result) == {"dest", "linked_files", "copied_files", "combos_to_reconfirm", "unassigned_cases",
                           "renamed_methods", "cancelled_runs", "warnings"}
    assert _cli(capsys, "--project", dest, "project", "convert-v1")[0] == 5               # 이미 v2
    assert _cli(capsys, "--project", src, "project", "convert-v1", "--dest", str(tmp_path / "aux"))[0] == 3
    assert _cli(capsys, "--project", str(tmp_path / "none"), "project", "convert-v1")[0] == 4
    assert tree_snapshot(info.root) == before


def test_cli_other_commands_on_v1_exit_5_without_runtime(built, tmp_path, capsys):
    import shutil

    info = built("tpl_bending_3point")
    src = tmp_path / "copy"
    shutil.copytree(info.root, src, ignore=shutil.ignore_patterns(".runtime"))
    before = tree_snapshot(src)
    for argv in (["run", "status", "x"], ["recipe", "validate", "recipes/bending_3point.yaml"]):
        code, out, err = _cli(capsys, "--project", str(src), *argv)
        assert code == 5, (argv, err)
        assert "MIGRATION_REQUIRED" in err and f"matfit project convert-v1 --project {src}" in err
    assert not (src / ".runtime").exists() and tree_snapshot(src) == before


def test_cli_ctrl_c_cancels_with_130(built, tmp_path, capsys, monkeypatch):
    """Ctrl+C = 취소 플래그 → CANCELLED, 정리, exit 130(신호 대신 진행 콜백에서 플래그를 세운다)."""
    info = built("tpl_chit_impact")
    handlers = {}
    real_signal = cli.signal.signal

    def fake_signal(sig, handler):  # noqa: ANN001, ANN202
        if sig == cli.signal.SIGINT:
            old = handlers.get(sig, cli.signal.default_int_handler)
            handlers[sig] = handler
            return old
        return real_signal(sig, handler)

    monkeypatch.setattr(cli.signal, "signal", fake_signal)
    real_progress = cli._convert_progress                       # noqa: SLF001

    def progress(as_json):  # noqa: ANN001, ANN202
        cb = real_progress(as_json)

        def wrapped(p):  # noqa: ANN001, ANN202
            cb(p)
            if p.phase == "copy" and callable(handlers.get(cli.signal.SIGINT)):
                handlers[cli.signal.SIGINT](cli.signal.SIGINT, None)
        return wrapped

    monkeypatch.setattr(cli, "_convert_progress", progress)
    code, out, err = _cli(capsys, "--project", str(info.root), "project", "convert-v1", "--dest", str(tmp_path / "v2"))
    assert code == 130 and "CANCELLED" in err and _no_tmp(tmp_path) and not (tmp_path / "v2").exists()


def test_worker_exits_5_on_v1(built, tmp_path):
    import shutil

    from ap_pkg_matfit import worker

    info = built("tpl_bending_3point")
    src = tmp_path / "copy"
    shutil.copytree(info.root, src, ignore=shutil.ignore_patterns(".runtime"))
    assert worker.main(["--project", str(src), "--once"]) == 5
    assert not (src / ".runtime").exists()


def test_plan_and_dest_check_rules_for_dialog(built, tmp_path):
    info = built("tpl_bending_3point")
    mig = migration()
    plan = mig.plan(info.root, tmp_path / "v2")
    assert mv.source_blockers(plan) == ()
    dc = mig.check_dest(plan, tmp_path / "v2")
    assert dc.ok and dc.same_volume and dc.free_bytes > 0
    (tmp_path / "v2").mkdir()
    dc = mig.check_dest(plan, tmp_path / "v2")
    assert dc.exists and dc.suggestion == str(tmp_path / "v2_2") and not dc.ok
    assert mig.check_dest(plan, tmp_path / "CON").problems
    assert any("상위 폴더가 없다" in p for p in mig.check_dest(plan, tmp_path / "no" / "x").problems)
    assert any("원본 폴더 안" in p for p in mig.check_dest(plan, info.root / "x").problems)
    lines = mv.plan_lines(plan, True, dc)
    assert lines[0].startswith("PKG 1 · 시편 1 · 케이스 2(굽힘 2 · CHIT 0 · 그 밖 0)") and "다시 확정할 PKG별 시험 모델" in lines[-2]
    assert replace(plan, blockers=("x",)).ok is False


def test_cli_recipe_combo_confirm_after_convert(built, tmp_path, capsys):
    """변환한 복사본의 조합(재확정 필요)을 `recipe-combo confirm`으로 확정 → 조건 케이스 연결(§5.1 cli, §7.7).
    --package가 없으면 적용 PKG 중 확정이 아닌 조합만, 다 확정이면 "확정할 조합 없음". 실패는 줄마다 사유 + 첫 실패
    코드의 exit. 옛 `recipe-chit confirm`은 없다."""
    from ap_pkg_matfit.bootstrap import build_app

    dest = tmp_path / "v2"
    _convert(built("tpl_chit_impact"), dest)
    root = str(dest)
    app = build_app(dest, None)
    (mid,) = app.rig_recipes.methods()
    pkgs = app.rig_recipes.applies_to(mid)
    assert pkgs and {app.recipe_links.combo_status("rig", mid, p).state for p in pkgs} == {"재확정 필요"}
    code, out, err = _cli(capsys, "--project", root, "--json", "recipe-combo", "confirm", "--kind", "rig", mid)
    rows = json.loads(out)["results"]
    assert code == 0 and err == "" and [r["combo_id"] for r in rows] == [f"{mid}--{p}" for p in pkgs]
    assert all(r["ok"] and len(r["recipe_hash"]) == 64 and r["error"] is None for r in rows)
    linked = {cid for r in rows for cid in r["linked"]}
    app = build_app(dest, None)
    assert linked and all(app.project_service.load().case(c).test_recipe_id == f"{mid}--{pkgs[0]}" for c in linked)
    assert {app.recipe_links.combo_status("rig", mid, p).state for p in pkgs} == {"확정"}
    code, out, _ = _cli(capsys, "--project", root, "recipe-combo", "confirm", "--kind", "rig", mid)
    assert code == 0 and out.startswith(f"확정할 PKG 없음: 시험 레시피 {mid}")
    code, out, _ = _cli(capsys, "--project", root, "recipe-combo", "confirm", "--kind", "rig", mid,
                        "--package", pkgs[0])
    assert code == 0 and out.startswith(f"{mid}--{pkgs[0]}\t확정 {rows[0]['recipe_hash'][:12]}")
    code, out, _ = _cli(capsys, "--project", root, "recipe-combo", "confirm", "--kind", "rig", mid, "--package", "nope")
    assert code == 3 and out.startswith(f"{mid}--nope\t실패\tINVALID_INPUT: ")
    code, _out, err = _cli(capsys, "--project", root, "recipe-combo", "confirm", "--kind", "rig", "none_m",
                           "--package", pkgs[0])
    assert code == 4 and "NOT_FOUND" in err
    assert _cli(capsys, "--project", root, "recipe-combo", "confirm", "--kind", "tension", mid)[0] == 2
    assert _cli(capsys, "--project", root, "recipe-chit", "confirm", mid)[0] == 2
