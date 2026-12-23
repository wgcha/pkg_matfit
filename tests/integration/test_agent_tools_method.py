"""단계 27 T2-2 §9: 시험 레시피 값 읽기·고치기(`method_get` R0, `method_patch` R1)와 하중 케이스 만들기(`case_add` R1).
전체 도구 묶음으로 부른다. 시험기는 대역 시험기, 값은 모두 예시 값이다."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.registry import MAX_RESULT_BYTES, dumps
from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.application.method_fields import METHOD_RULES, method_fields
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.application.tape_recipes import TapeMethod
from ap_pkg_matfit.domain.geometry import tape_package
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from tests.fixtures.agent_host import make_host
from tests.fixtures.combo_project import CHIT_METHOD_ID, make_combo_project

REG = build_toolset()
METHODS = {"bend": "bend_std", "rig": CHIT_METHOD_ID, "tape": "tape_std"}
TARGETS = {"bend": ("pkg_a", "pkg_b"), "rig": ("pkg_a", "pkg_b"), "tape": ("dcb", "enf")}
# 종류마다: 확정을 푸는 값 하나, 저장할 수 없는 값 하나, 조건 ID 하나, 자동 케이스 이름
EDIT = {"bend": ("jig_overrides.support_span_mm", "9"), "rig": ("chit.tip.diameter_mm", "18"),
        "tape": ("jig.dcb.block_length_mm", "16")}
WRONG = {"bend": ("friction_static", "2"), "rig": ("chit.tip.diameter_mm", "-1"), "tape": ("jig.dcb.block_length_mm", "-1")}
OTHER = {"rig": ("chit.pcb.thickness_mm", "1"), "tape": ("jig.enf.span_mm", "90")}     # EDIT와 WRONG이 같은 칸일 때 쓸 값
CONDITION = {"bend": "bend_std:rear", "rig": CHIT_METHOD_ID, "tape": "tape_std"}
CASE_ID = {"bend": "rear_pkg_a", "rig": f"{CHIT_METHOD_ID}_pkg_a", "tape": "tape_std_dcb"}
KINDS = tuple(METHODS)


def _call(ctx, name, args):
    env = REG.call(ctx, name, args)
    assert len(dumps(env).encode("utf-8")) <= MAX_RESULT_BYTES + 400
    return env


def _ok(ctx, name, args):
    env = _call(ctx, name, args)
    assert env["ok"], env.get("error")
    return env["data"]


def _err(ctx, name, args):
    env = _call(ctx, name, args)
    assert not env["ok"], env.get("data")
    return env["error"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """(문맥, App, 프로젝트 폴더): PKG 2개, 굽힘 방법 `bend_std`, 소형충격 방법 `chit_rear`, 테이프 시편 2개와 방법
    `tape_std`(확정 없음)."""
    hf = make_host(tmp_path, monkeypatch)
    fx = make_combo_project(tmp_path, chit=True)
    app = hf.host.open_project(fx.root)
    for coupon in ("dcb", "enf"):
        app.project_service.update_package(tape_package(coupon, default_coupon(coupon)))
    app.recipe_links.save_method("tape", TapeMethod("tape_std", applies_to=("dcb", "enf")))
    return hf.ctx(app, Mode.ASSIST), app, Path(fx.root)


def _file(root: Path, kind: str) -> Path:
    return root / METHOD_RULES[kind].method_path(METHODS[kind])


def _state(root: Path) -> dict[str, bytes]:
    """프로젝트의 저장 내용(기록·잠금 파일은 뺀다)."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
            and not {"agent", ".runtime"} & set(p.relative_to(root).parts) and not p.name.startswith(".lock")}


def _get(ctx, kind, **kw):
    return _ok(ctx, "method_get", {"kind": kind, "method_id": METHODS[kind], **kw})


def _patch_args(ctx, app, kind, *changes, **kw) -> dict:
    return {"kind": kind, "method_id": METHODS[kind], "base_hash": _get(ctx, kind)["base_hash"],
            "changes": [{"path": p, "value": v} for p, v in changes],
            "expected_manifest_hash": app.project_service.manifest_hash(), **kw}


def _add_args(app, kind, **kw) -> dict:
    return {"kind": kind, "condition_id": CONDITION[kind], "package_id": TARGETS[kind][0],
            "expected_manifest_hash": app.project_service.manifest_hash(), **kw}


def _confirm(app, kind, *pkgs) -> None:
    res = app.recipe_links.confirm_combos(kind, METHODS[kind], pkgs)
    assert [r.error for r in res] == [None] * len(pkgs)


def _audit(root: Path, tool: str) -> list[dict]:
    lines = root.joinpath(*AUDIT_REL.split("/")).read_text(encoding="utf-8").splitlines()
    return [r for r in map(json.loads, lines) if r["tool"] == tool]


def test_every_link_kind_has_rules():
    """등록된 연결 종류는 모두 규칙 표에 있다: 새 종류를 등록하면 `method_fields.METHOD_RULES`에 한 줄을 더한다."""
    assert set(METHOD_RULES) == set(RECIPE_LINKS.kinds())


# ---------------------------------------------------------------- method_get

@pytest.mark.parametrize("kind", KINDS)
def test_get_lists_methods_then_values(world, kind):
    ctx, app, root = world
    before = _state(root)
    data = _ok(ctx, "method_get", {"kind": kind})
    [row] = data["methods"]
    assert row["method_id"] == METHODS[kind] and row["applies_to"] == list(TARGETS[kind]) and row["confirmed"] == []
    assert CONDITION[kind] in row["condition_ids"] and row["error"] is None and data["methods_more"] == 0
    got = _get(ctx, kind)
    assert got["condition_ids"] == row["condition_ids"] and "values_more" not in got
    assert got["unused"] == (["chit.supports"] if kind == "rig" else [])
    method = app.recipe_links.service(kind).method(METHODS[kind])
    assert [v["path"] for v in got["values"]] == [f.path for f in method_fields(kind, method)]
    assert set(got["values"][0]) >= {"path", "value", "unit", "label"}
    part = _get(ctx, kind, prefix=EDIT[kind][0].rpartition(".")[0])["values"]
    assert EDIT[kind][0] in [v["path"] for v in part] and len(part) < len(got["values"])
    assert _state(root) == before
    _confirm(app, kind, TARGETS[kind][0])
    assert _get(ctx, kind)["confirmed"] == [TARGETS[kind][0]]
    assert _err(ctx, "method_get", {"kind": kind, "method_id": "nope"})["code"] == "NOT_FOUND"


def test_get_shows_what_an_empty_jig_value_means(world):
    ctx, _app, _root = world
    rows = {v["path"]: v for v in _get(ctx, "bend")["values"]}
    span = rows["jig_overrides.support_span_mm"]
    assert span["value"] is None and span["default"] > 0 and rows["support_material"]["choices"] == ["rigid", "steel", "aluminum"]
    assert "default" not in rows["friction_static"]


def test_long_methods_are_cut_and_can_be_read_in_parts(world):
    """조건이 많아 결과 상한을 넘으면 뒤를 자르고 수를 적는다. `prefix`로 나머지를 읽어 모두 고칠 수 있다."""
    ctx, app, _root = world
    m = app.bend_recipes.method("bend_std")
    keys = [f"position_{i:02d}" for i in range(30)]
    app.recipe_links.save_method("bend", replace(m, conditions=(
        *m.conditions, *(replace(m.conditions[0], key=k) for k in keys))))
    got = _get(ctx, "bend")
    assert got["values_more"] > 0 and got["unused"] == []
    part = _get(ctx, "bend", prefix=f"conditions.{keys[-1]}.")
    assert len(part["values"]) == 3 and "values_more" not in part and part["base_hash"] == got["base_hash"]


def test_long_method_list_is_read_by_the_start_of_the_name(world):
    ctx, app, _root = world
    m = app.bend_recipes.method("bend_std")
    for i in range(24):
        app.recipe_links.save_method("bend", replace(m, method_id=f"jig_{i:02d}", applies_to=()))
    got = _ok(ctx, "method_get", {"kind": "bend"})
    assert got["methods_more"] > 0 and "jig_23" not in [r["method_id"] for r in got["methods"]]
    part = _ok(ctx, "method_get", {"kind": "bend", "prefix": "jig_2"})
    assert [r["method_id"] for r in part["methods"]] == ["jig_20", "jig_21", "jig_22", "jig_23"]
    assert part["methods_more"] == 0


def test_unknown_kind_lists_the_known_ones(world):
    ctx, app, _root = world
    err = _err(ctx, "method_get", {"kind": "nope"})
    assert err["code"] == "INVALID_INPUT" and "bend" in err["message"] and "rig" in err["message"]
    args = _patch_args(ctx, app, "bend", ("note", "x"))
    assert _err(ctx, "method_patch", {**args, "kind": "nope"})["code"] == "INVALID_INPUT"
    assert _err(ctx, "case_add", {**_add_args(app, "bend"), "kind": "nope"})["code"] == "INVALID_INPUT"


def test_unreadable_method_stays_in_the_list(world):
    ctx, _app, root = world
    _file(root, "bend").write_text("{}", encoding="utf-8")
    [row] = _ok(ctx, "method_get", {"kind": "bend"})["methods"]
    assert row["method_id"] == "bend_std" and row["error"] and row["condition_ids"] == []


# ---------------------------------------------------------------- method_patch

@pytest.mark.parametrize("kind", KINDS)
def test_values_round_trip_to_the_same_bytes(world, kind):
    """읽은 값을 모두 그대로 넣으면 아무것도 쓰지 않고, 하나씩 바꿨다가 되돌리면 파일 바이트가 처음과 같다."""
    ctx, app, root = world
    _confirm(app, kind, TARGETS[kind][0])
    before = _state(root)
    rows = _get(ctx, kind)["values"]
    same = [(v["path"], "" if v["value"] is None else str(v["value"])) for v in rows if "read_only" not in v]
    for i in range(0, len(same), 40):
        data = _ok(ctx, "method_patch", _patch_args(ctx, app, kind, *same[i:i + 40]))
        assert data["changed"] == [] and data["reconfirm_packages"] == [] and data["updated_cases"] == []
    assert _state(root) == before
    path, text = EDIT[kind]
    changed = _ok(ctx, "method_patch", _patch_args(ctx, app, kind, (path, text), reconfirm=True))
    assert _file(root, kind).read_bytes() != before[str(_file(root, kind).relative_to(root))]
    assert [(c["path"], c["new"]) for c in changed["changed"]] == [(path, float(text))]
    back = dict(same)[path]
    data = _ok(ctx, "method_patch", _patch_args(ctx, app, kind, (path, back)))   # 확정 때 값으로 돌아가면 다시 확정할 것이 없다
    assert data["reconfirm_packages"] == [] and _state(root) == before


@pytest.mark.parametrize("kind", KINDS)
def test_patch_changes_only_what_was_given(world, kind):
    ctx, app, root = world
    old = app.recipe_links.service(kind).method(METHODS[kind])
    path, text = EDIT[kind]
    data = _ok(ctx, "method_patch", _patch_args(ctx, app, kind, (path, text), ("note", "예시")))
    got = _get(ctx, kind)
    values = {v["path"]: v["value"] for v in got["values"]}
    assert values[path] == float(text) and values["note"] == "예시" and got["base_hash"] == data["base_hash"]
    assert {c["path"] for c in data["changed"]} == {path, "note"}
    rest = {f.path: f.value for f in method_fields(kind, old) if f.path not in (path, "note")}
    assert {p: v for p, v in values.items() if p in rest} == {p: v for p, v in rest.items()}
    assert data["manifest_hash"] == app.project_service.manifest_hash() and data["project_root"]
    start, end = _audit(root, "method_patch")[-2:]
    assert (start["phase"], end["phase"], end["ok"], end["tier"]) == ("start", "end", True, "R1")
    assert end["manifest_hash_after"] == data["manifest_hash"]


def test_patch_moves_condition_values_into_cases(world):
    """조건 값을 고치면 그 조건 케이스의 사본도 같이 바뀐다(화면에서 저장할 때와 같다)."""
    ctx, app, _root = world
    args = _patch_args(ctx, app, "bend", ("conditions.rear.span_offset_mm", "0.25"))
    data = _ok(ctx, "method_patch", args)
    assert data["updated_cases"] == ["bend_a_rear"] and data["manifest_hash"] != args["expected_manifest_hash"]
    project = app.project_service.load()
    assert project.case("bend_a_rear").span_offset_mm == 0.25 and project.case("bend_a_front").span_offset_mm == 0.0
    # 다음 쓰기는 결과의 두 값을 그대로 쓴다
    _ok(ctx, "method_patch", {**args, "base_hash": data["base_hash"], "expected_manifest_hash": data["manifest_hash"],
                              "changes": [{"path": "friction_static", "value": "0.1"}]})


@pytest.mark.parametrize("kind", KINDS)
def test_one_wrong_value_writes_nothing(world, kind):
    ctx, app, root = world
    before = _state(root)
    good, wrong = EDIT[kind], WRONG[kind]
    if good[0] == wrong[0]:
        good = OTHER[kind]
    for bad in (wrong, ("no.such", "1"), (good[0], "글자"), ("applies_to", TARGETS[kind][0])):
        changes = [good, bad] if bad[0] != good[0] else [("note", "x"), bad]
        err = _err(ctx, "method_patch", _patch_args(ctx, app, kind, *changes))
        assert err["code"] == "INVALID_INPUT" and err["issues"] and err["hint"] == ["method_get"], bad
    assert _err(ctx, "method_patch", _patch_args(ctx, app, kind))["code"] == "INVALID_INPUT"
    assert _state(root) == before


@pytest.mark.parametrize("kind", KINDS)
def test_values_out_of_the_screen_range_are_refused(world, kind):
    """화면 칸에 넣을 수 없는 크기와 메모의 널 문자는 도구로도 저장할 수 없다. 범위를 적어 준다."""
    ctx, app, root = world
    before = _state(root)
    span = "0.1 ~ 500" if kind == "tape" else "0 ~ 1,000"
    for path, text, why in ((EDIT[kind][0], "5000", f"{span} mm 사이의 값"), ("note", "a\x00b", "널 문자")):
        err = _err(ctx, "method_patch", _patch_args(ctx, app, kind, (path, text)))
        assert err["code"] == "INVALID_INPUT" and why in err["message"] and err["issues"][0]["path"] == "changes[0].value"
    assert _state(root) == before


def test_order_of_changes_does_not_matter(world):
    """지지 간격과 폭은 서로 묶인 값이다: 하나씩 넣으면 중간에 틀리는 순서라도 마지막 상태가 맞으면 받는다."""
    ctx, app, root = world
    before = _state(root)
    pair = [("chit.supports.span_mm", "8"), ("chit.supports.width_mm", "4")]
    err = _err(ctx, "method_patch", _patch_args(ctx, app, "rig", pair[0]))
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "chit.supports.span_mm"
    assert _state(root) == before
    hashes = set()
    for changes in (pair, pair[::-1]):
        hashes.add(_ok(ctx, "method_patch", _patch_args(ctx, app, "rig", *changes))["base_hash"])
        _ok(ctx, "method_patch", _patch_args(ctx, app, "rig", ("chit.supports.span_mm", "40"),
                                             ("chit.supports.width_mm", "10")))
    assert len(hashes) == 1 and _state(root) == before


@pytest.mark.parametrize("kind", KINDS)
def test_stale_base_or_manifest_hash_is_a_conflict(world, kind):
    ctx, app, root = world
    links = app.recipe_links
    args = _patch_args(ctx, app, kind, EDIT[kind])
    m = links.service(kind).method(METHODS[kind])
    links.save_method(kind, replace(m, note="사람이 먼저 고침"))                 # 방법 파일은 project.json 밖이다
    before = _state(root)
    err = _err(ctx, "method_patch", {**args, "expected_manifest_hash": app.project_service.manifest_hash()})
    assert err["code"] == "CONFLICT" and err["hint"] == ["method_get"] and err["detail"]["reason"] == "method_changed"
    err = _err(ctx, "method_patch", {**_patch_args(ctx, app, kind, EDIT[kind]), "expected_manifest_hash": "0" * 64})
    assert err["code"] == "CONFLICT" and err["detail"]["reason"] == "hash_mismatch"
    assert _state(root) == before


@pytest.mark.parametrize("kind", KINDS)
def test_confirmed_target_needs_reconfirm(world, kind):
    ctx, app, root = world
    _confirm(app, kind, TARGETS[kind][0])
    before = _state(root)
    args = _patch_args(ctx, app, kind, EDIT[kind])
    err = _err(ctx, "method_patch", args)
    assert err["code"] == "INVALID_STATE" and TARGETS[kind][0] in err["message"] and TARGETS[kind][1] not in err["message"]
    assert err["detail"]["package_ids"] == [TARGETS[kind][0]] and _state(root) == before
    data = _ok(ctx, "method_patch", _patch_args(ctx, app, kind, ("note", "예시")))   # 확정과 무관한 값은 그냥 고친다
    assert data["reconfirm_packages"] == [] and _get(ctx, kind)["confirmed"] == [TARGETS[kind][0]]
    data = _ok(ctx, "method_patch", _patch_args(ctx, app, kind, EDIT[kind], reconfirm=True))
    assert data["reconfirm_packages"] == [TARGETS[kind][0]] and _get(ctx, kind)["confirmed"] == []
    # 이미 다시 확정해야 하는 대상은 또 묻지 않는다
    assert _ok(ctx, "method_patch", _patch_args(ctx, app, kind, ("note", "")))["reconfirm_packages"] == []


def test_patch_tells_when_a_target_does_not_fit(world):
    """대상마다 맞지 않는 값은 저장하되 알려 준다: 확정이 거절하고, 다른 대상에는 맞을 수 있다."""
    ctx, app, _root = world
    data = _ok(ctx, "method_patch", _patch_args(ctx, app, "bend", ("jig_overrides.support_span_mm", "40")))
    assert {i["path"].split(".")[1] for i in data["issues"] if i["severity"] == "error"} == {"pkg_a", "pkg_b"}
    assert _get(ctx, "bend")["issues"] == data["issues"]


@pytest.mark.parametrize("kind", KINDS)
def test_failure_after_the_file_was_written_restores_everything(world, kind, monkeypatch):
    ctx, app, root = world
    before = _state(root)
    svc = app.recipe_links.service(kind)

    def boom(_method_id, _package_id):  # noqa: ANN001, ANN202
        raise OSError("디스크 오류")

    monkeypatch.setattr(type(svc), "sync_cases", lambda self, m, p: boom(m, p))
    assert _err(ctx, "method_patch", _patch_args(ctx, app, kind, EDIT[kind]))["code"] == "INTERNAL"
    assert _state(root) == before


def _block_writes(monkeypatch, app, *names: str) -> None:
    """다른 프로그램이 파일을 쥐고 있어 계속 못 쓰는 상태(이름이 `names`로 끝나는 파일만)."""
    cls = type(app.project_files)
    real = cls.write_bytes_atomic

    def write(self, rel, *args, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        if str(rel).endswith(names):
            raise PermissionError(13, "다른 프로그램이 사용 중")
        return real(self, rel, *args, **kw)

    monkeypatch.setattr(cls, "write_bytes_atomic", write)


def test_undo_restores_the_method_even_if_project_json_stays_locked(world, monkeypatch):
    """project.json을 끝까지 못 써도 방법 파일은 따로 되돌린다: 확정한 대상이 그대로 남는다."""
    ctx, app, root = world
    _confirm(app, "bend", "pkg_a")
    before = _state(root)
    args = _patch_args(ctx, app, "bend", ("conditions.rear.span_offset_mm", "0.5"), reconfirm=True)
    with monkeypatch.context() as mp:
        _block_writes(mp, app, "project.json")
        err = _err(ctx, "method_patch", args)
    assert err["code"] == "INTERNAL" and "되돌리지 못한" not in err["message"]
    assert _state(root) == before and _get(ctx, "bend")["confirmed"] == ["pkg_a"]


def test_undo_tells_what_it_could_not_restore(world, monkeypatch):
    ctx, app, root = world
    args = _patch_args(ctx, app, "bend", EDIT["bend"])

    def boom(_self, _method_id, _package_id):  # noqa: ANN001, ANN202
        _block_writes(monkeypatch, app, _file(root, "bend").name)
        raise OSError("디스크 오류")

    monkeypatch.setattr(type(app.bend_recipes), "sync_cases", boom)
    err = _err(ctx, "method_patch", args)
    assert err["code"] == "INTERNAL" and "되돌리지 못한 파일" in err["message"]
    assert METHOD_RULES["bend"].method_path("bend_std") in err["message"] and "project.json" not in err["message"]


def test_case_set_failure_restores_the_friction_of_the_method(world, monkeypatch):
    """마찰은 시험 레시피 파일에도 쓴다: 뒤에서 실패하면 그 파일도 처음 내용으로 돌아온다."""
    ctx, app, root = world
    ps = app.project_service
    before, follow = _state(root), ps._method_friction

    def boom(*args):  # noqa: ANN002, ANN202
        assert follow(*args)[0] == ("bend_std",) and _state(root) != before
        raise OSError("디스크 오류")

    monkeypatch.setattr(ps, "_method_friction", boom)
    err = _err(ctx, "case_set", {"case_ids": ["bend_a_front"], "friction_static": 0.2,
                                 "expected_manifest_hash": ps.manifest_hash()})
    assert err["code"] == "INTERNAL" and _state(root) == before


def test_mesh_checks_are_read_only(world):
    """메쉬 검사 기준은 합격 여부를 정한다: 읽을 수는 있지만 도구로 느슨하게 할 수 없다."""
    ctx, app, root = world
    before = _state(root)
    names = ("max_aspect_ratio", "min_scaled_jacobian", "gap_tolerance_mm")
    locked = {v["path"]: v["read_only"] for v in _get(ctx, "rig")["values"] if "read_only" in v}
    assert sorted(locked) == sorted(f"chit.mesh.{n}" for n in names)
    for path, value in zip(locked, ("1000000", "-1", "100")):
        err = _err(ctx, "method_patch", _patch_args(ctx, app, "rig", ("note", "x"), (path, value)))
        assert err["code"] == "INVALID_INPUT" and "검사 기준은 사람이 화면이나 파일에서 정합니다" in err["message"]
    assert _state(root) == before


def test_too_many_elements_are_stopped_before_the_mesh_is_made(world):
    """범위 안이어도 요소가 너무 많을 값은 미리보기·확정이 메쉬를 만들기 전에 막고 고칠 칸을 알려 준다."""
    ctx, app, _root = world
    _ok(ctx, "method_patch", _patch_args(ctx, app, "rig", ("chit.mesh.pkg_size_mm", "0.0001")))
    err = _err(ctx, "model_preview", {"kind": "rig", "method_id": CHIT_METHOD_ID, "package_id": "pkg_a"})
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "chit.mesh.pkg_size_mm"
    assert "요소가 약" in err["message"] and "패키지" in err["message"]
    [res] = app.recipe_links.confirm_combos("rig", CHIT_METHOD_ID, ("pkg_a",))
    assert res.error is not None and "요소가 약" in res.error.message


# ---------------------------------------------------------------- case_add

@pytest.mark.parametrize("kind", KINDS)
def test_case_add_makes_a_new_case_and_links_a_confirmed_target(world, kind):
    ctx, app, root = world
    data = _ok(ctx, "case_add", _add_args(app, kind))
    assert data["case_id"] == CASE_ID[kind] and data["linked"] is False and data["combo_state"] == "unconfirmed"
    assert data["velocity_mm_s"] and data["end_time_s"] and data["role"] == "fit" and data["kind"] == kind
    project = app.project_service.load()
    case = project.case(data["case_id"])
    assert case.condition_id == CONDITION[kind] and case.dataset_id is None and case.orientation == ("front" if kind == "tape" else "rear")
    assert next(s for s in project.specimens if s.specimen_id == case.specimen_id).package_id == TARGETS[kind][0]
    assert _audit(root, "case_add")[-1]["created"] == [{"kind": "case", "ref": data["case_id"]}]
    _confirm(app, kind, TARGETS[kind][0])
    second = _ok(ctx, "case_add", _add_args(app, kind, role="validation"))
    assert second["case_id"] == f"{CASE_ID[kind]}_l2" and second["linked"] is True and second["role"] == "validation"
    assert second["combo_state"] == "confirmed" and second["manifest_hash"] == app.project_service.manifest_hash()
    named = _ok(ctx, "case_add", _add_args(app, kind, case_id="my_case", package_id=TARGETS[kind][1]))
    assert named["case_id"] == "my_case" and named["linked"] is False


@pytest.mark.parametrize("kind", KINDS)
def test_case_add_refuses_duplicates_and_non_targets(world, kind):
    ctx, app, root = world
    _ok(ctx, "case_add", _add_args(app, kind, case_id="mine"))
    app.recipe_links.set_applies_to(kind, METHODS[kind], TARGETS[kind][:1])
    before = _state(root)
    err = _err(ctx, "case_add", _add_args(app, kind, case_id="mine"))
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "case_id"
    err = _err(ctx, "case_add", _add_args(app, kind, package_id=TARGETS[kind][1]))
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "package_id" and "combo_confirm" in err["hint"]
    assert _err(ctx, "case_add", _add_args(app, kind, package_id="nope"))["code"] == "NOT_FOUND"
    assert _err(ctx, "case_add", _add_args(app, kind, condition_id="nope"))["code"] == "NOT_FOUND"
    assert _err(ctx, "case_add", _add_args(app, kind, case_id="대문자 아님"))["code"] == "INVALID_INPUT"
    err = _err(ctx, "case_add", _add_args(app, kind, case_id="nul"))       # Windows에서 폴더를 만들 수 없는 이름
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "case_id" and "nul" in err["message"]
    err = _err(ctx, "case_add", _add_args(app, kind, condition_id=f"{METHODS[kind]}:none"))
    assert err["code"] == "INVALID_INPUT" and CONDITION[kind] in err["message"]
    assert _err(ctx, "case_add", {**_add_args(app, kind), "expected_manifest_hash": "0" * 64})["code"] == "CONFLICT"
    assert _state(root) == before


@pytest.mark.parametrize("kind", KINDS)
def test_case_add_failure_leaves_no_case_or_specimen(world, kind, monkeypatch):
    ctx, app, root = world
    ps = app.project_service
    project = ps.load()
    ps.save(replace(project, specimens=tuple(s for s in project.specimens if s.package_id != TARGETS[kind][1])))
    before = _state(root)

    def boom(_case_id):  # noqa: ANN001, ANN202
        raise OSError("디스크 오류")

    monkeypatch.setattr(app.recipe_links, "autolink_new_case", boom)
    assert _err(ctx, "case_add", _add_args(app, kind, package_id=TARGETS[kind][1]))["code"] == "INTERNAL"
    assert _state(root) == before


def test_write_tools_need_a_draft_mode(tmp_path, monkeypatch):
    hf = make_host(tmp_path, monkeypatch)
    app = hf.host.open_project(make_combo_project(tmp_path, chit=True).root)
    ctx = hf.ctx(app, Mode.READ_ONLY)
    args = _patch_args(ctx, app, "bend", ("note", "x"))
    assert _err(ctx, "method_patch", args)["code"] == "POLICY_DENIED"
    assert _err(ctx, "case_add", _add_args(app, "bend"))["code"] == "POLICY_DENIED"
