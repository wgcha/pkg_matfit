"""케이스 이름 짓기: 새 하중 케이스의 이름과, PKG·시편 ID나 케이스의 조건·PKG가 바뀔 때 이름(`front_pkg_a`)이 따라가는 규칙. IO 없음."""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from typing import TYPE_CHECKING

from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.specimens import CaseSpec

CASE_ID_MAX = 64
CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_LOAD_SUFFIX = re.compile(r"_l\d+$")


def next_case_id(base: str, taken: Collection[str]) -> str:
    """하중 추가 케이스 ID: `<base>_l2`, `_l3` …(base 끝의 `_lN`은 떼고 센다)."""
    stem = _LOAD_SUFFIX.sub("", base)[:56]
    n = 2
    while f"{stem}_l{n}" in taken:
        n += 1
    return f"{stem}_l{n}"


def mentions(case_id: str, package_id: str) -> bool:
    """케이스 이름에 PKG·시편 ID가 한 마디로 들어 있는가(앞뒤가 이름의 끝이거나 `_`·`-`)."""
    return bool(package_id) and _token(package_id).search(case_id) is not None


def _token(package_id: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9]){re.escape(package_id)}(?![a-z0-9])")


def _settled(name: str, case_id: str, taken: Collection[str]) -> str:
    """바꾼 이름 `name`을 쓸 수 있게: 너무 길면 원래 이름 그대로, 이미 있으면 뒤 번호(방식 기호가 붙은 이름은 그 번호)를 올린다."""
    if name == case_id or len(name) > CASE_ID_MAX:
        return case_id
    tags = "|".join(re.escape(k.case_tag) for k in TEST_KINDS.all() if k.case_tag)
    if name in taken and tags and (m := re.fullmatch(rf"(.+_(?:{tags}))(\d+)", name)):
        n = int(m[2])
        while f"{m[1]}{n}" in taken:
            n += 1
        return f"{m[1]}{n}"
    return next_case_id(name, taken) if name in taken else name


def followed_name(case_id: str, old: str, new: str, taken: Collection[str]) -> str:
    """케이스 이름에 든 PKG·시편 ID `old`를 `new`로 바꾼 이름(`front_pkg_a_l2` → `front_pkg_b_l2`). 이름에 `old`가 없거나 너무
    길어지면 그대로 둔다. 이미 있는 이름이면 뒤에 번호를 붙인다."""
    if not old or not new or old == new:
        return case_id
    return _settled(_token(old).sub(new, case_id), case_id, taken)


def assigned_name(case_id: str, before: tuple[str, str], after: tuple[str, str], taken: Collection[str]) -> str:
    """케이스의 (조건 이름, PKG·시편 ID)를 `before` → `after`로 바꿀 때의 이름. 앞부분이 `<조건>_<PKG>`인 이름은 둘 다, 아니면 PKG·시편
    ID만 따라간다."""
    was = "_".join(before)
    if all(before) and all(after) and re.match(rf"{re.escape(was)}(?![a-z0-9])", case_id):
        return _settled("_".join(after) + case_id[len(was):], case_id, taken)
    return followed_name(case_id, before[1], after[1], taken)


def followed_names(case_ids: Iterable[str], old: str, new: str, taken: Iterable[str]) -> dict[str, str]:
    """`case_ids`(그 PKG·시편의 케이스) → 바뀌는 이름. `taken` = 프로젝트의 모든 케이스."""
    have, out = set(taken), {}
    for cid in case_ids:
        name = followed_name(cid, old, new, have)
        if name != cid:
            out[cid] = name
            have.add(name)
    return out


def case_id_problem(case_id: str, taken: Collection[str]) -> str:
    """새 케이스 이름 검사: 형식·길이·중복. 문제가 없으면 "", 있으면 안내 글."""
    if not case_id:
        return "케이스 이름을 입력하세요(예: front_pkg_a)."
    if not CASE_ID_RE.fullmatch(case_id):
        return f"케이스 이름 형식 오류: {case_id!r} — 영문 소문자·숫자·_·-, 첫 글자는 소문자나 숫자, {CASE_ID_MAX}자 이내"
    return f"이미 있는 케이스 이름입니다: {case_id}" if case_id in taken else ""


def current_names(before: Sequence["CaseSpec"], now: Sequence["CaseSpec"]) -> dict[str, str]:
    """지난 실행의 케이스 `before`가 지금 쓰는 이름(바뀐 것만). 같은 시험 데이터·시편·조건·시험의 케이스가 지금 딱 하나면 그것으로
    보고, 아니면 넣지 않는다."""
    have = {c.case_id for c in now}

    def key(c: "CaseSpec") -> tuple[object, ...]:
        return c.dataset_id, c.specimen_id, c.condition_id, c.test_id
    out = {}
    for b in before:
        if b.case_id in have or b.dataset_id is None:
            continue
        same = [c.case_id for c in now if key(c) == key(b)]
        if len(same) == 1:
            out[b.case_id] = same[0]
    return out


__all__ = ["CASE_ID_MAX", "assigned_name", "case_id_problem", "current_names", "followed_name", "followed_names", "mentions",
           "next_case_id"]
