"""MatNexus 흉내 서버(단계 31 시험): 플러그인용 API의 답 모양과 LS-DYNA 덱의 배치만 따라 한 합성 자료.

값·이름·번호는 모두 지어낸 것이다. `serve()`는 127.0.0.1에 띄우고 받은 요청을 `requests`에 남긴다.
"""
from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

TOKEN = "test-token-0001"
CARD_A = "00000000-0000-0000-0000-00000000000a"      # 탄성·탄소성·속도 의존이 다 나오는 재료의 카드
CARD_B = "00000000-0000-0000-0000-00000000000b"      # 초안 탄성 카드
UNITS_LINE = "$ Consistent units: tonne, mm, s, MPa"


def header(label: str, code: str, uid: str, status: str = "확정", units: str = UNITS_LINE, *extra: str) -> list[str]:
    return ["*KEYWORD", "$ MatNexus 물성 카드", f"$ 재료 {label}", f"$ 카드 {code} · {uid} ({status})", "$ 탄성계수: 시험", units,
            "$   (LS-DYNA declares no units - every material in this deck must match.)", *extra]


def row(*cells: object) -> str:
    return "".join(f"{c:>10}" for c in cells)


def curve(cid: int, points: tuple[tuple[float, float], ...]) -> list[str]:
    return ["*DEFINE_CURVE", "$     lcid      sidr       sfa       sfo      offa      offo    dattyp     lcint",
            row(cid) + " " * 60 + row(100), "$                 a1                  o1",
            *(f"{x:20.12E}{y:20.9E}" for x, y in points)]


SOFT = ((0.0, 50.0), (0.05, 70.0), (0.1, 90.0))
HARD = ((0.0, 60.0), (0.05, 84.0), (0.1, 108.0))


def elastic(label: str, code: str, uid: str, mid: int, e: float, status: str = "확정", *extra: str,
            units: str = UNITS_LINE) -> str:
    return "\n".join([*header(label, code, uid, status, units, *extra), "*MAT_ELASTIC", "$      mid        ro         e        pr",
                      row(mid, "2.0E-9", e, 0.3), "*END", ""])


def rate_table(label: str, code: str, uid: str, mid: int) -> str:
    zeros = row(*[0] * 8)
    return "\n".join([
        *header(label, code, uid, "확정", UNITS_LINE, "$ Strain rate dependent: 2 rates (0.001 ~ 1 per time unit), tabulated, VP=1."),
        "*MAT_PIECEWISE_LINEAR_PLASTICITY_LOG_INTERPOLATION",
        "$      mid        ro         e        pr      sigy      etan      fail      tdel",
        row(mid, "2.0E-9", 20000.0, 0.3, 50.0), "$        c         p      lcss      lcsr        vp",
        row("", "", mid, "", 1.0), zeros, zeros, "*DEFINE_TABLE", "$     tbid       sfa      offa", row(mid),
        f"{1e-3:20.12E}", f"{1.0:20.12E}", *curve(mid * 100 + 1, SOFT), *curve(mid * 100 + 2, HARD), "*END", ""])


@dataclass
class Card:
    """`/fitting/cards/<id>/export` 답 하나."""
    text: str
    filename: str = "CARD_mm_n_tonne.k"
    status: int = 200


def fmt(key: str, label: str, level: str, card: str | None = None, code: str = "", status: str = "published",
        missing: tuple[str, ...] = (), extension: str = "k") -> dict:
    return {"key": key, "label": label, "extension": extension, "level": level, "ready": card is not None, "card_id": card,
            "card_code": code or None, "card_status": status if card else None,
            "missing": [{"label": m, "tests": ["인장시험"], "has_data": False} for m in missing]}


def solver(*formats: dict, key: str = "dyna", wanted: str | None = None) -> dict:
    return {"key": key, "label": "LS-DYNA", "state": "ready", "formats": list(formats), "wanted": wanted}


def material(uid: str, code: str, name: str, **purposes: list[dict]) -> dict:
    return {"material_id": uid, "material_code": code, "material_name": name, "catalog_material_id": None,
            "catalog_material_name": None, "chosen": None,
            "purposes": [{"key": k, "state": "ready", "solvers": s} for k, s in purposes.items()]}


ELASTIC, PLASTIC, RATE = "LS-DYNA (선형)", "LS-DYNA (탄소성)", "LS-DYNA (속도 의존)"
PURPOSES = [
    {"key": "static", "label": "구조 강도", "hint": "", "models": "", "basic_note": "소성 없이 탄성만", "unsupported": [],
     "solvers": [{"key": "dyna", "label": "LS-DYNA"}]},
    {"key": "drop", "label": "낙하 · 충격", "hint": "", "models": "", "basic_note": "변형률 속도 영향 없음", "unsupported": [],
     "solvers": [{"key": "dyna", "label": "LS-DYNA"}]},
    {"key": "forming", "label": "성형 · 사출", "hint": "", "models": "", "basic_note": "이방성 없음", "unsupported": [],
     "solvers": [{"key": "dyna", "label": "LS-DYNA"}]},
]


def _default_materials() -> dict[str, dict]:
    return {
        "m-1": material(
            "m-1", "M-000101", "시험용 폴리머 A",
            static=[solver(fmt("dyna_elastic", ELASTIC, "basic", CARD_A, "C-000011")),
                    solver(fmt("abaqus", "Abaqus", "full", CARD_A, "C-000011", extension="inp"), key="abaqus")],
            drop=[solver(fmt("dyna_rate", RATE, "full", CARD_A, "C-000011"))]),
        "m-2": material(
            "m-2", "M-000102", "시험용 유리 B",
            static=[solver(fmt("dyna_elastic", ELASTIC, "basic", CARD_B, "C-000012", "draft"))],
            drop=[solver(fmt("dyna_rate", RATE, "full", missing=("속도별 경화 곡선",)), wanted="dyna_rate")]),
        "m-3": material(
            "m-3", "M-000103", "시험용 접착제 C",
            static=[solver(fmt("dyna", PLASTIC, "full", missing=("경화 곡선", "밀도")), wanted="dyna")],
            drop=[solver(fmt("dyna_rate", RATE, "full", missing=("밀도",)), wanted="dyna_rate")],
            forming=[solver(fmt("dyna_hill", "LS-DYNA (판재 이방성)", "full", missing=("이방성",)), wanted="dyna_hill")]),
    }


def _default_cards() -> dict[tuple[str, str], Card]:
    return {
        (CARD_A, "dyna_elastic"): Card(elastic("시험용 폴리머 A · tension · MD", "C-000011", CARD_A, 1100011, 20000.0)),
        (CARD_A, "dyna_rate"): Card(rate_table("시험용 폴리머 A · tension · MD", "C-000011", CARD_A, 1100011),
                                    "CARD_rate_mm_n_tonne.k"),
        (CARD_B, "dyna_elastic"): Card(elastic("시험용 유리 B", "C-000012", CARD_B, 1100012, 70000.0, "초안")),
    }


@dataclass
class MatNexusSite:
    """흉내 서버의 자료와 받은 요청."""
    url: str = ""
    materials: dict[str, dict] = field(default_factory=_default_materials)
    cards: dict[tuple[str, str], Card] = field(default_factory=_default_cards)
    total: int | None = None                          # 재료 수(None = 찾은 수 그대로)
    requests: list[tuple[str, str, dict, object]] = field(default_factory=list)      # (방식, 경로, 질의, 본문)
    cut: int = 0                                      # 답 본문의 끝에서 이만큼을 보내지 않고 끊는다
    override: dict[str, tuple[int, bytes, dict]] = field(default_factory=dict)       # 경로 → 정해 둔 답

    def paths(self) -> list[str]:
        return [p for _m, p, _q, _b in self.requests]


def _error(status: int, message: str) -> tuple[int, bytes, dict]:
    return status, json.dumps({"error": {"code": "MNX-TEST", "message": message}}).encode("utf-8"), {}


def _answer(site: MatNexusSite, path: str, query: dict, body: object) -> tuple[int, bytes, dict]:
    if path in site.override:
        return site.override[path]
    if path == "/api/materials":
        words = [query[k] for k in ("q", "use") if k in query]
        found = [] if "use" in query else [
            {"id": uid, "code": m["material_code"], "name": m["material_name"]} for uid, m in site.materials.items()
            if all(w in m["material_name"] for w in words)]
        found, total = found[:int(query["limit"])], len(found)
        return 200, json.dumps({"items": found, "total": site.total or total, "limit": 50, "offset": 0}).encode(), {}
    if path == "/api/fitting/purposes":
        return 200, json.dumps(PURPOSES).encode("utf-8"), {}
    if path == "/api/fitting/purpose-readiness":
        return 200, json.dumps([site.materials[i] for i in body["material_ids"]]).encode("utf-8"), {}  # type: ignore[index]
    parts = path.split("/")
    if len(parts) == 6 and parts[2:4] == ["fitting", "cards"] and parts[5] == "export":
        card = site.cards.get((unquote(parts[4]), query["format"]))
        if card is None:
            return _error(404, "카드를 찾을 수 없습니다")
        if card.status != 200:
            return _error(card.status, card.text)
        disposition = {"Content-Disposition": f'attachment; filename="{card.filename}"'} if card.filename else {}
        return 200, card.text.encode("utf-8"), disposition
    return 404, b'{"detail":"Not Found"}', {}


@contextmanager
def serve(site: MatNexusSite | None = None) -> Iterator[MatNexusSite]:
    site = site or MatNexusSite()

    class Handler(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            url = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size)) if size else None
            site.requests.append((self.command, url.path, query, body))
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                status, data, extra = _error(401, "인증이 필요합니다")
            else:
                status, data, extra = _answer(site, url.path, query, body)
            self.send_response(status)
            for k, v in extra.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[:len(data) - site.cut])

        do_GET = do_POST = _reply

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    site.url = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield site
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
