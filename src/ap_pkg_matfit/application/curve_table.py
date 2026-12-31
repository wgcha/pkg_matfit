"""시험 곡선 표(CSV/TXT/DAT) 판독·열 추천·단위 변환·끝점 계산(순수 함수, 바이트 입력, 디스크 IO 없음).

입력 경계의 하나다(README §4.1-5): 단위·부호·인코딩·끝점은 여기서만 바꾸고, 결과 `CurveSeries`는 고정 단위계
(mm·s·N)만 가진다. 흐름: `sniff_table`(인코딩·구분자·헤더·수치) → `recommend_mapping`(열·단위·부호 추천)
→ `convert_columns` → `increasing_rows`(기록 전체에서 x가 커지는 구간, 추천 끝점) → `build_curve`(잘라 낸 곡선·실패 판정).

글자 인코딩·구분 기호·단위 줄은 MatNexus가 시험 CSV를 읽는 규칙(`matcore.readers.tabular`, 유럽식 숫자는 `zwick_tra`)을 따른다
(docs/contracts/data-table-reading.md).
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

import numpy as np

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, FailureRule, detect_failure
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, sha256_bytes
from ap_pkg_matfit.domain.impact_record import FIRST_LOAD, first_impact_end, first_load, record_notes
from ap_pkg_matfit.domain.record_axis import MIN_POINTS, AxisRows, direction, increasing_rows
from ap_pkg_matfit.domain.toe import Toe, find_toe, remove_toe

Encoding = Literal["utf-8", "utf-16", "cp949", "cp1252", "latin-1"]
Delimiter = Literal[",", ";", "\t", "|", "whitespace"]
XKind = Literal["displacement", "time"]

_SKIP_PREFIXES = ("$", "#", "*")
_END_TOKEN = "endcurve"
DELIMITERS: tuple[Delimiter, ...] = (",", ";", "\t", "|", "whitespace")
MAX_BROKEN = 10                   # UTF-8에서 상한 글자가 이보다 많으면 다른 인코딩으로 본다
UNIT_ROW = 0.6                    # 채운 칸 가운데 단위로 보이는 칸이 이 몫 이상이면 단위 줄이다
SAME_TABLE = 0.5                  # 표가 여럿이면 가장 긴 표의 이 몫을 넘는 첫 표를 읽는다(앞의 짧은 요약표는 지나친다)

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
# 변위·시간·하중이 아닌 열의 단위(단위 줄인지 가릴 때만 쓴다)
_OTHER_UNITS = frozenset("""- 1 % ° °c ℃ degc deg.c c k °f pa kpa mpa gpa n/mm² n/mm2 n/mm^2 kgf gf lbf psi in inch cm min h hr hz khz v mv
    mm/mm mm/min mm/s m/s mm² mm2 mm^2 ue µε με g kg ton j mj nm rad deg n/mm n·mm nmm n.mm n*mm""".split())
_THOUSANDS = re.compile(r"[-+]?\d{1,3}(,\d{3})+(\.\d*)?")
_EURO = re.compile(r"[-+]?(\d{1,3}(\.\d{3})+|\d*),\d+([eE][-+]?\d+)?")
_COMMA_NUMBER = re.compile(r"(?<![\d.,])\d+,\d+(?![\d.,])")


def _invalid(msg: str, path: str = "") -> MatfitError:
    issue = Issue(ErrorCode.INVALID_INPUT, path or "table", msg)
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(issue,))


@dataclass(frozen=True, eq=False, slots=True)
class TableSniff:
    encoding: Encoding
    delimiter: Delimiter
    header: tuple[str, ...]
    data: np.ndarray                 # (n, k) float, 읽기 전용. 빈칸은 NaN
    skipped_lines: int
    stopped_at_endcurve: bool
    notes: tuple[str, ...] = ()      # 추측해서 읽은 것(사람이 미리보기에서 확인할 것)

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
    # 처음 휜 구간(toe): 찾은 결과("" = 찾지 않음)와 없앤 폭 [mm]. 찾지 않은 등록의 저장 내용은 예전 그대로다
    toe: str = field(default="", metadata={OMIT_DEFAULT: True})
    toe_mm: float = field(default=0.0, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, eq=False, slots=True)
class TablePreview:
    sniff: TableSniff
    mapping: TableMapping | None
    x: np.ndarray                    # 변환 후 전체(뒤로 간 행 포함)
    y: np.ndarray
    trim: TrimInfo | None
    issues: tuple[Issue, ...]
    axis: AxisRows | None = None     # 곡선에 쓸 점(x가 늘 커지게 정리한 것, 끝점으로 자르기 전)


# ---------------------------------------------------------------- 디코드·판독

def decode_bytes(data: bytes) -> tuple[str, Encoding, tuple[str, ...]]:
    """(글, 인코딩, 알릴 것). UTF-16(표시가 있거나 0 바이트가 번갈아 든 것) → UTF-8 → 몇 글자만 상한 UTF-8 → CP949 → CP1252 순서.
    숫자와 구분 기호는 어느 인코딩에서나 같으므로 끝내 가리지 못해도 읽고, 열 이름을 확인하라고 알린다."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace"), "utf-16", ()
    head = data[:1000]
    if head.count(0) > 0.3 * len(head):
        return data.decode("utf-16-le" if head[1::2].count(0) > head[::2].count(0) else "utf-16-be", errors="replace"), "utf-16", ()
    try:
        return data.decode("utf-8-sig"), "utf-8", ()
    except UnicodeDecodeError:
        pass
    text = data.decode("utf-8-sig", errors="replace")
    broken = text.count("\ufffd")
    if broken <= MAX_BROKEN and sum(ord(c) > 127 for c in text) > 2 * broken:
        line = text.count("\n", 0, text.index("\ufffd")) + 1
        return text, "utf-8", (f"UTF-8 파일에서 글자 {broken}개가 깨져 있습니다(처음은 {line}행). 나머지는 그대로 읽었으니 열과 단위를 확인하세요",)
    for enc in _codepages(data):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        return text, enc, () if enc == "cp949" else (
            f"UTF-8도 한글(CP949)도 아니어서 서유럽 글자({enc.upper()})로 읽었습니다 — 열 이름과 단위를 확인하세요",)
    raise AssertionError("latin-1은 모든 바이트를 읽는다")


def _codepages(data: bytes) -> tuple[Encoding, ...]:
    """UTF-8이 아닌 파일에 시도할 순서. CP949는 `µm`·`°C`의 두 바이트도 드문 한글 한 글자로 받아들이므로, 한글 완성형(KS X 1001)보다 그런
    글자가 많으면 서유럽 글자를 먼저 본다."""
    odd = common = 0
    for c in set(data.decode("cp949", errors="ignore")):
        if ord(c) > 127:
            pair = c.encode("cp949")
            if min(pair) >= 0xA1:
                common += 1
            else:
                odd += 1
    return ("cp1252", "cp949", "latin-1") if odd > common else ("cp949", "cp1252", "latin-1")


def _cells(line: str, delim: Delimiter) -> list[str]:
    if delim == "whitespace":
        return line.split()
    if '"' in line:
        return [c.strip().strip('"').strip() for c in next(csv.reader([line], delimiter=delim), [])]
    return [c.strip() for c in line.split(delim)]


def _filled(cells: Sequence[str]) -> int:
    """끝의 빈칸(끝 구분자)을 뺀 칸 수."""
    n = len(cells)
    while n and not cells[n - 1]:
        n -= 1
    return n


def _number(cell: str, decimal_comma: bool) -> float:
    """빈칸은 NaN. 쉼표가 든 숫자는 천 단위 쉼표(1,234.5)나 유럽식(1.234,56)이다. 숫자가 아니면 ValueError."""
    if not cell:
        return float("nan")
    try:
        return float(cell)
    except ValueError:
        if "," not in cell:
            raise
    if _THOUSANDS.fullmatch(cell) and ("." in cell or cell.count(",") > 1 or not decimal_comma):
        return float(cell.replace(",", ""))
    return float(cell.replace(".", "").replace(",", ".") if _EURO.fullmatch(cell) else cell)


def _numbers(cells: Sequence[str], decimal_comma: bool) -> list[float] | None:
    """숫자 줄이면 그 값(빈칸은 NaN), 아니면 None. 숫자가 2개는 있어야 한다."""
    try:
        vals = [_number(c, decimal_comma) for c in cells]
    except ValueError:
        return None
    return vals if len(cells) - cells.count("") >= 2 else None


def _decimal_comma(text: str) -> bool:
    """쉼표가 소수점인 파일인가: 쉼표 뒤가 세 자리가 아니거나 0으로 시작하는 수(0,125)가 있으면 그렇다. 둘 다 없으면 마침표를 소수점으로 쓰는
    파일만 천 단위 쉼표로 본다."""
    found = _COMMA_NUMBER.findall(text)
    return any(len(n.split(",")[1]) != 3 or n.startswith("0") for n in found) or not re.search(r"\d\.\d", text)


def _is_end_token(line: str) -> bool:
    tok = re.split(r"[\s,;|]+", line.strip(), maxsplit=1)[0]
    return tok.lstrip("*").lower() == _END_TOKEN


def _bare_unit(cell: str) -> str:
    """`(mm)`·`[N]`처럼 괄호로 싼 단위의 괄호를 벗긴다."""
    return cell[1:-1].strip() if len(cell) > 1 and (cell[0], cell[-1]) in (("(", ")"), ("[", "]")) else cell


def _is_unit_row(cells: Sequence[str]) -> bool:
    units = [_bare_unit(c).lower() for c in cells if c]
    return bool(units) and sum(u in _UNIT_ALIASES or u in _OTHER_UNITS for u in units) >= UNIT_ROW * len(units)


def _names(line: str, delim: Delimiter, ncols: int) -> list[str] | None:
    """머리글 줄의 열 이름. 칸 수가 숫자 줄과 다르면 None(어느 열이 빠졌는지 알 수 없다)."""
    cells = _cells(line, delim)
    if delim == "whitespace" and len(cells) != ncols:           # 이름과 괄호 단위 사이, 이름 안에 빈칸이 있는 머리글
        joined = re.sub(r"\s+(?=[(\[])", "", line).split()
        cells = joined if len(joined) == ncols else re.split(r"\s{2,}|\t", line.strip())
    return [*cells, *[""] * ncols][:ncols] if _filled(cells) <= ncols <= max(len(cells), _filled(cells)) else None


def _header(above: Sequence[str], delim: Delimiter, ncols: int) -> tuple[str, ...]:
    """숫자 줄 바로 위의 글 줄들(`above`, 위에서 아래로)에서 열 이름을 만든다. 단위가 따로 한 줄이면 `이름 [단위]`로 잇는다."""
    names = _names(above[-1], delim, ncols) if above else None
    if names is not None and _is_unit_row(names):
        units, upper = names, _names(above[-2], delim, ncols) if len(above) > 1 else None
        if upper is not None and not _is_unit_row(upper):
            names = [f"{n} [{_bare_unit(u)}]" if _bare_unit(u) not in ("", "-", "1") and not _PAREN_RE.search(n) else n
                     for n, u in zip(upper, units, strict=True)]
        else:
            names = [f"col{i + 1} [{_bare_unit(u)}]" if u else "" for i, u in enumerate(units)]
    out: list[str] = []
    for i, n in enumerate(names or [""] * ncols):
        base = name = n or f"col{i + 1}"
        k = 2
        while name in out:                                     # 이름으로 열을 고르므로 겹치면 안 된다
            name = f"{base} ({k})"
            k += 1
        out.append(name)
    return tuple(out)


def _is_new_head(cells: Sequence[str]) -> bool:
    """숫자 줄 사이에 낀 글 줄이 다음 표의 머리글인가(`#DIV/0!`·`OVER`처럼 값을 못 잰 줄이나 메모가 아니라)."""
    names = " ".join(cells).lower()
    return bool(_RE_LOAD.search(names) and (_RE_DISP.search(names) or _RE_TIME.search(names)))


@dataclass(eq=False, slots=True)
class _Block:
    above: list[str]                 # 이 표의 숫자 줄 바로 위에 이어진 글 줄
    rows: list[list[float]]


def sniff_table(data: bytes) -> TableSniff:
    if data[:4] == b"PK\x03\x04" or data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise _invalid("엑셀 파일은 바로 읽지 못합니다 — 엑셀에서 '다른 이름으로 저장'의 CSV로 저장한 파일을 넣으세요")
    text, encoding, told = decode_bytes(data)
    notes = list(told)
    kept: list[str] = []
    skipped = 0
    stopped = False
    for raw in text.splitlines():
        ln = raw.strip(" \r\n\x00\ufeff")
        if not ln.strip(" \t,;|"):
            continue
        if _is_end_token(ln):
            stopped = True
            break
        if ln.lstrip().startswith(_SKIP_PREFIXES):
            skipped += 1
            continue
        kept.append(ln)

    comma: bool | None = None                                  # 쉼표가 소수점인가(숫자 칸 안에 쉼표가 들 수 있을 때만 본다)
    best: tuple[int, Delimiter, int, list[tuple[list[str], list[float] | None]]] | None = None     # (점수, 구분자, 칸 수, 줄마다 칸과 숫자)
    for delim in DELIMITERS:
        if delim != "whitespace" and delim not in text:
            continue
        if best is not None and best[0] >= 0.9 * len(kept):    # 거의 모든 줄이 숫자로 나뉘었다
            break
        if comma is None and "," in text and (delim != "," or '"' in text):
            comma = _decimal_comma("\n".join(kept))
        lines = [(c, _numbers(c, bool(comma))) for c in (_cells(ln, delim) for ln in kept)]
        counts = Counter(len(c) for c, v in lines if v is not None)
        if not counts:
            continue
        width = max(counts, key=lambda k: (counts[k], k))
        if best is None or counts[width] > best[0]:
            best = (counts[width], delim, width, lines)
    if best is None:
        raise _invalid("숫자 열이 2개 이상인 행을 찾지 못했다")
    _, delim, width, lines = best
    ncols = max(_filled(c) for c, v in lines if v is not None and len(c) == width)
    head = next((c for (c, v), nxt in zip(lines, lines[1:]) if v is None and nxt[1] is not None and len(c) == width), None)
    if head is not None:                                       # 모든 행이 빈 마지막 열도 이름이 있으면 남긴다
        ncols = max(ncols, _filled(head))

    blocks = [_Block([], [])]
    for ln, (cells, vals) in zip(kept, lines, strict=True):
        if vals is None:
            skipped += 1
            if blocks[-1].rows and _is_new_head(cells):
                blocks.append(_Block([], []))
            if not blocks[-1].rows:
                blocks[-1].above.append(ln)
        elif len(cells) == width or _filled(cells) == ncols:
            blocks[-1].rows.append([*vals, *[float("nan")] * ncols][:ncols])
        else:
            skipped += 1
    longest = max(len(b.rows) for b in blocks)
    table = next(b for b in blocks if len(b.rows) >= SAME_TABLE * longest)
    if len(table.rows) < 2:
        raise _invalid("수치 행이 2개 미만이다")
    alike = sum(len(b.rows) >= SAME_TABLE * longest for b in blocks)
    if alike > 1:
        notes.append(f"표가 {alike}개 들어 있어 첫 표({len(table.rows):,}행)만 읽었습니다 — 시험마다 파일을 나누어 넣으세요")
    skipped += sum(len(b.rows) for b in blocks if b is not table)
    header = _header(table.above, delim, ncols)
    if header != tuple(f"col{i + 1}" for i in range(ncols)):
        skipped -= 1                                           # 헤더는 건너뛴 줄로 세지 않는다
    arr = np.array(table.rows, dtype=np.float64)
    return TableSniff(encoding, delim, header, arr, skipped, stopped, tuple(notes))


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


def _column(low: Sequence[str], name: re.Pattern[str], dimension: str, taken: int | None = None) -> int | None:
    """이름으로 고른 열. 아는 이름이 없으면(다른 나라 말의 머리글 등) 괄호 안의 단위로 고른다."""
    others = [(i, h) for i, h in enumerate(low) if i != taken]
    return next((i for i, h in others if name.search(h)), None) if any(name.search(h) for _, h in others) else next(
        (i for i, h in others if any(_UNIT_ALIASES.get(m.group(1), ("", ""))[1] == dimension for m in _PAREN_RE.finditer(h))), None)


def recommend_mapping(sniff: TableSniff, prefer_x: Literal["displacement", "time"] = "displacement",
                      impact: bool = False) -> TableMapping | None:
    """하중–시간 기록과 `impact`(충격 기록)는 쉬는 구간이 길 수 있어, 하중 부호를 중앙값(쉬는 구간의 잡음)이 아니라 처음 걸리는
    하중으로 정한다."""
    low = [h.lower() for h in sniff.header]
    load = _column(low, _RE_LOAD, "force")
    if load is None:
        return None
    disp = _column(low, _RE_DISP, "length", load)
    tim = _column(low, _RE_TIME, "time", load)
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
    col_y = sniff.data[:, load]
    col_y = col_y[np.isfinite(col_y)]
    if not col_y.size:
        return None
    loaded = np.abs(col_y) >= FIRST_LOAD * np.abs(col_y).max()              # 쉬는 구간이 길어도 하중이 걸린 점으로 정한다
    sign_y = -1.0 if float(col_y[first_load(col_y)] if impact or kind == "time" else np.median(col_y[loaded])) < 0 else 1.0
    sign_x = direction(sniff.data[:, xi])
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


def load_sign(y: np.ndarray, x_kind: str) -> int:
    """하중의 부호(모두 0이면 0). 반복 시험끼리 부호가 같은지 견줄 때 쓴다. 하중–시간 기록은 되튀는 하중이 더 클 수 있어 처음 걸리는
    하중으로, 하중–변위는 크기가 가장 큰 하중으로 정한다."""
    arr = np.asarray(y, dtype=np.float64)
    return int(np.sign(arr[first_load(arr) if x_kind == "time" else np.argmax(np.abs(arr))])) if arr.size else 0


def axis_problem(x: np.ndarray) -> str:
    """`increasing_rows`가 쓸 점을 찾지 못한 까닭."""
    v = np.asarray(x, dtype=np.float64)
    if direction(v) < 0:
        return "x가 기록 전체에서 커지지 않고 줄어듭니다 — x 부호를 반전하세요"
    return f"기록 전체({v.size:,}행)에서 x가 커지는 구간이 없습니다 — x로 쓸 열을 확인하세요"


def axis_notes(axis: AxisRows, x_kind: str) -> tuple[str, ...]:
    """x를 정리하며 뺀 것 가운데 사용자가 확인해야 할 것. 같은 값이 이어지는 행과 잡음은 흔하므로 알리지 않는다."""
    name, unit = ("변위", U.LENGTH) if x_kind == "displacement" else ("시간", U.TIME)
    out = []
    if axis.other_runs:
        out.append(f"{name}가 처음으로 되돌아가 다시 커지는 기록이 {axis.other_runs + 1}개 이어져 있어 {axis.rows[0]:,}~{axis.rows[-1]:,}번 점만 "
                   "썼습니다 — 시험이 여러 개면 파일을 나누어 넣으세요")
    if axis.back:
        out.append(f"{name}가 뒤로 간 {axis.back:,}개 점(최대 {axis.back_by:.4g} {unit})은 빼고 이었습니다 — 하중을 풀었다가 다시 건 구간인지 "
                   "그래프에서 확인하세요")
    if axis.empty:
        out.append(f"값이 빈 점 {axis.empty:,}개는 빼고 이었습니다")
    return tuple(out)


# ---------------------------------------------------------------- 곡선 생성

def _end_point(axis: AxisRows, impact: bool, x_kind: str) -> int:
    """추천 끝점이 되는 점의 번호(`axis` 안의 번호): 충격 기록은 첫 충격이 끝난 곳, 나머지는 x가 커지는 마지막 점."""
    return first_impact_end(axis.x, axis.y) if impact and x_kind == "time" else axis.x.size - 1


def _made(axis: AxisRows, last: int, x_kind: str, impact: bool, **about: object) -> tuple[CurveSeries, bool | None, int | None]:
    """`axis`의 처음부터 `last`번 점까지의 곡선과 파손 여부, 파손 직전 최고점의 원본 행 번호."""
    kind = AxisKind.DISPLACEMENT if x_kind == "displacement" else AxisKind.TIME
    unit = U.LENGTH if kind == AxisKind.DISPLACEMENT else U.TIME
    curve = CurveSeries(axis.x[: last + 1], axis.y[: last + 1], kind, AxisKind.FORCE, unit, U.FORCE, **about)  # type: ignore[arg-type]
    if impact and kind == AxisKind.TIME:                      # 충격 하중은 늘 0으로 돌아오므로 파손으로 읽지 않는다
        return curve, None, None
    failed, at = detect_failure(curve, FailureRule())
    return curve, failed, None if at is None else int(axis.rows[at])


def without_toe(axis: AxisRows, end: int) -> tuple[Toe, CurveSeries]:
    """원본 `end`번 행까지의 하중–변위 곡선에서 처음 휜 구간을 찾은 결과와 없앤 곡선(찾지 못했으면 그대로). 화면의 미리보기와 등록이
    같은 계산을 쓴다."""
    curve = _made(axis, int(np.searchsorted(axis.rows, end, side="right")) - 1, "displacement", False, source_sha256=None)[0]
    toe = find_toe(curve)
    return toe, remove_toe(curve, toe)


def build_curve(data: bytes, mapping: TableMapping, end_index: int | None, source_sha256: str, label: str,
                sniff: TableSniff | None = None, impact: bool = False, axis: AxisRows | None = None,
                toe: bool = False) -> tuple[CurveSeries, TrimInfo]:
    """`end_index` = 원본의 행 번호(None = 추천 끝점). `sniff`·`axis` = `data`를 이미 읽고 정리한 결과(없으면 여기서 한다), `impact` =
    `preview`와 같다. `toe` = 하중–변위 곡선의 처음 휜 구간을 찾아 없앤다(`domain/toe`)."""
    sniff = sniff_table(data) if sniff is None else sniff
    axis = read_axis(sniff, mapping) if axis is None else axis
    rec, longest = int(axis.rows[_end_point(axis, impact, mapping.x_kind)]), int(axis.rows[-1])
    end = rec if end_index is None else int(end_index)
    if end > longest:
        raise _invalid(f"끝점 {end}이 x가 커지는 마지막 점 {longest}을 넘는다", "end_index")
    first = int(axis.rows[MIN_POINTS - 1])
    if end < first:
        raise _invalid(f"끝점은 {first} 이상이어야 한다: {end}", "end_index")
    x_unit = U.LENGTH if mapping.x_kind == "displacement" else U.TIME
    used = int(np.searchsorted(axis.rows, end, side="right"))
    history = (
        f"import:{label}#{(source_sha256 or sha256_bytes(data))[:12]}",
        f"decode:{sniff.encoding}/{sniff.delimiter}",
        f"x:{mapping.x_column}[{mapping.x_unit}]*{mapping.sign_x}->{x_unit}",
        f"y:{mapping.y_column}[{mapping.y_unit}]*{mapping.sign_y}->{U.FORCE}",
        f"trim:0..{end}/{axis.n_raw}",
    )
    if used != end + 1 or axis.tied:                          # 원본의 행을 그대로 쓰지 않은 기록
        history += (f"x_order:{used}/{end + 1},tied={axis.tied},back={axis.back},empty={axis.empty}",)
    curve, failed, at = _made(axis, used - 1, mapping.x_kind, impact, source_sha256=source_sha256 or None, synthetic=False,
                              label=label, history=history)
    trim = TrimInfo(axis.n_raw, rec, end, at, failed)
    if toe and mapping.x_kind == "displacement":
        found = find_toe(curve)
        curve = remove_toe(curve, found)
        trim = replace(trim, toe=found.status, toe_mm=found.zero)
    return curve, trim


def read_axis(sniff: TableSniff, mapping: TableMapping) -> AxisRows:
    """단위를 바꾸고 x가 늘 커지게 정리한 점. 쓸 점이 없으면 INVALID_INPUT."""
    x, y = convert_columns(sniff, mapping)
    axis = increasing_rows(x, y)
    if axis is None:
        raise _invalid(axis_problem(x))
    return axis


def preview(data: bytes, mapping: TableMapping | None = None, prefer_x: str = "displacement",
            impact: bool = False, lowpass_hz: float = 0.0) -> TablePreview:
    """`impact` = 충격 기록(`TestKind.impact_record`): 첫 충격이 끝난 곳을 끝점으로 추천하고, 고칠 것이 있으면 경고 `Issue`로 알린다.
    `lowpass_hz` = 그 시험이 데이터를 거르는 주파수(`TestKind.lowpass_hz`)."""
    sniff = sniff_table(data)
    issues = [Issue(ErrorCode.INVALID_INPUT, "파일", n, "warning") for n in sniff.notes]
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
    axis = increasing_rows(x, y)
    if axis is None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, "데이터", axis_problem(x)))
        return TablePreview(sniff, used, x, y, None, tuple(issues))
    issues.extend(Issue(ErrorCode.INVALID_INPUT, "데이터", n, "warning") for n in axis_notes(axis, used.x_kind))
    end = _end_point(axis, impact, used.x_kind)
    rec = int(axis.rows[end])
    curve, failed, at = _made(axis, end, used.x_kind, impact, source_sha256=None)
    if impact and used.x_kind == "time":
        issues.extend(Issue(ErrorCode.INVALID_INPUT, "데이터", n, "warning")
                      for n in record_notes(curve.x, curve.y, lowpass_hz, axis.rows))
    return TablePreview(sniff, used, x, y, TrimInfo(axis.n_raw, rec, rec, at, failed), tuple(issues), axis)
