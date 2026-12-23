"""`to_jsonable`의 역변환(내부용): 데이터클래스 타입 힌트를 따라 JSON 값을 DTO로 되돌린다."""
from __future__ import annotations

import dataclasses
import sys
import types
import typing
from enum import Enum
from functools import lru_cache
from typing import Any, Literal, TypeVar, Union

import numpy as np

from ap_pkg_matfit.domain import (
    curves, materials, objectives, optimization, results, specimens,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.labels import internal_error

T = TypeVar("T")

# TYPE_CHECKING 아래에서만 import된 이름까지 풀기 위한 추가 이름공간
_EXTRA_NS: dict[str, Any] = {}
for _m in (curves, materials, objectives, optimization, results, specimens):
    _EXTRA_NS.update({k: v for k, v in vars(_m).items() if isinstance(v, type)})


@lru_cache(maxsize=None)
def _hints(cls: type) -> dict[str, Any]:
    mod = sys.modules.get(cls.__module__)
    ns = dict(_EXTRA_NS)
    if mod is not None:
        ns.update(vars(mod))
    return typing.get_type_hints(cls, globalns=ns, localns=ns)


def decode(tp: Any, data: Any) -> Any:
    try:
        return _decode(tp, data)
    except MatfitError:
        raise
    except (KeyError, TypeError, ValueError) as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"역직렬화 실패({tp}): {e}")) from e


def _decode(tp: Any, data: Any) -> Any:
    if tp is Any or tp is object:
        return data
    origin = typing.get_origin(tp)
    if origin in (Union, types.UnionType):
        args = typing.get_args(tp)
        if data is None and type(None) in args:
            return None
        last: Exception | None = None
        for a in args:
            if a is type(None):
                continue
            try:
                return _decode(a, data)
            except (MatfitError, KeyError, TypeError, ValueError) as e:
                last = e
        raise TypeError(internal_error(f"Union 해석 실패: {last}"))
    if origin is Literal:
        if data not in typing.get_args(tp):
            raise ValueError(f"{data!r} ∉ {typing.get_args(tp)}")
        return data
    if origin is tuple:
        args = typing.get_args(tp)
        if not isinstance(data, (list, tuple)):
            raise TypeError("tuple 자리에 배열이 아니다")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode(args[0], v) for v in data)
        if len(args) != len(data):
            raise ValueError("고정 tuple 길이 불일치")
        return tuple(_decode(a, v) for a, v in zip(args, data))
    if tp is np.ndarray:
        return np.asarray(data, dtype=np.float64)
    if isinstance(tp, type):
        if issubclass(tp, Enum):
            return tp(data)
        if dataclasses.is_dataclass(tp):
            if not isinstance(data, dict):
                raise TypeError(f"{tp.__name__} 자리에 객체가 아니다")
            hints = _hints(tp)
            kw = {}
            for f in dataclasses.fields(tp):
                if f.name in data:
                    kw[f.name] = _decode(hints[f.name], data[f.name])
            return tp(**kw)
        if tp is float:
            if data is None:
                return float("nan")
            if isinstance(data, bool):
                raise TypeError("bool은 float가 아니다")
            return float(data)
        if tp is int:
            if isinstance(data, bool) or not isinstance(data, int):
                raise TypeError("int가 아니다")
            return data
        if tp is bool:
            if not isinstance(data, bool):
                raise TypeError("bool이 아니다")
            return data
        if tp is str:
            if not isinstance(data, str):
                raise TypeError("str이 아니다")
            return data
    raise TypeError(f"지원하지 않는 타입: {tp!r}")


def unknown_keys(tp: Any, data: Any, path: str = "") -> tuple[str, ...]:
    """`decode(tp, data)`가 조용히 버리는 객체 키의 경로(예: `cases[0].new_field`). `decode`와 같은 규칙으로 내려간다.
    값이 타입과 안 맞는 곳은 건너뛴다(그 오류는 `decode`가 낸다)."""
    origin = typing.get_origin(tp)
    if origin in (Union, types.UnionType):
        found = [unknown_keys(a, data, path) for a in typing.get_args(tp)
                 if a is not type(None) and _fits(a, data)]
        return min(found, key=len) if found else ()
    if origin is tuple:
        if not isinstance(data, (list, tuple)):
            return ()
        args = typing.get_args(tp)
        items = [args[0]] * len(data) if len(args) == 2 and args[1] is Ellipsis else list(args)
        return tuple(k for i, (a, v) in enumerate(zip(items, data)) for k in unknown_keys(a, v, f"{path}[{i}]"))
    if isinstance(tp, type) and dataclasses.is_dataclass(tp) and isinstance(data, dict):
        names = {f.name for f in dataclasses.fields(tp)}
        head = f"{path}." if path else ""
        hints = _hints(tp)
        out = [f"{head}{k}" for k in sorted(data) if k not in names]
        for name in (n for n in sorted(names) if n in data):
            out += unknown_keys(hints[name], data[name], f"{head}{name}")
        return tuple(out)
    return ()


def _fits(tp: Any, data: Any) -> bool:
    try:
        _decode(tp, data)
        return True
    except (MatfitError, KeyError, TypeError, ValueError):
        return False
