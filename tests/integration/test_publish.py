from __future__ import annotations

import hashlib
import io
import json
import zipfile

import pytest

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.example_mark import CARD_NOTE
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.application.ports import CardContext
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import (
    Mat024ErosionEncoder, decode_cards, decoded_to_parameters,
)
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.approval_helpers import decision, make_preauthorized
from tests.fixtures.make_project import make_project, submit_and_run, write_config_profile

PUB = ("report.html", "parameters.csv", "metrics.csv")


@pytest.fixture
def fx(tmp_path):
    return make_project(tmp_path, budgets=(8, 6))


def _run(fx):
    app = fx.app()
    return app, submit_and_run(app, fx.recipe_path)


def _pub(fx, rid):
    return fx.root / "runs" / rid / "publish"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _expected_card(approved: dict) -> tuple[str, dict[int, str]]:
    """해석 덱과 같은 인코더의 글 + 첫 줄 아래 예제 주석(이 프로젝트의 데이터는 가상이다)."""
    params = ParameterSet.of(dict(approved["parameters"]["values"]))
    mats = sorted({k.partition(".")[0] for k, _ in params.values})
    ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, tuple((m, i + 1) for i, m in enumerate(mats)))
    text = Mat024ErosionEncoder().encode(PlasticErosion().resolve(params), ctx).text
    head, _, body = text.partition("\n")
    return f"{head}\n$ {CARD_NOTE}\n{body}", {i + 1: m for i, m in enumerate(mats)}


def test_manual_approval_publishes_card_manifest_and_archive(fx):
    app, rid = _run(fx)
    pub = _pub(fx, rid)
    # worker 종료 후 검토 리포트까지만: 승인 전 material.k 없음
    man = json.loads((pub / "manifest.json").read_bytes())["manifest"]
    assert man["status_label"] == "review" and not (pub / "material.k").exists()
    assert all((pub / n).is_file() for n in PUB)

    app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    m = app.publish_service.publish(rid, archive=True)
    assert m.status_label == "approved" and m.decision_id is not None
    card = (pub / "material.k").read_bytes()
    approved = json.loads((pub / "approved_material.json").read_bytes())
    text, mid_map = _expected_card(approved)
    assert card == text.encode("utf-8")                       # 해석 덱과 같은 인코더 바이트
    s = card.decode("utf-8")
    assert "units=ton-mm-s-N-MPa" in s and "*MAT_ADD_EROSION" in s
    has_sigy = any(k.endswith(".sigma_y") for k, _ in approved["parameters"]["values"])
    assert ("*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE" in s) == has_sigy
    assert ("*MAT_ELASTIC_TITLE" in s) != has_sigy or len(mid_map) > 1
    assert all(len(line) <= 80 for line in s.splitlines() if not line.startswith(("$", "*")))
    cards = decode_cards(s)
    assert sorted({c.mid for c in cards}) == sorted(mid_map)
    back = dict(decoded_to_parameters(cards, mid_map).values)
    vals = dict(approved["parameters"]["values"])
    for k, v in back.items():   # 카드 E = dynamic_e(있으면) 아니면 static_e
        mat, _, name = k.partition(".")
        want = vals.get(f"{mat}.dynamic_e", vals[k]) if name == "static_e" else vals[k]
        assert v == pytest.approx(want, rel=1e-4)

    # 매니페스트: 모든 파일 해시 일치
    disk = json.loads((pub / "manifest.json").read_bytes())["manifest"]
    paths = {f["path"].rsplit("/", 1)[-1] for f in disk["files"]}
    assert {*PUB, "material.k", "approved_material.json"} <= paths
    for f in disk["files"]:
        assert _sha((fx.root / f["path"]).read_bytes()) == f["sha256"]
    assert disk["result_hash"] == app.approval_service.frozen_result_hash(rid)

    # ZIP: hashes.json 경로→sha256
    zpath = fx.root / "archives" / f"{rid}.zip"
    with zipfile.ZipFile(io.BytesIO(zpath.read_bytes())) as z:
        names = set(z.namelist())
        hashes = json.loads(z.read("hashes.json"))
        assert hashes["run_id"] == rid and hashes["scope"] == "summary"
        assert set(hashes["files"]) == names - {"hashes.json"}
        for name, h in hashes["files"].items():
            assert _sha(z.read(name)) == h
    assert "publish/material.k" in names and "manifest.json" in names
    assert any(n.startswith("results/") for n in names) and any(n.startswith("snapshot/") for n in names)
    codes = [e.message_code for e in app.run_service.events(rid, 0)]
    assert MessageCode.REPORT_WRITTEN in codes and codes.count(MessageCode.PUBLISHED) >= 3


def test_republish_same_snapshot_is_byte_identical(fx):
    app, rid = _run(fx)
    app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    pub = _pub(fx, rid)
    app.publish_service.publish(rid)
    first = {n: (pub / n).read_bytes() for n in (*PUB, "material.k")}
    m1 = json.loads((pub / "manifest.json").read_bytes())["manifest"]
    fx.clock.advance(60.0)
    app.publish_service.publish(rid)
    assert {n: (pub / n).read_bytes() for n in first} == first
    assert json.loads((pub / "manifest.json").read_bytes())["manifest"] == m1   # 시각은 published_utc에만


def test_rejected_removes_card(fx):
    app, rid = _run(fx)
    pub = _pub(fx, rid)
    app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    app.publish_service.publish(rid)
    assert (pub / "material.k").is_file()
    app.approval_service.record(rid, decision(app, rid, "rejected", fx.clock))
    m = app.publish_service.publish(rid)
    assert m.status_label == "review" and not (pub / "material.k").exists()
    assert "승인 상태: 반려" in (pub / "report.html").read_text(encoding="utf-8")
    assert not (pub / "approved_material.json").exists()     # 반려: 승인본으로 오인되지 않게 치움
    assert any(p.name.endswith(".approved_material.superseded.json") for p in (pub / "reviews").iterdir())


def test_gate_blocked_is_partial_without_card(fx):
    write_config_profile(fx.root, "gates", "impact_qualification_v1",
                         {"required_metrics": ["peak_force"], "max_rel_error_pct": -1.0})
    app, rid = _run(fx)
    assert app.run_service.status(rid).status == RunStatus.GATE_BLOCKED
    pub = _pub(fx, rid)
    assert json.loads((pub / "manifest.json").read_bytes())["manifest"]["status_label"] == "partial"
    assert app.publish_service.publish(rid).status_label == "partial"
    assert not (pub / "material.k").exists() and (pub / "report.html").is_file()


def test_preauthorized_unattended_publish(fx):
    make_preauthorized(fx)
    app, rid = _run(fx)
    pub = _pub(fx, rid)
    st = app.run_service.status(rid)
    assert st.status == RunStatus.SUCCEEDED and st.approval_state == "approved"
    man = json.loads((pub / "manifest.json").read_bytes())["manifest"]
    assert man["status_label"] == "approved" and (pub / "material.k").is_file()
    text, _ = _expected_card(json.loads((pub / "approved_material.json").read_bytes()))
    assert (pub / "material.k").read_bytes() == text.encode("utf-8")


def test_changed_result_invalidates_approval_but_keeps_review_records(fx):
    """승인 뒤 고정 결과가 바뀌면 이전 승인은 무효: 카드 제거, 검토 기록·승인 물성 파일(근거)은 보존."""
    app, rid = _run(fx)
    pub = _pub(fx, rid)
    ok = app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    app.publish_service.publish(rid)
    assert (pub / "material.k").is_file()
    frozen = fx.root / "runs" / rid / "results" / "frozen_result.json"
    frozen.write_bytes(frozen.read_bytes() + b"\n")
    m = app.publish_service.publish(rid)
    assert m.status_label == "review" and not (pub / "material.k").exists()
    assert m.result_hash == _sha(frozen.read_bytes()) != ok.result_hash
    assert (pub / "reviews" / f"{ok.decision_id}.json").is_file()
    # (단계 4 후속 2) 무효 승인 물성은 승인본 자리에서 치우고 reviews에 대체본으로 보존
    assert not (pub / "approved_material.json").exists()
    sup = pub / "reviews" / f"{ok.decision_id}.approved_material.superseded.json"
    assert json.loads(sup.read_bytes())["decision_id"] == ok.decision_id
    assert all("material.k" not in f.path and "approved_material" not in f.path for f in m.files)
    # 이전 발행 매니페스트 이력 보존
    hist = sorted((pub / "history").iterdir())
    assert [h.name for h in hist] == ["0001_manifest.json", "0002_manifest.json"]   # worker 발행 → 승인 발행
    assert json.loads(hist[-1].read_bytes())["manifest"]["status_label"] == "approved"
    # 아카이브: 발행 매니페스트 기준 파일만(무효본·이력 제외)
    app.publish_service.publish(rid, archive=True)
    with zipfile.ZipFile(io.BytesIO((fx.root / "archives" / f"{rid}.zip").read_bytes())) as z:
        names = set(z.namelist())
    disk = json.loads((pub / "manifest.json").read_bytes())["manifest"]
    want = {"publish/manifest.json"} | {f["path"].split("/", 2)[2] for f in disk["files"]}
    assert {n for n in names if n.startswith("publish/")} == want
    assert not any("superseded" in n or "history" in n or n.endswith("material.k") for n in names)


def test_interrupted_invalidation_and_history_rerun_is_idempotent(fx):
    """무효 승인 이동·이력 보존이 중간에 끊겨도(보존본만 쓰고 원본 제거 전) 재발행이 근거를 잃지 않고 중복을 만들지 않는다."""
    app, rid = _run(fx)
    pub = _pub(fx, rid)
    ok = app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    app.publish_service.publish(rid)
    approved = (pub / "approved_material.json").read_bytes()
    app.approval_service.record(rid, decision(app, rid, "rejected", fx.clock))
    # 중단 모사: 보존본과 이력만 먼저 쓰였고 원본·매니페스트는 그대로
    sup = pub / "reviews" / f"{ok.decision_id}.approved_material.superseded.json"
    sup.write_bytes(approved)
    n_hist = len(list((pub / "history").iterdir()))
    (pub / "history" / f"{n_hist + 1:04d}_manifest.json").write_bytes((pub / "manifest.json").read_bytes())
    app.publish_service.publish(rid)
    assert sup.read_bytes() == approved and not (pub / "approved_material.json").exists()
    assert len(list((pub / "history").iterdir())) == n_hist + 1          # 같은 매니페스트 이력 중복 없음
    assert [p.name for p in (pub / "reviews").glob("*.superseded.json")] == [sup.name]


def test_superseded_conflict_keeps_both_copies(fx):
    """같은 결정 ID의 보존본이 이미 다른 바이트면 덮어쓰지 않고 해시 접미사로 따로 보존한다."""
    app, rid = _run(fx)
    pub = _pub(fx, rid)
    ok = app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    app.publish_service.publish(rid)
    approved = (pub / "approved_material.json").read_bytes()
    sup = pub / "reviews" / f"{ok.decision_id}.approved_material.superseded.json"
    sup.write_bytes(b'{"decision_id": "older"}\n')
    app.approval_service.record(rid, decision(app, rid, "rejected", fx.clock))
    app.publish_service.publish(rid)
    assert sup.read_bytes() == b'{"decision_id": "older"}\n'
    extra = pub / "reviews" / f"{ok.decision_id}.{_sha(approved)[:12]}.approved_material.superseded.json"
    assert extra.read_bytes() == approved and not (pub / "approved_material.json").exists()
