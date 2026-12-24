"""단계 22 K5 §9.4 에이전트 재료 제안 알림 띠: PKG 재료 표 위 "AI 에이전트 재료 제안 {n}건 — 사람 확인 필요" + [보기].

- 처리 전 제안이 없으면 띠가 없다. 에이전트 제안 파일(사용자 설정 폴더 `agent/requests/`, `material_propose`와 같은 형식)이
  생기면 PKG를 다시 그릴 때 센다.
- [보기] = 재료 제안 창(에이전트 행만, "이 이름 기억" 없음). [적용] → 표 편집 상태(요청은 적용 대기), [PKG 저장]이
  성공해야 분류 주체 agent·요청 applied, 별칭 파일 없음. [닫기] → 요청 dismissed, 아무것도 안 바뀜. 지금 한계 밖 값·표에
  없는 재료는 이유와 함께 뺀다 — 띠 건수는 다시 검사한 뒤의 수(뺀 제안은 따로).
- K5 검증 수정: 이미 분류된 재료의 에이전트 행은 기본 끔("지정됨"), 분류를 바꾸는 행은 "분류 변경" 표시와 켰을 때 확인
  문구(바뀐 계열 카탈로그 한계가 더 넓으면 그 파라미터)."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from ap_pkg_matfit.application.agent_approvals import ApprovalStore
from ap_pkg_matfit.application.agent_policy import path_key
from ap_pkg_matfit.bootstrap import user_settings_dir
from ap_pkg_matfit.domain.knowledge.catalog import MaterialFamily
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.ui.pages.material_propose import AGENT_TITLE, C_CONF, C_REMEMBER, RECLASS_TEXT, MaterialProposeDialog

NOW = "2026-12-18T09:00:00.000000Z"


def _propose(app, items: list[dict], *, now: str = NOW, manifest_hash: str | None = None) -> dict:
    """에이전트 `material_propose`가 남기는 것과 같은 요청 파일(사용자 설정 폴더)."""
    store = ApprovalStore(LocalProjectFiles(user_settings_dir()))
    root = str(Path(app.project_root).resolve())
    return store.write_material_proposal(
        now_utc=now, project_root=root, project_key=path_key(root),
        manifest_hash=manifest_hash or app.project_service.manifest_hash(), package_id="pkg_a", items=items,
        session_id="ses-20261218T090000-abcdef", client="gemini-cli", toolset_version="0.6.0")


def _req(rec: dict) -> dict:
    p = user_settings_dir() / "agent" / "requests" / f"{rec['request_id']}.json"
    return json.loads(p.read_text(encoding="utf-8"))


def _emc_value(app) -> float:
    """카탈로그 범위 안, 기준값(typical)과 다른 값 — 동적 E 사용자 범위(초기값 = 정적 E)도 지키게 typical 조금 위."""
    e = app.knowledge.family("polymer.emc").param("static_e")
    x = round(e.typical * 1.1, 3)
    assert e.range[0] < x < e.range[1]
    return x


def test_band_hidden_without_proposals_and_counts_pending_rows(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    assert not mt.agent_band.isVisibleTo(mt) and mt.agent_proposals_n() == 0
    _propose(app, [{"material": "emc", "family_id": "polymer.emc", "confidence": "high", "values": {}, "note": ""}])
    _propose(app, [{"material": "emc", "family_id": "polymer.emc", "confidence": "medium", "values": {}, "note": ""},
                   {"material": "die", "family_id": "semiconductor.si_die", "confidence": "high", "values": {},
                    "note": ""}], now="2026-12-18T09:00:01.000000Z")
    page.reload_project()
    assert mt.agent_band.isVisibleTo(mt) and mt.agent_proposals_n() == 2
    assert mt.agent_band_text.text() == "AI 에이전트 재료 제안 2건 — 사람 확인 필요"


def test_view_applies_agent_rows_saves_by_agent_and_never_remembers(make_window, project, pump):
    app = project.app()
    ps = app.project_service
    x = _emc_value(app)
    rec = _propose(app, [{"material": "emc", "family_id": "polymer.emc", "confidence": "high",
                          "values": {"static_e": x}, "note": "근거: 몰드 화합물 데이터시트 범위"}])
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    assert mt.agent_band.isVisibleTo(mt)
    seen: list[MaterialProposeDialog] = []

    def run(dlg: MaterialProposeDialog) -> None:
        seen.append(dlg)
        assert dlg.windowTitle() == AGENT_TITLE and dlg.materials() == ["emc"]
        p = dlg.proposal("emc")
        assert p.source == "agent" and p.confidence == "high" and p.family_id == "polymer.emc"
        assert {v.param: (v.value, v.origin) for v in p.values}["static_e"] == (x, "agent")
        assert dlg.table.isColumnHidden(C_REMEMBER) and not dlg.has_remember("emc")
        dlg.select("emc")
        assert "에이전트 메모: 근거: 몰드 화합물 데이터시트 범위" in dlg.notes.text()
        assert dlg.is_checked("emc")
        dlg.apply()

    page.run_propose = run
    mt.agent_band_btn.click()
    assert seen and seen[0].applied and seen[0].remember() == set()
    assert mt.families()["emc"] == "polymer.emc" and mt.family_by("emc") == "agent"
    assert float(mt.cell_text("emc", "static_e")) == x and mt.remember_pairs() == []
    # 저장 전에는 적용 대기: 요청은 아직 pending, 띠는 "적용 대기"만(볼 제안 없음 → [보기] 숨김)
    assert _req(rec)["state"] == "pending" and mt.agent_band.isVisibleTo(mt) and mt.agent_proposals_n() == 0
    assert "적용 대기 1건" in mt.agent_band_text.text() and not mt.agent_band_btn.isVisibleTo(mt)
    assert ps.load().material_families == ()                     # 저장 전
    assert page.save_package(), page.pkg_message.text()
    m = ps.load()
    assert MaterialFamily("emc", "polymer.emc", "agent") in m.material_families
    assert m.baseline.as_dict()["emc.static_e"] == x
    assert _req(rec)["state"] == "applied" and not mt.agent_band.isVisibleTo(mt)
    assert not (user_settings_dir() / "knowledge" / "aliases.local.yaml").exists()


def test_close_dismisses_and_out_of_limit_rows_are_skipped(make_window, project):
    app = project.app()
    lim = app.knowledge.family("polymer.emc").param("static_e").limit
    old = _propose(app, [{"material": "die", "family_id": "semiconductor.si_die", "confidence": "high", "values": {},
                          "note": ""}], manifest_hash="0" * 64)
    bad = _propose(app, [{"material": "emc", "family_id": "polymer.emc", "confidence": "high",
                          "values": {"static_e": lim[1] * 3}, "note": ""},
                         {"material": "zzz", "family_id": "polymer.emc", "confidence": "high", "values": {},
                          "note": ""}], now="2026-12-18T09:00:01.000000Z")
    before = (Path(app.project_root) / "project.json").read_bytes()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    # 띠 건수 = 다시 검사한 뒤 창에 보일 행 수(die), 뺀 제안은 따로 센다
    assert mt.agent_proposals_n() == 1 and mt.agent_band_btn.isVisibleTo(mt)
    assert mt.agent_band_text.text() == "AI 에이전트 재료 제안 1건 — 사람 확인 필요 · 다시 검사해 뺀 제안 2건"
    seen: list[MaterialProposeDialog] = []

    def run(dlg: MaterialProposeDialog) -> None:
        seen.append(dlg)
        assert dlg.materials() == ["die"]                          # 한계 밖 emc·표에 없는 zzz는 뺌
        text = dlg.skipped.text()
        assert "emc" in text and "zzz: 지금 PKG 표에 없는 재료 이름" in text
        assert any("제안 뒤 프로젝트가 바뀜" in n for n in dlg.proposal("die").notes)
        dlg.reject()

    page.run_propose = run
    mt.agent_band_btn.click()
    assert seen and not seen[0].applied
    assert _req(old)["state"] == "dismissed" and _req(bad)["state"] == "dismissed"
    assert not mt.agent_band.isVisibleTo(mt) and mt.families() == {} and not mt.dirty
    assert (Path(app.project_root) / "project.json").read_bytes() == before


def test_apply_without_save_stays_pending_until_saved_or_discarded(make_window, project):
    """적용만 하고 [PKG 저장]하지 않으면 요청은 pending(적용 대기). 버리면(PKG 전환 '버림') 다시 처리 전 제안으로 보인다."""
    app = project.app()
    ps = app.project_service
    ps.update_package(replace(ps.load().package("pkg_a"), package_id="pkg_b"))
    rec = _propose(app, [{"material": "emc", "family_id": "polymer.emc", "confidence": "high",
                          "values": {"static_e": _emc_value(app)}, "note": ""}])
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    page.run_propose = lambda dlg: dlg.apply()
    mt.agent_band_btn.click()
    assert mt.family_by("emc") == "agent" and _req(rec)["state"] == "pending"
    page.reload_project()                                       # 저장하지 않고 다시 읽음 → 여전히 적용 대기
    assert _req(rec)["state"] == "pending" and "적용 대기 1건" in mt.agent_band_text.text()
    assert ps.load().material_families == ()
    page.confirm_switch = lambda _pid: "discard"
    assert page.select_package("pkg_b")
    assert page.select_package("pkg_a")
    assert _req(rec)["state"] == "pending" and mt.agent_proposals_n() == 1
    assert mt.agent_band_text.text() == "AI 에이전트 재료 제안 1건 — 사람 확인 필요"


def _classified_window(make_window, project, assign: dict, items):
    """사람이 분류해 둔 프로젝트 + 에이전트 제안 요청(`items(app)`) → 모델 화면."""
    app = project.app()
    app.project_service.set_material_families(assign)
    _propose(app, items(app))
    return make_window(app).pages["model"]


def test_reclassify_of_human_classified_material_is_off_and_asks_to_confirm(make_window, project):
    page = _classified_window(make_window, project, {"emc": ("polymer.underfill", "user")},
                              lambda _app: [{"material": "emc", "family_id": "polymer.emc", "confidence": "high",
                                             "values": {}, "note": ""}])
    mt = page.material_table
    seen: list[MaterialProposeDialog] = []

    def run(dlg: MaterialProposeDialog) -> None:
        seen.append(dlg)
        p = dlg.proposal("emc")
        assert p.confidence == "assigned" and p.reclassify == "polymer.underfill" and p.applicable
        assert not dlg.is_checked("emc") and dlg.can_check("emc")               # 기본 끔(켤 수는 있음)
        assert dlg.cell_text("emc", C_CONF) == f"지정됨 · {RECLASS_TEXT}"
        # 언더필 → EMC: E·인장 강도 카탈로그 한계가 더 넓다(가드가 느슨해짐)
        assert set(p.wider) == {"static_e", "tens_stress"}
        dlg.select("emc")
        assert p.confirm in dlg.notes.text() and not dlg.confirm.isVisibleTo(dlg)
        dlg.apply()                                                              # 아무것도 켜지 않음 → 그대로
        assert not dlg.applied
        dlg.set_checked("emc", True)
        text = dlg.confirm.text()
        assert dlg.confirm.isVisibleTo(dlg) and text.startswith(f"emc: {RECLASS_TEXT}: 사람이 정한 재료 종류 '언더필'")
        assert "물리 타당성 가드가 느슨해집니다" in text and "static_e [2150 ~ 32000] → [5500 ~ 60000]" in text
        dlg.set_checked("emc", False)
        assert not dlg.confirm.isVisibleTo(dlg)
        dlg.reject()

    page.run_propose = run
    mt.agent_band_btn.click()
    assert seen and mt.families()["emc"] == "polymer.underfill" and mt.family_by("emc") is None


def test_values_only_agent_row_on_classified_material_is_off(make_window, project):
    page = _classified_window(make_window, project, {"emc": ("polymer.emc", "user")},
                              lambda app: [{"material": "emc", "family_id": "polymer.emc", "confidence": "high",
                                            "values": {"static_e": _emc_value(app)}, "note": ""}])
    seen: list[MaterialProposeDialog] = []

    def run(dlg: MaterialProposeDialog) -> None:
        seen.append(dlg)
        p = dlg.proposal("emc")
        assert p.confidence == "assigned" and not p.reclassify and not p.confirm
        assert not dlg.is_checked("emc") and dlg.cell_text("emc", C_CONF) == "지정됨"
        dlg.set_checked("emc", True)
        assert not dlg.confirm.isVisibleTo(dlg)                  # 분류를 바꾸지 않는 행은 확인 문구 없음
        dlg.reject()

    page.run_propose = run
    page.material_table.agent_band_btn.click()
    assert seen
