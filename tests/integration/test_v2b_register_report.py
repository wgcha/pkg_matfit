"""단계 19 B §8·§9.3 V2b 백엔드: 승인·발행 물성 카드 → 전역 재료카드 라이브러리 등록(`commit_data`·`register_approved`·
`ApprovalService.approved_card`)과 가상검증 HTML 리포트(`render_verify`·`VerifyService.report`).

Mock 솔버·합성 카드만(지어낸 값). 프로젝트: 데모 프로젝트(`make_project`, 최적화·승인·발행)와 가상검증 공용 프로젝트
(`tests/fixtures/verify_project.py`)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from ap_pkg_matfit.application.material_card_library import CARDS_DIR, PartialCommitError, card_id_of
from ap_pkg_matfit.application.ports import CardContext
from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
from ap_pkg_matfit.bootstrap import build_material_cards
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.knowledge.plausibility import Grade, Verdict
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.reporting.render import DEMO_TEXT, HtmlReportRenderer
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.ui.view_models import describe_error
from tests.fixtures.approval_helpers import decision
from tests.fixtures.make_project import FakeClock, make_project, submit_and_run
from tests.fixtures.material_card_files import library_file
from tests.fixtures.verify_project import VerifyTemplate, copy_env, study_of, verify_template

RID = "run-20261214T090000Z-a1b2c3"


@pytest.fixture
def lib_root(tmp_path, monkeypatch):
    root = tmp_path / "global_library"
    monkeypatch.setenv(LIBRARY_ENV, str(root))
    return root


def _tree(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and ".runtime" not in p.parts}


def _err(fn) -> MatfitError:  # noqa: ANN001
    with pytest.raises(MatfitError) as e:
        fn()
    return e.value


def _published_style_card() -> bytes:
    """발행 카드와 같은 인코더 출력(재료 제목 = 재료 키): die 탄성 + emc MAT_024 경화식 + 침식(값 카드 대상)."""
    params = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.25e5,
              "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.1e4, "emc.sigma_y": 60.0,
              "emc.etan": 300.0, "emc.tens_strain": 0.04}
    state = PlasticErosion().resolve(ParameterSet.of(params), (("die", "elastic"), ("emc", "plastic_erosion")))
    ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, (("die", 1), ("emc", 2)))
    return Mat024ErosionEncoder().encode(state, ctx).text.encode("utf-8")


# ---------------------------------------------------------------- commit_data = commit

def test_commit_data_same_as_commit(tmp_path):
    src = tmp_path / "downloads" / "cards.k"
    src.parent.mkdir(parents=True)
    src.write_text(library_file(), encoding="utf-8")
    a = build_material_cards(tmp_path / "lib_a", FakeClock())
    b = build_material_cards(tmp_path / "lib_b", FakeClock())
    got_a = a.commit(src, picks={101: "강판 A", 105: ""})
    got_b = b.commit_data(src.read_bytes(), "cards.k", picks={101: "강판 A", 105: ""})
    assert got_a == got_b and [e.source_file for e in got_a] == ["cards.k", "cards.k"]
    assert _tree(tmp_path / "lib_a") == _tree(tmp_path / "lib_b")
    assert a.commit(src) == b.commit_data(src.read_bytes(), "cards.k")           # picks 없음 = 등록 가능한 것 전부
    assert _tree(tmp_path / "lib_a") == _tree(tmp_path / "lib_b")
    assert _err(lambda: a.commit(tmp_path / "none.k")).code == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------- register_approved(라이브러리)

def test_register_approved_value_cards_names_source_and_merge(tmp_path):
    lib = build_material_cards(tmp_path / "lib", FakeClock())
    data = _published_style_card()
    got = lib.register_approved(data, RID)
    assert [(e.name, e.kind, e.mode, e.source_mid) for e in got] == [
        ("die_fit_1214", "value", "elastic", 1), ("emc_fit_1214", "value", "plastic_erosion", 2)]
    assert {e.source_file for e in got} == {f"최적화 승인 {RID}"}
    assert dict(got[0].values)["static_e"] == pytest.approx(1.25e5)
    # 다시 불러도 같은 항목(이름·메모 유지), 숨긴 카드는 다시 보인다
    lib.set_notes(got[1].card_id, "메모")
    lib.hide(got[1].card_id)
    again = lib.register_approved(data, "run-20261220T010203Z-ffffff")
    assert [e.card_id for e in again] == [e.card_id for e in got]
    assert [e.name for e in again] == ["die_fit_1214", "emc_fit_1214"] and again[1].notes == "메모"
    assert not again[1].hidden and len(lib.list()) == 2
    assert len([p for p in (tmp_path / "lib" / CARDS_DIR).iterdir()]) == 2
    assert _err(lambda: lib.register_approved(data, "../x")).code == ErrorCode.INVALID_INPUT


# ---------------------------------------------------------------- 승인·발행 실행 → approved_card → 등록

def test_register_from_approved_published_run(tmp_path, lib_root):
    fx = make_project(tmp_path / "p", budgets=(6, 4))
    app = fx.app()
    rid = submit_and_run(app, fx.recipe_path)
    svc, lib = app.approval_service, app.material_cards
    e = _err(lambda: svc.approved_card(rid))                                    # 승인 전
    assert e.code == ErrorCode.APPROVAL_DENIED and "[물성 카드 내보내기]" in e.message
    svc.record(rid, decision(app, rid, "approved", fx.clock))
    e = _err(lambda: svc.approved_card(rid))                                    # 발행 전
    assert e.code == ErrorCode.APPROVAL_DENIED and "내보내기 전" in e.message
    app.publish_service.publish(rid)
    project_before = _tree(fx.root)
    card = svc.approved_card(rid)
    published = (fx.root / "runs" / rid / "publish" / "material.k").read_bytes()
    assert card.data == published and card.run_id == rid and card.decision_id.startswith("dec-")
    got = lib.register_approved(card.data, rid)
    mmdd = rid[8:12]
    by = {e.source_mid: e for e in got}
    # 재료마다 한 항목, 이름 <재료 키>_fit_<MMDD>, 출처 "최적화 승인 <run>". 판정은 가져오기 규칙 그대로:
    # die(탄성) = 값 카드, emc(탄성 + 침식 값) = 단계 27부터 값 카드(mode auto, stage27 §3.2)
    assert {e.name for e in got} == {f"die_fit_{mmdd}", f"emc_fit_{mmdd}"}
    assert {e.source_file for e in got} == {f"최적화 승인 {rid}"}
    assert (by[1].kind, by[1].mode) == ("value", "elastic")
    assert (by[2].kind, by[2].mode, by[2].reasons) == ("value", "auto", ()) and "tens_strain" in dict(by[2].values)
    assert len(lib.register_approved(svc.approved_card(rid).data, rid)) == 2 and len(lib.list()) == 2
    assert _tree(fx.root) == project_before                                     # 프로젝트(사본·계획·덱)는 그대로
    # 결정 뒤 결과 해시가 바뀜 → 거부
    frozen = fx.root / "runs" / rid / "results" / "frozen_result.json"
    orig = frozen.read_bytes()
    frozen.write_bytes(orig + b" ")
    assert _err(lambda: svc.approved_card(rid)).code == ErrorCode.APPROVAL_DENIED
    frozen.write_bytes(orig)
    # 발행 뒤 material.k가 바뀜 → 거부(매니페스트 sha)
    card_p = fx.root / "runs" / rid / "publish" / "material.k"
    card_p.write_bytes(published + b"$ x\n")
    assert _err(lambda: svc.approved_card(rid)).code == ErrorCode.APPROVAL_DENIED
    card_p.write_bytes(published)
    # 물리 타당성(K1): 지금 근거로 비물리면 등록 거부(승인 뒤 카탈로그가 바뀐 경우)
    svc.attach_plausibility(lambda _rid: Verdict(Grade.UNPHYSICAL))
    e = _err(lambda: svc.approved_card(rid))
    assert e.code == ErrorCode.APPROVAL_DENIED and "물리 타당성" in e.message
    svc.attach_plausibility(lambda _rid: None)
    assert svc.approved_card(rid).data == published
    # 보류·반려 뒤에는 거부(다시 발행하면 material.k도 지워진다)
    for verdict in ("held", "rejected"):
        svc.record(rid, decision(app, rid, verdict, fx.clock))
        e = _err(lambda: svc.approved_card(rid))
        assert e.code == ErrorCode.APPROVAL_DENIED and verdict in e.message
    app.publish_service.publish(rid)
    assert _err(lambda: svc.approved_card(rid)).code == ErrorCode.APPROVAL_DENIED


# ---------------------------------------------------------------- 등록: 쓰기 전 확인(19b §15 보완, 부분 등록 없음)

def _card_ids(lib, data: bytes) -> list[str]:  # noqa: ANN001
    return [card_id_of(c.text) for c in lib._parse_data(data, "x", U.REQUIRED_UNIT_SYSTEM)]   # noqa: SLF001


@pytest.mark.parametrize("plant", ["other_card", "damaged_meta", "dir_in_place"])
def test_register_conflict_on_second_material_writes_nothing(tmp_path, plant):
    """두 번째 재료의 card_id 폴더가 막혀 있으면(다른 card.k / 다른 내용을 가리키는 손상 card.json / card.k 자리에 폴더)
    첫 재료도 쓰지 않는다: 라이브러리 그대로, 임시 파일 없음, 오류 한 줄에 막힌 재료 이름·이유."""
    root = tmp_path / "lib"
    lib = build_material_cards(root, FakeClock())
    data = _published_style_card()
    die_id, emc_id = _card_ids(lib, data)
    folder = root / CARDS_DIR / emc_id
    folder.mkdir(parents=True)
    other = b"*MAT_ELASTIC\n$ other\n"
    if plant == "other_card":
        (folder / "card.k").write_bytes(other)
    elif plant == "damaged_meta":
        (folder / "card.json").write_text(json.dumps({"sha256": hashlib.sha256(other).hexdigest(), "kind": "?"}),
                                          encoding="utf-8")
    else:
        (folder / "card.k").mkdir()
    before = _tree(root)
    e = _err(lambda: lib.register_approved(data, RID))
    assert e.code == ErrorCode.INVALID_STATE
    assert e.message.startswith("재료 2개 중 1개를 등록할 수 없어 아무것도 등록하지 않았다 — emc_fit_1214(MID 2): ")
    assert emc_id in e.message and "die_fit_1214" not in e.message
    assert _tree(root) == before and not (root / CARDS_DIR / die_id).exists()
    assert not list(root.rglob(".tmp-*")) and lib.list() == ()
    assert describe_error(e).count("\n") == 0                                   # 한 줄(이유는 본문에 이미 있음)


def test_register_reports_every_blocked_material_and_identical_merge_is_noop(tmp_path):
    root = tmp_path / "lib"
    lib = build_material_cards(root, FakeClock())
    data = _published_style_card()
    ids = _card_ids(lib, data)
    for cid in ids:                                                              # 두 재료 모두 막힘 → 이유 둘 다
        (root / CARDS_DIR / cid).mkdir(parents=True)
        (root / CARDS_DIR / cid / "card.k").write_bytes(f"*MAT_ELASTIC\n$ {cid}\n".encode())
    e = _err(lambda: lib.register_approved(data, RID))
    assert e.message.startswith("재료 2개 중 2개를") and all(cid in e.message for cid in ids)
    assert "die_fit_1214(MID 1): " in e.message and "emc_fit_1214(MID 2): " in e.message
    assert [i.path for i in e.issues] == ["materials.die_fit_1214(MID 1)", "materials.emc_fit_1214(MID 2)"]
    for cid in ids:
        (root / CARDS_DIR / cid / "card.k").unlink()
    got = lib.register_approved(data, RID)
    after = _tree(root)
    # 같은 내용을 다시 등록: 중복 없음, 아무것도 다시 쓰지 않음(바이트 그대로), 같은 항목
    assert lib.register_approved(data, "run-20261220T010203Z-ffffff") == got
    assert _tree(root) == after and len(lib.list()) == 2
    # 한 재료만 고르면 오류는 예전 그대로(덮어쓰기 거부)
    (root / CARDS_DIR / ids[1] / "card.k").write_bytes(b"*MAT_ELASTIC\n$ x\n")
    e = _err(lambda: lib.commit_data(data, "f.k", picks={2: ""}))
    assert e.code == ErrorCode.INVALID_STATE and e.message.startswith(f"재료카드 {ids[1]} 폴더에 다른 내용")


def test_register_write_failure_midway_keeps_written_entries(tmp_path, monkeypatch):
    """확인은 통과했는데 두 번째 재료를 쓰다 I/O 실패 → PartialCommitError.written = 첫 재료(화면은 목록을 다시 읽는다)."""
    root = tmp_path / "lib"
    lib = build_material_cards(root, FakeClock())
    data = _published_style_card()
    _die_id, emc_id = _card_ids(lib, data)
    files = lib._files                                                           # noqa: SLF001
    real = files.write_json_atomic

    def flaky(rel, obj, kind):  # noqa: ANN001
        if emc_id in rel:
            raise OSError(28, "No space left on device")
        return real(rel, obj, kind)

    monkeypatch.setattr(files, "write_json_atomic", flaky)
    e = _err(lambda: lib.register_approved(data, RID))
    assert isinstance(e, PartialCommitError) and [x.name for x in e.written] == ["die_fit_1214"]
    assert e.message.startswith("재료카드 일부만 등록했다: die_fit_1214 — emc_fit_1214(MID 2)에서 쓰기 실패: OSError")
    assert [x.name for x in lib.list()] == ["die_fit_1214"] and not list(root.rglob(".tmp-*"))
    monkeypatch.setattr(files, "write_json_atomic", real)                        # 다시 누르면 나머지가 채워진다
    assert [x.name for x in lib.register_approved(data, RID)] == ["die_fit_1214", "emc_fit_1214"]


# ---------------------------------------------------------------- 가상검증 리포트

@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VerifyTemplate:
    return verify_template(tmp_path_factory.mktemp("v2b_tpl"))


def test_verify_report_deterministic_contents_and_states(template, tmp_path, monkeypatch):
    env = copy_env(template, tmp_path, monkeypatch)
    app = env.app()
    vs = app.verify
    rid = vs.submit(study_of(env))
    e = _err(lambda: vs.report(rid))                                            # 실행 전·중
    assert e.code == ErrorCode.INVALID_STATE
    assert app.worker.run_once() == rid
    ref = vs.report(rid)
    path = env.root / ref.path
    assert ref.path == f"runs/{rid}/verify/report.html" and path.is_file()
    first = path.read_bytes()
    assert vs.report(rid).sha256 == ref.sha256 and path.read_bytes() == first   # 다시 쓰면 같은 바이트
    html = first.decode("utf-8")
    assert rid not in html                                                      # 시각·run_id 없음(결정적)
    for text in ("기본", "EMC C", "PKG B", "b_front", "b_rear", "c_new", "eroding_c", DEMO_TEXT, "제외한 칸",
                 "PKG 미확정", "<svg", "시험"):
        assert text in html, text
    res = vs.result(rid)
    assert next(x for x in res.excluded if x.case_id == "c_new").reason in html
    assert html.count("<svg") == len(res.cases)
    # 같은 result·곡선 → 같은 바이트(다른 폴더에 렌더해도)
    other = HtmlReportRenderer(LocalProjectFiles(tmp_path / "copy"))
    curves = {c.case_id: vs.cell_curves(rid, c.case_id) for c in res.cases}
    (out,) = other.render_verify(res, curves, WorkspaceRef("out"))
    assert (tmp_path / "copy" / out.path).read_bytes() == first
    # 렌더러가 없는 서비스 → NOT_FOUND
    monkeypatch.setattr(vs, "_renderer", None)
    assert _err(lambda: vs.report(rid)).code == ErrorCode.NOT_FOUND
    assert json.loads((env.root / "runs" / rid / "verify" / "result.json").read_bytes())["plan_hash"]
