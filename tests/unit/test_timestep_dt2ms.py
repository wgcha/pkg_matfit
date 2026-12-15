"""케이스 Time step(하중 키 `dt2ms`, *CONTROL_TIMESTEP DT2MS) → 검증·셋업·덱·레시피 해시.

- 지정이 없으면 셋업·덱·해시가 예전과 바이트까지 같다(golden은 test_lsdyna_deck·test_lsdyna_chit_deck가 본다).
- 굽힘·예전 소형충격 생성 덱은 *CONTROL_TIMESTEP DT2MS 칸에, CHIT는 잡 덱의 rig_fixed.k 사본 카드에 넣는다.
- 레시피 해시(굽힘 setup_hash)는 하중과 같이 Time step도 중립화한다 → 바꿔도 재확정 불필요.
"""
from __future__ import annotations

import dataclasses

import pytest

from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.tests import DT2MS_KEY, LoadSpec, load_dt2ms
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.lsdyna.chit_deck import rig_with_dt2ms
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.plugins.test_types.chit_impact import ChitImpact
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
from tests.fixtures.lsdyna_cases import small_case

PLUGINS = {"bending.3point@1": ThreePointBending, "bending.4point@1": FourPointBending,
           "impact.compact@1": CompactImpact}


def _with_dt2ms(load: tuple, v: float | None) -> tuple:
    d = dict(load)
    if v is None:
        d.pop(DT2MS_KEY, None)
    else:
        d[DT2MS_KEY] = v
    return tuple(sorted(d.items()))


# ---------------------------------------------------------------- 도메인


def test_loadspec_without_dt2ms_hashes_as_before():
    """지정 안 함(None)은 저장·해시에서 빠진다: 예전 LoadSpec 해시 그대로."""
    old = {"kind": "prescribed_velocity", "velocity_mm_s": 100.0, "end_time_s": 0.015, "impactor_mass_t": None}
    ls = LoadSpec("prescribed_velocity", 100.0, 0.015)
    assert "dt2ms_s" not in to_jsonable(ls) and content_hash(ls) == content_hash(old)
    assert to_jsonable(LoadSpec("prescribed_velocity", 100.0, 0.015, dt2ms_s=-1e-7))["dt2ms_s"] == -1e-7


def test_every_builtin_test_kind_takes_timestep():
    assert all(k.mass_scaling for k in TEST_KINDS.all())


@pytest.mark.parametrize("test_id", sorted(PLUGINS))
def test_setup_reads_dt2ms_and_validates(test_id):
    case = small_case(test_id).case
    plugin = PLUGINS[test_id]()
    assert plugin.setup(case).load.dt2ms_s is None
    s = plugin.setup(dataclasses.replace(case, load=_with_dt2ms(case.load, -1e-7)))
    assert s.load.dt2ms_s == -1e-7
    bad = dataclasses.replace(case, load=_with_dt2ms(case.load, float("nan")))
    assert [i.path for i in plugin.validate(bad)] == [f"load.{DT2MS_KEY}"]
    assert load_dt2ms(dict(case.load)) is None


def test_chit_setup_reads_dt2ms():
    load = (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0))
    spec = CaseSpec("c", "s1", "impact.chit@1", "jig.chit@1", "rear", None, "fit", _with_dt2ms(load, -2e-8),
                    test_recipe_id="r", test_recipe_hash="0" * 64)
    assert ChitImpact().setup(spec).load.dt2ms_s == -2e-8


def test_timestep_refused_for_test_without_mass_scaling():
    from ap_pkg_matfit.domain import test_kinds as tk

    kind = dataclasses.replace(tk.THREE_POINT, mass_scaling=False)
    tk.TEST_KINDS._kinds[kind.test_id] = kind          # noqa: SLF001 - 설명서 플래그만 바꿔 본다
    try:
        case = small_case().case
        issues = ThreePointBending().validate(dataclasses.replace(case, load=_with_dt2ms(case.load, -1e-7)))
        assert [i.path for i in issues] == [f"load.{DT2MS_KEY}"] and "Time step" in issues[0].message
    finally:
        tk.TEST_KINDS._kinds[kind.test_id] = tk.THREE_POINT  # noqa: SLF001


def test_bend_recipe_setup_hash_ignores_timestep(tmp_path):
    """굽힘 시험 레시피 해시 입력(setup_hash)은 하중처럼 Time step도 뺀다 → 바꿔도 재확정 불필요."""
    from ap_pkg_matfit.application.bend_recipes import setup_hash
    from ap_pkg_matfit.bootstrap import build_registry
    from tests.fixtures.make_project import FakeClock

    reg = build_registry(LocalProjectFiles(tmp_path), None, FakeClock())
    case = small_case().case
    assert setup_hash(reg, case) == setup_hash(reg, dataclasses.replace(case, load=_with_dt2ms(case.load, -1e-7)))


# ---------------------------------------------------------------- 굽힘·예전 소형충격 덱


def _timestep_row(text: str) -> list[str]:
    lines = text.splitlines()
    i = lines.index("*CONTROL_TIMESTEP") + 1
    while lines[i].startswith("$"):
        i += 1
    row = lines[i]
    return [row[k:k + 10].strip() for k in range(0, 80, 10)]


@pytest.mark.parametrize("test_id", sorted(PLUGINS))
def test_generated_deck_writes_dt2ms(tmp_path, test_id):
    files = LocalProjectFiles(tmp_path)
    base = small_case(test_id)
    case = base.case
    spec = dataclasses.replace(case, load=_with_dt2ms(case.load, -1e-7))
    sim = dataclasses.replace(base, case=spec, setup=PLUGINS[test_id]().setup(spec))
    deck = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(sim, sim.setup.output_request, WorkspaceRef("d"))
    row = _timestep_row((tmp_path / deck.includes[0].path).read_text(encoding="utf-8"))
    assert row[:5] == ["0.0", "0.9", "0", "0.0", "-1e-7"]
    plain = LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(base, base.setup.output_request,
                                                                   WorkspaceRef("p"))
    assert _timestep_row((tmp_path / plain.includes[0].path).read_text(encoding="utf-8"))[4] == "0.0"
    assert deck.fingerprint != plain.fingerprint


# ---------------------------------------------------------------- CHIT 시험기 카드


FIXED = (b"*KEYWORD\r\n$ rig\r\n*CONTROL_TIMESTEP\r\n$#  dtinit    tssfac      isdo    tslimt     dt2ms\r\n"
         b"       0.0       0.9         0       0.0       0.0         0         0         0\r\n"
         b"       0.0         0         0                           0.0       0.0         0\r\n*END\r\n")


def test_rig_dt2ms_fixed_width_keeps_other_bytes():
    out, n = rig_with_dt2ms(FIXED, -2.5e-8)
    assert n == 1
    old, new = FIXED.split(b"\r\n"), out.split(b"\r\n")
    assert len(old) == len(new) and [i for i, (a, b) in enumerate(zip(old, new)) if a != b] == [4]
    assert new[4] == b"       0.0       0.9         0       0.0   -2.5e-8         0         0         0"


@pytest.mark.parametrize("src, want", [
    (b"*CONTROL_TIMESTEP\n0.0,0.67,0\n*END\n", b"*CONTROL_TIMESTEP\n0.0,0.67,0,,-1e-7\n*END\n"),
    (b"*CONTROL_TIMESTEP\n*END\n", b"*CONTROL_TIMESTEP\n       0.0       0.0         0       0.0     -1e-7\n*END\n"),
    (b"*CONTROL_TIMESTEP", b"*CONTROL_TIMESTEP\n       0.0       0.0         0       0.0     -1e-7\n"),
    (b"*control_timestep\n$c\n" + b" " * 10 + b"      0.95\n",
     b"*control_timestep\n$c\n" + b" " * 10 + b"      0.95" + b" " * 20 + b"     -1e-7\n"),
])
def test_rig_dt2ms_free_format_missing_card_and_case(src, want):
    assert rig_with_dt2ms(src, -1e-7) == (want, 1)


@pytest.mark.parametrize("head", [b"*CONTROL_TIMESTEP +", b"*CONTROL_TIMESTEP+", b"*KEYWORD LONG=Y\n*CONTROL_TIMESTEP"])
def test_rig_dt2ms_long_format(head):
    out, n = rig_with_dt2ms(head + b"\n" + b"0.0".rjust(20) + b"\n", -1e-7)
    assert n == 1 and out.splitlines()[-1][80:100] == b"-1e-7".rjust(20)


def test_rig_dt2ms_short_mark_and_absent_keyword():
    out, _n = rig_with_dt2ms(b"*KEYWORD LONG=Y\n*CONTROL_TIMESTEP -\n" + b"0.0".rjust(10) + b"\n", -1e-7)
    assert out.splitlines()[-1][40:50] == b"-1e-7".rjust(10)
    assert rig_with_dt2ms(b"*KEYWORD\n*NODE\n1\n*END\n", -1e-7) == (b"*KEYWORD\n*NODE\n1\n*END\n", 0)
    assert rig_with_dt2ms(b"*KEYWORD\n*NODE\n1\n*END\n", -1e-7) == (b"*KEYWORD\n*NODE\n1\n*END\n", 0)


def test_chit_case_text_adds_timestep_only_when_asked():
    from tests.unit.test_lsdyna_chit_deck import _case, _recipe  # noqa: PLC0415 - 같은 픽스처

    b = _recipe()
    c = _case(b)
    plain = chit_deck.case_text(c, b.recipe, c.setup.output_request)
    assert "*CONTROL_TIMESTEP" not in plain
    text = chit_deck.case_text(c, b.recipe, c.setup.output_request, -1e-7)
    assert _timestep_row(text)[4] == "-1e-7"


def test_chit_deck_patches_job_rig_copy_not_recipe(tmp_path):
    """CHIT: 잡 덱 rig_fixed.k 사본만 DT2MS를 바꾼다(레시피 사본·해시 그대로, 메타에 dt2ms)."""
    import json

    from tests.unit.test_lsdyna_chit_deck import _build, _case, _recipe, _snapshot  # noqa: PLC0415

    b = _recipe()
    files = _snapshot(tmp_path, b)
    base = _case(b)
    plain = _build(files, base, "runs/r1/jobs/j1/a1")
    spec = dataclasses.replace(base.case, load=_with_dt2ms(base.case.load, -1e-7))
    sim = dataclasses.replace(base, case=spec, setup=ChitImpact().setup(spec))
    deck = _build(files, sim, "runs/r1/jobs/j2/a1")
    rig_plain = (tmp_path / plain.includes[0].path).read_bytes()
    rig_ts = (tmp_path / deck.includes[0].path).read_bytes()
    assert plain.includes[0].path != deck.includes[0].path          # 공유 사본 경로 = 바이트 sha
    assert rig_ts == rig_with_dt2ms(rig_plain, -1e-7)[0] and rig_ts != rig_plain
    assert (tmp_path / chit_deck.recipe_dir(b.recipe.recipe_id, b.recipe.recipe_hash) / "rig_fixed.k").read_bytes() \
        == rig_plain
    meta = json.loads((tmp_path / "runs/r1/jobs/j2/a1" / chit_deck.META_FILE).read_text(encoding="utf-8"))
    assert meta["dt2ms"] == -1e-7
    assert "dt2ms" not in json.loads((tmp_path / "runs/r1/jobs/j1/a1" / chit_deck.META_FILE).read_text("utf-8"))
    assert deck.fingerprint != plain.fingerprint
