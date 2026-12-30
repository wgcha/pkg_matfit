"""시험 곡선 표(CSV/TXT/DAT) 판독·열 추천·단위 변환·끝점 계산(순수 함수, 바이트 입력, 디스크 IO 없음).

입력 경계의 하나다(README §4.1-5): 단위·부호·인코딩·끝점은 여기서만 바꾸고, 결과 `CurveSeries`는 고정 단위계
(mm·s·N)만 가진다. 흐름: `sniff_table`(인코딩·구분자·헤더·수치) → `recommend_mapping`(열·단위·부호 추천)
→ `convert_columns` → `monotonic_end_index`(추천 끝점) → `build_curve`(잘라 낸 곡선·실패 판정).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import numpy as np

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, FailureRule, detect_failure
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.impact_record import first_impact_end, first_load, record_notes

Delimiter = Literal[",", "\t", "whitespace"]
XKind = Literal["displacement", "time"]

_SKIP_PREFIXES = ("$", "#", "*")
_END_TOKEN = "endcurve"
_MIN_END_INDEX = 2

# 헤더 패턴(소문자)
_RE_DISP = re.compile(r"stroke|disp|deflection|extension|position|변위")
_RE_TIME = re.compile(r"time|시간")
_RE_LOAD = re.compile(r"load|force|하중|힘")

# 단위 별칭 → (정규 이름, 차원)
_UNIT_ALIASES: dict[str, tuple[str, str]] = {
    "mm": ("mm", "length"), "um": ("um", "length"), "µm": ("µm", "length"), "μm": ("µm", "length"),
    "m": ("m", "length"),
    "s": ("s", "time"), "sec": ("s", "time"), "ms": ("ms", "time"), "msec": ("ms", "time"),
    **dict.fromkeys(("us", "µs", "μs", "usec", "µsec", "μsec", "microsec", "microsecond", "microseconds"), ("us", "time")),
    "n": ("N", "force"), "kn": ("kN", "force"),
}
_PAREN_RE = re.compile(r"[\(\[]\s*([^\)\]]+?)\s*[\)\]]")
_TOKEN_RE = re.compile(r"[^\W_]+|µ\w*|μ\w*", re.UNICODE)


def _invalid(msg: str, path: str = "") -> MatfitError:
    issue = Issue(ErrorCode.INVALID_INPUT, path or "table", msg)
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(issue,))


@dataclass(frozen=True, eq=False, slots=True)
class TableSniff:
    encoding: Literal["utf-8", "cp949"]
    delimiter: Delimiter
    header: tuple[str, ...]
    data: np.ndarray                 # (n, k) float, 읽기 전용
    skipped_lines: int
    stopped_at_endcurve: bool

    def __post_init__(self) -> None:
        arr = np.array(self.data, dtype=np.float64, copy=True)
        arr.flags.writeable = False
        object.__setattr__(self, "data", arr)


@dataclass(frozen=True, slots=True)
class TableMapping:
    x_column: str
    y_column: str
    x_kind: Literal["displacement", "time"]
    x_unit: str
    y_unit: str
    sign_x: float = 1.0
    sign_y: float = 1.0


@dataclass(frozen=True, slots=True)
class TrimInfo:
    n_raw: int
    recommended_end_index: int       # 0 기준, 포함
    end_index: int
    failure_index: int | None        # 잘라 낸 곡선에서 파손 직전 피크 위치
    failure_observed: bool | None


@dataclass(frozen=True, eq=False, slots=True)
class TablePreview:
    sniff: TableSniff
    mapping: TableMapping | None
    x: np.ndarray                    # 변환 후 전체(역전 구간 포함)
    y: np.ndarray
    trim: TrimInfo | None
    issues: tuple[Issue, ...]


# ---------------------------------------------------------------- 디코드·판독

def decode_bytes(data: bytes) -> tuple[str, str]:
    """`utf-8-sig` 엄격 디코드, 실패하면 `cp949`. 둘 다 실패하면 INVALID_INPUT."""
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp949"), "cp949"
    except UnicodeDecodeError as e:
        raise _invalid("파일 인코딩을 UTF-8/CP949로 해석할 수 없다") from e


def _split(line: str, delim: Delimiter) -> list[str]:
    if delim == "whitespace":
        return line.split()
    parts = [c.strip() for c in line.split(delim)]
    while parts and parts[-1] == "":      # 끝 구분자
        parts.pop()
    return parts


def _floats(tokens: list[str]) -> list[float] | None:
    if not tokens:
        return None
    try:
        return [float(t) for t in tokens]
    except ValueError:
        return None


def _is_end_token(line: str) -> bool:
    tok = re.split(r"[\s,]+", line.strip(), maxsplit=1)[0]
    return tok.lstrip("*").lower() == _END_TOKEN


def sniff_table(data: bytes) -> TableSniff:
    text, encoding = decode_bytes(data)
    kept: list[str] = []
    skipped = 0
    stopped = False
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        if _is_end_token(ln):
            stopped = True
            break
        if ln.startswith(_SKIP_PREFIXES):
            skipped += 1
            continue
        kept.append(ln)

    best: tuple[int, Delimiter, int] | None = None     # (점수, 구분자, 최빈 열 수)
    for delim in (",", "\t", "whitespace"):
        counts: dict[int, int] = {}
        for ln in kept:
            vals = _floats(_split(ln, delim))   # type: ignore[arg-type]
            if vals is not None and len(vals) >= 2:
                counts[len(vals)] = counts.get(len(vals), 0) + 1
        if not counts:
            continue
        ncols = max(counts, key=lambda k: (counts[k], k))
        score = counts[ncols]
        if best is None or score > best[0]:
            best = (score, delim, ncols)   # type: ignore[assignment]
    if best is None:
        raise _invalid("숫자 열이 2개 이상인 행을 찾지 못했다")
    _, delim, ncols = best

    rows: list[list[float]] = []
    header_line: str | None = None
    prev_nonnumeric: str | None = None
    first_numeric_seen = False
    for ln in kept:
        vals = _floats(_split(ln, delim))
        if vals is None:
            if not first_numeric_seen:
                prev_nonnumeric = ln
            skipped += 1
            continue
        if len(vals) != ncols:
            skipped += 1
            continue
        if not first_numeric_seen:
            first_numeric_seen = True
            header_line = prev_nonnumeric
        rows.append(vals)
    if len(rows) < 2:
        raise _invalid("수치 행이 2개 미만이다")
    header: tuple[str, ...] = tuple(f"col{i + 1}" for i in range(ncols))
    if header_line is not None:
        toks = _split(header_line, delim)
        if len(toks) == ncols:
            header = tuple(toks)
            skipped -= 1                  # 헤더는 건너뛴 줄로 세지 않는다
    arr = np.array(rows, dtype=np.float64)
    return TableSniff(encoding, delim, header, arr, skipped, stopped)   # type: ignore[arg-type]


# ---------------------------------------------------------------- 열·단위 추천

def _unit_of(header: str, dimension: str) -> str | None:
    h = header.lower()
    for m in _PAREN_RE.finditer(h):
        hit = _UNIT_ALIASES.get(m.group(1).strip())
        if hit is not None and hit[1] == dimension:
            return hit[0]
    for tok in _TOKEN_RE.findall(h):
        hit = _UNIT_ALIASES.get(tok)
        if hit is not None and hit[1] == dimension:
            return hit[0]
    return None


def recommend_mapping(sniff: TableSniff, prefer_x: Literal["displacement", "time"] = "displacement",
                      impact: bool = False) -> TableMapping | None:
    """하중–시간 기록과 `impact`(충격 기록)는 쉬는 구간이 길 수 있어, 하중 부호를 중앙값(쉬는 구간의 잡음)이 아니라 처음 걸리는
    하중으로 정한다."""
    low = [h.lower() for h in sniff.header]
    load = next((i for i, h in enumerate(low) if _RE_LOAD.search(h)), None)
    if load is None:
        return None
    disp = next((i for i, h in enumerate(low) if i != load and _RE_DISP.search(h)), None)
    tim = next((i for i, h in enumerate(low) if i != load and _RE_TIME.search(h)), None)
    order = ("displacement", "time") if prefer_x == "displacement" else ("time", "displacement")
    pick: tuple[str, int] | None = None
    for kind in order:
        idx = disp if kind == "displacement" else tim
        if idx is not None:
            pick = (kind, idx)
            break
    if pick is None:
        return None
    kind, xi = pick
    if kind == "displacement":
        x_unit = _unit_of(sniff.header[xi], "length") or U.LENGTH
    else:
        x_unit = _unit_of(sniff.header[xi], "time") or U.TIME
    y_unit = _unit_of(sniff.header[load], "force") or U.FORCE
    col_x, col_y = sniff.data[:, xi], sniff.data[:, load]
    sign_y = -1.0 if float(col_y[first_load(col_y)] if impact or kind == "time" else np.median(col_y)) < 0 else 1.0
    sign_x = -1.0 if col_x[-1] < col_x[0] else 1.0
    return TableMapping(sniff.header[xi], sniff.header[load], kind, x_unit, y_unit,   # type: ignore[arg-type]
                        sign_x=sign_x, sign_y=sign_y)


def _canon_unit(unit: str) -> str:
    hit = _UNIT_ALIASES.get(unit.strip().lower())
    return hit[0] if hit is not None else unit.strip()


def convert_columns(sniff: TableSniff, mapping: TableMapping) -> tuple[np.ndarray, np.ndarray]:
    """고정 단위계(x: mm 또는 s, y: N)로 바꾼 뒤 부호를 곱한다."""
    names = list(sniff.header)
    for col in (mapping.x_column, mapping.y_column):
        if col not in names:
            raise _invalid(f"열 없음: {col!r} (헤더 {names})", "mapping")
    if mapping.x_kind not in ("displacement", "time"):
        raise _invalid(f"알 수 없는 x 종류: {mapping.x_kind!r}", "mapping.x_kind")
    x_to = U.LENGTH if mapping.x_kind == "displacement" else U.TIME
    x = np.asarray(U.convert(sniff.data[:, names.index(mapping.x_column)], _canon_unit(mapping.x_unit), x_to))
    y = np.asarray(U.convert(sniff.data[:, names.index(mapping.y_column)], _canon_unit(mapping.y_unit), U.FORCE))
    return x * float(mapping.sign_x), y * float(mapping.sign_y)


def monotonic_end_index(x: np.ndarray) -> int:
    """x[0..k]가 엄격 증가인 최대 k(0 기준, 포함)."""
    arr = np.asarray(x, dtype=np.float64)
    if arr.size < 2:
        return 0
    bad = np.nonzero(~(np.diff(arr) > 0))[0]
    return int(bad[0]) if bad.size else int(arr.size - 1)


def load_sign(y: np.ndarray, x_kind: str) -> int:
    """하중의 부호(모두 0이면 0). 반복 시험끼리 부호가 같은지 견줄 때 쓴다. 하중–시간 기록은 되튀는 하중이 더 클 수 있어 처음 걸리는
    하중으로, 하중–변위는 크기가 가장 큰 하중으로 정한다."""
    arr = np.asarray(y, dtype=np.float64)
    return int(np.sign(arr[first_load(arr) if x_kind == "time" else np.argmax(np.abs(arr))])) if arr.size else 0


REACHED = 0.9                     # 추천 끝점까지의 변위가 기록의 가장 큰 변위의 이 몫보다 작으면 알린다


def early_cut(x: np.ndarray, end: int) -> str:
    """추천 끝점이 기록의 중간에서 끊겼으면 그 글("" = 거의 끝까지 썼다). 하중을 풀며 되돌아온 구간은 끊긴 것이 아니다."""
    arr = np.asarray(x, dtype=np.float64)
    top = float(arr.max())
    if arr[end] - arr[0] >= REACHED * (top - arr[0]):
        return ""
    return (f"점 {arr.size:,}개 가운데 앞의 {end + 1:,}개(변위 {arr[end]:.4g} mm까지, 기록은 {top:.4g} mm)만 썼습니다 — 변위가 뒤로 "
            "가거나 멈춘 점에서 자릅니다. 다 쓰려면 변위가 늘 커지게 정리한 파일을 넣으세요")


# ---------------------------------------------------------------- 곡선 생성

def build_curve(data: bytes, mapping: TableMapping, end_index: int | None, source_sha256: str,
                label: str, sniff: TableSniff | None = None, impact: bool = False) -> tuple[CurveSeries, TrimInfo]:
    """`end_index` None = 추천 끝점, `sniff` = `data`를 이미 읽은 결과(없으면 읽는다), `impact` = `preview`와 같다."""
    sniff = sniff_table(data) if sniff is None else sniff
    x, y = convert_columns(sniff, mapping)
    n_raw = int(x.size)
    rec = longest = monotonic_end_index(x)
    if impact and mapping.x_kind == "time" and longest >= _MIN_END_INDEX:
        rec = first_impact_end(x[: longest + 1], y[: longest + 1])
    end = rec if end_index is None else int(end_index)
    if end > longest:
        raise _invalid(f"끝점 {end}이 추천 끝점 {longest}(엄격 증가 마지막 지점)을 넘는다", "end_index")
    if end < _MIN_END_INDEX:
        raise _invalid(f"끝점은 {_MIN_END_INDEX} 이상이어야 한다: {end}", "end_index")
    kind = AxisKind.DISPLACEMENT if mapping.x_kind == "displacement" else AxisKind.TIME
    x_unit = U.LENGTH if kind == AxisKind.DISPLACEMENT else U.TIME
    history = (
        f"import:{label}#{(source_sha256 or sha256_bytes(data))[:12]}",
        f"decode:{sniff.encoding}/{sniff.delimiter}",
        f"x:{mapping.x_column}[{mapping.x_unit}]*{mapping.sign_x}->{x_unit}",
        f"y:{mapping.y_column}[{mapping.y_unit}]*{mapping.sign_y}->{U.FORCE}",
        f"trim:0..{end}/{n_raw}",
    )
    curve = CurveSeries(x[: end + 1], y[: end + 1], kind, AxisKind.FORCE, x_unit, U.FORCE,
                        source_sha256=source_sha256 or None, synthetic=False, label=label, history=history)
    # 충격 하중은 늘 0으로 돌아오므로 파손으로 읽지 않는다
    failed, fidx = (None, None) if impact and kind == AxisKind.TIME else detect_failure(curve, FailureRule())
    return curve, TrimInfo(n_raw, rec, end, fidx, failed)


def preview(data: bytes, mapping: TableMapping | None = None, prefer_x: str = "displacement",
            impact: bool = False, lowpass_hz: float = 0.0) -> TablePreview:
    """`impact` = 충격 기록(`TestKind.impact_record`): 첫 충격이 끝난 곳을 끝점으로 추천하고, 고칠 것이 있으면 경고 `Issue`로 알린다.
    `lowpass_hz` = 그 시험이 데이터를 거르는 주파수(`TestKind.lowpass_hz`)."""
    sniff = sniff_table(data)
    issues: list[Issue] = []
    used = mapping
    if used is None:
        used = recommend_mapping(sniff, prefer_x, impact)    # type: ignore[arg-type]
    empty = np.zeros(0)
    if used is None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, "mapping", "헤더에서 열을 추천하지 못했다: 열을 직접 지정한다"))
        return TablePreview(sniff, None, empty, empty, None, tuple(issues))
    try:
        x, y = convert_columns(sniff, used)
    except MatfitError as e:
        issues.extend(e.issues or (Issue(e.code, "mapping", e.message),))
        return TablePreview(sniff, used, empty, empty, None, tuple(issues))
    rec = monotonic_end_index(x)
    trim: TrimInfo | None = None
    if rec >= 1:
        kind = AxisKind.DISPLACEMENT if used.x_kind == "displacement" else AxisKind.TIME
        unit = U.LENGTH if kind == AxisKind.DISPLACEMENT else U.TIME
        try:
            if impact and kind == AxisKind.TIME:
                rec = first_impact_end(x[: rec + 1], y[: rec + 1])
            c = CurveSeries(x[: rec + 1], y[: rec + 1], kind, AxisKind.FORCE, unit, U.FORCE, source_sha256=None)
            failed, fidx = (None, None) if impact and kind == AxisKind.TIME else detect_failure(c, FailureRule())
            trim = TrimInfo(int(x.size), rec, rec, fidx, failed)
            if impact and kind == AxisKind.TIME:
                issues.extend(Issue(ErrorCode.INVALID_INPUT, "데이터", n, "warning") for n in record_notes(c.x, c.y, lowpass_hz))
        except MatfitError as e:
            issues.extend(e.issues or (Issue(e.code, "table", e.message),))
    else:
        issues.append(Issue(ErrorCode.INVALID_INPUT, "table", "x가 증가하는 구간이 없다"))
    if rec < _MIN_END_INDEX:
        issues.append(Issue(ErrorCode.INVALID_INPUT, "table", f"추천 끝점 {rec}이 최소 {_MIN_END_INDEX}보다 작다"))
    return TablePreview(sniff, used, x, y, trim, tuple(issues))
