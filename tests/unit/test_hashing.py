import dataclasses
from enum import StrEnum
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import (
    canonical_json, content_hash, derive_seed, sha256_bytes, to_jsonable,
)


class Color(StrEnum):
    RED = "red"


@dataclasses.dataclass(frozen=True)
class Box:
    a: tuple
    b: Color
    c: np.ndarray = dataclasses.field(compare=False, default=None)


def test_key_order_independent():
    assert content_hash({"a": 1, "b": 2}) == content_hash({"b": 2, "a": 1})
    assert len(content_hash({"a": 1})) == 64


def test_conversions():
    box = Box(a=(1, 2), b=Color.RED, c=np.array([1.0, 2.0]))
    assert to_jsonable(box) == {"a": [1, 2], "b": "red", "c": [1.0, 2.0]}
    assert canonical_json({"b": 1, "a": (1, 2)}) == b'{"a":[1,2],"b":1}'


def test_nan_to_null():
    assert to_jsonable(float("nan")) is None
    assert canonical_json({"x": float("inf")}) == b'{"x":null}'
    assert to_jsonable(np.array([1.0, np.nan])) == [1.0, None]


def test_path_rejected():
    with pytest.raises(MatfitError):
        to_jsonable(Path("a"))


def test_sha256_bytes():
    assert sha256_bytes(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_derive_seed():
    assert derive_seed(42, "s1") == derive_seed(42, "s1")
    assert derive_seed(42, "s1") != derive_seed(42, "s2")
    assert 0 <= derive_seed(42, "s1") < 2**32


def test_negative_zero_hashes_like_zero():
    from ap_pkg_matfit.domain.hashing import canonical_json as cj
    assert cj({"v": -0.0}) == cj({"v": 0.0})
