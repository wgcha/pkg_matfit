"""시험 레시피 라이브러리 저장소(단계 25 계약 §2·§5·§9): 기본 레시피 8개, 버전 등록·불변, 끊긴 쓰기 복구, 충돌, 동시 등록,
해시 변조·손상 격리, 숨기기, 사용자 ID 우선, 잠금 시간 초과."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from ap_pkg_matfit.application import recipe_library_store as RS
from ap_pkg_matfit.application.ports import NullProjectLock
from ap_pkg_matfit.application.recipe_combos import check_method_id
from ap_pkg_matfit.application.recipe_library_store import LibraryVersion, RecipeLibraryStore
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.project_lock import OsProjectLock
from ap_pkg_matfit.infrastructure.files.recipe_library_files import BUILTIN_RECIPES, load_builtin_recipes
from tests.fixtures.make_project import FakeClock

BUILTIN_IDS = ["comp_front", "comp_rear", "bend_front", "bend_rear", "bend3_std", "tape_static_std", "tape_impact_std",
               "tape_shear_std", "compression_std"]
BODY = {"chit": {"load_type": "compression", "side": "rear", "tip": {"radius_mm": 1.5}}, "roles": [["1", "fixed"]]}


class _Files(LocalProjectFiles):
    """읽은 경로를 적고, `fail_on`으로 끝나는 파일의 쓰기에서 끊긴다(전원 차단 흉내)."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.reads: list[str] = []
        self.writes: list[str] = []
        self.fail_on = ""

    def read_bytes(self, rel, expect_sha256=None):
        self.reads.append(rel)
        return super().read_bytes(rel, expect_sha256)

    def write_bytes_atomic(self, rel, data, kind, format_version=1):
        if self.fail_on and rel.endswith(self.fail_on):
            raise OSError("끊김")
        self.writes.append(rel)
        return super().write_bytes_atomic(rel, data, kind, format_version)


def _store(root: Path, builtins=None, files=None, lock=None) -> RecipeLibraryStore:
    return RecipeLibraryStore(files or LocalProjectFiles(root), lock or OsProjectLock(root, "test", RS.LOCK_REL),
                              FakeClock(), load_builtin_recipes() if builtins is None else builtins)


def _dir(root: Path, rid: str = "") -> Path:
    return root / "test_recipes" / rid


def _meta(root: Path, rid: str) -> dict:
    return json.loads((_dir(root, rid) / "recipe.json").read_text(encoding="utf-8"))


def _index(root: Path) -> list[str]:
    data = json.loads((_dir(root) / "index.json").read_text(encoding="utf-8"))
    assert data["schema"] == 1
    return data["recipes"]


def _code(fn, *a, **kw) -> MatfitError:
    with pytest.raises(MatfitError) as e:
        fn(*a, **kw)
    return e.value


# ---------------------------------------------------------------- 기본 레시피

def test_builtin_recipes_without_writing(tmp_path):
    st = _store(tmp_path)
    rows = st.entries()
    assert [e.recipe_id for e in rows] == BUILTIN_IDS
    assert [e.kind for e in rows] == ["rig"] * 4 + ["bend", "tape", "tape_impact", "tape_shear", "compression"]
    for e, raw in zip(rows, load_builtin_recipes()):
        shape = "template" if "template" in raw else "body"
        want = LibraryVersion(1, content_hash({"kind": raw["kind"], shape: raw[shape]}), "", "", True)
        assert e.versions == (want,) and e.latest == want and (e.base, e.hidden, e.error) == ("builtin", False, "")
        assert st.entry(e.recipe_id) == e
    assert st.content("comp_rear", 1) == {"template": {"load_type": "compression", "side": "rear"}}
    bend = st.content("bend3_std", 1)
    assert set(bend) == {"body", "context"} and bend["context"] == {}
    assert bend["body"]["test_id"] == "bending.3point@1" and len(bend["body"]["conditions"]) == 2
    tape = st.content("tape_static_std", 1)
    assert set(tape["body"]) == {"jig"} and set(tape["body"]["jig"]) >= {"dcb", "enf", "mesh"}
    assert [e.recipe_id for e in st.entries("bend")] == ["bend3_std"] and len(st.entries("rig")) == 4
    assert list(tmp_path.iterdir()) == []                        # 읽기는 폴더도 잠금 파일도 만들지 않는다


def test_builtin_resource_is_packaged_and_public():
    assert BUILTIN_RECIPES.is_file() and BUILTIN_RECIPES.parent.parent.name == "resources"   # 패키지 데이터 resources/**
    rows = load_builtin_recipes()
    needs_rig = [r["recipe_id"] for r in rows if "body" not in r]                            # 시험기 값은 template만
    assert needs_rig == [*BUILTIN_IDS[:4], "tape_impact_std", "tape_shear_std"] and not any("rig" in r["body"] for r in rows if "body" in r)


def test_content_returns_a_copy(tmp_path):
    st = _store(tmp_path)
    st.content("bend3_std", 1)["body"]["mesh_id"] = "바꿈"
    st.content("comp_rear", 1)["template"].clear()
    assert st.content("bend3_std", 1)["body"]["mesh_id"] == "aligned_hexa_v1"
    assert st.content("comp_rear", 1)["template"]["side"] == "rear"


@pytest.mark.parametrize("row", [
    {"recipe_id": "a", "kind": "rig"},
    {"recipe_id": "a", "kind": "rig", "template": {}, "body": {}},
    {"recipe_id": "a", "kind": "rig", "template": []},
    {"recipe_id": "a--b", "kind": "rig", "template": {}},
    {"recipe_id": "a", "kind": "", "template": {}},
    {"recipe_id": "a", "kind": "rig", "template": {}, "note": "x"},
])
def test_bad_builtin_rows_rejected(tmp_path, row):
    assert _code(_store, tmp_path, [row]).code == ErrorCode.INVALID_INPUT


def test_duplicate_builtin_and_bad_resource_file_rejected(tmp_path):
    row = {"recipe_id": "a", "kind": "rig", "template": {}}
    assert _code(_store, tmp_path, [row, row]).code == ErrorCode.INVALID_INPUT
    p = tmp_path / "builtin.yaml"
    assert _code(load_builtin_recipes, p).code == ErrorCode.NOT_FOUND
    for text in ("schema: 2\nrecipes: []\n", "schema: 1\nrecipes: {}\n", "schema: 1\nrecipes: [a]\n", "- 1\n",
                 "a: [\n"):
        p.write_text(text, encoding="utf-8")
        assert _code(load_builtin_recipes, p).code == ErrorCode.INVALID_INPUT


# ---------------------------------------------------------------- 등록·버전

def test_update_builtin_starts_at_v2_and_keeps_resource(tmp_path):
    before = BUILTIN_RECIPES.read_bytes()
    st = _store(tmp_path)
    v1 = st.entry("comp_rear").versions[0]
    v2 = st.add_version("comp_rear", "rig", BODY, {}, "팁 반경 바꿈", 1)
    raw = (_dir(tmp_path, "comp_rear") / "v0002.json").read_bytes()
    assert (v2.rev, v2.builtin, v2.note, v2.sha256) == (2, False, "팁 반경 바꿈", sha256_bytes(raw))
    assert v2.registered_utc == FakeClock().now_utc()
    assert json.loads(raw) == {"schema": 1, "recipe_id": "comp_rear", "kind": "rig", "rev": 2, "body": BODY,
                               "context": {}}
    assert _meta(tmp_path, "comp_rear") == {
        "schema": 1, "recipe_id": "comp_rear", "kind": "rig", "base": "builtin", "hidden": False,
        "versions": [{"rev": 2, "sha256": v2.sha256, "registered_utc": v2.registered_utc, "note": v2.note}]}
    assert _index(tmp_path) == ["comp_rear"]
    again = _store(tmp_path)                                      # 다른 프로세스에서 연 것처럼
    e = again.entry("comp_rear")
    assert e.versions == (v1, v2) and e.base == "builtin" and e.latest == v2
    assert [x.recipe_id for x in again.entries()] == BUILTIN_IDS   # 자리(리소스 순서)는 그대로
    assert again.content("comp_rear", 1) == {"template": {"load_type": "compression", "side": "rear"}}
    assert again.content("comp_rear", 2) == {"body": BODY, "context": {}}
    assert BUILTIN_RECIPES.read_bytes() == before


def test_user_recipe_versions_are_immutable_and_sorted_after_builtins(tmp_path):
    st = _store(tmp_path)
    ctx = {"mesh_spec_hash": "ab" * 32}
    v1 = st.add_version("zz_mine", "bend", {"a": 1}, ctx, "", None)
    st.add_version("aa_mine", "rig", {"a": 1}, {}, "", None)
    first = (_dir(tmp_path, "zz_mine") / "v0001.json").read_bytes()
    v2 = st.add_version("zz_mine", "bend", {"a": 2}, ctx, "", 1)
    v3 = st.add_version("zz_mine", "bend", {"a": 1}, ctx, "", 2)   # 같은 내용이어도 번호는 새로(판단은 서비스가 한다)
    assert [v1.rev, v2.rev, v3.rev] == [1, 2, 3] and not v1.builtin
    assert (_dir(tmp_path, "zz_mine") / "v0001.json").read_bytes() == first
    assert st.content("zz_mine", 1) == {"body": {"a": 1}, "context": ctx}
    assert st.content("zz_mine", 2)["body"] == {"a": 2}
    assert [e.recipe_id for e in st.entries()] == [*BUILTIN_IDS, "aa_mine", "zz_mine"]
    assert _index(tmp_path) == ["aa_mine", "zz_mine"] and st.entry("zz_mine").base == "user"


def test_entries_read_only_recipe_json(tmp_path):
    files = _Files(tmp_path)
    st = _store(tmp_path, files=files)
    st.add_version("comp_rear", "rig", BODY, {}, "", 1)
    st.add_version("mine", "rig", BODY, {}, "", None)
    files.reads.clear()
    st.entries()
    assert {r.rpartition("/")[2] for r in files.reads} == {"index.json", "recipe.json"}


def test_add_version_rejections_write_nothing(tmp_path):
    st = _store(tmp_path)
    st.add_version("mine", "rig", BODY, {}, "", None)
    files = _Files(tmp_path)
    st = _store(tmp_path, files=files)
    cases = [
        (("mine", "rig", BODY, {}, "", None), ErrorCode.INVALID_INPUT),            # 이미 있는 ID
        (("comp_rear", "rig", BODY, {}, "", None), ErrorCode.INVALID_INPUT),       # 기본 레시피 ID
        (("none", "rig", BODY, {}, "", 1), ErrorCode.NOT_FOUND),
        (("mine", "bend", BODY, {}, "", 1), ErrorCode.INVALID_INPUT),              # 종류가 다름
        (("comp_rear", "bend", BODY, {}, "", 1), ErrorCode.INVALID_INPUT),
        (("a--b", "rig", BODY, {}, "", None), ErrorCode.INVALID_INPUT),            # check_method_id
        (("../x", "rig", BODY, {}, "", None), ErrorCode.INVALID_INPUT),
        (("new", "", BODY, {}, "", None), ErrorCode.INVALID_INPUT),
        (("new", "rig", [1], {}, "", None), ErrorCode.INVALID_INPUT),
        (("new", "rig", {"p": object()}, {}, "", None), ErrorCode.INVALID_INPUT),
        (("new", "rig", BODY, {}, "x" * 2001, None), ErrorCode.INVALID_INPUT),
    ]
    for args, code in cases:
        assert _code(st.add_version, *args).code == code, args[0]
    assert files.writes == []


def test_windows_reserved_names_are_refused_as_library_ids(tmp_path):
    """라이브러리 폴더 이름이 되는 ID라 Windows 예약 이름을 막는다. 프로젝트의 시험 레시피 ID 규칙은 그대로다."""
    st = _store(tmp_path)
    for rid in ("con", "prn", "aux", "nul", *(f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10))):
        check_method_id(rid)
        e = _code(st.add_version, rid, "rig", BODY, {}, "", None)
        assert e.code == ErrorCode.INVALID_INPUT and rid in e.message and "Windows" in e.message
        assert _code(st.entry, rid).code == ErrorCode.NOT_FOUND
        assert _code(_store, tmp_path, [{"recipe_id": rid, "kind": "rig", "template": {}}]).code == \
            ErrorCode.INVALID_INPUT
    assert list(tmp_path.iterdir()) == []
    for rid in ("con1", "com10", "com0", "nul_a", "aux-b"):       # 예약 이름으로 시작할 뿐인 이름은 된다
        assert st.add_version(rid, "rig", BODY, {}, "", None).rev == 1


def test_base_rev_mismatch_is_conflict(tmp_path):
    a, b = _store(tmp_path), _store(tmp_path)
    for rev in (1, 2, 3):
        a.add_version("comp_rear", "rig", {"n": rev}, {}, "", rev)
    e = _code(b.add_version, "comp_rear", "rig", BODY, {}, "", 3)
    assert e.code == ErrorCode.CONFLICT and "그 사이 v4가 등록됐습니다" in e.message and not e.retryable
    assert dict(e.detail) == {"reason": "newer_version", "latest_rev": "4", "base_rev": "3"}
    assert _code(b.add_version, "comp_rear", "rig", BODY, {}, "", 9).code == ErrorCode.CONFLICT   # 앞선 번호도
    assert [v.rev for v in b.entry("comp_rear").versions] == [1, 2, 3, 4]


# ---------------------------------------------------------------- 끊긴 쓰기

def test_orphan_version_file_is_skipped_not_overwritten(tmp_path):
    files = _Files(tmp_path)
    st = _store(tmp_path, files=files)
    files.fail_on = "recipe.json"                                 # 버전 파일만 쓰고 끊김
    with pytest.raises(OSError):
        st.add_version("comp_rear", "rig", {"lost": 1}, {}, "", 1)
    orphan = _dir(tmp_path, "comp_rear") / "v0002.json"
    before = orphan.read_bytes()
    files.fail_on = ""
    assert [v.rev for v in st.entry("comp_rear").versions] == [1]  # 목록에 없는 버전은 없는 것
    assert _code(st.content, "comp_rear", 2).code == ErrorCode.NOT_FOUND
    v = st.add_version("comp_rear", "rig", BODY, {}, "", 1)
    assert v.rev == 3 and orphan.read_bytes() == before
    assert [x.rev for x in st.entry("comp_rear").versions] == [1, 3]
    assert st.add_version("comp_rear", "rig", BODY, {}, "", 3).rev == 4


def test_missing_index_row_is_resumed_on_next_registration(tmp_path):
    files = _Files(tmp_path)
    st = _store(tmp_path, files=files)
    st.set_hidden("bend_rear", True)                              # 색인은 이미 있다
    st.set_hidden("bend_rear", False)
    files.fail_on = "index.json"                                  # recipe.json까지 쓰고 끊김
    with pytest.raises(OSError):
        st.add_version("mine", "rig", {"n": 1}, {}, "", None)
    with pytest.raises(OSError):
        st.add_version("comp_rear", "rig", {"n": 1}, {}, "", 1)
    files.fail_on = ""
    assert [e.recipe_id for e in st.entries()] == BUILTIN_IDS
    assert _code(st.entry, "mine").code == ErrorCode.NOT_FOUND
    assert _code(st.set_hidden, "mine", True).code == ErrorCode.NOT_FOUND
    assert st.entry("comp_rear").latest.rev == 2                   # 기본 레시피 ID는 색인 없이도 안다
    assert _code(st.add_version, "mine", "bend", BODY, {}, "", None).code == ErrorCode.INVALID_INPUT
    assert st.add_version("mine", "rig", {"n": 2}, {}, "", None).rev == 2      # 이어 쓴다
    assert [v.rev for v in st.entry("mine").versions] == [1, 2] and st.content("mine", 1)["body"] == {"n": 1}
    st.add_version("comp_rear", "rig", {"n": 2}, {}, "", 2)
    assert _index(tmp_path) == ["bend_rear", "comp_rear", "mine"]


def test_broken_index_is_rebuilt_from_folders(tmp_path):
    st = _store(tmp_path)
    for rid in ("m1", "m2"):
        st.add_version(rid, "rig", BODY, {}, "", None)
    for text in ("{", '{"schema": 1}'):
        (_dir(tmp_path) / "index.json").write_text(text, encoding="utf-8")
        assert [e.recipe_id for e in st.entries()][-2:] == ["m1", "m2"]
    st.add_version("m3", "rig", BODY, {}, "", None)
    assert _index(tmp_path) == ["m1", "m2", "m3"]


def test_deleted_index_is_rebuilt_from_folders(tmp_path):
    """색인 파일이 아예 없어져도 사용자 레시피는 목록에 남고, 다음 쓰기(갱신·숨기기)가 색인을 모두 담아 다시 쓴다."""
    st = _store(tmp_path)
    assert [e.recipe_id for e in st.entries()] == BUILTIN_IDS and list(tmp_path.iterdir()) == []      # 처음 쓰는 라이브러리
    for rid in ("m1", "m2"):
        st.add_version(rid, "rig", BODY, {}, "", None)
    st.add_version("comp_rear", "rig", BODY, {}, "", 1)
    (_dir(tmp_path) / "no_recipe").mkdir()                        # recipe.json이 없는 폴더는 레시피가 아니다
    index = _dir(tmp_path) / "index.json"
    for write in (lambda: st.add_version("m1", "rig", {"n": 2}, {}, "", 1), lambda: st.set_hidden("m2", True)):
        index.unlink()
        assert [e.recipe_id for e in st.entries()] == [*BUILTIN_IDS, "m1", "m2"] and not index.exists()
        assert st.entry("m2").latest.rev == 1 and st.content("m2", 1)["body"] == BODY
        assert _code(st.add_version, "m2", "rig", BODY, {}, "", None).code == ErrorCode.INVALID_INPUT      # 있는 ID다
        write()
        assert _index(tmp_path) == ["comp_rear", "m1", "m2"]


def test_first_registration_cut_before_the_index_is_listed(tmp_path):
    files = _Files(tmp_path)
    st = _store(tmp_path, files=files)
    files.fail_on = "index.json"                                  # 색인이 한 번도 없던 라이브러리
    with pytest.raises(OSError):
        st.add_version("mine", "rig", {"n": 1}, {}, "", None)
    files.fail_on = ""
    assert [e.recipe_id for e in st.entries()] == [*BUILTIN_IDS, "mine"]
    assert st.add_version("mine", "rig", {"n": 2}, {}, "", 1).rev == 2 and _index(tmp_path) == ["mine"]


# ---------------------------------------------------------------- 동시 등록·잠금

def test_two_stores_registering_together_never_share_a_version(tmp_path):
    n = 8
    stores = [_store(tmp_path), _store(tmp_path)]
    got: list[tuple[int, str]] = []
    conflicts: list[MatfitError] = []
    start = threading.Barrier(len(stores))

    def work(k: int) -> None:
        st = stores[k]
        start.wait()
        for i in range(n):
            while True:
                try:
                    v = st.add_version("comp_rear", "rig", {"who": k, "i": i}, {}, "", st.entry("comp_rear").latest.rev)
                except MatfitError as e:
                    assert e.code == ErrorCode.CONFLICT and dict(e.detail)["reason"] == "newer_version"
                    conflicts.append(e)
                    continue
                got.append((v.rev, v.sha256))
                break

    threads = [threading.Thread(target=work, args=(k,)) for k in range(len(stores))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    e = stores[0].entry("comp_rear")
    assert sorted(r for r, _ in got) == list(range(2, 2 + 2 * n)) == [v.rev for v in e.versions[1:]]
    assert dict(got) == {v.rev: v.sha256 for v in e.versions[1:]}
    bodies = [stores[1].content("comp_rear", v.rev)["body"] for v in e.versions[1:]]
    assert sorted((b["who"], b["i"]) for b in bodies) == [(k, i) for k in range(2) for i in range(n)]


def test_same_new_id_registered_together_succeeds_once(tmp_path):
    results: list[object] = []
    start = threading.Barrier(4)

    def work(k: int) -> None:
        st = _store(tmp_path)
        start.wait()
        try:
            results.append(st.add_version("mine", "rig", {"who": k}, {}, "", None).rev)
        except MatfitError as e:
            results.append(e.code)

    threads = [threading.Thread(target=work, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert sorted(results, key=str) == [1] + [ErrorCode.INVALID_INPUT] * 3
    assert len(_store(tmp_path).entry("mine").versions) == 1


def test_lock_timeout_blocks_writes_but_not_reads(tmp_path, monkeypatch):
    assert RS.LOCK_TIMEOUT_S == 5.0 and RS.LOCK_REL == "test_recipes/.lock"
    monkeypatch.setattr(RS, "LOCK_TIMEOUT_S", 0.1)
    files = _Files(tmp_path)
    st = _store(tmp_path, files=files)
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with OsProjectLock(tmp_path, "gui", RS.LOCK_REL).hold(5.0):
            held.set()
            done.wait(30)

    t = threading.Thread(target=hold)
    t.start()
    try:
        assert held.wait(10)
        for call in (lambda: st.add_version("comp_rear", "rig", BODY, {}, "", 1),
                     lambda: st.set_hidden("comp_rear", True)):
            e = _code(call)
            assert e.code == ErrorCode.CONFLICT and e.retryable and dict(e.detail)["reason"] == "lock_timeout"
        assert len(st.entries()) == len(BUILTIN_IDS) and st.content("comp_rear", 1) and files.writes == []
    finally:
        done.set()
        t.join(30)
    assert st.add_version("comp_rear", "rig", BODY, {}, "", 1).rev == 2


# ---------------------------------------------------------------- 변조·손상

def test_tampered_version_file_is_hash_mismatch(tmp_path):
    st = _store(tmp_path)
    st.add_version("comp_rear", "rig", BODY, {}, "", 1)
    st.add_version("comp_rear", "rig", BODY, {}, "", 2)
    p = _dir(tmp_path, "comp_rear") / "v0002.json"
    p.write_bytes(p.read_bytes().replace(b"1.5", b"1.6"))
    assert _code(st.content, "comp_rear", 2).code == ErrorCode.HASH_MISMATCH
    assert st.content("comp_rear", 1) and st.content("comp_rear", 3)["body"] == BODY    # 다른 버전은 그대로
    p.unlink()
    assert _code(st.content, "comp_rear", 2).code == ErrorCode.NOT_FOUND
    for rid, rev in (("comp_rear", 9), ("none", 1), ("../index", 1)):
        assert _code(st.content, rid, rev).code == ErrorCode.NOT_FOUND


@pytest.mark.parametrize("change", [
    {"schema": 2}, {"recipe_id": "other"}, {"kind": 3}, {"base": "team"}, {"hidden": "no"}, {"versions": []},
    {"versions": [{"rev": 2, "sha256": "ab", "registered_utc": "", "note": ""}]},
    {"versions": [{"rev": 0, "sha256": "a" * 64, "registered_utc": "", "note": ""}]},
    {"versions": [{"rev": r, "sha256": "a" * 64, "registered_utc": "", "note": ""} for r in (2, 2)]},
    None,
])
def test_damaged_recipe_json_is_isolated(tmp_path, change):
    st = _store(tmp_path)
    st.add_version("bad", "rig", BODY, {}, "", None)
    st.add_version("good", "rig", BODY, {}, "", None)
    p = _dir(tmp_path, "bad") / "recipe.json"
    p.write_text("{깨짐" if change is None else json.dumps({**_meta(tmp_path, "bad"), **change}), encoding="utf-8")
    broken = p.read_bytes()
    rows = {e.recipe_id: e for e in st.entries("rig")}
    assert list(rows) == ["comp_front", "comp_rear", "bend_front", "bend_rear", "bad", "good"]
    assert "bad" in rows["bad"].error and rows["bad"].versions == () and rows["bad"].latest is None
    assert all(not e.error for rid, e in rows.items() if rid != "bad")
    for call in (lambda: st.entry("bad"), lambda: st.content("bad", 1), lambda: st.set_hidden("bad", True),
                 lambda: st.add_version("bad", "rig", BODY, {}, "", 1),
                 lambda: st.add_version("bad", "rig", BODY, {}, "", None)):
        assert _code(call).code == ErrorCode.INVALID_STATE
    assert p.read_bytes() == broken                               # 손상된 파일에는 쓰지 않는다


def test_damaged_builtin_update_and_missing_recipe_json(tmp_path):
    st = _store(tmp_path)
    st.add_version("comp_rear", "rig", BODY, {}, "", 1)
    st.add_version("mine", "rig", BODY, {}, "", None)
    (_dir(tmp_path, "comp_rear") / "recipe.json").write_text("[]", encoding="utf-8")
    (_dir(tmp_path, "mine") / "recipe.json").unlink()
    rows = {e.recipe_id: e for e in st.entries()}
    assert list(rows) == [*BUILTIN_IDS, "mine"]
    assert {rid for rid, e in rows.items() if e.error} == {"comp_rear", "mine"}
    assert (rows["comp_rear"].kind, rows["comp_rear"].base) == ("rig", "builtin")
    assert st.add_version("mine", "rig", {"n": 2}, {}, "", None).rev == 2     # 남은 v1 파일은 덮지 않는다
    assert not st.entry("mine").error


def test_builtin_kind_change_is_reported(tmp_path):
    _store(tmp_path).add_version("comp_rear", "rig", BODY, {}, "", 1)
    st = _store(tmp_path, [{"recipe_id": "comp_rear", "kind": "bend", "template": {}}])
    assert "종류" in st.entries()[0].error


# ---------------------------------------------------------------- 숨기기

def test_hide_and_show_builtin_and_user(tmp_path):
    files = _Files(tmp_path)
    st = _store(tmp_path, files=files)
    st.add_version("mine", "rig", BODY, {}, "", None)
    assert st.set_hidden("comp_rear", True).hidden and st.set_hidden("mine", True).hidden
    assert _meta(tmp_path, "comp_rear") == {"schema": 1, "recipe_id": "comp_rear", "kind": "rig", "base": "builtin",
                                            "hidden": True, "versions": []}
    assert _index(tmp_path) == ["comp_rear", "mine"]
    assert [e.recipe_id for e in st.entries()] == [r for r in BUILTIN_IDS if r != "comp_rear"]
    assert [e.recipe_id for e in st.entries(include_hidden=True)] == [*BUILTIN_IDS, "mine"]
    assert st.entry("mine").hidden and st.content("mine", 1)["body"] == BODY       # 숨겨도 읽힌다
    assert _code(st.add_version, "mine", "rig", BODY, {}, "", None).code == ErrorCode.INVALID_INPUT   # 숨긴 ID도 있는 ID
    n = len(files.writes)
    st.set_hidden("mine", True)
    st.set_hidden("bend_rear", False)
    assert len(files.writes) == n                                  # 바뀌는 것이 없으면 쓰지 않는다
    assert not st.set_hidden("comp_rear", False).hidden and st.entry("comp_rear").versions[0].builtin
    st.add_version("mine", "rig", BODY, {}, "", 1)                 # 갱신하면 숨김을 푼다
    assert not st.entry("mine").hidden and len(st.entries()) == len(BUILTIN_IDS) + 1
    assert _code(st.set_hidden, "none", True).code == ErrorCode.NOT_FOUND


def test_update_hidden_builtin_unhides_and_starts_at_v2(tmp_path):
    st = _store(tmp_path)
    st.set_hidden("comp_rear", True)
    assert st.add_version("comp_rear", "rig", BODY, {}, "", 1).rev == 2
    e = st.entry("comp_rear")
    assert not e.hidden and [v.rev for v in e.versions] == [1, 2] and e.base == "builtin"


# ---------------------------------------------------------------- 프로그램 기본 레시피가 바뀔 때

def test_user_id_wins_over_later_builtin(tmp_path):
    _store(tmp_path, []).add_version("comp_rear", "bend", {"mine": 1}, {}, "", None)
    st = _store(tmp_path)
    assert [e.recipe_id for e in st.entries()] == [r for r in BUILTIN_IDS if r != "comp_rear"] + ["comp_rear"]
    e = st.entry("comp_rear")
    assert (e.base, e.kind) == ("user", "bend") and [(v.rev, v.builtin) for v in e.versions] == [(1, False)]
    assert st.content("comp_rear", 1) == {"body": {"mine": 1}, "context": {}}
    assert st.add_version("comp_rear", "bend", {"mine": 2}, {}, "", 1).rev == 2
    assert _meta(tmp_path, "comp_rear")["base"] == "user"


def test_builtin_removed_from_program(tmp_path):
    st = _store(tmp_path)
    st.add_version("comp_rear", "rig", BODY, {}, "", 1)
    st.set_hidden("bend_rear", True)                               # 갱신 없이 숨기기만 한 기본 레시피
    st = _store(tmp_path, [r for r in load_builtin_recipes() if r["recipe_id"] in ("comp_front",)])
    assert [e.recipe_id for e in st.entries(include_hidden=True)] == ["comp_front", "comp_rear"]
    assert [(v.rev, v.builtin) for v in st.entry("comp_rear").versions] == [(2, False)]
    assert _code(st.content, "comp_rear", 1).code == ErrorCode.NOT_FOUND
    assert st.add_version("comp_rear", "rig", BODY, {}, "", 2).rev == 3
    assert _code(st.entry, "bend_rear").code == ErrorCode.NOT_FOUND
    assert st.add_version("bend_rear", "bend", BODY, {}, "", None).rev == 1       # 비어 있는 ID는 새로 쓸 수 있다
    assert st.entry("bend_rear").base == "user"


def test_works_with_null_lock_and_files_without_root(tmp_path):
    """포트 규칙만 쓴다: 잠금 없는 조립, `root` 속성 없는 ProjectFiles에서도 돈다(색인이 깨지면 기본만 보인다)."""
    class _Port:
        def __init__(self) -> None:
            self._f = LocalProjectFiles(tmp_path)
            for n in ("write_bytes_atomic", "write_json_atomic", "read_bytes", "read_json", "exists"):
                setattr(self, n, getattr(self._f, n))

    st = _store(tmp_path, files=_Port(), lock=NullProjectLock())
    assert st.add_version("mine", "rig", BODY, {}, "", None).rev == 1 and len(st.entries()) == len(BUILTIN_IDS) + 1
    assert not os.path.exists(tmp_path / "test_recipes" / ".lock")
    (_dir(tmp_path) / "index.json").write_text("{", encoding="utf-8")
    assert [e.recipe_id for e in st.entries()] == BUILTIN_IDS
