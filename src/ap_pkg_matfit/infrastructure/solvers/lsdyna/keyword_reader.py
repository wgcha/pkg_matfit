"""LS-DYNA 시험기(rig) 키워드 판독 (단계 8 Q1, 계약 stage8-chit.md §Q1).

- 블록 분할: `*` 줄 = 키워드(대문자, 첫 토큰), 다음 키워드 전까지 데이터. `$` 줄은 주석(블록에 보존).
  원본 줄 바이트·줄끝은 블록에 그대로 둔다(작성기 `rig_writer`가 이 블록을 그대로 다시 쓴다).
- 필드: 줄에 `,`가 있으면 쉼표 자유 형식, 아니면 고정폭(기본 10, `*NODE` = i8+3×e16, `*ELEMENT_SOLID` = i8).
- `*PARAMETER`(R·I·C)를 먼저 모아 필드의 `&이름`·`-&이름`을 값으로 바꾼다(이슈 #19). `*PARAMETER_EXPRESSION`은
  계산하지 않는다: 실수 필드는 빈 값(None)과 경고, 정수 필드는 `INVALID_INPUT`. 원본 블록은 그대로 보존한다.
- `*NODE`·`*ELEMENT_SOLID`는 NumPy 고정폭 일괄 변환(9 MB·16만 줄이 수 초 안). 변환 실패 줄만 파이썬으로
  다시 읽어 줄 번호를 detail에 담아 `INVALID_INPUT`.
- `RigMesh.conn`은 LS-DYNA 슬롯 패턴을 유지한다: hex8 n1..n8, penta6 n1 n2 n3 n4 n5 n5 n6 n6, tet4
  n1 n2 n3 n4 n4 n4 n4 n4, tet10 n1..n10. 빈칸(0) = −1.
"""
from __future__ import annotations

import contextlib
import re
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING

import numpy as np

from ap_pkg_matfit.application.ports import RigFixedReport, RigReadResult
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.labels import internal_error
from ap_pkg_matfit.domain.rig import (
    ELEMENT_KINDS, Bbox, IdUse, RigConfig, RigContact, RigCrossSection, RigMaterial, RigMesh, RigModel, RigPart, RigSet,
)

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.chit_spec import RigRecipe
    from ap_pkg_matfit.domain.dupont_spec import TapeImpactRecipe
    from ap_pkg_matfit.domain.mesh import MeshResult

MAX_INCLUDE_DEPTH = 3
STANDIN_MARK = "$ MATFIT STANDIN RIG"

HEADER_ROW_RE = re.compile(
    r"^\$\s+(\d+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+"
    r"\[\s*(-?[\d.]+),\s*(-?[\d.]+)\]\s+\[\s*(-?[\d.]+),\s*(-?[\d.]+)\]\s+\[\s*(-?[\d.]+),\s*(-?[\d.]+)\]")

_ELASTIC_LIKE = frozenset({"*MAT_ELASTIC", "*MAT_001", "*MAT_RIGID", "*MAT_020"})
_PART_EXTRA_CARDS = {"CONTACT": 1, "PRINT": 1, "INERTIA": 3}
_ID_KINDS = ("node", "element", "part", "mid", "secid", "set", "contact")
_SPACE, _ZERO = 32, 48


# ---------------------------------------------------------------- 블록

@dataclass(slots=True)
class Block:
    keyword: str            # 대문자 첫 토큰("" = 첫 키워드 앞 머리)
    head: bytes             # 키워드 줄 원본(머리 블록은 b"")
    lines: list[bytes]      # 키워드 줄 뒤 원본 줄(줄끝 포함)
    src: str
    line0: int              # 키워드 줄의 1-기반 줄 번호(머리 블록 0). lines[i]는 line0 + 1 + i

    def lineno(self, i: int) -> int:
        return self.line0 + 1 + i

    def data_idx(self, *, skip_blank: bool = False) -> list[int]:
        if skip_blank:
            return [i for i, ln in enumerate(self.lines) if ln[:1] != b"$" and ln.strip()]
        return [i for i, ln in enumerate(self.lines) if ln[:1] != b"$"]

    def comments(self) -> list[str]:
        return [_text(ln) for ln in self.lines if ln[:1] == b"$"]


def _text(ln: bytes) -> str:
    return ln.decode("latin-1").rstrip("\r\n")


def invalid(msg: str, src: str = "", line: int | None = None, **extra: str) -> MatfitError:
    detail: list[tuple[str, str]] = []
    if src:
        detail.append(("source", src))
    if line is not None:
        detail.append(("line", str(line)))
    detail.extend(sorted(extra.items()))
    where = f" ({src}:{line})" if line is not None else ""
    return MatfitError(ErrorCode.INVALID_INPUT, msg + where, detail=tuple(detail))


def _keyword_name(ln: bytes, src: str, lineno: int) -> str:
    s = _text(ln).strip().upper()
    tokens = s.split()
    name = tokens[0] if tokens else "*"
    if name.endswith("+") or name.endswith("%") or (name == "*KEYWORD" and "LONG=Y" in s.replace(" ", "")):
        raise invalid(f"긴 형식 미지원: {s}", src, lineno)
    if name.endswith("-"):
        name = name[:-1]
    return name


def split_blocks(data: bytes, src: str) -> list[Block]:
    """한 파일을 블록으로 나눈다. `*END` 뒤 줄은 `*END` 블록에 붙어 무시된다."""
    blocks: list[Block] = []
    cur = Block("", b"", [], src, 0)
    ended = False
    for i, ln in enumerate(data.splitlines(keepends=True), 1):
        if not ended and ln[:1] == b"*":
            blocks.append(cur)
            cur = Block(_keyword_name(ln, src, i), ln, [], src, i)
            ended = cur.keyword == "*END"
        else:
            cur.lines.append(ln)
    blocks.append(cur)
    return [b for b in blocks if b.keyword or b.lines]


def _norm_name(name: str) -> str:
    s = name.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def load_blocks(data: bytes, name: str, includes: Mapping[str, bytes]
                ) -> tuple[list[Block], tuple[tuple[str, str], ...]]:
    """주 파일 + `*INCLUDE`를 펼친 블록 목록(`*INCLUDE` 블록 자리에 포함 파일 블록)과 (이름, sha256)."""
    table: dict[str, tuple[str, bytes]] = {}
    for k, v in includes.items():
        n = _norm_name(k)
        table.setdefault(n, (n, v))
        table.setdefault(n.rsplit("/", 1)[-1], (n, v))
    used: dict[str, str] = {}

    def expand(blob: bytes, src: str, depth: int) -> list[Block]:
        out: list[Block] = []
        for b in split_blocks(blob, src):
            if b.keyword != "*INCLUDE":
                out.append(b)
                continue
            for i in b.data_idx(skip_blank=True):
                ref = _norm_name(_text(b.lines[i]))
                if depth + 1 > MAX_INCLUDE_DEPTH:
                    raise invalid(f"*INCLUDE 깊이 {MAX_INCLUDE_DEPTH} 초과: {ref}", src, b.lineno(i))
                hit = table.get(ref) or table.get(ref.rsplit("/", 1)[-1])
                if hit is None:
                    raise MatfitError(ErrorCode.NOT_FOUND, f"*INCLUDE 파일 없음: {ref} ({src}:{b.lineno(i)})",
                                      detail=(("source", src), ("line", str(b.lineno(i))), ("include", ref)))
                used[hit[0]] = sha256_bytes(hit[1])
                out.extend(expand(hit[1], hit[0], depth + 1))
        return out

    blocks = expand(data, name, 0)
    return blocks, tuple(sorted(used.items()))


# ---------------------------------------------------------------- 필드 변환

def fields(ln: bytes, widths: tuple[int, ...] | int, n: int = 8) -> list[str]:
    s = _text(ln)
    if "," in s:
        return [f.strip() for f in s.split(",")]
    ws = (widths,) * n if isinstance(widths, int) else widths
    out: list[str] = []
    p = 0
    for w in ws:
        out.append(s[p:p + w].strip())
        p += w
    return out


# 판독 중인 덱의 *PARAMETER 표: 대문자 이름 → 값(EXPRESSION 등 계산하지 않은 것은 None)
_PARAMS: ContextVar[Mapping[str, float | int | str | None]] = ContextVar("lsdyna_params", default=MappingProxyType({}))
_PARAM_TYPES = {"R": float, "I": int, "C": str}


@contextlib.contextmanager
def params_scope(params: Mapping[str, float | int | str | None]) -> Iterator[None]:
    token = _PARAMS.set(params)
    try:
        yield
    finally:
        _PARAMS.reset(token)


def _param_ref(s: str, src: str, line: int) -> tuple[bool, float | int | str | None]:
    """`&이름`·`-&이름`이면 (True, 값). 정의되지 않은 이름은 INVALID_INPUT."""
    neg = s.startswith("-&")
    if not (neg or s.startswith("&")):
        return False, None
    name = s[2:] if neg else s[1:]
    table = _PARAMS.get()
    key = name.strip().upper()
    if key not in table:
        raise invalid(f"정의되지 않은 *PARAMETER 참조 {s!r}", src, line, field=s)
    v = table[key]
    if isinstance(v, str):
        raise invalid(f"문자 *PARAMETER를 숫자 필드에 썼다 {s!r}", src, line, field=s)
    if v is None:
        return True, None
    return True, -v if neg else v


def to_int(s: str, src: str, line: int) -> int:
    if not s:
        return 0
    ref, pv = _param_ref(s, src, line)
    if ref:
        if pv is None or float(pv) != int(pv):
            raise invalid(f"정수 필드의 *PARAMETER 값을 정할 수 없다 {s!r}", src, line, field=s)
        return int(pv)
    try:
        return int(s)
    except ValueError:
        pass
    try:
        v = float(s)
    except ValueError:
        raise invalid(f"정수 형식 오류 {s!r}", src, line, field=s) from None
    if not np.isfinite(v) or v != int(v):
        raise invalid(f"정수 형식 오류 {s!r}", src, line, field=s)
    return int(v)


def to_float(s: str, src: str, line: int) -> float | None:
    if not s:
        return None
    ref, pv = _param_ref(s, src, line)
    if ref:
        return None if pv is None else float(pv)
    try:
        return float(s)
    except ValueError:
        raise invalid(f"실수 형식 오류 {s!r}", src, line, field=s) from None


def _field(fs: list[str], k: int) -> str:
    return fs[k] if k < len(fs) else ""


def _matrix(lines: list[bytes], width: int) -> np.ndarray:
    buf = b"".join(ln.rstrip(b"\r\n").ljust(width)[:width] for ln in lines)
    return np.frombuffer(buf, dtype=np.uint8).reshape(len(lines), width)


def _cols(mat: np.ndarray, start: int, k: int, w: int, dtype: type) -> np.ndarray:
    """mat[:, start : start+k·w]를 (n, k) 숫자로. 빈칸 = 0. 실패 → ValueError."""
    n = mat.shape[0]
    sub = np.array(mat[:, start:start + k * w]).reshape(n, k, w)
    blank = (sub == _SPACE).all(axis=2)
    if blank.any():
        last = sub[..., w - 1]
        last[blank] = _ZERO
    s = sub.reshape(n * k, w).view(f"S{w}").reshape(n * k)
    return s.astype(dtype).reshape(n, k)


def _cols_checked(mat: np.ndarray, start: int, k: int, w: int, dtype: type,
                  block: Block, idx: list[int]) -> np.ndarray:
    try:
        return _cols(mat, start, k, w, dtype)
    except (ValueError, OverflowError):
        pass
    conv = to_int if dtype is np.int64 else to_float
    out = np.zeros((mat.shape[0], k), dtype=dtype)
    for r in range(mat.shape[0]):
        row = bytes(mat[r]).decode("latin-1")
        for c in range(k):
            s = row[start + c * w:start + (c + 1) * w].strip()
            v = conv(s, block.src, block.lineno(idx[r]))
            out[r, c] = 0 if v is None else v
    return out


# ---------------------------------------------------------------- 판독 결과(내부)

@dataclass(slots=True)
class PartRec:
    pid: int
    name: str
    secid: int
    mid: int
    block: int
    entry: tuple[int, ...]           # 블록 안 줄 인덱스(앞 주석 포함)


@dataclass(slots=True)
class SetRec:
    kind: str                        # "part" | "node" | "segment"
    sid: int
    name: str
    block: int
    members: list[int]               # part: PID, node: NID, segment: 세그먼트 절점 모두
    member_lines: list[int]          # 멤버 데이터 줄 인덱스
    segments: list[tuple[int, ...]]  # segment 세트만: 줄별 절점(0 제외)
    title_lines: int                 # _TITLE 제목 줄 수(0/1)
    parsed: bool = True


@dataclass(slots=True)
class ContactRec:
    cid: int
    keyword: str
    title: str
    surfa: int
    surfb: int
    surfa_type: int
    surfb_type: int
    block: int


@dataclass(slots=True)
class CnrbRec:
    pid: int
    nsid: int
    block: int
    line: int


@dataclass(slots=True)
class NodeChunk:
    block: int
    lines: np.ndarray                # 블록 안 줄 인덱스
    ids: np.ndarray
    xyz: np.ndarray


@dataclass(slots=True)
class ElemChunk:
    block: int
    line_a: np.ndarray
    line_b: np.ndarray               # 2카드의 절점 줄(1줄 형식 −1)
    ids: np.ndarray
    pids: np.ndarray
    conn: np.ndarray                 # (M, 10), 빈칸 −1
    kinds: np.ndarray


@dataclass(slots=True)
class RigDeck:
    blocks: list[Block]
    includes: tuple[tuple[str, str], ...]
    parts: dict[int, PartRec] = field(default_factory=dict)
    materials: dict[int, RigMaterial] = field(default_factory=dict)
    secids: set[int] = field(default_factory=set)
    sets: dict[tuple[str, int], SetRec] = field(default_factory=dict)
    contacts: list[ContactRec] = field(default_factory=list)
    cnrbs: list[CnrbRec] = field(default_factory=list)
    controls: list[str] = field(default_factory=list)
    end_time: float | None = None
    header: dict[int, tuple[int, int, Bbox]] = field(default_factory=dict)
    standin: bool = False
    node_chunks: list[NodeChunk] = field(default_factory=list)
    elem_chunks: list[ElemChunk] = field(default_factory=list)
    unparsed_parts: set[int] = field(default_factory=set)       # 옵션 미해석 *PART_* 블록
    issues: list[Issue] = field(default_factory=list)
    params: dict[str, float | int | str | None] = field(default_factory=dict)   # *PARAMETER 표(이슈 #19)
    cross_sections: list[RigCrossSection] = field(default_factory=list)

    def warn(self, path: str, msg: str) -> None:
        self.issues.append(Issue(ErrorCode.INVALID_INPUT, path, msg, "warning"))

    # 메쉬 합치기
    def mesh_arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        def cat(chunks: list, attr: str, shape: tuple[int, ...], dtype: type) -> np.ndarray:
            arrs = [getattr(c, attr) for c in chunks]
            return np.concatenate(arrs) if arrs else np.zeros(shape, dtype=dtype)
        return (cat(self.node_chunks, "ids", (0,), np.int64), cat(self.node_chunks, "xyz", (0, 3), np.float64),
                cat(self.elem_chunks, "ids", (0,), np.int64), cat(self.elem_chunks, "pids", (0,), np.int64),
                cat(self.elem_chunks, "conn", (0, 10), np.int64), cat(self.elem_chunks, "kinds", (0,), np.int8))


# ---------------------------------------------------------------- 키워드별 판독

def _title_suffix(kw: str) -> bool:
    return kw.endswith("_TITLE")


def _hm_name(block: Block, tag: str, idw: int) -> str:
    """`$HMNAME <tag><id 폭 idw><name>` 주석의 이름."""
    prefix = f"$HMNAME {tag}"
    for c in block.comments():
        if c.startswith(prefix) and not (tag == "SETS" and c.startswith("$HMNAME SETSEGMENT")):
            return c[len(prefix) + idw:].strip()
    return ""


def _parse_part(deck: RigDeck, bi: int, b: Block) -> None:
    opts = b.keyword[len("*PART"):].lstrip("_")
    extra = 0
    known = True
    for o in [t for t in opts.split("_") if t]:
        if o in _PART_EXTRA_CARDS:
            extra += _PART_EXTRA_CARDS[o]
        else:
            known = False
    data = b.data_idx()
    per = 2 + extra
    if not known:
        deck.warn(f"keywords.{b.keyword}", f"{b.keyword} 옵션 미해석: 첫 파트만 읽는다 ({b.src}:{b.line0})")
        per = len(data)
    start = 0
    k = 0
    while k + 2 <= len(data):
        group = data[k:k + per]
        title = _text(b.lines[group[0]]).strip()
        ln = b.lineno(group[1])
        fs = fields(b.lines[group[1]], 10)
        pid = to_int(_field(fs, 0), b.src, ln)
        rec = PartRec(pid, title, to_int(_field(fs, 1), b.src, ln), to_int(_field(fs, 2), b.src, ln), bi,
                      tuple(range(start, group[-1] + 1)))
        if pid in deck.parts:
            deck.warn(f"parts.{pid}", f"PID {pid} 중복 정의 ({b.src}:{ln})")
        deck.parts[pid] = rec
        if not known:
            deck.unparsed_parts.add(pid)
            break
        start = group[-1] + 1
        k += per


def _parse_section(deck: RigDeck, b: Block) -> None:
    data = [i for i in b.data_idx() if b.lines[i].strip()]
    if _title_suffix(b.keyword):
        cards = data[1::2]
    elif b.keyword.startswith("*SECTION_SOLID"):
        cards = data
    else:
        cards = data[:1]
    for i in cards:
        fs = fields(b.lines[i], 10)
        sid = to_int(_field(fs, 0), b.src, b.lineno(i))
        if sid:
            deck.secids.add(sid)


def _parse_mat(deck: RigDeck, b: Block) -> None:
    if b.keyword.startswith("*MAT_ADD_"):
        return
    data = b.data_idx()
    titled = _title_suffix(b.keyword)
    if len(data) < (2 if titled else 1):
        return
    title = _text(b.lines[data[0]]).strip() if titled else _hm_name(b, "MATERIAL", 10)
    i = data[1] if titled else data[0]
    fs = fields(b.lines[i], 10)
    ln = b.lineno(i)
    mid = to_int(_field(fs, 0), b.src, ln)
    base = b.keyword[:-len("_TITLE")] if titled else b.keyword
    ro = e = pr = None
    if base in _ELASTIC_LIKE:
        ro, e, pr = (to_float(_field(fs, k), b.src, ln) for k in (1, 2, 3))
    if mid in deck.materials:
        deck.warn(f"materials.{mid}", f"MID {mid} 중복 정의 ({b.src}:{ln})")
    deck.materials[mid] = RigMaterial(mid, b.keyword, title, ro, e, pr)


def _set_kind(kw: str) -> str | None:
    for k, tag in (("part", "*SET_PART"), ("node", "*SET_NODE"), ("segment", "*SET_SEGMENT")):
        if kw.startswith(tag):
            return k
    return None


def _parse_set(deck: RigDeck, bi: int, b: Block) -> None:
    kind = _set_kind(b.keyword)
    if kind is None:
        return
    base = b.keyword[:-len("_TITLE")] if _title_suffix(b.keyword) else b.keyword
    titled = 1 if _title_suffix(b.keyword) else 0
    data = [i for i in b.data_idx() if b.lines[i].strip()]
    if len(data) < 1 + titled:
        return
    head = data[titled]
    sid = to_int(_field(fields(b.lines[head], 10), 0), b.src, b.lineno(head))
    if titled:
        name = _text(b.lines[data[0]]).strip()
    else:
        name = _hm_name(b, "SETSEGMENT", 8) if kind == "segment" else ""
        name = name or _hm_name(b, "SETS", 8)
    parsed = base in ("*SET_PART_LIST", "*SET_NODE_LIST", "*SET_SEGMENT")
    rec = SetRec(kind, sid, name, bi, [], [], [], titled, parsed)
    if parsed:
        for i in data[titled + 1:]:
            fs = fields(b.lines[i], 10)
            ln = b.lineno(i)
            if kind == "segment":
                seg = tuple(v for v in (to_int(_field(fs, k), b.src, ln) for k in range(4)) if v)
                rec.segments.append(seg)
                rec.members.extend(seg)
            else:
                rec.members.extend(v for v in (to_int(f, b.src, ln) for f in fs[:8]) if v)
            rec.member_lines.append(i)
    if (kind, sid) in deck.sets:
        deck.warn(f"sets.{kind}.{sid}", f"{kind} 세트 {sid} 중복 정의 ({b.src}:{b.line0})")
    deck.sets[(kind, sid)] = rec


def _parse_contact(deck: RigDeck, bi: int, b: Block) -> None:
    data = b.data_idx()
    kw = b.keyword
    k = 0
    cid, title = 0, ""
    tokens = kw.split("_")
    if "ID" in tokens or "TITLE" in tokens:
        if not data:
            return
        s = _text(b.lines[data[0]])
        if "," in s:
            fs = [f.strip() for f in s.split(",")]
            cid, title = to_int(_field(fs, 0), b.src, b.lineno(data[0])), _field(fs, 1)
        else:
            cid, title = to_int(s[:10].strip(), b.src, b.lineno(data[0])), s[10:80].strip()
        k = 1
    if "_MPP" in kw and k < len(data):
        more = _text(b.lines[data[k]]).rstrip().endswith("&")
        k += 2 if more else 1
    if k >= len(data):
        deck.warn(f"contacts.{cid}", f"{kw} 카드 1 없음 ({b.src}:{b.line0})")
        return
    fs = fields(b.lines[data[k]], 10)
    ln = b.lineno(data[k])
    sa, sb, ta, tb = (to_int(_field(fs, j), b.src, ln) for j in range(4))
    deck.contacts.append(ContactRec(cid, kw, title, sa, sb, ta, tb, bi))


def _parse_cross_section(deck: RigDeck, b: Block) -> None:
    """`*DATABASE_CROSS_SECTION_PLANE(_ID)`: 단면 평면(정보용). 판독 실패는 경고로만 남긴다."""
    data = b.data_idx(skip_blank=True)
    k, csid, title = 0, 0, ""
    if "_ID" in b.keyword:
        if not data:
            return
        s = _text(b.lines[data[0]])
        if "," in s:
            fs = [f.strip() for f in s.split(",")]
            csid, title = to_int(_field(fs, 0), b.src, b.lineno(data[0])), _field(fs, 1)
        else:
            csid, title = to_int(s[:10].strip(), b.src, b.lineno(data[0])), s[10:80].strip()
        k = 1
    if k + 1 >= len(data):
        deck.warn(f"cross_sections.{csid}", f"{b.keyword} 카드 부족 ({b.src}:{b.line0})")
        return
    c1, c2 = fields(b.lines[data[k]], 10), fields(b.lines[data[k + 1]], 10)
    l1, l2 = b.lineno(data[k]), b.lineno(data[k + 1])
    psid = to_int(_field(c1, 0), b.src, l1)
    vals = [to_float(_field(c1, j), b.src, l1) for j in range(1, 7)] + \
           [to_float(_field(c2, j), b.src, l2) for j in range(3)]
    deck.cross_sections.append(RigCrossSection(csid, title, psid, tuple(0.0 if v is None else v for v in vals)))


def _parse_cnrb(deck: RigDeck, bi: int, b: Block) -> None:
    if b.keyword != "*CONSTRAINED_NODAL_RIGID_BODY":
        return
    for i in b.data_idx(skip_blank=True):
        fs = fields(b.lines[i], 10)
        ln = b.lineno(i)
        deck.cnrbs.append(CnrbRec(to_int(_field(fs, 0), b.src, ln), to_int(_field(fs, 2), b.src, ln), bi, i))


def _parse_nodes(deck: RigDeck, bi: int, b: Block) -> None:
    idx = b.data_idx(skip_blank=True)
    if not idx:
        return
    raw = [b.lines[i] for i in idx]
    if any(b"," in ln for ln in raw):
        ids = np.zeros(len(raw), dtype=np.int64)
        xyz = np.zeros((len(raw), 3), dtype=np.float64)
        for r, (i, ln) in enumerate(zip(idx, raw)):
            fs = fields(ln, (8, 16, 16, 16))
            no = b.lineno(i)
            ids[r] = to_int(_field(fs, 0), b.src, no)
            xyz[r] = [to_float(_field(fs, k), b.src, no) or 0.0 for k in (1, 2, 3)]
    else:
        mat = _matrix(raw, 56)
        ids = _cols_checked(mat, 0, 1, 8, np.int64, b, idx)[:, 0]
        xyz = _cols_checked(mat, 8, 3, 16, np.float64, b, idx)
    deck.node_chunks.append(NodeChunk(bi, np.asarray(idx, dtype=np.int64), ids, xyz))


def _parse_elements(deck: RigDeck, bi: int, b: Block) -> None:
    idx = b.data_idx(skip_blank=True)
    if not idx:
        return
    raw = [b.lines[i] for i in idx]
    first = _text(raw[0])
    comma = any(b"," in ln for ln in raw)
    if comma:
        two_card = len([f for f in first.split(",") if f.strip()]) <= 2
    else:
        two_card = len(first.rstrip()) <= 16
    if two_card and len(idx) % 2:
        raise invalid("*ELEMENT_SOLID 2카드 형식의 줄 수가 홀수", b.src, b.lineno(idx[-1]))
    if two_card:
        ia, ib = idx[0::2], idx[1::2]
        ra, rb = raw[0::2], raw[1::2]
    else:
        ia, ib, ra, rb = idx, [], raw, []
    m = len(ia)
    conn = np.full((m, 10), -1, dtype=np.int64)
    if comma:
        ids = np.zeros(m, dtype=np.int64)
        pids = np.zeros(m, dtype=np.int64)
        for r in range(m):
            fa = fields(ra[r], 8, 10)
            no = b.lineno(ia[r])
            ids[r], pids[r] = to_int(_field(fa, 0), b.src, no), to_int(_field(fa, 1), b.src, no)
            if two_card:
                fb = fields(rb[r], 8, 10)
                nos = [to_int(_field(fb, k), b.src, b.lineno(ib[r])) for k in range(10)]
            else:
                nos = [to_int(_field(fa, k), b.src, no) for k in range(2, 10)]
            conn[r, :len(nos)] = nos
    else:
        mat_a = _matrix(ra, 16 if two_card else 80)
        head = _cols_checked(mat_a, 0, 2, 8, np.int64, b, ia)
        ids, pids = head[:, 0].copy(), head[:, 1].copy()
        if two_card:
            conn[:, :10] = _cols_checked(_matrix(rb, 80), 0, 10, 8, np.int64, b, ib)
        else:
            conn[:, :8] = _cols_checked(mat_a, 16, 8, 8, np.int64, b, ia)
    conn[conn <= 0] = -1
    # 서로 다른 절점 수로 종류 판별: 4 tet4, 6 penta6, 8 hex8, 10 tet10
    s = np.sort(conn, axis=1)
    new = np.ones_like(s, dtype=bool)
    new[:, 1:] = s[:, 1:] != s[:, :-1]
    nd = ((s > 0) & new).sum(axis=1)
    kinds = np.full(m, -1, dtype=np.int8)
    for code, n in ((0, 8), (1, 6), (2, 4), (3, 10)):
        kinds[nd == n] = code
    bad = np.flatnonzero(kinds < 0)
    if bad.size:
        r = int(bad[0])
        raise invalid(f"지원하지 않는 요소 절점 패턴(서로 다른 절점 {int(nd[r])}개, 요소 {int(ids[r])})",
                      b.src, b.lineno(ia[r]))
    tet4 = kinds == 2
    if tet4.any():
        conn[tet4, 4:8] = conn[tet4, 3:4]
        conn[tet4, 8:] = -1
    deck.elem_chunks.append(ElemChunk(bi, np.asarray(ia, dtype=np.int64),
                                      np.asarray(ib if two_card else [-1] * m, dtype=np.int64),
                                      ids, pids, conn, kinds))


def _parse_header_comments(deck: RigDeck, b: Block) -> None:
    for ln in b.lines:
        if ln[:1] != b"$":
            continue
        s = _text(ln)
        if s.startswith(STANDIN_MARK):
            deck.standin = True
            continue
        m = HEADER_ROW_RE.match(s)
        if m:
            g = m.groups()
            x0, x1, y0, y1, z0, z1 = (float(v) for v in g[6:12])
            deck.header[int(g[0])] = (int(g[4]), int(g[5]), Bbox((x0, y0, z0), (x1, y1, z1)))


def _parse_param_value(typ: str, raw: str, src: str, line: int) -> float | int | str:
    if typ == "C":
        return raw
    try:
        v = float(raw)
    except ValueError:
        raise invalid(f"*PARAMETER 값 형식 오류 {raw!r}", src, line, field=raw) from None
    if typ == "I":
        if not np.isfinite(v) or v != int(v):
            raise invalid(f"*PARAMETER 정수 값 형식 오류 {raw!r}", src, line, field=raw)
        return int(v)
    return v


def _param_pairs(ln: bytes) -> list[tuple[str, str]]:
    """한 줄의 (PRMR, VAL) 쌍. 고정폭은 10+10자 4쌍, 쉼표 형식은 `R NAME,VAL` 또는 `R,NAME,VAL`."""
    s = _text(ln)
    if "," in s:
        toks = [t.strip() for t in s.split(",") if t.strip()]
        out: list[tuple[str, str]] = []
        k = 0
        while k + 1 < len(toks):
            if toks[k].upper() in _PARAM_TYPES and k + 2 < len(toks):     # `R,NAME,VAL`
                out.append((toks[k] + " " + toks[k + 1], toks[k + 2]))
                k += 3
            else:                                                          # `R NAME,VAL`
                out.append((toks[k], toks[k + 1]))
                k += 2
        return out
    return [(s[p:p + 10], s[p + 10:p + 20]) for p in range(0, 80, 20) if s[p:p + 20].strip()]


def collect_params(blocks: list[Block], deck: RigDeck | None = None) -> dict[str, float | int | str | None]:
    """`*PARAMETER[_LOCAL…]`·`*PARAMETER_EXPRESSION` → 표. 뒤 정의가 앞을 덮는다."""
    table: dict[str, float | int | str | None] = {}
    for b in blocks:
        kw = b.keyword
        if not kw.startswith("*PARAMETER") or kw.startswith("*PARAMETER_DUPLICATION") \
                or kw.startswith("*PARAMETER_TYPE"):
            continue
        expr = kw.startswith("*PARAMETER_EXPRESSION")
        for i in b.data_idx(skip_blank=True):
            line = b.lineno(i)
            pairs = [(_text(b.lines[i])[:10], "")] if expr else _param_pairs(b.lines[i])
            for prmr, raw in pairs:
                p = prmr.strip()
                if not p:
                    continue
                typ, nm = p[0].upper(), p[1:].strip().upper()
                if typ not in _PARAM_TYPES:     # 형식 글자가 없으면 실수(R)로 본다
                    typ, nm = "R", p.upper()
                if not nm:
                    raise invalid(f"*PARAMETER 이름 없음 {prmr!r}", b.src, line)
                if expr:
                    table[nm] = None
                    if deck is not None:
                        deck.warn(f"parameters.{nm}", f"{kw} {nm}은 계산하지 않는다: 참조한 실수 값은 비워 둔다 "
                                  f"({b.src}:{line})")
                else:
                    table[nm] = _parse_param_value(typ, raw.strip(), b.src, line)
    return table


def parse_deck(data: bytes, name: str, includes: Mapping[str, bytes]) -> RigDeck:
    blocks, used = load_blocks(data, name, includes)
    deck = RigDeck(blocks, used)
    deck.params = collect_params(blocks, deck)
    with params_scope(deck.params):
        _parse_blocks(deck, blocks)
    return deck


def _parse_blocks(deck: RigDeck, blocks: list[Block]) -> None:
    for bi, b in enumerate(blocks):
        kw = b.keyword
        if kw in ("", "*KEYWORD", "*COMMENT") or kw.startswith("*TITLE"):
            _parse_header_comments(deck, b)
        if kw == "*NODE":
            _parse_nodes(deck, bi, b)
        elif kw in ("*ELEMENT_SOLID", "*ELEMENT_SOLID_TET4TOTET10"):
            _parse_elements(deck, bi, b)
        elif kw.startswith("*ELEMENT_SOLID"):
            deck.warn(f"keywords.{kw}", f"{kw} 읽지 않음(보존만) ({b.src}:{b.line0})")
        elif kw == "*PART" or kw.startswith("*PART_"):
            _parse_part(deck, bi, b)
        elif kw.startswith("*SECTION_"):
            _parse_section(deck, b)
        elif kw.startswith("*MAT_"):
            _parse_mat(deck, b)
        elif kw.startswith("*SET_"):
            _parse_set(deck, bi, b)
        elif kw.startswith("*CONTACT_"):
            _parse_contact(deck, bi, b)
        elif kw.startswith("*CONSTRAINED_NODAL_RIGID_BODY"):
            _parse_cnrb(deck, bi, b)
        elif kw in ("*DATABASE_CROSS_SECTION_PLANE", "*DATABASE_CROSS_SECTION_PLANE_ID"):
            _parse_cross_section(deck, b)
        elif kw.startswith("*CONTROL_"):
            if kw not in deck.controls:
                deck.controls.append(kw)
            if kw == "*CONTROL_TERMINATION":
                d = b.data_idx(skip_blank=True)
                if d:
                    deck.end_time = to_float(_field(fields(b.lines[d[0]], 10), 0), b.src, b.lineno(d[0]))
        elif kw.startswith("*INCLUDE"):
            deck.warn(f"keywords.{kw}", f"{kw} 미지원(보존만) ({b.src}:{b.line0})")


# ---------------------------------------------------------------- 요약 조립

def _member(sorted_ids: np.ndarray, values: np.ndarray) -> np.ndarray:
    """values의 각 값이 정렬 배열 sorted_ids에 있는지."""
    if sorted_ids.size == 0:
        return np.zeros(values.shape, dtype=bool)
    pos = np.minimum(np.searchsorted(sorted_ids, values), sorted_ids.size - 1)
    return sorted_ids[pos] == values


def _id_use(kind: str, ids: np.ndarray | set[int], keep_ids: bool) -> IdUse:
    arr = np.unique(np.fromiter(ids, dtype=np.int64) if isinstance(ids, set) else np.asarray(ids, np.int64))
    arr = arr[arr > 0]
    if arr.size == 0:
        return IdUse(kind, 0, 0, 0)  # type: ignore[arg-type]
    return IdUse(kind, int(arr[0]), int(arr[-1]), int(arr.size),  # type: ignore[arg-type]
                 tuple(int(v) for v in arr) if keep_ids else ())


def build_model(deck: RigDeck, data: bytes, name: str) -> RigReadResult:
    node_ids, xyz, eids, epids, conn, kinds = deck.mesh_arrays()
    # 중복·참조 검사
    if node_ids.size:
        u, c = np.unique(node_ids, return_counts=True)
        if (c > 1).any():
            raise invalid(f"절점 ID 중복: {int(u[c > 1][0])}", name)
    if eids.size:
        u, c = np.unique(eids, return_counts=True)
        if (c > 1).any():
            raise invalid(f"요소 ID 중복: {int(u[c > 1][0])}", name)
    order = np.argsort(node_ids, kind="stable")
    sorted_ids = node_ids[order]
    if conn.size:
        ref = np.unique(conn[conn > 0])
        ok = _member(sorted_ids, ref)
        if not ok.all():
            raise invalid(f"요소가 정의되지 않은 절점 {int(ref[~ok][0])}을 참조", name)

    # 파트별 메쉬 통계
    stats: dict[int, tuple[int, int, tuple[str, ...], Bbox]] = {}
    if eids.size:
        eorder = np.argsort(epids, kind="stable")
        up, starts = np.unique(epids[eorder], return_index=True)
        ends = np.append(starts[1:], eorder.size)
        for pid, s, e in zip(up.tolist(), starts.tolist(), ends.tolist()):
            sel = eorder[s:e]
            sub = conn[sel]
            nids = np.unique(sub[sub > 0])
            pts = xyz[order[np.searchsorted(sorted_ids, nids)]]
            ks = tuple(ELEMENT_KINDS[k] for k in np.unique(kinds[sel]).tolist())
            bb = Bbox(tuple(float(v) for v in pts.min(axis=0)),  # type: ignore[arg-type]
                      tuple(float(v) for v in pts.max(axis=0)))  # type: ignore[arg-type]
            stats[int(pid)] = (int(sel.size), int(nids.size), ks, bb)
        for pid in sorted(set(stats) - set(deck.parts)):
            deck.warn(f"elements.pid.{pid}", f"요소의 PID {pid}에 *PART 없음")

    parts: list[RigPart] = []
    for pid in sorted(deck.parts):
        p = deck.parts[pid]
        if pid in stats:
            ne, nn, ks, bb = stats[pid]
            parts.append(RigPart(pid, p.name, p.secid, p.mid, ne, nn, ks, bb, "mesh"))  # type: ignore[arg-type]
        elif pid in deck.header:
            ne, nn, bb = deck.header[pid]
            parts.append(RigPart(pid, p.name, p.secid, p.mid, ne, nn, (), bb, "header"))
        else:
            parts.append(RigPart(pid, p.name, p.secid, p.mid, 0, 0, (), None, "none"))
            if not node_ids.size:
                deck.warn(f"parts.{pid}.bbox", f"파트 {pid} bbox 없음(메쉬·머리 표 모두 없음)")
    has_mesh = bool(parts) and all(pid in stats for pid in deck.parts)

    # 참조 누락 경고
    part_ids = set(deck.parts) | {c.pid for c in deck.cnrbs}
    for (kind, sid), s in sorted(deck.sets.items()):
        if kind == "part":
            miss = sorted(set(s.members) - part_ids)
            if miss:
                deck.warn(f"sets.part.{sid}", f"파트 세트 {sid}가 시험기에 없는 PID {miss} 참조")
        elif node_ids.size and s.members:
            mem = np.unique(np.asarray(s.members, dtype=np.int64))
            ok = _member(sorted_ids, mem)
            if not ok.all():
                deck.warn(f"sets.{kind}.{sid}", f"{kind} 세트 {sid}가 없는 절점 {int((~ok).sum())}개 참조")
    set_keys = set(deck.sets)
    for c in deck.contacts:
        for surf, typ in ((c.surfa, c.surfa_type), (c.surfb, c.surfb_type)):
            kind = {0: "segment", 2: "part", 6: "part", 4: "node"}.get(typ)
            if kind and surf and (kind, surf) not in set_keys:
                deck.warn(f"contacts.{c.cid}", f"접촉 {c.cid}가 없는 {kind} 세트 {surf} 참조")
            if typ in (3, 7) and surf and surf not in part_ids:
                deck.warn(f"contacts.{c.cid}", f"접촉 {c.cid}가 없는 PID {surf} 참조")
    for r in deck.cnrbs:
        if ("node", r.nsid) not in set_keys:
            deck.warn(f"constrained.{r.pid}", f"강체 {r.pid}가 없는 절점 세트 {r.nsid} 참조")

    # ID 사용
    set_nodes = [m for (k, _), s in deck.sets.items() if k in ("node", "segment") for m in s.members]
    node_use = np.concatenate([node_ids, np.asarray(set_nodes, dtype=np.int64)])
    id_use = (
        _id_use("node", node_use, False),
        _id_use("element", eids, False),
        _id_use("part", part_ids, True),
        _id_use("mid", set(deck.materials), True),
        _id_use("secid", deck.secids, True),
        _id_use("set", {sid for (_, sid) in deck.sets}, True),
        _id_use("contact", {c.cid for c in deck.contacts}, True),
    )
    sets = tuple(RigSet(sid, kind, s.name,  # type: ignore[arg-type]
                        len(s.segments) if kind == "segment" else len(s.members),
                        tuple(s.members) if kind == "part" else ())
                 for (kind, sid), s in sorted(deck.sets.items(), key=lambda kv: (kv[0][1], kv[0][0])))
    contacts = tuple(sorted((RigContact(c.cid, c.keyword, c.title, c.surfa, c.surfb, c.surfa_type, c.surfb_type)
                             for c in deck.contacts), key=lambda c: (c.cid, c.keyword)))
    model = RigModel(
        rig_id="", source_name=name, sha256=sha256_bytes(data), size_bytes=len(data), has_mesh=has_mesh,
        standin=deck.standin, parts=tuple(parts),
        materials=tuple(deck.materials[k] for k in sorted(deck.materials)), sets=sets, contacts=contacts,
        controls=tuple(deck.controls), end_time_s=deck.end_time, id_use=id_use, includes=deck.includes,
        issues=tuple(deck.issues), cross_sections=tuple(deck.cross_sections),
    )
    mesh = None
    if node_ids.size or eids.size:
        mesh = RigMesh(node_ids, xyz, eids, epids, conn, kinds)
    return RigReadResult(model, mesh)


def read_rig(data: bytes, name: str, includes: Mapping[str, bytes] = MappingProxyType({})) -> RigReadResult:
    return build_model(parse_deck(data, name, includes), data, name)


class LsDynaRigIO:  # RigKeywordIO
    """rig 키워드 판독·rig_fixed.k 작성. model.k 작성은 Q4 `chit_deck.model_text`에 위임."""

    def read(self, data: bytes, name: str,
             includes: Mapping[str, bytes] = MappingProxyType({})) -> RigReadResult:
        return read_rig(data, name, includes)

    def write_fixed(self, data: bytes, includes: Mapping[str, bytes],
                    config: RigConfig) -> tuple[bytes, RigFixedReport]:
        from .rig_writer import write_fixed
        return write_fixed(data, includes, config)

    def write_model(self, recipe: "RigRecipe", mesh: "MeshResult",
                    mid_map: tuple[tuple[str, int], ...], package_source: bytes | None = None) -> bytes:
        try:
            from . import chit_deck  # type: ignore[attr-defined]
        except ImportError as e:
            raise NotImplementedError(internal_error("chit_deck.model_text 없음")) from e
        if package_source is not None:      # 단계 9: 가져온 패키지
            text = chit_deck.model_text(recipe, mesh, mid_map, package_source=package_source)
        else:
            text = chit_deck.model_text(recipe, mesh, mid_map)
        return text if isinstance(text, bytes) else text.encode("utf-8")

    def write_dupont(self, recipe: "TapeImpactRecipe", mesh: "MeshResult",
                     mid_map: tuple[tuple[str, int], ...]) -> bytes:
        """테이프 고속(`TapeImpactRecipe`)·고속 전단(`TapeShearRecipe`) 시험의 model.k."""
        from . import dupont_deck
        return dupont_deck.model_text(recipe, mesh, mid_map).encode("utf-8")

    def read_package(self, data: bytes, name: str) -> RigReadResult:
        """단계 9: 사내 패키지 상세 `.k`(PackageKeywordIO)."""
        from .package_reader import read_package
        return read_package(data, name)


__all__ = ["LsDynaRigIO", "read_rig", "parse_deck", "RigDeck", "Block", "HEADER_ROW_RE", "STANDIN_MARK"]
