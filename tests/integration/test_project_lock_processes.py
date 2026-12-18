"""프로젝트 잠금 두 프로세스 시험(단계 20 A2 §9.6, §9.12): `multiprocessing` spawn.

① A가 잠금을 7 s 잡는 동안 B `save` → 약 5 s 뒤 CONFLICT(retryable, holder 라벨). ② 두 프로세스가 `_mutate`로 서로 다른
케이스를 50번씩 → 잃은 변경 없음. ③ `save(m, expected_hash=옛 해시)` → CONFLICT `hash_mismatch`(detail 키). ④
`_register_dataset`가 데이터 파일을 쓰는 동안 다른 프로세스가 바꾼 값이 마지막 연결(`_mutate`) 뒤에도 남는다."""
from __future__ import annotations

import multiprocessing as mp
import time
from pathlib import Path

import pytest

from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from tests.fixtures.make_project import make_project

CTX = mp.get_context("spawn")


def _app(root: str, label: str):
    return build_app(Path(root), "mock_test", AppOverrides(launch_worker=False, lock_label=label))


def _hold(root: str, seconds: float, ready) -> None:
    app = _app(root, "gui")
    with app.project_service.hold_lock():
        ready.set()
        time.sleep(seconds)


def _bump(root: str, case_id: str, n: int, label: str, start) -> None:
    app = _app(root, label)
    ps = app.project_service
    start.wait(30)

    def inc(m):
        from dataclasses import replace
        case = m.case(case_id)
        load = dict(case.load)
        load["velocity"] = float(load["velocity"]) + 1.0
        return replace(m, cases=tuple(replace(c, load=tuple(sorted(load.items()))) if c.case_id == case_id else c
                                      for c in m.cases))
    for _ in range(n):
        ps._mutate(inc)


def _register_slow(root: str, ready, done) -> None:
    app = _app(root, "cli")
    ps = app.project_service
    curves = ps.dataset_curves("bend_a_front")
    original = ps._mutate

    def patched(fn, expected_hash=None):          # 데이터 파일을 다 쓴 뒤, 마지막 연결 직전에 다른 프로세스를 기다린다
        ready.set()
        done.wait(30)
        return original(fn, expected_hash)
    ps._mutate = patched
    ps.register_curves("bend_a_rear", curves)


def _velocity(app, case_id: str) -> float:
    return float(dict(app.project_service.load().case(case_id).load)["velocity"])


@pytest.fixture
def proj(tmp_path):
    return make_project(tmp_path)


def test_save_waits_then_conflicts_with_holder(proj):
    ready = CTX.Event()
    p = CTX.Process(target=_hold, args=(str(proj.root), 7.0, ready))
    p.start()
    try:
        assert ready.wait(60)
        app = _app(str(proj.root), "mcp")
        t0 = time.monotonic()
        with pytest.raises(MatfitError) as e:
            app.project_service.save(app.project_service.load())
        waited = time.monotonic() - t0
    finally:
        p.join(30)
    d = dict(e.value.detail)
    assert e.value.code == ErrorCode.CONFLICT and e.value.retryable
    assert 4.5 <= waited < 7.0
    assert d["reason"] == "lock_timeout" and d["holder"].startswith("gui ") and d["project_root"] == \
        str(proj.root.resolve())
    app.project_service.save(app.project_service.load())          # 풀린 뒤에는 저장된다


def test_two_processes_mutate_without_lost_updates(proj):
    app = _app(str(proj.root), "cli")
    v_front, v_rear = _velocity(app, "bend_a_front"), _velocity(app, "bend_a_rear")
    start = CTX.Event()
    ps = [CTX.Process(target=_bump, args=(str(proj.root), cid, 50, label, start))
          for cid, label in (("bend_a_front", "mcp"), ("bend_a_rear", "gui"))]
    for p in ps:
        p.start()
    start.set()
    for p in ps:
        p.join(240)
        assert p.exitcode == 0
    assert _velocity(app, "bend_a_front") == v_front + 50 and _velocity(app, "bend_a_rear") == v_rear + 50


def test_old_hash_is_hash_mismatch(proj):
    a, b = _app(str(proj.root), "mcp"), _app(str(proj.root), "gui")
    old = a.project_service.manifest_hash()
    m = a.project_service.load()
    b.project_service.set_case_loads(["bend_a_front"], velocity=321.0)
    with pytest.raises(MatfitError) as e:
        a.project_service.save(m, expected_hash=old)
    d = dict(e.value.detail)
    assert e.value.code == ErrorCode.CONFLICT and not e.value.retryable
    assert set(d) == {"reason", "expected_hash", "current_hash", "path", "project_root"}
    assert (d["reason"], d["expected_hash"], d["current_hash"]) == ("hash_mismatch", old,
                                                                    b.project_service.manifest_hash())
    assert _velocity(a, "bend_a_front") == 321.0


def test_register_dataset_keeps_concurrent_change(proj):
    before = _app(str(proj.root), "cli").project_service.load().case("bend_a_rear").dataset_id
    ready, done = CTX.Event(), CTX.Event()
    p = CTX.Process(target=_register_slow, args=(str(proj.root), ready, done))
    p.start()
    try:
        assert ready.wait(60)
        app = _app(str(proj.root), "gui")
        app.project_service.set_case_loads(["impact_a_30"], velocity=777.0)
        done.set()
    finally:
        p.join(60)
    assert p.exitcode == 0
    m = app.project_service.load()
    assert dict(m.case("impact_a_30").load)["velocity"] == 777.0                       # 다른 프로세스 변경 보존
    assert m.case("bend_a_rear").dataset_id not in (None, before)                     # 새 데이터셋 연결
