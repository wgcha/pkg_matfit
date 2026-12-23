"""단계 18 D1 §6-1·2: 조합 ID 규칙, 굽힘 방법 저장 형식, 조건 → setup_hash(같은 칸 케이스와 같음), 새 칸 기본값 생략."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.bend_recipes import (
    BendMethod, BendMethodCondition, BendRecipe, case_from_condition, condition_case, method_setup_hashes,
    setup_hash,
)
from ap_pkg_matfit.application.recipe_combos import (
    METHOD_ID_MAX, check_method_id, combo_id, condition_key, condition_method, is_method_id, split_combo,
)
from ap_pkg_matfit.application.registry import Registry
from ap_pkg_matfit.domain.chit_spec import IdPlan, RigMethod, RigRecipe
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, canonical_json, content_hash, to_jsonable
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending

_BEND = (("end_time", 0.015), ("velocity", 100.0))


@pytest.fixture(scope="module")
def registry() -> Registry:
    reg = Registry()
    for t in (ThreePointBending(), FourPointBending()):
        reg.register("test", t.test_ref, t)
    return reg


def _err(fn) -> MatfitError:  # noqa: ANN001
    with pytest.raises(MatfitError) as e:
        fn()
    return e.value


# ---------------------------------------------------------------- 1. combo_id

def test_combo_id_limits_no_truncation_and_split_round_trip():
    assert combo_id("bend_std", "pkg_a") == "bend_std--pkg_a"
    m40, p21 = "m" * METHOD_ID_MAX, "p" * 21
    rid = combo_id(m40, p21)                                   # 40 + 2 + 21 = 63 ≤ 64: 그대로(자르지 않음)
    assert rid == f"{m40}--{p21}" and len(rid) == 63
    assert split_combo(rid) == (m40, p21)
    for m, p in (("bend_std", "pkg_a"), ("a", "b--c"), ("m-1_x", "p_9")):
        assert split_combo(combo_id(m, p)) == (m, p)           # 왕복(PKG ID 쪽 '--'는 PKG에 남는다)
    assert split_combo("bend_std") is None and split_combo("--p") is None and split_combo("m--") is None


def test_method_id_rules():
    check_method_id("m" * METHOD_ID_MAX)
    e = _err(lambda: check_method_id("m" * (METHOD_ID_MAX + 1)))
    assert e.code == ErrorCode.INVALID_INPUT and e.issues[0].path == "method_id" and "40자" in e.message
    e = _err(lambda: combo_id("bend--std", "pkg_a"))
    assert e.issues[0].path == "method_id" and "'--'" in e.message
    for bad in ("", "Bend", "_x", "a b", "a:b"):
        assert _err(lambda b=bad: check_method_id(b)).issues[0].path == "method_id"
    assert _err(lambda: combo_id("bend", "PKG")).issues[0].path == "package_id"


def test_method_id_hyphen_edges_and_split_at_first_separator():
    """방법 ID는 '-'로 시작·끝날 수 없다: `bz-` + `--` + `pkg_pop` = `bz---pkg_pop`을 첫 `--`에서 나누면
    ("bz", "-pkg_pop")이 되어 자동 연결·컴파일 검사·삭제 실행 검사가 조합을 잘못 읽는다(검증 지적 1)."""
    for bad in ("bz-", "-bz", "b--z", "bz--", "a-b-"):
        e = _err(lambda b=bad: check_method_id(b))
        assert e.code == ErrorCode.INVALID_INPUT and e.issues[0].path == "method_id", bad
        assert _err(lambda b=bad: combo_id(b, "pkg_pop")).issues[0].path == "method_id"
    assert "'-'로 시작하거나 끝날 수 없다" in _err(lambda: check_method_id("bz-")).message
    assert not is_method_id("bz-") and is_method_id("b-z") and is_method_id("bz_")
    # 조합이 될 수 없는 ID는 None(첫 `--`에서 나눈 앞쪽이 방법 규칙, 뒤쪽이 ID 정규식에 맞아야 한다)
    for rid in ("bz---pkg_pop", "bz-x---p", "-bz--p", "m" * 41 + "--p", "bz--P", "bz--"):
        assert split_combo(rid) is None, rid
    # 방법·PKG 쪽 '-'·'_' 경계와 PKG 쪽 '--'는 왕복된다(첫 `--`에서 나눔)
    for m, p in (("b-z", "pkg_pop"), ("bz_", "pkg_pop"), ("b-z", "p-"), ("b_z", "p--q"), ("b-z", "p---q")):
        assert split_combo(combo_id(m, p)) == (m, p), (m, p)
    assert split_combo("b-z---q") is None and split_combo("b-z--p---q") == ("b-z", "p---q")


def test_old_long_package_ids_follow_the_sum_rule():
    """예전 프로젝트의 긴 PKG ID(21자 초과, 정규식 64자 이하)는 방법 + 2 + PKG ≤ 64일 때만 조합이 된다(자르지 않음)."""
    long_pkg = "pkg_" + "x" * 46                                 # 50자: 예전 규칙으로는 유효한 PKG ID
    assert combo_id("m" * 12, long_pkg) == f"{'m' * 12}--{long_pkg}"   # 12 + 2 + 50 = 64
    e = _err(lambda: combo_id("m" * 13, long_pkg))               # 65자 → 거절(자르지 않는다)
    assert e.code == ErrorCode.INVALID_INPUT and e.issues[0].path == "package_id" and "65자" in e.message


def test_condition_id_parts():
    assert condition_method("bend_std:front") == "bend_std" and condition_key("bend_std:front") == "front"
    assert condition_method("chit_rear") == "chit_rear" and condition_key("chit_rear") is None


# ---------------------------------------------------------------- 2. 굽힘 방법

def _method(**kw) -> BendMethod:
    args = dict(method_id="bend_std", test_id="bending.3point@1", jig_profile_id="jig.3pt.std@1",
                jig_overrides=(("support_span_mm", 9.0), ("punch_radius_mm", 2.0)), mesh_id="aligned_hexa_v1",
                conditions=(BendMethodCondition("front", "front"),
                            BendMethodCondition("rear", "rear", span_offset_mm=-0.0)),
                applies_to=("pkg_a", "pkg_b"))
    args.update(kw)
    return BendMethod(**args)  # type: ignore[arg-type]


def test_bend_method_json_round_trip_and_defaults_omitted():
    m = _method(conditions=(BendMethodCondition("front", "front"),
                            BendMethodCondition("side", "rear", bend_line="along_length", span_offset_mm=0.5,
                                                support_material="steel")))
    data = json.loads(canonical_json(m))
    assert decode(BendMethod, data) == m
    assert set(data) == {"method_id", "test_id", "jig_profile_id", "jig_overrides", "mesh_id", "conditions",
                         "applies_to"}                     # 재질 rigid·note 빈 값은 생략
    assert data["conditions"][0] == {"key": "front", "orientation": "front"}   # 조건 단위 지그 칸 None·기본 생략
    assert data["conditions"][1]["support_material"] == "steel" and "punch_material" not in data["conditions"][1]
    rm = RigMethod.__dataclass_fields__
    assert {"method_id", "rig", "chit", "ids", "note", "applies_to", "library_ref"} == set(rm)
    assert RigMethod.__dataclass_fields__["ids"].default == IdPlan()
    for cls in (BendMethod, RigMethod):                   # 라이브러리 버전 참조(단계 25)는 빈 값이면 저장에서 빠진다
        f = cls.__dataclass_fields__["library_ref"]
        assert f.default == "" and f.metadata.get(OMIT_DEFAULT)
    ref = "bend3_std@2:0123456789ab"
    assert decode(BendMethod, json.loads(canonical_json(_method(library_ref=ref)))).library_ref == ref


def test_new_fields_default_omitted_so_old_json_and_hashes_stay():
    c = CaseSpec("c", "s", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", _BEND)
    assert "condition_id" not in to_jsonable(c)
    assert "condition_id" in to_jsonable(replace(c, condition_id="bend_std:front"))
    r = BendRecipe("r", "0" * 64, "pkg_a", "1" * 64, "2" * 64, ())
    assert "method_id" not in to_jsonable(r)
    assert to_jsonable(replace(r, method_id="m"))["method_id"] == "m"     # type: ignore[index]
    old = {k: v for k, v in to_jsonable(r).items()}                         # type: ignore[union-attr]
    assert content_hash(r) == content_hash(old) and decode(BendRecipe, old) == r
    f = RigRecipe.__dataclass_fields__["method_id"]                          # CHIT 확정본도 같은 규칙(해시 식 밖)
    assert f.default == "" and f.metadata.get(OMIT_DEFAULT)


def _case(cid: str, **kw) -> CaseSpec:
    base = CaseSpec(cid, "spec_a", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                    (("end_time", 0.02), ("velocity", 50.0)))
    return replace(base, **kw)


def test_condition_setup_hash_equals_same_field_case(registry):
    m = _method(conditions=(BendMethodCondition("front", "front"),
                            BendMethodCondition("rear", "rear", span_offset_mm=-0.0),
                            BendMethodCondition("shift", "front", bend_line="along_length", span_offset_mm=0.5)),
                support_material="steel")
    # 같은 칸의 케이스: 덮어쓰기는 키 정렬(방법은 정렬 안 된 순서), 하중·케이스 ID는 다르다, -0.0 = 0.0
    overrides = (("punch_radius_mm", 2.0), ("support_span_mm", 9.0))
    same = {
        "front": _case("c1", jig_overrides=overrides, support_material="steel"),
        "rear": _case("c2", orientation="rear", jig_overrides=overrides, support_material="steel",
                      span_offset_mm=0.0),
        "shift": _case("c3", jig_overrides=overrides, support_material="steel", bend_line="along_length",
                       span_offset_mm=0.5),
    }
    hashes = dict(zip((c.key for c in m.conditions), method_setup_hashes(registry, m)))
    for key, case in same.items():
        assert hashes[key] == setup_hash(registry, case), key
    assert len(set(hashes.values())) == 3
    v = condition_case(m, "rear")
    assert v.case_id == "bend_std:rear" and v.condition_id == "bend_std:rear" and v.span_offset_mm == 0.0
    assert str(v.span_offset_mm) == "0.0" and v.jig_overrides == overrides and dict(v.load) == dict(_BEND)
    # 재질 기본값: 방법이 rigid(생략)이면 케이스도 rigid(생략) — 저장 형식·해시가 예전 케이스와 같다
    plain = _method()
    assert "support_material" not in to_jsonable(condition_case(plain, "front"))
    assert method_setup_hashes(registry, plain)[0] == setup_hash(registry, _case("c", jig_overrides=overrides))
    # 조건 단위 지그 칸(v1 변환용)이 있으면 그것이 방법 값보다 우선
    m2 = _method(conditions=(BendMethodCondition("front", "front", jig_overrides=(("support_span_mm", 8.0),),
                                                 punch_material="aluminum"),))
    assert method_setup_hashes(registry, m2)[0] == setup_hash(
        registry, _case("c", jig_overrides=(("support_span_mm", 8.0),), punch_material="aluminum"))


def test_four_point_condition_setup_hash(registry):
    m = BendMethod("bend4", "bending.4point@1", "jig.4pt.std@1", (("load_span_mm", 4.0),), "aligned_hexa_v1",
                   (BendMethodCondition("rear", "rear"), BendMethodCondition("front", "front")))
    hs = method_setup_hashes(registry, m)
    for cond, h in zip(m.conditions, hs):
        case = CaseSpec("c4", "spec_a", "bending.4point@1", "jig.4pt.std@1", cond.orientation, None, "fit", _BEND,
                        jig_overrides=(("load_span_mm", 4.0),))
        assert h == setup_hash(registry, case)
    assert hs[0] != hs[1]


def test_case_from_condition_keeps_case_fields():
    m = _method()
    base = _case("bend_x", dataset_id="ds-1", role="validation", orientation="rear", bend_recipe_id="old",
                 bend_recipe_hash="a" * 64, end_time_manual=True)
    c = case_from_condition(m, "front", base)
    assert (c.case_id, c.dataset_id, c.role, c.load, c.end_time_manual) == \
        ("bend_x", "ds-1", "validation", base.load, True)
    assert (c.bend_recipe_id, c.bend_recipe_hash) == ("old", "a" * 64)      # 연결 칸은 건드리지 않는다
    assert c.orientation == "front" and c.condition_id == "bend_std:front"
    e = _err(lambda: case_from_condition(m, "nope", base))
    assert e.code == ErrorCode.NOT_FOUND
