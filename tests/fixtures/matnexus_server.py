"""MatNexus 흉내 서버(단계 31·32 시험): 플러그인용 API와 시험 조회 API의 답 모양, LS-DYNA 덱의 배치만 따라 한 합성 자료.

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


# ---------------------------------------------------------------- 시험(단계 32)

def _channel(key: str, label: str, dimension: str, unit: str) -> dict:
    return {"key": key, "label": label, "dimension": dimension, "si_unit": unit, "is_required": False, "sort_order": 0}


FORCE = _channel("force", "하중", "force", "N")
STROKE = _channel("displacement", "크로스헤드 변위", "length", "m")
DEFLECTION = _channel("deflection", "처짐(처짐계)", "length", "m")
TIME = _channel("time", "시간", "time", "s")
SPEED = {**_channel("test_speed", "시험 속도", "velocity", "m/s"), "value_type": "number", "choices": None}
TEMPERATURE = {**_channel("temperature", "시험 온도", "temperature", "K"), "value_type": "number", "choices": None}
GROUP = {"key": "testing_group", "label": "시험 그룹", "dimension": None, "si_unit": None, "value_type": "text", "choices": None}


def test_type(key: str, label: str, *channels: dict, runs: int = 1, active: bool = True) -> dict:
    return {"key": key, "label": label, "run_count": runs, "is_active": active, "channels": list(channels),
            "conditions": [TEMPERATURE, SPEED, GROUP]}


test_type.__test__ = False                            # pytest 수집 대상 아님


def _default_types() -> list[dict]:
    return [test_type("tensile", "인장시험", _channel("stress", "응력", "stress", "Pa"), _channel("strain", "변형률", "strain", "1")),
            test_type("flexural", "굽힘시험", FORCE, STROKE, DEFLECTION, TIME),
            test_type("compression", "압축시험", FORCE, STROKE, runs=0),
            test_type("drop_small", "소형 낙하", FORCE, TIME, active=False)]


@dataclass
class Run:
    """시험 하나. `curves` = (키, 종류, 채널 → SI 값). 처음 것이 목록의 `channels`·`row_count`에 보인다(`site.run_curves`면 모든
    곡선이 `curves`에도)."""
    code: str
    kind: str
    curves: list[tuple[str, str, dict[str, list[float | None]]]]
    material: str = "시험용 EMC A"
    conditions: dict = field(default_factory=lambda: {"temperature": 298.15, "test_speed": 1e-4})
    extra: dict = field(default_factory=dict)         # 목록·상세의 칸을 덮어쓴다(`hold_reason`, `curve_origin` 등)

    def curve_rows(self) -> list[dict]:
        return [{"key": key, "label": None, "kind": kind, "row_count": len(next(iter(ch.values()))), "channels": list(ch)}
                for key, kind, ch in self.curves]

    def row(self, types: list[dict]) -> dict:
        first = self.curves[0][2] if self.curves else {}
        name = f"{self.material}__S1__P{self.code[-1]}"
        return {"id": f"run-{self.code}", "code": self.code, "record_name": f"{name}__{self.kind}_1", "material_name": self.material,
                "specimen_name": name, "specimen_standard": "ISO 178 (플라스틱 3점 굽힘)", "test_type_key": self.kind,
                "test_type_label": next(t["label"] for t in types if t["key"] == self.kind), "conditions": self.conditions,
                "tested_at": "2026-12-01T09:00:00+09:00", "hold_reason": None, "curve_origin": "measured", "curve_origin_label": "실측",
                "channels": list(first), "row_count": len(next(iter(first.values()), [])), **self.extra}


def bending(scale: float = 1.0, n: int = 41, deflection: bool = False) -> dict[str, list[float | None]]:
    """하중–변위 직선에 끝에서 떨어지는 점 둘(SI)."""
    x = [5e-5 * i for i in range(n)]
    y = [scale * 2.0e4 * v for v in x]
    y[-2:] = [y[-3] * 0.2, 0.0]
    more = {"deflection": [0.9 * v for v in x]} if deflection else {}
    return {"force": y, "displacement": x, **more, "time": [v / 1e-4 for v in x]}


def _default_runs() -> list[Run]:
    pulse = [0.0, 0.0, 20.0, 60.0, 80.0, 60.0, 20.0, 0.0, 0.0]
    return [Run("T-000201", "flexural", [("raw", "measured", bending())]),
            Run("T-000202", "flexural", [("raw", "measured", bending(1.1))]),
            Run("T-000203", "flexural", [("raw", "measured", bending(1.2, deflection=True))], "시험용 EMC B"),
            Run("T-000204", "flexural", [("raw", "measured", bending())], extra={"hold_reason": "지그 어긋남"}),
            Run("T-000205", "tensile", [("raw", "measured", {"stress": [0.0, 1e6, 2e6], "strain": [0.0, 0.01, 0.02]})]),
            Run("T-000206", "drop_small", [("raw", "measured", {"force": pulse, "time": [2e-5 * i for i in range(9)]})]),
            Run("T-000207", "flexural", [])]


@dataclass
class MatNexusSite:
    """흉내 서버의 자료와 받은 요청."""
    url: str = ""
    materials: dict[str, dict] = field(default_factory=_default_materials)
    cards: dict[tuple[str, str], Card] = field(default_factory=_default_cards)
    types: list[dict] = field(default_factory=_default_types)
    runs: list[Run] = field(default_factory=_default_runs)
    points_cap: int = 5000                            # `/curve`의 max_points 상한(넘게 물으면 422)
    run_curves: bool = False                          # 시험 목록에도 `curves`를 준다(MatNexus 1.361.0부터)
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
    if path == "/api/test-types":
        return 200, json.dumps([t for t in site.types if t["is_active"] or query.get("include_inactive")]).encode(), {}
    if path == "/api/test-runs":
        found = [{**r.row(site.types), **({"curves": r.curve_rows()} if site.run_curves else {})}
                 for r in site.runs if r.kind == query.get("test_type_key", r.kind)]
        found = [r for r in found if all(w in f"{r['record_name']} {r['code']}" for w in query.get("q", "").split())]
        page = found[:int(query["limit"])]
        return 200, json.dumps({"items": page, "total": site.total or len(found), "limit": 200, "offset": 0}).encode(), {}
    if path.startswith("/api/test-runs/"):
        return _run_answer(site, path.split("/")[3:], query)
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


def _run_answer(site: MatNexusSite, parts: list[str], query: dict) -> tuple[int, bytes, dict]:
    run = next((r for r in site.runs if f"run-{r.code}" == unquote(parts[0])), None)
    if run is None:
        return _error(404, "시험을 찾을 수 없습니다")
    if len(parts) == 1:
        return 200, json.dumps({**run.row(site.types), "curves": run.curve_rows()}).encode(), {}
    cap = int(query["max_points"])
    if cap > site.points_cap:
        return 422, b'{"detail":[{"msg":"Input should be less than or equal"}]}', {}
    channels = next(ch for key, _kind, ch in run.curves if key == query["curve"])
    points = [(x, y) for x, y in zip(channels[query["x"]], channels[query["y"]], strict=True) if x is not None and y is not None]
    step = max(1, -(-len(points) // cap))
    return 200, json.dumps({"x": query["x"], "y": query["y"], "row_count": len(channels[query["x"]]), "returned": len(points[::step]),
                            "points": points[::step]}).encode(), {}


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
