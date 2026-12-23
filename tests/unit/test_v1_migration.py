"""단계 18 D3a 단위 시험(계약 §7.6·§7.7): 순수 함수·schema 표·legacy_record·append_line 분리·tree_copier."""
from __future__ import annotations

import errno
import json
import os
import sqlite3
import stat
import sys

import pytest

from ap_pkg_matfit.application import migrate_v1 as mv
from ap_pkg_matfit.application.legacy_record import (MIGRATION_FILE, MigrationCache, parse_migration, read_migration,
                                                     reconfirm_reason)
from ap_pkg_matfit.application.migrate_v1 import (MethodPlan, MigrationProgress, MigrationResult, check_dest_name,
                                                  condition_keys, default_dest, suggest_dest, v1_method_id)
from ap_pkg_matfit.application.project_service import (MIGRATION_REQUIRED_MSG, PROJECT_SCHEMA, ProjectService,
                                                       check_schema)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files import tree_copier as tc
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.tree_copier import LocalTreeCopier, _long


def _code(fn, *a, **k) -> ErrorCode:  # noqa: ANN001
    with pytest.raises(MatfitError) as e:
        fn(*a, **k)
    return e.value.code


# ---------------------------------------------------------------- 방법 ID·조건 키(§4.2·§4.5)

def test_v1_method_id_keeps_valid_ids_and_renames_the_rest():
    assert v1_method_id("bend_std", set(), ["pkg_a"]) == ("bend_std", None)
    assert v1_method_id("bend_std", {"bend_std"}, ["pkg_a"]) == ("bend_std_v1", "bend_std")          # 겹침
    assert v1_method_id("bend_std", {"bend_std", "bend_std_v1"}, ["pkg_a"]) == ("bend_std_v1_2", "bend_std")
    assert v1_method_id("s9_base--pkg_c", set(), ["pkg_c"]) == ("s9_base-pkg_c_v1", "s9_base--pkg_c")  # `--` 정리
    assert v1_method_id("a----b", set(), ["p"])[0] == "a-b_v1"
    long40 = "r" * 40
    mid, old = v1_method_id(long40, set(), ["p" * 30])          # 조합 ID 64자 넘음 → 자르고 접미사
    assert old == long40 and len(mid) <= 40 and len(f"{mid}--{'p' * 30}") <= 64 and mid.endswith("_v1")
    # 61자를 넘는 PKG는 계산에서 뺀다(호출자가 applies_to에서 뺌)
    assert v1_method_id("m", set(), ["p" * 62]) == ("m", None)
    with pytest.raises(MatfitError) as e:
        v1_method_id("m" * 10, {"m" * 10}, ["p" * 61])
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_condition_keys_number_repeats_per_orientation():
    assert condition_keys(["front", "rear"]) == ["front", "rear"]
    assert condition_keys(["front", "front", "rear", "front"]) == ["front", "front_2", "rear", "front_3"]
    assert condition_keys([]) == []


def test_case_signature_normalization_negative_zero_and_equal_friction():
    from ap_pkg_matfit.domain.specimens import CaseSpec

    from dataclasses import replace

    a = CaseSpec("c", "s", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", (("span_mm", 10.0),))
    a = replace(a, span_offset_mm=-0.0, friction_static=0.2, friction_dynamic=0.2, condition_id="m:front")
    b = replace(a, span_offset_mm=0.0, friction_static=0.2, friction_dynamic=None, condition_id=None)
    assert mv._norm_case(a) == mv._norm_case(b)   # noqa: SLF001
    assert mv._norm_case(replace(b, friction_static=0.3)) != mv._norm_case(b)   # noqa: SLF001


# ---------------------------------------------------------------- 대상 이름·경로(§7.6)

@pytest.mark.parametrize("name", ["CON", "con", "aux.txt", "LPT1", "COM9.k", "x.", "x ", "a<b", "a:b", "a|b", "a?b",
                                  "a*b", 'a"b', "a\\b", "a/b", "", " ", ".", "..", "a\x01b"])
def test_check_dest_name_rejects_windows_bad_names(name):
    assert _code(check_dest_name, name) == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize("name", ["proj_v2", "프로젝트_v2", "a.b", "CONSOLE", "com10"])
def test_check_dest_name_accepts_ordinary_names(name):
    check_dest_name(name)


def test_suggest_dest_ignores_case_like_windows():
    have = {"proj_v2", "proj_v2_2"}
    exists = lambda p: os.path.basename(p).lower() in have            # noqa: E731 - Windows처럼 대소문자 무시
    assert suggest_dest("/x/Proj_V2", exists).endswith("Proj_V2_3")
    assert suggest_dest("/x/other", exists).endswith("other_2")
    assert default_dest("/x/proj") == os.path.join(os.path.abspath("/x"), "proj_v2")


def test_long_path_prefix_drive_unc_and_already_prefixed():
    assert _long(r"C:\a\b", windows=True) == "\\\\?\\C:\\a\\b"
    assert _long(r"\\srv\share\x", windows=True) == "\\\\?\\UNC\\srv\\share\\x"
    assert _long("\\\\?\\C:\\a", windows=True) == "\\\\?\\C:\\a"
    assert _long("/a/b", windows=False) == "/a/b"


# ---------------------------------------------------------------- schema 표(§1.3)

def test_read_schema_and_check_schema_table(tmp_path):
    files = LocalProjectFiles(tmp_path)
    assert mv.read_schema(files) is None and not (tmp_path / ".runtime").exists()
    for raw, want in (({"schema_version": 1}, 1), ({"schema_version": 2}, 2), ({"schema_version": 7}, 7)):
        (tmp_path / "project.json").write_text(json.dumps(raw), encoding="utf-8")
        assert mv.read_schema(files) == want
    for raw in ({"schema_version": "2"}, {"schema_version": True}, {}, []):
        (tmp_path / "project.json").write_text(json.dumps(raw), encoding="utf-8")
        assert _code(mv.read_schema, files) == ErrorCode.INVALID_INPUT
    (tmp_path / "project.json").write_text("{broken", encoding="utf-8")
    assert _code(mv.read_schema, files) == ErrorCode.INVALID_INPUT
    check_schema(PROJECT_SCHEMA)
    with pytest.raises(MatfitError) as e:
        check_schema(1)
    assert e.value.code == ErrorCode.MIGRATION_REQUIRED and e.value.message == MIGRATION_REQUIRED_MSG
    with pytest.raises(MatfitError) as e:
        check_schema(3)
    assert e.value.code == ErrorCode.INVALID_INPUT and "3" in e.value.message and "2까지" in e.value.message


def test_project_service_load_save_gate(tmp_path):
    from dataclasses import replace

    ps = ProjectService(LocalProjectFiles(tmp_path), None, None, None)  # type: ignore[arg-type]
    m = ps.init_project("p", "P")
    assert m.schema_version == PROJECT_SCHEMA
    assert json.loads((tmp_path / "project.json").read_text(encoding="utf-8"))["schema_version"] == 2
    assert _code(ps.save, replace(m, schema_version=1)) == ErrorCode.INVALID_STATE
    raw = json.loads((tmp_path / "project.json").read_text(encoding="utf-8"))
    for v, code in ((1, ErrorCode.MIGRATION_REQUIRED), (3, ErrorCode.INVALID_INPUT)):
        (tmp_path / "project.json").write_text(json.dumps({**raw, "schema_version": v}), encoding="utf-8")
        assert _code(ps.load) == code
    (tmp_path / "project.json").unlink()
    assert _code(ps.load) == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------- legacy_record(§2.4)

def test_legacy_record_missing_broken_and_valid(tmp_path):
    files = LocalProjectFiles(tmp_path)
    assert read_migration(files) is None
    (tmp_path / "legacy_v1").mkdir()
    (tmp_path / MIGRATION_FILE).write_text("{not json", encoding="utf-8")
    assert read_migration(files) is None                                # 깨짐: 경고만, 없는 것처럼
    (tmp_path / MIGRATION_FILE).write_text(json.dumps({"format": 1, "source_name": "old", "combos": {
        "m--p": "R@0123456789ab", "n--p": None}, "runs_v1": ["r1"], "cancelled_runs": ["r1"]}), encoding="utf-8")
    rec = read_migration(files)
    assert rec is not None and rec.source_name == "old" and rec.combos == {"m--p": "R@0123456789ab", "n--p": None}
    assert set(rec.runs_v1) == {"r1"} and set(rec.cancelled_runs) == {"r1"}
    cache = MigrationCache(files)
    assert cache.get() == rec
    (tmp_path / MIGRATION_FILE).unlink()
    assert cache.get() == rec                                            # 한 번만 읽는다
    assert reconfirm_reason("R@0123456789ab") == "예전 버전 변환 — 다시 확정 (예전 확정 R@01234567)"
    assert reconfirm_reason(None) == "예전 버전 변환 — 다시 확정 (예전 버전에서 확정한 적 없음)"
    assert parse_migration({"format": 1, "combos": {}}).combos == {}
    with pytest.raises(ValueError):
        parse_migration({"format": 2})


def test_migration_combos_are_kept_per_kind():
    """굽힘·CHIT 방법 ID가 같으면 같은 조합 ID가 두 종류에 따로 있다: 기록은 종류마다 따로 쓰고 읽는다(§4.7)."""
    combos = {("bend", "dup--pkg_a"): "dup@0123456789ab", ("rig", "dup--pkg_a"): "dup@ba9876543210",
              ("bend", "solo--pkg_a"): None}
    payload = mv._record_combos(combos)                                  # noqa: SLF001
    assert payload == {"combos": {"solo--pkg_a": None},
                       "combos_by_kind": {"bend": {"dup--pkg_a": "dup@0123456789ab"},
                                          "rig": {"dup--pkg_a": "dup@ba9876543210"}}}
    assert mv._record_combos({("bend", "solo--pkg_a"): None}) == {"combos": {"solo--pkg_a": None}}   # noqa: SLF001
    assert mv._reconfirm_ids(combos) == ("dup--pkg_a", "dup--pkg_a", "solo--pkg_a")                    # noqa: SLF001
    rows = [{"kind": "bend", "method_id": "solo", "applies_to": ["pkg_a"]},
            {"kind": "bend", "method_id": "dup", "applies_to": ["pkg_a"]},
            {"kind": "rig", "method_id": "dup", "applies_to": ["pkg_a"]}]
    rec = parse_migration({"format": 1, **payload, "methods": rows})
    assert rec.combo_ref("bend", "dup--pkg_a") == (True, "dup@0123456789ab")
    assert rec.combo_ref("rig", "dup--pkg_a") == (True, "dup@ba9876543210")
    assert rec.combo_ref("bend", "solo--pkg_a") == (True, None)
    assert rec.combo_ref("rig", "solo--pkg_a") == (False, None)         # 변환 뒤 새로 만든 같은 ID의 CHIT 조합
    assert rec.combo_ref("bend", "other--pkg_a") == (False, None)
    old = parse_migration({"format": 1, "combos": {"m--p": "R@0123456789ab"}})   # 방법 행 없는 기록: 종류 무관
    assert old.combo_ref("bend", "m--p") == old.combo_ref("rig", "m--p") == (True, "R@0123456789ab")
    for bad in ({"bend": ["x"]}, {"bend": {"a--p": 3}}, ["bend"]):
        with pytest.raises(ValueError):
            parse_migration({"format": 1, "combos": {}, "combos_by_kind": bad})
    mp = MethodPlan("bend", "dup", "bend_recipe", "bending.3point@1", ("front",), ("pkg_a",), ("c1",), None, None, ())
    rp = MethodPlan("rig", "dup", "rig_draft", "impact.chit@1", (), ("pkg_a",), ("k1",), None, None, ())
    assert mv.combo_pairs((mp, rp)) == {("bend", "dup--pkg_a"), ("rig", "dup--pkg_a")}
    res = MigrationResult("/d", 0, 1, ("dup--pkg_a", "dup--pkg_a"), (), (), (), ())
    assert mv.result_lines(res, (mp, rp))[1] == "다시 확정할 PKG별 시험 모델 2개(굽힘 1 · CHIT 1)"


# ---------------------------------------------------------------- append_line: 하드링크 분리(§3.2)

def test_append_line_breaks_hardlink_before_writing(tmp_path):
    src = tmp_path / "src" / "runs" / "r1"
    dst = tmp_path / "dst" / "runs" / "r1"
    src.mkdir(parents=True)
    dst.mkdir(parents=True)
    (src / "events.jsonl").write_text('{"a":1}\n', encoding="utf-8")
    os.link(src / "events.jsonl", dst / "events.jsonl")
    assert os.stat(dst / "events.jsonl").st_nlink == 2
    LocalProjectFiles(tmp_path / "dst").append_line("runs/r1/events.jsonl", '{"b":2}')
    assert (src / "events.jsonl").read_text(encoding="utf-8") == '{"a":1}\n'           # 원본은 그대로
    assert (dst / "events.jsonl").read_text(encoding="utf-8") == '{"a":1}\n{"b":2}\n'
    assert os.stat(src / "events.jsonl").st_nlink == 1 and os.stat(dst / "events.jsonl").st_nlink == 1
    assert [p.name for p in dst.iterdir()] == ["events.jsonl"]                          # 임시 파일 없음


# ---------------------------------------------------------------- tree_copier(§2.3·§3.2·§3.3)

def _tree(tmp_path):
    root = tmp_path / "src"
    (root / "runs" / "r1").mkdir(parents=True)
    (root / "runs" / "r1" / "out.bin").write_bytes(b"x" * 1000)
    (root / "project.json").write_text("{}", encoding="utf-8")
    return root


def test_read_only_source_guard(tmp_path):
    root = _tree(tmp_path)
    cp = LocalTreeCopier()
    files = cp.files(str(root), read_only=True)
    assert files.read_json("project.json") == {}
    for call in (lambda: files.write_json_atomic("x.json", {}, "k"), lambda: files.append_line("a.txt", "x"),
                 lambda: files.remove_dir("runs", "runs"), lambda: cp.copy_file(str(root / "project.json"),
                                                                             str(root / "copy.json"), link=False),
                 lambda: cp.move(str(root / "project.json"), str(tmp_path / "moved.json")),
                 lambda: cp.remove_tree(str(root / "runs"))):
        with pytest.raises(MatfitError) as e:
            call()
        assert e.value.code == ErrorCode.INTERNAL and "원본 쓰기 금지" in e.value.message
    assert sorted(p.name for p in root.iterdir()) == ["project.json", "runs"]


def test_copy_file_links_then_falls_back(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    src = str(root / "runs" / "r1" / "out.bin")
    cp = LocalTreeCopier()
    assert cp.copy_file(src, str(tmp_path / "d" / "a.bin"), link=True) == "linked"
    assert os.stat(src).st_nlink == 2
    assert cp.copy_file(src, str(tmp_path / "d" / "b.bin"), link=False) == "copied"
    real_link = os.link
    calls = []

    def fail(err):  # noqa: ANN001, ANN202
        def f(a, b):  # noqa: ANN001, ANN202
            calls.append(a)
            raise err
        return f

    # 파일별 대체(EPERM·EMLINK·winerror 1142): 다음 파일은 다시 링크를 시도한다
    monkeypatch.setattr(os, "link", fail(OSError(errno.EMLINK, "too many links")))
    assert cp.copy_file(src, str(tmp_path / "d" / "c.bin"), link=True) == "copied"
    w1142 = OSError(errno.EPERM, "too many links")
    w1142.winerror = 1142  # type: ignore[attr-defined]
    monkeypatch.setattr(os, "link", fail(w1142))
    assert cp.copy_file(src, str(tmp_path / "d" / "d.bin"), link=True) == "copied"
    assert cp.take_warnings() == ()
    monkeypatch.setattr(os, "link", real_link)
    assert cp.copy_file(src, str(tmp_path / "d" / "e.bin"), link=True) == "linked"
    # 지원하지 않는 종류(EXDEV·winerror 17·1·50): 이 변환 동안 링크를 그만두고 경고 한 번
    monkeypatch.setattr(os, "link", fail(OSError(errno.EXDEV, "cross-device")))
    n = len(calls)
    assert cp.copy_file(src, str(tmp_path / "d" / "f.bin"), link=True) == "copied"
    assert cp.copy_file(src, str(tmp_path / "d" / "g.bin"), link=True) == "copied"
    assert len(calls) == n + 1
    assert len(cp.take_warnings()) == 1 and cp.take_warnings() == ()
    for name in "bcdfg":
        assert (tmp_path / "d" / f"{name}.bin").read_bytes() == b"x" * 1000
        assert os.stat(tmp_path / "d" / f"{name}.bin").st_mtime_ns == os.stat(src).st_mtime_ns    # copystat


def test_copy_file_cancel_between_chunks(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    monkeypatch.setattr(tc, "CHUNK", 100)
    seen = []
    cp = LocalTreeCopier()
    with pytest.raises(MatfitError) as e:
        cp.copy_file(str(root / "runs" / "r1" / "out.bin"), str(tmp_path / "d" / "x.bin"), link=False,
                     cancel=lambda: len(seen) >= 3, on_bytes=seen.append)
    assert e.value.code == ErrorCode.CANCELLED and sum(seen) == 300


def _db(path, wal: bool = True):  # noqa: ANN001, ANN202
    con = sqlite3.connect(path, isolation_level=None)
    if wal:
        con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t(x)")
    con.execute("INSERT INTO t VALUES (1)")
    return con


def test_copy_sqlite_reads_wal_bytes_and_checks_copy(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    con = _db(src / "runs.sqlite3")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("INSERT INTO t VALUES (2)")              # WAL에만 있는 행
    assert (src / "runs.sqlite3-wal").stat().st_size > 0
    before = {p.name: p.read_bytes() for p in src.iterdir() if not p.name.endswith("-shm")}
    cp = LocalTreeCopier(sleep=lambda s: None)
    cp.protect(str(src))
    cp.copy_sqlite(str(src / "runs.sqlite3"), str(tmp_path / "dst" / "runs.sqlite3"))
    assert {p.name: p.read_bytes() for p in src.iterdir() if not p.name.endswith("-shm")} == before   # 원본 그대로
    con.close()
    out = sqlite3.connect(tmp_path / "dst" / "runs.sqlite3")
    assert sorted(r[0] for r in out.execute("SELECT x FROM t")) == [1, 2]
    out.close()


def test_copy_sqlite_refuses_changing_or_broken_db(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    _db(src / "runs.sqlite3", wal=False).close()
    cp = LocalTreeCopier(sleep=lambda s: None)
    n = iter(range(10**6))
    real = cp._read_locked                                    # noqa: SLF001
    monkeypatch.setattr(cp, "_read_locked", lambda p: real(p) + bytes([next(n) % 256]))   # 읽을 때마다 다름
    with pytest.raises(MatfitError) as e:
        cp.copy_sqlite(str(src / "runs.sqlite3"), str(tmp_path / "d1" / "runs.sqlite3"))
    assert e.value.code == ErrorCode.INVALID_STATE and "쓰는 중" in e.value.message
    monkeypatch.setattr(cp, "_read_locked", lambda p: b"not a database" * 100)
    with pytest.raises(MatfitError) as e:
        cp.copy_sqlite(str(src / "runs.sqlite3"), str(tmp_path / "d2" / "runs.sqlite3"))
    assert e.value.code == ErrorCode.INVALID_STATE and "깨졌다" in e.value.message


def test_rename_dir_retries_permission_then_gives_up(tmp_path, monkeypatch):
    slept = []
    cp = LocalTreeCopier(sleep=slept.append)
    (tmp_path / "a").mkdir()
    real = os.rename
    fails = {"n": 2}

    def flaky(a, b):  # noqa: ANN001, ANN202
        if fails["n"] > 0:
            fails["n"] -= 1
            raise PermissionError(errno.EACCES, "busy")
        return real(a, b)

    monkeypatch.setattr(os, "rename", flaky)
    cp.rename_dir(str(tmp_path / "a"), str(tmp_path / "b"))
    assert (tmp_path / "b").is_dir() and slept == [0.1, 0.2]
    w32 = OSError(errno.EACCES, "sharing violation")
    w32.winerror = 32  # type: ignore[attr-defined]

    def always(a, b):  # noqa: ANN001, ANN202
        raise w32

    monkeypatch.setattr(os, "rename", always)
    slept.clear()
    with pytest.raises(MatfitError) as e:
        cp.rename_dir(str(tmp_path / "b"), str(tmp_path / "c"))
    assert e.value.code == ErrorCode.INVALID_STATE and "이름을 바꾸지 못함" in e.value.message
    assert sum(slept) <= 15.0 and len(slept) >= 5
    monkeypatch.setattr(os, "rename", real)
    (tmp_path / "c").mkdir()
    with pytest.raises(MatfitError) as e:
        cp.rename_dir(str(tmp_path / "b"), str(tmp_path / "c"))
    assert e.value.code == ErrorCode.INVALID_STATE and dict(e.value.detail)["exists"] == str(tmp_path / "c")


def _winerr(code: int, eno: int = errno.EBUSY) -> OSError:
    e = OSError(eno, f"winerror {code}")
    e.winerror = code  # type: ignore[attr-defined]
    return e


def test_move_retries_busy_like_rename_then_reports(tmp_path, monkeypatch):
    """막 복사한 파일을 백신·색인기가 잡고 있으면(winerror 5·32) move도 rename_dir과 같은 백오프로 다시 한다."""
    tmp = tmp_path / "v2.tmp-abcdef"
    (tmp / "test_recipes" / "r1").mkdir(parents=True)
    (tmp / "test_recipes" / "r1" / "draft.json").write_text("{}", encoding="utf-8")
    slept = []
    cp = LocalTreeCopier(sleep=slept.append)
    real = os.replace
    errs = [_winerr(5, errno.EACCES), _winerr(32)]          # 접근 거부(PermissionError) → 공유 위반 → 성공

    def flaky(a, b):  # noqa: ANN001, ANN202
        if errs:
            raise errs.pop(0)
        return real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    src, dst = str(tmp / "test_recipes" / "r1"), str(tmp / "legacy" / "test_recipes" / "r1")
    cp.move(src, dst)
    assert (tmp / "legacy" / "test_recipes" / "r1" / "draft.json").is_file() and not os.path.exists(src)
    assert slept == [0.1, 0.2]
    # 계속 잡혀 있으면: 합계 15 s 안에서 멈추고 한국어 INVALID_STATE(어느 항목인지)
    monkeypatch.setattr(os, "replace", lambda a, b: (_ for _ in ()).throw(_winerr(32)))
    slept.clear()
    with pytest.raises(MatfitError) as e:
        cp.move(dst, str(tmp / "test_recipes" / "r1"))
    assert e.value.code == ErrorCode.INVALID_STATE
    assert e.value.message == "복사본 안 항목을 옮기지 못함(백신·탐색기가 잡고 있을 수 있음): legacy/test_recipes/r1"
    assert sum(slept) <= 15.0 and len(slept) >= 5
    # 잠김이 아닌 오류는 기다리지 않고 그대로
    monkeypatch.setattr(os, "replace", lambda a, b: (_ for _ in ()).throw(FileNotFoundError(errno.ENOENT, "없음")))
    slept.clear()
    with pytest.raises(FileNotFoundError):
        cp.move(dst, str(tmp / "x"))
    assert slept == []


def test_file_sha_reads_long_path_and_retries_locked(tmp_path, monkeypatch):
    import hashlib
    p = tmp_path / "f.bin"
    p.write_bytes(b"abc" * 1000)
    monkeypatch.setattr(tc, "CHUNK", 7)
    longs = []
    real_long = tc._long                                                 # noqa: SLF001

    def spy(path, **kw):  # noqa: ANN001, ANN003, ANN202
        longs.append(path)
        return real_long(path, **kw)

    monkeypatch.setattr(tc, "_long", spy)
    slept = []
    cp = LocalTreeCopier(sleep=slept.append)
    assert cp.file_sha(str(p)) == hashlib.sha256(b"abc" * 1000).hexdigest()
    assert longs == [str(p)]                                            # 긴 경로 접두사를 거쳐 연다(Windows)
    real_open = open
    left = {"n": 1}

    def locked(path, *a, **k):  # noqa: ANN001, ANN202
        if str(path).endswith("f.bin") and left["n"] > 0:
            left["n"] -= 1
            raise _winerr(32, errno.EACCES)
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", locked)
    assert cp.file_sha(str(p)) == hashlib.sha256(b"abc" * 1000).hexdigest() and slept == [0.2]
    with pytest.raises(FileNotFoundError):
        cp.file_sha(str(tmp_path / "none.bin"))


def test_locked_read_retries_winerror_32_then_reports(tmp_path, monkeypatch):
    p = tmp_path / "f.bin"
    p.write_bytes(b"abc")
    slept = []
    cp = LocalTreeCopier(sleep=slept.append)
    real_open = open
    left = {"n": 2}

    def locked(path, *a, **k):  # noqa: ANN001, ANN202
        if str(path).endswith("f.bin") and left["n"] > 0:
            left["n"] -= 1
            err = PermissionError(errno.EACCES, "locked")
            err.winerror = 32  # type: ignore[attr-defined]
            raise err
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", locked)
    assert cp._read_locked(str(p)) == b"abc" and slept == [0.2, 0.5]     # noqa: SLF001
    left["n"] = 99
    with pytest.raises(MatfitError) as e:
        cp._read_locked(str(p))                                          # noqa: SLF001
    assert e.value.code == ErrorCode.INVALID_STATE and "다른 프로그램이 파일을 열고 있어" in e.value.message


def test_remove_tree_clears_read_only(tmp_path):
    d = tmp_path / "t" / "x"
    d.mkdir(parents=True)
    f = d / "ro.txt"
    f.write_text("x", encoding="utf-8")
    os.chmod(f, stat.S_IREAD)
    LocalTreeCopier(sleep=lambda s: None).remove_tree(str(tmp_path / "t"))
    assert not (tmp_path / "t").exists()


def test_stale_tmp_markers(tmp_path):
    cp = LocalTreeCopier(pid_alive=lambda pid: pid == 4242, hostname="here")
    for name, marker in (("proj_v2.tmp-aaaaaa", {"pid": 4242, "host": "here"}),
                         ("proj_v2.tmp-bbbbbb", {"pid": 1, "host": "here"}),
                         ("proj_v2.tmp-cccccc", {"pid": 4242, "host": "other"})):
        (tmp_path / name).mkdir()
        (tmp_path / name / ".matfit-migrating").write_text(json.dumps(marker), encoding="utf-8")
    (tmp_path / "proj_v2.tmp-zz").mkdir()                     # 이름 꼴이 아님
    got = {os.path.basename(t.path): (t.alive, t.same_host) for t in cp.stale_tmps(str(tmp_path), "proj_v2")}
    assert got == {"proj_v2.tmp-aaaaaa": (True, True), "proj_v2.tmp-bbbbbb": (False, True),
                   "proj_v2.tmp-cccccc": (True, False)}


def test_cancel_runs_marks_copy_only(tmp_path):
    from ap_pkg_matfit.infrastructure.storage.sqlite_runs import SqliteRunStore
    from tests.fixtures.make_project import FakeClock

    db = tmp_path / "runs.sqlite3"
    store = SqliteRunStore(db, FakeClock())
    store.create_run("r-queued", "ph", "fp", None)
    store.close()
    cp = LocalTreeCopier()
    assert cp.cancel_runs(str(db), ["r-queued", "r-missing"], "v1 변환") == ("r-queued",)
    store = SqliteRunStore(db, FakeClock())
    try:
        assert str(store.load("r-queued").status) == "cancelled"
    finally:
        store.close()
    assert cp.cancel_runs(str(db), ["r-queued"], "v1 변환") == ()        # 이미 끝난 실행은 그대로


# ---------------------------------------------------------------- 화면·CLI 글

def test_plan_and_result_lines():
    mp = MethodPlan("bend", "bend_std_v1", "bend_recipe", "bending.3point@1", ("front", "rear"), ("pkg_a",),
                    ("c1", "c2"), "bend_std@0123456789ab", "bend_std", (mv.JIG_PER_CONDITION_NOTE,))
    rp = MethodPlan("rig", "chit_x", "rig_draft", "impact.chit@1", (), ("pkg_a", "pkg_b"), ("k1",), None, None, ())
    assert mv.method_line(mp) == "굽힘 bend_std_v1(bend_std에서 바뀜) — 조건 2 · PKG 1 · 케이스 2 · 조건마다 지그 다름"
    assert mv.method_line(rp) == "CHIT chit_x — PKG 2 · 케이스 1"
    res = MigrationResult("/d", 3, 4, ("bend_std_v1--pkg_a", "chit_x--pkg_a", "chit_x--pkg_b"), ("k9",),
                          (("bend_std", "bend_std_v1"),), ("r1",), ())
    lines = mv.result_lines(res, (mp, rp))
    assert lines[0] == "변환 완료: /d" and lines[1] == "다시 확정할 PKG별 시험 모델 3개(굽힘 1 · CHIT 2)"
    assert any(x.startswith("조건을 못 정한 CHIT 케이스 1개: k9") for x in lines)
    assert "이름을 바꾼 방법: bend_std → bend_std_v1" in lines and "복사본에서 취소한 실행: r1" in lines
    assert "runs/ 파일 3개는 원본과 공유합니다" in lines
    assert mv.progress_text(MigrationProgress("copy", 3, 10, 5 * 2**20, 10 * 2**20)) == "복사 3/10 파일 · 5/10 MB"
    assert mv.progress_text(MigrationProgress("verify", 0, 1, 0, 0)) == "v2 검사"


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS 하드링크·읽기 전용 파일")
def test_windows_hardlink_read_only(tmp_path):
    root = _tree(tmp_path)
    f = root / "runs" / "r1" / "out.bin"
    os.chmod(f, stat.S_IREAD)
    cp = LocalTreeCopier()
    assert cp.copy_file(str(f), str(tmp_path / "d" / "o.bin"), link=True) in ("linked", "copied")
    cp.remove_tree(str(tmp_path / "d"))
    assert not (tmp_path / "d").exists() and f.read_bytes() == b"x" * 1000
