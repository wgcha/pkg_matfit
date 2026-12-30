"""단계 31(계약 stage31-matnexus.md §5): MatNexus 흉내 서버에서 찾기 → 받기 → 재료카드 라이브러리 등록. 합성 값만."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from ap_pkg_matfit.application.matnexus_import import MatNexusImport, normalize_server
from ap_pkg_matfit.application.ports import MatNexusAccount
from ap_pkg_matfit.bootstrap import build_app
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.material_cards import raw_curve_id
from ap_pkg_matfit.infrastructure.material_sources.matnexus_http import (
    MatNexusAccountFile, UrllibMatNexusTransport, default_account_path,
)
from ap_pkg_matfit.infrastructure.solvers.lsdyna.raw_cards import raw_card_lines
from tests.fixtures.make_project import make_project
from tests.fixtures.matnexus_server import CARD_A, CARD_B, TOKEN, UNITS_LINE, Card, MatNexusSite, elastic, serve


@pytest.fixture(autouse=True)
def _direct(monkeypatch):
    """개발 환경의 프록시를 거치지 않고 127.0.0.1에 바로 붙는다."""
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")


@pytest.fixture
def site():
    with serve() as s:
        yield s


@pytest.fixture
def app(tmp_path):
    return make_project(tmp_path).app()


@pytest.fixture
def service(app, site) -> MatNexusImport:
    _connect(app.matnexus_cards, site.url, TOKEN)
    site.requests.clear()
    return app.matnexus_cards


def _connect(service: MatNexusImport, server: str, token: str) -> None:
    service.save(service.check(server, token))


def _row(service, code: str, key: str):
    return next(r for r in service.search("").rows if (r.card_code, r.format_key) == (code, key))


def _refusal(call) -> MatfitError:
    with pytest.raises(MatfitError) as e:
        call()
    assert TOKEN not in str(e.value)
    return e.value


# ---------------------------------------------------------------- 연결

@pytest.mark.parametrize("text,server", [
    ("http://matnexus.example:8000", "http://matnexus.example:8000"),
    (" HTTPS://MatNexus.Example/?x=1#y ", "https://matnexus.example"),
    ("http://matnexus.example/api/", "http://matnexus.example"),
    ("http://api", "http://api"),                                   # 호스트 이름이 api
    ("http://portal.example/Matnexus/api", "http://portal.example/Matnexus"),      # 프록시 하위 경로는 둔다
    ("http://127.0.0.1:8000/", "http://127.0.0.1:8000"),
    ("http://[::1]:8000/", "http://[::1]:8000"),
])
def test_server_address_drops_only_the_api_end(text, server):
    assert normalize_server(text) == server


@pytest.mark.parametrize("text", ["", "matnexus.example", "ftp://matnexus.example", "file:///etc/passwd", "http://",
                                  "http://user:pw@matnexus.example", "http://matnexus.example:port", "http://a b"])
def test_bad_server_address_is_refused(text):
    assert _refusal(lambda: normalize_server(text)).code == ErrorCode.INVALID_INPUT


def test_connect_saves_only_what_the_server_accepted(app, site):
    svc = app.matnexus_cards
    assert not svc.account().ready
    assert _refusal(lambda: svc.search("")).code == ErrorCode.INVALID_STATE            # 연결 설정 전
    assert "토큰을 받지 않았습니다" in _refusal(lambda: svc.check(site.url, "wrong-token")).message
    assert "한 줄" in _refusal(lambda: svc.check(site.url, "두 줄\ntoken")).message
    assert "연결하지 못했습니다" in _refusal(lambda: svc.check("http://127.0.0.1:1", TOKEN)).message
    account = svc.check(site.url + "/me", f" {TOKEN}\n")
    assert not default_account_path().exists()                       # 확인만으로는 저장하지 않는다
    svc.save(account)
    assert svc.account() == MatNexusAccount(site.url, TOKEN)
    assert default_account_path().read_bytes() == f"server={site.url}\ntoken={TOKEN}\n".encode()       # 플러그인과 정한 글 그대로


def test_page_address_falls_back_to_the_server(app, site):
    """화면 주소를 붙여 넣어도 연결된다. 토큰이 틀린 것은 경로를 뺀 주소에서 알려 준다."""
    svc = app.matnexus_cards
    assert svc.check(site.url + "/easy/abaqus?x=1", TOKEN).server == site.url
    assert site.paths() == ["/easy/abaqus/api/materials", "/api/materials"]
    svc.save(svc.check(site.url, TOKEN))
    assert svc.check(site.url + "/easy/abaqus", "") == MatNexusAccount(site.url, TOKEN)
    site.override = {"/easy/api/materials": (200, b"<html></html>", {}), "/api/materials": (401, b"", {})}
    assert "토큰을 받지 않았습니다" in _refusal(lambda: svc.check(site.url + "/easy", TOKEN)).message


def test_server_under_a_proxy_path(app, site):
    svc = app.matnexus_cards
    site.override = {"/sub/api/materials": (200, b'{"items": [], "total": 0}', {}), "/api/materials": (404, b"", {})}
    svc.save(svc.check(site.url + "/sub/api/", TOKEN))
    assert svc.account().server == site.url + "/sub" and svc.search("").rows == ()


def test_saved_token_is_not_sent_to_another_server(service, site):
    _connect(service, site.url, "")                                    # 같은 서버: 저장된 토큰을 그대로 쓴다
    with serve() as other:
        assert "토큰을 확인하세요" in _refusal(lambda: service.check(other.url, "")).message
        assert other.requests == []
    assert service.account().server == site.url


def test_token_stays_out_of_repr_projects_and_library(service, app, tmp_path):
    assert TOKEN not in repr(service.account())
    service.register(service.fetch(_row(service, "C-000011", "dyna_elastic")))
    hits = [p for p in tmp_path.rglob("*") if p.is_file() and TOKEN.encode() in p.read_bytes()]
    assert hits == [default_account_path()] == [Path(os.environ["APPDATA"]) / "MatNexus" / "common.conf"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX 권한")
def test_account_file_is_private(service):
    assert os.stat(default_account_path()).st_mode & 0o077 == 0


def test_failed_save_leaves_no_token_file(service, monkeypatch):
    before = default_account_path().read_bytes()

    def busy(_src, _dst):
        raise PermissionError("잡혀 있음")

    monkeypatch.setattr("os.replace", busy)
    assert "저장하지 못했습니다" in _refusal(lambda: service.save(MatNexusAccount("http://a", TOKEN))).message
    folder = default_account_path().parent
    assert default_account_path().read_bytes() == before and [p.name for p in folder.iterdir()] == ["common.conf"]


def test_damaged_account_file_means_not_connected(tmp_path):
    p = tmp_path / "common.conf"
    for data in (b"", b"server=http://a\n", b"server=\ntoken=t\n", b"server=http://a\ntoken=\n", b"\xff\xfe"):
        p.write_bytes(data)
        assert MatNexusAccountFile(p).load() == MatNexusAccount()           # 하나라도 비면 둘 다 쓰지 않는다


def test_account_written_by_another_program_is_used(app, site):
    """HyperMesh·Ansys·Abaqus 플러그인이 넣은 공통 파일을 그대로 쓴다. 파일이 바뀌면 다음 호출부터 새 값이다."""
    svc = app.matnexus_cards
    p = default_account_path()
    p.parent.mkdir(parents=True)
    p.write_bytes(f"\ufeff server = {site.url}/ \r\n# 메모=1\r\nunits=mm\r\ntoken={TOKEN}\r\n".encode())
    assert svc.account() == MatNexusAccount(site.url, TOKEN) and svc.search("").rows
    p.write_bytes(f"server={site.url}\ntoken=revoked\n".encode())
    assert "토큰을 받지 않았습니다" in _refusal(lambda: svc.search("")).message
    p.write_bytes(f"server={site.url}\ntoken={TOKEN}\n".encode())
    assert svc.search("").rows
    p.write_bytes(f"server=ftp://a\ntoken={TOKEN}\n".encode())
    assert _refusal(lambda: svc.search("")).code == ErrorCode.INVALID_STATE


def test_account_file_without_appdata(monkeypatch, tmp_path):
    monkeypatch.delenv("APPDATA")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert default_account_path() == tmp_path / ".config" / "MatNexus" / "common.conf"


# ---------------------------------------------------------------- 찾기

def test_search_lists_ready_dyna_cards_first(service, site):
    result = service.search("")
    assert [(r.card_code, r.format_key, r.status) for r in result.rows] == [
        ("C-000011", "dyna_rate", "published"), ("C-000011", "dyna_elastic", "published"),
        ("C-000012", "dyna_elastic", "draft"), ("", "", "")]
    rate, plain, draft, none = result.rows
    assert rate.purposes == ("낙하 · 충격",) and rate.basic == ()
    assert plain.purposes == () and plain.basic == (("구조 강도", "소성 없이 탄성만"),)
    assert draft.draft and not rate.draft and not none.ready
    assert none.missing == ("경화 곡선", "밀도") and none.material_code == "M-000103"
    assert not result.more
    assert [(m, p) for m, p, _q, _b in site.requests] == [
        ("GET", "/api/materials"), ("GET", "/api/fitting/purposes"), ("POST", "/api/fitting/purpose-readiness")]


def test_search_word_asks_name_and_use(service, site):
    assert {r.material_code for r in service.search(" 유리 B ").rows} == {"M-000102"}
    assert [q for _m, p, q, _b in site.requests if p == "/api/materials"] == [
        {"limit": "50", "q": "유리 B"}, {"limit": "50", "use": "유리 B"}]
    site.requests.clear()
    assert service.search("없는 재료").rows == ()
    assert site.paths() == ["/api/materials"] * 2                      # 찾은 것이 없으면 더 묻지 않는다


def test_search_says_when_there_are_more(service, site):
    site.total = 120
    assert service.search("").more


# ---------------------------------------------------------------- 받기·등록

@pytest.mark.parametrize("key,kind,curves", [("dyna_elastic", "value", 0), ("dyna_rate", "raw", 3)])
def test_registered_card_is_the_exported_deck(service, app, site, key, kind, curves):
    card = service.fetch(_row(service, "C-000011", key))
    assert card.problem == "" and card.existing is None and card.default_name == "시험용 폴리머 A_C-000011"
    assert site.requests[-1][2] == {"format": key, "units": "mm_n_tonne"}
    entry = service.register(card, "PMMA 대신 쓰는 이름")
    sent = site.cards[(CARD_A, key)].text
    kept = app.material_cards.card_text(entry.card_id)
    body = sent[sent.index("*MAT_"):sent.index("*END")]
    assert kept == "\n".join(ln.rstrip() for ln in body.split("\n"))      # 재료 키워드부터 끝까지 그대로(줄 끝 빈칸만 뺌)
    assert (entry.name, entry.kind, len(entry.curves)) == ("PMMA 대신 쓰는 이름", kind, curves)
    o = entry.origin
    assert (o.system, o.card_code, o.card_uid, o.status, o.format_key) == ("matnexus", "C-000011", CARD_A, "published", key)
    assert (o.material_code, o.material_name) == ("M-000101", "시험용 폴리머 A")
    assert "탄성계수: 시험" in o.header and entry.source_file == "MatNexus C-000011"
    stored = app.material_cards.get(entry.card_id)
    assert stored == entry and site.url not in json.dumps(stored.as_json())
    again = service.fetch(card.row)
    assert again.registered and again.existing == entry


def test_deck_gets_the_same_numbers(service, app, site):
    """덱에 넣을 때 MID·곡선 ID 칸만 바뀌고 나머지 줄은 MatNexus가 낸 것과 같다."""
    entry = service.register(service.fetch(_row(service, "C-000011", "dyna_rate")))
    lines = raw_card_lines(entry.raw_card("emc", app.material_cards.card_text(entry.card_id)), 12, "emc")
    ids = {str(old): str(raw_curve_id(12, j)) for j, old in enumerate(entry.curves, 1)}
    sent = [ln.rstrip() for ln in site.cards[(CARD_A, "dyna_rate")].text.split("\n")]
    sent = sent[next(i for i, ln in enumerate(sent) if ln.startswith("*MAT_")):sent.index("*END")]
    changed = [(a, b) for a, b in zip(sent, lines[1:], strict=True) if a != b]
    assert [(a.split()[0], b.split()[0]) for a, b in changed] == [
        ("1100011", "12"), ("1100011", ids["1100011"]), ("1100011", ids["1100011"]),
        ("110001101", ids["110001101"]), ("110001102", ids["110001102"])]
    assert all(a.split()[1:] == b.split()[1:] for a, b in changed)


def test_register_again_keeps_name_and_refreshes_origin(service, app, site):
    row = _row(service, "C-000012", "dyna_elastic")
    first = service.fetch(row)
    assert any("초안" in w for w in first.warnings) and any("소성 없이" in w for w in first.warnings)
    entry = service.register(first)
    app.material_cards.set_name(entry.card_id, "내 이름")
    app.material_cards.set_notes(entry.card_id, "내 메모")
    fmt = site.materials["m-2"]["purposes"][0]["solvers"][0]["formats"][0]
    fmt["card_status"] = "published"                                     # MatNexus에서 확정됨: 값은 그대로
    site.cards[(CARD_B, "dyna_elastic")].text = site.cards[(CARD_B, "dyna_elastic")].text.replace("(초안)", "(확정)")
    second = service.fetch(_row(service, "C-000012", "dyna_elastic"))
    assert second.existing is not None and not second.registered
    kept = service.register(second, "무시할 이름")
    assert (kept.card_id, kept.name, kept.notes, kept.origin.status) == (entry.card_id, "내 이름", "내 메모", "published")
    app.material_cards.hide(kept.card_id)
    third = service.fetch(second.row)
    assert third.existing.hidden and not third.registered
    assert not service.register(third).hidden


def test_damaged_library_card_can_be_registered_again(service, app, site):
    """라이브러리 파일이 없어지거나 판정 값이 바뀐 카드는 '이미 등록됨'으로 막지 않고 다시 써서 고친다."""
    row = _row(service, "C-000011", "dyna_elastic")
    entry = service.register(service.fetch(row))
    folder = app.material_cards._files.root / "materials" / entry.card_id
    text = (folder / "card.k").read_bytes()
    meta = (folder / "card.json").read_text(encoding="utf-8")

    def broken_then_fixed() -> None:
        card = service.fetch(row)
        assert card.problem == "" and not card.registered and card.damaged
        assert service.register(card).card_id == entry.card_id
        assert app.material_cards.card_files(entry.card_id)[0].origin == entry.origin
        assert (folder / "card.k").read_bytes() == text and service.fetch(row).registered

    (folder / "card.k").unlink()
    broken_then_fixed()
    changed = json.loads(meta)
    changed["values"] = {k: v * 2 for k, v in changed["values"].items()}
    (folder / "card.json").write_text(json.dumps(changed), encoding="utf-8")
    broken_then_fixed()
    (folder / "card.json").write_text("{", encoding="utf-8")
    broken_then_fixed()


def test_file_import_of_same_card_keeps_origin(service, app, site, tmp_path):
    entry = service.register(service.fetch(_row(service, "C-000011", "dyna_elastic")))
    f = tmp_path / "downloaded.k"
    f.write_text(site.cards[(CARD_A, "dyna_elastic")].text, encoding="utf-8")
    assert app.material_cards.commit(f) == (entry,)
    assert app.material_cards.set_notes(entry.card_id, "x").origin == entry.origin


def test_card_applies_to_project_and_reopens(service, app):
    """받은 카드가 .k로 가져온 카드처럼 PKG 재료에 적용된다."""
    entry = service.register(service.fetch(_row(service, "C-000011", "dyna_elastic")))
    projects = app.project_service
    material = sorted({k.partition(".")[0] for k in projects.load().baseline.as_dict()})[0]
    projects.apply_material_card(material, entry.card_id)
    values = projects.load().baseline.as_dict()
    assert values[f"{material}.static_e"] == 20000.0
    assert build_app(app.project_root).project_service.load().material_cards[0].card_id == entry.card_id


def _deck(**kw) -> str:
    return elastic("시험용 폴리머 A", "C-000011", CARD_A, 1100011, 20000.0, **kw)


@pytest.mark.parametrize("card,says", [
    (Card(_deck(), "CARD_si.k"), "다른 단위계"),                                       # 형식이 단위계를 정해 둠
    (Card(_deck(units="$ 단위 줄 없음"), ""), "단위계를 확인할 수 없습니다"),
    (Card(_deck().replace("*END", "*MAT_ADD_FATIGUE\n   1100011\n*END")), "묶지 않음"),
    (Card(_deck().replace("*END", "*SECTION_SOLID\n         1         1\n*END")), "*SECTION_SOLID"),
    (Card(_deck().replace("*END", "*MAT_ELASTIC\n   1100012    2.0E-9   10000.0       0.3\n*END")), "재료가 2개"),
    (Card(_deck().replace("*MAT_ELASTIC", "*MAT_THERMAL_ISOTROPIC")), "열해석 재료"),
    (Card("*KEYWORD\n$ 빈 카드\n*END\n"), "재료(*MAT)가 없습니다"),
    (Card(""), "비었거나"),
    (Card(_deck().replace("*END\n", "")), "끝 표시(*END)"),
    (Card(_deck(units="$ Consistent units: kg, m, s, Pa")), "단위계가 다릅니다"),            # 파일 이름과 덱이 어긋남
])
def test_cards_that_would_differ_are_not_registered(service, app, site, card, says):
    site.cards[(CARD_A, "dyna_elastic")] = card
    got = service.fetch(_row(service, "C-000011", "dyna_elastic"))
    assert says in got.problem
    assert _refusal(lambda: service.register(got)).code == ErrorCode.INVALID_INPUT
    assert app.material_cards.list(include_hidden=True) == ()


def test_units_from_header_when_file_name_is_missing(service, site):
    site.cards[(CARD_A, "dyna_elastic")].filename = ""
    assert service.fetch(_row(service, "C-000011", "dyna_elastic")).problem == ""


def test_unconverted_values_are_warned(service, site):
    site.cards[(CARD_A, "dyna_elastic")].text = _deck(units=UNITS_LINE + "\n$ 단위가 선언돼 있지 않아 SI 로 남긴 값: 감쇠")
    row = _row(service, "C-000011", "dyna_elastic")
    assert any("감쇠" in w for w in service.fetch(row).warnings)
    long = "\n".join(["$ 실측 아님"] * 80 + ["$ 단위가 선언돼 있지 않아 SI 로 남긴 값: 감쇠"])       # 머리 글이 길어도 놓치지 않는다
    site.cards[(CARD_A, "dyna_elastic")].text = _deck(units=UNITS_LINE + "\n" + long)
    card = service.fetch(row)
    assert any("감쇠" in w for w in card.warnings) and len(card.origin.header) == 60


@pytest.mark.parametrize("path", ["/materials", "/fitting/cards/x/export"])
def test_answer_cut_short_is_refused(service, site, path):
    row = _row(service, "C-000011", "dyna_rate")
    site.cut = 46                                                    # 마지막 곡선 점과 *END가 빠질 만큼
    assert "중간에 끊겼습니다" in _refusal(lambda: service.search("") if path == "/materials" else service.fetch(row)).message


def test_endless_answer_times_out(site):
    """조금씩 계속 오는 답도 전체 시간이 지나면 그만둔다(한 번 읽을 때의 시간 제한에는 걸리지 않는다)."""
    http = UrllibMatNexusTransport(total=0.0)
    assert "시간 초과" in _refusal(lambda: http.send(MatNexusAccount(site.url, TOKEN), "/materials", {"limit": "1"})).message


# ---------------------------------------------------------------- 서버가 거절할 때

@pytest.mark.parametrize("path,answer,says", [
    ("/api/materials", (200, b"<html>login</html>", {}), "답을 읽을 수 없습니다"),
    ("/api/materials", (200, b'{"rows": []}', {}), "답을 읽을 수 없습니다"),
    ("/api/materials", (302, b"", {"Location": "https://other.example/login?next=x"}), "https://other.example(으)로"),
    ("/api/materials", (302, b"", {"Location": "/login"}), "다른 화면으로"),
    ("/api/materials", (200, b'{"items": [], "total": Infinity}', {}), "답을 읽을 수 없습니다"),
    ("/api/materials", (200, b"[" * 100_000, {}), "답을 읽을 수 없습니다"),
    ("/api/materials", (403, b'{"error":{"message":null}}', {}), "HTTP 403"),
    ("/api/materials", (500, b"oops", {}), "HTTP 500"),
    ("/api/fitting/purpose-readiness", (404, b'{"detail":"Not Found"}', {}), "필요한 기능이 없습니다"),
    ("/api/fitting/purpose-readiness", (403, '{"error":{"message":"볼 권한이\\n없습니다"}}'.encode(), {}), "볼 권한이 없습니다"),
])
def test_refusals_say_what_to_do(service, site, path, answer, says):
    site.override[path] = answer
    assert says in _refusal(lambda: service.search("")).message


def test_export_refusal_shows_server_reason(service, site):
    row = _row(service, "C-000011", "dyna_elastic")
    site.cards[(CARD_A, "dyna_elastic")] = Card("푸아송비가 없습니다", status=422)
    assert _refusal(lambda: service.fetch(row)).message == "MatNexus가 거절했습니다: 푸아송비가 없습니다"


def test_redirect_does_not_carry_the_token_elsewhere(service, site):
    with serve() as other:
        site.override["/api/materials"] = (307, b"", {"Location": f"{other.url}/api/materials"})
        _refusal(lambda: service.search(""))
        assert other.requests == []


def test_too_large_answer_is_refused(site):
    site.override["/api/materials"] = (200, b"x" * 2048, {})
    http = UrllibMatNexusTransport(max_bytes=1024)
    assert "너무 큽니다" in _refusal(lambda: http.send(MatNexusAccount(site.url, TOKEN), "/materials")).message


def test_site_defaults_are_independent():
    a, b = MatNexusSite(), MatNexusSite()
    a.materials.clear()
    assert b.materials
