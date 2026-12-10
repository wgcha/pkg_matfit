"""가져온 패키지 원본 카드의 재번호 출력 (단계 9, 계약 stage9-package-import.md §3·§4). 결정적.

CHIT `model.k`가 가져온 파트를 쓸 때 원본에서 옮기는 카드: `*SECTION_SOLID`(secid), `*HOURGLASS`(hgid),
keep 파트의 `*MAT_*`·`*MAT_ADD_*`(MID 필드만), `*SET_PART_LIST`·`*SET_NODE_LIST`·`*SET_SEGMENT`(sid·멤버),
내부 `*CONTACT_*`(cid·ssid·msid). 절점·요소·`*PART`는 메쉬에서 새로 쓴다(chit_deck). 필드 하나만 바꿀 때는
원본 줄의 고정폭 10자 자리(또는 쉼표 토큰)만 바꾸고 나머지 바이트는 둔다.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np

from ap_pkg_matfit.domain.chit_mesh import IMP_HG_OFFSET, IMP_MID_KEEP_OFFSET, IMP_SET_OFFSET, N_FIXED_CONTACTS
from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.package_import import ImportedPackage, imported_ranks

from .keyword_reader import Block, _text, build_model, fields, parse_deck, to_int

_SUB_LIMIT = 100        # keep MID·hgid·단면·접촉 하위 대역 크기
_SET_LIMIT = 1000


@dataclass
class ImportedCards:
    pid_map: dict[int, int]
    part_secid: dict[int, int]                   # 원본 PID → 새 secid
    part_hgid: dict[int, int]                    # 원본 PID → 새 hgid(0 = 없음)
    keep_mid: dict[int, int]                     # 원본 MID → 새 MID(keep)
    node_map_size: int
    sections: list[str] = field(default_factory=list)
    hourglass: list[str] = field(default_factory=list)
    materials: list[str] = field(default_factory=list)
    sets: list[str] = field(default_factory=list)
    contacts: list[str] = field(default_factory=list)
    dropped: list[tuple[str, int, str]] = field(default_factory=list)


def _sub(line: bytes, k: int, value: int, width: int = 10) -> str:
    """k번째 필드를 value로 바꾼 줄(줄끝 제외)."""
    s = _text(line)
    v = str(int(value))
    if "," in s:
        toks = s.split(",")
        while len(toks) <= k:
            toks.append("")
        toks[k] = v
        return ",".join(toks)
    if len(v) > width:
        raise MatfitError(ErrorCode.CARD_INVALID, f"ID {v}가 {width}자 필드에 들어가지 않는다")
    s = s.ljust((k + 1) * width)
    return s[:k * width] + v.rjust(width) + s[(k + 1) * width:]


def _rank_map(values, base: int, limit: int, what: str) -> dict[int, int]:
    vals = sorted({int(v) for v in values if int(v) > 0})
    if len(vals) > limit:
        raise MatfitError(ErrorCode.CARD_INVALID, f"가져온 {what} {len(vals)}개 > 하위 대역 {limit}")
    return {v: base + j for j, v in enumerate(vals)}


def _comments_and_data(b: Block) -> list[int]:
    return [i for i, ln in enumerate(b.lines) if ln[:1] != b"$" and ln.strip()]


def _row10(values) -> str:
    return "".join(f"{int(v):10d}" for v in values)


def imported_cards(source: bytes, name: str, ids: IdPlan, imp: ImportedPackage) -> ImportedCards:
    deck = parse_deck(source, name, {})
    res = build_model(deck, source, name)
    mesh = res.mesh
    if mesh is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 패키지 메쉬 없음")
    ranks = imported_ranks(mesh)
    node_map = {int(n): ids.node + j for j, n in enumerate(ranks.node_ids.tolist())}
    pid_map = {int(p): ids.part + j for j, p in enumerate(ranks.pids.tolist())}
    links = {lk.pid: lk for lk in imp.links}
    blocks = deck.blocks

    # *PART 카드의 secid·mid·hgid(원본)
    part_card: dict[int, tuple[int, int, int]] = {}
    for pid, rec in deck.parts.items():
        b = blocks[rec.block]
        data = [i for i in rec.entry if b.lines[i][:1] != b"$"]
        if len(data) < 2:
            continue
        fs = fields(b.lines[data[1]], 10)
        ln = b.lineno(data[1])
        vals = [to_int(fs[k] if k < len(fs) else "", b.src, ln) for k in range(8)]
        part_card[pid] = (vals[1], vals[2], vals[4])
        if vals[3] or vals[7]:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"파트 {pid}의 eosid·tmid는 지원하지 않는다(0이어야 한다)")
    solid = [p for p in pid_map if p in part_card]
    sec_map = _rank_map((part_card[p][0] for p in solid), ids.secid + 1, _SUB_LIMIT, "단면")
    keep_mids = [part_card[p][1] for p in solid if links.get(p) is None or links[p].mode == "keep"]
    keep_map = _rank_map(keep_mids, ids.mid + IMP_MID_KEEP_OFFSET, _SUB_LIMIT, "keep 재료")
    hg_map = _rank_map((part_card[p][2] for p in solid), ids.mid + IMP_HG_OFFSET, _SUB_LIMIT, "hourglass")
    set_keys = sorted(deck.sets, key=lambda k: (k[0], k[1]))
    if len(set_keys) > _SET_LIMIT:
        raise MatfitError(ErrorCode.CARD_INVALID, f"가져온 세트 {len(set_keys)}개 > {_SET_LIMIT}")
    set_map = {k: ids.set + IMP_SET_OFFSET + j for j, k in enumerate(set_keys)}
    cid_map = _rank_map((c.cid for c in deck.contacts), ids.contact + N_FIXED_CONTACTS, _SUB_LIMIT, "접촉")
    out = ImportedCards(pid_map, {p: sec_map.get(part_card[p][0], 0) for p in solid},
                        {p: hg_map.get(part_card[p][2], 0) for p in solid}, keep_map, len(node_map))
    for p in sorted(pid_map):
        if p not in part_card:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"요소의 PID {p}에 *PART 카드가 없다")

    for bi, b in enumerate(blocks):
        kw = b.keyword
        if kw.startswith("*SECTION_SOLID"):
            out.sections += _section(b, sec_map, out)
        elif kw == "*HOURGLASS":
            for i in _comments_and_data(b):
                hg = to_int(fields(b.lines[i], 10)[0], b.src, b.lineno(i))
                if hg in hg_map:
                    out.hourglass += ["*HOURGLASS", _sub(b.lines[i], 0, hg_map[hg])]
        elif kw.startswith("*MAT_"):
            out.materials += _material(b, keep_map)
        elif kw.startswith("*SET_"):
            out.sets += _set(b, deck, set_map, pid_map, node_map, out)
        elif kw.startswith("*CONTACT_"):
            out.contacts += _contact(b, cid_map, set_map, pid_map, out)
    return out


def _section(b: Block, sec_map: Mapping[int, int], out: ImportedCards) -> list[str]:
    data = _comments_and_data(b)
    titled = b.keyword.endswith("_TITLE")
    lines: list[str] = []
    step = 2 if titled else 1
    for j in range(0, len(data), step):
        card = data[j + 1] if titled else data[j]
        if titled and j + 1 >= len(data):
            break
        sid = to_int(fields(b.lines[card], 10)[0], b.src, b.lineno(card))
        if sid not in sec_map:
            continue
        lines.append(b.keyword)
        if titled:
            lines.append(_text(b.lines[data[j]]))
        lines.append(_sub(b.lines[card], 0, sec_map[sid]))
    return lines


def _material(b: Block, keep_map: Mapping[int, int]) -> list[str]:
    data = _comments_and_data(b)
    titled = b.keyword.endswith("_TITLE") and not b.keyword.startswith("*MAT_ADD_")
    k = 1 if titled else 0
    if len(data) <= k:
        return []
    mid = to_int(fields(b.lines[data[k]], 10)[0], b.src, b.lineno(data[k]))
    if mid not in keep_map:
        return []
    lines = [b.keyword]
    for i, ln in enumerate(b.lines):
        if i == data[k]:
            lines.append(_sub(ln, 0, keep_map[mid]))
        else:
            t = _text(ln)
            if t.strip():
                lines.append(t)
    return lines


def _set(b: Block, deck, set_map, pid_map, node_map, out: ImportedCards) -> list[str]:
    kw = b.keyword
    base = kw[:-len("_TITLE")] if kw.endswith("_TITLE") else kw
    kind = {"*SET_PART_LIST": "part", "*SET_NODE_LIST": "node", "*SET_SEGMENT": "segment"}.get(base)
    data = _comments_and_data(b)
    titled = 1 if kw.endswith("_TITLE") else 0
    if kind is None or len(data) < 1 + titled:
        out.dropped.append(("set", 0, f"{kw} 미지원"))
        return []
    head = data[titled]
    sid = to_int(fields(b.lines[head], 10)[0], b.src, b.lineno(head))
    new_sid = set_map.get((kind, sid))
    if new_sid is None:
        return []
    lines = [kw] + ([_text(b.lines[data[0]])] if titled else []) + [_sub(b.lines[head], 0, new_sid)]
    if kind == "segment":
        for i in data[titled + 1:]:
            fs = fields(b.lines[i], 10)
            seg = [to_int(fs[j] if j < len(fs) else "", b.src, b.lineno(i)) for j in range(4)]
            seg = [s for s in seg if s]
            if not seg or any(s not in node_map for s in seg):
                out.dropped.append(("segment", sid, f"요소가 참조하지 않는 절점 포함 줄 {b.lineno(i)}"))
                continue
            seg4 = seg + [seg[-1]] * (4 - len(seg))
            lines.append(_row10(node_map[s] for s in seg4))
        return lines
    mapping = pid_map if kind == "part" else node_map
    members: list[int] = []
    for i in data[titled + 1:]:
        for f in fields(b.lines[i], 10)[:8]:
            v = to_int(f, b.src, b.lineno(i))
            if not v:
                continue
            if v in mapping:
                members.append(mapping[v])
            else:
                out.dropped.append((kind, sid, f"멤버 {v} 없음(가져온 고체 파트·절점 아님)"))
    for j in range(0, len(members), 8):
        lines.append(_row10(members[j:j + 8]))
    return lines


def _contact(b: Block, cid_map, set_map, pid_map, out: ImportedCards) -> list[str]:
    kw = b.keyword
    data = b.data_idx()
    tokens = kw.split("_")
    k = 0
    lines = [kw]
    new = {}
    cid = 0
    if "ID" in tokens or "TITLE" in tokens:
        if not data:
            return []
        s = _text(b.lines[data[0]])
        cid = to_int((s.split(",")[0] if "," in s else s[:10]).strip(), b.src, b.lineno(data[0]))
        if cid in cid_map:
            new[data[0]] = _sub(b.lines[data[0]], 0, cid_map[cid])
        k = 1
    if "_MPP" in kw and k < len(data):
        k += 2 if _text(b.lines[data[k]]).rstrip().endswith("&") else 1
    if k >= len(data):
        out.dropped.append(("contact", cid, "카드 1 없음"))
        return []
    i1 = data[k]
    fs = fields(b.lines[i1], 10)
    ln = b.lineno(i1)
    sa, sb, ta, tb = (to_int(fs[j] if j < len(fs) else "", b.src, ln) for j in range(4))
    line = b.lines[i1]
    for slot, (surf, typ) in enumerate(((sa, ta), (sb, tb))):
        if not surf:
            continue
        kind = {0: "segment", 2: "part", 4: "node"}.get(typ)
        if kind is not None:
            target = set_map.get((kind, surf))
        elif typ == 3:
            target = pid_map.get(surf)
        else:
            out.dropped.append(("contact", cid, f"면 유형 {typ} 미지원"))
            return []
        if target is None:
            out.dropped.append(("contact", cid, f"참조 대상 {surf}(유형 {typ}) 없음"))
            return []
        line = _sub(line, slot, target).encode("latin-1") + b"\n"
    new[i1] = _text(line)
    for i, ln in enumerate(b.lines):
        t = new.get(i, _text(ln))
        if t.strip():
            lines.append(t)
    return lines


def renumbered_node_count(source: bytes, name: str) -> int:
    mesh = build_model(parse_deck(source, name, {}), source, name).mesh
    return 0 if mesh is None else int(np.unique(imported_ranks(mesh).node_ids).size)
