"""시험 레시피 라이브러리(단계 25)의 순수 계산: 버전 참조 글(`library_ref`)과 DTO 값 비교. IO 없음, 시험 종류를 모른다.

계약: docs/contracts/stage25-recipe-library.md §3·§4.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from .errors import ErrorCode, Issue, MatfitError
from .labels import internal_error

SHA_CHARS = 12                          # 참조에 남기는 버전 sha256 앞 글자 수
_REF_RE = re.compile(r"([a-z0-9][a-z0-9_-]{0,63})@([1-9][0-9]{0,8}):([0-9a-f]{12})")


# ---------------------------------------------------------------- 버전 참조

@dataclass(frozen=True, slots=True)
class LibraryRef:
    """방법이 어느 라이브러리 버전에서 왔는지: 레시피 ID·버전 번호·버전 sha256 앞 12자."""
    recipe_id: str
    rev: int
    sha12: str


def parse_ref(text: object) -> LibraryRef | None:
    """`<recipe_id>@<rev>:<sha256 앞 12자>` 판독. 빈 값·형식 오류는 None(예외 없음)."""
    m = _REF_RE.fullmatch(text) if isinstance(text, str) else None
    return LibraryRef(m[1], int(m[2]), m[3]) if m is not None else None


def format_ref(recipe_id: str, rev: int, sha256: str) -> str:
    """버전 → 참조 글(`parse_ref`의 역). sha256은 앞 12자만 쓴다. 다시 읽을 수 없는 값이면 INVALID_INPUT."""
    text = f"{recipe_id}@{rev}:{sha256[:SHA_CHARS]}"
    if parse_ref(text) is None:
        msg = f"라이브러리 버전 참조 형식 오류: {text!r}"
        raise MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "library_ref", msg),))
    return text


# ---------------------------------------------------------------- 값 비교

@dataclass(frozen=True, slots=True)
class ValueChange:
    """바뀐 값 하나. 한쪽에 그 경로가 없으면(조건 추가·지그 변수 빼기 등) 그쪽은 None."""
    path: str
    old: object
    new: object


def flatten(obj: object, skip: Collection[str] = ()) -> dict[str, object]:
    """DTO(데이터클래스)를 `경로 → 값`으로 편다(칸 순서). 기본값이라 저장에서 빠지는 칸도 값으로 낸다.

    - 데이터클래스 → `a.b`
    - `[이름, 값]` 쌍 목록(이름 = 글·정수) → `jig_overrides.<이름>`·`roles.<PID>`
    - `key` 칸이 있는 데이터클래스 목록 → `conditions.<key>.<칸>`(`key` 칸은 경로에 있으므로 따로 내지 않는다)
    - 그 밖의 목록(숫자 튜플, 빈 목록, 이름이 겹치는 목록)은 통째로 값

    `skip` = 뺄 경로(그 아래까지). `note`는 맨 위 칸만, `rig.rig_id`는 그 칸만 뺀다."""
    if not _is_dto(obj):
        raise TypeError(internal_error(f"데이터클래스만 펼 수 있음: {type(obj).__name__}"))
    out: dict[str, object] = {}
    _walk(obj, "", frozenset(skip), out)
    return out


def diff_values(a: Mapping[str, object], b: Mapping[str, object]) -> tuple[ValueChange, ...]:
    """편 값(`flatten`) 두 벌의 차이. old = a, new = b, 순서 = a의 칸 순서 다음 b에만 있는 칸. 비교는 정확히 같음(`==`)이고
    경로로 맞추므로 쌍·조건 목록의 순서만 바뀐 것은 변경이 아니다. 빈 결과 = 두 벌이 같다."""
    rows = []
    for path in dict.fromkeys((*a, *b)):
        if path in a and path in b:
            if a[path] != b[path]:
                rows.append(ValueChange(path, a[path], b[path]))
        elif not _opened(path, a, b):
            rows.append(ValueChange(path, a.get(path), b.get(path)))
    # 새 조건의 '방법 값을 따름'(None) 칸처럼 양쪽 다 보일 값이 없는 줄은 다른 차이가 있을 때 뺀다
    return tuple(r for r in rows if r.old is not None or r.new is not None) or tuple(rows)


def _opened(path: str, a: Mapping[str, object], b: Mapping[str, object]) -> bool:
    """한쪽은 비었고(None·빈 목록) 다른 쪽은 그 아래 칸이 있는 경로: 아래 칸 줄이 차이를 다 보이므로 따로 내지 않는다."""
    own, other = (a, b) if path in a else (b, a)
    value = own[path]
    return (value is None or value == ()) and any(p.startswith(f"{path}.") for p in other)


def _is_dto(value: object) -> bool:
    return dataclasses.is_dataclass(value) and not isinstance(value, type)


def _walk(value: object, path: str, skip: frozenset[str], out: dict[str, object]) -> None:
    items = _items(value)
    if items is None:
        out[path] = tuple(value) if isinstance(value, list) else value
        return
    for name, child in items:
        sub = f"{path}.{name}" if path else name
        if sub not in skip:
            _walk(child, sub, skip, out)


def _items(value: object) -> Iterable[tuple[str, object]] | None:
    """펼 수 있는 값의 (이름, 값) 목록. 통째로 볼 값이면 None."""
    if _is_dto(value):
        return [(f.name, getattr(value, f.name)) for f in dataclasses.fields(value)]  # type: ignore[arg-type]
    if not isinstance(value, (tuple, list)) or not value:
        return None
    if all(_is_pair(v) for v in value):
        if len({str(k) for k, _ in value}) == len(value):
            return [(str(k), v) for k, v in value]
    elif all(_is_dto(v) and any(f.name == "key" for f in dataclasses.fields(v)) for v in value):
        if len({str(v.key) for v in value}) == len(value):
            return [(f"{v.key}.{f.name}", getattr(v, f.name)) for v in value for f in dataclasses.fields(v)
                    if f.name != "key"]
    return None


def _is_pair(value: object) -> bool:
    return (isinstance(value, (tuple, list)) and len(value) == 2 and isinstance(value[0], (str, int))
            and not isinstance(value[0], bool))


__all__ = ["LibraryRef", "SHA_CHARS", "ValueChange", "diff_values", "flatten", "format_ref", "parse_ref"]
