"""MatNexus(사내 물성 DB)의 시험에서 하중–변위·하중–시간 곡선을 받아 3. 시험 케이스·데이터에 넣는다(단계 32, 계약 stage32-matnexus-curves.md).

1. `search`: 시험을 찾는다. 케이스의 시험이 쓰는 가로축(변위 또는 시간)과 하중을 기록한 시험만 남긴다.
2. `fetch`: 고른 시험의 곡선을 받는다. MatNexus는 채널을 SI(m·s·N)로 저장하고 그대로 내준다.
3. `write_tables`: 받은 값을 그대로 적은 표 파일(CSV)로 쓴다. 그 뒤는 파일을 찾아보기로 고른 것과 같다: 단위 환산·부호·끝점·등록은
   `curve_table`과 `ProjectService.import_table`이 한다.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import numpy as np

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from .curve_table import load_sign
from .matnexus_service import MESSAGE_LEN, MatNexusService, _taken

RUNS_MAX = 200                             # 검색 한 번에 받는 시험 수
POINTS_MAX = 200_000                       # 한 곡선에서 받을 점 수. 서버의 상한이 이보다 낮으면(422) `POINTS_OLD`로 다시 묻는다
POINTS_OLD = 5000                          # MatNexus v1.360까지의 상한. 점이 더 많은 곡선은 서버가 모양을 지키며 줄여 준다
POINTS_MIN = 3
MEASURED = "measured"
# 케이스의 시험 계열 → 처음 고를 MatNexus 시험 종류. 없으면 전체
_FIRST_TYPE = {"bending": "flexural", "compression": "compression"}
_FORCE = ("force", "N")                    # 채널의 (차원, 단위)
_X = {"displacement": ("length", "m"), "time": ("time", "s")}
_X_HEAD = {"displacement": "변위 [m]", "time": "시간 [s]"}        # 표 머리글: `curve_table.recommend_mapping`이 열·단위를 알아본다
_X_KO = {"displacement": "변위", "time": "시간"}
_FORCE_HEAD = "하중 [N]"
_DEFLECTION = "deflection"                 # 처짐계 기록이 있으면 크로스헤드 변위보다 먼저 고른다(장비가 휜 양이 섞이지 않는다)
# 조건 값(SI)을 보일 단위: 차원 → (단위, 배율, 더하기)
_SHOWN = {"temperature": ("°C", 1.0, -273.15), "velocity": ("mm/s", 1e3, 0.0), "length": ("mm", 1e3, 0.0),
          "angle": ("°", 180.0 / math.pi, 0.0)}


@dataclass(frozen=True, slots=True)
class MatNexusRun:
    """찾은 시험 하나. `x_channels`·`y_channels` = 고를 수 있는 가로축·하중 채널의 (키, 이름), 앞이 기본."""
    run_id: str
    code: str
    name: str
    material: str
    specimen: str
    standard: str                                    # 시편 규격(MatNexus의 굽힘 시험은 3점·4점이 한 종류라 규격으로 가린다)
    type_label: str
    x_channels: tuple[tuple[str, str], ...]
    y_channels: tuple[tuple[str, str], ...]
    conditions: tuple[tuple[str, str], ...] = ()     # (이름, 값과 단위)
    tested: str = ""                                 # 시험일 YYYY-MM-DD
    hold: str = ""                                   # MatNexus에서 사용을 보류한 까닭("" = 보류 아님)
    origin: str = ""                                 # 곡선 출처가 실측이 아니면 그 이름

    @property
    def ready(self) -> bool:
        return not self.hold


@dataclass(frozen=True, slots=True)
class MatNexusRuns:
    rows: tuple[MatNexusRun, ...]
    types: tuple[tuple[str, str], ...]               # 고를 수 있는 시험 종류 (키, 이름)
    type_key: str                                    # 이번에 찾은 시험 종류("" = 전체)
    without: int = 0                                 # 필요한 채널이 없어 뺀 시험 수
    more: bool = False                               # 시험이 더 있다(좁혀야 보인다)


@dataclass(frozen=True, slots=True)
class MatNexusCurve:
    """받은 곡선. `x`(m 또는 s)·`y`(N)는 받은 값 그대로다. `problem`이 있으면 가져올 수 없다."""
    run: MatNexusRun
    x_kind: str
    x_key: str
    y_key: str
    x: tuple[float, ...] = ()
    y: tuple[float, ...] = ()
    warnings: tuple[str, ...] = ()
    problem: str = ""
    reduced: str = ""                                # 서버가 점을 줄여 준 곡선이면 그 글. 사용자가 알고 고를 때만 가져온다


def x_kind_of(test_id: str) -> str:
    """케이스의 시험이 쓰는 가로축("displacement" | "time")."""
    return TEST_KINDS.resolve(test_id).x_axis


class MatNexusCurves(MatNexusService):
    """화면이 쓰는 서비스. `search`·`fetch`·`check`는 네트워크를 기다리므로 배경에서 부른다."""

    # -------------------------------------------------------------- 찾기

    def search(self, text: str, test_id: str, type_key: str | None = None) -> MatNexusRuns:
        """재료·시편·시험 이름, 번호, 파일 이름으로 찾는다(최근 등록 순). `type_key` None = 처음 여는 창: 케이스의 시험에 맞는
        종류가 있으면 그것, 없으면 전체."""
        account = self._ready_account()
        kind = x_kind_of(test_id)
        types = self._read(account, lambda items: {str(t["key"]): _TestType.read(t) for t in items}, "/test-types",
                           {"include_inactive": "true"})
        offered = tuple((key, t.label) for key, t in types.items() if t.runs and t.channels(_X[kind]) and t.channels(_FORCE))
        if type_key is None:
            type_key = _FIRST_TYPE.get(TEST_KINDS.resolve(test_id).family, "")
            type_key = type_key if type_key in dict(offered) else ""
        query = {"readable": "true", "limit": str(RUNS_MAX)}
        if text.strip():
            query["q"] = text.strip()
        if type_key:
            query["test_type_key"] = type_key
        found, total = self._read(account, lambda page: ([_run(r, types, kind) for r in page["items"]], int(page["total"])),
                                  "/test-runs", query)
        rows = tuple(r for r in found if r is not None)
        return MatNexusRuns(rows, offered, type_key, len(found) - len(rows), total > len(found))

    # -------------------------------------------------------------- 받기

    def fetch(self, run: MatNexusRun, test_id: str, x_key: str, y_key: str) -> MatNexusCurve:
        """시험의 측정 곡선에서 두 채널을 받는다."""
        account, kind = self._ready_account(), x_kind_of(test_id)
        path = f"/test-runs/{quote(run.run_id, safe='')}"
        curves, hold = self._read(account, lambda d: ([(str(c["key"]), str(c["label"] or c["key"]), int(c["row_count"]))
                                                       for c in d["curves"]
                                                       if c["kind"] == MEASURED and {x_key, y_key} <= set(c["channels"])],
                                                      _line(d.get("hold_reason"))), path)

        def refused(problem: str) -> MatNexusCurve:
            return MatNexusCurve(run, kind, x_key, y_key, problem=problem)

        if hold:                                             # 찾은 뒤에 보류했을 수도 있다
            return refused(f"MatNexus에서 사용을 보류한 시험입니다({hold})")
        if not curves:
            return refused("이 시험에는 고른 가로축과 하중을 함께 잰 곡선이 없습니다")
        key, label, rows = curves[0]
        points, asked = self._points(account, f"{path}/curve", {"curve": key, "x": x_key, "y": y_key}, rows)
        if any(v is None or not math.isfinite(v) for p in points for v in p):
            return refused("곡선에 숫자가 아닌 값이 있습니다")
        if len(points) < POINTS_MIN:
            return refused(f"곡선의 점이 {len(points)}개뿐입니다")
        notes = []
        if run.origin:
            notes.append(f"잰 곡선이 아닙니다: {run.origin}")
        if len(curves) > 1:
            notes.append(f"이 시험에는 곡선이 {len(curves)}개 있습니다. 첫 곡선({label})만 가져옵니다")
        reduced = ""
        if rows > asked:
            reduced = f"점 {rows:,}개 가운데 {len(points):,}개만 받았습니다(이 MatNexus는 한 번에 {asked:,}개까지 줄여서 줍니다)"
        elif len(points) < rows:
            notes.append(f"값이 빈 점 {rows - len(points):,}개는 빠졌습니다")
        return MatNexusCurve(run, kind, x_key, y_key, tuple(p[0] for p in points), tuple(p[1] for p in points), tuple(notes),
                             reduced=reduced)

    def _points(self, account: Any, path: str, query: Mapping[str, str], rows: int) -> tuple[list[tuple[float, float]], int]:
        """곡선의 점과, 서버가 받아 준 점 수 한도. 두 축이 물은 것과 다르면 읽을 수 없는 답이다."""
        def take(answer: Any) -> list[tuple[float, float]]:
            if (answer["x"], answer["y"]) != (query["x"], query["y"]):
                raise ValueError("다른 축")
            return [(None if x is None else float(x), None if y is None else float(y))      # type: ignore[misc]
                    for x, y in answer["points"]]

        if rows > POINTS_OLD:
            reply = self._transport.send(account, path, {**query, "max_points": str(POINTS_MAX)})
            if reply.status != 422:
                return _taken(reply, take), POINTS_MAX
        return self._read(account, take, path, {**query, "max_points": str(POINTS_OLD)}), POINTS_OLD


def opposite(curves: Sequence[MatNexusCurve]) -> str:
    """하중이나 변위의 부호가 첫 시험과 반대인 시험이 있으면 그 까닭("" = 같다). 함께 등록하면 같은 부호 설정으로 읽는다."""
    def signs(c: MatNexusCurve) -> tuple[int, int]:
        x = np.asarray(c.x) - c.x[0]
        return int(np.sign(x[np.argmax(np.abs(x))])), load_sign(np.asarray(c.y), c.x_kind)

    first = signs(curves[0]) if curves else (0, 0)
    for i, what in enumerate((_X_KO[curves[0].x_kind], "하중") if curves else ()):
        codes = [c.run.code for c in curves if signs(c)[i] * first[i] < 0]
        if codes:
            return f"{what} 부호가 {curves[0].run.code}와(과) 반대인 시험이 있습니다: {', '.join(codes)}"
    return ""


def mixed(runs: Sequence[MatNexusRun]) -> str:
    """함께 고른 시험이 반복 시험이 아닌 것 같으면 그 까닭("" = 재료·시편 규격·조건이 같다)."""
    if len({r.material for r in runs}) > 1:
        return "재료가 다른 시험이 섞여 있습니다"
    if len({r.standard for r in runs}) > 1:
        return "시편 규격이 다른 시험이 섞여 있습니다"
    names = dict.fromkeys(name for r in runs for name, _v in r.conditions)
    differ = [n for n in names if len({dict(r.conditions).get(n, "") for r in runs}) > 1]
    return f"조건이 다른 시험이 섞여 있습니다({', '.join(differ)})" if differ else ""


# ---------------------------------------------------------------- 표 파일

def write_tables(curves: Sequence[MatNexusCurve], folder: Path) -> list[Path]:
    """곡선마다 표 파일 하나(`MatNexus_<시험 번호>.csv`). 같은 이름이 있으면 덮어쓰지 않고 오류를 낸다."""
    out = []
    for c in curves:
        if c.problem:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{c.run.code}: {c.problem}")
        code = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "-_") else "_" for ch in c.run.code)
        path = Path(folder) / f"MatNexus_{code}.csv"
        with open(path, "xb") as fh:
            fh.write(table_bytes(c))
        out.append(path)
    return out


def table_bytes(c: MatNexusCurve) -> bytes:
    """받은 값을 바꾸지 않고 적는다(SI). 출처는 `#` 줄에 남아 프로젝트의 원본 파일에서 볼 수 있다. 같은 곡선이면 늘 같은 글이다."""
    run = c.run
    names = {**dict(run.x_channels), **dict(run.y_channels)}
    head = [f"MatNexus 시험 {run.code} · {run.name}",
            " · ".join(f"{k}: {v}" for k, v in (("재료", run.material), ("시편", run.specimen), ("시편 규격", run.standard),
                                                ("시험", run.type_label)) if v)]
    if run.conditions or run.tested:
        head.append(" · ".join([*(f"{k} {v}" for k, v in run.conditions), *([f"시험일 {run.tested}"] if run.tested else [])]))
    head.append(f"가로축: {names.get(c.x_key, c.x_key)} · 세로축: {names.get(c.y_key, c.y_key)} · 점 {len(c.x)}개")
    head += [f"주의: {w}" for w in (c.reduced, *c.warnings) if w]
    lines = [*(f"# {_line(h)}" for h in head), f"{_X_HEAD[c.x_kind]},{_FORCE_HEAD}",
             *(f"{x!r},{y!r}" for x, y in zip(c.x, c.y, strict=True))]
    return ("\n".join(lines) + "\n").encode("utf-8")


# ---------------------------------------------------------------- 답 읽기

@dataclass(frozen=True, slots=True)
class _TestType:
    """MatNexus 시험 종류의 정의: 채널 (키, 이름, 차원, 단위)와 조건 칸 (키, 이름, 차원, 단위)."""
    label: str
    runs: int
    channel_rows: tuple[tuple[str, str, str, str], ...]
    fields: tuple[tuple[str, str, str, str], ...]

    @classmethod
    def read(cls, t: Mapping[str, Any]) -> "_TestType":
        def rows(items: Any) -> tuple[tuple[str, str, str, str], ...]:
            return tuple((str(c["key"]), _line(c["label"]), str(c["dimension"] or ""), str(c["si_unit"] or "")) for c in items)
        return cls(_line(t["label"]), int(t["run_count"]), rows(t["channels"]), rows(t["conditions"]))

    def channels(self, what: tuple[str, str], present: Iterable[str] | None = None) -> tuple[tuple[str, str], ...]:
        """차원·단위가 `what`인 채널의 (키, 이름). `present`가 있으면 그 안에서만."""
        have = None if present is None else set(present)
        found = [(key, label) for key, label, *unit in self.channel_rows if tuple(unit) == what and (have is None or key in have)]
        return tuple(sorted(found, key=lambda c: c[0] != _DEFLECTION))


def _line(value: object) -> str:
    """서버 글 → 한 줄(표의 `#` 줄과 화면 칸에 넣는다)."""
    text = "" if value is None else str(value)
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())[:MESSAGE_LEN]


def _run(r: Mapping[str, Any], types: Mapping[str, _TestType], kind: str) -> MatNexusRun | None:
    """시험 한 줄. 필요한 채널이 없으면 None."""
    t = types.get(str(r["test_type_key"]))
    if t is None:
        return None
    # MatNexus 1.360.0까지는 `curves`가 없다: 첫 곡선의 채널만 안다
    curves = [c["channels"] for c in r["curves"] if c["kind"] == MEASURED] if "curves" in r else [r["channels"]]
    xs, ys = _pairs(t, kind, curves)
    if not xs:
        return None
    given = r["conditions"]
    conditions = tuple((label, _shown(given[key], dimension, unit)) for key, label, dimension, unit in t.fields
                       if given.get(key) not in (None, ""))
    return MatNexusRun(str(r["id"]), _line(r["code"]), _line(r["record_name"]), _line(r["material_name"]),
                       _line(r["specimen_name"]), _line(r.get("specimen_standard")), t.label, xs, ys, conditions,
                       str(r["tested_at"] or "")[:10], _line(r.get("hold_reason")),
                       "" if r.get("curve_origin", MEASURED) == MEASURED else _line(r.get("curve_origin_label") or r["curve_origin"]))


_Channels = tuple[tuple[str, str], ...]                    # (키, 이름)


def _pairs(t: _TestType, kind: str, curves: Iterable[Iterable[str]]) -> tuple[_Channels, _Channels]:
    """고를 수 있는 가로축과 하중 채널(없으면 둘 다 빈 값). 어떻게 짝지어도 한 곡선에 함께 있는 것만 준다: 하중은 기본 가로축
    (처짐계 먼저)을 가진 첫 곡선의 것, 가로축은 그 하중을 모두 한 곡선에서 만나는 것."""
    both = [(xs, ys) for c in curves if (xs := t.channels(_X[kind], c)) and (ys := t.channels(_FORCE, c))]
    if not both:
        return (), ()
    met = {(x, y) for xs, ys in both for x in xs for y in ys}
    offered = t.channels(_X[kind], {key for xs, _ys in both for key, _label in xs})
    forces = next(ys for xs, ys in both if offered[0] in xs)
    return tuple(x for x in offered if all((x, y) in met for y in forces)), forces


def _shown(value: Any, dimension: str, unit: str) -> str:
    """조건 값(SI) → 보일 글. 온도는 °C, 속도는 mm/s처럼 시험에서 흔히 쓰는 단위로."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _line(value)
    name, factor, plus = _SHOWN.get(dimension, (unit, 1.0, 0.0))
    return f"{value * factor + plus:.4g} {'' if name == '1' else name}".rstrip()


__all__ = ["MatNexusCurves", "MatNexusRun", "MatNexusRuns", "MatNexusCurve", "mixed", "opposite", "table_bytes", "write_tables",
           "x_kind_of"]
