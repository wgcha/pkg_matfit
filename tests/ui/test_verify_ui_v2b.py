"""단계 19 B V2b 화면(계약 stage19b-verify-ui.md §8·§9.3, offscreen, Mock 솔버, 합성 데이터):
6 › 최적화 [재료카드 라이브러리에 등록](승인·발행 뒤에만 켜짐 → 1번 목록·2번 카드 고르기 창에 새 카드, 같은 내용은 한 항목,
비물리면 꺼짐·인라인 사유, 배경 작업, 충돌이면 아무것도 쓰지 않음)과 6 › 가상검증 [리포트 열기](결과가 있을 때만 켜짐, 배경에서 만든 뒤 QDesktopServices.openUrl)."""
from __future__ import annotations

import threading

import pytest
from PySide6.QtGui import QDesktopServices

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.domain.knowledge.plausibility import Grade, Verdict
from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant
from ap_pkg_matfit.application.material_card_library import CARDS_DIR, card_id_of
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.ui.pages.report_page import REGISTER_BUSY, REGISTER_NO_CARD, REGISTER_TIP, REGISTER_UNPHYSICAL
from ap_pkg_matfit.ui.pages.verify_result import OPEN_TEXT
from tests.fixtures.verify_project import A, B, copy_env, verify_template

DONE = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.FAILED, RunStatus.CANCELLED)


def _run_worker(app) -> threading.Thread:  # noqa: ANN001
    t = threading.Thread(target=app.worker.run_once, daemon=True)
    t.start()
    return t


def _fits_1280x720(win, page, button, pump) -> None:  # noqa: ANN001
    """노트북 1280×720: 페이지 가로 스크롤 없음, 버튼 글이 잘리지 않음."""
    from PySide6.QtWidgets import QScrollArea

    win.resize(1280, 720)
    pump(lambda: False, 0.05)
    sa = next(a for a in win.findChildren(QScrollArea, "pageScroll") if a.widget() is page)
    assert sa.horizontalScrollBar().maximum() == 0
    assert button.width() >= button.sizeHint().width(), (button.text(), button.width(), button.sizeHint().width())


def _finished_optimize_run(win, app, recipe_path: str, pump) -> str:  # noqa: ANN001
    """4 › 최적화 [이 계획으로 실행] → worker → 끝난 실행을 6 › 최적화에서 고른다."""
    st = win.pages["stage"]
    st.picker.choose(recipe_path)
    st.run_btn.click()
    rid = win.pages["auto"].panel.run_id
    assert rid, st.message.text()
    got = []
    win.event_bridge.event_received.connect(got.append)
    _run_worker(app).join(120)
    assert pump(lambda: any(e.message_code == MessageCode.RUN_FINISHED for e in got), 20.0)
    rep = win.pages["report"]
    win.tabs.setCurrentWidget(rep)
    assert pump(lambda: rep.run_id == rid and "report.html" in rep.path_label.text(), 15.0)
    return rid


# ---------------------------------------------------------------- 8.1 [재료카드 라이브러리에 등록]

def test_register_button_lists_new_cards_in_env_and_pick_dialog(make_window, project, pump, monkeypatch):
    app = project.app()
    win = make_window(app)
    rid = _finished_optimize_run(win, app, project.recipe_path, pump)
    rep, env, model = win.pages["report"], win.pages["env"], win.pages["model"]
    assert rep.mode_tabs.mode() == "optimize"
    assert not rep.register_btn.isEnabled() and rep.register_btn.toolTip() == REGISTER_NO_CARD   # 승인 전
    rep.reviewer_edit.setText("eng.kim")
    rep.approve_btn.click()
    assert "결정 기록" in rep.message.text(), rep.message.text()
    assert not rep.register_btn.isEnabled()                                     # 승인했지만 발행 전
    rep.publish_btn.click()
    assert "내보내기 완료(승인됨)" in rep.message.text(), rep.message.text()
    assert rep.register_btn.isEnabled() and rep.register_btn.toolTip() == REGISTER_TIP
    _fits_1280x720(win, rep, rep.register_btn, pump)
    assert env.material_cards.rows == []                                        # 빈 라이브러리
    mmdd = rid[8:12]                                                            # 이 프로젝트의 데이터는 가상이라 이름에 "예제"가 붙는다
    lib = app.material_cards
    lib_root = lib._files.root                                                   # noqa: SLF001
    data = app.approval_service.approved_card(rid).data
    die_id, emc_id = (card_id_of(c.text) for c in lib._parse_data(data, "x", U.REQUIRED_UNIT_SYSTEM))  # noqa: SLF001
    seen_signal: list[int] = []
    rep.cards_registered.connect(lambda: seen_signal.append(1))
    # (19b §15 보완) 두 번째 재료의 card_id 폴더에 다른 card.k → 아무것도 쓰지 않고 인라인 사유, 목록 그대로
    blocked = lib_root / CARDS_DIR / emc_id
    blocked.mkdir(parents=True)
    (blocked / "card.k").write_bytes(b"*MAT_ELASTIC\n$ other\n")
    rep.register_btn.click()
    assert rep.message.text() == REGISTER_BUSY and not rep.register_btn.isEnabled()   # 배경 작업 중
    assert rep.wait_register() and rep.register_btn.isEnabled()
    msg = rep.message.text()
    assert "아무것도 등록하지 않았다" in msg and f"emc_예제_fit_{mmdd}(MID 2)" in msg and emc_id in msg, msg
    assert msg.count("\n") == 0 and rep.message.property("tone") == "danger"
    assert rep.registered == [] and seen_signal == [] and env.material_cards.rows == []
    assert not (lib_root / CARDS_DIR / die_id).exists() and not list(lib_root.rglob(".tmp-*"))
    (blocked / "card.k").unlink()
    # 확인 뒤 도중 쓰기 실패(I/O) → 등록된 첫 재료는 목록에 보이고(신호), 실패는 경고 한 줄
    files, real = lib._files, lib._files.write_json_atomic                       # noqa: SLF001

    def disk_full(rel, obj, kind):  # noqa: ANN001
        if emc_id in rel:
            raise OSError(28, "No space left on device")
        return real(rel, obj, kind)

    with monkeypatch.context() as mp:
        mp.setattr(files, "write_json_atomic", disk_full)
        assert rep.register_cards() and rep.wait_register()
    text = rep.message.text()                                                   # 오류 표시 = 쉬운 말 + 괄호 코드
    assert f"재료카드 일부만 등록했다: die_예제_fit_{mmdd} — " in text and text.endswith("(INTERNAL)"), text
    assert rep.message.property("tone") == "warning" and seen_signal == [1]
    assert [e.name for e in rep.registered] == [f"die_예제_fit_{mmdd}"]
    assert [e.name for e in env.material_cards.rows] == [f"die_예제_fit_{mmdd}"]
    rep.register_btn.click()
    assert rep.wait_register()
    msg = rep.message.text()
    assert msg.startswith("재료카드 라이브러리에 등록: ") and f"die_예제_fit_{mmdd}" in msg and f"emc_예제_fit_{mmdd}" in msg, msg
    assert "(원본 카드)" not in msg                       # 탄성 + 침식(emc)도 값 카드(단계 27 §3.2)
    assert "2. 모델 › PKG 재료카드 칸이나 4 › 가상검증 설계안에서 고를 수 있습니다" in msg
    assert rep.message.property("tone") == "success"
    # 1. 환경 목록(재시작 없이): 새 카드, 출처 = 최적화 승인 실행
    names = {e.name: e for e in env.material_cards.rows}
    assert set(names) == {f"die_예제_fit_{mmdd}", f"emc_예제_fit_{mmdd}"}
    win.open_card_library()                                                     # 탭을 보여도 그대로 보인다
    assert {e.name for e in env.material_cards.rows} == set(names)
    sources = {env.material_cards.table.item(r, 3).text() for r in range(env.material_cards.table.rowCount())}
    assert sources == {f"최적화 승인 {rid} (MID 1)", f"최적화 승인 {rid} (MID 2)"}
    # 2. 모델 › PKG 카드 고르기 창에도 있다
    seen: list[str] = []
    model.run_pick = lambda dlg: seen.extend(e.name for e in dlg.rows)
    model.pick_card("die")
    assert set(seen) == set(names)
    # 같은 내용은 한 항목
    win.tabs.setCurrentWidget(rep)
    rep.register_btn.click()
    assert rep.wait_register()
    assert rep.message.text() == msg and len(app.material_cards.list()) == 2
    # 물리 타당성: 지금 근거로 비물리면 꺼지고(툴팁 사유) 서비스도 거부한다(인라인 사유)
    app.approval_service.attach_plausibility(lambda _rid: Verdict(Grade.UNPHYSICAL))
    rep.refresh()
    assert not rep.register_btn.isEnabled() and rep.register_btn.toolTip() == REGISTER_UNPHYSICAL
    assert rep.register_cards() and rep.wait_register()
    assert rep.registered == [] and "물리 타당성" in rep.message.text()
    assert rep.message.property("tone") == "danger"
    app.approval_service.attach_plausibility(lambda _rid: None)
    # 반려 → 다시 발행하면 material.k가 지워져 꺼진다
    rep.refresh()
    rep.reject_btn.click()
    rep.publish_btn.click()
    assert not rep.register_btn.isEnabled() and rep.register_btn.toolTip() == REGISTER_NO_CARD
    assert rep.register_cards() and rep.wait_register()
    assert rep.registered == [] and "[물성 카드 내보내기]" in rep.message.text()


# ---------------------------------------------------------------- 8.2 [리포트 열기]

@pytest.fixture(scope="module")
def template(tmp_path_factory):
    return verify_template(tmp_path_factory.mktemp("verify_v2b_tpl"))


@pytest.fixture()
def env(template, tmp_path, monkeypatch):
    return copy_env(template, tmp_path, monkeypatch)


def test_open_report_button(make_window, env, pump, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    app = env.app()
    app.verify.save_study(VerifyStudy((VerifyVariant("base", "기본", A), VerifyVariant("v2", "PKG B", B)),
                                      ("b_front", "c_new")))
    win = make_window(app)
    rid = str(app.verify.submit(app.verify.load_study()))
    res = win.pages["verify_result"]
    rep = win.pages["report"]
    win.set_mode("verify")
    win.tabs.setCurrentWidget(rep)
    res.set_run(rid)
    assert res.open_btn.text() == OPEN_TEXT and not res.open_btn.isEnabled()      # 결과 전
    assert not res.open_report() and opened == []
    _run_worker(app).join(120)
    assert pump(lambda: app.run_service.status(rid).status in DONE, 30)
    res.refresh_runs()
    assert pump(lambda: res.rows() != [] and res.open_btn.isEnabled(), 10)
    _fits_1280x720(win, rep, res.open_btn, pump)
    res.open_btn.click()
    assert res.wait_report() and res.open_btn.isEnabled()
    report = env.root / "runs" / rid / "verify" / "report.html"
    assert opened == [str(report)] and report.is_file()
    assert res.message.text() == f"리포트를 열었습니다: runs/{rid}/verify/report.html"
    assert res.message.toolTip() == str(report)
    html = report.read_text(encoding="utf-8")
    assert "PKG B" in html and "b_front" in html and "제외한 칸" in html
    # 오류는 아래 한 줄(창 없음), 브라우저를 열지 않는다
    monkeypatch.setattr(app.verify, "report", lambda _rid: (_ for _ in ()).throw(RuntimeError("렌더 실패")))
    assert res.open_report() and res.wait_report()
    assert opened == [str(report)] and "렌더 실패" in res.message.text()
    assert res.message.property("tone") == "danger"
