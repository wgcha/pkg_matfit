"""사내 패키지 상세 `.k` 판독 (단계 9, 계약 stage9-package-import.md §2). stage8 rig 판독기를 그대로 쓰고
패키지 전용 검사·경고만 더한다.

- 단일 파일만(`*INCLUDE` → INVALID_INPUT). 고체 요소만: `*ELEMENT_SHELL*`·`*ELEMENT_BEAM*`·`*ELEMENT_TSHELL*`·
  `*ELEMENT_DISCRETE*` 또는 tet10 → INVALID_INPUT(개수 detail). penta6·tet4는 경고(퇴화 8절점).
- 통과 키워드 밖은 경고 `package.import.unknown_keyword`(키워드별 1건). `*CONTROL_*`·`*DATABASE_*`·`*TITLE`은
  덱 소유라 버린다(경고 1건).
"""
from __future__ import annotations

import dataclasses
from collections import Counter

import numpy as np

from ap_pkg_matfit.application.ports import RigReadResult
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.rig import ELEMENT_KINDS, RigModel

from .keyword_reader import build_model, invalid, parse_deck, split_blocks

PASS_EXACT = ("*NODE", "*ELEMENT_SOLID", "*PART", "*HOURGLASS", "*KEYWORD", "*END", "*COMMENT")
PASS_PREFIX = ("*SECTION_SOLID", "*MAT_", "*SET_PART_LIST", "*SET_NODE_LIST", "*SET_SEGMENT", "*CONTACT_")
OWNED_PREFIX = ("*CONTROL_", "*DATABASE_", "*TITLE")
REJECT_PREFIX = ("*ELEMENT_SHELL", "*ELEMENT_BEAM", "*ELEMENT_TSHELL", "*ELEMENT_DISCRETE")


def _warn(path: str, msg: str) -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg, "warning")


def keyword_class(kw: str) -> str:
    """'pass' | 'owned' | 'reject' | 'unknown' | 'head'."""
    if not kw:
        return "head"
    if kw in PASS_EXACT or kw.startswith(PASS_PREFIX):
        return "pass"
    if kw.startswith(OWNED_PREFIX):
        return "owned"
    if kw.startswith(REJECT_PREFIX) or kw.startswith("*INCLUDE"):
        return "reject"
    return "unknown"


def read_package(data: bytes, name: str) -> RigReadResult:
    blocks = split_blocks(data, name)
    rejected: Counter[str] = Counter()
    unknown: dict[str, int] = {}
    owned: list[str] = []
    for b in blocks:
        cls = keyword_class(b.keyword)
        if b.keyword.startswith("*INCLUDE"):
            raise invalid("패키지 .k는 단일 파일만 지원한다(*INCLUDE 미지원)", name, b.line0)
        if cls == "reject":
            rejected[b.keyword] += len(b.data_idx(skip_blank=True))
        elif cls == "unknown":
            unknown.setdefault(b.keyword, b.line0)
        elif cls == "owned" and b.keyword not in owned:
            owned.append(b.keyword)
    if rejected:
        desc = ", ".join(f"{k} {n}줄" for k, n in sorted(rejected.items()))
        raise MatfitError(ErrorCode.INVALID_INPUT, f"고체(*ELEMENT_SOLID) 요소만 지원한다: {desc}",
                          detail=tuple(sorted((k, str(n)) for k, n in rejected.items())),
                          issues=(Issue(ErrorCode.INVALID_INPUT, "package.import.elements", desc),))
    res = build_model(parse_deck(data, name, {}), data, name)
    mesh = res.mesh
    if mesh is None or mesh.element_ids.size == 0:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 패키지에 고체 요소가 없다",
                          issues=(Issue(ErrorCode.INVALID_INPUT, "package.import.elements", "고체 요소 0개"),))
    kinds = Counter(ELEMENT_KINDS[k] for k in mesh.kinds.tolist())
    if kinds.get("tet10"):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"tet10 요소 {kinds['tet10']}개 — tet10 요소는 아직 지원하지 않습니다(8절점 고체 요소만)",
                          issues=(Issue(ErrorCode.INVALID_INPUT, "package.import.elements", "tet10 미지원"),))
    extra: list[Issue] = []
    degen = {k: n for k, n in kinds.items() if k in ("penta6", "tet4")}
    if degen:
        extra.append(_warn("package.import.degenerate",
                           "퇴화 요소 " + ", ".join(f"{k} {n}개" for k, n in sorted(degen.items()))
                           + " — 품질 검사 제외, 부피 양수만 검사"))
    for kw, line in sorted(unknown.items()):
        extra.append(_warn("package.import.unknown_keyword", f"{kw} 미지원 — 덱에 옮기지 않는다 ({name}:{line})"))
    if owned:
        extra.append(_warn("package.import.owned_keyword",
                           f"{', '.join(owned)} — 시험 덱이 소유하므로 무시한다"))
    with_elems = set(np.unique(mesh.element_part_ids).tolist())
    for p in res.model.parts:
        if p.pid not in with_elems:
            extra.append(_warn(f"package.import.parts.{p.pid}", f"파트 {p.pid} {p.name!r}에 요소가 없어 제외한다"))
    part_opts = sorted({b.keyword for b in blocks if b.keyword.startswith("*PART_")})
    if part_opts:
        extra.append(_warn("package.import.part_options", f"{', '.join(part_opts)} 옵션 카드는 옮기지 않는다"))
    model: RigModel = dataclasses.replace(res.model, issues=tuple(res.model.issues) + tuple(extra))
    return RigReadResult(model, mesh)
