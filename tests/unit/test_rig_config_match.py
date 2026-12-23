"""시험기 설정 맞춤(`ProjectRigs.match_config`·`apply_config`·`add_variant`, 계약 stage25 §6)과 같은 원본 찾기. 대역 시험기와
골격 시험기만 쓴다."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

import ap_pkg_matfit
from ap_pkg_matfit.application.rig_library import FixtureLibrary, ProjectRigs
from ap_pkg_matfit.application.rig_service import RigService
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.recipe_library import ValueChange
from ap_pkg_matfit.domain.rig import RigConfig, rig_config_issues
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO

STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"
FULL_RIG = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna" / "chit_rig_skeleton10.k"
SID = "chit_standin"


class Env:
    def __init__(self, tmp: Path) -> None:
        self.io = LsDynaRigIO()
        self.lib_root, self.proj = tmp / "lib", tmp / "proj"
        for d in (self.lib_root, self.proj):
            d.mkdir()
        self.lib = FixtureLibrary(LocalProjectFiles(self.lib_root), self.io)
        self.lib.ensure_builtin(SID, STANDIN)
        self.rigs = ProjectRigs(LocalProjectFiles(self.proj), self.io, self.lib)

    def snapshot(self) -> dict[str, bytes]:
        return {str(p.relative_to(r.parent)): p.read_bytes() for r in (self.lib_root, self.proj)
                for p in sorted(r.rglob("*")) if p.is_file()}


@pytest.fixture()
def env(tmp_path):
    return Env(tmp_path)


def _spare(cfg: RigConfig) -> int:
    """장착 파트도 하중 센서도 아닌 fixed 파트."""
    return next(p for p, r in cfg.roles
                if r == "fixed" and p not in (cfg.interface.mount_pid, cfg.interface.force.entity_id))


def _flip(cfg: RigConfig) -> RigConfig:
    """역할 하나(고정 → 제외)와 하중 부호를 바꾼 설정."""
    pid = _spare(cfg)
    ifc = replace(cfg.interface, force=replace(cfg.interface.force, sign=-cfg.interface.force.sign))
    return replace(cfg, roles=tuple((p, "drop" if p == pid else r) for p, r in cfg.roles), interface=ifc)


def _bump(cfg: RigConfig, dz: float) -> RigConfig:
    x, y, z = cfg.interface.mount_center
    return replace(cfg, interface=replace(cfg.interface, mount_center=(x, y, z + dz)))


def _raises(code: ErrorCode, fn) -> MatfitError:  # noqa: ANN001
    with pytest.raises(MatfitError) as e:
        fn()
    assert e.value.code == code
    return e.value


# ---------------------------------------------------------------- 판정

def test_match_same_apply_conflict_missing_without_writing(env):
    cur = env.rigs.get(SID).config
    want = _flip(cur)
    before = env.snapshot()
    m = env.rigs.match_config(cur, {SID})
    assert (m.action, m.rig_id, m.current, m.changes) == ("same", SID, cur, ())     # 다른 곳에서 써도 같으면 그대로
    m = env.rigs.match_config(want, ())
    sign = cur.interface.force.sign
    assert (m.action, m.rig_id, m.current) == ("apply", SID, cur)
    assert m.changes == (ValueChange(f"roles.{_spare(cur)}", "fixed", "drop"),
                         ValueChange("interface.force.sign", sign, -sign))
    c = env.rigs.match_config(want, {SID})
    assert (c.action, c.rig_id, c.current, c.changes) == ("conflict", SID, cur, m.changes)
    m = env.rigs.match_config(replace(want, rig_id="gone", rig_sha256="0" * 64), ())
    assert (m.action, m.rig_id, m.current, m.changes, m.source_changed) == ("missing", "gone", None, (), False)
    assert env.snapshot() == before


def test_match_ignores_rig_id_and_finds_same_source_under_another_name(env):
    cur = env.rigs.get(SID).config
    m = env.rigs.match_config(replace(cur, rig_id="other_pc_name"), ())
    assert (m.action, m.rig_id, m.changes) == ("same", SID, ())
    m = env.rigs.match_config(replace(_flip(cur), rig_id="other_pc_name"), ())
    assert (m.action, m.rig_id) == ("apply", SID) and not any("rig_id" in c.path for c in m.changes)


def test_match_same_id_with_other_source_that_does_not_fit_is_unfit(env):
    """같은 ID 시험기의 원본이 바뀌었고 파트가 다르면 쓸 수 없다. '이 PC에 없음'(missing)과 구분한다."""
    env.lib.register("rig", FULL_RIG, "rig_a")
    want = replace(env.rigs.get(SID).config, rig_id="rig_a", rig_sha256="1" * 64)
    m = env.rigs.match_config(want, ())
    assert (m.action, m.rig_id, m.current, m.changes, m.source_changed) == \
        ("unfit", "rig_a", env.rigs.get("rig_a").config, (), True)


def test_match_uses_the_current_source_when_the_same_rig_was_updated(env, tmp_path):
    """같은 ID 시험기의 원본만 바뀌었으면(내장 시험기 갱신) 설정이 지금 원본에 맞는지 보고 지금 원본으로 판정한다."""
    old = env.rigs.get(SID).config
    old_copy = env.rigs.add_variant(_bump(old, 5.0), SID)                 # 예전 원본을 가진 프로젝트 복사본
    new = tmp_path / "new.k"
    new.write_bytes(b"$ updated\n" + STANDIN.read_bytes())
    env.lib.ensure_builtin(SID, new)
    cur = env.rigs.get(SID).config
    assert cur.rig_sha256 != old.rig_sha256 and replace(cur, rig_sha256=old.rig_sha256) == old
    m = env.rigs.match_config(old, ())                                    # 예전 원본이 아직 있으면 그것을 쓴다
    assert (m.action, m.rig_id, m.source_changed) == ("apply", old_copy.model.rig_id, False)
    env.rigs.drop_variant(old_copy.model.rig_id)
    before = env.snapshot()
    m = env.rigs.match_config(old, {SID})
    assert (m.action, m.rig_id, m.current, m.changes, m.source_changed) == ("same", SID, cur, (), True)
    want = _flip(old)
    for in_use, action in (((), "apply"), ({SID}, "conflict")):
        for rigs in (env.rigs, env.rigs.trial()):
            m = rigs.match_config(want, in_use)
            assert (m.action, m.rig_id, m.current, m.source_changed) == (action, SID, cur, True)
            assert {c.path for c in m.changes} == {f"roles.{_spare(old)}", "interface.force.sign"}
    mount, spare = old.interface.mount_pid, _spare(old)                   # 지금 원본에 맞지 않는 설정
    force = old.interface.force
    for bad in (replace(old, roles=old.roles[1:]), replace(old, roles=(*old.roles[1:], (999999, "fixed"))),
                replace(old, roles=tuple((p, "drop" if p == mount else r) for p, r in old.roles)),
                replace(old, interface=replace(old.interface, force=replace(force, contact="rig", entity_id=987))),
                replace(old, roles=tuple((p, "drop" if p == spare else r) for p, r in old.roles),
                        interface=replace(old.interface, force=replace(force, contact="section", entity_id=spare)))):
        assert env.rigs.match_config(bad, ()).action == "unfit"
        assert rig_config_issues(env.rigs.get(SID).model, replace(bad, rig_sha256=cur.rig_sha256))
    assert env.rigs.match_config(replace(old, rig_id="other_pc_name"), ()).action == "missing"
    assert env.snapshot() == before


def test_match_prefers_same_id_then_list_order(env):
    cur = env.rigs.get(SID).config
    for i, name in enumerate(("b_copy", "a_copy"), start=1):       # 목록 순서 = 프로젝트 복사본(ID 순) → 내장
        env.rigs.project.copy_from(env.lib.builtin, SID, name)
        env.rigs.apply_config(_bump(cur, float(i)), name)
    assert [r.model.rig_id for r in env.rigs.list()] == ["a_copy", "b_copy", SID]
    want = _bump(cur, 9.0)
    assert env.rigs.match_config(want, ()).rig_id == SID                                   # 같은 ID 먼저
    m = env.rigs.match_config(want, {SID})
    assert (m.action, m.rig_id) == ("apply", "a_copy") and m.current == env.rigs.get("a_copy").config
    assert env.rigs.match_config(replace(want, rig_id="gone"), {"a_copy"}).rig_id == "b_copy"   # 없으면 목록 순서
    m = env.rigs.match_config(want, {SID, "a_copy", "b_copy"})
    assert (m.action, m.rig_id) == ("conflict", SID)
    m = env.rigs.match_config(_bump(cur, 1.0), {SID, "a_copy", "b_copy"})     # 설정이 같은 후보가 먼저
    assert (m.action, m.rig_id) == ("same", "b_copy")


def test_match_uses_project_overlay_not_library_default(env):
    cur = env.rigs.get(SID).config
    env.rigs.set_interface(SID, _bump(cur, 1.0).interface)
    assert env.rigs.match_config(_bump(cur, 1.0), {SID}).action == "same"
    assert env.rigs.match_config(cur, {SID}).action == "conflict"


# ---------------------------------------------------------------- 적용·되돌리기

def test_apply_config_writes_overlay_once_and_restore(env):
    cur = env.rigs.get(SID).config
    want = replace(_flip(cur), rig_id="other_pc_name")
    lib_before = {k: v for k, v in env.snapshot().items() if k.startswith("lib")}
    rec = env.rigs.apply_config(want, SID)
    assert rec.config == replace(want, rig_id=SID) == env.rigs.get(SID).config
    assert env.rigs.match_config(want, {SID}).action == "same"
    assert {k: v for k, v in env.snapshot().items() if k.startswith("lib")} == lib_before      # 전역은 그대로
    assert env.rigs.restore_config(cur).config == cur == env.rigs.get(SID).config
    other = replace(cur, rig_sha256="2" * 64)
    _raises(ErrorCode.INVALID_INPUT, lambda: env.rigs.restore_config(other))


def test_apply_config_on_project_copy_writes_its_own_file(env):
    env.rigs.project.copy_from(env.lib.builtin, SID, SID)          # 예전 프로젝트 복사본(전역과 같은 ID)
    want = _flip(env.rigs.get(SID).config)
    assert env.rigs.apply_config(want, SID).config == want
    assert RigService(LocalProjectFiles(env.proj), env.io).get(SID).config == want
    assert not (env.proj / "inputs" / "rig_refs").exists()


def test_apply_config_refuses_bad_values_without_writing(env):
    cur = env.rigs.get(SID).config
    before = env.snapshot()
    mount = cur.interface.mount_pid
    bad = [replace(cur, rig_sha256="3" * 64), replace(cur, roles=cur.roles[1:]),
           replace(cur, roles=cur.roles + cur.roles[:1]),
           replace(cur, roles=cur.roles[1:] + ((999999, "fixed"),)),
           replace(cur, interface=replace(cur.interface, mount_pid=999999)),
           replace(cur, roles=tuple((p, "drop" if p == mount else r) for p, r in cur.roles))]
    for want in bad:
        _raises(ErrorCode.INVALID_INPUT, lambda want=want: env.rigs.apply_config(want, SID))
        _raises(ErrorCode.INVALID_INPUT, lambda want=want: env.rigs.add_variant(want, SID))
    _raises(ErrorCode.NOT_FOUND, lambda: env.rigs.apply_config(cur, "none"))
    env.rigs.apply_config(cur, SID)                                 # 같은 설정이면 쓰지 않는다
    assert env.snapshot() == before


# ---------------------------------------------------------------- 새 시험기로 추가

def test_add_variant_copies_source_bytes_and_keeps_original(env):
    cur = env.rigs.get(SID).config
    want = replace(_flip(cur), rig_id="other_pc_name")
    rec = env.rigs.add_variant(want, SID)
    assert rec.model.rig_id == rec.config.rig_id == f"{SID}_2" and env.rigs.origin(f"{SID}_2") == "project"
    assert rec.config == replace(want, rig_id=f"{SID}_2") == env.rigs.get(f"{SID}_2").config
    assert (env.proj / "inputs/fixtures" / f"{SID}_2" / "rig.k").read_bytes() == STANDIN.read_bytes()
    assert env.rigs.get(SID).config == cur and env.rigs.source(f"{SID}_2") == env.rigs.source(SID)
    m = env.rigs.match_config(want, {SID, f"{SID}_2"})
    assert (m.action, m.rig_id) == ("same", f"{SID}_2")             # 다시 불러오면 그 사본을 쓴다
    assert env.rigs.global_rig_id(f"{SID}_2") == SID


def test_add_variant_from_library_overlay_and_project_copy(env):
    env.lib.register("rig", FULL_RIG, "rig_a")
    base = env.rigs.get("rig_a").config
    env.rigs.apply_config(_bump(base, 1.0), "rig_a")                # 덮어쓰기 설정이 있어도 원하는 설정만 남는다
    two = env.rigs.add_variant(_bump(base, 2.0), "rig_a")
    three = env.rigs.add_variant(_bump(base, 3.0), "rig_a_2")       # 원본이 프로젝트 복사본
    four = env.rigs.add_variant(_bump(base, 4.0), "rig_a")
    assert [r.model.rig_id for r in (two, three, four)] == ["rig_a_2", "rig_a_2_2", "rig_a_3"]
    for i, rid in enumerate(("rig_a", "rig_a_2", "rig_a_2_2", "rig_a_3"), start=1):
        assert env.rigs.get(rid).config == replace(_bump(base, float(i)), rig_id=rid)
        assert env.rigs.source(rid)[0] == FULL_RIG.read_bytes()


def test_add_variant_skips_used_folders_and_global_ids(env):
    cur = env.rigs.get(SID).config
    env.rigs.project.copy_from(env.lib.builtin, SID, f"{SID}_2")
    env.rigs.project.remove(f"{SID}_2")                             # 목록에서만 뺀 폴더(파일은 남아 있다)
    env.lib.register("rig", FULL_RIG, f"{SID}_3")                   # 전역 시험기를 가리지 않는다
    env.lib.register("rig", FULL_RIG, f"{SID}_4")
    env.lib.remove("rig", f"{SID}_4")
    left = env.proj / "inputs/fixtures" / f"{SID}_5"
    left.mkdir(parents=True)
    (left / "rig.k").write_bytes(b"$ left over\n")
    assert env.rigs.add_variant(_flip(cur), SID).model.rig_id == f"{SID}_6"
    assert (left / "rig.k").read_bytes() == b"$ left over\n"


def test_add_variant_id_stays_within_64(env):
    long = "r" * 64
    env.lib.register("rig", FULL_RIG, long)
    base = env.rigs.get(long).config
    ids = [env.rigs.add_variant(_bump(base, float(i)), long).model.rig_id for i in range(1, 10)]
    assert ids[0] == "r" * 62 + "_2" and ids[-1] == "r" * 61 + "_10" and all(len(i) == 64 for i in ids)


# ---------------------------------------------------------------- 같은 원본의 전역 시험기

def test_global_rig_id_prefers_same_id_then_builtin_then_library(env):
    assert env.rigs.global_rig_id(SID) == SID
    env.lib.register("rig", STANDIN, "twin")
    assert env.rigs.global_rig_id("twin") == "twin"
    env.rigs.project.copy_from(env.lib.builtin, SID, "mine")
    assert env.rigs.global_rig_id("mine") == SID
    env.rigs.project.import_rig(FULL_RIG, "only_here")
    assert env.rigs.global_rig_id("only_here") is None
    env.lib.register("rig", FULL_RIG, "full")
    assert env.rigs.global_rig_id("only_here") == "full"
    env.lib.remove("rig", "full")                                   # 목록에서 뺀 시험기는 쓰지 않는다
    assert env.rigs.global_rig_id("only_here") is None
    _raises(ErrorCode.NOT_FOUND, lambda: env.rigs.global_rig_id("none"))


def test_migrate_does_not_copy_variants_of_library_rigs(env):
    cur = env.rigs.get(SID).config
    env.lib.register("rig", FULL_RIG, "rig_a")
    env.rigs.add_variant(_flip(cur), SID)
    env.rigs.add_variant(_bump(env.rigs.get("rig_a").config, 1.0), "rig_a")
    before = env.snapshot()
    got = {(m.rig_id, m.library_id, m.status) for m in env.rigs.migrate_to_library()}
    assert got == {(f"{SID}_2", SID, "same"), ("rig_a_2", "rig_a", "same")}
    assert env.snapshot() == before


def test_migrate_copies_one_of_several_same_source_copies(env):
    env.rigs.project.import_rig(FULL_RIG, "old_rig")                # 예전 프로젝트 복사본, 전역에는 없음
    env.rigs.add_variant(_bump(env.rigs.get("old_rig").config, 1.0), "old_rig")
    got = [(m.rig_id, m.library_id, m.status) for m in env.rigs.migrate_to_library()]
    assert got == [("old_rig", "old_rig", "copied"), ("old_rig_2", "old_rig", "same")]
    assert [r.model.rig_id for r in env.lib.rigs.list()] == ["old_rig"]


# ---------------------------------------------------------------- 쓰지 않고 해 보기(trial)

def _both(env, act) -> None:  # noqa: ANN001
    """사본에 해 본 결과(목록·판정)와 실제로 한 결과가 같고, 사본은 파일을 쓰지 않는다."""
    trial, before = env.rigs.trial(), env.snapshot()
    act(trial)
    assert env.snapshot() == before
    want = [(r.model, r.config) for r in trial.list()]
    act(env.rigs)
    assert [(r.model, r.config) for r in env.rigs.list()] == want


def test_trial_gives_the_same_list_as_the_real_thing_without_writing(env):
    env.lib.register("rig", FULL_RIG, "rig_a")
    cur, full = env.rigs.get(SID).config, env.rigs.get("rig_a").config
    env.rigs.add_variant(_bump(full, 1.0), "rig_a")                 # 이미 있는 프로젝트 복사본 rig_a_2

    def act(rigs) -> None:  # noqa: ANN001
        rigs.apply_config(_flip(cur), SID)
        assert rigs.add_variant(_bump(cur, 1.0), SID).config.rig_id == f"{SID}_2"
        assert rigs.add_variant(_bump(cur, 2.0), SID).config.rig_id == f"{SID}_3"
        assert rigs.add_variant(_bump(cur, 3.0), f"{SID}_2").config.rig_id == f"{SID}_2_2"      # 사본의 사본
        assert rigs.add_variant(_bump(full, 3.0), "rig_a").config.rig_id == "rig_a_3"   # 이미 있는 이름은 건너뛴다
        rigs.apply_config(_bump(full, 2.0), "rig_a_2")
        rigs.restore_config(_bump(cur, 4.0))
        m = rigs.match_config(_bump(cur, 9.0), {SID, f"{SID}_2"})
        assert (m.action, m.rig_id) == ("apply", f"{SID}_2_2")

    _both(env, act)


def test_trial_branches_do_not_leak(env):
    cur = env.rigs.get(SID).config
    base = env.rigs.trial()
    base.apply_config(_bump(cur, 1.0), SID)
    branch = base.trial()
    branch.apply_config(_bump(cur, 2.0), SID)
    branch.add_variant(_bump(cur, 3.0), SID)
    assert base.get(SID).config == _bump(cur, 1.0) and len(base.list()) == 1 and len(branch.list()) == 2
    assert env.rigs.get(SID).config == cur
    _raises(ErrorCode.INVALID_INPUT, lambda: branch.apply_config(replace(cur, roles=cur.roles[1:]), SID))
    _raises(ErrorCode.NOT_FOUND, lambda: base.get(f"{SID}_2"))


def test_drop_variant_frees_the_name_and_global_config_ignores_project_changes(env):
    cur = env.rigs.get(SID).config
    env.rigs.apply_config(_flip(cur), SID)
    env.rigs.add_variant(_bump(cur, 1.0), SID)
    assert env.rigs.global_config(SID) == cur
    assert env.rigs.global_config(f"{SID}_2") == replace(cur, rig_id=f"{SID}_2")
    env.rigs.drop_variant(f"{SID}_2")
    assert not (env.proj / "inputs/fixtures" / f"{SID}_2").exists() and len(env.rigs.list()) == 1
    assert env.rigs.add_variant(_bump(cur, 2.0), SID).model.rig_id == f"{SID}_2"
    _raises(ErrorCode.INVALID_INPUT, lambda: env.rigs.drop_variant(SID))        # 전역 시험기는 지우지 않는다
    env.rigs.project.import_rig(FULL_RIG, "only_here")
    assert env.rigs.global_config("only_here") is None


@pytest.mark.parametrize("fail_at", ["rig.k", "includes/part.k", "rig.json", "index.json"])
def test_add_variant_undoes_a_half_finished_copy(env, monkeypatch, tmp_path, fail_at):
    """사본을 복사하다 실패하면(디스크 부족 등) 어디서 끊겼든 폴더와 목록에 남기지 않고, 다시 하면 같은 이름을 쓴다."""
    part, main = tmp_path / "part.k", tmp_path / "with_include.k"
    part.write_bytes(b"*KEYWORD\n*END\n")
    main.write_bytes(FULL_RIG.read_bytes().replace(b"*KEYWORD", b"*KEYWORD\n*INCLUDE\npart.k", 1))
    env.lib.register("rig", main, "rig_a", (part,))
    cur = env.rigs.get("rig_a").config
    before, real, hit = env.snapshot(), LocalProjectFiles.write_bytes_atomic, []

    def fail(self, rel, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        if not hit and rel.startswith("inputs/fixtures/") and rel.endswith(fail_at):
            hit.append(rel)
            raise OSError(28, "디스크에 자리가 없음")
        return real(self, rel, *a, **kw)

    with monkeypatch.context() as mp:
        mp.setattr(LocalProjectFiles, "write_bytes_atomic", fail)
        with pytest.raises(OSError, match="자리가 없음"):
            env.rigs.add_variant(_bump(cur, 1.0), "rig_a")
    assert hit and env.snapshot() == before and not (env.proj / "inputs/fixtures/rig_a_2").exists()
    assert env.rigs.add_variant(_bump(cur, 1.0), "rig_a").model.rig_id == "rig_a_2"


def test_add_variant_leaves_nothing_when_the_setting_cannot_be_written(env, monkeypatch):
    cur = env.rigs.get(SID).config
    before = {k for k in env.snapshot() if not k.endswith("index.json")}

    def fail(*_a):  # noqa: ANN002, ANN202
        raise OSError("disk")

    with monkeypatch.context() as mp:
        mp.setattr(env.rigs, "_write_config", fail)
        with pytest.raises(OSError):
            env.rigs.add_variant(_flip(cur), SID)
    assert {k for k in env.snapshot() if not k.endswith("index.json")} == before and len(env.rigs.list()) == 1
