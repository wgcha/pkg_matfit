"""rig_fixed.k 작성 (단계 8 Q1, 계약 stage8-chit.md §Q1 작성기). 같은 입력 → 같은 바이트.

1. 머리 `*KEYWORD` + `$ matfit rig_fixed source=<sha256> roles=<roles_hash>`, 끝 `*END`. include는 펼친다.
2. 제외 파트(replace·drop)의 `*PART` 항목·요소 줄(2카드는 두 줄) 삭제. 절점은 참조 요소가 모두 삭제된 것만.
3. 세트: 파트 세트에서 제외·부재 PID, 절점·세그먼트 세트에서 삭제 절점 항목 제거, 비면 세트 삭제.
   삭제·부재 세트(또는 type 3·7의 제외·부재 PID)를 참조하는 `*CONTACT_*`, 삭제·부재 절점 세트를 참조하는
   `*CONSTRAINED_NODAL_RIGID_BODY` 삭제.
4. `OWNED_KEYWORD_PREFIXES` 블록 삭제. 나머지 블록은 바이트 그대로.
5. 모든 삭제를 `RigFixedReport.dropped`에 (종류, ID, 사유)로 남긴다(요소·절점은 파트별 개수로 묶음).
6. 밑면 구속(`RigInterface.base_fix`)이 있으면 `*END` 앞에 그 파트 밑면 절점 세트와 `*BOUNDARY_SPC_SET`을 더한다.
"""
from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from ap_pkg_matfit.application.ports import RigFixedReport
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.rig import OWNED_KEYWORD_PREFIXES, PART_ROLES, RigConfig, base_fix_dof, free_set_ids

from .keyword_reader import RigDeck, SetRec, parse_deck
from .rig_deck import _hdr, _row

BASE_TOL_MM = 1e-3                     # 밑면 판정: 파트 z 최솟값에서 이 안의 절점(좌표 자릿수 차이만 흡수)
_SET_KIND_BY_TYPE = {0: "segment", 2: "part", 6: "part", 4: "node"}


def _owned(kw: str) -> bool:
    return any(kw.startswith(p) for p in OWNED_KEYWORD_PREFIXES)


def _eol(data: bytes) -> bytes:
    i = data.find(b"\n")
    return b"\r\n" if i > 0 and data[i - 1:i] == b"\r" else b"\n"


def _int_lines(values: list[int], eol: bytes) -> list[bytes]:
    out: list[bytes] = []
    for k in range(0, len(values), 8):
        row = values[k:k + 8]
        row = row + [0] * (8 - len(row))
        out.append("".join(f"{v:10d}" for v in row).encode("ascii") + eol)
    return out


def write_fixed(data: bytes, includes: Mapping[str, bytes], config: RigConfig) -> tuple[bytes, RigFixedReport]:
    src_sha = sha256_bytes(data)
    if config.rig_sha256 and config.rig_sha256 != src_sha:
        raise MatfitError(ErrorCode.HASH_MISMATCH, "시험기 원본이 확정 당시와 다르다",
                          detail=(("expected", config.rig_sha256), ("actual", src_sha)))
    deck = parse_deck(data, "rig.k", includes)
    roles = dict(config.roles)
    if len(roles) != len(config.roles) or set(roles) != set(deck.parts):
        raise MatfitError(ErrorCode.INVALID_INPUT, "시험기 설정의 역할이 시험기의 PID 집합과 다르다",
                          detail=(("missing", str(sorted(set(deck.parts) - set(roles)))),
                                  ("unknown", str(sorted(set(roles) - set(deck.parts))))))
    bad = sorted({r for r in roles.values() if r not in PART_ROLES})
    if bad:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 역할: {bad}")
    excluded = {pid for pid, r in roles.items() if r != "fixed"}
    kept_parts = tuple(sorted(pid for pid, r in roles.items() if r == "fixed"))
    eol = _eol(data)
    out_bytes, dropped = _rewrite(deck, roles, excluded, eol, src_sha, content_hash(config.roles),
                                  _base_spc(deck, config, set(kept_parts)))
    report = RigFixedReport(src_sha, sha256_bytes(out_bytes), content_hash(config.roles), kept_parts,
                            tuple(sorted(dropped)))
    return out_bytes, report


def _base_spc(deck: RigDeck, config: RigConfig, kept: set[int]) -> list[str]:
    """남긴 파트의 밑면(전역 z 최소면) 구속: 파트마다 이름 붙은 `*SET_NODE_LIST` 하나와 `*BOUNDARY_SPC_SET` 한 줄. 두 파트가
    나눠 쓰는 절점은 더 많이 고정하는 쪽 세트에만 넣는다."""
    itf = config.interface
    sids = itf.base_sets or free_set_ids((sid for _kind, sid in deck.sets), len(itf.base_fix))
    fixes = [(pid, fix, sid) for (pid, fix), sid in zip(itf.base_fix, sids, strict=True) if pid in kept]
    node_ids, xyz, _eids, epids, conn, _kinds = deck.mesh_arrays()
    if not fixes or not node_ids.size or not epids.size:
        return []
    order = np.argsort(node_ids, kind="stable")
    taken = np.zeros(0, dtype=np.int64)
    spc: dict[int, list[str]] = {}
    sets: dict[int, list[str]] = {}
    for pid, fix, sid in sorted(fixes, key=lambda f: -sum(base_fix_dof(f[1], itf.impact_axis))):
        nids = np.unique(conn[epids == pid])
        nids = nids[nids > 0]
        if not nids.size:
            continue
        z = xyz[order[np.searchsorted(node_ids[order], nids)], 2]
        base = np.setdiff1d(nids[z <= z.min() + BASE_TOL_MM], taken)
        if not base.size:
            continue
        taken = np.union1d(taken, base)
        free = "FIX_ALL" if fix == "all" else f"FREE_{itf.impact_axis[1].upper()}"
        name = f"{deck.parts[pid].name.strip().upper()}_BOTTOM_{free}"
        spc[sid] = [f"$ {name}: part {pid}, z = {float(z.min()):.6g}, {base.size} nodes",
                    _row((sid, 0, *base_fix_dof(fix, itf.impact_axis)))]
        sets[sid] = ["*SET_NODE_LIST_TITLE", name, _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
                     _row((sid, 0.0, 0.0, 0.0, 0.0)), _hdr(tuple(f"nid{i}" for i in range(1, 9))),
                     *(_row(row.tolist()) for row in np.split(base, range(8, base.size, 8)))]
    if not spc:
        return []
    return ["$ matfit: tester bottom faces", "*BOUNDARY_SPC_SET",
            _hdr(("nsid", "cid", "dofx", "dofy", "dofz", "dofrx", "dofry", "dofrz")),
            *(ln for sid in sorted(spc) for ln in spc[sid]), *(ln for sid in sorted(sets) for ln in sets[sid])]


def _rewrite(deck: RigDeck, roles: Mapping[int, str], excluded: set[int], eol: bytes,
             src_sha: str, roles_hash: str, added: list[str]) -> tuple[bytes, list[tuple[str, int, str]]]:
    blocks = deck.blocks
    dropped: list[tuple[str, int, str]] = []
    drop_lines: dict[int, set[int]] = {}           # 블록 → 지울 줄 인덱스
    replace_lines: dict[int, dict[int, list[bytes]]] = {}   # 블록 → {첫 줄: 새 줄들}(나머지 멤버 줄은 drop)
    drop_blocks: set[int] = set()

    def drop(bi: int, idxs) -> None:
        drop_lines.setdefault(bi, set()).update(int(i) for i in idxs)

    # 1) 파트 항목
    for pid in sorted(excluded):
        rec = deck.parts[pid]
        dropped.append(("part", pid, str(roles[pid])))
        drop(rec.block, rec.entry)

    # 2) 요소·절점
    del_nodes = np.zeros(0, dtype=np.int64)
    if deck.elem_chunks and excluded:
        ex = np.fromiter(sorted(excluded), dtype=np.int64)
        kept_refs, del_refs = [], []
        counts: dict[int, int] = {}
        for ch in deck.elem_chunks:
            mask = np.isin(ch.pids, ex)
            if mask.any():
                drop(ch.block, ch.line_a[mask])
                lb = ch.line_b[mask]
                drop(ch.block, lb[lb >= 0])
                u, c = np.unique(ch.pids[mask], return_counts=True)
                for p, n in zip(u.tolist(), c.tolist()):
                    counts[p] = counts.get(p, 0) + n
                del_refs.append(ch.conn[mask].ravel())
            kept_refs.append(ch.conn[~mask].ravel())
        for p, n in sorted(counts.items()):
            dropped.append(("elements", p, f"{roles[p]} 파트 요소 {n}개"))
        if del_refs:
            d = np.unique(np.concatenate(del_refs))
            k = np.unique(np.concatenate(kept_refs)) if kept_refs else np.zeros(0, np.int64)
            del_nodes = np.setdiff1d(d[d > 0], k, assume_unique=True)
    if del_nodes.size:
        n_del = 0
        for ch in deck.node_chunks:
            mask = np.isin(ch.ids, del_nodes)
            if mask.any():
                drop(ch.block, ch.lines[mask])
                n_del += int(mask.sum())
        dropped.append(("nodes", 0, f"제외 파트 전용 절점 {n_del}개"))
    del_node_set = set(del_nodes.tolist())

    # 3) 세트
    known_parts = (set(deck.parts) - excluded) | {c.pid for c in deck.cnrbs}
    gone_sets: set[tuple[str, int]] = set()
    for key in sorted(deck.sets, key=lambda k: (k[1], k[0])):
        s: SetRec = deck.sets[key]
        if not s.parsed:
            continue
        tag = f"set_{s.kind}"
        if s.kind == "segment":
            bad_lines = [i for i, seg in zip(s.member_lines, s.segments) if del_node_set.intersection(seg)]
            remain = len(s.segments) - len(bad_lines)
            if bad_lines and remain:
                drop(s.block, bad_lines)
                dropped.append((tag, s.sid, f"삭제 절점 세그먼트 {len(bad_lines)}개 제거"))
            elif bad_lines:
                gone_sets.add(key)
        else:
            keep = [m for m in s.members if (m in known_parts if s.kind == "part" else m not in del_node_set)]
            if len(keep) == len(s.members):
                continue
            if not keep:
                gone_sets.add(key)
                continue
            removed = sorted(set(s.members) - set(keep))
            drop(s.block, s.member_lines)
            replace_lines.setdefault(s.block, {})[s.member_lines[0]] = _int_lines(keep, eol)
            what = "PID" if s.kind == "part" else "절점"
            dropped.append((tag, s.sid, f"{what} {len(removed)}개 제거: {removed[:8]}"))
    for key in sorted(gone_sets, key=lambda k: (k[1], k[0])):
        s = deck.sets[key]
        drop_blocks.add(s.block)
        dropped.append((f"set_{s.kind}", s.sid, "빈 세트 삭제"))

    present_sets = set(deck.sets) - gone_sets
    # 4) 접촉
    for c in deck.contacts:
        reasons = []
        for surf, typ in ((c.surfa, c.surfa_type), (c.surfb, c.surfb_type)):
            kind = _SET_KIND_BY_TYPE.get(typ)
            if kind and surf:
                if (kind, surf) in gone_sets:
                    reasons.append(f"삭제된 {kind} 세트 {surf}")
                elif (kind, surf) not in present_sets:
                    reasons.append(f"없는 {kind} 세트 {surf}")
            elif typ in (3, 7) and surf:
                if surf in excluded:
                    reasons.append(f"제외 PID {surf}")
                elif surf not in known_parts:
                    reasons.append(f"없는 PID {surf}")
        if reasons and not _owned(c.keyword):
            drop_blocks.add(c.block)
            dropped.append(("contact", c.cid, f"{c.keyword}: " + ", ".join(reasons)))
    # 5) 절점 강체
    for r in deck.cnrbs:
        key = ("node", r.nsid)
        if key in gone_sets or key not in present_sets:
            why = "삭제된" if key in gone_sets else "없는"
            drop(r.block, [r.line])
            dropped.append(("constrained", r.pid, f"*CONSTRAINED_NODAL_RIGID_BODY: {why} 절점 세트 {r.nsid}"))
    # CNRB 블록의 데이터 줄이 모두 지워지면 블록째 삭제
    for bi in {r.block for r in deck.cnrbs}:
        data = set(blocks[bi].data_idx(skip_blank=True))
        if data and data <= drop_lines.get(bi, set()):
            drop_blocks.add(bi)
    # *PART 블록의 데이터 줄이 모두 지워지면 블록째 삭제
    for bi in {deck.parts[p].block for p in excluded}:
        data = set(blocks[bi].data_idx(skip_blank=True))
        if data <= drop_lines.get(bi, set()):
            drop_blocks.add(bi)

    # 6) 출력
    out: list[bytes] = [b"*KEYWORD" + eol,
                        f"$ matfit rig_fixed source={src_sha} roles={roles_hash}".encode("ascii") + eol]
    for bi, b in enumerate(blocks):
        if not b.keyword or b.keyword in ("*KEYWORD", "*END"):
            continue
        if _owned(b.keyword):
            dropped.append(("keyword", 0, b.keyword))
            continue
        if bi in drop_blocks:
            continue
        out.append(_terminated(b.head, eol))
        dl = drop_lines.get(bi)
        rl = replace_lines.get(bi, {})
        if not dl and not rl:
            out.extend(_terminated(ln, eol) for ln in b.lines)
            continue
        dl = dl or set()
        for i, ln in enumerate(b.lines):
            if i in rl:
                out.extend(rl[i])
            if i not in dl:
                out.append(_terminated(ln, eol))
    out.extend(ln.encode("ascii") + eol for ln in added)
    out.append(b"*END" + eol)
    return b"".join(out), dropped


def _terminated(ln: bytes, eol: bytes) -> bytes:
    return ln if ln.endswith((b"\n", b"\r")) else ln + eol
