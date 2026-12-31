"""원본 재료카드(단계 18) 덱 쓰기와 곡선·표 ID 검사 (계약 stage18 §4).

- 곡선 칸 위치 표 `RAW_CURVE_FIELDS`는 이 한곳에 둔다(가져오기 판정 `card_reader`와 덱 쓰기가 같이 쓴다).
- `raw_card_lines`: 카드 텍스트(프로젝트 사본 `card.k`)를 덱에 넣을 줄로 바꾼다. 바꾸는 것은 MAT·ADD_EROSION의 MID 칸,
  곡선·표 ID(MAT 곡선 칸, `*DEFINE_CURVE*` LCID, `*DEFINE_TABLE*` TBID와 표의 곡선), `_TITLE` 제목 줄뿐이다.
  고정 칸이면 그 칸만 오른쪽 정렬로, 쉼표 형식이면 그 칸만 바꾸고 다른 칸 바이트는 그대로 둔다.
  `$HM*`/`$HW*`(옛 MID 주석)·`$# matfit-hr`·`$# matfit-coh`·`$# matfit-ball`(옛 MID 계수 주석) 줄은 버리고, 다른 `$` 주석은 유지한다.
- `curve_ids`/`check_curve_ids`: 덱 파일들의 곡선·표 ID를 모아 원본 카드 ID가 겹치면 CARD_INVALID.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.material_cards import raw_curve_id
from ap_pkg_matfit.domain.materials import RawMaterialCard

from .keyword_reader import Block, fields, split_blocks

# base_keyword(_TITLE 뗀 것) → MAT 곡선·표 칸 ((카드 순번, 칸 순번), …), 0부터. 제목 줄은 카드로 세지 않는다.
# 빈 튜플 = 곡선을 참조하지 않는 키워드(칸 위치를 안다). 표에 없는 `*MAT_*`는 "곡선 칸 위치를 모르는 키워드"
# (파일에 곡선·표·`*DEFINE_*`·`*INCLUDE`가 하나라도 있으면 거부, 없으면 "곡선 참조 없음으로 가정").
_MAT024_CURVES = ((1, 2), (1, 3), (1, 5))                     # LCSS(곡선 또는 표), LCSR, LCF(파손 변형률 곡선·표)
RAW_CURVE_FIELDS: dict[str, tuple[tuple[int, int], ...]] = {
    "*MAT_PIECEWISE_LINEAR_PLASTICITY": _MAT024_CURVES,
    "*MAT_024": _MAT024_CURVES,
    # 카드 1·2 배치가 024와 같은 변형(표 LCSS의 곡선 사이를 로그 보간할 뿐). _2D·_STOCHASTIC·_MIDFAIL 등은 배치를
    # 확인하지 않아 넣지 않는다(모르는 키워드로 판정).
    "*MAT_PIECEWISE_LINEAR_PLASTICITY_LOG_INTERPOLATION": _MAT024_CURVES,
    "*MAT_024_LOG_INTERPOLATION": _MAT024_CURVES,
    "*MAT_ELASTIC": (),
    "*MAT_001": (),
    "*MAT_ORTHOTROPIC_ELASTIC": (),
    "*MAT_002": (),
    "*MAT_JOHNSON_HOLMQUIST_JH1": (),                        # 이슈 #75
    "*MAT_241": (),
    "*MAT_LOW_DENSITY_FOAM": ((0, 3),),                      # LCID(공칭 응력–변형률). MatNexus 폼 카드(단계 31)
    "*MAT_057": ((0, 3),),
}
# 좌표계 참조 칸 (카드 순번, 칸 순번, 이름): 음수 = `*DEFINE_COORDINATE_*` ID. 원본 카드에 묶지 않으므로(덱에서 끊어지거나
# 다른 좌표계에 묶인다) 음수면 거부한다. RAW_CURVE_FIELDS의 나머지 키워드(001·024 계열·JH1·057)에는 이런 칸이 없다.
RAW_COORD_FIELDS: dict[str, tuple[tuple[int, int, str], ...]] = {
    "*MAT_ORTHOTROPIC_ELASTIC": ((1, 3, "AOPT"),),
    "*MAT_002": ((1, 3, "AOPT"),),
}
CURVE_KEYWORDS = ("*DEFINE_CURVE", "*DEFINE_CURVE_TITLE")
TABLE_KEYWORDS = ("*DEFINE_TABLE", "*DEFINE_TABLE_TITLE")
EROSION_KEYWORD = "*MAT_ADD_EROSION"
FIELD = 10
TABLE_FIELD = 20
RAW_TAG = "$# matfit raw card"
_MATFIT_TAGS = ("$# matfit-hr", "$# matfit-coh", "$# matfit-ball")


def _card_invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.CARD_INVALID, msg)


def base_keyword(keyword: str) -> str:
    kw = keyword.strip().upper()
    return kw[:-len("_TITLE")] if kw.endswith("_TITLE") else kw


def is_title_keyword(keyword: str) -> bool:
    return keyword.strip().upper().endswith("_TITLE")


def is_material_keyword(keyword: str) -> bool:
    return keyword.startswith("*MAT_") and not keyword.startswith("*MAT_ADD_")


def is_curve_keyword(keyword: str) -> bool:
    return keyword.startswith("*DEFINE_CURVE") or keyword.startswith("*DEFINE_TABLE")


def data_lines(block: Block) -> list[int]:
    """블록의 데이터 줄 인덱스(주석 제외, 빈 줄 포함 — LS-DYNA는 빈 줄을 기본값 카드로 읽는다)."""
    return block.data_idx()


def card_lines(block: Block) -> list[int]:
    """제목 줄을 뺀 카드 줄 인덱스."""
    idx = data_lines(block)
    return idx[1:] if is_title_keyword(block.keyword) else idx


def parse_int_field(s: str) -> int | None:
    """정수 칸(빈 칸 = 0). 판독 불가(문자·`&` 참조)면 None."""
    s = s.strip()
    if not s:
        return 0
    try:
        return int(s)
    except ValueError:
        pass
    try:
        v = float(s.replace("D", "E").replace("d", "e"))
    except ValueError:
        return None
    return int(v) if v == int(v) else None


def first_id(block: Block, width: int = FIELD) -> int | None:
    """곡선·표·재료 블록의 첫 카드 첫 칸 ID(없으면 None)."""
    cards = card_lines(block)
    if not cards:
        return None
    fs = fields(block.lines[cards[0]], width)
    return parse_int_field(fs[0] if fs else "")


def set_field(line: str, k: int, width: int, value: int | str) -> str:
    """한 칸만 바꾼다. 쉼표 형식이면 그 칸 문자열만, 고정 칸이면 그 칸을 오른쪽 정렬로(다른 칸 바이트는 그대로)."""
    text = str(value)
    if "," in line:
        parts = line.split(",")
        while len(parts) <= k:
            parts.append("")
        parts[k] = text
        return ",".join(parts)
    if len(text) > width:
        raise _card_invalid(f"칸 {k + 1}에 {width}자를 넘는 값: {text!r}")
    start = k * width
    s = line.ljust(start) if len(line) < start else line
    return s[:start] + text.rjust(width) + s[start + width:]


def _text(ln: bytes) -> str:
    return ln.decode("utf-8").rstrip("\r\n")


def _table_curve_cards(block: Block) -> list[int]:
    """`*DEFINE_TABLE` 값 카드(VALUE, LCID) 줄 인덱스: 머리 카드(TBID) 다음 빈 줄 아닌 줄."""
    cards = card_lines(block)
    return [i for i in cards[1:] if block.lines[i].strip()]


def table_curves(block: Block) -> tuple[list[int | None], int]:
    """표 값 카드의 LCID(빈 칸 0 = 표 바로 뒤 곡선을 순서대로 씀, 판독 불가 None)와 값 카드 수."""
    out: list[int | None] = []
    rows = _table_curve_cards(block)
    for i in rows:
        fs = fields(block.lines[i], TABLE_FIELD, 2)
        out.append(parse_int_field(fs[1] if len(fs) > 1 else ""))
    return out, len(rows)


def raw_card_lines(card: RawMaterialCard, mid: int, title: str) -> list[str]:
    """원본 카드 → 덱 줄(맨 앞 `$# matfit raw card …` 한 줄). MID·곡선·표 ID·제목만 바꾼다."""
    blocks = [b for b in split_blocks(card.text.encode("utf-8"), f"card:{card.card_id}") if b.keyword]
    mats = [b for b in blocks if is_material_keyword(b.keyword)]
    if len(mats) != 1:
        raise _card_invalid(f"원본 카드 {card.card_id}: *MAT 블록이 1개가 아니다({len(mats)}개)")
    mat = mats[0]
    src_mid = first_id(mat)
    if src_mid is None:
        raise _card_invalid(f"원본 카드 {card.card_id}: MID 읽기 실패")
    if len(set(card.curves)) != len(card.curves):
        raise _card_invalid(f"원본 카드 {card.card_id}: 곡선·표 ID 중복 {card.curves}")
    idmap = {old: raw_curve_id(mid, j) for j, old in enumerate(card.curves, 1)}

    def new_id(old: int | None, what: str) -> int:
        if old is None or old not in idmap:
            raise _card_invalid(f"원본 카드 {card.card_id}: {what} {old}가 카드 곡선·표 목록 {card.curves}에 없다")
        return idmap[old]

    name = card.name or card.card_id
    head = f"{RAW_TAG} {card.card_id} {name} (원본 MID {src_mid})"
    while len(head.encode("utf-8")) > 80 and name:
        name = name[:-1]
        head = f"{RAW_TAG} {card.card_id} {name} (원본 MID {src_mid})"
    out = [head]
    seen_curves: list[int] = []
    for b in blocks:
        kw = b.keyword
        lines = [_text(ln) for ln in b.lines]
        cards = card_lines(b)
        if is_title_keyword(kw) and is_material_keyword(kw):
            first = data_lines(b)
            if not first:
                raise _card_invalid(f"원본 카드 {card.card_id}: {kw} 제목 줄 없음")
            if len(title) > 80:
                raise _card_invalid(f"제목이 80자를 넘는다: {title!r}")
            lines[first[0]] = title
        if b is mat or kw == EROSION_KEYWORD:
            if not cards:
                raise _card_invalid(f"원본 카드 {card.card_id}: {kw} 카드 없음")
            lines[cards[0]] = set_field(lines[cards[0]], 0, FIELD, mid)
        if b is mat:
            for ci, fi in RAW_CURVE_FIELDS.get(base_keyword(kw), ()):
                if ci >= len(cards):
                    continue
                fs = fields(b.lines[cards[ci]], FIELD)
                old = parse_int_field(fs[fi]) if fi < len(fs) else 0
                if old:
                    lines[cards[ci]] = set_field(lines[cards[ci]], fi, FIELD, new_id(old, "MAT 곡선 칸"))
        elif kw in CURVE_KEYWORDS or kw in TABLE_KEYWORDS:
            old = first_id(b)
            nid = new_id(old, "곡선·표 ID")
            seen_curves.append(int(old or 0))
            lines[cards[0]] = set_field(lines[cards[0]], 0, FIELD, nid)
            if kw in TABLE_KEYWORDS:
                for i in _table_curve_cards(b):
                    fs = fields(b.lines[i], TABLE_FIELD, 2)
                    lc = parse_int_field(fs[1]) if len(fs) > 1 else 0
                    if lc:
                        lines[i] = set_field(lines[i], 1, TABLE_FIELD, new_id(lc, "표 곡선"))
        keep = [ln for ln in lines if not _dropped_comment(ln)]
        out += [_text(b.head)] + keep
    if sorted(seen_curves) != sorted(card.curves):
        raise _card_invalid(f"원본 카드 {card.card_id}: 곡선·표 블록 {seen_curves} != 목록 {list(card.curves)}")
    for ln in out:
        if "\t" in ln:
            raise _card_invalid(f"원본 카드 {card.card_id}: 탭 문자 줄 {ln[:40]!r}")
    return out


def _dropped_comment(line: str) -> bool:
    up = line[:4].upper()
    return up.startswith("$HM") or up.startswith("$HW") or line.startswith(_MATFIT_TAGS)


# ---------------------------------------------------------------- 덱 곡선·표 ID 검사

def curve_ids(data: bytes, name: str = "deck") -> list[int]:
    """`*DEFINE_CURVE*`·`*DEFINE_TABLE*` 블록의 ID(파일 순서, 중복 그대로). 판독할 수 없는 ID(`&` 참조 등)는 뺀다."""
    out: list[int] = []
    for b in split_blocks(data, name):
        if not is_curve_keyword(b.keyword):
            continue
        cards = [i for i in card_lines(b) if b.lines[i].strip()]
        if not cards:
            continue
        fs = fields(b.lines[cards[0]], FIELD)
        v = parse_int_field(fs[0] if fs else "")
        if v:
            out.append(v)
    return out


def check_curve_ids(material: bytes, others: Mapping[str, bytes] | Sequence[tuple[str, bytes]]) -> None:
    """재료 카드(`material.k`)의 곡선·표 ID가 그 안에서 겹치거나 덱의 다른 파일(굽힘 model.k, CHIT rig_fixed.k·
    model.k·case.k)과 겹치면 CARD_INVALID. 원본 카드가 있는 덱에서만 부른다(예전 덱 동작 불변)."""
    mine = curve_ids(material, "material.k")
    dup = sorted({v for v in mine if mine.count(v) > 1})
    if dup:
        raise _card_invalid(f"재료 카드 곡선·표 ID 중복: {dup}")
    items = others.items() if isinstance(others, Mapping) else others
    for fname, data in items:
        hit = sorted(set(mine) & set(curve_ids(data, fname)))
        if hit:
            raise _card_invalid(f"곡선·표 ID가 {fname}와 겹친다: {hit} (원본 재료카드 곡선 ID 규칙 "
                                f"8100000 + MID*100 + j)")


__all__ = ["RAW_CURVE_FIELDS", "RAW_COORD_FIELDS", "raw_card_lines", "curve_ids", "check_curve_ids", "set_field",
           "base_keyword", "card_lines", "data_lines", "first_id", "parse_int_field", "table_curves",
           "is_material_keyword", "is_curve_keyword", "is_title_keyword", "CURVE_KEYWORDS", "TABLE_KEYWORDS",
           "EROSION_KEYWORD", "RAW_TAG"]
