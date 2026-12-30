"""LS-DYNA `.k` → 재료카드 묶음·판정(단계 18 가져오기, 계약 stage18 §2). `MaterialCardReader` 구현.

파싱은 rig 판독기(`keyword_reader.split_blocks`·`fields`·`_hm_name`)를 그대로 쓴다: 10자 고정 칸(칸 사이 공백이 없어도
칸 경계로 자른다 — 이슈 #75처럼 7자리 MID 뒤에 RHO가 바로 붙은 줄), 쉼표 자유 형식, 빈 칸 = 기본값, 끝이 잘린
마지막 줄, `$HMNAME`/`$HWCOLOR` 주석(제목 없는 키워드의 이름은 `$HMNAME MATERIAL`).

판정(위에서부터 첫 일치):
1. rejected: 강체, 열해석 재료(`*MAT_THERMAL_*`), `*MAT_ADD_*` 단독, 긴 형식·`&` 파라미터 참조, 숫자 판독 실패, `*MAT_ADD_EROSION` 3번째 카드 이후
   사용, 참조 곡선·표가 파일에 없음, 좌표계 참조(`*MAT_002` AOPT < 0), 곡선 칸 위치를 모르는 키워드 + 파일에
   곡선·표·`*DEFINE_*`·`*INCLUDE`가 하나라도 있음(다른 재료가 차지한 곡선이나 INCLUDE 속 곡선을 참조할 수 있다).
2. value: 기존 판독기(`decode_cards`·`decoded_to_parameters`) 대상이고 판독기가 버리는 칸이 모두 0/빈 칸이며
   판독 → `Mat024ErosionEncoder` → 다시 판독 왕복이 같은 값(상대 1e-9)일 때만. mode: 001 → elastic, 001 + 값 있는
   ADD_EROSION → auto(단계 27, `ELASTIC_EROSION_MODE`), 024 → plastic, 024 + 값 있는 ADD_EROSION → plastic_erosion.
3. raw: 그 밖(곡선 칸 위치를 아는 키워드, 모르는 키워드는 파일에 곡선·INCLUDE가 없을 때만 "곡선 참조 없음으로 가정").
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from ap_pkg_matfit.application.ports import CardContext, ParsedMaterialCard
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.material_cards import ELASTIC_EROSION_MODE, RAW_CURVE_MAX
from ap_pkg_matfit.domain.materials import MaterialProps, MaterialState, ParameterSet

from .keyword_reader import Block, _hm_name, fields, split_blocks
from .material_cards import (
    _LAYOUT, CURVE_FIELD, HR_TAG, KW_001, KW_024, KW_EROSION, KW_HARDENING, MODEL_REF, DecodedCard,
    Mat024ErosionEncoder, _read_hr, decode_cards, decoded_to_parameters,
)
from .raw_cards import (
    CURVE_KEYWORDS, EROSION_KEYWORD, RAW_COORD_FIELDS, RAW_CURVE_FIELDS, TABLE_KEYWORDS, base_keyword, card_lines,
    data_lines, is_curve_keyword, is_material_keyword, is_title_keyword, parse_int_field, table_curves,
)

FIELD = 10
REL_TOL = 1e-9
_RIGID = ("*MAT_RIGID", "*MAT_020")
_THERMAL_RE = re.compile(r"^\*MAT_(THERMAL_|T\d\d)")      # 열해석 재료(*PART의 TMID가 가리킨다)
_VALUE_001 = ("*MAT_ELASTIC", "*MAT_001")
_VALUE_024 = ("*MAT_PIECEWISE_LINEAR_PLASTICITY", "*MAT_024")
_LOGI_024 = ("*MAT_PIECEWISE_LINEAR_PLASTICITY_LOG_INTERPOLATION", "*MAT_024_LOG_INTERPOLATION")
# 첫 카드가 (MID, RO, E, PR)인 키워드(hint를 그대로 읽는다)
_HINT_RO_E_PR = (*_VALUE_001, *_VALUE_024, *_LOGI_024, "*MAT_PLASTIC_KINEMATIC", "*MAT_003",
                 "*MAT_SIMPLIFIED_JOHNSON_COOK", "*MAT_098")
_EXTRA_024 = {(1, 5): "lcf"}                  # 인코더 배치(_LAYOUT)에 없는 024 칸 이름(이유 문구용)
_UNKNOWN_LAYOUT = "곡선 칸 위치를 모르는 키워드 + 파일에 곡선/INCLUDE 있음"
_HINT_002 = ("*MAT_ORTHOTROPIC_ELASTIC", "*MAT_002")
_HINT_JH1 = ("*MAT_JOHNSON_HOLMQUIST_JH1", "*MAT_241")
# 판독기가 매핑하는 칸(나머지는 0/빈 칸이어야 값 카드)
_MAPPED_024 = {"mid", "ro", "e", "pr", "sigy", "etan"}
_MAPPED_001 = {"mid", "ro", "e", "pr"}
_MAPPED_EROSION = {"mid", "mxpres", "mneps", "sigp1", "mxeps"}
_DEFAULT_ONE = {"numfip", "ncs"}              # 0/빈 칸/1 = 기본값(인코더도 1.0을 쓴다)
_EROSION_PARAM_FIELDS = ("mxpres", "mneps", "sigp1", "mxeps")
LONG_OR_PARAM = "지원 안 함: 긴 형식/파라미터 참조"


class _Reject(Exception):
    pass


class _NotValue(Exception):
    pass


@dataclass(slots=True)
class _Blk:
    block: Block
    kw: str
    start: int                 # 정규화 줄 목록에서 키워드 줄 인덱스(0부터)
    end: int                   # 끝(제외)
    long: bool = False
    order: int = 0             # 파일 안 블록 순번
    ident: int | None = None   # MID 또는 곡선·표 ID(판독 불가 None)

    @property
    def base(self) -> str:
        return base_keyword(self.kw)


@dataclass(slots=True)
class _File:
    lines: list[str]
    blocks: list[_Blk] = field(default_factory=list)
    whole_long: bool = False
    has_include: bool = False
    has_param: bool = False


# ---------------------------------------------------------------- 텍스트 정규화·블록

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def normalize_lines(data: bytes) -> list[str]:
    """줄끝 LF, 줄 끝 공백 제거(고정 칸에서 빈 칸과 같다). 마지막 줄끝이 없어도(잘린 끝 줄) 한 줄로 본다."""
    text = _decode(data).replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln.rstrip(" ") for ln in lines]


def _scan(data: bytes, name: str) -> _File:
    f = _File(normalize_lines(data))
    split = list(f.lines)
    long_at: set[int] = set()
    for i, ln in enumerate(f.lines):
        if not ln.startswith("*"):
            continue
        toks = ln.split()
        tok = toks[0].upper() if toks else "*"
        if tok == "*KEYWORD":
            flat = ln.upper().replace(" ", "")
            if "LONG=" in flat and not ("LONG=S" in flat or "LONG=N" in flat):
                f.whole_long = True
            split[i] = "*KEYWORD"
        elif tok.endswith("+") or tok.endswith("%"):
            long_at.add(i)
            split[i] = tok[:-1]
    blob = ("\n".join(split) + "\n").encode("utf-8")
    for k, b in enumerate(split_blocks(blob, name)):
        if not b.keyword:
            continue
        start = b.line0 - 1
        blk = _Blk(b, b.keyword, start, start + 1 + len(b.lines), start in long_at, k)
        if blk.kw.startswith("*INCLUDE"):
            f.has_include = True
        if blk.kw.startswith("*PARAMETER"):
            f.has_param = True
        if is_curve_keyword(blk.kw) or blk.kw.startswith("*MAT_"):
            ids = card_lines(b)
            if ids:
                fs = fields(b.lines[ids[0]], 20 if blk.long else FIELD)   # 긴 형식은 20자 칸(MID 표시용)
                blk.ident = parse_int_field(fs[0] if fs else "")
        f.blocks.append(blk)
    return f


def _block_text(f: _File, blk: _Blk) -> list[str]:
    return f.lines[blk.start:blk.end]


def _line(f: _File, blk: _Blk, i: int) -> str:
    """블록 안 i번째 줄(키워드 줄 다음부터)의 정규화 텍스트."""
    return f.lines[blk.start + 1 + i]


# ---------------------------------------------------------------- 칸 판독

def _number(s: str) -> float | None:
    """빈 칸 None. `&` 참조 → _Reject, 숫자 아님 → ValueError."""
    s = s.strip()
    if not s:
        return None
    if s.startswith("&") or s.startswith("-&"):
        raise _Reject(LONG_OR_PARAM)
    v = float(s.replace("D", "E").replace("d", "e"))
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _cards(f: _File, blk: _Blk, widths: int = FIELD, n: int = 8) -> list[list[float | None]]:
    """제목 줄을 뺀 카드 줄의 칸 값(빈 칸 None). 판독 실패는 _Reject(이유에 카드·칸)."""
    out: list[list[float | None]] = []
    for ci, i in enumerate(card_lines(blk.block)):
        text = _line(f, blk, i)
        if "\t" in text:
            raise _Reject(f"탭 문자(지원 안 함): {blk.kw} 카드 {ci + 1}")
        if "&" in text:
            raise _Reject(LONG_OR_PARAM)
        row: list[float | None] = []
        for fj, s in enumerate(fields(blk.block.lines[i], widths, n)):
            try:
                row.append(_number(s))
            except ValueError:
                raise _Reject(f"숫자 읽기 실패: {blk.kw} 카드 {ci + 1} 칸 {fj + 1} {s!r}") from None
        out.append(row)
    return out


def _curve_cards(f: _File, blk: _Blk) -> list[list[float | None]]:
    """곡선·표 블록 판독(머리 카드 10자, 점·값 카드 20자). 숫자 검사용."""
    rows: list[list[float | None]] = []
    for ci, i in enumerate(card_lines(blk.block)):
        text = _line(f, blk, i)
        if "\t" in text:
            raise _Reject(f"탭 문자(지원 안 함): {blk.kw} {blk.ident}")
        if "&" in text:
            raise _Reject(LONG_OR_PARAM)
        w, n = (FIELD, 8) if ci == 0 else (CURVE_FIELD, 2)
        row: list[float | None] = []
        for s in fields(blk.block.lines[i], w, n):
            try:
                row.append(_number(s))
            except ValueError:
                raise _Reject(f"숫자 읽기 실패: {blk.kw} {blk.ident} 카드 {ci + 1} {s!r}") from None
        rows.append(row)
    return rows


def _curve_points(f: _File, blk: _Blk) -> list[tuple[float, float]]:
    rows = _curve_cards(f, blk)[1:]
    return [((r[0] or 0.0) if r else 0.0, (r[1] or 0.0) if len(r) > 1 else 0.0) for r in rows if any(
        v is not None for v in r)]


def _v(cards: list[list[float | None]], ci: int, fj: int) -> float:
    if ci < len(cards) and fj < len(cards[ci]):
        return cards[ci][fj] or 0.0
    return 0.0


def _title(f: _File, blk: _Blk) -> str:
    if is_title_keyword(blk.kw):
        idx = data_lines(blk.block)
        return _line(f, blk, idx[0]).strip() if idx else ""
    name = _hm_name(blk.block, "MATERIAL", 10)
    try:
        return name.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


# ---------------------------------------------------------------- 판정

class LsDynaMaterialCardReader:  # MaterialCardReader
    def split(self, data: bytes, source_name: str) -> tuple[ParsedMaterialCard, ...]:
        f = _scan(data, source_name)
        curves = {b.ident: b for b in f.blocks if b.kw in CURVE_KEYWORDS + TABLE_KEYWORDS and b.ident}
        curve_dups = {b.ident for b in f.blocks if is_curve_keyword(b.kw) and b.ident
                      and sum(1 for o in f.blocks if is_curve_keyword(o.kw) and o.ident == b.ident) > 1}
        others = {b.ident: b for b in f.blocks if is_curve_keyword(b.kw) and b.kw not in CURVE_KEYWORDS + TABLE_KEYWORDS
                  and b.ident}
        mats = [b for b in f.blocks if is_material_keyword(b.kw)]
        adds = [b for b in f.blocks if b.kw.startswith("*MAT_ADD_")]
        mids = [b.ident for b in mats]
        # 곡선 칸 위치를 아는 재료가 차지한 곡선·표
        claimed: set[int] = set()
        refs: dict[int, tuple[list[int], str]] = {}       # 블록 순번 → (곡선·표 ID 원래 순서, 거부 이유)
        for b in mats:
            if b.base in RAW_CURVE_FIELDS:
                ids, why = self._refs(f, b, curves, curve_dups, others)
                refs[b.order] = (ids, why)
                claimed |= set(ids)
        # 곡선 칸 위치를 모르는 키워드는 파일에 곡선·표·*DEFINE_*·*INCLUDE가 하나라도 있으면 거부한다: 다른 재료가 차지한
        # 곡선이나 INCLUDE 속 곡선을 참조해도 알 수 없고, 덱에서 그 ID가 다른 곡선(굽힘 model.k 곡선 1 등)에 묶인다.
        # 이유 문구: INCLUDE → 아무 재료도 차지하지 않은 것 → 차지된 것 순
        defines = sorted((b for b in f.blocks if b.kw.startswith("*DEFINE_")),
                         key=lambda b: (b.ident in claimed, b.order))
        foreign = (["*INCLUDE"] if f.has_include else []) + [
            f"{b.kw} {b.ident}" if b.ident else b.kw for b in defines]
        out: list[ParsedMaterialCard] = []
        for b in mats:
            out.append(self._judge(f, b, mids, adds, curves, foreign, refs.get(b.order)))
        mat_mids = {m for m in mids if m}
        for a in adds:
            if a.ident not in mat_mids:
                out.append(ParsedMaterialCard(a.ident or 0, a.kw, a.base, "", "rejected", "", None, (), (), (),
                                              (), (f"{a.kw} 단독(대상 *MAT 없음, MID {a.ident})",)))
        return tuple(out)

    # -------------------------------------------------------------- 곡선 참조

    def _refs(self, f: _File, b: _Blk, curves: dict, dups: set, others: dict) -> tuple[list[int], str]:
        """MAT 곡선 칸 → 묶을 곡선·표 ID(파일 순서). 문제가 있으면 (지금까지 ID, 거부 이유)."""
        try:
            cards = _cards(f, b)
        except _Reject as e:
            return [], str(e)
        wanted: list[int] = []
        for ci, fj in RAW_CURVE_FIELDS[b.base]:
            v = _v(cards, ci, fj)
            if v == 0:
                continue
            if v < 0 or v != int(v):
                return [], f"곡선 칸 값 오류(카드 {ci + 1} 칸 {fj + 1}: {v!r})"
            wanted.append(int(v))
        got: list[int] = []
        missing: list[int] = []

        def claim(cid: int) -> str:
            if cid in got:
                return ""
            if cid in dups:
                return f"곡선·표 ID 중복: {cid}"
            if cid in others:
                return f"지원 안 함: {others[cid].kw} {cid}"
            blk = curves.get(cid)
            if blk is None:
                missing.append(cid)
                return ""
            got.append(cid)
            if blk.kw in TABLE_KEYWORDS:
                lcids, n = table_curves(blk.block)
                if any(v is None for v in lcids):
                    return f"숫자 읽기 실패: {blk.kw} {cid}"
                if all(v == 0 for v in lcids):     # 예전 형식: 표 바로 뒤 곡선을 값 순서대로
                    nxt = [o for o in f.blocks if o.order > blk.order][:n]
                    if len(nxt) < n or any(o.kw not in CURVE_KEYWORDS or not o.ident for o in nxt):
                        return f"표 {cid}의 곡선을 찾을 수 없음(표 바로 뒤 *DEFINE_CURVE {n}개)"
                    lcids = [o.ident for o in nxt]
                elif any(v == 0 for v in lcids):
                    return f"표 {cid}의 LCID 일부만 지정(지원 안 함)"
                for lc in lcids:
                    why = claim(int(lc))  # type: ignore[arg-type]
                    if why:
                        return why
            return ""

        for cid in wanted:
            why = claim(cid)
            if why:
                return got, why
        if missing:
            more = " (*INCLUDE는 따라가지 않음)" if f.has_include else ""
            return got, f"참조 곡선·표가 파일에 없음: {missing}{more}"
        order = {blk.ident: blk.order for blk in curves.values()}
        return sorted(got, key=lambda c: order[c]), ""

    # -------------------------------------------------------------- 재료 하나

    def _judge(self, f: _File, b: _Blk, mids: list, adds: list[_Blk], curves: dict, foreign: list[str],
               ref: tuple[list[int], str] | None) -> ParsedMaterialCard:
        title = _title(f, b)
        mid = b.ident or 0

        def rejected(why: str) -> ParsedMaterialCard:
            return ParsedMaterialCard(mid, b.kw, b.base, title, "rejected", "", None, (), (), (), (), (why,))

        if f.whole_long or b.long:
            return rejected(LONG_OR_PARAM)
        if b.base in _RIGID:
            return rejected(f"강체 재료({b.kw})는 가져오지 않음")
        if _THERMAL_RE.match(b.base):
            return rejected(f"열해석 재료({b.kw})는 구조 해석 재료로 쓸 수 없음")
        if is_title_keyword(b.kw) and not data_lines(b.block):
            return rejected(f"{b.kw}: 제목 줄 없음")
        if b.ident is None or b.ident <= 0:
            return rejected(f"숫자 읽기 실패: {b.kw} MID")
        if mids.count(b.ident) > 1:
            return rejected(f"같은 MID {mid}의 *MAT 블록이 여럿")
        try:
            cards = _cards(f, b)
        except _Reject as e:
            return rejected(str(e))
        for ci, fj, name in RAW_COORD_FIELDS.get(b.base, ()):
            v = _v(cards, ci, fj)
            if v < 0:
                return rejected(f"좌표계 참조({name} = {v:g} < 0, *DEFINE_COORDINATE_* ID)는 묶지 않음(지원 안 함)")
        mine = [a for a in adds if a.ident == mid]
        other_adds = sorted({a.kw for a in mine if a.kw != EROSION_KEYWORD})
        if other_adds:
            return rejected(f"같은 MID의 {', '.join(other_adds)}는 묶지 않음(지원 안 함)")
        erosions = [a for a in mine if a.kw == EROSION_KEYWORD]
        if len(erosions) > 1:
            return rejected(f"같은 MID {mid}의 *MAT_ADD_EROSION이 여럿")
        erosion = erosions[0] if erosions else None
        ecards: list[list[float | None]] = []
        if erosion is not None:
            if erosion.long:
                return rejected(LONG_OR_PARAM)
            try:
                ecards = _cards(f, erosion)
            except _Reject as e:
                return rejected(str(e))
            if any(v for row in ecards[2:] for v in row):
                return rejected("*MAT_ADD_EROSION 3번째 카드 이후 사용(지원 안 함)")
        reasons: list[str] = []
        curve_ids: list[int] = []
        if b.base in RAW_CURVE_FIELDS:
            assert ref is not None
            curve_ids, why = ref
            if why:
                return rejected(why)
        elif foreign:
            more = f" 외 {len(foreign) - 5}개" if len(foreign) > 5 else ""
            return rejected(f"{_UNKNOWN_LAYOUT}({', '.join(foreign[:5])}{more})")
        else:
            reasons.append("곡선 참조 없음으로 가정")
        if len(curve_ids) > RAW_CURVE_MAX:
            return rejected(f"곡선·표 {len(curve_ids)}개(최대 {RAW_CURVE_MAX}개)")
        for cid in curve_ids:
            blk = curves[cid]
            if blk.long:
                return rejected(LONG_OR_PARAM)
            try:
                _curve_cards(f, blk)
            except _Reject as e:
                return rejected(str(e))
        blocks = [b] + ([erosion] if erosion is not None else []) \
            + sorted((curves[c] for c in curve_ids), key=lambda o: o.order)
        text = "\n".join(ln for blk in blocks for ln in _block_text(f, blk)) + "\n"
        bundle = tuple(([EROSION_KEYWORD] if erosion is not None else [])
                       + [f"{curves[c].kw} {c}" for c in sorted(curve_ids, key=lambda c: curves[c].order)])
        hint = _hint(b.base, cards)
        status, mode = "raw", None
        values: tuple[tuple[str, float], ...] = ()
        if b.base in _VALUE_001 + _VALUE_024:
            try:
                mode, values = self._value(f, b, cards, erosion, ecards, curves, curve_ids)
                status = "value"
            except _NotValue as e:
                reasons.append(str(e))
        elif not reasons:
            reasons.append(f"{b.base}: 이 프로그램 재료 모델로 바꿀 수 없음(원본 카드)")
        return ParsedMaterialCard(mid, b.kw, b.base, title, status, text, mode,  # type: ignore[arg-type]
                                  tuple(sorted(values)), hint, tuple(curve_ids), bundle, tuple(reasons))

    # -------------------------------------------------------------- 값 카드

    def _value(self, f: _File, b: _Blk, cards: list[list[float | None]], erosion: _Blk | None,
               ecards: list[list[float | None]], curves: dict, curve_ids: list[int]
               ) -> tuple[str, tuple[tuple[str, float], ...]]:
        mid = int(b.ident or 0)
        is024 = b.base in _VALUE_024
        kw = KW_024 if is024 else KW_001
        lay = _LAYOUT[kw]
        hr: dict[int, dict[str, float]] = {}
        for i, ln in enumerate(b.block.lines):
            if ln[:1] == b"$":
                text = _line(f, b, i)
                if text.startswith(HR_TAG):
                    try:
                        _read_hr(text, hr)
                    except MatfitError as e:
                        raise _NotValue(f"경화식 주석 줄 오류: {e.message}") from None
        if hr and set(hr) != {mid}:
            raise _NotValue(f"경화식 주석 MID {sorted(hr)} != 재료 MID {mid}")
        mapped = set(_MAPPED_024 if is024 else _MAPPED_001)
        if hr:
            mapped.add("lcss")
        dropped: list[str] = []
        for ci, row in enumerate(cards):
            for fj, v in enumerate(row):
                name = lay[ci][fj] if ci < len(lay) and fj < len(lay[ci]) else (
                    _EXTRA_024.get((ci, fj), f"카드{ci + 1}칸{fj + 1}") if is024 else f"카드{ci + 1}칸{fj + 1}")
                if v and name not in mapped:
                    dropped.append(name.upper())
        if erosion is not None:
            elay = _LAYOUT[KW_EROSION]
            for ci, row in enumerate(ecards[:2]):
                for fj, v in enumerate(row):
                    name = elay[ci][fj] if fj < len(elay[ci]) else f"EROSION카드{ci + 1}칸{fj + 1}"
                    if not v or name in _MAPPED_EROSION or (name in _DEFAULT_ONE and v == 1.0):
                        continue
                    dropped.append(name.upper())
        if dropped:
            raise _NotValue(f"읽기 도구가 버리는 칸 값 있음: {', '.join(dropped)}")
        main = DecodedCard(mid, "", kw, tuple((n, _v(cards, ci, fj)) for ci, names in enumerate(lay)
                                               for fj, n in enumerate(names) if n != "mid"))
        decoded = [main]
        if erosion is not None:
            elay = _LAYOUT[KW_EROSION]
            decoded.append(DecodedCard(mid, "", KW_EROSION, tuple((n, _v(ecards, ci, fj))
                                                                   for ci, names in enumerate(elay)
                                                                   for fj, n in enumerate(names) if n != "mid")))
        if hr:
            decoded.append(DecodedCard(mid, "", KW_HARDENING, tuple(sorted(hr[mid].items()))))
        e_vals = {n: v for n, v in decoded[1].values} if erosion is not None else {}
        has_erosion = any(e_vals.get(n, 0.0) != 0.0 for n in _EROSION_PARAM_FIELDS)
        try:
            params = decoded_to_parameters(decoded, {mid: "m"}).as_dict()
        except MatfitError as e:
            raise _NotValue(f"읽기 실패: {e.message}") from None
        # 왕복: 판독 값 → Mat024ErosionEncoder → 다시 판독
        props = {k: v for k, v in main.values if k in ("ro", "e", "pr") or (is024 and k in ("sigy", "etan"))}
        if hr:
            props.update(hr[mid])
        props.update({k: v for k, v in e_vals.items() if k in _EROSION_PARAM_FIELDS and v != 0.0})
        state = MaterialState(MODEL_REF, 1, U.REQUIRED_UNIT_SYSTEM, (MaterialProps("m", tuple(sorted(props.items()))),),
                              ParameterSet(()))
        try:
            text2 = Mat024ErosionEncoder().encode(state, CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM,
                                                                     (("m", 1),))).text
            params2 = decoded_to_parameters(decode_cards(text2), {1: "m"}).as_dict()
        except MatfitError as e:
            raise _NotValue(f"왕복 검사 실패: {e.message}") from None
        diff = sorted(k.partition(".")[2] for k in set(params) | set(params2)
                      if k not in params or k not in params2 or not _close(params[k], params2[k]))
        if hr:
            lcss = int(_v(cards, 1, 2))
            f2 = _scan(text2.encode("utf-8"), "roundtrip")
            new = next((o for o in f2.blocks if o.kw in CURVE_KEYWORDS), None)
            old = curves.get(lcss)
            if new is None or old is None or not _same_points(_curve_points(f, old), _curve_points(f2, new)):
                diff.append("LCSS 곡선")
        if diff:
            raise _NotValue(f"왕복 검사 불일치: {', '.join(diff)}")
        if not is024:      # 탄성 + 값 있는 침식 = 최적화기가 같은 덱을 쓰는 층 모드 auto(단계 27 §1)
            mode = ELASTIC_EROSION_MODE if has_erosion else "elastic"
        else:
            mode = "plastic_erosion" if has_erosion else "plastic"
        return mode, tuple(sorted((k.partition(".")[2], v) for k, v in params.items()))


def _close(a: float, b: float) -> bool:
    return a == b or abs(a - b) <= REL_TOL * max(abs(a), abs(b))


def _same_points(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> bool:
    return len(a) == len(b) and all(_close(x1, x2) and _close(y1, y2) for (x1, y1), (x2, y2) in zip(a, b))


def _hint(base: str, cards: list[list[float | None]]) -> tuple[tuple[str, float], ...]:
    """raw 표시·Mock용 (ro, e, pr). 모르면 빈 값."""
    out: dict[str, float] = {}

    def put(k: str, v: float) -> None:
        if v and math.isfinite(v):
            out[k] = float(v)

    if base in _HINT_RO_E_PR:
        put("ro", _v(cards, 0, 1))
        put("e", _v(cards, 0, 2))
        put("pr", _v(cards, 0, 3))
    elif base in _HINT_002:
        put("ro", _v(cards, 0, 1))
        put("e", _v(cards, 0, 2))
        put("pr", _v(cards, 0, 5))
    elif base in _HINT_JH1:
        put("ro", _v(cards, 0, 1))
        g, k = _v(cards, 0, 2), _v(cards, 2, 2)
        if g > 0 and k > 0:
            put("e", 9.0 * k * g / (3.0 * k + g))
            put("pr", (3.0 * k - 2.0 * g) / (2.0 * (3.0 * k + g)))
    return tuple(sorted(out.items()))


__all__ = ["LsDynaMaterialCardReader", "normalize_lines"]
