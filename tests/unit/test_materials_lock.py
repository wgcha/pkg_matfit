import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.materials import (
    LockedMaterialSet, ParameterSet, check_key_overlap, make_lock, merge_with_lock,
    static_field_hash, verify_lock,
)
from ap_pkg_matfit.domain.objectives import GateDecision, GateReason
from ap_pkg_matfit.domain.results import StageResult


class FakeModel:
    model_ref = "plastic_erosion@1"
    schema_version = 1

    def parameters(self):
        return ()

    def resolve(self, values):
        raise NotImplementedError


UNITS = {"die.static_e": "MPa", "die.static_nu": "-", "die.yield": "MPa"}
KEYS = ("die.static_e", "die.static_nu")


def result():
    return StageResult(
        stage_id="s1", test_id="bending.3point@1", best_candidate_id="c0001",
        best_parameters=ParameterSet.of({"die.static_e": 2000.0, "die.static_nu": 0.3,
                                         "die.yield": 50.0}),
        best_evaluations=(), candidates=(), budget_used=1, budget_max=1, status="completed")


def decision(outcome="passed", allowed=True):
    return GateDecision("s1", "p", "stop", outcome, (), content_hash(result()), allowed)


def lock():
    return make_lock(result(), decision(), "locked", KEYS, FakeModel(), UNITS)


def test_parameter_set_sorted_and_merge():
    p = ParameterSet.of({"b.x": 2, "a.y": 1})
    assert [k for k, _ in p.values] == ["a.y", "b.x"]
    assert p.get("a.y") == 1.0 and p.get("zz.q") is None
    m = p.merged(ParameterSet.of({"b.x": 9, "c.z": 3}))
    assert m.as_dict() == {"a.y": 1.0, "b.x": 9.0, "c.z": 3.0}
    assert p.subset(["a.y"]).as_dict() == {"a.y": 1.0}


def test_static_hash_deterministic_and_lock():
    lk = lock()
    assert lk.keys == KEYS
    assert lk.values.as_dict() == {"die.static_e": 2000.0, "die.static_nu": 0.3}
    assert lk.lock_id == "lock-" + lk.static_hash[:16]
    assert lk.static_hash == static_field_hash(
        lk.values, KEYS, "plastic_erosion@1", 1, UNITS)
    assert lock().static_hash == lk.static_hash
    assert lk.source_result_hash == content_hash(result())
    assert verify_lock(lk, FakeModel(), UNITS) == ()


def test_verify_lock_detects_changed_value():
    lk = lock()
    bad = LockedMaterialSet(**{**{f: getattr(lk, f) for f in lk.__dataclass_fields__},
                               "values": ParameterSet.of({"die.static_e": 2001.0,
                                                          "die.static_nu": 0.3})})
    issues = verify_lock(bad, FakeModel(), UNITS)
    assert issues and all(i.code == ErrorCode.LOCK_MISMATCH for i in issues)


def test_verify_lock_model_and_unit_mismatch():
    lk = lock()

    class Other(FakeModel):
        schema_version = 2

    assert verify_lock(lk, Other(), UNITS)
    assert verify_lock(lk, FakeModel(), {**UNITS, "die.static_e": "GPa"})


def test_key_overlap():
    lk = lock()
    issues = check_key_overlap(lk, ["die.yield", "die.static_e"])
    assert [i.code for i in issues] == [ErrorCode.KEY_OVERLAP]
    assert issues[0].path == "die.static_e"
    assert check_key_overlap(lk, ["die.yield"]) == ()


def test_merge_with_lock():
    lk = lock()
    base = ParameterSet.of({"die.static_e": 1.0, "die.static_nu": 0.1, "die.yield": 10.0,
                            "die.fixed": 7.0})
    out = merge_with_lock(base, lk, ParameterSet.of({"die.yield": 55.0}))
    d = out.as_dict()
    assert d["die.static_e"] == 2000.0 and d["die.static_nu"] == 0.3
    assert d["die.yield"] == 55.0 and d["die.fixed"] == 7.0
    with pytest.raises(MatfitError) as e:
        merge_with_lock(base, lk, ParameterSet.of({"die.static_e": 5.0}))
    assert e.value.code == ErrorCode.KEY_OVERLAP


def test_make_lock_rejected_when_gate_stop():
    stop = GateDecision("s1", "p", "stop", "stop", (GateReason("METRIC_FAIL", "c", ""),), "h", False)
    with pytest.raises(MatfitError) as e:
        make_lock(result(), stop, "locked", KEYS, FakeModel(), UNITS)
    assert e.value.code == ErrorCode.GATE_FAILED


def test_make_lock_missing_key():
    with pytest.raises(MatfitError) as e:
        make_lock(result(), decision(), "o", ("die.nope",), FakeModel(), {"die.nope": "MPa"})
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_lock_json_roundtrip():
    from ap_pkg_matfit.domain.hashing import to_jsonable
    lk = lock()
    assert LockedMaterialSet.from_json(to_jsonable(lk)) == lk


def test_lock_values_outside_keys_detected():
    # 정적 해시는 keys 값만 덮는다: keys 밖 값 주입은 verify/merge에서 막아야 한다
    import dataclasses
    lk = lock()
    bad = dataclasses.replace(lk, values=lk.values.merged(ParameterSet.of({"die.yield": 999.0})))
    issues = verify_lock(bad, FakeModel(), UNITS)
    assert any(i.code == ErrorCode.LOCK_MISMATCH and i.path == "values" for i in issues)
    with pytest.raises(MatfitError) as e:
        merge_with_lock(ParameterSet.of({"die.yield": 10.0}), bad, ParameterSet.of({}))
    assert e.value.code == ErrorCode.LOCK_MISMATCH


def test_verify_lock_detects_key_set_and_unit_system_change():
    import dataclasses
    lk = lock()
    fewer = dataclasses.replace(lk, keys=("die.static_e",))
    assert any(i.path == "static_hash" for i in verify_lock(fewer, FakeModel(), UNITS))
    other_sys = dataclasses.replace(lk, unit_system="kg-m-s")
    assert any(i.path == "unit_system" for i in verify_lock(other_sys, FakeModel(), UNITS))


def test_make_lock_rejects_decision_of_other_result():
    other = GateDecision("s1", "p", "stop", "passed", (), "other-hash", True)
    with pytest.raises(MatfitError) as e:
        make_lock(result(), other, "locked", KEYS, FakeModel(), UNITS)
    assert e.value.code == ErrorCode.LOCK_MISMATCH