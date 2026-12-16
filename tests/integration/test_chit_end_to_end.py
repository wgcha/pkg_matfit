"""단계 8 Q5 (G2 병합 뒤): 확정 스냅샷 → LS-DYNA 잡 덱(rig_fixed·model 공유) → 가짜 솔버 → secforc(binout)·nodout 판독.

Q4(`lsdyna/chit_deck.py`)가 없으면 건너뛴다. 가짜 실행기는 `tests/fixtures/fake_lsdyna.py`가 chit 덱
(rig_fixed.k가 첫 include, nodout 필요)을 모르므로 이 파일이 tmp에 쓰는 작은 chit 전용 스크립트를 쓴다.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("ap_pkg_matfit.infrastructure.solvers.lsdyna.chit_deck")

from ap_pkg_matfit.application import project_templates as pt  # noqa: E402
from ap_pkg_matfit.application.evaluations import EvalRequest, EvaluationRunner, ModelBuilder  # noqa: E402
from ap_pkg_matfit.application.rig_recipes import base_card_context, card_context_for, snapshot_dir  # noqa: E402
from ap_pkg_matfit.domain.hashing import sha256_bytes  # noqa: E402
from ap_pkg_matfit.domain.materials import ParameterSet  # noqa: E402
from ap_pkg_matfit.domain.refs import WorkspaceRef  # noqa: E402
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog  # noqa: E402
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles  # noqa: E402
from tests.fixtures.chit_project import make_chit_project  # noqa: E402

LSDA_WRITER = Path(__file__).resolve().parents[1] / "fixtures" / "lsda_writer.py"

_FAKE_CHIT = r'''
import sys
from pathlib import Path

def data_lines(lines, i):
    out = []
    for ln in lines[i + 1:]:
        if ln.startswith("*"):
            break
        if ln.startswith("$") or not ln.strip():
            continue
        out.append(ln)
    return out

def main(argv):
    inp = next((a[2:] for a in argv if a.startswith("i=")), "main.k")
    cwd = Path.cwd()
    main_lines = (cwd / inp).read_text(encoding="utf-8").splitlines()
    incs = [main_lines[i + 1].strip() for i, ln in enumerate(main_lines) if ln.strip() == "*INCLUDE"]
    end, cids, nodes, csids = None, [], [], []
    for inc in incs:
        lines = (cwd / inc).read_text(encoding="utf-8").splitlines()
        for i, ln in enumerate(lines):
            kw = ln.strip().upper()
            if kw == "*CONTROL_TERMINATION":
                end = float(data_lines(lines, i)[0][:10])
            elif kw.startswith("*CONTACT_") and kw.endswith("_ID"):
                cids.append(int(data_lines(lines, i)[0][:10]))
            elif kw == "*DATABASE_HISTORY_NODE":
                nodes.append(int(data_lines(lines, i)[0][:10]))
            elif kw == "*DATABASE_CROSS_SECTION_PLANE_ID":
                csids.append(int(data_lines(lines, i)[0][:10]))
    times = [end * k / 20 for k in range(21)]
    rc, no = [], [" n o d a l   p r i n t   o u t   (fake chit)"]
    for t in times:
        f = 100.0 * t / end
        for cid in cids:
            rc.append(f"  master{cid:5d} time {t:12.5E} x {f:12.5E} y {f:12.5E} z {f:12.5E}")
            rc.append(f"   slave{cid:5d} time {t:12.5E} x {-f:12.5E} y {-f:12.5E} z {-f:12.5E}")
        d = -0.1 * t / end
        no.append(f" n o d a l   p r i n t   o u t   for time step ( at time {t:.7E} )")
        for n in nodes:
            no.append(f"{n:10d} {d:11.4E} {d:11.4E} {d:11.4E}")
    (cwd / "rcforc").write_text(" r c f o r c   file\n" + "\n".join(rc) + "\n", encoding="utf-8")
    if csids:   # 센서 단면력: binout secforc(법선 +x 단면, 압축이면 x 힘 음수로 둔다)
        sec = {"/secforc/metadata/ids": csids}
        for k, t in enumerate(times, 1):
            f = 100.0 * t / end
            d = f"/secforc/d{k:06d}/"
            sec.update({d + "time": [t], d + "x_force": [-f] * len(csids), d + "y_force": [0.0] * len(csids),
                        d + "z_force": [0.0] * len(csids)})
        (cwd / "binout0000").write_bytes(lsda_bytes(sec))
    (cwd / "nodout").write_text("\n".join(no) + "\n", encoding="utf-8")
    term = "N o r m a l    t e r m i n a t i o n"
    (cwd / "d3hsp").write_text(f" fake d3hsp\n {term}\n", encoding="utf-8")
    (cwd / "messag").write_text(f" {term}\n", encoding="utf-8")
    return 0

raise SystemExit(main(sys.argv[1:]))
'''


@pytest.fixture()
def env(tmp_path, monkeypatch):
    fx = make_chit_project(tmp_path, datasets=False)
    script = tmp_path / "fake_chit_dyna.py"
    script.write_text(LSDA_WRITER.read_text(encoding="utf-8") + _FAKE_CHIT, encoding="utf-8")
    prof = {"solver_ref": "lsdyna@1", "executor": "local_process",
            "solver_command": [sys.executable, str(script), "i={input}"], "poll_interval_s": 0.05,
            "job_timeout_s": 120.0, "license_wait_s": 10.0, "backoff_s": 1.0, "lease_s": 60.0,
            "max_parallel_jobs": 2, "synthetic_allowed": True}
    machine = tmp_path / "machine_profile.json"
    machine.write_text(json.dumps({"execution": {"fake_dyna": prof}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    return fx, machine


def test_snapshot_files_match_recipe(env):
    fx, _ = env
    app = fx.app()
    r = app.rig_recipes.confirmed(pt.CHIT_COMBO_ID)
    base = fx.root / Path(*snapshot_dir(r.recipe_id, r.recipe_hash).split("/"))
    assert r.model_sha256 and sha256_bytes((base / "model.k").read_bytes()) == r.model_sha256
    assert sha256_bytes((base / "rig_fixed.k").read_bytes()) == r.rig_fixed_sha256
    assert r.rig_has_mesh and r.rig_standin


def test_job_decks_share_model_and_rig_and_read_outputs(env):
    fx, machine = env
    app = fx.app()
    catalog = FileProfileCatalog(fx.root, machine_file=machine)
    profile = catalog.execution("fake_dyna")
    files = LocalProjectFiles(fx.root)
    m = app.project_service.load()
    pkg = m.package("pkg_pop")
    recipe = app.rig_recipes.confirmed(pt.CHIT_COMBO_ID)
    builder = ModelBuilder(app.registry, pkg, catalog.mesh("aligned_hexa_v1"), {recipe.recipe_hash: recipe})
    comps = app.registry.get("solver", "lsdyna@1").components(profile)
    model = app.registry.get("material", "plastic_erosion@1")
    material = model.resolve(m.baseline.merged(ParameterSet.of({"emc.static_e": 2.1e4})))
    ctx = card_context_for(base_card_context("lsdyna@1", pkg), recipe)
    reqs = [EvalRequest(f"r1.chit_fit.c0001.{cid}", builder.build(m.case(cid)), material, ctx,
                        WorkspaceRef(f"runs/r1/jobs/chit_fit.c0001.{cid}")) for cid in ("chit_25", "chit_32")]
    outcomes = EvaluationRunner(comps, profile, files, fx.clock, time.sleep).run(reqs)
    assert [o.status for o in outcomes] == ["finished", "finished"], outcomes
    # 덱: model.k 공유 경로 하나, rig 사본 하나
    models = fx.root / "runs/r1/models"
    assert len([p for p in models.iterdir() if p.name.startswith("rig-")]) == 1
    assert len([p for p in models.iterdir() if p.name.startswith("m-")]) == 1
    mains = [(fx.root / f"runs/r1/jobs/chit_fit.c0001.{cid}/attempt-0001/main.k").read_text(encoding="utf-8")
             for cid in ("chit_25", "chit_32")]
    inc = [[ln for ln in t.splitlines() if not ln.startswith("*")] for t in mains]
    assert inc[0][:2] == inc[1][:2] and inc[0][2:] == ["case.k", "material.k"]
    shared_model = next(p for p in models.iterdir() if p.name.startswith("m-")) / "model.k"
    assert sha256_bytes(shared_model.read_bytes()) == recipe.model_sha256
    # 센서 단면 secforc(binout)·nodout 판독: 기본 인터페이스 = 센서 단면
    assert recipe.rig.interface.force.contact == "section"
    assert "*DATABASE_CROSS_SECTION_PLANE_ID" in shared_model.read_text(encoding="utf-8")
    for o in outcomes:
        ft = o.result.curve("force_time")
        assert ft is not None and ft.x_unit == "s" and np.isclose(ft.y.max(), 100.0)
        fd = o.result.curve("force_displacement")
        assert fd is not None and fd.x.max() > 0.0              # 충격 방향(−x) 이동 = 양의 변위
